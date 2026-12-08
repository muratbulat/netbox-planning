# M5 browser fixtures (My work, overdue alerts, feed tokens, notifications). Executed by seed.py in its namespace
# (see the comment there): re-runnable, synthetic data only, isolated e2e database only. Owner: frontend agent.
# ruff: noqa: F821 (the names come from seed.py, which runs this file in its own namespace)
#
# Users (sessions in sessions.json under the same keys):
#   m5_worker  e2e-m5-worker: tasks on "Ops" (view/change) in every My-work bucket, a team queue, a task overdue
#              and linked to e2e-sw1, a task on the hidden "Secret" board (never shown), one feed token.
#   m5_idle    e2e-m5-idle: may view tasks on "Ops" but has no work (empty states).
#   m5_busy    e2e-m5-busy: 55 undated tasks (the "more" link of a bucket, 50 rows shown).
from netbox_planning.models import CalendarFeedToken
from netbox_planning.services import feeds as _m5_feeds
from netbox_planning.services.calendar import get_timezone

# ------------------------------------------------------------------ reset
Task.objects.filter(title__startswith="M5 ").delete()
m5_worker, m5_idle, m5_busy = (make_user(n) for n in ("e2e-m5-worker", "e2e-m5-idle", "e2e-m5-busy"))
CalendarFeedToken.objects.filter(user__in=[m5_worker, m5_idle, m5_busy, admin]).delete()
m5_team, _ = Group.objects.get_or_create(name="E2E M5 Field")
m5_worker.groups.set([m5_team])
m5_idle.groups.clear()
m5_busy.groups.clear()
m5_teammate = make_user("e2e-m5-teammate")
m5_teammate.groups.set([m5_team])

# One calendar day for fixtures, server and browser: the M5 users get an explicit calendar time zone (the admin's,
# or NBP_E2E_M5_TIMEZONE to exercise a date that differs from the host's or UTC), and every M5 date is counted from
# their calendar day. Without it they fell back to NetBox TIME_ZONE (UTC) while the dates came from the admin's day,
# so between 23:00 and 24:00 UTC every My-work bucket was off by one.
M5_TIMEZONE = os.environ.get("NBP_E2E_M5_TIMEZONE") or admin.config.get(TIMEZONE_PREFERENCE)
for _user in (m5_worker, m5_idle, m5_busy, m5_teammate):
    _user.config.set(TIMEZONE_PREFERENCE, M5_TIMEZONE, commit=True)
M5_TODAY = local_now(m5_worker).date()
assert str(get_timezone(m5_worker)) == M5_TIMEZONE, f"unknown time zone {M5_TIMEZONE!r}"

for _user, _tag in ((m5_worker, "m5 worker"), (m5_idle, "m5 idle"), (m5_busy, "m5 busy")):
    board_perms(_user, _tag, "ops", ["view", "change"], {"board__slug": "ops"}, {"task__board__slug": "ops"})
grant(m5_worker, "e2e m5 worker devices", ["view"], ["dcim.device"], None)
grant(m5_worker, "e2e m5 worker people", ["view"], ["users.user", "users.group"], None)


def m5_task(title, *, assignees=(), board=ops, status=None, **kw):
    status = status or (todo if board == ops else board.statuses.get(name="To do"))
    t = Task.objects.create(board=board, status=status, title=f"M5 {title}", created_by=admin, **kw)
    if assignees:
        t.assignees.set(assignees)
    return t


_d = dt.timedelta
m5 = {
    "overdue": m5_task("Overdue PSU swap", assignees=[m5_worker], due_date=M5_TODAY - _d(days=3), priority="urgent"),
    "overdue_device": m5_task("Overdue firmware on sw1", assignees=[m5_worker], due_date=M5_TODAY - _d(days=1)),
    "today": m5_task("Patch panel labels", assignees=[m5_worker], due_date=M5_TODAY, priority="high"),
    "upcoming": m5_task("Rack audit", assignees=[m5_worker, m5_teammate], due_date=M5_TODAY + _d(days=2)),
    "later": m5_task("Fibre survey", assignees=[m5_worker], due_date=M5_TODAY + _d(days=45), priority="low"),
    "undated": m5_task("Document spares", assignees=[m5_worker]),
    "queued": m5_task("Queued on the field team", team=m5_team, due_date=M5_TODAY + _d(days=1)),
    "teammate": m5_task("Teammate's job", assignees=[m5_teammate], team=m5_team, due_date=M5_TODAY + _d(days=1)),
    "closed": m5_task("Closed work", assignees=[m5_worker], status=done, due_date=M5_TODAY - _d(days=2)),
    "hidden": m5_task("Secret board work", assignees=[m5_worker], board=secret, due_date=M5_TODAY - _d(days=2)),
}
TaskObject.objects.create(task=m5["overdue_device"], object=device)
Task.assignees.through.objects.bulk_create(
    Task.assignees.through(task_id=t.pk, user_id=m5_busy.pk)
    for t in Task.objects.bulk_create(
        Task(board=ops, status=todo, title=f"M5 busy {n:02d}", created_by=admin) for n in range(55)
    )
)
m5_token, _m5_secret = _m5_feeds.create_token(admin, name="E2E admin phone")  # another user's token (404 for others)
del _m5_secret  # never written anywhere

ids.update(
    **{f"m5_{key}": t.pk for key, t in m5.items()},
    m5_timezone=M5_TIMEZONE,
    m5_calendar_day=M5_TODAY.isoformat(),
    m5_team=m5_team.pk,
    m5_device=device.pk,
    m5_admin_token=m5_token.pk,
)
extra_sessions.update(m5_worker=m5_worker, m5_idle=m5_idle, m5_busy=m5_busy)
