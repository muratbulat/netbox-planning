"""
Shared helpers for the browser suites (tests/e2e/README.md).

Safety: the suites only talk to the isolated server started by ``e2e.sh`` on 127.0.0.1:$NBP_E2E_PORT. Before any
browser starts, ``guard()`` checks that the server answers with the isolated configuration's cookie names (a live
NetBox sets the default names) and refuses port 8000. Sessions exist only for the synthetic users of the isolated
database; they are read from the state directory outside the repository and never written to the outputs.
"""

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

E2E_DIR = Path(__file__).resolve().parent
PORT = int(os.environ.get("NBP_E2E_PORT", "8010"))
BASE = f"http://127.0.0.1:{PORT}"
OUTPUT = Path(os.environ.get("NBP_E2E_OUT", E2E_DIR / "output"))
HEADLESS = "--headed" not in sys.argv
COOKIE = "nbp_e2e_sessionid"
CSRF_COOKIE = "nbp_e2e_csrftoken"

results, console_errors, failed_requests = [], [], []


# ------------------------------------------------------------------ shell access to the isolated instance
def e2e(*args, stdin=None):
    """Run ``e2e.sh <args>`` (native Linux, in NetBox-Lab) and return its stdout; the NBP_E2E_* environment is
    inherited."""
    command = ["bash", str(E2E_DIR / "e2e.sh"), *args]
    return subprocess.run(command, input=stdin, capture_output=True, text=True, check=True).stdout


def shell(code):
    """Run Django shell code on the isolated database (the overlay refuses any other database)."""
    return e2e("shell", stdin=code)


def seed():
    return json.loads(re.search(r"^SEED (\{.*\})$", e2e("seed"), re.M).group(1))


def sessions():
    return json.loads(e2e("sessions"))


def guard():
    """Refuse to run against anything but the isolated server."""
    if PORT in (80, 443, 8000):
        raise SystemExit(f"refusing port {PORT}")
    with urllib.request.urlopen(f"{BASE}/login/", timeout=10) as response:
        cookies = " ".join(response.headers.get_all("Set-Cookie") or [])
    if f"{CSRF_COOKIE}=" not in cookies:
        raise SystemExit(f"{BASE} is not the isolated e2e server (no {CSRF_COOKIE} cookie); start it with e2e.sh start")


# ------------------------------------------------------------------ results
def record(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{str(detail)[:200]}]" if detail else ""), flush=True)


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:  # noqa: BLE001
        ok, detail = False, f"{type(e).__name__}: {e}"
    record(name, ok, detail)


def output_dir(suite):
    path = OUTPUT / suite
    path.mkdir(parents=True, exist_ok=True)
    return path


