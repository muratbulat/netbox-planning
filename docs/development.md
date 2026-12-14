# Development guide

## Requirements

- Python 3.12–3.14
- A NetBox **4.7.x** checkout (tests run inside NetBox)
- PostgreSQL and Redis as required by NetBox 4.7 (PostgreSQL 15 or later)
- Optional: [`just`](https://github.com/casey/just), `pre-commit`

## 1. Set up NetBox for development

```bash
git clone --branch v4.7.7 --depth 1 https://github.com/netbox-community/netbox.git ~/netbox
python3 -m venv ~/netbox/venv
source ~/netbox/venv/bin/activate
pip install -r ~/netbox/requirements.txt
cp ~/netbox/netbox/netbox/configuration_example.py ~/netbox/netbox/netbox/configuration.py
```

Edit `configuration.py`: `ALLOWED_HOSTS = ["*"]`, `DATABASE`, `REDIS`, a
`SECRET_KEY` (`python ~/netbox/netbox/generate_secret_key.py`),
`API_TOKEN_PEPPERS = {1: "<random 50+ chars>"}`, `DEBUG = True`, and:

```python
PLUGINS = ["netbox_planning"]
PLUGINS_CONFIG = {
    "netbox_planning": {
        # see docs/architecture/ARCHITECTURE.md section 7
    },
}
```

## 2. Install the plugin in editable mode

```bash
git clone https://github.com/muratbulat/netbox-planning.git ~/netbox-planning
cd ~/netbox-planning
pip install -e ".[dev]"        # into the NetBox virtualenv
pre-commit install
```

Then:

```bash
cd ~/netbox/netbox
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 0.0.0.0:8000
python manage.py rqworker high default low     # second terminal: jobs, notifications
```

The plugin's menu appears as **Planning** once models exist (milestone M1).

## 3. Tests

```bash
export NETBOX_ROOT=~/netbox/netbox
just test                 # throwaway test database; never touches your data
just migrations-check     # models and migrations agree
just lint                 # ruff, format, compileall, vendored-asset check
```

Without `just`:

```bash
cd "$NETBOX_ROOT"
DJANGO_SETTINGS_MODULE=netbox.settings PYTHONPATH=. \
  python ~/netbox-planning/tools/run_tests.py ~/netbox-planning/tests
```

Add `--keepdb` to reuse the test database between runs.

On a NetBox server that also serves real users, run the tests as a dedicated role, not the installation's:
`tools/db_budget.sh provision netbox_planning_test 16 test_netbox_planning <password-file>` creates a login role
with `CONNECTION LIMIT 16` that owns only the test database; point a configuration overlay's `DATABASE` (`USER`,
`PASSWORD`, `NAME` and `TEST.NAME` = `test_netbox_planning`, `CONN_MAX_AGE` = 0) at it and run with
`--keepdb`. `tools/db_budget.sh run netbox_planning_test -- <test command>` checks the connection budget first,
samples the server and the live NetBox during the run, and fails if a test connection stays open. The test runner
runs serially (no `--parallel`); the concurrency tests open at most nine connections.

Parallel work (several agents or terminals at once): use `tools/lab_test.sh <slot> <labels>` instead of calling
the runner directly. Each slot has its own database (`test_nbp_<slot>`, cloned from `test_netbox_planning`) and
Redis pair; at most two runs execute at once; `netbox_planning_test` (`CONNECTION LIMIT 24`) is the global cap;
every run goes through `db_budget.sh run` with `DB_BUDGET_DB` set to the slot's database. See
[TEST_STRATEGY §6.1](architecture/TEST_STRATEGY.md).

Exit status of `tools/lab_test.sh` and `tools/run_tests.py`: 0 only if at least one test ran and none failed or
errored; 1 on failures or errors; **5 if the labels matched no tests** (a mistyped label is not a pass). In a
browser suite, a run with zero checks fails too, and `tests/e2e/e2e.sh stop` fails while connections of the e2e
role remain.

Translations: `just messages` then `just compilemessages`. On a NetBox-Lab style setup run `makemessages` with
the test configuration (`DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=planning_test_configuration
PYTHONPATH=$HOME/netbox-planning-dev/conf:<checkout>:/opt/netbox/netbox`, plus `NBP_TEST_DB`/`NBP_TEST_REDIS` of
your slot) and `python -P`. The Turkish catalogue must have no untranslated or fuzzy entries (`test_i18n`). A msgid used both as
a plain string and with a plural (`{% blocktrans count %}`) is merged by xgettext into one plural entry and the
plain lookup falls back to English: use a `context` for the counted form.

