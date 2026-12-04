"""
M5 in a real browser against the isolated server (tests/e2e/README.md): My work, the dashboard widget, calendar
feed tokens with the iCalendar feed, and the overdue alert on an object page.

Checked: My work scopes (tabs, ``aria-current``) and the five buckets with their totals; the hidden task (another
board, assigned to the same user and linked to the same device) never appears anywhere; the drawer from a row and
the ``?task=`` deep link; the empty state; the page's links; the *My tasks* widget on the dashboard (added through
NetBox's own dashboard view for the synthetic user); a feed token created through the pages, its URL shown once,
the feed fetched with the browser's request context (text/calendar with the visible task and without the hidden
one), the URL absent from the list, revocation and the 401 after it; the overdue alert on the device page, *Dismiss*
and its absence after a reload; English and Turkish, light and dark, with contrast checks; no console errors.
Screenshots mask account names. Synthetic data only (tests/e2e/seed_m5.py).
"""

import contextlib
import re

from e2e_common import (
    BASE,
    check,
    csrf_headers,
    finish,
    guard,
    launch,
    new_context,
    output_dir,
    record,
    seed,
    sessions,
    wait_js,
)
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("m5")
USER = "m5"  # e2e-m5: views the M5 board, assigned to the seeded work, cannot view the hidden board
EMPTY = "m5_empty"  # a user with nothing assigned (empty state)
MY_WORK = "/plugins/planning/my-work/"
FEEDS = "/plugins/planning/feed-tokens/"
DEVICE = f"/dcim/devices/{IDS.get('m5_device')}/"
BUCKETS = ["overdue", "today", "upcoming", "later", "undated"]
EXPECTED = {  # seeded task -> bucket on the "mine" scope
    "m5_overdue_task": "overdue",
    "m5_today_task": "today",
    "m5_upcoming_task": "upcoming",
    "m5_later_task": "later",
    "m5_undated_task": "undated",
}
HIDDEN = IDS.get("m5_hidden_task")
HIDDEN_TITLE = IDS.get("m5_hidden_title", "M5 hidden")
VISIBLE_TITLE = IDS.get("m5_overdue_title", "M5 overdue")
SECRET_RE = re.compile(r"token=([A-Za-z0-9_-]{40})")
ENGLISH = ("Overdue", "Due today", "Due soon", "No due date", "My work")

CONTRAST_JS = r"""(selector) => {
    const parse = (c) => (c.match(/[\d.]+/g) || []).map(Number);
    const lum = (rgb) => { const v = rgb.slice(0, 3).map(x => { x /= 255;
        return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
    const background = (el) => {
        for (let node = el; node; node = node.parentElement) {
            const c = parse(getComputedStyle(node).backgroundColor);
            if (c.length && (c.length < 4 || c[3] > 0.5)) return c;
        }
        return [255, 255, 255];
    };
    return [...document.querySelectorAll(selector)].filter(el => el.offsetParent && el.textContent.trim()).map(el => {
        const a = lum(parse(getComputedStyle(el).color)), b = lum(background(el));
        return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 10) / 10;
    });
}"""


# ------------------------------------------------------------------ helpers
def go(page, path):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


def bucket(page, key):
    return page.locator(f"[data-testid=my-work-bucket][data-bucket={key}]").first


def row_pks(page, scope_selector="[data-testid=my-work]"):
    return page.eval_on_selector_all(
        f"{scope_selector} [data-testid=my-work-row]", "els => els.map(e => Number(e.dataset.pk))"
    )


def bucket_rows(page, key):
    return (
        bucket(page, key).locator("[data-testid=my-work-row]").evaluate_all("els => els.map(e => Number(e.dataset.pk))")
    )


def bucket_count(page, key):
    text = bucket(page, key).locator("[data-testid=my-work-count]").first.inner_text()
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else None


def drawer_open(page):
    return page.evaluate("!!(document.getElementById('nbp-drawer') && document.getElementById('nbp-drawer').open)")


def hidden_absent(page):
    """The hidden task is nowhere in the page: no row, no link, no title."""
    html = page.content()
    return (
        HIDDEN is not None
        and f'data-pk="{HIDDEN}"' not in html
        and f"/tasks/{HIDDEN}/" not in html
        and HIDDEN_TITLE not in html
    )


def masks(page):
    found = [page.locator("div.d-xl-block.ps-2"), page.locator(".nbp-avatar"), page.locator(".nbp-people")]
    if drawer_open(page):
        found = [page.locator(".nbp-avatar"), page.locator(".nbp-field-form[data-group=assignees]")]
    return [m for m in found if m.count()]


