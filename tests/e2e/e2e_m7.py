"""
Accessibility, keyboard and mobile review of the plugin's pages in a real browser (tests/e2e/README.md).

Pages: Kanban board, task drawer, calendar, My work, task, board, maintenance window and planned change pages, the
plan form and the feed-token pages; English and Turkish; light and dark; 1440x900, 768x1024 and 375x812.

Checked (every check is an assertion about the plugin's own markup, CSS and JavaScript):

- Keyboard: Tab reaches every visible control of the plugin's content in document order without a trap, and each
  stop shows a focus indicator; a Kanban card can be moved with the keyboard alone ("Move to" menu); the drawer
  opens from the keyboard, traps Tab, closes with Escape and returns the focus to the card; the drawer and the
  discard-changes dialog are named dialogs.
- Accessibility: every form control has an accessible name; icon-only buttons and links have one; one h1 and no
  skipped heading levels in the plugin's own content; regions are named; no duplicate ids; the board announces
  moves and counts in aria-live regions; icon-only names are translated in Turkish;
  text contrast of the plugin's own elements in light and dark (computed in the page, no axe download).
- Mobile: no plugin content wider than the viewport outside a scroll container, tap targets of at least 24x24 CSS
  pixels (WCAG 2.5.8), and the board, drawer, calendar, My work, task page, plan form and planned change page can be
  used (the drawer fits the screen and closes, the plan form's submit button is reachable).

Known NetBox core issues are not ours and are excluded explicitly (see ``CORE_*`` below, each with the reason).
Synthetic data only (tests/e2e/seed*.py); no account names appear in the screenshots.
"""

# ruff: noqa: E501 (embedded page-side JavaScript)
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
    seed,
    sessions,
    shell,
    wait_js,
)
from playwright.sync_api import sync_playwright

guard()
IDS = seed()
SESSION = sessions()
OUT = output_dir("m7")
KB = IDS["kanban_board"]
KANBAN = f"/plugins/planning/boards/{KB}/kanban/"
ROOT = "/plugins/planning"
DESKTOP, TABLET, PHONE = (1440, 900), (768, 1024), (375, 812)

# ------------------------------------------------------------------ known NetBox core issues (excluded, with reason)
# Elements of NetBox itself, not of this plugin: the navigation, footer, page-header breadcrumbs and the object tabs
# are rendered by NetBox's templates; their markup and colours are NetBox's to fix.
CORE_SELECTORS = (
    ".navbar, .navbar-vertical, footer, .footer, .breadcrumb, .nav-tabs, .page-header .page-pretitle, "
    ".offcanvas, .modal, .toast-container, .ts-dropdown, .flatpickr-calendar"
)

# Colours that come from NetBox's own theme, not from this plugin's CSS or markup choices: Bootstrap/Tabler buttons
# and plain links (primary teal on white is 4.32:1 everywhere in NetBox), the primary count badge of NetBox's tabs, and
# the badges NetBox's own ``{% tag %}`` and colour columns render with an inline colour (their text colour is NetBox's
# ``fgcolor``; the plugin's own badges use ``nbp_fgcolor`` and are checked).
CORE_CONTRAST = (
    ".btn, .btn *, a:not([class]), .text-bg-primary, .nav-link, "
    ".badge[style]:not(.nbp-status-badge):not(.nbp-my-work-status)"
)
# (``.nav-link``: the Write/Preview tabs of NetBox's markdown field widget in the plan form.)

# NetBox's ``htmx_table`` placeholder is an empty ``<a href="#" hx-get=...>`` (utilities/templates/builtins/htmx_table.html).
CORE_NAMELESS = "a[hx-get]"

