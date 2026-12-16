# Security and permissions

Status: design, for review before implementation. Target NetBox v4.7.6.

## 1. Permission model

netbox-planning uses NetBox's ObjectPermission system without additions:
each model gets the standard `view`, `add`, `change` and `delete` actions,
and ObjectPermission **constraints** (JSON filters) restrict which rows a
user may act on. Every queryset in views, API viewsets, HTMX endpoints,
feeds, widgets, template extensions and jobs is built with
`Model.objects.restrict(user, action)`.

| Model | Permission codename prefix |
|---|---|
| Board | `netbox_planning.*_board` |
| TaskStatus | `*_taskstatus` |
| Milestone | `*_milestone` |
| Task | `*_task` |
| TaskObject | `*_taskobject` |
| TaskReference | `*_taskreference` |
| MaintenanceWindow | `*_maintenancewindow` |
| MaintenanceImpact | `*_maintenanceimpact` |
| PlannedChange | `*_plannedchange`, plus custom action **`approve`** |
| CalendarFeedToken | owner-only (no ObjectPermission; users manage their own) |

### 1.1 Custom action `approve`

NetBox ObjectPermission `actions` is an array of strings (≤ 30
characters). `PlannedChange.Meta.permissions` declares
`approve_plannedchange`; `register_models()` registers it as an action shown
in the ObjectPermission form, and it is checked with
`user.has_perm("netbox_planning.approve_plannedchange", obj)` (see
[NETBOX_EXTENSION_POINTS.md](NETBOX_EXTENSION_POINTS.md) A6). NetBox's REST
layer restricts a `POST @action` as `add` by default, so the `approve`,
`apply`, `cancel` and `move` actions declare explicit permission classes. Constraints
apply, so approval can be limited, e.g. to changes whose
`object_type__app_label` is `dcim` or whose `task__board__slug` is
`core-network`.

### 1.2 Operation matrix

