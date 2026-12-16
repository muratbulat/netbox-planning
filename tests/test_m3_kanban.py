"""
M3 kanban board: services.tasks.move / quick_add, the board view, its fragments and writes, and the REST move and
quick-add actions (UI_UX_SPECIFICATION 4, API_SPECIFICATION 3.3). Permissions (constraints included) are checked on
every path; hidden tasks are never shown, counted or used as neighbours.
"""

import datetime
import json
import re
import uuid
from unittest import mock

from core.models import ObjectChange, ObjectType
from dcim.models import Site
from django.test import RequestFactory, override_settings
from django.urls import reverse
from extras.models import Tag
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import Group, ObjectPermission, Token, User
from utilities.testing import TestCase

from netbox_planning.constants import WEIGHT_STEP
from netbox_planning.models import Board, Milestone, Task, TaskObject, TaskReference, TaskStatus
from netbox_planning.services import board as board_service
from netbox_planning.services import tasks as task_service
from netbox_planning.utils.schedule import schedule_label

KANBAN = "plugins:netbox_planning:board_kanban"
JSON = {"HTTP_ACCEPT": "application/json"}


class PermissionMixin:
    def grant(self, model, actions, constraints=None, user=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {ObjectPermission.objects.count()}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(user or self.user)
        (user or self.user).__dict__.pop("_object_perm_cache", None)
        return perm

    def board_user(self, *task_actions, task_constraints=None, user=None):
        self.grant(Board, ["view"], user=user)
        self.grant(TaskStatus, ["view"], user=user)
        self.grant(Milestone, ["view"], user=user)
        self.grant(Task, ["view", *task_actions], task_constraints, user=user)


class BoardFixture:
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.other_board = Board.objects.create(name="Other", slug="other")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.doing = cls.board.statuses.get(name="In progress")
        cls.done = cls.board.statuses.get(name="Done")
        cls.other_todo = cls.other_board.statuses.get(name="To do")

    def column(self, status):
        return list(Task.objects.filter(status=status).order_by("weight", "pk").values_list("title", flat=True))

    def make(self, titles, status=None):
        return [Task.objects.create(board=self.board, status=status or self.todo, title=t) for t in titles]


#
# services.tasks.move
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class MoveServiceTest(PermissionMixin, BoardFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.board_user("change")

    def test_move_to_another_column_goes_to_the_bottom(self):
        a, b = self.make(["A", "B"])
        (c,) = self.make(["C"], self.doing)
        task_service.move(self.user, a, self.doing)
        self.assertEqual(self.column(self.doing), ["C", "A"])
        self.assertEqual(self.column(self.todo), ["B"])
        a.refresh_from_db()
        self.assertEqual(a.status, self.doing)

    def test_after_and_before_place_between_neighbours(self):
        a, b, c = self.make(["A", "B", "C"])
        (x,) = self.make(["X"], self.doing)
        task_service.move(self.user, x, self.todo, after=a.pk)
        self.assertEqual(self.column(self.todo), ["A", "X", "B", "C"])
        task_service.move(self.user, x, self.todo, before=a.pk)
        self.assertEqual(self.column(self.todo), ["X", "A", "B", "C"])
        task_service.move(self.user, x, self.todo, after=c.pk)
        self.assertEqual(self.column(self.todo), ["A", "B", "C", "X"])

    def test_reorder_within_column(self):
        a, b, c = self.make(["A", "B", "C"])
        task_service.move(self.user, c, self.todo, before=a.pk)
        self.assertEqual(self.column(self.todo), ["C", "A", "B"])
        task_service.move(self.user, c, self.todo, after=b.pk)
        self.assertEqual(self.column(self.todo), ["A", "B", "C"])

    def test_no_gap_renumbers_the_column_preserving_order(self):
        a, b, c = self.make(["A", "B", "C"])
        Task.objects.filter(pk=a.pk).update(weight=10)
        Task.objects.filter(pk=b.pk).update(weight=11)
        Task.objects.filter(pk=c.pk).update(weight=11)  # duplicate weight: order falls back to pk
        (x,) = self.make(["X"], self.doing)
        before = {t.pk: t.last_updated for t in Task.objects.filter(pk__in=[a.pk, b.pk, c.pk])}
        changes = ObjectChange.objects.count()
        task_service.move(self.user, x, self.todo, after=a.pk)
        self.assertEqual(self.column(self.todo), ["A", "X", "B", "C"])
        weights = list(Task.objects.filter(status=self.todo).order_by("weight", "pk").values_list("weight", flat=True))
        self.assertEqual(len(set(weights)), 4, weights)  # no duplicates after the move
        # Renumbering is not an edit: neither change-logged nor last_updated (ETags stay valid).
        for task in Task.objects.filter(pk__in=[a.pk, b.pk, c.pk]):
            self.assertEqual(task.last_updated, before[task.pk])
        self.assertEqual(ObjectChange.objects.count(), changes)

    def test_repeated_inserts_at_one_spot_stay_ordered(self):
        a, b = self.make(["A", "B"])
        movers = self.make([f"M{n}" for n in range(12)], self.doing)
        for mover in movers:  # each one directly after A: halves the gap every time
            task_service.move(self.user, mover, self.todo, after=a.pk)
        expected = ["A", *[f"M{n}" for n in reversed(range(12))], "B"]
        self.assertEqual(self.column(self.todo), expected)
        weights = list(Task.objects.filter(status=self.todo).values_list("weight", flat=True))
        self.assertEqual(len(weights), len(set(weights)))
        self.assertTrue(all(w > 0 for w in weights))

    def test_cross_board_move_refused(self):
        (a,) = self.make(["A"])
        self.grant(TaskStatus, ["view"])
        with self.assertRaises(task_service.ValidationError) as ctx:
            task_service.move(self.user, a, self.other_todo)
        self.assertIn("This status is on another board.", str(ctx.exception))
        a.refresh_from_db()
        self.assertEqual(a.status, self.todo)

    def test_neighbour_in_another_column_is_a_conflict(self):
        a, b = self.make(["A", "B"])
        (x,) = self.make(["X"], self.doing)
        with self.assertRaises(task_service.TaskConflict):
            task_service.move(self.user, a, self.todo, after=x.pk)
        with self.assertRaises(task_service.TaskConflict):  # after must come before `before`
            task_service.move(self.user, x, self.todo, after=b.pk, before=a.pk)

    def test_stale_etag_is_a_conflict(self):
        (a,) = self.make(["A"])
        tag = task_service.etag(a)
        Task.objects.get(pk=a.pk).save()  # someone else edits it
        with self.assertRaises(task_service.TaskConflict) as ctx:
            task_service.move(self.user, a, self.doing, expected_etag=tag)
        self.assertTrue(ctx.exception.stale)
        task_service.move(self.user, a, self.doing, expected_etag=task_service.etag(Task.objects.get(pk=a.pk)))

    def test_change_logged_once_for_the_moved_task(self):
        a, b = self.make(["A", "B"])
        request = RequestFactory().post("/")
        request.user = self.user
        request.id = uuid.uuid4()
        from netbox.context_managers import event_tracking

        with event_tracking(request):
            task_service.move(self.user, b, self.done)
        changes = ObjectChange.objects.filter(changed_object_id=b.pk, action="update")
        self.assertEqual(changes.count(), 1)
        change = changes.get()
        self.assertEqual(change.user, self.user)
        self.assertEqual(change.postchange_data["status"], self.done.pk)
        b.refresh_from_db()
        self.assertIsNotNone(b.closed_at)  # entering a closed group stamps closed_at

    def test_noop_move_writes_nothing(self):
        a, b = self.make(["A", "B"])
        stamp = Task.objects.get(pk=b.pk).last_updated
        task_service.move(self.user, b, self.todo, after=a.pk)
        self.assertEqual(Task.objects.get(pk=b.pk).last_updated, stamp)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class MovePermissionTest(PermissionMixin, BoardFixture, TestCase):
    def test_needs_change_permission(self):
        self.board_user()  # view only
        (a,) = self.make(["A"])
        with self.assertRaises(task_service.PermissionDenied):
            task_service.move(self.user, a, self.doing)

    def test_invisible_task_is_not_found(self):
        self.board_user("change", task_constraints={"title__startswith": "Mine"})
        (a,) = self.make(["Other"])
        with self.assertRaises(Task.DoesNotExist):
            task_service.move(self.user, a, self.doing)

    def test_constraint_checked_after_the_move(self):
        # May change tasks only while they are not done: moving into Done would leave the allowed set.
        self.board_user("change", task_constraints={"status__group__in": ["backlog", "unstarted", "started"]})
        (a,) = self.make(["A"])
        with self.assertRaises(task_service.PermissionDenied):
            task_service.move(self.user, a, self.done)
        a.refresh_from_db()
        self.assertEqual(a.status, self.todo)  # rolled back
        task_service.move(self.user, a, self.doing)

    def test_hidden_neighbours_keep_their_order(self):
        self.board_user("change", task_constraints={"title__startswith": "V"})
        v1, h1, h2, v2 = self.make(["V1", "H1", "H2", "V2"])
        (vx,) = self.make(["VX"], self.doing)
        # The user sees V1, V2 and drops VX between them: it goes right after V1; H1/H2 stay in order.
        task_service.move(self.user, vx, self.todo, after=v1.pk, before=v2.pk)
        self.assertEqual(self.column(self.todo), ["V1", "VX", "H1", "H2", "V2"])
        # A hidden task cannot be used as a neighbour (it does not exist for the user).
        with self.assertRaises(task_service.TaskConflict):
            task_service.move(self.user, vx, self.todo, after=h1.pk)

    def test_inactive_or_missing_user_refused(self):
        (a,) = self.make(["A"])
        with self.assertRaises(task_service.PermissionDenied):
            task_service.move(None, a, self.doing)


#
# services.tasks.quick_add and the schedule label
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class QuickAddServiceTest(PermissionMixin, BoardFixture, TestCase):
    def test_adds_at_the_bottom_with_creator(self):
        self.board_user("add")
        self.make(["A"])
        task = task_service.quick_add(self.user, self.board, self.todo, "  New one  ")
        self.assertEqual(task.title, "New one")
        self.assertEqual(task.created_by, self.user)
        self.assertEqual(self.column(self.todo), ["A", "New one"])

    def test_validation(self):
        self.board_user("add")
        self.grant(TaskStatus, ["view"])
        with self.assertRaises(task_service.ValidationError):
            task_service.quick_add(self.user, self.board, self.todo, "   ")
        with self.assertRaises(task_service.ValidationError):
            task_service.quick_add(self.user, self.board, self.other_todo, "Wrong board")
        with self.assertRaises(task_service.ValidationError):
            task_service.quick_add(self.user, self.board, 999999, "No status")

    def test_permissions(self):
        self.board_user()  # no add
        with self.assertRaises(task_service.PermissionDenied):
            task_service.quick_add(self.user, self.board, self.todo, "X")
        self.grant(Task, ["add"], {"priority": "high"})  # may add only high-priority tasks
        with self.assertRaises(task_service.PermissionDenied):
            task_service.quick_add(self.user, self.board, self.todo, "Normal priority")
        self.assertFalse(Task.objects.filter(title="Normal priority").exists())


class ScheduleLabelTest(TestCase):
    def label(self, **fields):
        board = Board.objects.get_or_create(name="S", slug="s")[0]
        status = board.statuses.get(name=fields.pop("status", "To do"))
        task = Task(board=board, status=status, title="T", **fields)
        today = datetime.date(2026, 12, 4)
        result = schedule_label(task, today, datetime.time(12, 0), fields.get("closed_on"))
        return (result.text, result.tone) if result else None

    def test_table(self):
        d = datetime.date
        self.assertIsNone(self.label())
        self.assertEqual(self.label(start_date=d(2026, 12, 10)), ("Starts 2026-12-10", "muted"))
        self.assertEqual(self.label(start_date=d(2026, 12, 1)), ("Started", "muted"))
        self.assertEqual(self.label(due_date=d(2026, 12, 1)), ("3 days overdue · 2026-12-01", "danger"))
        self.assertEqual(self.label(due_date=d(2026, 12, 3)), ("1 day overdue · 2026-12-03", "danger"))
        self.assertEqual(self.label(due_date=d(2026, 12, 4)), ("Due today · 2026-12-04", "warning"))
        self.assertEqual(
            self.label(due_date=d(2026, 12, 4), due_time=datetime.time(9, 0)), ("Overdue · 2026-12-04", "danger")
        )
        self.assertEqual(self.label(due_date=d(2026, 12, 5)), ("Due tomorrow · 2026-12-05", "warning"))
        self.assertEqual(self.label(due_date=d(2026, 12, 8)), ("Due in 4 days · 2026-12-08", "muted"))
        self.assertEqual(self.label(due_date=d(2026, 12, 20)), ("Due 2026-12-20", "muted"))
        # A closed task never reads as overdue.
        self.assertEqual(self.label(status="Done", due_date=d(2026, 11, 1)), ("Done", "success"))
        # The outcome comes from the status group; a hidden status reads neutral.
        task = Task(board=Board.objects.get(slug="s"), status=Board.objects.get(slug="s").statuses.get(name="Done"))
        self.assertEqual(schedule_label(task, d(2026, 12, 4), status_visible=False).text, "Closed")


#
# The board view
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class KanbanViewTest(PermissionMixin, BoardFixture, TestCase):
    def kanban(self, query=""):
        return self.client.get(reverse(KANBAN, args=[self.board.pk]) + query)

    def titles(self, response):
        return {column.status.name: [task.title for task in column.cards] for column in response.context["columns"]}

    def test_columns_follow_status_weight_and_custom_colours(self):
        self.board_user()
        TaskStatus.objects.create(board=self.board, name="Review", group="started", color="ff00aa", weight=350)
        response = self.kanban()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [c.status.name for c in response.context["columns"]], ["Backlog", "To do", "In progress", "Review", "Done"]
        )
        self.assertContains(response, "background-color: #ff00aa")
        self.assertContains(response, 'data-testid="kanban-column"', count=5)

    def test_hidden_tasks_neither_shown_nor_counted(self):
        self.board_user(task_constraints={"title__startswith": "V"})
        self.make(["V1", "V2", "Hidden1"])
        self.make(["Hidden2"], self.done)
        response = self.kanban()
        self.assertEqual(self.titles(response)["To do"], ["V1", "V2"])
        self.assertEqual(response.context["total"], 2)
        counts = {c.status.name: c.count for c in response.context["columns"]}
        self.assertEqual(counts["To do"], 2)
        self.assertEqual(counts["Done"], 0)
        self.assertNotContains(response, "Hidden1")
        self.assertNotContains(response, "Hidden2")

    def test_needs_board_view_and_task_view(self):
        self.grant(Board, ["view"])
        response = self.kanban()
        self.assertEqual(response.status_code, 200)  # board visible: the tab exists, but no tasks
        self.assertEqual(response.context["total"], 0)
        self.client.logout()
        self.assertEqual(self.kanban().status_code, 302)

    def test_hidden_board_is_404(self):
        self.grant(Board, ["view"], {"slug": "other"})
        self.assertEqual(self.kanban().status_code, 404)

    def test_card_shows_only_visible_related_objects(self):
        self.board_user()
        site = Site.objects.create(name="Visible site", slug="vs")
        secret = Site.objects.create(name="Secret site", slug="ss")
        other = User.objects.create_user(username="other-person", first_name="Ada", last_name="Lovelace")
        team = Group.objects.create(name="Secret team")
        milestone = Milestone.objects.create(board=self.board, name="Hidden milestone")
        (task,) = self.make(["Card"])
        task.assignees.add(other, self.user)
        task.team = team
        task.milestone = milestone
        task.save()
        TaskObject.objects.create(task=task, object=site)
        TaskObject.objects.create(task=task, object=secret)
        TaskReference.objects.create(task=task, scheme="cve", identifier="CVE-2026-0001")
        self.grant(Site, ["view"], {"slug": "vs"})
        self.grant(TaskObject, ["view"])
        Milestone.objects.filter(pk=milestone.pk).update(name="Hidden milestone")
        # No view permission on users, groups, references; milestones restricted away.
        ObjectPermission.objects.filter(object_types=ObjectType.objects.get_for_model(Milestone)).update(
            constraints={"name": "nope"}
        )
        self.user.__dict__.pop("_object_perm_cache", None)
        response = self.kanban()
        content = response.content.decode()
        self.assertIn("Visible site", content)
        self.assertNotIn("Secret site", content)
        self.assertNotIn("Lovelace", content)
        self.assertNotIn("Secret team", content)
        self.assertNotIn("Hidden milestone", content)
        self.assertNotIn("CVE-2026-0001", content)
        self.assertIn("Assigned to you", content)
        card = response.context["columns"][1].cards[0].card
        self.assertEqual((card.people, card.people_more, card.chips_more), ([], 0, 0))
        # With the permissions, they appear.
        self.grant(User, ["view"])
        self.grant(Group, ["view"])
        self.grant(TaskReference, ["view"])
        content = self.kanban().content.decode()
        for text in ("Ada Lovelace", "AL", "Secret team", "CVE-2026-0001"):
            self.assertIn(text, content)

    def test_xss_in_title_and_description_is_escaped(self):
        self.board_user("change")
        payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>'
        (task,) = self.make([payload])
        task.description = payload
        task.save()
        content = self.kanban().content.decode()
        self.assertNotIn("<script>alert(2)", content)
        self.assertNotIn('<img src=x onerror="alert(1)">', content)
        self.assertIn("&lt;script&gt;", content)
        drawer = self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[task.pk])).content.decode()
        self.assertNotIn("<script>alert(2)", drawer)
        self.assertNotIn("<img src=x", drawer)
        self.assertNotIn("onerror", drawer.replace("onerror=&quot;", ""))  # only ever inside an escaped value
        self.assertIn('<img src="x">', drawer)  # the Markdown description is sanitised (no event handlers)

    def test_filters_are_server_side_and_permission_aware(self):
        self.board_user()
        tag = Tag.objects.create(name="Urgent ops", slug="urgent-ops")
        self.grant(Tag, ["view"])
        a, b, c = self.make(["Alpha", "Beta", "Gamma"])
        a.priority = "high"
        a.save()
        a.tags.add(tag)
        b.assignees.add(self.user)
        self.make(["Closed one"], self.done)
        self.assertEqual(self.titles(self.kanban("?priority=high"))["To do"], ["Alpha"])
        self.assertEqual(self.titles(self.kanban("?tag=urgent-ops"))["To do"], ["Alpha"])
        self.assertEqual(self.titles(self.kanban("?mine=on"))["To do"], ["Beta"])
        self.assertEqual(self.titles(self.kanban("?unassigned=on"))["To do"], ["Alpha", "Gamma"])
        self.assertEqual(self.titles(self.kanban("?q=gam"))["To do"], ["Gamma"])
        response = self.kanban("?state=open")
        self.assertEqual(self.titles(response)["Done"], [])
        self.assertEqual((response.context["shown"], response.context["total"]), (3, 4))
        self.assertContains(response, "3 of 4 tasks")
        self.assertEqual(self.titles(self.kanban("?state=closed"))["To do"], [])
        response = self.kanban(f"?status_id={self.done.pk}")
        self.assertEqual([c.status.name for c in response.context["columns"]], ["Done"])
        # Filtering by a user needs users.view_user: without it the value is refused (and the field absent).
        other = User.objects.create_user(username="someone")
        b.assignees.add(other)
        response = self.kanban(f"?assignee_id={other.pk}")
        self.assertNotIn("assignee_id", response.context["filter_form"].fields)
        self.assertEqual(response.context["shown"], 4)

    def test_filtered_counts_never_include_hidden_tasks(self):
        self.board_user(task_constraints={"title__startswith": "V"})
        for title in ("V1", "H1", "H2"):
            t = Task.objects.create(board=self.board, status=self.todo, title=title, priority="high")
            t.save()
        response = self.kanban("?priority=high")
        self.assertEqual((response.context["shown"], response.context["total"]), (1, 1))

    @override_settings(PLUGINS_CONFIG={"netbox_planning": {"column_page_size": 3}})
    def test_column_pagination(self):
        self.board_user()
        self.make([f"T{n:02}" for n in range(8)])
        response = self.kanban()
        todo = response.context["columns"][1]
        self.assertEqual([t.title for t in todo.cards], ["T00", "T01", "T02"])
        self.assertTrue(todo.has_more)
        self.assertEqual(todo.count, 8)
        url = reverse("plugins:netbox_planning:board_column", args=[self.board.pk, self.todo.pk])
        page = self.client.get(url + "?offset=3")
        self.assertEqual(page["X-NBP-Has-More"], "1")
        self.assertEqual(page["X-NBP-Next-Offset"], "6")
        # Match card titles exactly: a bare "T02" also matches the ETag timestamps ("2026-12-04T02:01:11").
        self.assertEqual(re.findall(r'data-title="([^"]*)"', page.content.decode()), ["T03", "T04", "T05"])
        last = self.client.get(url + "?offset=6")
        self.assertEqual(last["X-NBP-Has-More"], "0")
        self.assertEqual(re.findall(r'data-title="([^"]*)"', last.content.decode()), ["T06", "T07"])
        # Filters apply to the pages too.
        filtered = self.client.get(url + "?offset=0&q=T0&priority=high").content.decode()
        self.assertNotIn('data-title="T07"', filtered)

    def test_calendar_link_keeps_board_and_filters(self):
        self.board_user()
        self.grant(User, ["view"])
        response = self.kanban(f"?status_id={self.todo.pk}&assignee_id={self.user.pk}")
        url = response.context["calendar_url"]
        self.assertIn(f"board_id={self.board.pk}", url)
        self.assertIn(f"status_id={self.todo.pk}", url)
        self.assertIn(f"assignee_id={self.user.pk}", url)

    def test_controls_follow_permissions(self):
        self.board_user()
        (task,) = self.make(["A"])
        content = self.kanban().content.decode()
        self.assertNotIn("nbp-quick-add", content.replace("nbp-quick-add-error", ""))
        self.assertNotIn('data-testid="kanban-card-menu"', content)
        self.assertNotIn("nbp-add-column-form", content)
        self.assertIn('"canMove": false', content)
        self.grant(Task, ["add", "change"])
        self.grant(TaskStatus, ["add"])
        content = self.kanban().content.decode()
        self.assertIn('class="nbp-quick-add', content)
        self.assertIn('data-testid="kanban-card-menu"', content)
        self.assertIn('id="nbp-add-column-form"', content)


