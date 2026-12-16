"""M5 REST: GET tasks/overdue/, POST tasks/{id}/dismiss-overdue/ and the assignee=me and overdue filters."""

import datetime
from unittest import mock

from core.models import ObjectType
from dcim.models import Site
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import Group, ObjectPermission, Token, User

from netbox_planning.models import Board, Task, TaskObject, TaskOverdueDismissal

from .preferences import set_preference

API = "plugins-api:netbox_planning-api"
# 2026-03-10 12:00 UTC = 08:00 in New York (EDT).
NOW = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
TODAY = NOW.date()
DAY = datetime.timedelta(days=1)


def grant(user, model, actions=("view",), constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{model._meta.label_lower} {actions} {constraints}", actions=list(actions), constraints=constraints
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)
    return perm


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class OverdueApiTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.bob = User.objects.create_user(username="bob")
        cls.team = Group.objects.create(name="NOC team")
        cls.alice.groups.add(cls.team)
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.hidden_board = Board.objects.create(name="Hidden", slug="hidden")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")

        def task(title, due=None, due_time=None, assignees=(), team=None, status=None, board=None):
            board = board or cls.board
            item = Task.objects.create(
                board=board,
                status=status or board.statuses.get(name="To do"),
                title=title,
                due_date=due,
                due_time=due_time,
                team=team,
            )
            item.assignees.set(assignees)
            return item

        cls.overdue = task("Overdue", TODAY - DAY, assignees=[cls.alice])
        cls.due_nine = task("Due 09:00 today", TODAY, datetime.time(9, 0), assignees=[cls.alice])
        cls.today = task("Due today", TODAY, assignees=[cls.alice])
        cls.queued = task("Queued on the team", TODAY - DAY, team=cls.team)
        cls.taken = task("Team, taken by Bob", TODAY - DAY, team=cls.team, assignees=[cls.bob])
        cls.closed = task("Closed", TODAY - DAY, status=cls.done, assignees=[cls.alice])
        cls.undated = task("Undated", assignees=[cls.alice])
        cls.hidden = task("Hidden", TODAY - DAY, assignees=[cls.alice], board=cls.hidden_board)
        cls.site = Site.objects.create(name="Site 1", slug="site-1")
        cls.secret_site = Site.objects.create(name="Secret", slug="secret")
        TaskObject.objects.create(task=cls.overdue, object=cls.site)
        TaskObject.objects.create(task=cls.queued, object=cls.secret_site)
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): tasks are seen only through a viewable board.
        grant(cls.alice, Board, constraints={"slug": "noc"})
        grant(cls.alice, Task, constraints={"board__slug": "noc"})
        grant(cls.alice, TaskObject)
        grant(cls.alice, Site, constraints={"slug": "site-1"})

    def setUp(self):
        patcher = mock.patch("django.utils.timezone.now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = self.client_for(self.alice)

    @staticmethod
    def client_for(user, write=True):
        token = Token.objects.create(user=user, write_enabled=write)
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        return api

    def titles(self, response):
        self.assertEqual(response.status_code, 200, response.content[:300])
        return [row["title"] for row in response.json()]

    def overdue_list(self, **params):
        return self.api.get(reverse(f"{API}:task-overdue"), params)

    def dismiss(self, task, api=None):
        return (api or self.api).post(reverse(f"{API}:task-dismiss-overdue", args=[task.pk]))

    def test_overdue_list(self):
        response = self.overdue_list()
        self.assertEqual(self.titles(response), ["Overdue", "Queued on the team", "Due 09:00 today"])
        self.assertIsInstance(response.json(), list)  # not paginated

    def test_overdue_for_an_object(self):
        self.assertEqual(self.titles(self.overdue_list(object_type="dcim.site", object_id=self.site.pk)), ["Overdue"])
        site_type = ObjectType.objects.get_for_model(Site).pk
        self.assertEqual(self.titles(self.overdue_list(object_type=site_type, object_id=self.site.pk)), ["Overdue"])
        # A hidden object, an unknown type or a malformed id: an empty list, never an error that confirms anything.
        for params in (
            {"object_type": "dcim.site", "object_id": self.secret_site.pk},
            {"object_type": "dcim.nothing", "object_id": 1},
            {"object_type": "dcim.site", "object_id": "x"},
        ):
            self.assertEqual(self.titles(self.overdue_list(**params)), [], params)
        self.assertEqual(self.overdue_list(object_type="dcim.site").status_code, 400)

    def test_overdue_in_the_users_time_zone(self):
        set_preference(self.alice, "plugins.netbox_planning.timezone", "America/New_York")
        self.assertEqual(self.titles(self.overdue_list()), ["Overdue", "Queued on the team"])

    def test_dismiss_status_codes(self):
        self.assertEqual(self.dismiss(self.overdue).status_code, 204)
        self.assertTrue(TaskOverdueDismissal.objects.filter(user=self.alice, task=self.overdue).exists())
        self.assertNotIn("Overdue", self.titles(self.overdue_list()))
        response = self.dismiss(self.taken)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "Only assignees of this task can dismiss the warning.")
        response = self.dismiss(self.undated)
        self.assertEqual(response.status_code, 400)
        self.assertIn("There is no due date on this task.", str(response.json()))
        self.assertEqual(self.dismiss(self.hidden).status_code, 404)
        self.assertEqual(self.api.post(reverse(f"{API}:task-dismiss-overdue", args=[999999])).status_code, 404)
        # Someone who may not view the task gets 404; a read-only token cannot dismiss.
        self.assertEqual(self.dismiss(self.overdue, self.client_for(self.bob)).status_code, 404)
        self.assertEqual(self.dismiss(self.due_nine, self.client_for(self.alice, write=False)).status_code, 403)
        self.assertEqual(self.client_for(self.bob).get(reverse(f"{API}:task-overdue")).status_code, 403)

    def test_dismiss_with_view_only_permission_and_session_auth(self):
        # Alice has only view_task (no add/change): the POST must not be restricted as "add".
        self.client.force_login(self.alice)
        response = self.client.post(reverse(f"{API}:task-dismiss-overdue", args=[self.overdue.pk]))
        self.assertEqual(response.status_code, 204, response.content[:300])
        self.client.logout()
        self.assertIn(
            self.client.post(reverse(f"{API}:task-dismiss-overdue", args=[self.overdue.pk])).status_code, (401, 403)
        )

    def test_overdue_object_types_limited_to_tab_models_and_responses_identical(self):
        grant(self.alice, User)
        responses = [
            self.overdue_list(object_type="dcim.site", object_id=self.secret_site.pk),  # hidden
            self.overdue_list(object_type="dcim.site", object_id=999999),  # missing
            self.overdue_list(object_type="users.user", object_id=self.alice.pk),  # not an object_tab_model
            self.overdue_list(object_type=ObjectType.objects.get_for_model(User).pk, object_id=self.alice.pk),
            self.overdue_list(object_type="nothing.here", object_id=1),
            self.overdue_list(object_type="dcim", object_id=1),
        ]
        self.assertEqual({(r.status_code, r.content) for r in responses}, {(200, b"[]")})

    def test_overdue_list_is_capped(self):
        with mock.patch("netbox_planning.services.my_work.OVERDUE_LIMIT", 2):
            self.assertEqual(self.titles(self.overdue_list()), ["Overdue", "Queued on the team"])

    def test_overdue_rows_carry_visibility_flags(self):
        from netbox_planning.services import my_work

        tasks = my_work.overdue_for(self.alice)
        self.assertTrue(tasks)
        # A task is only seen through its board (SECURITY_AND_PERMISSIONS 1.4), so the board is always visible here.
        self.assertTrue(all(task.board_visible is True and task.status_visible is False for task in tasks))
        from netbox_planning.models import TaskStatus

        grant(self.alice, TaskStatus)
        alice = User.objects.get(pk=self.alice.pk)
        self.assertTrue(all(task.board_visible and task.status_visible for task in my_work.overdue_for(alice)))

    def test_calendar_hides_status_and_people_the_viewer_may_not_view(self):
        response = self.api.get(
            reverse(f"{API}:calendar"), {"start": (TODAY - 3 * DAY).isoformat(), "end": (TODAY + 3 * DAY).isoformat()}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        records = {row["title"]: row for row in response.json()["tasks"]}
        self.assertNotIn("Hidden", records)  # its board is not viewable
        overdue = records["Overdue"]
        self.assertEqual(overdue["board_name"], "NOC")  # the board is viewable: the task is seen through it
        self.assertIsNone(overdue["status_name"])
        self.assertIsNone(overdue["status_color"])
        self.assertEqual(overdue["assignees"], ["alice"])  # the viewer always sees themself
        self.assertEqual(records["Team, taken by Bob"]["assignees"], [])
        self.assertNotIn(b"To do", response.content)
        grant(self.alice, User, constraints={"username": "bob"})
        from netbox_planning.models import TaskStatus

        grant(self.alice, TaskStatus)
        response = self.api.get(
            reverse(f"{API}:calendar"),
            {"start": (TODAY - 3 * DAY).isoformat(), "end": (TODAY + 3 * DAY).isoformat(), "format": "fullcalendar"},
        )
        props = {
            event["title"]: event["extendedProps"]
            for event in response.json()
            if event["extendedProps"].get("kind") == "task"
        }
        self.assertEqual((props["Overdue"]["board_name"], props["Overdue"]["status_name"]), ("NOC", "To do"))
        self.assertEqual(props["Team, taken by Bob"]["assignees"], ["bob"])

    def test_tasks_of_a_hidden_board_are_not_served(self):
        """Parent visibility (SECURITY_AND_PERMISSIONS 1.4): task permission alone does not reach a board's tasks."""
        ObjectPermission.objects.filter(object_types=ObjectType.objects.get_for_model(Board), users=self.alice).delete()
        self.alice.__dict__.pop("_object_perm_cache", None)
        self.api = self.client_for(self.alice)
        self.assertEqual(self.titles(self.overdue_list()), [])
        response = self.api.get(
            reverse(f"{API}:calendar"), {"start": (TODAY - 3 * DAY).isoformat(), "end": (TODAY + 3 * DAY).isoformat()}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["tasks"], [])
        self.assertEqual(self.list_titles(), [])

    def test_dismiss_is_rearmed_by_rescheduling(self):
        self.dismiss(self.overdue)
        Task.objects.filter(pk=self.overdue.pk).update(due_date=TODAY - 2 * DAY)
        self.assertIn("Overdue", self.titles(self.overdue_list()))

    def list_titles(self, **params):
        response = self.api.get(reverse(f"{API}:task-list"), {"ordering": "title", **params})
        self.assertEqual(response.status_code, 200, response.content[:300])
        return sorted(row["title"] for row in response.json()["results"])

    def test_assignee_filter(self):
        mine = ["Closed", "Due 09:00 today", "Due today", "Overdue", "Queued on the team", "Undated"]
        self.assertEqual(self.list_titles(assignee="me"), mine)
        # M7: another user's username matches only if you may view that user (no assignment oracle).
        self.assertEqual(self.list_titles(assignee="bob"), [])
        perm = ObjectPermission.objects.create(name="m7 view users", actions=["view"])
        perm.object_types.add(ObjectType.objects.get_for_model(User))
        perm.users.add(self.alice)
        self.alice.__dict__.pop("_object_perm_cache", None)
        self.assertEqual(self.list_titles(assignee="bob"), ["Team, taken by Bob"])
        self.assertEqual(self.list_titles(assignee=["me", "bob"]), sorted([*mine, "Team, taken by Bob"]))
        self.assertEqual(self.list_titles(assignee="nobody"), [])
        self.assertEqual(self.list_titles(assignee="me", is_open=True, overdue=True), mine[1:2] + mine[3:5])

    def test_overdue_filter(self):
        self.assertEqual(
            self.list_titles(overdue=True), ["Due 09:00 today", "Overdue", "Queued on the team", "Team, taken by Bob"]
        )
        self.assertEqual(self.list_titles(overdue=False), ["Closed", "Due today", "Undated"])
        set_preference(self.alice, "plugins.netbox_planning.timezone", "America/New_York")
        self.assertNotIn("Due 09:00 today", self.list_titles(overdue=True))
