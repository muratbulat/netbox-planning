# UI and UX specification

Status: design, for review before implementation. Target NetBox v4.7.6.

The UI follows NetBox's own patterns. Screenshots of the built plugin are in
[`docs/images/`](../images/).

## 1. Principles

1. **NetBox first.** Lists, detail pages, edit forms, delete confirmations,
   bulk actions, tabs, journal and change log are NetBox generic views.
   Custom UI exists only where NetBox has no equivalent: the kanban board,
   the task drawer, inline editors and the calendar.
2. **Progressive enhancement.** Every action available by drag or inline
   editing is also available through a normal form, so the plugin works
   with JS disabled (except the calendar grid, which falls back to a list).
3. **Keyboard and screen reader access.** Cards are focusable buttons;
   moves are possible through a "Move to…" menu; FullCalendar's
   keyboard navigation is enabled; colour is never the only signal.
4. **Permissions decide visibility.** Templates hide controls the user
   cannot use (`perms` / `{% if request.user|can_change:obj %}`); the server
   re-checks every write.
5. **Confirmation for consequential actions.** Deleting, approving and
   applying go through confirmation views.

## 2. Navigation

`PluginMenu` *Planning* (icon `mdi-calendar-check`), as implemented after
M5 (`navigation.py`):

| Group | Item | URL | Permission | Buttons |
|---|---|---|---|---|
| Work | My work | `/plugins/planning/my-work/` | authenticated (personal page) | |
| Work | Tasks | `/plugins/planning/tasks/` | `view_task` | Add, Import |
| Work | Calendar | `/plugins/planning/calendar/` | `view_task` | |
| Work | Kanban | `/plugins/planning/kanban/` (last board if still visible, the only board, or a chooser) | `view_board` + `view_task` | |
| Work | Boards | `/plugins/planning/boards/` | `view_board` | Add, Import |
| Work | Milestones | `/plugins/planning/milestones/` | `view_milestone` | Add, Import |
| Work | Planned changes | `/plugins/planning/planned-changes/` | `view_plannedchange` | none (plan from an object page) |
| Maintenance | Maintenance Windows | `/plugins/planning/maintenance-windows/` | `view_maintenancewindow` | Add, Import |
| Maintenance | Impacts | `/plugins/planning/maintenance-impacts/` | `view_maintenanceimpact` | Add |
| Configuration | Statuses | `/plugins/planning/statuses/` | `view_taskstatus` | Add, Import |
| Configuration | Linked Objects | `/plugins/planning/task-objects/` | `view_taskobject` | Add |
| Configuration | References | `/plugins/planning/task-references/` | `view_taskreference` | Add, Import |
| Configuration | Calendar feeds | `/plugins/planning/feed-tokens/` | authenticated (own tokens) | Add |

*My work* replaces the planned *My tasks* filtered-list entry.

### 2.1 My work (`/plugins/planning/my-work/`, M5)

- Scope tabs `?scope=mine|assigned|team` (*My work* = assigned to me or
  queued on my team with nobody assigned; *Assigned to me*; *My teams* =
  every open task of my groups). Unknown scope → `mine`.
- Five buckets in the viewer's calendar time zone: *Overdue*, *Due today*,
  *Due soon* (next `reminder_lookahead_days` days), *Later*, *No due date*;
  each with its total, the first 50 rows and *Show N more in the task list*
  (the task list filtered by scope, `is_open=true` and the bucket's date
  filters).
- Row: title (opens the M3 task drawer; `?task=<pk>` deep link), board
  (only if `board_visible`), status badge (only if `status_visible`),
  priority, schedule label, team/assignees per the card rules (4.3).
- Empty state "You have no assigned tasks."; without `view_task` the
  empty state without any task query.
- Links: Calendar (with `view_task`), Calendar feeds, notification
  preferences (`/user/preferences/`).

### 2.2 Calendar feeds (`/plugins/planning/feed-tokens/`, M5)

- List: name, key prefix, boards ("All boards", the visible chosen boards
  plus "+N no longer visible", or "No visible boards (the feed is empty)"), include, days, expires, last used,
  created, disabled marker, *Revoke* with a confirmation dialog.
