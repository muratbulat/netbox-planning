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

**Milestone** refers to [`IMPLEMENTATION_ROADMAP.md`](../architecture/IMPLEMENTATION_ROADMAP.md)
(M1 core models … M7 release).

NetBox mechanisms are verified against v4.7.6 in
[`NETBOX_EXTENSION_POINTS.md`](../architecture/NETBOX_EXTENSION_POINTS.md).

---

## 1. Boards and statuses

| Feature | Ev. | Danbyte behaviour (reference) | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Planning boards (CRUD, tags, task count) | L S | `planning/models.py:26-50`; list columns Board/Description/Tags/Tasks/Updated | `Board(PrimaryModel)`; generic list/edit/delete/bulk views; `task_count` annotation | Parity | M1 |
| Board slug from name | L S | Client-side slugify on create | `SlugField` + NetBox slug auto-fill | Parity | M1 |
| Board tenancy | S | Mandatory per-tenant column; all rows scoped | Optional `tenant` FK on Board; tasks inherit; scoping through ObjectPermission constraints | Adapted | M1 |
| Custom statuses (board columns) | L S | `TaskStatus` per board: name, semantic group, colour, weight | `TaskStatus(NetBoxModel)` with `board` FK | Parity | M1 |
| Semantic groups (backlog, unstarted, started, completed, cancelled) | S | Closed = completed or cancelled | `TaskStatusGroupChoices`; `is_closed` property | Parity | M1 |
| Default columns on a new board | S | Copy tenant's `is_default` statuses (dedupe by name, lightest wins); else seed 4 | Template statuses = `TaskStatus` rows with `board=NULL`; copied on board create; fallback seed Backlog/To do/In progress/Done | Adapted | M1 |
| Delete a status that still has tasks | L S | Refused (`PROTECT`), "must be empty" tooltip | `on_delete=PROTECT`; NetBox delete view shows the protected-objects error | Parity | M1 |
| Cross-board status catalog (edit a name on every board) | S | `task-status-manager.tsx` fans PATCH out to each board | Status list filtered by board; template statuses for new boards; bulk edit for the rest | Adapted | M1 |
| Labels | S | Tenant-wide `TaskLabel` with API but **no UI editor** | NetBox **Tags** on tasks (coloured, weighted, filterable, already managed in core) | Adapted | M1 |

