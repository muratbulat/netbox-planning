# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

## [0.3.0] - 2026-12-16

### Added

- Workspaces ([guide](docs/workspaces.md), [administrator guide](docs/admin/permissions.md)):
  a board's NetBox owner is shown as a workspace badge (*Personal*, *Team*, *Shared*, *Custom*,
  *No members*, *Owner not set*) in the board list, on the board page, under the Kanban board title
  and on the Kanban board chooser. A `workspace` filter (`personal`, `team`, `shared`, `unset`) on
  boards and tasks (list filter forms and REST API) and a **Workspace** filter (All, Personal,
  Team, Shared) in *My work*. No new model and no migration.
- The board form has a **Workspace** chooser in place of NetBox's owner and owner group fields,
  offering only workspaces the user may use. Three custom board permission actions,
  `create_personal`, `share` and `transfer`, decide who may use a personal workspace (created on
  first use), give a board to a shared or custom owner, and change or remove an existing owner;
  a team owner needs current membership of its group. The rule is enforced for the form, REST
  API, bulk edit, CSV import and clone (HTTP 400 from the API); the setting
  `personal_owner_group` names the owner group of the personal owners the plugin creates.
- Reverse lookups from NetBox journal entries and change records to boards, tasks, milestones,
  columns, planned changes, links and references (`netbox_planning_task` and so on), so that
  administrators can constrain `extras.journalentry` and `core.objectchange` view permissions by
  board. No migration.
- Subscriptions and bookmarks on planning objects the user may not view are refused, and NetBox's
  "object changed or deleted" notifications are removed for subscribers who cannot view the
  object.
- System checks `netbox_planning.W001` and `W002` for `EXEMPT_VIEW_PERMISSIONS` that expose
  planning data, and the read-only command `manage.py planning_access_audit` (`--json`,
  `--fail-on-warning`, `--skip-users`) reporting counts and IDs of ownerless boards, unconstrained
  grants, assignments and subscriptions that no longer fit.
- Task page alert for people who may change a task whose assignees cannot view it, or whose team
  is outside the board's workspace.
- A tested reference permission configuration
  ([`docs/examples/workspace-permissions.json`](docs/examples/workspace-permissions.json)) with
  an LDAP / Active Directory group-mapping guide (directory mirroring was not tested; groups were
  simulated with NetBox groups).
- Architecture: decisions AD-18 to AD-20, threats T19 to T23, extension points A26.
- Task completion tracking: the task drawer and the task page show whether a closed task
  was completed or cancelled, when, who closed it and the note given, read from NetBox's
  change log and subject to the viewer's change-log and user permissions. The drawer
  links to the edit form with a completed column preselected (*Complete with a note*) or
  for any status change with a note, and to the task history.

### Changed

- NetBox lists the plugin as **NetBox Planning** on its installed plugins pages in every language
  (`PluginConfig.verbose_name`). The package, app label, URLs, API and menu are unchanged.

- **Behaviour change: parent visibility.** A task, column or milestone is visible only to users
  who may view it **and** view its board; a link or reference needs its own permission and view
  (to see) or *change* (to add, edit or remove) on its task; a planned change is bounded by its
  task. A permission on tasks no longer reaches tasks of a board the user may not view, and users
  who can only view a task can no longer add references or links to it. Child permissions can be
  left unconstrained.
- **Behaviour change: assignments.** A user who may not view a task cannot newly be assigned to it
  (UI, REST, GraphQL, bulk edit, import), and when the board has an owner a task's team must be
  one of the owner's groups. Existing assignments are kept and flagged, never removed.
- **Behaviour change:** the board form no longer shows NetBox's *Owner* and *Owner group* fields;
  the workspace chooser replaces them.
- Search results for boards, tasks and maintenance windows no longer show tenant, status or
  provider.
- The calendar's status, team and assignee filters ignore ids the viewer may not view.
- Kanban board: a compact one-row toolbar replaces the permanent filter grid. Search stays in the
  toolbar; the other filters (State, Priority, Status, Milestone, Tags, Assignees, Team, Assigned to
  me, Unassigned) move to a **Filter** panel whose button counts the filters in use; **My tasks** is
  a shortcut for *Assigned to me*. Active filters show as removable chips with **Clear all**. URLs,
  history, reloads and permission rules are unchanged. On desktop the toolbar area shrinks from
  216 px to 52 px (measured at 1280–2560 px).
