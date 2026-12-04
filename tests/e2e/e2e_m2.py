"""
M2 object integration in a real browser against the isolated server (tests/e2e/README.md).

The Tasks tab on a device and a site (badge, Open/All, empty state, Add task and Link existing task, English and
Turkish, light and dark), Add task with the device pre-linked, linking several objects at once, a constrained user
who must not see the hidden board's task anywhere (tab, badge, GraphQL), GraphQL through the browser session, and
the cleanup of links when a linked site is deleted in the UI. Synthetic data only.
"""

import json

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
OUT = output_dir("m2")
DEVICE = f"/dcim/devices/{IDS['device']}/"
TAB = DEVICE + "planning-tasks/"
# The shared seed (tests/e2e/seed_m5.py) adds an overdue M5 task linked to e2e-sw1; it is open and admin sees it.
M5_SW1 = "M5 Overdue firmware on sw1"
SITE_TAB = f"/dcim/sites/{IDS['site']}/planning-tasks/"

TEXT = {
    "en": {
        "tab": "Tasks",
        "open": "Open",
        "all": "All",
        "add": "Add task",
        "link": "Link existing task",
        "empty_open": "No open tasks are linked to this object.",
        "panel": "Upcoming maintenance",
    },
    "tr": {
        "tab": "Görevler",
        "open": "Açık",
        "all": "Hepsi",
        "add": "Görev ekle",
        "link": "Mevcut görevi bağla",
        "empty_open": "Bu nesneye bağlı açık görev yok.",
        "panel": "Yaklaşan bakım",
    },
}


def shot(page, name):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)


def go(page, path):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


def tab_link(page, label):
    return page.locator("ul.nav-tabs a.nav-link", has_text=label).first


def table_titles(page):
    """Titles in the task table (the title column links to the task itself, not its changelog or delete view)."""
    return sorted(
        page.evaluate(
            r"""() => [...document.querySelectorAll('table tbody tr td a')]
            .filter(a => /^\/plugins\/planning\/tasks\/\d+\/$/.test(a.pathname || ''))
            .map(a => a.textContent.trim())"""
        )
    )


def graphql(page, query):
    response = page.request.post(
        BASE + "/graphql/",
        data=json.dumps({"query": query}),
        headers={**csrf_headers(page), "Content-Type": "application/json"},
    )
    return response.status, response.json()


