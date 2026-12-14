"""
0.1.0rc2 backend: ``integration.schedule_maintenance`` (the Python counterpart of REST ingest) and impacts whose
target was deleted (``orphan_impacts``, ``planning_prune_impacts``, the "Deleted object" placeholder).
"""

from io import StringIO

from circuits.models import Provider
from core.models import ObjectChange
from dcim.models import Site
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.urls import reverse

from netbox_planning import integration
from netbox_planning.models import MaintenanceImpact, MaintenanceWindow
from netbox_planning.services import maintenance
from netbox_planning.tables import MaintenanceImpactTable

from .test_maintenance_integration import MaintenanceIntegrationBase, soon

TAKEN = "This provider already has a window with this reference."


class ScheduleBase(MaintenanceIntegrationBase):
    def setUp(self):
        super().setUp()
        self.grant_windows()
        self.grant_impacts()
        self.grant(Provider, ["view"])
        self.see_sites("core", "edge")

    def schedule(self, **extra):
        args = {
            "provider": "fibre-co",
            "external_ref": "FC-1",
            "user": self.user,
            "name": "Splice",
            "starts_at": soon(48),
            "ends_at": soon(52),
            **extra,
        }
        return integration.schedule_maintenance(**args)


class ScheduleMaintenanceTest(ScheduleBase):
    def test_api_version(self):
        self.assertEqual(integration.API_VERSION, "1.1")

    def test_create_then_update_is_idempotent(self):
        window, created = self.schedule(impacts=[self.core])
        self.assertTrue(created)
        self.assertEqual((window.provider, window.external_ref, window.created_by), (self.provider, "FC-1", self.user))
        again, created = self.schedule(provider=self.provider.pk, status="confirmed", impacts=[(self.edge, "degraded")])
        self.assertFalse(created)
        self.assertEqual(again.pk, window.pk)
        again.refresh_from_db()
        self.assertEqual(again.status, "confirmed")
        self.assertEqual([(i.object, i.level) for i in again.impacts.all()], [(self.edge, "degraded")])
        self.assertEqual(MaintenanceWindow.objects.count(), 1)

    def test_impacts_none_keeps_and_dicts_work(self):
        window, _ = self.schedule(
            impacts=[{"object": self.core, "note": "n"}, {"object_type": "dcim.site", "object_id": self.edge.pk}]
        )
        self.assertEqual(window.impacts.count(), 2)
        self.assertEqual(window.impacts.get(object_id=self.core.pk).note, "n")
        self.schedule(status="confirmed")
        self.assertEqual(window.impacts.count(), 2)
        self.schedule(impacts=[])
        self.assertEqual(window.impacts.count(), 0)

    def test_update_false_returns_existing_unchanged(self):
        window, _ = self.schedule()
        same, created = self.schedule(name="Other", update=False)
        self.assertEqual((same.pk, created, MaintenanceWindow.objects.get().name), (window.pk, False, "Splice"))

    def test_hidden_impacts_are_kept_and_hidden_target_refused(self):
        window, _ = self.schedule()
        MaintenanceImpact.objects.create(window=window, object=self.secret)
        self.schedule(impacts=[self.edge])
        self.assertEqual(sorted(i.object.name for i in window.impacts.all()), ["Edge", "Secret site"])
        with self.assertRaises(PermissionDenied):
            self.schedule(impacts=[self.secret])

    def test_user_rules(self):
        for user in (None, object()):
            with self.assertRaises(PermissionDenied):
                self.schedule(user=user)
        self.user.is_active = False
        with self.assertRaises(PermissionDenied):
            self.schedule()
        self.user.is_active = True

    def test_permissions(self):
        self.user.object_permissions.filter(name__contains="maintenancewindow").delete()
        self.grant_windows("view", "add")
        with self.assertRaises(PermissionDenied):
            self.schedule()
        self.assertEqual(MaintenanceWindow.objects.count(), 0)

    def test_impact_permission_failure_rolls_everything_back(self):
        self.user.object_permissions.filter(name__contains="maintenanceimpact").delete()
        with self.assertRaises(PermissionDenied):
            self.schedule(impacts=[self.core])
        self.assertEqual(MaintenanceWindow.objects.count(), 0)

    def test_provider_by_instance_slug_and_hidden(self):
        for value in (self.provider, "fibre-co", self.provider.pk, {"slug": "fibre-co"}):
            self.assertEqual(self.schedule(provider=value)[0].provider, self.provider)
        for value in ("nobody", None, ""):
            with self.assertRaises(ValidationError):
                self.schedule(provider=value)
        self.user.object_permissions.filter(name__contains="circuits.provider").delete()
        self.user = type(self.user).objects.get(pk=self.user.pk)  # a fresh permission cache
        with self.assertRaises(ValidationError) as ctx:
            self.schedule()
        self.assertIn("provider", ctx.exception.message_dict)

    def test_existing_window_user_may_not_change_gets_rest_message(self):
        MaintenanceWindow.objects.create(
            name="W", starts_at=soon(1), ends_at=soon(2), provider=self.provider, external_ref="FC-1"
        )
        self.user.object_permissions.filter(name__contains="maintenancewindow").delete()
        self.grant(MaintenanceWindow, ["view", "add", "change"], {"name": "nothing"})
        with self.assertRaises(ValidationError) as ctx:
            self.schedule()
        self.assertEqual(ctx.exception.message_dict, {"external_ref": [TAKEN]})

    def test_validation_errors(self):
        for extra in ({"ends_at": None}, {"kind": "bogus"}, {"bogus": 1}, {"name": ""}):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                self.schedule(**extra)
        with self.assertRaises(ValidationError):
            self.schedule(external_ref="  ")
        for impact in ((self.core, "nope"), object(), {"object": self.core, "x": 1}):
            with self.assertRaises(ValidationError):
                self.schedule(impacts=[impact])
        self.assertEqual(MaintenanceWindow.objects.count(), 0)

    def test_change_logged_for_user(self):
        window, _ = self.schedule(impacts=[self.core])
        self.schedule(name="Changed")
        changes = ObjectChange.objects.filter(
            changed_object_id=window.pk, changed_object_type__model="maintenancewindow"
        )
        self.assertEqual(
            [(c.action, c.user) for c in changes.order_by("pk")], [("create", self.user), ("update", self.user)]
        )
        self.assertTrue(ObjectChange.objects.filter(changed_object_type__model="maintenanceimpact").exists())

    def test_lost_race_retries_as_update(self):
        real = maintenance.find_by_reference
        calls = []

        def rival(provider, ref):
            return MaintenanceWindow.objects.get_or_create(
                provider=provider,
                external_ref=ref,
                defaults={"name": "Rival", "starts_at": soon(1), "ends_at": soon(2)},
            )

        def racing(provider, ref):
            # A concurrent notice commits the window between our lookup and our save. The loser's transaction
            # rolls back (here including the rival, which the test shares), so the rival returns for the retry.
            calls.append(1)
            if len(calls) == 1:
                rival(provider, ref)
                return None
            if len(calls) == 3:
                rival(provider, ref)
            return real(provider, ref)

        from unittest import mock

        with mock.patch.object(maintenance, "find_by_reference", racing):
            window, created = self.schedule(name="Mine")
        self.assertFalse(created)
        self.assertEqual((MaintenanceWindow.objects.count(), window.name), (1, "Mine"))


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class OrphanImpactsTest(ScheduleBase):
    def setUp(self):
        super().setUp()
        self.see_sites()
        self.window, _ = self.schedule(impacts=[self.core, self.edge])
        self.other, _ = self.schedule(external_ref="FC-2", impacts=[self.secret])
        self.edge_pk = self.edge.pk
        self.edge.delete()
        self.secret.delete()

    def test_orphans_found_in_a_bounded_number_of_queries(self):
        self.assertEqual(
            sorted(i.object_id for i in maintenance.orphan_impacts()), sorted([self.edge_pk, self.secret_pk()])
        )
        self.assertEqual([i.object_id for i in maintenance.orphan_impacts(self.window)], [self.edge_pk])
        with self.assertNumQueries(3):  # impact types, content types, the impacts
            list(maintenance.orphan_impacts())

    def secret_pk(self):
        return MaintenanceImpact.objects.get(window=self.other).object_id

    def test_hidden_from_regular_users_placeholder_for_superusers(self):
        self.assertEqual(MaintenanceImpact.objects.restrict(self.user, "view").count(), 1)  # Core only
        self.user.is_superuser = True
        qs = MaintenanceImpact.objects.restrict(self.user, "view").filter(window=self.window)
        orphan = qs.get(object_id=self.edge_pk)
        label = f"Deleted object (DCIM | site #{self.edge_pk})"
        self.assertEqual(maintenance.deleted_object_label(orphan), label)
        cells = {row.record.object_id: row.get_cell("object") for row in MaintenanceImpactTable(qs).rows}
        self.assertIn(label, cells[self.edge_pk])
        self.assertNotIn("Core", cells[self.edge_pk])
        self.assertIn("Core", cells[self.core.pk])
        self.assertEqual(cells[self.core.pk].count("<a "), 1)

    def test_prune_command(self):
        out = StringIO()
        call_command("planning_prune_impacts", "--dry-run", stdout=out)
        self.assertIn("2 impact(s)", out.getvalue())
        self.assertEqual(MaintenanceImpact.objects.count(), 3)
        with self.assertRaises(CommandError):
            call_command("planning_prune_impacts")
        with self.assertRaises(CommandError):
            call_command("planning_prune_impacts", "--window", "999999", "--dry-run")
        out = StringIO()
        call_command(
            "planning_prune_impacts", "--window", str(self.window.pk), "--user", self.user.username, stdout=out
        )
        self.assertIn("Deleted 1 impact(s)", out.getvalue())
        self.assertEqual(MaintenanceImpact.objects.count(), 2)
        self.assertTrue(
            ObjectChange.objects.filter(
                action="delete",
                changed_object_type=ContentType.objects.get_for_model(MaintenanceImpact),
                user=self.user,
            ).exists()
        )
        call_command("planning_prune_impacts", "--user", self.user.username, stdout=StringIO())
        self.assertEqual(MaintenanceImpact.objects.count(), 1)  # Core stays
        self.assertEqual(MaintenanceWindow.objects.count(), 2)
        self.assertTrue(Site.objects.filter(pk=self.core.pk).exists())
        self.assertTrue(reverse("plugins:netbox_planning:maintenanceimpact_list"))
