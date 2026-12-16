"""
M3 kanban board and task drawer in a real browser against the isolated server (tests/e2e/README.md).

Real interactions only: SortableJS drags with the mouse (down, many small moves, up), the card menu with the
keyboard, quick-add with Enter, the drawer with focus, Escape and autosave. Checked: columns, colours and counts;
what restricted users must never see (hidden tasks, objects, users, teams, other boards); moves that persist or
are refused (constrained user, stale ETag, read-only); quick-add; "Show more" on a 250-task column; filters in the
URL; the drawer (focus, Escape, autosave, validation, unsaved changes, conflict, permission revoked mid-session);
the calendar round trip; markup in a title; English and Turkish, light and dark screenshots (account names masked).
Synthetic data only.
"""

import datetime as dt
import re
import time

from e2e_common import (
    BASE,
    check,
    csrf_headers,
    finish,
    guard,
    launch,
    mark_seen,
    new_context,
    next_frame,
    output_dir,
    probe_js,
    record,
    seed,
    sessions,
    shell,
    wait_js,
    wait_new,
)
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("m3")
KB = IDS["kanban_board"]
BOARD = f"/plugins/planning/boards/{KB}/kanban/"
STATUS = {n: IDS[f"ks_{n}"] for n in ("backlog", "to_do", "in_progress", "review", "blocked", "done")}
NAMES = ["Backlog", "To do", "In progress", "Review", "Blocked", "Done"]
XSS_TITLE = "K <b>bold</b> <img src=x onerror=window.__xss=1><script>window.__xss=1</script>"
VIEWPORT = (1800, 1000)
PAGE_SIZE = 100
dialogs = []


# ------------------------------------------------------------------ helpers
def go(page, path, wait=".nbp-column, .alert, h1"):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


def card(page, key):
    return page.locator(f"[data-testid=kanban-card][data-pk='{IDS[key]}']").first


def column(page, status):
    return page.locator(f"[data-testid=kanban-column][data-status='{STATUS[status]}']").first


def titles(page, status):
    sel = f".nbp-column-cards[data-status='{STATUS[status]}'] > .nbp-card"
    return page.eval_on_selector_all(sel, "els => els.map(e => e.dataset.title)")


def board_state(page):
    return {s: titles(page, s) for s in STATUS}


def counts(page):
    """Per column: the count badge and the number of cards in the DOM."""
    return page.evaluate(
        """() => [...document.querySelectorAll('[data-testid=kanban-column]')].map(c => [
            c.querySelector('.nbp-column-count').dataset.count * 1,
            c.querySelectorAll('.nbp-column-cards > .nbp-card').length])"""
    )


def body_text(page):
    return page.locator("body").inner_text()


def messages(page):
    """Visible and hidden feedback texts of the board, the drawer and the calendar."""
    return page.evaluate(
        """() => [...document.querySelectorAll(
            '[data-testid=kanban-message], [data-testid=drawer-message], .nbp-drawer-inner .alert, ' +
            '#nbp-board-messages .alert, #nbp-calendar-messages .alert')].map(e => e.textContent.trim())"""
    )


MESSAGE_SELECTOR = (
    "[data-testid=kanban-message], [data-testid=drawer-message], .nbp-drawer-inner .alert, "
    "#nbp-board-messages .alert, #nbp-calendar-messages .alert"
)
DRAWER_READY = """() => {
    const d = document.getElementById('nbp-drawer'), b = document.getElementById('nbp-drawer-body');
    return !!(d && d.open && b && b.getAttribute('aria-busy') !== 'true' && b.querySelector('.nbp-drawer-inner')
              && d.contains(document.activeElement)); }"""
DRAWER_IDLE = """() => { const b = document.getElementById('nbp-drawer-body');
    return !!(b && b.getAttribute('aria-busy') !== 'true' && b.querySelector('.nbp-drawer-inner')); }"""


def wait_message(page, timeout=6000):
    """The feedback texts once at least one is shown (empty list if none appears within the timeout)."""
    wait_js(
        page,
        "s => [...document.querySelectorAll(s)].some(e => e.textContent.trim())",
        arg=MESSAGE_SELECTOR,
        timeout=timeout,
    )
    return [m for m in messages(page) if m]


def drawer_open(page):
    return page.evaluate("document.getElementById('nbp-drawer') && document.getElementById('nbp-drawer').open")


def open_drawer(page, key):
    card(page, key).locator(".nbp-card-title").click()
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
    wait_js(page, DRAWER_READY)


def close_drawer(page):
    if drawer_open(page):
        page.keyboard.press("Escape")
        wait_js(page, "() => !document.getElementById('nbp-drawer').open")


def focus_in_drawer(page):
    return page.evaluate("document.getElementById('nbp-drawer').contains(document.activeElement)")


def drag_card(page, source, dest_status, before=None):
    """Drag a card with the mouse to the end of a column or above another card; returns the move response."""
    source.scroll_into_view_if_needed()
    sb = source.bounding_box()
    sx, sy = sb["x"] + sb["width"] / 2, sb["y"] + 6
    container = column(page, dest_status).locator(".nbp-column-cards")
    if before is not None:
        tb = before.bounding_box()
        tx, ty = tb["x"] + tb["width"] / 2, tb["y"] + 5
    else:
        others = container.locator(".nbp-card:not(.sortable-chosen)")
        if others.count():
            lb = others.last.bounding_box()
            tx, ty = lb["x"] + lb["width"] / 2, lb["y"] + lb["height"] - 4
        else:
            cb = container.bounding_box()
            tx, ty = cb["x"] + cb["width"] / 2, cb["y"] + max(cb["height"] / 2, 12)
    page.mouse.move(sx, sy)
    page.mouse.down()
    page.mouse.move(sx + 6, sy + 6, steps=4)
    page.mouse.move(tx, ty, steps=30)
    # Sortable has placed its ghost (ghostClass nbp-ghost) in the target column, above ``before`` when given; a
    # locked card never starts a drag.
    placed = probe_js(
        page,
        """([s, b]) => { const g = document.querySelector('.nbp-ghost');
            if (!g || g.parentElement.dataset.status !== s) return false;
            return !b || (g.nextElementSibling && g.nextElementSibling.dataset.pk === b); }""",
        arg=[str(STATUS[dest_status]), before.get_attribute("data-pk") if before is not None else ""],
        timeout=1500,
    )
    page.mouse.move(tx, ty + 1, steps=3)
    mark_seen(page, "[data-testid=kanban-message]")
    if not placed and not page.evaluate("document.body.classList.contains('nbp-dragging')"):
        page.mouse.up()  # the drag never started: nothing to drop
        next_frame(page)
        return None
    try:
        with page.expect_response(lambda r: "/move/" in r.url and r.request.method == "POST", timeout=6000) as info:
            page.mouse.up()
        response = info.value
    except Exception:  # noqa: BLE001 - no request: nothing was dropped somewhere new
        next_frame(page)
        return None
    wait_new(page, "[data-testid=kanban-message]")  # the board reports every answer once the cards are updated
    return response


