# Danbyte Planning & Calendar: live sandbox analysis

Status: research. This page shows how Danbyte's Planning and Calendar features
behave in a live instance. It is the behavioural reference for the planned
`netbox-planning` plugin. It changes no Danbyte code.

## 1. Provenance

| Item | Value |
|---|---|
| Live instance | Shared Danbyte demonstration sandbox (`db.danbyte.net`), one temporary demo account (identifier not recorded) |
| Inspection date | 2026-12-02 (sandbox "today" = Wed 2026-12-02, UTC) |
| Method | Headless Chromium driven by Playwright 1.66 (scripted, not interactive) |
| Danbyte source used for cross-reference | `danbyte@0e091eb6` (tag `v0.20.0`, branch `main`, clean tree) |
| NetBox source used for the port mapping | `netbox@1f632698` (`main`, 34 commits after `v4.7.6`); target tag `v4.7.6` |
| Screenshots | [`references/screenshots/`](references/screenshots/) (38 PNG, 1440×900). Account names, avatars and e-mail addresses are masked with grey `[user]` boxes. |

Credentials, cookies, session tokens and raw network captures are **not**
stored in this repository. The browser session file and the API capture logs
were kept in a temporary scratch directory outside the repo. The session file
was deleted when inspection stopped.

### 1.1 Safety measures (non-destructive inspection)

The sandbox is shared, so the harness sent **every** non-GET request (POST,
PUT, PATCH, DELETE) to it to `route.abort()`. The login POST was the only
exception. The harness logged each blocked request's method, path and
redacted body. UI interactions that write (drag-and-drop, quick-add, Apply)
could therefore be exercised to see the request they send. No record in the
sandbox was created, changed or deleted.

Blocked writes observed (these are the real request contracts):

| UI action | Request the UI tried to send |
|---|---|
| Drag card from *Backlog* to *To do* | `PATCH /api/planning/tasks/{id}/` `{"status": "<to-do status id>", "weight": 200}` |
| Quick-add "Inspection probe" in Backlog + Enter | `POST /api/planning/tasks/` `{"board": "<id>", "status": "<backlog id>", "title": "…", "weight": 200}` |
| *Apply* on an open planned change | `POST /api/planning/planned-changes/{id}/apply/` `{}` (sent immediately, **no confirmation dialog**) |

When the PATCH failed, the card snapped back to its original column and a
toast read "Failed to fetch" ([16-card-drop-result](references/screenshots/16-card-drop-result.png)).
In other words, the move is not optimistic, or it rolls back on error.

### 1.2 Coverage and limits

Inspection was **stopped by the user part-way**, before the calendar and
maintenance interaction pass, and no further logins were made. So:

| Area | Verified live | Source only (not verified live) |
|---|---|---|
| Board list | ✅ layout, columns, filter, actions | bulk delete, tag facet, empty state |
| Kanban board | ✅ columns, cards, quick-add, drag, add-column, delete-column affordance, assignee strip, milestones dialog, board edit dialog | intra-column order (source: not supported), filtered-count `N of M` |
| Task drawer / task page | ✅ all property editors, link object, plan menu, planned-change panel, comments header | delete task, @mention autocomplete, description markdown editor details |
| Planned changes | ✅ panel rendering, Apply request | plan-mode banner on edit forms, 409 stale dialog, cancel, create-kind changes |
| Calendar | ✅ default month view (screenshot + API payload) | week/day views, timezone badge behaviour, drag-to-reschedule, chips, event tooltips |
| Maintenance | ❌ | everything (list, form, impacts, silence) |
| Task statuses catalog (`/statuses?tab=tasks`) | ❌ | everything |
| Dark theme, mobile viewport | ❌ | theme tokens only (source) |
| Notifications, iCal, reminders | ❌ (no UI path exercised) | everything |

Anything in the "source only" column comes from reading `danbyte@0e091eb6`
and is marked **(source)** in the companion documents.

