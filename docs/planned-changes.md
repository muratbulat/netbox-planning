# Planned changes

A planned change records an edit of a NetBox object (or a new object) on a
task **now** and applies it **later**, after approval, when the work is done.
Nothing is written to the object when you plan. When the change is applied it
is written as an ordinary edit by the person applying it, so NetBox's change
log shows who did what and every permission is checked at that moment.

Use it for work such as "move this device to U32 during Saturday's window" or
"set this prefix to *deprecated* once the migration is finished": the plan is
visible on the task, the object, the calendar and the maintenance window long
before the edit happens.

## What a planned change is

| Part | Meaning |
|---|---|
| **Task** | The task the change belongs to. The object is linked to the task when you plan. |
| **Kind** | *Edit an object* (the object exists) or *Create an object* (a new one is created when applied). |
| **Object** | The target type and ID (a create has none until it is applied). |
| **Fields** | Only the fields you ticked, with the value they get. Unchanged values are dropped. |
| **Planned for** | Optional date. Empty means the task's due date (the *effective date*). Approving, applying or cancelling a change fills it with the task's due date, so rescheduling the task later no longer moves the change. |
| **State** | *Planned*, *Approved*, *Applied*, *Cancelled* or *Failed*. |
| **Note** | Up to 200 characters. |

A payload is never rewritten after it is recorded. To change what will be
written, delete the plan and plan again. Only the note and the date can be
edited, and only while the change is *Planned* or *Approved*.

Users, groups, permissions, API tokens, core internals, scripts, webhooks,
event rules, templates, custom links and fields, uploads and this plugin's own
objects can never be planned, whatever the settings say; change them
directly. Fields that hold secrets (names containing `password`, `secret`,
`token`, `passphrase`, `credential` or `private_key`, and write-only fields)
are never recorded. If a change would consist only of such fields it is
refused ("None of the submitted fields can be planned."). Payloads are never written to logs.

## Permissions

Planned changes use NetBox object permissions on the model *Planning |
planned change*, plus the permission on the **target**:

| You want to | You need |
|---|---|
| See a planned change | `view_plannedchange`, `view_task` on its task and `view` on its target (a change you may not fully see is hidden everywhere: lists, counts, calendar, GraphQL, REST) |
| Plan a change | `add_plannedchange`, `view_task` on the task and `view` on the target |
| Approve or revoke an approval | the custom action `approve` on planned changes (*Approve planned changes*) |
| Edit note and date, cancel, apply | `change_plannedchange`; to apply also `change` (edit) or `add` (create) on the target |
| Delete a plan | `delete_plannedchange`, and the change must be *Planned* or *Failed* |

Planning never grants a right on the target. The person who applies must hold
the target permission at that moment, exactly as if they edited the object by
hand, and the result must still be inside their constrained scope (otherwise
the apply is rolled back).

Example permissions for three roles. Create each in **Admin › Permissions**
and assign it to a group; the object type is *Planning | planned change*
unless noted.

| Role | Object type and actions | Constraints |
|---|---|---|
| Planner | *planned change*: view, add (and change, delete for their own plans) | optional, e.g. `{"task__board__slug": "noc"}` to plan only on the NOC board |
| Planner (also) | *task*: view | optional, same board constraint |
| Approver | *planned change*: view, **approve** | e.g. `{"task__board__slug": "noc"}` or `{"object_type__app_label": "dcim"}` |
| Operator | *planned change*: view, change; plus `change` on the target models (for example *DCIM | device*) | e.g. `{"task__board__slug": "noc"}` |

Constraints apply to every action, including approving and applying. A
planner also needs `view` on every object they plan on (and on related
objects in the payload).

### Four-eyes approval