### Adding an e-mail language

1. `mkdir -p netbox_planning/locale/<lang>/LC_MESSAGES`, then `just messages`.
2. Translate every entry of the new `django.po` and run `just compilemessages`.
3. Add `("<lang>", "<name in that language>")` to `EMAIL_LANGUAGES` in
   `netbox_planning/preferences.py`.

E-mail templates are in `netbox_planning/templates/netbox_planning/email/`
(HTML and plain text of each mail); keep the two in step.

What the suite covers beyond NetBox's generic view, API and GraphQL test cases: object permissions with
constraints on every entry point (`test_permissions`, `test_m2_*`), the integration API including concurrent
calls on separate connections (`test_m2_integration`, a `TransactionTestCase`), deletion cleanup on every delete
path and on rollback (`test_m2_linking`), GraphQL restriction on nested objects and filters (`test_m2_graphql`),
query counts that must not grow with the data (`test_m2_performance`, `NBP_REPORT_QUERIES=1` prints them;
`netbox_planning/tests/query_counts.json` for the list pages), and catalogue completeness (`test_i18n`). Query
counts are measured on the test runner; they say nothing about production throughput.

### Browser tests

`tests/e2e/` holds Playwright suites (core flows, calendar, maintenance, object integration, Kanban, configuration) that run against a separate NetBox server
on `127.0.0.1:8010` with its own `*_e2e` database and synthetic data. They refuse any other database or server. Several instances can run side by side with `NBP_E2E_DB`, `NBP_E2E_PORT`, `NBP_E2E_STATE` and `NBP_E2E_REDIS_DB` (never port 8000); they share the role `netbox_planning_e2e` (limit 20) and one password file (`NBP_E2E_PWFILE`), and use `CONN_MAX_AGE = 0`. See
[tests/e2e/README.md](../tests/e2e/README.md) for setup, safety rules and teardown; `just e2e` runs all of them.

- **Fixtures for new suites**: `tests/e2e/seed.py` runs `tests/e2e/seed_m5.py` in its own namespace
  (`e2e.sh seed` sets `NBP_E2E_SEED_DIR`). The hook may use the objects created before it, must add the
  IDs it creates to `ids`, and may add users to `extra_sessions = {key: user}`; their browser sessions are written
  to `sessions.json` with the others. Later milestones can follow the same pattern.
- **Browser**: the suites run natively next to NetBox, with Playwright in its own venv (`~/pw`, see
  [tests/e2e/README.md](../tests/e2e/README.md)). `NBP_E2E_CHROMIUM=<path to chrome>` launches a specific
  Chromium executable instead of Playwright's default download.
- **Waits** are condition-based and fail at once (`wait_js`, `wait_new` raise `WaitTimeout`); `probe_js` is only
  for a wait whose timeout is an expected outcome.
- **Accessibility, keyboard and mobile review** (`tests/e2e/e2e_m7.py`, suite `m7`): Tab order and focus
  indicators, the card "Move to" menu, the drawer's focus trap and Escape, accessible names, headings, live regions,
  text contrast computed in the page (light and dark, English and Turkish) and 768x1024 / 375x812 layouts. Known
  NetBox core issues are excluded in the suite with a comment each; every other failing check is a plugin defect.
