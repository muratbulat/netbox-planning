# Integrating with NetBox Planning

Other plugins and scripts can create and find planning tasks in three ways: the Python integration API (in the
same NetBox process), the REST API, and GraphQL (read-only). All three apply the caller's NetBox object
permissions, constraints included; none of them has a bypass.

## Python integration API

Module `netbox_planning.integration`, version `API_VERSION = "1.1"` (1.1 added `schedule_maintenance`).

```python
from netbox_planning import integration as planning

if planning.API_VERSION.split(".")[0] != "1":
    raise RuntimeError("unsupported netbox-planning integration API")

task, created = planning.ensure_task(
    source="netbox_vulnerabilities",        # your plugin's name
    external_id="finding:1234",             # your stable ID for the thing the task is about
    board="security-remediation",           # Board, its ID or its slug
    title="Patch CVE-2026-1234 on 14 devices",
    defaults={"priority": "high", "due_date": date(2026, 12, 20)},
    user=request.user,
)
planning.add_reference(task=task, scheme="cve", identifier="CVE-2026-1234",
                       url="https://nvd.nist.gov/vuln/detail/CVE-2026-1234", user=request.user)
planning.link_objects(task=task, objects=devices, note="affected", user=request.user)
open_tasks = planning.find_tasks(reference="CVE-2026-1234", open=True, user=request.user)
```

### The actor

Every function takes a keyword-only `user`: the NetBox user on whose behalf the call is made. Permission checks
use it and change records are attributed to it. A missing user (`None`), an anonymous user and an inactive user
are refused with `PermissionDenied` ("An active user is required."): a missing user is never treated as a
superuser. A background job should act as a dedicated service user with exactly the permissions it needs.

### Functions

| Function | Returns | Needs |
|---|---|---|
| `ensure_task(*, source, external_id, board, title, user, defaults=None, update=False)` | `(task, created)` | create: `add_task` (and view on the board and on everything in `defaults`); update: `change_task` |
| `link_objects(*, task, objects, user, note="")` | `LinkResult` with `created` and `existing` lists of links | `change_task` on the task, `add_taskobject`, view on every object |
| `add_reference(*, task, scheme, identifier, user, url="", note="")` | `(reference, created)` | `change_task` on the task, `add_taskreference` |
| `find_tasks(*, user, source=None, external_id=None, reference=None, scheme=None, linked_to=None, board=None, open=None)` | lazy `QuerySet` of tasks | `view_task`; only visible tasks are returned |

`task` may be a `Task` or its ID; `objects` may be model instances or `(object_type, object_id)` pairs, where the
type is a `ContentType` or an `"app_label.model"` string. `defaults` accepts `description`, `priority`,
`status`, `milestone`, `assignees`, `team`, `maintenance_window`, `start_date`, `start_time`, `due_date` and
`due_time`; related values are instances or IDs and must be visible to the user. Any other key is refused.

### Identity, idempotency and conflicts

- A task is identified by (`source`, `external_id`), unique across the installation. `ensure_task` with a pair
  that exists returns that task with `created=False` and **does not change it** unless `update=True`.