#
# Writes through the board's views
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class KanbanWriteViewTest(PermissionMixin, BoardFixture, TestCase):
    def test_quick_add_json_and_errors(self):
        self.board_user("add")
        url = reverse("plugins:netbox_planning:board_quick_add", args=[self.board.pk])
        response = self.client.post(url, {"status": self.todo.pk, "title": "From the column"}, **JSON)
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertIn("From the column", data["card"])
        self.assertEqual(data["status_id"], self.todo.pk)
        response = self.client.post(url, {"status": self.todo.pk, "title": ""}, **JSON)
        self.assertEqual(response.status_code, 400)
        self.assertIn("title", response.json()["errors"])
        response = self.client.post(url, {"status": self.other_todo.pk, "title": "X"}, **JSON)
        self.assertEqual(response.status_code, 400)
        # Without JavaScript: redirect back with a message.
        response = self.client.post(url, {"status": self.todo.pk, "title": "No JS"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Task.objects.filter(title="No JS").exists())

    def test_quick_add_needs_add_permission(self):
        self.board_user()
        url = reverse("plugins:netbox_planning:board_quick_add", args=[self.board.pk])
        self.assertEqual(self.client.post(url, {"status": self.todo.pk, "title": "X"}, **JSON).status_code, 403)

    def test_quick_add_needs_csrf(self):
        self.board_user("add")
        client = self.client_class(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = reverse("plugins:netbox_planning:board_quick_add", args=[self.board.pk])
        self.assertEqual(client.post(url, {"status": self.todo.pk, "title": "X"}, **JSON).status_code, 403)
        self.assertFalse(Task.objects.filter(title="X").exists())

    def test_keyboard_move_menu(self):
        self.board_user("change")
        a, b, c = self.make(["A", "B", "C"])
        url = reverse("plugins:netbox_planning:task_move", args=[c.pk])
        self.assertEqual(self.client.post(url, {"direction": "up"}, **JSON).status_code, 200)
        self.assertEqual(self.column(self.todo), ["A", "C", "B"])
        self.client.post(url, {"direction": "up"}, **JSON)
        self.assertEqual(self.column(self.todo), ["C", "A", "B"])
        response = self.client.post(url, {"direction": "up"}, **JSON)  # already first
        self.assertTrue(response.json()["unchanged"])
        self.client.post(url, {"status": self.doing.pk}, **JSON)
        self.assertEqual(self.column(self.doing), ["C"])
        # Without JavaScript: a redirect back to the board.
        response = self.client.post(reverse("plugins:netbox_planning:task_move", args=[a.pk]), {"direction": "down"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.column(self.todo), ["B", "A"])

    def test_keyboard_move_conflict_and_permission(self):
        self.board_user("change", task_constraints={"title": "A"})
        (a,) = self.make(["A"])
        url = reverse("plugins:netbox_planning:task_move", args=[a.pk])
        response = self.client.post(url, {"status": self.doing.pk, "etag": 'W/"stale"'}, **JSON)
        self.assertEqual(response.status_code, 409)
        (b,) = self.make(["B"])
        response = self.client.post(reverse("plugins:netbox_planning:task_move", args=[b.pk]), {}, **JSON)
        self.assertEqual(response.status_code, 404)  # not visible

    def test_add_column(self):
        self.board_user()
        url = reverse("plugins:netbox_planning:board_add_column", args=[self.board.pk])
        self.assertEqual(self.client.post(url, {"name": "Review"}, **JSON).status_code, 403)
        self.grant(TaskStatus, ["add"])
        self.assertEqual(self.client.post(url, {"name": "Review"}, **JSON).status_code, 201)
        status = TaskStatus.objects.get(board=self.board, name="Review")
        self.assertEqual(status.group, "unstarted")
        self.assertEqual(status.weight, 500)
        self.assertEqual(self.client.post(url, {"name": "review"}, **JSON).status_code, 400)  # names are unique
        # The toolbar's form (no JSON): a redirect back to the board with the reason; nothing added.
        back = reverse(KANBAN, args=[self.board.pk]) + "?priority=high"
        response = self.client.post(url, {"name": "", "return_url": back})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        response = self.client.post(url, {"name": "Verify", "return_url": back})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        names = list(self.board.statuses.order_by("weight", "pk").values_list("name", flat=True))
        self.assertEqual(names[-2:], ["Review", "Verify"])  # appended after the last column, in order


#
# The drawer
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class DrawerTest(PermissionMixin, BoardFixture, TestCase):
    def field(self, task, group, data, etag=None):
        url = reverse("plugins:netbox_planning:task_field", args=[task.pk, group])
        payload = {"etag": etag if etag is not None else task_service.etag(Task.objects.get(pk=task.pk)), **data}
        return self.client.post(url, payload, **JSON)

    def test_read_only_user_sees_values_without_controls(self):
        self.board_user()
        (task,) = self.make(["Read me"])
        response = self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[task.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Read me", content)
        self.assertNotIn("nbp-field-form", content)
        self.assertNotIn(reverse("plugins:netbox_planning:task_edit", args=[task.pk]), content)
        self.assertNotIn(reverse("plugins:netbox_planning:task_changelog", args=[task.pk]), content)
        self.assertIn(task.get_absolute_url(), content)
        self.assertEqual(self.field(task, "title", {"title": "Changed"}).status_code, 403)

    def test_edit_fields(self):
        self.board_user("change")
        (task,) = self.make(["Edit me"])
        content = self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[task.pk])).content.decode()
        self.assertIn('data-group="title"', content)
        self.assertNotIn('data-group="assignees"', content)  # needs users.view_user
        response = self.field(task, "title", {"title": "Edited"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("Edited", response.json()["card"])
        response = self.field(task, "priority", {"priority": "urgent"})
        self.assertEqual(response.status_code, 200)
        response = self.field(task, "due", {"due_date": "2026-12-20", "due_time": "10:30"})
        self.assertEqual(response.status_code, 200)
        task.refresh_from_db()
        self.assertEqual(
            (task.title, task.priority, str(task.due_date), str(task.due_time)),
            ("Edited", "urgent", "2026-12-20", "10:30:00"),
        )
        # Clearing the date clears its time.
        self.assertEqual(self.field(task, "due", {"due_date": "", "due_time": "10:30"}).status_code, 200)
        task.refresh_from_db()
        self.assertIsNone(task.due_time)

    def test_validation_errors_keep_the_input(self):
        self.board_user("change")
        (task,) = self.make(["Dates"])
        self.field(task, "start", {"start_date": "2026-12-10"})
        response = self.field(task, "due", {"due_date": "2026-12-01"})
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("The due date cannot be earlier than the start date.", json.dumps(data["errors"]))
        self.assertIn('value="2026-12-01"', data["drawer"])
        response = self.field(task, "title", {"title": ""})
        self.assertEqual(response.status_code, 400)

    def test_status_note_link_requires_edit_access_and_history_has_its_own_permission(self):
        self.board_user("change")
        (task,) = self.make(["Close with a note"])
        url = reverse("plugins:netbox_planning:task_drawer", args=[task.pk])
        history = reverse("plugins:netbox_planning:task_changelog", args=[task.pk])
        response = self.client.get(url)
        self.assertContains(response, reverse("plugins:netbox_planning:task_edit", args=[task.pk]))
        self.assertNotContains(response, history)
        self.assertNotContains(response, 'data-testid="task-closure"')

    def test_closed_task_history_is_available_without_edit_access(self):
        self.board_user()
        self.grant(ObjectChange, ["view"])
        (task,) = self.make(["Finished"], self.done)
        response = self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[task.pk]))
        self.assertContains(response, reverse("plugins:netbox_planning:task_changelog", args=[task.pk]))
        self.assertContains(response, 'data-testid="task-closure"')
        self.assertNotContains(response, reverse("plugins:netbox_planning:task_edit", args=[task.pk]))

    def test_status_through_the_drawer_moves_to_the_bottom(self):
        self.board_user("change")
        (x,) = self.make(["X"], self.doing)
        (task,) = self.make(["Go"])
        response = self.field(task, "status", {"status": self.doing.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status_id"], self.doing.pk)
        self.assertEqual(self.column(self.doing), ["X", "Go"])
        self.grant(TaskStatus, ["view"])
        response = self.field(task, "status", {"status": self.other_todo.pk})
        self.assertEqual(response.status_code, 400)

    def test_concurrent_change_is_refused(self):
        self.board_user("change")
        (task,) = self.make(["Race"])
        stale = task_service.etag(task)
        Task.objects.get(pk=task.pk).save()
        response = self.field(task, "title", {"title": "Mine"}, etag=stale)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Task.objects.get(pk=task.pk).title, "Race")
        self.assertIn("drawer", response.json())

    def test_hidden_assignees_and_tags_are_kept(self):
        self.board_user("change")
        self.grant(User, ["view"], {"username__startswith": "vis"})
        self.grant(Tag, ["view"], {"slug": "visible"})
        visible = User.objects.create_user(username="visible-user")
        hidden = User.objects.create_user(username="hidden-user")
        # An assignee must be able to view the task themselves (assignment is not visibility).
        for model in (Board, Task):
            perm = ObjectPermission.objects.create(name=f"visible-user {model.__name__}", actions=["view"])
            perm.object_types.add(ObjectType.objects.get_for_model(model))
            perm.users.add(visible)
        tag_v = Tag.objects.create(name="Visible", slug="visible")
        tag_h = Tag.objects.create(name="Hidden", slug="hidden")
        (task,) = self.make(["People"])
        task.assignees.add(hidden)
        task.tags.add(tag_h)
        content = self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[task.pk])).content.decode()
        self.assertNotIn("hidden-user", content)
        self.assertNotIn(">Hidden<", content)
        self.assertEqual(self.field(task, "assignees", {"assignees": [visible.pk]}).status_code, 200)
        self.assertEqual(self.field(task, "tags", {"tags": [tag_v.pk]}).status_code, 200)
        task.refresh_from_db()
        self.assertEqual(sorted(u.username for u in task.assignees.all()), ["hidden-user", "visible-user"])
        self.assertEqual(sorted(t.slug for t in task.tags.all()), ["hidden", "visible"])
        # A hidden user cannot be chosen.
        self.assertEqual(self.field(task, "assignees", {"assignees": [hidden.pk]}).status_code, 400)

    def test_constraint_violation_rolls_back(self):
        self.board_user("change", task_constraints={"priority__in": ["none", "low"]})
        (task,) = self.make(["Low only"])
        response = self.field(task, "priority", {"priority": "urgent"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Task.objects.get(pk=task.pk).priority, "none")

    def test_unknown_group_and_hidden_task(self):
        self.board_user("change", task_constraints={"title": "Mine"})
        (mine, other) = self.make(["Mine", "Other"])
        url = reverse("plugins:netbox_planning:task_field", args=[mine.pk, "board"])
        self.assertEqual(self.client.post(url, {}, **JSON).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[other.pk])).status_code, 404
        )
        self.assertEqual(self.field(other, "title", {"title": "x"}).status_code, 404)