- *Add a feed* form: name, board scope (*All boards I can see* / *Only
  these boards* + chosen boards, at least one), include, days ahead
  (7–366), expires; superusers get a warning that an all-boards feed shows
  everything. At the limit (20) the form is replaced by a
  message.
- Result page (the POST response, `no-store`, `no-referrer`): the feed URL
  in a read-only input with *Copy*, a "shown only once" warning and how to
  subscribe. The calendar page has a *Subscribe* link to the list.

## 3. Board list

Generic `ObjectListView`. Columns: Name (link to kanban), Tenant,
Description, Tasks, Open tasks, Tags, Last updated; default ordering by
name. Filters: q, tenant, tag, owner. Empty state: NetBox's standard empty
table.

Board edit form: Name, Slug (auto), Tenant, Description, Owner, Tags,
Comments, custom fields. On create, a help text explains seeded columns:
"New boards start with your default columns (Backlog, To do, In progress
and Done unless configured otherwise)."

## 4. Kanban board (`/plugins/planning/boards/<pk>/`)

The board's `ObjectView` with tabs **Board** (default), **Tasks** (table),
**Statuses**, **Milestones**, **Journal**, **Changelog**.

> **As implemented in M3.** The Kanban view is a *Kanban* tab on the board
> (`register_model_view` + `ViewTab`, URL `boards/<pk>/kanban/`) and a
> *Kanban* button on the board page. The M1 board detail page and
> `Board.get_absolute_url()` are unchanged; this deviates from the intent
> above that the board page itself is the Kanban view. There is no
> navigation-menu entry, because it would have to pick a board.
>
> - The drawer is a native modal `<dialog>` (focus trap, Escape cancels,
>   confirmation when there are unsaved changes), opened by a card title or
>   `?task=<id>`. Edit controls appear only for fields the user may change.
>   Journal comments are not in the drawer; the *Open full page* link leads to them.
> - Filters (search, state, assigned to me, unassigned, assignee, team, priority, status, milestone, tag; assignee needs `users.view_user`, team `users.view_group`)
>   submit by GET reload; the state is in the URL.
> - Columns show `column_page_size` cards (plugin setting, default 100,
>   1–500) with *Show more*.
> - Keyboard and no-JavaScript alternative: the card *⋯* menu (*Move to
>   status*, *Move up*, *Move down*).
> - The task page has an *Open on board* link. Calendar task events open
>   the drawer (Ctrl, Cmd, Shift or a non-left button opens the task page); the calendar has a
>   *Board* button when exactly one board is visible, carrying the
>   assignee, team and status filters the user may use.
>
> User guide: [docs/kanban.md](../kanban.md).

### 4.1 Header

Breadcrumb *Boards › <name>*; NetBox object buttons (Bookmark, Subscribe,
Edit, Delete). Toolbar under the tabs, one row while the content column is
wide enough (container query on `.nbp-board`; it wraps on narrow screens):

- *Search tasks…* (`q`, submitted with Enter);
- *Filter* (Bootstrap dropdown, `data-bs-auto-close="outside"`): State,
  Priority, Status, Milestone, Tags, Assignees, Team (NetBox TomSelect
  widgets), Assigned to me, Unassigned, *Clear all* and *Apply*; a badge
  counts the panel filters in use;
- *My tasks*: link that toggles `mine=on` (the same parameter as the panel's
  *Assigned to me*; `aria-pressed`);
- *Display*: empty columns, completed/cancelled columns and card density,
  stored in the user's `UserConfig` (`plugins.netbox_planning.kanban`); never
  URL parameters;
- task count (`N`, or `N of M` when filtered);
- right: *Switch board*, *Calendar* (icon only on narrow content), *Add task*.

Active filters render as chips under the toolbar (`Label: value ×`, one per
value, readable names of visible values only) with *Clear all*. Filters are
GET parameters of one form: the page reloads, and the URL is shareable,
reloadable and part of the browser history.

### 4.2 Columns

- One column per status, ordered by weight then name; a header with the
  status colour dot, the name (`h2`), card count, and *+* (quick-add).
- Columns share the width (`flex: 1 1 0`, 15–30 rem) and the row scrolls
  sideways only when needed. On screens from 768 px the row takes the
  height left in the window, so each column body scrolls under a fixed
  header and footer; smaller screens scroll the page.
