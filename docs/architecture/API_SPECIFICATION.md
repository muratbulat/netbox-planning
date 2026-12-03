# API specification

Status: design, for review before implementation. Target NetBox v4.7.6.

The plugin exposes four interfaces:

1. **REST** under `/api/plugins/planning/` (NetBox conventions).
2. **GraphQL** types and queries in NetBox's schema.
3. **Calendar feeds**: JSON (session or API token) and iCalendar (feed
   token).
4. **Python integration API** for other plugins.

Danbyte's endpoints (`/api/planning/...`, see
[LIVE_SANDBOX_ANALYSIS.md §7](../research/LIVE_SANDBOX_ANALYSIS.md#7-observed-api-surface-get-only))
are the behavioural reference. Paths, ids and field names follow NetBox
instead of Danbyte, so Danbyte API clients are not wire-compatible.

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
  "owner": null, "comments": "",
  "task_count": 6, "open_task_count": 5,
  "tags": [], "custom_fields": {}, "created": "...", "last_updated": "..."
}
```

Brief fields: `id, url, display, name, slug, description`. On create the
board's columns are seeded (DATA_MODEL §4.1); the response does not embed
them.

### 2.2 TaskStatus

`id, url, display, board (brief|null), name, group {value,label},
color, weight, description, is_closed (ro), task_count (ro)`.
Deleting a status with tasks → `409` with NetBox's protected-object error
body; message "This status still has tasks - move them first."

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

Writes take ids: `board`, `status`, `assignees: [ids]`, `team`,
`milestone`, `maintenance_window`, `tags`. `object_links` and `references`
are read-only here (managed on their own endpoints, or via `upsert`).
`created_by` is stamped from the request user.

Validation (identical to the UI, from `Task.clean()`): status and
milestone must belong to the board; due date not before start date; times
need dates.

### 3.2 Filters

| Filter | Meaning | Danbyte equivalent |
|---|---|---|
| `board_id`, `status_id`, `milestone_id`, `team_id`, `maintenance_window_id` | FK filters (multi-value) | `board=`, `status=`, `milestone=` |
| `status_group` | semantic group(s) | `status_group` field |
| `open=true` | exclude closed groups | `open=1` |
| `assignee_id`, `assignee=me` | assignee; `me` = "my work" rule | `assignee=` |
| `unassigned=true` | no assignees and no team | — |
| `priority` | multi-value | — |
| `due_date__lt/gte/...`, `start_date__*` | ranges | — |
| `overdue=true` | open and past due (time-aware, user timezone) | `overdue/` action |
| `object_type` + `object_id` | tasks linked to an object; malformed → empty list | same |
| `reference` | e.g. `CVE-2026-1234` (any scheme) | — |
| `reference_scheme` | e.g. `cve` | — |
| `source`, `external_id` | integration lookup | — |
| `q` | title / description / reference contains | `q=` |
| `tag` | NetBox tags (labels) | `label=` |

### 3.3 Actions

| Method & path | Permission | Body | Result |
|---|---|---|---|
| `POST tasks/{id}/move/` | `change_task` | `{status, before?: id, after?: id}` | 200 task (brief + `weight`); 400 if status on another board |
| `POST tasks/quick-add/` | `add_task` | `{board, status, title}` | 201 task; weight = bottom of column |
| `POST tasks/upsert/` | `add_task` + `change_task` | `{source, external_id, board, status?, title, ..., object_links?: [{object_type, object_id}], references?: [...]}` | 201 created / 200 updated; links and references are **added** (never removed) |
| `POST tasks/{id}/link/` | `change_task` + `add_taskobject` + `view` on each target | `{objects: [{object_type, object_id, note?}]}` | 200 `{created: n, skipped: n, errors: [...]}` |
| `GET tasks/overdue/?object_type=&object_id=` | `view_task` | — | list (not paginated) of the caller's overdue tasks minus dismissed |
| `POST tasks/{id}/dismiss-overdue/` | `view_task` + task is caller's work | — | 204; 403 "Only the task's assignees can dismiss this."; 400 if undated |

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

### 4.2 Create

`POST planned-changes/` with `{task, kind, object_type, object_id?,
payload, planned_for?, note?}`. Rules (Danbyte parity unless marked):

| Condition | Response |
|---|---|
| object type unknown or not plannable | 400 `{"object_type": "Unknown object type."}` |
| object type deny-listed (users, permissions, tokens, ...) | 400 "Users, groups and permissions are changed directly, not planned." |
| empty payload | 400 `{"payload": "Provide the form's field values."}` |
| update without object | 400 "An edit needs the object it edits." |
| no `view` on target | 403 "You can't plan a change on an object you can't view." |
| payload fails the target serializer | 400 with the serializer's field errors |
| nothing differs from live values | 400 `{"payload": "Nothing changed - no plan was recorded."}` |
| only secret fields | 400 "Nothing here can be planned." |

On success the target is linked to the task (`TaskObject`) when not
already linked.

### 4.3 Update and delete

Only `note` and `planned_for` are writable, and only in state `planned`.
Other fields → 400 "A planned change can't be retargeted or rewritten;
delete it and plan again." Delete only in state `planned` (and `failed`);
otherwise 400 "Applied and cancelled changes are history - they can't be
deleted."

### 4.4 Actions

| Method & path | Permission | Body | Result |
|---|---|---|---|
| `GET planned-changes/{id}/preview/` | `view_plannedchange` + `view` on target | — | `{live: {...}, diff: [...], stale_fields, conflicts}` |
| `POST planned-changes/{id}/approve/` | custom action `approve` on the change | `{comment?}` | 200; 403 if self-approval disallowed; 400 if not `planned` |
| `POST planned-changes/{id}/revoke/` | `approve` | — | approved → planned |
| `POST planned-changes/{id}/apply/` | `change_plannedchange` + `change` (update) / `add` (create) on **target** | `{confirm: true, overwrite?: bool}` | 200 applied; **409** `{"detail": "The object changed since this was planned.", "stale": true, "stale_fields": [...], "current_display": {...}}` when stale and not `overwrite`; 400 when approval required and missing, or `confirm` absent |
| `POST planned-changes/{id}/cancel/` | `change_plannedchange` | `{reason?}` | 200 cancelled |
| `GET planned-changes/map/` | `view_plannedchange` | `?object_type=` | `{targets: {"dcim.device:17": {count, tasks, task_id, task_title, next_due, samples[≤3]}}}` (Danbyte `map`) |

`confirm: true` is required on apply so that a stray `POST` (or a client
retry) cannot write; the UI sends it from the confirmation view.

## 5. Maintenance windows

Representation: `id, url, display, name, kind, status {value,label,color},
starts_at, ends_at, etr, provider (brief|null), external_ref, tenant,
raw_notification, is_open, impact_count, impacts (on detail), tasks (brief
list), description, comments, owner, tags, custom_fields, created,
last_updated`.

Create accepts an optional `impacts: [{object_type, object_id, level?,
note?}]` written in the same transaction; each requires `view` on its
target or the whole create fails (403 "Impact on an object this token
cannot view."). Validation messages as in DATA_MODEL §4.8.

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
  linkable type the caller may view (400 `object_id`: "You can't record an
  impact on an object you can't view.", also for missing objects). After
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
  `view` on every target (403 "Impact on an object this token cannot
  view.", also for missing objects); constraints are checked on the saved
  impacts. Any refusal rolls back the whole create. Duplicates or
  non-linkable types: 400 on `impacts`. `impacts` on update: 400 (use
  `maintenance-impacts/`).
- `POST maintenance-windows/ingest/`: `provider` (ID, slug, or
  `{"id"}`/`{"slug"}`) and `external_ref` are required (400 "Unknown
  provider: {value}." / "A provider notice needs its provider." / "A
  provider notice needs its reference."). Other fields as on create;
  unknown `kind`/`status` → 400, model validation as in DATA_MODEL §4.8. A
  match is updated in place (row-locked, change-logged) if the caller may
  `change` it, else 403. `impacts` present replaces the impacts the caller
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
  The response adds `unavailable_kinds` (`["change"]` until planned
  changes exist; `changes` is an empty list) and `unavailable_checks` (the
  planned-change warning codes, see ARCHITECTURE §6).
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
not under `/api/`).

- Token: a `CalendarFeedToken` secret (40 random URL-safe characters),
  looked up by SHA-256; disabled, expired or unknown → 401 `text/plain`
  "A valid calendar feed token is required." The feed runs with the token
  owner's permissions; an inactive owner → 401.
- Window: today − 7 days … today + `days` (token setting, 7–366).
- Output `text/calendar; charset=utf-8`, RFC 5545: CRLF, 75-octet folding,
  TEXT escaping, `VERSION:2.0`, `PRODID:-//netbox-planning//EN`,
  `X-WR-CALNAME`, `X-WR-TIMEZONE`, and for each component `UID`
  (`task-<id>@<host>` etc.), **`DTSTAMP`** (Danbyte omits it), `SUMMARY`,
  `DESCRIPTION`, `URL`, `CATEGORIES`.
