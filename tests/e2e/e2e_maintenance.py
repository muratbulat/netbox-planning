"""
M4 maintenance in a real browser against the isolated server (tests/e2e/README.md).

Affected objects chosen while creating a window (HTMX type switch, objects selector, impacts saved with the
window), the Upcoming maintenance panel on a device page (English and Turkish, light and dark; hidden from a user
without maintenance permissions), and provider notice ingestion through the REST API with a browser session
(create, update by reference, refusal for a user who may not change windows). Synthetic data only.
"""

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from e2e_common import (
    BASE,
    check,
    csrf_headers,
    finish,
    guard,
    htmx_idle,
    launch,
    new_context,
    output_dir,
    pick,
    seed,
    sessions,
)
from e2e_common import submit as submit
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("maintenance")
WINDOWS = "/plugins/planning/maintenance-windows/"
INGEST = f"{BASE}/api/plugins/planning/maintenance-windows/ingest/"
DEVICE = f"/dcim/devices/{IDS['device']}/"
START = (datetime.now(UTC) + timedelta(days=5)).replace(minute=0, second=0, microsecond=0)

PANEL = {
    "en": {"title": "Upcoming maintenance", "active": "Active now", "all": "All maintenance for this object"},
    "tr": {"title": "Yaklaşan bakım", "active": "Şu anda etkin", "all": "Bu nesnenin tüm bakımları"},
}


def shot(page, name):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)


def choose_object_type(page, label):
    """Pick the affected objects' type; the fieldset is then re-rendered over HTMX."""
    try:
        pick(page, "impact_object_type", label.split(" > ")[-1], label)
    except Exception:  # noqa: BLE001 - a plain select without TomSelect
        page.evaluate(
            """label => { const s = document.querySelector('#id_impact_object_type');
            s.value = [...s.options].find(o => o.text.trim() === label).value;
            s.dispatchEvent(new Event('change', {bubbles: true})); }""",
            label,
        )
    htmx_idle(page)


