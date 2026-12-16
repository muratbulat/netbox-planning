"""
Integrity review regressions: approved planned-change dates, retained change history, visibility of applied
creates, board relationships of statuses and milestones, task schedule order, status group changes and the
boundaries of maintenance overlap checks. Synthetic objects only.
"""

import datetime

from core.models import ObjectType
from dcim.models import Site
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token, User
from utilities.testing import TestCase

from netbox_planning.choices import PlannedChangeStateChoices as S
from netbox_planning.choices import TaskStatusGroupChoices as G
from netbox_planning.models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Milestone,
    PlannedChange,
    Task,
    TaskStatus,
)
from netbox_planning.services import conflicts
from netbox_planning.services import planned_changes as svc

UTC = datetime.UTC
DUE = datetime.date(2030, 1, 10)
API = "plugins-api:netbox_planning-api"


def api_client(user):
    token = Token.objects.create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
    return client


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Review", slug="review")
        cls.statuses = {s.name: s for s in cls.board.statuses.all()}
        cls.task = Task.objects.create(board=cls.board, title="Review task", status=cls.statuses["To do"], due_date=DUE)
        cls.site = Site.objects.create(name="RV Site", slug="rv-site", description="old")
        cls.approver = User.objects.create_user(username="rv-approver")
        cls.admin = User.objects.create_user(username="rv-admin", is_superuser=True)

    def grant(self, model, actions, constraints=None, user=None):
        user = user or self.user
        perm = ObjectPermission.objects.create(
            name=f"rv {model._meta.label_lower} {ObjectPermission.objects.count()}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(user)
        user.__dict__.pop("_object_perm_cache", None)
        return perm

    def plan(self, user=None, **payload):
        return svc.plan(
            user or self.admin,
            self.task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload=payload or {"description": "new"},
        )


@override_settings(PLUGINS_CONFIG={"netbox_planning": {"require_approval": True, "allow_self_approval": False}})
class ApprovedDateTest(Base):
    """1.1: the date an approver saw cannot move with the task's due date afterwards."""

    def setUp(self):
        super().setUp()
        self.grant(PlannedChange, ["view", "approve"], user=self.approver)
        self.grant(Board, ["view"], user=self.approver)  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"], user=self.approver)
        self.grant(Site, ["view"], user=self.approver)

    def test_an_open_change_follows_the_task_until_approved(self):
        change = self.plan()
        Task.objects.filter(pk=self.task.pk).update(due_date=DUE + datetime.timedelta(days=5))
        change.refresh_from_db()
        self.assertIsNone(change.planned_for)
        self.assertEqual(change.effective_date, DUE + datetime.timedelta(days=5))

    def test_approval_freezes_the_inherited_date(self):
        change = svc.approve(self.approver, self.plan())
        self.assertEqual(change.planned_for, DUE)
        self.task.due_date = DUE + datetime.timedelta(days=30)
        self.task.full_clean()
        self.task.save()
        change.refresh_from_db()
        self.assertEqual((change.state, change.effective_date), (S.APPROVED, DUE))

    def test_rest_patch_and_bulk_edit_of_the_task_keep_the_approved_date(self):
        change = svc.approve(self.approver, self.plan())
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view", "change"])
        url = reverse(f"{API}:task-detail", args=[self.task.pk])
        response = api_client(self.user).patch(url, {"due_date": "2030-03-01"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(
            reverse("plugins:netbox_planning:task_bulk_edit"),
            {"pk": [self.task.pk], "due_date": "2030-04-01", "_apply": True},
        )
        self.assertIn(response.status_code, (200, 302))
        self.task.refresh_from_db()
        self.assertEqual(self.task.due_date, datetime.date(2030, 4, 1))
        change.refresh_from_db()
        self.assertEqual((change.state, change.effective_date), (S.APPROVED, DUE))

    def test_an_undated_approval_stays_undated(self):
        Task.objects.filter(pk=self.task.pk).update(due_date=None)
        self.task.refresh_from_db()
        change = svc.approve(self.approver, self.plan())
        self.assertIsNone(change.planned_for)

    def test_failed_retry_keeps_the_approved_date(self):
        change = svc.approve(self.approver, self.plan())
        PlannedChange.objects.filter(pk=change.pk).update(state=S.FAILED, failure="x")
        Task.objects.filter(pk=self.task.pk).update(due_date=DUE + datetime.timedelta(days=9))
        self.grant(PlannedChange, ["view", "change"])
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(Site, ["view", "change"])
        change = svc.apply(self.user, PlannedChange.objects.get(pk=change.pk), confirm=True)
        self.assertEqual((change.state, change.effective_date), (S.APPLIED, DUE))

    def test_migration_keeps_the_dates_of_earlier_decisions(self):
        from importlib import import_module
        from types import SimpleNamespace

        from django.apps import apps
        from django.db import connection

        migration = import_module("netbox_planning.migrations.0007_planned_change_history")
        approved, applied, open_, cancelled = (self.plan(description=d) for d in ("a", "b", "c", "d"))
        PlannedChange.objects.filter(pk=approved.pk).update(state=S.APPROVED, approved_at="2030-01-01T00:00Z")
        PlannedChange.objects.filter(pk=applied.pk).update(state=S.APPLIED)
        PlannedChange.objects.filter(pk=cancelled.pk).update(state=S.CANCELLED)
        migration.keep_decided_dates(apps, SimpleNamespace(connection=connection))
        dates = dict(PlannedChange.objects.values_list("pk", "planned_for"))
        self.assertEqual([dates[c.pk] for c in (approved, applied, cancelled)], [DUE, DUE, DUE])
        self.assertIsNone(dates[open_.pk])

    def test_apply_without_approval_records_the_date(self):
        self.grant(PlannedChange, ["view", "change"])
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(Site, ["view", "change"])
        with override_settings(PLUGINS_CONFIG={"netbox_planning": {"require_approval": False}}):
            change = svc.apply(self.user, self.plan(), confirm=True)
        Task.objects.filter(pk=self.task.pk).update(due_date=DUE + datetime.timedelta(days=9))
        change.refresh_from_db()
        self.assertEqual((change.state, change.effective_date), (S.APPLIED, DUE))


class HistoryRetentionTest(Base):
    """1.2: applied, cancelled and approved changes survive any deletion of their task or board."""

    def setUp(self):
        super().setUp()
        self.applied = self.plan()
        PlannedChange.objects.filter(pk=self.applied.pk).update(state=S.APPLIED)

    def test_task_and_board_deletion_is_refused(self):
        with self.assertRaises(ProtectedError):
            Task.objects.get(pk=self.task.pk).delete()
        with self.assertRaises(ProtectedError):
            Board.objects.get(pk=self.board.pk).delete()
        self.assertTrue(PlannedChange.objects.filter(pk=self.applied.pk).exists())

    def test_cancelled_and_approved_changes_are_kept_too(self):
        for state in (S.CANCELLED, S.APPROVED):
            PlannedChange.objects.filter(pk=self.applied.pk).update(state=state)
            with self.assertRaises(ProtectedError):
                Task.objects.get(pk=self.task.pk).delete()

    def test_unfinished_work_can_still_be_deleted(self):
        PlannedChange.objects.filter(pk=self.applied.pk).update(state=S.FAILED)
        other = self.plan(description="other")
        Task.objects.get(pk=self.task.pk).delete()
        self.assertFalse(PlannedChange.objects.filter(pk__in=[self.applied.pk, other.pk]).exists())

    def test_rest_ui_and_bulk_deletion_are_refused(self):
        self.grant(Task, ["view", "delete"])
        self.grant(Board, ["view", "delete"])
        self.grant(PlannedChange, ["view"])
        self.grant(Site, ["view"])
        response = api_client(self.user).delete(reverse(f"{API}:task-detail", args=[self.task.pk]))
        self.assertEqual(response.status_code, 409, response.content)
        response = api_client(self.user).delete(reverse(f"{API}:board-detail", args=[self.board.pk]))
        self.assertEqual(response.status_code, 409, response.content)
        self.client.post(reverse("plugins:netbox_planning:task_delete", args=[self.task.pk]), {"confirm": True})
        self.client.post(
            reverse("plugins:netbox_planning:task_bulk_delete"),
            {"pk": [self.task.pk], "confirm": True, "_confirm": True},
        )
        self.client.post(
            reverse("plugins:netbox_planning:board_bulk_delete"),
            {"pk": [self.board.pk], "confirm": True, "_confirm": True},
        )
        self.assertTrue(Task.objects.filter(pk=self.task.pk).exists())
        self.assertTrue(PlannedChange.objects.filter(pk=self.applied.pk).exists())


@override_settings(PLUGINS_CONFIG={"netbox_planning": {"require_approval": False}}, EXEMPT_VIEW_PERMISSIONS=[])
class AppliedCreateVisibilityTest(Base):
    """1.3: an applied create is visible only to users who may view the created object."""

    def setUp(self):
        super().setUp()
        change = svc.plan(
            self.admin, self.task, object_type="dcim.site", payload={"name": "RV Created", "slug": "rv-created"}
        )
        self.pending = svc.plan(
            self.admin, self.task, object_type="dcim.site", payload={"name": "RV Later", "slug": "rv-later"}
        )
        self.applied = svc.apply(self.admin, change, confirm=True)
        self.created = Site.objects.get(slug="rv-created")
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(PlannedChange, ["view"])
        self.grant(Site, ["view"], {"slug": "rv-site"})  # not the created site

    def visible(self):
        return set(PlannedChange.objects.restrict(self.user, "view").values_list("pk", flat=True))

    def test_hidden_created_object_hides_the_applied_change(self):
        self.assertEqual(self.applied.created_object_id, self.created.pk)
        self.assertEqual(self.visible(), {self.pending.pk})
        self.grant(Site, ["view"], {"slug": "rv-created"})
        self.assertEqual(self.visible(), {self.pending.pk, self.applied.pk})

    def test_rest_graphql_and_detail_page_do_not_disclose_it(self):
        client = api_client(self.user)
        rows = client.get(reverse(f"{API}:plannedchange-list")).json()["results"]
        self.assertEqual([r["id"] for r in rows], [self.pending.pk])
        response = client.get(reverse(f"{API}:plannedchange-detail", args=[self.applied.pk]))
        self.assertEqual(response.status_code, 404)
        query = "{ planning_planned_change_list { id payload created_object_id } }"
        response = client.post(reverse("graphql"), {"query": query}, format="json")
        self.assertNotIn("RV Created", response.content.decode())
        self.assertNotIn(
            str(self.applied.pk), [r["id"] for r in response.json()["data"]["planning_planned_change_list"]]
        )
        response = self.client.get(reverse("plugins:netbox_planning:plannedchange", args=[self.applied.pk]))
        self.assertEqual(response.status_code, 404)

    def test_a_deleted_created_object_leaves_the_change_as_history(self):
        Site.objects.filter(pk=self.created.pk).delete()
        self.assertEqual(self.visible(), {self.pending.pk, self.applied.pk})


class BoardRelationshipTest(Base):
    """1.4: statuses and milestones referenced by tasks stay on the tasks' board."""

    def test_status_with_tasks_cannot_become_a_template_or_move(self):
        status = self.statuses["To do"]
        other = Board.objects.create(name="Other", slug="other")
        for board in (None, other):
            status.board = board
            with self.assertRaises(ValidationError) as ctx:
                status.full_clean()
            self.assertIn("board", ctx.exception.message_dict)
            status.refresh_from_db()

    def test_status_without_tasks_may_become_a_template(self):
        status = self.statuses["Backlog"]
        status.board = None
        status.full_clean()

    def test_rest_patch_of_status_to_template_is_refused(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(TaskStatus, ["view", "change"])
        url = reverse(f"{API}:taskstatus-detail", args=[self.statuses["To do"].pk])
        response = api_client(self.user).patch(url, {"board": None}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(TaskStatus.objects.get(pk=self.statuses["To do"].pk).board_id, self.board.pk)

    def test_milestone_with_tasks_cannot_move(self):
        milestone = Milestone.objects.create(board=self.board, name="M1")
        Task.objects.filter(pk=self.task.pk).update(milestone=milestone)
        milestone.board = Board.objects.create(name="Other", slug="other")
        with self.assertRaises(ValidationError) as ctx:
            milestone.full_clean()
        self.assertIn("board", ctx.exception.message_dict)
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Milestone, ["view", "change"])
        url = reverse(f"{API}:milestone-detail", args=[Milestone.objects.get(pk=milestone.pk).pk])
        response = api_client(self.user).patch(url, {"board": milestone.board.pk}, format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_milestone_without_tasks_may_move(self):
        milestone = Milestone.objects.create(board=self.board, name="M2")
        milestone.board = Board.objects.create(name="Other", slug="other")
        milestone.full_clean()


class ScheduleOrderTest(Base):
    """1.5: a task cannot be due before it starts; equal, overnight and multi-day schedules stay valid."""

    def schedule(self, start_date, start_time, due_date, due_time):
        task = Task(board=self.board, status=self.statuses["To do"], title="Timed")
        task.start_date, task.start_time, task.due_date, task.due_time = start_date, start_time, due_date, due_time
        task.full_clean()

    def test_same_day_due_time_before_start_time_is_refused(self):
        day = datetime.date(2030, 1, 1)
        with self.assertRaises(ValidationError) as ctx:
            self.schedule(day, datetime.time(14), day, datetime.time(9))
        self.assertIn("due_time", ctx.exception.message_dict)

    def test_valid_schedules(self):
        day, next_day = datetime.date(2030, 1, 1), datetime.date(2030, 1, 2)
        self.schedule(day, datetime.time(9), day, datetime.time(9))  # zero length
        self.schedule(day, datetime.time(22), next_day, datetime.time(2))  # overnight
        self.schedule(day, datetime.time(14), day, None)  # date-only due
        self.schedule(day, None, day, datetime.time(9))  # date-only start
        self.schedule(None, None, day, datetime.time(9))  # due only

    def test_calendar_patch_with_reversed_times_is_refused(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view", "change"])
        url = reverse(f"{API}:task-detail", args=[self.task.pk])
        body = {"start_date": "2030-01-10", "start_time": "15:00", "due_time": "10:00"}
        response = api_client(self.user).patch(url, body, format="json")
        self.assertEqual(response.status_code, 400, response.content)


class StatusGroupTest(Base):
    """1.6: a column in use cannot switch between open and closed, or between completed and cancelled."""

    def change_group(self, status, group):
        status.group = group
        status.full_clean()

    def test_open_column_with_tasks_cannot_close(self):
        status = self.statuses["To do"]
        with self.assertRaises(ValidationError) as ctx:
            self.change_group(status, G.COMPLETED)
        self.assertIn("group", ctx.exception.message_dict)

    def test_closed_column_with_tasks_cannot_reopen_or_switch_outcome(self):
        done = self.statuses["Done"]
        Task.objects.create(board=self.board, title="Closed", status=done)
        for group in (G.STARTED, G.CANCELLED):
            done.refresh_from_db()
            with self.assertRaises(ValidationError):
                self.change_group(done, group)

    def test_harmless_changes_are_allowed(self):
        status = self.statuses["To do"]
        status.name, status.color = "Ready", "00ff00"
        self.change_group(status, G.STARTED)  # open to open
        self.change_group(self.statuses["Done"], G.CANCELLED)  # no tasks in it

    def test_rest_patch_is_refused(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(TaskStatus, ["view", "change"])
        url = reverse(f"{API}:taskstatus-detail", args=[self.statuses["To do"].pk])
        response = api_client(self.user).patch(url, {"group": "completed"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)


class OverlapBoundaryTest(Base):
    """1.7: zero-length windows, windows ending at midnight and ETR before the start."""

    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()

    def window(self, name, start, end=None, **kw):
        window = MaintenanceWindow.objects.create(
            name=name, kind=kw.pop("kind", "maintenance"), status="confirmed", starts_at=start, ends_at=end, **kw
        )
        MaintenanceImpact.objects.create(window=window, object=self.site)
        return window

    def test_zero_length_window_conflicts_with_a_window_starting_at_the_same_instant(self):
        instant = datetime.datetime(2030, 1, 5, 10, tzinfo=UTC)
        zero = self.window("Zero", instant, instant)
        self.window("Same start", instant, instant + datetime.timedelta(hours=2))
        self.window("Ends there", instant - datetime.timedelta(hours=1), instant)
        found = [c.other.name for c in conflicts.window_conflicts(self.user, [zero])[zero.pk]]
        self.assertEqual(found, ["Same start"])

    @override_settings(TIME_ZONE="UTC")
    def test_window_ending_at_midnight_does_not_cover_the_next_day(self):
        evening = datetime.datetime(2030, 1, 9, 20, tzinfo=UTC)
        freeze = self.window("Freeze", evening, datetime.datetime(2030, 1, 10, 0, tzinfo=UTC), change_freeze=True)
        change = self.plan()  # effective date 2030-01-10, the day after both windows
        types = {c["type"] for c in svc.checks(self.admin, [change])[change.pk]["conflicts"]}
        self.assertNotIn("freeze", types)  # already right: the window query is half-open
        Task.objects.filter(pk=self.task.pk).update(maintenance_window=freeze)
        change = PlannedChange.objects.get(pk=change.pk)
        types = {c["type"] for c in svc.checks(self.admin, [change])[change.pk]["conflicts"]}
        self.assertIn("outside_window", types)  # the task's own window ended at midnight

    def test_etr_before_start_is_refused(self):
        start = datetime.datetime(2030, 1, 5, 10, tzinfo=UTC)
        window = MaintenanceWindow(
            name="Outage", kind="outage", status="investigating", starts_at=start, etr=start - datetime.timedelta(1)
        )
        with self.assertRaises(ValidationError) as ctx:
            window.full_clean()
        self.assertIn("etr", ctx.exception.message_dict)


class MyWorkQueryShapeTest(Base):
    """
    Performance review: "My work" used LEFT JOIN + DISTINCT wrapped in pk__in, which PostgreSQL re-ran per row under
    stale statistics (0.64 s -> 0.045 s at 2 000 tasks, 15.6 s -> 1.2 s at 10 000, measured on an isolated cluster).
    The rule is now EXISTS: same rows, no duplicates, no DISTINCT.
    """

    def test_same_rows_without_distinct(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from users.models import Group

        from netbox_planning.services import my_work

        team = Group.objects.create(name="RV team")
        self.user.groups.add(team)
        other = User.objects.create_user(username="rv-other")
        todo = self.statuses["To do"]

        def task(title, assignees=(), team_id=None):
            t = Task.objects.create(board=self.board, status=todo, title=title, team_id=team_id, due_date=DUE)
            t.assignees.set(assignees)
            return t

        mine = task("Mine with a colleague", [self.user, other])
        queued = task("Queued on my team", team_id=team.pk)
        task("Taken by a colleague", [other], team_id=team.pk)
        task("Someone else's", [other])
        queryset = Task.objects.for_user(self.user)
        self.assertNotIn("DISTINCT", str(queryset.query))
        self.assertEqual(sorted(queryset.values_list("pk", flat=True)), sorted([mine.pk, queued.pk]))
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        with CaptureQueriesContext(connection) as captured:
            work = my_work.collect(self.user, "mine")
            tasks, total = my_work.overdue_page(self.user)
        self.assertEqual(work.total, 2)
        self.assertEqual(total, 0)
        # NetBox's own permission lookup uses DISTINCT ON; only the plugin's task queries must not.
        task_sql = [q["sql"] for q in captured.captured_queries if '"netbox_planning_task"' in q["sql"]]
        self.assertTrue(task_sql)
        self.assertFalse([sql for sql in task_sql if "DISTINCT" in sql])