- Tasks: all-day `VEVENT` unless start/due time present, then timed in UTC
  (Danbyte drops times). Milestones and changes: all-day. Maintenance:
  timed UTC (`ends_at or etr or starts_at+1h`), `STATUS:CONFIRMED|TENTATIVE|
  CANCELLED` mapped from the window status.
- `Cache-Control: private, max-age=300`; `last_used` updated at most once
  per minute.

## 8. GraphQL

Types `BoardType`, `TaskStatusType`, `MilestoneType`, `TaskType`,
`TaskObjectType`, `TaskReferenceType`, `MaintenanceWindowType`,
`MaintenanceImpactType`, `PlannedChangeType` registered through
`PluginConfig.graphql_schema`, with list and single queries
(`netbox_planning_task_list`, `netbox_planning_task`, …) and
strawberry-django filters mirroring the REST filtersets. Read-only, like
NetBox core GraphQL. Feed tokens are not exposed.

## 9. Python integration API

Module `netbox_planning.integration`, versioned by `API_VERSION = "1.0"`.
Functions are keyword-only, take an explicit `user` (permission checks and
change-log attribution; `None` only for trusted system jobs) and raise
`django.core.exceptions.ValidationError` / `PermissionDenied`.

```python
from netbox_planning import integration as planning

task, created = planning.ensure_task(
    source="netbox_vulnerabilities", external_id="finding:1234",
    board="security-remediation",          # Board, id or slug
    title="Patch CVE-2026-1234 on 14 devices",
    defaults={"priority": "high", "due_date": date(2026, 12, 20)},
    user=request.user,
)
planning.add_reference(task, scheme="cve", identifier="CVE-2026-1234",
                       url="https://nvd.nist.gov/vuln/detail/CVE-2026-1234", user=request.user)
planning.link_objects(task, devices, note="affected", user=request.user)
window = planning.schedule_maintenance(
    name="Firmware upgrade", starts_at=..., ends_at=..., impacts=[(dev, "degraded") for dev in devices],
    tasks=[task], user=request.user,
)
planning.find_tasks(reference="CVE-2026-1234", open=True, user=request.user)
```

Signals (`netbox_planning.signals`), sent with `transaction.on_commit`:

| Signal | kwargs |
|---|---|
| `task_created` | `task`, `user` |
| `task_status_changed` | `task`, `old_status`, `new_status`, `user` |
| `task_closed` | `task`, `user` |
| `planned_change_applied` | `change`, `user` |

Compatibility promise: functions and signal kwargs in `API_VERSION` 1.x are
only extended, never changed incompatibly; removals need a major bump and
one deprecation release.