def finish(suite, expected_console=()):
    """Write results JSON and exit non-zero on any failed check or unexpected console error."""
    unexpected = [e for e in console_errors if not any(p in e for p in expected_console)]
    summary = {
        "results": results,
        "console_errors": console_errors,
        "unexpected_console_errors": unexpected,
        "failed_requests": failed_requests,
    }
    (output_dir(suite) / "results.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), "utf-8")
    passed = sum(r["ok"] for r in results)
    print(
        f"\n{suite}: {passed}/{len(results)} passed; console errors {len(console_errors)} "
        f"({len(unexpected)} unexpected); failed requests {len(failed_requests)}"
    )
    for line in unexpected + failed_requests:
        print("  ", line)
    if not results:
        print(f"{suite}: no checks ran", file=sys.stderr)
    sys.exit(0 if results and passed == len(results) and not unexpected and not failed_requests else 1)


# ------------------------------------------------------------------ browser
def launch(playwright):
    return playwright.chromium.launch(executable_path=os.environ.get("NBP_E2E_CHROMIUM") or None, headless=HEADLESS)


def new_context(browser, session, who, language="en", theme="light", viewport=(1440, 1000), timezone_id=None):
    """A fresh browser context logged in as an isolated user, with NetBox language and colour mode set (and, if
    given, the browser's time zone)."""
    ctx = browser.new_context(
        viewport={"width": viewport[0], "height": viewport[1]}, locale="en-US", timezone_id=timezone_id
    )
    ctx.add_cookies(
        [
            {"name": session["cookie"], "value": session[who], "url": BASE},
            {"name": "django_language", "value": language, "url": BASE},
        ]
    )
    ctx.add_init_script(f"localStorage.setItem('netbox-color-mode', '{theme}')")
    page = ctx.new_page()
    tag = f"[{who}/{language}/{theme}]"
    page.on("console", lambda m: m.type == "error" and console_errors.append(f"{tag} {page.url} :: {m.text}"))
    page.on("pageerror", lambda e: console_errors.append(f"{tag} {page.url} :: pageerror {e}"))

    def on_response(r):
        if r.status >= 500 or (r.status >= 400 and "/static/" in r.url):
            failed_requests.append(f"{tag} {r.request.method} {r.url} :: {r.status}")

    page.on("response", on_response)
    return ctx, page


def pick(page, field, text, option_text=None):
    """Choose an option in a NetBox TomSelect field by typing and clicking the matching option."""
    wrapper = page.locator(f"#id_{field}").locator("xpath=following-sibling::div[contains(@class,'ts-wrapper')]").first
    wrapper.locator("input").first.focus()
    page.keyboard.type(text, delay=20)
    option = page.locator(".ts-dropdown:visible .option", has_text=option_text or text).first
    option.wait_for(timeout=8000)
    option.click()
    page.keyboard.press("Escape")
    page.locator("h1.page-title").first.click()  # close any open dropdown
    page.locator(".ts-dropdown:visible").first.wait_for(state="hidden", timeout=5000)


def submit(page):
    page.keyboard.press("Escape")  # close a date picker popup that can overlay the sticky submit bar
    button = page.locator(
        "button[type=submit][name='_create']:visible, button[type=submit][name='_update']:visible"
    ).first
    try:
        button.click(timeout=5000)
    except Exception:  # noqa: BLE001
        button.evaluate("b => b.click()")
    page.wait_for_load_state("networkidle")


# ------------------------------------------------------------------ condition-based waits (no fixed sleeps)
class WaitTimeout(AssertionError):
    """A condition-based wait did not see its condition in time: the check (or the suite) fails at once."""


def _timed_out(what, timeout, error):
    record(f"wait: {what[:100]}", False, f"not true within {timeout} ms")
    raise WaitTimeout(f"not true within {timeout} ms: {what[:200]}") from error


def wait_js(page, expression, arg=None, timeout=8000):
    """Wait until the page expression is truthy; on timeout record a failure and raise ``WaitTimeout``.

    A later step must never run against a page that did not reach the state it needs (a silent timeout only showed up
    as a confusing failure further on). Use ``probe_js`` where a timeout is an expected outcome."""
    try:
        page.wait_for_function(expression, arg=arg, timeout=timeout)
    except PlaywrightTimeoutError as error:
        _timed_out(" ".join(expression.split()), timeout, error)
    return True


def probe_js(page, expression, arg=None, timeout=8000):
    """True when the page expression becomes truthy within the timeout, False otherwise: only for waits whose
    timeout is an expected outcome (a drag that never starts on a locked card)."""
    try:
        page.wait_for_function(expression, arg=arg, timeout=timeout)
        return True
    except PlaywrightTimeoutError:
        return False


def htmx_idle(page, timeout=8000):
    """Wait until no HTMX request, swap or settle is in progress (htmx marks them with these classes)."""
    next_frame(page)
    return wait_js(page, "!document.querySelector('.htmx-request, .htmx-swapping, .htmx-settling')", timeout=timeout)


def next_frame(page, frames=2):
    """Let the page paint: resolves after ``frames`` animation frames (synchronous handlers have run)."""
    page.evaluate(
        """n => new Promise(resolve => { const step = k => k ? requestAnimationFrame(() => step(k - 1)) : resolve();
            step(n); })""",
        frames,
    )


def mark_seen(page, selector):
    """Mark the elements matching ``selector`` as seen; ``wait_new`` then waits for one that was not there."""
    page.evaluate("s => document.querySelectorAll(s).forEach(e => { e.dataset.e2eSeen = '1'; })", selector)


def wait_new(page, selector, timeout=8000):
    """Wait for an element matching ``selector`` that appeared after ``mark_seen`` and return its text; on timeout
    record a failure and raise ``WaitTimeout``."""
    try:
        handle = page.wait_for_function(
            "s => { const e = [...document.querySelectorAll(s)].find(x => !x.dataset.e2eSeen);"
            " return e ? e.textContent.trim() || ' ' : null; }",
            arg=selector,
            timeout=timeout,
        )
    except PlaywrightTimeoutError as error:
        _timed_out(f"new {selector}", timeout, error)
    return handle.json_value()


def h1(page):
    return page.locator("h1.page-title").first.inner_text().strip()


def csrf_headers(page):
    token = next(c["value"] for c in page.context.cookies(BASE) if c["name"] == CSRF_COOKIE)
    return {"X-CSRFToken": token, "Referer": BASE + "/"}