- Kanban columns share the available width (15–30 rem) and scroll sideways only when they do not fit;
  on desktop the board takes the height left in the window and each column scrolls its cards under a
  fixed header. Column headers show a colour dot, the name, the count and **+**.
- Kanban quick-add opens on demand from **Add task** (or **+**) with focus in the input; Enter adds,
  Escape cancels, and a second Enter while a task is being created is ignored.
- Kanban cards: title and menu first, then linked objects, tags and team on one line, then
  priority (icon), due date, milestone, indicators and assignees; empty values render nothing.
- Kanban column management moves to a **⋮** menu at the end of the toolbar: **Add column** and
  **Manage columns**, each shown only with its permission (*add* or *view* statuses) and enforced
  again by the server. The permanent *Add column* column is gone and the column minimum drops from
  17 to 15 rem, so five columns fit without scrolling from about 1 250 px of board width (a window
  of about 1 600 px with the sidebar) instead of about 1 670 px (only the 2 560 px window measured).
- New **Display** menu on the Kanban board: show or hide empty columns and completed or cancelled
  columns, and compact or comfortable cards. Saved in the user's NetBox preferences
  (`plugins.netbox_planning.kanban`); no database change.
- The board's *State* filter is translated with a context, so Turkish no longer shows NetBox's
  "Eyalet" (region) for it.
- Switching a task between a completed and a cancelled column sets `closed_at` again;
  moving it between columns of the same closed group keeps it. The task page shows the
  closing time in the new closure panel instead of the schedule panel.
- Approving, applying or cancelling a planned change copies the task's due date into an
  empty *Planned for*, so rescheduling the task afterwards (form, calendar, bulk edit or
  REST API) no longer moves an approved date silently. Migration `0007` does the same for
  existing approved, applied and cancelled changes.
- *My work*, the overdue alert and their queries select the viewer's tasks with
  `EXISTS` instead of a join with `DISTINCT`, so PostgreSQL no longer re-runs the
  selection per row when table statistics are stale (2 000 tasks: 0.64 s → 0.045 s;
  10 000 tasks: 15.6 s → 1.2 s, measured on synthetic data). Results are unchanged.

### Fixed

- A task in a cancelled column showed a green "Done" label on Kanban cards, in *My work* and in
  the *My tasks* widget. The label now follows the status group: "Done" for completed,
  "Cancelled" for cancelled, and a neutral "Closed" when the viewer may not view the status.
  `closed_at` and the change history are unchanged.
- Deleting a task or a board, through the UI, bulk delete or the REST API, deleted its
  applied and cancelled planned changes. It is now refused (HTTP 409 from the REST API)
  while approved, applied or cancelled changes exist; planned and failed changes are still
  deleted with the task.
- A task status that has tasks could become a default (template) status, and a milestone
  that has tasks could move to another board, leaving tasks on a column or milestone of
  another board. Both are refused now.
- A status that has tasks can no longer switch between an open and a closed group, or
  between completed and cancelled: its tasks kept a wrong `closed_at` and missed their
  closing notifications. Switching between open groups, renaming and recolouring remain.
- A task could be due before it starts on the same day (due time earlier than start
  time). Equal, overnight and multi-day schedules are unaffected.
- An outage's estimated restoration may no longer be earlier than its start.
- Schedule conflicts missed a window starting exactly at a zero-length window, and a
  planned change dated the day after its task's maintenance window ended at midnight was
  not reported as outside that window.

### Security

- Users who may not view a board could see its tasks, columns and milestones through a direct
  permission: they now follow the board (see *Changed*). Comments and change history of planning
  objects can now be constrained by board, and notifications and new subscriptions and bookmarks
  follow the viewer's permission on the object. NetBox cannot deny, so unconstrained *view* grants on boards, journal entries or change
  records still reach everything; the audit command reports them. Change records of deleted
  objects are hidden from constrained users.
