#!/usr/bin/env python3
"""
Release-gate verification used by CI (and runnable locally before tagging).

Two independent checks, run separately so a failure clearly states which
release requirement was violated:

  verify_release.py versions [--tag vX.Y.Z]
      pyproject.toml [project.version], netbox_planning.__version__ and the
      latest CHANGELOG.md entry must all agree.
      With --tag, the tag (vX.Y.Z) must also match.

  verify_release.py package <path-to-wheel-or-sdist> [...]
      Each archive must contain the netbox_planning package and its
      migrations, and (sdist only) LICENSE and NOTICE. Extend
      REQUIRED_PACKAGE_SUBSTRINGS as templates and static files land.

  verify_release.py same-contents <archive> <reference archive>
      Both archives (two wheels or two sdists) must hold the same files with
      the same bytes. Build-tool records that differ between setuptools
      versions are compared by meaning: wheel WHEEL and RECORD are skipped
      (RECORD only hashes the compared files), METADATA / PKG-INFO are compared
      header by header without Metadata-Version and Generator. The release
      workflow uses it to prove that the files attached to a GitHub release
      are a build of the tagged commit.

Exit status is non-zero on any mismatch; CI treats that as a release gate
failure. This script ships only in the source tree (see pyproject.toml
`tool.setuptools.packages.find` excludes `tools*`) and is never installed.
"""

from __future__ import annotations

import argparse
import re
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("FAIL: could not find [project].version in pyproject.toml")
    return m.group(1)


def _read_init_fallback_version() -> str:
    text = (ROOT / "netbox_planning" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'(?m)^\s*__version__\s*=\s*"([^"]+)"\s*$', text)
    if not m:
        raise SystemExit("FAIL: could not find __version__ in netbox_planning/__init__.py")
    return m.group(1)


def _read_latest_changelog_version() -> str:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(r"(?m)^## \[(\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?)\]", text)
    if not m:
        raise SystemExit("FAIL: could not find a '## [X.Y.Z]' (PEP 440) entry in CHANGELOG.md")
    return m.group(1)


def check_versions(tag: str | None) -> int:
    pyproject_v = _read_pyproject_version()
    init_v = _read_init_fallback_version()
    changelog_v = _read_latest_changelog_version()

    problems = []
    if pyproject_v != init_v:
        problems.append(f"pyproject.toml version ({pyproject_v}) != netbox_planning.__version__ ({init_v})")
    if pyproject_v != changelog_v:
        problems.append(f"pyproject.toml version ({pyproject_v}) != latest CHANGELOG.md entry ([{changelog_v}])")
    if tag is not None:
        tag_v = tag[1:] if tag.startswith("v") else tag
        if tag_v != pyproject_v:
            problems.append(f"git tag ({tag}) != pyproject.toml version ({pyproject_v})")

    if problems:
        print("FAIL: version metadata is inconsistent:")
        for p in problems:
            print(f"  - {p}")
        return 1

    print(
        f"OK: version {pyproject_v} is consistent across pyproject.toml, __init__.py, and CHANGELOG.md"
        + (f", and matches tag {tag}" if tag else "")
    )
    return 0


