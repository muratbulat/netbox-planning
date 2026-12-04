# Using the Kanban board

Choose **Planning > Kanban** in the menu, or open a board and choose its
**Kanban** tab (or the **Kanban** button on the board page).

*Planning > Kanban* opens the board you last used in the kanban view, as long
as you may still view it; with a single visible board it opens that one;
otherwise it lists the boards you may view to choose from. **Switch board**
on the kanban view returns to that list. Only boards you may view are listed;
without permission to view boards and tasks, the page says so. The menu entry
needs the *view* permission on boards and tasks.

The board shows one column per status of that board, in the
board's order, with the colours and names of its statuses. You see only the
tasks you are allowed to view; every count is a count of those tasks.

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

Each column has an input at its end: type a title and press Enter. The task
is created in that column, at the bottom, on this board. Errors keep what you
typed. Needs the *add* permission for tasks. **Add column** (needs *add*
permission for statuses) appends a status to the board.

## Task drawer

Click a card title (or open `…/kanban/?task=<id>`) to open the task in a
drawer without leaving the board. Each field has its own form and saves
separately; fields you may not change are shown as plain values. Escape
closes the drawer; with unsaved edits you are asked to keep or discard them.
Use **Open full page** for journal comments, links and history.

## Filters

Filter by search text, state (all, open, completed), assigned to me,
unassigned, assignee, team, priority, status (column), milestone and tag,
then apply. The assignee filter needs permission to view users and the team
filter permission to view groups; without it the filter is not offered. The page reloads and the filters stay in the address, so
the view can be bookmarked and shared. The choices offered are limited to
what you may see.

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
