"""
M1 acceptance in a real browser against the isolated server (tests/e2e/README.md).

Write flows (create, edit, validate, link, reference, bulk edit, import, delete), D1-D4, English and Turkish, light
and dark themes, and a constrained user. Synthetic data only; e2e_common.guard() refuses any other server.
"""

import contextlib
import re
from datetime import date, timedelta

from e2e_common import (
    BASE,
    finish,
    guard,
    h1,
    htmx_idle,
    launch,
    new_context,
    output_dir,
    pick,
    record,
    seed,
    sessions,
    submit,
    wait_js,
)
from playwright.sync_api import sync_playwright

guard()
seed()  # also removes what earlier runs created
SESSION = sessions()
OUT = output_dir("m1")
TODAY = date.today()


def go(page, path, name=None):
    resp = page.goto(BASE + path, wait_until="networkidle")
    if name:
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    return resp.status if resp else None


def appear(page, selector, timeout=8000):
    """Wait until ``selector`` is visible; a timeout is left to the following check to report."""
    with contextlib.suppress(Exception):
        page.locator(selector).first.wait_for(state="visible", timeout=timeout)


def menu_open(toggle):
    """Wait until a navigation dropdown opened by ``toggle`` is shown."""
    toggle.locator("xpath=..").locator(".dropdown-menu.show").first.wait_for(state="visible", timeout=5000)


def theme_ok(page, theme):
    return page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme


