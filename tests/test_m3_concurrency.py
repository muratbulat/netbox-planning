"""
M3 concurrency and large boards: simultaneous moves into one column (real threads, each with its own database
connection) keep a consistent, duplicate-free order; ETag races let exactly one writer win; the board, a column
page and the card fragment use a constant number of queries whatever the number of tasks, and never render more
than one page per column.
"""

import threading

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
        targets = [self.doing if n % 2 else self.todo for n in range(self.THREADS)]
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
