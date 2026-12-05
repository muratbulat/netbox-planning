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
from extras.models import Tag
from users.models import Group, ObjectPermission, User

from netbox_planning.models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Milestone,
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)
from netbox_planning.services.calendar import TIMEZONE_PREFERENCE, local_now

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


# ------------------------------------------------------------------ M3 fixtures: kanban boards and users
for slug in ("kanban", "kanban-other", "kanban-large"):
    Board.objects.filter(slug=slug).delete()  # cascades statuses, milestones, tasks and their links
User.objects.filter(username="e2e-hidden-person").delete()
hidden_person = User.objects.create(username="e2e-hidden-person", first_name="Hidden", last_name="Person")
hidden_person.set_unusable_password()
hidden_person.save()
admin.first_name, admin.last_name = "Ada", "Admin"
admin.save()
hidden_team, _ = Group.objects.get_or_create(name="E2E Hidden Team")
k_team, _ = Group.objects.get_or_create(name="E2E K Team")  # not NOC: the calendar suite filters on NOC
# Own objects for the kanban cards, so the M2 suite's device and site tabs keep their expected tasks.
k_site, _ = Site.objects.get_or_create(name="E2E K Site", slug="e2e-k-site")
k_dev1, _ = Device.objects.get_or_create(name="e2e-k-sw1", site=k_site, device_type=dtype, role=role)
k_dev2, _ = Device.objects.get_or_create(name="e2e-k-sw2", site=k_site, device_type=dtype, role=role)


def make_user(username):
    user, _ = User.objects.get_or_create(username=username)
    user.is_superuser = False
    user.set_unusable_password()
    user.save()
    return user


viewer, constrained, tenant, revoked = (
    make_user(n) for n in ("e2e-viewer", "e2e-constrained", "e2e-tenant", "e2e-revoked")
)

# Boards: "Kanban" (custom columns and colours), "Kanban Other" (cross-board and tenant checks), "Kanban Large".
kb = Board.objects.create(name="Kanban", slug="kanban")
kb.statuses.all().delete()
SPEC = (
    ("Backlog", "backlog", "8a8f98", 100),
    ("To do", "unstarted", "3b82f6", 200),
    ("In progress", "started", "f59e0b", 300),
    ("Review", "started", "a855f7", 400),
    ("Blocked", "unstarted", "ef4444", 500),  # stays empty
    ("Done", "completed", "10b981", 600),  # closed column
)
KS = {n: TaskStatus.objects.create(board=kb, name=n, group=g, color=c, weight=w) for n, g, c, w in SPEC}
ko = Board.objects.create(name="Kanban Other", slug="kanban-other")
ko_todo = ko.statuses.get(name="To do")
kl = Board.objects.create(name="Kanban Large", slug="kanban-large")
URGENT_HIDDEN = ["none", "low", "medium", "high"]  # the viewer's task constraint: urgent tasks are hidden


def grant(user, name, actions, models, constraints):
    perm, _ = ObjectPermission.objects.get_or_create(
        name=name, defaults={"actions": actions, "constraints": constraints}
    )
    perm.actions, perm.constraints = actions, constraints
    perm.save()
    perm.object_types.set([ContentType.objects.get_by_natural_key(*m.split(".")) for m in models])
    perm.users.set([user])


def board_perms(user, tag, slug, task_actions, task_constraints, link_constraints):
    grant(user, f"e2e {tag} boards", ["view"], ["netbox_planning.board"], {"slug": slug})
    grant(user, f"e2e {tag} tasks", task_actions, ["netbox_planning.task"], task_constraints)
    grant(
        user,
        f"e2e {tag} statuses",
        ["view"],
        ["netbox_planning.taskstatus", "netbox_planning.milestone"],
        {"board__slug": slug},
    )
    grant(
        user,
        f"e2e {tag} links",
        ["view"],
        ["netbox_planning.taskobject", "netbox_planning.taskreference"],
        link_constraints,
    )
    grant(user, f"e2e {tag} inventory", ["view"], ["dcim.site", "extras.tag"], None)