with sync_playwright() as pw:
    browser = launch(pw)

    # ---------------------------------------------------------------- admin: tab, add task pre-linked, multi-link
    ctx, page = new_context(browser, SESSION, "admin")
    go(page, DEVICE)
    check(
        "device page: Tasks tab with badge of open tasks",
        lambda: (
            tab_link(page, "Tasks").count() == 1
            and tab_link(page, "Tasks").locator(".badge").inner_text().strip() == "3",
            tab_link(page, "Tasks").inner_text(),
        ),
    )
    check(
        "device page: Add task button and Upcoming maintenance panel side by side",
        lambda: (
            page.locator("[data-testid=planning-add-task-button]").count() == 1
            and page.locator(".card-header", has_text="Upcoming maintenance").count() == 1,
            page.url,
        ),
    )
    go(page, TAB)
    shot(page, "en-light-device-tab")
    check(
        "tab lists open tasks by default",
        lambda: (table_titles(page) == ["Hidden task", "M2 open on sw1", M5_SW1], table_titles(page)),
    )
    check(
        "tab shows status, priority, board and assignees",
        lambda: (
            all(
                page.locator("table thead", has_text=h).count() == 1
                for h in ("Status", "Priority", "Board", "Assignees")
            ),
            page.locator("table thead").inner_text()[:200],
        ),
    )
    page.locator("[data-testid=planning-tasks-all]").click()
    page.wait_for_load_state("networkidle")
    check(
        "All shows the closed task too",
        lambda: (
            table_titles(page) == ["Hidden task", "M2 closed on sw1", "M2 open on sw1", M5_SW1],
            table_titles(page),
        ),
    )

    # Add task from the tab: the device is pre-linked.
    page.locator("[data-testid=planning-add-task]").click()
    page.wait_for_load_state("networkidle")
    shot(page, "en-light-add-task-prelinked")
    check(
        "Add task form shows the linked device",
        lambda: (page.input_value("#id_link_object") == "Device: e2e-sw1", page.input_value("#id_link_object")),
    )
    pick(page, "board", "Ops", "Ops")
    htmx_idle(page)
    pick(page, "status", "To do", "To do")
    page.fill("#id_title", "M2 from the device tab")
    submit(page)
    check(
        "task created and linked; back to the tab",
        lambda: (
            go(page, TAB) == 200 and "M2 from the device tab" in table_titles(page),
            table_titles(page),
        ),
    )

    # Link an existing task to two devices at once.
    page.locator("[data-testid=planning-link-task]").click()
    page.wait_for_load_state("networkidle")
    shot(page, "en-light-link-existing")
    pick(page, "task", "Replace", "Replace PSU")
    pick(page, "objects", "e2e-sw2", "e2e-sw2")
    page.fill("#id_note", "M2 multi-link")
    submit(page)
    shot(page, "en-light-multi-link-result")
    check(
        "multi-link: back on the tab, which now lists Replace PSU",
        lambda: (page.url.endswith(TAB) and "Replace PSU" in table_titles(page), page.url),
    )
    go(page, f"/plugins/planning/tasks/{IDS['replace_psu']}/")
    check(
        "multi-link: both devices linked to Replace PSU",
        lambda: (
            page.locator("text=e2e-sw1").count() >= 1 and page.locator("text=e2e-sw2").count() >= 1,
            page.url,
        ),
    )

    # GraphQL through the browser session (admin sees everything).
    check(
        "GraphQL: planning_task_list filtered by linked device",
        lambda: (
            lambda result: (
                result[0] == 200 and "Hidden task" in [t["title"] for t in result[1]["data"]["planning_task_list"]],
                result,
            )
        )(
            graphql(
                page,
                "{ planning_task_list(filters: {linked_object: "
                f'{{object_type: "dcim.device", object_id: "{IDS["device"]}"}}}}) '
                "{ title status { name } }}",
            )
        ),
    )

    # Deleting a linked site removes its links, keeps the task and its other link, and journals the task.
    go(page, f"/dcim/sites/{IDS['scratch_site']}/delete/?return_url=/dcim/sites/")
    page.locator("form button[type=submit].btn-danger").first.click()
    page.wait_for_load_state("networkidle")
    go(page, f"/plugins/planning/tasks/{IDS['m2_scratch']}/")
    shot(page, "en-light-task-after-site-delete")
    check(
        "site delete: task kept with its other link",
        lambda: (
            page.locator("text=E2E Remote").count() >= 1 and page.locator("text=E2E M2 scratch").count() == 0,
            page.url,
        ),
    )
    go(page, f"/plugins/planning/tasks/{IDS['m2_scratch']}/journal/")
    check(
        "site delete: journal entry without the object's name",
        lambda: (
            page.locator("text=A linked object was deleted, so its link was removed.").count() == 1
            and page.locator("text=E2E M2 scratch").count() == 0,
            page.url,
        ),
    )
    ctx.close()

    # ---------------------------------------------------------------- language and theme tour (admin)
    for language in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx, page = new_context(browser, SESSION, "admin", language, theme)
            t = TEXT[language]
            go(page, TAB)
            shot(page, f"{language}-{theme}-device-tab")
            check(
                f"[{language}/{theme}] tab labels and buttons",
                lambda t=t, theme=theme: (
                    page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme
                    and tab_link(page, t["tab"]).count() == 1
                    and page.locator("[data-testid=planning-tasks-open]", has_text=t["open"]).count() == 1
                    and page.locator("[data-testid=planning-tasks-all]", has_text=t["all"]).count() == 1
                    and page.locator("[data-testid=planning-add-task]", has_text=t["add"]).count() == 1
                    and page.locator("[data-testid=planning-link-task]", has_text=t["link"]).count() == 1,
                    page.locator("[data-testid=planning-tasks-controls]").inner_text(),
                ),
            )
            go(page, SITE_TAB)
            shot(page, f"{language}-{theme}-site-tab-empty")
            check(
                f"[{language}/{theme}] empty state",
                lambda t=t: (page.locator(f"text={t['empty_open']}").count() >= 1, page.url),
            )
            ctx.close()

    # ---------------------------------------------------------------- constrained user (Turkish, dark)
    ctx, page = new_context(browser, SESSION, "limited", "tr", "dark")
    t = TEXT["tr"]
    go(page, TAB)
    visible_open = table_titles(page)
    go(page, DEVICE)
    check(
        "limited: badge counts only visible open tasks",
        lambda: (
            tab_link(page, t["tab"]).locator(".badge").inner_text().strip() == str(len(visible_open))
            and "Hidden task" not in visible_open,
            tab_link(page, t["tab"]).inner_text(),
        ),
    )
    check(
        "limited: no Add task button (no add permission)",
        lambda: (page.locator("[data-testid=planning-add-task-button]").count() == 0, page.url),
    )
    go(page, TAB + "?state=all")
    shot(page, "tr-dark-limited-device-tab")
    check(
        "limited: hidden board's task never listed",
        lambda: (
            "Hidden task" not in table_titles(page) and "M2 open on sw1" in table_titles(page),
            table_titles(page),
        ),
    )
    check(
        "limited: no Add task / Link existing task on the tab",
        lambda: (
            page.locator("[data-testid=planning-add-task]").count() == 0
            and page.locator("[data-testid=planning-link-task]").count() == 0,
            page.url,
        ),
    )

    def hidden_in_graphql():
        listed = graphql(page, "{ planning_task_list { title } }")
        single = graphql(page, f"{{ planning_task(id: {IDS['hidden_task']}) {{ title }} }}")
        missing = graphql(page, "{ planning_task(id: 999999999) { title } }")
        same_error = single[1]["errors"][0]["message"].replace(str(IDS["hidden_task"]), "N") == missing[1]["errors"][0][
            "message"
        ].replace("999999999", "N")
        ok = (
            listed[0] == 200 and "Hidden task" not in json.dumps(listed[1]) and single[1]["data"] is None and same_error
        )
        return ok, (listed[1], single[1], missing[1])

    check("limited: GraphQL hides the hidden task, by list and by ID (same error as missing)", hidden_in_graphql)
    ctx.close()
    browser.close()

finish("m2")
