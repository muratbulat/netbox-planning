# API specification

Status: design, for review before implementation. Target NetBox v4.7.6.

The plugin exposes four interfaces:

1. **REST** under `/api/plugins/planning/` (NetBox conventions).
2. **GraphQL** types and queries in NetBox's schema.
3. **Calendar feeds**: JSON (session or API token) and iCalendar (feed
   token).
4. **Python integration API** for other plugins.

Paths, ids and field names follow NetBox conventions.

## 1. REST conventions

All viewsets subclass `NetBoxModelViewSet` and serializers
`NetBoxModelSerializer`, so they inherit:

- authentication by NetBox API token or session; permission enforcement via
  `TokenPermissions` + ObjectPermission constraints (querysets restricted
  with `.restrict(user, action)`);
- pagination `{count, next, previous, results}` with `limit`/`offset`
  (`MAX_PAGE_SIZE` applies);
- `?brief=true` (fields `id, url, display, ...brief_fields`), `?fields=`
  and `?omit=` field selection;
- bulk `PUT/PATCH/DELETE` on the list endpoint with a list of `{id, ...}`;
- `tags`, `custom_fields`, `created`, `last_updated` on `NetBoxModel`s;
- filters from the model's `NetBoxModelFilterSet` (`q`, `id`, `tag`,
  `created__gte`, lookups such as `__n`, `__ic`);
- change logging and event rules on every write.

Validation errors return `400 {field: [messages]}`; permission failures
`403 {"detail": ...}`.

## 2. Resources

| Endpoint | Model | Notes |
|---|---|---|
| `boards/` | Board | `task_count`, `open_task_count` annotated |
| `statuses/` | TaskStatus | `?board_id=`, `?board_id__isnull=true` for template columns |
| `milestones/` | Milestone | `?board_id=`; `task_count` |
| `tasks/` | Task | see §3 |
| `task-objects/` | TaskObject | links; immutable except `note` |
| `task-references/` | TaskReference | |
| `maintenance-windows/` | MaintenanceWindow | see §5 |
| `maintenance-impacts/` | MaintenanceImpact | immutable target |
| `planned-changes/` | PlannedChange | see §4 |
| `feed-tokens/` | CalendarFeedToken | own tokens only; secret returned once on create |
| `calendar/` | — | JSON feed, §6 |

### 2.1 Board

```json
{
  "id": 1, "url": "...", "display": "NOC",
  "name": "NOC", "slug": "noc", "description": "",
  "tenant": {"id": 3, "display": "Acme", ...} | null,
  "owner": {"id": 4, "display": "Team workspaces: team-network", ...} | null, "comments": "",
  "task_count": 6, "open_task_count": 5,
  "tags": [], "custom_fields": {}, "created": "...", "last_updated": "..."
}
```

Brief fields: `id, url, display, name, slug, description`. On create the
board's columns are seeded (DATA_MODEL §4.1); the response does not embed
them.