## 2. Tasks

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Task CRUD | L S | Title, markdown description, status, priority, dates, milestone | `Task(NetBoxModel)`; `ObjectView` page with tabs; edit/delete/bulk/import | Parity | M1 |
| Priorities none/low/medium/high/urgent | L S | Badges with chevrons; sort urgent first | `TaskPriorityChoices` with colours; ordering by rank | Parity | M1 |
| Start/due date with optional time | L S | Separate date and time; time needs its date; due ≥ start | Same four fields; `clean()` validation with the same messages | Parity | M1 |
| Assignees (multiple users) | L S | M2M users from assignable-users endpoint | `assignees` M2M `users.User`; TomSelect picker via NetBox users API | Parity | M1 |
| Team (assignment group / queue) | L S | `assigned_group` FK `auth.Group`; picker lists **all** groups | `team` FK `users.Group` (NetBox's own group model) | Parity | M1 |
| "My work" rule | S | Assigned to me OR my team with no assignees (`viewsets.py _mine_q`) | `TaskQuerySet.for_user(user)` used by My tasks, overdue, reminders | Parity | M2 |
| Milestones | L S | Per board, optional due date, colour, weight, task rollup; delete keeps tasks | `Milestone(NetBoxModel)`, `on_delete=SET_NULL` from Task | Parity | M1 |
| Subtasks | — | Not in Danbyte (no parent field, no UI) | Optional `parent` FK on Task, single level | Deferred | post-1.0 |
| Checklists | — | Not in Danbyte | — | Omitted (use subtasks later) | — |
| Comments | L S | Journal on `planning.task` | NetBox **Journal** (`JournalingMixin`) | Parity | M1 |
| @mentions in comments | S | Regex `@username`, tenant users only (`audit/api.py:864-879`) | `post_save` on `extras.JournalEntry` for Task objects → notification | Parity | M5 |
| Change history | S | Audit app registers planning models | NetBox **change logging** (`ObjectChange`), automatic for `NetBoxModel` | Parity | M1 |
| Custom fields, export templates, saved filters on tasks | — | Customization registry exposes tasks as CF targets | NetBox features inherited by `NetBoxModel` | Extension | M1 |
| Board limit of 500 tasks | L | `page_size=500` | Columns paginate ("show N more") server-side | Improved | M3 |

## 3. Kanban

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Columns by status weight | L S | Left to right by weight, name | Board view template | Parity | M3 |
| Drag between columns | L S | `PATCH {status, weight}`; card snaps back on error | SortableJS (vendored) → `POST /api/plugins/planning/tasks/{id}/move/` | Parity | M3 |
| Reorder inside a column | L S | Not supported; drop always goes to the bottom | Supported: `move` takes `before`/`after` ids; server rebalances weights | Improved | M3 |
| Quick-add (inline, Enter to add) | L | Inline input per column; Enter posts; Esc cancels; blank ignored | HTMX form per column returning a card fragment | Parity | M3 |
| Add column from the board | L | Dashed rail; default group unstarted | HTMX inline form (needs `add_taskstatus`) | Parity | M3 |
| Assignee filter strip | L S | Client-side filter, "N of M" count | Server-side `?assignee=` / `?unassigned=` chips, HTMX re-render | Adapted | M3 |
| Card content | L | Priority, ≤2 labels, team, avatars, title, ≤3 object chips, schedule label, milestone, description icon | Card template; labels = tags | Parity | M3 |
| Overdue label on a Done card | L | Shows red "4 days overdue" even in Done | Schedule label suppressed for closed groups | Improved | M3 |
| Task drawer (`?task=`) | L | Right sheet with inline property editors | Bootstrap offcanvas loaded by HTMX; URL pushed | Parity | M3 |
| Inline property editing | L | Each field saves immediately | Per-field HTMX forms through one validated endpoint | Parity | M3 |
| Full task page | L | Centred page, property strip | `ObjectView` with tabs | Parity | M1 |
| Keyboard access | S | Enter opens a card; Enter/Esc in inputs | Same, plus SortableJS keyboard fallback: "Move to…" status menu on each card | Improved | M3 |

## 4. Object linking

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Link tasks to any object | L S | `TaskLink` (type label + UUID), view permission on target, immutable, no duplicates | `TaskObject` generic FK (`ObjectType` + integer id); target `view` permission checked; unique constraint | Parity | M2 |
| Which types are linkable | L | ~30 registered types | Any **public** NetBox model (core and plugins) with an API, optionally limited by `PLUGINS_CONFIG` `linkable_models` | Adapted | M2 |
| Multi-select linking | L S | Picker with checkboxes; one POST per object | One form, `DynamicModelMultipleChoiceField`; bulk create | Parity | M2 |
| Device link card with faceplate | L | Rich card, front/rear image toggle | Compact device row; device-type image when present | Adapted | M6 |
| Tasks tab on object pages | S | `withTasksTab` on detail shells, Open/All | `register_model_view(model, "tasks")` + `ViewTab` badge, on configured models | Parity | M2 |
| Overdue warning on object pages (dismissible) | S | Assignee-only, per due moment, re-arms on reschedule | `PluginTemplateExtension.alerts()` + `TaskOverdueDismissal` | Parity | M5 |
| Add task from an object | S | Dialog pre-links the object | Task add form with `link_object_type`/`link_object_id` initial data | Parity | M2 |

## 5. Calendar

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Month view (Mon-first, ISO weeks) | L | 6×7 grid, bars tinted by status | FullCalendar `dayGridMonth`, `firstDay: 1`, `weekNumbers` | Parity | M4 |
| Week and day views | S | Hour grid, all-day band, now-line | FullCalendar `timeGridWeek`/`timeGridDay` | Parity | M4 |
| Sources: tasks, milestones, planned changes, maintenance | L S | Exactly four (`calendar.py`) | Feed endpoint returning the four kinds, plus outages as a maintenance kind | Parity | M4 |
| Board filter (not applied to events) | S | Deliberate | Same, plus kind toggles | Parity | M4 |
| Drag to reschedule tasks and milestones | S | Moves both dates; times untouched | FullCalendar `eventDrop` → permission-checked endpoint | Parity | M4 |
| Timezone | L S | Badge; mixed server/user/browser TZ (quirk) | Single rule: user preference, else `TIME_ZONE`; times serialised with offsets | Improved | M4 |
| Window limit 800 days | S | 400 on longer ranges | Same limit | Parity | M4 |

## 6. Maintenance windows and outages

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Maintenance windows | S | `MaintenanceEvent` kind maintenance; ends required; provider; external ref | `MaintenanceWindow(PrimaryModel)` kind=maintenance | Parity | M4 |
| Outages | S | Same model, kind outage, ETR instead of end | Same model, kind=outage, `etr` | Parity | M4 |
| Status catalog with flags (suppresses alerts, closed) | S | Rows from shared status catalog | `MaintenanceStatusChoices` (extendable through `FIELD_CHOICES`); closed set fixed in code | Adapted | M4 |
| Impacted objects with level | S | `EventImpact` no_impact/reduced_redundancy/degraded/outage | `Impact` generic FK + level | Parity | M4 |
| Provider de-duplication on (provider, external_ref) | S | Unique constraint; ingest upsert | Same constraint; REST `ingest` action | Parity | M4 |
| Alert silencing | S | Drives a monitoring `Silence` | No NetBox monitoring; emit NetBox events (webhooks/event rules) instead | Omitted | — |
| Upcoming maintenance panel on object pages | S | Device/circuit/power/cooling pages | `PluginTemplateExtension.right_page()` | Parity | M4 |
| Relationship to netbox-notices | — | — | Optional read-only display of netbox-notices circuit maintenances in the calendar when installed | Deferred | post-1.0 |

## 7. Planned changes

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Record a change against an existing object | L S | Target edit form in "plan mode"; only changed keys stored with `before` | Plugin *Plan change* form: pick fields, enter values; validated through the target's REST serializer (`partial=True`); diff stored | Adapted | M6 |
| Plan creation of a new object | S | `kind=create`, validated at plan time | Same, `kind=create` | Parity | M6 |
| Change preview (from → to) | L | Field-level diff with labels | Diff table rendered from `display` and live values | Parity | M6 |
| Secrets never stored | S | Write-only fields matching a secret pattern stripped | Same rule | Parity | M6 |
| Stale detection at apply | S | 409 with stale fields; "Overwrite and apply" | Apply confirmation view shows stale fields; overwrite needs an explicit checkbox | Parity | M6 |
| Conflict detection between plans | — | Multiple plans per object allowed; conflicts only at apply | Warn when two open plans touch the same field of the same object, or when a change date falls outside its task's maintenance window | Extension | M6 |
| Explicit approval | — | None; Apply runs immediately with no confirmation (L) | New `approved` state; custom permission action `approve`; optional four-eyes (approver ≠ author) | Extension | M6 |
| Explicit confirmation before apply | L | None | Confirmation view (POST with confirm token) | Improved | M6 |
| Apply attribution and audit | S | Change log + journal note on target | Applied inside NetBox's change-logging request context → `ObjectChange` by the applying user; journal entry on target and task | Parity | M6 |
| Planned-change badge and tab on object pages | S | Header pill, list markers, field markers, rack ghost | Header badge + *Planned changes* tab; list/field markers and rack ghost omitted | Adapted | M6 |
| Apply in bulk / scheduled | — | — | NetBox background job applying approved changes for a task | Deferred | post-1.0 |
| Branch-based staging | — | — | Optional hand-off to netbox-branching | Deferred | post-1.0 |

## 8. My work, notifications, feeds

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| My Tasks | S | Dashboard widget, open tasks sorted by due then priority | `MyTasksWidget` (dashboard) + *My tasks* menu item (filtered list) | Parity | M5 |
| Overdue list API + dismissal | S | `tasks/overdue/`, `dismiss-overdue/` | Same REST actions | Parity | M5 |
| Notifications: assigned, queued, mention, comment | S | Bell + e-mail, per-user opt-outs | NetBox core `Notification` (bell) + optional e-mail; opt-outs in user preferences | Parity | M5 |
| Daily due reminders | S | Command at 06:45 via systemd timer | NetBox **system job** (daily), no cron needed | Adapted | M5 |
| Daily digest section | S | Monitoring digest "Planned work" | Covered by the reminder e-mail | Omitted | — |
| Event-rule integration | — | — | Model events flow through NetBox event rules / webhooks automatically | Extension | M1 |
| iCalendar feed | S | `calendar.ics?token=<API token>`; no DTSTAMP; task times dropped | Per-user, revocable, read-only **feed token**; RFC 5545 compliant (DTSTAMP, times kept) | Improved | M5 |
| REST API | L S | `/api/planning/...` | `/api/plugins/planning/...` NetBox REST conventions, brief mode, filters | Parity | M1–M6 |
| GraphQL | — | — | Strawberry types for all models | Extension | M2 |

## 9. Integration with future plugins

| Feature | Ev. | Danbyte behaviour | NetBox mechanism | Class | MS |
|---|---|---|---|---|---|
| Create remediation tasks from another plugin | — | Danbyte's vulnerabilities app has no link to planning | Stable Python service API + REST upsert keyed by (`source`, `external_id`) | Extension | M7 |
| Attach external identifiers (e.g. CVE) to tasks | — | — | `TaskReference` (scheme, identifier, url) | Extension | M2 |
| Signals for task lifecycle | — | — | `task_created`, `task_closed`, `planned_change_applied` Django signals | Extension | M7 |

## 10. Summary counts

| Class | Count |
|---|---|
| Parity | 49 |
| Adapted | 12 |
| Improved | 8 |
| Extension | 9 |
| Deferred | 5 |
| Omitted | 3 |
| **Total** | **86** |

Omitted items and why:

1. **Alert silencing.** NetBox has no monitoring subsystem; maintenance
   windows emit NetBox events so external monitoring can react.
2. **Daily digest section.** Danbyte's digest belongs to its monitoring
   app; the reminder e-mail carries the same content.
3. **Checklists.** Not in Danbyte; subtasks (deferred) will cover the need.

Danbyte UI elements without a NetBox extension point (form field markers,
list-column markers, rack elevation ghosts) are listed in
[UI_COMPONENT_INVENTORY.md §6](UI_COMPONENT_INVENTORY.md#6-object-side-integration-every-netbox-object-page).