- The user who created, approved or applied a maintenance window or planned change is masked in
  the REST API unless the viewer may view that user, and the creator in the task table.
- An applied *create* planned change was visible to everyone who could view its task,
  including the created object's values, to users not allowed to view that object. It is
  now visible only together with the created object (list, detail, REST, GraphQL,
  calendar and object tabs), like an edit with its target.

## [0.2.0] - 2026-12-14

### Added

- *E-mail language* preference (plugin default, NetBox language, English or
  Turkish) and the plugin setting `default_email_language`, applied per
  recipient. Without the setting, e-mails follow the NetBox language as before.
- Planning e-mails have an HTML part beside the plain text, with a *View task*
  button (with `base_url`), and now also show the task ID, priority, the
  acting user (if you may view them) and, for "assigned" and "queued", the
  start of the description.

### Security

- Planned changes now require the planner and the applier to have `view` on
  objects set through object and multi-object custom fields, and refuse
  attribute lookups for them, as for other related objects. Before, a numeric
  ID of a hidden object was accepted, which also showed that it existed.

## [0.1.0] - 2026-12-09

First stable release. The application is 0.1.0rc3 unchanged: no new feature,
no new migration (see `docs/release-notes/0.1.0.md`).

### Changed

- Version 0.1.0; development status *Production/Stable*; installation from
  PyPI documented.
- The *Publish PyPI package* workflow publishes exactly the wheel and sdist
  attached to the GitHub release after checking them against its `SHA256SUMS`,
  rebuilding from the tag and comparing contents, and testing the wheel in
  NetBox; the `pypi` environment requires approval.
- The repository history no longer contains the third-party reference
  research removed in 0.1.0rc3 (rewritten before this release).
- Updated compatibility, rollback and development documentation.

### Fixed

- `tests/test_m5_notifications.py`: the e-mail queue test accepts the
  `connection` argument that NetBox after 4.7.6 passes to `get_queue`, and now
  also checks the enqueued job function, job id and payload.

## [0.1.0rc3] - 2026-12-09

### Removed

- Third-party product research, comparisons and reference screenshots
  (`docs/research/`) and every reference to them. Validation and permission
  messages were reworded; the Turkish catalogue is updated to match.

### Changed

- 28 user-facing texts are reworded (validation and permission errors, the
  *My work* empty state, the quick-add and description placeholders, the
  column weight help text and the plan-form banner). Meaning, HTTP status
  codes and behaviour are unchanged; clients that match on message text must
  be updated (see `docs/release-notes/0.1.0rc3.md`).
- README screenshots are regenerated with the new texts.

### Fixed

- Browser suite `m5` (tests only): its users now have an explicit calendar time
  zone, and fixtures, server and browser count days in it. The suite failed
  between 23:00 and 24:00 UTC, when the fixture day and the users' day differed.

## [0.1.0rc2] - 2026-12-05

### Added
- Planned changes: *Planned changes* panel on the task page; *Create a new
  task* dialog on the plan form (`planned-changes/plan/new-task/`, needs
  `add_task` and a visible board); *Stale* column on the list (computed only
  with `?with_checks=1`) and an effective-date range filter
  (`effective_date_after`, `effective_date_before`, also in REST).
- Integration API 1.1: `schedule_maintenance()` (shares the REST `ingest`
  service).
- Maintenance impacts on deleted objects: "Deleted object (type #id)"
  placeholder for superusers; `manage.py planning_prune_impacts`.
- `manage.py planning_uninstall`: removes NetBox's notifications,
  subscriptions, bookmarks, journal entries, image attachments and tag
  assignments of planning objects before `migrate netbox_planning zero`.
- netbox-branching: a branching resolver keeps planning models in main
  (ARCHITECTURE AD-15).
- README screenshots; release checklist in `docs/development.md`.
- Rollback, removal and branching checks, plus browser suites `m7` (keyboard,
  accessibility, mobile, light/dark, English/Turkish), `mail` (SMTP delivery
  to a loopback sink) and `rc2`.
- Turkish translations of the new strings.

### Fixed
- NetBox 4.7.0–4.7.3 compatibility: the generic object REST field, nested
  serializer validation and migration dependencies.
