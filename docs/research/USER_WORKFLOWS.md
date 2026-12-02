# Danbyte Planning & Calendar: user workflows

Status: research. These are end-to-end workflows as Danbyte implements them,
each with the steps, the request it sends, the permission it needs, and its
edge cases. The NetBox-native equivalent of each workflow is in
[FEATURE_PARITY_MATRIX.md](FEATURE_PARITY_MATRIX.md).

Each workflow carries a marker for how its behaviour was established:

- **[live]**: observed in the sandbox on 2026-12-02. See
  [LIVE_SANDBOX_ANALYSIS.md](LIVE_SANDBOX_ANALYSIS.md).
- **[source]**: read from `danbyte@0e091eb6` (v0.20.0) only, not exercised
  live.

Paths are relative to the Danbyte repo. FE = `frontend/src/`.

---

## W1. Create a board **[live: dialog] [source: create]**

1. *Planning → + New board*. The dialog asks for Name (required,
   placeholder "DC migration"), Description and Tags. On create it adds the
   note "New boards start with Backlog, To do, In progress and Done…".
   Source: `FE/components/planning/board-dialog.tsx`.
2. The slug is derived from the name on the client, on create only. The
   request is `POST /api/planning/boards/ {name, slug, description, tag_ids}`.
3. The server seeds the board's columns
   (`planning/viewsets.py:72-98`, `planning/models.py:64-69,426-436`):
   - If the tenant has any statuses flagged `is_default`, they are copied to
     the new board, de-duplicated by lower-cased name (the lightest weight
     wins), and the copies are not themselves flagged default.
   - Otherwise the board gets the four built-in columns: Backlog/backlog,
     To do/unstarted, In progress/started and Done/completed, with weights
     100–400.
4. **Permission:** `board:add`. A duplicate slug within the tenant returns
   400.

## W2. Capture work quickly (quick-add) **[live]**

1. Click `+` in a column header, or the dashed "+ Add task" row. An inline
   input appears, with placeholder "Task title - Enter to add".
2. Enter sends `POST /api/planning/tasks/ {board, status=<this column>, title, weight=max+100}`.
   Esc cancels. An empty input with Enter does nothing.
3. **Permission:** `task:add`.
4. **Default status for the other create paths** (`FE/components/planning/use-create-task.ts:197-206`):
   the board's leftmost column whose group is not completed or cancelled.
   The server always requires `status`.

## W3. Create a task with details (dialog) **[source]**

The entry points are *+ Add task* on the calendar and *Add task* on an
object's **Tasks** tab (`FE/components/planning/add-task.tsx`).

1. The fields are Title (required, autofocus), Board (defaults to the first
   board, or the calendar's board filter), Due date (the calendar's default
   is the day you were viewing) and Assignees.
2. Opened from an object page, the new task is linked to that object, which
   needs `tasklink:add`.
3. A toast "Created <title>" appears, with an *Open* action.

## W4. Move work across the board (drag and drop) **[live]**

1. Drag a card more than 6 px; a rotated overlay follows the pointer. Drop
   it on another column.
2. `PATCH /api/planning/tasks/{id}/ {status, weight=max(target)+100}`.
3. On failure the card returns to its column and an error toast appears.
   Dropping on the same column does nothing.
4. **Limitation:** cards can't be reordered within a column.
5. **Permission:** `task:change` (or `task:add`, used for the UI gate).

## W5. Triage a task in the drawer **[live]**

1. Click a card. The right-hand sheet opens and the URL gains `?task=<id>`.
2. Each property saves on change, with an optimistic cache update and a
   PATCH:
   - **Status:** one of the board's columns.
   - **Priority:** urgent, high, medium, low or none.
   - **Assignees:** a popover with search and a "Me" shortcut. *TEAM* is a
     single-select of groups with member counts; *PEOPLE* is a multi-select
     of tenant members, with emails hidden unless the viewer has
     `user:view`.
   - **Milestone:** one of the board's milestones, or none.
   - **Start and Due:** a date, plus an optional time; clearing the date
     clears the time.
   - **Title:** edited in place. Enter commits, Esc reverts, and a blank
     title reverts.
   - **Description:** Markdown; it saves when the editor loses focus.
