"""
Probe for tools/lab/branching_check.sh, run with ``manage.py shell`` on an isolated *_e2e database where
netbox-branching is installed next to netbox-planning (never the live installation). Prints "CHECK <name> OK|FAIL"
lines and "BRANCHING OK" or "BRANCHING FAILED".

- a branch is created and provisioned synchronously (what its background job does)
- planning pages and API lists answer 200 on main and inside the branch (``?_branch=<schema id>``)
- a planned change cannot be applied while the branch is active, in the service and through the apply page
  (the branch guard, M6), and is applied normally on main
- planning models are not branched (ARCHITECTURE AD-15): a task edited inside the branch is written to main
  and the branch schema has no planning tables
"""

import uuid

from dcim.models import Site
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client
from django.urls import reverse
from netbox.context_managers import event_tracking
from netbox_branching.models import Branch
from netbox_branching.utilities import activate_branch, deactivate_branch
from users.models import User

from netbox_planning.choices import PlannedChangeStateChoices
from netbox_planning.models import PlannedChange, Task
from netbox_planning.services import planned_changes as svc

if not settings.DATABASES["default"]["NAME"].endswith("_e2e"):
    raise SystemExit("refusing a database that is not *_e2e")

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"CHECK {name} {'OK' if ok else 'FAIL'} {detail}".rstrip())


admin = User.objects.get(username="e2e-admin")
approver, _ = User.objects.get_or_create(username="branch-approver", defaults={"is_superuser": True})


class _Request:
    def __init__(self, user):
        self.id = uuid.uuid4()
        self.user = user


branch = Branch(name=f"planning probe {uuid.uuid4().hex[:6]}", owner=admin)
branch.save(provision=False)  # provisioned here instead of by the background job
branch.provision(user=admin)
branch.refresh_from_db()
check("branch provisioned", branch.status == "ready", f"status={branch.status} schema={branch.schema_id}")

client = Client()
client.force_login(admin)
names = [
    "plugins:netbox_planning:board_list",
    "plugins:netbox_planning:task_list",
    "plugins:netbox_planning:kanban",
    "plugins:netbox_planning:calendar",
    "plugins:netbox_planning:my_work",
    "plugins:netbox_planning:maintenancewindow_list",
    "plugins:netbox_planning:plannedchange_list",
    "plugins-api:netbox_planning-api:task-list",
    "plugins-api:netbox_planning-api:plannedchange-list",
]
for suffix, label in (("", "main"), (f"?_branch={branch.schema_id}", "branch")):
    bad = []
    for name in names:
        url = reverse(name) + suffix
        try:
            status = client.get(url, HTTP_HOST="127.0.0.1").status_code
        except Exception as e:  # noqa: BLE001 (a server error is the finding)
            status = type(e).__name__
        if status not in (200, 302):
            bad.append(f"{url}={status}")
    check(f"pages on {label}", not bad, " ".join(bad))

task = Task.objects.order_by("pk").first()
site = Site.objects.order_by("pk").first()
old_description = site.description
with event_tracking(_Request(admin)):
    change = svc.plan(
        admin,
        task,
        object_type=ContentType.objects.get_for_model(Site),
        object_id=site.pk,
        payload={"description": "planned by the branching probe"},
    )
    if svc._setting("require_approval"):
        change = svc.approve(approver, change)

with activate_branch(branch):
    try:
        svc.apply(admin, change, confirm=True)
        check("service apply refused in branch", False, "applied")
    except ValidationError as e:
        check("service apply refused in branch", "Switch to main" in " ".join(e.messages), e.messages[0])
change.refresh_from_db()
check("change still open after refusal", change.state in PlannedChangeStateChoices.OPEN, change.state)

apply_url = reverse("plugins:netbox_planning:plannedchange_apply", kwargs={"pk": change.pk})
response = client.post(f"{apply_url}?_branch={branch.schema_id}", {"confirm": "on"}, HTTP_HOST="127.0.0.1")
change.refresh_from_db()
site.refresh_from_db()
check(
    "apply page refused in branch",
    change.state in PlannedChangeStateChoices.OPEN and site.description == old_description,
    f"status={response.status_code} state={change.state}",
)

with event_tracking(_Request(admin)):
    change = svc.apply(admin, change, confirm=True)
site.refresh_from_db()
check(
    "apply on main",
    change.state == PlannedChangeStateChoices.APPLIED and site.description == "planned by the branching probe",
    change.state,
)

title = task.title
with activate_branch(branch), event_tracking(_Request(admin)):
    branched = Task.objects.get(pk=task.pk)
    branched.snapshot()
    branched.title = f"{title} (edited in a branch)"
    branched.full_clean()
    branched.save()
with deactivate_branch():
    on_main = Task.objects.get(pk=task.pk).title
check("task edit in a branch is written to main (AD-15)", on_main.endswith("(edited in a branch)"), repr(on_main))

with connection.cursor() as cursor:
    cursor.execute(
        "select count(*) from information_schema.tables where table_schema = %s and table_name like %s",
        [branch.schema_name, "netbox_planning%"],
    )
    copied = cursor.fetchone()[0]
check("no planning tables in the branch schema (AD-15)", copied == 0, f"{copied} table(s) in {branch.schema_name}")
check("planned changes on main", PlannedChange.objects.filter(pk=change.pk).exists())

print("BRANCHING OK" if all(results) else "BRANCHING FAILED")
