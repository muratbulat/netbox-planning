# Synthetic fixtures for the browser suites. Runs only through `e2e.sh seed` (isolated database) and is re-runnable:
# it removes what earlier suite runs created, then (re)creates the fixtures and prints "SEED {json}" with their IDs.
# Writes the isolated users' browser sessions to $NBP_E2E_STATE/sessions.json (0600, outside the repository).
import datetime as dt
import json
import os

from circuits.models import Provider
from dcim.models import Device, DeviceRole, DeviceType, Manufacturer, Site
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from django.utils import timezone
from users.models import Group, ObjectPermission, User

from netbox_planning.models import Board, MaintenanceImpact, MaintenanceWindow, Milestone, Task, TaskObject
from netbox_planning.services.calendar import TIMEZONE_PREFERENCE

name = connection.settings_dict["NAME"]
assert name.endswith("_e2e") and name == os.environ.get("NBP_E2E_DB"), f"refusing to seed {name!r}"

D, T, UTC = dt.date, dt.time, dt.UTC
TODAY = dt.date.today()

# ------------------------------------------------------------------ users, groups, permissions
admin, _ = User.objects.get_or_create(username="e2e-admin", defaults={"is_superuser": True})
admin.is_superuser = True
admin.set_unusable_password()
admin.save()
limited, _ = User.objects.get_or_create(username="e2e-limited")
limited.set_unusable_password()
limited.save()
noc, _ = Group.objects.get_or_create(name="NOC")
limited.groups.add(noc)
# The calendar suite checks DST conversion: the admin's calendar uses a zone with DST.
admin.config.set(TIMEZONE_PREFERENCE, "Europe/Copenhagen", commit=True)

# Restricted user: planning objects on board "Ops" only, change tasks there, view sites and devices.
# No maintenance permissions at all (the suites check that nothing about maintenance leaks).
PERMISSIONS = [
    ("e2e view ops boards", ["view"], ["netbox_planning.board"], {"slug": "ops"}),
    ("e2e view ops tasks", ["view", "change"], ["netbox_planning.task"], {"board__slug": "ops"}),
    (
        "e2e view ops statuses/milestones",
        ["view"],
        ["netbox_planning.taskstatus", "netbox_planning.milestone"],
        {"board__slug": "ops"},
    ),
    (
        "e2e view links",
        ["view"],
        ["netbox_planning.taskobject", "netbox_planning.taskreference"],
        {"task__board__slug": "ops"},
    ),
    ("e2e view dcim", ["view"], ["dcim.site", "dcim.device"], None),
]
for perm_name, actions, models, constraints in PERMISSIONS:
    perm, _ = ObjectPermission.objects.get_or_create(
        name=perm_name, defaults={"actions": actions, "constraints": constraints}
    )
    perm.actions, perm.constraints = actions, constraints
    perm.save()
    perm.object_types.set([ContentType.objects.get_by_natural_key(*m.split(".")) for m in models])
    perm.users.set([limited])

# ------------------------------------------------------------------ inventory (synthetic)
site, _ = Site.objects.get_or_create(name="E2E Site", slug="e2e-site")
site2, _ = Site.objects.get_or_create(name="E2E Remote", slug="e2e-remote")
mfr, _ = Manufacturer.objects.get_or_create(name="E2E Vendor", slug="e2e-vendor")
dtype, _ = DeviceType.objects.get_or_create(manufacturer=mfr, model="E2E Switch", slug="e2e-switch")
role, _ = DeviceRole.objects.get_or_create(name="E2E Role", slug="e2e-role")
device, _ = Device.objects.get_or_create(name="e2e-sw1", site=site, device_type=dtype, role=role)
device2, _ = Device.objects.get_or_create(name="e2e-sw2", site=site, device_type=dtype, role=role)
provider, _ = Provider.objects.get_or_create(name="E2E Fibre", slug="e2e-fibre")

# ------------------------------------------------------------------ reset what the suites create
Board.objects.filter(name="E2E Board").delete()  # M1 suite (cascades its tasks and statuses)
Task.objects.filter(title__startswith="Cal ").delete()
Milestone.objects.filter(name__startswith="Cal ").delete()
MaintenanceWindow.objects.filter(name__startswith=("Cal ")).delete()
MaintenanceWindow.objects.filter(name__startswith="E2E ").delete()
MaintenanceWindow.objects.filter(provider=provider).delete()  # ingest suite
Task.objects.filter(title__startswith="M2 ").delete()  # M2 suite
Site.objects.filter(slug="e2e-m2-scratch").delete()  # M2 deletion flow (removes its links through the plugin)

# ------------------------------------------------------------------ M1 fixtures
ops, _ = Board.objects.get_or_create(name="Ops", slug="ops")
secret, _ = Board.objects.get_or_create(name="Secret", slug="secret")
todo, done = ops.statuses.get(name="To do"), ops.statuses.get(name="Done")
cutover, _ = Milestone.objects.get_or_create(
    board=ops, name="Cutover", defaults={"due_date": TODAY + dt.timedelta(days=7)}
)
Task.objects.get_or_create(
    board=ops,
    title="Replace PSU",
    defaults={
        "status": todo,
        "priority": "high",
        "description": "Swap **PSU 2**",
        "milestone": cutover,
        "created_by": admin,
        "start_date": TODAY,
        "due_date": TODAY + dt.timedelta(days=3),
    },
)
hidden_task, _ = Task.objects.get_or_create(
    board=secret, title="Hidden task", defaults={"status": secret.statuses.get(name="To do"), "created_by": admin}
)
replace_psu = Task.objects.get(board=ops, title="Replace PSU")
# The M1 suite links Replace PSU to e2e-sw1 and the M2 suite to e2e-sw2: start from no links on ops' fixtures.
TaskObject.objects.filter(task__in=[replace_psu, hidden_task]).delete()

