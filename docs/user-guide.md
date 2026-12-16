# User guide

A short tour of NetBox Planning. Every page follows NetBox's own object
permissions: you see and change only what your permissions allow
([security](security.md)).

## Boards and tasks

A **board** (*Planning > Boards*) holds its own columns (task statuses),
milestones and tasks. A **task** has a title, description, priority, NetBox
tags as labels, assignees, a NetBox group as team, start and due dates and
times, and a status. Tasks use NetBox's standard list, detail, import, bulk
edit and export pages.

A board's **workspace** (personal, team or shared) says whom it is for and,
together with your administrator's permissions, who can see it: see
[workspaces](workspaces.md).

## Linking tasks to NetBox objects

A task can be linked to any NetBox object you may view (a device, a prefix,
a circuit) and carry external references (CVE, advisory, ticket). On the
pages of devices, sites, racks and similar objects, the **Tasks** tab lists
the tasks linked to the object, and **Add task** creates one already linked.
Other plugins can create and link tasks through the
[integration API](integration.md).

## Kanban

Drag cards between columns, add tasks quickly and edit them in a drawer:
[Kanban](kanban.md).

## Calendar

Tasks, milestones, maintenance and planned changes by date, with drag to
reschedule: [calendar](calendar.md). **Subscribe** to it from a calendar app:
[calendar feeds](calendar-feeds.md).

## My work

What is assigned to you or queued for your team, grouped as overdue, due
today, due soon and later: [My work](my-work.md), with a dashboard widget and
overdue alerts on object pages.

## Notifications

Bell notifications and optional e-mail for assignments, comments, mentions
and reminders: [notifications](notifications.md).

## Maintenance windows and outages

*Planning > Maintenance Windows* records planned maintenance and outages with
start, end (or an estimated time to restore for outages), provider, tenant,
status and an optional **change freeze** flag. Add the affected objects as
*impacts*. Object pages show an *Upcoming maintenance* panel, and the window
page warns when two open windows affect the same object. Provider notices can
be sent by another system to the REST endpoint
`/api/plugins/planning/maintenance-windows/ingest/`, which creates or updates
a window by provider and reference
([API specification](architecture/API_SPECIFICATION.md#5-maintenance-windows)).

## Planned changes

Record an edit of a NetBox object on a task now and apply it later, after
approval: [planned changes](planned-changes.md).

## Permissions

Administrators grant access with ordinary NetBox object permissions on the
*Planning* object types (plus the custom *approve* action on planned
changes). An overview with examples is in [security](security.md); the full
model is in
[SECURITY_AND_PERMISSIONS](architecture/SECURITY_AND_PERMISSIONS.md).
Settings are in [configuration](configuration.md). Administrators setting up
boards for teams, personal boards and shared boards: [permissions for
workspaces](admin/permissions.md).
