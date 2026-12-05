"""
0.1.0rc2 features in a real browser (tests/e2e/README.md): the *Planned changes* panel of the task page, the plan
form's *Create a new task* modal, the planned-change list's *Stale* column and its effective-date filters.

Checked: the panel lists the changes of that task only and is absent for a user without view_plannedchange (and does
not leak targets the user may not view); the modal opens from the keyboard, holds the focus, closes with Escape and
returns the focus to its button, creates the task, selects it and keeps what was typed in the plan form, lists only the
boards the user may view, is absent for a user without add_task, shows markup in a title as text and reports
validation errors without closing; ``?with_checks=1`` adds the Stale column (a changed live object shows *Stale*,
an unchanged one a dash) and without it there is no stale marker; the effective-date from/until filters.
Synthetic data only (seed_m6.py, seed_m7.py).
"""

# ruff: noqa: E501
import json
import re

from e2e_common import BASE, check, finish, guard, launch, new_context, output_dir, seed, sessions, shell, wait_js
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("rc2")
ROOT = "/plugins/planning"
LIST = f"{ROOT}/planned-changes/"
DEV = {n: IDS[f"m6_dev{n}"] for n in (1, 2, 3)}


def go(page, path):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


# ------------------------------------------------------------------ fixtures through the service (admin)
out = shell(
    "import datetime, json\n"
    "from django.contrib.auth import get_user_model\n"
    "from dcim.models import Device\n"
    "from netbox_planning.models import PlannedChange, Task\n"
    "from netbox_planning.services import planned_changes as pcs\n"
    "admin = get_user_model().objects.get(username='e2e-admin')\n"
    "PlannedChange.objects.all().delete()\n"
    "Task.objects.filter(title__startswith='RC2 ').delete()\n"
    f"t1 = Task.objects.get(pk={IDS['m6_task']})\n"
    f"t2 = Task.objects.get(pk={IDS['k_alpha']})\n"
    "D = datetime.date\n"
    f"c1 = pcs.plan(admin, t1, object_type='dcim.device', object_id={DEV[1]}, payload={{'description': 'rc2 one'}}, planned_for=D(2030, 3, 10))\n"
    f"c2 = pcs.plan(admin, t1, object_type='dcim.device', object_id={DEV[2]}, payload={{'description': 'rc2 two'}}, planned_for=D(2030, 6, 20))\n"
    f"c3 = pcs.plan(admin, t1, object_type='dcim.device', object_id={DEV[3]}, payload={{'description': 'rc2 stale'}})\n"
    f"c4 = pcs.plan(admin, t2, object_type='dcim.device', object_id={DEV[2]}, payload={{'description': 'rc2 other task'}})\n"
    f"Device.objects.filter(pk={DEV[3]}).update(description='changed live after planning')\n"  # c3 is now stale
    "print('PCS ' + json.dumps([c1.pk, c2.pk, c3.pk, c4.pk]))\n"
)
C1, C2, C3, C4 = json.loads(re.search(r"^PCS (.*)$", out, re.M).group(1))
T1, T2 = IDS["m6_task"], IDS["k_alpha"]


def table_ids(page):
    return sorted(
        int(t)
        for t in page.eval_on_selector_all("table tbody tr td a", "els => els.map(e => e.textContent.trim())")
        if t.isdigit()
    )


def panel_ids(page):
    """Change ids in the task page's Planned changes panel (HTMX-loaded: wait until its table or empty text is there)."""
    panel = page.locator(".card", has=page.locator("h2, h3, .card-header", has_text="Planned changes")).last
    panel.locator("table, .text-secondary").first.wait_for(timeout=8000)
    texts = panel.locator("tbody tr td a").all_inner_texts()
    return sorted(int(t.strip()) for t in texts if t.strip().isdigit())