# ------------------------------------------------------------------ page-side audit
AUDIT_JS = r"""([core, coreContrast, coreNameless]) => {
    const scope = document.querySelector('.page-body') || document.body;
    const isCore = (el) => !!el.closest(core);
    const visible = (el) => {
        if (!el.getClientRects().length) return false;
        const s = getComputedStyle(el);
        if (s.visibility === 'hidden' || el.closest('[hidden], [inert]')) return false;
        return !(el.classList.contains('ts-hidden-accessible') || el.classList.contains('visually-hidden'));
    };
    const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
    const byId = (ids) => (ids || '').split(/\s+/).map(i => { const e = document.getElementById(i); return e ? text(e) : ''; })
        .join(' ').trim();
    const name = (el) => {
        let n = byId(el.getAttribute('aria-labelledby')); if (n) return n;
        n = (el.getAttribute('aria-label') || '').trim(); if (n) return n;
        if (el.labels && el.labels.length) { n = [...el.labels].map(text).join(' ').trim(); if (n) return n; }
        if (el.tagName === 'INPUT' && ['submit', 'button', 'reset'].includes(el.type)) { n = (el.value || '').trim(); if (n) return n; }
        if (!['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName)) {
            n = text(el); if (n) return n;
            const img = el.querySelector('img[alt], svg title'); if (img) { n = (img.getAttribute('alt') || img.textContent || '').trim(); if (n) return n; }
        }
        return (el.getAttribute('title') || '').trim();
    };
    const sig = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
        [...el.classList].slice(0, 3).map(c => '.' + c).join('');
    const own = [...scope.querySelectorAll('*')].filter(el => !isCore(el));
    const out = {unlabelled: [], nameless: [], headings: [], regions: [], duplicates: [], dialogs: [], contrast: [], lang: document.documentElement.lang};

    // form controls and icon-only buttons / links
    for (const el of own) {
        if (!visible(el)) continue;
        if (el.matches('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]), select, textarea') && !name(el))
            out.unlabelled.push(sig(el));
        if (el.matches('a[href], button, [role=button], input[type=submit], input[type=button], summary') && !el.matches(coreNameless) && !name(el))
            out.nameless.push(sig(el));
        if (el.matches('[role=region], section[aria-labelledby], form[role=search]') && el.matches('[role=region]') && !name(el))
            out.regions.push(sig(el));
    }
    // headings, in document order
    out.headings = [...document.querySelectorAll('.page-wrapper h1, .page-wrapper h2, .page-wrapper h3, .page-wrapper h4, .page-wrapper h5, .page-wrapper h6')]
        .filter(h => visible(h) && !h.closest(core.replace('.page-header .page-pretitle, ', '')))
        .map(h => ({level: Number(h.tagName[1]), text: text(h).slice(0, 40), sig: sig(h), core: isCore(h)}));
    // duplicate ids
    const seen = {};
    for (const el of document.querySelectorAll('[id]')) seen[el.id] = (seen[el.id] || 0) + 1;
    out.duplicates = Object.keys(seen).filter(i => seen[i] > 1);
    // dialogs: a name that resolves
    for (const d of document.querySelectorAll('dialog')) out.dialogs.push({id: d.id, labelled: d.getAttribute('aria-labelledby'),
        resolved: byId(d.getAttribute('aria-labelledby')) || (d.getAttribute('aria-label') || '')});

    // contrast of text (WCAG 1.4.3), computed from the rendered colours
    const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    const rgba = (c) => { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = '#000'; ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1);
        const d = ctx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
    const over = (top, bottom) => { const a = top[3]; return [0, 1, 2].map(i => top[i] * a + bottom[i] * (1 - a)).concat([1]); };
    const lum = (c) => { const v = c.slice(0, 3).map(x => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
    const backdrop = (el) => {
        const layers = [];
        for (let n = el; n; n = n.parentElement) {
            const s = getComputedStyle(n);
            if (s.backgroundImage !== 'none') return null;  // gradients and images: not computable here
            const c = rgba(s.backgroundColor);
            if (c[3] > 0) layers.push(c);
            if (c[3] >= 1) break;
        }
        let base = [255, 255, 255, 1];
        if (!layers.length || layers[layers.length - 1][3] < 1) base = document.documentElement.dataset.bsTheme === 'dark' ? [20, 29, 41, 1] : [255, 255, 255, 1];
        for (let i = layers.length - 1; i >= 0; i--) base = over(layers[i], base);
        return base;
    };
    const opacity = (el) => { let o = 1; for (let n = el; n; n = n.parentElement) o *= Number(getComputedStyle(n).opacity); return o; };
    const seenContrast = new Set();
    for (const el of own) {
        if (!visible(el) || el.matches(':disabled, [aria-disabled=true]') || el.matches(coreContrast)) continue;
        const hasText = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
        if (!hasText) continue;
        const bg = backdrop(el); if (!bg) continue;
        const s = getComputedStyle(el);
        let fg = rgba(s.color); fg = over([fg[0], fg[1], fg[2], fg[3] * opacity(el)], bg);
        const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        const size = parseFloat(s.fontSize), large = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700);
        const need = large ? 3 : 4.5;
        if (ratio < need) {
            const key = sig(el) + Math.round(ratio * 10);
            if (seenContrast.has(key)) continue;
            seenContrast.add(key);
            out.contrast.push({sig: sig(el), html: el.outerHTML.slice(0, 150), text: text(el).slice(0, 30), ratio: Math.round(ratio * 100) / 100, need,
                fg: s.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')'});
        }
    }
    return out;
}"""

