"""
Planning > Kanban (kanban_views.KanbanIndexView): the menu entry, the board chooser, reopening the last board and
the empty state. Only boards the viewer may view are named, counted or reopened.
"""

from core.models import ObjectType
from django.test import override_settings
from django.urls import reverse
from users.models import ObjectPermission
from utilities.testing import TestCase

from netbox_planning.kanban_views import LAST_BOARD_SESSION_KEY
from netbox_planning.models import Board, Task
from netbox_planning.navigation import menu

INDEX = reverse("plugins:netbox_planning:kanban")


def kanban(board):
    return reverse("plugins:netbox_planning:board_kanban", kwargs={"pk": board.pk})


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class KanbanIndexTest(TestCase):
    user_permissions = ()

    @classmethod
    def setUpTestData(cls):
        cls.noc = Board.objects.create(name="NOC", slug="noc", description="Network operations")
        cls.ops = Board.objects.create(name="Ops", slug="ops")
        cls.secret = Board.objects.create(name="Secret board", slug="secret")

    def grant(self, model, actions, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {ObjectPermission.objects.count()}",
            actions=actions,
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)

    def boards_user(self, constraints=None):
        self.grant(Board, ["view"], constraints)
        self.grant(Task, ["view"])

    def test_menu_entry_needs_board_and_task_view(self):
        items = [item for group in menu.groups for item in group.items if item.link == "plugins:netbox_planning:kanban"]
        self.assertEqual(len(items), 1)
        self.assertEqual(str(items[0].link_text), "Kanban")
        self.assertEqual(sorted(items[0].permissions), ["netbox_planning.view_board", "netbox_planning.view_task"])

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.get(INDEX)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_without_permissions_shows_the_empty_state_and_no_board(self):
        response = self.client.get(INDEX)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('data-testid="kanban-index-empty"', body)
        self.assertIn("permission to view boards", body)
        for name in ("NOC", "Ops", "Secret board"):
            self.assertNotIn(name, body)

    def test_lists_only_visible_boards(self):
        self.boards_user({"slug__in": ["noc", "ops"]})
        response = self.client.get(INDEX)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertEqual(body.count('data-testid="kanban-index-board"'), 2)
        self.assertIn(kanban(self.noc), body)
        self.assertIn("Network operations", body)
        self.assertIn(kanban(self.ops), body)
        self.assertNotIn("Secret board", body)
        self.assertNotIn(kanban(self.secret), body)

    def test_single_visible_board_opens_directly(self):
        self.boards_user({"slug": "ops"})
        response = self.client.get(INDEX)
        self.assertRedirects(response, kanban(self.ops), fetch_redirect_response=False)
        # ?choose=1 always shows the chooser
        response = self.client.get(INDEX + "?choose=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().count('data-testid="kanban-index-board"'), 1)

    def test_no_visible_board_with_permissions_explains_and_offers_add(self):
        self.boards_user({"slug": "nothing-matches"})
        self.grant(Board, ["add"])
        body = self.client.get(INDEX).content.decode()
        self.assertIn('data-testid="kanban-index-empty"', body)
        self.assertIn('data-testid="kanban-index-add-board"', body)
        self.assertNotIn("Secret board", body)

    def test_reopens_the_last_board_while_it_stays_visible(self):
        self.boards_user({"slug__in": ["noc", "ops"]})
        self.assertEqual(self.client.get(kanban(self.ops)).status_code, 200)
        self.assertEqual(self.client.session[LAST_BOARD_SESSION_KEY], self.ops.pk)
        self.assertRedirects(self.client.get(INDEX), kanban(self.ops), fetch_redirect_response=False)
        self.assertEqual(self.client.get(INDEX + "?choose=1").status_code, 200)

    def test_a_remembered_board_that_became_hidden_is_forgotten_silently(self):
        self.boards_user()
        self.assertEqual(self.client.get(kanban(self.secret)).status_code, 200)
        ObjectPermission.objects.filter(users=self.user, object_types__model="board").update(
            constraints={"slug__in": ["noc", "ops"]}
        )
        self.user.__dict__.pop("_object_perm_cache", None)
        response = self.client.get(INDEX)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("Secret board", body)
        self.assertNotIn(kanban(self.secret), body)
        self.assertNotIn(LAST_BOARD_SESSION_KEY, self.client.session)

    def test_a_tampered_session_value_is_ignored(self):
        self.boards_user({"slug__in": ["noc", "ops"]})
        session = self.client.session
        session[LAST_BOARD_SESSION_KEY] = str(self.secret.pk)
        session.save()
        response = self.client.get(INDEX)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Secret board", response.content.decode())

    def test_kanban_page_links_back_to_the_chooser(self):
        self.boards_user()
        body = self.client.get(kanban(self.noc)).content.decode()
        self.assertIn(INDEX + "?choose=1", body)
        self.assertIn('data-testid="kanban-switch-board"', body)