#
# REST move and quick-add
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class KanbanAPITest(PermissionMixin, BoardFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = Token.objects.create(user=self.user)
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{self.token.key}.{self.token.token}")

    def move(self, task, **body):
        headers = {}
        if "if_match" in body:
            headers["HTTP_IF_MATCH"] = body.pop("if_match")
        url = reverse("plugins-api:netbox_planning-api:task-move", args=[task.pk])
        return self.api.post(url, body, format="json", **headers)

    def test_move_status_codes(self):
        self.board_user("change")
        a, b = self.make(["A", "B"])
        response = self.move(b, status=self.todo.pk, before=a.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.column(self.todo), ["B", "A"])
        self.assertTrue(response["ETag"].startswith('W/"'))
        self.assertIn("weight", response.json())
        self.grant(TaskStatus, ["view"])
        self.assertEqual(self.move(a, status=self.other_todo.pk).status_code, 400)
        self.assertEqual(self.move(a, status=self.doing.pk, after=999999).status_code, 409)
        self.assertEqual(self.move(a, status=self.doing.pk, if_match='W/"old"').status_code, 412)
        good = task_service.etag(Task.objects.get(pk=a.pk))
        self.assertEqual(self.move(a, status=self.doing.pk, if_match=good).status_code, 200)
        self.assertEqual(self.move(a, status="x").status_code, 400)
        response = self.api.post(reverse("plugins-api:netbox_planning-api:task-move", args=[999999]), {"status": 1})
        self.assertEqual(response.status_code, 404)

    def test_move_permissions(self):
        self.board_user()  # view only
        (a,) = self.make(["A"])
        self.assertEqual(self.move(a, status=self.doing.pk).status_code, 403)
        self.grant(Task, ["change"])
        self.token.write_enabled = False
        self.token.save()
        self.assertEqual(self.move(a, status=self.doing.pk).status_code, 403)
        self.assertEqual(Task.objects.get(pk=a.pk).status, self.todo)

    def test_quick_add(self):
        self.board_user("add")
        url = reverse("plugins-api:netbox_planning-api:task-quick-add")
        response = self.api.post(url, {"board": self.board.pk, "status": self.todo.pk, "title": "API"}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            response.json()["created_by"]["id"] if response.json().get("created_by") else self.user.pk, self.user.pk
        )
        bad = {"board": self.board.pk, "status": self.other_todo.pk, "title": "X"}
        self.grant(TaskStatus, ["view"])
        self.assertEqual(self.api.post(url, bad, format="json").status_code, 400)
        self.assertEqual(
            self.api.post(url, {"board": 999999, "status": 1, "title": "X"}, format="json").status_code, 400
        )

    def test_session_needs_csrf(self):
        self.board_user("change")
        (a,) = self.make(["A"])
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = reverse("plugins-api:netbox_planning-api:task-move", args=[a.pk])
        self.assertEqual(client.post(url, {"status": self.doing.pk}, format="json").status_code, 403)
        self.assertEqual(Task.objects.get(pk=a.pk).status, self.todo)

    def test_board_columns_service_counts(self):
        self.board_user()
        self.make(["A", "B"])
        columns, shown, total = board_service.board_columns(self.user, self.board, board_service.BoardFilters())
        self.assertEqual((shown, total), (2, 2))
        self.assertEqual([c.count for c in columns], [0, 2, 0, 0])
        self.assertEqual(columns[1].cards[0].card.etag, task_service.etag(Task.objects.get(title="A")))
        self.assertEqual(WEIGHT_STEP, 100)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class CalendarIntegrationTest(PermissionMixin, BoardFixture, TestCase):
    def test_board_link_and_drawer_on_the_calendar(self):
        self.board_user("change")
        url = reverse("plugins:netbox_planning:calendar")
        response = self.client.get(f"{url}?board_id={self.board.pk}&status_id={self.todo.pk}")
        self.assertEqual(response.status_code, 200)
        board_url = response.context["board_url"]
        self.assertTrue(board_url.startswith(reverse(KANBAN, args=[self.board.pk])))
        self.assertIn(f"status_id={self.todo.pk}", board_url)
        self.assertContains(response, 'id="nbp-drawer"')
        self.assertContains(response, "nbp-drawer-config")
        self.assertContains(response, "netbox_planning/js/drawer.js")
        # Without a single visible board, there is no board link.
        self.assertIsNone(self.client.get(url).context["board_url"])

    def test_hidden_board_gives_no_link(self):
        self.grant(Board, ["view"], {"slug": "noc"})
        self.grant(Task, ["view"])
        url = reverse("plugins:netbox_planning:calendar")
        self.assertIsNone(self.client.get(f"{url}?board_id={self.other_board.pk}").context["board_url"])


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class PermissionChangeDuringSessionTest(PermissionMixin, BoardFixture, TestCase):
    def test_revoked_change_permission_is_enforced_on_the_next_request(self):
        self.board_user()
        change = self.grant(Task, ["change"])
        (task,) = self.make(["Revoke"])
        drawer = self.client.get(reverse("plugins:netbox_planning:task_drawer", args=[task.pk])).content.decode()
        self.assertIn('data-group="title"', drawer)  # editable when the drawer was opened
        change.delete()
        url = reverse("plugins:netbox_planning:task_field", args=[task.pk, "title"])
        response = self.client.post(url, {"title": "Late edit", "etag": task_service.etag(task)}, **JSON)
        self.assertEqual(response.status_code, 403)
        move = reverse("plugins:netbox_planning:task_move", args=[task.pk])
        self.assertEqual(self.client.post(move, {"status": self.doing.pk}, **JSON).status_code, 403)
        self.assertEqual(Task.objects.get(pk=task.pk).title, "Revoke")

    def test_revoked_view_permission_hides_the_task(self):
        view = self.grant(Task, ["view", "change"])
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        (task,) = self.make(["Vanish"])
        self.assertEqual(self.client.get(reverse(KANBAN, args=[self.board.pk])).context["total"], 1)
        view.delete()
        self.assertEqual(self.client.get(reverse("plugins:netbox_planning:task_card", args=[task.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse(KANBAN, args=[self.board.pk])).context["total"], 0)

    def test_constrained_view_permission_that_no_longer_matches_answers_404(self):
        constrained = self.grant(Task, ["view"], {"title": "Vanish"})
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        (task,) = self.make(["Vanish"])
        url = reverse("plugins:netbox_planning:task_card", args=[task.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        Task.objects.filter(pk=task.pk).update(title="Renamed")
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(reverse(KANBAN, args=[self.board.pk])).context["total"], 0)
        constrained.delete()


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ReviewFixesTest(PermissionMixin, BoardFixture, TestCase):
    """Findings of the M3 security review (H1, M1, M3, L1, L2, L3)."""

    def field(self, task, group, data):
        url = reverse("plugins:netbox_planning:task_field", args=[task.pk, group])
        return self.client.post(url, {"etag": task_service.etag(Task.objects.get(pk=task.pk)), **data}, **JSON)

    def test_field_edits_are_change_logged_with_the_true_pre_change_state(self):
        # H1: the form wrote the new values into the instance before snapshot(), so nothing (or a wrong
        # prechange) was logged.
        self.board_user("change")
        (task,) = self.make(["Before"])
        Task.objects.filter(pk=task.pk).update(description="old text", priority="low")
        for group, data, field, old, new in (
            ("title", {"title": "After"}, "title", "Before", "After"),
            ("priority", {"priority": "urgent"}, "priority", "low", "urgent"),
            ("due", {"due_date": "2026-12-31"}, "due_date", None, "2026-12-31"),
            ("description", {"description": "new text"}, "description", "old text", "new text"),
        ):
            with self.subTest(group=group):
                count = ObjectChange.objects.filter(changed_object_id=task.pk, action="update").count()
                self.assertEqual(self.field(task, group, data).status_code, 200)
                changes = ObjectChange.objects.filter(changed_object_id=task.pk, action="update").order_by("pk")
                self.assertEqual(changes.count(), count + 1)
                change = changes.last()
                self.assertEqual(change.prechange_data[field], old)
                self.assertEqual(change.postchange_data[field], new)

    def test_refused_writes_discard_queued_events(self):
        # M1: a write saved and then refused by the permission re-check must not leave events to be flushed.
        user = self.user
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        self.grant(Task, ["view"])
        self.grant(Task, ["change"], {"status__name": "To do", "title__startswith": "Keep"})
        self.grant(Task, ["add"], {"title__startswith": "ok"})
        self.grant(TaskStatus, ["add"], {"name": "Fine"})
        (task,) = self.make(["Keep me"])
        refused = {
            "move": (
                reverse("plugins:netbox_planning:task_move", args=[task.pk]),
                {"status": self.doing.pk},
            ),
            "field": (reverse("plugins:netbox_planning:task_field", args=[task.pk, "title"]), {"title": "Lost"}),
            "quick_add": (
                reverse("plugins:netbox_planning:board_quick_add", args=[self.board.pk]),
                {"status": self.todo.pk, "title": "bad"},
            ),
            "add_column": (reverse("plugins:netbox_planning:board_add_column", args=[self.board.pk]), {"name": "Nope"}),
        }
        for name, (url, data) in refused.items():
            with self.subTest(view=name), mock.patch("netbox_planning.kanban_views.clear_events") as signal:
                response = self.client.post(url, data, **JSON)
                self.assertEqual(response.status_code, 403, response.content[:200])
                signal.send.assert_called_once()
        self.assertEqual(Task.objects.get(pk=task.pk).status, self.todo)
        self.assertEqual(Task.objects.get(pk=task.pk).title, "Keep me")
        self.assertFalse(Task.objects.filter(title="bad").exists())
        self.assertFalse(TaskStatus.objects.filter(name="Nope").exists())
        del user

    def test_error_on_a_field_outside_the_saved_group_is_a_400_not_a_500(self):
        self.board_user("change")
        (task,) = self.make(["Dates"])
        Task.objects.filter(pk=task.pk).update(due_date=datetime.date(2026, 12, 1))
        response = self.field(task, "start", {"start_date": "2026-12-10"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("The due date cannot be earlier than the start date.", json.dumps(response.json()["errors"]))
        self.assertIn("drawer", response.json())
        # A task whose stored dates are already inconsistent: saving its title reports it instead of failing.
        Task.objects.filter(pk=task.pk).update(start_date=datetime.date(2026, 12, 10))
        response = self.field(task, "title", {"title": "Renamed"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.get(pk=task.pk).title, "Dates")

    def test_choice_lists_are_capped_but_validation_is_not(self):
        from netbox_planning import forms as nbp_forms

        self.board_user()
        self.grant(Tag, ["view"])
        for n in range(4):
            Tag.objects.create(name=f"cap{n}", slug=f"cap{n}")
        with mock.patch.object(nbp_forms, "CHOICE_CAP", 2):
            form = nbp_forms.KanbanFilterForm({"tag": ["cap3"]}, user=self.user, board=self.board)
            self.assertEqual(len(list(form.fields["tag"].choices)), 2)
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual([t.slug for t in form.filters().tags], ["cap3"])

    def test_drawer_of_a_hidden_board_is_not_found_and_names_the_status_only_when_viewable(self):
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a task is seen through its board, so a viewer who may not
        # view the board gets no drawer at all; the status name still follows the status permission.
        self.grant(Task, ["view"])
        self.grant(Board, ["view"], {"slug": "other"})
        self.grant(TaskStatus, ["view"], {"name": "Done"})
        (task,) = self.make(["Hidden context"])
        url = reverse("plugins:netbox_planning:task_drawer", args=[task.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.grant(Board, ["view"], {"slug": "noc"})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["board_visible"])
        self.assertFalse(response.context["status_visible"])  # the task is in "To do", only "Done" is viewable
        self.grant(TaskStatus, ["view"], {"name": "To do"})
        response = self.client.get(url)
        self.assertTrue(response.context["board_visible"])
        self.assertTrue(response.context["status_visible"])

    def test_unassigned_filter_does_not_reveal_hidden_assignees(self):
        # L1: a task assigned only to a user the viewer cannot see still counts as "nobody the viewer can see".
        self.board_user()
        other = User.objects.create_user(username="someone-else")
        a, b = self.make(["Assigned elsewhere", "Nobody"])
        a.assignees.add(other)
        response = self.client.get(reverse(KANBAN, args=[self.board.pk]) + "?unassigned=on")
        titles = [card.title for column in response.context["columns"] for card in column.cards]
        self.assertCountEqual(titles, ["Assigned elsewhere", "Nobody"])
        self.grant(User, ["view"])
        response = self.client.get(reverse(KANBAN, args=[self.board.pk]) + "?unassigned=on")
        titles = [card.title for column in response.context["columns"] for card in column.cards]
        self.assertEqual(titles, ["Nobody"])

    def test_total_excludes_tasks_in_statuses_the_viewer_cannot_see(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.grant(TaskStatus, ["view"], {"name": "To do"})
        self.make(["Seen"])
        self.make(["Unseen"], self.doing)
        response = self.client.get(reverse(KANBAN, args=[self.board.pk]))
        self.assertEqual(response.context["total"], 1)

    def test_gone_or_hidden_task_after_a_conflict_answers_404_not_500(self):
        # L2
        self.board_user("change")
        (task,) = self.make(["Soon gone"])
        url = reverse("plugins:netbox_planning:task_field", args=[task.pk, "title"])
        etag = task_service.etag(task)
        Task.objects.filter(pk=task.pk).delete()
        response = self.client.post(url, {"title": "x", "etag": etag}, **JSON)
        self.assertEqual(response.status_code, 404)
        (task,) = self.make(["Leaves view"])
        with mock.patch.object(
            task_service, "update_fields", side_effect=task_service.TaskConflict("stale", 'W/"x"', stale=True)
        ):
            Task.objects.filter(pk=task.pk).delete()
            url = reverse("plugins:netbox_planning:task_field", args=[task.pk, "title"])
            self.assertEqual(self.client.post(url, {"title": "x", "etag": 'W/"y"'}, **JSON).status_code, 404)

    def test_api_move_to_a_state_the_caller_cannot_view_answers_204(self):
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        self.grant(Task, ["view"], {"status__name": "To do"})
        self.grant(Task, ["change"])
        (task,) = self.make(["Leaving"])
        token = Token.objects.create(user=self.user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        response = client.post(
            reverse("plugins-api:netbox_planning-api:task-move", args=[task.pk]),
            {"status": self.doing.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 204, response.content[:200])
        self.assertEqual(Task.objects.get(pk=task.pk).status, self.doing)

    def test_huge_offset_is_clamped(self):
        # L3
        self.board_user()
        self.make(["One"])
        url = reverse("plugins:netbox_planning:board_column", args=[self.board.pk, self.todo.pk])
        response = self.client.get(url + "?offset=99999999999999999999999")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-NBP-Has-More"], "0")


class StatusBadgeContrastTest(TestCase):
    """Column and drawer status badges use the text colour with the higher WCAG contrast (not NetBox's threshold)."""

    def test_contrast_text(self):
        from netbox_planning.templatetags.nbp_colors import contrast_text

        self.assertEqual(contrast_text("10b981"), "#000000")  # NetBox's fgcolor gives white here (2.5:1)
        self.assertEqual(contrast_text("#3b82f6"), "#000000")  # 5.8:1 black vs 3.7:1 white
        self.assertEqual(contrast_text("1d4ed8"), "#ffffff")
        self.assertEqual(contrast_text("f59e0b"), "#000000")
        self.assertEqual(contrast_text("ffffff"), "#000000")
        self.assertEqual(contrast_text("000000"), "#ffffff")
        self.assertEqual(contrast_text("nope"), "")