By default a change must be approved before it is applied, and you cannot
approve a change you planned yourself. Two plugin settings control this
([configuration](architecture/ARCHITECTURE.md#7-configuration)):

| Setting | Default | Effect |
|---|---|---|
| `require_approval` | `True` | `False` lets a *Planned* change be applied without approval |
| `allow_self_approval` | `False` | `True` lets the planner approve their own change |
| `plannable_models` | all public models with a REST API | Narrow the plannable types to a list of `"app_label.model"` strings (the deny-list above always applies) |

## Planning from an object page

On the pages of the models in the `object_tab_models` setting (devices,
sites, racks, interfaces, circuits, prefixes, IP addresses, VLANs and virtual
machines by default), if you hold `add_plannedchange` and the type is
plannable:

1. Click **Plan change** in the page's button bar.
2. Choose the **task** (you can only pick tasks you may view), an optional
   **planned for** date and a note. If the task does not exist yet and you
   hold `add_task`, click **Create a new task**: a small dialog asks for the
   board (only boards you may view), a title and an optional due date, creates
   the task in the board's default column (the first *unstarted* one) and selects it, without losing
   what you already entered on the page.
3. The page shows the object's own NetBox edit form. **Tick the fields to
   change** and enter their new values; only ticked fields are recorded.
4. **Record planned change.** The object is not touched; the change appears
   on the task, the object's *Planned changes* tab and the calendar.

*Planned changes* in the **Planning** menu lists every change you may see,
with filters for state, kind, object type, board, task and an
effective-date range (*Effective date from* / *until*). The **Stale** column
is empty by default; it is filled (and shown) only when the list is opened
with *Show stale warnings* set in the filter, or `?with_checks=1`, because it
compares every row of the page with its live object. A plan for a new
object starts from the same page without an object (`/plugins/planning/planned-changes/plan/?object_type=dcim.site`).

## Lifecycle

```
planned ──approve──▶ approved ──apply──▶ applied
   ▲  ▲                 │  │
   │  └──── revoke ─────┘  └──apply error──▶ failed ──retry apply──▶ applied
   └── a new date on an approved change revokes its approval
planned / approved / failed ──cancel──▶ cancelled
```

- **Approve** (and **Revoke approval**) need the `approve` action. An
  optional comment is kept in the change log and the task's journal.
- Changing the **date** of an approved change revokes the approval, so what
  was approved is what runs.
- **Apply** shows a confirmation page with the final diff. It is only
  possible when the change is *Approved* (or *Planned* when approval is not
  required). Applying twice at once is safe: the change row is locked and its
  state re-checked.
- If the target rejects the values (for example a value that became invalid)
  or no longer exists, the change becomes **Failed** with the reason shown. A
  failed change that had been approved can be applied again (**retry**) once
  the problem is fixed; fix the plan by cancelling and planning again if the
  values themselves are wrong.
- **Cancel** is possible while the change is open (planned, approved or
  failed). **Applied** and **Cancelled** changes are kept as a record and
  cannot be edited or deleted. A task (or board) that has approved, applied
  or cancelled changes cannot be deleted either; NetBox lists the changes that
  block it. Planned and failed changes are deleted with their task.
- Applying inside a netbox-branching branch is refused ("Switch to main to
  apply planned changes."); planned changes always live in main.

### Stale targets and overwriting

When you plan an edit the current values of the planned fields are kept as
*Planned from*. The change page and the apply confirmation show *Planned
from*, *Live now* and *Planned to*. If a live value differs from *Planned
from* the field is marked **changed since planning**. Apply then refuses
until you tick **Overwrite the current values** (REST: `overwrite: true`);
the overwritten values are recorded on the change. If the object was deleted
the apply fails closed ("The object this change targets has been deleted.").

### Warnings

The change page, the preview and the apply confirmation list warnings. They
never block, and only mention other changes and windows you may view.

| Warning | When |
|---|---|
| Overlap | another planned or approved change on the same object touches one of the same fields |
| Past | the effective date is before today |
| Outside the task's window | the task has a maintenance window and the date is outside it |
| Other window | the object is impacted by another open window on that date |
| Change freeze | the date is inside a change freeze that impacts the object |
| Gone | the target object no longer exists |

## Where changes show up

- **Planned changes tab** on object pages: the open changes of that object
  you may see (*All* adds applied and cancelled ones); its badge counts
  the open ones.
- **Alert** at the top of the object page: "N planned changes · next
  YYYY-MM-DD · task". Shown only when you may see at least one open change.
- **Task page**: a *Planned changes* panel at the bottom lists the changes of
  the task you may see (shown when you may view planned changes).
- **Planned changes list**: filter by task to see the changes of one task.
- **Calendar**: each change with an effective date is an all-day item (kind
  *Planned change*, with its state); applied changes appear greyed, cancelled
  ones are left out. Items open the change page; to reschedule, edit the
  change (a new date revokes its approval).
- Calendar **feeds** (iCalendar) do not include planned changes.

## REST API

Base `/api/plugins/planning/planned-changes/`; see the
[API specification](architecture/API_SPECIFICATION.md#4-planned-changes) for
the full representation.

Plan a change (the payload is the REST body you would send to the target's
own endpoint):

```
POST /api/plugins/planning/planned-changes/
{"task": 42, "object_type": "dcim.device", "object_id": 17,
 "payload": {"status": "decommissioning"}, "planned_for": "2026-12-12", "note": "after cutover"}
```

Answer `201` with the change (`state: planned`, `before`, `display_diff`,
`conflicts`). Leave out `object_id` and set `"kind": "create"` to plan a new
object. Then:

```
GET  planned-changes/11/preview/        # {"live": {...}, "diff": [...], "stale", "stale_fields", "conflicts"}
POST planned-changes/11/approve/        {"comment": "ok for Saturday"}
POST planned-changes/11/revoke/
POST planned-changes/11/apply/          {"confirm": true}
POST planned-changes/11/apply/          {"confirm": true, "overwrite": true}
POST planned-changes/11/cancel/         {"reason": "no longer needed"}
GET  planned-changes/map/?object_type=dcim.device
```

`confirm: true` is required on every apply. If the target changed since
planning and `overwrite` is not set, nothing is written and the answer is
`409`:

```json
{"detail": "The object was modified after this change was planned.", "stale": true,
 "stale_fields": ["status"], "current_display": {"status": "active"}}
```

If the target rejects the values at apply time the change becomes `failed`
and the answer is `400` with the change (`failure` holds the reason).
`GET planned-changes/` supports `?state=`, `?open=true`, `?task_id=`,
`?board_id=`, `?object_type=`, `?object_id=` and, with `?with_checks=true`,
the warnings for every row. `PATCH` accepts only `note` and `planned_for`.
`map/` lists, per target, the open changes you may see (count, tasks, next
date, up to three samples).

## GraphQL

```graphql
{
  planning_planned_change_list(filters: {state: {exact: "approved"}}) {
    id kind state planned_for note
    object_type { app_label model }
    object_id
    payload
    task { id title }
    approved_by { username }
  }
}
```

Only changes whose task and target you may view are returned; hidden related
objects are `null`.

## Audit trail

- Planning, approving, revoking, cancelling and applying are change-logged on
  the planned change itself (who, when, request ID).
- Applying writes **one ObjectChange on the target** under the applying
  user; its request ID is stored on the change (`request_id`), so the two can
  be joined.
- A **journal entry** is added to the task for each step (approved, revoked,
  cancelled, failed, applied). The task's entry for an applied change says
  only "Planned change #11 applied." and does not name the target, so
  someone who can read the task's journal learns nothing about an object they
  may not view.
- A journal entry is added to the **target** when a change is applied:
  "Applied planned change #11: field: from → to". It names the change
  number, **not the task**, so someone who can read the object's journal
  learns nothing about a task they may not view.
- Related objects in a payload (for example a site, a tenant or a tag) must
  be given by **numeric ID** ("Give related objects by their numeric ID."),
  and each must be visible to you. An object you may not view gets NetBox's
  own "Related object not found" message, the same as a missing one, so a
  plan cannot be used to find out which objects exist. The same applies to
  objects set through object and multi-object **custom fields**.
- The change's diff names related objects **per viewer**: someone who may not
  view a related object sees "Restricted object" on the change page, the
  apply page, REST (`display_diff`, `preview`), GraphQL and the target's
  journal entry.
- Approving, revoking, applying or cancelling a change you may not view
  answers 404 (REST and web), like a change that does not exist.

## For other plugins

After a change is applied (and committed) the signal
`netbox_planning.signals.planned_change_applied` is sent with `change` and
`user`; see [integration](integration.md#signals).
