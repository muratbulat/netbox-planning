#!/usr/bin/env python3
"""
README screenshots of sanitized synthetic data (docs/images/*.png), taken in a real Chromium at 1440x900.

    NBP_E2E_DB=... NBP_E2E_PORT=... NBP_E2E_STATE=... NBP_E2E_REDIS_DB=... \
        tests/e2e/e2e.sh start && ~/pw/bin/python tools/lab/screenshots.py [--out DIR]

Runs only against the isolated e2e instance (``tests/e2e/e2e_common.guard``: never port 8000, never the live
database). It loads the instance's synthetic fixtures, then a demo data set with generic names (board "Network
operations", tasks such as "Core network refresh: stage core-sw-01", sites DC-North/DC-South/Branch-East, an example
carrier, demo users "Net Engineer" and "Ops Planner"), and takes:

    kanban.png  kanban-dark.png  kanban-tr.png  task-drawer.png  calendar.png  my-work.png
    planned-change.png  maintenance-window.png

No account name is visible: the user menu's name is replaced by "Demo user" in the page before each shot (the
screenshot run only; the application is not changed). Each PNG is reduced to a 256-colour palette with Pillow from
the NetBox environment (``NETBOX_ROOT/venv``) when it is available, which keeps them well under 400 KB.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "e2e"))

from e2e_common import BASE, guard, launch, new_context, seed, sessions, shell, wait_js  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

VIEWPORT = (1440, 900)
DEMO_BOARD = "Network operations"

# ------------------------------------------------------------------ demo data (isolated database only)
DEMO_DATA = r"""
import datetime as dt
import json
from circuits.models import Provider
from dcim.models import Device, DeviceRole, DeviceType, Manufacturer, Site
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from extras.models import Tag
from netbox_planning.models import (Board, MaintenanceImpact, MaintenanceWindow, Milestone, PlannedChange, Task,
                                    TaskObject, TaskStatus)
from netbox_planning.services import planned_changes
from netbox_planning.services.calendar import TIMEZONE_PREFERENCE, local_now
from django.utils import timezone
from users.models import Group

U = get_user_model()
admin = U.objects.get(username="e2e-admin")
admin.first_name, admin.last_name = "Demo", "Admin"
admin.save()
Board.objects.filter(name="Network operations").delete()
MaintenanceWindow.objects.filter(name__startswith="Demo: ").delete()
today = local_now(admin).date()
D = lambda n: today + dt.timedelta(days=n)


def person(username, first, last):
    user, _ = U.objects.get_or_create(username=username)
    user.first_name, user.last_name = first, last
    user.set_unusable_password()
    user.save()
    return user


net = person("demo-net", "Net", "Engineer")
planner = person("demo-planner", "Ops", "Planner")
team, _ = Group.objects.get_or_create(name="Network team")
net.groups.add(team)

board = Board.objects.create(name="Network operations", slug="network-operations")
board.statuses.all().delete()
spec = (("Backlog", "backlog", "8a8f98", 100), ("To do", "unstarted", "3b82f6", 200),
        ("In progress", "started", "f59e0b", 300), ("Review", "started", "a855f7", 400),
        ("Done", "completed", "10b981", 600))
st = {n: TaskStatus.objects.create(board=board, name=n, group=g, color=c, weight=w) for n, g, c, w in spec}
tags = {n: Tag.objects.get_or_create(name=n, slug=n.lower(), defaults={"color": c})[0]
        for n, c in (("Network", "2196f3"), ("Power", "ff9800"), ("Cabling", "4caf50"))}
cutover = Milestone.objects.create(board=board, name="Phase 1 cutover", due_date=D(9))

mfr, _ = Manufacturer.objects.get_or_create(name="Example Networks", slug="example-networks")
dtype, _ = DeviceType.objects.get_or_create(manufacturer=mfr, model="EX-4800 switch", slug="ex-4800")
role, _ = DeviceRole.objects.get_or_create(name="Core switch", slug="core-switch")
sites = {n: Site.objects.get_or_create(name=n, slug=n.lower())[0] for n in ("DC-North", "DC-South", "Branch-East")}
devices = {}
for name, site in (("core-sw-01", "DC-North"), ("core-sw-02", "DC-South"), ("edge-rtr-01", "Branch-East")):
    devices[name] = Device.objects.get_or_create(name=name, site=sites[site],
                                                 defaults={"device_type": dtype, "role": role})[0]
    devices[name].description = "Core switch (current)"
    devices[name].save()
