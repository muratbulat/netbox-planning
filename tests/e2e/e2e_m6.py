"""
M6 planned changes in a real browser against the isolated server (tests/e2e/README.md).

Checked: planning a change from a device page (button, form, field picker, task, submit) and the diff on the
detail page while the device stays untouched; the tab badge, alert and tab list on the object page; four-eyes (the
planner has no Approve button, the approver approves, the timeline shows it); applying through the confirmation
page with the keyboard only, the device and its change log; a stale target (overwrite checkbox, HTTP 409 page,
apply with overwrite); cancel with a reason and delete (only for who may); a user who may not change the target
gets no Apply button; a viewer who may not see the target sees the change nowhere (list, tab, calendar, feed, detail
404, task page); the calendar event on its effective date (not draggable); English and Turkish, light and dark,
a 390 px viewport without horizontal scroll; no console errors. Screenshots mask the account names. Synthetic data
only (tests/e2e/seed_m6.py).
"""

import json
import re

from e2e_common import (
    BASE,
    check,
    finish,
    guard,
    launch,
    new_context,
    output_dir,
    pick,
    record,
    seed,
    sessions,
    shell,
    wait_js,
)
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("m6")
DEV = {n: IDS[f"m6_dev{n}"] for n in (1, 2, 3)}
TASK_TITLE = "M6 Rack move"
LIST = "/plugins/planning/planned-changes/"
CAL = "/plugins/planning/calendar/"
EFFECTIVE = "2026-12-16"  # the task's due date: the date of a change planned without one
ORIGINAL = "pc original"

TEXT = {
    "en": {
        "tab": "Planned changes",
        "plan": "Plan change",
        "from": "Planned from",
        "live": "Live now",
        "to": "Planned to",
        "fields": "Fields to change",
        "approved": "Approved",
        "waiting": "Waiting for approval",
    },
    "tr": {
        "tab": "Planlı değişiklikler",
        "plan": "Değişiklik planla",
        "from": "Planlanan eski değer",
        "live": "Şu anki değer",
        "to": "Planlanan yeni değer",
        "fields": "Değişecek alanlar",
        "approved": "Onaylandı",
        "waiting": "Onay bekleniyor",
    },
}


# ------------------------------------------------------------------ helpers
def go(page, path):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


def device_url(n):
    return f"/dcim/devices/{DEV[n]}/"


def change_id(page):
    match = re.search(r"/planned-changes/(\d+)/", page.url)
    return int(match.group(1)) if match else None


def masks(page):
    found = [page.locator("div.d-xl-block.ps-2"), page.locator("[data-testid=pc-timeline]")]
    found.append(page.locator("table.object-list td a[href*='/users/']"))
    return [m for m in found if m.count()]


def shot(page, name):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True, mask=masks(page), mask_color="#808080")


def diff_rows(page):
    """The detail page's diff as {field: (planned from, live now, planned to)}."""
    return page.eval_on_selector_all(
        "[data-testid=pc-diff] tbody tr",
        "rows => Object.fromEntries(rows.map(r => [r.dataset.field,"
        " [...r.querySelectorAll('td')].map(td => td.textContent.replace(/changed since planning/, '').trim())]))",
    )


def timeline(page):
    return page.locator("[data-testid=pc-timeline]").inner_text()


def state_badge(page):
    return (
        page.locator("table.attr-table tr", has_text=re.compile("^(State|Durum|Eyalet)"))
        .first.locator("td")
        .inner_text()
        .strip()
    )


def plan(page, n, description, language="en"):
    """Plan a description change on device n from its page; returns the new change id."""
    go(page, device_url(n))
    page.locator("[data-testid=planning-plan-change-button]").first.click()
    page.wait_for_selector("[data-testid=pc-plan-form]")
    pick(page, "task", TASK_TITLE)
    page.locator("#pc-pick-description").check()
    page.locator("#id_target-description").fill(description)
    page.locator("[data-testid=pc-plan-submit]").click()
    page.wait_for_load_state("networkidle")
    return change_id(page)