# Interactive elements of the plugin's content, in document order (visible, enabled, not in a closed menu).
FOCUSABLE_JS = r"""(core) => {
    const scope = document.querySelector('.page-body') || document.body;
    const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex], [contenteditable=true]';
    const radios = {};
    for (const r of scope.querySelectorAll('input[type=radio]')) if (r.checked || !(r.name in radios)) radios[r.name] = r.checked ? r : (radios[r.name] || r);
    let n = 0;
    const list = [];
    for (const el of scope.querySelectorAll(sel)) {
        if (el.closest(core) || el.disabled || el.tabIndex < 0 || !el.getClientRects().length) continue;
        if (getComputedStyle(el).visibility === 'hidden' || el.closest('[hidden], [inert], dialog:not([open])')) continue;
        if (el.classList.contains('ts-hidden-accessible') || el.matches('a[hx-get]')) continue;
        const details = el.closest('details:not([open])');
        if (details && !(el.tagName === 'SUMMARY' && el.parentElement === details)) continue;  // closed details hide their content
        if (el.type === 'radio' && radios[el.name] !== el) continue;  // a radio group has one tab stop (arrow keys move inside)
        const r = el.getBoundingClientRect();
        if (!r.width && !r.height) continue;
        el.dataset.e2eI = String(n++);
        list.push({i: n - 1, sig: el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + [...el.classList].slice(0, 2).map(c => '.' + c).join(''),
                   positive: el.tabIndex > 0});
    }
    return list;
}"""

FOCUS_STYLE_JS = r"""() => {
    const el = document.activeElement; if (!el) return null;
    // A focus indicator is a visible change between the focused and the unfocused element: an outline, a box-shadow,
    // a border or background colour. NetBox's TomSelect draws its ring on the wrapper's control, not on its input.
    const ring = () => el.closest('.ts-wrapper') ? el.closest('.ts-wrapper').querySelector('.ts-control') : el;
    const group = () => getComputedStyle(el.closest('.input-group') || el).boxShadow;  // Tabler rings the whole input group
    const look = () => { const s = getComputedStyle(ring()); return [s.outlineStyle === 'none' ? '' : s.outlineWidth + s.outlineColor,
        s.boxShadow + group(), s.borderTopColor, s.borderBottomColor, s.backgroundColor, s.textDecorationLine, s.color].join('|'); };
    const nodes = [el, ring(), el.closest('.input-group')].filter(Boolean);
    nodes.forEach(n => n.style.setProperty('transition', 'none', 'important'));  // measure end states, not mid-transition
    const focused = look(), tsFocus = !!el.closest('.ts-wrapper.focus');
    const info = {i: el.dataset.e2eI === undefined ? null : Number(el.dataset.e2eI), tag: el.tagName, inScope: !!el.closest('.page-body')};
    el.blur();
    info.indicator = tsFocus ? true : look() !== focused;  // TomSelect adds ``.focus`` on the wrapper
    el.focus({preventScroll: true});
    nodes.forEach(n => n.style.removeProperty('transition'));
    return info;
}"""

OVERFLOW_JS = r"""(core) => {
    const width = document.documentElement.clientWidth;
    const scope = document.querySelector('.page-body') || document.body;
    const clipped = (el) => { for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
        const o = getComputedStyle(n).overflowX; if (['auto', 'scroll', 'hidden', 'clip'].includes(o)) return true; } return false; };
    const wide = [];
    for (const el of scope.querySelectorAll('*')) {
        if (el.closest(core) || !el.getClientRects().length) continue;
        const r = el.getBoundingClientRect();
        if (r.width && (r.right > width + 1 || r.left < -1) && !clipped(el) && getComputedStyle(el).position !== 'fixed')
            wide.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + [...el.classList].slice(0, 3).map(c => '.' + c).join('') +
                      ' ' + Math.round(r.left) + '..' + Math.round(r.right));
    }
    return {scroll: document.documentElement.scrollWidth, client: width, wide: wide.slice(0, 8)};
}"""

