# Feature parity matrix: Danbyte Planning & Calendar → netbox-planning

Status: research, input to the architecture. Every feature the plugin is
asked to provide is listed once, with the evidence for how Danbyte behaves,
the NetBox mechanism that will carry it, and a classification.

## Legend

**Evidence** (how Danbyte's behaviour is known):

| Mark | Meaning |
|---|---|
| L | Observed live in the sandbox, 2026-12-02 ([LIVE_SANDBOX_ANALYSIS.md](LIVE_SANDBOX_ANALYSIS.md)) |
| S | Read from `danbyte@0e091eb6` (v0.20.0) source; file cited |
| — | Not present in Danbyte |

**Classification** (what netbox-planning does with it):

| Class | Meaning |
|---|---|
| **Parity** | Same behaviour, NetBox-native implementation |
| **Adapted** | Same user outcome through a different, NetBox-native mechanism |
| **Improved** | Parity plus a fix for a quirk recorded in the research |
| **Extension** | Not in Danbyte; required by the project brief |
| **Deferred** | Planned, after v1.0 |
| **Omitted** | Not reproduced; reason given |

**Status** (the calendar-sources row, section 7 and the REST row updated for 0.1.0rc1 on 2026-12-04; otherwise reconciled with the code, tests and history on 2026-12-03, commit
after `c4bc1cb`):

| Status | Meaning |
|---|---|
| **Tested** | Implemented and covered by automated tests (unit/integration, and browser where noted) |
| **Implemented** | Present (often inherited from NetBox) but without a test of its own |
| **Partial** | Some of the row exists; the evidence column names what is missing |
| **Not implemented** | Nothing yet; the MS column gives the milestone |
| **Deferred** / **Omitted** | As classified above |

**Milestone** refers to [`IMPLEMENTATION_ROADMAP.md`](../architecture/IMPLEMENTATION_ROADMAP.md)
(M1 core models … M7 release).

NetBox mechanisms are verified against v4.7.6 in
[`NETBOX_EXTENSION_POINTS.md`](../architecture/NETBOX_EXTENSION_POINTS.md).

---

## 1. Boards and statuses

| Feature | Ev. | Danbyte behaviour (reference) | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Planning boards (CRUD, tags, task count) | L S | `planning/models.py:26-50`; list columns Board/Description/Tags/Tasks/Updated | `Board(PrimaryModel)`; generic list/edit/delete/bulk views; `task_count` annotation | Parity | M1 | Tested | M1; view/API test cases, `test_permissions` counts, e2e M1 |
| Board slug from name | L S | Client-side slugify on create | `SlugField` + NetBox slug auto-fill | Parity | M1 | Implemented | `SlugField`; auto-fill not covered by a test |
| Board tenancy | S | Mandatory per-tenant column; all rows scoped | Optional `tenant` FK on Board; tasks inherit; scoping through ObjectPermission constraints | Adapted | M1 | Tested | tenant constraint tests (`test_permissions`) |
| Custom statuses (board columns) | L S | `TaskStatus` per board: name, semantic group, colour, weight | `TaskStatus(NetBoxModel)` with `board` FK | Parity | M1 | Tested | `test_models`, view/API test cases |
| Semantic groups (backlog, unstarted, started, completed, cancelled) | S | Closed = completed or cancelled | `TaskStatusGroupChoices`; `is_closed` property | Parity | M1 | Tested | `closed_at`/`is_open` tests |
| Default columns on a new board | S | Copy tenant's `is_default` statuses (dedupe by name, lightest wins); else seed 4 | Template statuses = `TaskStatus` rows with `board=NULL`; copied on board create; fallback seed Backlog/To do/In progress/Done | Adapted | M1 | Tested | `test_template_statuses_are_copied`, seeding tests |
| Delete a status that still has tasks | L S | Refused (`PROTECT`), "must be empty" tooltip | `on_delete=PROTECT`; NetBox delete view shows the protected-objects error | Parity | M1 | Tested | refused while in use; `RESTRICT` since D4 so a board deletes with its tasks |
| Cross-board status catalog (edit a name on every board) | S | `task-status-manager.tsx` fans PATCH out to each board | Status list filtered by board; template statuses for new boards; bulk edit for the rest | Adapted | M1 | Tested | template statuses + bulk edit (view test cases) |
| Labels | S | Tenant-wide `TaskLabel` with API but **no UI editor** | NetBox **Tags** on tasks (coloured, weighted, filterable, already managed in core) | Adapted | M1 | Tested | NetBox tags on tasks (view test cases use tags) |

## 2. Tasks

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Task CRUD | L S | Title, markdown description, status, priority, dates, milestone | `Task(NetBoxModel)`; `ObjectView` page with tabs; edit/delete/bulk/import | Parity | M1 | Tested | view/API test cases, e2e M1 |
| Priorities none/low/medium/high/urgent | L S | Badges with chevrons; sort urgent first | `TaskPriorityChoices` with colours; ordering by rank | Parity | M1 | Partial | choices and badges tested; `priority_rank` exists, urgent-first board ordering needs M3 |
| Start/due date with optional time | L S | Separate date and time; time needs its date; due ≥ start | Same four fields; `clean()` validation with the same messages | Parity | M1 | Tested | `test_date_rules`, calendar spans |
| Assignees (multiple users) | L S | M2M users from assignable-users endpoint | `assignees` M2M `users.User`; TomSelect picker via NetBox users API | Parity | M1 | Tested | API/permission tests |
| Team (assignment group / queue) | L S | `assigned_group` FK `auth.Group`; picker lists **all** groups | `team` FK `users.Group` (NetBox's own group model) | Parity | M1 | Tested | API/calendar filter tests |
| "My work" rule | S | Assigned to me OR my team with no assignees (`viewsets.py _mine_q`) | `TaskQuerySet.for_user(user)` used by My tasks, overdue, reminders | Parity | M2 | Tested (M5) | `TaskQuerySet.for_user` tested; used by My work, the My tasks widget and the overdue alert (M5) |
| Milestones | L S | Per board, optional due date, colour, weight, task rollup; delete keeps tasks | `Milestone(NetBoxModel)`, `on_delete=SET_NULL` from Task | Parity | M1 | Tested | view/API test cases, calendar |
| Subtasks | — | Not in Danbyte (no parent field, no UI) | Optional `parent` FK on Task, single level | Deferred | post-1.0 | Deferred | post-1.0 |
| Checklists | — | Not in Danbyte | — | Omitted (use subtasks later) | — | Omitted | — |
| Comments | L S | Journal on `planning.task` | NetBox **Journal** (`JournalingMixin`) | Parity | M1 | Implemented | NetBox journal inherited; no plugin test |
| @mentions in comments | S | Regex `@username`, tenant users only (`audit/api.py:864-879`) | `post_save` on `extras.JournalEntry` for Task objects → notification | Parity | M5 | Tested (M5) | `signals.journal_entry_created` → `services.notifications` (`TASK_MENTIONED`); only active users who may view the task; unknown names ignored |
| Change history | S | Audit app registers planning models | NetBox **change logging** (`ObjectChange`), automatic for `NetBoxModel` | Parity | M1 | Tested | `ObjectChange` assertions (calendar, ingest) |
| Custom fields, export templates, saved filters on tasks | — | Customization registry exposes tasks as CF targets | NetBox features inherited by `NetBoxModel` | Extension | M1 | Implemented | inherited; export covered by `test_export_excludes_hidden_tasks` only |
| Board limit of 500 tasks | L | `page_size=500` | Columns paginate ("show N more") server-side | Improved | M3 | Tested (M3) | Columns load `column_page_size` cards (default 100, 1–500) and *Show more* appends the next page |

## 3. Kanban

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Columns by status weight | L S | Left to right by weight, name | Board view template | Parity | M3 | Tested (M3) | `board_kanban` view, tab *Kanban* |
| Drag between columns | L S | `PATCH {status, weight}`; card snaps back on error | SortableJS (vendored) → `POST /api/plugins/planning/tasks/{id}/move/` | Parity | M3 | Tested (M3) | SortableJS vendored; `move` endpoint; card restored on any error |
| Reorder inside a column | L S | Not supported; drop always goes to the bottom | Supported: `move` takes `before`/`after` ids; server rebalances weights | Improved | M3 | Tested (M3) | `move` with `before`/`after`; midpoint weights, renumbering when no gap remains |
| Quick-add (inline, Enter to add) | L | Inline input per column; Enter posts; Esc cancels; blank ignored | HTMX form per column returning a card fragment | Parity | M3 | Tested (M3) | Deviation: plain `fetch` POST returning JSON and a card fragment, not HTMX |
| Add column from the board | L | Dashed rail; default group unstarted | HTMX inline form (needs `add_taskstatus`) | Parity | M3 | Tested (M3) | Deviation: plain JSON POST, not HTMX |
| Assignee filter strip | L S | Client-side filter, "N of M" count | Server-side `?assignee=` / `?unassigned=` chips, HTMX re-render | Adapted | M3 | Tested (M3) | Deviation: a filter form (search, state, mine, unassigned, assignee, team, priority, status, milestone, tag) submitted by GET reload; state in the URL; counts of visible tasks only |
| Card content | L | Priority, ≤2 labels, team, avatars, title, ≤3 object chips, schedule label, milestone, description icon | Card template; labels = tags | Parity | M3 | Tested (M3) | Hidden related objects are never named or counted |
| Overdue label on a Done card | L | Shows red "4 days overdue" even in Done | Schedule label suppressed for closed groups | Improved | M3 | Tested (M3) | Schedule label suppressed for closed groups |
| Task drawer (`?task=`) | L | Right sheet with inline property editors | Native modal `<dialog>` loaded by `fetch`; `?task=` opens it | Parity | M3 | Tested (M3) | Deviation: not an offcanvas or HTMX; no journal comments in the drawer (use the full page) |
| Inline property editing | L | Each field saves immediately | Per-field forms through one validated endpoint (`task_field`) | Parity | M3 | Tested (M3) | Controls only for permitted fields; ETag conflict handling |
| Full task page | L | Centred page, property strip | `ObjectView` with tabs | Parity | M1 | Tested | M1; e2e M1 |
| Keyboard access | S | Enter opens a card; Enter/Esc in inputs | Same, plus SortableJS keyboard fallback: "Move to…" status menu on each card | Improved | M3 | Tested (M3) | Card *⋯* menu works without JavaScript; drawer focus trap, Escape cancels |

## 4. Object linking

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Link tasks to any object | L S | `TaskLink` (type label + UUID), view permission on target, immutable, no duplicates | `TaskObject` generic FK (`ObjectType` + integer id); target `view` permission checked; unique constraint | Parity | M2 | Tested | M1 (pulled forward); `test_permissions`, `test_models`, e2e M1 |
| Which types are linkable | L | ~30 registered types | Any **public** NetBox model (core and plugins) with an API, optionally limited by `PLUGINS_CONFIG` `linkable_models` | Adapted | M2 | Tested | `linkable_models` setting; denied-type tests |
| Multi-select linking | L S | Picker with checkboxes; one POST per object | One form, `DynamicModelMultipleChoiceField`; bulk create | Parity | M2 | Tested | M2: one type + several objects, all or nothing, existing links kept; also REST `link`; `test_m2_linking`, e2e M2 |
| Device link card with faceplate | L | Rich card, front/rear image toggle | Compact device row; device-type image when present | Adapted | M6 | Not implemented | M6 |
| Tasks tab on object pages | S | `withTasksTab` on detail shells, Open/All | `register_model_view(model, "tasks")` + `ViewTab` badge, on configured models | Parity | M2 | Tested | M2: `planning_tasks` tab on the nine `object_tab_models`, open-task badge, Open/All, empty states, pagination; `test_m2_tabs`, e2e M2 (en/tr, light/dark) |
| Overdue warning on object pages (dismissible) | S | Assignee-only, per due moment, re-arms on reschedule | `PluginTemplateExtension.alerts()` + `TaskOverdueDismissal` | Parity | M5 | Tested (M5) | `template_content.OverdueAlert`, `alert_views.TaskDismissOverdueView`; re-arms when `due_key` changes |
| Add task from an object | S | Dialog pre-links the object | Task add form with `link_object_type`/`link_object_id` initial data | Parity | M2 | Tested | M2: tab button and *Add task* button on object pages; `test_m2_linking`, `test_m2_tabs`, e2e M2 |

## 5. Calendar

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Month view (Mon-first, ISO weeks) | L | 6×7 grid, bars tinted by status | FullCalendar `dayGridMonth`, `firstDay: 1`, `weekNumbers` | Parity | M4 | Tested | `test_calendar`, e2e calendar |
| Week and day views | S | Hour grid, all-day band, now-line | FullCalendar `timeGridWeek`/`timeGridDay` | Parity | M4 | Tested | e2e calendar (07:00 scroll, slots) |
| Sources: tasks, milestones, planned changes, maintenance | L S | Exactly four (`calendar.py`) | Feed endpoint returning the four kinds, plus outages as a maintenance kind | Parity | M4 | Tested | tasks, milestones, maintenance, outages and (M6) planned changes; `unavailable_kinds` is empty |
| Board filter (not applied to events) | S | Deliberate | Same, plus kind toggles | Parity | M4 | Tested | `test_calendar`, e2e calendar |
| Drag to reschedule tasks and milestones | S | Moves both dates; times untouched | FullCalendar `eventDrop` → permission-checked endpoint | Parity | M4 | Tested | If-Match conflicts, validation, permission loss; e2e calendar |
| Timezone | L S | Badge; mixed server/user/browser TZ (quirk) | Single rule: user preference, else `TIME_ZONE`; times serialised with offsets | Improved | M4 | Tested | `TimezoneTest`, DST checks in e2e calendar |
| Window limit 800 days | S | 400 on longer ranges | Same limit | Parity | M4 | Tested | `test_calendar` range tests; 800-day feed timed at 0.87 s with 2 000 tasks |

## 6. Maintenance windows and outages

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Maintenance windows | S | `MaintenanceEvent` kind maintenance; ends required; provider; external ref | `MaintenanceWindow(PrimaryModel)` kind=maintenance | Parity | M4 | Tested | `test_maintenance`, e2e maintenance |
| Outages | S | Same model, kind outage, ETR instead of end | Same model, kind=outage, `etr` | Parity | M4 | Tested | `test_maintenance`, e2e calendar |
| Status catalog with flags (suppresses alerts, closed) | S | Rows from shared status catalog | `MaintenanceStatusChoices` (extendable through `FIELD_CHOICES`); closed set fixed in code | Adapted | M4 | Tested | open/closed sets tested |
| Impacted objects with level | S | `EventImpact` no_impact/reduced_redundancy/degraded/outage | `Impact` generic FK + level | Parity | M4 | Tested | `test_maintenance`, `test_maintenance_integration` |
| Provider de-duplication on (provider, external_ref) | S | Unique constraint; ingest upsert | Same constraint; REST `ingest` action | Parity | M4 | Tested | unique constraint; `ingest` incl. concurrent first notices (unit + e2e) |
| Alert silencing | S | Drives a monitoring `Silence` | No NetBox monitoring; emit NetBox events (webhooks/event rules) instead | Omitted | — | Omitted | — |
| Upcoming maintenance panel on object pages | S | Device/circuit/power/cooling pages | `PluginTemplateExtension.right_page()` | Parity | M4 | Tested | `UpcomingPanelTest`, scaling test, e2e en/tr light/dark |
| Relationship to netbox-notices | — | — | Optional read-only display of netbox-notices circuit maintenances in the calendar when installed | Deferred | post-1.0 | Deferred | post-1.0 |

## 7. Planned changes

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Record a change against an existing object | L S | Target edit form in "plan mode"; only changed keys stored with `before` | Plugin *Plan change* form: pick fields, enter values; validated through the target's REST serializer (`partial=True`); diff stored | Adapted | M6 | Tested | `PlanTest`, `e2e_m6` plan flow |
| Plan creation of a new object | S | `kind=create`, validated at plan time | Same, `kind=create` | Parity | M6 | Tested | `PlanTest` create cases, REST create |
| Change preview (from → to) | L | Field-level diff with labels | Diff table rendered from `display` and live values | Parity | M6 | Tested | `display_rows`, REST `preview`, detail page diff (`e2e_m6`) |
| Secrets never stored | S | Write-only fields matching a secret pattern stripped | Same rule | Parity | M6 | Tested | `PLAN_SECRET_FIELD_RE`, secret custom fields (`SecurityReviewTest`) |
| Stale detection at apply | S | 409 with stale fields; "Overwrite and apply" | Apply confirmation view shows stale fields; overwrite needs an explicit checkbox | Parity | M6 | Tested | `ApplyStale` → 409, overwrite checkbox (`LifecycleTest`, `e2e_m6` stale flow) |
| Conflict detection between plans | — | Multiple plans per object allowed; conflicts only at apply | Warn when two open plans touch the same field of the same object, or when a change date falls outside its task's maintenance window | Extension | M6 | Tested | `checks()`: overlap, past, outside_window, window, freeze, gone (`VisibilityAndChecksTest`) |
| Explicit approval | — | None; Apply runs immediately with no confirmation (L) | New `approved` state; custom permission action `approve`; optional four-eyes (approver ≠ author) | Extension | M6 | Tested | `approve_plannedchange`, `require_approval`, `allow_self_approval` (`LifecycleTest`, `e2e_m6`) |
| Explicit confirmation before apply | L | None | Confirmation view (POST with confirm token) | Improved | M6 | Tested | apply confirmation view, keyboard apply (`e2e_m6`) |
| Apply attribution and audit | S | Change log + journal note on target | Applied inside NetBox's change-logging request context → `ObjectChange` by the applying user; journal entry on target and task | Parity | M6 | Tested | ObjectChange with `request_id`, journals on target and task, `planned_change_applied` signal (`LifecycleTest`) |
| Planned-change badge and tab on object pages | S | Header pill, list markers, field markers, rack ghost | Header badge + *Planned changes* tab; list/field markers and rack ghost omitted | Adapted | M6 | Tested | tab badge, *Plan change* button, alert (`UITest`, `e2e_m6`, `QueryBudgetTest`) |
| Apply in bulk / scheduled | — | — | NetBox background job applying approved changes for a task | Deferred | post-1.0 | Deferred | post-1.0 |
| Branch-based staging | — | — | Optional hand-off to netbox-branching | Deferred | post-1.0 | Deferred | post-1.0 |

## 8. My work, notifications, feeds

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| My Tasks | S | Dashboard widget, open tasks sorted by due then priority | `MyTasksWidget` (dashboard) + *My work* page and menu item | Parity | M5 | Tested (M5) | Widget (max rows, team-queued option) and the *My work* page with scopes and five buckets |
| Overdue list API + dismissal | S | `tasks/overdue/`, `dismiss-overdue/` | Same REST actions | Parity | M5 | Tested (M5) | REST `tasks/overdue/` (optionally per object) and `tasks/{id}/dismiss-overdue/`; same rules as the object-page alert |
| Notifications: assigned, queued, mention, comment | S | Bell + e-mail, per-user opt-outs | NetBox core `Notification` (bell) + optional e-mail; opt-outs in user preferences | Parity | M5 | Tested (M5) | Bell always, e-mail per preference `email_*`; idempotent (`NotificationReceipt`); planning events reach NetBox event rules |
| Daily due reminders | S | Command at 06:45 via systemd timer | NetBox **system job** (hourly; one digest per user from 06:00 local), no cron needed | Adapted | M5 | Tested (M5) | `jobs.PlanningReminderJob`; bell per newly overdue task once per due moment |
| Daily digest section | S | Monitoring digest "Planned work" | Covered by the reminder e-mail | Omitted | — | Omitted | — |
| Event-rule integration | — | — | Model events flow through NetBox event rules / webhooks automatically | Extension | M1 | Implemented | inherited from `NetBoxModel`; no plugin test |
| iCalendar feed | S | `calendar.ics?token=<API token>`; no DTSTAMP; task times dropped | Per-user, revocable, read-only **feed token**; RFC 5545 compliant (DTSTAMP, times kept) | Improved | M5 | Tested (M5) | `calendar.ics`, token pages and REST `feed-tokens/`; hashed secrets, board scope, 5-minute cache, 1000-event cap |
| REST API | L S | `/api/planning/...` | `/api/plugins/planning/...` NetBox REST conventions, brief mode, filters | Parity | M1–M6 | Partial | M1, M2 (`link`, `upsert`, link/reference filters) and M4 endpoints tested, OpenAPI schema tested; M3 `move` and `quick-add` implemented; M5 `feed-tokens/`, `tasks/overdue/` and `dismiss-overdue/` implemented; M6 `planned-changes/` with `preview`, `approve`, `revoke`, `apply`, `cancel`, `map` tested |
| GraphQL | — | — | Strawberry types for all models | Extension | M2 | Tested | M2: `planning_*` queries for the eight models so far, nested permissions; `test_m2_graphql`, e2e M2 |

## 9. Integration with future plugins

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS | Status (2026-12-03) | Evidence |
|---|---|---|---|---|---|---|---|
| Create remediation tasks from another plugin | — | Danbyte's vulnerabilities app has no link to planning | Stable Python service API + REST upsert keyed by (`source`, `external_id`) | Extension | M7 | Tested | M2: `netbox_planning.integration` 1.0 (`ensure_task`, `link_objects`, `add_reference`, `find_tasks`) and REST `upsert`, incl. concurrency; `test_m2_integration`, `test_m2_linking` |
| Attach external identifiers (e.g. CVE) to tasks | — | — | `TaskReference` (scheme, identifier, url) | Extension | M2 | Tested | `TaskReference` (M1, pulled forward) |
| Signals for task lifecycle | — | — | `task_created`, `task_closed`, `planned_change_applied` Django signals | Extension | M7 | Not implemented | M7 |

## 10. Summary counts

| Class | Count |
|---|---|
| Parity | 48 |
| Adapted | 11 |
| Improved | 7 |
| Extension | 8 |
| Deferred | 4 |
| Omitted | 3 |
| **Total** | **81** |

(Recounted from the rows on 2026-12-03; the first version of this table
listed 86, one too many in five classes.)

### Implementation status (2026-12-03, after M2)

| Status | Rows |
|---|---|
| Tested | 35 |
| Implemented | 4 |
| Partial | 8 |
| Not implemented | 27 |
| Deferred | 4 |
| Omitted | 3 |
| **Total** | **81** |

Omitted items and why:

1. **Alert silencing.** NetBox has no monitoring subsystem; maintenance
   windows emit NetBox events so external monitoring can react.
2. **Daily digest section.** Danbyte's digest belongs to its monitoring
   app; the reminder e-mail carries the same content.
3. **Checklists.** Not in Danbyte; subtasks (deferred) will cover the need.

Danbyte UI elements without a NetBox extension point (form field markers,
list-column markers, rack elevation ghosts) are listed in
[UI_COMPONENT_INVENTORY.md §6](UI_COMPONENT_INVENTORY.md#6-object-side-integration-every-netbox-object-page).
