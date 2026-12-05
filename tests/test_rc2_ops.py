"""Operational safety of the documented removal (`migrate netbox_planning zero`); see tools/lab/ops_test.sh."""

import uuid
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


class PlanningUninstallCommandTest(TestCase):
    """docs/install.md removal step 1: core rows of planning objects go, everything else stays."""

    @classmethod
    def setUpTestData(cls):
        from core.models import ObjectChange, ObjectType
        from extras.models import Bookmark, JournalEntry, Notification, Subscription, Tag
        from users.models import User

        from netbox_planning.models import Board, Task

        cls.user = User.objects.create_user(username="uninstall-user")
        board = Board.objects.create(name="Uninstall", slug="uninstall")
        cls.task = Task.objects.create(board=board, title="Uninstall probe", status=board.statuses.first())
        cls.site = Site.objects.create(name="Uninstall site", slug="uninstall-site")
        task_type = ObjectType.objects.get_for_model(Task)
        site_type = ObjectType.objects.get_for_model(Site)
        tag = Tag.objects.create(name="uninstall", slug="uninstall")
        for obj, object_type in ((cls.task, task_type), (cls.site, site_type)):
            JournalEntry.objects.create(assigned_object=obj, comments="x", kind="info")
            Notification.objects.create(user=cls.user, object_type=object_type, object_id=obj.pk, event_type="x")
            Subscription.objects.create(user=cls.user, object_type=object_type, object_id=obj.pk)
            Bookmark.objects.create(user=cls.user, object_type=object_type, object_id=obj.pk)
            obj.tags.add(tag)
            ObjectChange.objects.create(
                user=cls.user,
                request_id=uuid.uuid4(),
                changed_object_type=object_type,
                changed_object_id=obj.pk,
                action="create",
                object_repr="x",
            )

    def _counts(self):
        from core.models import ObjectChange
        from django.contrib.contenttypes.models import ContentType
        from extras.models import Bookmark, JournalEntry, Notification, Subscription, TaggedItem

        planning = set(ContentType.objects.filter(app_label="netbox_planning").values_list("pk", flat=True))
        result = {}
        for name, model, field in (
            ("journal", JournalEntry, "assigned_object_type_id"),
            ("notification", Notification, "object_type_id"),
            ("subscription", Subscription, "object_type_id"),
            ("bookmark", Bookmark, "object_type_id"),
            ("tagged", TaggedItem, "content_type_id"),
            ("change", ObjectChange, "changed_object_type_id"),
        ):
            values = list(model.objects.values_list(field, flat=True))
            result[name] = (sum(v in planning for v in values), sum(v not in planning for v in values))
        return result

    def test_dry_run_deletes_nothing(self):
        from io import StringIO

        from django.core.management import call_command

        before = self._counts()
        out = StringIO()
        call_command("planning_uninstall", dry_run=True, stdout=out)
        self.assertIn("would be deleted", out.getvalue())
        self.assertEqual(self._counts(), before)

    def test_deletes_planning_rows_only_and_keeps_the_changelog(self):
        from io import StringIO

        from django.core.management import call_command

        call_command("planning_uninstall", no_input=True, stdout=StringIO())
        counts = self._counts()
        for name in ("journal", "notification", "subscription", "bookmark", "tagged"):
            self.assertEqual(counts[name][0], 0, name)
            self.assertGreaterEqual(counts[name][1], 1, name)
        self.assertGreaterEqual(counts["change"][0], 1)

        call_command("planning_uninstall", no_input=True, changelog=True, stdout=StringIO())
        self.assertEqual(self._counts()["change"][0], 0)
        self.assertGreaterEqual(self._counts()["change"][1], 1)

    def test_confirmation_refused(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError

        before = self._counts()
        with mock.patch("builtins.input", return_value="no"), self.assertRaises(CommandError):
            call_command("planning_uninstall", stdout=StringIO())
        self.assertEqual(self._counts(), before)