SMALL_TARGETS_JS = r"""(core) => {
    // WCAG 2.5.8 (target size, minimum): 24x24 CSS px, unless a 24 px circle centred on the target touches no other
    // target (spacing exception) or the target is an inline link in running text. NetBox's own checkbox and
    // TomSelect controls are core.
    const scope = document.querySelector('.page-body') || document.body;
    const targets = [];
    for (const el of scope.querySelectorAll('a[href], button, input:not([type=hidden]), select, summary, [role=button]')) {
        if (el.closest(core) || !el.getClientRects().length || el.disabled || getComputedStyle(el).visibility === 'hidden') continue;
        if (el.closest('[hidden], [inert], dialog:not([open]), .dropdown-menu:not(.show), .visually-hidden, .ts-wrapper, .ts-hidden-accessible, .form-check')) continue;
        if (el.closest('details:not([open])') && el.tagName !== 'SUMMARY') continue;
        const r = el.getBoundingClientRect();
        if (!r.width && !r.height) continue;
        targets.push({el, r, small: r.width < 24 || r.height < 24});
    }
    const inline = (el) => el.tagName === 'A' && getComputedStyle(el).display === 'inline' && !el.matches('.btn, .badge')
        && [...el.parentElement.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 3);
    const hit = (circle, r) => { const dx = Math.max(r.left - circle.x, 0, circle.x - r.right), dy = Math.max(r.top - circle.y, 0, circle.y - r.bottom);
        return dx * dx + dy * dy < 144; };
    const small = [];
    for (const t of targets) {
        if (!t.small || inline(t.el)) continue;
        const c = {x: t.r.left + t.r.width / 2, y: t.r.top + t.r.height / 2};
        const crowded = targets.some(u => u !== t && !t.el.contains(u.el) && !u.el.contains(t.el) &&
            (hit(c, u.r) || (u.small && Math.hypot(c.x - (u.r.left + u.r.width / 2), c.y - (u.r.top + u.r.height / 2)) < 24)));
        if (crowded) small.push(t.el.tagName.toLowerCase() + (t.el.id ? '#' + t.el.id : '') + [...t.el.classList].slice(0, 3).map(x => '.' + x).join('') +
            ' ' + Math.round(t.r.width) + 'x' + Math.round(t.r.height) + ' "' + (t.el.textContent || t.el.getAttribute('aria-label') || '').trim().slice(0, 20) + '"');
    }
    return small;
}"""

# True when the focus is on an element of the page behind the open drawer (the browser's own UI is not the page: with
# nothing focused ``document.activeElement`` is ``body``).
OUTSIDE_DRAWER_JS = """() => { const a = document.activeElement;
    return !!a && a !== document.body && !document.getElementById('nbp-drawer').contains(a); }"""

ENGLISH_WORDS = re.compile(
    r"\b(Move|Add|Open|Close|Task|tasks|Assigned|Show|Filter|Search|Delete|Edit|Save|Cancel|Revoke|Created|Due|Details)\b"
)


# ------------------------------------------------------------------ helpers
def go(page, path):
    response = page.goto(BASE + path, wait_until="networkidle")
    return response.status if response else None


def audit(page):
    return page.evaluate(AUDIT_JS, [CORE_SELECTORS, CORE_CONTRAST, CORE_NAMELESS])


def tab_walk(page, limit=500):
    """Press Tab from the top of the plugin's content; returns (focusables, reached indexes in order, styles, trap)."""
    focusables = page.evaluate(FOCUSABLE_JS, CORE_SELECTORS)
    page.evaluate(
        """() => { const s = document.createElement('span'); s.tabIndex = -1; s.id = 'e2e-start';
            const scope = document.querySelector('.page-body') || document.body; scope.insertBefore(s, scope.firstChild); s.focus(); }"""
    )
    reached, styles, trap, left = [], {}, False, False
    for _ in range(limit):
        page.keyboard.press("Tab")
        info = page.evaluate(FOCUS_STYLE_JS)
        if info is None or not info["inScope"]:
            if reached:
                left = True
                break
            continue
        if info["i"] is None:
            continue  # an element created after the scan (a TomSelect control): not in the list, not judged
        if reached and reached[-1] == info["i"]:
            trap = True
            break
        reached.append(info["i"])
        styles[info["i"]] = info
    page.evaluate("() => document.getElementById('e2e-start')?.remove()")
    return focusables, reached, styles, trap, left


def screenshot(page, name):
    """A screenshot with account names masked (the user menu and the board's people)."""
    page.add_style_tag(
        content=".navbar .nav-link .d-none.d-xl-block, .navbar-nav .dropdown-toggle .d-xl-block {visibility:hidden}"
    )
    page.screenshot(path=str(OUT / f"{name}.png"))


def make_fixtures():
    out = shell(
        "from django.contrib.auth import get_user_model\n"
        "from netbox_planning.models import Task\n"
        "from netbox_planning.services import planned_changes as pcs\n"
        f"admin = get_user_model().objects.get(username='e2e-admin')\n"
        "Task.objects.filter(title='M7 plan target').delete()\n"
        f"task = Task.objects.get(pk={IDS['m6_task']})\n"
        "from netbox_planning.models import PlannedChange\n"
        "PlannedChange.objects.filter(note='m7').delete()\n"
        f"c = pcs.plan(admin, task, object_type='dcim.device', object_id={IDS['m6_dev1']},"
        " payload={'description': 'm7 planned description'}, note='m7')\n"
        "print('PC ' + str(c.pk))\n"
    )
    return int(re.search(r"^PC (\d+)$", out, re.M).group(1))


