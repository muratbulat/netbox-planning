# Data model

Status: design, for review before implementation. Target NetBox v4.7.6.

This page defines every model in `netbox_planning`, its fields, constraints,
and delete behaviour. NetBox base classes are verified in
[`NETBOX_EXTENSION_POINTS.md`](NETBOX_EXTENSION_POINTS.md).

## 1. Principles

1. **Native base classes.** Models users edit extend `NetBoxModel` or
   `PrimaryModel`, so they inherit change logging, journaling, tags, custom
   fields, custom links, export templates, bookmarks, notifications/
   subscriptions and event rules without plugin code.
2. **Integer primary keys and content-type generic relations.** NetBox
   uses integer ids. All generic references here use `object_type` (FK to
   `contenttypes.ContentType`) + `object_id` (`PositiveBigIntegerField`) +
   a `GenericForeignKey`, the pattern of `extras.JournalEntry` and
   `extras.Notification`; selectable types are limited with
   `core.ObjectType.objects.public()` (NETBOX_EXTENSION_POINTS A3, A22).
3. **Optional tenancy.** NetBox tenancy is optional: `Board.tenant` and `MaintenanceWindow.tenant`
   are nullable, tasks inherit their board's tenant, and isolation is
   expressed with ObjectPermission constraints (see
   [`SECURITY_AND_PERMISSIONS.md`](SECURITY_AND_PERMISSIONS.md)).
4. **No duplicated core concepts.** Labels are NetBox **tags**; teams are
   NetBox **`users.Group`**; comments are the NetBox **journal**; history is
   **`core.ObjectChange`**; in-app notifications are **`extras.Notification`**;
   providers are **`circuits.Provider`**.
5. **Same validation everywhere.** Business rules live in `Model.clean()`
   and model methods, so the UI forms, REST serializers, HTMX inline
   editors and the Python service API all enforce them identically.

## 2. Entity overview

```mermaid
erDiagram
    Tenant ||--o{ Board : "optional"
    Board ||--o{ TaskStatus : columns
    Board ||--o{ Milestone : has
    Board ||--o{ Task : holds
    TaskStatus ||--o{ Task : "RESTRICT"
    Milestone |o--o{ Task : "SET_NULL"
    MaintenanceWindow |o--o{ Task : "SET_NULL"
    User }o--o{ Task : assignees
    Group |o--o{ Task : team
    Task ||--o{ TaskObject : links
    Task ||--o{ TaskReference : references
    Task ||--o{ PlannedChange : plans
    Task ||--o{ TaskOverdueDismissal : dismissals
    MaintenanceWindow ||--o{ MaintenanceImpact : impacts
    Provider |o--o{ MaintenanceWindow : "SET_NULL"
    User ||--o{ CalendarFeedToken : owns
    Board }o--o{ CalendarFeedToken : scope
    User ||--o{ NotificationReceipt : receipts
    TaskObject }o--|| AnyNetBoxObject : "generic FK"
    MaintenanceImpact }o--|| AnyNetBoxObject : "generic FK"
    PlannedChange }o--o| AnyNetBoxObject : "generic FK"
```

| Model | Base class | Change-logged |
|---|---|---|
| `Board` | `PrimaryModel` | yes |
| `TaskStatus` | `NetBoxModel` | yes |
| `Milestone` | `NetBoxModel` | yes |
| `Task` | `NetBoxModel` | yes |
| `TaskObject` | `ChangeLoggedModel` | yes |
| `TaskReference` | `ChangeLoggedModel` | yes |
| `TaskOverdueDismissal` | `models.Model` | no (per-user UI state) |
| `MaintenanceWindow` | `PrimaryModel` | yes |
| `MaintenanceImpact` | `ChangeLoggedModel` | yes |
| `PlannedChange` | `NetBoxModel` | yes |
| `CalendarFeedToken` | `models.Model` | no; creation and revocation are logged |
| `NotificationReceipt` | `models.Model` | no |

There is no separate label model: tasks use NetBox tags.

## 3. Choice sets