**Filters.** `workspace` (multi-value: `personal`, `team`, `shared`, `unset`):
boards whose owner is only one user, exactly one group, any other owner
(shared, custom or without members), or no owner. The same filter exists on
`tasks/` (the task's board) and in the UI list filter forms.

**Owner (workspace) validation.** `owner` is the board's workspace
(SECURITY_AND_PERMISSIONS 1.6, `services/workspaces.py`). A board is checked
after it is saved, in the request's transaction, for create, update, bulk
update and bulk create alike:

- `owner` must be an owner the requester may give a board, or the board's
  current owner. NetBox's `users.view_owner` is not needed for an owner the
  requester may use; any other owner answers the same 400 as a missing one:
  `{"owner": ["Related object not found using the provided attributes: <id>"]}`.
- A team owner (one group) needs current membership of that group; an owner
  whose only member is the requester needs the `create_personal` board action;
  any other owner needs `share`. Changing or removing the owner of an existing
  board also needs `transfer`. A refusal is **400 `{"detail": message}`** and
  nothing is saved (messages: "You are not allowed to create personal boards.",
  "You are not allowed to give a board to this workspace.", "You are not allowed
  to change the workspace of this board."). Superusers pass.
- Scripts, management commands and migrations are not checked (no request).
- Personal workspace through the API: send the id of the user's existing
  personal owner; the API does not create one. The web form creates it on first
  use.

**Parent visibility** (SECURITY_AND_PERMISSIONS 1.4). A board a requester may
not view answers 404 for the board itself and for its statuses, milestones,
tasks, links, references and planned changes, even where the requester holds
the child's own permission; lists and counts leave them out. Adding, changing
or deleting a task's links or references (`task-objects/`, `task-references/`,
`tasks/{id}/link/`, `upsert`) needs `change` on the task, so a view-only user
is refused there. Journal entries and change records follow their own
permissions (constrainable by board, 1.5).

### 2.2 TaskStatus

`id, url, display, board (brief|null), name, group {value,label},
color, weight, description, is_closed (ro), task_count (ro)`.
Deleting a status with tasks → `409` with NetBox's protected-object error
body; move the tasks to another column first.

### 2.3 Milestone

`id, url, display, board, name, due_date, color, weight, description,
task_count (ro)`.

## 3. Tasks

### 3.1 Representation

```json
{
  "id": 42, "url": "...", "display": "Cutover core switch cph-dist01",
  "board": {"id": 1, "display": "NOC", ...},
  "status": {"id": 7, "display": "In progress", "color": "f59e0b", "group": "started"},
  "title": "Cutover core switch cph-dist01",
  "description": "markdown…",
  "priority": {"value": "high", "label": "High"},
  "assignees": [{"id": 5, "username": "...", "display": "..."}],
  "team": {"id": 2, "name": "NOC"} | null,
  "milestone": {"id": 3, "display": "Rack A cutover", "due_date": "2026-12-07"} | null,
  "maintenance_window": null,
  "start_date": "2026-11-30", "start_time": null,
  "due_date": "2026-12-03", "due_time": "22:00:00",
  "weight": 300, "is_closed": false, "is_overdue": false,
  "closed_at": null, "created_by": {...},
  "source": "", "external_id": "",
  "object_links": [{"id": 9, "object_type": "dcim.device", "object_id": 17,
                    "object": {"id": 17, "url": "...", "display": "cph-dist01"}, "note": ""}],
  "references": [{"id": 1, "scheme": "cve", "identifier": "CVE-2026-1234", "url": ""}],
  "open_planned_changes": 1,
  "tags": [], "custom_fields": {}, "created": "...", "last_updated": "..."
}
```

**As implemented (M7, visibility).** The representation names related
objects only if the requester may view them: `board`, `status` (and its
`group`), `milestone`, `maintenance_window`, `team` and `created_by` are
`null` when hidden, and `assignees` leaves out users the requester may not
view (superusers see everything; the list page computes visibility once per
page). The task page, task list and its export follow the same rule.

Writes take ids: `board`, `status`, `assignees: [ids]`, `team`,
`milestone`, `maintenance_window`, `tags`. `object_links` and `references`
are read-only here (managed on their own endpoints, or via `link` and
`upsert`). They appear on single-task responses only (retrieve, create,
update, `upsert`, `link`), not in lists or `?brief=true`, and contain only
links and references the requester may view (a link also needs view
permission on its target). `created_by` is stamped from the request user.
`created_by`, `approved_by` and `applied_by` of maintenance windows and planned
changes are `null` for users the requester may not view
(SECURITY_AND_PERMISSIONS T23).

Validation (identical to the UI, from `Task.clean()`): status and
milestone must belong to the board; due date not before start date; times
need dates; when the board has an owner, `team` must be one of the owner's
groups (checked only when the team or the board changes, so an existing
mismatch does not block other edits): 400 `{"team": ["This team is not part of
the board's workspace, so its members may not see the task."]}`.

**Assignees.** A user **newly** added to `assignees` must be able to view the
task under that user's own permissions (board included); otherwise 400
`{"detail": "A selected user may not view this task, so they cannot be assigned
to it."}`, or "These users may not view this task, so they cannot be assigned
to it: <names>." naming only users the requester may view. Existing
assignments are never removed by the check, so a PATCH that keeps them still
succeeds (SECURITY_AND_PERMISSIONS 1.7). Applies to requests; scripts are
trusted.

### 3.2 Filters

| Filter | Meaning |
|---|---|
| `board_id`, `status_id`, `milestone_id`, `team_id`, `maintenance_window_id` | FK filters (multi-value) |
| `status_group` | semantic group(s) |
| `workspace` | `personal`, `team`, `shared`, `unset` (multi-value): the kind of the board's owner, see §2.1 |
| `open=true` | exclude closed groups |
| `assignee_id`, `assignee=me` | assignee; `me` = "my work" rule (assigned to the caller, or queued on one of the caller's teams with nobody assigned); other values are usernames, several values match any. **M7:** `assignee`, `assignee_id` and `team_id` match only users and groups the requester may view (their own user and own teams always), so they cannot reveal hidden users' assignments; an integration that filtered by a user it may not view now gets an empty list |
| `unassigned=true` | no assignees and no team |
| `priority` | multi-value |
| `due_date__lt/gte/...`, `start_date__*` | ranges |
| `overdue=true` | open and past due (time-aware, user timezone) |
| `object_type` + `object_id` | tasks linked to an object (`object_type` alone: to any object of the type); malformed → empty list. Only links the requester may view count |
| `reference` | e.g. `CVE-2026-1234` (any scheme, case-insensitive). Only references the requester may view count |
| `reference_scheme` | e.g. `cve` (multi-value). Only references the requester may view count |
| `source`, `external_id` | integration lookup |
| `q` | title / description / reference contains |
| `tag` | NetBox tags (labels) |

### 3.3 Actions

| Method & path | Permission | Body | Result |
|---|---|---|---|
| `POST tasks/{id}/move/` | `change_task` (+ `view` of the target status) | `{status, after?: id, before?: id}`, optional `If-Match` | 200 task + `ETag`; 400 invalid status or a status of another board; 403; 404 task not visible; 409 neighbour not in the target column or moved meanwhile; 412 `If-Match` stale |
| `POST tasks/quick-add/` | `add_task` | `{board, status, title}` | 201 task (placed at the bottom of the column); 400; 403 |
| `POST tasks/upsert/` | `add_task` + `change_task` (write-enabled token) | `{source, external_id, board, status?, title, ..., object_links?: [{object_type, object_id, note?}], references?: [{scheme, identifier, link?, note?}]}` | 201 created / 200 updated (the task); links and references are **added** (never removed); 400 invalid; 403 not permitted (also an existing task of the pair the requester may not change) |
| `POST tasks/{id}/link/` | `change_task` + `add_taskobject` + `view` on each target (write-enabled token) | `{objects: [{object_type, object_id, note?}]}` (1–1000) | 200 `{created: n, skipped: n, links: [...]}` (links of the requested objects in request order, new and existing); 404 task not visible; 403 any target missing or not visible (nothing is linked); 400 invalid |
| `GET tasks/overdue/?object_type=<app.model or id>&object_id=` | `view_task` | — | 200 list (TaskSerializer, not paginated) of the caller's own overdue work (the "my work" rule, time-aware in the caller's calendar time zone) minus tasks dismissed for their current due moment; with `object_type`/`object_id` only tasks linked to that object through a link the caller may view Without `object_type`/`object_id`: all of the caller's overdue work; only one of the two → 400 "object_type and object_id go together."; a malformed, unknown or hidden object → empty list |
| `POST tasks/{id}/dismiss-overdue/` | `view_task` + the task is the caller's work | — | 204; 400 "There is no due date on this task."; 403 "Only assignees of this task can dismiss the warning."; 404 task not visible |

`upsert` and `link` are all or nothing (one transaction). A task is
identified by (`source`, `external_id`); concurrent upserts of one pair
are serialised by a PostgreSQL advisory lock, so exactly one creates the
task. On create, `status` defaults to the board's first open column; on
update the body is applied like a `PATCH`. Already linked objects keep
their note; an existing reference (same scheme and normalised identifier)
is left unchanged. See [docs/integration.md](../integration.md).

`move` places the task between its visible neighbours (`after` = the card
above, `before` = the card below); without either it goes to the bottom of
the column. The response carries the task's `ETag`; send it back as
`If-Match` to be refused (412) when the task changed meanwhile. Moving to a
status of another board is refused: there are no cross-board moves.
When the result is not visible to the caller (permission constraints after
the write), `move` answers 204 and `quick-add` answers 201, both without a
body. Session-authenticated calls (the board's own requests) need the CSRF token;
token-authenticated calls do not. Ordering rules: [DATA_MODEL §4.4](DATA_MODEL.md).

## 4. Planned changes

### 4.1 Representation

```json
{
  "id": 11, "url": "...", "display": "dcim.device cph-dist01: Rack unit",
  "task": {"id": 42, "display": "..."},
  "kind": {"value": "update", "label": "Edit an object"},
  "object_type": "dcim.device", "object_id": 17,
  "object": {"id": 17, "display": "cph-dist01", "url": "..."},
  "payload": {"position": 32},
  "before": {"position": 36},
  "display_diff": [{"field": "position", "label": "Position (U)", "from": "36", "to": "32"}],
  "planned_for": "2026-12-03", "effective_date": "2026-12-03",
  "state": {"value": "approved", "label": "Approved"},
  "stale": false, "stale_fields": [],
  "conflicts": [{"type": "overlap", "change": 12, "task": 44, "fields": ["position"]}],
  "note": "",
  "created_by": {...}, "approved_by": {...}, "approved_at": "...",
  "applied_by": null, "applied_at": null,
  "created_object_id": null, "request_id": null, "failure": "",
  "tags": [], "custom_fields": {}, "created": "...", "last_updated": "..."
}
```

`stale`, `stale_fields` and `conflicts` are computed on detail requests and
on list requests with `?with_checks=true` (avoids N+1 on large lists).

**As implemented (M6).** Differences and details:

- Only changes whose task and (for an edit) target the requester may view are
  returned; the others are 404 on detail and absent from lists, `map/`,
  GraphQL and the calendar. A change whose target was deleted stays visible
  with its task. `kind` and `state` are `{value, label}`; `object_type` is
  `app_label.model`; `payload`, `before`, `object_id`, `approved_at`,
  `applied_at`, `created_object_id`, `request_id` and `failure` are
  read-only.
- `conflicts` items: `{type, message, ...}` with `type` one of `overlap`
  (`change`, `task`, `fields`), `past`, `outside_window` (`window`), `window`
  (`window`), `freeze` (`window`) and `gone`. Other changes and windows count
  only if the requester may view them.
- Filters: `id`, `object_id`, `planned_for`, `note`, `request_id`,
  `created_object_id`, `task_id`, `board_id`, `kind`, `state`, `open`,
  `object_type`, `object_type_id`, `created_by_id`, `approved_by_id`,
  `applied_by_id`, `q`. Related objects are filtered by ID only.
- Bulk create and bulk update are refused (400); bulk delete runs the delete
  rule for every change in one transaction.

### 4.2 Create

`POST planned-changes/` with `{task, kind, object_type, object_id?,
payload, planned_for?, note?}`. Rules:

| Condition | Response |
|---|---|
| object type unknown or not plannable | 400 `{"object_type": "Unknown object type."}` |
| object type deny-listed (users, permissions, tokens, ...) | 400 "Users, groups and permissions cannot be changed through planned changes." |
| empty payload | 400 `{"payload": "Enter at least one field value."}` |
| update without object | 400 "Choose the object this change edits." |
| no `view` on target | 403 "You do not have permission to view this object, so no change can be planned for it." |
| payload fails the target serializer | 400 with the serializer's field errors |
| nothing differs from live values | 400 `{"payload": "No field differs from its current value, so no change was planned."}` |
| only secret fields | 400 "None of the submitted fields can be planned." |

On success the target is linked to the task (`TaskObject`) when not
already linked.

As built (M7), related objects in a payload must be numeric IDs ("Give
related objects by their numeric ID."), and POST actions (`approve`,
`revoke`, `apply`, `cancel`) on a change the requester may not view are
`404`, like a missing one. Diff rows (`display_diff`, `preview`, GraphQL
`display`) name related objects per viewer: "Restricted object" if the
viewer may not view them.

As built, service errors on create are reported under the key `payload` (a
list of messages, serializer errors as `"field: message"`), not under the
field named above; errors of update, delete and the actions are under
`detail`. A related object in the payload that the planner may not view gets
NetBox's own message "Related object not found using the provided numeric
ID: N", the same as a missing one.

### 4.3 Update and delete

Only `note` and `planned_for` are writable, and only in state `planned`
(M6 as built: also `approved`; a new date on an approved change revokes its
approval, DATA_MODEL 4.10).
Other fields → 400 "The target and payload of a planned change are fixed;
delete it and plan a new change." Delete only in state `planned` (and
`failed`); otherwise 400 "Applied and cancelled changes are kept as a record
and cannot be deleted."

### 4.4 Actions

| Method & path | Permission | Body | Result |
|---|---|---|---|
| `GET planned-changes/{id}/preview/` | `view_plannedchange` + `view` on target | — | `{live: {...}, diff: [...], stale_fields, conflicts}` |
| `POST planned-changes/{id}/approve/` | custom action `approve` on the change | `{comment?}` | 200; 403 if self-approval disallowed; 400 if not `planned` |
| `POST planned-changes/{id}/revoke/` | `approve` | — | approved → planned |
| `POST planned-changes/{id}/apply/` | `change_plannedchange` + `change` (update) / `add` (create) on **target** | `{confirm: true, overwrite?: bool}` | 200 applied; **409** `{"detail": "The object was modified after this change was planned.", "stale": true, "stale_fields": [...], "current_display": {...}}` when stale and not `overwrite`; 400 when approval required and missing, or `confirm` absent |
| `POST planned-changes/{id}/cancel/` | `change_plannedchange` | `{reason?}` | 200 cancelled |
| `GET planned-changes/map/` | `view_plannedchange` | `?object_type=` | `{targets: {"dcim.device:17": {count, tasks, task_id, task_title, next_due, samples[≤3]}}}` |

`confirm: true` is required on apply so that a stray `POST` (or a client
retry) cannot write; the UI sends it from the confirmation view.

As built: `approve`, `revoke`, `apply` and `cancel` return the change
(`200`). Approving your own change without `allow_self_approval` is `403`;
an action in the wrong state is `400`. `apply` also works on a `failed`
change that had been approved (retry), on a `planned` change when
`require_approval` is `False`, and answers `400` with the change (state
`failed`, `failure` set) when the target rejects the values or no longer
exists. Inside a netbox-branching branch it is refused ("Switch to main to
apply planned changes."). `map/` accepts `?object_type=`.

## 5. Maintenance windows

Representation: `id, url, display, name, kind, status {value,label,color},
starts_at, ends_at, etr, provider (brief|null), external_ref, tenant,
raw_notification, is_open, impact_count, impacts (on detail), tasks (brief
list), description, comments, owner, tags, custom_fields, created,
last_updated`.

Create accepts an optional `impacts: [{object_type, object_id, level?,
note?}]` written in the same transaction; each requires `view` on its
target or the whole create fails (403 "This token has no view access to an
affected object."). Validation messages as in DATA_MODEL §4.8.

Filters: `kind`, `status`, `open=true`, `provider_id`, `tenant_id`,
`object_type`+`object_id` (windows impacting an object), `active_at=<iso>`,
`starts_at__gte/lte`, `q`.

Actions:

| Method & path | Permission | Purpose |
|---|---|---|
| `POST maintenance-windows/ingest/` | `add_` + `change_maintenancewindow` | Upsert by (`provider`, `external_ref`); `status` and `provider` accept id or slug; unknown → 400 (no catalog invention); `impacts` present → replaces the set. 201 new / 200 updated. |

**As implemented (M4):**

- Endpoints `maintenance-windows/` and `maintenance-impacts/` (standard
  NetBox CRUD and bulk operations). `impact_count` counts only impacts the
  caller may view; `created_by` is set from the request.
- Impacts are created through `maintenance-impacts/`: the target must be a
  linkable type the caller may view (400 `object_id`: "You do not have
  permission to view this object, so no impact can be recorded on it.", also for missing objects). After
  creation only `level` and `note` change. Impacts on objects the caller
  cannot view are never listed.
- Filters as above plus `provider` (slug), `internal`, `change_freeze`;
  `object_type`/`object_id` consider only impacts the caller may view.
  Tasks gain `maintenance_window` (brief) and the `maintenance_window_id`
  filter.
- Representation: `tasks` (brief, only tasks the caller may view) on every
  response except `brief`; `impacts` (`id`, `url`, `display`,
  `object_type`, `object_id`, `object`, `level`, `note`; only impacts on
  objects the caller may view) on single-object responses (retrieve,
  create, update, ingest).
- Nested `impacts` on create (single and bulk): needs
  `add_maintenanceimpact` (403 "You need permission to add impacts.") and
  `view` on every target (403 "This token has no view access to an
  affected object.", also for missing objects); constraints are checked on the saved
  impacts. Any refusal rolls back the whole create. Duplicates or
  non-linkable types: 400 on `impacts`. `impacts` on update: 400 (use
  `maintenance-impacts/`).
- `POST maintenance-windows/ingest/`: `provider` (ID, slug, or
  `{"id"}`/`{"slug"}`) and `external_ref` are required (400 "Unknown
  provider: {value}." / "A provider notice needs its provider." / "A
  provider notice needs its reference."). Other fields as on create;
  unknown `kind`/`status` → 400, model validation as in DATA_MODEL §4.8. A
  match is updated in place (row-locked, change-logged) if the caller may
  `change` it, else 403. **M7:** a reference already taken by a window the
  caller may not view or may not change is answered like the unique
  constraint on create: 400 `{"external_ref": ["This provider already has
  a window with this reference."]}` (it was 403). Residual: the constraint
  still reveals that the reference is taken. `impacts` present replaces the impacts the caller
  can see (add, change level/note, remove; each needs the matching impact
  permission); impacts the caller cannot view are kept, also when the
  request lists their target (no "already impacted" answer reveals them).
  201 when created, 200 when updated; the response is the window with
  `impacts`. Concurrent first notices for one reference: the unique
  constraint keeps one window and the other request is retried once as an
  update (200), with nothing left from the failed attempt.
- OpenAPI (`/api/schema/`): `MaintenanceWindow.impacts` is an array of
  `WindowImpact` (optional: absent from list responses);
  `MaintenanceWindow.tasks` is an array of `BriefTask`; requests take
  `impacts` as `ImpactSpecRequest` items; `ingest` documents 200 and 201.
  `tests/test_api_schema.py` checks the schema against real responses.

## 6. Calendar JSON feed

`GET /api/plugins/planning/calendar/?start=YYYY-MM-DD&end=YYYY-MM-DD[&board_id=...][&kind=task,milestone,change,maintenance]`

- Permission: `view_task` (403 "task:view required." equivalent wording:
  "You need permission to view tasks."). Each source is restricted with the
  caller's view permission for its model, so a user without
  `view_maintenancewindow` simply gets no events.
- Errors: both dates required; `Expected YYYY-MM-DD.`; `End is before
  start.`; range > `calendar_max_days` → 400.
- Response:

```json
{
  "start": "2026-11-30", "end": "2027-01-10", "timezone": "Europe/Copenhagen",
  "tasks": [{"id", "url", "board", "board_name", "title", "status_name", "status_color",
             "status_group", "priority", "start_date", "start_time", "due_date", "due_time",
             "milestone", "assignees", "is_closed"}],
  "milestones": [{"id", "url", "board", "board_name", "name", "color", "due_date"}],
  "changes": [{"id", "url", "task", "task_title", "board", "kind", "object_type",
               "object_id", "fields", "effective_date", "state"}],
  "maintenance": [{"id", "url", "kind", "status", "status_color", "name", "provider_name",
                   "starts_at", "ends_at", "etr", "is_open", "impact_count"}]
}
```

Datetimes are ISO 8601 with offset. The calendar page also requests
`?format=fullcalendar`, which returns the same items as FullCalendar event
objects (`id`, `title`, `start`, `end`, `allDay`, `url`, `color`,
`extendedProps`).

Mutations from the calendar use the normal endpoints: `PATCH tasks/{id}/`
with shifted dates, `PATCH milestones/{id}/ {due_date}`.

**As implemented (M4, calendar part):**

- Parameters: `start`, `end` (`YYYY-MM-DD`, `end` exclusive), repeatable or
  comma-separated `kind`, `board_id`, `assignee_id`, `team_id`,
  `status_id`, and `format=json|fullcalendar`.
- 400 bodies map the parameter to a list of messages:
  `This field is required.`, `Expected YYYY-MM-DD.`, `End is before
  start.`, `End must be after start.` (empty range), `The range is limited
  to {days} days.`, `Unknown kind: {kind}.`, `Expected a list of IDs.`
  403: `You need permission to view tasks.`
- Filters on fields only tasks have (`assignee_id`, `team_id`,
  `status_id`) cannot match milestones: while any is set, milestones are
  left out. `board_id` applies to both. Filters only narrow the
  permission-restricted querysets.
- Each task and milestone also carries `api_url`, `editable` (the caller
  may `change` it, constraints included) and `etag` (use as `If-Match`).
  The response adds `unavailable_kinds` and `unavailable_checks`, both `[]`
  since M6 (kept for clients that read them).
- `changes` (M6) lists planned changes the caller may view (task and target
  visible) whose effective date is in the range and whose state is
  `planned`, `approved`, `failed` or `applied` (cancelled ones are left out),
  at most 1000 per request, ordered by date: `id`, `url`, `date` (effective
  date), `state`, `state_label`, `kind_label`, `task_id`, `fields` (labels)
  and `editable` (always `false`: reschedule on the change's page). Filters
  on task-only fields (`assignee_id`, `team_id`, `status_id`) leave changes
  out; `board_id` filters by the task's board. FullCalendar events: id
  `change-<id>`, all-day, classes `nbp-change`, `nbp-change-<state>`
  (`nbp-closed` when applied), `extendedProps.kind` `change`.
- `maintenance` lists the windows the caller may view that overlap the
  range: `id`, `url`, `kind`, `kind_label`, `status`, `status_label`,
  `status_color`, `name`, `provider_name`, `starts_at`, `ends_at`, `etr`
  (ISO 8601 with the calendar time zone's offset), `is_open`,
  `change_freeze`, `impact_count` (visible impacts) and `warnings`
  (`code`, translated `message`, `other` window, shared `objects`).
  `board_id`, `assignee_id`, `team_id` and `status_id` leave windows out.
- FullCalendar window events: `id` `maintenance-<id>`, wall-clock start and
  end in the calendar time zone, never editable, classes `nbp-window`,
  `nbp-maintenance`/`nbp-outage`, `nbp-closed`, `nbp-freeze`,
  `nbp-has-warning`; `extendedProps.kind` is `maintenance` and
  `window_kind` the window's kind.
- Task `start_time`/`due_time` are `HH:MM:SS` wall-clock values without an
  offset (the model stores no time zone); `timezone` is the caller's
  calendar time zone.
- FullCalendar events use `backgroundColor`/`borderColor` (status colour,
  tinted) instead of `color`, plus `editable`, `startEditable`,
  `durationEditable` (tasks with both dates only) and `classNames`. Timed
  events have no offset (the page runs FullCalendar in `UTC` mode);
  all-day events have an exclusive `end`.
- Rescheduling: send `If-Match: <etag>`; a concurrent change returns 412
  with the current `ETag`, invalid dates 400, a missing permission 403 or
  404.

## 7. iCalendar feed

`GET /plugins/planning/calendar.ics?token=<feed token>` (a plain Django view,
not under `/api/`; implemented in M5, `feed_views.py` and `services/feeds.py`).
User guide: [docs/calendar-feeds.md](../calendar-feeds.md).

- Token: a `CalendarFeedToken` secret (40 random URL-safe characters),
  looked up by SHA-256. Missing, malformed, unknown, disabled or expired
  tokens and inactive owners all get the same 401 `text/plain`
  "A valid calendar feed token is required." (no oracle; the token is never
  echoed). A feed token never authenticates the REST API or the web UI.
- The feed runs as the token owner with the owner's **current**
  permissions: tasks, milestones and maintenance windows come from
  querysets restricted by the owner's `view` permission; a related board,
  status, milestone, team or provider is named only when the owner may view
  it; people are never named.
- Scope: `all_boards` = every board the owner can view; otherwise the
  token's `boards` ∩ the boards the owner can view now (empty intersection =
  empty `VCALENDAR`, never wider). Maintenance windows are not board-scoped.
- Window: today − 7 days … today + min(`days`, `calendar_max_days`), in the
  owner's calendar time zone. At most 1000 events (tasks first, then
  milestones, then windows).
- Output `text/calendar; charset=utf-8`, RFC 5545: CRLF, 75-octet folding on
  UTF-8 boundaries, TEXT escaping (control characters removed),
  `VERSION:2.0`, `PRODID:-//netbox-planning//EN`, `CALSCALE:GREGORIAN`,
  `METHOD:PUBLISH`, `X-WR-CALNAME` ("Planning: <token name>"),
  `X-WR-TIMEZONE`, `REFRESH-INTERVAL`/`X-PUBLISHED-TTL` one hour, and for
  each `VEVENT` `UID` (`task-<id>@<host>`, `milestone-<id>@<host>`,
  `maintenance-<id>@<host>`), **`DTSTAMP`**,
  `LAST-MODIFIED`, `SUMMARY`, `DESCRIPTION`, `URL`, `CATEGORIES`. Rendered in
  the owner's language.
- Tasks (open and closed, dated only): all-day unless a start or due time is
  set, then timed in UTC (the task's wall-clock times in the owner's time
  zone). Description: board, status, priority,
  milestone, team, then the task description. Milestones: all-day.
  Maintenance: timed UTC (`starts_at` to the effective end),
  `STATUS:CONFIRMED|TENTATIVE|CANCELLED` (cancelled and rescheduled →
  `CANCELLED`). Planned changes are not in the feed (M6 decision: they are
  work records, not events others should see in a subscribed calendar).
- `<host>` and absolute URLs come from the plugin setting `base_url` when set,
  else from the request (validated against `ALLOWED_HOSTS`).
- Responses: `Cache-Control: private, max-age=300`, `Referrer-Policy:
  no-referrer`, `X-Robots-Tag: noindex, nofollow`, `X-Content-Type-Options:
  nosniff`. Nothing is cached on the server (a deliberate deviation from
  SECURITY T12, NETBOX_EXTENSION_POINTS A25): revocation and permission
  changes take effect on the next request; size is bounded by the event cap,
  the `calendar_max_days` clamp and a constant number of queries.
  `last_used` updated at most once per minute. A
  disallowed host → 400 "Bad request."; an internal error → 500 "The
  calendar feed is unavailable." (logged without the query string).

### 7.1 Feed tokens (REST)

`/api/plugins/planning/feed-tokens/` (basename `feedtoken`). Owner-only:
everyone, superusers included, lists and manages only their own tokens;
another user's token → 404. Authenticated users only; a NetBox API token
needs `write_enabled` for unsafe methods; session requests need CSRF.

| Method & path | Body | Result |
|---|---|---|
| `GET feed-tokens/`, `GET feed-tokens/{id}/` | — | `id, url, name, key_prefix, all_boards, boards, include, days, expires, enabled, created, last_used` (never the secret or hash; boards the caller can no longer view are left out) |
| `POST feed-tokens/` | `name`, `boards?` (ids of visible boards; empty = all boards), `include?` (`tasks`, `milestones`, `maintenance`; default all), `days?` (7–366, default 60), `expires?` (future, with time zone), `enabled?` | 201 with the fields above plus `secret` and `feed_url`, **returned only here** (`Cache-Control: no-store`); 400 field errors (a hidden board is reported like an unknown one); at most 20 tokens per user |
| `PATCH feed-tokens/{id}/` | any of `name, boards, include, days, expires, enabled` | 200; `boards: []` makes it an all-boards token |
| `DELETE feed-tokens/{id}/` | — | 204, the token is revoked (deleted) |

`PUT` is not offered. Creation, changes (field names only) and revocation
are logged on `netbox_planning.security` with user, token pk and prefix.

## 8. GraphQL

Implemented in M2 (`netbox_planning/graphql/`, loaded through the plugin's
default `graphql.schema` resource). Read-only, like NetBox core GraphQL.

- Query fields (AD-16 prefix): `planning_board`, `planning_task_status`,
  `planning_milestone`, `planning_task`, `planning_task_object`,
  `planning_task_reference`, `planning_maintenance_window`,
  `planning_maintenance_impact`, each with a `_list` variant taking
  `filters` and `pagination`.
- Types `PlanningBoardType`, `PlanningTaskStatusType`,
  `PlanningMilestoneType`, `PlanningTaskType`, `PlanningTaskObjectType`,
  `PlanningTaskReferenceType`, `PlanningMaintenanceWindowType`,
  `PlanningMaintenanceImpactType`; filters `Planning…Filter`, plus the
  input `PlanningLinkedObjectInput`. `PlanningPlannedChangeType` (query
  `planning_planned_change`, `planning_planned_change_list`, M6) lists only
  changes whose task and target the requester may view.
- Task filters: ID filters (`board_id`, `status_id`, `milestone_id`,
  `team_id`, `maintenance_window_id`), text and date lookups, `is_open`,
  `linked_object: {object_type, object_id?}`, `reference`,
  `reference_scheme`. Related objects are filtered by ID only, so a filter
  cannot probe the attributes of a hidden related object.
- Permissions on every level: top-level and list relations through
  `restrict(user, "view")`; single relations (board, status, milestone,
  team, window, creator, provider, tenant, a link's task) by restricted
  prefetches, so a hidden related object is `null`. Links and impacts also
  need view permission on their target, which is exposed as
  `object_type` + `object_id` only. Assignees and creators are core's
  `UserType`, visible only with `users.view_user`. A single query for a
  hidden object answers as for a missing one. There are no count fields.
- Query counts do not grow with the number of rows (tested with 52 tasks
  and all relations). Feed tokens are not exposed.
- Schema descriptions (from docstrings) are English only, as in NetBox
  core: the schema is built once per process, not per request language.
  Error messages for hidden and missing objects come from NetBox.

## 9. Python integration API

Module `netbox_planning.integration`, versioned by `API_VERSION = "1.1"`
(implemented in M2; usage and semantics in
[docs/integration.md](../integration.md)). Functions are keyword-only, take
an explicit, active `user` (permission checks and change-log attribution;
`None`, anonymous and inactive users are refused: there is no implicit
superuser) and raise `django.core.exceptions.ValidationError` /
`PermissionDenied`.

```python
from netbox_planning import integration as planning

task, created = planning.ensure_task(
    source="netbox_vulnerabilities", external_id="finding:1234",
    board="security-remediation",          # Board, id or slug
    title="Patch CVE-2026-1234 on 14 devices",
    defaults={"priority": "high", "due_date": date(2026, 12, 20)},
    user=request.user,
)                                          # existing task: unchanged unless update=True
planning.add_reference(task=task, scheme="cve", identifier="CVE-2026-1234",
                       url="https://nvd.nist.gov/vuln/detail/CVE-2026-1234", user=request.user)
planning.link_objects(task=task, objects=devices, note="affected", user=request.user)
planning.find_tasks(reference="CVE-2026-1234", open=True, user=request.user)
```

| Function | Semantics |
|---|---|
| `ensure_task(*, source, external_id, board, title, user, defaults=None, update=False)` → `(task, created)` | Idempotent by (`source`, `external_id`); concurrent calls serialised (advisory lock); `update=True` writes `title` and the given `defaults` keys only, never moves the board; an existing task the user cannot view → `PermissionDenied` |
| `link_objects(*, task, objects, user, note="")` → `LinkResult(created, existing)` | All or nothing; existing links kept unchanged; at most 1000 objects |
| `add_reference(*, task, scheme, identifier, user, url="", note="")` → `(reference, created)` | Normalised identifier; existing reference returned unchanged |
| `find_tasks(*, user, source, external_id, reference, scheme, linked_to, board, open)` → `QuerySet` | Visible tasks only; hidden links and references never match |

| `schedule_maintenance(*, provider, external_ref, user, impacts=None, update=True, **fields)` → `(window, created)` | Since 1.1. The Python counterpart of REST `ingest` (one shared service, `services.maintenance.ingest_window`): idempotent by (`provider`, `external_ref`), concurrent create resolved, add and change permission, `impacts` (instances, `(object, level)`, dicts) replace the visible impacts, a window the user may not change → `ValidationError` "This provider already has a window with this reference.", one transaction, events discarded on rollback |

Outgoing signals (M5, `netbox_planning.signals`), sent with `send_robust`
after the change commits: a failing receiver is logged and affects neither
the change nor other receivers. `user` is the user of the active request
context (web, REST, integration API, job), else `None` (for `task_created`
the task's creator). `QuerySet.update()` and `bulk_create()` send no model
signals and are not reported.

| Signal | kwargs | Status |
|---|---|---|
| `task_created` | `task`, `user` | M5 |
| `task_status_changed` | `task`, `old_status`, `new_status`, `user` | M5 |
| `task_closed` | `task`, `user` | M5 |
| `planned_change_applied` | `change`, `user` | M6 |

```python
from netbox_planning.signals import task_closed

def on_closed(sender, task, user, **kwargs):
    ...

task_closed.connect(on_closed)
```

Compatibility promise: functions and signal kwargs in `API_VERSION` 1.x are
only extended, never changed incompatibly; removals need a major bump and
one deprecation release.
