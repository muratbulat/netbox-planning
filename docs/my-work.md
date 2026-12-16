# My work

**Planning › Work › My work** (`/plugins/planning/my-work/`) lists your open
tasks, grouped by when they are due. Every signed-in user has the page; you
see only tasks you are allowed to view, and every count is a count of those
tasks. Without permission to view tasks the page shows its empty state.

## Scopes

The tabs above the list choose whose work is shown (`?scope=` in the
address, so a tab can be bookmarked):

| Tab | Shows |
|---|---|
| **My work** (default) | Tasks assigned to you, and tasks queued on one of your teams with nobody assigned yet |
| **Assigned to me** | Tasks assigned to you only |
| **My teams** | Every open task of your teams (NetBox groups you belong to), assigned or not |

Only open tasks are listed (statuses in the *open* or *started* groups).

## Workspace filter

Next to the scope tabs, **Workspace** narrows the list by the kind of the
board a task is on ([workspaces](workspaces.md#kinds-of-workspace)):

| Choice | Shows |
|---|---|
| **All** (default) | Tasks on every board you may view |
| **Personal** | Tasks on boards whose owner is only one user |
| **Team** | Tasks on boards owned by exactly one group |
| **Shared** | Tasks on boards of any other owner (two or more groups or users, mixed, or without members) |

It is `?workspace=all|personal|team|shared` in the address and works together
with `?scope=`; an unknown value is treated as *All*. Boards without an owner
appear only under *All*. The filter only narrows what you may already see.

## Buckets

| Bucket | Tasks |
|---|---|
| **Overdue** | Due before today, or due today at a time that has passed |
| **Due today** | Due today and not yet overdue |
| **Due soon** | Due in the next `reminder_lookahead_days` days (default 7) |
| **Later** | Due after that |
| **No due date** | Undated |

"Today" and "now" are in your calendar time zone (*Calendar time zone* in
your NetBox preferences, else NetBox's time zone). Within a bucket tasks
are ordered by due date, then due time (date-only first), priority and
title. Each bucket shows its total and its first 50 tasks; *Show N more in
the task list* opens the task list with the same filters.

A row shows the title, the board and status (only if you may view them),
priority, the start/due label, and the team and assignees under the same
rules as Kanban cards ([kanban.md](kanban.md#cards)). Click the title to
open the task in the drawer; `?task=<id>` opens it directly.

The page also links to the calendar, to your [calendar feeds](calendar-feeds.md)
and to your [notification preferences](notifications.md#opting-out).

## Dashboard widget

Add the **My tasks** widget to your NetBox dashboard (*Add widget*, widget
type `netbox_planning.MyTasksWidget`). It shows your open tasks in the same order as My work, overdue and
due first. Configuration:

- **Maximum rows**: 1–50, default 10.
- **Include team-queued tasks**: default on. Off shows only tasks assigned
  to you.

*Open My work* leads to the full page.

## Overdue alerts on object pages

On the object types in `object_tab_models` (devices, sites, circuits, …), an
alert above the page content lists **your own** overdue tasks (the *My
work* rule) that are linked to the object through a link you may view. It
is personal: other viewers see their own tasks or nothing.

**Dismiss** hides the alert for that task until its due date or time
changes; rescheduling the task brings the warning back. Only the task's
assignees, or members of the team it is queued on while unassigned, can
dismiss; undated tasks cannot be dismissed. Dismissal hides only the alert:
the task stays overdue in My work, on the board and in the calendar.

The same is available in the REST API: `GET
/api/plugins/planning/tasks/overdue/?object_type=dcim.device&object_id=17`
and `POST /api/plugins/planning/tasks/<id>/dismiss-overdue/`
([API specification §3.3](architecture/API_SPECIFICATION.md#33-actions)).
The task list filters `assignee=me` (the *My work* rule) and `overdue=true`
(in your calendar time zone) give the same selections in lists and exports.

Design and security details: [UI/UX specification §2, §8, §10](architecture/UI_UX_SPECIFICATION.md),
[security](architecture/SECURITY_AND_PERMISSIONS.md).