## 2. Navigation and page frame

- **Sidebar group "WORK"** under *Organization* has three entries:
  *Planning* (`/planning`), *Calendar* (`/planning/calendar`) and
  *Maintenance* (`/maintenance`)
  ([01](references/screenshots/01-planning-index.png)). Source:
  `danbyte@0e091eb6:frontend/src/components/app-sidebar.tsx:406-427`. Each
  entry appears only when the user can view `board`, `task` or
  `maintenanceevent` respectively.
- **Top bar:** global search (⌘K), docs link (opens `/docs/features/planning/`),
  notifications bell, bookmark-this-page, theme toggle ("Switch to dark mode").
- **Breadcrumbs:** "‹ Boards › NOC" on a board and "‹ NOC › <task title>" on
  a task page.
- The sidebar collapses to an icon rail
  ([03](references/screenshots/03-board-sidebar-collapsed.png)).

## 3. Board list: `/planning`

Screenshot: [01-planning-index](references/screenshots/01-planning-index.png).

- **Header:** "Planning" with a count badge (2). On the right are an outline
  *Calendar* button and a primary *+ New board* button.
- **Toolbar:** a client-side *Filter…* box, a *Download* menu (table export)
  and a *Columns* menu (column chooser and saved preferences).
- **Table columns:**
  - a row checkbox for selection
  - **Board**: links to the board; sortable
  - **Description**
  - **Tags**: "-" when empty
  - **Tasks**: count; sortable
  - **Updated**: relative time, e.g. "15m ago"
  - row actions *Edit* (pencil) and *Delete* (trash)
- **Footer:** "2 rows" and a *Rows* page-size selector (25).
- **Sandbox data:** *NOC* ("Network Operations — changes, incidents and
  planned work.", 6 tasks) and *Service Desk* ("Requests and onboarding from
  the wider team.", 3 tasks).
- **API on load:** `GET /api/planning/boards/` returns
  `{id, name, slug, description, task_count, tags, created_at, updated_at}`.

The **Edit board** dialog ([05](references/screenshots/05-board-edit-dialog.png))
has Name, Description, Tags ("Add tags…") and the buttons Cancel and Save.

## 4. Kanban board: `/planning/<boardId>`

Screenshots: [02](references/screenshots/02-board-kanban.png),
[02b full](references/screenshots/02b-board-kanban-full.png).

### 4.1 Header

- **Left:** "‹ Boards › **NOC**", then:
  - a pencil that edits the board
  - a task-count badge ("6"; it reads "6 of 6" when a filter is active)
  - an **assignee filter strip** with one avatar per assignee (the user's
    initials). Its tooltip reads "<username>, 6 tasks", and clicking it filters the board on
    the client.
- **Right:**
  - a ghost *Calendar* button, which opens `/planning/calendar?board=<id>`
  - a *Milestones* button with a flag icon, which opens the milestone dialog

### 4.2 Columns

- **Column order and data:** columns are the board's statuses, ordered by
  weight. The sandbox board has *Backlog* (grey `#a1a1aa`), *To do* (blue
  `#3b82f6`), *In progress* (amber `#f59e0b`) and *Done* (green `#10b981`).
  These are the four seeded defaults, with weights 100/200/300/400 and none
  flagged as the template for new boards.
- **Column header:** a coloured status pill, a count, a `+` that opens
  quick-add, and a trash icon on hover with the tooltip "Delete column (must
  be empty)" ([14](references/screenshots/14-delete-column-tooltip.png)).
- **Column footer:** a dashed "+ Add task" row.
- **After the last column:** a dashed "Add column" rail with the link
  "Manage columns (rename, color, Done)…", which goes to `/statuses?tab=tasks`
  ([13](references/screenshots/13-add-column.png)).
- **Quick-add** ([07](references/screenshots/07-task-create-dialog.png)) is an
  **inline input** at the top of the column, with placeholder
  "Task title - Enter to add". It is *not* a modal. Enter sends the POST
  shown in §1.1, and pressing Enter on an empty input does nothing
  ([35](references/screenshots/35-quick-add-empty.png)).