All choice sets subclass `utilities.choices.ChoiceSet` and declare a `key`,
so administrators can extend them through NetBox's `FIELD_CHOICES` setting
(e.g. `FIELD_CHOICES = {"netbox_planning.MaintenanceWindow.status+": (...)}`).

| ChoiceSet | `key` | Values (colour) |
|---|---|---|
| `TaskStatusGroupChoices` | — (fixed: logic depends on it) | `backlog` (gray), `unstarted` (blue), `started` (orange), `completed` (green), `cancelled` (red) |
| `TaskPriorityChoices` | — (fixed: sort rank) | `none`, `low` (gray), `medium` (cyan), `high` (orange), `urgent` (red) |
| `MaintenanceKindChoices` | — | `maintenance`, `outage` |
| `MaintenanceStatusChoices` | `MaintenanceWindow.status` | `tentative`, `confirmed`, `in_progress`, `completed`, `cancelled`, `rescheduled`, `reported`, `investigating`, `identified`, `monitoring`, `resolved` |
| `ImpactLevelChoices` | — | `no_impact`, `reduced_redundancy`, `degraded`, `outage` |
| `PlannedChangeKindChoices` | — | `update`, `create` |
| `PlannedChangeStateChoices` | — | `planned`, `approved`, `applied`, `cancelled`, `failed` |
| `TaskReferenceSchemeChoices` | `TaskReference.scheme` | `cve`, `ghsa`, `vendor_advisory`, `ticket`, `url`, `other` |

Closed maintenance statuses are fixed in code: `completed`, `cancelled`,
`rescheduled`, `resolved`. A status added through `FIELD_CHOICES` counts as
open. Statuses do not suppress alerts: there is no monitoring subsystem.

## 4. Models

### 4.1 Board (`PrimaryModel`)

Inherited: `description` (200), `comments` (markdown), `owner`, `tags`,
custom fields, created/last_updated.

| Field | Type | Notes |
|---|---|---|
| `name` | `CharField(100)` | unique |
| `slug` | `SlugField(100)` | unique |
| `tenant` | FK `tenancy.Tenant`, `PROTECT`, null | optional; tasks inherit it for filtering |

- Ordering `("name",)`. `get_absolute_url()` → the kanban view.
- **Workspace = `owner`.** The inherited `owner` (FK `users.Owner`, nullable)
  is the board's workspace; there is no new model, field or migration for it
  (AD-19). Its kind is computed from `Owner.users` and `Owner.user_groups`
  (`services/workspaces.py`): personal (one user, no groups), team (one group,
  no users), shared (two or more groups, or two or more users), custom
  (users and groups mixed), no members, and owner not set (null). The kind is
  not stored. Who may set or change the owner is enforced when a request saves
  the board (SECURITY_AND_PERMISSIONS 1.6, AD-20). NetBox protects an owner
  that boards use (`owner` is `PROTECT`), so an owner cannot disappear and
  silently turn boards into "owner not set".
- **On create** (`Board.save()` when `_state.adding`, via
  `services.boards.seed_statuses`): copy every **template status**
  (`TaskStatus.board IS NULL`, ordered by weight, name) to the board; if
  there are none, create Backlog/backlog/#a1a1aa/100,
  To do/unstarted/#3b82f6/200, In progress/started/#f59e0b/300,
  Done/completed/#10b981/400.