REQUIRED_PACKAGE_SUBSTRINGS = [
    "netbox_planning/__init__.py",
    "netbox_planning/migrations/__init__.py",
    "netbox_planning/migrations/0001_initial.py",
    "netbox_planning/models/tasks.py",
    "netbox_planning/api/serializers.py",
    "netbox_planning/navigation.py",
    "netbox_planning/search.py",
    "netbox_planning/tests/query_counts.json",
    # Translation catalogs: sources and compiled files (Django loads only the .mo).
    "netbox_planning/locale/en/LC_MESSAGES/django.po",
    "netbox_planning/locale/en/LC_MESSAGES/django.mo",
    "netbox_planning/locale/tr/LC_MESSAGES/django.po",
    "netbox_planning/locale/tr/LC_MESSAGES/django.mo",
    # Calendar (M4): service, page, script and the vendored FullCalendar bundle (no CDN at runtime).
    "netbox_planning/services/calendar.py",
    "netbox_planning/services/conflicts.py",
    "netbox_planning/services/maintenance.py",
    "netbox_planning/template_content.py",
    "netbox_planning/templates/netbox_planning/inc/upcoming_maintenance.html",
    "netbox_planning/models/maintenance.py",
    "netbox_planning/migrations/0003_maintenance_windows.py",
    "netbox_planning/templates/netbox_planning/panels/schedule_warnings.html",
    "netbox_planning/templates/netbox_planning/calendar.html",
    "netbox_planning/static/netbox_planning/js/calendar.js",
    "netbox_planning/static/netbox_planning/css/calendar.css",
    "netbox_planning/static/netbox_planning/vendor/fullcalendar/index.global.min.js",
    "netbox_planning/static/netbox_planning/vendor/fullcalendar/locales-all.global.min.js",
    "netbox_planning/static/netbox_planning/vendor/fullcalendar/LICENSE.md",
    # Kanban board and task drawer (M3): views, services, templates, scripts, styles and the vendored SortableJS.
    "netbox_planning/kanban_views.py",
    "netbox_planning/services/board.py",
    "netbox_planning/utils/schedule.py",
    "netbox_planning/templates/netbox_planning/board_kanban.html",
    "netbox_planning/templates/netbox_planning/inc/kanban_card.html",
    "netbox_planning/templates/netbox_planning/inc/kanban_cards.html",
    "netbox_planning/templates/netbox_planning/inc/task_drawer.html",
    "netbox_planning/templates/netbox_planning/inc/task_drawer_shell.html",
    "netbox_planning/static/netbox_planning/js/board.js",
    "netbox_planning/static/netbox_planning/js/drawer.js",
    "netbox_planning/static/netbox_planning/css/board.css",
    "netbox_planning/static/netbox_planning/css/drawer.css",
    "netbox_planning/static/netbox_planning/vendor/sortablejs/Sortable.min.js",
    "netbox_planning/static/netbox_planning/vendor/sortablejs/LICENSE",
    # Object integration (M2): GraphQL, the integration API, link services, deletion cleanup, the Tasks tab.
    "netbox_planning/graphql/__init__.py",
    "netbox_planning/graphql/types.py",
    "netbox_planning/graphql/filters.py",
    "netbox_planning/graphql/schema.py",
    "netbox_planning/integration.py",
    "netbox_planning/services/linking.py",
    "netbox_planning/services/tasks.py",
    "netbox_planning/signals.py",
    "netbox_planning/utils/context.py",
    "netbox_planning/templates/netbox_planning/object_tasks.html",
    "netbox_planning/templates/netbox_planning/inc/add_task_button.html",
    # My work, notifications, feeds (M5): backend paths (the lead adds the other agents' files at integration).
    "netbox_planning/events.py",
    "netbox_planning/jobs.py",
    "netbox_planning/models/personal.py",
    "netbox_planning/migrations/0004_m5_personal_state.py",
    "netbox_planning/services/feeds.py",
    "netbox_planning/services/my_work.py",
    "netbox_planning/services/notifications.py",
    "netbox_planning/services/visibility.py",
    "netbox_planning/templates/netbox_planning/email/task.txt",
    "netbox_planning/templates/netbox_planning/email/reminder.txt",
    "netbox_planning/templates/netbox_planning/email/base.html",
    "netbox_planning/templates/netbox_planning/email/_row.html",
    "netbox_planning/templates/netbox_planning/email/task.html",
    "netbox_planning/templates/netbox_planning/email/reminder.html",
    "netbox_planning/migrations/0005_feed_token_all_boards.py",
    # M5 frontend and integration paths.
    "netbox_planning/widgets.py",
    "netbox_planning/my_work_views.py",
    "netbox_planning/feed_token_views.py",
    "netbox_planning/feed_views.py",
    "netbox_planning/alert_views.py",
    "netbox_planning/forms_m5.py",
    "netbox_planning/api/feed_views.py",
    "netbox_planning/templates/netbox_planning/my_work.html",
    "netbox_planning/templates/netbox_planning/inc/my_work_bucket.html",
    "netbox_planning/templates/netbox_planning/inc/my_work_row.html",
    "netbox_planning/templates/netbox_planning/inc/overdue_alert.html",
    "netbox_planning/templates/netbox_planning/feed_tokens.html",
    "netbox_planning/templates/netbox_planning/feed_token_add.html",
    "netbox_planning/templates/netbox_planning/feed_token_created.html",
    "netbox_planning/templates/netbox_planning/widgets/my_tasks.html",
    "netbox_planning/static/netbox_planning/css/my_work.css",
    "netbox_planning/static/netbox_planning/js/my_work.js",
]
REQUIRED_WHEEL_SUBSTRINGS = [*REQUIRED_PACKAGE_SUBSTRINGS, ".dist-info/METADATA"]
REQUIRED_SDIST_SUBSTRINGS = [*REQUIRED_PACKAGE_SUBSTRINGS, "LICENSE", "NOTICE", "PKG-INFO"]
# Browser-test captures and local state must never ship (tests/e2e/README.md).
FORBIDDEN_SUBSTRINGS = ["tests/e2e/output/", "sessions.json", ".har", "state.json", "server.log", "server.pid"]