- `migrate netbox_planning zero` failed in the linked-object cleanup receiver.
- Accessibility and mobile defects found in the review (labels, contrast,
  overflow, target size).
- The planned-change list no longer nests a link inside the object link.

### Changed
- Badge colours chosen for 4.5:1 contrast (display only).
- CI: Security workflow uses gitleaks-action v3; the NetBox 4.7.0 row
  records query counts and allows one query more than the 4.7.6 baselines.

## [0.1.0rc1] - 2026-12-04

### Added
- M6 planned changes: record an edit of a NetBox object (or a new object) on a
  task and apply it later. Plan from an object page (*Plan change*), field
  picker validated through the target's REST serializer, secrets stripped, a
  deny-list of sensitive models, `plannable_models`, `require_approval` and
  `allow_self_approval` settings, approve/revoke (custom `approve` action,
  four-eyes by default), confirmed apply with stale detection and explicit
  overwrite, retry of failed changes, warnings (overlap, past, task window,
  other window, change freeze, gone target), a *Planned changes* tab, badge
  and alert on object pages, calendar items, REST (`planned-changes/`,
  `preview`, `approve`, `revoke`, `apply`, `cancel`, `map`), GraphQL
  (`planning_planned_change`), ObjectChange and journal audit trail and the
  `planned_change_applied` signal (`docs/planned-changes.md`).
- *Planning > Kanban*: the way into the kanban boards. Reopens the board last
  used in the kanban view while it stays visible, opens the only visible board
  directly, or lists the visible boards; *Switch board* on the kanban view
  returns to the list (`docs/kanban.md`).
- Architecture and implementation specification under `docs/architecture/`.
- Development scaffold: packaging, plugin configuration without models, test runner,
  CI, PyPI publishing workflow and pre-commit configuration.
- M1 core planning: boards (with automatic status seeding from default
  statuses), board-specific task statuses, milestones, tasks (priority,
  assignees, NetBox groups as teams, NetBox tags as labels, dates and times,
  integration `source`/`external_id`), links from tasks to any NetBox object
  and external references (CVE, GHSA, advisories, tickets, URLs).
- Standard NetBox list, detail, create, edit, delete, import, bulk edit and
  bulk delete views, filters, global search, navigation menu "Planning" and
  REST API endpoints under `/api/plugins/planning/`.
- Permission enforcement: object permissions with constraints (e.g. per
  tenant), restricted selectors and API references, counts and exports that
  never include hidden objects, and links only to objects the user can view.
- Internationalization: the plugin follows the NetBox interface language
  (Django `LocaleMiddleware`: the user's NetBox language preference, otherwise
  the browser's language). Catalogs for English (source) and Turkish under
  `netbox_planning/locale/`, compiled `.mo` files shipped in the wheel and sdist.
- M4 calendar (Planning › Calendar, `/plugins/planning/calendar/`): month,
  week, day and agenda views of dated tasks and milestones; filters for
  board, status, assignee, team and kind, all within the user's object
  permissions; clicking an event opens its detail page; *Add task* with the
  selected day as due date (native form, `add_task` only).
- Drag and resize to reschedule, for objects the user may change: confirmed
  in a dialog, saved through the normal REST endpoints (permission and
  constraint re-check, model validation, change log) with `If-Match`, so a
  concurrent change is refused (412) instead of overwritten. Cancel and every
  error restore the event with a localized message.
- Calendar REST endpoint `GET /api/plugins/planning/calendar/` (documented
  JSON and `format=fullcalendar`), backed by `services/calendar.py`, plus
  `Task.objects.in_range()` (half-open range overlap).
- User preference *Calendar time zone* (default: NetBox `TIME_ZONE`). Task
  times are wall-clock values and are shown as entered.
- FullCalendar 6.1.22 standard bundle and locales vendored with pinned
  SHA-256 digests (no CDN); licences in `THIRD_PARTY_NOTICES.md`.
- M4 maintenance windows and outages: `MaintenanceWindow` (kind, status,
  start, end/ETR, provider and reference, tenant, change freeze) and
  `MaintenanceImpact` (affected NetBox objects with impact level), with
  standard views, filters, search, menu *Maintenance* and REST endpoints
  `maintenance-windows/` and `maintenance-impacts/`; tasks can reference a
  maintenance window. Impacts and counts respect object permissions.
- Maintenance windows and outages on the calendar (read-only, kind
  *Maintenance and outages*), converted to the calendar time zone.
- Schedule warnings, computed on the server: overlapping maintenance
  windows and outages that affect the same objects, on the calendar and
  on the window page. Warnings never reveal windows or objects the user
  cannot view.
- Week and day views open at 07:00; the whole day stays reachable.
- Provider notices: `POST /api/plugins/planning/maintenance-windows/ingest/`
  creates or updates the window for a provider and reference (provider by ID
  or slug) and can replace its impacts.
- Affected objects when creating a window: `impacts` in the REST create
  request and an *Affected objects* fieldset on the add form. Every target
  must be visible to the user and impact permissions apply; otherwise
  nothing is saved.
- Window API responses list the window's tasks and (single-object
  responses) its impacts, limited to what the caller may view.
