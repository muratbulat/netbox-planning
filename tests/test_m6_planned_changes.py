"""
M6 planned changes: services.planned_changes and the REST API (API_SPECIFICATION 4, SECURITY_AND_PERMISSIONS 1.2,
T1-T6, T15). Targets are synthetic dcim objects created in the test database.
"""

import datetime
import os

from core.models import ObjectChange, ObjectType
from dcim.models import Site
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings
from django.urls import reverse
from extras.models import CustomField, JournalEntry
from rest_framework.test import APIClient
from tenancy.models import Tenant
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token, User
from utilities.testing import TestCase

from netbox_planning.choices import PlannedChangeStateChoices as S
from netbox_planning.filtersets import PlannedChangeFilterSet
from netbox_planning.models import Board, MaintenanceImpact, MaintenanceWindow, PlannedChange, Task, TaskObject
from netbox_planning.services import planned_changes as svc
from netbox_planning.signals import planned_change_applied

LIST = reverse("plugins-api:netbox_planning-api:plannedchange-list")


def detail(change, action=None):
    name = "plannedchange-detail" if action is None else f"plannedchange-{action}"
    return reverse(f"plugins-api:netbox_planning-api:{name}", args=[change.pk])


class Fixture(TestCase):
    user_permissions = ()

    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.task = Task.objects.create(
            board=cls.board,
            title="Re-home sites",
            status=cls.board.statuses.first(),
            due_date=datetime.date(2030, 1, 10),
        )
        cls.hidden_task = Task.objects.create(board=cls.board, title="Hidden task", status=cls.board.statuses.first())
        cls.site = Site.objects.create(name="PC Site A", slug="pc-site-a", description="old")
        cls.hidden_site = Site.objects.create(name="PC Hidden site", slug="pc-hidden")
        cls.tenant = Tenant.objects.create(name="PC Tenant", slug="pc-tenant")
        cls.hidden_tenant = Tenant.objects.create(name="PC Hidden tenant", slug="pc-hidden-tenant")
        cls.approver = User.objects.create_user(username="pc-approver")

    def grant(self, model, actions, constraints=None, user=None):
        user = user or self.user
        perm = ObjectPermission.objects.create(
            name=f"pc {model._meta.label_lower} {ObjectPermission.objects.count()}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(user)
        user.__dict__.pop("_object_perm_cache", None)
        return perm

    def planner(self, user=None):
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a task is seen only through a viewable board.
        self.grant(Board, ["view"], user=user)
        self.grant(Task, ["view"], {"title": "Re-home sites"}, user=user)
        self.grant(Site, ["view"], {"slug": "pc-site-a"}, user=user)
        self.grant(Tenant, ["view"], {"slug": "pc-tenant"}, user=user)
        self.grant(PlannedChange, ["view", "add", "change", "delete"], user=user)

    def plan(self, **payload):
        return svc.plan(
            self.user,
            self.task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload=payload or {"description": "new"},
        )


class PlanTest(Fixture):
    def test_plan_records_diff_before_display_and_links_the_target(self):
        self.planner()
        change = svc.plan(
            self.user,
            self.task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload={"description": "new", "name": "PC Site A", "tenant": self.tenant.pk},
            note="window 1",
        )
        self.assertEqual(change.state, S.PLANNED)
        self.assertEqual(change.payload, {"description": "new", "tenant": self.tenant.pk})  # unchanged name dropped
        self.assertEqual(change.before, {"description": "old", "tenant": None})
        rows = {r["field"]: r for r in change.display}
        self.assertEqual((rows["description"]["from"], rows["description"]["to"]), ("old", "new"))
        self.assertEqual(rows["tenant"]["to"], "PC Tenant")
        self.assertEqual(change.effective_date, datetime.date(2030, 1, 10))
        self.assertTrue(TaskObject.objects.filter(task=self.task, object_id=self.site.pk).exists())
        self.site.refresh_from_db()
        self.assertEqual(self.site.description, "old")  # nothing written to the target

    def test_secret_and_read_only_keys_are_stripped(self):
        self.planner()
        with self.assertRaisesMessage(ValidationError, "None of the submitted fields can be planned."):
            svc.plan(self.user, self.task, object_type="dcim.site", object_id=self.site.pk, payload={"api_token": "x"})
        change = svc.plan(
            self.user,
            self.task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload={"description": "new", "password": "hunter2", "id": 99},
        )
        self.assertEqual(change.payload, {"description": "new"})

    def test_refusals(self):
        self.planner()
        nothing_changed = "No field differs from its current value, so no change was planned."
        with self.assertRaisesMessage(ValidationError, nothing_changed):
            self.plan(description="old")
        with self.assertRaisesMessage(ValidationError, "Users, groups and permissions cannot be changed"):
            svc.plan(self.user, self.task, object_type="users.user", object_id=self.user.pk, payload={"x": 1})
        for denied in ("extras.script", "core.job", "netbox_planning.task", "extras.eventrule"):
            with self.assertRaises(ValidationError, msg=denied):
                svc.plan(self.user, self.task, object_type=denied, object_id=1, payload={"name": "x"})
        with self.assertRaisesMessage(ValidationError, "Unknown object type."):
            svc.plan(self.user, self.task, object_type="nope.nothing", object_id=1, payload={"name": "x"})
        with self.assertRaisesMessage(ValidationError, "Choose the object this change edits."):
            svc.plan(self.user, self.task, object_type="dcim.site", kind="update", payload={"name": "x"})
        with self.assertRaisesMessage(ValidationError, "Enter at least one field value."):
            svc.plan(self.user, self.task, object_type="dcim.site", object_id=self.site.pk, payload={})

    def test_hidden_and_missing_targets_get_the_same_answer(self):
        self.planner()
        for object_id in (self.hidden_site.pk, 999999):
            no_view = "You do not have permission to view this object, so no change can be planned for it."
            with self.assertRaisesMessage(PermissionDenied, no_view):
                svc.plan(self.user, self.task, object_type="dcim.site", object_id=object_id, payload={"name": "x"})

    def test_hidden_related_object_reads_like_a_missing_one(self):
        self.planner()
        messages = []
        for pk in (self.hidden_tenant.pk, 999999):
            with self.assertRaises(ValidationError) as ctx:
                self.plan(tenant=pk)
            messages.append(str(ctx.exception).replace(str(pk), "N"))
        self.assertEqual(messages[0], messages[1])

    def test_needs_add_permission_and_a_visible_task(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"], {"title": "Re-home sites"})
        self.grant(Site, ["view"])
        with self.assertRaises(PermissionDenied):
            self.plan()
        self.grant(PlannedChange, ["add"])
        with self.assertRaises(PermissionDenied):
            svc.plan(
                self.user, self.hidden_task, object_type="dcim.site", object_id=self.site.pk, payload={"name": "x"}
            )

    def test_create_kind(self):
        self.planner()
        change = svc.plan(self.user, self.task, object_type="dcim.site", payload={"name": "PC New", "slug": "pc-new"})
        self.assertEqual(change.kind, "create")
        self.assertIsNone(change.object_id)
        self.assertFalse(Site.objects.filter(slug="pc-new").exists())


@override_settings(PLUGINS_CONFIG={"netbox_planning": {"require_approval": True, "allow_self_approval": False}})
class LifecycleTest(Fixture):
    def setUp(self):
        super().setUp()
        self.planner()
        self.change = self.plan()
        self.grant(Board, ["view"], user=self.approver)
        self.grant(Task, ["view"], {"title": "Re-home sites"}, user=self.approver)
        self.grant(Site, ["view"], user=self.approver)
        self.grant(PlannedChange, ["view", "approve"], user=self.approver)

    def test_four_eyes(self):
        self.grant(PlannedChange, ["approve"])
        with self.assertRaisesMessage(PermissionDenied, "You can't approve a change you planned yourself."):
            svc.approve(self.user, self.change)
        change = svc.approve(self.approver, self.change, "ok")
        self.assertEqual((change.state, change.approved_by), (S.APPROVED, self.approver))
        self.assertTrue(
            JournalEntry.objects.filter(assigned_object_id=self.task.pk, comments__contains="approved").exists()
        )
        with self.assertRaises(ValidationError):
            svc.approve(self.approver, change)

    def test_branch_guard_refuses_apply_while_a_branch_is_active(self):
        from unittest import mock

        svc.approve(self.approver, self.change)
        self.grant(Site, ["change"], {"slug": "pc-site-a"})
        with mock.patch.object(svc, "_branch_active", return_value=True), self.assertRaises(ValidationError):
            svc.apply(self.user, self.change, confirm=True)
        self.change.refresh_from_db()
        self.site.refresh_from_db()
        self.assertEqual((self.change.state, self.site.description), (S.APPROVED, "old"))

    def test_apply_requires_approval_confirm_and_target_permission(self):
        with self.assertRaises(ValidationError):
            svc.apply(self.user, self.change)  # no confirm
        with self.assertRaisesMessage(ValidationError, "needs approval"):
            svc.apply(self.user, self.change, confirm=True)
        svc.approve(self.approver, self.change)
        with self.assertRaises(PermissionDenied):
            svc.apply(self.user, self.change, confirm=True)  # no change on the site
        self.grant(Site, ["change"], {"slug": "pc-site-a"})
        received = []
        planned_change_applied.connect(lambda sender, change, user, **kw: received.append(change.pk), weak=False)
        with self.captureOnCommitCallbacks(execute=True):
            change = svc.apply(self.user, self.change, confirm=True)
        self.assertEqual(change.state, S.APPLIED)
        self.site.refresh_from_db()
        self.assertEqual(self.site.description, "new")
        record = ObjectChange.objects.filter(changed_object_id=self.site.pk, changed_object_type__model="site").latest(
            "time"
        )
        self.assertEqual(record.user, self.user)
        self.assertEqual(record.request_id, change.request_id)
        self.assertTrue(
            JournalEntry.objects.filter(assigned_object_id=self.site.pk, comments__contains="Applied").exists()
        )
        # The task journal (readable by everyone who may view the task) does not name the target.
        task_entry = JournalEntry.objects.get(assigned_object_id=self.task.pk, comments__contains="applied.")
        self.assertNotIn(self.site.name, task_entry.comments)
        self.assertEqual(received, [change.pk])
        with self.assertRaises(ValidationError):
            svc.apply(self.user, change, confirm=True)  # no double apply

    def test_post_write_scope_check_rolls_back(self):
        svc.approve(self.approver, self.change)
        self.grant(Site, ["change"], {"description": "old"})  # the result leaves the scope
        with self.assertRaises(PermissionDenied):
            svc.apply(self.user, self.change, confirm=True)
        self.site.refresh_from_db()
        self.assertEqual(self.site.description, "old")
        self.change.refresh_from_db()
        self.assertEqual(self.change.state, S.APPROVED)

    def test_stale_target_needs_overwrite(self):
        svc.approve(self.approver, self.change)
        self.grant(Site, ["change"])
        Site.objects.filter(pk=self.site.pk).update(description="edited meanwhile")
        with self.assertRaises(svc.ApplyStale) as ctx:
            svc.apply(self.user, self.change, confirm=True)
        self.assertEqual(ctx.exception.fields, ["description"])
        change = svc.apply(self.user, self.change, confirm=True, overwrite=True)
        self.assertEqual(change.state, S.APPLIED)
        self.assertEqual(change.before["overwritten:description"], "edited meanwhile")

    def test_deleted_target_fails_closed(self):
        svc.approve(self.approver, self.change)
        self.grant(Site, ["change"])
        TaskObject.objects.filter(object_id=self.site.pk).delete()
        Site.objects.filter(pk=self.site.pk).delete()
        change = svc.apply(self.user, self.change, confirm=True)
        self.assertEqual((change.state, change.failure), (S.FAILED, "The object this change targets has been deleted."))

    def test_revoke_cancel_update_delete(self):
        svc.approve(self.approver, self.change)
        change = svc.update(self.user, self.change, planned_for=datetime.date(2030, 2, 1))
        self.assertEqual(change.state, S.PLANNED)  # a new date revokes the approval
        svc.approve(self.approver, change)
        change = svc.revoke(self.approver, change)
        self.assertEqual(change.state, S.PLANNED)
        with self.assertRaisesMessage(ValidationError, "target and payload of a planned change are fixed"):
            svc.update(self.user, change, payload={"x": 1})
        change = svc.cancel(self.user, change, "not needed")
        self.assertEqual(change.state, S.CANCELLED)
        with self.assertRaisesMessage(ValidationError, "kept as a record"):
            svc.delete(self.user, change)

    def test_create_apply_creates_the_object(self):
        self.grant(Site, ["add"])
        with override_settings(PLUGINS_CONFIG={"netbox_planning": {"require_approval": False}}):
            change = svc.plan(
                self.user, self.task, object_type="dcim.site", payload={"name": "PC New", "slug": "pc-new"}
            )
            change = svc.apply(self.user, change, confirm=True)
        site = Site.objects.get(slug="pc-new")
        self.assertEqual((change.state, change.created_object_id), (S.APPLIED, site.pk))


class VisibilityAndChecksTest(Fixture):
    def test_restrict_hides_changes_with_hidden_task_or_target(self):
        visible = svc.plan(
            self.user_superuser(),
            self.task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload={"description": "x"},
        )
        hidden_target = svc.plan(
            self.user_superuser(),
            self.task,
            object_type="dcim.site",
            object_id=self.hidden_site.pk,
            payload={"description": "x"},
        )
        hidden_task = svc.plan(
            self.user_superuser(),
            self.hidden_task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload={"description": "y"},
        )
        self.planner()
        pks = set(PlannedChange.objects.restrict(self.user, "view").values_list("pk", flat=True))
        self.assertIn(visible.pk, pks)
        self.assertNotIn(hidden_target.pk, pks)
        self.assertNotIn(hidden_task.pk, pks)
        # Overlap warnings name only visible changes.
        conflicts = svc.checks(self.user, [visible])[visible.pk]["conflicts"]
        self.assertEqual([c for c in conflicts if c["type"] == "overlap"], [])

    def user_superuser(self):
        user, _created = User.objects.get_or_create(username="pc-admin", defaults={"is_superuser": True})
        return user

    def test_overlap_freeze_and_past(self):
        admin = self.user_superuser()
        a = svc.plan(admin, self.task, object_type="dcim.site", object_id=self.site.pk, payload={"description": "a"})
        b = svc.plan(admin, self.task, object_type="dcim.site", object_id=self.site.pk, payload={"description": "b"})
        b.planned_for = datetime.date(2020, 1, 1)
        b.save()
        window = MaintenanceWindow.objects.create(
            name="PC freeze",
            change_freeze=True,
            starts_at=datetime.datetime(2030, 1, 9, tzinfo=datetime.UTC),
            ends_at=datetime.datetime(2030, 1, 12, tzinfo=datetime.UTC),
        )
        MaintenanceImpact.objects.create(window=window, object_type=a.object_type, object_id=self.site.pk)
        result = svc.checks(admin, [a, b])
        types_a = {c["type"] for c in result[a.pk]["conflicts"]}
        types_b = {c["type"] for c in result[b.pk]["conflicts"]}
        self.assertEqual(types_a, {"overlap", "freeze"})
        self.assertEqual(types_b, {"overlap", "past"})


class APITest(Fixture):
    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_create_detail_update_and_actions(self):
        self.planner()
        response = self.api.post(
            LIST,
            {
                "task": self.task.pk,
                "object_type": "dcim.site",
                "object_id": self.site.pk,
                "payload": {"description": "n"},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["state"]["value"], "planned")
        self.assertEqual(body["object"]["display"], "PC Site A")
        self.assertEqual(body["stale"], False)
        change = PlannedChange.objects.get(pk=body["id"])
        response = self.api.patch(detail(change), {"payload": {"description": "z"}}, format="json")
        self.assertEqual(response.status_code, 400)
        response = self.api.patch(detail(change), {"note": "later"}, format="json")
        self.assertEqual((response.status_code, response.json()["note"]), (200, "later"))
        self.assertEqual(self.api.get(detail(change, "preview")).json()["live"], {"description": "old"})
        self.assertEqual(self.api.post(detail(change, "approve"), {}, format="json").status_code, 403)
        response = self.api.post(detail(change, "apply"), {"confirm": True}, format="json")
        self.assertEqual(response.status_code, 400)  # approval required
        self.assertEqual(self.api.post(detail(change, "cancel"), {"reason": "x"}, format="json").status_code, 200)
        self.assertEqual(self.api.delete(detail(change)).status_code, 400)

    def test_errors_and_hidden_rows(self):
        self.planner()
        response = self.api.post(
            LIST,
            {
                "task": self.task.pk,
                "object_type": "dcim.site",
                "object_id": self.hidden_site.pk,
                "payload": {"name": "x"},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        response = self.api.post(
            LIST,
            {"task": self.task.pk, "object_type": "users.user", "object_id": 1, "payload": {"x": 1}},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        hidden = PlannedChange.objects.create(
            task=self.task,
            object_type=ObjectType.objects.get_for_model(Site),
            object_id=self.hidden_site.pk,
            payload={},
        )
        self.assertEqual(self.api.get(detail(hidden)).status_code, 404)
        self.assertNotIn(hidden.pk, [row["id"] for row in self.api.get(LIST).json()["results"]])
        self.assertEqual(self.api.get(LIST + "map/").json(), {"targets": {}})

    def test_stale_apply_returns_409(self):
        self.planner()
        self.grant(Site, ["change"])
        with override_settings(PLUGINS_CONFIG={"netbox_planning": {"require_approval": False}}):
            change = self.plan()
            Site.objects.filter(pk=self.site.pk).update(description="meanwhile")
            response = self.api.post(detail(change, "apply"), {"confirm": True}, format="json")
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["stale_fields"], ["description"])
            response = self.api.post(detail(change, "apply"), {"confirm": True, "overwrite": True}, format="json")
            self.assertEqual((response.status_code, response.json()["state"]["value"]), (200, "applied"))


@override_settings(
    EXEMPT_VIEW_PERMISSIONS=[],
    LOGIN_REQUIRED=True,
    PLUGINS_CONFIG={"netbox_planning": {"require_approval": False, "calendar_max_days": 400}},
)
class UITest(Fixture):
    def plan_url(self, site):
        return reverse("plugins:netbox_planning:plannedchange_plan") + f"?object_type=dcim.site&object_id={site.pk}"

    def test_plan_form_records_only_picked_fields(self):
        self.planner()
        response = self.client.get(self.plan_url(self.site))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("This object is not modified now", body)
        self.assertIn('data-field="description"', body)
        self.assertNotIn("PC Hidden tenant", body)  # the target form's selectors are API-driven
        data = {
            "object_type": "dcim.site",
            "object_id": self.site.pk,
            "task": self.task.pk,
            "plan_fields": ["description"],
            "target-name": "PC Site A renamed",  # not picked: ignored
            "target-slug": "pc-site-a",
            "target-status": "active",
            "target-description": "planned",
            "target-time_zone": "",
        }
        response = self.client.post(reverse("plugins:netbox_planning:plannedchange_plan"), data)
        self.assertEqual(response.status_code, 302, response.content.decode()[-2000:])
        change = PlannedChange.objects.get()
        self.assertEqual(change.payload, {"description": "planned"})
        self.site.refresh_from_db()
        self.assertEqual((self.site.name, self.site.description), ("PC Site A", "old"))

    def test_plan_form_hides_hidden_targets(self):
        self.planner()
        self.assertEqual(self.client.get(self.plan_url(self.hidden_site)).status_code, 404)

    def test_detail_tab_badge_apply_and_calendar(self):
        self.planner()
        self.grant(Site, ["change"])
        change = self.plan()
        body = self.client.get(change.get_absolute_url()).content.decode()
        self.assertIn('data-testid="pc-diff"', body)
        self.assertIn('data-testid="pc-apply"', body)
        tab = reverse("dcim:site_planned_changes", kwargs={"pk": self.site.pk})
        self.assertIn(change.get_absolute_url(), self.client.get(tab).content.decode())
        site_page = self.client.get(self.site.get_absolute_url()).content.decode()
        self.assertIn('data-testid="planned-changes-alert"', site_page)
        self.assertIn("1 planned change", site_page)
        self.assertIn('data-testid="planning-plan-change-button"', site_page)
        events = self.client.get(
            reverse("plugins-api:netbox_planning-api:calendar") + "?start=2030-01-01&end=2030-02-01&format=fullcalendar"
        ).json()
        self.assertIn(f"change-{change.pk}", [e["id"] for e in events])
        apply_url = reverse("plugins:netbox_planning:plannedchange_apply", kwargs={"pk": change.pk})
        self.assertEqual(self.client.get(apply_url).status_code, 200)
        response = self.client.post(apply_url, {"confirm": "on"})
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.state, S.APPLIED)

    def test_hidden_change_pages_are_404(self):
        self.planner()
        hidden = PlannedChange.objects.create(
            task=self.task,
            object_type=ObjectType.objects.get_for_model(Site),
            object_id=self.hidden_site.pk,
            payload={},
        )
        for name in ("plannedchange", "plannedchange_edit", "plannedchange_apply", "plannedchange_delete"):
            url = reverse(f"plugins:netbox_planning:{name}", kwargs={"pk": hidden.pk})
            self.assertEqual(self.client.get(url).status_code, 404, name)
        url = reverse("plugins:netbox_planning:plannedchange_cancel", kwargs={"pk": hidden.pk})
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertNotIn(
            "PC Hidden site", self.client.get(reverse("plugins:netbox_planning:plannedchange_list")).content.decode()
        )


class SecurityReviewTest(Fixture):
    """Security review of M6 (2026-12-04): oracles and per-viewer names."""

    def test_attribute_lookups_are_refused(self):
        self.planner()
        with self.assertRaisesMessage(ValidationError, "Give related objects by their numeric ID."):
            self.plan(tenant={"name": "PC Hidden tenant"})

    def test_related_names_are_shown_per_viewer(self):
        admin, _created = User.objects.get_or_create(username="pc-admin", defaults={"is_superuser": True})
        change = svc.plan(
            admin, self.task, object_type="dcim.site", object_id=self.site.pk, payload={"tenant": self.hidden_tenant.pk}
        )
        self.planner()  # may view the site and the task, not the hidden tenant
        rows = svc.display_rows(self.user, change)
        self.assertEqual(rows[0]["to"], "Restricted object")
        self.assertNotIn("PC Hidden tenant", self.client.get(change.get_absolute_url()).content.decode())
        self.assertNotIn("PC Hidden tenant", str(APIClientFor(self.user).get(detail(change)).json()))

    def test_gfk_target_must_be_visible(self):
        from dcim.models import Device, DeviceRole, DeviceType, Interface, Manufacturer
        from ipam.models import IPAddress

        manufacturer = Manufacturer.objects.create(name="PC M", slug="pc-m")
        device_type = DeviceType.objects.create(manufacturer=manufacturer, model="PC T", slug="pc-t")
        role = DeviceRole.objects.create(name="PC R", slug="pc-r")
        device = Device.objects.create(name="pc-dev", site=self.site, device_type=device_type, role=role)
        hidden_if = Interface.objects.create(device=device, name="pc-hidden0", type="1000base-t")
        ip = IPAddress.objects.create(address="192.0.2.10/24")
        self.grant(Board, ["view"])
        self.grant(Task, ["view"], {"title": "Re-home sites"})
        self.grant(IPAddress, ["view"])
        self.grant(PlannedChange, ["add", "view"])
        payload = {"assigned_object_type": "dcim.interface", "assigned_object_id": hidden_if.pk}
        with self.assertRaises(ValidationError) as hidden:
            svc.plan(self.user, self.task, object_type="ipam.ipaddress", object_id=ip.pk, payload=payload)
        payload["assigned_object_id"] = 999999
        with self.assertRaises(ValidationError) as missing:
            svc.plan(self.user, self.task, object_type="ipam.ipaddress", object_id=ip.pk, payload=payload)
        self.assertEqual(
            str(hidden.exception).replace(str(hidden_if.pk), "N"), str(missing.exception).replace("999999", "N")
        )

    def object_custom_fields(self):
        """An object and a multi-object custom field on sites, both referencing tenants."""
        tenant_type = ObjectType.objects.get_for_model(Tenant)
        for name, kind in (("pc_obj", "object"), ("pc_multi", "multiobject")):
            field = CustomField.objects.create(name=name, type=kind, related_object_type=tenant_type)
            field.object_types.add(ObjectType.objects.get_for_model(Site))

    def test_hidden_custom_field_object_reads_like_a_missing_one(self):
        self.object_custom_fields()
        self.planner()
        for name, wrap in (("pc_obj", int), ("pc_multi", lambda pk: [pk])):
            messages = []
            for pk in (self.hidden_tenant.pk, 999999):
                with self.assertRaises(ValidationError, msg=name) as ctx:
                    self.plan(custom_fields={name: wrap(pk)})
                messages.append(str(ctx.exception).replace(str(pk), "N"))
            self.assertEqual(messages[0], messages[1])
        change = self.plan(custom_fields={"pc_obj": self.tenant.pk, "pc_multi": [self.tenant.pk]})
        self.assertEqual(change.payload, {"custom_fields": {"pc_obj": self.tenant.pk, "pc_multi": [self.tenant.pk]}})

    def test_custom_field_attribute_lookups_are_refused(self):
        self.object_custom_fields()
        self.planner()
        lookup = {"name": "PC Tenant"}
        for value in ({"pc_obj": lookup}, {"pc_multi": [lookup]}):
            with self.assertRaisesMessage(ValidationError, "Give related objects by their numeric ID."):
                self.plan(custom_fields=value)

    def test_apply_refuses_a_custom_field_object_hidden_from_the_applier(self):
        self.object_custom_fields()
        planner, approver = (User.objects.create(username=f"pc-super{i}", is_superuser=True) for i in (1, 2))
        change = svc.plan(
            planner,
            self.task,
            object_type="dcim.site",
            object_id=self.site.pk,
            payload={"custom_fields": {"pc_obj": self.hidden_tenant.pk}},
        )
        svc.approve(approver, change)
        self.planner()
        self.grant(Site, ["change"], {"slug": "pc-site-a"})
        change = svc.apply(self.user, change, confirm=True)
        self.assertEqual(change.state, S.FAILED)
        self.assertNotIn("PC Hidden tenant", change.failure)
        self.site.refresh_from_db()
        self.assertIsNone(self.site.custom_field_data.get("pc_obj"))

    def test_post_actions_on_hidden_changes_are_404(self):
        self.planner()
        self.grant(PlannedChange, ["approve"])
        hidden = PlannedChange.objects.create(
            task=self.task,
            object_type=ObjectType.objects.get_for_model(Site),
            object_id=self.hidden_site.pk,
            payload={},
        )
        api = APIClientFor(self.user)
        for action in ("approve", "revoke", "apply", "cancel"):
            self.assertEqual(
                api.post(detail(hidden, action), {"confirm": True}, format="json").status_code, 404, action
            )


def APIClientFor(user):  # noqa: N802 - reads like a class
    client = APIClient()
    client.force_authenticate(user)
    return client


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class GraphQLTest(Fixture):
    def test_list_hides_changes_and_names(self):
        admin, _created = User.objects.get_or_create(username="pc-admin", defaults={"is_superuser": True})
        visible = svc.plan(
            admin, self.task, object_type="dcim.site", object_id=self.site.pk, payload={"tenant": self.hidden_tenant.pk}
        )
        svc.plan(admin, self.task, object_type="dcim.site", object_id=self.hidden_site.pk, payload={"description": "x"})
        self.planner()
        query = "{ planning_planned_change_list { id state display task { id } } }"
        token = Token.objects.create(user=self.user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        response = client.post(reverse("graphql"), {"query": query}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        rows = response.json()["data"]["planning_planned_change_list"]
        self.assertEqual([int(r["id"]) for r in rows], [visible.pk])
        self.assertEqual(rows[0]["display"][0]["to"], "Restricted object")
        self.assertNotIn("PC Hidden", response.content.decode())


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class TaskRelatedVisibilityTest(Fixture):
    """M7 backlog: the task page and list name boards, statuses, milestones and windows only if visible."""

    def setUp(self):
        super().setUp()
        from netbox_planning.models import Milestone

        milestone = Milestone.objects.create(board=self.board, name="PC Secret milestone", due_date="2030-01-01")
        window = MaintenanceWindow.objects.create(
            name="PC Secret window",
            starts_at=datetime.datetime(2030, 1, 9, tzinfo=datetime.UTC),
            ends_at=datetime.datetime(2030, 1, 10, tzinfo=datetime.UTC),
        )
        Task.objects.filter(pk=self.task.pk).update(milestone=milestone, maintenance_window=window)
        self.board.name = "PC Secret board"
        self.board.save()
        self.task.status.name = "PC Secret status"
        self.task.status.save()
        self.list_url = reverse("plugins:netbox_planning:task_list")

    def bodies(self):
        page = self.client.get(self.task.get_absolute_url())
        listing = self.client.get(self.list_url).content.decode()
        export = self.client.get(self.list_url + "?export=table").content.decode()
        return page, listing, export

    def test_hidden_status_milestone_window_are_not_named(self):
        """The task and its board are visible; the status, milestone and window are not and are not named."""
        self.grant(Board, ["view"])
        self.grant(Task, ["view"], {"title": "Re-home sites"})
        page, listing, export = self.bodies()
        self.assertEqual(page.status_code, 200)
        for body in (page.content.decode(), listing, export):
            for secret in ("PC Secret status", "PC Secret milestone", "PC Secret window"):
                self.assertNotIn(secret, body)
        self.assertIn("Re-home sites", listing)
        self.assertIn("PC Secret board", listing)  # the viewer may see the board

    def test_task_of_a_hidden_board_is_neither_opened_nor_listed(self):
        """Parent visibility (SECURITY_AND_PERMISSIONS 1.4): without view on the board, nothing of the task shows."""
        self.grant(Task, ["view"], {"title": "Re-home sites"})
        page, listing, export = self.bodies()
        self.assertEqual(page.status_code, 404)
        for body in (page.content.decode(), listing, export):
            for secret in ("PC Secret board", "PC Secret status", "PC Secret milestone", "PC Secret window"):
                self.assertNotIn(secret, body)
            self.assertNotIn("Re-home sites", body)


class FilterOracleTest(Fixture):
    """M7 backlog: assignee and team filters must not reveal hidden users' or groups' assignments."""

    def test_hidden_assignee_and_team_match_nothing(self):
        from users.models import Group

        hidden_user = User.objects.create_user(username="pc-hidden-user")
        hidden_team = Group.objects.create(name="PC Hidden team")
        self.task.assignees.add(hidden_user)
        Task.objects.filter(pk=self.task.pk).update(team=hidden_team)
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        api = APIClientFor(self.user)
        url = reverse("plugins-api:netbox_planning-api:task-list")
        for query in (
            f"?assignee={hidden_user.username}",
            f"?assignee_id={hidden_user.pk}",
            f"?team_id={hidden_team.pk}",
        ):
            response = api.get(url + query)
            self.assertEqual((response.status_code, response.json()["count"]), (200, 0), query)
        self.grant(User, ["view"])
        self.assertEqual(api.get(url + f"?assignee={hidden_user.username}").json()["count"], 1)
        self.assertEqual(api.get(url + f"?assignee_id={hidden_user.pk}").json()["count"], 1)
        self.task.assignees.add(self.user)
        self.assertEqual(api.get(url + f"?assignee={self.user.username}").json()["count"], 1)


class TaskRestVisibilityTest(Fixture):
    """M7 nested REST review: hidden related objects and people are null / left out in the task API."""

    def test_hidden_related_objects_are_null(self):
        from users.models import Group

        team = Group.objects.create(name="PC REST team")
        person = User.objects.create_user(username="pc-rest-person")
        self.task.assignees.add(person, self.user)
        Task.objects.filter(pk=self.task.pk).update(team=team)
        self.grant(Task, ["view"])
        api = APIClientFor(self.user)
        url = reverse("plugins-api:netbox_planning-api:task-detail", args=[self.task.pk])
        list_url = reverse("plugins-api:netbox_planning-api:task-list")
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): without view on the board the task is not there at all.
        self.assertEqual(api.get(url).status_code, 404)
        self.assertEqual(api.get(list_url).json()["count"], 0)
        self.grant(Board, ["view"])
        data = api.get(url).json()
        self.assertEqual(data["board"]["id"], self.board.pk)
        self.assertEqual((data["status"], data["team"]), (None, None))
        self.assertEqual([a["id"] for a in data["assignees"]], [self.user.pk])
        listing = api.get(list_url).json()["results"]
        self.assertTrue(listing)
        self.assertTrue(all(row["status"] is None for row in listing))


class QueryBudgetTest(Fixture):
    """Phase 5: planned-change list pages and the REST list (with checks) do not grow with the number of rows."""

    def make(self, count):
        for n in range(count):
            site = Site.objects.create(name=f"PC Budget {self._made + n}", slug=f"pc-budget-{self._made + n}")
            svc.plan(self.user, self.task, object_type="dcim.site", object_id=site.pk, payload={"description": "x"})
        self._made += count

    def measure(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        api = APIClientFor(self.user)
        counts = {}
        for name, call in (
            ("ui list", lambda: self.client.get(reverse("plugins:netbox_planning:plannedchange_list"))),
            (
                "rest list",
                lambda: api.get(reverse("plugins-api:netbox_planning-api:plannedchange-list") + "?with_checks=1"),
            ),
            ("object tab", lambda: self.client.get(reverse("dcim:site", args=[self.site.pk]))),
        ):
            call()  # warm caches
            self.user.__dict__.pop("_object_perm_cache", None)
            with CaptureQueriesContext(connection) as captured:
                response = call()
            self.assertEqual(response.status_code, 200, name)
            counts[name] = len(captured)
        return counts

    def test_query_counts_do_not_depend_on_rows(self):
        self.user.is_superuser = True
        self.user.save()
        self._made = 0
        self.make(2)
        small = self.measure()
        self.make(18)
        large = self.measure()
        if os.environ.get("NBP_REPORT_QUERIES"):
            print(f"\nplanned changes queries: 2 rows {small}, 20 rows {large}")
        for name in small:
            self.assertLessEqual(large[name], small[name] + 2, name)


class EffectiveDateFilterTest(Fixture):
    """UI_UX 6: the list filters by a date range on the effective date (planned for, else the task's due date)."""

    def test_effective_date_range(self):
        self.planner()
        on_due_date = self.plan(description="due")  # effective 2030-01-10 (the task's due date)
        planned = self.plan(description="planned")
        planned.planned_for = datetime.date(2030, 3, 1)
        planned.save()
        undated_task = Task.objects.create(board=self.board, title="Undated", status=self.board.statuses.first())
        undated = PlannedChange.objects.create(
            task=undated_task,
            object_type=on_due_date.object_type,
            object_id=self.site.pk,
            payload={"description": "x"},
            created_by=self.user,
        )
        qs = PlannedChange.objects.all()

        def ids(**params):
            return set(PlannedChangeFilterSet(params, qs).qs.values_list("pk", flat=True))

        self.assertEqual(ids(effective_date_after="2030-02-01"), {planned.pk})
        self.assertEqual(ids(effective_date_before="2030-02-01"), {on_due_date.pk})
        self.assertEqual(
            ids(effective_date_after="2030-01-10", effective_date_before="2030-03-01"), {on_due_date.pk, planned.pk}
        )
        self.assertNotIn(undated.pk, ids(effective_date_after="1900-01-01"))
        self.assertIn(undated.pk, ids())
