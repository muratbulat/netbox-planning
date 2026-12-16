# Architecture

Status: design, for review before implementation. Target NetBox v4.7.6.

`netbox-planning` is a NetBox plugin providing planning boards, tasks,
milestones, a calendar, maintenance windows and outages, and planned
changes to NetBox objects with preview, conflict detection, approval and
audited application. Its implementation uses only NetBox's supported
plugin API.

Companion documents:

| Topic | Document |
|---|---|
| Models, fields, constraints | [DATA_MODEL.md](DATA_MODEL.md) |
| NetBox APIs used, verified at v4.7.6 | [NETBOX_EXTENSION_POINTS.md](NETBOX_EXTENSION_POINTS.md) |
| REST, GraphQL, feeds, Python service API | [API_SPECIFICATION.md](API_SPECIFICATION.md) |
| Pages, interactions, JS | [UI_UX_SPECIFICATION.md](UI_UX_SPECIFICATION.md) |
| Permissions, threat model | [SECURITY_AND_PERMISSIONS.md](SECURITY_AND_PERMISSIONS.md) |
| Tests | [TEST_STRATEGY.md](TEST_STRATEGY.md) |
| Supported versions | [COMPATIBILITY_MATRIX.md](COMPATIBILITY_MATRIX.md) |
| Milestones | [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md) |

## 1. Goals and non-goals

Goals:

1. Complete planning and calendar features (boards, tasks, milestones,
   calendar, maintenance windows, planned changes) wherever NetBox can carry
   them.
2. Feel like NetBox: generic list/detail/edit views, tables, filters,
   permissions, change log, journal, tags, custom fields, event rules,
   REST and GraphQL all behave as they do for core models.
3. No changes to NetBox core, no template overrides, no monkey-patching.
4. Air-gapped installation: every frontend asset ships in the wheel.
5. Safe change application: nothing is written to a NetBox object until a
   user with the right permission confirms an approved, conflict-checked
   change, and the write is change-logged under that user.
6. Clean integration points so independent plugins (first:
   `netbox-vulnerabilities`) can create and track work without a hard
   dependency in either direction.

Non-goals:

- A monitoring or alerting system (no alert silencing).
- A general ITSM/ticketing system (SLAs, customer portals, e-mail intake
  of tickets).
- Replacing netbox-branching. Planned changes are field-level edits tied
  to tasks; branching is whole-database staging. They can coexist (§8).
- Gantt charts and resource timelines (FullCalendar's premium views are not
  used).

## 2. System context

```mermaid
flowchart LR
    user([Operator / Planner / Approver]) -->|browser| nb[NetBox UI]
    client([Scripts, other plugins]) -->|REST / GraphQL| api[NetBox API]
    cal([Calendar apps]) -->|iCal feed token| feed[ICS endpoint]
    subgraph NetBox process
      nb --> plugin[netbox_planning]
      api --> plugin
      feed --> plugin
      plugin --> core[(NetBox core models: dcim, ipam, circuits, ...)]
      plugin --> extras[extras: Journal, Notification, Tag, EventRule]
      plugin --> changelog[core.ObjectChange]
    end
    plugin --> rq[(Redis / RQ)]
    worker[NetBox rqworker] --> rq
    worker --> plugin
    worker --> smtp([SMTP, optional])
    vuln[netbox_vulnerabilities, optional] -->|services API / REST upsert| plugin
```

The plugin runs inside the NetBox web and worker processes. It has no
daemon, no extra database and no runtime Python dependencies beyond what
NetBox installs.

## 3. Package layout

