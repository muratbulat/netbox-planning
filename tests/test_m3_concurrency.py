"""
M3 concurrency and large boards: simultaneous moves into one column (real threads, each with its own database
connection) keep a consistent, duplicate-free order; ETag races let exactly one writer win; the board, a column
page and the card fragment use a constant number of queries whatever the number of tasks, and never render more
than one page per column.
"""

import contextlib
import threading
from unittest import mock

from core.models import ObjectType
from dcim.models import Site
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from extras.models import Tag
from users.models import ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning.models import Board, Milestone, Task, TaskObject, TaskStatus
from netbox_planning.services import tasks as task_service


def grant_all(user, actions=("view", "add", "change")):
    for model in (Board, TaskStatus, Milestone, Task, TaskObject, Site, Tag, User):
        perm = ObjectPermission.objects.create(name=f"{model._meta.label_lower} all", actions=list(actions))
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(user)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[])
class ConcurrentMoveTest(TransactionTestCase):
    serialized_rollback = True
    THREADS = 8

    def setUp(self):
        self.user = User.objects.create_user(username="mover")
        grant_all(self.user)
        self.board = Board.objects.create(name="Race", slug="race")
        self.todo = self.board.statuses.get(name="To do")
        self.doing = self.board.statuses.get(name="In progress")

    def race(self, calls):
        barrier = threading.Barrier(len(calls))
        results, errors = [], []

        def run(call):
            try:
                user = User.objects.get(pk=self.user.pk)
                barrier.wait(timeout=30)
                results.append(call(user))
            except Exception as exc:  # noqa: BLE001 - collected and asserted by the caller
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        return results, errors

    def order(self, status):
        return list(Task.objects.filter(status=status).order_by("weight", "pk").values_list("title", "weight"))

    def test_simultaneous_inserts_after_one_card(self):
        anchor = Task.objects.create(board=self.board, status=self.todo, title="Anchor")
        Task.objects.create(board=self.board, status=self.todo, title="Tail")
        movers = [Task.objects.create(board=self.board, status=self.doing, title=f"M{n}") for n in range(self.THREADS)]

        def call_for(task):
            return lambda user: task_service.move(user, Task.objects.get(pk=task.pk), self.todo, after=anchor.pk)

        results, errors = self.race([call_for(task) for task in movers])
        self.assertEqual(errors, [])
        order = self.order(self.todo)
        titles = [title for title, _ in order]
        weights = [weight for _, weight in order]
        self.assertEqual(len(titles), self.THREADS + 2)
        self.assertEqual(titles[0], "Anchor")
        self.assertEqual(titles[-1], "Tail")
        self.assertEqual(sorted(titles[1:-1]), sorted(f"M{n}" for n in range(self.THREADS)))
        self.assertEqual(len(weights), len(set(weights)), order)  # no duplicates, even with renumbering
        self.assertEqual(Task.objects.filter(status=self.doing).count(), 0)

    def test_same_etag_only_one_writer_wins(self):
        task = Task.objects.create(board=self.board, status=self.todo, title="Contested")
        tag = task_service.etag(task)
        # Every writer needs a real change (a new column): a writer whose drop position equals the task's current
        # one is a no-op that legitimately succeeds without changing the ETag, which would make the winner ambiguous.
        targets = [self.doing] * self.THREADS
        others = [Task.objects.create(board=self.board, status=s, title=f"O{n}") for n, s in enumerate(targets)]

        def call_for(status, other):
            def call(user):
                # Every writer starts from the same version; each needs a real change (a new place).
                return task_service.move(user, Task.objects.get(pk=task.pk), status, before=other.pk, expected_etag=tag)

            return call

        results, errors = self.race([call_for(s, o) for s, o in zip(targets, others, strict=True)])
        conflicts = [e for e in errors if isinstance(e, task_service.TaskConflict)]
        self.assertEqual(len(errors), len(conflicts), errors)
        self.assertEqual(len(results), 1, (results, errors))
        self.assertEqual(len(conflicts), self.THREADS - 1)
        self.assertTrue(all(c.stale for c in conflicts))

    def test_opposite_moves_between_two_full_columns_do_not_deadlock(self):
        # M2(a): A moves D -> C and B moves C -> D, neither column has a gap, so both renumber the column they move
        # into. Locking source and target in primary-key order serialises them; before, each held rows the other
        # needed (PostgreSQL raised "deadlock detected").
        c, d = self.todo, self.doing
        for status in (c, d):
            for n in range(3):
                Task.objects.create(board=self.board, status=status, title=f"{status.name}{n}", weight=10 + n)
        a = Task.objects.create(board=self.board, status=d, title="A", weight=20)
        b = Task.objects.create(board=self.board, status=c, title="B", weight=20)
        anchor_c = Task.objects.get(status=c, title=f"{c.name}0")
        anchor_d = Task.objects.get(status=d, title=f"{d.name}0")
        original = task_service._renumber
        barrier = threading.Barrier(2)

        def slow_renumber(*args, **kwargs):
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.wait(timeout=2)  # both inside their renumbering at once, if the locks allow it
            return original(*args, **kwargs)

        calls = [
            lambda user: task_service.move(user, Task.objects.get(pk=a.pk), c, after=anchor_c.pk),
            lambda user: task_service.move(user, Task.objects.get(pk=b.pk), d, after=anchor_d.pk),
        ]
        with mock.patch.object(task_service, "_renumber", slow_renumber):
            results, errors = self.race(calls)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        for status in (c, d):
            weights = list(Task.objects.filter(status=status).values_list("weight", flat=True))
            self.assertEqual(len(weights), len(set(weights)))

    def test_move_does_not_block_a_save_that_only_points_at_the_column(self):
        # M2(b): the column lock is FOR NO KEY UPDATE, so inserting or saving a task of that column (a foreign-key
        # share lock) does not wait for a move that is holding it.
        a = Task.objects.create(board=self.board, status=self.doing, title="A", weight=10)
        Task.objects.create(board=self.board, status=self.todo, title="X", weight=1)
        Task.objects.create(board=self.board, status=self.todo, title="Y", weight=2)  # no gap before X: renumbers
        original = task_service._renumber
        inside, release = threading.Event(), threading.Event()
        outcome = []

        def holding_renumber(*args, **kwargs):
            inside.set()
            release.wait(timeout=15)
            return original(*args, **kwargs)

        def writer():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '3s'")
                Task.objects.create(board=self.board, status=self.todo, title="Late", weight=99999)
                outcome.append("saved")
            except Exception as exc:  # noqa: BLE001 - asserted below
                outcome.append(exc)
            finally:
                connection.close()

        def mover(user):
            return task_service.move(user, Task.objects.get(pk=a.pk), self.todo, before=Task.objects.get(title="X").pk)

        with mock.patch.object(task_service, "_renumber", holding_renumber):
            thread = threading.Thread(target=self.race, args=([mover],))
            thread.start()
            self.assertTrue(inside.wait(timeout=15))
            other = threading.Thread(target=writer)
            other.start()
            other.join(timeout=10)
            release.set()
            thread.join(timeout=30)
        self.assertEqual(outcome, ["saved"])

    def test_rollback_leaves_no_partial_move(self):
        # Constrained change permission: the move fails its post-save check and must leave nothing behind.
        user = User.objects.create_user(username="limited")
        for model in (Board, TaskStatus):
            perm = ObjectPermission.objects.create(name=f"{model._meta.label_lower} v", actions=["view"])
            perm.object_types.add(ObjectType.objects.get_for_model(model))
            perm.users.add(user)
        perm = ObjectPermission.objects.create(
            name="task limited", actions=["view", "change"], constraints={"status__name": "To do"}
        )
        perm.object_types.add(ObjectType.objects.get_for_model(Task))
        perm.users.add(user)
        tasks = [Task.objects.create(board=self.board, status=self.todo, title=f"T{n}") for n in range(3)]
        Task.objects.filter(status=self.todo).update(weight=7)  # force a renumber inside the failing move
        before = self.order(self.todo)
        with self.assertRaises(task_service.PermissionDenied):
            task_service.move(user, tasks[2], self.doing)
        self.assertEqual(self.order(self.todo), before)
        # Within the allowed column the same (renumbering) move succeeds.
        task_service.move(user, tasks[2], self.todo, before=tasks[0].pk)
        self.assertEqual([title for title, _ in self.order(self.todo)], ["T2", "T0", "T1"])


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True, PLUGINS_CONFIG={"netbox_planning": {}})
class LargeBoardTest(TestCase):
    """Hundreds and thousands of tasks: constant queries, bounded rendering (column_page_size, default 100)."""

    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Big", slug="big")
        cls.statuses = list(cls.board.statuses.order_by("weight"))
        cls.sites = [Site.objects.create(name=f"Site {n}", slug=f"site-{n}") for n in range(5)]
        cls.tag = Tag.objects.create(name="Bulk", slug="bulk")
        cls.milestone = Milestone.objects.create(board=cls.board, name="M1")

    def fill(self, count):
        tasks = Task.objects.bulk_create(
            Task(
                board=self.board,
                status=self.statuses[n % len(self.statuses)],
                title=f"Bulk {n:05}",
                weight=(n + 1) * 100,
                milestone=self.milestone if n % 3 == 0 else None,
            )
            for n in range(count)
        )
        TaskObject.objects.bulk_create(
            TaskObject(task=task, object=self.sites[n % 5]) for n, task in enumerate(tasks) if n % 2 == 0
        )
        for task in tasks[:50]:
            task.tags.add(self.tag)
            task.assignees.add(self.user)

    def setUp(self):
        super().setUp()
        grant_all(self.user)

    def board_queries(self, query=""):
        url = reverse("plugins:netbox_planning:board_kanban", args=[self.board.pk]) + query
        self.client.get(url)  # warm caches (content types, permissions)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(ctx.captured_queries), response

    def test_queries_do_not_grow_with_tasks_and_rendering_is_bounded(self):
        self.fill(300)
        small, response = self.board_queries()
        rendered = response.content.decode().count('data-testid="kanban-card"')
        self.assertEqual(rendered, 300)  # 75 per column, under the page size
        self.fill(2700)  # 3000 tasks: 750 per column
        large, response = self.board_queries()
        self.assertEqual(large, small, "query count must not grow with the number of tasks")
        content = response.content.decode()
        self.assertEqual(content.count('data-testid="kanban-card"'), 100 * len(self.statuses))
        self.assertEqual(content.count('data-testid="kanban-show-more"'), len(self.statuses))
        self.assertEqual(response.context["total"], 3000)
        filtered, response = self.board_queries("?state=open&q=Bulk&tag=bulk")
        self.assertLessEqual(filtered, large + 2)
        expected = (
            Task.objects.filter(board=self.board, tags=self.tag, title__icontains="bulk")
            .exclude(status__group__in=["completed", "cancelled"])
            .count()
        )
        self.assertEqual(response.context["shown"], expected)

    def test_column_page_and_card_are_constant(self):
        self.fill(1200)
        status = self.statuses[1]
        url = reverse("plugins:netbox_planning:board_column", args=[self.board.pk, status.pk])
        self.client.get(url + "?offset=100")
        with CaptureQueriesContext(connection) as first:
            page = self.client.get(url + "?offset=100")
        with CaptureQueriesContext(connection) as later:
            self.client.get(url + "?offset=200")
        self.assertEqual(len(first.captured_queries), len(later.captured_queries))
        self.assertEqual(page.content.decode().count('data-testid="kanban-card"'), 100)
        task = Task.objects.filter(status=status).first()
        card_url = reverse("plugins:netbox_planning:task_card", args=[task.pk])
        self.client.get(card_url)
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(card_url).status_code, 200)
        self.assertLess(len(ctx.captured_queries), 25)

    def move_queries(self, status):
        tasks = list(Task.objects.filter(status=status).order_by("weight", "pk")[:3])
        # Every weight equal, so the move must renumber; no milestone, so each move validates the same relations.
        Task.objects.filter(status=status).update(weight=100, milestone=None)
        with CaptureQueriesContext(connection) as ctx:
            task_service.move(self.user, tasks[2], status, after=tasks[0].pk)
        weights = list(Task.objects.filter(status=status).values_list("weight", flat=True))
        self.assertEqual(len(weights), len(set(weights)))
        return len(ctx.captured_queries)

    def test_move_in_a_large_column_is_bounded(self):
        status = self.statuses[1]
        self.fill(40)  # 10 per column
        self.move_queries(status)  # warm the permission and content-type caches
        small = self.move_queries(status)
        self.fill(2000)  # 510 in the column
        n = self.move_queries(status)
        self.assertEqual(n, small)  # one UPDATE renumbers the column, not one per task

    def test_every_filter_keeps_a_flat_bounded_query_shape(self):
        """
        Regression: a tag filter plus a constrained permission used to nest ``pk IN (SELECT ... pk IN (SELECT ...))``
        subqueries three deep; on a few ten thousand tasks PostgreSQL ran the count for minutes. The filters are now
        EXISTS tests on the one restricted query, whatever the combination.
        """
        from netbox_planning.services import board as board_service

        self.fill(3000)
        user = User.objects.create_user(username="limited-viewer")
        for model, constraints in ((Board, None), (TaskStatus, None), (Task, {"board__slug": "big"})):
            perm = ObjectPermission.objects.create(
                name=f"limited {model.__name__}", actions=["view"], constraints=constraints
            )
            perm.object_types.add(ObjectType.objects.get_for_model(model))
            perm.users.add(user)
        user.__dict__.pop("_object_perm_cache", None)
        combos = {
            "none": board_service.BoardFilters(),
            "tag": board_service.BoardFilters(tags=[self.tag]),
            "mine": board_service.BoardFilters(mine=True),
            "unassigned": board_service.BoardFilters(unassigned=True),
            "assignee": board_service.BoardFilters(assignees=[self.user]),
            "text+open": board_service.BoardFilters(q="Bulk", state="open"),
            "all": board_service.BoardFilters(
                q="Bulk", state="closed", tags=[self.tag], mine=True, milestones=[self.milestone]
            ),
        }
        for name, filters in combos.items():
            with self.subTest(filters=name), CaptureQueriesContext(connection) as ctx:
                columns, shown, total = board_service.board_columns(user, self.board, filters)
                self.assertEqual(total, 3000)
                self.assertEqual(sum(c.count for c in columns), shown)
                self.assertTrue(all(len(c.cards) <= 100 for c in columns))
                for query in ctx.captured_queries:
                    # The permission constraint and the visible statuses: two IN (SELECT ...), never nested.
                    self.assertLessEqual(query["sql"].count("IN (SELECT"), 2, query["sql"][:400])