def id_link(page, pk):
    """The ID cell link of change ``pk`` in a planned-change table."""
    return page.locator("table tbody a", has_text=re.compile(rf"^{pk}$"))


def device_state(n):
    out = shell(
        "import json\nfrom dcim.models import Device\nfrom core.models import ObjectChange\n"
        "from django.contrib.contenttypes.models import ContentType\n"
        f"d = Device.objects.get(pk={DEV[n]})\n"
        "ct = ContentType.objects.get_for_model(Device)\n"
        "log = list(ObjectChange.objects.filter(changed_object_type=ct, changed_object_id=d.pk, action='update')"
        ".values_list('user_name', flat=True))\n"
        "print('STATE ' + json.dumps({'description': d.description, 'log': log}))\n"
    )
    return json.loads(re.search(r"^STATE (.*)$", out, re.M).group(1))


def change_state(pk):
    out = shell(
        "from netbox_planning.models import PlannedChange\n"
        f"c = PlannedChange.objects.filter(pk={pk}).first()\n"
        "print('CSTATE ' + (c.state if c else 'gone'))\n"
    )
    return re.search(r"^CSTATE (.*)$", out, re.M).group(1)


def api(page, path):
    return page.request.get(f"{BASE}/api/{path}")


with sync_playwright() as pw:
    browser = launch(pw)
    ids = {}

    # ================================================================ 1. plan from an object page (planner)
    ctx, page = new_context(browser, SESSION, "m6_planner")
    go(page, device_url(1))
    button = page.locator("[data-testid=planning-plan-change-button]")
    check("planner: Plan change button on the device page", lambda: (button.count() == 1, button.count()))
    check(
        "planner: no alert before any change",
        lambda: (page.locator("[data-testid=planned-changes-alert]").count() == 0, ""),
    )
    button.first.click()
    page.wait_for_selector("[data-testid=pc-plan-form]")
    rows = page.locator("[data-testid=pc-plan-row]")
    fields = rows.evaluate_all("els => els.map(e => e.dataset.field)")
    check(
        "plan form: one row per editable field, description among them", lambda: ("description" in fields, fields[:12])
    )
    check(
        "plan form: nothing ticked and no password-like field",
        lambda: (
            page.locator("input[name=plan_fields]:checked").count() == 0
            and not any("password" in f or "secret" in f for f in fields),
            "",
        ),
    )
    shot(page, "planner-plan-form-en-light")
    page.locator("[data-testid=pc-plan-submit]").click()
    check(
        "plan form: submit without a task or a ticked field is blocked, nothing is sent",
        lambda: (
            "/planned-changes/plan/" in page.url
            and page.evaluate("!document.querySelector('[data-testid=pc-plan-form]').checkValidity()"),
            page.url,
        ),
    )
    pick(page, "task", TASK_TITLE)
    page.locator("#pc-pick-description").check()
    page.locator("#id_target-description").fill("planned by e2e")
    page.locator("[data-testid=pc-plan-submit]").click()
    page.wait_for_load_state("networkidle")
    ids[1] = change_id(page)
    check(
        "plan: redirected to the detail page",
        lambda: (ids[1] is not None and page.url.endswith(f"/{ids[1]}/"), page.url),
    )
    rows_ = diff_rows(page)
    check(
        "detail: diff row from / live / to",
        lambda: (rows_ == {"description": [ORIGINAL, ORIGINAL, "planned by e2e"]}, rows_),
    )
    check(
        "detail: target, state and timeline",
        lambda: (
            "e2e-pc-sw1" in page.locator("[data-testid=pc-target]").inner_text()
            and state_badge(page) == "Planned"
            and TEXT["en"]["waiting"] in timeline(page),
            state_badge(page),
        ),
    )
    check("device itself is unchanged", lambda: (device_state(1)["description"] == ORIGINAL, device_state(1)))
    check(
        "planner: no Approve button on the own change (four-eyes)",
        lambda: (page.locator("[data-testid=pc-approve]").count() == 0, ""),
    )
    check(
        "planner: Cancel and Edit offered, Apply and Delete not (needs approval, no delete permission)",
        lambda: (
            page.locator("[data-testid=pc-cancel]").count() == 1
            and page.locator("[data-testid=pc-edit]").count() == 1
            and page.locator("[data-testid=pc-apply]").count() == 0
            and page.locator("[data-testid=pc-delete]").count() == 0,
            "",
        ),
    )

    # ================================================================ 2. object page: alert, tab badge, tab list
    go(page, device_url(1))
    alert = page.locator("[data-testid=planned-changes-alert]")
    text = alert.inner_text() if alert.count() else ""
    check(
        "device page: alert 1 planned change, next date, task",
        lambda: ("1 planned change" in text and EFFECTIVE in text and TASK_TITLE in text, text),
    )
    tab = page.locator("ul.nav-tabs a.nav-link", has_text=TEXT["en"]["tab"]).first
    check(
        "device page: tab badge counts 1", lambda: (tab.locator(".badge").inner_text().strip() == "1", tab.inner_text())
    )
    tab.click()
    page.wait_for_load_state("networkidle")
    check(
        "tab: lists the change and offers Plan change",
        lambda: (
            id_link(page, ids[1]).count() == 1 and page.locator("[data-testid=pc-tab-plan]").count() == 1,
            page.url,
        ),
    )
    ctx.close()

    # ================================================================ 3. four-eyes: the approver approves
    ctx, page = new_context(browser, SESSION, "m6_approver")
    go(page, f"{LIST}{ids[1]}/")
    approve = page.locator("[data-testid=pc-approve]")
    check(
        "approver: Approve offered, Apply / Edit / Cancel not",
        lambda: (
            approve.count() == 1
            and page.locator("[data-testid=pc-apply], [data-testid=pc-edit], [data-testid=pc-cancel]").count() == 0,
            "",
        ),
    )
    approve.click()
    page.wait_for_load_state("networkidle")
    check(
        "approver: approved, timeline shows Approved, Revoke offered",
        lambda: (
            state_badge(page) == "Approved"
            and TEXT["en"]["approved"] in timeline(page)
            and page.locator("[data-testid=pc-revoke]").count() == 1
            and page.locator("[data-testid=pc-approve]").count() == 0,
            state_badge(page),
        ),
    )
    ctx.close()

    # ================================================================ 4. apply through the confirmation page
    ctx, page = new_context(browser, SESSION, "m6_planner")
    go(page, f"{LIST}{ids[1]}/")
    check("planner: Apply offered once approved", lambda: (page.locator("[data-testid=pc-apply]").count() == 1, ""))
    page.locator("[data-testid=pc-apply]").click()
    page.wait_for_selector("[data-testid=pc-confirm-apply]")
    check(
        "apply page: live and planned values, no overwrite checkbox, checkbox required",
        lambda: (
            page.locator("#pc-overwrite").count() == 0
            and page.locator("#pc-confirm").get_attribute("required") is not None
            and "planned by e2e" in page.locator("[data-testid=pc-confirm-apply]").inner_text(),
            "",
        ),
    )
    # keyboard only: Tab to the checkbox, Space ticks it, Enter submits
    for _ in range(60):
        if page.evaluate("document.activeElement && document.activeElement.id") == "pc-confirm":
            break
        page.keyboard.press("Tab")
    wait_js(page, "document.activeElement && document.activeElement.id === 'pc-confirm'")
    page.keyboard.press("Space")
    check("apply page: Space ticks the confirmation", lambda: (page.locator("#pc-confirm").is_checked(), ""))
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(rf"/planned-changes/{ids[1]}/$"))
    page.wait_for_load_state("networkidle")
    state = device_state(1)
    check(
        "applied: state Applied, timeline, success message",
        lambda: (
            state_badge(page) == "Applied"
            and "Applied" in timeline(page)
            and page.locator(".toast, .alert-success").count() >= 1,
            state_badge(page),
        ),
    )
    check(
        "applied: device description changed, change log entry by the applier",
        lambda: (state["description"] == "planned by e2e" and "e2e-m6-planner" in state["log"], state),
    )
    check(
        "applied: no actions left",
        lambda: (
            page.locator("[data-testid=pc-apply], [data-testid=pc-approve], [data-testid=pc-cancel]").count() == 0,
            "",
        ),
    )
    ctx.close()

    # ================================================================ 5. stale target
    ctx, page = new_context(browser, SESSION, "m6_planner")
    ids[2] = plan(page, 2, "stale planned")
    ctx2, page2 = new_context(browser, SESSION, "m6_approver")
    go(page2, f"{LIST}{ids[2]}/")
    page2.locator("[data-testid=pc-approve]").click()
    page2.wait_for_load_state("networkidle")
    ctx2.close()
    shell(
        "from dcim.models import Device\n"
        f"Device.objects.filter(pk={DEV[2]}).update(description='changed behind the plan')\n"
    )
    go(page, f"{LIST}{ids[2]}/")
    rows_ = diff_rows(page)
    check(
        "stale: detail shows the live value and the warning badge",
        lambda: (
            rows_.get("description", [None] * 3)[1] == "changed behind the plan"
            and page.locator("[data-testid=pc-diff] tr.table-warning").count() == 1
            and page.locator("[data-testid=pc-diff] .badge.text-bg-warning").count() == 1,
            rows_,
        ),
    )
    page.locator("[data-testid=pc-apply]").click()
    page.wait_for_selector("[data-testid=pc-confirm-apply]")
    check(
        "stale: the apply page offers the overwrite checkbox and marks the row",
        lambda: (
            page.locator("#pc-overwrite").count() == 1
            and not page.locator("#pc-overwrite").is_checked()
            and page.locator("[data-testid=pc-confirm-apply] tr.table-warning").count() == 1,
            "",
        ),
    )
    page.locator("#pc-confirm").check()
    with page.expect_response(re.compile(rf"/planned-changes/{ids[2]}/apply/$")) as info:
        page.locator("[data-testid=pc-confirm-submit]").click()
    page.wait_for_load_state("networkidle")
    check(
        "stale: without overwrite HTTP 409 with the stale warning, nothing written",
        lambda: (
            info.value.status == 409
            and page.locator("[data-testid=pc-stale-refused]").count() == 1
            and device_state(2)["description"] == "changed behind the plan"
            and change_state(ids[2]) == "approved",
            info.value.status,
        ),
    )
    shot(page, "planner-stale-en-light")
    page.locator("#pc-confirm").check()
    page.locator("#pc-overwrite").check()
    page.locator("[data-testid=pc-confirm-submit]").click()
    page.wait_for_url(re.compile(rf"/planned-changes/{ids[2]}/$"))
    page.wait_for_load_state("networkidle")
    check(
        "stale: with overwrite the change is applied",
        lambda: (
            state_badge(page) == "Applied" and device_state(2)["description"] == "stale planned",
            state_badge(page),
        ),
    )

    # ================================================================ 6. cancel with a reason, delete
    ids[3] = plan(page, 2, "to be cancelled")
    page.locator("#pc-cancel-reason").fill("no longer needed")
    page.locator("[data-testid=pc-cancel]").click()
    page.wait_for_load_state("networkidle")
    check(
        "cancel: state Cancelled, timeline, device untouched",
        lambda: (
            state_badge(page) == "Cancelled"
            and "Cancelled" in timeline(page)
            and page.locator("[data-testid=pc-cancel]").count() == 0
            and device_state(2)["description"] == "stale planned",
            state_badge(page),
        ),
    )
    journal = shell(
        "from extras.models import JournalEntry\n"
        f"print('J ' + ' | '.join(JournalEntry.objects.filter(comments__contains='#{ids[3]} cancelled')"
        ".values_list('comments', flat=True)))\n"
    )
    check("cancel: the reason is journaled on the task", lambda: ("no longer needed" in journal, journal))
    ids[4] = plan(page, 2, "to be deleted")
    check(
        "planner: no Delete button without the delete permission",
        lambda: (page.locator("[data-testid=pc-delete]").count() == 0, ""),
    )
    ctx.close()
    ctx, page = new_context(browser, SESSION, "admin")
    go(page, f"{LIST}{ids[4]}/")
    page.locator("[data-testid=pc-delete]").click()
    page.wait_for_selector("[data-testid=pc-confirm-delete]")
    page.locator("[data-testid=pc-confirm-submit]").click()
    page.wait_for_load_state("networkidle")
    status = go(page, f"{LIST}{ids[4]}/")
    check(
        "delete: confirmed, the change is gone (404)",
        lambda: (status == 404 and change_state(ids[4]) == "gone", status),
    )
    status = go(page, f"{LIST}{ids[1]}/")
    check(
        "admin: no Delete on an applied change (history)",
        lambda: (status == 200 and page.locator("[data-testid=pc-delete]").count() == 0, status),
    )
    ctx.close()

    # ================================================================ one open, approved change for the rest
    ctx, page = new_context(browser, SESSION, "m6_planner")
    ids[5] = plan(page, 3, "open approved change")
    ctx2, page2 = new_context(browser, SESSION, "m6_approver")
    go(page2, f"{LIST}{ids[5]}/")
    page2.locator("[data-testid=pc-approve]").click()
    page2.wait_for_load_state("networkidle")
    ctx2.close()
    ctx.close()
    ctx, page = new_context(browser, SESSION, "m6_nochange")
    go(page, f"{LIST}{ids[5]}/")
    check(
        "nochange: may cancel but gets no Apply button (no change permission on the device)",
        lambda: (
            state_badge(page) == "Approved"
            and page.locator("[data-testid=pc-apply]").count() == 0
            and page.locator("[data-testid=pc-cancel]").count() == 1,
            state_badge(page),
        ),
    )
    status = go(page, f"{LIST}{ids[5]}/apply/")
    check(
        "nochange: the apply URL does not show the confirmation page",
        lambda: (page.locator("[data-testid=pc-confirm-apply]").count() == 0, f"{status} {page.url}"),
    )
    ctx.close()

    # ================================================================ 7. restricted viewer
    ctx, page = new_context(browser, SESSION, "m6_viewer")
    status = go(page, LIST)
    html = page.content()
    check(
        "viewer: list shows no planned change and no target name",
        lambda: (
            status == 200
            and page.locator("table tbody a[href*='/planned-changes/']").count() == 0
            and "e2e-pc-sw" not in html,
            status,
        ),
    )
    statuses = [go(page, f"{LIST}{ids[n]}/") for n in (1, 2, 5)]
    check("viewer: detail URLs are 404", lambda: (statuses == [404, 404, 404], statuses))
    status = go(page, device_url(3))
    check("viewer: the target device itself is 404", lambda: (status == 404, status))
    status = go(page, device_url(3) + "planned-changes/")
    check("viewer: the tab URL is 404", lambda: (status == 404, status))
    status = go(page, "/dcim/devices/?q=e2e-pc")
    check("viewer: device list does not leak the targets", lambda: ("e2e-pc-sw" not in page.content(), status))
    status = go(page, f"/plugins/planning/tasks/{IDS['m6_task']}/")
    check(
        "viewer: task page shows the task but no target name or change",
        lambda: (status == 200 and TASK_TITLE in page.content() and "e2e-pc-sw" not in page.content(), status),
    )
    response = api(page, f"plugins/planning/planned-changes/{ids[5]}/")
    check("viewer: REST detail is 404", lambda: (response.status == 404, response.status))
    listing = api(page, "plugins/planning/planned-changes/").json()
    check("viewer: REST list is empty", lambda: (listing.get("count") == 0, listing.get("count")))
    feed = api(page, "plugins/planning/calendar/?start=2026-12-01&end=2027-01-01").json()
    check("viewer: calendar JSON has no changes", lambda: (feed["changes"] == [], feed["changes"]))
    go(page, f"{CAL}?date=2026-12-01")
    page.wait_for_selector(".fc-view-harness")
    wait_js(page, "document.querySelector('#nbp-calendar-counts').textContent.length > 0")
    counts = page.locator("#nbp-calendar-counts").inner_text()
    check(
        "viewer: calendar shows no change event, counts say 0",
        lambda: ("Planned changes: 0" in counts and page.locator(".fc-event.nbp-change").count() == 0, counts),
    )
    ctx.close()

    # ================================================================ 9. calendar shows the change on its date
    ctx, page = new_context(browser, SESSION, "m6_planner")
    go(page, f"{CAL}?date=2026-12-01")
    page.wait_for_selector(".fc-view-harness")
    wait_js(page, "document.querySelector('#nbp-calendar-counts').textContent.length > 0")
    wait_js(page, "id => window.nbpCalendar && window.nbpCalendar.getEventById(id)", f"change-{ids[5]}")
    event = page.evaluate(
        "id => { const e = window.nbpCalendar.getEventById(id);"
        " return {start: e.startStr, allDay: e.allDay, editable: e.startEditable, kind: e.extendedProps.kind,"
        " classes: e.classNames, url: e.url}; }",
        f"change-{ids[5]}",
    )
    check(
        "calendar: the change is an all-day event on its effective date, not editable",
        lambda: (
            event["start"] == EFFECTIVE
            and event["allDay"]
            and not event["editable"]
            and event["kind"] == "change"
            and "nbp-change" in event["classes"]
            and event["url"] == f"{LIST}{ids[5]}/",
            event,
        ),
    )
    el = page.locator(f".fc-event.nbp-change[href$='/planned-changes/{ids[5]}/']")
    check(
        "calendar: rendered with the clock icon and a link to the detail",
        lambda: (
            el.count() == 1
            and el.locator(".mdi-clock-outline, .mdi-calendar-clock, [class*=mdi-clock]").count() >= 1
            and f"/planned-changes/{ids[5]}/" in (el.get_attribute("href") or ""),
            el.inner_html()[:200],
        ),
    )
    counts = page.locator("#nbp-calendar-counts").inner_text()
    check(
        "calendar: counts line includes Planned changes, no 'available' notice",
        lambda: (
            re.search(
                r"Tasks: \d+ · Milestones: \d+ · Planned changes: [1-9]\d* · Maintenance: \d+ · Warnings: \d+", counts
            )
            is not None
            and "once that feature is available" not in page.content(),
            counts,
        ),
    )
    page.screenshot(path=str(OUT / "planner-calendar-en-light.png"), full_page=True, mask=masks(page))
    mouse_before = page.evaluate("id => window.nbpCalendar.getEventById(id).startStr", f"change-{ids[5]}")
    box = el.bounding_box()
    target = page.locator(".fc-daygrid-day[data-date='2026-12-22']").first.bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + box["height"] / 2)
    page.mouse.down()
    for step in range(1, 11):
        page.mouse.move(
            box["x"] + 20 + (target["x"] - box["x"]) * step / 10, box["y"] + (target["y"] - box["y"]) * step / 10
        )
    page.mouse.up()
    page.wait_for_load_state("networkidle")
    check(
        "calendar: dragging the change does nothing",
        lambda: (
            page.locator("dialog[open], .modal.show").count() == 0
            and page.evaluate("id => window.nbpCalendar.getEventById(id).startStr", f"change-{ids[5]}") == mouse_before,
            mouse_before,
        ),
    )
    go(page, f"{LIST}?q=")
    check(
        "planner: list shows the changes with their state",
        lambda: (id_link(page, ids[5]).count() == 1, page.url),
    )
    ctx.close()

    # ================================================================ 8. localisation, themes, mobile
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx, page = new_context(browser, SESSION, "m6_planner", language, theme)
            t = TEXT[language]
            go(page, f"{LIST}{ids[5]}/")
            heads = page.locator("[data-testid=pc-diff] thead th").evaluate_all("els => els.map(e => e.textContent)")
            check(
                f"detail {language}/{theme}: diff headings translated",
                lambda: ([h.strip() for h in heads][1:] == [t["from"], t["live"], t["to"]], heads),
            )
            check(
                f"detail {language}/{theme}: theme applied",
                lambda: (page.evaluate("document.documentElement.dataset.bsTheme") == theme, ""),
            )
            if language == "tr":
                check(
                    f"detail tr/{theme}: state and timeline in Turkish",
                    lambda: (state_badge(page) == "Onaylandı" and t["approved"] in timeline(page), state_badge(page)),
                )
            shot(page, f"detail-{language}-{theme}")
            go(page, device_url(3))
            tab = page.locator("ul.nav-tabs a.nav-link", has_text=t["tab"])
            btn = page.locator("[data-testid=planning-plan-change-button]")
            check(
                f"device {language}/{theme}: tab and Plan change button translated",
                lambda: (tab.count() == 1 and t["plan"] in btn.first.inner_text(), tab.all_inner_texts()),
            )
            go(page, f"/plugins/planning/planned-changes/plan/?object_type=dcim.device&object_id={DEV[3]}")
            body = page.locator("[data-testid=pc-plan-form]").inner_text()
            check(f"plan form {language}/{theme}: headings translated", lambda: (t["fields"] in body, ""))
            shot(page, f"plan-form-{language}-{theme}")
            if language == "tr" and theme == "light":
                go(page, "/")
                menu = page.locator("button.nav-link.dropdown-toggle", has_text="Planlama").first
                menu.click()
                names = [x.strip() for x in menu.locator("xpath=..").locator("a.flex-fill").all_inner_texts()]
                check(
                    "menu tr: Planlı değişiklikler after Kilometre Taşları",
                    lambda: (names.index("Planlı değişiklikler") == names.index("Kilometre Taşları") + 1, names),
                )
            ctx.close()

    ctx, page = new_context(browser, SESSION, "m6_planner", viewport=(390, 844))
    for name, path in (
        ("detail", f"{LIST}{ids[5]}/"),
        ("plan-form", f"/plugins/planning/planned-changes/plan/?object_type=dcim.device&object_id={DEV[3]}"),
        ("tab", device_url(3) + "planned-changes/"),
    ):
        go(page, path)
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check(f"mobile 390: {name} without horizontal scroll", lambda: (overflow <= 1, overflow))
        shot(page, f"mobile-{name}")
    ctx.close()

    # ================================================================ menu (admin)
    ctx, page = new_context(browser, SESSION, "admin")
    go(page, "/")
    menu = page.locator("button.nav-link.dropdown-toggle", has_text="Planning").first
    menu.click()
    names = [x.strip() for x in menu.locator("xpath=..").locator("a.flex-fill").all_inner_texts()]
    check(
        "menu en: Planned changes after Milestones, Kanban after Calendar",
        lambda: (
            names.index("Planned changes") == names.index("Milestones") + 1
            and names.index("Kanban") == names.index("Calendar") + 1,
            names,
        ),
    )
    ctx.close()
    browser.close()

record("suite ran to the end", True)
# The refused requests are the point of the viewer, delete and stale checks: the browser logs each 404 / 409.
finish("m6", expected_console=("(Not Found)", "(Conflict)"))