- *Upcoming maintenance* panel on device, site, rack, interface, circuit,
  prefix, IP address, VLAN and virtual machine pages (configurable with
  `object_tab_models`).
- Not yet available: planned changes on the calendar and the planned-change
  warnings (M6).
- M2 object integration: a *Tasks* tab (badge of open tasks, Open/All,
  *Add task* with the object pre-linked, *Link existing task*) on the pages
  of the `object_tab_models`, and an *Add task* button on those pages. Only
  tasks the viewer may see, through links the viewer may see, are listed and
  counted.
- Linking several objects at once: the *Add linked object* form takes one
  object type and several objects; all or nothing, links that exist are
  kept. REST `POST /api/plugins/planning/tasks/{id}/link/` does the same.
- REST `POST /api/plugins/planning/tasks/upsert/`: create or update the task
  of a `source`/`external_id` pair (safe under concurrent calls) and add
  links and references in the same transaction. Task filters
  `object_type`/`object_id`, `reference` and `reference_scheme`; single-task
  responses list the task's visible `object_links` and `references`.
- GraphQL (read-only): `planning_*` queries for boards, statuses,
  milestones, tasks, links, references, maintenance windows and impacts,
  with filters (including linked object and reference) and object
  permissions applied on every level.
- Python integration API 1.0, `netbox_planning.integration`: `ensure_task`,
  `link_objects`, `add_reference`, `find_tasks`, each with an explicit,
  active user (no implicit superuser), permission checks, transactions and
  change logging. See `docs/integration.md`.
- When a linked object is deleted (UI, API, bulk delete or cascade), its task
  links are removed, change-logged, and the task gets a journal entry that
  does not name the object. The task and its other links and references are
  kept. Maintenance impacts of deleted objects are retained (hidden).
- Test environment safety (`tools/db_budget.sh`): the browser test server and
  the unit tests connect as dedicated roles with connection limits (12 and 16)
  that own only their test databases; a preflight refuses to start without
  enough free connection slots; a sampler checks the live NetBox while tests
  run; stopping waits until every test connection is closed. Parallel slots (M3) are listed below.

- M3 Kanban board (*Kanban* tab and button on a board): columns from the
  board's statuses with permission-aware counts and server-side column
  pagination (plugin setting `column_page_size`, default 100); cards with
  priority, assignees, team, tags, milestone, schedule label, linked-object
  indicators and an overdue marker; drag and drop between and inside columns
  (SortableJS, vendored); a card *⋯* menu as the keyboard and no-JavaScript
  alternative; quick add per column; add column; filters kept in the URL.
- Task drawer (native modal dialog) with per-field editors, conflict
  handling, unsaved-changes confirmation and a link to the full page; opens
  from cards, `?task=<id>` and calendar task events. *Open on board* link on
  the task page and a *Board* button on the calendar.
- REST `POST /api/plugins/planning/tasks/{id}/move/` (optional `If-Match`;
  200 with `ETag`, 400, 403, 404, 409, 412) and
  `POST /api/plugins/planning/tasks/quick-add/`.