# Read-only viewer: "Kanban" without urgent tasks; one device, one user and one group are visible.
board_perms(
    viewer,
    "viewer",
    "kanban",
    ["view"],
    {"board__slug": "kanban", "priority__in": URGENT_HIDDEN},
    {"task__board__slug": "kanban", "task__priority__in": URGENT_HIDDEN},
)
grant(viewer, "e2e viewer device", ["view"], ["dcim.device"], {"name": "e2e-k-sw1"})
grant(viewer, "e2e viewer user", ["view"], ["users.user"], {"username": "e2e-admin"})
grant(viewer, "e2e viewer group", ["view"], ["users.group"], {"name": "E2E K Team"})
# Constrained editor: views all of "Kanban" but may change only the tasks in "To do".
board_perms(constrained, "constrained", "kanban", ["view"], {"board__slug": "kanban"}, {"task__board__slug": "kanban"})
grant(constrained, "e2e constrained change", ["change"], ["netbox_planning.task"], {"status__name": "To do"})
grant(constrained, "e2e constrained dcim", ["view"], ["dcim.device"], None)
# Tenant isolation: everything on "Kanban Other", nothing on "Kanban".
board_perms(
    tenant,
    "tenant",
    "kanban-other",
    ["view", "change", "add"],
    {"board__slug": "kanban-other"},
    {"task__board__slug": "kanban-other"},
)
# Full editor whose change permission the suite removes mid-session.
board_perms(revoked, "revoked", "kanban", ["view"], {"board__slug": "kanban"}, {"task__board__slug": "kanban"})
grant(revoked, "e2e revoked change", ["change"], ["netbox_planning.task"], {"board__slug": "kanban"})
grant(revoked, "e2e revoked users", ["view"], ["users.user", "users.group"], None)

k_net, _ = Tag.objects.get_or_create(name="K net", slug="k-net", defaults={"color": "2196f3"})
k_power, _ = Tag.objects.get_or_create(name="K power", slug="k-power", defaults={"color": "ff9800"})
k_ms = Milestone.objects.create(board=kb, name="K Milestone")  # no due date: the calendar suite lists dated milestones
DAY = dt.timedelta(days=1)
TODAY = local_now(admin).date()  # the admin's calendar day (Copenhagen), which can differ from the host date


def ktask(title, status, **kw):
    return Task.objects.create(board=kb, status=KS[status], title=title, created_by=admin, **kw)


k = {}
k["alpha"] = ktask(
    "K Alpha overdue",
    "To do",
    priority="high",
    milestone=k_ms,
    team=k_team,
    start_date=TODAY - 3 * DAY,
    due_date=TODAY - DAY,
    description="Alpha **description**",
)
k["alpha"].assignees.set([admin, hidden_person])
k["alpha"].tags.set([k_net, k_power])
k["bravo"] = ktask("K Bravo due today", "To do", priority="medium", due_date=TODAY)
k["charlie"] = ktask("K Charlie future", "To do", priority="low", start_date=TODAY, due_date=TODAY + 5 * DAY)
k["delta"] = ktask("K Delta plain", "To do")
k["echo"] = ktask("K Echo urgent hidden", "To do", priority="urgent", team=hidden_team)
k["foxtrot"] = ktask("K Foxtrot", "In progress", priority="high", due_date=TODAY + 2 * DAY)
k["foxtrot"].assignees.set([admin])
k["golf"] = ktask("K Golf", "In progress", priority="low")
k["hotel"] = ktask("K Hotel review", "Review", priority="medium")
k["india"] = ktask("K India backlog", "Backlog")
k["xss"] = ktask("K <b>bold</b> <img src=x onerror=window.__xss=1><script>window.__xss=1</script>", "Backlog")
k["kilo"] = ktask("K Kilo finished", "Done", due_date=TODAY - 2 * DAY)
TaskObject.objects.create(task=k["alpha"], object=k_dev1)
TaskObject.objects.create(task=k["alpha"], object=k_dev2)  # the viewer may not see e2e-k-sw2
TaskObject.objects.create(task=k["alpha"], object=k_site)
TaskObject.objects.create(task=k["echo"], object=k_dev1)
TaskReference.objects.create(task=k["alpha"], scheme="cve", identifier="CVE-2026-0001")
TaskReference.objects.create(task=k["echo"], scheme="cve", identifier="CVE-2026-0002")
for n in range(2):
    Task.objects.create(board=ko, status=ko_todo, title=f"Other board task {n}", created_by=admin)
