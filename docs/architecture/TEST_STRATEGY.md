# Test strategy

Status: design, for review before implementation.

## 1. Principles

- Tests run **inside a real NetBox** (PostgreSQL, Redis) with the plugin
  installed from the built **wheel**, not the source tree, so packaging
  mistakes (missing templates, static files, migrations) fail CI. This is
  the approach of `netbox-ip-history` (`tools/run_tests.py`, CI matrix).
- Django's test runner creates a throwaway database; tests never touch a
  configured NetBox database.
- Every business rule lives in `models`/`services`, so most tests are fast
  service tests; view and API tests check wiring, permissions and
  rendering.
- Danbyte's test suites (`planning/tests*.py`, listed in
  [`docs/research/`](../research/)) are the edge-case checklist. Each
  ported rule names its Danbyte test in a comment, e.g.
  `# Danbyte tests_object_tasks.py: due today without time is not overdue`.
- Test-driven: a failing test precedes each feature.

## 2. Layers

| Layer | Tool | Scope | Location |
|---|---|---|---|
| Static | ruff (E, F, W, I, B, UP, DJ, S, C4, SIM), `compileall` | style, bugs, bandit rules | CI `lint` |
| Model / service unit | `django.test.TestCase` | validation, querysets, schedule labels, weights, diffing, staleness, conflicts, state machine, iCal serialisation | `tests/test_models_*.py`, `tests/test_services_*.py` |
| Permissions | `TestCase` + ObjectPermission fixtures | restrict() on every view/API/feed; target permission at apply; approve action; self-approval; constraints with tenants | `tests/test_permissions.py` |
| REST API | NetBox `utilities.testing.APIViewTestCases` | CRUD, brief, filters, bulk, custom actions, error bodies | `tests/test_api.py` |
| GraphQL | NetBox `APIViewTestCases.GraphQLTestCase` | list/get queries per type | `tests/test_graphql.py` |
| UI views | NetBox `utilities.testing.ViewTestCases` | list, detail, add/edit, delete, bulk, import; tabs on core models; template extensions render | `tests/test_views.py` |
| HTMX endpoints | `TestCase` client with `HX-Request` header | quick-add, inline field save, drawer, move | `tests/test_htmx.py` |
| Jobs | `TestCase`, jobs run synchronously | reminders (one per user per day), notification delivery, change logging inside jobs | `tests/test_jobs.py` |
| Migrations | `makemigrations --check --dry-run`; forward/backward on an empty DB | drift, reversibility | CI + `tests/test_migrations.py` |
| Frontend (optional, M3+) | Playwright against a CI NetBox | drag-and-drop, keyboard move, calendar render and drag, dark mode screenshot | `tests/e2e/` (non-blocking job) |
| Vendored assets | `tools/vendor_assets.py --verify` | SHA-256 of every vendored file matches `vendor.lock.json` | CI `lint` |

## 3. Critical scenarios (must exist before v1.0)

Boards and statuses:
- New board copies template statuses (ordered by weight), else seeds the
  four defaults; template statuses themselves untouched.
- Deleting a status with tasks fails; deleting a board with tasks succeeds.