3. Server validation (`planning/serializers.py:213-243`):
   - "Status belongs to a different board."
   - "Milestone belongs to a different board."
   - "Due date is before the start date."
   - "A time needs its date."
4. Side effects (`planning/viewsets.py:313-328`): newly added assignees get
   an **assigned** notification. A newly set or changed team gets a
   **queued** notification.
5. *Open* expands the sheet to the full page at
   `/planning/<board>/tasks/<id>`.

## W6. Link infrastructure to a task **[live: dialog] [source: submit]**

1. *+ Link object* asks for an Object type (about 30 registered types), then
   offers a multi-select picker that excludes objects already linked.
2. The UI sends one `POST /api/planning/links/ {task, object_type, object_id}`
   per object, four at a time, then shows the toast "Linked N objects".
3. Server rules (`planning/viewsets.py:331-367`):
   - The user must be able to **view** the target ("You can't link an
     object you can't view.").
   - The type must be registered ("Unknown object type.").
   - A duplicate link returns 400.
   - A link can't be pointed at a different object ("Links cannot be
     retargeted; delete and re-add.").
4. Device links render as a card with the faceplate. Other types render as
   a labelled row with a deep link.

## W7. Plan a change against a linked object **[live: entry] [source: rest]**

This is Danbyte's change-staging workflow and the most valuable thing to
port (`planning/planned_changes.py`, `planning/diffing.py`,
`FE/lib/save-object.ts`, `FE/components/planning/plan-*.tsx`).

1. **Entry points:**
   - The task drawer: a linked object's *Plan* button, or for a device
     *Plan a change* / *Plan a new interface*.
   - The object's own page: *More ▸ Plan a change* opens the popover "Which
     task is this for?" (task search). Its *New task* option creates the
     task, links the object and carries on.
2. The UI opens the object's **normal edit or create form** with
   `?plan=<taskId>&planBoard=<boardId>`. A banner reads "Planning a change
   for «task». Saving records what you changed on the task. Nothing is
   written to this object now…".
3. **Save** sends
   `POST /api/planning/planned-changes/ {task, kind: update|create, object_type, object_id?, payload}`.
   The server:
   - validates the payload through the target model's **own API
     serializer**: partial for an update, full for a create;
   - strips write-only secret fields;
   - keeps only the keys that differ, plus their `before` values and a
     display diff;
   - auto-links the object to the task.

   Errors include "Nothing changed - no plan was recorded." and "You can't
   plan a change on an object you can't view.".
4. The toast "Change planned - nothing written yet" appears, and the UI
   returns to the board with the task drawer open.
5. **Visibility:**
   - an "N planned" pill on the object's page header;
   - a marker icon in about 40 list tables, from one
     `GET /planned-changes/map/`;
   - the edit form marks the pending fields;
   - the rack elevation draws a dashed ghost of a planned move.
6. **Permission:** viewing the target is enough to plan. Several plans per
   object are allowed.

## W8. Apply or cancel a planned change **[live: Apply request] [source: rest]**

1. *Apply* (or *Create now* for a create) sends
   `POST /planned-changes/{id}/apply/ {}`. **Live, it was sent at once, with
   no confirmation step.**
2. The server (`planning/planned_changes.py:355-375`) checks the following,
   in this order:
   - the change is still `planned`;
   - the user has **change** permission on the target (**add** for a
     create);
   - the target still exists;
   - **staleness**: if any key's live value differs from `before`, it
     returns **409**
     `{detail, stale:true, stale_fields, current_display}`.

   It then writes through the target's serializer inside one transaction,
   and re-checks permission scope after the write.
3. On a 409 the UI shows a dialog listing "FIELD now X → planned Y", with
   the buttons *Leave it alone* and *Overwrite and apply*. The second
   resends with `{force:true}`.
4. On success: the state becomes `applied`, with `applied_by` and
   `applied_at` set; a change-log row is written; and a **journal note** on
   the target reads "Applied planned change from task «T»: Label: from →
   to".
5. *Cancel* sets the state to `cancelled` and writes nothing to the target.
   Applied and cancelled rows can't be edited or deleted.

## W9. Use milestones **[live: dialog + picker] [source: edit]**

1. *Milestones* opens a dialog. *Add milestone* creates "Milestone N+1"
   with weight max+100. The colour, name, due date and weight save in
   place.
2. A task picks a milestone in its drawer. The calendar shows milestones on
   their due date, and you can drag them there to change the date
   (`milestone:change`).
3. Deleting a milestone keeps its tasks; their milestone is cleared.

## W10. Manage columns **[live: rail] [source: catalog]**

1. On the board, *Add column* sends
   `POST /statuses/ {board, name, semantic_group:"unstarted", weight=max+100}`.
   The trash icon deletes an **empty** column only ("This status still has
   tasks - move them first.").
2. `/statuses?tab=tasks` (`FE/components/planning/task-status-manager.tsx`)
   lists statuses **grouped by name across boards**. Editing one patches
   every board that has it. "Done" sets the group to `completed`, which
   mutes reminders. "Default" makes the column a template for new boards.

## W11. Plan the schedule in the calendar **[live: month] [source: week/day, drag]**

1. `/planning/calendar` has Month, Week and Day views. It keeps
   `view, month, day, board` in the URL, and anchors "today" in the user's
   timezone.
2. **Sources:**
   - dated tasks, as bars spanning start → due;
   - milestones;
   - open planned changes, on their effective date (`planned_for`, falling
     back to the task's due date);
   - maintenance and outage events.

   The board filter does **not** apply to events.
3. Dragging a task bar moves both of its dates by the same number of days
   and leaves times alone. The toast reads "Rescheduled “T” to <date>".
4. Clicking a day opens the Day view. In Week and Day views, timed items sit
   on an hour grid, with a red line for the current time.
5. **Permission:** `task:view`. The request range is limited to 800 days.

## W12. Subscribe to the calendar (iCal) **[source]**

1. `GET /api/planning/calendar.ics?token=<API token>&days=60[&board=]`.
   `days` is clamped to 7..366, and the window starts 7 days before today.
2. Tasks and milestones become all-day events. Events use UTC times. UIDs
   follow the pattern `task-<id>@danbyte`.
3. **Gaps:** there is no DTSTAMP and no task times.

## W13. Record and track maintenance or an outage **[source]**

Files: `monitoring/maintenance_api.py` and
`FE/components/monitoring/maintenance-event-form.tsx`.

1. *Maintenance → Add event* opens a form with these fields:
   - Kind: maintenance or outage.
   - Status: from the statuses catalog. The default is *Tentative*. Each
     status carries the flags `suppresses_alerts` and `is_closed`.
   - Name and Description.
   - Starts, then Ends (required for maintenance) or ETR (outages only).
   - Provider and its reference.
2. **Impacts:** each impact names an object (of any type) and a level: no
   impact, reduced redundancy, degraded or outage. You need view permission
   on each object.
3. Starting from a device, power or cooling page fills in the affected
   objects.
4. If the status suppresses alerts, the event owns a monitoring **Silence**
   for the impacted devices.
5. **Ingest:** `POST /maintenance-events/ingest/` creates or updates an
   event keyed on provider and `external_ref`. It is used by a provider-mail
   parser (`contrib/provider-notices/ingest_mail.py`).
6. Object pages show the panel "Planned maintenance & outages".

## W14. Work from the object's side **[source]**

1. Every object detail page gets:
   - a **Tasks** tab with Open/All, *Add task*, and a task table;
   - an **overdue warning**, shown only to the assignee or members of the
     task's team, and time-aware;
   - an "N planned" pill;
   - *Plan a change* in the More menu.
2. *Dismiss* on an overdue row sends `POST /tasks/{id}/dismiss-overdue/`.
   The dismissal lasts until the task's due date or time changes, and only
   the task's own people may dismiss it.

## W15. Stay informed **[source]**

| Trigger | Who is told | Channel |
|---|---|---|
| Assignee added | New assignees, minus the person who acted | bell + email |
| Team set or changed | Group members not already assigned | bell + email |
| Comment on a task | Assignees, creator and earlier commenters, minus anyone @mentioned | bell + email |
| `@username` in a comment | Mentioned tenant users | bell + email |
| Daily at 06:45 | Each user with open work that is overdue or due within 7 days | email digest "Your work: N overdue, N due today, N due this week" |

Each kind of email can be switched off per user. The bell notification is
always created. The "My tasks" dashboard widget lists the user's open tasks,
sorted by due date and then priority.