with sync_playwright() as p:
    browser = launch(p)

    # ------------------------------------------------------------------ admin, English, light: write flows
    ctx, page = new_context(browser, SESSION, "admin", "en", "light", viewport=(1440, 900))

    go(page, "/plugins/planning/boards/add/", "en-light-board-add")
    record(
        "D3 no Help button on board add",
        page.locator("text=View model documentation").count() == 0 and page.locator("a:has-text('Help')").count() == 0,
    )
    page.fill("#id_name", "E2E Board")
    page.fill("#id_slug", "e2e-board")
    submit(page)
    record("create board via form", "/plugins/planning/boards/" in page.url and h1(page) == "E2E Board", page.url)
    board_url = page.url
    page.screenshot(path=str(OUT / "en-light-board-detail.png"), full_page=True)
    go(
        page,
        "/plugins/planning/statuses/?board_id=" + re.search(r"/boards/(\d+)/", board_url).group(1),
        "en-light-board-statuses",
    )
    seeded = [t.strip() for t in page.locator("table tbody tr td:nth-child(3)").all_inner_texts()]
    record("statuses seeded on new board", seeded == ["Backlog", "To do", "In progress", "Done"], seeded)

    # D1: description on add form, persisted, shown on detail and edit
    go(page, "/plugins/planning/tasks/add/")
    record("D1 description field on task add", page.locator("textarea#id_description").count() == 1)
    pick(page, "board", "E2E", "E2E Board")
    page.fill("#id_title", "E2E task one")
    pick(page, "status", "To", "To do")
    page.fill("#id_description", "Check **optics** on uplink")
    page.screenshot(path=str(OUT / "en-light-task-add-filled.png"), full_page=True)
    submit(page)
    record(
        "create task with description",
        page.url.rstrip("/").split("/")[-1].isdigit() and h1(page) == "E2E task one",
        page.url,
    )
    task_url = page.url
    task_id = task_url.rstrip("/").split("/")[-1]
    record("D1 description rendered on detail", page.locator("strong", has_text="optics").count() >= 1)
    page.screenshot(path=str(OUT / "en-light-task-detail.png"), full_page=True)
    go(page, f"/plugins/planning/tasks/{task_id}/edit/", "en-light-task-edit")
    record("D1 description preserved on edit", page.input_value("#id_description") == "Check **optics** on uplink")
    record("D3 no Help button on task edit", page.locator("a:has-text('Help')").count() == 0)
    page.fill("#id_description", "")
    submit(page)
    go(page, f"/plugins/planning/tasks/{task_id}/edit/")
    record("D1 description cleared on edit", page.input_value("#id_description") == "")

    # Server-side validation: due date before start date
    page.fill("#id_start_date", (TODAY + timedelta(days=5)).isoformat())
    page.fill("#id_due_date", (TODAY + timedelta(days=1)).isoformat())
    submit(page)
    record(
        "validation message (due before start)",
        page.locator("text=The due date cannot be earlier than the start date.").count() >= 1,
        page.url,
    )
    page.screenshot(path=str(OUT / "en-light-task-validation.png"), full_page=True)

    # Linked object (D2 titles + linking flow)
    go(page, "/plugins/planning/task-objects/add/", "en-light-link-add")
    record("D2 add linked object title", h1(page) == "Add a new linked object", h1(page))
    pick(page, "task", "E2E task", "E2E task one")
    page.screenshot(path=str(OUT / "en-light-link-before-type.png"), full_page=True)
    pick(page, "object_type", "Device", "DCIM > Device")  # M2: one type, then one or more objects
    page.wait_for_load_state("networkidle")
    htmx_idle(page)  # the HTMX swap re-renders the objects field for the chosen type
    page.locator("#id_objects").locator("xpath=following-sibling::div[contains(@class,'ts-wrapper')]").wait_for()
    pick(page, "objects", "e2e-sw", "e2e-sw1")
    submit(page)
    record(
        "link device to task",
        "/plugins/planning/tasks/" in page.url and page.locator("text=e2e-sw1").count() >= 1,
        page.url,
    )
    link_detail = page.locator("a[href*='/task-objects/']").first.get_attribute("href")
    go(page, link_detail, "en-light-link-detail")
    record("D2 linked object detail breadcrumb/title", page.locator("text=Linked Objects").count() >= 1)

    # Reference
    go(page, "/plugins/planning/task-references/add/", "en-light-ref-add")
    record("D2 add reference title", h1(page) == "Add a new reference", h1(page))
    pick(page, "task", "E2E task", "E2E task one")
    page.select_option("#id_scheme", "ticket") if page.locator("select#id_scheme:visible").count() else pick(
        page, "scheme", "Tick", "Ticket"
    )
    page.fill("#id_identifier", "INC-4242")
    submit(page)
    record("add reference", page.locator("text=INC-4242").count() >= 1, page.url)

    # Task detail: relationships and related counts
    go(page, f"/plugins/planning/tasks/{task_id}/", "en-light-task-detail-related")
    appear(page, "text=e2e-sw1")
    appear(page, "text=INC-4242")
    record("task detail shows linked device", page.locator("text=e2e-sw1").count() >= 1)
    record("task detail shows reference", page.locator("text=INC-4242").count() >= 1)
    page.screenshot(path=str(OUT / "en-light-task-detail-related.png"), full_page=True)

    # Board detail: related counts
    go(page, board_url.replace(BASE, ""), "en-light-board-detail-related")
    record("board detail renders", h1(page) == "E2E Board")

    # Bulk edit: priority -> urgent for the E2E board's tasks
    board_id = re.search(r"/boards/(\d+)/", board_url).group(1)
    go(page, f"/plugins/planning/tasks/?board_id={board_id}")
    page.locator("input[name=pk]").first.check()
    page.locator("button:has-text('Edit Selected')").first.click()
    page.wait_for_load_state("networkidle")
    page.screenshot(path=str(OUT / "en-light-task-bulk-edit.png"), full_page=True)
    page.select_option("#id_priority", "urgent") if page.locator("select#id_priority").count() else None
    page.locator("button[name=_apply]").first.click()
    page.wait_for_load_state("networkidle")
    go(page, f"/plugins/planning/tasks/{task_id}/")
    record("bulk edit priority", page.locator("text=Urgent").count() >= 1, page.url)

    # Bulk import statuses (CSV)
    go(page, "/plugins/planning/statuses/import/")
    slug = page.request.get(f"{BASE}/api/plugins/planning/boards/{board_id}/").json()["slug"]
    page.fill("textarea#id_data", f"board,name,group,color,weight\n{slug},Blocked,started,ef4444,350")
    page.locator("#id_data").locator("xpath=ancestor::form").locator("button[type=submit]").first.click()
    page.wait_for_load_state("networkidle")
    page.screenshot(path=str(OUT / "en-light-status-import.png"), full_page=True)
    record(
        "bulk import status",
        "/import/" not in page.url and page.locator("table td", has_text="Blocked").count() >= 1,
        f"{page.url} slug={slug}",
    )

    # Delete confirmation and delete of the reference
    go(page, "/plugins/planning/task-references/?q=INC-4242")
    ref_href = page.locator("table a", has_text="INC-4242").first.get_attribute("href")
    go(page, ref_href.rstrip("/") + "/delete/", "en-light-ref-delete")
    record("D2 delete confirmation names 'reference'", page.locator("text=reference").count() >= 1)
    page.locator("button[type=submit]:has-text('Delete')").first.click()
    page.wait_for_load_state("networkidle")
    go(page, "/plugins/planning/task-references/?q=INC-4242")
    record("delete reference", page.locator("table a", has_text="INC-4242").count() == 0)

    # Bulk delete the imported status
    go(page, f"/plugins/planning/statuses/?board_id={board_id}&q=Blocked")
    page.locator("input[name=pk]").first.check()
    page.locator("button:has-text('Delete Selected')").first.click()
    page.wait_for_load_state("networkidle")
    page.locator("button[name=_confirm]").first.click()
    page.wait_for_load_state("networkidle")
    go(page, f"/plugins/planning/statuses/?board_id={board_id}&q=Blocked")
    record("bulk delete status", page.locator("table tbody a", has_text="Blocked").count() == 0)

    # Changelog shows the writes
    go(page, f"/plugins/planning/tasks/{task_id}/changelog/", "en-light-task-changelog")
    record("change log records task edits", page.locator("table tbody tr").count() >= 2)
    ctx.close()

    # ------------------------------------------------------------------ admin, page tour in en/tr x light/dark
    TOUR = [
        ("home", "/"),
        ("tasks", "/plugins/planning/tasks/"),
        ("boards", "/plugins/planning/boards/"),
        ("statuses", "/plugins/planning/statuses/"),
        ("milestones", "/plugins/planning/milestones/"),
        ("links", "/plugins/planning/task-objects/"),
        ("refs", "/plugins/planning/task-references/"),
        ("task-add", "/plugins/planning/tasks/add/"),
        ("status-add", "/plugins/planning/statuses/add/"),
        ("task-detail", f"/plugins/planning/tasks/{task_id}/"),
        ("board-detail", f"/plugins/planning/boards/{board_id}/"),
        ("task-import", "/plugins/planning/tasks/import/"),
    ]
    EXPECT = {
        "en": {
            "tasks": "Tasks",
            "boards": "Boards",
            "statuses": "Task Statuses",
            "milestones": "Milestones",
            "links": "Linked Objects",
            "refs": "References",
            "task-add": "Add a new task",
        },
        "tr": {
            "tasks": "Görevler",
            "boards": "Panolar",
            "statuses": "Görev Durumları",
            "milestones": "Kilometre Taşları",
            "links": "Bağlı Nesneler",
            "refs": "Referanslar",
            "task-add": "görev",
        },
    }
    NAV = {
        "en": [
            "My work",
            "Tasks",
            "Calendar",
            "Kanban",
            "Boards",
            "Milestones",
            "Planned changes",
            "Maintenance Windows",
            "Impacts",
            "Statuses",
            "Linked Objects",
            "References",
            "Calendar feeds",
        ],
        "tr": [
            "İşlerim",
            "Görevler",
            "Takvim",
            "Kanban",
            "Panolar",
            "Kilometre Taşları",
            "Planlı değişiklikler",
            "Bakım Pencereleri",
            "Etkiler",
            "Durumlar",
            "Bağlı Nesneler",
            "Referanslar",
            "Takvim akışları",
        ],
    }
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx, page = new_context(browser, SESSION, "admin", language, theme, viewport=(1440, 900))
            for name, path in TOUR:
                status = go(page, path, f"tour-{language}-{theme}-{name}")
                overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                ok = status == 200 and theme_ok(page, theme) and overflow <= 1
                title = h1(page) if page.locator("h1.page-title").count() else ""
                if name in EXPECT[language]:
                    ok = ok and EXPECT[language][name] in title
                record(f"tour {language}/{theme} {name}", ok, f"HTTP {status}, h1={title!r}, overflow={overflow}")
            go(page, "/")
            menu = page.locator(
                "button.nav-link.dropdown-toggle", has_text="Planlama" if language == "tr" else "Planning"
            )
            menu.first.click()
            menu_open(menu.first)
            items = [t.strip() for t in menu.first.locator("xpath=..").locator("a.flex-fill").all_inner_texts()]
            page.screenshot(path=str(OUT / f"tour-{language}-{theme}-nav.png"))
            record(f"nav labels {language}/{theme}", items == NAV[language], items)
            if language == "tr" and theme == "light":
                go(page, f"/plugins/planning/tasks/{task_id}/edit/")
                page.fill("#id_start_date", (TODAY + timedelta(days=5)).isoformat())
                page.fill("#id_due_date", (TODAY + timedelta(days=1)).isoformat())
                submit(page)
                record(
                    "tr validation message",
                    page.locator("text=Bitiş tarihi başlangıç tarihinden önce olamaz.").count() >= 1,
                )
                page.screenshot(path=str(OUT / "tr-light-task-validation.png"), full_page=True)
                go(page, "/plugins/planning/tasks/")
                page.locator("button[data-bs-target='#filters-form'], a[href='#filters-form']").first.click()
                appear(page, "#filters-form")
                wait_js(page, "!document.querySelector('#filters-form.fade:not(.show), .collapsing')")
                page.screenshot(path=str(OUT / "tr-light-task-filters.png"), full_page=True)
                record("tr filter labels", page.locator("#filters-form", has_text="Bitiş tarihi var").count() == 1)
            ctx.close()

    # ------------------------------------------------------------------ constrained user
    ctx, page = new_context(browser, SESSION, "limited", "en", "light", viewport=(1440, 900))
    go(page, "/plugins/planning/boards/", "limited-boards")
    names = [
        t.strip()
        for t in page.locator(
            "table tbody tr td a[href*='/plugins/planning/boards/']:not([href*='/changelog/'])"
        ).all_inner_texts()
    ]
    record("limited: only permitted board listed", names == ["Ops"], names)
    go(page, "/plugins/planning/tasks/", "limited-tasks")
    record("limited: hidden task not listed", page.locator("text=Hidden task").count() == 0)
    secret = go(page, "/plugins/planning/boards/?q=Secret")
    status = go(page, "/plugins/planning/boards/add/")
    record("limited: add board denied", status == 403, status)
    go(page, "/plugins/planning/tasks/?q=Replace")
    href = page.locator("table a", has_text="Replace PSU").first.get_attribute("href")
    status = go(page, href.rstrip("/") + "/edit/", "limited-task-edit")
    record("limited: edit permitted task", status == 200, status)
    status = go(page, href.rstrip("/") + "/delete/")
    record("limited: delete task denied", status == 403, status)
    go(page, "/")
    page.locator("button.nav-link.dropdown-toggle", has_text="Planning").first.click()
    menu_open(page.locator("button.nav-link.dropdown-toggle", has_text="Planning").first)
    btns = [
        a.get_attribute("href")
        for a in page.locator("button.nav-link.dropdown-toggle", has_text="Planning")
        .first.locator("xpath=..")
        .locator(".dropdown-item-buttons a")
        .all()
    ]
    page.screenshot(path=str(OUT / "limited-nav.png"))
    # The only button is "Add" on Calendar feeds (M5): every signed-in user manages their own feed tokens.
    record(
        "limited: no add/import menu buttons except their own feed token",
        btns == ["/plugins/planning/feed-tokens/add/"],
        btns,
    )
    ctx.close()

    # ------------------------------------------------------------------ D4: delete a board that has tasks
    ctx, page = new_context(browser, SESSION, "admin", "en", "light", viewport=(1440, 900))
    go(page, f"/plugins/planning/statuses/?board_id={board_id}&q=To+do")
    status_href = page.locator("table tbody a", has_text="To do").first.get_attribute("href")
    go(page, status_href.rstrip("/") + "/delete/")
    if page.locator("button[type=submit]:has-text('Delete')").count():
        page.locator("button[type=submit]:has-text('Delete')").first.click()
        page.wait_for_load_state("networkidle")
    page.screenshot(path=str(OUT / "en-light-status-delete-refused.png"), full_page=True)
    refused = (
        page.locator(".toast, .alert", has_text="dependent").count()
        + page.locator(".toast, .alert", has_text="Unable to delete").count()
    )
    still = go(page, status_href)
    record("D4 status in use cannot be deleted", still == 200 and refused >= 1, f"HTTP {still}, message={refused}")
    go(page, f"/plugins/planning/boards/{board_id}/delete/", "en-light-board-delete")
    page.locator("button[type=submit]:has-text('Delete')").first.click()
    page.wait_for_load_state("networkidle")
    gone = go(page, f"/plugins/planning/boards/{board_id}/")
    record("D4 delete board with tasks", gone == 404, gone)
    gone = go(page, f"/plugins/planning/tasks/{task_id}/")
    record("D4 board's tasks deleted with it", gone == 404, gone)
    ctx.close()
    browser.close()

# The refusal checks (403) and the deleted-object checks (404) provoke these responses on purpose.
finish("m1", expected_console=("status of 403", "status of 404"))
