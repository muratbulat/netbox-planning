# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [0.0.1] - Unreleased

### Added
- Research on Danbyte Planning & Calendar (v0.20.0) and competing NetBox plugins.
- Architecture and implementation specification under `docs/architecture/`.
- Development scaffold: packaging, plugin configuration without models, test runner,
  CI, PyPI publishing workflow and pre-commit configuration.
- M1 core planning: boards (with automatic status seeding from default
  statuses), board-specific task statuses, milestones, tasks (priority,
  assignees, NetBox groups as teams, NetBox tags as labels, dates and times,
  integration `source`/`external_id`), links from tasks to any NetBox object
  and external references (CVE, GHSA, advisories, tickets, URLs).
- Standard NetBox list, detail, create, edit, delete, import, bulk edit and
  bulk delete views, filters, global search, navigation menu "Planning" and
  REST API endpoints under `/api/plugins/planning/`.
- Permission enforcement: object permissions with constraints (e.g. per
  tenant), restricted selectors and API references, counts and exports that
  never include hidden objects, and links only to objects the user can view.
- Internationalization: the plugin follows the NetBox interface language
  (Django `LocaleMiddleware`: the user's NetBox language preference, otherwise
  the browser's language). Catalogs for English (source) and Turkish under
  `netbox_planning/locale/`, compiled `.mo` files shipped in the wheel and sdist.

### Fixed
- Task add and edit forms now show the Description field (M1 browser
  verification, D1).
- Linked objects and references are titled as in the navigation menu
  ("Linked Objects", "References") instead of "Task Objects" and "Task
  References" (D2). Only display names changed; models, API and URLs are
  unchanged and no migration is needed (NetBox ignores verbose-name changes).
- Edit forms no longer show a Help button that led to a 404: the plugin ships
  no NetBox model documentation (D3).
- Boards that have tasks can be deleted again; previously the delete was
  refused because Task→TaskStatus was `PROTECT` (D4). It is now `RESTRICT`
  (migration `0002`, no schema change): a status that tasks still use can
  only go with its board.
