# Development guide

## Requirements

- Python 3.12–3.14
- A NetBox **4.7.x** checkout (tests run inside NetBox)
- PostgreSQL 14+ and Redis (as for NetBox)
- Optional: [`just`](https://github.com/casey/just), `pre-commit`

## 1. Set up NetBox for development

```bash
git clone --branch v4.7.6 --depth 1 https://github.com/netbox-community/netbox.git ~/netbox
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

What the suite covers beyond NetBox's generic view, API and GraphQL test cases: object permissions with
constraints on every entry point (`test_permissions`, `test_m2_*`), the integration API including concurrent
calls on separate connections (`test_m2_integration`, a `TransactionTestCase`), deletion cleanup on every delete
path and on rollback (`test_m2_linking`), GraphQL restriction on nested objects and filters (`test_m2_graphql`),
query counts that must not grow with the data (`test_m2_performance`, `NBP_REPORT_QUERIES=1` prints them;
`netbox_planning/tests/query_counts.json` for the list pages), and catalogue completeness (`test_i18n`). Query
counts are measured on the test runner; they say nothing about production throughput.

### Browser tests

`tests/e2e/` holds Playwright suites (core flows, calendar, maintenance, object integration) that run against a separate NetBox server
on `127.0.0.1:8010` with its own `*_e2e` database and synthetic data. They refuse any other database or server. Several instances can run side by side with `NBP_E2E_DB`, `NBP_E2E_PORT`, `NBP_E2E_STATE` and `NBP_E2E_REDIS_DB` (never port 8000); they share the role `netbox_planning_e2e` (limit 20) and one password file (`NBP_E2E_PWFILE`), and use `CONN_MAX_AGE = 0`. See
[tests/e2e/README.md](../tests/e2e/README.md) for setup, safety rules and teardown; `just e2e` runs all of them.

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
   entry to `CHANGELOG.md`.
2. `just verify`.
3. Merge to `main`; create a GitHub release with tag `vX.Y.Z` from `main`.
4. The *Publish PyPI package* workflow verifies versions, builds, tests the
   wheel inside NetBox, then publishes through PyPI trusted publishing
   (configure the `pypi` environment and the trusted publisher on PyPI
   before the first release).

Nothing is pushed or published from an agent session without explicit
authorisation.
