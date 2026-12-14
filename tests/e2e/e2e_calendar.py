"""
M4 calendar in a real browser against the isolated server (tests/e2e/README.md).

English and Turkish, light and dark; view switching, filters, detail navigation, add-with-date, drag/resize with
confirm and cancel, conflict (412), server validation, permission loss, read-only events for a constrained user,
maintenance windows and outages with server-side warnings, the 07:00 scroll and time zone/DST conversion.
"""

from e2e_common import (
    BASE,
    finish,
    guard,
    launch,
    new_context,
    next_frame,
    output_dir,
    probe_js,
    seed,
    sessions,
    shell,
    wait_js,
)
from e2e_common import check as check
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("calendar")
CAL = "/plugins/planning/calendar/"


def open_cal(page, query="date=2026-12-01", shot=None):
    page.goto(f"{BASE}{CAL}?{query}", wait_until="networkidle")
    page.wait_for_selector(".fc-view-harness")
    page.wait_for_function("document.querySelector('#nbp-calendar-counts').textContent.length > 0")
    if shot:
        page.screenshot(path=str(OUT / f"{shot}.png"), full_page=True)


def ev(page, title):
    return page.locator(".fc-event", has_text=title).first


def ev_data(page, eid):
    return page.evaluate(
        "id => { const e = window.nbpCalendar.getEventById(id); return e && "
        "{start: e.startStr, end: e.endStr, allDay: e.allDay, editable: e.extendedProps.editable}; }",
        eid,
    )


def api(page, path):
    return page.request.get(f"{BASE}/api/plugins/planning/{path}").json()


def drag_to_day(page, locator, day, view="month"):
    locator.scroll_into_view_if_needed()
    b = locator.bounding_box()
    target = page.locator(
        f'td.fc-daygrid-day[data-date="{day}"]' if view == "month" else f'td[data-date="{day}"]'
    ).first
    t = target.bounding_box()
    sx, sy = b["x"] + min(20, b["width"] / 2), b["y"] + b["height"] / 2
    tx, ty = t["x"] + t["width"] / 2, t["y"] + t["height"] * 0.75
    page.mouse.move(sx, sy)
    page.mouse.down()
    for i in range(1, 16):
        page.mouse.move(sx + (tx - sx) * i / 15, sy + (ty - sy) * i / 15)
    page.mouse.up()
    dropped(page)


def resize_to_day(page, locator, day):
    locator.hover()
    handle = locator.locator(".fc-event-resizer-end")
    b = handle.bounding_box()
    t = page.locator(f'td.fc-daygrid-day[data-date="{day}"]').first.bounding_box()
    sx, sy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    tx, ty = t["x"] + t["width"] * 0.7, sy if abs(t["y"] - b["y"]) < t["height"] else t["y"] + t["height"] / 2
    page.mouse.move(sx, sy)
    page.mouse.down()
    for i in range(1, 16):
        page.mouse.move(sx + (tx - sx) * i / 15, sy + (ty - sy) * i / 15)
    page.mouse.up()
    dropped(page)


def dropped(page):
    """After a drop: the confirmation dialog opened or a message appeared; a refused drag changes nothing (frames).

    A probe, not a wait that must succeed: for a read-only item nothing appears, and the caller's check asserts that."""
    next_frame(page)
    probe_js(
        page,
        "document.getElementById('nbp-calendar-confirm').open || "
        "document.querySelector('#nbp-calendar-messages .alert')",
        timeout=1500,
    )


def confirm(page):
    """Confirm the pending change; returns the message once the calendar has refetched its events."""
    with page.expect_response(lambda r: "format=fullcalendar" in r.url, timeout=10000):
        page.locator("#nbp-calendar-confirm-ok").click()
    next_frame(page)
    return last_toast(page)


def dialog_open(page):
    return page.evaluate("document.getElementById('nbp-calendar-confirm').open")


def last_toast(page):
    page.wait_for_selector("#nbp-calendar-messages .alert", timeout=8000)
    loc = page.locator("#nbp-calendar-messages .alert").last
    return loc.get_attribute("data-level"), loc.inner_text()


def clear_toasts(page):
    page.evaluate("document.getElementById('nbp-calendar-messages').innerHTML = ''")


