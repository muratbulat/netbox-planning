# Danbyte Planning & Calendar: UI component inventory

Status: research. This page lists every user-interface component that
Danbyte's Planning, Calendar and Maintenance features are built from, and
names the NetBox-native building block that `netbox-planning` will use for
each. The feature-level view is in
[FEATURE_PARITY_MATRIX.md](FEATURE_PARITY_MATRIX.md); the target design is in
[`docs/architecture/UI_UX_SPECIFICATION.md`](../architecture/UI_UX_SPECIFICATION.md).

Evidence markers:

- **[live]**: seen in the sandbox on 2026-12-02 (see
  [LIVE_SANDBOX_ANALYSIS.md](LIVE_SANDBOX_ANALYSIS.md) and the screenshot
  named in the row).
- **[source]**: read from `danbyte@0e091eb6` (v0.20.0) only.

Paths are relative to `danbyte/frontend/src/`. Line counts are at v0.20.0
and indicate size, not quality. Danbyte is a React 19 single-page app
(TanStack Router/Query, dnd-kit, Tailwind, shadcn-style primitives).
NetBox is server-rendered Django with Bootstrap 5 (Tabler), HTMX and
TomSelect, so the port re-expresses each component rather than copying it.

NetBox column legend:

- **Generic view**: a stock `netbox.views.generic` view with a
  `NetBoxTable`, `NetBoxModelForm` and filter form; no custom JS.
- **Template + HTMX**: a plugin template using NetBox's bundled HTMX for
  partial updates; no extra library.
- **Plugin JS**: a small vanilla-JS module shipped in
  `netbox_planning/static/`, optionally with a vendored library
  (SortableJS, FullCalendar). No CDN, no build step required at install.

---

## 1. Navigation and frames

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 1.1 | Sidebar group "Work" (Planning, Calendar, Maintenance) | `components/app-sidebar.tsx:406-427` | [live] [01](references/screenshots/01-planning-index.png) | Three entries, each gated on view permission for `board`, `task`, `maintenanceevent` | `PluginMenu("Planning")` with groups *Planning* (Boards, Tasks, My tasks, Calendar), *Operations* (Maintenance windows, Planned changes), *Configuration* (Statuses, Labels, Milestones). Each `PluginMenuItem` sets `permissions=[...]` so it hides without view rights. |
| 1.2 | Breadcrumb header "‹ Boards › NOC" | `routes/planning.$boardId.tsx` | [live] [02](references/screenshots/02-board-kanban.png) | Back-link plus current object | NetBox `{% block breadcrumbs %}` in the object template (core pattern). |
| 1.3 | `ListPageShell` (title, count, search, rail facets, toolbar) | shared | [live] [01](references/screenshots/01-planning-index.png) | Standard list frame | `ObjectListView`: title, quick search, filter tab, export, configure-table, bulk actions come for free. |
| 1.4 | `DataTable` with column chooser, rows selector, export | shared | [live] | Sortable, selectable table | `NetBoxTable` (column chooser = *Configure table*, export = *Export*, per-page selector). |
| 1.5 | `EditPageShell` with `PlanModeBanner` | `components/planning/plan-mode-banner.tsx` (45 l) | [source] | Banner above a core edit form while "planning" | Not reproduced on core edit forms (would need core template overrides). Replaced by the plugin's own *Plan a change* form; see §6. |
| 1.6 | Toasts ("Board created", "Change applied") | shared (sonner) | [live] [16](references/screenshots/16-card-drop-result.png) | Transient feedback | Django `messages` framework (NetBox renders them as toasts); HTMX responses add `HX-Trigger` toast events. |