# ------------------------------------------------------------------ the pages under review
PC = make_fixtures()
PAGES = {  # key -> (path, session key, text that must be on the page)
    "kanban": (KANBAN, "admin"),
    "calendar": (f"{ROOT}/calendar/", "admin"),
    "my-work": (f"{ROOT}/my-work/", "m5_worker"),
    "task": (f"{ROOT}/tasks/{IDS['k_alpha']}/", "admin"),
    "board": (f"{ROOT}/boards/{KB}/", "admin"),
    "maintenance-window": (f"{ROOT}/maintenance-windows/{IDS['mw_upgrade']}/", "admin"),
    "planned-change": (f"{ROOT}/planned-changes/{PC}/", "admin"),
    "plan-form": (None, "admin"),  # the URL of the "Plan change" button of a device page
    "feed-tokens": (f"{ROOT}/feed-tokens/", "admin"),
    "feed-token-add": (f"{ROOT}/feed-tokens/add/", "admin"),
}

# Plugin-owned names that must exist as visible text or aria-label on the Kanban page, by language.
TURKISH = "tr"


def page_url(page, key):
    if key == "plan-form":
        go(page, f"/dcim/devices/{IDS['m6_dev1']}/")
        href = page.locator("[data-testid=planning-plan-change-button]").first.get_attribute("href")
        return href
    return PAGES[key][0]


def structure_checks(page, key, lang):
    """Landmarks, labels, names and headings of one page in one language."""
    tag = f"{key} [{lang}]"
    path = page_url(page, key)
    status = go(page, path)
    check(f"{tag}: page loads (HTTP 200)", lambda: (status == 200, status))
    result = audit(page)
    check(f"{tag}: every form control has an accessible name", lambda: (not result["unlabelled"], result["unlabelled"]))
    check(
        f"{tag}: every icon-only button and link has an accessible name",
        lambda: (not result["nameless"], result["nameless"]),
    )
    check(f"{tag}: regions are named", lambda: (not result["regions"], result["regions"]))
    # CORE: NetBox's base template hard-codes <html lang="en"> in every language (templates/base/base.html), so the
    # lang attribute is not judged here.
    # CORE: NetBox's own layout repeats a few ids (not plugin markup); only ids the plugin owns are judged.
    plugin_dupes = [i for i in result["duplicates"] if i.startswith(("nbp-", "pc-", "id_"))]
    check(f"{tag}: no duplicate plugin ids", lambda: (not plugin_dupes, plugin_dupes))
    headings = [h for h in result["headings"] if not h["core"]]
    h1s = [h for h in headings if h["level"] == 1]
    check(f"{tag}: exactly one h1", lambda: (len(h1s) == 1, [h["text"] for h in h1s]))
    # Heading levels never skip downwards within the plugin's own headings (a card title h2 after the h1, then h3).
    plugin_levels = headings
    skips = []
    previous = 0
    for h in plugin_levels:
        if previous and h["level"] > previous + 1:
            skips.append(f"h{previous} -> h{h['level']} {h['text']!r}")
        previous = h["level"]
    check(f"{tag}: no skipped heading level", lambda: (not skips, skips))
    # The confirm dialogs carry their title in the markup; the drawer's title is filled when it opens (checked there).
    unnamed = [
        d["id"]
        for d in result["dialogs"]
        if d["id"].startswith("nbp-") and d["id"] != "nbp-drawer" and not d["resolved"]
    ]
    check(f"{tag}: dialogs are named", lambda: (not unnamed, unnamed))
    return result


def contrast_check(page, key, lang, theme):
    result = audit(page)
    check(
        f"{key} [{lang}/{theme}]: text contrast >= 4.5:1 (3:1 large) for the plugin's content",
        lambda: (not result["contrast"], json.dumps(result["contrast"][:6])),
    )


