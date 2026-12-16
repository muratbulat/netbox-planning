"""
M3 native navigation: board page -> Kanban, task page -> its place on the board, calendar <-> board with the shared
filters, the drawer on the calendar, and permission-aware links that never reveal a hidden board.
"""

import datetime

from core.models import ObjectType
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token, User
from utilities.testing import TestCase

from netbox_planning.models import Board, Task, TaskStatus

CALENDAR = "plugins:netbox_planning:calendar"
KANBAN = "plugins:netbox_planning:board_kanban"
FEED = "plugins-api:netbox_planning-api:calendar"


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class IntegrationBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.hidden_board = Board.objects.create(name="Hidden Board", slug="hidden")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")
        cls.task = Task.objects.create(
            board=cls.board, status=cls.todo, title="Visible task", due_date=datetime.date(2026, 3, 10)
        )
        cls.undated = Task.objects.create(board=cls.board, status=cls.todo, title="No date")
        cls.hidden_task = Task.objects.create(
            board=cls.hidden_board,
            status=cls.hidden_board.statuses.first(),
            title="Hidden task",
            due_date=datetime.date(2026, 3, 11),
        )
        cls.alice = User.objects.create_user(username="alice")

    def grant(self, model, actions, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {constraints}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)
        return perm


class BoardPageTest(IntegrationBase):
    def test_kanban_button_with_permissions(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        response = self.client.get(self.board.get_absolute_url())
        self.assertContains(response, 'data-testid="board-kanban-button"')
        self.assertContains(response, f'href="{reverse(KANBAN, args=[self.board.pk])}"')

    def test_no_kanban_button_without_task_view(self):
        self.grant(Board, ["view"])
        response = self.client.get(self.board.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "board-kanban-button")

    def test_standard_buttons_are_kept(self):
        self.grant(Board, ["view", "change", "delete"])
        self.grant(Task, ["view"])
        content = self.client.get(self.board.get_absolute_url()).content.decode()
        self.assertIn(reverse("plugins:netbox_planning:board_edit", args=[self.board.pk]), content)
        self.assertIn(reverse("plugins:netbox_planning:board_delete", args=[self.board.pk]), content)


class TaskPageTest(IntegrationBase):
    def test_open_on_board_link(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        response = self.client.get(self.task.get_absolute_url())
        self.assertContains(response, 'data-testid="task-open-on-board"')
        self.assertContains(response, f'href="{reverse(KANBAN, args=[self.board.pk])}?task={self.task.pk}"')

    def test_task_of_a_board_that_is_not_viewable_is_not_found(self):
        """Parent visibility (SECURITY_AND_PERMISSIONS 1.4): the page of a task on a hidden board does not open."""
        self.grant(Board, ["view"], {"slug": "hidden"})
        self.grant(Task, ["view"])
        response = self.client.get(self.task.get_absolute_url())
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, "task-open-on-board", status_code=404)
        self.assertNotContains(response, "Visible task", status_code=404)
        self.assertNotContains(response, reverse(KANBAN, args=[self.board.pk]), status_code=404)

    def test_task_without_any_board_permission_is_not_found(self):
        self.grant(Task, ["view"])
        response = self.client.get(self.task.get_absolute_url())
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, "task-open-on-board", status_code=404)


class CalendarNavigationTest(IntegrationBase):
    def get(self, query=""):
        return self.client.get(reverse(CALENDAR) + query)

    def test_board_link_carries_shared_filters(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.grant(User, ["view"])
        self.grant(TaskStatus, ["view"])
        response = self.get(
            f"?board_id={self.board.pk}&status_id={self.todo.pk}&assignee_id={self.alice.pk}&kind=task&junk=1"
        )
        url = response.context["board_url"]
        self.assertTrue(url.startswith(reverse(KANBAN, args=[self.board.pk]) + "?"))
        self.assertIn(f"status_id={self.todo.pk}", url)
        self.assertIn(f"assignee_id={self.alice.pk}", url)
        self.assertNotIn("kind", url)
        self.assertNotIn("junk", url)
        self.assertContains(response, 'data-testid="calendar-board"')

    def test_status_of_another_board_and_missing_user_permission_are_dropped(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.grant(TaskStatus, ["view"])
        foreign = self.hidden_board.statuses.first()
        url = self.get(
            f"?board_id={self.board.pk}&status_id={foreign.pk}&status_id={self.todo.pk}&assignee_id={self.alice.pk}"
        ).context["board_url"]
        self.assertIn(f"status_id={self.todo.pk}", url)
        self.assertNotIn(f"status_id={foreign.pk}", url)
        self.assertNotIn("assignee_id", url)  # no users.view_user

    def test_no_link_without_exactly_one_board(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.assertIsNone(self.get().context["board_url"])
        two = f"?board_id={self.board.pk}&board_id={self.hidden_board.pk}"
        self.assertIsNone(self.get(two).context["board_url"])
        self.assertNotContains(self.get(two), "calendar-board")

    def test_hidden_board_gives_no_link_and_no_hint(self):
        self.grant(Board, ["view"], {"slug": "noc"})
        self.grant(Task, ["view"])
        response = self.get(f"?board_id={self.hidden_board.pk}")
        self.assertIsNone(response.context["board_url"])
        self.assertNotContains(response, reverse(KANBAN, args=[self.hidden_board.pk]))
        self.assertNotContains(response, "Hidden Board")

    def test_garbage_board_id(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.assertIsNone(self.get("?board_id=abc").context["board_url"])

    def test_calendar_includes_the_drawer_and_deep_link(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        response = self.get(f"?task={self.task.pk}")
        self.assertContains(response, 'id="nbp-drawer"')
        self.assertContains(response, "netbox_planning/js/drawer.js")
        self.assertEqual(response.context["config"]["openTask"], str(self.task.pk))
        self.assertIn("drawerUrl", response.context["drawer_config"])

    def test_calendar_requires_task_view(self):
        self.grant(Board, ["view"])
        self.assertEqual(self.get().status_code, 403)


class CalendarRegressionTest(IntegrationBase):
    def test_feed_for_a_board_matches_the_dated_tasks_the_board_shows(self):
        self.grant(Board, ["view"], {"slug": "noc"})
        self.grant(Task, ["view"], {"board__slug": "noc"})
        self.grant(TaskStatus, ["view"], {"board__slug": "noc"})
        board_ids = {
            task.pk
            for column in self.client.get(reverse(KANBAN, args=[self.board.pk])).context["columns"]
            for task in column.cards
        }
        token = Token.objects.create(user=self.user)
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        response = api.get(
            reverse(FEED),
            {
                "start": "2026-03-01",
                "end": "2026-04-01",
                "board_id": self.board.pk,
                "kind": "task",
                "format": "fullcalendar",
            },
        )
        self.assertEqual(response.status_code, 200)
        calendar_ids = {e["extendedProps"]["id"] for e in response.json()}
        self.assertEqual(calendar_ids, {self.task.pk})  # the undated task has no place on a calendar
        self.assertTrue(calendar_ids < board_ids)
        self.assertNotIn(self.hidden_task.pk, calendar_ids | board_ids)