Tasks:
- Status/milestone from another board rejected; due before start
  rejected; time without date rejected (all with Danbyte's messages).
- `for_user`: assigned user; team member when no assignees; not when
  assigned to someone else.
- Overdue: date-only due today not overdue; due time passed today overdue;
  closed never overdue; user timezone respected.
- Schedule labels for every row of UI_UX §4.3, including closed tasks.
- Move: across columns; between two cards; into an empty column;
  renumbering when gaps are exhausted; concurrent moves keep a total order;
  status on another board rejected; no `change_task` → 403.

Linking and impacts:
- Link requires `view` on target; duplicate refused; retarget refused;
  deleting the target removes links and journals the task.
- Linkable types respect `linkable_models` and `ObjectType.public()`.

Planned changes:
- Only changed keys stored; no-op rejected; secret fields stripped;
  payload validated by the target serializer at plan time.
- Deny-listed models (users, permissions, tokens) refused at plan and at
  apply (legacy rows).
- Approve: needs `approve`; self-approval blocked by default; revoke.
- Apply: requires approval when configured; requires `change`/`add` on the
  target (not on the task); post-write scope check rolls back; stale → 409
  without overwrite, success with overwrite and `before` updated; gone
  target fails closed; double apply impossible (`select_for_update`).
- Apply writes exactly one `ObjectChange` for the target, attributed to the
  applier with the stored `request_id`, plus journal entries on target and
  task; `CUSTOM_VALIDATORS` are enforced.
- Apply refused while a netbox-branching branch is active (unit test with the
  context variable mocked; with netbox-branching 1.2.4 installed in
  `tools/lab/branching_check.sh`, which also checks AD-15).
- Conflicts: overlapping open plans on the same field; date outside task
  window; date inside a change-freeze window.

Calendar and feeds:
- Overlap rule (start-only, due-only, spanning); undated excluded; applied
  changes excluded; board filter not applied to maintenance; range
  validation and limit.
- Each source restricted by its own view permission.
- ICS: valid RFC 5545 (parsed back with the `icalendar` test dependency),
  DTSTAMP present, folding at 75 octets, escaping, timed tasks; disabled,
  expired or unknown token → 401; owner's permissions applied.

Notifications:
- Assigned/queued/mention/comment recipients exclude the actor and users
  who cannot view the task; per-user opt-outs; one bell row per
  (task, user) updated in place; e-mail only with opt-in and configured
  mail; reminders once per user per local day.

Integration API:
- `ensure_task` idempotent on (`source`, `external_id`); references
  normalised; signals fire after commit only; permission errors raised for
  users without rights.

## 4. Fixtures and helpers

`tests/helpers.py` provides factories (`make_board`, `make_task`,
`make_device`, `grant(user, model, actions, constraints)`) and a
`system_request()` context for job tests. Test settings set
`API_TOKEN_PEPPERS`, `PLUGINS_CONFIG` overrides via `override_settings`.

## 5. Coverage and gates

- Coverage measured with `coverage.py` in the NetBox matrix job; target
  ≥ 90 % for `services/` and `models/`, ≥ 80 % overall; reported, not
  enforced until v1.0.
- A PR merges only with green `lint`, `package`, `NetBox compatibility`
  (non-experimental rows) and `Security` workflows.

## 6. Running locally

```bash
# NetBox checkout with a configuration.py, PostgreSQL and Redis running,
# and netbox-planning installed in the NetBox virtualenv (pip install -e .)
export NETBOX_ROOT=/opt/netbox/netbox
just test            # or: cd $NETBOX_ROOT && DJANGO_SETTINGS_MODULE=netbox.settings \
                     #       PYTHONPATH=. python /path/to/tools/run_tests.py /path/to/tests
just migrations-check
```

A `docker compose` development stack (NetBox 4.7.6 image + plugin mounted
editable) is described in `docs/development.md`.

### 6.1 Parallel agents and browser instances

`tools/lab_test.sh <slot> <labels>` runs Django test labels from the
checkout it lives in. Each slot (`lead`, `backend`, `frontend`,
`integration`, `qa`) has its own test database `test_nbp_<slot>` (the lead's
is `test_netbox_planning`; a new one is cloned from it) and its own Redis
pair. A global semaphore allows two runs at once, and the role
`netbox_planning_test` (`CONNECTION LIMIT 24`) is the cap for all of them.
Each run goes through `tools/db_budget.sh run` with `DB_BUDGET_DB` set to
the slot's database, so a run waits only for its own connections.

Browser instances are independent: `tests/e2e/e2e.sh` takes `NBP_E2E_DB`
(must end in `_e2e`), `NBP_E2E_PORT` (never 8000, 80 or 443),
`NBP_E2E_STATE` and `NBP_E2E_REDIS_DB`. They share the role
`netbox_planning_e2e` (`CONNECTION LIMIT 20`) and one password file
(`NBP_E2E_PWFILE`). Every configuration uses `CONN_MAX_AGE = 0` so that
idle connections do not hold slots. Setup details: [tests/e2e/README.md](../../tests/e2e/README.md).