with sync_playwright() as pw:
    browser = launch(pw)

    # ---------------------------------------------------------------- admin, English, light
    ctx, page = new_context(browser, SESSION, "admin")
    page.goto(BASE + "/", wait_until="networkidle")
    check("menu: Planning > Calendar link", lambda: (page.locator(f'a[href="{CAL}"]').count() > 0, ""))
    open_cal(page, shot="admin-en-light-month")
    titles = page.locator(".fc-event-title").all_inner_texts()
    check(
        "month: dated tasks and milestone shown",
        lambda: (
            all(
                t in titles
                for t in ("Cal span", "Cal due-only", "Cal timed", "Cal secret", "Cal milestone", "Cal closed")
            ),
            titles,
        ),
    )
    check("month: undated task absent", lambda: ("Hidden task" not in titles, titles))
    check(
        "month: title is December 2026",
        lambda: (
            "December 2026" in page.locator(".fc-toolbar-title").inner_text(),
            page.locator(".fc-toolbar-title").inner_text(),
        ),
    )
    span = ev_data(page, f"task-{IDS['span']}")
    check(
        "inclusive due date -> exclusive all-day end",
        lambda: (span == {"start": "2026-12-07", "end": "2026-12-10", "allDay": True, "editable": True}, span),
    )
    check(
        "closed task struck through",
        lambda: ("nbp-closed" in (ev(page, "Cal closed").get_attribute("class") or ""), ""),
    )
    check(
        "event counts line",
        lambda: (
            "Tasks:" in page.locator("#nbp-calendar-counts").inner_text(),
            page.locator("#nbp-calendar-counts").inner_text(),
        ),
    )
    check(
        "time zone badge",
        lambda: (
            page.locator("#nbp-calendar-timezone").inner_text().strip() != "",
            page.locator("#nbp-calendar-timezone").inner_text(),
        ),
    )

    # view switching + URL state
    for button, view_cls, view in (
        ("timeGridWeek", "fc-timeGridWeek-view", "timeGridWeek"),
        ("timeGridDay", "fc-timeGridDay-view", "timeGridDay"),
        ("listWeek", "fc-listWeek-view", "listWeek"),
        ("dayGridMonth", "fc-dayGridMonth-view", "dayGridMonth"),
    ):
        page.locator(f".fc-{button}-button").click()
        page.wait_for_selector(f".{view_cls}")
        wait_js(page, "v => location.search.includes('view=' + v)", arg=view)
        check(f"view switch {view}: URL state", lambda v=view: (f"view={v}" in page.url, page.url))
    check(
        "agenda button label",
        lambda: (
            page.locator(".fc-listWeek-button").inner_text() == "Agenda",
            page.locator(".fc-listWeek-button").inner_text(),
        ),
    )
    open_cal(page, "view=timeGridWeek&date=2026-12-07", shot="admin-en-light-week")
    timed = ev_data(page, f"task-{IDS['timed']}")
    check(
        "week: timed task at wall-clock 09:00-11:00",
        lambda: (
            timed["start"] == "2026-12-08T09:00:00Z" and timed["end"] == "2026-12-08T11:00:00Z" and not timed["allDay"],
            timed,
        ),
    )
    check(
        "week: timed event text",
        lambda: (
            "09:00" in ev(page, "Cal timed").inner_text() or "9:00" in ev(page, "Cal timed").inner_text(),
            ev(page, "Cal timed").inner_text(),
        ),
    )
    open_cal(page, "view=timeGridDay&date=2026-03-29", shot="admin-en-light-day-dst")
    dst = ev_data(page, f"task-{IDS['dst']}")
    check(
        "DST day: times kept as entered (01:30-03:30)",
        lambda: (dst["start"] == "2026-03-29T01:30:00Z" and dst["end"] == "2026-03-29T03:30:00Z", dst),
    )
    open_cal(page, "view=listWeek&date=2026-12-07", shot="admin-en-light-agenda")
    check(
        "agenda lists the week's items",
        lambda: (page.locator(".fc-list-event").count() >= 3, page.locator(".fc-list-event-title").all_inner_texts()),
    )

    # filters
    open_cal(page, f"date=2026-12-01&board_id={IDS['secret_board']}", shot="admin-en-filter-board")
    t = page.locator(".fc-event-title").all_inner_texts()
    # seed_m5.py also puts "M5 Secret board work" on the Secret board, due two days before the run date, so it is
    # in this month view only when the run date puts it there; nothing from another board may appear.
    check(
        "filter board=Secret",
        lambda: ([x for x in t if x != "M5 Secret board work"] == ["Cal secret"] and len(t) == len(set(t)), t),
    )
    check(
        "filter form keeps board selection",
        lambda: ("Secret" in page.locator("#nbp-calendar-filters").inner_text(), ""),
    )
    open_cal(page, f"date=2026-12-01&assignee_id={IDS['limited_user']}")
    t = page.locator(".fc-event-title").all_inner_texts()
    check("filter assignee: task only, milestones hidden", lambda: (t == ["Cal assigned"], t))
    open_cal(page, f"date=2026-12-01&team_id={IDS['noc']}")
    t = page.locator(".fc-event-title").all_inner_texts()
    check("filter team", lambda: (t == ["Cal assigned"], t))
    open_cal(page, "date=2026-12-01&kind=milestone")
    t = page.locator(".fc-event-title").all_inner_texts()
    check("filter kind=milestone", lambda: (sorted(t) == ["Cal milestone", "Cutover"], t))
    # form submit path (UI): choose kind checkbox and apply
    open_cal(page)
    page.locator('#nbp-calendar-filters input[name="kind"][value="milestone"]').check()
    page.locator('#nbp-calendar-filters button[type="submit"]').click()
    page.wait_for_load_state("networkidle")
    page.wait_for_function("document.querySelector('#nbp-calendar-counts').textContent.length > 0")
    t = page.locator(".fc-event-title").all_inner_texts()
    check(
        "filter form submit keeps view/date and filters",
        lambda: (
            sorted(t) == ["Cal milestone", "Cutover"]
            and "date=2026-12-01" in page.url
            and "view=dayGridMonth" in page.url,
            (t, page.url),
        ),
    )

    # detail navigation
    open_cal(page)
    ev(page, "Cal due-only").click()
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)  # M3: a task opens the drawer
    check(
        "click event opens the task drawer",
        lambda: (page.locator("[data-testid=drawer-title]").input_value() == "Cal due-only", page.url),
    )
    page.locator("[data-testid=drawer-full-page]").click()
    page.wait_for_load_state("networkidle")
    check(
        "drawer 'Open full page' reaches the task detail",
        lambda: (page.url.endswith(f"/plugins/planning/tasks/{IDS['due']}/"), page.url),
    )
    open_cal(page)
    ev(page, "Cal milestone").click()
    page.wait_for_load_state("networkidle")
    check(
        "click milestone opens milestone detail",
        lambda: (page.url.endswith(f"/plugins/planning/milestones/{IDS['milestone']}/"), page.url),
    )

    # add task on a selected day
    open_cal(page)
    page.locator('td.fc-daygrid-day[data-date="2026-12-22"] .fc-daygrid-day-frame').click(position={"x": 60, "y": 70})
    href = page.locator("#nbp-calendar-add").get_attribute("href")
    check("day click prefills add-task link", lambda: ("due_date=2026-12-22" in href and "return_url=" in href, href))
    check(
        "add button label shows the date",
        lambda: (
            "Dec 22, 2026" in page.locator("#nbp-calendar-add").inner_text(),
            page.locator("#nbp-calendar-add").inner_text(),
        ),
    )
    page.locator("#nbp-calendar-add").click()
    page.wait_for_load_state("networkidle")
    check(
        "native add form with due date",
        lambda: (
            page.locator("#id_due_date").input_value() == "2026-12-22" and "/tasks/add/" in page.url,
            page.locator("#id_due_date").input_value(),
        ),
    )
    page.screenshot(path=str(OUT / "admin-en-add-task-prefilled.png"), full_page=True)

    # drag: cancel
    open_cal(page)
    drag_to_day(page, ev(page, "Cal due-only"), "2026-12-17")
    opened = dialog_open(page)
    body = page.locator("#nbp-calendar-confirm-body").inner_text() if opened else ""
    page.screenshot(path=str(OUT / "admin-en-confirm.png"))
    check("drag opens confirmation", lambda: (opened and "Cal due-only" in body and "Dec 17, 2026" in body, body))
    page.locator("#nbp-calendar-confirm-cancel").click()
    lvl, msg = last_toast(page)
    check(
        "cancel: event restored + message",
        lambda: (ev_data(page, f"task-{IDS['due']}")["start"] == "2026-12-10" and "cancelled" in msg, msg),
    )
    check("cancel: nothing saved", lambda: (api(page, f"tasks/{IDS['due']}/")["due_date"] == "2026-12-10", ""))
    clear_toasts(page)

    # drag: confirm
    drag_to_day(page, ev(page, "Cal due-only"), "2026-12-17")
    lvl, msg = confirm(page)
    check(
        "confirm: saved",
        lambda: (lvl == "success" and api(page, f"tasks/{IDS['due']}/")["due_date"] == "2026-12-17", (lvl, msg)),
    )
    check("confirm: calendar refreshed", lambda: (ev_data(page, f"task-{IDS['due']}")["start"] == "2026-12-17", ""))
    changes = page.request.get(f"{BASE}/api/core/object-changes/?changed_object_id={IDS['due']}&action=update").json()[
        "results"
    ]
    check(
        "confirm: change logged with user",
        lambda: (
            any(c["user_name"] == "e2e-admin" and c["postchange_data"]["due_date"] == "2026-12-17" for c in changes),
            len(changes),
        ),
    )
    clear_toasts(page)

    # drag all-day span: both dates shift
    drag_to_day(page, ev(page, "Cal span"), "2026-12-08")
    confirm(page)
    s = api(page, f"tasks/{IDS['span']}/")
    check(
        "move span: start and due shift together",
        lambda: ((s["start_date"], s["due_date"]) == ("2026-12-08", "2026-12-10"), (s["start_date"], s["due_date"])),
    )
    clear_toasts(page)

    # resize span end
    resize_to_day(page, ev(page, "Cal span"), "2026-12-11")
    opened = dialog_open(page)
    if opened:
        confirm(page)
    s = api(page, f"tasks/{IDS['span']}/")
    check(
        "resize: due date changes only",
        lambda: (
            opened and (s["start_date"], s["due_date"]) == ("2026-12-08", "2026-12-11"),
            (opened, s["start_date"], s["due_date"]),
        ),
    )
    clear_toasts(page)
    check(
        "resize disabled for single-date task",
        lambda: (
            page.evaluate(f"window.nbpCalendar.getEventById('task-{IDS['closed']}').durationEditable") is False,
            "",
        ),
    )

    # milestone drag
    drag_to_day(page, ev(page, "Cal milestone"), "2026-12-16")
    confirm(page)
    check(
        "milestone drag saves due date",
        lambda: (api(page, f"milestones/{IDS['milestone']}/")["due_date"] == "2026-12-16", ""),
    )
    clear_toasts(page)

    # conflict: the record changes after the calendar loaded it
    open_cal(page)
    shell(
        f"from netbox_planning.models import Task\nt=Task.objects.get(pk={IDS['due']})\nt.snapshot()\n"
        "t.priority='urgent'\nt.save()\nprint('bumped')\n"
    )
    drag_to_day(page, ev(page, "Cal due-only"), "2026-12-18")
    lvl, msg = confirm(page)
    page.screenshot(path=str(OUT / "admin-en-conflict.png"))
    check(
        "conflict: 412 -> warning, restored, unchanged",
        lambda: (
            lvl == "warning"
            and "someone else" in msg
            and api(page, f"tasks/{IDS['due']}/")["due_date"] == "2026-12-17"
            and ev_data(page, f"task-{IDS['due']}")["start"] == "2026-12-17",
            (lvl, msg),
        ),
    )
    clear_toasts(page)
    # after refresh the new ETag works
    drag_to_day(page, ev(page, "Cal due-only"), "2026-12-18")
    lvl, msg = confirm(page)
    check(
        "after conflict refresh, retry succeeds",
        lambda: (lvl == "success" and api(page, f"tasks/{IDS['due']}/")["due_date"] == "2026-12-18", (lvl, msg)),
    )
    clear_toasts(page)

    # server-side validation: the page's copy of the start date is tampered so the PATCH would put due before start
    open_cal(page)
    page.evaluate(f"window.nbpCalendar.getEventById('task-{IDS['span']}').setExtendedProp('start_date', '2026-12-30')")
    drag_to_day(page, ev(page, "Cal span"), "2026-12-09")
    lvl, msg = confirm(page)
    s = api(page, f"tasks/{IDS['span']}/")
    page.screenshot(path=str(OUT / "admin-en-validation.png"))
    check(
        "validation: 400 -> error message, restored, unchanged",
        lambda: (
            lvl == "danger"
            and "could not be rescheduled" in msg
            and (s["start_date"], s["due_date"]) == ("2026-12-08", "2026-12-11"),
            (lvl, msg),
        ),
    )
    clear_toasts(page)

    # all-day -> timed slot is refused client-side
    open_cal(page, "view=timeGridWeek&date=2026-12-14")
    m = ev(page, "Cal milestone")
    b = m.bounding_box()
    slot = page.locator('td.fc-timegrid-slot-lane[data-time="10:00:00"]').first.bounding_box()
    col = page.locator('td.fc-timegrid-col[data-date="2026-12-16"]').first.bounding_box()
    page.mouse.move(b["x"] + 10, b["y"] + b["height"] / 2)
    page.mouse.down()
    for i in range(1, 16):
        page.mouse.move(
            b["x"] + 10 + (col["x"] + 20 - b["x"] - 10) * i / 15, b["y"] + (slot["y"] + 5 - b["y"]) * i / 15
        )
    page.mouse.up()
    dropped(page)
    lvl, msg = last_toast(page)
    check(
        "all-day to timed slot refused, restored",
        lambda: (
            not dialog_open(page)
            and "not supported" in msg
            and ev_data(page, f"milestone-{IDS['milestone']}")["allDay"],
            msg,
        ),
    )
    ctx.close()

    # ---------------------------------------------------------------- constrained user
    ctx, page = new_context(browser, SESSION, "limited")
    open_cal(page, shot="limited-en-light-month")
    titles = page.locator(".fc-event-title").all_inner_texts()
    check("limited: other board's task hidden", lambda: ("Cal secret" not in titles and "Cal span" in titles, titles))
    check("limited: no add button (no add_task)", lambda: (page.locator("#nbp-calendar-add").count() == 0, ""))
    check(
        "limited: user/group filters hidden",
        lambda: (page.locator("#id_assignee_id").count() == 0 and page.locator("#id_team_id").count() == 0, ""),
    )
    ms = ev_data(page, f"milestone-{IDS['milestone']}")
    check(
        "limited: milestone read-only",
        lambda: (ms["editable"] is False and ev(page, "Cal milestone").get_attribute("data-editable") == "false", ms),
    )
    drag_to_day(page, ev(page, "Cal milestone"), "2026-12-23")
    check(
        "limited: read-only milestone cannot be dragged",
        lambda: (
            not dialog_open(page) and api(page, f"milestones/{IDS['milestone']}/")["due_date"] == "2026-12-16",
            "",
        ),
    )
    check("limited: own-board task editable", lambda: (ev_data(page, f"task-{IDS['due']}")["editable"] is True, ""))
    # permission removed after the calendar loaded
    shell(
        "from users.models import ObjectPermission\np=ObjectPermission.objects.get(name='e2e view ops tasks')\n"
        "p.actions=['view']\np.save()\nprint('revoked')\n"
    )
    drag_to_day(page, ev(page, "Cal due-only"), "2026-12-21")
    lvl, msg = confirm(page)
    page.screenshot(path=str(OUT / "limited-en-permission-lost.png"))
    check(
        "permission lost: refused, restored, unchanged",
        lambda: (
            lvl == "danger"
            and "permission" in msg
            and api(page, f"tasks/{IDS['due']}/")["due_date"] == "2026-12-18"
            and ev_data(page, f"task-{IDS['due']}")["start"] == "2026-12-18",
            (lvl, msg),
        ),
    )
    wait_js(page, f"!window.nbpCalendar.getEventById('task-{IDS['due']}').extendedProps.editable")
    check(
        "permission lost: events now read-only after refresh",
        lambda: (ev_data(page, f"task-{IDS['due']}")["editable"] is False, ""),
    )
    shell(
        "from users.models import ObjectPermission\np=ObjectPermission.objects.get(name='e2e view ops tasks')\n"
        "p.actions=['view','change']\np.save()\nprint('restored')\n"
    )
    page.goto(BASE + CAL.replace("calendar/", "boards/"), wait_until="networkidle")
    r = page.request.get(
        f"{BASE}/api/plugins/planning/calendar/?start=2026-12-01&end=2027-01-01&board_id={IDS['secret_board']}"
    )
    check(
        "limited: API board filter cannot reveal other board",
        lambda: (r.status == 200 and r.json()["tasks"] == [] and r.json()["milestones"] == [], r.status),
    )
    ctx.close()

    # ---------------------------------------------------------------- maintenance windows, outages, warnings
    ctx, page = new_context(browser, SESSION, "admin")
    open_cal(page, shot="admin-maintenance-month")
    titles = [t.strip() for t in page.locator(".fc-event-title").all_inner_texts()]
    check(
        "maintenance: windows shown in month",
        lambda: (all(n in titles for n in ("Cal core upgrade", "Cal fibre cut", "Cal closed window")), titles),
    )
    up = ev(page, "Cal core upgrade")
    check(
        "maintenance: read-only, kind attribute",
        lambda: (
            up.get_attribute("data-kind") == "maintenance"
            and up.get_attribute("data-editable") == "false"
            and ev_data(page, f"maintenance-{IDS['mw_upgrade']}")["editable"] is False,
            up.get_attribute("data-kind"),
        ),
    )
    counts = page.locator("#nbp-calendar-counts").inner_text()
    shown = page.evaluate(
        "(() => { const ev = window.nbpCalendar.getEvents().filter(e => e.extendedProps.kind === 'maintenance');"
        " return [ev.length, ev.reduce((n, e) => n + (e.extendedProps.warnings || []).length, 0)]; })()"
    )
    check(
        "maintenance: counts line matches events",
        lambda: (
            f"Maintenance: {shown[0]}" in counts and f"Warnings: {shown[1]}" in counts and shown[0] >= 5,
            (counts, shown),
        ),
    )
    box = page.locator("#nbp-calendar-warnings")
    codes = page.locator("[data-testid=calendar-warnings] li").evaluate_all("els => els.map(e => e.dataset.code)")
    check(
        "warnings: panel lists server warnings",
        lambda: (box.is_visible() and codes == ["outage_overlap", "outage_overlap"], codes),
    )
    text = box.inner_text()
    check(
        "warnings: localized message names the other window",
        lambda: ("Outage overlap with “Cal fibre cut” on E2E Site." in text and "“Cal core upgrade”" in text, text),
    )
    tip = up.get_attribute("title")
    check(
        "maintenance: tooltip kind/status/freeze/warning",
        lambda: (
            tip.startswith("Maintenance · Confirmed") and "Change freeze" in tip and "⚠ Outage overlap" in tip,
            tip,
        ),
    )
    check(
        "maintenance: icons (wrench, freeze, warning)",
        lambda: (
            up.locator(".mdi-wrench").count() == 1
            and up.locator(".mdi-snowflake").count() == 1
            and up.locator(".mdi-alert").count() == 1,
            up.inner_html()[:200],
        ),
    )
    cut = ev(page, "Cal fibre cut")
    check(
        "outage: flash icon and outage class",
        lambda: (
            cut.locator(".mdi-flash").count() == 1 and "nbp-outage" in cut.get_attribute("class"),
            cut.get_attribute("class"),
        ),
    )
    check(
        "closed window: struck through, no warning",
        lambda: (
            "nbp-closed" in ev(page, "Cal closed window").get_attribute("class")
            and ev(page, "Cal closed window").get_attribute("data-warnings") == "0",
            "",
        ),
    )
    before = ev_data(page, f"maintenance-{IDS['mw_upgrade']}")
    drag_to_day(page, up, "2026-12-22")
    check(
        "maintenance: drag does nothing (no dialog, unchanged)",
        lambda: (not dialog_open(page) and ev_data(page, f"maintenance-{IDS['mw_upgrade']}") == before, before),
    )
    feed = api(page, "calendar/?start=2026-12-01&end=2027-01-01")
    check(
        "maintenance: feed matches page (server warnings)",
        lambda: (
            sum(len(m["warnings"]) for m in feed["maintenance"]) == 2
            and feed["unavailable_kinds"] == []  # M6: planned changes are available
            and feed["unavailable_checks"] == [],
            feed["unavailable_kinds"],
        ),
    )

    # Week and day views start at 07:00; all 24 hours stay reachable.
    def scroll_state():
        return page.evaluate("""() => {
          const sc = [...document.querySelectorAll('.fc-timegrid-body')].map(b => b.closest('.fc-scroller'))
                      .find(Boolean);
          const slot = document.querySelector('.fc-timegrid-slot-lane[data-time="07:00:00"]');
          return {top: sc.scrollTop, max: sc.scrollHeight - sc.clientHeight,
                  offset: slot.getBoundingClientRect().top - sc.getBoundingClientRect().top,
                  first: !!document.querySelector('.fc-timegrid-slot-lane[data-time="00:00:00"]'),
                  last: !!document.querySelector('.fc-timegrid-slot-lane[data-time="23:30:00"]')};
        }""")

    def visible(title):
        return page.evaluate(
            """t => {
          const el = [...document.querySelectorAll('.fc-timegrid-event')].find(e => e.textContent.includes(t));
          if (!el) return null;
          const sc = el.closest('.fc-scroller').getBoundingClientRect(), r = el.getBoundingClientRect();
          return r.bottom > sc.top && r.top < sc.bottom;
        }""",
            title,
        )

    for view in ("timeGridWeek", "timeGridDay"):
        open_cal(page, f"date=2026-12-10&view={view}", shot=f"admin-maintenance-{view}")
        wait_js(
            page,
            "() => { const b = document.querySelector('.fc-timegrid-body');"
            " return b && b.closest('.fc-scroller').scrollTop > 0; }",
        )
        st = scroll_state()
        check(f"{view}: initial scroll at 07:00", lambda: (st["top"] > 0 and abs(st["offset"]) <= 2, st))
        check(f"{view}: 00:00-23:30 slots rendered", lambda: (st["first"] and st["last"], st))
        check(
            f"{view}: early event (04:00) exists, off-screen",
            lambda: (visible("Cal early") is False, visible("Cal early")),
        )
        page.evaluate("document.querySelector('.fc-timegrid-body').closest('.fc-scroller').scrollTop = 0")
        next_frame(page)
        check(f"{view}: scroll up reaches 04:00 event", lambda: (visible("Cal early") is True, ""))
        page.evaluate(
            "const s = document.querySelector('.fc-timegrid-body').closest('.fc-scroller');s.scrollTop = s.scrollHeight"
        )
        next_frame(page)
        check(f"{view}: scroll down reaches 22:00 event", lambda: (visible("Cal late") is True, ""))
    late = ev_data(page, f"maintenance-{IDS['mw_late']}")
    check("time zone: 21:00 UTC shown 22:00 Copenhagen", lambda: (late["start"].startswith("2026-12-10T22:00"), late))
    open_cal(page, "date=2026-03-29&view=timeGridDay", shot="admin-maintenance-dst")
    dst = ev_data(page, f"maintenance-{IDS['mw_dst']}")
    check(
        "DST: 00:30-01:30 UTC -> 01:30-03:30 local",
        lambda: (dst["start"].startswith("2026-03-29T01:30") and dst["end"].startswith("2026-03-29T03:30"), dst),
    )
    open_cal(page, "date=2026-12-10&view=timeGridWeek")
    page.locator(".fc-dayGridMonth-button").click()
    page.wait_for_selector(".fc-dayGridMonth-view")
    check("URL state kept after view switch", lambda: ("view=dayGridMonth" in page.url, page.url))
    open_cal(page, "date=2026-12-01&kind=maintenance")
    kinds = page.evaluate("[...new Set(window.nbpCalendar.getEvents().map(e => e.extendedProps.kind))]")
    check("filter kind=maintenance only", lambda: (kinds == ["maintenance"], kinds))
    open_cal(page, f"date=2026-12-01&board_id={IDS['ops_board']}")
    kinds = page.evaluate("[...new Set(window.nbpCalendar.getEvents().map(e => e.extendedProps.kind))]")
    check("board filter hides maintenance", lambda: ("maintenance" not in kinds, kinds))
    open_cal(page)
    ev(page, "Cal core upgrade").click()
    page.wait_for_load_state("networkidle")
    check(
        "click window opens window detail",
        lambda: (page.url.endswith(f"/plugins/planning/maintenance-windows/{IDS['mw_upgrade']}/"), page.url),
    )
    check(
        "window detail: schedule warnings panel",
        lambda: (page.locator("[data-testid=schedule-warnings] li[data-code=outage_overlap]").count() == 1, ""),
    )
    page.screenshot(path=str(OUT / "admin-window-detail.png"), full_page=True)
    ctx.close()

    ctx, page = new_context(browser, SESSION, "limited")
    open_cal(page)
    counts = page.locator("#nbp-calendar-counts").inner_text()
    check(
        "limited: no maintenance view permission -> none shown",
        lambda: ("Maintenance: 0" in counts and page.locator("#nbp-calendar-warnings").is_hidden(), counts),
    )
    r = page.request.get(f"{BASE}/api/plugins/planning/maintenance-windows/{IDS['mw_upgrade']}/")
    check("limited: window API hidden", lambda: (r.status in (403, 404), r.status))
    ctx.close()

    # ---------------------------------------------------------------- languages x themes
    expect_text = {
        "en": {
            "title": "Calendar",
            "month": "December 2026",
            "today": "today",
            "agenda": "Agenda",
            "confirm": "Reschedule?",
            "warnings": "Schedule warnings",
            "warning": "Outage overlap with",
            "kind": "Maintenance and outages",
            "tip": "Maintenance · Confirmed",
        },
        "tr": {
            "title": "Takvim",
            "month": "Aralık 2026",
            "today": "bugün",
            "agenda": "Ajanda",
            "confirm": "Yeniden planlansın mı?",
            "warnings": "Zamanlama uyarıları",
            "warning": "ile kesinti çakışması",
            "kind": "Bakım ve kesintiler",
            "tip": "Bakım · Onaylandı",
        },
    }
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            tag = f"{language}-{theme}"
            ctx, page = new_context(browser, SESSION, "admin", language, theme)
            open_cal(page, shot=f"admin-{tag}-month")
            x = expect_text[language]
            check(
                f"{tag}: theme applied",
                lambda: (page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme, ""),
            )
            check(
                f"{tag}: page title",
                lambda: (
                    page.locator("h1.page-title").inner_text().strip() == x["title"],
                    page.locator("h1.page-title").inner_text(),
                ),
            )
            check(
                f"{tag}: calendar month title",
                lambda: (
                    x["month"] in page.locator(".fc-toolbar-title").inner_text(),
                    page.locator(".fc-toolbar-title").inner_text(),
                ),
            )
            check(
                f"{tag}: toolbar labels",
                lambda: (
                    page.locator(".fc-today-button").inner_text() == x["today"]
                    and page.locator(".fc-listWeek-button").inner_text() == x["agenda"],
                    (page.locator(".fc-today-button").inner_text(), page.locator(".fc-listWeek-button").inner_text()),
                ),
            )
            check(
                f"{tag}: menu entry",
                lambda: (
                    page.locator(f'a[href="{CAL}"]').first.inner_text().strip() == x["title"],
                    page.locator(f'a[href="{CAL}"]').first.inner_text(),
                ),
            )
            wbox = page.locator("#nbp-calendar-warnings")
            check(
                f"{tag}: localized warnings",
                lambda: (
                    wbox.locator(".card-header").inner_text().strip() == x["warnings"]
                    and x["warning"] in wbox.inner_text(),
                    wbox.inner_text()[:150],
                ),
            )
            check(
                f"{tag}: localized maintenance kind and tooltip",
                lambda: (
                    page.locator("label.form-check-label", has_text=x["kind"]).count() == 1
                    and ev(page, "Cal core upgrade").get_attribute("title").startswith(x["tip"]),
                    ev(page, "Cal core upgrade").get_attribute("title"),
                ),
            )
            bg = page.evaluate("getComputedStyle(document.querySelector('.fc-scrollgrid')).borderColor")
            cell = page.evaluate("getComputedStyle(document.querySelector('.fc-col-header-cell-cushion')).color")
            body_color = page.evaluate("getComputedStyle(document.body).color")
            check(f"{tag}: calendar uses NetBox theme colours", lambda: (cell == body_color, (bg, cell, body_color)))
            page.locator(".fc-timeGridWeek-button").click()
            page.wait_for_selector(".fc-timeGridWeek-view")
            page.screenshot(path=str(OUT / f"admin-{tag}-week.png"), full_page=True)
            page.locator(".fc-listWeek-button").click()
            page.wait_for_selector(".fc-listWeek-view")
            page.screenshot(path=str(OUT / f"admin-{tag}-agenda.png"), full_page=True)
            page.locator(".fc-dayGridMonth-button").click()
            page.wait_for_selector(".fc-dayGridMonth-view")
            ev(page, "Cal due-only").wait_for()
            next_frame(page)
            drag_to_day(page, ev(page, "Cal due-only"), "2026-12-24")
            body = page.locator("#nbp-calendar-confirm-body").inner_text()
            check(
                f"{tag}: localized confirmation",
                lambda: (
                    dialog_open(page) and page.locator("#nbp-calendar-confirm-title").inner_text() == x["confirm"],
                    body,
                ),
            )
            page.screenshot(path=str(OUT / f"admin-{tag}-confirm.png"))
            page.locator("#nbp-calendar-confirm-cancel").click()
            lvl, msg = last_toast(page)
            check(
                f"{tag}: localized cancel message",
                lambda: (
                    msg
                    == (
                        "Rescheduling cancelled; nothing was changed."
                        if language == "en"
                        else "Yeniden planlama iptal edildi; hiçbir şey değiştirilmedi."
                    ),
                    msg,
                ),
            )
            ctx.close()
    browser.close()

# The conflict, validation and permission-loss checks provoke these responses on purpose.
finish("calendar", expected_console=("status of 412", "status of 400", "status of 403"))