def menu_move(page, key, *, status=None, direction=None):
    """The card's Move to menu with the keyboard only."""
    button = card(page, key).locator("[data-testid=kanban-card-menu]")
    button.focus()
    page.keyboard.press("Enter")
    selector = f"button[data-move=status]:text-is('{status}')" if status else f"button[data-move={direction}]"
    item = card(page, key).locator(f".nbp-move-form {selector}").first
    item.wait_for(state="visible", timeout=5000)
    item.focus()
    mark_seen(page, "[data-testid=kanban-message]")
    with page.expect_response(lambda r: "/move/" in r.url, timeout=8000) as info:
        page.keyboard.press("Enter")
    wait_new(page, "[data-testid=kanban-message]")
    return info.value


def changelog_rows(page, key):
    go(page, f"/plugins/planning/tasks/{IDS[key]}/changelog/")
    return page.locator('table tbody tr:has(a[href*="/changelog/"])').count()


def post_field(page, key, group, data):
    """Edit a task field from a second browser session (what 'edited elsewhere' means)."""
    etag = page.locator(f"[data-testid=kanban-card][data-pk='{IDS[key]}']").first.get_attribute("data-etag")
    response = page.request.post(
        BASE + f"/plugins/planning/tasks/{IDS[key]}/field/{group}/",
        form={"etag": etag, **data},
        headers=csrf_headers(page),
    )
    return response.status


def get_status(page, path):
    return page.request.get(BASE + path, max_redirects=0).status


def wf(page, expression, timeout=8000):
    """True when the page condition becomes true within the timeout (a failed condition is reported, not fatal)."""
    try:
        page.wait_for_function(expression, timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def mask(page, drawer):
    """Locators hiding account names (user menu, avatars, the drawer's assignee control) in screenshots."""
    masks = [page.locator(".nbp-avatar"), page.locator(".nbp-field-form[data-group=assignees]")]
    if not drawer:  # behind the open (modal) drawer the user menu is not visible
        masks.append(page.locator("div.d-xl-block.ps-2"))
    return masks


def shot(page, name):
    """Full-page screenshot; with the drawer open the viewport (the dialog is fixed). Account names are masked."""
    drawer = bool(drawer_open(page))
    masks = [m for m in mask(page, drawer) if m.count()]
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=not drawer, mask=masks, mask_color="#808080")


