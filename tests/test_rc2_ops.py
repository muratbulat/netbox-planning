"""Operational safety of the documented removal (`migrate netbox_planning zero`); see tools/lab/ops_test.sh."""

from unittest import mock

from dcim.models import Site
from django.apps import apps
from django.db.migrations.recorder import MigrationRecorder
from django.db.migrations.state import ProjectState
from django.test import TestCase

from netbox_planning import signals


class LinkCleanupReceiverScopeTest(TestCase):
    """`migrate` deletes django_migrations rows while unapplying; the receiver must not query TaskObject for them."""

    def _lookups(self, sender, instance):
        with mock.patch("netbox_planning.models.TaskObject.objects") as manager:
            signals.remove_links_to_deleted_object(sender=sender, instance=instance, using="default")
        return manager.using.call_count

    def test_migration_recorder_rows_are_skipped(self):
        row = MigrationRecorder.Migration(pk=1, app="netbox_planning", name="0006_planned_changes")
        self.assertEqual(self._lookups(MigrationRecorder.Migration, row), 0)

    def test_historical_models_are_skipped(self):
        historical_site = ProjectState.from_apps(apps).apps.get_model("dcim", "Site")
        self.assertEqual(self._lookups(historical_site, historical_site(pk=1)), 0)

    def test_registered_models_are_still_cleaned_up(self):
        self.assertEqual(self._lookups(Site, Site(pk=1)), 1)