carrier, _ = Provider.objects.get_or_create(name="Example Carrier", slug="example-carrier")


def task(title, status, link=(), assignees=(), tag=(), **kw):
    t = Task.objects.create(board=board, status=st[status], title=title, created_by=admin, **kw)
    if assignees:
        t.assignees.set(assignees)
    if tag:
        t.tags.set([tags[n] for n in tag])
    for obj in link:
        TaskObject.objects.create(task=t, object=obj)
    return t


task("Document spare optics", "Backlog", tag=["Cabling"], priority="low")
task("Review rack elevations", "Backlog", link=[sites["DC-South"]], due_date=D(20))
task("Core network refresh: order switches", "To do", assignees=[planner], tag=["Network"], priority="urgent",
     milestone=cutover, due_date=D(-2))
task("Patch panel labelling", "To do", link=[sites["DC-North"]], assignees=[admin], tag=["Cabling"],
     due_date=D(0), priority="medium")
task("Prepare change window for firmware upgrade", "To do", assignees=[net], team=team, due_date=D(3),
     tag=["Network"])
stage = task("Core network refresh: stage core-sw-01", "In progress", link=[devices["core-sw-01"], sites["DC-North"]],
             assignees=[net, admin], tag=["Network", "Power"], priority="high", milestone=cutover,
             start_date=D(-1), due_date=D(4),
             description="Rack, cable and burn in the new core switch before the cutover.\n\n"
                         "- Confirm power feeds A and B\n- Load the base configuration\n- Hand over to the planner")
task("Migrate uplinks to the new aggregation switches", "In progress", link=[devices["core-sw-02"]],
     assignees=[planner], tag=["Network"], due_date=D(6), milestone=cutover)
task("Validate BGP sessions after cutover", "Review", link=[devices["edge-rtr-01"]], assignees=[net], due_date=D(8),
     priority="high")
task("Update network diagrams", "Review", assignees=[admin], due_date=D(10))
task("Replace failed PSU in rack 14", "Done", link=[sites["DC-North"]], assignees=[net], tag=["Power"],
     due_date=D(-3))
task("Install monitoring agent on edge routers", "Done", assignees=[planner], due_date=D(-5))
task("Renew SFP inventory", "To do", assignees=[admin], due_date=D(-4), priority="medium")
task("Order patch cables", "To do", assignees=[admin], due_date=D(2))

now = timezone.now().replace(minute=0, second=0, microsecond=0)
window = MaintenanceWindow.objects.create(
    name="Demo: Core switch firmware upgrade", kind="maintenance", status="confirmed", change_freeze=True,
    starts_at=now + dt.timedelta(days=3, hours=8), ends_at=now + dt.timedelta(days=3, hours=12), created_by=admin,
    description="Firmware upgrade of the core switches, one site at a time.")
for obj in (sites["DC-North"], sites["DC-South"]):
    MaintenanceImpact.objects.create(window=window, object=obj)
outage = MaintenanceWindow.objects.create(
    name="Demo: Carrier fibre maintenance", kind="outage", status="scheduled", provider=carrier,
    starts_at=now + dt.timedelta(days=6, hours=2), ends_at=now + dt.timedelta(days=6, hours=6), created_by=admin)
MaintenanceImpact.objects.create(window=outage, object=sites["Branch-East"])
Task.objects.filter(pk=Task.objects.get(title="Prepare change window for firmware upgrade").pk).update(
    maintenance_window=window)

# Only demo data may be visible (assignee and tag pickers, the calendar): the other synthetic fixtures go.
# This is the isolated instance only; every suite starts with ``e2e.sh seed``, which restores its own fixtures.
U.objects.exclude(username__in=["e2e-admin", "demo-net", "demo-planner"]).delete()
Group.objects.exclude(pk=team.pk).delete()
Tag.objects.exclude(pk__in=[t.pk for t in tags.values()]).delete()
Board.objects.exclude(pk=board.pk).delete()
Task.objects.exclude(board=board).delete()
MaintenanceWindow.objects.exclude(pk__in=[window.pk, outage.pk]).delete()
Device.objects.exclude(pk__in=[d.pk for d in devices.values()]).delete()
Site.objects.exclude(pk__in=[s.pk for s in sites.values()]).delete()
Provider.objects.exclude(pk=carrier.pk).delete()