- **E-mail delivery** (`tests/e2e/e2e_mail.py`, suite `mail`): `tools/lab/smtp_sink.py` (stdlib only, binds
  127.0.0.1 on a free port, stores each message as an `.eml` file, refuses a non-loopback `--host`) receives the
  instance's mail. The instance sends to it when `NBP_E2E_EMAIL_PORT` is set (`e2e_configuration.py`; without it no
  mail server is configured, the installation's is never used). The suite saves a change, lets `e2e.sh rqworker`
  (a burst worker on the instance's own Redis database) run the queued e-mail job and the hourly reminder job, then
  checks recipients (`@example.invalid` only), subject and body language, `base_url` links, and the absence of secrets.
- **Screenshots** (`tools/lab/screenshots.py`): 1440x900 shots of a sanitized demo data set into `docs/images/`
  (Kanban light, dark and Turkish, drawer, calendar, My work, planned change, maintenance window), the user menu's
  name replaced in the page, palette-reduced with Pillow from the NetBox environment. It deletes the instance's
  other fixtures (re-seeded by every suite), so run it on an e2e instance only.

### NetBox-Lab tooling (`tools/lab/`)

Maintainer scripts for the WSL distro NetBox-Lab: native Linux only (they refuse to run elsewhere), no Windows
executables, nothing kept in temporary directories. Builds, the unpacked wheel, browser output and timelines live in
`~/netbox-planning-dev/`, backups in `~/netbox-backups/`.

| Step | Command | What it does |
|---|---|---|
| While working | `python3 tools/lab/changed_tests.py [--base <branch>] [-v] [--run <slot>]` | Unit labels and browser suites covering the changed files, and the files and added lines that need a security review (templates and JavaScript included) |
| Unit tests | `tools/lab_test.sh <slot> <labels>` (`NBP_PKG=<dir>` for a wheel) | Isolated database and Redis pair per slot, connection budget |
| Browser tests | `tools/lab/e2e_suites.sh [--wheel] [suite...]` | Start an isolated server, run the suites with `~/pw/bin/python`, stop it |
| Release | `tools/lab/release.sh <commit>` | Build from `git archive`, versions, package contents, `twine --strict`, no external URLs, wheel unpacked to `~/netbox-planning-dev/site`, isolated offline install |
| Gates | `tools/lab/gates.sh source\|wheel` | `makemigrations --check`, OpenAPI `--validate --fail-on-warn`, full unit suite |
| Backup | `tools/lab/backup.sh <installed commit> <label>` | Refuses unless the installed files match that release; dump, config, rollback copy, counts, checksums, restore test, a netbox-planning-only `RESTORE.md` |
| Deploy | `tools/lab/deploy.sh <commit> <backup dir>` | Refuses unless the commit is on `main`, release and backup checksums verify, and no other package or other app's migration changed since the backup; install (stops if another package changes meanwhile), migrate `netbox_planning`, copy the `static/netbox_planning/` namespace only, restart netbox and every netbox-rq worker, checks, schema cache |
| Verify | `tools/lab/verify_live.sh <backup dir>` | Read-only: HTTP and static files, rendering in a rolled-back transaction, counts against the backup, recent errors |
| Timeline | `tools/lab/timeline.sh <milestone> [event]` | Record and print measured milestone durations |

Testing policy: changed-file tests while developing; the full acceptance gates (`gates.sh wheel`,
`e2e_suites.sh --wheel`, `release.sh`, translations) once on the final candidate; a later fix reruns only what
covers the files it changed, and evidence for an unchanged wheel is reused (compare wheel contents). Run independent
checks in parallel only within the limits above (two unit runs, the e2e role's 20 connections, one Redis pair per
instance).

### Shared NetBox-Lab

The live NetBox-Lab installation is shared with other plugins and their own deployment sessions
(netbox-ip-history, netbox-dns-inventory, netbox-vulnerabilities, netbox-rq-extra). netbox-planning tooling changes
only netbox-planning: its package (`pip install --no-deps`), its migrations (`migrate netbox_planning`), its static
namespace (`static/netbox_planning/`, copied by `lab_sync_planning_static`, never a plain `collectstatic`). It never
installs or downgrades another package, never copies a saved configuration over the live file and never restores the
whole database without the agreement of the other plugins' owners (see the backup's `RESTORE.md`).

Incident 2026-12-09 (0.1.0rc3 deployment): after the netbox-planning backup (23:15 UTC), another session deployed
netbox-ip-history 1.3.1.dev10 (installed and services restarted at 23:45 UTC); netbox-planning's `deploy.sh`
followed at 23:47 UTC, only warned about the changed package and then failed in `collectstatic` on the other
plugin's root-owned static file. The deployment was completed with that plugin's files excluded; they were not
changed. A third deployment (netbox-dns-inventory 1.0.0, 00:11 UTC) restarted every service again. No data was lost
and `verify_live.sh` passed after each. The backup no longer described the other plugins, so its full-database
restore would have rolled them back. Since then `deploy.sh` refuses when the backup is stale for other packages or
migrations, and the backup's `RESTORE.md` is limited to netbox-planning.

