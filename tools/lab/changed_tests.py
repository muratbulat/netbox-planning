#!/usr/bin/env python3
"""Choose the tests that cover a change, and flag the parts that need a security review.

    python3 tools/lab/changed_tests.py [--base REF] [--run SLOT] [--wheel] [-v]

The change is everything between the merge base of REF (default ``main``) and the working tree, untracked files
included. For each changed file:

- ``tests/test_*.py`` runs itself; ``tests/e2e/e2e_<suite>.py`` runs that browser suite; shared browser-test code
  (``e2e_common.py``, seeds, ``e2e.sh``) runs every browser suite.
- Models, migrations, ``__init__.py``, settings-like modules and test infrastructure (``tools/run_tests.py``,
  ``tools/lab_test.sh``) run the whole unit suite.
- Catalogues run ``tests.test_i18n`` and the browser suites that check Turkish pages.
- Any other plugin file runs the unit modules and browser suites that mention it (its module path, file name or
  stem, with ``_`` or ``-``); with no match, Python files run the whole unit suite and templates/static files every
  browser suite, so nothing goes untested by omission.
- Documentation, ``.claude/`` and other tooling run nothing.

Security review: changed files on a security boundary (API, views, services, permissions, visibility, feeds and
tokens, notifications, templates and JavaScript) and added lines that touch escaping, CSRF, permissions or
unrestricted querysets are listed whatever the file type, so frontend changes are reviewed too.

``--run SLOT`` runs the selection: ``tools/lab_test.sh SLOT <labels>`` and ``tools/lab/e2e_suites.sh <suites>``
(``--wheel`` for both against the unpacked release). The full acceptance gates still run once on the final
candidate (tools/lab/gates.sh, tools/lab/e2e_suites.sh --wheel, tools/lab/release.sh).
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS = REPO / "tests"
E2E = TESTS / "e2e"
FULL = "tests"

WHOLE_SUITE = re.compile(
    r"^netbox_planning/(models/|migrations/|__init__\.py$|choices\.py$|constants\.py$|querysets\.py$|apps\.py$)"
    r"|^tools/(run_tests\.py|lab_test\.sh|db_budget\.sh)$|^tests/(__init__|utils|base|helpers)\w*\.py$"
)
NO_TESTS = re.compile(r"^(docs/|\.claude/|README|CHANGELOG|AGENTS\.md|CLAUDE\.md|LICENSE|NOTICE|THIRD_PARTY)|\.md$")
SECURITY_PATHS = re.compile(
    r"^netbox_planning/(api/|views|.*_views\.py|services/|filtersets|forms|signals|jobs|template_content|navigation"
    r"|urls|widgets|.*visibility|.*permission|.*feed|.*token|.*notification|templates/|static/netbox_planning/js/)"
)
SECURITY_LINES = re.compile(
    r"\|\s*safe\b|mark_safe|format_html|innerHTML|outerHTML|insertAdjacentHTML|csrf|\.objects\.(all|filter|get)\("
    r"|restrict\(|has_perm|permission|token|secret|password|is_superuser|autoescape",
    re.IGNORECASE,
)


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout


def changed_files(base):
    merge_base = git("merge-base", base, "HEAD").strip()
    files = set(git("diff", "--name-only", merge_base).split())
    files |= set(git("ls-files", "--others", "--exclude-standard").split())
    return merge_base, sorted(files)


def suite_name(path):
    return Path(path).stem.removeprefix("e2e_")


def suite_files():
    """Browser suites are the e2e_*.py drivers that report through ``finish()`` (not e2e_common or the config)."""
    return [p for p in sorted(E2E.glob("e2e_*.py")) if re.search(r"^finish\(", p.read_text(encoding="utf-8"), re.M)]


def all_suites():
    return [suite_name(p) for p in suite_files()]


def sources():
    units = {f"tests.{p.stem}": p.read_text(encoding="utf-8") for p in TESTS.glob("test_*.py")}
    suites = {suite_name(p): p.read_text(encoding="utf-8") for p in suite_files()}
    return units, suites


def tokens(path):
    p = Path(path)
    found = {p.name, p.stem}
    if p.suffix == ".py":
        found.add(".".join(p.with_suffix("").parts))  # netbox_planning.services.feeds
    found |= {t.replace("_", "-") for t in list(found) if "_" in t}
    return {t for t in found if len(t) >= 4 and t not in {"__init__", "views", "utils", "base", "index"}}


def mentions(text, words):
    return any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text) for w in words)


def select(files):
    units, suites = sources()
    labels, browser, notes = set(), set(), []
    for path in files:
        if NO_TESTS.search(path):
            notes.append(f"{path}: no tests")
            continue
        if not (REPO / path).exists():
            labels.add(FULL)
            notes.append(f"{path}: deleted -> whole unit suite")
            continue
        if re.match(r"^tests/test_\w+\.py$", path):
            labels.add(f"tests.{Path(path).stem}")
            notes.append(f"{path}: itself")
        elif re.match(r"^tests/e2e/e2e_\w+\.py$", path) and suite_name(path) in all_suites():
            browser.add(suite_name(path))
            notes.append(f"{path}: browser suite {suite_name(path)}")
        elif path.startswith("tests/e2e/"):
            browser.update(all_suites())
            notes.append(f"{path}: shared browser-test code -> every browser suite")
        elif WHOLE_SUITE.search(path):
            labels.add(FULL)
            notes.append(f"{path}: core module -> whole unit suite")
        elif path.startswith("netbox_planning/locale/"):
            labels.add("tests.test_i18n")
            tr = {name for name, text in suites.items() if '"tr"' in text or "Planlama" in text}
            browser |= tr
            notes.append(f"{path}: catalogue -> tests.test_i18n, browser {sorted(tr)}")
        elif path.startswith("netbox_planning/"):
            words = tokens(path)
            hit_units = {label for label, text in units.items() if mentions(text, words)}
            hit_suites = {name for name, text in suites.items() if mentions(text, words)}
            if not hit_units and path.endswith(".py"):
                hit_units = {FULL}
            if not hit_suites and re.search(r"/(templates|static)/", path):
                hit_suites = set(all_suites())
            labels |= hit_units
            browser |= hit_suites
            notes.append(f"{path}: {sorted(hit_units) or '-'} / browser {sorted(hit_suites) or '-'}")
        else:
            notes.append(f"{path}: tooling, no tests")
    if FULL in labels:
        labels = {FULL}
    return sorted(labels), sorted(browser), notes


def security(files, merge_base):
    paths = [f for f in files if SECURITY_PATHS.search(f)]
    lines = []
    diff = git("diff", "-U0", merge_base, "--", "netbox_planning")
    current = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
        elif line.startswith("+") and not line.startswith("+++") and SECURITY_LINES.search(line):
            lines.append(f"{current}: {line[1:].strip()[:120]}")
    return paths, lines


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="main", help="compare with the merge base of this ref (default main)")
    parser.add_argument("--run", metavar="SLOT", help="run the selection on this tools/lab_test.sh slot")
    parser.add_argument("--wheel", action="store_true", help="with --run: test the unpacked release wheel")
    parser.add_argument("-v", "--verbose", action="store_true", help="show why each file selects what it does")
    args = parser.parse_args()
    merge_base, files = changed_files(args.base)
    labels, browser, notes = select(files)
    sec_paths, sec_lines = security(files, merge_base)
    print(f"changed files since {merge_base[:9]} ({args.base}): {len(files)}")
    if args.verbose:
        print("\n".join(f"  {n}" for n in notes))
    print("unit:", " ".join(labels) or "-")
    print("browser:", " ".join(browser) or "-")
    if sec_paths or sec_lines:
        print("security review:")
        print("\n".join(f"  file {p}" for p in sec_paths))
        print("\n".join(f"  line {line}" for line in sec_lines[:40]))
    if not args.run:
        return 0
    rc = 0
    env = dict(os.environ, **({"NBP_PKG": str(Path.home() / "netbox-planning-dev/site")} if args.wheel else {}))
    if labels:
        rc |= subprocess.run(["bash", str(REPO / "tools/lab_test.sh"), args.run, *labels], env=env).returncode
    if browser:
        command = ["bash", str(REPO / "tools/lab/e2e_suites.sh"), *(["--wheel"] if args.wheel else []), *browser]
        rc |= subprocess.run(command).returncode
    return 1 if rc else 0


if __name__ == "__main__":
    sys.exit(main())
