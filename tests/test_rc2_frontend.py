"""
0.1.0rc2 frontend: planned-changes panel on the task page, the plan form's *Create a new task* endpoint, and the
planned-change list's Stale column and effective-date range filter.
"""

import datetime

from core.models import ObjectChange
from django.test import override_settings
from django.urls import reverse

from netbox_planning.models import Board, PlannedChange, Task
from netbox_planning.services.tasks import default_status

from . import test_m6_planned_changes as m6

NEW_TASK = reverse("plugins:netbox_planning:plannedchange_new_task")
PLAN = reverse("plugins:netbox_planning:plannedchange_plan")


@override_settings(
    EXEMPT_VIEW_PERMISSIONS=[],
    LOGIN_REQUIRED=True,
    PLUGINS_CONFIG={"netbox_planning": {"require_approval": False, "calendar_max_days": 400}},
)
class FrontendTest(m6.Fixture):
    def plan_url(self):
        return PLAN + f"?object_type=dcim.site&object_id={self.site.pk}"

    def make_change(self):
        """A change planned by a superuser, so the viewer's own permissions are what the page tests exercise."""
        admin = m6.User.objects.create_superuser(username="rc2-admin")
        return m6.svc.plan(
            admin, self.task, object_type="dcim.site", object_id=self.site.pk, payload={"description": "new"}
        )

    # F1: task page panel

    def embedded(self):
        return reverse("plugins:netbox_planning:plannedchange_list") + f"?embedded=True&task_id={self.task.pk}"

    def test_task_page_panel_only_with_view_permission(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(m6.Site, ["view"])
        change = self.make_change()
        url = self.task.get_absolute_url()
        self.assertNotIn(
            f"planned-changes/?embedded=True&task_id={self.task.pk}", self.client.get(url).content.decode()
        )
        self.grant(PlannedChange, ["view"])
        body = self.client.get(url).content.decode()
        self.assertIn(f"planned-changes/?embedded=True&amp;task_id={self.task.pk}", body.replace("&task", "&amp;task"))
        self.assertIn(change.get_absolute_url(), self.client.get(self.embedded()).content.decode())

    def test_task_panel_rows_hide_changes_on_hidden_targets(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.grant(PlannedChange, ["view"])
        self.grant(m6.Site, ["view"], {"slug": "pc-hidden"})
        change = self.make_change()
        self.assertNotIn(change.get_absolute_url(), self.client.get(self.embedded()).content.decode())

    # F2: plan form and the new-task endpoint

    def test_plan_form_offers_the_modal_only_with_add_task(self):
        self.planner()
        self.assertNotIn("nbp-new-task", self.client.get(self.plan_url()).content.decode())
        self.grant(Board, ["view"])
        self.grant(Task, ["add"])
        body = self.client.get(self.plan_url()).content.decode()
        self.assertIn('data-testid="pc-new-task-open"', body)
        self.assertIn(NEW_TASK, body)
        self.assertIn(">NOC<", body)

    def test_new_task_creates_and_returns_json(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view", "add"])
        response = self.client.post(NEW_TASK, {"board": self.board.pk, "title": " Cut over ", "due_date": "2030-02-03"})
        self.assertEqual(response.status_code, 201, response.content)
        task = Task.objects.get(title="Cut over")
        self.assertEqual(response.json(), {"id": task.pk, "display": "Cut over"})
        self.assertEqual((task.created_by, task.due_date), (self.user, datetime.date(2030, 2, 3)))
        self.assertEqual(task.status, default_status(self.board))
        self.assertTrue(ObjectChange.objects.filter(changed_object_id=task.pk, action="create").exists())

    def test_new_task_validation_errors(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["add"])
        response = self.client.post(NEW_TASK, {"board": "", "title": "", "due_date": "nope"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()["errors"]), {"board", "title", "due_date"})
        self.assertFalse(Task.objects.filter(title="").exists())

    def test_new_task_needs_add_permission(self):
        self.grant(Board, ["view"])
        before = Task.objects.count()
        response = self.client.post(NEW_TASK, {"board": self.board.pk, "title": "X"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Task.objects.count(), before)

    def test_new_task_hidden_board_is_a_validation_error(self):
        self.grant(Board, ["view"], {"slug": "other"})
        self.grant(Task, ["add"])
        response = self.client.post(NEW_TASK, {"board": self.board.pk, "title": "X"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("board", response.json()["errors"])
        self.assertFalse(Task.objects.filter(title="X").exists())

    def test_new_task_rolls_back_when_add_constraint_fails(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["add"], {"title": "Allowed"})
        before = Task.objects.count()
        response = self.client.post(NEW_TASK, {"board": self.board.pk, "title": "Not allowed"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Task.objects.count(), before)

    def test_new_task_requires_csrf_and_login(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["add"])
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(NEW_TASK, {"board": self.board.pk, "title": "X"}).status_code, 403)
        self.assertFalse(Task.objects.filter(title="X").exists())
        self.assertEqual(self.client.get(NEW_TASK).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(NEW_TASK, {"board": self.board.pk, "title": "X"}).status_code, 302)
        self.assertFalse(Task.objects.filter(title="X").exists())

    # F3: list column and filters

    def test_list_stale_column_only_with_checks(self):
        self.planner()
        self.grant(m6.Site, ["view"])
        change = self.plan()
        m6.Site.objects.filter(pk=self.site.pk).update(description="changed elsewhere")
        url = reverse("plugins:netbox_planning:plannedchange_list")
        plain = self.client.get(url).content.decode()
        self.assertNotIn("text-bg-warning", plain)
        checked = self.client.get(url + "?with_checks=1").content.decode()
        self.assertIn(change.get_absolute_url(), checked)
        self.assertIn("text-bg-warning", checked)

    def test_list_effective_date_range_filter(self):
        self.planner()
        change = self.plan()  # effective date: the task's due date, 2030-01-10
        url = reverse("plugins:netbox_planning:plannedchange_list")
        inside = self.client.get(url + "?effective_date_after=2030-01-01&effective_date_before=2030-01-31")
        self.assertIn(change.get_absolute_url(), inside.content.decode())
        outside = self.client.get(url + "?effective_date_after=2030-02-01")
        self.assertNotIn(change.get_absolute_url(), outside.content.decode())

    # Impact detail page: a deleted target shows the placeholder, never a name

    def test_impact_page_of_a_deleted_target(self):
        from core.models import ObjectType
        from django.utils import timezone

        from netbox_planning.models import MaintenanceImpact, MaintenanceWindow

        admin = m6.User.objects.create_superuser(username="rc2-impact-admin")
        self.client.force_login(admin)
        now = timezone.now()
        window = MaintenanceWindow.objects.create(
            name="Gone window", starts_at=now, ends_at=now + datetime.timedelta(hours=1)
        )
        impact = MaintenanceImpact.objects.create(window=window, object=self.site)
        m6.Site.objects.filter(pk=self.site.pk).delete()
        MaintenanceImpact.objects.filter(pk=impact.pk).update(
            object_type=ObjectType.objects.get_for_model(m6.Site), object_id=self.site.pk
        )
        response = self.client.get(impact.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Deleted object (", body)
        self.assertIn(f"#{self.site.pk})", body)
        self.assertNotIn("PC Site A", body)
