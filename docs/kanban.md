# Using the Kanban board

Choose **Planning > Kanban** in the menu, or open a board and choose its
**Kanban** tab (or the **Kanban** button on the board page).

*Planning > Kanban* opens the board you last used in the kanban view, as long
as you may still view it; with a single visible board it opens that one;
otherwise it lists the boards you may view to choose from. **Switch board**
on the kanban view returns to that list. Only boards you may view are listed;
without permission to view boards and tasks, the page says so. The menu entry
needs the *view* permission on boards and tasks.

Each board carries a **workspace badge** (*Personal*, *Team*, *Shared*, *Custom*,
*No members* or *Owner not set*, with an icon and text) under the board title and on
its card in the board list, saying whom the board is for
([workspaces](workspaces.md)). The badge describes the board's owner; it does
not say who can open the board.

The board shows one column per status of that board, in the
board's order: each column header has the status colour, its name, the
number of tasks and, if you may add tasks, a **+** button. You see only the
tasks you are allowed to view; every count is a count of those tasks.

The columns share the width of the page between a minimum and a maximum
width; with more columns than fit, the board scrolls sideways (the page
itself does not). On wider screens the board takes the height left in the
window: each column scrolls its own cards while its header and **Add task**
stay in view. On phones the page scrolls as usual.

## Toolbar

One row above the board (it wraps on narrow screens):

- **Search tasks…**: type and press Enter to search titles and descriptions.
- **Filter**: opens the filter panel (see [Filters](#filters)); the badge
  counts the filters in use.
- **My tasks**: shows only tasks assigned to you, or switches that filter off
  again. It is the same filter as *Assigned to me* in the panel.
- **Display**: presentation options (see [Display options](#display-options)).
- The task count, **Switch board**, **Calendar** and **Add task** (the full
  form). On narrow screens Switch board and Calendar show only their icon.

Active filters appear as chips under the toolbar, for example
*Priority: High ×*. The × removes that one value and keeps the others;
**Clear all** removes every filter. Chips show names, never internal IDs,
and only values you may view.

## Cards

A card shows the title, priority, assignees, team, tags, milestone, the
start/due label, indicators for linked objects and references, and an
overdue marker for open tasks. Related objects you may not view are left
out without a trace (no names, no counts). Your own assignment appears as
"assigned to you" when you cannot view other users.

## Moving cards

- **Mouse or touch**: drag a card to another column or to another place in
  its column. If the server refuses the move (permission, a conflict, an
  invalid target), the card jumps back and a message explains why. You can
  move cards only inside their board.
- **Keyboard or without JavaScript**: open the card's **⋯** menu and choose
  *Move to status*, *Move up* or *Move down*.
- If someone else moved or edited the card meanwhile, the board tells you and
  shows the current state; repeat the move if you still want it.

Moving needs the *change* permission on the task. Without it the cards stay
fixed and no move controls are shown.

## Quick add

Choose **Add task** at the bottom of a column (or **+** in its header): an
input opens with the cursor in it. Type a title and press Enter; the task is
created in that column, at the bottom, on this board, and the input stays
open for the next one. Escape (or leaving the empty input) closes it. While
a task is being created a second Enter does nothing. Errors keep what you
typed. Needs the *add* permission for tasks. Without JavaScript the input is
always shown and works as a plain form.

## Columns

The **⋮** button at the end of the toolbar holds the column actions; each
appears only with its own permission and the button is hidden when neither
applies. **Add column** (needs *add* permission for statuses) appends a
column after the last one, in the *unstarted* group; the menu opens with the
cursor in its name field and Enter adds it. **Manage columns** (needs *view*
permission for statuses) opens the board's statuses, where they are renamed,
reordered, recoloured and regrouped. The server checks both permissions
again on every request.

Columns share the board's width (15–30 rem each). Five columns fit side by
side from about 1 250 px of board width (a window of about 1 600 px with
NetBox's sidebar open); boards with more columns, and narrower windows, scroll
sideways inside the board, never the page.

A card in a closed column shows how it was closed, from the column's
*group* (not its name): **Done** and the date for a completed group,
**Cancelled** and the date for a cancelled group, and a neutral **Closed**
when you may not view the task's status.

## Task drawer

Click a card title (or open `…/kanban/?task=<id>`) to open the task in a
drawer without leaving the board. Each field has its own form and saves
separately; fields you may not change are shown as plain values. Escape
closes the drawer; with unsaved edits you are asked to keep or discard them.

Dragging a card to a completed column, or changing the status dropdown,
closes the task at once without asking for a note. To add one, choose
**Complete with a note**: the edit page opens with the board's first
completed column selected; enter a **Changelog message** and save.
**Change status with a note** works the same way for any other status,
for example a cancelled column. Both links need permission to change the
task's status.

A closed task shows a **Completed** or **Cancelled** row (the task page
shows a panel with the same title): when it was closed, who closed it
and the note given with that change, with a link to the change record.
The person, the note and the link come from NetBox's change log and
appear only if you may view that change record; the name also needs
permission to view that user (you always see yourself). Without the
status permission the row reads **Closed**. Reopening a task clears this
record; completing it again shows the new completion. Switching a task
between completed and cancelled counts as a new closure, while moving it
between two completed columns keeps the original one. A task closed
outside a web or API request (for example by a script) has no change
record, so only the time is shown.

**Change history** opens the task changelog if you have permission.
Use **Open full page** for journal comments and links.

## Filters

**Filter** opens a panel with *State* (all tasks, open or completed),
*Priority*, *Status* (the board's columns), *Milestone*, *Tags*, *Assignees*,
*Team*, *Assigned to me* and *Unassigned*; choose values and select
**Apply**. *State* is open versus closed (completed or cancelled); *Status*
picks individual columns. The assignee filter needs permission to view users
and the team filter permission to view groups; without it the filter is not
offered. The page reloads and the filters stay in the address, so the view
can be bookmarked, shared, reloaded and used with the browser's Back button.
The choices offered are limited to what you may see; a value in the address
that you may not see is ignored and the board says so.

## Display options

**Display** holds presentation settings that never change which tasks are
counted or filtered:

- **Show empty columns**: off hides columns without matching tasks (if every
  column is empty they stay).
- **Show completed and cancelled columns**: off hides the closed columns
  (*State: Completed* still shows them). Hidden columns remain targets of the
  card menu's *Move to*.
- **Card density**: *Compact* shows title, priority, due date, assignees and
  indicators; tags, team and linked objects stay in the task drawer.

They apply at once and are saved in your NetBox user preferences (the same
store as table configurations), so they follow you to other browsers. To hide
completed tasks themselves, use the *State: Open* filter.

## Long columns

A column loads up to `column_page_size` cards (default 100); **Show more**
loads the next batch. Administrators set it in `PLUGINS_CONFIG`
(`netbox_planning` → `column_page_size`, 1–500).

## Calendar and task page

- The task page has an **Open on board** link.
- On the calendar, clicking a task opens the same drawer (Ctrl, Cmd, Shift
  or any non-left mouse button opens the task page). When exactly one board is visible, a
  **Board** button leads to its Kanban tab, keeping the assignee, team and
  status filters you may use.

Design and security details: [UI/UX specification §4](architecture/UI_UX_SPECIFICATION.md),
[security](architecture/SECURITY_AND_PERMISSIONS.md).
