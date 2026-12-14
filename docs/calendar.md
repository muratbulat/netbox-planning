# Using the calendar

Choose **Planning > Calendar**. It needs permission to view tasks.

## What it shows

- **Tasks** with a start or due date, coloured by status (closed ones faded).
- **Milestones** (all-day, with the milestone colour).
- **Maintenance windows and outages** you may view, with a snowflake for a
  change freeze and a warning icon when the window overlaps another one that
  affects the same object.
- **Planned changes** ([planned changes](planned-changes.md)) on their
  effective date (the change's own date, else the task's due date). Cancelled
  changes are left out.

Everything respects your permissions: you only see what you may view, and
related objects you may not view are left out.

## Views and filters

Month, week, day and agenda views, with the week starting on Monday and ISO
week numbers. Filter by board, status, assignee and team, and switch kinds
(tasks, milestones, planned changes, maintenance) on or off. Filtering by
status, assignee or team hides milestones; a board, status, assignee or team
filter hides maintenance windows (they belong to no board). The
address keeps the view, date and filters, so you can bookmark or share it.
"Today" and "now" use your *Calendar time zone* preference, else NetBox's
time zone. Task times are shown as entered.

The range is limited by `calendar_max_days` ([configuration](configuration.md)).

## Rescheduling

If you may change a task or milestone, drag it to another day, or resize a
task that has both dates; a dialog asks you to confirm. A change someone made
meanwhile is refused and the item snaps back. Maintenance windows and planned
changes cannot be dragged: edit them on their own page (a new date on an
approved planned change revokes its approval).

*Add task* opens the normal task form; clicking a day pre-fills its due date.

## Subscribe

**Subscribe** creates a personal calendar feed for Outlook, Thunderbird or a
phone: see [calendar feeds](calendar-feeds.md).