- Column body: cards ordered by weight. When a column has more than
  `column_page_size` cards, a "Show N more" button loads the rest.
- Footer: dashed "+ Add task" (quick-add).
- No column is reserved for management. The toolbar ends with a **⋮** menu
  (`dropdown-menu-end`): *Add column* with `add_taskstatus` (labelled name
  input, Enter creates with group *unstarted*, focus moves in when the menu
  opens) and *Manage columns* with `view_taskstatus` (the board's statuses
  list). Each item is shown for its own permission; no item, no button.
- Closed columns show an icon by group: a check for *completed*, a cancel
  sign for *cancelled*.
- A closed card's schedule label follows the status group: "Done {date}"
  (success) for *completed*, "Cancelled {date}" (muted) for *cancelled*,
  "Closed {date}" (muted) when the viewer may not view the status.
- Empty column text: "Nothing here yet." / while dragging "Drop here".

### 4.3 Card

Bootstrap card, `role="button"`, `tabindex=0`, Enter/Space opens the
drawer:

1. Top row: priority badge (icon + text, never colour alone), up to two
   tags (+N), team chip, assignee initials (max 3, +N).
2. Title (two-line clamp).
3. Up to three linked-object chips (`mdi` icon by model + display name,
   link to the object; +N more). Clicking a chip does not open the card.
4. Footer: schedule label with tone; milestone flag + name; icons for
   description, open planned changes (count) and references (e.g. CVE).

Schedule label, computed server-side in
the user's timezone:

| Situation | Text | Tone |
|---|---|---|
| no dates | (none) | |
| start only, future | "Starts 2026-12-10" | muted |
| start only, past | "Started" | muted |
| due, overdue | "3 days overdue · 2026-11-29" | danger |
| due today | "Due today · 2026-12-02" | warning |
| due tomorrow | "Due tomorrow · 2026-12-03" | warning |
| due in 2–7 days | "Due in 4 days · 2026-12-06" | muted |
| due later | "Due 2026-12-13" | muted |
| **closed task** | "Done 2026-12-01" (closed date) | success-muted |

The last row fixes the live-observed quirk where a Done card still reads
"4 days overdue".

### 4.4 Drag and drop

`static/netbox_planning/js/board.js` with SortableJS:

- each column body is a Sortable list with `group: "tasks"`,
  `animation: 150`, `delay` on touch devices, `filter` excluding links and
  buttons, `ghostClass`/`chosenClass` styled with NetBox variables;
- `onEnd` → `POST /api/plugins/planning/tasks/{id}/move/` with
  `{status, before, after}` (neighbour ids) and the CSRF token;
- success: update counts; failure: move the card back to its origin index
  and show a toast with the server's message;
- users without `change_task` get no Sortable instance (cards still open
  the drawer).

Keyboard alternative: each card's drawer and context menu (`⋯` on focus)
offer *Move to → <status>* and *Move up / Move down*.

### 4.5 Quick-add

*Add task* at the bottom of the column (or *+* in the header) opens the
input "Task title, then Enter (Esc cancels)" with focus, where the new card
lands; without JavaScript the input is always shown. One request at a time.
Enter posts `tasks/quick-add/` via HTMX and inserts the returned card;
the input stays open for the next title. Esc closes. Empty input does
nothing. Default status for *Add task* outside a column: the leftmost
non-closed column.

### 4.6 Task drawer

Clicking a card opens a Bootstrap **offcanvas** (`offcanvas-end`, width
`min(640px, 100vw)`) whose body is loaded by `hx-get
/plugins/planning/tasks/<pk>/drawer/`; the URL gains `?task=<pk>` (shareable;
loading the board with it opens the drawer). Content:

- Top bar: board name, *Open full page*, close.
- Title: editable input (Enter or blur saves; Esc reverts; blank reverts).
- Property table, each row a small form that saves on change through
  `POST /plugins/planning/tasks/<pk>/field/<name>/` (runs the same
  `TaskForm` validation, returns the re-rendered row or the error):
  Status, Priority, Assignees (TomSelect users, *Assign to me*), Team,
  Milestone, Start (date + optional time), Due (date + optional time),
  Maintenance window, Tags, Schedule (read-only label).
