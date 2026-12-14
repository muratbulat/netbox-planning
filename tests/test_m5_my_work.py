"""
My work (services.my_work) at scale: the number of queries does not depend on the number of tasks, and 2000 tasks
are grouped quickly. Set NBP_REPORT_QUERIES=1 to print the counts and the timing (test runner, not throughput).
"""

import datetime
import os
import time

from core.models import ObjectType
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from users.models import Group, ObjectPermission, User

from netbox_planning.models import Board, Task
from netbox_planning.services import my_work

REPORT = os.environ.get("NBP_REPORT_QUERIES")
NOW = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
TODAY = NOW.date()
# Due dates cycling through the five buckets: overdue, today, upcoming, later, undated.
DAY = datetime.timedelta(days=1)
DUE = (TODAY - 2 * DAY, TODAY, TODAY + 3 * DAY, TODAY + 40 * DAY, None)


def grant(user, model, constraints=None):
    perm = ObjectPermission.objects.create(name=f"{model._meta.label_lower}", actions=["view"], constraints=constraints)
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[])
class MyWorkScaleTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.team = Group.objects.create(name="NOC team")
        cls.alice.groups.add(cls.team)
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.todo = cls.board.statuses.get(name="To do")
        grant(cls.alice, Task)
        grant(cls.alice, Board)

    def add_tasks(self, count):
        start = Task.objects.count()
        tasks = Task.objects.bulk_create(
            Task(
                board=self.board,
                status=self.todo,
                title=f"Task {start + number}",
                due_date=DUE[number % len(DUE)],
                due_time=datetime.time(18, 0) if number % 7 == 0 and DUE[number % len(DUE)] else None,
                priority=("none", "low", "high", "urgent")[number % 4],
                weight=number + 1,
                team=self.team if number % 3 == 0 else None,
            )
            for number in range(count)
        )
        through = Task.assignees.through
        through.objects.bulk_create(
            through(task_id=task.pk, user_id=self.alice.pk) for position, task in enumerate(tasks) if position % 3
        )
        return tasks

    def queries(self):
        user = User.objects.get(pk=self.alice.pk)  # fresh permission cache, as in a request
        with CaptureQueriesContext(connection) as captured:
            work = my_work.collect(user, now=NOW)
        self.captured = captured
        return len(captured), work

    def plans(self):
        """EXPLAIN (no ANALYZE: cheap even when slow) of the last collect()'s queries, for a failure message."""
        lines = []
        with connection.cursor() as cursor:
            cursor.execute("select version()")
            lines.append(cursor.fetchone()[0])
            for query in self.captured.captured_queries:
                sql = query["sql"]
                if not sql.lstrip().upper().startswith("SELECT"):
                    continue
                cursor.execute(f"EXPLAIN {sql}")
                lines.append(f"-- {query['time']} s: {sql[:300]}")
                lines.extend(row[0] for row in cursor.fetchall())
        return "\n".join(lines)

    def test_query_count_does_not_depend_on_the_number_of_tasks(self):
        self.add_tasks(5)
        small, work = self.queries()
        self.assertEqual(work.total, 5)
        self.add_tasks(195)
        large, work = self.queries()
        self.assertEqual(work.total, 200)
        self.assertEqual(sorted(work.counts.values()), [40, 40, 40, 40, 40])
        self.assertTrue(all(len(bucket.tasks) == 40 for bucket in work.buckets))
        if REPORT:
            print(f"\nmy_work.collect: {small} queries for 5 tasks, {large} for 200")
        self.assertEqual(small, large)
        self.assertLessEqual(large, 25)

    def test_limit_and_order_within_buckets(self):
        self.add_tasks(200)
        work = my_work.collect(self.alice, now=NOW, limit=10)
        for bucket in work.buckets:
            self.assertEqual((len(bucket.tasks), bucket.total, bucket.more), (10, 40, 30))
            expected = list(
                my_work.ordered(
                    Task.objects.filter(pk__in=my_work.scope_queryset(self.alice).values("pk")).filter(
                        my_work.bucket_filters(TODAY, datetime.time(12, 0), my_work.lookahead_days())[bucket.key]
                    )
                ).values_list("pk", flat=True)[:10]
            )
            self.assertEqual([task.pk for task in bucket.tasks], expected)

    def test_2000_tasks(self):
        self.add_tasks(2000)
        # As autovacuum does in production: statistics for the rows just inserted. Without this, PostgreSQL plans
        # with whatever it last sampled; in CI an earlier test can leave "empty" statistics for these tables, and
        # a plan built for empty tables took over 300 s on 2000 rows (seen twice on GitHub runners, PostgreSQL 17).
        with connection.cursor() as cursor:
            for table in (
                "netbox_planning_task",
                "netbox_planning_task_assignees",
                "netbox_planning_taskstatus",
                "netbox_planning_board",
                "users_user_groups",
            ):
                cursor.execute(f'ANALYZE "{table}"')
        # Best of three: a single stall of a shared machine (parallel test runs) must not fail the test; a real
        # slowdown is slow every time. The query count is bounded by the test above.
        timings = []
        for _attempt in range(3):
            started = time.perf_counter()
            count, work = self.queries()
            timings.append(time.perf_counter() - started)
        elapsed = min(timings)
        if REPORT:
            print(f"\nmy_work.collect with 2000 tasks: {elapsed:.3f} s, {count} queries")
        self.assertEqual(work.total, 2000)
        self.assertEqual(sum(len(bucket.tasks) for bucket in work.buckets), 5 * my_work.BUCKET_LIMIT)
        # On failure, the plans show which query regressed (seen once in CI: NetBox main with PostgreSQL 17).
        self.assertLess(elapsed, 3.0, f"timings {timings}\n{self.plans() if elapsed >= 3.0 else ''}")