### 4.3 Cards

Each card shows the following, top to bottom:

1. A priority badge, if the task has a priority:
   - Low: chevron-down, grey
   - Medium: minus, sky
   - High: chevron-up, amber
   - Urgent: double chevron, red
2. The assignee avatar and username, top right.
3. The title.
4. Object chips, e.g. a device icon with "cph-dist01". Each chip links to the
   object, and a card shows at most 3 of them.
5. A divider.
6. The schedule line, with a calendar icon:
   - "Due 2026-12-13" when the due date is more than 7 days away; muted
   - "Due in 4 days · 2026-12-06"; muted
   - "Due tomorrow · 2026-12-03"; amber
   - "1 day overdue · 2026-12-01" or "4 days overdue · 2026-11-28"; red
7. The milestone (flag icon and name, e.g. "Rack A cutover complete") and a
   description indicator icon.

Hover gives a primary-tinted border
([12](references/screenshots/12-card-hover.png)). Right-clicking does **not**
open a context menu ([11](references/screenshots/11-card-contextmenu.png)).

A card in the *Done* column that is past its due date **still shows red
"4 days overdue"**. The card label does not check semantic group. Server-side
overdue logic does exclude closed tasks
(`danbyte@0e091eb6:planning/viewsets.py:155,180-187`).

### 4.4 Drag and drop

- Cards drag between columns. They use dnd-kit with `aria-roledescription=
  "draggable"`, a 6 px activation threshold, and a rotated overlay while
  dragging ([15](references/screenshots/15-card-dragging.png)).
- A drop sends one `PATCH {status, weight}`. The new weight is the highest
  weight in the target column plus 100, so a dropped card always goes to the
  bottom of the column.
- The source confirms cards cannot be reordered within a column
  (`danbyte@0e091eb6:frontend/src/components/planning/board-canvas.tsx`).

### 4.5 Milestones dialog

[06](references/screenshots/06-board-milestones.png). The modal is titled
"Milestones". Each row holds a colour, a name, a due date, a weight, a task
count and a delete button (source). Its footnote reads "Deleting a milestone
keeps its tasks — they simply lose the milestone. Lower weights sort first."
The buttons are *Add milestone* and *Close*. The sandbox data has *Rack A
cutover complete* (purple `#8a3ffc`, due 2026-12-07) and *Q3 capacity audit*
(due 2026-12-22).

## 5. Task drawer and task page

### 5.1 Drawer: `?task=<id>` on the board

Screenshots: [17](references/screenshots/17-task-detail.png),
[18 full](references/screenshots/18-task-drawer-full.png).

Clicking a card opens a **right-hand sheet** over a blurred board.

- **Top bar:** board name ("NOC"), *Open* (expand icon, goes to the full
  task page) and *Close*.
- **Title:** large, editable in place. A `⋯` menu holds *Delete task*.
- **Property table** (label | value; each value is clickable and saves
  immediately):