- With `update=True`, `title` and the keys given in `defaults` are written; fields not given keep their values
  (partial update). The board never changes. The result is validated like a UI edit (for example, the status must
  belong to the task's board).
- If the existing task is not visible to the user, the call is refused with `PermissionDenied`. The pair is
  unique, so the existence of such a task cannot be hidden from a caller that tries to create it; its content is
  never returned.
- `link_objects` and `add_reference` never remove or change what exists: an object already linked is reported in
  `existing` (its note is kept); an existing reference with the same scheme and identifier is returned with
  `created=False`. Identifiers are normalised (CVE and GHSA upper case, surrounding spaces removed).

### Scheduling provider maintenance

```python
window, created = planning.schedule_maintenance(
    provider="fibre-co",                    # Provider, id or slug (visible to the user)
    external_ref="FC-1001",                 # the provider's ticket ID
    user=service_user,
    name="Fibre Co splice", kind="maintenance", status="confirmed",
    starts_at=start, ends_at=end,
    impacts=[site, (circuit, "degraded"), {"object": device, "level": "outage", "note": "line card"}],
)
```

The Python counterpart of REST `POST /api/plugins/planning/maintenance-windows/ingest/`, with the same rules (one
shared service):

- Idempotent by (`provider`, `external_ref`): a second call updates the window with the fields given and keeps the
  others (`update=False` returns an existing window unchanged). Concurrent first notices for one reference are
  safe: one creates, the other updates.
- `fields` are `name`, `kind`, `status`, `starts_at`, `ends_at`, `etr`, `tenant`, `raw_notification`,
  `change_freeze`, `description`, `comments`. A new window needs `name` and `starts_at`; the model rules apply
  (a maintenance window needs an end, and so on).
- `impacts`, when not `None`, replaces the impacts the user can see: items are model instances, `(object, level)`
  pairs or dicts (`object`, or `object_type` as `"app.model"` and `object_id`; `level`, `note`). `[]` removes all
  visible impacts; `None` leaves them alone. Impacts on objects the user cannot see are kept and cannot be listed.
- Needs `add` and `change` on maintenance windows, plus the impact permissions the replacement uses. A window with
  this reference that the user may not change (or view) is refused with the same message as a duplicate:
  `This provider already has a window with this reference.`
- All or nothing in one transaction; queued events are discarded on rollback; changes are logged under `user`.

### Concurrency and transactions

- Concurrent `ensure_task` calls for one pair are serialised (a PostgreSQL advisory lock on the pair, then a row
  lock): exactly one creates the task, the others return it. Concurrent link and reference calls for one task are
  serialised by a row lock on the task, so no duplicate links or references are created. Both are covered by tests
  with eight threads on separate database connections.
- Each call runs in one transaction and is all or nothing: one object that cannot be linked (missing, of a type
  that cannot be linked, or not visible to the user) refuses the whole call. Inside your own transaction, the call
  joins it, so your rollback also undoes it.
- Changes are recorded in NetBox's change log under `user`. Within a web request, the request's change-log
  context is used; elsewhere (jobs, scripts) the API opens one for the call.

### Errors

`django.core.exceptions.PermissionDenied` for anything the user may not do, `ValidationError` for invalid input
(with a field name where there is one). Objects that do not exist and objects the user may not see give the same
error, so a caller cannot probe for hidden objects.

### Compatibility

Functions in `API_VERSION` 1.x are only extended (new optional keyword arguments, new fields), never changed
incompatibly; a removal needs a major version and one release with a deprecation warning. The API does not depend
on any consumer: netbox-planning never imports another plugin.

### Signals

Outgoing Django signals in `netbox_planning.signals`, sent with `send_robust` after the change commits (a failing
receiver is logged and affects neither the change nor other receivers). `user` is the user of the active request
context, else `None`.

| Signal | kwargs |
|---|---|
| `task_created` | `task`, `user` |
| `task_status_changed` | `task`, `old_status`, `new_status`, `user` |
| `task_closed` | `task`, `user` |
| `planned_change_applied` | `change`, `user` (the applied `PlannedChange`; `change.object_type`, `change.object_id`, `change.created_object_id` say what was written) |

Planned changes themselves are managed through the REST API and the UI, not the Python API: see
[planned changes](planned-changes.md).

## REST API

| Request | Permission | Result |
|---|---|---|
| `POST /api/plugins/planning/tasks/upsert/` | `add_task` and `change_task` (and a write-enabled token) | `201` created or `200` updated: the task |
| `POST /api/plugins/planning/tasks/{id}/link/` | `change_task` on the task, `add_taskobject` | `200` `{created, skipped, links}` |
| `GET /api/plugins/planning/tasks/?object_type=dcim.device&object_id=17` | `view_task` | tasks linked to the object |
| `GET /api/plugins/planning/tasks/?reference=CVE-2026-1234` / `?reference_scheme=cve` | `view_task` | tasks with the reference |
| `GET /api/plugins/planning/tasks/?source=…&external_id=…` | `view_task` | the integration's task |

Planned changes (`/api/plugins/planning/planned-changes/`, with `approve`, `revoke`, `apply`, `cancel`, `preview`
and `map` actions) are described in [planned changes](planned-changes.md#rest-api).

Upsert body: `source` and `external_id` (required), any writable task field, and optionally
`object_links: [{object_type, object_id, note?}]` and `references: [{scheme, identifier, link?, note?}]`. On
create, `board` and `title` are required and `status` defaults to the board's first open column. On update the
request behaves like a `PATCH` of the fields given (unlike `ensure_task`, a `board` given here is applied, with the
same validation as a `PATCH`). Links and references are only added. Everything happens in one transaction: an
invalid link refuses the whole request and nothing is saved. A missing or invisible link target answers `403`
with the same message; an invisible task on `link` answers `404`. `object_links` and `references` are included in
single-task responses (detail, create, update, upsert, link), not in lists or brief representations, and list
only what the requester may view.

## GraphQL

Read-only query fields `planning_board`, `planning_task_status`, `planning_milestone`, `planning_task`,
`planning_task_object`, `planning_task_reference`, `planning_maintenance_window` and
`planning_maintenance_impact` and `planning_planned_change`, each with a `_list` variant (filters and pagination). Types are named
`Planning…Type`. Example:

```graphql
{
  planning_task_list(filters: {linked_object: {object_type: "dcim.device", object_id: "17"}, is_open: true}) {
    id title priority due_date
    status { name group }
    board { name }
    object_links { object_type { app_label model } object_id }
    references { scheme identifier }
  }
}
```

Every object, on every level, is restricted by the requester's view permission: a related object the requester
may not see is `null`, list relations leave hidden items out, and filters never match through hidden links or
references. A single-object query for a hidden object answers exactly as for a missing one. Users (assignees,
creator) appear only to requesters with `users.view_user`.