- Support for parallel runs with isolated test databases and Redis instances and
  several browser-test instances (`NBP_E2E_DB`, `NBP_E2E_PORT`,
  `NBP_E2E_STATE`, `NBP_E2E_REDIS_DB`; shared role limit 20); connections do not
  persist (`CONN_MAX_AGE = 0`).
- User guide: `docs/kanban.md`.
- Turkish and English catalogs cover all M3 strings.

- M5 *My work* (Planning › Work › My work): your open tasks in five buckets
  (overdue, due today, due soon, later, no due date) in your calendar time
  zone, with scope tabs *My work*, *Assigned to me* and *My teams*, totals,
  the first 50 rows per bucket and a link to the filtered task list; rows open
  the task drawer. User guide: `docs/my-work.md`.
- Dashboard widget *My tasks* (max rows, include team-queued tasks).
- Overdue alert on the `object_tab_models` pages: your own overdue tasks
  linked to the object, each with *Dismiss* (re-armed when the task is
  rescheduled).
- Calendar feeds (Planning › Configuration › Calendar feeds, *Subscribe* on
  the calendar): personal, read-only, revocable iCalendar subscriptions at
  `/plugins/planning/calendar.ics?token=…` with board scope, kinds, days
  ahead and optional expiry; the address is shown once. RFC 5545 output
  (DTSTAMP, task times kept, maintenance status). REST
  `/api/plugins/planning/feed-tokens/` (own tokens only; secret returned
  once on create). User guide: `docs/calendar-feeds.md`.
- Notifications: NetBox bell and plain-text e-mail (in the recipient's
  language) when you are assigned, when a task is queued for your team, on
  comments on tasks you follow and on `@mentions`; opt-outs per kind in the
  NetBox preferences (the bell always stays). Hourly system job *Planning
  reminders*: one digest e-mail per user and day from 06:00 local time and
  a bell entry for each newly overdue task. Delivery is idempotent and
  happens after the change commits; e-mail goes through the `low` queue.
  Planning events reach NetBox event rules. Settings `email_notifications`,
  `reminder_lookahead_days` and new `base_url`. User guide:
  `docs/notifications.md`.
- REST `GET tasks/overdue/` (optionally per object) and
  `POST tasks/{id}/dismiss-overdue/`; task filters `assignee=me` (the My
  work rule) and `overdue=true` (in the user's calendar time zone).
- Integration signals `task_created`, `task_status_changed` and
  `task_closed` in `netbox_planning.signals`, sent after commit.
- Models `TaskOverdueDismissal`, `CalendarFeedToken`, `NotificationReceipt`
  (migrations `0004`, `0005`; private, not change-logged).
- Turkish and English catalogs cover the M5 strings merged so far.

### Changed
- Task ordering inside a column uses weight steps of 100; a move takes the
  midpoint between its visible neighbours, and a full column is renumbered
  without change-log entries and without changing other cards' ETags.

### Security
- M7 hardening: the task page, list, export and REST representation name
  boards, statuses, milestones, maintenance windows, teams, creators and
  people only if the viewer may view them (hidden: `null` or left out); the
  calendar JSON sends no `status_group` for a hidden status.
- The `assignee`, `assignee_id` and `team_id` task filters match only users
  and groups the requester may view (own user and teams always): a behaviour
  change for integrations.
- A feed token limited to boards leaves out maintenance windows.
- Creating a feed token is post/redirect/get with a one-time display; a
  reload no longer creates a token; the feed URL follows `base_url`.
- Maintenance `ingest` answers a reference taken by a hidden or unchangeable
  window with 400, like the unique constraint (was 403).
- Planned changes: actions on a change the user may not view are 404;
  related objects in a payload must be numeric IDs; diffs name related
  objects per viewer; secret-named custom fields are stripped.
- Notifications: a due bell and its receipt commit together, no transaction
  stays open during SMTP, and a task created already closed sends
  `task_closed`.
- Moves and quick add re-check the user's permissions and constraints after
  the save and roll back otherwise; stale moves are refused (409/412).
- Cards and the drawer never show names or counts of related objects the
  user cannot view (assignees, team, milestone, maintenance window, links,
  references); filter choices and counts are restricted the same way.
- Drawer edits are change-logged with the true pre-change state; a write
  refused by the post-save permission check discards queued events and
  webhooks. Moves lock the source and target statuses (pk order), then the
  task; a task whose column changed meanwhile is a conflict.
- The *Unassigned* filter ignores assignees the viewer cannot see; the drawer
  names the board and status only if the viewer may view them; REST `move`
  answers 204 and `quick-add` 201 without a body when the result is not
  visible to the caller; the column offset is clamped and user, team and tag
  choice lists are capped at 500 options; the board total counts only tasks
  in visible columns.
- Drawer controls exist only for permitted fields; hidden assignees and tags
  survive a save by a user who cannot see them.
- M5: My work, the widget and the overdue alert list only tasks the viewer
  may view and name boards, statuses, people and teams only when visible;
  only a task's own assignees (or its unassigned team) may dismiss its
  warning.
- Calendar feed tokens: 240-bit secrets stored as SHA-256 only, shown once,
  owner-only (superusers included), at most 20 per user, never valid for the
  REST API. The feed runs with the owner's current permissions, never names
  people or hidden related objects, and a board-scoped token never widens.
  The same 401 for every unusable token, no token in logs, Referer or the
  browser cache; no server-side cache, so revocation and permission changes
  apply on the next request; at most 1000 events. Operators should mask `?token=` in
  web server access logs and set `base_url` when `ALLOWED_HOSTS = ['*']`
  (`docs/calendar-feeds.md`).
- Notifications reach only active users who may view the task when it is
  delivered, never the actor; `@mentions` of unknown or ineligible users are
  ignored silently; e-mails name board and status only when visible. E-mail
  links are built from `base_url` only, never from the request's Host
  header.

### Performance
- The overdue alert on object pages loads only the tasks it shows.
- The planned-change REST list issues no per-row queries.

### Fixed
- The task page and the task list showed assignees, team and creator to
  anyone who could view the task; they now follow the board's rule (people
  need `users.view_user`, teams `users.view_group`; you always see
  yourself).
