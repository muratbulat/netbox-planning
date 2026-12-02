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
