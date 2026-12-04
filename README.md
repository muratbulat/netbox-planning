# netbox-planning

A NetBox plugin bringing planning boards, tasks, milestones, maintenance
windows and a calendar to NetBox, built on NetBox's own data model, UI and
permission system.

**Status: pre-alpha.** Research and architecture are complete and awaiting
review; the package is an installable scaffold without models or features
yet. See the [roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md).

## Planned features

- Kanban boards with custom statuses, drag-and-drop, quick-add and a task drawer
- Tasks with priorities, tags as labels, assignees, teams, milestones and
  links to any NetBox object
- Calendar (month, week, day) of tasks, milestones, planned changes and
  maintenance; iCalendar feeds with revocable feed tokens
- Maintenance windows and outages with impacted objects
- Planned changes to NetBox objects: preview, stale and conflict detection,
  explicit approval, confirmed and change-logged apply
- My tasks, NetBox notifications, e-mail reminders, REST and GraphQL APIs
- An integration API for other plugins (e.g. vulnerability remediation)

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
