# Competing and adjacent NetBox plugins

Status: research. Collected on 2026-12-02 against NetBox 4.7.6, from
shallow clones of each repository (read, never run or installed).
No code from these plugins is copied into netbox-planning; patterns are
re-implemented. netbox-branching's licence forbids copying its code.
Tags: **[code]** = read in the source, **[readme]** = README or docs, **[registry]** = GitHub API, PyPI or npm.
Stars and dates come from the GitHub API on 2026-12-02 [registry].

**Corrections to the brief and to the earlier notes:**
- "netbox-notices" is **jsenecal/netbox-notices**. It is a hard fork and rewrite of jasonyates/netbox-circuitmaintenance, with no upgrade path [readme]. The repo jasonyates/netbox-notices does not exist (404) [registry]. jasonyates/netbox-circuitmaintenance still exists separately (69★, last commit 2026-02-15, v0.8.0, `base_url="maintenance"`, `min_version="4.4"`) [registry][code].
- **netbox-branching is NOT open source.** Its LICENSE.md is the "NetBox Limited Use License 1.0": internal use only, no redistribution, and competitive restrictions [code]. GitHub reports it as `NOASSERTION`. The earlier note "Vendor (OSS)" is wrong.
- The notices README badge says AGPL-3.0, but LICENSE and the GitHub API say **Apache-2.0** [code][registry].

---

## 1. netbox-notices (jsenecal) — maintenance and outage events with impacts on any object

- **Repo:** https://github.com/jsenecal/netbox-notices · **Licence:** Apache-2.0 (LICENSE) · **Stars:** 21 · **Last push:** 2026-12-01 · **Release:** v1.4.0 (2026-10-29), PyPI `netbox-notices` 1.4.0 [registry]
- **NetBox support:** `min_version="4.5.0"`, no `max_version` [code `notices/__init__.py`]. The README promises 4.5–4.7 [readme].
- **Plugin identity:** `name="notices"` (so the app_label is `notices`), `base_url="notices"`, `graphql_schema="graphql.schema.schema"` [code].
- **Settings:** `allowed_content_types` (default `circuits.Circuit`, `dcim.Device`, `dcim.PowerFeed`, `dcim.Site`), `ical_past_days_default`, `ical_cache_max_age=900`, `event_history_days`, `auto_generate_notifications` [code `constants.py`, `__init__.py`].

**Models** [code `notices/models/events.py`, `models/messaging.py`]
- `BaseEvent` (abstract NetBoxModel) has these fields:
  - `name` (provider event ID)
  - `summary`
  - **`provider` FK → circuits.Provider, required**
  - `start`
  - `original_timezone`
  - `internal_ticket`
  - `acknowledged`
  - `impact` (text)
  - `comments`
- `Maintenance(BaseEvent)` adds:
  - `end` (required)
  - `status`: TENTATIVE / CONFIRMED / CANCELLED / IN-PROCESS / COMPLETED / RE-SCHEDULED / UNKNOWN. These are the BCOP/circuit-maintenance-parser values.
  - `replaces` (self FK, for reschedules)
  - GenericRelations `impacts` and `notifications`
- `Outage(BaseEvent)` adds:
  - `reported_at`
  - `end` (optional)
  - `estimated_time_to_repair`
  - `status`: REPORTED / INVESTIGATING / IDENTIFIED / MONITORING / RESOLVED
  - `end` is validated as required when the status is RESOLVED.
- `Impact` has these fields:
  - a GFK `event` (to Maintenance or Outage)
  - a GFK `target` (any allowed content type)
  - `impact`: NO-IMPACT / REDUCED-REDUNDANCY / DEGRADED / OUTAGE
  - cached M2M `sites` and `locations`, filled by a **resolver registry** [code `resolvers.py`, `signals.py`]

  It is unique on (event, target). `to_objectchange()` sets `related_object=self.event`, so impact changes appear in the event's changelog. Impacts are frozen once the event is COMPLETED, CANCELLED or RESOLVED.
- `EventNotification` stores a received raw e-mail: `email` (binary), body, subject, from and received.
- Outgoing messaging:
  - `NotificationTemplate` has Jinja subject/body/css/headers/ical templates, `granularity` (per_event / per_tenant / per_impact), `contact_roles`, priorities and `extends`.
  - `TemplateScope`
  - `PreparedNotification` has the status draft→ready→sent→delivered/failed, `approved_by`/`approved_at`, `recipients` JSON, `ical_content` and `rendered_hash`.
  - `SentNotification` is a proxy.
  - The state machine is in `validators.py` [code]. Approval is one-way and a retry goes back through approval [readme `docs/messaging/workflow.md`].

