"""Delete maintenance impacts whose target object no longer exists (DATA_MODEL 4.9)."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import router, transaction

from netbox_planning.models import MaintenanceImpact, MaintenanceWindow
from netbox_planning.services.maintenance import orphan_impacts
from netbox_planning.utils.context import change_logging


class Command(BaseCommand):
    help = (
        "Delete maintenance impacts whose target object was deleted. Deletions are change-logged and attributed "
        "to --user. Use --dry-run to only count them."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Count the impacts, delete nothing.")
        parser.add_argument("--window", type=int, help="Only impacts of the maintenance window with this ID.")
        parser.add_argument("--user", help="Username the deletions are logged for (required unless --dry-run).")

    def handle(self, *args, dry_run=False, window=None, user=None, **options):
        if window is not None and not MaintenanceWindow.objects.filter(pk=window).exists():
            raise CommandError(f"Maintenance window {window} does not exist.")
        impacts = orphan_impacts(window)
        if dry_run:
            self.stdout.write(f"{impacts.count()} impact(s) on deleted objects would be deleted (dry run).")
            return
        if not user:
            raise CommandError("--user is required to delete impacts (the change log needs a user).")
        actor = get_user_model().objects.filter(username=user, is_active=True).first()
        if actor is None:
            raise CommandError(f"No active user {user!r}.")
        deleted = 0
        with change_logging(actor), transaction.atomic(using=router.db_for_write(MaintenanceImpact)):
            for impact in impacts.select_related("window"):
                impact.snapshot()
                impact.delete()
                deleted += 1
        self.stdout.write(f"Deleted {deleted} impact(s) on deleted objects.")
