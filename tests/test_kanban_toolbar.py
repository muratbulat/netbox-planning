"""
Kanban toolbar (UX review): the filter panel, the active-filter chips, the "My tasks" shortcut and the display options
kept in NetBox user preferences. Chips name only values the viewer may view; removing one keeps the other filters;
display options never change which tasks are counted.
"""

import copy
from urllib.parse import parse_qs, urlsplit

from django.test import override_settings
from django.urls import reverse
from users.models import Group, ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning.kanban_views import DISPLAY_PREFERENCE, display_options
from netbox_planning.models import Board, Task, TaskStatus

from .test_m3_kanban import KANBAN, BoardFixture, PermissionMixin


def params(url):
    return parse_qs(urlsplit(url).query)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ToolbarTest(PermissionMixin, BoardFixture, TestCase):
    def setUp(self):
        super().setUp()
        # NetBox 4.7.0 gives every new user the shared DEFAULT_USER_PREFERENCES dict itself (later 4.7 releases copy
        # it), so UserConfig.set() would leak one test's display options into the next. Use a private copy.
        data = copy.deepcopy(self.user.config.data)
        data.get("plugins", {}).pop("netbox_planning", None)
        self.user.config.data = data
        self.user.config.save()

    def kanban(self, query=""):
        return self.client.get(reverse(KANBAN, args=[self.board.pk]) + query)

    def test_no_permanent_filter_grid(self):
        self.board_user()
        content = self.kanban().content.decode()
        # The panel's fields are inside the Filter dropdown, hidden until opened; the search box stays in the toolbar.
        panel = content.split('data-testid="kanban-filter-panel"', 1)[1].split('data-testid="kanban-my-tasks"', 1)[0]
        for name in ("state", "priority", "status_id", "milestone_id", "tag", "mine", "unassigned"):
            self.assertIn(f'name="{name}"', panel)
        self.assertIn('class="dropdown-menu nbp-filter-panel', content)
        self.assertNotIn('name="q"', panel)
        self.assertIn('placeholder="Search tasks…"', content)
        self.assertNotIn('data-testid="kanban-chips"', content)

    def test_chips_name_values_and_keep_the_other_filters(self):
        self.board_user()
        self.grant(Group, ["view"])
        team = Group.objects.create(name="NOC team")
        response = self.kanban(f"?priority=high&priority=low&team_id={team.pk}&state=open&q=core&mine=on&task=5")
        chips = response.context["chips"]
        self.assertEqual(
            [(name, str(label), str(value)) for name, label, value, _remove in chips],
            [
                ("q", "Search", "core"),
                ("state", "State", "Open"),
                ("priority", "Priority", "High"),
                ("priority", "Priority", "Low"),
                ("team_id", "Team", "NOC team"),
                ("mine", "", "Assigned to me"),
            ],
        )
        remove_high = parse_qs(chips[2][3])
        self.assertEqual(remove_high["priority"], ["low"])
        self.assertEqual(remove_high["team_id"], [str(team.pk)])
        self.assertNotIn("task", remove_high)  # the drawer is not reopened
        self.assertEqual(response.context["filter_count"], 4)  # state, priority, team, mine; the search is not counted
        self.assertContains(response, 'data-testid="kanban-chip"', count=6)

    def test_chips_never_name_a_hidden_or_unknown_value(self):
        self.board_user()
        secret = Group.objects.create(name="Secret team")  # no users.view_group: the team filter is not offered
        response = self.kanban(f"?team_id={secret.pk}&status_id={self.other_todo.pk}&priority=nonsense")
        self.assertEqual(response.context["chips"], [])
        self.assertNotContains(response, "Secret team")
        self.assertContains(response, "Some filter values are not available to you and were ignored.")

    def test_my_tasks_shortcut_toggles_the_same_parameter(self):
        self.board_user()
        response = self.kanban("?priority=high")
        self.assertEqual(params(response.context["mine_url"]), {"priority": ["high"], "mine": ["on"]})
        self.assertContains(response, 'aria-pressed="false"')
        response = self.kanban("?priority=high&mine=on")
        self.assertEqual(params(response.context["mine_url"]), {"priority": ["high"]})
        self.assertContains(response, 'aria-pressed="true"')
        self.assertContains(response, 'id="nbp-filter-mine" checked')

    def test_display_options_from_user_preferences(self):
        self.board_user()
        self.make(["A"])
        self.assertEqual(
            display_options(self.user), {"hide_empty": False, "hide_closed": False, "density": "comfortable"}
        )
        self.user.config.set(
            DISPLAY_PREFERENCE, {"hide_empty": True, "hide_closed": True, "density": "compact"}, commit=True
        )
        response = self.kanban()
        self.assertContains(response, 'class="nbp-board nbp-hide-empty nbp-hide-closed nbp-compact"')
        # Presentation only: the counts are unchanged and the hidden columns are still in the page (Move to targets).
        self.assertEqual(response.context["total"], 1)
        self.assertContains(response, 'data-testid="kanban-column"', count=4)
        self.assertContains(response, "nbp-column-vacant", count=3)
        self.assertContains(response, 'form="nbp-display-options"', count=4)

    def test_display_options_that_would_empty_the_board_are_ignored(self):
        self.board_user()
        self.user.config.set(DISPLAY_PREFERENCE, {"hide_empty": True, "hide_closed": True}, commit=True)
        response = self.kanban()  # no task at all: hiding empty columns would leave nothing
        self.assertFalse(response.context["hide_empty"])
        self.make(["Finished"], self.done)
        response = self.kanban("?state=closed")  # "Completed only" keeps the completed columns
        self.assertFalse(response.context["hide_closed"])
        self.assertTrue(response.context["hide_empty"])

    def test_malformed_display_preferences_fall_back_to_defaults(self):
        self.user.config.set(DISPLAY_PREFERENCE, {"hide_empty": "yes", "density": "<b>"}, commit=True)
        self.assertEqual(
            display_options(self.user), {"hide_empty": False, "hide_closed": False, "density": "comfortable"}
        )
        self.user.config.data = {"plugins": {"netbox_planning": {"kanban": "broken"}}}  # set() refuses this shape
        self.user.config.save()
        self.assertEqual(display_options(self.user)["density"], "comfortable")

    def test_display_endpoint_is_netbox_user_config(self):
        self.board_user()
        config = self.kanban().context["config"]
        self.assertEqual(config["displayUrl"], reverse("users-api:userconfig-list"))
        self.assertEqual(config["displayPreference"], DISPLAY_PREFERENCE)

    def test_quick_add_opens_on_demand_and_follows_permissions(self):
        self.board_user("add")
        content = self.kanban().content.decode()
        statuses = self.board.statuses.count()
        self.assertEqual(content.count('class="btn btn-sm btn-ghost-secondary w-100 nbp-quick-add-open'), statuses)
        self.assertEqual(content.count('aria-controls="nbp-quick-add-form-'), 2 * statuses)  # header + and footer
        self.assertIn("Task title, then Enter (Esc cancels)", content)
        viewer = User.objects.create_user(username="viewer-only")
        self.board_user(user=viewer)
        self.client.force_login(viewer)
        self.assertNotIn("nbp-quick-add-open", self.kanban().content.decode())

    def test_column_header_is_a_heading_with_colour_and_count(self):
        self.board_user()
        self.make(["A", "B"])
        response = self.kanban()
        self.assertContains(response, f'<h2 class="nbp-column-title" id="nbp-column-title-{self.todo.pk}">To do</h2>')
        self.assertContains(response, f'<span class="nbp-status-dot" style="background-color: #{self.todo.color}"')
        self.assertContains(response, 'data-count="2" aria-label="2 tasks">2</span>')

    def test_chip_text_and_links_are_escaped(self):
        self.board_user()
        response = self.kanban("?q=%3Cimg+src%3Dx+onerror%3Dalert(1)%3E&priority=high")
        content = response.content.decode()
        self.assertNotIn("<img src=x", content)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", content)
        # The remove link of the priority chip keeps the search, URL-encoded.
        self.assertIn("?q=%3Cimg+src%3Dx+onerror%3Dalert%281%29%3E", content)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ColumnMenuTest(PermissionMixin, BoardFixture, TestCase):
    """The toolbar's ⋮ menu replaces the permanent "Add column" column; each action has its own permission."""

    def kanban(self):
        return self.client.get(reverse(KANBAN, args=[self.board.pk])).content.decode()

    def test_no_column_reserved_for_management(self):
        self.board_user()
        self.grant(TaskStatus, ["add"])
        content = self.kanban()
        self.assertNotIn('class="nbp-column nbp-add-column', content)
        self.assertEqual(content.count('data-testid="kanban-column"'), self.board.statuses.count())

    def test_actions_follow_their_own_permissions(self):
        # Board and tasks only: no status permission, no menu at all.
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        content = self.kanban()
        self.assertNotIn('data-testid="kanban-more"', content)
        # View statuses: "Manage columns" only.
        self.grant(TaskStatus, ["view"])
        content = self.kanban()
        self.assertIn('data-testid="kanban-manage-columns"', content)
        self.assertIn(f"{reverse('plugins:netbox_planning:taskstatus_list')}?board_id={self.board.pk}", content)
        self.assertNotIn('data-testid="kanban-add-column-name"', content)
        self.assertNotIn('id="nbp-add-column-form"', content)
        # Add statuses without view: "Add column" only.
        ObjectPermission.objects.filter(object_types__model="taskstatus").delete()
        self.user.__dict__.pop("_object_perm_cache", None)
        self.grant(TaskStatus, ["add"])
        content = self.kanban()
        self.assertIn('data-testid="kanban-add-column-name"', content)
        self.assertIn('form="nbp-add-column-form"', content)
        self.assertNotIn('data-testid="kanban-manage-columns"', content)
        self.assertIn('aria-label="More board actions"', content)

    def test_add_column_form_posts_to_the_board(self):
        self.board_user()
        self.grant(TaskStatus, ["add"])
        content = self.kanban()
        action = reverse("plugins:netbox_planning:board_add_column", args=[self.board.pk])
        self.assertIn(f'action="{action}" id="nbp-add-column-form"', content)
        # The inputs belong to that POST form, never to the filter form (GET) they sit in.
        self.assertEqual(content.count('form="nbp-add-column-form"'), 2)

    def test_constrained_add_permission_is_enforced_on_the_server(self):
        self.board_user()
        self.grant(TaskStatus, ["add"], {"board__slug": "other"})
        url = reverse("plugins:netbox_planning:board_add_column", args=[self.board.pk])
        response = self.client.post(url, {"name": "Sneaky"}, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TaskStatus.objects.filter(name="Sneaky").exists())


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ClosedLabelTest(PermissionMixin, BoardFixture, TestCase):
    """A cancelled task never reads "Done": the label follows the status group, not the status name."""

    def cards(self, user=None):
        from netbox_planning.services import board as board_service

        tasks = board_service.card_queryset(Task.objects.filter(board=self.board).order_by("pk"))
        return {t.title: t.card.schedule for t in board_service.decorate(user or self.user, tasks)}

    def close(self, title, status):
        task = Task.objects.create(board=self.board, status=self.todo, title=title)
        task.status = status
        task.save()  # sets closed_at
        return task

    def test_completed_cancelled_and_custom_statuses(self):
        self.board_user()
        cancelled = TaskStatus.objects.create(board=self.board, name="Cancelled", group="cancelled", weight=900)
        # Names that say the opposite of their group: the group decides.
        shipped = TaskStatus.objects.create(board=self.board, name="Shipped", group="completed", weight=910)
        misleading = TaskStatus.objects.create(board=self.board, name="Done (dropped)", group="cancelled", weight=920)
        self.close("A", self.done)
        self.close("B", cancelled)
        self.close("C", shipped)
        self.close("D", misleading)
        labels = self.cards()
        day = Task.objects.get(title="A").closed_at.date().isoformat()
        self.assertEqual(
            (labels["A"].text, labels["A"].tone, labels["A"].closed), (f"Done {day}", "success", "completed")
        )
        self.assertEqual(
            (labels["B"].text, labels["B"].tone, labels["B"].closed), (f"Cancelled {day}", "muted", "cancelled")
        )
        self.assertEqual(labels["C"].text, f"Done {day}")
        self.assertEqual((labels["D"].text, labels["D"].closed), (f"Cancelled {day}", "cancelled"))
        self.assertFalse(any(label.overdue for label in labels.values()))

    def test_hidden_status_reads_closed(self):
        cancelled = TaskStatus.objects.create(board=self.board, name="Cancelled", group="cancelled", weight=900)
        self.close("B", cancelled)
        self.close("A", self.done)
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])  # no permission to view statuses
        labels = self.cards()
        self.assertTrue(labels["A"].text.startswith("Closed ") and labels["A"].closed == "closed")
        self.assertTrue(labels["B"].text.startswith("Closed ") and labels["B"].tone == "muted")

    def test_board_shows_the_cancelled_label_and_icon(self):
        self.board_user()
        cancelled = TaskStatus.objects.create(board=self.board, name="Cancelled", group="cancelled", weight=900)
        self.close("Dropped", cancelled)
        content = self.client.get(reverse(KANBAN, args=[self.board.pk])).content.decode()
        card = content.split('data-title="Dropped"', 1)[1].split('class="card nbp-card', 1)[0]
        self.assertIn("mdi-cancel", card)
        self.assertIn("Cancelled 20", card)
        self.assertNotIn("Done", card)
        self.assertIn('<i class="mdi mdi-cancel text-secondary" title="Cancelled"', content)  # column header

    def test_open_tasks_unchanged(self):
        self.board_user()
        Task.objects.create(board=self.board, status=self.todo, title="Open")
        self.assertIsNone(self.cards()["Open"])  # no dates: no label