**UI** [code]
- Server-rendered NetBox generic views. URLs use `get_model_urls()` and `register_model_view` (`notices/urls.py`).
- **Calendar:** FullCalendar **v6.1.19 Standard Bundle**, **vendored** at `static/notices/js/fullcalendar/index.global.min.js` (284 KB) with its MIT LICENSE.txt. There is no CDN and no build step. The CSS is bundled in the JS. `index.min.css` is just a stub comment.
  - `calendar.js` fetches events from the plugin's own REST API (`/api/plugins/notices/maintenance/?end__gte=…&start__lte=…&limit=0`).
  - It sets `display:'none'` and draws its **own event layer** (`renderEventLayer`), because long multi-day maintenances overlapped badly with FullCalendar's row stacking. Design notes are in `docs/superpowers/specs/2026-10-28-long-maintenance-calendar-design.md`.
  - The views are dayGridMonth and dayGridWeek only. Clicking an event opens a Bootstrap modal.
  - Dark mode is handled by hand: `[data-bs-theme="dark"] .notices-band {…}` with `color-mix()` on a per-event CSS variable (`calendar-overrides.css`).
  - The JS **hard-codes `/plugins/notices/...` and `/api/plugins/notices/...`**, which breaks under a NetBox `BASE_PATH` (an anti-pattern to avoid).
- There is a dashboard widget `UpcomingMaintenanceWidget` (`widgets.py`). A calendar widget exists in the code but is commented out.
- Template extensions add event-history tabs or panels to every allowed content type (built dynamically, `template_content.py`) and an events panel to Provider.
- There is a timeline view (`timeline_utils.py`) and quick actions: acknowledge, reschedule (creates a new event with `replaces`), in-progress/complete, and cancel.

**iCal** [code `views.py:513`, `ical_utils.py`]
- Feed at `/plugins/notices/ical/maintenances.ics`, built with the `icalendar>=5` library.
- **Authentication accepts the user's normal NetBox API token in the URL** (`?token=`, v1 and v2 `nbt_` formats), an Authorization header, or the session. It falls back to anonymous if `LOGIN_REQUIRED=False`.
- Proper HTTP caching:
  - an ETag from count, last-modified and params
  - a careful `feed_last_modified()` that also accounts for deletes (via ObjectChange), impact and provider updates, and rows ageing out of the window
  - Django's `get_conditional_response` for 304s
- Filters: `past_days`, `provider`, `status`, `duration_min` and `duration_max`. `?download=1` returns an attachment.

**E-mail parsing:** none in the plugin itself [readme]. Ingestion is external. `integrations/aws-ses/` holds AWS SAM Lambda functions (inbound, outbound, tracking) that POST to the REST API, and NTC's circuit-maintenance-parser is suggested [code tree][readme `docs/parsers.md`].

**API:** full REST API (`api/`) and **GraphQL**. Its GraphQL type and field names are `MaintenanceType`, `OutageType`, `ImpactType`, `maintenance`, `maintenance_list`, `outage`, `impact`, `impact_list` and so on [code `graphql/types.py`, `graphql/schema.py`].

**Jobs:** no JobRunner or system jobs. Notification drafts are generated from signals (`auto_generation.py`), and delivery happens outside the plugin [code].

**Reusable patterns**
- A content-type allowlist plus a site/location resolver registry with cached M2Ms, so you can filter by site anything that touches it [code `resolvers.py`, `checks.py` warns when a type has no resolver].
- `to_objectchange()` re-parenting child rows into the parent's changelog.
- An iCal ETag and Last-Modified algorithm worth copying, including the delete and window-exit edge cases.
- Excluding broken auto-registered changelog/journal routes for child-only models (`urls.py::_impact_object_urls`).
- A draft→ready→sent state machine with approval stamps for outgoing messages.

**Gaps relative to netbox-planning**
- Every event **must have a circuits Provider**. It is provider-notice oriented, not internal change windows.
- No tasks, boards, assignees, teams or milestones.
- No planned data changes.
- No recurrence.
- No per-user feed tokens: it reuses API tokens in URLs, a security weakness.
- No change freeze.

**Conflict and interop**
- Different app_label and base_url, so there is no URL clash.
- **GraphQL clash risk:** if netbox-planning names a GraphQL type `MaintenanceType`/`ImpactType` or a query field `maintenance`/`impact`/`outage`, the merged NetBox schema will collide. Prefix ours (e.g. `planning_maintenance_window`, `PlanningMaintenanceWindowType`).
- Conceptually, its Maintenance and Outage overlap our "maintenance windows & outages with impacted objects". Recommended interop is **optional, soft integration:**
  - When `notices` is installed, show notices' Maintenances and Outages as a read-only source on our calendar. Read through its REST/ORM via `apps.is_installed('notices')`, without importing at module level.
  - Allow a planning Task or Change to link to a notices `Maintenance` through our generic "linked object" GFK. It already works if we allow any content type.
  - Optionally offer "create internal window from provider maintenance".
  - Do NOT re-model provider notices (provider, ETR, raw e-mail, BCOP statuses). Position netbox-planning as *internal* planned work.

## 2. netbox-maintenance-device (diegogodoy06) — recurring preventive maintenance per device/VM

- **Repo:** https://github.com/diegogodoy06/netbox-maintenance-device · **Licence:** Apache-2.0 (LICENSE; the API says NOASSERTION) · **Stars:** 33 · **Last commit:** 2026-11-04 · **Release:** v1.4.6 (2026-11-04), PyPI 1.4.6 [registry][code]
- **NetBox support:** `min_version='4.4.0'`, `max_version='4.7.99'`, `base_url='maintenance-device'` [code `__init__.py`]

