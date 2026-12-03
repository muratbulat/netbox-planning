# Browser tests (Playwright)

Four suites exercise the plugin in a real Chromium against an **isolated** NetBox server:

| Suite | Covers |
|---|---|
| `e2e_m1.py` | Boards, tasks, statuses, links, references: create/edit/validate, bulk edit/import/delete, D1–D4, en/tr × light/dark page tour, a constrained user |
| `e2e_calendar.py` | Calendar views, filters, add-with-date, drag/resize with confirm/cancel, 412 conflict, server validation, permission loss, read-only events, maintenance and outages with warnings, 07:00 scroll, time zone/DST, en/tr × light/dark |
| `e2e_maintenance.py` | Affected objects on window create (HTMX type switch, validation round trip), the *Upcoming maintenance* panel on a device page (en/tr × light/dark, hidden without permission), provider-notice ingestion over the API (201/200/400/403) |
| `e2e_m2.py` | The *Tasks* tab on a device and a site (badge, Open/All, empty state, en/tr × light/dark), *Add task* with the device pre-linked, linking several objects at once, a constrained user who never sees the hidden board's task (tab, badge, GraphQL by list and ID), GraphQL through the browser session, link cleanup when a linked site is deleted |

The unit and integration tests (`tests/test_*.py`, run by `just test`) remain the main gate; these suites check
what only a browser shows.

## Isolation and safety

- **Own database.** `e2e.sh` runs NetBox with `e2e_configuration.py`, which imports the base configuration (no
  credentials are stored in the repository) and replaces the database name with `$NBP_E2E_DB`
  (default `netbox_planning_e2e`). Both the driver and the configuration refuse a name that does not end in
  `_e2e` or equals the base database, so the suites cannot write to an installation's own database.
- **Own server.** `runserver` on `127.0.0.1:$NBP_E2E_PORT` (default 8010; 80, 443 and 8000 are refused). Before a
  browser starts, `guard()` in `e2e_common.py` checks that the server sets the isolated cookie names
  (`nbp_e2e_*`); a normal NetBox does not, so a suite pointed at it stops before doing anything.
- **No persistent database connections** (`CONN_MAX_AGE = 0`): `runserver` uses a thread per request, and kept
  connections would pile up on the PostgreSQL server shared with the installation.
- **Own Redis databases, cookies and secret key** (derived from, never equal to, the base one), so sessions of the
  two instances are not interchangeable. Only this plugin is enabled.
- **Synthetic data only.** `seed.py` creates the fixtures (sites, devices, a provider, boards, tasks, windows and two
  users, `e2e-admin` and `e2e-limited`, both with unusable passwords) and first removes what earlier runs created,
  so every run starts from the same state.
- **No credentials.** The suites never log in with a password: `seed.py` creates server-side sessions for the two
  synthetic users and writes them to `$NBP_E2E_STATE/sessions.json` (mode 0600, outside the repository). Each
  browser context is fresh and discarded; no browser profile is kept.
- **Outputs.** Screenshots, logs and `results.json` go to `tests/e2e/output/` (ignored by git). They contain only
  synthetic data and never session keys.

## Requirements

- A NetBox 4.7 installation with this plugin's code available (the suites use `NETBOX_ROOT`, default `/opt/netbox`)
  and passwordless `sudo -u postgres` to create and drop the isolated database.
- Python with `playwright` (`pip install playwright && playwright install chromium`) where the browser runs. Set
  `NBP_E2E_CHROMIUM` to use a specific Chromium executable.

On Windows with NetBox in WSL, run the suites with Windows Python. They call `e2e.sh` through
`wsl.exe -d $NBP_E2E_DISTRO` (default `NetBox-Lab`). Elsewhere `e2e.sh` runs directly. Set `NBP_E2E_SHELL` to
override the command prefix.

## Setup, run, teardown

```bash
tests/e2e/e2e.sh setup      # create netbox_planning_e2e if missing, migrate it
tests/e2e/e2e.sh start      # serve http://127.0.0.1:8010 in the background (log in $NBP_E2E_STATE)

python tests/e2e/e2e_m1.py            # each suite seeds, runs and exits non-zero on any failure
python tests/e2e/e2e_calendar.py
python tests/e2e/e2e_maintenance.py   # add --headed to watch
python tests/e2e/e2e_m2.py

tests/e2e/e2e.sh stop       # stop the server
tests/e2e/e2e.sh teardown   # stop, drop the isolated database, remove $NBP_E2E_STATE
```

To test a built wheel instead of the source tree, unpack it and point `NBP_PKG` at the directory before `start`.

| Variable | Default | Meaning |
|---|---|---|
| `NETBOX_ROOT` | `/opt/netbox` | NetBox installation (`netbox/manage.py`, `venv/`) |
| `NBP_E2E_DB` | `netbox_planning_e2e` | Isolated database; must end in `_e2e` |
| `NBP_E2E_PORT` | `8010` | Port of the isolated server |
| `NBP_E2E_STATE` | `~/.cache/netbox-planning-e2e` | Configuration copy, sessions, server PID and log (0700) |
| `NBP_PKG` | repository root | Plugin code to serve (source tree or unpacked wheel) |
| `NBP_E2E_BASE_CONFIGURATION` | `netbox.configuration` | Configuration module the overlay starts from |
| `NBP_E2E_OUT` | `tests/e2e/output` | Screenshots and results |
| `NBP_E2E_CHROMIUM` | Playwright's | Chromium executable |