```
netbox_planning/
  __init__.py            PluginConfig (name, base_url "planning", min/max_version,
                         default_settings, user_preferences, ready())
  choices.py             ChoiceSets (DATA_MODEL §3)
  constants.py           closed groups, deny-listed models, limits
  models/                boards.py, tasks.py, links.py, maintenance.py,
                         changes.py, feeds.py
  querysets.py           TaskQuerySet (open, for_user, overdue, in_range)
  services/              business logic, the only place that writes
    boards.py            seed_statuses, copy templates
    tasks.py             create/update/move/link, closed_at, notifications hook
    calendar.py          feed assembly (shared by JSON, ICS, UI)
    ical.py              RFC 5545 serialisation
    planned_changes.py   plan, diff, stale/conflict checks, approve, apply
    diffing.py           field resolution and display values
    notifications.py     event types, recipients, delivery
    integration.py       stable public API for other plugins (§9)
  api/                   serializers.py, views.py, urls.py, filtersets reuse
  graphql/               schema.py, types.py, filters.py
  filtersets.py  forms/  tables.py  views/  urls.py
  navigation.py          PluginMenu
  template_content.py    PluginTemplateExtensions (object alerts, buttons, panels)
  object_views.py        register_model_view() of Tasks / Planned changes tabs
  widgets.py             MyTasksWidget (dashboard)
  jobs.py                system jobs (reminders, housekeeping)
  signals.py             receivers (journal mentions, closed_at, target deletes)
  search.py              SearchIndex for Board, Task, MaintenanceWindow
  templates/netbox_planning/...
  static/netbox_planning/
    js/board.js, js/calendar.js, js/drawer.js
    css/planning.css
    vendor/sortablejs/…, vendor/fullcalendar/…   (pinned, checksummed)
  migrations/
tests/                   unit, API, view, service, JS (optional)
```

Views, forms, serializers and HTMX endpoints call `services/*`; they never
duplicate business rules. Services take an explicit `user` and run inside
NetBox's change-logging context, so every write is attributed.

## 4. Key flows

### 4.1 Kanban move

```mermaid
sequenceDiagram
    participant B as Browser (SortableJS)
    participant V as POST /api/plugins/planning/tasks/{id}/move/
    participant S as services.tasks.move
    participant DB as PostgreSQL
    B->>V: {status, before_id?, after_id?}  (CSRF / token)
    V->>V: check change_task on task (ObjectPermission constraints)
    V->>S: move(task, status, before, after, user)
    S->>S: validate status.board == task.board
    S->>DB: select_for_update column, compute weight (gap or rebalance)
    S->>DB: save task (ObjectChange recorded)
    V-->>B: 200 {id, status, weight, card_html?}
    Note over B: on non-2xx the card returns to its origin and a toast shows the error
```

Weights use gaps of 100. Inserting between two neighbours takes the
midpoint; when no gap remains the column is renumbered in one transaction.

### 4.2 Plan, approve, apply a change

1. **Plan.** From a task (linked object → *Plan change*) or from an object
   page (*Plan change* button), the user picks a task and enters the new
   field values in a form generated from the target model's NetBox model
   form fields. `services.planned_changes.plan()`:
   - checks `view` on the target and `add_plannedchange`;
   - validates the payload through the target's **REST serializer**
     (`partial=True` for updates), exactly as a real write would;
   - strips secret fields; drops unchanged keys; refuses empty diffs;
   - stores `payload`, `before` (live values), `display` (labels,
     from/to);
   - links the target to the task (`TaskObject`) if not linked.
2. **Preview and conflicts.** The change page shows the diff against
   *live* values and three checks (§6): stale fields, overlapping open
   plans, schedule conflicts.
3. **Approve.** A user with the custom `approve` action on
   `netbox_planning.plannedchange` approves. With `allow_self_approval =
   False` (default) the author cannot approve their own change.