PlannedChange.objects.filter(task=stage).delete()
change = planned_changes.plan(admin, stage, object_type="dcim.device", object_id=devices["core-sw-01"].pk,
                              payload={"description": "Core switch 01 (new aggregation role)"},
                              note="Applied after the cutover review")
print("DEMO " + json.dumps({"board": board.pk, "stage": stage.pk, "change": change.pk, "window": window.pk}))
"""

# Replace every visible account name by a generic label (screenshot run only).
MASK_JS = """(names) => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const text = n.textContent.trim();
        if (text in names) n.textContent = names[text];  // a whole text node ("Admin")
        else if (text.includes('e2e-admin')) n.textContent = n.textContent.replaceAll('e2e-admin', 'Demo user');
    }
}"""


def shoot(page, name, out, mask):
    page.evaluate(MASK_JS, mask)
    page.mouse.move(5, 5)
    path = out / f"{name}.png"
    page.screenshot(path=str(path))
    return path


def shrink(path):
    """Palette-reduce a PNG with Pillow from the NetBox environment; leave it unchanged if that is unavailable."""
    python = Path(os.environ.get("NETBOX_ROOT", "/opt/netbox")) / "venv" / "bin" / "python"
    if not python.exists():
        return
    code = (
        "import sys; from PIL import Image; p = sys.argv[1]; im = Image.open(p).convert('RGB');"
        "im.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(p, optimize=True)"
    )
    subprocess.run([str(python), "-I", "-c", code, str(path)], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=REPO / "docs" / "images")
    args = parser.parse_args()
    guard()
    seed()  # sessions for the synthetic users; the demo data follows
    import json
    import re

    demo = json.loads(re.search(r"^DEMO (\{.*\})$", shell(DEMO_DATA), re.M).group(1))
    session = sessions()
    args.out.mkdir(parents=True, exist_ok=True)
    base = f"/plugins/planning/boards/{demo['board']}/kanban/"
    mask = {"e2e-admin": "Demo user", "Admin": "Planner"}
    with sync_playwright() as pw:
        browser = launch(pw)

        def open_page(path, language="en", theme="light"):
            ctx, page = new_context(browser, session, "admin", language, theme, VIEWPORT)
            page.goto(BASE + path, wait_until="networkidle")
            return ctx, page

        for name, language, theme in (
            ("kanban", "en", "light"),
            ("kanban-dark", "en", "dark"),
            ("kanban-tr", "tr", "light"),
        ):
            ctx, page = open_page(base, language, theme)
            page.wait_for_selector("[data-testid=kanban-card]")
            shoot(page, name, args.out, mask)
            ctx.close()

        ctx, page = open_page(base)
        page.locator("[data-testid=kanban-card] .nbp-card-title", has_text="stage core-sw-01").first.click()
        wait_js(
            page,
            "() => { const d = document.getElementById('nbp-drawer'); return !!(d && d.open && "
            "d.querySelector('.nbp-drawer-inner') && document.getElementById('nbp-drawer-body')"
            ".getAttribute('aria-busy') !== 'true'); }",
        )
        shoot(page, "task-drawer", args.out, mask)
        ctx.close()

        ctx, page = open_page("/plugins/planning/calendar/")
        wait_js(page, "() => document.querySelectorAll('.fc-event').length > 3")
        shoot(page, "calendar", args.out, mask)
        ctx.close()

        ctx, page = open_page("/plugins/planning/my-work/")
        page.wait_for_selector("[data-testid=my-work-row]")
        shoot(page, "my-work", args.out, mask)
        ctx.close()

        ctx, page = open_page(f"/plugins/planning/planned-changes/{demo['change']}/")
        shoot(page, "planned-change", args.out, mask)
        ctx.close()

        ctx, page = open_page(f"/plugins/planning/maintenance-windows/{demo['window']}/")
        shoot(page, "maintenance-window", args.out, mask)
        ctx.close()
        browser.close()
    for path in sorted(args.out.glob("*.png")):
        shrink(path)
        print(f"{path.name}: {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