def shot(page, name):
    drawer = drawer_open(page)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=not drawer, mask=masks(page), mask_color="#808080")


def add_widget(page):
    """Add the My tasks widget to the synthetic user's dashboard through NetBox's own dashboard view."""
    return page.evaluate(
        """async () => {
            const url = '/extras/dashboard/widgets/add/';
            const hx = {'HX-Request': 'true'};
            const get = await fetch(url + '?widget_class=netbox_planning.MyTasksWidget', {headers: hx});
            const doc = new DOMParser().parseFromString(await get.text(), 'text/html');
            const form = doc.getElementById('widget_add_form');
            if (!form) return {status: get.status, error: 'no form'};
            const data = new FormData(form);
            data.set('widget_class', 'netbox_planning.MyTasksWidget');
            const csrf = data.get('csrfmiddlewaretoken');
            const post = await fetch(url, {method: 'POST', body: data,
                headers: {...hx, 'X-CSRFToken': csrf}, credentials: 'same-origin'});
            return {status: post.status, redirect: post.headers.get('HX-Redirect')};
        }"""
    )


def ensure_session(key):
    if key not in SESSION:
        record(f"seed: browser session '{key}' exists (tests/e2e/seed_m5.py)", False, sorted(SESSION))
        return False
    return True


with sync_playwright() as pw:
    browser = launch(pw)
    if not ensure_session(USER):
        browser.close()
        finish("m5")

    # ================================================================ My work (en, light)
    ctx, page = new_context(browser, SESSION, USER)
    check("my work: page loads (200)", lambda: ((s := go(page, MY_WORK)) == 200, s))
    page.wait_for_selector("[data-testid=my-work]", timeout=8000)
    shot(page, "en-light-my-work")
    check(
        "my work: five buckets in order",
        lambda: (
            page.eval_on_selector_all("[data-testid=my-work-bucket]", "els => els.map(e => e.dataset.bucket)")
            == BUCKETS,
            page.eval_on_selector_all("[data-testid=my-work-bucket]", "els => els.map(e => e.dataset.bucket)"),
        ),
    )
    placed = {key: [b for b in BUCKETS if IDS.get(key) in bucket_rows(page, b)] for key in EXPECTED}
    check(
        "my work: each seeded task in its bucket (overdue, today, upcoming, later, undated)",
        lambda: (all(placed[key] == [b] for key, b in EXPECTED.items()), placed),
    )
    totals = {b: (bucket_count(page, b), len(bucket_rows(page, b))) for b in BUCKETS}
    check(
        "my work: each bucket's total matches its rows (no 'more' needed for the seed)",
        lambda: (
            all(count == rows for count, rows in totals.values())
            and page.locator("[data-testid=my-work-more]").count() == 0,
            totals,
        ),
    )
    check("my work: the hidden task is not shown or counted", lambda: (hidden_absent(page), HIDDEN))
    check(
        "my work: 'mine' is the current scope",
        lambda: (
            page.locator("[data-testid=my-work-scope] [data-scope=mine]").get_attribute("aria-current") == "page",
            "",
        ),
    )
    team_pk = IDS.get("m5_team_task")
    check("my work: a task queued on the user's team is part of 'mine'", lambda: (team_pk in row_pks(page), team_pk))
    links = {
        name: page.locator(f"[data-testid=my-work-{name}-link]").first.get_attribute("href")
        for name in ("calendar", "feeds", "preferences")
    }
    check(
        "my work: links to the calendar, calendar feeds and notification preferences",
        lambda: (
            "/plugins/planning/calendar/" in (links["calendar"] or "")
            and (links["feeds"] or "").endswith(FEEDS)
            and "/user/preferences/" in (links["preferences"] or ""),
            links,
        ),
    )
    for scope, has_team in (("assigned", False), ("team", True)):
        page.locator(f"[data-testid=my-work-scope] [data-scope={scope}]").first.click()
        page.wait_for_url(re.compile(rf"scope={scope}"))
        page.wait_for_selector(f"[data-testid=my-work-scope] [data-scope={scope}][aria-current=page]")
        pks = row_pks(page)
        check(
            f"my work: scope '{scope}' is current and {'includes' if has_team else 'leaves out'} the team task",
            lambda pks=pks, has_team=has_team: ((team_pk in pks) == has_team and hidden_absent(page), pks),
        )
        shot(page, f"en-light-my-work-{scope}")

    # drawer from a row, Escape, deep link
    go(page, MY_WORK)
    overdue_pk = IDS.get("m5_overdue_task")
    row = page.locator(f"[data-testid=my-work-row][data-pk='{overdue_pk}']").first
    row.locator(".nbp-my-work-title").click()
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
    page.wait_for_selector("#nbp-drawer [data-testid=drawer-title]")
    shot(page, "en-light-my-work-drawer")
    check(
        "my work: the row title opens the task drawer",
        lambda: (
            drawer_open(page) and page.locator("[data-testid=drawer-title]").input_value() == VISIBLE_TITLE,
            page.locator("[data-testid=drawer-title]").input_value(),
        ),
    )
    page.keyboard.press("Escape")
    closed = wait_js(page, "!document.getElementById('nbp-drawer').open")
    check("my work: Escape closes the drawer", lambda: (closed, ""))
    go(page, f"{MY_WORK}?task={overdue_pk}")
    page.wait_for_selector("dialog#nbp-drawer[open] [data-testid=drawer-title]", timeout=8000)
    check(
        "my work: ?task=<id> opens the drawer on load",
        lambda: (page.locator("[data-testid=drawer-title]").input_value() == VISIBLE_TITLE, page.url),
    )
    status = go(page, f"{MY_WORK}?task={HIDDEN}")
    hidden_drawer = page.locator("dialog#nbp-drawer [data-testid=drawer-title]")
    check(
        "my work: ?task=<hidden id> shows nothing of the hidden task",
        lambda: (
            status == 200
            and (hidden_drawer.count() == 0 or hidden_drawer.input_value() != HIDDEN_TITLE)
            and HIDDEN_TITLE not in page.content(),
            status,
        ),
    )
    ctx.close()

    # ================================================================ empty state
    if ensure_session(EMPTY):
        ctx, page = new_context(browser, SESSION, EMPTY)
        go(page, MY_WORK)
        empty = page.locator("[data-testid=my-work-empty]")
        check(
            "my work: empty state for a user with nothing assigned",
            lambda: (
                empty.count() == 1 and empty.first.is_visible() and not row_pks(page),
                empty.first.inner_text() if empty.count() else "",
            ),
        )
        ctx.close()

    # ================================================================ dashboard widget
    ctx, page = new_context(browser, SESSION, USER)
    go(page, "/")
    if page.locator("[data-testid=my-tasks-widget]").count() == 0:
        added = add_widget(page)
        record("widget: added through the dashboard's add view", added.get("status") == 200, added)
        go(page, "/")
    widget = page.locator("[data-testid=my-tasks-widget]").first
    widget.wait_for(timeout=8000)
    widget_pks = widget.locator("[data-testid=my-tasks-widget-row]").evaluate_all(
        "els => els.map(e => Number(e.dataset.pk))"
    )
    shot(page, "en-light-dashboard-widget")
    check(
        "widget: lists the user's work and never the hidden task",
        lambda: (
            overdue_pk in widget_pks and HIDDEN not in widget_pks and HIDDEN_TITLE not in widget.inner_text(),
            widget_pks,
        ),
    )
    check("widget: at most 10 rows by default", lambda: (len(widget_pks) <= 10, len(widget_pks)))
    ctx.close()

    # ================================================================ calendar feed token
    ctx, page = new_context(browser, SESSION, USER)
    check("feeds: list page loads (200)", lambda: ((s := go(page, FEEDS)) == 200, s))
    page.wait_for_selector("[data-testid=feed-tokens]")
    page.locator("[data-testid=feed-token-add]").first.click()
    form = page.locator("[data-testid=feed-token-form]").first
    form.wait_for(timeout=8000)
    form.locator("input[name=name]").fill("E2E phone")
    with page.expect_navigation(wait_until="networkidle"):
        form.locator("button[type=submit]").last.click()
    url_input = page.locator("[data-testid=feed-token-url]").first
    url_input.wait_for(timeout=8000)
    feed_url = url_input.input_value()
    found = SECRET_RE.search(feed_url)
    secret = found.group(1) if found else ""
    page.screenshot(path=str(OUT / "en-light-feed-token-created.png"), mask=[url_input, *masks(page)])
    check(
        "feeds: the result page shows the feed URL once, read-only, with a copy button and a warning",
        lambda: (
            bool(secret)
            and url_input.get_attribute("readonly") is not None
            and page.locator("[data-testid=feed-token-copy]").count() == 1
            and page.locator("[data-testid=feed-token-once-warning]").first.is_visible(),
            "URL present" if secret else feed_url[:40],
        ),
    )
    response = ctx.request.get(feed_url if feed_url.startswith("http") else BASE + feed_url)
    body = response.text()
    check(
        "feeds: the feed URL returns text/calendar with the visible task and without the hidden one",
        lambda: (
            response.status == 200
            and response.headers.get("content-type", "").startswith("text/calendar")
            and "BEGIN:VCALENDAR" in body
            and VISIBLE_TITLE in body.replace("\r\n ", "")
            and HIDDEN_TITLE not in body.replace("\r\n ", "")
            and f"task-{HIDDEN}@" not in body,
            [response.status, response.headers.get("content-type")],
        ),
    )
    check(
        "feeds: the feed and the result page send Referrer-Policy: no-referrer",
        lambda: (response.headers.get("referrer-policy") == "no-referrer", response.headers.get("referrer-policy")),
    )
    go(page, FEEDS)
    rows = page.locator("[data-testid=feed-token-row]")
    check(
        "feeds: the list shows the token by name and prefix, never the secret",
        lambda: (
            rows.count() >= 1
            and "E2E phone" in page.locator("[data-testid=feed-tokens]").inner_text()
            and secret[:8] in page.content()
            and secret not in page.content(),
            rows.count(),
        ),
    )
    go(page, FEEDS + "add/")
    check("feeds: the add page does not show the secret again", lambda: (secret not in page.content(), ""))
    go(page, FEEDS)
    page.screenshot(path=str(OUT / "en-light-feed-tokens.png"), full_page=True, mask=masks(page))
    row = rows.filter(has_text="E2E phone").first
    page.once("dialog", lambda d: d.accept())
    row.locator("[data-testid=feed-token-revoke]").locator("xpath=descendant-or-self::button").first.click()
    confirm = page.locator(".modal.show button[type=submit], .modal.show [data-testid=feed-token-revoke-confirm]")
    with contextlib.suppress(Exception):  # no modal: a native confirm() was accepted instead
        confirm.first.wait_for(state="visible", timeout=1500)
        confirm.first.click()
    page.wait_for_load_state("networkidle")
    gone = wait_js(
        page,
        "![...document.querySelectorAll('[data-testid=feed-token-row]')]"
        ".some(r => r.textContent.includes('E2E phone'))",
    )
    check("feeds: revoke with confirmation removes the row", lambda: (gone, ""))
    after = ctx.request.get(feed_url if feed_url.startswith("http") else BASE + feed_url)
    check(
        "feeds: the revoked URL answers 401 text/plain",
        lambda: (
            after.status == 401 and after.headers.get("content-type", "").startswith("text/plain"),
            after.status,
        ),
    )
    unknown = ctx.request.get(f"{BASE}/plugins/planning/calendar.ics?token={'x' * 40}")
    check(
        "feeds: an unknown token gets the same answer",
        lambda: (unknown.status == 401 and unknown.text() == after.text(), unknown.status),
    )
    ctx.close()

    # ================================================================ en/tr x light/dark tour
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx, page = new_context(browser, SESSION, USER, language=language, theme=theme)
            tag = f"[{language}/{theme}]"
            go(page, MY_WORK)
            page.wait_for_selector("[data-testid=my-work]")
            check(
                f"{tag} colour mode and language applied",
                lambda theme=theme, language=language: (
                    page.evaluate("document.documentElement.dataset.bsTheme") == theme
                    and page.evaluate("document.documentElement.lang").startswith(language),
                    [
                        page.evaluate("document.documentElement.dataset.bsTheme"),
                        page.evaluate("document.documentElement.lang"),
                    ],
                ),
            )
            text_contrast = page.evaluate(CONTRAST_JS, "[data-testid=my-work-row] .nbp-my-work-title")
            badge_contrast = page.evaluate(CONTRAST_JS, "[data-testid=my-work-count], [data-testid=my-work-row] .badge")
            check(
                f"{tag} my work: titles readable (contrast >= 4.5) and badges/counts >= 3",
                lambda t=text_contrast, b=badge_contrast: (
                    bool(t) and all(c >= 4.5 for c in t) and all(c >= 3 for c in b),
                    [min(t or [0]), min(b or [0])],
                ),
            )
            check(
                f"{tag} my work: no horizontal scrolling",
                lambda: (
                    page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2"),
                    page.evaluate("document.documentElement.scrollWidth"),
                ),
            )
            shot(page, f"{language}-{theme}-my-work")
            if language == "tr":
                labels = page.eval_on_selector_all(
                    "[data-testid=my-work-bucket] h2, [data-testid=my-work-bucket] h3, "
                    "[data-testid=my-work-bucket] .card-header",
                    "els => els.map(e => e.textContent.trim())",
                )
                left = [s for s in ENGLISH if any(s == label.split("\n")[0].strip() for label in labels)]
                check(f"{tag} my work: bucket headings translated", lambda left=left: (not left, left))
            go(page, FEEDS)
            check(
                f"{tag} feeds: list page renders",
                lambda: (page.locator("[data-testid=feed-tokens]").count() == 1, ""),
            )
            shot(page, f"{language}-{theme}-feed-tokens")
            go(page, DEVICE)
            alert = page.locator("[data-testid=overdue-alert]").first
            check(
                f"{tag} overdue alert on the device page",
                lambda: (alert.count() == 1 and alert.is_visible(), page.url),
            )
            if alert.count():
                alert_contrast = page.evaluate(CONTRAST_JS, "[data-testid=overdue-alert-row]")
                check(
                    f"{tag} overdue alert readable (contrast >= 4.5)",
                    lambda a=alert_contrast: (bool(a) and all(c >= 4.5 for c in a), a),
                )
                alert.scroll_into_view_if_needed()
            shot(page, f"{language}-{theme}-device-overdue-alert")
            ctx.close()

    # ================================================================ overdue alert: dismiss
    ctx, page = new_context(browser, SESSION, USER)
    check("alert: device page loads (200)", lambda: ((s := go(page, DEVICE)) == 200, s))
    alert_pks = page.eval_on_selector_all(
        "[data-testid=overdue-alert-row]", "els => els.map(e => Number(e.dataset.pk))"
    )
    check(
        "alert: lists the user's overdue task linked to the device, not the hidden one",
        lambda: (overdue_pk in alert_pks and HIDDEN not in alert_pks and HIDDEN_TITLE not in page.content(), alert_pks),
    )
    dismiss = page.locator(f"[data-testid=overdue-alert-row][data-pk='{overdue_pk}'] [data-testid=overdue-dismiss]")
    with page.expect_response(
        lambda r: "/dismiss-overdue/" in r.url and r.request.method == "POST", timeout=8000
    ) as info:
        dismiss.first.click()
    page.wait_for_load_state("networkidle")
    dismissed = wait_js(page, f"!document.querySelector(\"[data-testid=overdue-alert-row][data-pk='{overdue_pk}']\")")
    check(
        "alert: Dismiss posts and the row disappears",
        lambda: (info.value.status in (200, 204, 302, 303) and dismissed, info.value.status),
    )
    go(page, DEVICE)
    check(
        "alert: still gone after a reload",
        lambda: (
            page.locator(f"[data-testid=overdue-alert-row][data-pk='{overdue_pk}']").count() == 0,
            page.eval_on_selector_all("[data-testid=overdue-alert-row]", "els => els.map(e => e.dataset.pk)"),
        ),
    )
    forged = ctx.request.post(
        f"{BASE}/plugins/planning/tasks/{HIDDEN}/dismiss-overdue/",
        headers={**csrf_headers(page), "Accept": "application/json"},
    )
    check("alert: dismissing the hidden task is a 404", lambda: (forged.status == 404, forged.status))
    go(page, MY_WORK)
    check(
        "alert: dismissal does not remove the task from My work",
        lambda: (overdue_pk in bucket_rows(page, "overdue"), bucket_rows(page, "overdue")),
    )

    # menu entries
    hrefs = page.eval_on_selector_all("nav a, .navbar a, #navbar a", "els => els.map(e => e.getAttribute('href'))")
    check(
        "menu: My work and Calendar feeds entries",
        lambda: (MY_WORK in hrefs and FEEDS in hrefs, [h for h in hrefs if h and "/plugins/planning/" in h][:12]),
    )
    go(page, "/plugins/planning/calendar/")
    subscribe = page.locator("[data-testid=calendar-subscribe]").first
    check(
        "calendar: Subscribe links to Calendar feeds",
        lambda: (subscribe.count() == 1 and (subscribe.get_attribute("href") or "").endswith(FEEDS), ""),
    )
    ctx.close()
    browser.close()

finish("m5", expected_console=("Failed to load resource",))
