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
| See a board / task / window | `view_*` on it |
| Create a task on a board | `add_task` (constraints evaluated against the new task, e.g. `{"board__slug": "noc"}`) |
| Move a task (drag) | `change_task` on the task, before and after the move |
| Edit columns | `add/change/delete_taskstatus` |
| Link an object to a task | `change_task` + `add_taskobject` + **`view` on the target object** (Danbyte: "You can't link an object you can't view.") |
| See a linked object | `view_taskobject` + **`view` on the target**; links to hidden targets are excluded by `restrict()` everywhere (M1) |
| Reference a board, status, milestone, user or group | `view` on that object, in forms (restricted selectors) and the REST API (same error as for a missing object) (M1) |
| Assign users / a team | `users.view_user` / `users.view_group`, constraints allowed (NetBox selector behaviour) (M1) |
| Record an impact | `add_maintenanceimpact` + `view` on the target |
| Plan a change | `add_plannedchange` + `view_task` on the task + **`view` on the target** (update) |
| Approve | `approve_plannedchange`; with `allow_self_approval = False` the approver must differ from `created_by` |
| Apply an update | `change_plannedchange` + **`change` on the target object**, checked before the write and again after it (rolls back if the result leaves the user's constrained scope) |
| Apply a create | `change_plannedchange` + **`add` on the target model**, with the same post-write check |
| Cancel | `change_plannedchange` |
| Delete a planned change | `delete_plannedchange`, only in `planned`/`failed` states |
| Dismiss an overdue warning | `view_task` and the task is the user's work |
| Calendar JSON | `view_task`; each source restricted by its own `view` permission |
| iCal feed | a valid feed token; the feed runs as the token's owner with the owner's current permissions |
| My tasks widget | authenticated; data restricted by `view_task` |

Planning a change never grants a right on the target: the applying user
needs the target permission at apply time, exactly as if editing the object
directly. Approval is a separate gate, not a substitute.

### 1.3 Tenancy

Danbyte isolates tenants by a mandatory column and session tenant.
netbox-planning relies on ObjectPermission constraints instead, e.g.:

```json
{"board__tenant__slug": "acme"}           // on Task, Milestone, TaskStatus
{"tenant__slug": "acme"}                   // on Board, MaintenanceWindow
{"task__board__tenant__slug": "acme"}      // on PlannedChange, TaskObject
```

`docs/` will ship example permission sets: *Planner* (manage boards and
tasks), *Contributor* (tasks only), *Approver* (approve only), *Operator*
(apply), *Viewer*.

## 2. Threat model

| # | Threat | Mitigation |
|---|---|---|
| T1 | Privilege escalation via planned changes: a user without `change` on a device plans a change and gets someone else to apply it unseen | Apply requires target permission of the applier; approval is explicit and shown with the diff; four-eyes default; every apply is change-logged under the applier with the task referenced in a journal entry. |
| T2 | Editing a plan after approval | Payload immutable after creation; only `note`/`planned_for` editable while `planned`; approval revoked automatically if `planned_for` changes after approval. |
| T3 | Stale apply overwrites newer edits | Stale detection on `before` vs live; overwrite needs an explicit checkbox; overwritten values recorded. |
| T4 | Planning changes to security-sensitive models (users, groups, permissions, tokens, config) | Hard deny-list independent of settings: `users.*`, `core.*` internals, `extras.configrevision`, `extras.script`-like executables, this plugin's models. |
| T5 | Secrets captured in a payload | Write-only serializer fields and names matching `(?:^|_)(password|passwd|secret|token|passphrase|credential|private_key)(?:$|_|s$)` are stripped at plan time (Danbyte rule); payloads never logged. |
| T6 | Information disclosure through linked-object chips, calendar, feeds, notifications | Linked objects the viewer cannot `view` are shown as "Restricted object" without name; calendar and feed restrict every source; notifications created only for users who can view the task at send time. |
| T7 | iCal URL leakage (calendar sync services, proxies, logs) | Plugin feed tokens: random 40-char, stored as SHA-256, revocable, optional expiry, read-only, scoped to calendar data; never a NetBox API token in a URL (Danbyte and netbox-notices do this). |
| T8 | CSRF on HTMX and drag endpoints | All writes are POST/PATCH with NetBox's CSRF token (HTMX `hx-headers`, fetch header); API token requests are CSRF-exempt per DRF rules. |
| T9 | XSS via task title/description, status names, colours | Django autoescaping; markdown through NetBox's sanitising `markdown` filter; colours validated by `ColorField` (hex only); JSON for FullCalendar emitted with `json_script`/DRF, titles inserted as text, never HTML. |
| T10 | Stored XSS / injection in ICS | RFC 5545 TEXT escaping and line folding; no user HTML in feeds. |
| T11 | @mention spam / enumeration | Mentions resolve only to active users who can view the task; unknown names ignored silently. |
| T12 | Denial of service via large calendar ranges or boards | Range limit (`calendar_max_days`), column pagination, `MAX_PAGE_SIZE`, indexed queries; feed responses cached 5 min per token. |
| T13 | Supply chain (vendored JS) | Pinned versions with SHA-256 lock file verified in CI; no CDN; licences recorded; Dependabot for GitHub Actions only. |
| T14 | Integration API abuse by another plugin | Functions require an explicit `user` and perform the same permission checks; `user=None` (system) is only accepted from background jobs and recorded as such. |
| T15 | Race conditions on apply (double apply) | `select_for_update` on the PlannedChange row; state checked inside the transaction; `confirm` flag required. |

## 3. Audit logging

| Event | Where it is recorded |
|---|---|
| Any create/update/delete of plugin models | `core.ObjectChange` (NetBox change log), with user, request id, pre/post data |
| Approve, revoke, apply, cancel, fail | ObjectChange on the PlannedChange (state fields) + journal entry on the task |
| Apply writing to a target object | ObjectChange on the **target** by the applying user, same `request_id` stored on the PlannedChange; journal entry on the target "Applied planned change from task «T»: Field: from → to" (Danbyte wording) |
| Feed token create/revoke | ObjectChange is not used (token model is not change-logged); a log line on the `netbox_planning.security` logger and a journal-style entry in the user's token list |
| Background jobs | NetBox `core.Job` records with logs |

## 4. Data protection

- Personal data stored: assignee/creator user references (already in
  NetBox), optional free text. No new personal-data categories.
- E-mail notifications contain task title, board, status, due date and a
  link; they honour per-user opt-outs.
- Deleting a user: `SET_NULL` on `created_by`/`approved_by`/`applied_by`,
  removal from assignees, cascade of their dismissals and feed tokens.

## 5. Secure development rules

- No raw SQL; ORM only.
- No `eval`/dynamic import of user input; model resolution via
  `ObjectType` ids validated against the allowed set.
- `ruff` with `S` (bandit) rules, `gitleaks` and `pip-audit` in CI.
- Security issues reported privately (`SECURITY.md`).
