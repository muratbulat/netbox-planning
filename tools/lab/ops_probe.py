"""
Probe for tools/lab/ops_test.sh, run with ``manage.py shell`` on the isolated *_e2e database (never the live one):

    OPS_MODE=extra   add change-logged planning data, a journal entry, a bell notification, a subscription, a custom
                     field and a tag scoped to the plugin's object types (what a real installation accumulates)
    OPS_MODE=counts  print "COUNTS {json}": rows of every netbox_planning table and of core rows that point at them
    OPS_MODE=smoke   GET pages and API lists as the superuser through the test client; print "SMOKE OK n" or
                     "SMOKE FAIL ..." (any status other than 200, or a server error)

Prints only markers and counts, never credentials.
"""

import json
import os
import uuid

from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import Client
from django.urls import NoReverseMatch, reverse

MODE = os.environ["OPS_MODE"]
NAME = settings.DATABASES["default"]["NAME"]
if not NAME.endswith("_e2e"):
    raise SystemExit(f"refusing database {NAME!r}")

installed = apps.is_installed("netbox_planning")
planning_cts = ContentType.objects.filter(app_label="netbox_planning")


def planning_tables():
    with connection.cursor() as cursor:
        cursor.execute(
            "select tablename from pg_tables where schemaname = 'public' and tablename like 'netbox_planning_%%' "
            "order by 1"
        )
        return [row[0] for row in cursor.fetchall()]


def count(table):
    with connection.cursor() as cursor:
        # table names come from pg_tables (netbox_planning_*), never from input
        cursor.execute(f'select count(*) from "{table}"')  # noqa: S608
        return cursor.fetchone()[0]


if MODE == "extra":
    from core.models import ObjectType
    from extras.models import CustomField, JournalEntry, Notification, Subscription, Tag
    from netbox.context_managers import event_tracking
    from users.models import User

    from netbox_planning import integration
    from netbox_planning.models import Board, Task

    admin = User.objects.get(username="e2e-admin")
    board = Board.objects.order_by("pk").first()

    class _Request:  # what NetBox's change logging needs from a request
        id = uuid.uuid4()
        user = admin

    with event_tracking(_Request()):
        task, _ = integration.ensure_task(
            source="ops-test", external_id="rollback-1", board=board, title="Ops rollback probe", user=admin
        )
        JournalEntry.objects.create(assigned_object=task, created_by=admin, kind="info", comments="ops probe")
    Notification.objects.get_or_create(
        user=admin,
        object_type=ObjectType.objects.get_for_model(Task),
        object_id=task.pk,
        defaults={"event_type": "netbox_planning.task_assigned"},
    )
    Subscription.objects.get_or_create(
        user=admin, object_type=ObjectType.objects.get_for_model(Task), object_id=task.pk
    )
    field, _ = CustomField.objects.get_or_create(name="ops_probe", defaults={"type": "text"})
    field.object_types.add(ObjectType.objects.get_for_model(Task))
    tag, _ = Tag.objects.get_or_create(name="ops-probe", slug="ops-probe")
    tag.object_types.add(ObjectType.objects.get_for_model(Task))
    task.tags.add(tag)
    print("EXTRA OK", task.pk)

elif MODE == "counts":
    from core.models import ObjectChange
    from extras.models import JournalEntry, Notification, Subscription, TaggedItem

    data = {table: count(table) for table in planning_tables()}
    ct_ids = list(planning_cts.values_list("pk", flat=True))
    data.update(
        {
            "_contenttypes": len(ct_ids),
            "_objectchanges": ObjectChange.objects.filter(changed_object_type_id__in=ct_ids).count(),
            "_journal": JournalEntry.objects.filter(assigned_object_type_id__in=ct_ids).count(),
            "_notifications": Notification.objects.filter(object_type_id__in=ct_ids).count(),
            "_subscriptions": Subscription.objects.filter(object_type_id__in=ct_ids).count(),
            "_taggeditems": TaggedItem.objects.filter(content_type_id__in=ct_ids).count(),
        }
    )
    print("COUNTS " + json.dumps(data, sort_keys=True))

elif MODE == "smoke":
    from core.models import ObjectChange
    from extras.models import JournalEntry
    from users.models import User

    client = Client()
    client.force_login(User.objects.get(username="e2e-admin"))
    names = [
        "home",
        "core:objectchange_list",
        "extras:journalentry_list",
        "extras:tag_list",
        "extras:customfield_list",
        "account:notifications",
        "account:subscriptions",
        "core-api:objectchange-list",
        "extras-api:journalentry-list",
        "extras-api:notification-list",
        "extras-api:subscription-list",
        "extras-api:customfield-list",
        "extras-api:tag-list",
        "dcim:site_list",
    ]
    if installed:
        names += [
            "plugins:netbox_planning:board_list",
            "plugins:netbox_planning:task_list",
            "plugins:netbox_planning:maintenancewindow_list",
            "plugins:netbox_planning:calendar",
            "plugins:netbox_planning:my_work",
            "plugins-api:netbox_planning-api:task-list",
        ]
        if os.environ.get("OPS_EXPECT_0006") == "1":
            names += [
                "plugins:netbox_planning:plannedchange_list",
                "plugins-api:netbox_planning-api:plannedchange-list",
            ]
    urls = []
    for name in names:
        try:
            urls.append(reverse(name))
        except NoReverseMatch:
            urls.append(f"NOREVERSE:{name}")
    ct_ids = list(planning_cts.values_list("pk", flat=True))
    change = ObjectChange.objects.filter(changed_object_type_id__in=ct_ids).order_by("pk").first()
    if change and installed:
        urls.append(change.get_absolute_url())
    # Without the plugin NetBox hides change records of models that are no longer installed
    # (ObjectChangeQuerySet.valid_models): the list answers 200 without them, the detail page 404.
    hidden_change_url = change.get_absolute_url() if change and not installed else None
    journal = JournalEntry.objects.filter(assigned_object_type_id__in=ct_ids).order_by("pk").first()
    if journal:
        urls.append(journal.get_absolute_url())
    failures = []
    for url in urls:
        if url.startswith("NOREVERSE:"):
            failures.append(url)
            continue
        try:
            response = client.get(url, HTTP_HOST="127.0.0.1")
        except Exception as e:  # noqa: BLE001 (a server error is a finding, reported with the URL)
            failures.append(f"{url}={type(e).__name__}")
            continue
        if response.status_code != 200:
            failures.append(f"{url}={response.status_code}")
    if hidden_change_url:
        status = client.get(hidden_change_url, HTTP_HOST="127.0.0.1").status_code
        if status != 404:
            failures.append(f"{hidden_change_url}={status} (expected 404)")
    verdict = "FAIL " + " ".join(failures) if failures else "OK"
    print(f"SMOKE {verdict} {len(urls)} pages (plugin installed: {installed})")