def _archive_names(path: Path) -> list[str]:
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as zf:
            return zf.namelist()
    if path.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(path, "r:gz") as tf:
            return tf.getnames()
    raise SystemExit(f"FAIL: unrecognized archive type: {path}")


def check_package(paths: list[str]) -> int:
    overall_ok = True
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            print(f"FAIL: {path} does not exist")
            overall_ok = False
            continue

        names = _archive_names(path)
        required = REQUIRED_WHEEL_SUBSTRINGS if path.suffix == ".whl" else REQUIRED_SDIST_SUBSTRINGS

        missing = [req for req in required if not any(req in name for name in names)]
        forbidden = sorted({name for name in names for bad in FORBIDDEN_SUBSTRINGS if bad in name})
        if forbidden:
            print(f"FAIL: {path.name} contains files that must not ship:")
            for name in forbidden:
                print(f"  - {name}")
            overall_ok = False
        if missing:
            print(f"FAIL: {path.name} is missing required content:")
            for m in missing:
                print(f"  - {m}")
            overall_ok = False
        else:
            print(f"OK: {path.name} contains all {len(required)} required paths ({len(names)} entries total)")

    return 0 if overall_ok else 1


def _archive_files(path: Path) -> dict[str, bytes]:
    """Archive members as {path without the top-level sdist directory: bytes}."""
    files: dict[str, bytes] = {}
    if path.name.endswith(".whl"):
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    files[info.filename] = zf.read(info)
    else:
        with tarfile.open(path, "r:gz") as tf:
            for member in tf.getmembers():
                if member.isfile():
                    name = member.name.split("/", 1)[1] if "/" in member.name else member.name
                    files[name] = tf.extractfile(member).read()
    return files


_BUILD_RECORDS = re.compile(r"\.dist-info/(WHEEL|RECORD)$")
_METADATA = re.compile(r"(\.dist-info/METADATA|(^|/)PKG-INFO)$")
_IGNORED_HEADERS = {"metadata-version", "generator"}


def _metadata_meaning(raw: bytes) -> tuple:
    header, _, body = raw.decode("utf-8").partition("\n\n")
    lines = [ln for ln in header.splitlines() if ":" in ln and ln.split(":", 1)[0].lower() not in _IGNORED_HEADERS]
    return tuple(sorted(lines)), body.strip()


def check_same_contents(path: str, reference: str) -> int:
    a, b = _archive_files(Path(path)), _archive_files(Path(reference))
    problems = []
    for name in sorted(set(a) | set(b)):
        if _BUILD_RECORDS.search(name):
            continue
        if name not in a or name not in b:
            problems.append(f"only in {'reference' if name not in a else Path(path).name}: {name}")
        elif _METADATA.search(name):
            if _metadata_meaning(a[name]) != _metadata_meaning(b[name]):
                problems.append(f"metadata differs: {name}")
        elif a[name] != b[name]:
            problems.append(f"content differs: {name}")
    if problems:
        print(f"FAIL: {Path(path).name} and {Path(reference).name} differ:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"OK: {Path(path).name} has the same {len(a)} files as {reference}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_versions = sub.add_parser("versions", help="Check version consistency across the repo")
    p_versions.add_argument("--tag", default=None, help="Git tag (e.g. v1.0.0) to also validate against")

    p_package = sub.add_parser("package", help="Check built wheel/sdist contents")
    p_package.add_argument("paths", nargs="+", help="Path(s) to .whl / .tar.gz files")

    p_same = sub.add_parser("same-contents", help="Check that two wheels or two sdists hold the same files")
    p_same.add_argument("path", help="Archive to check (e.g. the file attached to a release)")
    p_same.add_argument("reference", help="Reference archive (e.g. a rebuild of the tagged commit)")

    args = parser.parse_args()

    if args.command == "versions":
        return check_versions(args.tag)
    if args.command == "package":
        return check_package(args.paths)
    if args.command == "same-contents":
        return check_same_contents(args.path, args.reference)
    return 1


if __name__ == "__main__":
    sys.exit(main())