**Models** [code `models.py`]
- `MaintenancePlan` has these fields:
  - `device` FK or `virtual_machine` FK (exactly one)
  - `name`
  - `description`
  - `maintenance_type` (preventive/corrective)
  - `frequency_days` with `frequency_unit` (days/weeks/months/quarters/years)
  - `start_date`
  - `anchor_date` (calendar anchoring, to avoid drift)
  - `is_active`
  - `last_notified_date`
- `MaintenanceExecution` has these fields:
  - `maintenance_plan` FK
  - `scheduled_date`
  - `completed_date`
  - `status` (scheduled/…)
  - `notes`
  - `technician` (**free-text CharField, not a User FK**)
  - `completed`

**UI:** server-rendered templates with inline `<script>` blocks, and one static JS file (`plan_target_toggle.js`). There is no calendar library: the "calendar" is a list-based Upcoming/Overdue dashboard. Device and VM tabs come from `PluginTemplateExtension` (`template_content.py`). Translations are EN/PT-BR [code][readme].

**API:** REST with custom `@action`s: schedule, complete, cancel, plus statistics, overdue and upcoming lists (`api/views.py:278-506`), with custom permission classes. **No GraphQL** [code].

**Jobs:** `@system_job(interval=DAILY) CheckMaintenanceJob` fires the custom event `maintenance_due` with de-duplication through `last_notified_date` [code `jobs.py`].

**Reusable patterns** [code]
- **Custom NetBox event types**: `maintenance_due`, `maintenance_scheduled` and `maintenance_completed` are registered into `registry['event_types']` **at module import time, not in ready()**. The comment in `__init__.py` explains that `EventRuleForm` captures its choices on first import of `extras.forms`, so types registered later disappear from the Event Rule form when another plugin loads first. A `_LazyEventType` subclass fixes `__str__` on lazy text. **Directly relevant to our notifications.**
- `events.py::fire_event()` pushes a custom event into NetBox's event-rule pipeline. Inside a request it uses the request queue; in background jobs it flushes immediately. It handles 4.4/4.5 vs 4.6+ signature differences, so event rules, webhooks and scripts can react to plugin events.
- Calendar-anchored recurrence (`anchor_date`).

**Anti-pattern:** `database_healer.py` runs raw SQL to "heal" orphan tables.

**Gaps:** single object type (Device/VM), no tasks or boards, no impacts beyond the one object, no iCal, no calendar UI, and no user assignment.

**Conflicts:** none. Its model names (`MaintenancePlan`, `MaintenanceExecution`) differ from any likely names of ours. Avoid a `base_url` of `maintenance-device`. A plan's next due date could be a read-only calendar source.

## 3. netbox-branching (NetBox Labs) — staging changes in schema-per-branch

- **Repo:** https://github.com/netboxlabs/netbox-branching · **Licence: NetBox Limited Use License 1.0 (source-available, not OSI)** [code `LICENSE.md`] · **Stars:** 160 · **Last commit:** 2026-11-30/12-01 · **Release:** v1.2.4 (2026-11-20) [registry]
- **NetBox support:** `min_version='4.7.0'`, `max_version='4.7.99'`. The 1.2.x line is 4.7-only because 4.7 replaced MPTT with ltree [code `__init__.py`, `COMPATIBILITY.md`]. It needs `DATABASES` wrapped in `DynamicSchemaDict` and `BranchAwareRouter` [code].

**How it works** [code]
- Each Branch is a separate PostgreSQL schema (`schema_prefix='branch_'`).
- The active branch comes from the `?_branch=` query parameter, the `active_branch` cookie or the `X-NetBox-Branch` header, set by `BranchMiddleware`.
- `activate_branch(branch)` is a context manager (`utilities.py:146`).
- Changes made inside a branch are ordinary `ObjectChange` rows in the branch schema. Merge replays them into main (`models/changes.py::ObjectChange.apply/undo`). It has iterative and squash strategies (`merge_strategies/`), revert, sync (main→branch) and migrate.
- Long operations are JobRunners: provision, sync, merge, revert and migrate. `@system_job` runs auto-archive daily and stuck-branch recovery hourly (`jobs.py`).

**Models**
- `Branch(PrimaryModel)` has these fields:
  - `name`
  - `owner`
  - `schema_id`
  - `status`: new, provisioning, ready, syncing, migrating, merging, reverting, merged, archived, pending-migrations, failed
  - `last_sync`
  - `merged_time`
  - `merged_by`
  - `merge_strategy`
- `BranchEvent` is the branch's audit log.
- `ChangeDiff` has these fields:
  - `branch`
  - `object_type` and `object_id`
  - `object_repr`
  - `action`
  - **`original` / `modified` / `current` JSON**
  - `conflicts` ArrayField
- `AppliedChange` [code `models/branches.py`, `models/changes.py`]

**Conflict detection** (`ChangeDiff._update_conflicts`, `models/changes.py:340`) is a **three-way per-field compare**. For an update, a field conflicts if `original != modified`, `original != current` and `modified != current`. If the object was deleted in main, every modified field conflicts. For a delete, any field where `original != current` conflicts. Counter-cache fields are stripped for updates. Merging with conflicts requires `acknowledge_conflicts` [readme `docs/rest-api.md`].