| Property | Editor observed | Screenshot |
|---|---|---|
| Status | dropdown of the board's columns (Backlog, To do, In progress, Done) as coloured pills | [21](references/screenshots/21-field-status.png) |
| Priority | dropdown: Urgent, High, Medium, Low, None | [22](references/screenshots/22-field-priority.png) |
| Assignees | popover: "Search users…", **TEAM** section (Administrator 0, Operator 0, Read-only 0: groups with member counts, single-select) and **PEOPLE** section (the instance's user accounts, shown by display name: multi-select checkboxes) | [23](references/screenshots/23-field-assignees.png) |
| Milestone | dropdown: "No milestone", then each milestone with its due date | [24](references/screenshots/24-field-milestone.png) |
| Start | date picker (Mon-first month grid, *Today*, *Clear*) + "+ time" | [25](references/screenshots/25-field-due-date.png), [26](references/screenshots/26-field-start-time.png) |
| Due | date picker + time (22:00 shown) | [25](references/screenshots/25-field-due-date.png) |
| Schedule | read-only computed label ("Due tomorrow · 2026-12-03", amber) | |

- **Description:** rendered Markdown. Clicking it opens the editor
  ([27](references/screenshots/27-description-edit.png)).
- **LINKED OBJECTS (n):**
  - *+ Link object* opens an "Object type" picker with about 30 types
    (Application flows … Devices, Interfaces, IP addresses, Prefixes,
    Providers …) and then a picker for objects of that type
    ([28](references/screenshots/28-link-object-dialog.png),
    [29](references/screenshots/29-link-object-types.png)).
  - Links are grouped by type ("Devices 1").
  - A device link renders as a **rich card**: name, status pill (*Active*),
    role pill (*Distribution switch*), device type, a **front/rear faceplate
    image toggle**, the primary IP and the site.
  - A *Plan* button opens a menu with *Plan a change* and *Plan a new
    interface* (devices only) ([30](references/screenshots/30-plan-change.png)).
- **PLANNED CHANGES (n OPEN):** grouped by target. Each change shows the
  field with the old value struck through and an arrow to the new one
  ("Rack unit ~~36~~ → 32"), plus the effective date (2026-12-03). The
  buttons are *Apply* and *Cancel*.
- **COMMENTS:** the journal panel, with an *Info* kind selector and *Add
  note*. The empty state reads "No journal notes yet."

### 5.2 Full task page: `/planning/<boardId>/tasks/<taskId>`

[32b](references/screenshots/32b-task-page-full.png). The page shows the same
content, centred. Properties appear as a horizontal strip of label-over-value
items: STATUS, PRIORITY, ASSIGNEES, MILESTONE, START, DUE, then the schedule
text. The device faceplate renders larger. The page has no tabs.

## 6. Calendar: `/planning/calendar` (default month view only)

Screenshot: [20-calendar-default](references/screenshots/20-calendar-default.png).
API: `GET /api/planning/calendar/?start=2026-11-30&end=2027-01-10`.

- **Header:**
  - "‹ Boards › Calendar"
  - counters "8 scheduled", "2 planned", a flag "2" and a wrench "5"
  - an "All boards" select
  - a primary *+ Add task* button
- **Toolbar:**
  - ‹ › arrows, the label "December 2026" and *Today*
  - segmented *Month* / *Week* / *Day*
  - a timezone badge "UTC"
- **Grid:**
  - **Layout:** Monday-first, 6×7. Each week's first cell carries an ISO
    week number (W49…W1). Today shows as a filled circle (2), and
    out-of-month days are muted.
  - **Tasks** render as **multi-day bars** tinted with their status colour.
    One example is "Cutover core switch cph-dist01", which spans Mon 30 Nov
    to Thu 3 Dec.
  - **Milestones** render as a flag plus a coloured pill, e.g. "Rack A
    cutover comp…" on 7 Dec and "Q3 capacity audit" on 22 Dec.
  - **Maintenance** renders as an amber wrench line ("Carrier fibre
    splice…", "Provider maintenance…", "Scheduled reboot — O…").
  - **Outages** render as a red bolt line ("Packet loss — ESB ups…").
  - **Planned changes** render as a calendar-clock line plus the field
    labels ("Rack unit", "Status").
- **Payload counts:** tasks 8, milestones 2, changes 2, events 5. Sample
  entries, with ids elided:

```json
{"tasks":[{"title":"Cutover core switch cph-dist01","status_name":"In progress","status_color":"#f59e0b",
  "semantic_group":"started","priority":"high","start_date":"2026-11-30","start_time":null,
  "due_date":"2026-12-03","due_time":"22:00","milestone":"…","assignees":["<username>"]}],
 "milestones":[{"name":"Rack A cutover complete","color":"#8a3ffc","due_date":"2026-12-07"}],
 "changes":[{"task_title":"Cutover core switch cph-dist01","kind":"update","object_type":"api.device",
  "fields":["Rack unit"],"effective_date":"2026-12-03"}],
 "events":[{"kind":"maintenance","status_name":"Confirmed","status_color":"#f59e0b",
  "name":"Provider maintenance — AAR access","provider_name":"GlobalConnect",
  "starts_at":"2026-12-10T01:00:00+00:00","ends_at":"2026-12-10T04:00:00+00:00","etr":null,
  "is_open":true,"impact_count":1}]}
```

The fetch window runs from the first to the last cell of the 6×7 grid
(30 Nov to 10 Jan), not just the calendar month.

## 7. Observed API surface (GET only)

These endpoints were called during normal use. Pagination is
`{count, next, previous, results}`.

| Endpoint | Used by | Response keys |
|---|---|---|
| `/api/planning/boards/` , `/boards/{id}/` | list, board header | `id,name,slug,description,task_count,tags,created_at,updated_at` |
| `/api/planning/statuses/?board=&page_size=100` | columns | `id,board,name,semantic_group,color,weight,is_default,created_at,updated_at` |
| `/api/planning/tasks/?board=&page_size=500` | cards (500-task cap) | `id,board,board_name,status,status_name,status_color,status_group,title,description,priority,assignees,assignee_detail,assigned_group,assigned_group_name,labels,label_detail,milestone,milestone_name,milestone_due,start_date,start_time,due_date,due_time,weight,links,planned_changes,created_by,created_at,updated_at` |
| `/api/planning/milestones/?board=` | dialog, picker | `id,board,name,due_date,color,weight,task_count,created_at,updated_at` |
| `/api/planning/assignable-users/` | assignee picker | `results[{id,username,display_name,email}]` |
| `/api/planning/assignable-groups/` | team picker | `results[{id,name,member_count}]` |
| `/api/planning/calendar/?start=&end=` | calendar | `start,end,tasks,milestones,changes,events` |
| `/api/journal/?object_type=planning.task&object_id=` | comments | journal rows |
| `/api/customization/object-labels/?model=device&ids=` | link chips | `id,label,route` |
| `/api/customization/meta/` | link-type list | `models,reference_models` |
| `/api/devices/{id}/` | device link card | full device |

A task's embedded `planned_changes[]` row, as observed:
`{kind:"update", object_type:"api.device", payload:{"position":32}, before:{"position":36},
display:[{field:"position", label:"Rack unit", from:36, to:32}], planned_for:"2026-12-03",
effective_date:"2026-12-03", state:"planned", stale:false, applied_at:null, …}`.
This confirms that a planned change stores only the changed keys, along with
their value at the time it was planned (`before`).

## 8. Behaviours worth keeping, and quirks to fix in the port

Keep:

- Quick-add is inline and keyboard-first.
- Property editors save each field immediately.
- Cards carry object chips and a coloured schedule label.
- The device link card shows the faceplate.
- Planned changes render as field-level `from → to` diffs.
- The calendar merges tasks, milestones, changes and maintenance into one
  view, with ISO week numbers.

Fix or decide (all observed live unless marked):

1. **Apply runs immediately, with no confirmation.** The NetBox port should
   confirm through the standard NetBox confirmation pattern.
2. **The overdue label shows on tasks that are already Done.** The card
   label should respect `semantic_group`.
3. **Cards can't be reordered within a column, and a dropped card always goes
   to the bottom** (source).
4. **The team picker lists every group in the deployment** (Administrator,
   Operator, Read-only), not just groups for the tenant (source:
   `planning/viewsets.py:629-653`).
5. **The board loads at most 500 tasks** (`page_size=500` observed).
6. **The Done column flag and the default-template flag are managed on a
   separate catalog page**, not on the board.
7. **The iCal export has no DTSTAMP and drops task times** (source,
   `planning/ical.py`).
