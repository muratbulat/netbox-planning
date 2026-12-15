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

Exit status of `tools/run_tests.py`: 0 only if at least one test ran and none failed or
errored; 1 on failures or errors; **5 if the labels matched no tests** (a mistyped label is not a pass). In a
browser suite, a run with zero checks fails too, and `tests/e2e/e2e.sh stop` fails while connections of the e2e
role remain.

Translations: `just messages` then `just compilemessages`. Use an isolated test configuration.
The Turkish catalogue must have no untranslated or fuzzy entries (`test_i18n`). A msgid used both as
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
- **E-mail delivery** (`tests/e2e/e2e_mail.py`, suite `mail`): `tests/e2e/smtp_sink.py` (stdlib only, binds
  127.0.0.1 on a free port, stores each message as an `.eml` file, refuses a non-loopback `--host`) receives the
  instance's mail. The instance sends to it when `NBP_E2E_EMAIL_PORT` is set (`e2e_configuration.py`; without it no
  mail server is configured, the installation's is never used). The suite saves a change, lets `e2e.sh rqworker`
  (a burst worker on the instance's own Redis database) run the queued e-mail job and the hourly reminder job, then
  checks recipients (`@example.invalid` only), subject and body language, `base_url` links, and the absence of secrets.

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

- [ ] Check release versions, package contents, `twine --strict` and
      offline install.
- [ ] Check migration drift, OpenAPI validity, the full unit suite on the wheel and Turkish translation coverage.
- [ ] Run every browser suite against the wheel, including the
      review suite `m7` (keyboard, accessibility, mobile, light/dark,
      English/Turkish) and `mail` (SMTP delivery to a loopback sink).
- [ ] On an isolated database, roll
      back past a migration, roll forward, removal (`planning_uninstall`,
      `migrate netbox_planning zero`), `pip uninstall`.
- [ ] Test compatibility with netbox-branching when
      netbox-branching or the planned-change code changed.
- [ ] A new migration depends only on core migrations of `min_version`
      (`tests/test_compat_gfk.py`).
- [ ] GitHub: CI, Security and NetBox compatibility workflows green on the
      release commit (the `main` row is advisory).
- [ ] Verify backups, restoration and deployment in a test environment.
- [ ] Confirm screenshots in `docs/images/` still match the interface.

3. Fast-forward `main` to the green `dev` commit without a merge commit. Tag
   `vX.Y.Z` (annotated) on `main`; create the GitHub
   release as a **draft** with the verified wheel, sdist and `SHA256SUMS`
   attached, then publish it.
4. The *Publish PyPI package* workflow publishes exactly those attached files:
   it checks them against `SHA256SUMS` and the tag's versions, rebuilds from
   the tag and compares the package contents, runs `twine check --strict`,
   tests the attached wheel inside NetBox, then (after approval of the `pypi`
   environment) uploads them through PyPI trusted publishing
   (configure the `pypi` environment and the trusted publisher on PyPI
   before the first release).

Publishing and pushing require explicit maintainer authorisation.