# ------------------------------------------------------------------ M2 fixtures: Tasks tab and deletion cleanup
m2_open = Task.objects.create(board=ops, status=todo, title="M2 open on sw1", priority="high", created_by=admin)
m2_open.assignees.add(limited)
m2_closed = Task.objects.create(board=ops, status=done, title="M2 closed on sw1", created_by=admin)
for linked in (m2_open, m2_closed, hidden_task):  # the hidden board's task: never shown to e2e-limited
    TaskObject.objects.create(task=linked, object=device)
scratch = Site.objects.create(name="E2E M2 scratch", slug="e2e-m2-scratch")
m2_scratch = Task.objects.create(board=ops, status=todo, title="M2 scratch site task", created_by=admin)
TaskObject.objects.create(task=m2_scratch, object=scratch)
TaskObject.objects.create(task=m2_scratch, object=site2)  # an unrelated link that must survive


# ------------------------------------------------------------------ calendar fixtures (fixed dates)
def task(title, board=ops, status=todo, **kw):
    return Task.objects.create(board=board, status=status, title=title, created_by=admin, **kw)


def utc(m, d, h, mi=0, year=2026):
    return dt.datetime(year, m, d, h, mi, tzinfo=UTC)


def window(name, start, end=None, kind="maintenance", status="confirmed", impacts=(site,), **kw):
    w = MaintenanceWindow.objects.create(
        name=name, kind=kind, status=status, starts_at=start, ends_at=end, created_by=admin, **kw
    )
    for obj in impacts:
        MaintenanceImpact.objects.create(window=w, object=obj)
    return w.pk


ids = {
    "span": task("Cal span", start_date=D(2026, 12, 7), due_date=D(2026, 12, 9)).pk,
    "due": task("Cal due-only", due_date=D(2026, 12, 10)).pk,
    "timed": task("Cal timed", start_date=D(2026, 12, 8), start_time=T(9), due_date=D(2026, 12, 8), due_time=T(11)).pk,
    "closed": task("Cal closed", status=done, due_date=D(2026, 12, 11)).pk,
    "secret": task("Cal secret", board=secret, status=secret.statuses.get(name="To do"), due_date=D(2026, 12, 8)).pk,
    "dst": task(
        "Cal DST", start_date=D(2026, 3, 29), start_time=T(1, 30), due_date=D(2026, 3, 29), due_time=T(3, 30)
    ).pk,
    "milestone": Milestone.objects.create(board=ops, name="Cal milestone", due_date=D(2026, 12, 15)).pk,
    "mw_upgrade": window("Cal core upgrade", utc(12, 8, 21), utc(12, 9, 1), change_freeze=True),
    "mw_cut": window("Cal fibre cut", utc(12, 8, 23), kind="outage", status="investigating", etr=utc(12, 9, 2)),
    "mw_closed": window("Cal closed window", utc(12, 10, 8), utc(12, 10, 9), status="completed"),
    "mw_early": window("Cal early", utc(12, 10, 3), utc(12, 10, 4), impacts=()),
    "mw_late": window("Cal late", utc(12, 10, 21), utc(12, 10, 22), impacts=()),
    "mw_dst": window("Cal DST window", utc(3, 29, 0, 30), utc(3, 29, 1, 30), impacts=()),
}
assigned = task("Cal assigned", due_date=D(2026, 12, 14), team=noc)
assigned.assignees.add(limited)

# ------------------------------------------------------------------ maintenance fixtures (relative to now)
now = timezone.now().replace(second=0, microsecond=0)
ids["mw_upcoming"] = window(
    "E2E upcoming",
    now + dt.timedelta(days=2),
    now + dt.timedelta(days=2, hours=3),
    impacts=(device,),
    change_freeze=True,
)
ids["mw_running"] = window(
    "E2E running outage",
    now - dt.timedelta(hours=1),
    kind="outage",
    status="investigating",
    etr=now + dt.timedelta(hours=2),
    impacts=(device,),
)
ids["mw_past"] = window(
    "E2E past", now - dt.timedelta(days=3), now - dt.timedelta(days=3) + dt.timedelta(hours=1), impacts=(device,)
)

ids.update(
    assigned=assigned.pk,
    ops_board=ops.pk,
    secret_board=secret.pk,
    limited_user=limited.pk,
    noc=noc.pk,
    todo=todo.pk,
    device=device.pk,
    device2=device2.pk,
    site=site.pk,
    site2=site2.pk,
    provider=provider.pk,
    m2_open=m2_open.pk,
    m2_scratch=m2_scratch.pk,
    scratch_site=scratch.pk,
    replace_psu=replace_psu.pk,
    hidden_task=hidden_task.pk,
)


# ------------------------------------------------------------------ browser sessions (isolated users only)
def session_for(user):
    s = SessionStore()
    s[SESSION_KEY] = str(user.pk)
    s[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    s[HASH_SESSION_KEY] = user.get_session_auth_hash()
    s.create()
    return s.session_key


state = os.environ["NBP_E2E_STATE"]
path = os.path.join(state, "sessions.json")
with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
    json.dump(
        {"admin": session_for(admin), "limited": session_for(limited), "cookie": settings.SESSION_COOKIE_NAME}, fh
    )
print("SEED " + json.dumps(ids))