**Plugin model support** [code `utilities.py:221-300`, `constants.py`]
- `supports_branching(model)` returns True for **every model with `ChangeLoggingMixin`, which includes all other plugins' NetBoxModels**, unless the model is in `EXEMPT_MODELS` (core.*, extras.eventrule, notificationgroup, …, `netbox_branching.*`, `netbox_changes.*`) or in the operator setting `exempt_models`.
- Plugins can call **`register_branching_resolver(fn)`** and return False to keep their own models in main. netbox-change-approval does exactly this (`branching.py:83-87`).
- The "branching" model feature is registered via `register_model_feature`.
- **Consequence for us:** without a resolver, creating a Task or Board while a branch is active would store it *in the branch schema*. It would be invisible in main and merged later. We must register a resolver, or document `exempt_models: ['netbox_planning.*']`.

**Extension hooks**
- Signals `pre_/post_` × provision, deprovision, sync, migrate, merge and revert (`signals.py`).
- `Branch.register_preaction_check(func, action)`, plus settings `merge_validators` and others. These return a `BranchActionIndicator`, and a False result **blocks the merge and hides the button** (`models/branches.py:369, 512`).
- Event types `branch_provisioned/synced/merged/reverted/deprovisioned` (`events.py`).

**Gaps:** no approval or review (that is netbox-changes or community plugins), no scheduling of merges, and no calendar.

**What this means for our "planned changes"**
- We can **defer to branching when it is installed**: a "Change" (our planned-change container) can link to a Branch, show its ChangeDiffs and conflicts, require our approval via a `merge` preaction check, and schedule the merge job inside a maintenance window.
- We should not implement schema-level staging ourselves. Our lightweight mode stores field-level `{field: {old, new}}` deltas, like change-approval does, and applies them with stale detection using the same three-way rule as `_update_conflicts`.
- Licence: we must not copy branching code. Calling its public API at runtime is fine.

## 4. Change management / approval plugins

### 4a. NetBox Labs "NetBox Changes" / Change Management (`netbox_changes`) — commercial
- Docs: https://netboxlabs.com/docs/changes/ [readme]. The blog post "changes-v1-governance-layer" (14 May 2026) says it "reaches v1.0" and **"is a Pro and Premium feature"**, available in NetBox Cloud and Enterprise [readme]. It is not open source; there is no public repo or PyPI package (PyPI `netbox-changes` and `netboxlabs-netbox-changes` both return 404) [registry]. The changelog says NetBox 4.5.2 is the minimum [readme, search snippet].
- Concepts [readme]:
  - Change Policy with rules (min reviews, reviewer groups or users)
  - Change Request created from a branch (name, policy, priority, summary; statuses draft → needs review → approved → completed)
  - Reviews that go **stale when the branch changes**
  - per-change comments
  - `protect_main`, which blocks direct writes to main
  - no merge without an approved CR
- The docs mention no scheduling or maintenance windows [readme].
- The branching code exempts `netbox_changes.*` [code `netbox-branching/constants.py:77`].

### 4b. netbox-change-control (antoinekh) — open-source equivalent of 4a
- **Repo:** https://github.com/antoinekh/netbox-change-control · **MIT** · **24★** · created 2026-08-27, last push 2026-11-25 · **v0.9.0** (2026-11-25), PyPI `netbox-change-control` 0.9.0 [registry]
- `name='netbox_change_control'`, `base_url='change-control'`, `min_version='4.7.6'`, `max_version='4.7.99'`. It needs netbox-branching ≥1.2.2 [code][readme].

**Models** [code `models/*.py`]
- `ChangeRequest(PrimaryModel)` has these fields:
  - `branch` (one-to-one)
  - `ref`
  - `title`
  - `status`: draft, needs-review, approved, rejected, completed, abandoned
  - `priority`
  - `requester`
  - **`scheduled_start` / `scheduled_end` (a change window)**
  - **`auto_merge`**
  - cached conflict and gate flags
  - M2M `policies`
- `Policy` has `object_types`, JSON `conditions` and `weight`. `PolicyRule` has `min_reviews`, groups and users.
- `Review` has a decision and a comment.
- `MergeCheck` holds a pending/running/success/failure status, can be posted by CI over REST, and supports built-ins such as no-conflicts, not-stale and threads-resolved.
- `ChangeComment` is threaded and per-ChangeDiff.
- `HistoryEntry` and `MergedChange` keep a frozen before/after record.

**Mechanics** [code]
- `Branch.register_preaction_check(require_approved_change_request, 'merge')` in `ready()` (`__init__.py`, `validators.py`).
- A `pre_merge`/`pre_revert` receiver implements `protect_main` (`receivers/protect_main.py`).
- `@system_job AutoMergeJob` runs every `auto_merge_interval` minutes (default 10) and **merges approved CRs when their change window opens**. It records "window closed" when a window is missed (`automerge.py`, `jobs.py`).
- NetBox notifications go to reviewers.

**UI and API:** server-rendered templates with no JS libraries, REST API, no GraphQL [code].