with sync_playwright() as pw:
    browser = launch(pw)

    # ================================================================ 1. structure and contrast, en/tr x light/dark
    for lang in ("en", "tr"):
        for theme in ("light", "dark"):
            ctx_admin, page = new_context(browser, SESSION, "admin", lang, theme, DESKTOP)
            ctx_worker, worker = new_context(browser, SESSION, "m5_worker", lang, theme, DESKTOP)
            for key, (_, who) in PAGES.items():
                p = worker if who == "m5_worker" else page
                if theme == "light":
                    structure_checks(p, key, lang)
                else:
                    go(p, page_url(p, key))
                contrast_check(p, key, lang, theme)
            ctx_admin.close()
            ctx_worker.close()

    # ================================================================ 2. keyboard (English, light)
    ctx, page = new_context(browser, SESSION, "admin", "en", "light", DESKTOP)
    for key in (
        "kanban",
        "calendar",
        "my-work",
        "task",
        "planned-change",
        "plan-form",
        "feed-tokens",
        "feed-token-add",
    ):
        who = "m5_worker" if key == "my-work" else "admin"
        c2 = None
        p = page
        if who != "admin":
            c2, p = new_context(browser, SESSION, who, "en", "light", DESKTOP)
        go(p, page_url(p, key))
        focusables, reached, styles, trap, left = tab_walk(p)
        missing = [f["sig"] for f in focusables if f["i"] not in set(reached)]
        order = list(reached)
        check(
            f"{key}: Tab reaches every control of the page content ({len(focusables)})",
            lambda: (not missing, missing[:8]),
        )
        check(f"{key}: Tab order follows the document order", lambda: (order == sorted(order), order[:30]))
        check(
            f"{key}: no keyboard trap and no positive tabindex",
            lambda: (
                not trap and not any(f["positive"] for f in focusables),
                [f["sig"] for f in focusables if f["positive"]],
            ),
        )
        invisible = [focusables[i]["sig"] for i, s in styles.items() if not s["indicator"]]
        check(f"{key}: every focused control shows a focus indicator", lambda: (not invisible, invisible[:8]))
        if c2:
            c2.close()

    # ---- the card menu, the drawer and the board's live regions
    go(page, KANBAN)
    check(
        "kanban: the board announces through polite live regions (messages and count)",
        lambda: (
            page.evaluate(
                "() => { const m = document.getElementById('nbp-board-messages'), c = document.getElementById('nbp-board-count');"
                " return !!(m && c && m.getAttribute('aria-live') === 'polite' && m.getAttribute('role') === 'status'"
                " && c.getAttribute('aria-live') === 'polite'); }"
            ),
            "",
        ),
    )
    check(
        "kanban: the columns' scroll region is a named, focusable region",
        lambda: (
            page.evaluate(
                "() => { const r = document.querySelector('.nbp-columns'); return !!r && r.tabIndex === 0 && !!r.getAttribute('aria-label'); }"
            ),
            "",
        ),
    )
    card = page.locator(f"[data-testid=kanban-card][data-pk='{IDS['k_hotel']}']").first
    menu = card.locator("[data-testid=kanban-card-menu]")
    menu.focus()
    page.keyboard.press("Enter")
    opened = card.locator(".nbp-move-form.show")
    check("kanban: the card menu opens with Enter and lists the columns", lambda: (opened.count() == 1, opened.count()))
    first_item = opened.locator("button[data-move=status]").first
    page.keyboard.press("ArrowDown")
    check(
        "kanban: ArrowDown moves the focus into the 'Move to' menu",
        lambda: (page.evaluate("() => document.activeElement.closest('.nbp-move-form') !== null"), ""),
    )
    target = first_item.inner_text().strip()
    with page.expect_response(lambda r: "/move/" in r.url, timeout=8000) as info:
        page.keyboard.press("Enter")
    check(
        "kanban: 'Move to' with the keyboard moves the card",
        lambda: (info.value.status in (200, 204), info.value.status),
    )
    wait_js(page, "() => document.getElementById('nbp-board-messages').textContent.trim().length > 0")
    announced = page.locator("#nbp-board-messages").inner_text().strip()
    check("kanban: the move is announced in the live region", lambda: (bool(announced), announced))
    count_names = page.eval_on_selector_all(".nbp-column-count", "els => els.map(e => e.getAttribute('aria-label'))")
    check("kanban: column counts have accessible names", lambda: (all(count_names), count_names))

    # the drawer from the keyboard
    opener = page.locator(f"[data-testid=kanban-card][data-pk='{IDS['k_alpha']}'] .nbp-card-title").first
    opener.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
    wait_js(
        page, "() => { const d = document.getElementById('nbp-drawer'); return d.contains(document.activeElement); }"
    )
    named = re.search(r'dialog "([^"]+)"', page.locator("#nbp-drawer").aria_snapshot())
    named = named.group(1) if named else ""
    check("drawer: opens from the keyboard and the dialog has an accessible name", lambda: (bool(named), named))
    check(
        "drawer: the body is a polite live region",
        lambda: (
            page.evaluate("() => document.getElementById('nbp-drawer-body').getAttribute('aria-live') === 'polite'"),
            "",
        ),
    )
    inside = []
    for _ in range(60):
        page.keyboard.press("Tab")
        inside.append(page.evaluate(OUTSIDE_DRAWER_JS))
    check(
        "drawer: Tab never reaches the page behind it (focus is trapped while it is open)",
        lambda: (not any(inside), inside.count(True)),
    )
    back = []
    for _ in range(60):
        page.keyboard.press("Shift+Tab")
        back.append(page.evaluate(OUTSIDE_DRAWER_JS))
    check("drawer: Shift+Tab never reaches the page behind it either", lambda: (not any(back), back.count(True)))
    drawer_controls = page.evaluate(
        "() => [...document.querySelectorAll('#nbp-drawer-body input:not([type=hidden]), #nbp-drawer-body select,"
        " #nbp-drawer-body textarea, #nbp-drawer-body button, #nbp-drawer-body a[href]')]"
        ".filter(e => e.getClientRects().length).map(e => ({"
        "n: (e.labels && e.labels.length ? e.labels[0].textContent : '') || e.getAttribute('aria-label') || e.textContent || e.title || '', t: e.tagName}))"
    )
    nameless = [c for c in drawer_controls if not c["n"].strip()]
    check("drawer: every control in the drawer has a name", lambda: (not nameless, nameless[:5]))
    page.keyboard.press("Escape")
    wait_js(page, "() => !document.getElementById('nbp-drawer').open")
    check(
        "drawer: Escape closes it and the focus returns to the card's link",
        lambda: (
            page.evaluate(
                f"() => document.activeElement && document.activeElement.closest('[data-pk=\"{IDS['k_alpha']}\"]') !== null"
            ),
            page.evaluate("() => document.activeElement ? document.activeElement.outerHTML.slice(0, 80) : 'none'"),
        ),
    )
    ctx.close()

    # ================================================================ 3. Turkish names are translated
    ctx, page = new_context(browser, SESSION, "admin", "tr", "light", DESKTOP)
    for key in ("kanban", "task", "calendar", "feed-tokens"):
        go(page, page_url(page, key))
        names = page.evaluate(
            """(core) => [...document.querySelectorAll('.page-body [aria-label], .page-body [title], .page-body .visually-hidden')]
            .filter(e => !e.closest(core)).map(e => (e.getAttribute('aria-label') || e.getAttribute('title') || e.textContent).trim())""",
            CORE_SELECTORS,
        )
        untranslated = sorted({n for n in names if ENGLISH_WORDS.search(n) and not re.search(r"[çğıöşüÇĞİÖŞÜ]", n)})
        # Task titles and other user data stay as entered (the fixtures are English); only plugin phrases are judged.
        # CORE: the row-action buttons of NetBox's own tables carry untranslated aria-labels ("Edit", "Delete").
        core_labels = {"Edit", "Delete", "Changelog", "Clone", "Export", "Bookmark"}
        phrases = [
            n for n in untranslated if n not in core_labels and not n.startswith(("K ", "M5 ", "M6 ", "E2E", "e2e"))
        ]
        check(
            f"{key} [tr]: aria-labels, titles and visually-hidden texts are translated",
            lambda: (not phrases, phrases[:8]),
        )
    ctx.close()

    # ================================================================ 4. mobile: 768x1024 and 375x812 (en and tr)
    for viewport in (TABLET, PHONE):
        label = f"{viewport[0]}x{viewport[1]}"
        for lang in ("en", "tr"):
            ctx_a, page = new_context(browser, SESSION, "admin", lang, "light", viewport)
            ctx_w, worker = new_context(browser, SESSION, "m5_worker", lang, "light", viewport)
            for key, (_, who) in PAGES.items():
                p = worker if who == "m5_worker" else page
                go(p, page_url(p, key))
                over = p.evaluate(OVERFLOW_JS, CORE_SELECTORS)
                check(
                    f"{key} [{label}/{lang}]: no plugin content wider than the screen",
                    lambda: (not over["wide"], over["wide"]),
                )
                # The document itself must not scroll sideways either.
                check(
                    f"{key} [{label}/{lang}]: the page does not scroll horizontally",
                    lambda: (over["scroll"] <= over["client"] + 1, over),
                )
                if lang == "en":
                    small = p.evaluate(SMALL_TARGETS_JS, CORE_SELECTORS)
                    check(f"{key} [{label}]: tap targets are at least 24x24 px", lambda: (not small, small[:6]))
            ctx_a.close()
            ctx_w.close()

        # ---- usability on this viewport (English)
        ctx, page = new_context(browser, SESSION, "admin", "en", "light", viewport)
        go(page, KANBAN)
        scroller = page.evaluate(
            "() => { const r = document.querySelector('.nbp-columns'); return {scrolls: r.scrollWidth > r.clientWidth, w: r.clientWidth}; }"
        )
        check(
            f"kanban [{label}]: the columns scroll sideways inside their own region",
            lambda: (scroller["scrolls"], scroller),
        )
        page.evaluate("() => document.querySelector('.nbp-columns').scrollTo({left: 0})")
        link = page.locator(f"[data-testid=kanban-card][data-pk='{IDS['k_alpha']}'] .nbp-card-title").first
        link.scroll_into_view_if_needed()
        link.click()
        page.wait_for_selector("dialog#nbp-drawer[open] .nbp-drawer-inner", timeout=8000)
        wait_js(page, "() => document.getElementById('nbp-drawer-body').getAttribute('aria-busy') !== 'true'")
        box = page.evaluate(
            "() => { const r = document.getElementById('nbp-drawer').getBoundingClientRect();"
            " return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: innerWidth, h: innerHeight}; }"
        )
        check(
            f"drawer [{label}]: fits the screen",
            lambda: (box["l"] >= -1 and box["r"] <= box["w"] + 1 and box["t"] >= -1 and box["b"] <= box["h"] + 1, box),
        )
        controls = page.evaluate(
            "() => [...document.querySelectorAll('#nbp-drawer-body input:not([type=hidden]), #nbp-drawer-body select,"
            " #nbp-drawer-body textarea, #nbp-drawer-body button, #nbp-drawer-body a[href]')]"
            ".filter(e => e.getClientRects().length).map(e => { const r = e.getBoundingClientRect();"
            " return {n: e.id || e.name || e.textContent.trim().slice(0, 20), r: r.right, l: r.left}; })"
        )
        beyond = [c for c in controls if c["r"] > box["w"] + 1 or c["l"] < -1]
        check(f"drawer [{label}]: its controls are inside the screen width", lambda: (not beyond, beyond[:5]))
        close = page.locator(
            "#nbp-drawer [data-testid=drawer-close], #nbp-drawer .btn-close, #nbp-drawer [data-nbp-close]"
        ).first
        check(
            f"drawer [{label}]: a visible close button exists", lambda: (close.count() > 0 and close.is_visible(), "")
        )
        scrolled = page.evaluate(
            "() => { const b = document.querySelector('#nbp-drawer .nbp-drawer-inner'); const s = [b, ...b.querySelectorAll('*')]"
            ".find(e => e.scrollHeight > e.clientHeight + 1 && ['auto','scroll'].includes(getComputedStyle(e).overflowY));"
            " return !!s || b.scrollHeight <= b.getBoundingClientRect().height + 1; }"
        )
        check(f"drawer [{label}]: its content scrolls when taller than the screen", lambda: (scrolled, ""))
        page.keyboard.press("Escape")
        wait_js(page, "() => !document.getElementById('nbp-drawer').open")
        screenshot(page, f"kanban-{label}")

        go(page, f"{ROOT}/calendar/")
        wait_js(page, "() => document.querySelector('.fc-view, .fc') !== null")
        toolbar = page.evaluate(
            "() => [...document.querySelectorAll('.fc-toolbar button')].filter(b => b.getClientRects().length)"
            ".map(b => { const r = b.getBoundingClientRect(); return {t: b.textContent.trim() || b.title, ok: r.left >= -1 && r.right <= innerWidth + 1}; })"
        )
        check(
            f"calendar [{label}]: toolbar buttons are inside the screen",
            lambda: (toolbar and all(b["ok"] for b in toolbar), toolbar),
        )
        overlap = page.evaluate(
            """() => { const a = document.querySelector('h1.page-title').getBoundingClientRect();
                const b = document.querySelector('#nbp-calendar-timezone, .page-header .badge');
                if (!b) return null; const r = b.getBoundingClientRect();
                return a.left < r.right && r.left < a.right && a.top < r.bottom && r.top < a.bottom; }"""
        )
        check(
            f"calendar [{label}]: the time zone badge does not cover the page title",
            lambda: (overlap is False, overlap),
        )
        screenshot(page, f"calendar-{label}")

        url = page_url(page, "plan-form")
        go(page, url)
        submit = page.locator("[data-testid=pc-plan-submit]").first
        submit.scroll_into_view_if_needed()
        in_view = page.evaluate(
            "() => { const r = document.querySelector('[data-testid=pc-plan-submit]').getBoundingClientRect();"
            " return r.left >= 0 && r.right <= innerWidth && r.width >= 24; }"
        )
        check(f"plan form [{label}]: the submit button can be reached on screen", lambda: (in_view, ""))
        screenshot(page, f"plan-form-{label}")
        ctx.close()

        ctx, worker = new_context(browser, SESSION, "m5_worker", "en", "light", viewport)
        go(worker, f"{ROOT}/my-work/")
        row = worker.locator("[data-testid=my-work-row]").first
        row.scroll_into_view_if_needed()
        rect = row.bounding_box()
        check(
            f"my work [{label}]: rows fit the screen width",
            lambda: (rect is not None and rect["x"] >= -1 and rect["x"] + rect["width"] <= viewport[0] + 1, rect),
        )
        screenshot(worker, f"my-work-{label}")
        ctx.close()

    browser.close()

finish("m7")
