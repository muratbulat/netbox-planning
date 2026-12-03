# Implementation roadmap

Status: plan, for review. Each milestone ends with green CI, updated docs
and CHANGELOG, and a local commit series. Nothing is pushed or published
until the maintainer authorises it.

Milestone ids match the *MS* column of the
[feature parity matrix](../research/FEATURE_PARITY_MATRIX.md).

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

## M3 — Kanban board

- Board view: columns, cards, schedule labels, filter chips.
- SortableJS vendored; `move` endpoint with weight rebalancing; keyboard
  "Move to…" alternative; live-region announcements.
- Quick-add, add column, drawer with inline field editors (HTMX).
- Column pagination.

Exit: Danbyte workflows W2, W4, W5 reproduced (see
[USER_WORKFLOWS.md](../research/USER_WORKFLOWS.md)).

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

## M6 — Planned changes

- PlannedChange model, plannable-model resolution, diff engine, secret
  stripping, plan form.
- Preview, stale detection, overlap and schedule conflicts.
- Approve / revoke / apply / cancel with confirmation views and REST
  actions; change logging and journal entries; branch guard.
- Object-page *Planned changes* tab, badge and *Plan change* button.
- CI row with netbox-branching installed (if its licence permits CI use;
  otherwise mocked).

Exit: Danbyte workflows W7, W8 reproduced with explicit approval and
confirmation.

## M7 — Hardening and 0.1.0 release candidate

- Integration API 1.0 frozen, signals, documentation for plugin authors.
- Accessibility pass, dark mode, mobile layout.
- Performance: board with 2 000 tasks, calendar 800-day range, query
  counts asserted in tests.
- Documentation: user guide, admin guide (permissions examples,
  settings), screenshots of netbox-planning itself.
- Release checklist; PyPI publication only after explicit authorisation.

## Post-1.0 candidates

- Subtasks (single-level `parent`), bulk/scheduled apply jobs,
  netbox-branching "branch mode", calendar adapters for netbox-notices /
  netbox-calendar / change-control, recurring tasks, Danbyte data import,
  inline milestone editing.

## Recommended next milestone

**M1 — Core models and generic UI.** It has no frontend risk, exercises the
whole packaging and CI chain with real migrations, and every later
milestone depends on its models. Start with `TaskStatus` seeding and
`Task.clean()` tests ported from Danbyte's `planning/tests.py`.
