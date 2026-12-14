# Implementation roadmap

> Commit SHAs in this roadmap predate the history rewrite of 2026-12-09; see
> [the commit map](../reports/V0.1.0-FINAL-REPORT.md#commit-map).

Status: plan, for review. Each milestone ends with green CI, updated docs
and CHANGELOG, and a local commit series. Nothing is pushed or published
until the maintainer authorises it.

Each milestone below records its scope, exit criteria and implementation
status.

## Status (reconciled 2026-12-03, after M2; M6 and M7 rows updated 2026-12-05 for 0.1.0rc2)

Checked against the source, the unit/integration tests (698), the browser
suites in `tests/e2e/` (four suites, 279 checks) and the git history
including M2. Terms:
*tested* = implemented with automated tests; *implemented* = present
without a test of its own (mostly inherited from NetBox); *partial*;
*not implemented*; *deferred*.

| Milestone | Status | In short |
|---|---|---|
| M0 Scaffold | Implemented; CI never executed | Package, tooling, docs, vendoring present; GitHub workflows exist but nothing has been pushed, so they have never run |
| M1 Core models and generic UI | Tested | Plus TaskObject/TaskReference pulled forward from M2 |
| M2 Linking, object tabs, GraphQL | Tested | Tasks tab and *Add task* button, multi-select linking, REST `link`/`upsert` and link/reference filters, GraphQL, integration API 1.0, link cleanup on object deletion |
| M3 Kanban | Tested; deployed 2026-12-04 | Kanban tab with columns, cards, drag and drop, keyboard move menu, quick add, add column, task drawer, server-side filters, column pagination, calendar and task-page links |
| M4 Calendar and maintenance | Tested | Complete; the planned-change items moved to M6 are done there |
| M5 My work, notifications, feeds | Tested; deployed 2026-12-04 | My work page, My tasks widget, overdue alert and dismissal, calendar feed tokens (UI, REST) and RFC 5545 feed, bell/e-mail notifications with opt-outs, hourly reminder job, REST overdue actions and filters, outgoing signals |
| M6 Planned changes | Tested; complete in 0.1.0rc2 | Plan form and REST, diff and secret stripping, approve/revoke (four-eyes), confirmed apply with stale detection, cancel, warnings, object tab/badge/button, calendar items, GraphQL, audit trail, `planned_change_applied` signal; browser suite `e2e_m6` |
| M7 Hardening, 0.1.0 RC | Release candidate 0.1.0rc2 | Security backlog from M5 and the M6 boundary review fixed; query budgets measured; user, admin, install, configuration, security and release docs; open items listed below and in `docs/known-limitations.md` |

The roadmap below kept its original order, but M4 was built before M2 and
M3 at the maintainer's request; M2 followed M4.

## M0 — Scaffold (this change set)

- Package skeleton `netbox_planning` with an empty-but-loadable
  `PluginConfig` (`base_url="planning"`, 4.7.0–4.7.99), no models.
- `pyproject.toml`, ruff, pre-commit, `justfile`, test runner, smoke test.
- CI: lint, package, NetBox matrix, security; PyPI trusted-publishing
  workflow (release-triggered, verify gate).
- `AGENTS.md`, `CLAUDE.md`, development guide, CHANGELOG, SECURITY,
  CONTRIBUTING, THIRD_PARTY_NOTICES.
- Vendoring tool with an empty lock file.

Exit: `python manage.py check` passes with the plugin enabled on NetBox
4.7.6; smoke test green in CI.

**Status (reconciled 2026-12-03): implemented; CI not yet executed.**
Package, `pyproject.toml`, ruff, pre-commit, `justfile`, test runner,
smoke tests (`tests/test_plugin.py`), the four workflows (`ci`,
`netbox-matrix`, `security`, `publish-pypi`), the project documents and the
vendoring tool (`tools/vendor_assets.py verify`, run by `just lint`) are
present. `manage.py check` passes on NetBox 4.7.6 (NetBox-Lab). The
repository has no remote and nothing has been pushed, so no workflow has
run: "green in CI" is unverified, and only NetBox 4.7.6 has been tested.

## M1 — Core models and generic UI

- Models: Board, TaskStatus, Milestone, Task (+ choice sets, querysets,
  `clean()`), migrations.
- Status seeding and template statuses.
- Filtersets, forms (edit, filter, bulk edit, import), tables, generic
  views, navigation, search indexes.
- REST serializers/viewsets for the four models.
- Tests: models, permissions, API, views.

Exit: boards and tasks are fully manageable through NetBox's standard UI
and API.

**Status (2026-12-03): implemented.** At the maintainer's request M1 also
includes the `TaskObject` and `TaskReference` models with standard views and
REST endpoints (pulled forward from M2), and permission enforcement as an
acceptance criterion (`tests/test_permissions.py`). Implementation notes:

- `TaskReference.url` is named `link`: NetBox serializers reserve `url`.
- `TaskObject` querysets drop links whose target the user cannot view inside
  `restrict()`, so lists, detail pages, exports, bulk actions, related counts
  and the REST API never reveal hidden linked objects.
- Related-object references in the REST API require `view` on the referenced
  object (NetBox does not check numeric IDs); hidden and missing objects get
  the same error.
- Counts shown in tables are computed from the viewer's restricted querysets.
- Choosing assignees and teams requires `users.view_user` / `users.view_group`
  (NetBox's selector behaviour); grant them constrained if needed.
- GraphQL types remain in M2.

## M2 — Linking, references, object tabs, GraphQL

- (Models and single-object link form delivered in M1.) Multi-select link
  form; target-delete cleanup (orphaned links are already hidden by
  `restrict()`).
- *Tasks* tab, *Add task* button on configured core models.
- REST `link`, `upsert`; filters `object_type/object_id`, `reference`,
  `source`.
- GraphQL types and filters for all models so far.
- Integration API v1.0 draft: `ensure_task`, `link_objects`,
  `add_reference`, `find_tasks`.

**Status (2026-12-03): tested — complete.**

- Multi-select link form (`TaskObjectLinkForm`: one object type, several
  objects, note); all or nothing, existing links kept; returns to the task
  (or `return_url`). The edit form still changes only the note.
- *Tasks* tab (`planning_tasks`, path `planning-tasks/`) on the models of
  `object_tab_models` (device, site, rack, interface, circuit, prefix, IP
  address, VLAN, virtual machine); badge of open visible tasks; Open/All;
  empty states; *Add task* (pre-linked) and *Link existing task*; *Add task*
  button on the object page. Only visible tasks through visible links.
- REST `POST tasks/upsert/` and `POST tasks/{id}/link/`; task filters
  `object_type`/`object_id`, `reference`, `reference_scheme`; `object_links`
  and `references` on single-task responses.
- GraphQL: `planning_*` queries and `Planning…` types/filters for all eight
  models so far, permissions on every level, no N+1.
- Integration API 1.0 (`netbox_planning.integration`): `ensure_task`,
  `link_objects`, `add_reference`, `find_tasks`; explicit actor, advisory
  lock, change logging (docs/integration.md).
- Link cleanup when the target is deleted (`pre_delete` receiver, journal
  entry without the object's name); impacts are retained (DATA_MODEL 4.9).
- Fixed on the way (M1 defects found by M2 tests): creating the first link
  of an object type through the UI or REST failed NetBox's post-save
  permission check (`VisibleTargetQuerySet.restrict("add")` built its
  target filter before the row existed); editing a link's note failed
  validation (disabled object field without initial value on submit).
- Tests: `test_m2_linking`, `test_m2_integration` (incl. eight-thread
  concurrency), `test_m2_tabs`, `test_m2_graphql` (incl. NetBox's generic
  GraphQL test case), `test_m2_performance`; browser suite `e2e_m2.py`.
- `schedule_maintenance` added in 0.1.0rc2 (integration API 1.1; the
  outgoing lifecycle signals came with M5). Open: GraphQL descriptions are English only
  (see API_SPECIFICATION §8).

## M3 — Kanban board

- Board view: columns, cards, schedule labels, filter chips.
- SortableJS vendored; `move` endpoint with weight rebalancing; keyboard
  "Move to…" alternative; live-region announcements.
- Quick-add, add column, drawer with inline field editors (HTMX).
- Column pagination.

Exit: create and organise boards and tasks, move cards between columns,
and work a task from its drawer, end to end.

**Status (2026-12-04): tested and deployed.** Acceptance: 786 tests on
the source tree and on the built wheel, 379 browser checks per
installation mode (M1, calendar, maintenance, M2, M3 suites, en/tr,
light/dark), OpenAPI validation, migration drift, translation, packaging,
`twine --strict` and offline-install gates; deployed to NetBox-Lab from
the verified wheel (no migrations). Delivered: a *Kanban* tab (`boards/<pk>/kanban/`) and button on the
board page; columns from the board's statuses with permission-aware counts
and server-side pagination (`column_page_size`, *Show more*); cards;
SortableJS (vendored) drag and drop between and inside columns through
`POST tasks/{id}/move/` with weight rebalancing and `If-Match`
conflict detection; the keyboard and no-JavaScript alternative (card
*Move to status / up / down* menu); quick add (UI and
`POST tasks/quick-add/`); add column; the task drawer with per-field
editors (native modal `<dialog>`); server-side filters kept in the URL;
*Open on board* on the task page; calendar task events opening the drawer
and a *Board* button on the calendar. See [docs/kanban.md](../kanban.md)
and [UI_UX_SPECIFICATION §4](UI_UX_SPECIFICATION.md#4-kanban-board-pluginsplanningboardspk).
Deviations from the original plan are listed there (the board detail page
is unchanged; the drawer is not HTMX/offcanvas; no journal comments in the
drawer; filters reload the page). Tests: `test_m3_kanban`,
`test_m3_concurrency`, `test_m3_integration`, browser suite `e2e_m3.py`.

## M4 — Calendar and maintenance

- MaintenanceWindow and MaintenanceImpact models, views, API, `ingest`.
- Upcoming-maintenance panel on object pages.
- Calendar service + JSON endpoint; FullCalendar vendored; month/week/day/
  list views; drag to reschedule; board and kind filters; timezone user
  preference.

Status: implemented: the calendar (tasks, milestones, maintenance windows
and outages; board, status, assignee, team and kind filters; confirmed
drag/resize with If-Match conflict detection; week/day views open at
07:00; en/tr); MaintenanceWindow and MaintenanceImpact with standard views,
filters, search and REST API; `Task.maintenance_window`; and the schedule
warnings that need only maintenance data (overlapping windows and outages
on the same objects, `services/conflicts.py`).

Also implemented: the `ingest` action (provider notices, upsert by
provider and reference), affected objects on window create (API `impacts`
and the form's *Affected objects* fieldset), the upcoming-maintenance panel
on the `object_tab_models` pages, and the `impacts`/`tasks` lists in the
window representation. Impact writes go through `services/maintenance.py`.
M4 is complete apart from the items moved to M6 below.

Moved to M6 (they need `PlannedChange`, its plannable-model resolution and
state machine): planned changes on the calendar and the three
planned-change warnings (inside/outside the task's maintenance window,
inside a `change_freeze` window, overlapping changes on the same object).
The calendar and feed list them as `unavailable_kinds: ["change"]` and
`unavailable_checks`.

## M5 — My work, notifications, feeds

- My tasks view and dashboard widget; overdue endpoints and object alerts
  with dismissal.
- Event types (`netbox_planning.task_assigned`, …), bell notifications,
  e-mail with opt-outs, @mentions from journal entries.
- Daily reminder system job.
- Calendar feed tokens and RFC 5545 ICS endpoint.

**Status (2026-12-04): tested; deployed to NetBox-Lab (`3b28b72`).** Built in parallel on
`m5/integration` (lead groundwork: models and migrations 0004/0005,
`services/feeds.py` and `services/my_work.py`, event types, routes).

- Delivered and merged: *My work* page with scopes and buckets
  ([docs/my-work.md](../my-work.md)), `MyTasksWidget`, the overdue alert on
  object pages with dismissal, *Calendar feeds* token pages and REST
  `feed-tokens/`, the iCalendar feed `calendar.ics` with the security review
  fixes (board scope `all_boards`, visibility of related names, token
  hygiene, no server-side cache, 1000-event cap)
  ([docs/calendar-feeds.md](../calendar-feeds.md)), menu entries and the
  calendar's *Subscribe* link, Turkish translations.
- Backend, merged: bell and e-mail notifications for the five event types
  with opt-out preferences and idempotent delivery
  (`NotificationReceipt`), the hourly *Planning reminders* system job
  (digest from 06:00 local, receipts pruned after 90 days), planning events
  in NetBox's event pipeline, REST `tasks/overdue/` and `dismiss-overdue/`,
  filters `assignee=me` and `overdue=true`, the `base_url` setting, the
  outgoing signals `task_created`, `task_status_changed`, `task_closed`,
  and the M1 task page/list assignee fix
  ([docs/notifications.md](../notifications.md)).
- Backend security follow-up, pending: the calendar JSON visibility fix
  and e-mail links built from `base_url` only.
- Acceptance: full source suite, browser suite `e2e_m5.py`, security
  review, translations.

## M6 — Planned changes

- PlannedChange model, plannable-model resolution, diff engine, secret
  stripping, plan form.
- Preview, stale detection, overlap and schedule conflicts.
- Approve / revoke / apply / cancel with confirmation views and REST
  actions; change logging and journal entries; branch guard.
- Object-page *Planned changes* tab, badge and *Plan change* button.
- CI row with netbox-branching installed (if its licence permits CI use;
  otherwise mocked).

Exit: plan a change on an object, then approve and apply it, with explicit
approval and confirmation.

**Status (2026-12-04): tested, in 0.1.0rc1** (commits `4c9291b`, `5bc7128`,
`61b2d2d`, `7f6b866`). Planning and applying a change work end to end with
explicit approval and a confirmation step (`tests/test_m6_planned_changes.py`, browser suite
`e2e_m6`). Deviations from the specification are recorded as built in
`docs/planned-changes.md` and `API_SPECIFICATION.md` §4. Not built: the
"create a new task" modal in the plan form, the list's stale column and date
range filter, a planned-change panel on the task page, planned changes in
iCalendar feeds, and the netbox-branching CI row (the branch guard is unit
tested with the context variable mocked).

**Status (2026-12-05): complete in 0.1.0rc2.** Built since: the task page's
*Planned changes* panel, the *Create a new task* dialog on the plan form, the
list's *Stale* column and effective-date range filter, and AD-15 (a
netbox-branching resolver keeps planning models in main; before, tasks were
branched). Planned changes in iCalendar feeds stay out by the M6 decision
(API_SPECIFICATION §5). netbox-branching: no CI row, because its NetBox Limited
Use License allows use only within one's own NetBox installation; instead
`tools/lab/branching_check.sh` runs netbox-branching 1.2.4 on an isolated
database (pages in main and in a branch, branch guard in the service and the
apply page, AD-15).

## M7 — Hardening and 0.1.0 release candidate

- Integration API 1.0 frozen, signals, documentation for plugin authors.
- Accessibility pass, dark mode, mobile layout.
- Performance: board with 2 000 tasks, calendar 800-day range, query
  counts asserted in tests.
- Documentation: user guide, admin guide (permissions examples,
  settings), screenshots of netbox-planning itself.
- Release checklist; PyPI publication only after explicit authorisation.

**Status (reconciled 2026-12-03): partial.** Done early: query-count
baselines for the list pages and list endpoints of seven models
(`netbox_planning/tests/query_counts.json`), plus constant-query tests for
the calendar feed and the upcoming-maintenance panel; the calendar's
800-day range measured (0.87 s for 2 000 tasks and 300 windows on the
development server); English/Turkish and light/dark checked in the browser
suites; offline install, wheel/sdist and `twine check` verified. Open:
Integration API 1.0 and signals, accessibility pass, mobile layout, the
2 000-task board (needs M3), user and admin guides, screenshots, release
checklist.

**Status (2026-12-04): release candidate 0.1.0rc1.** Done since: the whole
M5 backlog below (commits `d2e3bf1`, `8e22cc8`; each item marked *done*),
the M6 boundary review (`5bc7128`, `61b2d2d`: hidden changes 404 on POST
actions, per-viewer names in diffs, related objects by numeric ID, no target
name in the task journal), a frontend security review (no unsafe sinks), a
measured query budget for planned changes (`7f6b866`), the 2 000-task My work
timing made robust, and the user, install/upgrade/rollback, configuration,
security, compatibility, known-limitations and release-note documents.
Still open: `schedule_maintenance` in the Python integration API, a
dedicated accessibility pass and mobile layout review, cleanup of impacts on
deleted targets, screenshots, CI never executed (nothing pushed), PyPI
publication (needs authorisation).

**Status (2026-12-05): release candidate 0.1.0rc2.** Done since rc1:
`schedule_maintenance` (integration API 1.1), cleanup of impacts on deleted
targets (`planning_prune_impacts`, placeholder), the accessibility, keyboard,
mobile, light/dark and English/Turkish review (browser suite `m7`, defects
fixed), SMTP delivery verified against a loopback sink (suite `mail`),
README screenshots, a release checklist, CI on GitHub (NetBox 4.7.0
compatibility fixed), executed roll-back and removal steps
(`tools/lab/ops_test.sh`, which found and fixed two removal defects:
`planning_uninstall`). Open: PyPI publication (needs authorisation), the
maintainer's review before 0.1.0.

**M7 backlog from M5 (2026-12-04)** — found in the M5 security reviews and
acceptance; none blocked the M5 release. All items are done for 0.1.0rc1:

- *Medium*: a feed token limited to chosen boards still includes every
  maintenance window the owner may view (windows have no board;
  `services/feeds.py`). Drop maintenance for board-scoped tokens, as the
  calendar does, or say so on the token form.
- *Medium (before M5)*: the task page (`TaskPanel` board, status,
  milestone, maintenance window) and the task list columns name boards,
  statuses and milestones the viewer may not view; the visibility rule is
  applied only to people and team there.
- *Low*: the token result page builds the feed URL from the request host
  (`feed_token_views.py`, `request.build_absolute_uri`) instead of
  `feeds.absolute_url`, so `base_url` does not win there as it does in REST.
- *Low*: the calendar JSON still sends `status_group` for a hidden status
  (`services/calendar.py` `_task_record`).
- *Low (before M5)*: the `assignee=<username>` filter matches hidden users'
  usernames, which tells whether a hidden user is assigned to tasks you can
  see.
- *Low*: in `send_reminders`, the receipt claim and the bell for a due
  reminder are not in one atomic block (`services/notifications.py`), so a
  failing bell leaves a receipt and that bell is never sent.
- *Low*: `_send_email` holds a database transaction open during the SMTP
  send (`services/notifications.py`); if the commit fails after a successful
  send, the mail can go out twice.
- *Low*: due-reminder receipts pruned after 90 days can let a due bell fire
  again for a task that stayed overdue that long.
- *Low*: reloading the token result page re-posts the form (a new token);
  use post/redirect/get with a one-time display.
- *Low*: feed URLs carry the token in the query string, so a reverse proxy's
  access log records it; document log scrubbing or accept a path token.
- *Gap*: no "task closed" notification when a task is created already
  closed.
- *Decision*: the REST `TaskSerializer` shows nested board, status,
  assignees, team and creator as NetBox core does; decide whether to apply
  the board/people visibility rule there too.
- *Nit*: the overdue alert on object pages calls `overdue_for` without a
  limit (`template_content.py`); fetch `ALERT_LIMIT + 1` and a count.
- *Behaviour change to document*: `assignee=me` and `overdue=true` narrow
  the task filters (M5); check integrations that relied on the old
  assignee filter.

## Post-1.0 candidates

- Subtasks (single-level `parent`), bulk/scheduled apply jobs,
  netbox-branching "branch mode", calendar adapters for netbox-notices /
  netbox-calendar / change-control, recurring tasks,
  inline milestone editing.

## Recommended next milestone

0.1.0 (M1–M7, promoted unchanged from 0.1.0rc3) is the first stable release.
Next: maintenance releases (0.1.x) for defects, and the deferred items above
for a later minor version.
