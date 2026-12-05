# netbox-planning

A NetBox plugin bringing planning boards, tasks, milestones, maintenance
windows and a calendar to NetBox, built on NetBox's own data model, UI and
permission system.

**Status: Release candidate 0.1.0rc1.** Milestones M1–M6 and the M7 security
hardening are implemented and tested; see the
[release notes](docs/release-notes/0.1.0rc1.md) and the
[known limitations](docs/known-limitations.md). See the
[roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md).

## Features

- Boards with board-specific statuses, milestones and tasks (priorities,
  NetBox tags as labels, assignees, NetBox groups as teams, dates and
  times), standard NetBox list, detail, import, bulk edit and REST views
- Links from tasks to any NetBox object and external references (CVE,
  advisories, tickets), a *Tasks* tab and *Add task* button on object pages,
  GraphQL, and a Python and REST integration API for other plugins
- Kanban board with drag and drop, keyboard alternative, quick add and a
  task drawer; *Planning > Kanban* opens the last board you used
- Calendar (month, week, day, agenda) of tasks, milestones and maintenance,
  with drag to reschedule
- Maintenance windows and outages with impacted objects and an upcoming
  maintenance panel on object pages
- My work page, *My tasks* dashboard widget and overdue alerts on object
  pages (M5)
- NetBox bell notifications, e-mail with per-user opt-outs and daily
  reminders (M5)
- iCalendar feeds with personal, revocable feed tokens (M5)
- Planned changes (M6): record an edit of a NetBox object on a task and apply
  it later, with preview, stale and conflict detection, four-eyes approval and
  a change-logged apply ([guide](docs/planned-changes.md))
- Every view, count, filter, feed and notification respects NetBox object
  permissions; English and Turkish interface

Compatibility: NetBox 4.7.x, Python 3.12–3.14. All frontend assets are
bundled; no internet access is needed at runtime.

## Screenshots

Synthetic data; account names are masked.

![Kanban board](docs/images/kanban.png)
![Kanban board, dark mode](docs/images/kanban-dark.png)
![Kanban board in Turkish](docs/images/kanban-tr.png)
![Task drawer](docs/images/task-drawer.png)
![Calendar](docs/images/calendar.png)
![My work](docs/images/my-work.png)
![Planned change with preview and warnings](docs/images/planned-change.png)
![Maintenance window](docs/images/maintenance-window.png)

## Documentation

- Installing, upgrading and rolling back: [`docs/install.md`](docs/install.md)
- Settings: [`docs/configuration.md`](docs/configuration.md)
- User guide (tour of all features): [`docs/user-guide.md`](docs/user-guide.md)
- Calendar: [`docs/calendar.md`](docs/calendar.md)
- Security overview: [`docs/security.md`](docs/security.md)
- Compatibility: [`docs/compatibility.md`](docs/compatibility.md)
- Known limitations: [`docs/known-limitations.md`](docs/known-limitations.md)
- Release notes: [`docs/release-notes/0.1.0rc1.md`](docs/release-notes/0.1.0rc1.md)
- Architecture: [`docs/architecture/`](docs/architecture/)
- Research: [`docs/research/`](docs/research/)
- Using the Kanban board: [`docs/kanban.md`](docs/kanban.md)
- My work, the My tasks widget and overdue alerts: [`docs/my-work.md`](docs/my-work.md)
- Notifications and e-mail reminders: [`docs/notifications.md`](docs/notifications.md)
- Planned changes: [`docs/planned-changes.md`](docs/planned-changes.md)
- Calendar feeds (iCalendar subscriptions): [`docs/calendar-feeds.md`](docs/calendar-feeds.md)
- Development: [`docs/development.md`](docs/development.md)
- Integration (Python API, REST upsert/link, GraphQL): [`docs/integration.md`](docs/integration.md)

## Reference material

- Behavioural reference: Danbyte Planning & Calendar research in
  [`docs/research/`](docs/research/).
- Platform reference: NetBox 4.7.6 plugin APIs, verified in
  [`docs/architecture/NETBOX_EXTENSION_POINTS.md`](docs/architecture/NETBOX_EXTENSION_POINTS.md).

The plugin does not depend on Danbyte and requires no changes to NetBox core.

## Licence

Apache License 2.0; see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
Danbyte (Apache-2.0, Copyright 2026 Danbyte contributors) is credited in
`NOTICE` as the behavioural reference.