with sync_playwright() as pw:
    browser = launch(pw)

    # ---------------------------------------------------------------- affected objects on create (admin, en, light)
    ctx, page = new_context(browser, SESSION, "admin")
    initial = {"name": "E2E form window", "starts_at": START.strftime("%Y-%m-%d %H:%M:%S"), "status": "confirmed"}
    page.goto(f"{BASE}{WINDOWS}add/?{urlencode(initial)}", wait_until="networkidle")
    shot(page, "add-form-empty")
    check("form: Affected objects fieldset shown", lambda: (page.locator("#maintenance-affected").count() == 1, ""))
    check(
        "form: objects selector disabled until a type is chosen",
        lambda: (page.locator("#id_impact_objects").is_disabled(), ""),
    )
    choose_object_type(page, "DCIM > Device")
    check(
        "form: HTMX type switch enables the objects selector",
        lambda: (page.locator("#id_impact_objects").is_enabled(), page.locator("#maintenance-affected").inner_text()),
    )
    check(
        "form: other fields kept after the switch",
        lambda: (page.locator("#id_name").input_value() == "E2E form window", page.locator("#id_name").input_value()),
    )
    pick(page, "impact_objects", "e2e-sw2")
    page.select_option("#id_impact_level", "degraded")
    shot(page, "add-form-filled")
    submit(page)  # no end yet: the server refuses and re-renders the bound form
    check(
        "form: server validation (missing end) shown",
        lambda: (page.locator("text=Maintenance windows require an end time.").count() >= 1, page.url),
    )
    check(
        "form: affected objects kept after a validation error",
        lambda: (
            "e2e-sw2" in page.locator("#maintenance-affected").inner_text()
            and page.locator("#id_impact_level").input_value() == "degraded",
            "",
        ),
    )
    shot(page, "add-form-invalid")
    end = (START + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    page.evaluate(
        "v => { const e = document.querySelector('#id_ends_at');"
        " e._flatpickr ? e._flatpickr.setDate(v, true) : (e.value = v); }",
        end,
    )
    submit(page)
    created = re.search(r"/maintenance-windows/(\d+)/$", page.url)
    check("form: window created", lambda: (bool(created), page.url))
    shot(page, "window-detail")
    impacts = (
        page.request.get(
            f"{BASE}/api/plugins/planning/maintenance-impacts/?window_id={created.group(1) if created else 0}"
        )
        .json()
        .get("results", [])
    )
    check(
        "form: impact saved with the window",
        lambda: (
            [(i["object_id"], i["level"]["value"] if isinstance(i["level"], dict) else i["level"]) for i in impacts]
            == [(IDS["device2"], "degraded")],
            impacts,
        ),
    )

    # ---------------------------------------------------------------- provider notice ingestion (API, admin session)
    page.goto(BASE + WINDOWS, wait_until="networkidle")
    headers = csrf_headers(page)
    notice = {
        "provider": "e2e-fibre",
        "external_ref": "E2E-NOTICE-1",
        "name": "E2E Fibre splice",
        "status": "tentative",
        "starts_at": START.isoformat(),
        "ends_at": (START + timedelta(hours=4)).isoformat(),
        "raw_notification": "Synthetic provider notice",
        "impacts": [{"object_type": "dcim.device", "object_id": IDS["device2"], "level": "outage"}],
    }
    first = page.request.post(INGEST, data=notice, headers=headers)
    body = first.json()
    check("ingest: new notice creates a window (201)", lambda: (first.status == 201, (first.status, body)))
    check(
        "ingest: response lists the impact",
        lambda: ([i["object_id"] for i in body.get("impacts", [])] == [IDS["device2"]], body.get("impacts")),
    )
    second = page.request.post(INGEST, data={**notice, "status": "confirmed", "impacts": []}, headers=headers)
    again = second.json()
    check(
        "ingest: same reference updates the window (200)",
        lambda: (
            second.status == 200 and again.get("id") == body.get("id") and again["status"]["value"] == "confirmed",
            (second.status, again.get("id"), body.get("id")),
        ),
    )
    check("ingest: empty impacts list removes impacts", lambda: (again.get("impacts") == [], again.get("impacts")))
    bad = page.request.post(INGEST, data={**notice, "provider": "nobody"}, headers=headers)
    check("ingest: unknown provider refused (400)", lambda: (bad.status == 400, (bad.status, bad.text()[:150])))

    # Concurrent first notices for one reference (real parallel requests to the server): exactly one creates the
    # window, the others update it; never a duplicate error or a server error.
    cookies = {c["name"]: c["value"] for c in ctx.cookies(BASE)}
    cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())

    def post_notice(ref):
        body = json.dumps({**notice, "external_ref": ref, "impacts": []}).encode()
        request = urllib.request.Request(
            INGEST,
            data=body,
            method="POST",
            headers={**headers, "Cookie": cookie_header, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read())["id"]
        except urllib.error.HTTPError as e:
            return e.code, e.read()[:120].decode(errors="replace")

    rounds = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for n in range(5):
            outcome = list(pool.map(post_notice, [f"E2E-RACE-{n}"] * 8))
            rounds.append(sorted(outcome, key=lambda r: r[0]))
    summary = [sorted(status for status, _ in outcome) for outcome in rounds]
    ids = [{value for _, value in outcome} for outcome in rounds]
    check(
        "ingest: 8 concurrent first notices x5 -> one 201, seven 200, one window",
        lambda: (
            all(s == [200] * 7 + [201] or s == [201] + [200] * 7 for s in summary) and all(len(i) == 1 for i in ids),
            summary,
        ),
    )
    ctx.close()

    # ---------------------------------------------------------------- Upcoming maintenance panel, en/tr x light/dark
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            tag = f"{language}/{theme}"
            ctx, page = new_context(browser, SESSION, "admin", language, theme)
            response = page.goto(BASE + DEVICE, wait_until="networkidle")
            panel = page.locator('[data-testid="upcoming-maintenance"]')
            shot(page, f"device-panel-{language}-{theme}")
            text = panel.inner_text() if panel.count() else ""
            x = PANEL[language]
            check(f"panel {tag}: device page renders", lambda: (response.status == 200, response.status))
            check(
                f"panel {tag}: theme applied",
                lambda: (page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme, ""),
            )
            check(f"panel {tag}: localized heading", lambda: (x["title"] in text, text[:120]))
            check(
                f"panel {tag}: upcoming and running windows listed, past one not",
                lambda: (
                    "E2E upcoming" in text and "E2E running outage" in text and "E2E past" not in text,
                    text[:300],
                ),
            )
            check(
                f"panel {tag}: running outage marked active",
                lambda: (
                    panel.locator('[data-testid="active-now"]').count() == 1
                    and x["active"] in panel.locator('[data-testid="active-now"]').inner_text(),
                    "",
                ),
            )
            check(
                f"panel {tag}: link to all maintenance for the device",
                lambda: (panel.locator("a", has_text=x["all"]).count() == 1, ""),
            )
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            check(f"panel {tag}: no horizontal overflow", lambda: (overflow <= 1, overflow))
            ctx.close()

    ctx, page = new_context(browser, SESSION, "admin")
    page.goto(BASE + DEVICE, wait_until="networkidle")
    page.locator('[data-testid="upcoming-maintenance"] a', has_text=PANEL["en"]["all"]).click()
    page.wait_for_load_state("networkidle")
    rows = page.locator("table tbody tr").all_inner_texts()
    check(
        "panel: footer link opens the device's windows",
        lambda: (
            WINDOWS in page.url and any("E2E upcoming" in r for r in rows) and not any("Cal " in r for r in rows),
            page.url,
        ),
    )
    ctx.close()

    # ---------------------------------------------------------------- user without maintenance permissions
    ctx, page = new_context(browser, SESSION, "limited")
    response = page.goto(BASE + DEVICE, wait_until="networkidle")
    shot(page, "limited-device")
    check(
        "limited: device visible, no maintenance panel",
        lambda: (
            response.status == 200 and page.locator('[data-testid="upcoming-maintenance"]').count() == 0,
            response.status,
        ),
    )
    check("limited: window add form refused", lambda: (page.goto(BASE + WINDOWS + "add/").status == 403, ""))
    page.goto(BASE + "/plugins/planning/tasks/", wait_until="networkidle")
    refused = page.request.post(INGEST, data=notice, headers=csrf_headers(page))
    check("limited: ingest refused (403)", lambda: (refused.status == 403, (refused.status, refused.text()[:150])))
    ctx.close()
    browser.close()

# The refusal checks provoke these responses on purpose.
finish("maintenance", expected_console=("status of 403",))