4. **Apply.** A user with `change` (or `add`) permission on the **target**
   opens the confirmation view, sees the final diff and any stale fields,
   ticks *overwrite* if needed, and confirms. Inside one transaction and
   NetBox's change-logging context the target serializer saves the payload;
   the target permission is re-checked after the write (rolls back if the
   object would leave the user's permitted scope); the change is marked
   `applied` with `request_id`; a journal entry is written on the target
   and on the task.

**As implemented (M6).** Details of §4.2 as built:

- The plan page is `planned-changes/plan/?object_type=&object_id=` (the *Plan
  change* button on the models of `object_tab_models` links to it, with the
  object page as return URL). It renders the target model's registered NetBox
  edit form (`register_model_view(model, "edit").form`) as the *target
  widgets* next to a field picker; only ticked fields become the payload.
  Password fields and names matching the secret pattern are not offered. The
  form is validated, never saved, and the payload is validated again by the
  target's REST serializer, which is the authority. There is no *Create a
  new task* option in the plan form yet: the task must exist.
- `plan()` also requires `view` on the task; an unknown, hidden or
  non-numeric target gives the same "You do not have permission to view this
  object, so no change can be planned for it." Related objects named in the payload must be visible to the
  planner (NetBox's own "Related object not found" message otherwise).
  Nothing is validated by writing: the serializer runs on a copy.
- Lifecycle writes (`approve`, `revoke`, `cancel`, `update`, `delete`,
  `apply`) lock the change row and re-check the permission on it, constraints
  included, then act. `approve`, `revoke` and the buttons shown come from
  `allowed_actions()`; the buttons are a convenience, the services check
  again on POST.
- `apply()` additionally refuses inside a netbox-branching branch, treats a
  *failed* approved change as retryable, runs the target write in its own
  atomic block under the applier's change-logging context (one ObjectChange
  on the target), stores `request_id`, writes the journal entries and sends
  `planned_change_applied` on commit. A target that rejects the payload or a
  related object that became invisible marks the change `failed` (`failure`)
  instead of raising.
- `object_summary()` feeds the object-page alert and the tab badge;
  `target_map()` feeds REST `map/`.

### 4.3 Calendar

`services.calendar.parse_query(params)` validates the request and
`services.calendar.collect(user, query)` returns the calendar sources, each
queryset restricted with `.restrict(user, "view")` (constraints included),
plus the subset the user may `change` (per-event `editable`). The REST
endpoint renders it as the documented JSON or as FullCalendar events; the
calendar page only loads the endpoint. The ICS feed (M5) will reuse it.

Implemented in M4: dated tasks, milestones, and maintenance windows and
outages (`kind=maintenance`). M6 adds planned changes (`kind=change`): the
visible changes (task and target viewable) in `planned`, `approved`, `failed`
or `applied` state, by effective date, at most 1000 per request;
`unavailable_kinds` is `[]`.

Maintenance windows overlap the range by `[starts_at, effective_end)`
(`MaintenanceWindowQuerySet.overlapping`, effective end `ends_at`, else
`etr`, else start + 1 h); the range bounds are midnights in the calendar
time zone and times are converted to it (DST-aware). Windows belong to no
board and have no assignee, team or task status, so a filter on any of
those leaves them out. Each window carries its schedule warnings, computed
by `services.conflicts.window_conflicts(user, windows)`; the page only
displays them. Windows are read-only on the calendar.

Dates and times. Ranges are half-open `[start, end)`. A task spans its start
date to its due date, both inclusive (a single date occupies that day);
all-day FullCalendar events get the exclusive end `due + 1 day`. A task is
timed only when the time of each date it has is set; resizing needs both
dates. Task dates and times are wall-clock values (`DateField`/`TimeField`
without a zone): they are sent without an offset and FullCalendar runs in
`UTC` mode so they display exactly as entered, unaffected by time zones and
DST. The calendar time zone (user preference `timezone`, else NetBox
`TIME_ZONE`) decides "today" and "now".

Rescheduling. Drag and resize call the normal `PATCH tasks/{id}/` and
`PATCH milestones/{id}/` endpoints with `If-Match` set to the event's
`etag` (NetBox's weak ETag from `last_updated`). NetBox re-checks the
object permission and its constraints, validates the model (`clean()`),
checks the ETag under a row lock (412 on a concurrent change) and records
the change in the change log as any API edit. The page asks for
confirmation first and restores the event on cancel or any error, with a
localized message for 400, 403, 404, 412 and network errors.

Schedule warnings (section 6) need maintenance windows, change freezes and
planned changes; none exists yet, so the calendar shows no warnings.

### 4.4 Notifications and reminders

Receivers and services emit planning events (assigned, queued, mention,
comment, due). Delivery creates NetBox `extras.Notification` rows for the
bell and, if enabled, e-mails rendered from plugin templates. Deliveries
run in a background job on the `low` queue; if the queue is unavailable
they run inline. A daily system job sends due
reminders.

## 5. Frontend

- Server-rendered NetBox templates; HTMX (bundled with NetBox) for partial
  updates: quick-add, inline property editors, drawer, board filter chips.
- Two vendored libraries, both MIT and loaded only on the pages that need
  them:
  - **SortableJS** for kanban drag-and-drop (≈45 kB min, no dependencies,
    touch support).
  - **FullCalendar** standard bundle (`index.global.min.js`) for month,
    week and day views. Premium plugins are not used.
- No CDN, no runtime build. `tools/vendor_assets.py` downloads pinned
  versions, verifies SHA-256 checksums and writes them to
  `static/netbox_planning/vendor/`; CI verifies the committed files against
  the lock file. Licences go to `THIRD_PARTY_NOTICES.md`.
- Dark mode via NetBox's Bootstrap CSS variables; no hard-coded colours
  except data-driven status/milestone colours with computed contrast.

### 5.1 Internationalization

- The plugin follows the NetBox interface language and has no language
  setting of its own. NetBox 4.7.6 activates the language with Django's
  `LocaleMiddleware`: the `django_language` cookie, which NetBox sets from
  the user's `locale.language` preference at login, otherwise the browser's
  `Accept-Language`, otherwise `DEFAULT_LANGUAGE`. Only languages in
  NetBox's `LANGUAGES` can be active.
- Django's gettext catalogs live in `netbox_planning/locale/<lang>/LC_MESSAGES/`.
  English is the source language (`en` has empty translations, which fall
  back to the msgid). Turkish (`tr`) is complete. The compiled `.mo` files are
  committed and shipped in the wheel and sdist, so installs need no gettext
  tools (air-gapped installs included).
- Python code uses `gettext_lazy` for declarations (models, forms, tables,
  filters, menu, choices), `gettext` at request time, and `gettext_noop` for
  module constants translated when raised. Plugin templates use `{% trans %}`
  / `{% blocktrans %}`; plugin JavaScript gets its strings from the server
  (localised data attributes or JSON), not from hard-coded literals.
- NetBox's own catalog (`LOCALE_PATHS`) takes precedence over plugin
  catalogs for identical msgids. Where NetBox's translation is wrong in a
  planning context (e.g. "Assignment" → "Ödev"), the plugin uses
  `pgettext_lazy("netbox_planning", …)` so its own entry applies.
- Stored values stay language-independent: choice values, API field names,
  URL paths, and the names of seeded default statuses ("Backlog", "To do",
  "In progress", "Done", which are user-editable data).
- Adding a language: `mkdir -p netbox_planning/locale/<lang>/LC_MESSAGES`,
  run `just messages`, translate the new `django.po`, run
  `just compilemessages`, and add `<lang>` to the catalog lists in
  `tests/test_i18n.py` and `tools/verify_release.py`. The language must also
  be one NetBox offers. No code changes are needed.
- `just compilemessages` calls `msgfmt` on the plugin catalogs only; Django's
  `compilemessages` would also recompile NetBox's catalogs under
  `LOCALE_PATHS`. Likewise `just messages` passes one `-l` per existing
  plugin language: `makemessages --all` would also create plugin catalogs
  for every language in `LOCALE_PATHS`.
- Calendar (M4): `calendar.js` reads all its messages from the page's JSON
  config (`json_script`, translated with `gettext` in the view).
  FullCalendar's own labels (month names, toolbar buttons, week numbers)
  come from the vendored `locales-all.global.min.js`, selected with the
  active NetBox language code, so a new NetBox language needs no calendar
  code either (unknown codes fall back to English).

## 6. Conflict detection

| Check | When | Result |
|---|---|---|
| **Stale target** | Preview and apply | Fields whose live value differs from `before`. Apply refuses unless *overwrite* is confirmed; overwritten values are recorded in `before`. |
| **Overlapping plans** | Plan, preview, approve | Other `planned`/`approved` changes on the same object touching the same keys; listed with their tasks. Warning, not a block. |
| **Schedule** | Preview, calendar | Effective date outside the task's maintenance window; target object impacted by another open window overlapping the date; effective date inside a `change_freeze` window; effective date in the past. Warning. |
| **Gone target** | Apply | Target deleted → apply fails closed ("The object this change targets has been deleted."). |

**As implemented (M4).** `services/conflicts.py` computes the maintenance
part of the schedule checks, used by the calendar feed and the window page
(*Schedule warnings* panel):

- `maintenance_overlap`: two open windows overlap in time and impact the
  same object.
- `outage_overlap`: as above, and at least one of them is an outage.

Only windows and impacts the user may view are compared, so a warning never
reveals a hidden window or object. Closed windows (§3 of the data model)
never conflict; intervals are half-open, so back-to-back windows do not.
Messages are translated when rendered.

**As implemented (M6).** The planned-change checks live in
`services/planned_changes.checks()` (not in `conflicts.py`;
`conflicts.UNAVAILABLE_CHECKS` is now empty). For a set of changes it returns
`{pk: {stale, stale_fields, conflicts}}`, with `conflicts` items typed
`overlap`, `past`, `outside_window`, `window`, `freeze` or `gone` (they replace
the planned codes `planned_change_overlap`, `planned_change_in_window` and
`planned_change_in_freeze`). Queries are batched per call, and other
changes, windows and impacts take part only if the viewer may view them.
They are computed on the detail page, `preview/`, the apply confirmation and
list requests with `?with_checks=true`; they are warnings and never block,
except the stale check, which blocks apply until *overwrite* is confirmed.
A *failed* change counts as open (shown, compared for stale values) but is
not compared for overlaps. Planning runs no overlap check of its own (the
warning appears on the change's page).

## 7. Configuration

`PLUGINS_CONFIG["netbox_planning"]` (defaults in `PluginConfig.default_settings`):

| Setting | Default | Purpose |
|---|---|---|
| `object_tab_models` | `["dcim.device", "dcim.site", "dcim.rack", "dcim.interface", "circuits.circuit", "ipam.prefix", "ipam.ipaddress", "ipam.vlan", "virtualization.virtualmachine"]` | Models that get the *Tasks* / *Planned changes* tabs, alerts and maintenance panel. Registered at startup. |
| `linkable_models` | `None` (all public models with an API) | Restrict linkable / impactable types. |
| `plannable_models` | `None` (all public models with an API, minus the deny-list) | Restrict plannable types. |
| `require_approval` | `True` | Changes must be approved before apply. |
| `allow_self_approval` | `False` | Four-eyes rule. |
| `column_page_size` | `100` | Cards rendered per column before "show more". |
| `calendar_max_days` | `800` | Maximum feed range in days. |
| `email_notifications` | `True` | Send e-mail when NetBox `EMAIL` is configured and the user opted in. |
| `default_email_language` | `None` | E-mail language for users without their own choice (`"en"`, `"tr"`); `None` = their NetBox language. |
| `reminder_lookahead_days` | `7` | Due-reminder window. |

## 8. Relationship to other plugins

| Plugin | Relationship |
|---|---|
| netbox-branching (NetBox Labs; *Limited Use* licence, not open source) | Branching stages every change-logged plugin model by default. Planning data (boards, tasks, windows, planned changes) is coordination data and must stay in **main**: when branching is installed, `ready()` registers a branching resolver (guarded by `apps.is_installed`, called through its public API, no code copied) that excludes `netbox_planning` models; the docs also give the `exempt_models` setting. v1 refuses to apply a planned change while a branch is active ("Switch to main to apply planned changes."). A later "branch mode" may link a change to a branch and gate its merge. |
| netbox-change-control, netbox-change-approval | Overlapping approval workflows. When installed, document how to exempt `netbox_planning.*` from their gates (avoid double approval). Deferring our approval to them is a post-1.0 option. |
| netbox-notices (jsenecal) | Overlaps on provider maintenance (its events require a provider). netbox-planning keeps its own `MaintenanceWindow` for internal work and impacts on any object; a later read-only calendar adapter shows netbox-notices events when installed. GraphQL names are prefixed to avoid its `maintenance`/`impact` fields. |
| netbox-calendar (mattivaisanen) | Its `calendar` URL prefix is avoided (we use `planning`). |
| netbox-vulnerabilities (planned) | Consumer of the integration API (§9). |

Calendar adapters for other plugins (post-1.0) use an import-free registry:
an adapter is registered only if `apps.is_installed(<app>)` and reads the
other plugin's models through `apps.get_model()`.

## 9. Integration API for other plugins

Other plugins integrate through three stable surfaces, versioned by
`netbox_planning.integration.API_VERSION` (semantic versioning, independent
of the package version):

1. **Python services** (`netbox_planning.integration`):
   `ensure_task(source, external_id, *, board, title, ...)` (idempotent
   upsert), `link_objects(task, objects)`, `add_reference(task, scheme,
   identifier, url=None)`, `schedule_maintenance(...)`, `find_tasks(...)`.
   All take an explicit `user` for permission checks and attribution.
2. **REST**: `POST /api/plugins/planning/tasks/upsert/` keyed by
   (`source`, `external_id`); `references` and `object links` endpoints;
   filters `?reference=CVE-2026-1234`, `?source=`.
3. **Django signals**: `task_created`, `task_status_changed`,
   `task_closed`, `planned_change_applied`, sent after commit.

A consumer detects the plugin with
`django.apps.apps.is_installed("netbox_planning")` and imports the
integration module lazily, so both plugins install and run independently.
netbox-planning never imports a consumer.

## 10. Architectural decisions

| # | Decision | Alternatives considered | Reason |
|---|---|---|---|
| AD-1 | Server-rendered NetBox views + HTMX; JS only for kanban and calendar | React SPA embedded in a page | Consistency with NetBox, permissions in templates, no build chain, smaller attack surface |
| AD-2 | SortableJS for drag-and-drop | Native HTML5 DnD; dragula | Touch support, small, MIT, maintained, no deps |
| AD-3 | FullCalendar standard (MIT) | Hand-written grid | Month/week/day, drag, timezones and accessibility in one MIT bundle; ~6× less code to own |
| AD-4 | Tags as labels | Separate `TaskLabel` model | NetBox tags already do colour, weight, filtering, API |
| AD-5 | `users.Group` as team | Plugin `Team` model | NetBox groups already drive permissions and membership |
| AD-6 | Template statuses = `TaskStatus` with `board=NULL` | `is_default` flag on board columns | One concept, no dedupe pass, clear UI ("Default columns") |
| AD-7 | Planned changes validated and applied through the target's REST serializer | Model form; raw `setattr` | Same validation as API writes, works for plugin models, handles M2M and tags |
| AD-8 | Approval as a custom ObjectPermission action `approve` | Separate approver group setting | Native permission model, constraints apply, auditable |
| AD-9 | Plugin-owned, hashed, read-only feed tokens for iCal | NetBox API token in the URL | Calendar URLs leak (sync services, logs); a leaked feed token exposes read-only calendar data and is revocable separately |
| AD-10 | NetBox core notifications + optional e-mail | Plugin bell | Bell, read state and subscriptions already exist in core |
| AD-11 | Daily reminders as a NetBox system job | cron / systemd timer | No host configuration; visible in *Jobs* |
| AD-12 | Generic FK to `core.ObjectType` with integer ids | String labels + UUID | NetBox convention; joins and permission checks work |
| AD-13 | Integration via `source`/`external_id` + `TaskReference` | Plugin-specific FKs | Keeps netbox-planning unaware of consumers |
| AD-14 | FullCalendar **6.1.x** standard bundle (pinned, currently 6.1.22) | 7.1.x | 6.1 ships one ~285 kB file with CSS and no Temporal polyfill; 7.x is ~957 kB with separate theme CSS. Revisit when 6.1 stops receiving fixes. |
| AD-15 | Planning models excluded from netbox-branching; apply refused inside a branch | Let tasks branch | Tasks and approvals must be visible to everyone regardless of branch; avoids merge conflicts on coordination data |
| AD-16 | Prefixed public names: GraphQL `planning_*`, event types `netbox_planning.*`, CSS `.nbp-*` | Unprefixed | Avoid collisions with netbox-notices and others |
| AD-17 | Custom event types registered at module import time | In `ready()` | Event-rule form captures choices at import (finding from netbox-maintenance-device) |
| AD-18 | Parent visibility in querysets: `restrict()` of Task, Milestone, TaskStatus, TaskObject, TaskReference and PlannedChange adds an `IN (subquery)` on the parent's own restricted queryset (`querysets.parent_scope`) | Constraints on every child permission; per-row checks in views; database row-level security | One rule for every path (list, API, GraphQL, calendar, search, export, counts, feeds); the database applies it before pagination; administrators decide the audience once, on the board, and child permissions can stay unconstrained. It only removes rows and never grants an action. |
| AD-19 | Workspaces use NetBox's native `Owner` on `PrimaryModel` (`owner`, `Owner.users`, `Owner.user_groups`, `OwnerGroup`); no new model, no migration; the kind (personal, team, shared, custom, no members, owner not set) is computed from the membership | A plugin `Workspace` model with its own members; a boolean "private" flag | NetBox already has owners and permission constraints that traverse them (`owner__users`, `owner__user_groups__user`), directory-group mirroring fills groups, and a second membership model would diverge from the permissions that actually decide access. Labels describe membership and never claim privacy. |
| AD-20 | The ownership policy (team membership, `create_personal`, `share`, `transfer`) is a `post_save` receiver on Board for requests, with three custom ObjectPermission actions registered by `register_model_actions` | Form and serializer validation; checks in each view | The policy must hold for the form, REST, bulk edit, CSV import and clone alike and use the saved row inside the request's transaction, like NetBox's own add/change check; scripts and migrations stay trusted. See NETBOX_EXTENSION_POINTS A26. |
