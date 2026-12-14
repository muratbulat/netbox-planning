"""
M5 in a real browser against the isolated server (tests/e2e/README.md): My work, the dashboard widget, calendar
feed tokens with the iCalendar feed, and the overdue alert on an object page.

Checked: My work scopes (tabs, ``aria-current``) and the five buckets with their totals; the hidden task (Secret
board, assigned to the same user, linked to the same device by this suite) never appears anywhere; the drawer from
a row and the ``?task=`` deep link; the empty state and the "more" link; the page's links; the *My tasks* widget
on the dashboard (added through NetBox's own dashboard view for the synthetic user); a feed token created through
the pages, its URL shown once, the feed fetched without a session (text/calendar with the visible tasks and
without the hidden one), the URL absent from the list, revocation (and 404 for another user's token) and the 401
after it; the overdue alert on the device page, *Dismiss* and its absence after a reload; menu and *Subscribe*
entries; English and Turkish, light and dark, with contrast checks; no console errors. Screenshots mask account
names and the feed URL. Synthetic data only (tests/e2e/seed_m5.py).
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
    shell,
    wait_js,
)
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("m5")
WORKER, IDLE, BUSY = "m5_worker", "m5_idle", "m5_busy"
TZ = IDS["m5_timezone"]  # the M5 users' calendar time zone: the browser counts days the same way
MY_WORK = "/plugins/planning/my-work/"
FEEDS = "/plugins/planning/feed-tokens/"
DEVICE = f"/dcim/devices/{IDS['m5_device']}/"
BUCKETS = ["overdue", "today", "upcoming", "later", "undated"]
EXPECTED = {  # seeded task -> bucket on the "mine" scope of e2e-m5-worker
    "m5_overdue": "overdue",
    "m5_overdue_device": "overdue",
    "m5_today": "today",
    "m5_upcoming": "upcoming",
    "m5_queued": "upcoming",
    "m5_later": "later",
    "m5_undated": "undated",
}
COUNTS = {"overdue": 2, "today": 1, "upcoming": 2, "later": 1, "undated": 1}
VISIBLE = [IDS[key] for key in EXPECTED]
HIDDEN = IDS["m5_hidden"]
HIDDEN_TITLE = "M5 Secret board work"
DEVICE_TASK = IDS["m5_overdue_device"]
DEVICE_TASK_TITLE = "M5 Overdue firmware on sw1"
FEED_TITLES = ("M5 Overdue PSU swap", "M5 Patch panel labels", "M5 Rack audit")
SECRET_RE = re.compile(r"token=([A-Za-z0-9_-]{40})")
MENU = {"en": "Planning", "tr": "Planlama"}
ENGLISH = ("Overdue", "Due today", "Due soon", "Later", "No due date")

CONTRAST_JS = r"""(selector) => {
    const parse = (c) => { const v = (c.match(/[\d.]+/g) || []).map(Number);  // rgb() or color(srgb 0-1 ...)
        return c.startsWith('color(') ? v.map((x, i) => (i < 3 ? x * 255 : x)) : v; };
    const lum = (rgb) => { const v = rgb.slice(0, 3).map(x => { x /= 255;
        return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
    const background = (el) => {
        for (let node = el; node; node = node.parentElement) {
            const c = parse(getComputedStyle(node).backgroundColor);
            if (c.length && (c.length < 4 || c[3] > 0.5)) return c;
        }
        return document.documentElement.dataset.bsTheme === 'dark' ? [0, 0, 0] : [255, 255, 255];
    };
    return [...document.querySelectorAll(selector)].filter(el => el.offsetParent && el.textContent.trim()).map(el => {
        const a = lum(parse(getComputedStyle(el).color)), b = lum(background(el));
        const ratio = Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 10) / 10;
        return [ratio, el.textContent.trim().slice(0, 24)];
    });
}"""

# The hidden task shares the device with a visible one: the alert must still leave it out.
shell(
    "from django.contrib.contenttypes.models import ContentType\n"
    "from dcim.models import Device\n"
    "from netbox_planning.models import TaskObject\n"
    f"TaskObject.objects.get_or_create(task_id={HIDDEN}, object_id={IDS['m5_device']},"
    " object_type=ContentType.objects.get_for_model(Device))\n"
)


# ------------------------------------------------------------------ helpers
def go(page, path):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


def bucket(page, key):
    return page.locator(f"[data-testid=my-work-bucket][data-bucket={key}]").first


def pks(page, selector):
    return page.eval_on_selector_all(selector, "els => els.map(e => Number(e.dataset.pk))")


def row_pks(page):
    return pks(page, "[data-testid=my-work-row]")


def bucket_rows(page, key):
    return pks(page, f"[data-testid=my-work-bucket][data-bucket={key}] [data-testid=my-work-row]")


def bucket_count(page, key):
    digits = re.sub(r"\D", "", bucket(page, key).locator("[data-testid=my-work-count]").first.inner_text())
    return int(digits) if digits else None


def drawer_open(page):
    return page.evaluate("!!(document.getElementById('nbp-drawer') && document.getElementById('nbp-drawer').open)")


def hidden_absent(page):
    """The hidden task is nowhere in the page: no row, no link, no title."""
    html = page.content()
    return f'data-pk="{HIDDEN}"' not in html and f"/tasks/{HIDDEN}/" not in html and HIDDEN_TITLE not in html


def masks(page):
    if drawer_open(page):
        found = [page.locator(".nbp-avatar"), page.locator(".nbp-field-form[data-group=assignees]")]
    else:
        found = [page.locator("div.d-xl-block.ps-2"), page.locator(".nbp-avatar"), page.locator(".nbp-people")]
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
            const post = await fetch(url, {method: 'POST', body: data, credentials: 'same-origin',
                headers: {...hx, 'X-CSRFToken': data.get('csrfmiddlewaretoken')}});
            return {status: post.status, redirect: post.headers.get('HX-Redirect')};
        }"""
    )


missing = [key for key in (WORKER, IDLE, BUSY) if key not in SESSION]
if missing:
    record("seed: M5 browser sessions exist (tests/e2e/seed_m5.py)", False, missing)
    finish("m5")

with sync_playwright() as pw:
    browser = launch(pw)

    # ================================================================ My work (en, light)
    ctx, page = new_context(browser, SESSION, WORKER, timezone_id=TZ)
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
    placed = {key: [b for b in BUCKETS if IDS[key] in bucket_rows(page, b)] for key in EXPECTED}
    check(
        "my work: each seeded task in its bucket (a team-queued task counts as mine)",
        lambda: (all(placed[key] == [b] for key, b in EXPECTED.items()), placed),
    )
    totals = {b: (bucket_count(page, b), len(bucket_rows(page, b))) for b in BUCKETS}
    check(
        "my work: totals 2/1/2/1/1 match the rows; no 'more' link",
        lambda: (
            all(totals[b] == (COUNTS[b], COUNTS[b]) for b in BUCKETS)
            and page.locator("[data-testid=my-work-more]").count() == 0,
            totals,
        ),
    )
    check(
        "my work: the hidden task and the closed task are not shown or counted",
        lambda: (hidden_absent(page) and IDS["m5_closed"] not in row_pks(page), sorted(row_pks(page))),
    )
    check(
        "my work: 'mine' is the current scope",
        lambda: (
            page.locator("[data-testid=my-work-scope] [data-scope=mine]").get_attribute("aria-current") == "page",
            "",
        ),
    )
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
    scopes = {
        "assigned": sorted(set(VISIBLE) - {IDS["m5_queued"]}),
        "team": sorted([IDS["m5_queued"], IDS["m5_teammate"]]),
    }
    for scope, expected in scopes.items():
        page.locator(f"[data-testid=my-work-scope] [data-scope={scope}]").first.click()
        page.wait_for_url(re.compile(rf"scope={scope}"))
        page.wait_for_selector(f"[data-testid=my-work-scope] [data-scope={scope}][aria-current=page]")
        got = sorted(row_pks(page))
        check(
            f"my work: scope '{scope}' is current and lists exactly its tasks",
            lambda got=got, expected=expected: (got == expected and hidden_absent(page), got),
        )
        shot(page, f"en-light-my-work-{scope}")

    # drawer from a row, Escape, deep link
    go(page, MY_WORK)
    page.locator(f"[data-testid=my-work-row][data-pk='{DEVICE_TASK}'] .nbp-my-work-title").first.click()
    page.wait_for_selector("dialog#nbp-drawer[open] [data-testid=drawer-title]", timeout=8000)
    shot(page, "en-light-my-work-drawer")
    check(
        "my work: the row title opens the task drawer",
        lambda: (
            drawer_open(page) and page.locator("[data-testid=drawer-title]").input_value() == DEVICE_TASK_TITLE,
            page.locator("[data-testid=drawer-title]").input_value(),
        ),
    )
    page.keyboard.press("Escape")
    closed = wait_js(page, "() => !document.getElementById('nbp-drawer').open")
    check(
        "my work: Escape closes the drawer and focus returns to the row title",
        lambda: (
            closed and page.evaluate("document.activeElement.classList.contains('nbp-my-work-title')"),
            page.url,
        ),
    )
    go(page, f"{MY_WORK}?task={DEVICE_TASK}")
    page.wait_for_selector("dialog#nbp-drawer[open] [data-testid=drawer-title]", timeout=8000)
    check(
        "my work: ?task=<id> opens the drawer on load",
        lambda: (page.locator("[data-testid=drawer-title]").input_value() == DEVICE_TASK_TITLE, page.url),
    )
    status = go(page, f"{MY_WORK}?task={HIDDEN}")
    wait_js(page, "() => document.getElementById('nbp-drawer-body').getAttribute('aria-busy') !== 'true'")
    check(
        "my work: ?task=<hidden id> shows nothing of the hidden task",
        lambda: (
            status == 200
            and page.locator("dialog#nbp-drawer [data-testid=drawer-title]").count() == 0
            and HIDDEN_TITLE not in page.content(),
            status,
        ),
    )
    forged = page.request.get(f"{BASE}/plugins/planning/tasks/{HIDDEN}/drawer/")
    check("my work: the hidden task's drawer URL is a 404", lambda: (forged.status == 404, forged.status))
    ctx.close()

    # ================================================================ empty state and "more"
    ctx, page = new_context(browser, SESSION, IDLE, timezone_id=TZ)
    go(page, MY_WORK)
    empty = page.locator("[data-testid=my-work-empty]")
    check(
        "my work: empty state for a user with nothing assigned",
        lambda: (empty.count() == 1 and empty.first.is_visible() and not row_pks(page), ""),
    )
    shot(page, "en-light-my-work-empty")
    ctx.close()
    ctx, page = new_context(browser, SESSION, BUSY, theme="dark", timezone_id=TZ)
    go(page, MY_WORK)
    undated = bucket(page, "undated")
    more = undated.locator("[data-testid=my-work-more]")
    check(
        "my work: 55 undated tasks show 50 rows, the total 55 and a 'more' link to the filtered list",
        lambda: (
            len(bucket_rows(page, "undated")) == 50
            and bucket_count(page, "undated") == 55
            and more.count() == 1
            and "has_due_date=false" in (more.get_attribute("href") or ""),
            [len(bucket_rows(page, "undated")), bucket_count(page, "undated")],
        ),
    )
    ctx.close()

    # ================================================================ dashboard widget
    ctx, page = new_context(browser, SESSION, WORKER, timezone_id=TZ)
    go(page, "/")
    if page.locator("[data-testid=my-tasks-widget]").count() == 0:
        added = add_widget(page)
        record(
            "widget: added through the dashboard's add view",
            added.get("status") == 200 and bool(added.get("redirect")),
            added,
        )
        go(page, "/")
    widget = page.locator("[data-testid=my-tasks-widget]").first
    with contextlib.suppress(Exception):
        widget.wait_for(timeout=8000)
    widget_pks = pks(page, "[data-testid=my-tasks-widget] [data-testid=my-tasks-widget-row]")
    if widget.count():
        widget.scroll_into_view_if_needed()
    shot(page, "en-light-dashboard-widget")
    check(
        "widget: lists the user's open work (team queue included) and never the hidden task",
        lambda: (
            sorted(widget_pks) == sorted(VISIBLE) and HIDDEN_TITLE not in page.content(),
            widget_pks,
        ),
    )
    ctx.close()

    # ================================================================ calendar feed token
    ctx, page = new_context(browser, SESSION, WORKER, timezone_id=TZ)
    listing = page.goto(BASE + FEEDS, wait_until="networkidle")
    check(
        "feeds: list page loads (200) with Referrer-Policy same-origin and the empty state",
        lambda: (
            listing.status == 200
            and listing.headers.get("referrer-policy") == "same-origin"
            and page.locator("[data-testid=feed-tokens-empty]").count() == 1,
            [listing.status, listing.headers.get("referrer-policy")],
        ),
    )
    page.locator("[data-testid=feed-token-add]").first.click()
    form = page.locator("[data-testid=feed-token-form]").first
    form.wait_for(timeout=8000)
    form.locator("input[name=name]").fill("E2E phone")
    # Post/redirect/get (M7): the POST answers 302, the secret is shown once by the GET of the result page.
    with (
        page.expect_response(lambda r: r.request.method == "POST" and "/feed-tokens/add/" in r.url) as posted,
        page.expect_response(lambda r: r.request.method == "GET" and "/created/" in r.url) as created,
    ):
        form.locator("button[type=submit]").last.click()
    page.wait_for_load_state("networkidle")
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
            and feed_url.startswith(f"{BASE}/plugins/planning/calendar.ics?token=")
            and url_input.get_attribute("readonly") is not None
            and page.locator("[data-testid=feed-token-copy]").count() == 1
            and page.locator("[data-testid=feed-token-once-warning]").first.is_visible(),
            "URL present" if secret else "no URL",
        ),
    )
    headers = created.value.headers
    check(
        "feeds: the result page is not cached and sends no Referer",
        lambda: (
            posted.value.status == 302
            and created.value.status == 200
            and headers.get("referrer-policy") == "no-referrer"
            and "no-store" in headers.get("cache-control", ""),
            [posted.value.status, created.value.status, headers.get("referrer-policy"), headers.get("cache-control")],
        ),
    )
    page.reload()
    page.wait_for_load_state("networkidle")
    check(
        "feeds: reloading the result page shows the secret no more and creates no token",
        lambda: (
            page.locator("[data-testid=feed-token-shown]").count() == 1
            and page.locator("[data-testid=feed-token-url]").count() == 0,
            page.url,
        ),
    )
    anonymous = pw.request.new_context()  # no session: the token alone authenticates
    response = anonymous.get(feed_url)
    body = response.text().replace("\r\n ", "")  # unfold RFC 5545 lines
    check(
        "feeds: the feed returns text/calendar with the visible tasks and without the hidden one",
        lambda: (
            response.status == 200
            and response.headers.get("content-type", "").startswith("text/calendar")
            and body.startswith("BEGIN:VCALENDAR")
            and all(title in body for title in FEED_TITLES)
            and HIDDEN_TITLE not in body
            and f"task-{HIDDEN}@" not in body
            and "e2e-m5" not in body,
            [response.status, response.headers.get("content-type")],
        ),
    )
    check(
        "feeds: the feed sends no-referrer and private caching",
        lambda: (
            response.headers.get("referrer-policy") == "no-referrer"
            and "private" in response.headers.get("cache-control", ""),
            [response.headers.get("referrer-policy"), response.headers.get("cache-control")],
        ),
    )
    go(page, FEEDS)
    rows = page.locator("[data-testid=feed-token-row]")
    check(
        "feeds: the list shows the token by name and prefix, never the secret",
        lambda: (
            rows.count() == 1
            and "E2E phone" in rows.first.inner_text()
            and secret[:8] in page.content()
            and secret not in page.content(),
            rows.count(),
        ),
    )
    go(page, FEEDS + "add/")
    check("feeds: the add page does not show the secret again", lambda: (secret not in page.content(), ""))
    go(page, FEEDS)
    row = rows.filter(has_text="E2E phone").first
    row.locator("summary").first.click()
    confirm = row.locator("[data-testid=feed-token-revoke-confirm]").first
    confirm.wait_for(state="visible")
    page.screenshot(path=str(OUT / "en-light-feed-token-revoke.png"), full_page=True, mask=masks(page))
    with page.expect_navigation(wait_until="networkidle"):
        confirm.click()
    check(
        "feeds: revoke with confirmation removes the row",
        lambda: (rows.count() == 0 and page.locator("[data-testid=feed-tokens-empty]").count() == 1, rows.count()),
    )
    after = anonymous.get(feed_url)
    unknown = anonymous.get(f"{BASE}/plugins/planning/calendar.ics?token={'x' * 40}")
    check(
        "feeds: the revoked URL answers 401 text/plain, like an unknown token",
        lambda: (
            after.status == 401
            and after.headers.get("content-type", "").startswith("text/plain")
            and unknown.status == 401
            and unknown.text() == after.text(),
            [after.status, unknown.status],
        ),
    )
    anonymous.dispose()
    other = page.request.post(
        f"{BASE}{FEEDS}{IDS['m5_admin_token']}/revoke/", headers=csrf_headers(page), max_redirects=0
    )
    check("feeds: revoking another user's token is a 404", lambda: (other.status == 404, other.status))
    ctx.close()

    # ================================================================ en/tr x light/dark tour
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx, page = new_context(browser, SESSION, WORKER, language=language, theme=theme, timezone_id=TZ)
            tag = f"[{language}/{theme}]"
            go(page, MY_WORK)
            page.wait_for_selector("[data-testid=my-work]")
            check(
                f"{tag} colour mode and language applied",
                lambda theme=theme, language=language: (
                    # NetBox 4.7 always renders <html lang="en">; the menu label shows the active language.
                    page.evaluate("document.documentElement.dataset.bsTheme") == theme
                    and page.locator("button.nav-link.dropdown-toggle", has_text=MENU[language]).count() >= 1,
                    page.evaluate("document.documentElement.dataset.bsTheme"),
                ),
            )
            text_contrast = page.evaluate(CONTRAST_JS, "[data-testid=my-work-row] .nbp-my-work-title")
            badge_contrast = page.evaluate(CONTRAST_JS, "[data-testid=my-work-count], [data-testid=my-work-row] .badge")
            check(
                f"{tag} my work: titles readable (contrast >= 4.5), badges and counts >= 3",
                lambda t=text_contrast, b=badge_contrast: (
                    bool(t) and all(c >= 4.5 for c, _ in t) and all(c >= 3 for c, _ in b),
                    [x for x in t if x[0] < 4.5] + [x for x in b if x[0] < 3],
                ),
            )
            check(
                f"{tag} my work: no horizontal scrolling",
                lambda: (
                    page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2"),
                    page.evaluate("document.documentElement.scrollWidth"),
                ),
            )
            check(f"{tag} my work: the hidden task is absent", lambda: (hidden_absent(page), ""))
            shot(page, f"{language}-{theme}-my-work")
            if language == "tr":
                headings = page.eval_on_selector_all(
                    "[data-testid=my-work-bucket] h2", "els => els.map(e => e.textContent.trim())"
                )
                left = [h for h in headings if h.startswith(ENGLISH)]
                check(f"{tag} my work: bucket headings translated", lambda left=left: (not left, left))
            go(page, FEEDS)
            check(
                f"{tag} feeds: list page renders", lambda: (page.locator("[data-testid=feed-tokens]").count() == 1, "")
            )
            shot(page, f"{language}-{theme}-feed-tokens")
            go(page, DEVICE)
            alert = page.locator("[data-testid=overdue-alert]")
            check(
                f"{tag} overdue alert on the device page, without the hidden task",
                lambda: (
                    alert.count() == 1
                    and alert.first.is_visible()
                    and pks(page, "[data-testid=overdue-alert-row]") == [DEVICE_TASK]
                    and hidden_absent(page),
                    pks(page, "[data-testid=overdue-alert-row]"),
                ),
            )
            if alert.count():
                alert_contrast = page.evaluate(CONTRAST_JS, "[data-testid=overdue-alert-row] a")
                check(
                    f"{tag} overdue alert readable (contrast >= 4.5)",
                    lambda a=alert_contrast: (bool(a) and all(c >= 4.5 for c, _ in a), a),
                )
                alert.first.scroll_into_view_if_needed()
            shot(page, f"{language}-{theme}-device-overdue-alert")
            ctx.close()

    # ================================================================ overdue alert: dismiss
    ctx, page = new_context(browser, SESSION, WORKER, timezone_id=TZ)
    check("alert: device page loads (200)", lambda: ((s := go(page, DEVICE)) == 200, s))
    dismiss = page.locator(f"[data-testid=overdue-alert-row][data-pk='{DEVICE_TASK}'] [data-testid=overdue-dismiss]")
    with page.expect_response(lambda r: "/dismiss-overdue/" in r.url and r.request.method == "POST") as info:
        dismiss.first.click()
    page.wait_for_load_state("networkidle")
    gone = wait_js(page, f"() => !document.querySelector(\"[data-testid=overdue-alert-row][data-pk='{DEVICE_TASK}']\")")
    check(
        "alert: Dismiss posts, returns to the device page and the row is gone",
        lambda: (
            info.value.status in (204, 302, 303) and gone and page.url.rstrip("/").endswith(DEVICE.rstrip("/")),
            [info.value.status, page.url],
        ),
    )
    go(page, DEVICE)
    check(
        "alert: still gone after a reload",
        lambda: (
            page.locator("[data-testid=overdue-alert]").count() == 0,
            pks(page, "[data-testid=overdue-alert-row]"),
        ),
    )
    forged = page.request.post(
        f"{BASE}/plugins/planning/tasks/{HIDDEN}/dismiss-overdue/",
        headers={**csrf_headers(page), "Accept": "application/json"},
        max_redirects=0,
    )
    check("alert: dismissing the hidden task is a 404", lambda: (forged.status == 404, forged.status))
    go(page, MY_WORK)
    check(
        "alert: dismissal does not remove the task from My work",
        lambda: (DEVICE_TASK in bucket_rows(page, "overdue"), bucket_rows(page, "overdue")),
    )

    # menu entries and the calendar's Subscribe link
    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))")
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

# The 404 checks (hidden drawer, hidden dismissal, another user's token) provoke these on purpose.
finish("m5", expected_console=("Failed to load resource", "status of 404"))