- Description: rendered markdown; *Edit* switches to a textarea
  ("Describe the work (Markdown supported).").
- **Linked objects** grouped by type, with *Link objects* (type selector →
  multi-select) and per-row *Plan change* and remove.
- **References** (CVE etc.) with add/remove.
- **Planned changes** summary (counts by state, link to the tab).
- **Comments**: the latest journal entries and a short form posting a
  journal entry (kind *info*); full history on the Journal tab.
- Footer: *Delete* (→ confirmation view).

Users without `change_task` see plain values.

## 5. Task page

`ObjectView` for Task, tabs: **Task**, **Linked objects** (table, link
form), **Planned changes** (table with state filter, plan button),
**Journal**, **Changelog**. The Task tab has a two-column layout: left
properties panel + description + references; right linked objects summary,
planned-change summary, maintenance window panel, tags, custom fields.

## 6. Planned-change pages

- **List** (`/planned-changes/`): columns Task, Object, Kind, Fields
  (labels), Effective date, State (badge), Stale (computed when
  `?with_checks=1`), Created by, Approved by, Applied by/at. Filters by
  state, object type, task, board, date range.
- **Plan form**: target object (pre-filled from the context), task
  selector (with "Create a new task" option that opens a compact task form
  in a modal), a field picker listing the target model's editable fields,
  and for each picked field the target's own form widget pre-filled with
  the live value. Help text: "Saving stores your edits as a planned change
  on the task. This object is not modified now; the change is applied later,
  when the work is done."
- **Detail page**: diff table *Field | Planned from | Live now | Planned
  to*; rows where live ≠ planned-from are highlighted *changed since
  planned*; conflicts panel (overlapping plans, schedule); state timeline
  (planned → approved → applied) with users and times; buttons by state:
  *Approve* / *Revoke approval*, *Apply…*, *Cancel*, *Delete*.
- **Apply confirmation** (`/planned-changes/<pk>/apply/`): final diff,
  stale fields with an *Overwrite the current values* checkbox (required
  when stale), conflicts summary, and *Apply change* / *Back*. After apply:
  link to the object's change log entry and the object.

**As built (M6).** Differences from the above:

- **List** columns: ID, Task, Kind, Object type, Object, Fields, Planned
  for, Effective date, State, Planned by, Approved by, Applied by (note and
  more via the table configuration). Filters: search, state, open, kind,
  object type, board, task, effective-date range (*Effective date from* /
  *until*). The *Stale* column is computed (services.planned_changes.checks,
  for the rows of the page only) when the request has `with_checks=1`
  (filter form: *Show stale warnings*), which also shows the column;
  otherwise it is empty and nothing is computed. No *Add* button: changes
  are planned from an object page.
- **Plan form** (`/planned-changes/plan/?object_type=&object_id=&task=`):
  task selector (only tasks the user may view), *Planned for*, *Note*, and the
  target's own edit form with a *Fields to change* checklist; only ticked
  fields are recorded. *Create a new task* (users with `add_task`) opens a
  Bootstrap modal (board among the boards the user may view, title, optional
  due date) that POSTs to `planned-changes/plan/new-task/` (201
  `{id, display}` / 400 `{errors}` / 403); `plan_change.js` adds the task to
  the selector and selects it. Banner: "Saving stores your edits as a planned change on the
  task. This object is not modified now; the change is applied later, when
  the work is done."
- **Detail page**: *Changes* table (*Field | Planned from | Live now | Planned
  to*, stale rows badged *changed since planning*), *Warnings* panel, a
  *Planned change* summary, a *Timeline* (planned, approved, applied, failed,
  cancelled; *Waiting for approval* while approval is required), and the
  buttons *Approve*, *Revoke approval*, *Apply*, *Edit note and date*,
  *Delete* and *Cancel change* (with an optional reason) according to
  `allowed_actions()`.
- **Apply confirmation**: the same diff, an *Overwrite the current values*
  checkbox (a refused stale apply re-renders the page with status 409) and a
  *confirm* checkbox.
- **Task page**: a bottom *Planned changes* table panel (task column
  excluded) listing the task's visible changes.