## 2. Board list (`/planning`)

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 2.1 | Boards table | `routes/planning.index.tsx` | [live] [01](references/screenshots/01-planning-index.png) | Columns Board, Description, Tags, Tasks, Updated; row Edit/Delete | Generic `ObjectListView` + `BoardTable` (`name` linkify, `description`, `TagColumn`, `task_count` annotated, `last_updated`). |
| 2.2 | Tag facet rail (`?tag=`) | same | [source] | Filter by tag | `BoardFilterForm` with `tag` (NetBox standard). |
| 2.3 | `BoardDialog` (New/Edit board) | `components/planning/board-dialog.tsx` (127 l) | [live] [05](references/screenshots/05-board-edit-dialog.png) | Name, Description, Tags; slug derived on create | `BoardForm` on `ObjectEditView` (`SlugField` auto-fills from name via NetBox's slug JS). Modal not required. |
| 2.4 | Bulk delete | same | [source] | Sequential DELETEs, no confirm | `BulkDeleteView` (NetBox confirms). |

## 3. Kanban board (`/planning/<board>`)

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 3.1 | Board header (title, edit pencil, count `N` / `N of M`) | `routes/planning.$boardId.tsx` | [live] [02](references/screenshots/02-board-kanban.png) | | Board detail template header; *Edit* button from NetBox object buttons. |
| 3.2 | `AssigneeFilterStrip` | `components/planning/assignee-filter.tsx` (144 l) | [live] [04](references/screenshots/04-board-people-filter.png) | Avatar per assignee + "Unassigned"; client-side filter, tooltip "<user> · n tasks" | Filter chips rendered server-side (initials badges) that set `?assignee=` / `?unassigned=1`; HTMX re-renders the board body. |
| 3.3 | `BoardCanvas` (columns, DnD) | `components/planning/board-canvas.tsx` (354 l) | [live] [15](references/screenshots/15-card-dragging.png) | dnd-kit, 6 px threshold, drop = `PATCH {status, weight}` (bottom of column), no intra-column reorder | **Plugin JS** with vendored **SortableJS**: columns are `group: "tasks"` lists; `onEnd` POSTs `{status, position}` to a plugin `move` endpoint that rebalances `weight`, permitting intra-column reorder (Danbyte gap). Card snaps back on HTTP error (matches Danbyte). |
| 3.4 | Column header (status pill, count, `+`, hover trash) | same | [live] [14](references/screenshots/14-delete-column-tooltip.png) | Delete column refused while non-empty | Template fragment; trash links to NetBox `ObjectDeleteView` for the status (confirmation, `PROTECT` error message rendered). |
| 3.5 | Inline quick-add ("Task title - Enter to add") | same | [live] [07](references/screenshots/07-task-create-dialog.png) [34](references/screenshots/34-quick-add-result.png) [35](references/screenshots/35-quick-add-empty.png) | Enter = POST `{board,status,title,weight}`; Esc cancels; blank ignored | Small `<form hx-post>` per column; server returns the rendered card fragment; Enter submits, Esc resets (plugin JS, ~30 lines). |
| 3.6 | "Add column" rail + "Manage columns…" link | same | [live] [13](references/screenshots/13-add-column.png) | POST status `{board,name,semantic_group:"unstarted"}` | Inline `hx-post` form; link to the board's *Statuses* tab (per-board, not a global catalog). |
| 3.7 | `TaskCard` | `components/planning/task-card.tsx` (258 l) | [live] [12](references/screenshots/12-card-hover.png) | Priority badge, ≤2 labels, team chip, avatars (≤3), title, object chips (≤3, "+N"), schedule label, milestone flag, description icon | Django template `inc/task_card.html` (Bootstrap card). Schedule label computed server-side in the user's timezone; **overdue suppressed for closed statuses** (fixes the live-observed quirk). |
| 3.8 | `ObjectChip` | `components/planning/object-chip.tsx` (174 l) | [live] | Icon + label, links to object | `{{ obj|linkify }}` inside a `badge`; icon from a per-model map (mdi). |
| 3.9 | `PriorityBadge` | in `task-card.tsx` | [live] [22](references/screenshots/22-field-priority.png) | Low ▾ zinc, Medium – sky, High ▴ amber, Urgent ⏫ red; none = nothing | `ChoiceSet` with colours; rendered by `ChoiceFieldColumn`/`badge` template tag; mdi chevron icons. |
| 3.10 | `MilestoneManagerDialog` | `components/planning/milestone-manager.tsx` (221 l) | [live] [06](references/screenshots/06-board-milestones.png) | Inline-edit rows (colour, name, date, weight, count, delete) | Board *Milestones* tab (`ObjectChildrenView`) with a `MilestoneTable`; add/edit via standard forms. Inline editing deferred. |

## 4. Task drawer and task page

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 4.1 | `TaskDetailSheet` (right drawer, `?task=`) | `components/planning/task-detail.tsx` (538 l) | [live] [17](references/screenshots/17-task-detail.png) [18](references/screenshots/18-task-drawer-full.png) | Board name, *Open*, close; panel layout | Bootstrap **offcanvas** (`offcanvas-end`) loaded by `hx-get` of a task "drawer" partial; URL updated with `?task=` via `hx-push-url`. |
| 4.2 | Title inline edit | same | [live] | Enter commits, Esc reverts | `contenteditable`-free: an `<input>` with `hx-patch` on change; Esc restores (plugin JS). |
| 4.3 | `⋯` menu → Delete task | same | [live] [19](references/screenshots/19-task-more-menu.png) | No confirm | Standard *Delete* button → `ObjectDeleteView` (confirm modal). |
| 4.4 | `PropertyTable` / `TaskProperties` | `components/planning/task-properties.tsx` (301 l) | [live] [21](references/screenshots/21-field-status.png)–[26](references/screenshots/26-field-start-time.png) | Status, Priority, Assignees, Milestone, Start(+time), Due(+time), Schedule; each saves immediately | Attribute table (NetBox panel). Each row is a small `hx-post` form with a TomSelect/`<select>`/`<input type=date|time>`; saves on change through a plugin endpoint that runs the model form (so validation, permissions and change logging stay identical to the full edit form). |
| 4.5 | `UserPicker` (TEAM single, PEOPLE multi, "Me") | `components/planning/user-picker.tsx` (201 l) | [live] [23](references/screenshots/23-field-assignees.png) | Search users; teams with member counts | NetBox `DynamicModelMultipleChoiceField` (TomSelect, API-backed) for `assignees` (users) and `DynamicModelChoiceField` for `team` (`users.Group`). "Assign to me" as a one-click button. |
| 4.6 | Description (markdown view/edit) | `task-detail.tsx` | [live] [27](references/screenshots/27-description-edit.png) | Click to edit; markdown render | NetBox `CommentField` + `|markdown` filter (core, sanitised). |
| 4.7 | `TaskLinkPanel` "LINKED OBJECTS" | `components/planning/task-link-panel.tsx` (250 l) | [live] [28](references/screenshots/28-link-object-dialog.png) [29](references/screenshots/29-link-object-types.png) | Pick type, multi-pick objects, grouped by type, remove | Panel listing `TaskObject` links grouped by object type; *Link objects* form with an `ObjectType` selector + `DynamicModelMultipleChoiceField` whose API URL switches with the type (HTMX re-render of the field). |
| 4.8 | `LinkedDeviceCard` (faceplate toggle) | `components/planning/linked-device-card.tsx` (142 l) | [live] [23](references/screenshots/23-field-assignees.png) | Device name, status, role, type, front/rear image, IP, site | Compact device summary row using NetBox fields; front/rear image from `DeviceType.front_image/rear_image` when present. Low priority. |
| 4.9 | `PlanActions` menu (Plan a change / Plan a new interface) | `components/planning/plan-actions.tsx` (92 l) | [live] [30](references/screenshots/30-plan-change.png) | Opens target's edit form in plan mode | *Plan change* button per linked object → plugin form (§6). |
| 4.10 | `PlannedChangePanel` | `components/planning/planned-change-panel.tsx` (429 l) | [live] [31](references/screenshots/31-apply-planned-change.png) | Grouped by target; `Label from → to`; date; Apply / Cancel; 409 stale dialog | Panel with a diff table per target; *Apply* opens a **confirmation view** (diff preview + stale warning + "overwrite" checkbox) instead of applying immediately. |
| 4.11 | `JournalPanel` (COMMENTS) with @mention | shared + `MentionTextarea` | [live: panel] [source: mention] | Journal on `planning.task` | NetBox **Journal** tab (`JournalingMixin`) — free. @mention parsing done by a `post_save` handler on `JournalEntry` (see notifications). |
| 4.12 | Full task page (`/planning/<b>/tasks/<t>`) | `routes/planning.$boardId_.tasks.$taskId.tsx` | [live] [32b](references/screenshots/32b-task-page-full.png) | Centred layout; property strip | `ObjectView` for `Task` with tabs: Task, Linked objects, Planned changes, Journal, Changelog (all NetBox-native). |

## 5. Calendar (`/planning/calendar`)

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 5.1 | Calendar route (toolbar, counters, board select, Add task) | `routes/planning.calendar.tsx` | [live: month] [20](references/screenshots/20-calendar-default.png) | `view=month|week|day`, `month=`, `day=`, `board=` | Plugin page hosting **FullCalendar** (vendored `index.global.min.js`, MIT standard bundle). Board/kind filters as a NetBox filter form; URL keeps the state. |
| 5.2 | `CalendarMonth` | `components/planning/calendar-month.tsx` (542 l) | [live] | 6×7 Mon-first grid, ISO week numbers, multi-day bars tinted by status, event/milestone/change rows, drag to reschedule | FullCalendar `dayGridMonth` with `firstDay:1`, `weekNumbers:true`, `eventDrop` → plugin reschedule endpoint (permission-checked). |
| 5.3 | `CalendarTimeGrid` (week/day) | `components/planning/calendar-timegrid.tsx` (508 l) | [source] | All-day band, hour grid, now-line, overlapping lanes | FullCalendar `timeGridWeek` / `timeGridDay` (`nowIndicator:true`, `scrollTime:"07:00"`). |
| 5.4 | Timezone badge | calendar route | [live] | Shows `settings.timezone` | Badge showing the effective timezone (user preference → `TIME_ZONE`). |
| 5.5 | Counters (scheduled / planned / milestones / events) | calendar route | [live] | Totals for the window | Computed from the same feed JSON; rendered client-side. |

## 6. Object-side integration (every NetBox object page)

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 6.1 | Tasks tab (Open / All, Add task) | `components/planning/object-tasks.tsx` (191 l), `components/detail-shell.tsx` | [source] | Tasks linked to the object | `register_model_view(<model>, "tasks", ...)` + `ViewTab(badge=open count)` on the configured models (`ObjectChildrenView`). |
| 6.2 | Overdue warning list (dismissible) | same | [source] | Assignee's overdue tasks for the object | `PluginTemplateExtension.alerts()` on configured models. |
| 6.3 | `PlannedChangeBadge` header pill | `components/planning/planned-change-badge.tsx` (205 l) | [source] | "N planned" + tooltip with samples | `PluginTemplateExtension.alerts()` / `buttons()` rendering a badge linking to the object's *Planned changes* tab. |
| 6.4 | `PlanFromObject` ("Which task is this for?") | `components/planning/plan-from-object.tsx` (210 l) | [source] | Pick or create a task, then plan | `PluginTemplateExtension.buttons()` → *Plan change* button → plugin form with a task selector (and "create task" option). |
| 6.5 | `PendingFieldsProvider` (field-level markers in forms) | `lib/pending-fields.tsx` | [source] | Marks planned fields on core forms | **Not reproduced** (requires core form overrides). Covered by the object's *Planned changes* tab. |
| 6.6 | `PlannedChangeMarker` in ~40 list column factories | various | [source] | Icon in list rows | **Not reproduced** (no extension point for core list columns). |
| 6.7 | Rack elevation ghost of planned moves | `components/rack-elevation.tsx` | [source] | Dashed outline | **Not reproduced** in v1. |
| 6.8 | `UpcomingMaintenance` panel | `components/monitoring/upcoming-maintenance.tsx` | [source] | Open events affecting the object | `PluginTemplateExtension.right_page()` on configured models. |
| 6.9 | `AddTaskDialog` | `components/planning/add-task.tsx` (150 l) | [source] | Title, Board, Due, Assignees; links the object | `TaskForm` pre-filled via `?board=&link_object_type=&link_object_id=&return_url=` (NetBox initial-data convention). |

## 7. Statuses, maintenance and dashboard

| # | Danbyte component | File | Evidence | What it does | NetBox-native realisation |
|---|---|---|---|---|---|
| 7.1 | `TaskStatusManager` (cross-board catalog grouped by name) | `components/planning/task-status-manager.tsx` (528 l) | [source] | Edit a status on every board at once; Done / Default flags | `TaskStatus` list view (filter by board) + per-board *Statuses* tab. The "edit across all boards" fan-out is replaced by **board templates** (see DATA_MODEL). |
| 7.2 | Maintenance list | `routes/maintenance.index.tsx` | [source] | Kind, Name, Provider, Status, Window, Impacts, Reference | Generic `ObjectListView` + `MaintenanceWindowTable`; bulk edit/delete/import standard. |
| 7.3 | `MaintenanceEventForm` | `components/monitoring/maintenance-event-form.tsx` | [source] | Kind, status, name, schedule, provider, reference, impacts | `MaintenanceWindowForm` (NetBox fieldsets); impacts managed on a child tab. |
| 7.4 | `EventImpactPanel` | `components/monitoring/event-impact-panel.tsx` | [source] | Object type + level + multi-pick | *Impacts* tab with `ImpactForm` (`ObjectType` + dynamic object field + level). |
| 7.5 | "My tasks" dashboard widget | `components/dashboard/widget-tasks.tsx` | [source] | Open tasks assigned to me, sorted by due then priority | `@register_widget` `MyTasksWidget` (NetBox dashboard). Also a *My tasks* list view (`/plugins/planning/tasks/?assignee=me`). |
| 7.6 | Notification bell | core shell | [live: bell icon] [source: rows] | In-app notifications | NetBox core **Notifications** (bell in the navbar since 4.1). |

## 8. Primitives and their NetBox equivalents

| Danbyte primitive | NetBox equivalent |
|---|---|
| `ColorBadge` (hex colour pill) | `ColorField` + `{% badge %}` / `ColorColumn` |
| `DatePicker`, `TimePicker` | `DatePicker` / `TimePicker` widgets (`utilities.forms.widgets`) |
| `FormSelect`, `Combobox` | `DynamicModelChoiceField` (TomSelect) |
| `CfObjectPicker` (multi) | `DynamicModelMultipleChoiceField` with `selector=True` |
| `SegmentedTabs` | Bootstrap nav-pills / NetBox `ViewTab`s |
| `AlertDialog` | NetBox confirmation views (`ObjectDeleteView` pattern) |
| `Markdown` | `|markdown` template filter |
| `TagMultiSelect` | `TagFilterField` / `DynamicModelMultipleChoiceField(Tag)` |
| `AvatarGroup` | Initials badges (NetBox has no avatar store) |
| `Tooltip` | Bootstrap tooltips (initialised by NetBox) |

## 9. Summary

- **Generic views cover** the board list, statuses, labels, milestones,
  maintenance windows, impacts, planned-change history, task list and the
  full task page (about two-thirds of the components).
- **Template + HTMX covers** the drawer, inline property editors,
  quick-add, add-column and the object-side tab, badge and alert.
- **Plugin JS is needed only for** kanban drag-and-drop (SortableJS) and the
  calendar (FullCalendar), both vendored for air-gapped installs.
- **Not reproduced** (no supported extension point): field markers on core
  edit forms, planned-change icons in core list columns and the rack
  elevation ghost. The object's *Planned changes* tab and header badge carry
  the same information.
