# M6 browser fixtures (planned changes). Executed by seed.py in its namespace: re-runnable, synthetic data only,
# isolated e2e database only. Owner: QA agent.
# ruff: noqa: F821 (the names come from seed.py, which runs this file in its own namespace)
#
# Objects: devices e2e-pc-sw1/-sw2/-sw3 (description "pc original") on "E2E Site"; task "M6 Rack move" on Ops, due
# 2026-12-16 (the effective date of a change planned without a date).
# Users (sessions under the same keys):
#   m6_planner   e2e-m6-planner: add/view/change planned changes, view the task, view+change devices (no approve).
#   m6_approver  e2e-m6-approver: view+approve planned changes, view the task and devices.
#   m6_viewer    e2e-m6-viewer: views planned changes and the task but only the device e2e-sw2 (not e2e-pc-*).
#   m6_nochange  e2e-m6-nochange: view+change planned changes, view devices but may not change them.
from netbox_planning.models import PlannedChange

PlannedChange.objects.filter(task__title__startswith="M6 ").delete()
PlannedChange.objects.filter(object_id__in=Device.objects.filter(name__startswith="e2e-pc-").values("pk")).delete()
Task.objects.filter(title__startswith="M6 ").delete()
Device.objects.filter(name__startswith="e2e-pc-").delete()

m6_devices = {}
for _n in (1, 2, 3):
    m6_devices[_n] = Device.objects.create(
        name=f"e2e-pc-sw{_n}", site=site, device_type=dtype, role=role, description="pc original"
    )
m6_task = Task.objects.create(
    board=ops, status=todo, title="M6 Rack move", created_by=admin, due_date=dt.date(2026, 12, 16)
)

m6_planner, m6_approver, m6_viewer, m6_nochange = (
    make_user(n) for n in ("e2e-m6-planner", "e2e-m6-approver", "e2e-m6-viewer", "e2e-m6-nochange")
)
_lookups = ["dcim.site", "dcim.devicerole", "dcim.devicetype", "dcim.manufacturer"]
for _user, _tag, _pc, _device in (
    (m6_planner, "m6 planner", ["add", "view", "change"], ["view", "change"]),
    (m6_approver, "m6 approver", ["view", "approve"], ["view"]),
    (m6_viewer, "m6 viewer", ["view"], ["view"]),
    (m6_nochange, "m6 nochange", ["view", "change"], ["view"]),
):
    board_perms(_user, _tag, "ops", ["view"], {"board__slug": "ops"}, {"task__board__slug": "ops"})
    grant(_user, f"e2e {_tag} changes", _pc, ["netbox_planning.plannedchange"], None)
    # The viewer sees one device, not the targets of the changes.
    grant(_user, f"e2e {_tag} devices", _device, ["dcim.device"], {"name": "e2e-sw2"} if _user == m6_viewer else None)
    grant(_user, f"e2e {_tag} lookups", ["view"], _lookups, None)

ids.update(
    m6_task=m6_task.pk,
    m6_dev1=m6_devices[1].pk,
    m6_dev2=m6_devices[2].pk,
    m6_dev3=m6_devices[3].pk,
)
extra_sessions.update(m6_planner=m6_planner, m6_approver=m6_approver, m6_viewer=m6_viewer, m6_nochange=m6_nochange)