| Operation | Required |
|---|---|
| See a board / window | `view_*` on it |
| See a task, column (status) or milestone | `view_*` on it **and** `view` on its board (template columns without a board: `view_taskstatus` alone) (1.4) |
| See a link, reference or planned change | `view_*` on it **and** `view_task` on its task, itself bounded by the board (1.4) |
| Create a task on a board | `add_task` (constraints evaluated against the new task, e.g. `{"board__slug": "noc"}`) and `view` on the board (1.4) |
| Move a task (drag) | `change_task` on the task, before and after the move, and `view` on its board |
| Edit columns | `add/change/delete_taskstatus` and `view` on the board (template columns: the status permission alone) |
| Link an object to a task | `change_task` + `add_taskobject` + **`view` on the target object** ("You do not have permission to view this object, so it cannot be linked."); `add/change/delete` on a link or reference also needs **`change` on its task** (1.4), so a view-only user cannot link or add references |
| See a linked object | `view_taskobject` + **`view` on the target**; links to hidden targets are excluded by `restrict()` everywhere (M1) |
| Link several objects at once (form, REST `link`, `upsert`, integration API) | as above for **every** object; one missing or hidden object refuses the whole request, nothing is linked (M2) |
| Upsert a task by source and external ID (REST) | `add_task` + `change_task` and a write-enabled token; an existing task needs `change` on it (constraints included) (M2) |
| See the *Tasks* tab of an object / its badge | `view_task` and `view` on the object; lists and counts only visible tasks through visible links (M2) |
| *Add task* / *Link existing task* buttons | `add_task` + `change_task` + `add_taskobject` / `change_task` + `add_taskobject` (M2) |
| GraphQL | the same `view` permissions on every object and relation; users only with `users.view_user` (M2) |
| Reference a board, status, milestone, user or group | `view` on that object, in forms (restricted selectors) and the REST API (same error as for a missing object) (M1) |
| Assign users / a team | `users.view_user` / `users.view_group`, constraints allowed (NetBox selector behaviour) (M1); a **newly assigned user must be able to view the task** and a **team must be one of the board owner's groups** when the board has an owner (1.7) |
| Create a board in a workspace | `add_board` (constraints evaluated on the saved board) plus the workspace action: team owner: membership of its group; personal: `create_personal_board`; shared, custom or other: `share_board` (1.6) |
| Change or remove a board's owner | `change_board` plus `transfer_board`, and the action for the new kind (1.6) |
| Subscribe to or bookmark a planning object | NetBox's own checks plus `view` on the object (requests only; the object is reported as missing otherwise) (1.5) |
| Read comments and change history of planning objects | `view` on `extras.journalentry` / `core.objectchange`, constrained through the plugin's reverse lookups (1.5) |
| Record an impact | `add_maintenanceimpact` + `view` on the target |
| Plan a change | `add_plannedchange` + `view_task` on the task (board included) + **`view` on the target** (update) |
| Approve | `approve_plannedchange`; with `allow_self_approval = False` the approver must differ from `created_by` |
| Apply an update | `change_plannedchange` + **`change` on the target object**, checked before the write and again after it (rolls back if the result leaves the user's constrained scope) |
| Apply a create | `change_plannedchange` + **`add` on the target model**, with the same post-write check |
| Cancel | `change_plannedchange` |
| Delete a planned change | `delete_plannedchange`, only in `planned`/`failed` states |
| Dismiss an overdue warning | `view_task` and the task is the user's work |
| Calendar JSON | `view_task`; each source restricted by its own `view` permission; status, team and assignee filters ignore ids the viewer may not view (T23) |
| iCal feed | a valid feed token; the feed runs as the token's owner with the owner's current permissions |
| My tasks widget | authenticated; data restricted by `view_task` |

Planning a change never grants a right on the target: the applying user
needs the target permission at apply time, exactly as if editing the object
directly. Approval is a separate gate, not a substitute.

### 1.3 Tenancy

netbox-planning isolates tenants with ObjectPermission constraints, e.g.:

```json
{"board__tenant__slug": "acme"}           // on Task, Milestone, TaskStatus
{"tenant__slug": "acme"}                   // on Board, MaintenanceWindow
{"task__board__tenant__slug": "acme"}      // on PlannedChange, TaskObject
```

A complete, tested set of permissions for workspaces (personal, team and shared
boards, comments and change history) is in
[`docs/admin/permissions.md`](../admin/permissions.md) and
[`docs/examples/workspace-permissions.json`](../examples/workspace-permissions.json).

### 1.4 Parent visibility

A native permission on a child must never reach a child whose parent the user
may not see (AD-18, `querysets.py`):

| Model | Visible / changeable when |
|---|---|
| Task, Milestone, TaskStatus with a board | its own permission for the action **and** `view` on its board |
| TaskStatus without a board (template column) | its own permission alone |
| TaskObject, TaskReference | its own permission **and** `view` on the task (to see) or `change` on the task (to add, change, delete); the task is itself bounded by its board; a link is also bounded by `view` on its target |
| PlannedChange | its own permission, `view` on the task (board included), and `view` on the target as before |
| MaintenanceWindow, MaintenanceImpact | independent (no board); impacts follow their target |

`BoardScopedQuerySet` (`TaskStatusQuerySet`, `TaskQuerySet`, Milestone),
`TaskScopedMixin` and `PlannedChangeQuerySet` implement it through
`parent_scope()`: one `IN (subquery)` on the parent's own restricted queryset,
so the database applies it before pagination and counts, with no per-row
check. A parent rule only removes rows; it never grants an action. Superusers
and users with an unconstrained parent grant skip the subquery
(`unrestricted()` reads NetBox's per-user permission cache only). Consequences
for administrators: child permissions can be left unconstrained, and the
audience of everything on a board is decided by who may view the board (an
old unconstrained board `view` grant reaches all of it).

Behaviour changes from earlier versions: tasks, columns and milestones of a
board a user may not view are no longer visible through a direct task
permission; a user who can only view a task can no longer add references or
links to it.

### 1.5 Journal, change-log and notification privacy

NetBox restricts `extras.JournalEntry` and `core.ObjectChange` only by their
own ObjectPermissions, whose constraints can follow a relation but not a
generic foreign key.

- **Reverse lookups** (`models/scoping.py`, no migration): every planning model
  declares a `GenericRelation` with `related_query_name` on `JournalEntry`
  (`netbox_planning_board`, `_task`, `_milestone`, `_taskstatus`,
  `_plannedchange`) and `ObjectChange` (the same plus `_taskobject`,
  `_taskreference`). An administrator can then constrain the permissions, for
  example `{"netbox_planning_task__board__owner__users": "$user"}`. The
  relations are not exposed by any serializer, GraphQL type, table or form.
  The change-record relation (`ScopeOnlyGenericRelation`) is never followed
  by deletion: change records outlive their object, as audit history must.
  Journal entries are deleted with the object, as before.
- **Subscriptions and bookmarks** (`services/privacy.py`, T19): a `pre_save`
  receiver refuses a new `Subscription` or `Bookmark` on a planning object the
  row's user may not view, for requests only (the UI and REST report it like a
  missing object); scripts are trusted.
- **Notifications**: NetBox's `notify_object_changed` notifies every
  subscriber of a changed or deleted object without a view check. A receiver
  connected after it (so it runs after it, in the same transaction) removes the
  `object_updated` / `object_deleted` notifications of subscribers who may not
  view the object. One permission query per subscriber.
- **System checks** (`checks.py`): `netbox_planning.W001`
  (`EXEMPT_VIEW_PERMISSIONS` is `*`) and `W002` (planning models,
  `extras.journalentry`, `core.objectchange`, `extras.notification`,
  `extras.subscription` or `users.owner` exempt). Settings only, no database.
- **Audit**: `manage.py planning_access_audit` (read-only; counts and IDs only;
  `--json`, `--fail-on-warning`, `--skip-users`) reports ownerless boards,
  unconstrained view grants on planning models, journal entries and change
  records, owner administration grants, assignments and subscriptions that no
  longer fit.

Native limitations (documented, not fixable in a plugin): NetBox has **no deny
rule**, so confidentiality depends on replacing every unconstrained
`JournalEntry` / `ObjectChange` view grant; change records of **deleted**
objects are hidden from constrained users (the join to the object fails) and
visible to unconstrained users and superusers; **existing** subscriptions and
bookmarks are not removed (the audit reports them); search result rows,
owner names in NetBox's own owner pickers and other native surfaces follow
NetBox's own permissions.

### 1.6 Workspaces and ownership

A board's **workspace** is its NetBox `Owner` (AD-19); the plugin adds no model.
An administrator's ObjectPermissions, usually written against `Board.owner`
(`owner__users`, `owner__user_groups__user`), decide the audience. Whoever may
set the owner therefore widens or moves the audience, so the owner is a
security-sensitive field (T20). `services/workspaces.py` classifies owners
and enforces who may set them (AD-20):

| Kind (label) | Owner | To use it on a board |
|---|---|---|
| Personal | one user, no groups | `create_personal` (the owner is created on first use and reused; the user row is locked; refused if the user has two personal owners; group from setting `personal_owner_group`, an existing OwnerGroup name or `None`, never created) |
| Team | exactly one group, no users | current membership of that group |
| Shared | two or more groups, or two or more users | `share` |
| Custom | users and groups mixed | `share` |
| No members | an owner without members | `share` |
| Owner not set | none | offered only when an `add_board` grant is unconstrained or does not constrain the owner |

- Changing or removing an existing board's owner needs `transfer` as well.
- `create_personal`, `share` and `transfer` are custom board actions
  (`register_model_actions`, shown as checkboxes in the permission form,
  permission names `netbox_planning.<action>_board`); their constraints are
  evaluated on the **saved** board, like `add` and `change`.
- The policy lives in one `post_save` receiver on `Board` (preceded by a
  `pre_save` that remembers the stored owner), so the edit form, REST,
  bulk edit, CSV import and clone follow it; a refusal raises `AbortRequest`,
  which NetBox answers with HTTP 400 and rolls back the request's
  transaction. Requests only: scripts, management commands and migrations are
  trusted. Superusers pass.
- The board form replaces NetBox's owner fields with a **Workspace** chooser of
  the workspaces the user may use, independent of `users.view_owner`; the
  serializer accepts an assignable owner (and the board's current one)
  without `view_owner` (`BoardSerializer.may_reference`).
- Labels (`pgettext "workspace"`) describe membership and never say
  "Private": other permissions may still reach a board. The kind is shown to
  anyone who sees the board; the owner's name only with `users.view_owner`.

### 1.7 Assignments

Assigning does not grant visibility (`services/assignments.py`, T21):

- A **newly assigned user** must be able to view the task (board and
  constraints included), evaluated with that user's own permissions; refused
  for requests (UI, REST, GraphQL, bulk edit, import) via an `m2m_changed`
  receiver. The error names the users only if the actor may view them.
- A task's **team** must be one of the board owner's groups when the board has
  an owner; checked in `Task.clean()` only when the team or the board changes.
- **Existing** assignments that became invalid (user left the team, board moved)
  are kept, never removed silently. People who may change the task see an
  alert on the task page (`AssignmentAlert`, only users the viewer may view are
  named); `planning_access_audit` counts them. Unrelated edits still save.
- Notifications already go only to users who can view the task (T6, T11).

## 2. Threat model

| # | Threat | Mitigation |
|---|---|---|
| T1 | Privilege escalation via planned changes: a user without `change` on a device plans a change and gets someone else to apply it unseen | Apply requires target permission of the applier; approval is explicit and shown with the diff; four-eyes default; every apply is change-logged under the applier with the task referenced in a journal entry. |
| T2 | Editing a plan after approval | Payload immutable after creation; only `note`/`planned_for` editable while `planned` or `approved`; approval revoked automatically (and journaled) if `planned_for` changes after approval. |
| T3 | Stale apply overwrites newer edits | Stale detection on `before` vs live; overwrite needs an explicit checkbox; overwritten values recorded. |
| T4 | Planning changes to security-sensitive models (users, groups, permissions, tokens, config) | Hard deny-list independent of settings: `users.*`, `core.*` internals, `extras.configrevision`, `extras.script`-like executables, this plugin's models. |
| T5 | Secrets captured in a payload | Write-only serializer fields and names matching `(?:^|_)(password|passwd|secret|token|passphrase|credential|private_key)(?:$|_|s$)` are stripped at plan time; payloads never logged. |
| T6 | Information disclosure through linked-object chips, calendar, feeds, notifications | Linked objects the viewer cannot `view` are shown as "Restricted object" without name; calendar and feed restrict every source; notifications created only for users who can view the task at send time. E-mails (text and HTML) name the acting user only if the recipient may view them, add a description excerpt only to "assigned" and "queued" mails, never contain comment text, and escape all user content in HTML. |
| T7 | iCal URL leakage (calendar sync services, proxies, logs) | Plugin feed tokens: random 40-char, stored as SHA-256, revocable, optional expiry, read-only, scoped to calendar data; never a NetBox API token in a URL. |
| T8 | CSRF on HTMX and drag endpoints | All writes are POST/PATCH with NetBox's CSRF token (HTMX `hx-headers`, fetch header); API token requests are CSRF-exempt per DRF rules. |
| T9 | XSS via task title/description, status names, colours | Django autoescaping; markdown through NetBox's sanitising `markdown` filter; colours validated by `ColorField` (hex only); JSON for FullCalendar emitted with `json_script`/DRF, titles inserted as text, never HTML. |
| T10 | Stored XSS / injection in ICS | RFC 5545 TEXT escaping and line folding; no user HTML in feeds. |
| T11 | @mention spam / enumeration | Mentions resolve only to active users who can view the task; unknown names ignored silently. |
| T12 | Denial of service via large calendar ranges or boards | Range limit (`calendar_max_days`), column pagination, `MAX_PAGE_SIZE`, indexed queries; feeds: at most 1000 events, range clamped to `calendar_max_days`, a constant number of queries per request; no server-side cache (deliberate deviation from the original "cached 5 min per token", so revocation and permission changes apply on the next request; clients may cache 5 min). |
| T13 | Supply chain (vendored JS) | Pinned versions with SHA-256 lock file verified in CI; no CDN; licences recorded; Dependabot for GitHub Actions only. |
| T14 | Integration API abuse by another plugin | Functions require an explicit, active `user` and perform the same permission checks, constraints included; `None`, anonymous and inactive users are refused (no implicit superuser: jobs act as a service user). Changes are change-logged under that user. Missing and hidden objects give the same error (implemented and tested in M2). |
| T16 | Disclosure through object integration (M2): the *Tasks* tab and its badge, task filters by linked object or reference, GraphQL nested objects and filters, link and upsert errors, journal entries of the deletion cleanup | Only tasks the viewer may see, through links the viewer may see, are listed and counted; filters count only visible links and references; GraphQL restricts every level (hidden related object → `null`, hidden list items left out, single hidden object → same error as missing); a hidden or missing link target gets the same 403 message and nothing is linked; the cleanup journal entry names neither the object nor its type. |
| T17 | Duplicate tasks or links from concurrent integrations | (`source`, `external_id`) unique; upserts serialised by a PostgreSQL advisory lock and a row lock; link and reference writes lock the task row; unique constraints as the last line. Tested with eight concurrent connections. |
| T18 | Disclosure or probing through a payload (M6) | Related objects in a payload must be visible to the planner; a hidden one gets NetBox's own "Related object not found using the provided numeric ID: N", the same as a missing one, so a plan cannot test whether a hidden object exists. Displays of related objects the viewer cannot view read "Restricted object". Warnings (overlaps, windows) use only changes and windows the viewer may view. |
| T19 | Subscriptions, bookmarks and notifications on planning objects the user may not view: NetBox accepts any object id in its subscribe and bookmark endpoints and notifies every subscriber of a changed or deleted object with its name | Refuse new subscriptions and bookmarks on invisible planning objects (requests only); delete the NetBox notifications created for subscribers who cannot view the object; the audit reports existing rows, which are not removed automatically. Residual: a notification stores the title when sent. |
| T20 | Ownership widening the audience: a user who may set a board's owner can give a board to a larger audience, or move it to one they like | Owner assignment needs workspace actions (`create_personal`, `share`, `transfer`) enforced in one post-save receiver for form, REST, bulk edit, CSV import and clone; a team owner needs current membership; changes roll back. The audit reports who can add or change owners and unconstrained `share`/`transfer`. Residual: whoever may change owners (`users.change_owner`) can still change an audience, which is why that permission is administrative. |
| T21 | Assignment to someone who cannot see the task (a task nobody can act on, a name leaked to an assignee, a team outside the audience) | A newly assigned user must be able to view the task; a team must be in the board owner's groups; invalid existing assignments are kept, alerted on the task page and audited. Names in the refusal message follow the actor's permission on users. |
| T22 | Search result rows (`display_attrs`) disclosing a tenant, status or provider the viewer may not view; NetBox renders them without permission checks | `display_attrs` contains only attributes the viewer can always see (board, priority, due date, description, kind, window status). Residual: search rows of **other** models follow NetBox. |
| T23 | Filter oracles: a filter by user, team or status that answers differently for a hidden id, so a viewer can probe which hidden users, teams or statuses are used | Calendar status, team and assignee filters ignore ids the viewer may not view; task filters by assignee and team match only visible users and groups (M7); created_by, approved_by and applied_by are masked (null) for users the viewer may not view in the REST API for maintenance windows and planned changes and in the task table. |
| T15 | Race conditions on apply (double apply) | `select_for_update` on the PlannedChange row; state checked inside the transaction; `confirm` flag required. |

## 2b. Kanban board and drawer (M3)

- **Move** needs `change_task` on the task and `view` on the target status.
  The save runs in one transaction; the task's constraints are re-checked
  after it and the move is rolled back if the result leaves the user's scope.
  Locks are taken on the source and target statuses (`FOR NO KEY UPDATE`, in
  primary-key order), then on the task; a task whose column changed
  meanwhile is a conflict. A stale ETag is refused (412 with `If-Match`; 409
  for a neighbour that moved). A write refused by the post-save permission
  check discards the queued change-log events and webhooks.
- **Quick add** needs `add_task` (re-checked after the save).
- **No disclosure through cards and drawer**: names and counts of hidden
  related objects are never shown. Assignees need `users.view_user`, the
  team `users.view_group`; milestone, maintenance window, links and
  references each follow their own `view` permission. The viewer's own
  assignment is shown as "assigned to you"; tags are shown as in NetBox
  core. Filter choices are restricted, and column and board counts are of
  visible tasks only.
- **Drawer editing**: controls exist only for permitted fields. Hidden
  assignees and tags are kept when a user saves the ones they can see.
  Edits are change-logged with the true pre-change state. The drawer shows
  the board and status names only when the viewer may view them.
- **Filters and counts**: the *Unassigned* filter ignores assignees the
  viewer cannot see (the viewer's own assignment counts). User, team and
  tag choice lists are capped at 500 options (validation is not capped). The
  board total counts only tasks in visible columns. The column `offset` is
  clamped to 1,000,000.
- **CSRF** protects every POST (fetch requests send the token). **XSS**:
  server-rendered fragments are escaped by Django; Markdown is sanitised.
- ~~Known limitation: the M1 task detail page shows assignees to anyone who
  can view the task.~~ **Fixed in M5**: the task page follows the same rule
  as the board and drawer (assignees need `users.view_user`, the team
  `users.view_group`; the viewer's own assignment is shown). The task list
  columns follow the same rule, and so does the creator
  (`services/visibility.py`, `test_m1_assignee_visibility`).

## 2c. My work, notifications and calendar feeds (M5)

- **My work, the My tasks widget and the overdue alert** start every query
  from `Task.objects.restrict(user, "view")`; a row names the board and
  status only when the viewer may view them, people and team per the card
  rules (2b). Without `view_task` nothing is queried. The overdue alert
  lists only the viewer's own work linked to the object through a link the
  viewer may view; it is empty for everyone else.
- **Dismissal** (`POST tasks/<pk>/dismiss-overdue/`, UI and REST): the task
  is fetched through `restrict(user, "view")` (hidden → 404); only the
  task's assignees (or members of the team it is queued on while
  unassigned) may dismiss (403), undated tasks are refused (400). CSRF
  protected; `return_url` must pass NetBox's `safe_for_redirect`. A
  dismissal is per user and per due moment and changes nothing for others.
- **Feed tokens (T7)**: 40-character random secret (240 bits), only its
  SHA-256 stored, shown once (result page and the REST create response,
  `Cache-Control: no-store`); at most 20 per user; owner-only management,
  superusers included (another user's token → 404). A feed token never
  authenticates the REST API or the UI, and NetBox API tokens are never
  put in URLs. The page that shows the secret sends `Cache-Control:
  no-store` and `Referrer-Policy: no-referrer`, the feed `no-referrer`; the list and the form, which
  hold no secret but post forms, send `same-origin` (CSRF origin checks).
- **Feed content (T6, T10)**: runs as the owner with current permissions;
  every source restricted by `view`; related names only when visible;
  people never named; scoped tokens never widen (`all_boards`, DATA_MODEL
  4.11). RFC 5545 TEXT escaping and folding, control characters removed.
- **Token hygiene**: the feed is a plain view (no login redirect carrying
  `?next=`, no session); every unusable token gets the same 401 body;
  errors are logged with token pk and prefix only, never the request or
  query string. Web server access logs must be masked by the operator
  ([calendar-feeds.md](../calendar-feeds.md#the-address-is-the-key),
  NETBOX_EXTENSION_POINTS A25).
- **Host header**: absolute URLs use `base_url` when set, else the
  `ALLOWED_HOSTS`-validated request host; operators with
  `ALLOWED_HOSTS = ['*']` must set `base_url`.
- **No server cache, bounded size (T12)**: the feed is rendered for every
  request, so revocation, disabling, expiry, owner deactivation and
  permission changes take effect on the next request (a deliberate deviation
  from the 5-minute server cache first specified; NETBOX_EXTENSION_POINTS
  A25). Clients get `Cache-Control: private, max-age=300`. At most 1000
  events per feed, days clamped to `calendar_max_days`, query count
  independent of the data.
- **Notifications (T6, T11)** (`services/notifications.py`):
  recipients must be active, able to view the task at send time and not the
  actor; `@mentions` resolve only to such users, unknown names are ignored
  silently; e-mails name board and status only when the recipient may view
  them, honour per-user opt-outs and are sent with `send_mail()`;
  delivery is idempotent (`NotificationReceipt`). Event rules configured by
  administrators on planning event types do not apply per-recipient checks
  (NETBOX_EXTENSION_POINTS A25). NetBox stores the task title in the
  notification, so it stays readable if the recipient later loses access.
  Receivers only schedule delivery after commit (a rolled-back change
  notifies nobody); journal entries without an author notify nobody.
- **Absolute links in e-mails** come from the `base_url` setting only, never
  from a request's Host header; without `base_url` they are paths.
- **Calendar JSON** (`/api/plugins/planning/calendar/` and the calendar
  page) names related objects only when the viewer may view them, as the
  feed does.
- **Filters**: `assignee=me` and `overdue=true` only narrow a queryset that
  is already restricted by `view`; `tasks/overdue/` answers an empty list
  for a malformed, unknown or hidden object (no oracle).

## 2d. M7 hardening

Changes from the M6 security review and the M7 backlog (commits `5bc7128`,
`d2e3bf1`):

| Area | Behaviour |
|---|---|
| Planned-change actions | `approve`, `revoke`, `apply`, `cancel` look the change up with `restrict(user, "view")`: a change the user may not view is 404, not 403. |
| Planned-change payloads | Related objects must be numeric IDs (attribute lookups answered differently for hidden and missing objects). A generic foreign key set by a payload must point at a visible object; hidden and missing get NetBox's own message. Secret-named custom fields are stripped like other secret fields. Object and multi-object custom fields follow the same two rules (their values are bare IDs, so they are checked separately). |
| Planned-change diffs | Related objects are named per viewer (detail, apply page, REST `display_diff` and `preview`, GraphQL, target journal): "Restricted object" if the viewer may not view them. |
| Task representation | Task page, list, export and REST name board, status (and group), milestone, maintenance window, team, creator and assignees only if the viewer may view them (hidden: `null` or left out; superusers see all). Calendar JSON sends no `status_group` for a hidden status. |
| Task filters | `assignee`, `assignee_id` and `team_id` match only users and groups the requester may view (own user and own teams always): a behaviour change for integrations; `assignee=me` and `overdue=true` only narrow (M5). |
| Maintenance ingest | A provider reference taken by a window the caller may not view or change gets 400 `{"external_ref": ["This provider already has a window with this reference."]}`, like the unique constraint on create (was 403). Residual: the constraint still reveals that a reference is taken. |
| Feed tokens | A feed limited to boards leaves out maintenance windows (they belong to no board). Creating a token is post/redirect/get: the secret waits in the server-side session for one GET and is removed when shown; a reload says it is no longer displayed. The feed URL follows `base_url`. Tokens travel in the query string, so access logs should scrub `token=` (docs/calendar-feeds.md). |
| Notifications | A due bell and its receipt commit together; no transaction stays open during SMTP (the receipt is committed first and removed if the send fails); a task created already closed sends `task_closed`. |

## 3. Audit logging

| Event | Where it is recorded |
|---|---|
| Any create/update/delete of plugin models | `core.ObjectChange` (NetBox change log), with user, request id, pre/post data; integration API calls outside a request get their own request id |
| Link removed because its object was deleted | ObjectChange (delete) on the link, attributed to the deleting user; *info* journal entry on the task without the object's name |
| Approve, revoke, apply, cancel, fail | ObjectChange on the PlannedChange (state fields) + journal entry on the task |
| Apply writing to a target object | ObjectChange on the **target** by the applying user, same `request_id` stored on the PlannedChange; journal entry on the target "Applied planned change #N: Field: from → to". **Deviation (M6, deliberate):** the target's journal names the change number, not the task title, so a reader of the object's journal (who may not view the task) learns nothing about the task. The task's journal entry ("Planned change #N applied to <object>") is visible only to readers of the task. |
| Feed token create/change/enable/disable/revoke | ObjectChange is not used (token model is not change-logged); a log line on the `netbox_planning.security` logger with user pk, token pk and prefix (changes: field names only), never the secret; unusable tokens at DEBUG. The *Created* and *Last used* columns of the user's token list serve as the journal-style record |
| Background jobs | NetBox `core.Job` records with logs |

## 4. Data protection

- Personal data stored: assignee/creator user references (already in
  NetBox), optional free text. No new personal-data categories.
- E-mail notifications contain task title, board, status, due date and a
  link; they honour per-user opt-outs.
- Deleting a user: `SET_NULL` on `created_by`/`approved_by`/`applied_by`,
  removal from assignees, cascade of their dismissals, feed tokens and
  notification receipts.
- Feeds never contain people (assignees, creators) or comments.

## 5. Secure development rules

- No raw SQL; ORM only.
- No `eval`/dynamic import of user input; model resolution via
  `ObjectType` ids validated against the allowed set.
- `ruff` with `S` (bandit) rules, `gitleaks` and `pip-audit` in CI.
- Security issues reported privately (`SECURITY.md`).