with sync_playwright() as pw:
    browser = launch(pw)

    # ================================================================ 1. the task page panel
    ctx, page = new_context(browser, SESSION, "admin")
    go(page, f"{ROOT}/tasks/{T1}/")
    heading = page.locator("h2", has_text="Planned changes")
    check("task page: the Planned changes panel is shown", lambda: (heading.count() == 1, heading.count()))
    ids1 = panel_ids(page)
    check("task page: it lists the changes of this task only", lambda: (ids1 == sorted([C1, C2, C3]), ids1))
    go(page, f"{ROOT}/tasks/{T2}/")
    ids2 = panel_ids(page)
    check("task page: another task lists its own change only", lambda: (ids2 == [C4], ids2))
    ctx.close()

    ctx, page = new_context(browser, SESSION, "viewer")
    go(page, f"{ROOT}/tasks/{T2}/")
    check(
        "task page: no panel for a user without view_plannedchange (and no change id leaks)",
        lambda: (
            page.locator("h2", has_text="Planned changes").count() == 0
            and f"planned-changes/{C4}/" not in page.content(),
            "",
        ),
    )
    ctx.close()

    ctx, page = new_context(browser, SESSION, "m6_viewer")
    go(page, f"{ROOT}/tasks/{T1}/")
    body = page.content()
    check(
        "task page: a user who may not view the targets sees none of their names",
        lambda: ("e2e-pc-sw1" not in body and "e2e-pc-sw3" not in body, ""),
    )
    ctx.close()

    # ================================================================ 2. the plan form's new-task modal
    ctx, page = new_context(browser, SESSION, "admin")
    go(page, f"/dcim/devices/{DEV[1]}/")
    plan_url = page.locator("[data-testid=planning-plan-change-button]").first.get_attribute("href")
    go(page, plan_url)
    button = page.locator("[data-testid=pc-new-task-open]")
    check("modal: the button is on the plan form", lambda: (button.count() == 1, button.count()))
    page.locator("#pc-pick-description").check()
    page.locator("#id_target-description").fill("typed before the modal")
    page.locator("#id_note").fill("typed note")
    button.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#nbp-new-task.show", timeout=8000)
    wait_js(page, "() => document.getElementById('nbp-new-task').contains(document.activeElement)")
    check("modal: opens from the keyboard and the focus moves inside", lambda: (True, ""))
    outside = []
    for _ in range(20):
        page.keyboard.press("Tab")
        outside.append(page.evaluate("() => !document.getElementById('nbp-new-task').contains(document.activeElement)"))
    check("modal: Tab never reaches the page behind it", lambda: (not any(outside), outside.count(True)))
    page.keyboard.press("Escape")
    page.wait_for_selector("#nbp-new-task:not(.show)", state="attached", timeout=8000)
    wait_js(page, "() => document.activeElement && document.activeElement.matches('[data-testid=pc-new-task-open]')")
    check("modal: Escape closes it and the focus returns to the button", lambda: (True, ""))

    boards = []
    button.click()
    page.wait_for_selector("#nbp-new-task.show")
    wait_js(page, "() => document.getElementById('nbp-new-task').contains(document.activeElement)")
    boards = page.eval_on_selector_all(
        "#nbp-new-task-form select[name=board] option", "els => els.map(e => e.textContent.trim())"
    )
    check("modal: the admin's board list has the boards (and Ops)", lambda: ("Ops" in boards, boards))
    # validation: an empty title is refused and the modal stays open
    page.locator("#nbp-new-task-form select[name=board]").select_option(label="Ops")
    page.locator("[data-testid=pc-new-task-submit]").click()
    page.wait_for_selector("[data-error-for=title]:not(.d-none)", timeout=8000)
    check(
        "modal: an empty title shows an error, marks the field invalid and keeps the modal open",
        lambda: (
            page.locator("#nbp-new-task.show").count() == 1
            and page.locator("#nbp-new-task-form [name=title]").get_attribute("aria-invalid") == "true",
            page.locator("[data-error-for=title]").inner_text(),
        ),
    )
    check(
        "modal: the focus goes to the invalid field",
        lambda: (
            page.evaluate("() => document.activeElement.name") == "title",
            page.evaluate("() => document.activeElement.name"),
        ),
    )
    page.locator("#nbp-new-task-form [name=title]").fill("RC2 <b>bold</b> new task")
    with page.expect_response(lambda r: "new-task" in r.url) as info:
        page.locator("[data-testid=pc-new-task-submit]").click()
    check("modal: creating the task answers 201", lambda: (info.value.status == 201, info.value.status))
    page.wait_for_selector("#nbp-new-task:not(.show)", state="attached", timeout=8000)
    wait_js(page, "() => document.querySelector('select[name=task]').value !== ''")
    new_id = int(page.evaluate("() => document.querySelector('select[name=task]').value"))
    check(
        "modal: the new task is selected in the task field and announced",
        lambda: (
            new_id > 0 and "RC2" in page.locator("[data-testid=pc-new-task-status]").inner_text(),
            page.locator("[data-testid=pc-new-task-status]").inner_text(),
        ),
    )
    check(
        "modal: what was typed in the plan form is kept",
        lambda: (
            page.locator("#id_target-description").input_value() == "typed before the modal"
            and page.locator("#id_note").input_value() == "typed note"
            and page.locator("#pc-pick-description").is_checked(),
            "",
        ),
    )
    check(
        "modal: markup in the title is shown as text (no element is created)",
        lambda: (
            page.locator("form b, .ts-wrapper b").count() == 0
            and "<b>bold</b>" in page.locator(".ts-wrapper").first.inner_text(),
            page.locator(".ts-wrapper").first.inner_text(),
        ),
    )
    page.locator("[data-testid=pc-plan-submit]").click()
    page.wait_for_load_state("networkidle")
    saved = shell(
        "from netbox_planning.models import PlannedChange, Task\n"
        f"c = PlannedChange.objects.filter(task_id={new_id}).first()\n"
        "t = Task.objects.get(pk=%d)\n"
        % new_id
        + "print('SAVED ' + t.title + ' | ' + t.board.name + ' | ' + (c.note if c else 'none'))\n"
    )
    saved = re.search(r"^SAVED (.*)$", saved, re.M).group(1)
    check(
        "modal: the plan is recorded on the new task with the typed note; the title is stored literally",
        lambda: (saved == "RC2 <b>bold</b> new task | Ops | typed note", saved),
    )
    ctx.close()

    ctx, page = new_context(browser, SESSION, "rc2_adder")
    go(page, plan_url)
    page.locator("[data-testid=pc-new-task-open]").click()
    page.wait_for_selector("#nbp-new-task.show")
    boards = page.eval_on_selector_all(
        "#nbp-new-task-form select[name=board] option",
        "els => els.map(e => e.textContent.trim()).filter(t => !t.startsWith('-'))",
    )
    check("modal: a restricted user's board list holds the viewable boards only", lambda: (boards == ["Ops"], boards))
    ctx.close()

    ctx, page = new_context(browser, SESSION, "m6_planner")
    go(page, plan_url)
    check(
        "modal: no button and no modal for a user without add_task",
        lambda: (
            page.locator("[data-testid=pc-new-task-open]").count() == 0 and page.locator("#nbp-new-task").count() == 0,
            "",
        ),
    )
    ctx.close()

    # ================================================================ 3. the list: Stale column and date filters
    ctx, page = new_context(browser, SESSION, "admin")
    go(page, LIST)
    check(
        "list: without with_checks there is no stale marker and no Stale column",
        lambda: (
            page.locator("table thead th", has_text="Stale").count() == 0
            and "Stale" not in page.locator("table tbody").inner_text(),
            "",
        ),
    )
    go(page, LIST + "?with_checks=1")
    header = page.locator("table thead th", has_text="Stale")
    check("list: with_checks=1 shows the Stale column", lambda: (header.count() == 1, header.count()))
    col = page.evaluate(
        "() => [...document.querySelectorAll('table thead th')].findIndex(th => th.textContent.includes('Stale'))"
    )

    def stale_cell(pk):
        row = page.locator("table tbody tr", has=page.locator(f"td a:text-is('{pk}')")).first
        return row.locator("td").nth(col).inner_text().strip()

    check("list: the change whose live object changed shows Stale", lambda: (stale_cell(C3) == "Stale", stale_cell(C3)))
    check("list: an unchanged one shows a dash", lambda: (stale_cell(C1) == "—", stale_cell(C1)))
    for params, expected, label in (
        ("effective_date_after=2030-04-01", {C2}, "from 2030-04-01"),
        (
            "effective_date_before=2030-04-01",
            {C1, C3, C4},
            "until 2030-04-01 (changes without planned date use the task's due date)",
        ),
        ("effective_date_after=2030-03-01&effective_date_before=2030-03-31", {C1}, "March 2030 only"),
    ):
        go(page, f"{LIST}?{params}")
        got = set(table_ids(page))
        check(f"list: effective-date filter {label}", lambda got=got, expected=expected: (got == expected, sorted(got)))
    go(page, LIST + "?effective_date_after=2030-04-01")
    page.locator('button[data-bs-target="#filters-form"]').first.click()
    page.wait_for_selector("input[name=effective_date_after]", state="attached")
    check(
        "list: the filter form has the from and until fields, with the typed value kept",
        lambda: (
            page.locator("input[name=effective_date_before]").count() == 1
            and page.locator("input[name=effective_date_after]").input_value() == "2030-04-01",
            "",
        ),
    )
    ctx.close()
    browser.close()

# The empty-title check provokes one 400 from the new-task endpoint on purpose.
finish("rc2", expected_console=("status of 400",))
