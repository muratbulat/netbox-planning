# Browser tests (Playwright)

Nine suites exercise the plugin in a real Chromium against an **isolated** NetBox server:

| Suite | Covers |
|---|---|
| `e2e_m1.py` | Boards, tasks, statuses, links, references: create/edit/validate, bulk edit/import/delete, D1–D4, en/tr × light/dark page tour, a constrained user |
| `e2e_calendar.py` | Calendar views, filters, add-with-date, drag/resize with confirm/cancel, 412 conflict, server validation, permission loss, read-only events, maintenance and outages with warnings, 07:00 scroll, time zone/DST, en/tr × light/dark |
| `e2e_maintenance.py` | Affected objects on window create (HTMX type switch, validation round trip), the *Upcoming maintenance* panel on a device page (en/tr × light/dark, hidden without permission), provider-notice ingestion over the API (201/200/400/403) |
| `e2e_m2.py` | The *Tasks* tab on a device and a site (badge, Open/All, empty state, en/tr × light/dark), *Add task* with the device pre-linked, linking several objects at once, a constrained user who never sees the hidden board's task (tab, badge, GraphQL by list and ID), GraphQL through the browser session, link cleanup when a linked site is deleted |
| `e2e_m3.py` | The kanban board and task drawer: columns, colours and counts; hidden tasks, objects, users and other boards never shown to restricted users (viewer, constrained editor, tenant); mouse drag and keyboard moves that persist or are refused (constrained user, stale ETag, revoked permission); quick-add; "Show more" on a 250-task column; URL filters; the drawer (focus, Escape, autosave, validation, unsaved changes, conflict); the calendar round trip; markup in titles; en/tr × light/dark screenshots |
| `e2e_m5.py` | My work (scope tabs, the five buckets and their totals, drawer from a row and `?task=` deep link, empty state, 50 rows and the "more" link for 55 tasks, links), the *My tasks* dashboard widget (added through NetBox's own dashboard view for the synthetic user), calendar feed tokens (create, URL shown once, the feed fetched without a session as `text/calendar`, revoke, 401), the overdue alert on a device page (*Dismiss*, gone after reload), a hidden task (another board, same assignee, same device) never shown anywhere, menu and *Subscribe* entries, en/tr × light/dark with contrast checks |
| `e2e_m6.py` | Planned changes: plan from a device page (field picker, task, diff on the detail page, device untouched), the tab badge, alert and tab list, four-eyes approval, apply through the confirmation page with the keyboard only (device value and change log), a stale target (overwrite checkbox, HTTP 409 page, apply with overwrite), cancel with a reason and delete, a user without change permission on the target (no Apply), a viewer who may not see the target (nowhere: list, tab, REST, calendar, detail 404, task page), the calendar event on its effective date (not draggable), en/tr × light/dark and a 390 px viewport, menu entries |
| `e2e_m7.py` | Review of keyboard, accessibility and mobile use: Tab order and focus indicators, the card "Move to" menu, the drawer's focus trap and Escape, accessible names, headings, live regions, computed text contrast (en/tr × light/dark), 768x1024 and 375x812 layouts of the board, drawer, calendar, My work, task, board, maintenance window and planned change pages, the plan form and the feed-token pages |
| `e2e_mail.py` | E-mail delivery to a local SMTP sink (no browser): assignment e-mails through the queued RQ job, the reminder job, recipients, language, links from `base_url`, no secrets, opt-outs, no repeat on a second run |
| `e2e_rc2.py` | The task page's Planned changes panel (own rows, hidden without permission), the plan form's *Create a new task* modal (keyboard, focus, validation, markup as text, viewable boards, no button without add_task) and the planned-change list's Stale column and effective-date filters |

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
- **Bounded database connections.** The isolated server shares the PostgreSQL server (and its `max_connections`)
  with the installation. On 2026-12-03 an earlier version of this setup, which kept connections open and used the
  installation's role, filled all 100 slots. Since then:
  - **Dedicated role.** The server connects as `$NBP_E2E_DB_USER` (default `netbox_planning_e2e`; the
    configuration refuses the installation's role), a plain login role with `CONNECTION LIMIT 12`
    (`NBP_E2E_DB_CONN_LIMIT`) that owns only the isolated database: PostgreSQL itself refuses a 13th
    connection, whatever the server does, and the role cannot read the installation's tables. `e2e.sh setup`
    creates it with `tools/db_budget.sh provision`; the random password is kept in `$NBP_E2E_STATE/db_password`
    (0600) and reaches the server only as a SCRAM verifier. The installation's role is not changed.
  - **No persistent connections** (`CONN_MAX_AGE = 0`): `runserver` uses a thread per request and each closes
    its connection at the end of the request.
  - **Preflight.** `e2e.sh start` refuses to start unless the server has room for the role's whole limit plus 20
    spare slots, and the role has no connections left from an earlier run.
  - **Live check while running.** A sampler logs every 2 s the connections in use (total and the role's) and the
    installation's response to an unauthenticated `GET /login/` (it writes nothing). `e2e.sh stop` stops the
    server's whole process group, waits until every connection of the role is closed (and says so if one is
    not; it never terminates a connection) and prints the peak usage, the fewest free slots and the slowest live
    answer.
  - **Limited concurrency.** One browser, one page at a time, suites one after another; `max_connections` is never
    raised.
- **Own Redis databases, cookies and secret key** (derived from, never equal to, the base one), so sessions of the
  two instances are not interchangeable. Only this plugin is enabled.
- **Synthetic data only.** `seed.py` creates the fixtures (sites, devices, a provider, boards, tasks, windows and two
  users, `e2e-admin` and `e2e-limited`, plus the M3 kanban boards and the users `e2e-viewer`, `e2e-constrained`, `e2e-tenant` and `e2e-revoked`, the M5 fixtures of `seed_m5.py` and the M6 fixtures of `seed_m6.py` (devices `e2e-pc-sw1..3`, the task *M6 Rack move* and the users `e2e-m6-planner`, `-approver`, `-viewer`, `-nochange`), all with unusable passwords) and first removes what earlier runs created,
  so every run starts from the same state.
- **No credentials.** The suites never log in with a password: `seed.py` creates server-side sessions for the synthetic
  synthetic users and writes them to `$NBP_E2E_STATE/sessions.json` (mode 0600, outside the repository). Each
  browser context is fresh and discarded; no browser profile is kept.
- **Outputs.** Screenshots, logs and `results.json` go to `tests/e2e/output/` (ignored by git). They contain only
  synthetic data and never session keys.

## Requirements

- A NetBox 4.7 installation with this plugin's code available (the suites use `NETBOX_ROOT`, default `/opt/netbox`)
  and passwordless `sudo -u postgres` to create the role and to create and drop the isolated database.
- Native Linux, in the same machine as NetBox (WSL NetBox-Lab): Python with `playwright` in its own venv
  (`python3 -m venv ~/pw && ~/pw/bin/pip install playwright && ~/pw/bin/playwright install chromium`; Chromium needs
  the system libraries `libnss3 libnspr4 libasound2t64`). Set `NBP_E2E_CHROMIUM` to use a specific Chromium
  executable. The suites call `e2e.sh` directly and inherit the `NBP_E2E_*` environment.
- `tools/lab/e2e_suites.sh [--wheel] [suite...]` starts the server, runs the suites with `~/pw/bin/python` and
  stops it; it exits non-zero if any suite fails or connections remain.

Waits are condition-based and fail at once: `wait_js` and `wait_new` record a failed check and raise `WaitTimeout`
when the condition does not hold in time; `probe_js` is only for waits whose timeout is an expected outcome.

## Setup, run, teardown

```bash
tests/e2e/e2e.sh setup      # create the role and netbox_planning_e2e if missing, migrate it
tests/e2e/e2e.sh start      # preflight, then serve http://127.0.0.1:8010 in the background (log in $NBP_E2E_STATE)

~/pw/bin/python tests/e2e/e2e_m1.py            # each suite seeds, runs and exits non-zero on any failure
~/pw/bin/python tests/e2e/e2e_calendar.py
~/pw/bin/python tests/e2e/e2e_maintenance.py   # add --headed to watch
~/pw/bin/python tests/e2e/e2e_m2.py
~/pw/bin/python tests/e2e/e2e_m3.py            # kanban board and drawer (a 250-task board; screenshots in output/m3, account names masked)
~/pw/bin/python tests/e2e/e2e_m5.py            # My work, widget, feed tokens and the iCalendar feed, overdue alert (output/m5)
~/pw/bin/python tests/e2e/e2e_m6.py            # planned changes: plan, approve, apply, stale, cancel, visibility, calendar (output/m6)
~/pw/bin/python tests/e2e/e2e_m7.py            # accessibility, keyboard and mobile review (output/m7)
~/pw/bin/python tests/e2e/e2e_mail.py          # e-mail through a local SMTP sink (starts and stops tools/lab/smtp_sink.py; output/mail)

tests/e2e/e2e.sh stop       # stop the server, wait for its connections to close, print the connection summary
tests/e2e/e2e.sh teardown   # stop, drop the isolated database, remove $NBP_E2E_STATE
```

`just e2e` runs all suites; `just e2e-suite m5` runs one (setup, start, the suite, stop).

## Writing checks: wait for conditions, never for time

The suites do not sleep. After an action they wait for a state the UI exposes, through the helpers in
`e2e_common.py` and the suites' own:

| Helper | Waits until |
|---|---|
| `wait_js(page, expression, arg=None, timeout=8000)` | a page expression is truthy; returns False on timeout so the following `check` reports the failure |
| `next_frame(page)` | two animation frames have run (synchronous handlers and painting done); used after an action that may change nothing, e.g. dragging a read-only event |
| `htmx_idle(page)` | no element carries `htmx-request`, `htmx-swapping` or `htmx-settling` (an HTMX swap such as the object-type switch has finished) |
| `mark_seen(page, selector)` + `wait_new(page, selector)` | an element matching `selector` that was not there before the action (a new board or calendar message) |
| `pick()` | the TomSelect dropdown has closed |
| e2e_m3 `DRAWER_READY` / `DRAWER_IDLE` | the drawer is open, not `aria-busy`, rendered (and, when opening, has the focus) |
| e2e_m3 `drag_card()` | Sortable's ghost is in the target column, then the move response and the board's message for it; a locked card that never starts a drag returns at once |
| e2e_calendar `confirm()` | the PATCH has been answered and the calendar has refetched its events, then the message |

Prefer Playwright's own waiting (`wait_for_selector`, `locator.wait_for`, `expect_response`, `wait_for_url`) when
it expresses the condition. `page.wait_for_timeout` and `time.sleep` are not used.

To test a built wheel instead of the source tree, unpack it and point `NBP_PKG` at the directory before `start`.

| Variable | Default | Meaning |
|---|---|---|
| `NETBOX_ROOT` | `/opt/netbox` | NetBox installation (`netbox/manage.py`, `venv/`) |
| `NBP_E2E_DB` | `netbox_planning_e2e` | Isolated database; must end in `_e2e` |
| `NBP_E2E_PORT` | `8010` | Port of the isolated server |
| `NBP_E2E_STATE` | `~/.cache/netbox-planning-e2e` | Configuration copy, role password, sessions, server PID, logs (0700) |
| `NBP_E2E_REDIS_DB` | first two free below 16 | Redis database for tasks (the cache uses the next one); set it for parallel instances. The suites pass it on to `e2e.sh seed` and `shell` |
| `NBP_E2E_DB_USER` | `netbox_planning_e2e` | Dedicated role; must end in `_e2e` |
| `NBP_E2E_DB_CONN_LIMIT` | `12` | The role's connection limit (2–30) |
| `NBP_E2E_LIVE_URL` | `http://127.0.0.1:8000/login/` | Page sampled to check that the installation stays responsive |
| `NBP_PKG` | repository root | Plugin code to serve (source tree or unpacked wheel) |
| `NBP_E2E_BASE_CONFIGURATION` | `netbox.configuration` | Configuration module the overlay starts from |
| `NBP_E2E_OUT` | `tests/e2e/output` | Screenshots and results |
| `NBP_E2E_CHROMIUM` | Playwright's | Chromium executable |

## E-mail test procedure

`tools/lab/smtp_sink.py --dir DIR` listens on a free loopback port (printed as `PORT n`), keeps every message as
`DIR/NNNN.eml` and relays nothing; it refuses a non-loopback `--host`. `e2e_mail.py` starts it, exports
`NBP_E2E_EMAIL_PORT` (read by `e2e_configuration.py`, which then sets `EMAIL` to the sink and the plugin's `base_url`
to this server; without the variable `EMAIL` is empty), seeds the synthetic users of `seed_m7.py` (addresses
`...@example.invalid`: English, Turkish, opted out, no address, no permission), and drives the real path: a task
save queues `EmailNotificationJob` on the `low` queue, `e2e.sh rqworker` (burst) runs it, and the plugin's
`PlanningReminderJob` is enqueued and run the same way. Then it reads the `.eml` files. To read them by hand, run
the suite and open `output/mail/inbox/`.