- **Object pages** (models of `object_tab_models`): a *Plan change* button
  (needs `add_plannedchange` and a plannable type), a *Planned changes* tab
  with an open/all switch and a badge counting open changes, and an alert
  "N planned changes · next DATE · task".

## 7. Calendar (`/plugins/planning/calendar/`)

FullCalendar standard bundle, configured as follows:

| Option | Value |
|---|---|
| views | `dayGridMonth` (default), `timeGridWeek`, `timeGridDay`, `listWeek` (accessible list) |
| `firstDay` | 1 (Monday) |
| `weekNumbers` | true, ISO |
| `nowIndicator` | true |
| `scrollTime` | `07:00` |
| `timeZone` | user preference, else NetBox `TIME_ZONE` |
| `events` | `/api/plugins/planning/calendar/?format=fullcalendar&board_id=…&kind=…` |
| `editable` | true for users with `change_task` (tasks) or `change_milestone` |
| `eventDrop` | PATCH task dates (shift both start and due by the delta; times unchanged) or milestone `due_date`; revert on error with toast "Rescheduled “T” to <date>" on success |

Toolbar (NetBox-styled, above the grid): prev / next / today, title, view
switcher, board multi-select, kind toggles (Tasks, Milestones, Planned
changes, Maintenance), timezone badge, counters "N scheduled · N planned ·
N milestones · N maintenance", *Add task* (pre-fills due date with the
selected day).

Rendering:

| Item | Look | Click |
|---|---|---|
| Task | bar tinted with status colour (17% background, 50% border); closed tasks faded | opens task drawer (modal on calendar) |
| Milestone | flag icon + milestone colour, all-day | milestone detail |
| Planned change | clock icon + field labels, all-day on effective date | change detail |
| Maintenance | wrench icon, amber; outage: bolt icon, red; closed faded | window detail |

State persists in the URL (`?view=&date=&board_id=&kind=`). Without JS,
the page shows the same data as a grouped list.

**As implemented (M4, calendar part).** Differences from the above:

- Clicking an event opens the record's detail page (the task drawer comes
  with M3). Tasks, milestones, maintenance windows (wrench icon) and
  outages (flash icon) are shown; change-freeze windows carry a snowflake
  and windows with a schedule warning a warning icon and outline. Their
  tooltip lists kind, status, provider, freeze and the warnings. Windows
  are read-only here. Planned changes (M6) are all-day violet items with
  the state in their class; they open the change page and cannot be dragged.
- Week and day views open scrolled to 07:00 inside a fixed-height grid;
  all 24 hours stay reachable by scrolling and nothing is hidden. Month
  and agenda grow with their content.
- Filters: board, status, assignee, team (assignee/team only for users
  who may view users/groups; choices are permission-restricted) and kind
  (tasks, milestones). Assignee, team and status filters hide milestones.
- `editable` is per event: the user's `change` permission on that object,
  constraints included. Every drop or resize asks for confirmation
  (dialog) before saving; cancel, validation errors (400), missing
  permission (403/404), concurrent changes (412, If-Match) and network
  errors restore the event with a localized message. Moving an event
  between the all-day row and timed slots is refused. Resizing changes the
  due date (and due time) of tasks that have both dates.
- `timeZone`: FullCalendar runs in `UTC` mode so the wall-clock task times
  are shown as entered; the user's calendar time zone (preference, else
  `TIME_ZONE`) supplies "today"/"now" and is shown as a badge.
- *Add task* is shown with `add_task`; clicking a day sets the due date
  (`/tasks/add/?due_date=…&return_url=…`, the native form).
- Labels follow the NetBox language: page strings come from the plugin
  catalogs, FullCalendar's own labels from its vendored locale bundle.
  Colours use NetBox's Tabler variables, so light and dark follow NetBox.
- Counter: "Tasks: N · Milestones: N · Maintenance: N · Warnings: N". A
  *Schedule warnings* card under the calendar lists the server's warnings
  for the visible range (none are computed in the browser). Filters: kind
  adds *Maintenance and outages*; a board, status, assignee or team filter
  hides windows.
