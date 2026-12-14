"""
Step 1 of removing the plugin (docs/install.md): delete the rows of NetBox core that point at the plugin's objects.

``migrate netbox_planning zero`` drops the plugin's tables, but NetBox keeps notifications, subscriptions,
bookmarks, journal entries, tags and image attachments of planning objects through generic relations, and their
object-type foreign keys protect the rows from cascading. Without the plugin those rows break NetBox pages (the
journal, notification and subscription lists fail on a type without a model), so this command removes them
while the plugin is still installed. The change log is kept unless --changelog is given.
"""

from core.models import ObjectChange
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from extras.models import Bookmark, ImageAttachment, JournalEntry, Notification, Subscription, TaggedItem


def _querysets(type_ids, changelog):
    rows = [
        ("notifications", Notification.objects.filter(object_type_id__in=type_ids)),
        ("subscriptions", Subscription.objects.filter(object_type_id__in=type_ids)),
        ("bookmarks", Bookmark.objects.filter(object_type_id__in=type_ids)),
        ("journal entries", JournalEntry.objects.filter(assigned_object_type_id__in=type_ids)),
        ("image attachments", ImageAttachment.objects.filter(object_type_id__in=type_ids)),
        ("tag assignments", TaggedItem.objects.filter(content_type_id__in=type_ids)),
    ]
    if changelog:
        rows.append(
            (
                "change log records",
                ObjectChange.objects.filter(
                    Q(changed_object_type_id__in=type_ids) | Q(related_object_type_id__in=type_ids)
                ),
            )
        )
    return rows


class Command(BaseCommand):
    help = (
        "Before `migrate netbox_planning zero`: delete NetBox's notifications, subscriptions, bookmarks, journal "
        "entries, image attachments and tag assignments of planning objects (and with --changelog their change "
        "log records). Asks for confirmation unless --no-input; --dry-run only counts."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Count the rows, delete nothing.")
        parser.add_argument("--no-input", action="store_true", help="Do not ask for confirmation.")
        parser.add_argument(
            "--changelog", action="store_true", help="Also delete the change log records of planning objects."
        )

    def handle(self, *args, dry_run=False, no_input=False, changelog=False, **options):
        type_ids = list(ContentType.objects.filter(app_label="netbox_planning").values_list("pk", flat=True))
        rows = _querysets(type_ids, changelog)
        counts = [(label, queryset.count()) for label, queryset in rows]
        for label, number in counts:
            self.stdout.write(f"{number:>8}  {label}")
        total = sum(number for _, number in counts)
        if dry_run:
            self.stdout.write(f"{total} row(s) would be deleted (dry run).")
            return
        if total and not no_input:
            answer = input(f"Delete these {total} row(s)? This cannot be undone. Type 'yes' to continue: ")
            if answer.strip().lower() != "yes":
                raise CommandError("Cancelled; nothing was deleted.")
        with transaction.atomic():
            for _label, queryset in rows:
                queryset.delete()
        self.stdout.write(self.style.SUCCESS(f"{total} row(s) deleted. Next: manage.py migrate netbox_planning zero"))