- **On delete**: cascades statuses, milestones and tasks (and through them
  links, references, planned changes and dismissals). Task→TaskStatus is
  `RESTRICT`, not `PROTECT`: Django allows a `RESTRICT`ed status to be
  deleted when the tasks that use it are deleted in the same cascade (the
  board's), whereas `PROTECT` would block deleting any board with tasks.
  Deleting a status that tasks still use is refused (409 in the API).
  Pinned by `tests/test_ui_regressions.py::BoardDeletion*`.

### 4.2 TaskStatus (`NetBoxModel`)

| Field | Type | Notes |
|---|---|---|
| `board` | FK `Board`, `CASCADE`, **null** | `NULL` = template column copied to new boards |
| `name` | `CharField(64)` | |
| `group` | `CharField(16)`, `TaskStatusGroupChoices` | default `unstarted` |
| `color` | `ColorField` | default `9e9e9e` |
| `weight` | `PositiveSmallIntegerField` | default 100; columns left to right |
| `description` | `CharField(200)` | blank |

- Constraints: `UniqueConstraint(board, Lower(name))` and
  `UniqueConstraint(Lower(name), condition=Q(board__isnull=True))`.
- Ordering `("board", "weight", "name")`.
- `is_closed` → `group in {completed, cancelled}`.
- `clean()`: a status that has tasks keeps its board (it can neither move to
  another board nor become a template) and can change its group only between
  open groups, because its tasks' `closed_at`, completion record and
  notifications belong to the group they entered. Renaming, recolouring and
  reordering are always allowed.

### 4.3 Milestone (`NetBoxModel`)

| Field | Type | Notes |
|---|---|---|
| `board` | FK `Board`, `CASCADE` | |
| `name` | `CharField(120)` | unique per board |
| `due_date` | `DateField`, null | |
| `color` | `ColorField` | blank |
| `weight` | `PositiveSmallIntegerField` | default 100 |
| `description` | `CharField(200)` | blank |

Ordering `("board", "weight", "due_date", "name")`. Deleting a milestone
leaves its tasks (FK on Task is `SET_NULL`). `clean()`: a milestone that has
tasks cannot move to another board.

### 4.4 Task (`NetBoxModel`)

| Field | Type | Notes |
|---|---|---|
| `board` | FK `Board`, `CASCADE` | |
| `status` | FK `TaskStatus`, `RESTRICT` | must belong to `board`; a status in use cannot be deleted on its own |
| `title` | `CharField(255)` | required |
| `description` | `TextField` | blank; markdown (rendered with NetBox's sanitising `markdown` filter) |
| `priority` | `CharField(10)`, `TaskPriorityChoices` | default `none` |
| `assignees` | M2M `users.User` | blank; `related_name="planning_tasks"` |
| `team` | FK `users.Group`, `SET_NULL`, null | the team the task is queued on |
| `milestone` | FK `Milestone`, `SET_NULL`, null | must belong to `board` |
| `maintenance_window` | FK `MaintenanceWindow`, `SET_NULL`, null | the window the work runs in |
| `start_date`, `start_time` | `DateField` / `TimeField`, null | time requires date |
| `due_date`, `due_time` | `DateField` / `TimeField`, null | time requires date; `due_date ≥ start_date` |
| `weight` | `PositiveIntegerField` | default 100; order inside a column |
| `created_by` | FK `users.User`, `SET_NULL`, null | stamped by the service layer |
| `closed_at` | `DateTimeField`, null | set when the status enters a closed group (again when it switches between completed and cancelled), cleared when it leaves; who closed it and the note are read from the ObjectChange that set it (`services.tasks.closure`) |
| `source` | `CharField(50)` | blank; integration namespace, e.g. `netbox_vulnerabilities` |
| `external_id` | `CharField(200)` | blank; id in that namespace |

- Constraints: `UniqueConstraint(source, external_id, condition=~Q(source=""))`
  (idempotent upserts by other plugins).
- Indexes: `(board, status, weight)`, `(due_date)`, `(source, external_id)`.
- Ordering `("weight", "pk")`.
- Column ordering (M3): weights step by 100 (`WEIGHT_STEP`; new tasks go to
  the bottom). A move takes the midpoint between the *visible* neighbours.
  When no gap remains, the column is renumbered in one `UPDATE` that is not
  change-logged and does not touch `last_updated`, so other cards' ETags
  stay valid. Tasks the user cannot see keep their relative order. A task
  moves only inside its board.
- `clean()` messages: "This status is on another board.", "This milestone
  is on another board.", "The due date cannot be earlier than the start
  date.", "The due time cannot be earlier than the start time on the same
  day." (equal times are allowed), "Set a date before setting a time."
- Properties: `is_closed`, `is_overdue(now)` (closed tasks are never
  overdue; date-only due today is not overdue; a due time in the past
  today is), `due_key`, `schedule_label(today)`.
- `TaskQuerySet`: `open()`, `for_user(user)` (assigned to the user, or on
  one of the user's groups with no assignees),
  `overdue(now)`, `in_range(start, end)` (overlap with a half-open date range).
- `__str__` → title. `get_absolute_url()` → task detail page.

### 4.5 TaskObject (`ChangeLoggedModel`)

Links a task to any NetBox object.

| Field | Type | Notes |
|---|---|---|
| `task` | FK `Task`, `CASCADE` | `related_name="object_links"` |
| `object_type` | FK `contenttypes.ContentType`, `PROTECT` | limited to linkable models (see §5) |
| `object_id` | `PositiveBigIntegerField` | |
| `object` | `GenericForeignKey` | |
| `note` | `CharField(200)` | blank |

- `UniqueConstraint(task, object_type, object_id)`;
  `Index(object_type, object_id)` for the reverse lookup used by object tabs.
- Links are **immutable** except `note` ("A link's object is fixed; delete
  the link and create a new one.").
- When the target object is deleted, a `pre_delete` receiver
  (`netbox_planning/signals.py`, implemented in M2) removes its links
  (NetBox's own pattern for generic relations without `GenericRelation` on
  core models) and writes an *info* journal entry on the task: "A linked
  object was deleted, so its link was removed." The entry names neither the
  object nor its type, because the task's readers may not be allowed to see
  what was linked. Details:
  - Runs for every deleted object, whatever the path (UI, REST, bulk
    delete, cascade, scripts), inside the deleting transaction: if the
    deletion rolls back, the links and the journal entry roll back too.
  - Each link is removed with `delete()`, so NetBox records an
    `ObjectChange` per link, attributed to the deleting request's user.
  - The task, its other links and its references are untouched.
  - NetBox core is not modified; objects of this plugin and of the
    deny-listed apps are skipped.

### 4.6 TaskReference (`ChangeLoggedModel`)

External identifiers attached to a task (CVE, advisory, ticket).

| Field | Type | Notes |
|---|---|---|
| `task` | FK `Task`, `CASCADE` | `related_name="references"` |
| `scheme` | `CharField(30)`, `TaskReferenceSchemeChoices` | extendable |
| `identifier` | `CharField(100)` | normalised upper-case for `cve`/`ghsa` |
| `link` | `URLField` | blank. Named `link`, not `url`: NetBox serializers reserve `url` for the API hyperlink (M1 implementation note). |
| `note` | `CharField(200)` | blank |

`UniqueConstraint(task, scheme, identifier)`; `Index(scheme, identifier)`
so "all tasks for CVE-2026-1234" is a single lookup.

### 4.7 TaskOverdueDismissal (`models.Model`)

| Field | Type | Notes |
|---|---|---|
| `user` | FK `users.User`, `CASCADE` | |
| `task` | FK `Task`, `CASCADE` | |
| `due_key` | `CharField(32)` | `""`, `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SS` |
| `dismissed` | `DateTimeField(auto_now=True)` | |

`UniqueConstraint(user, task)`. A dismissal whose `due_key` differs from
the task's current key (`Task.due_key`) is ignored, so rescheduling re-arms
the warning. Dismissing again
updates the row (`update_or_create`).

Implemented in M5 (migration `0004_m5_personal_state`;
`models/personal.py`): `_netbox_private = True`, not change-logged.
Written by `services.my_work.dismiss_overdue` (only for the user's own
work, the "my work" rule; undated tasks refused), read by
`services.my_work.overdue_for`.

### 4.8 MaintenanceWindow (`PrimaryModel`)

| Field | Type | Notes |
|---|---|---|
| `name` | `CharField(200)` | |
| `kind` | `CharField(12)`, `MaintenanceKindChoices` | default `maintenance` |
| `status` | `CharField(30)`, `MaintenanceStatusChoices` | default `tentative` |
| `starts_at` | `DateTimeField` | required |
| `ends_at` | `DateTimeField`, null | required for maintenance; optional "ended" time for outages |
| `etr` | `DateTimeField`, null | outages only |
| `provider` | FK `circuits.Provider`, `SET_NULL`, null | empty = internal work |
| `external_ref` | `CharField(120)` | blank; provider's ticket id |
| `tenant` | FK `tenancy.Tenant`, `PROTECT`, null | |
| `raw_notification` | `TextField` | blank; original provider notice |
| `change_freeze` | `BooleanField` | default false; no planned change should take effect inside this window (conflict warning) |
| `created_by` | FK `users.User`, `SET_NULL`, null | |

- Constraint `UniqueConstraint(provider, external_ref,
  condition=~Q(external_ref=""))`.
- Indexes `(kind, status)`, `(starts_at)`.
- Ordering `("-starts_at",)`.
- `clean()` messages: "Maintenance windows require an end time."; "Estimated restoration applies only to outages; set an end time for maintenance.";
  "Ends before it starts." (for `ends_at` and for an `etr` before `starts_at`)
- `is_open` → status not in the closed set; `effective_end` → `ends_at or
  etr or starts_at + 1h` for display.

### 4.9 MaintenanceImpact (`ChangeLoggedModel`)

| Field | Type | Notes |
|---|---|---|
| `window` | FK `MaintenanceWindow`, `CASCADE` | `related_name="impacts"` |
| `object_type` | FK `contenttypes.ContentType`, `PROTECT` | |
| `object_id` | `PositiveBigIntegerField` | |
| `object` | `GenericForeignKey` | |
| `level` | `CharField(20)`, `ImpactLevelChoices` | default `outage` |
| `note` | `CharField(200)` | blank |

`UniqueConstraint(window, object_type, object_id)`;
`Index(object_type, object_id)`. Immutable target ("The object of an impact
is fixed; delete the impact and add a new one.").

Retention when the target is deleted (decided in M2): impacts are **kept**,
unlike task links, so a window's record is not rewritten after the fact.
An impact whose target no longer exists is hidden from every user except
superusers (`MaintenanceImpactQuerySet.restrict()` needs view permission
on an existing target), so it is not shown, counted or exported for them;
superusers, whose querysets are not restricted, see it without an object.
It is removed with its window. Superusers see such rows with the placeholder
"Deleted object (type #id)" (never a name) in the impact table and the window page.
`services.maintenance.orphan_impacts(window=None)` lists them (one query per target
type) and `manage.py planning_prune_impacts [--dry-run] [--window ID] --user NAME`
deletes them with change logging (attributed to the user; `--user` is needed unless
`--dry-run`) and prints a summary. Nothing deletes them automatically.

### 4.10 PlannedChange (`NetBoxModel`)

| Field | Type | Notes |
|---|---|---|
| `task` | FK `Task`, `keep_decided_changes` | `related_name="planned_changes"`; see below |
| `kind` | `CharField(6)`, `PlannedChangeKindChoices` | default `update` |
| `object_type` | FK `contenttypes.ContentType`, `PROTECT` | plannable models only |
| `object_id` | `PositiveBigIntegerField`, null | null for `create` until applied |
| `object` | `GenericForeignKey` | |
| `payload` | `JSONField` | write-shaped (REST serializer input); for `update` only changed keys |
| `before` | `JSONField` | live values of the payload keys when planned (or overwritten values when forced) |
| `display` | `JSONField` | `[{field, label, from, to}]` rendered at plan time |
| `planned_for` | `DateField`, null | own date; `effective_date = planned_for or task.due_date`; approve, apply and cancel copy the task's due date into an empty `planned_for` |
| `state` | `CharField(10)`, `PlannedChangeStateChoices` | default `planned` |
| `note` | `CharField(200)` | blank |
| `created_by` | FK `users.User`, `SET_NULL`, null | |
| `approved_by`, `approved_at` | FK user / `DateTimeField`, null | |
| `applied_by`, `applied_at` | FK user / `DateTimeField`, null | |
| `created_object_id` | `PositiveBigIntegerField`, null | stamped on create-apply |
| `request_id` | `UUIDField`, null | NetBox request id of the apply; joins to the `ObjectChange` rows it produced |
| `failure` | `TextField` | blank; last apply error |

- `Meta.permissions = [("approve_plannedchange", "Approve planned changes")]`
  registers the custom `approve` action (NETBOX_EXTENSION_POINTS A6).
- No uniqueness: several open plans per object are allowed; overlaps are reported as conflicts.
- Indexes: partial `(object_type, object_id) WHERE state IN
  ('planned','approved','failed')` (the *open* states), `(task, state)`,
  `(state)`.
- Ordering `("planned_for", "created", "pk")`.
- Immutability: once created only `note` and `planned_for` may change, and
  only while `planned` or `approved` (a new date on an approved change
  revokes the approval); `applied`, `cancelled` rows cannot be edited or
  deleted. `failed` rows may be deleted.

**As built (M6).** `PlannedChangeStateChoices.OPEN` is `planned`, `approved`,
`failed` (shown as pending work, counted on objects and the calendar, may be
cancelled); `FINAL` is `applied`, `cancelled`. Overlap warnings compare only
`planned` and `approved` changes. `object_type` is `PROTECT`; a deleted
target leaves `object_id` dangling on purpose (the change fails closed and
stays visible as history). Custom permission `approve_plannedchange`. For a
`create`, `object_id` stays null and `created_object_id` is set when applied;
from then on the change is visible only with the created object (like an
update with its target), and history stays visible once that object is
deleted.

**Integrity.** Only an open change nobody approved yet follows its
task's due date: approving, applying or cancelling copies an inherited due date
into `planned_for`, so rescheduling the task afterwards (form, calendar, bulk
edit, REST) cannot move a decided date; a new date for an approved change still
goes through the editor, which revokes the approval. An undated change stays
undated when approved. `task` uses `keep_decided_changes`: deleting a task,
directly or with its board, deletes its `planned` and `failed` changes and is
refused (`ProtectedError`, HTTP 409 from the REST API) while it has `approved`,
`applied` or `cancelled` changes (`PlannedChangeStateChoices.DELETABLE`).
Revoking or a date change clears `approved_by` and `approved_at`. A failed
apply keeps `approved_by`, which is what makes it retryable. Forced
overwrites add `overwritten:<field>` keys to `before`.

State machine:

```mermaid
stateDiagram-v2
    [*] --> planned
    planned --> approved: approve (approver)
    planned --> applied: apply (only if require_approval = false)
    approved --> applied: apply (confirmed)
    approved --> failed: apply error
    failed --> approved: retry
    planned --> cancelled
    approved --> cancelled
    approved --> planned: revoke approval
    applied --> [*]
    cancelled --> [*]
```

### 4.11 CalendarFeedToken (`models.Model`)

Marked `_netbox_private = True` (no NetBox UI/API features, not
change-logged). Implemented in M5 (migrations `0004_m5_personal_state`,
`0005_feed_token_all_boards` for `all_boards`; `models/personal.py`, `services/feeds.py`).

| Field | Type | Notes |
|---|---|---|
| `user` | FK `users.User`, `CASCADE` | feed runs with this user's current permissions |
| `name` | `CharField(100)` | e.g. "Phone" |
| `key_prefix` | `CharField(8)`, not editable | first 8 characters of the secret, shown to identify the token |
| `key_hash` | `CharField(64)`, unique, not editable | SHA-256 of the secret (40 URL-safe characters, shown once) |
| `all_boards` | `BooleanField`, default `True` | set when created or patched without boards: the feed covers every board the owner can view |
| `boards` | M2M `Board`, blank | used only when `all_boards` is false: boards ∩ boards the owner can view now; empty intersection = empty feed (never widens) |
| `include` | `JSONField`, default all | non-empty list of `tasks`, `milestones`, `maintenance` (planned changes are not included in feeds) |
| `days` | `PositiveSmallIntegerField` | 7–366, default 60; further capped by `calendar_max_days` |
| `expires` | `DateTimeField`, null | must be in the future, time-zone aware |
| `enabled` | `BooleanField`, default `True` | |
| `created` | `DateTimeField(auto_now_add)` | |
| `last_used` | `DateTimeField`, null | updated by the feed at most once per minute (one conditional `UPDATE`) |

At most 20 tokens per user (checked under a row lock on the user). A
token is usable while enabled, not expired and its owner is active.

### 4.12 NotificationReceipt (`models.Model`)

Idempotency record for notification delivery (M5, migration
`0004_m5_personal_state`). `_netbox_private = True`, not change-logged.

| Field | Type | Notes |
|---|---|---|
| `user` | FK `users.User`, `CASCADE` | the recipient |
| `key` | `CharField(100)` | what was delivered, e.g. `assigned:<task>:<occurrence>`, `reminder:<YYYY-MM-DD>`, `due:<task>:<due_key>`, `mail:<key>` |
| `created` | `DateTimeField(auto_now_add)`, indexed | |

`UniqueConstraint(user, key)`. Every delivery first does
`get_or_create(user, key)`; only a new receipt delivers, so a retried job
or a repeated signal never notifies twice. Old receipts are pruned by the
hourly *Planning reminders* job after 90 days.

## 5. Generic-relation scope

| Relation | Allowed object types |
|---|---|
| `TaskObject.object_type` | Public NetBox models that have a REST serializer, filtered by `PLUGINS_CONFIG["netbox_planning"]["linkable_models"]` (default: all). |
| `MaintenanceImpact.object_type` | Same as above; default list emphasises devices, interfaces, circuits, power feeds, VMs, sites, racks. |
| `PlannedChange.object_type` | `plannable_models` setting; a hard deny-list always excludes `users.*`, `core.*` internals, tokens, permissions and this plugin's own models ("Users, groups and permissions cannot be changed through planned changes."). |

Helper `netbox_planning.utils.object_types.linkable_object_types()` returns
the `ObjectType` queryset used by forms (`limit_choices_to`), serializers
and filters, so the three entry points agree.

### Reverse relations from NetBox models

`models/scoping.py` adds generic relations that exist only for ObjectPermission
constraints (SECURITY_AND_PERMISSIONS 1.5). They are not fields: Django keeps
`GenericRelation` out of the migration state, so **there is no migration and no
column**, and no serializer, GraphQL type, table or form lists them.

| Planning model | `related_query_name` on `extras.JournalEntry` | on `core.ObjectChange` |
|---|---|---|
| Board | `netbox_planning_board` | `netbox_planning_board` |
| Task | `netbox_planning_task` | `netbox_planning_task` |
| Milestone | `netbox_planning_milestone` | `netbox_planning_milestone` |
| TaskStatus | `netbox_planning_taskstatus` | `netbox_planning_taskstatus` |
| PlannedChange | `netbox_planning_plannedchange` | `netbox_planning_plannedchange` |
| TaskObject | none (not journaled) | `netbox_planning_taskobject` |
| TaskReference | none (not journaled) | `netbox_planning_taskreference` |

Journal entries keep NetBox's cascade: deleting the object deletes its entries
(its `journal_entries` relation is redefined with the query name, nothing
else). The `ObjectChange` relation never cascades (`ScopeOnlyGenericRelation`):
change records are audit history and outlive their object. Because the
lookup is a join to the object, a constraint such as
`{"netbox_planning_task__board__owner__users": "$user"}` no longer matches the
records of a deleted task, which are then visible only to users with an
unconstrained change-log grant and to superusers.

## 6. Migration and data notes

- Initial migration `0001_initial` creates every model above; status seeds
  happen at board creation, not in a data migration (so a fresh install has
  no rows).
- M5 adds `0004_m5_personal_state` (`TaskOverdueDismissal`,
  `CalendarFeedToken`, `NotificationReceipt`) and
  `0005_feed_token_all_boards` (`CalendarFeedToken.all_boards`, default
  `True`).
- All `CharField` choices store slugs; colours store 6-hex without `#`
  (NetBox `ColorField` convention).