**Deployment lock (proposal; needs the agreement of every plugin's deployment tooling).** One host-wide advisory
lock serialises everything that changes the live installation:

- Lock file `/run/lock/netbox-lab-deploy.lock` (tmpfs, so a reboot releases it), group `netbox`, mode 0664. A
  deployment runs as `flock -w 600 /run/lock/netbox-lab-deploy.lock <deploy command>`: exclusive, waits up to 10
  minutes, then gives up without changing anything. The kernel releases the lock when the process exits, so a
  crashed deployment cannot leave a stale lock.
- Inside the lock: backup (or a check that the latest backup still matches pip freeze and migrations), install,
  migrate, static files, restart, verification. Nothing that changes `/opt/netbox`, the venv, the database schema
  or the services runs outside it.
- While holding it, a deployment appends one line per step to `/var/log/netbox-lab-deploy.log` (UTC time, user,
  plugin, version, `start`/`restart`/`done`/`failed`), so another session can see who is deploying; `flock -n`
  fails at once while the lock is held.
- Read-only checks (`verify_live.sh`, `pip freeze`, `showmigrations`) do not take the lock.
- Adoption: netbox-planning wraps `backup.sh`, `deploy.sh` and its rollback in the lock once the owners of the other
  plugins' tooling agree. Until then deployments are coordinated by hand, and the preflight checks above catch a
  deployment that happened since the backup.

## 4. Frontend assets

No Node toolchain is needed. Third-party libraries are vendored:

```bash
python tools/vendor_assets.py verify          # what CI runs
python tools/vendor_assets.py fetch           # re-download pinned files
```

To add or upgrade a library: add/edit its entry in `tools/vendor.lock.json`
(package, version, licence, https URL, destination, empty `sha256`), run
`python tools/vendor_assets.py fetch --update-lock`, review the files and
digests, add the licence text to `THIRD_PARTY_NOTICES.md`, and commit all
three together.

Plugin JavaScript under `netbox_planning/static/netbox_planning/js/` is
plain ES modules, loaded only by the plugin's own templates.

## 5. Release process (maintainer)

1. Update `version` in `pyproject.toml`, `__version__` in
   `netbox_planning/__init__.py`, and add a `## [X.Y.Z] - YYYY-MM-DD`
   entry to `CHANGELOG.md` and `docs/release-notes/X.Y.Z.md`.
2. `just verify`.

Release checklist (the evidence goes into the release report):

- [ ] `tools/lab/release.sh <commit>`: versions, contents, `twine --strict`,
      offline install.
- [ ] `tools/lab/gates.sh wheel`: no migration drift, OpenAPI valid, full
      unit suite on the wheel; `tools/lab/i18n.sh check` (Turkish 100 %).
- [ ] `tools/lab/e2e_suites.sh --wheel`: every browser suite, including the
      review suite `m7` (keyboard, accessibility, mobile, light/dark,
      English/Turkish) and `mail` (SMTP delivery to a loopback sink).
- [ ] `tools/lab/ops_test.sh <wheel> <previous wheel> <migration>`: roll
      back past a migration, roll forward, removal (`planning_uninstall`,
      `migrate netbox_planning zero`), `pip uninstall`.
- [ ] `tools/lab/branching_check.sh <wheel> <netbox-branching wheel>` when
      netbox-branching or the planned-change code changed.
- [ ] A new migration depends only on core migrations of `min_version`
      (`tests/test_compat_gfk.py`).
- [ ] GitHub: CI, Security and NetBox compatibility workflows green on the
      release commit (the `main` row is advisory).
- [ ] Lab deployment: `backup.sh` (restore-tested), `deploy.sh`,
      `verify_live.sh`.
- [ ] Screenshots in `docs/images/` still match the interface
      (`tools/lab/screenshots.py`).
3. Fast-forward `main` to the green `dev` commit (AGENTS.md, *Branches*); tag
   `vX.Y.Z` (annotated) on `main`; create the GitHub
   release as a **draft** with the lab-verified wheel, sdist and `SHA256SUMS`
   attached, then publish it.
4. The *Publish PyPI package* workflow publishes exactly those attached files:
   it checks them against `SHA256SUMS` and the tag's versions, rebuilds from
   the tag and compares the package contents, runs `twine check --strict`,
   tests the attached wheel inside NetBox, then (after approval of the `pypi`
   environment) uploads them through PyPI trusted publishing
   (configure the `pypi` environment and the trusted publisher on PyPI
   before the first release).

Nothing is pushed or published from an agent session without explicit
authorisation.