**Overlap with us:** HIGH for "planned change + approval + apply in window" *when branching is used*. Recommendation: **don't compete**. Integrate instead: show their CRs' `scheduled_start/end` on our calendar, and link Tasks to their ChangeRequest or Branch objects through our GFK.

### 4c. netbox-change-approval (mattivaisanen) — branch-less approval queue
- **Repo:** https://github.com/mattivaisanen/netbox-change-approval · Apache-2.0 · **0★** · created 2026-10-21, last commit 2026-12-01 · v0.5.6, not on PyPI (installed from git) [registry][code]
- `name='netbox_change_approval'`, `base_url='change-approval'`, `min_version='4.7.0'` [code]

**How it works** [readme][code]
- It gates **every NetBoxModel** (including other plugins' models, so ours too) via a NetBox custom validator (`validators.ApprovalGateValidator`) plus a delete signal (`gating.py`).
- Edits and deletes are queued instead of written. Creates are written and marked pending.

**Models** [code `models.py`]
- `ApprovalRule` has these fields:
  - content_type
  - JSON constraint
  - approver_group
  - required_approvals
  - require_reason
  - expire_after_days
- `ChangeRequest` has these fields:
  - GFK object
  - action
  - **`diff` JSON `{field:{old,new}}`**
  - status
  - revision
  - **`scheduled_for`** ("Apply at")
  - expires_at
  - batch_id
- `ChangeRequestApproval`, `ChangeRequestComment` and `ApproverAbsence` (stand-ins)

**Mechanics** [code]
- `scheduling.py` applies approved requests at `scheduled_for` in a 5-minute background job. It uses `NetBoxFakeRequest` so that the changelog and event rules fire.
- **Stale detection:** `serialization.conflicts_for()` compares the stored `old` values with the current object, and a conflict drops the schedule and notifies people (`approvals.py:107`).
- `branching.py` keeps its own tables in main via `register_branching_resolver` and disables gating inside branches and during merges.

**Overlap:** VERY HIGH with our "planned changes recorded against objects, applied later, with stale detection and approval". It is new, has 0 stars and one author, but is feature-rich.

**Conflict risk:**
- If both are installed, its validator will gate *our* models' edits, such as moving a kanban card. Operators would need an auto-approve rule for `netbox_planning.*`. Document this.
- Our own apply-later job would itself be gated unless it runs as a user with `bypass_approval`.

### 4d. Others
- **netbox-branch-review** (PyPI 0.2.0, chale1342). The GitHub repo returns 404, so it is gone or private. It offers a change-request and two-approval merge gate on branching [registry][search snippet]. Unmaintained.
- **hermes-plugin-netbox** (1★) is agent-oriented and experimental. See the earlier notes.

## 5. Other directly relevant plugins

### 5a. netbox-calendar (mattivaisanen) — **closest competitor for calendar, windows and notifications**
- **Repo:** https://github.com/mattivaisanen/netbox-calendar · Apache-2.0 · **0★** · created 2026-11-03, last commit 2026-12-01 · v0.1.1, not on PyPI [registry][code]
- `name='netbox_calendar'`, **`base_url='calendar'`**, `min_version='4.7.0'`, `dependencies = []` (no icalendar library, so the ICS is hand-written in `ical.py`) [code]

**Models** [code `models.py`]
- `EventType` has these fields:
  - icon
  - default_duration
  - **`change_freeze`**
  - notify_* flags
  - notify_group
  - send_email
- `EventRole` has `can_edit`, `notify` and `weight`.
- `Event` has these fields:
  - title
  - type
  - status
  - impact
  - start, end, all_day
  - owner
  - **`rrule`**
  - **a rule-based target**: `filter_object_type` + `filter_query`, plus M2M regions, site groups, sites and locations, so "role core at site dc-2" covers devices added later
- `EventObject` is a GFK link with an `exclude` flag.
- `EventPerson` holds a user, group or contact with a role.
- `OccurrenceChange` skips or moves one occurrence and requires a reason.
- **`FeedToken`** is a per-user iCal secret stored hashed plus encrypted, with a reset option.
- `SentNotice` de-duplicates reminders.
- `CalendarConnection` handles per-user sync to Outlook, Google or CalDAV (`sync/*.py`).
- `PluginSetting` holds settings stored in the database.

**UI** [code]
- A **server-rendered month grid** with CSS grid and Tabler variables (`var(--tblr-border-color)` and so on) in `month.html`. There is **no JS calendar library**.
- Also a timeline, an Upcoming widget, a "running now" banner on objects, and a change-freeze banner in the top bar (`template_content.py`).
- It uses htmx from NetBox core for tables and modals.

**Jobs:** `@system_job(interval=5) CalendarNoticesJob` sends reminders and start/end notices, and `CalendarSyncJob` runs every 60 minutes [code `jobs.py`].

**Integration:** an optional, import-free integration with netbox-change-approval shows its `scheduled_for` requests on the calendar (`integrations.py`).

**Overlap:** HIGH for calendar, maintenance windows, impacted objects, change freeze, iCal and notifications. It has no tasks, kanban, milestones or planned changes.

**Conflicts:**
- **The `base_url` `calendar` and the nav label "Calendar".** Our base_url should be `planning`, with menu items like "Planning → Calendar".
- No model clash (different app_label).
- No GraphQL, so no schema clash.

### 5b. ADESTIS-Netbox-Maintenance-Management (an-adestis)
- Repo: https://github.com/an-adestis/ADESTIS-Netbox-Maintenance-Management · Apache-2.0 · 0★ · last commit 2026-05-28 · v1.0.2. It is a GitLab mirror with a boilerplate README [registry][readme].
- Models: `MaintenanceWindows` (recurrence type, weekdays, week_in_month, start/end day), `MaintenancePlans`, `MaintenanceActions`, `MaintenanceTasks` (status, FK to action and window) and `MaintenancePlannedActions` [code `models/*.py`].
- **Conflict:** `base_url='maintenance'`, the same as jasonyates' circuitmaintenance, so the two cannot be installed together. There is no min/max_version. Low quality, but proof that "maintenance window + tasks" is in demand.

### 5c. netbox-incidents (Zhakhongir)
- https://github.com/Zhakhongir/netbox-incidents-plugin · Apache-2.0 · 1★ · last commit 2026-10-13 · PyPI 1.0.0 · `base_url='incidents'`, `min_version='4.6.0'`
- `Incident` has a GFK `assigned_object`, `assigned_contact`, start/end, status, cause, comments and created_by, plus reports [code `models.py`].
- An outage/incident log. Overlaps with our outage records. Interop through the GFK link only.

### 5d. netbox-dependencies (Kinet-s-r-o)
- https://github.com/Kinet-s-r-o/netbox-dependencies · MIT · 0★ · last commit 2026-11-27 · `min_version='4.6.0'`
- A dependency graph plus **outage impact analysis** (`impact.py`) and a poller with Teams/Slack notifications [code tree]. Potentially useful later for computing impacted objects. Out of scope now.

### 5e. Searched, nothing relevant
- `gh search repos` for "netbox kanban", "netbox change window", "netbox planning", "netbox scheduled changes" and the `topic:netbox-plugin` calendar/project/task topics found **no kanban, task-board or project-management plugin** [registry].
- `miguelhormigo/netbox-task` is archived. `dfmoscoso23/netbox-tasks` (0★, 2025-03) and `abay-kulamkadyr/netbox-ticket` (0★, 2025-04) are stale.
- `zebbra/netbox-grafana-annotations` (0★) is a widget that shows Grafana annotations such as maintenance windows.

---

## 6. FullCalendar
- **Versions** [registry, npm `fullcalendar`]:
  - `latest` = **7.1.5** (2026-11-12)
  - `legacy` = **6.1.22** (2026-10-16)
  - Both standard packages are **MIT**.
  - Repo fullcalendar/fullcalendar: 20.8k★, MIT.
- **v7 changes** [registry README]:
  - Plugins are now subpaths (`fullcalendar/daygrid`, `timegrid`, `list`, `multimonth`, `interaction`). The separate `@fullcalendar/*` packages are v6 only.
  - Themes are now plugins with CSS files (`themes/classic|monarch|breezy|forma|pulse`, each with `theme.css` and a palette CSS) plus `skeleton.css`.
  - `temporal-polyfill` (MIT, 1.0.9) is a **peer dependency**. `all/global.js` references `globalThis.Temporal` and appears to inline polyfill internals; **verify in a browser without native Temporal**.
- **No-build bundles:**
  - v6: `fullcalendar@6.1.22/index.global.min.js` is **285 KB, about 82 KB gzipped**, and includes the CSS. It is what netbox-notices vendors (v6.1.19).
  - v7: `fullcalendar@7.1.5/all/global.js` is **957 KB, about 201 KB gzipped**, and not minified. CSS is separate: `skeleton.css` (9 KB) plus a theme.
  - Locales: `locales-all/global.js` (56 KB) [registry, jsDelivr].
- **Premium** (`resource-timeline`, resource views, timeline):
  - v7 is `fullcalendar-scheduler` 7.1.5; v6 is `@fullcalendar/resource-timeline` 6.1.22 and `premium-common`.
  - The licence is "SEE LICENSE IN LICENSE.md", **tri-licensed: Commercial / CC BY-NC-ND 4.0 / AGPLv3** [registry].
  - An Apache-2.0 plugin that uses premium would pull in AGPL obligations or need a commercial key. **Avoid premium**. Use dayGrid, timeGrid, list and multimonth for team timelines, or build a simple server-rendered Gantt.
- **Dark mode:**
  - v6 styles through CSS custom properties (`--fc-border-color`, `--fc-page-bg-color`, `--fc-neutral-bg-color`, `--fc-today-bg-color`, `--fc-event-bg-color`, `--fc-button-*` …) [registry, grep of the bundle]. These can be mapped to Tabler variables under `[data-bs-theme="dark"]`, e.g. `--fc-border-color: var(--tblr-border-color)` and `--fc-page-bg-color: var(--tblr-bg-surface)`.
  - v7 themes expose `--fc-classic-*` variables in `palette.css` [registry].
  - netbox-notices proves v6 works in NetBox dark mode with a small override file [code `calendar-overrides.css`].
- **Recommendation:**
  - Vendor **v6.1.22 `index.global.min.js`** with its LICENSE under `static/netbox_planning/vendor/fullcalendar/`, for the smallest single file, proven in NetBox, with no Temporal concern.
  - Or pin v7 if we want the new themes, accepting about 2.5× the size.
  - Never load from a CDN: air-gapped NetBox installations are common.
  - Use `{% static %}` and NetBox `BASE_PATH`-aware URLs, unlike notices.

## 7. SortableJS
- `sortablejs` **1.15.7** (2026-02-11), **MIT**. Repo SortableJS/Sortable: 31.2k★, 533 open issues, last push 2026-03-24 [registry].
- No-build file: `Sortable.min.js` is **45 KB, about 15 KB gzipped**. Use the UMD global `Sortable` [registry, jsDelivr].
- **Touch:** supported natively, with options `delay` + `delayOnTouchOnly` and `touchStartThreshold` to avoid hijacking scrolls, and `forceFallback` for consistent behaviour across browsers [registry README].
- **Keyboard and accessibility: none built in.** Open issues #1951 "What's the status on making SortableJs accessible?", #2391 "keyboard navigation support" and #2249 "up/down buttons" [registry]. We must provide our own accessible alternative:
  - a status `<select>` or "Move to…" menu on each card
  - move-up/down buttons
  - an `aria-live` announcement
  - a POST to the same endpoint that drag and drop uses
  - working without JS through ordinary form submits
- Inter-list moves (`group`) and `onEnd` with `evt.from`, `evt.to` and `newIndex` fit kanban columns. Send `{card, column, before_id}` and let the server compute the order, using lexorank or gapped integers.

---

## 8. Comparison table

| Plugin | Licence | ★ | Last commit | NetBox (code) | base_url / app | Models (core) | Calendar UI | iCal | API / GraphQL | Jobs | Overlap with netbox-planning |
|---|---|---|---|---|---|---|---|---|---|---|---|
| jsenecal/netbox-notices | Apache-2.0 | 21 | 2026-12-01 | ≥4.5.0 | `notices` / `notices` | Maintenance, Outage, Impact(GFK), EventNotification, Notification templates/prepared | FullCalendar 6.1.19 vendored + custom layer | yes (API token in URL, ETag) | REST + GraphQL (`MaintenanceType`, `maintenance`…) | none (signals) | Maintenance/outage + impacts (provider-centric) |
| jasonyates/netbox-circuitmaintenance | Apache-2.0 | 69 | 2026-02-15 | ≥4.4 | `maintenance` / `netbox_circuitmaintenance` | CircuitMaintenance, Impact, Notifications | yes (templates) | yes | REST | – | circuit maintenance only |
| diegogodoy06/netbox-maintenance-device | Apache-2.0 | 33 | 2026-11-04 | 4.4.0–4.7.99 | `maintenance-device` | MaintenancePlan, MaintenanceExecution | none (lists) | no | REST + actions | daily system job + custom event types | recurring device maintenance |
| netboxlabs/netbox-branching | **NetBox Limited Use 1.0** | 160 | 2026-12-01 | 4.7.0–4.7.99 | `branching` | Branch, BranchEvent, ChangeDiff, AppliedChange | – | – | REST | provision/sync/merge/revert + system jobs | staging/merge/conflicts (platform to integrate with) |
| NetBox Labs Changes (`netbox_changes`) | commercial (Pro/Premium) | – | v1.0 2026-05 | ≥4.5.2 (docs) | ? | ChangeRequest, Policy, Review | – | – | ? | ? | approval on branches |
| antoinekh/netbox-change-control | MIT | 24 | 2026-11-25 | 4.7.6–4.7.99 (+branching ≥1.2.2) | `change-control` | ChangeRequest(window, auto_merge), Policy, Rule, Review, MergeCheck, Comment | – | – | REST | AutoMergeJob (10 min) | approval + scheduled merge window |
| mattivaisanen/netbox-change-approval | Apache-2.0 | 0 | 2026-12-01 | ≥4.7.0 | `change-approval` | ApprovalRule, ChangeRequest(diff old/new, scheduled_for), Approval, Absence | – | – | REST (read-only) | 5-min apply job | **planned changes + stale + approval (gates all models)** |
| mattivaisanen/netbox-calendar | Apache-2.0 | 0 | 2026-12-01 | ≥4.7.0 | **`calendar`** | Event(rrule, rule targets), EventType(freeze), EventObject, EventPerson, FeedToken, OccurrenceChange | server-rendered CSS grid | yes (per-user hashed token) + Outlook/Google/CalDAV sync | REST | notices 5 min, sync 60 min | **calendar, windows, freeze, notifications** |
| an-adestis/ADESTIS maintenance | Apache-2.0 | 0 | 2026-05-28 | none set | `maintenance` (clash) | MaintenanceWindows, Plans, Actions, Tasks | – | – | REST | JobsMixin | windows + tasks (low quality) |
| Zhakhongir/netbox-incidents | Apache-2.0 | 1 | 2026-10-13 | ≥4.6.0 | `incidents` | Incident(GFK) | – | – | REST | – | outage log |
| **netbox-planning (ours)** | tbd | – | – | 4.7 | `planning` | Board, Status, Task, Milestone, Team, Link(GFK), Window/Outage+Impact, Change/ChangeItem | FullCalendar std + SortableJS (vendored) | yes | REST + GraphQL (prefixed) | reminders, apply, stale-check | **only one combining kanban/tasks/milestones with windows and planned changes** |

---

## 9. Implications for netbox-planning

1. **Positioning:** no existing plugin offers kanban boards, tasks, milestones and assignees/teams. That is our clear differentiator. Calendar and windows (netbox-calendar), provider notices (netbox-notices), approval (change-control, change-approval, NetBox Labs Changes) and staging (branching) each exist separately. Pitch netbox-planning as "plan and coordinate the work", and integrate with the others rather than replacing them.
2. **Naming and namespace hygiene:**
   - `name='netbox_planning'`, `base_url='planning'` (avoid `calendar`, `maintenance`, `notices`, `change-*`).
   - Prefix GraphQL types and fields (`PlanningTaskType`, `planning_task_list`) to avoid clashes with notices' `MaintenanceType`, `ImpactType`, `maintenance` and `impact`.
   - Prefix event-type names (`planning.task_due`).
   - Prefix CSS classes (`.nbp-…`).
3. **Branching compatibility (must-have):**
   - Call `netbox_branching.utilities.register_branching_resolver` (guarded by `apps.is_installed`) and return False for our app's models, so boards and tasks always live in main.
   - Also document `exempt_models: ['netbox_planning.*']` for older branching versions.
   - Make our apply job branch-aware: it applies to main only and refuses while `active_branch` is set.
4. **Planned changes, in two modes:**
   - (a) **Native lightweight mode:** store per-field `{old,new}` (like change-approval). At apply time, run a three-way stale check (branching's `_update_conflicts` rule: conflict when `original≠current` and `modified≠current`). Apply in a JobRunner using `NetBoxFakeRequest` and `event_tracking` so changelog and event rules fire (`netbox-change-approval/netbox_change_approval/scheduling.py`).
   - (b) **Branch mode, when branching is installed:** link a Change to a Branch, render its `ChangeDiff`s, gate the merge with `Branch.register_preaction_check(fn,'merge')` that requires our approval and an open window, and enqueue the merge at window start.
   - If netbox-change-control or NetBox Changes is installed, defer approval to them. Read their CR status and show `scheduled_start/end` on our calendar.
   - Approval is a crowded space, so keep ours minimal (approver group, N approvals, no self-approval, approvals marked stale when items change).
5. **Coexistence with netbox-change-approval:**
   - Its validator gates all NetBoxModels, ours included. Document an auto-approve ApprovalRule for `netbox_planning.*`.
   - Avoid double-gating: when it is installed, disable our native planned-change apply or route through it.
6. **Maintenance windows and outages:**
   - Ours are *internal* windows with impacted objects (GFK).
   - Copy notices' **site/location resolver registry plus cached M2M** for "everything affecting site X", and its `to_objectchange()` re-parenting.
   - Do not model provider notices. When `notices` is installed, add its Maintenances and Outages as a read-only calendar source and allow linking. Optionally do the same for netbox-calendar Events, change-control CR windows and maintenance-device due dates. Use an import-free adapter registry like `netbox-calendar/netbox_calendar/integrations.py`.
   - Add a change-freeze flag on windows (from netbox-calendar) and an overlap warning per object.
7. **iCal:**
   - Use **per-user, hashed, revocable feed tokens** (netbox-calendar `FeedToken`), not API tokens in URLs (notices).
   - Reuse notices' ETag, Last-Modified and 304 logic (`notices/ical_utils.py::feed_last_modified`).
   - Use the `icalendar` library or hand-written ICS (netbox-calendar has zero dependencies). Make the feed URLs `BASE_PATH`-safe.
8. **Notifications:**
   - Register custom NetBox event types **at module import, not in `ready()`** (maintenance-device `__init__.py` explains the EventRuleForm choice-capture bug).
   - Fire them through the event-rule pipeline (`events.py::fire_event`), and use NetBox's built-in `Notification`/bell.
   - Add a `@system_job` reminder sweep with a `SentNotice`-style de-duplication table.
9. **Front-end:**
   - Vendor FullCalendar **6.1.22** standard (MIT, 285 KB min, CSS-in-JS) or 7.1.5 (957 KB plus Temporal).
   - **Never use premium scheduler/resource-timeline** (AGPL or commercial). Build team or resource views as a server-rendered timeline instead (notices and netbox-calendar both do).
   - Map `--fc-*` variables to `--tblr-*` for dark mode.
   - Vendor SortableJS 1.15.7 (MIT, 45 KB) with `delayOnTouchOnly`, and add keyboard and no-JS move controls, since SortableJS has no accessibility support.
   - No CDNs.
10. **Version policy:** all serious competitors target 4.7 only (branching 1.2.x requires 4.7). Set `min_version='4.7.0'`, `max_version='4.7.99'`, as branching, change-control and maintenance-device do.
