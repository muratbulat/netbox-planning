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

## M2 — Linking, references, object tabs, GraphQL

- TaskObject and TaskReference models; link form (type + multi-select);
  target-delete cleanup.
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