- The calendar JSON endpoint and calendar page name related objects only
  when the viewer may view them, as the iCalendar feed does.
- Creating the first link to an object type (UI or REST) failed with
  "Operation failed due to object-level permissions violation"; links of a
  type that already had links were unaffected.
- Editing a linked object's note failed with "This field is required." on
  the (read-only) object field.
- The task add form no longer shows empty rows for the hidden linked-object
  fields, and names the linked object's type capitalised.
- `just messages` no longer fails once the plugin has a `graphql` package
  (it ran Django with the package directory first on `sys.path`).
- Browser suites: the isolated server no longer keeps one PostgreSQL
  connection per request; a long run could exhaust the connection slots of
  the PostgreSQL server it shares with the installation.
- OpenAPI schema: maintenance window responses document `impacts`
  (single-window responses) and `tasks` as arrays of impacts and brief
  tasks; component descriptions no longer show an internal docstring.
- Window lists no longer prefetch every impact of the listed windows (loaded
  but never returned).
- Provider notices: two first notices for the same reference at once no
  longer fail with a duplicate error or a server error; the second updates
  the window.
- Notice ingestion with impacts no longer reveals an impact the caller
  cannot view on a listed object ("already impacted"); that impact is kept.
- The *Upcoming maintenance* panel no longer loads an object's ended
  windows.
- `just messages` updates only the plugin's own languages; with `--all` it
  also created plugin catalogs for every language in NetBox's `LOCALE_PATHS`.
- Task add and edit forms now show the Description field (M1 browser
  verification, D1).
- Linked objects and references are titled as in the navigation menu
  ("Linked Objects", "References") instead of "Task Objects" and "Task
  References" (D2). Only display names changed; models, API and URLs are
  unchanged and no migration is needed (NetBox ignores verbose-name changes).
- Edit forms no longer show a Help button that led to a 404: the plugin ships
  no NetBox model documentation (D3).
- Boards that have tasks can be deleted again; previously the delete was
  refused because Task→TaskStatus was `PROTECT` (D4). It is now `RESTRICT`
  (migration `0002`, no schema change): a status that tasks still use can
  only go with its board.