with sync_playwright() as pw:
    browser = launch(pw)

    # ================================================================ admin: rendering
    ctx, page = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    page.add_init_script("window.__xss = undefined")
    check("board: page loads (200)", lambda: ((s := go(page, BOARD)) == 200, s))
    shot(page, "en-light-board-initial")
    check(
        "board: columns in weight order with their custom names",
        lambda: (
            page.eval_on_selector_all(
                "[data-testid=kanban-column] [id^=nbp-column-title]", "e => e.map(x => x.textContent.trim())"
            )
            == NAMES,
            page.eval_on_selector_all(
                "[data-testid=kanban-column] [id^=nbp-column-title]", "e => e.map(x => x.textContent.trim())"
            ),
        ),
    )
    colours = page.eval_on_selector_all(
        "[data-testid=kanban-column] .nbp-status-dot", "e => e.map(x => getComputedStyle(x).backgroundColor)"
    )
    check(
        "board: column colours come from the statuses",
        lambda: (
            colours[1] == "rgb(59, 130, 246)"
            and colours[3] == "rgb(168, 85, 247)"
            and colours[4] == "rgb(239, 68, 68)",
            colours,
        ),
    )
    contrast = page.evaluate(
        r"""() => [...document.querySelectorAll('[data-testid=kanban-column] .nbp-column-title')].map(el => {
            const lum = (c) => { const v = c.match(/\d+/g).slice(0, 3).map(Number).map(x => { x /= 255;
                return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
                return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
            const column = el.closest('.nbp-column');
            const a = lum(getComputedStyle(column).backgroundColor), b = lum(getComputedStyle(el).color);
            return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 10) / 10; })"""
    )
    check(
        "board: column titles are readable on the column (contrast at least 4.5:1)",
        lambda: (all(c >= 4.5 for c in contrast), contrast),
    )
    check(
        "board: counts match the cards (2, 5, 2, 1, 0, 1)",
        lambda: (counts(page) == [[2, 2], [5, 5], [2, 2], [1, 1], [0, 0], [1, 1]], counts(page)),
    )
    check(
        "board: closed column marked, empty column shows its empty state",
        lambda: (
            page.locator(".nbp-column-closed").count() == 1
            and "Done" in column(page, "done").inner_text()
            and column(page, "blocked").locator(".nbp-column-empty").is_visible()
            and not column(page, "to_do").locator(".nbp-column-empty").is_visible(),
            page.locator(".nbp-column-closed").count(),
        ),
    )
    alpha = card(page, "k_alpha")
    check(
        "card: priority, team, tags, milestone, assignees, links, reference, overdue",
        lambda: (
            alpha.locator(".nbp-priority[data-priority=high]").count() == 1
            and "E2E K Team" in alpha.locator(".nbp-team").inner_text()
            and alpha.locator(".badge", has_text="K net").count() == 1
            and alpha.locator(".badge", has_text="K power").count() == 1
            and "K Milestone" in alpha.locator(".nbp-milestone").inner_text()
            and alpha.locator(".nbp-avatar").count() == 2
            and alpha.locator(".nbp-chip").count() == 3
            and alpha.locator(".nbp-references").count() == 1
            and "nbp-overdue" in alpha.get_attribute("class"),
            alpha.inner_text(),
        ),
    )
    check(
        "card: schedule tones (overdue danger, due today and future not danger, none without dates)",
        lambda: (
            alpha.locator(".nbp-schedule").get_attribute("data-tone") == "danger"
            and card(page, "k_bravo").locator(".nbp-schedule").get_attribute("data-tone") != "danger"
            and card(page, "k_charlie").locator(".nbp-schedule").count() == 1
            and card(page, "k_delta").locator(".nbp-schedule").count() == 0,
            [alpha.locator(".nbp-schedule").inner_text(), card(page, "k_bravo").locator(".nbp-schedule").inner_text()],
        ),
    )
    check(
        "board: calendar button, add-task button and card data attributes present",
        lambda: (
            page.locator("[data-testid=kanban-calendar]").count() == 1
            and page.locator("[data-testid=kanban-add-task]").count() == 1
            and alpha.get_attribute("data-editable") == "true"
            and bool(alpha.get_attribute("data-etag")),
            "",
        ),
    )
    ctx.close()

    # ================================================================ restricted users: hidden things never appear
    ctx, page = new_context(browser, SESSION, "viewer", viewport=VIEWPORT)
    check("viewer: board loads", lambda: ((s := go(page, BOARD)) == 200, s))
    text = body_text(page)
    html = page.content()
    leaks = [
        w
        for w in (
            "K Echo",
            "Hidden Person",
            "hidden-person",
            "E2E Hidden Team",
            "CVE-2026-0002",
            "e2e-k-sw2",
            "Secret",
            "Other board",
        )
        if w in text or w in html
    ]
    check("viewer: hidden task, user, team, device, reference and boards never in the page", lambda: (not leaks, leaks))
    check(
        "viewer: counts exclude the hidden task (To do 4 of the admin's 5; board total 10)",
        lambda: (
            counts(page) == [[2, 2], [4, 4], [2, 2], [1, 1], [0, 0], [1, 1]]
            and "10" in page.locator("[data-testid=kanban-count]").inner_text(),
            [counts(page), page.locator("[data-testid=kanban-count]").inner_text()],
        ),
    )
    v_alpha = card(page, "k_alpha")
    check(
        "viewer: card shows only visible assignee, device and site; the visible team and reference",
        lambda: (
            v_alpha.locator(".nbp-avatar").count() == 1
            and "Hidden" not in v_alpha.inner_html()
            and v_alpha.locator(".nbp-chip").count() == 2
            and "e2e-k-sw1" in v_alpha.locator(".nbp-chips").inner_text()
            and "E2E K Team" in v_alpha.locator(".nbp-team").inner_text()
            and v_alpha.locator(".nbp-references").count() == 1,
            v_alpha.inner_text(),
        ),
    )
    check(
        "viewer: read-only board (no drag, menu, quick-add, add-task, add-column)",
        lambda: (
            v_alpha.get_attribute("data-editable") == "false"
            and page.locator("[data-testid=kanban-card-menu]").count() == 0
            and page.locator(".nbp-quick-add").count() == 0
            and page.locator("[data-testid=kanban-add-task]").count() == 0
            and page.locator("[data-testid=kanban-more]").count() == 0
            and page.locator("#nbp-add-column-form").count() == 0,
            "",
        ),
    )
    before_state = board_state(page)
    resp = drag_card(page, card(page, "k_bravo"), "in_progress")
    check(
        "viewer: dragging does nothing (no request, nothing moves)",
        lambda: (resp is None and board_state(page) == before_state, board_state(page)),
    )
    check(
        "viewer: direct requests for the hidden task are 404 (card, drawer, ?task=)",
        lambda: (
            [get_status(page, f"/plugins/planning/tasks/{IDS['k_echo']}/{p}/") for p in ("card", "drawer")]
            == [404, 404]
            and get_status(page, f"/plugins/planning/tasks/{IDS['k_echo']}/") == 404,
            [get_status(page, f"/plugins/planning/tasks/{IDS['k_echo']}/{p}/") for p in ("card", "drawer")],
        ),
    )
    go(page, BOARD + f"?task={IDS['k_echo']}")
    check(
        "viewer: ?task= for a hidden task shows only the not-visible message, no title",
        lambda: (
            "K Echo" not in body_text(page) and "K Echo" not in page.locator("dialog#nbp-drawer").inner_text(),
            page.locator("dialog#nbp-drawer").inner_text()[:80],
        ),
    )
    # drawer of a visible task: read-only, no hidden names
    go(page, BOARD)
    open_drawer(page, "k_alpha")
    dtext = page.locator("dialog#nbp-drawer").inner_text()
    check(
        "viewer: drawer is read-only and hides invisible assignee, device and team",
        lambda: (
            page.locator("dialog#nbp-drawer .nbp-field-form").count() == 0
            and page.locator(".nbp-description-edit").count() == 0
            and "Hidden Person" not in dtext
            and "e2e-k-sw2" not in dtext
            and "E2E Hidden" not in dtext
            and page.locator("[data-testid=drawer-full-page]").count() == 1,
            dtext[:200],
        ),
    )
    close_drawer(page)
    column_url = f"/plugins/planning/boards/{KB}/kanban/column/{STATUS['to_do']}/?offset=0"
    check(
        "viewer: the column endpoint never returns the hidden card",
        lambda: ("K Echo" not in page.request.get(BASE + column_url).text(), ""),
    )
    check(
        "viewer: filtering by the hidden task's title finds nothing",
        lambda: (go(page, BOARD + "?q=Echo") == 200 and page.locator("[data-testid=kanban-card]").count() == 0, ""),
    )
    ctx.close()

    # constrained editor: only "To do" tasks are editable
    ctx, page = new_context(browser, SESSION, "constrained", viewport=VIEWPORT)
    go(page, BOARD)
    check(
        "constrained: only the To do cards are editable, others locked without a menu",
        lambda: (
            card(page, "k_charlie").get_attribute("data-editable") == "true"
            and card(page, "k_india").get_attribute("data-editable") == "false"
            and card(page, "k_foxtrot").get_attribute("data-editable") == "false"
            and card(page, "k_india").locator("[data-testid=kanban-card-menu]").count() == 0
            and card(page, "k_charlie").locator("[data-testid=kanban-card-menu]").count() == 1,
            "",
        ),
    )
    before_state = board_state(page)
    resp = drag_card(page, card(page, "k_india"), "to_do")
    check(
        "constrained: a locked card cannot be dragged",
        lambda: (resp is None and board_state(page) == before_state, board_state(page)),
    )
    resp = drag_card(page, card(page, "k_charlie"), "in_progress")
    messages_seen = wait_message(page)
    check(
        "constrained: moving out of the editable status is refused, card restored, message shown",
        lambda: (
            resp is not None
            and resp.status == 403
            and board_state(page) == before_state
            and counts(page) == [[2, 2], [5, 5], [2, 2], [1, 1], [0, 0], [1, 1]]
            and bool(messages_seen),
            [resp.status if resp else None, messages_seen, board_state(page)["to_do"]],
        ),
    )
    shot(page, "en-light-refused-move")
    go(page, BOARD)
    check(
        "constrained: the refused move changed nothing on the server",
        lambda: (board_state(page) == before_state, board_state(page)["to_do"]),
    )
    ctx.close()

    # tenant isolation
    ctx, page = new_context(browser, SESSION, "tenant", viewport=VIEWPORT)
    other = f"/plugins/planning/boards/{IDS['other_board']}/kanban/"
    check("tenant: own board loads", lambda: ((s := go(page, other)) == 200, s))
    ttext, thtml = body_text(page), page.content()
    check(
        "tenant: own board shows only its tasks",
        lambda: (
            page.locator("[data-testid=kanban-card]").count() == 2
            and not any(w in ttext + thtml for w in ("K Alpha", "Kanban Large", "Replace PSU")),
            ttext[:120],
        ),
    )
    statuses = [
        get_status(page, BOARD),
        get_status(page, f"/plugins/planning/boards/{KB}/kanban/column/{STATUS['to_do']}/?offset=0"),
        get_status(page, f"/plugins/planning/tasks/{IDS['k_alpha']}/card/"),
        get_status(page, f"/plugins/planning/tasks/{IDS['k_alpha']}/drawer/"),
        get_status(page, f"/plugins/planning/boards/{KB}/"),
    ]
    check("tenant: the other board, its column, cards and drawers are 404", lambda: (statuses == [404] * 5, statuses))
    go(page, other + f"?task={IDS['k_alpha']}")
    check(
        "tenant: ?task= of another board's task shows only the not-visible message, no title",
        lambda: (
            "K Alpha" not in body_text(page) and "K Alpha" not in page.locator("dialog#nbp-drawer").inner_text(),
            page.locator("dialog#nbp-drawer").inner_text()[:80],
        ),
    )
    move = page.request.post(
        BASE + f"/api/plugins/planning/tasks/{IDS['k_alpha']}/move/",
        data={"status": IDS["other_status"]},
        headers={**csrf_headers(page), "Content-Type": "application/json"},
    )
    check("tenant: moving another board's task over the API is 404", lambda: (move.status == 404, move.status))
    ctx.close()

    # ================================================================ filters (admin, URL state)
    ctx, page = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    go(page, BOARD + "?priority=high")
    shown = [t for s in STATUS for t in titles(page, s)]
    check(
        "filter: priority=high in the URL shows 2 cards and 'N of M'",
        lambda: (
            sorted(shown) == ["K Alpha overdue", "K Foxtrot"]
            and re.search(r"2 of 11", page.locator("[data-testid=kanban-count]").inner_text()) is not None,
            [shown, page.locator("[data-testid=kanban-count]").inner_text()],
        ),
    )
    page.reload(wait_until="networkidle")
    shown2 = [t for s in STATUS for t in titles(page, s)]
    check(
        "filter: survives a reload", lambda: ("priority=high" in page.url and sorted(shown2) == sorted(shown), page.url)
    )
    check(
        "filter: counts of the columns follow the filter (To do 1, In progress 1, others 0)",
        lambda: ([c[0] for c in counts(page)] == [0, 1, 1, 0, 0, 0], counts(page)),
    )
    go(page, BOARD)
    page.fill("#id_q", "Foxtrot")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state("networkidle")
    check(
        "filter: search box submits q to the URL",
        lambda: ("q=Foxtrot" in page.url and page.locator("[data-testid=kanban-card]").count() == 1, page.url),
    )
    go(page, BOARD + "?tag=k-net")
    check(
        "filter: tag in the URL",
        lambda: (
            titles(page, "to_do") == ["K Alpha overdue"] and page.locator("[data-testid=kanban-card]").count() == 1,
            "",
        ),
    )
    go(page, BOARD)
    with page.expect_navigation():
        page.locator("[data-testid=kanban-my-tasks]").click()
    page.wait_for_load_state("networkidle")
    mine = sorted(t for s in STATUS for t in titles(page, s))
    check(
        "filter: Assigned to me (URL, two cards)",
        lambda: ("mine=on" in page.url and mine == ["K Alpha overdue", "K Foxtrot"], [page.url, mine]),
    )
    go(page, BOARD + "?state=closed")
    check(
        "filter: completed only",
        lambda: (
            [t for s in STATUS for t in titles(page, s)] == ["K Kilo finished"],
            [t for s in STATUS for t in titles(page, s)],
        ),
    )
    go(page, BOARD + "?state=open")
    check(
        "filter: open excludes the closed column's task",
        lambda: (
            "K Kilo finished" not in [t for s in STATUS for t in titles(page, s)] and counts(page)[5] == [0, 0],
            counts(page),
        ),
    )
    go(page, BOARD + "?state=open&priority=high")
    with page.expect_navigation():
        page.locator("a.btn-outline-danger", has_text="Reset").click()
    page.wait_for_load_state("networkidle")
    check(
        "filter: Reset clears the URL and shows all 11 cards",
        lambda: ("?" not in page.url and page.locator("[data-testid=kanban-card]").count() == 11, page.url),
    )
    ctx.close()

    # ================================================================ moves (admin)
    ctx, page = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    go(page, BOARD)
    log_before = changelog_rows(page, "k_delta")
    go(page, BOARD)
    resp = drag_card(page, card(page, "k_delta"), "in_progress")
    check(
        "drag: card moves to another column (PATCH-free REST move answers 200)",
        lambda: (
            resp is not None and resp.status == 200 and "K Delta plain" in titles(page, "in_progress"),
            resp.status if resp else None,
        ),
    )
    check(
        "drag: counts follow (To do 4, In progress 3)",
        lambda: ([c[0] for c in counts(page)][1:3] == [4, 3], counts(page)),
    )
    go(page, BOARD)
    check(
        "drag: new column and order persist after reload (Delta last in In progress)",
        lambda: (
            titles(page, "in_progress") == ["K Foxtrot", "K Golf", "K Delta plain"]
            and "K Delta plain" not in titles(page, "to_do"),
            board_state(page),
        ),
    )
    check(
        "drag: the move is in the task's change log",
        lambda: (changelog_rows(page, "k_delta") > log_before, [log_before, changelog_rows(page, "k_delta")]),
    )
    go(page, BOARD)
    resp = drag_card(page, card(page, "k_charlie"), "to_do", before=card(page, "k_alpha"))
    check(
        "drag: reorder inside a column (Charlie above Alpha)",
        lambda: (
            resp is not None and resp.status == 200 and titles(page, "to_do")[0] == "K Charlie future",
            titles(page, "to_do"),
        ),
    )
    go(page, BOARD)
    check(
        "drag: reordered column persists after reload",
        lambda: (
            titles(page, "to_do")
            == ["K Charlie future", "K Alpha overdue", "K Bravo due today", "K Echo urgent hidden"],
            titles(page, "to_do"),
        ),
    )
    resp = drag_card(page, card(page, "k_hotel"), "blocked")
    go(page, BOARD)
    check(
        "drag: into an empty column (Blocked) persists",
        lambda: (
            resp is not None
            and resp.status == 200
            and titles(page, "blocked") == ["K Hotel review"]
            and titles(page, "review") == [],
            board_state(page),
        ),
    )

    # keyboard alternative
    go(page, BOARD)
    r1 = menu_move(page, "k_hotel", status="Review")
    check(
        "keyboard: Move to menu (Enter) moves the card back and keeps focus inside the card",
        lambda: (
            r1.status == 200
            and titles(page, "review") == ["K Hotel review"]
            and page.evaluate('!!document.activeElement.closest("[data-testid=kanban-card]")'),
            [r1.status, page.evaluate("document.activeElement.className")],
        ),
    )
    r2 = menu_move(page, "k_delta", direction="up")
    r3 = menu_move(page, "k_foxtrot", direction="down")
    go(page, BOARD)
    check(
        "keyboard: Move up / Move down persist (Delta, Foxtrot, Golf)",
        lambda: (
            r2.status == 200
            and r3.status == 200
            and titles(page, "in_progress") == ["K Delta plain", "K Foxtrot", "K Golf"],
            titles(page, "in_progress"),
        ),
    )

    # stale card: another session changed the task meanwhile -> conflict, card restored
    go(page, BOARD)
    ctx_b, page_b = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    go(page_b, BOARD)
    status_b = post_field(page_b, "k_golf", "priority", {"priority": "urgent"})
    before_state = board_state(page)
    resp = drag_card(page, card(page, "k_golf"), "review")
    seen = wait_message(page)
    check(
        "conflict: a card changed in another session is refused (409/412), restored, with a message",
        lambda: (
            status_b == 200
            and resp is not None
            and resp.status in (409, 412)
            and board_state(page) == before_state
            and bool(seen),
            [status_b, resp.status if resp else None, seen],
        ),
    )
    ctx_b.close()
    go(page, BOARD)
    check(
        "conflict: nothing moved on the server",
        lambda: (board_state(page) == before_state, board_state(page)["review"]),
    )

    # ================================================================ quick-add (admin)
    go(page, BOARD)
    column(page, "review").locator(".nbp-quick-add-footer").click()  # the input opens on demand
    box = column(page, "review").locator(".nbp-quick-add input[name=title]")
    box.fill("K Quick one")
    page.keyboard.press("Enter")
    page.wait_for_selector("[data-testid=kanban-card][data-title='K Quick one']")
    box.fill("K Quick two")
    page.keyboard.press("Enter")
    page.wait_for_selector("[data-testid=kanban-card][data-title='K Quick two']")
    check(
        "quick-add: Enter adds each card at the bottom, input cleared, count updated",
        lambda: (
            titles(page, "review")[-2:] == ["K Quick one", "K Quick two"]
            and box.input_value() == ""
            and counts(page)[3] == [3, 3],
            titles(page, "review"),
        ),
    )
    long_title = "x" * 300
    box.evaluate("(el, v) => { el.value = v; }", long_title)  # bypasses maxlength like a crafted request
    page.keyboard.press("Enter")
    wait_js(
        page,
        "s => { const e = document.querySelector(`.nbp-column[data-status='${s}'] .nbp-quick-add-error`);"
        " return !!(e && e.textContent.trim()); }",
        arg=str(STATUS["review"]),
    )
    err = column(page, "review").locator(".nbp-quick-add-error").inner_text()
    check(
        "quick-add: a validation error keeps the typed text and shows the reason; nothing added",
        lambda: (box.input_value() == long_title and bool(err.strip()) and counts(page)[3] == [3, 3], err),
    )
    box.fill("")
    box.fill("<img src=x onerror=window.__xss=1>")
    page.keyboard.press("Enter")
    page.wait_for_selector("[data-testid=kanban-card][data-title='<img src=x onerror=window.__xss=1>']")
    go(page, BOARD)
    check(
        "quick-add: all three persisted in order (the markup one is only text)",
        lambda: (
            titles(page, "review")[-3:] == ["K Quick one", "K Quick two", "<img src=x onerror=window.__xss=1>"],
            titles(page, "review"),
        ),
    )

    # ================================================================ XSS
    check(
        "xss: markup in a title renders as text on the card and nothing runs",
        lambda: (
            card(page, "k_xss").locator(".nbp-card-title").inner_text() == XSS_TITLE
            and card(page, "k_xss").locator(".nbp-card-title b, .nbp-card-title img, .nbp-card-title script").count()
            == 0
            and page.evaluate("window.__xss === undefined")
            and not dialogs,
            [card(page, "k_xss").locator(".nbp-card-title").inner_text(), dialogs],
        ),
    )
    open_drawer(page, "k_xss")
    check(
        "xss: the drawer shows the same title as text",
        lambda: (
            page.locator("[data-testid=drawer-title]").input_value() == XSS_TITLE
            and page.locator("dialog#nbp-drawer .nbp-drawer-inner b, dialog#nbp-drawer .nbp-drawer-inner img").count()
            == 0
            and page.evaluate("window.__xss === undefined")
            and not dialogs,
            dialogs,
        ),
    )
    close_drawer(page)

    # ================================================================ drawer (admin)
    go(page, BOARD)
    opener = card(page, "k_alpha").locator(".nbp-card-title")
    opener.click()
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner")
    wait_js(page, DRAWER_READY)
    shot(page, "en-light-drawer")
    check(
        "drawer: opens from a card, focus moves inside, title field has the task title",
        lambda: (
            drawer_open(page)
            and focus_in_drawer(page)
            and page.locator("[data-testid=drawer-title]").input_value() == "K Alpha overdue"
            and page.locator("[data-testid=drawer-full-page]")
            .get_attribute("href")
            .endswith(f"/tasks/{IDS['k_alpha']}/"),
            page.url,
        ),
    )
    page.keyboard.press("Escape")
    wait_js(page, "() => !document.getElementById('nbp-drawer').open && !!document.activeElement.dataset.nbpOpen")
    check(
        "drawer: Escape closes it and focus returns to the card's title link",
        lambda: (
            not drawer_open(page) and page.evaluate("document.activeElement.dataset.nbpOpen") == str(IDS["k_alpha"]),
            page.evaluate("document.activeElement.outerHTML.slice(0, 120)"),
        ),
    )
    go(page, BOARD + f"?task={IDS['k_alpha']}")
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
    check(
        "drawer: ?task=<id> opens it on load",
        lambda: (
            drawer_open(page) and page.locator("[data-testid=drawer-title]").input_value() == "K Alpha overdue",
            page.url,
        ),
    )
    title = page.locator("[data-testid=drawer-title]")
    title.fill("K Alpha renamed")
    page.keyboard.press("Enter")
    wf(
        page,
        f'document.querySelector("[data-testid=kanban-card]'
        f"[data-pk='{IDS['k_alpha']}']\").dataset.title === 'K Alpha renamed'",
    )
    check(
        "drawer: title edit with Enter saves and the board card updates (no reload)",
        lambda: (card(page, "k_alpha").locator(".nbp-card-title").inner_text() == "K Alpha renamed", ""),
    )
    title = page.locator("[data-testid=drawer-title]")
    title.click()
    title.fill("discard me")
    page.keyboard.press("Escape")
    check(
        "drawer: Escape in the title reverts it and keeps the drawer open",
        lambda: (title.input_value() == "K Alpha renamed" and drawer_open(page), title.input_value()),
    )
    page.locator("#nbp-drawer-priority").select_option(label="Low")
    ok = wf(
        page,
        f'document.querySelector("[data-testid=kanban-card]'
        f"[data-pk='{IDS['k_alpha']}'] .nbp-priority\").dataset.priority === 'low'",
    )
    check("drawer: priority autosaves and the card badge updates (no reload)", lambda: (ok, "low"))
    wait_js(page, DRAWER_IDLE)  # the drawer has re-rendered after the previous autosave
    page.locator("#nbp-drawer-status").select_option(label="Review")
    ok = wf(
        page,
        f'document.querySelector("[data-testid=kanban-card]'
        f"[data-pk='{IDS['k_alpha']}']\").parentElement.dataset.status === '{STATUS['review']}'",
        timeout=5000,
    )
    check(
        "drawer: status autosave moves the card to that column on the board (no reload)",
        lambda: (ok and "K Alpha renamed" in titles(page, "review"), [titles(page, "to_do"), titles(page, "review")]),
    )
    future = (dt.date.fromisoformat(IDS["today"]) + __import__("datetime").timedelta(days=9)).isoformat()
    page.locator("#nbp-drawer-due_date").fill(future)
    ok = wf(
        page,
        f"!document.querySelector(\"[data-testid=kanban-card][data-pk='{IDS['k_alpha']}']\").classList.contains('nbp-overdue')",
    )
    check("drawer: due date autosaves (card no longer overdue, no reload)", lambda: (ok, future))
    early = (dt.date.fromisoformat(IDS["today"]) - __import__("datetime").timedelta(days=30)).isoformat()
    page.locator("#nbp-drawer-due_date").fill(early)
    wait_js(
        page,
        "() => [...document.querySelectorAll('dialog#nbp-drawer .invalid-feedback')].some(e => e.offsetParent)",
    )
    errors = page.locator("dialog#nbp-drawer .invalid-feedback:visible").all_inner_texts()
    check(
        "drawer: due before start shows a validation error and the drawer stays open",
        lambda: (bool(errors) and drawer_open(page), errors),
    )
    shot(page, "en-light-drawer-validation")
    close_drawer(page)
    go(page, BOARD)
    check(
        "drawer: saved values persist after reload; the invalid date was not saved",
        lambda: (
            "K Alpha renamed" in titles(page, "review")
            and card(page, "k_alpha").locator(".nbp-priority").get_attribute("data-priority") == "low"
            and "nbp-overdue" not in card(page, "k_alpha").get_attribute("class"),
            titles(page, "review"),
        ),
    )
    # unsaved description + Escape
    open_drawer(page, "k_alpha")
    page.locator(".nbp-description-edit").click()
    page.locator("#nbp-drawer-description").fill("unsaved text")
    page.keyboard.press("Escape")
    wait_js(page, "() => document.getElementById('nbp-drawer-confirm').open")
    confirm_open = page.evaluate("document.getElementById('nbp-drawer-confirm').open")
    shot(page, "en-light-drawer-unsaved")
    check(
        "drawer: Escape with an unsaved description asks to confirm",
        lambda: (confirm_open and drawer_open(page), confirm_open),
    )
    page.locator("#nbp-drawer-confirm-keep").click()
    wait_js(page, "() => !document.getElementById('nbp-drawer-confirm').open")
    check(
        "drawer: Keep editing leaves the drawer open with the text",
        lambda: (
            drawer_open(page)
            and not page.evaluate("document.getElementById('nbp-drawer-confirm').open")
            and page.locator("#nbp-drawer-description").input_value() == "unsaved text",
            "",
        ),
    )
    page.keyboard.press("Escape")
    page.locator("#nbp-drawer-confirm-discard").wait_for(state="visible")
    page.locator("#nbp-drawer-confirm-discard").click()
    wait_js(page, "() => !document.getElementById('nbp-drawer').open")
    open_drawer(page, "k_alpha")
    check(
        "drawer: Discard closes it and the description is unchanged",
        lambda: (
            "unsaved" not in page.locator("dialog#nbp-drawer").inner_text()
            and "Alpha" in page.locator("dialog#nbp-drawer").inner_text(),
            "",
        ),
    )
    close_drawer(page)

    # conflict inside the drawer
    go(page, BOARD)
    open_drawer(page, "k_bravo")
    ctx_b, page_b = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    go(page_b, BOARD)
    post_field(page_b, "k_bravo", "priority", {"priority": "urgent"})
    ctx_b.close()
    page.locator("#nbp-drawer-priority").select_option(label="Low")
    seen = wait_message(page)
    check(
        "drawer: editing a task changed elsewhere shows the conflict message and the current value",
        lambda: (
            bool(seen) and page.locator("#nbp-drawer-priority").input_value() == "urgent",
            [seen, page.locator("#nbp-drawer-priority").input_value()],
        ),
    )
    shot(page, "en-light-drawer-conflict")
    close_drawer(page)
    ctx.close()

    # permission revoked mid-session
    ctx, page = new_context(browser, SESSION, "revoked", viewport=VIEWPORT)
    go(page, BOARD)
    open_drawer(page, "k_golf")
    before_priority = page.locator("#nbp-drawer-priority").input_value()
    shell(
        "from users.models import ObjectPermission\n"
        f"ObjectPermission.objects.get(pk={IDS['revoked_perm']}).users.clear()\n"
    )
    page.locator("#nbp-drawer-priority").select_option(label="Low")
    seen = wait_message(page)
    check(
        "permission revoked: saving in the open drawer is refused with a message",
        lambda: (bool(seen), seen),
    )
    shot(page, "en-light-drawer-revoked")
    close_drawer(page)
    go(page, BOARD)
    check(
        "permission revoked: nothing changed and the board is now read-only for that user",
        lambda: (
            card(page, "k_golf").get_attribute("data-editable") == "false"
            and card(page, "k_golf").locator(".nbp-priority").get_attribute("data-priority") != "low",
            [before_priority, card(page, "k_golf").get_attribute("data-editable")],
        ),
    )
    move = page.request.post(
        BASE + f"/api/plugins/planning/tasks/{IDS['k_golf']}/move/",
        data={"status": STATUS["review"]},
        headers={**csrf_headers(page), "Content-Type": "application/json"},
    )
    check("permission revoked: a move over the API is 403", lambda: (move.status == 403, move.status))
    ctx.close()

    # constrained user drawer: editable only for To do cards
    ctx, page = new_context(browser, SESSION, "constrained", viewport=VIEWPORT)
    go(page, BOARD)
    open_drawer(page, "k_india")
    locked = page.locator("dialog#nbp-drawer .nbp-field-form").count()
    close_drawer(page)
    open_drawer(page, "k_charlie")
    editable = page.locator("dialog#nbp-drawer .nbp-field-form").count()
    close_drawer(page)
    check(
        "constrained: drawer has no controls on a locked card, controls on an editable one",
        lambda: (locked == 0 and editable > 0, [locked, editable]),
    )
    ctx.close()

    # ================================================================ large board
    ctx, page = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    large = f"/plugins/planning/boards/{IDS['large_board']}/kanban/"
    started = time.time()
    status = go(page, large)
    elapsed = time.time() - started
    rendered = page.locator("[data-testid=kanban-card]").count()
    todo = page.locator(f"[data-testid=kanban-column][data-status='{IDS['large_todo']}']")
    check(
        f"large: 253 tasks load in under 10 s ({elapsed:.1f} s) and render at most {PAGE_SIZE} per column",
        lambda: (
            status == 200
            and elapsed < 10
            and all(c[1] <= PAGE_SIZE for c in counts(page))
            and todo.locator(".nbp-card").count() == PAGE_SIZE
            and rendered == PAGE_SIZE + 3,
            [status, round(elapsed, 1), counts(page)],
        ),
    )
    check(
        "large: the column still counts all 250 and offers Show more",
        lambda: (
            todo.locator(".nbp-column-count").get_attribute("data-count") == "250"
            and todo.locator("[data-testid=kanban-show-more]").count() == 1,
            "",
        ),
    )
    shot(page, "en-light-board-large")
    more = todo.locator("[data-testid=kanban-show-more]")
    more.scroll_into_view_if_needed()
    more.click()
    wf(
        page,
        f"document.querySelectorAll('"
        f'.nbp-column-cards[data-status="{IDS["large_todo"]}"] > .nbp-card\').length === 200',
    )
    more = todo.locator("[data-testid=kanban-show-more]")
    check("large: Show more loads the next page (200)", lambda: (more.count() == 1, ""))
    more.click()
    wf(
        page,
        f"document.querySelectorAll('"
        f'.nbp-column-cards[data-status="{IDS["large_todo"]}"] > .nbp-card\').length === 250',
    )
    all_titles = page.eval_on_selector_all(
        f".nbp-column-cards[data-status='{IDS['large_todo']}'] > .nbp-card", "e => e.map(x => x.dataset.title)"
    )
    check(
        "large: the last page completes the column in order without duplicates; button gone",
        lambda: (
            len(set(all_titles)) == 250
            and all_titles == sorted(all_titles)
            and todo.locator("[data-testid=kanban-show-more]").count() == 0,
            len(all_titles),
        ),
    )
    ctx.close()

    # ================================================================ calendar round trip
    today = IDS["today"]
    ctx, page = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    cal = f"/plugins/planning/calendar/?board_id={KB}&status_id={STATUS['to_do']}&date={today}"
    check("calendar: board filter page loads", lambda: ((s := go(page, cal)) == 200, s))
    page.wait_for_selector(".fc-event", timeout=10000)
    link = page.locator("[data-testid=calendar-board]")
    check(
        "calendar: Board button points to the kanban board with the status filter",
        lambda: (
            link.count() == 1
            and f"/boards/{KB}/kanban/" in link.get_attribute("href")
            and f"status_id={STATUS['to_do']}" in link.get_attribute("href"),
            link.get_attribute("href") if link.count() else None,
        ),
    )
    event = page.locator(".fc-event", has_text="K Bravo due today").first
    event.click()
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
    wait_js(page, DRAWER_READY)
    shot(page, "en-light-calendar-drawer")
    check(
        "calendar: clicking a task event opens the drawer",
        lambda: (
            drawer_open(page)
            and focus_in_drawer(page)
            and page.locator("[data-testid=drawer-title]").input_value() == "K Bravo due today",
            "",
        ),
    )
    full = page.locator("[data-testid=drawer-full-page]").get_attribute("href")
    close_drawer(page)
    check(
        "calendar: the full task page still works",
        lambda: (
            go(page, full) == 200 and "K Bravo due today" in page.locator("h1.page-title").first.inner_text(),
            full,
        ),
    )
    go(page, cal)
    with page.expect_navigation():
        page.locator("[data-testid=calendar-board]").click()
    page.wait_for_load_state("networkidle")
    kanban_ok = f"/boards/{KB}/kanban/" in page.url and f"status_id={STATUS['to_do']}" in page.url
    cal_link = page.locator("[data-testid=kanban-calendar]")
    href = cal_link.get_attribute("href")
    check(
        "kanban: Calendar button keeps board and filter; round trip lands on the calendar",
        lambda: (kanban_ok and f"board_id={KB}" in href and f"status_id={STATUS['to_do']}" in href, [page.url, href]),
    )
    with page.expect_navigation():
        cal_link.click()
    page.wait_for_load_state("networkidle")
    check(
        "calendar: back from the board, board and filter preserved",
        lambda: (
            "/calendar/" in page.url and f"board_id={KB}" in page.url and f"status_id={STATUS['to_do']}" in page.url,
            page.url,
        ),
    )
    ctx.close()

    # ================================================================ Planning > Kanban (the way into the boards)
    ctx, page = new_context(browser, SESSION, "admin", viewport=VIEWPORT)
    go(page, "/")
    planning = page.locator("button.nav-link.dropdown-toggle", has_text="Planning").first
    planning.click()
    kanban_item = planning.locator("xpath=..").locator("a.flex-fill", has_text="Kanban")
    kanban_item.first.wait_for(state="visible")
    check("kanban nav: Planning > Kanban is in the menu", lambda: (kanban_item.count() == 1, kanban_item.count()))
    go(page, "/plugins/planning/kanban/?choose=1", wait="[data-testid=kanban-index]")
    shot(page, "en-light-kanban-index")
    board_links = page.locator("[data-testid=kanban-index-board] a")
    names = board_links.all_inner_texts()
    check("kanban nav: the chooser lists the boards", lambda: ("Kanban" in names and len(names) >= 3, names))
    link = page.locator("[data-testid=kanban-index-board] a", has_text="Kanban").filter(has_text=re.compile("^Kanban$"))
    link.first.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("[data-testid=kanban]")
    check("kanban nav: a board opens its kanban view from the keyboard", lambda: (BOARD in page.url, page.url))
    go(page, "/plugins/planning/kanban/", wait="[data-testid=kanban]")
    check("kanban nav: the last board reopens", lambda: (BOARD in page.url, page.url))
    page.locator("[data-testid=kanban-switch-board]").click()
    page.wait_for_selector("[data-testid=kanban-index]")
    check("kanban nav: Switch board returns to the chooser", lambda: ("choose=1" in page.url, page.url))
    ctx.close()
    ctx, page = new_context(browser, SESSION, "admin", "tr", "dark", viewport=(390, 844))
    go(page, "/plugins/planning/kanban/?choose=1", wait="[data-testid=kanban-index]")
    shot(page, "tr-dark-mobile-kanban-index")
    intro = page.locator("[data-testid=kanban-index] p").first.inner_text().strip()
    check(
        "kanban nav: [tr/dark/mobile] chooser translated, themed, no horizontal scroll",
        lambda: (
            intro == "Kanban görünümünü açmak için bir pano seçin."
            and page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == "dark"
            and page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2"),
            intro,
        ),
    )
    ctx.close()
    ctx, page = new_context(browser, SESSION, "constrained", viewport=VIEWPORT)
    go(page, "/plugins/planning/kanban/", wait="[data-testid=kanban]")
    check("kanban nav: [constrained] the only visible board opens directly", lambda: (BOARD in page.url, page.url))
    go(page, "/plugins/planning/kanban/?choose=1", wait="[data-testid=kanban-index]")
    names = page.locator("[data-testid=kanban-index-board] a").all_inner_texts()
    check(
        "kanban nav: [constrained] the chooser names only the visible board",
        lambda: (names == ["Kanban"] and "Kanban Other" not in page.content(), names),
    )
    ctx.close()

    # ================================================================ languages and themes
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx, page = new_context(browser, SESSION, "admin", language, theme, viewport=VIEWPORT)
            go(page, BOARD)
            shot(page, f"{language}-{theme}-board")
            check(
                f"[{language}/{theme}] board renders in the chosen theme with its columns",
                lambda theme=theme: (
                    page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme
                    and page.locator("[data-testid=kanban-column]").count() == 6
                    and page.evaluate(
                        "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2"
                    ),
                    [
                        page.evaluate("document.documentElement.scrollWidth"),
                        page.evaluate("document.documentElement.clientWidth"),
                    ],
                ),
            )
            open_drawer(page, "k_bravo")
            shot(page, f"{language}-{theme}-drawer")
            tr_text = page.locator("dialog#nbp-drawer").inner_text()
            check(
                f"[{language}/{theme}] drawer opens with its fields",
                lambda: (
                    drawer_open(page)
                    and "K Bravo due today" in page.locator("[data-testid=drawer-title]").input_value(),
                    tr_text[:120],
                ),
            )
            close_drawer(page)
            if language == "tr":
                calendar_label = page.locator("[data-testid=kanban-calendar]").inner_text().strip()
                untranslated = [
                    s
                    for s in ("Nothing here yet.", "Add task", "Apply", "Open full page", "Move to")
                    if s in page.content() or s in tr_text
                ]
                check(f"[tr/{theme}] Calendar button translated", lambda: (calendar_label == "Takvim", calendar_label))
                check(
                    f"[tr/{theme}] board and drawer strings translated (no English left from the M3 set)",
                    lambda: (not untranslated, untranslated),
                )
            go(page, f"/plugins/planning/calendar/?board_id={KB}&date={today}")
            page.wait_for_selector(".fc-event", timeout=10000)
            page.locator(".fc-event", has_text="K Bravo due today").first.click()
            page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
            wait_js(page, DRAWER_READY)
            shot(page, f"{language}-{theme}-calendar-drawer")
            check(f"[{language}/{theme}] calendar with the drawer open", lambda: (drawer_open(page), ""))
            ctx.close()
    browser.close()

record("xss: no dialog fired during the whole run", not dialogs, dialogs)
finish("m3", expected_console=("Failed to load resource",))