Milestone.objects.create(board=ko, name="Other milestone")
large_todo, large_done = kl.statuses.get(name="To do"), kl.statuses.get(name="Done")
Task.objects.bulk_create(
    [
        Task(board=kl, status=large_todo, title=f"Large {n:03d}", weight=(n + 1) * 1000, created_by=admin)
        for n in range(250)
    ]
    + [
        Task(
            board=kl,
            status=large_done,
            title=f"Large done {n}",
            weight=(n + 1) * 1000,
            created_by=admin,
            closed_at=timezone.now(),
        )
        for n in range(3)
    ]
)

ids.update(
    kanban_board=kb.pk,
    other_board=ko.pk,
    large_board=kl.pk,
    **{f"ks_{n.lower().replace(' ', '_')}": s.pk for n, s in KS.items()},
    **{f"k_{name}": t.pk for name, t in k.items()},
    k_milestone=k_ms.pk,
    today=TODAY.isoformat(),
    other_status=ko_todo.pk,
    large_todo=large_todo.pk,
    revoked_perm=ObjectPermission.objects.get(name="e2e revoked change").pk,
)


# ------------------------------------------------------------------ M5 fixtures (tests/e2e/seed_m5.py)
# seed_m5.py runs in this namespace: it may use the objects above, must add its IDs to ``ids`` and may add users to
# ``extra_sessions`` ({key: user}); their browser sessions are written with the others.
extra_sessions = {}
_m5_seed = os.path.join(os.environ.get("NBP_E2E_SEED_DIR", ""), "seed_m5.py")
if os.environ.get("NBP_E2E_SEED_DIR") and os.path.isfile(_m5_seed):
    with open(_m5_seed, encoding="utf-8") as _fh:
        exec(compile(_fh.read(), _m5_seed, "exec"))  # noqa: S102 (the suite's own fixture file)

# ------------------------------------------------------------------ M6 fixtures (tests/e2e/seed_m6.py), same contract
_m6_seed = os.path.join(os.environ.get("NBP_E2E_SEED_DIR", ""), "seed_m6.py")
if os.environ.get("NBP_E2E_SEED_DIR") and os.path.isfile(_m6_seed):
    with open(_m6_seed, encoding="utf-8") as _fh:
        exec(compile(_fh.read(), _m6_seed, "exec"))  # noqa: S102 (the suite's own fixture file)

# ------------------------------------------------------------------ M7 fixtures (seed_m7.py: e-mail), same contract
_m7_seed = os.path.join(os.environ.get("NBP_E2E_SEED_DIR", ""), "seed_m7.py")
if os.environ.get("NBP_E2E_SEED_DIR") and os.path.isfile(_m7_seed):
    with open(_m7_seed, encoding="utf-8") as _fh:
        exec(compile(_fh.read(), _m7_seed, "exec"))  # noqa: S102 (the suite's own fixture file)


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
        {
            "admin": session_for(admin),
            "limited": session_for(limited),
            "viewer": session_for(viewer),
            "constrained": session_for(constrained),
            "tenant": session_for(tenant),
            "revoked": session_for(revoked),
            **{key: session_for(user) for key, user in extra_sessions.items()},
            "cookie": settings.SESSION_COOKIE_NAME,
        },
        fh,
    )
print("SEED " + json.dumps(ids))