- Maintenance windows have standard list, detail, edit, import, bulk edit
  and delete pages (menu Planning › Maintenance). The add form has an
  *Affected objects* fieldset: choose an object type (the objects selector
  is rebuilt for it), the objects and one impact level; the impacts are
  saved with the window or the whole save is refused (hidden object,
  missing impact permission). Edits change impacts on the window page.
- *Upcoming maintenance* panel (right column) on the object types in
  `object_tab_models`: open windows and outages impacting the object that
  have not ended, soonest first (at most 5, then a link to the filtered
  list), with kind icon, freeze and warning icons, times, provider, status,
  impact level and an *Active now* badge. Shown only to users who may view
  windows, and only when there is something to show. The detail page shows a
  *Schedule warnings* panel when there are any, the impacts (*Add impact*)
  and the window's tasks. Detail and list pages show times in NetBox's
  `TIME_ZONE`, like the rest of NetBox; the calendar uses the user's
  calendar time zone.

## 8. Object-page integration

On models listed in `object_tab_models`:

| Element | Mechanism | Content |
|---|---|---|
| *Tasks* tab | `register_model_view` + `ViewTab(badge=open count, permission="netbox_planning.view_task")` | Open/All toggle, task table, *Add task* (pre-links the object) |
| *Planned changes* tab | same | table of changes for the object, *Plan change* |
| Overdue alert (M5) | `PluginTemplateExtension.alerts()` (`template_content.OverdueAlert`), on `object_tab_models` pages | "You have N overdue tasks on this object.": the viewer's own overdue work linked through a visible link, minus tasks dismissed for their current due moment; each row links the task and has *Dismiss* (POST `tasks/<pk>/dismiss-overdue/` with CSRF and `return_url`; JSON for fetch, message + redirect otherwise). Nothing is queried without `view_task` |
| Planned-change badge | `PluginTemplateExtension.alerts()` | "N planned changes · next 2026-12-03 · <task>" with samples |
| Buttons | `PluginTemplateExtension.buttons()` | *Plan change*, *Add task* |
| Maintenance panel | `PluginTemplateExtension.right_page()` | open windows impacting the object |

## 9. Maintenance pages

- List: Kind (icon + label), Name, Status (badge), Provider ("Internal"
  when empty), Window (start–end / ETR), Impacts, Reference, Tasks,
  Tenant. Filters: kind, status, open, provider, tenant, active at, date
  range, impacted object.
- Form fieldsets: *Window* (kind, status, name, description), *Schedule*
  (starts, ends or ETR; JS toggles the fields by kind), *Provider*
  (provider, reference, raw notification), *Tenancy*, *Tags*.
- Detail tabs: Window, Impacts (table + add form with level), Tasks,
  Journal, Changelog.

## 10. Dashboard widget

`MyTasksWidget` (`widgets.py`, registry name
`netbox_planning.MyTasksWidget`; title "My tasks", a plain string because
lazy translations are not JSON-serialisable in the dashboard, finding 9):
open tasks for the user's work rule, ordered like My work (due date,
undated last, due time, priority, title); columns Task (link to the task
page), Board, Status (each "—" when not visible), Priority, Due (schedule
label, overdue highlighted). Config: max rows (1–50, default 10), include
team-queued tasks (default yes; off = assigned only). Footer: "N open
tasks" when more exist, and *Open My work*. Empty: "You have no assigned
tasks." Bootstrap classes only (the dashboard does not load the
plugin CSS).

## 11. Visual language

- NetBox/Tabler components and CSS variables only; dark mode works without
  extra CSS. Data colours (status, milestone) get a computed text colour
  for contrast (NetBox's `fgcolor` filter).
- Icons: Material Design Icons (bundled with NetBox).
- Priority: Urgent `mdi-chevron-double-up` red, High `mdi-chevron-up`
  orange, Medium `mdi-minus` cyan, Low `mdi-chevron-down` gray; text label
  always present.
- Mobile: columns scroll horizontally with scroll-snap; drawer becomes full
  width; calendar defaults to list view below 576 px.

## 12. Accessibility checklist

- All interactive elements reachable by keyboard; visible focus.
- Drag-and-drop has a non-drag alternative.
- Live region announces "Moved “T” to In progress" after a move.
- Calendar list view for screen readers.
- Colour contrast ≥ 4.5:1 for text on data colours.
