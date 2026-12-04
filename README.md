# netbox-planning

A NetBox plugin bringing planning boards, tasks, milestones, maintenance
windows and a calendar to NetBox, built on NetBox's own data model, UI and
permission system.

**Status: pre-release (0.0.1, unreleased).** Milestones M1–M4 are
implemented and tested, M5 is in acceptance; planned changes (M6) and the
0.1.0 hardening (M7) are next. See the
[roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md).

## Features

- Boards with board-specific statuses, milestones and tasks (priorities,
  NetBox tags as labels, assignees, NetBox groups as teams, dates and
  times), standard NetBox list, detail, import, bulk edit and REST views
- Links from tasks to any NetBox object and external references (CVE,
  advisories, tickets), a *Tasks* tab and *Add task* button on object pages,
  GraphQL, and a Python and REST integration API for other plugins
- Kanban board with drag and drop, keyboard alternative, quick add and a
  task drawer
- Calendar (month, week, day, agenda) of tasks, milestones and maintenance,
  with drag to reschedule
- Maintenance windows and outages with impacted objects and an upcoming
  maintenance panel on object pages
- My work page, *My tasks* dashboard widget and overdue alerts on object
  pages (M5)
- NetBox bell notifications, e-mail with per-user opt-outs and daily
  reminders (M5)
- iCalendar feeds with personal, revocable feed tokens (M5)
- Every view, count, filter, feed and notification respects NetBox object
  permissions; English and Turkish interface

Planned: planned changes to NetBox objects with preview, stale and conflict
detection, explicit approval and change-logged apply (M6).

Compatibility: NetBox 4.7.x, Python 3.12–3.14. All frontend assets are
bundled; no internet access is needed at runtime.

## Documentation

- Architecture: [`docs/architecture/`](docs/architecture/)
- Research: [`docs/research/`](docs/research/)
- Using the Kanban board: [`docs/kanban.md`](docs/kanban.md)
- My work, the My tasks widget and overdue alerts: [`docs/my-work.md`](docs/my-work.md)
- Notifications and e-mail reminders: [`docs/notifications.md`](docs/notifications.md)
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
