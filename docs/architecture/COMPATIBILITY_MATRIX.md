# Compatibility matrix

Status: design. Updated on every release.

## 1. Supported versions (planned for 0.1.0)

| netbox-planning | NetBox | Python | PostgreSQL | Redis | Django (from NetBox) |
|---|---|---|---|---|---|
| 0.x (development) | 4.7.0 – 4.7.x | 3.12, 3.13, 3.14 | as required by NetBox 4.7 (currently 15+) | as NetBox 4.7 | 6.1 (4.7.6 pins 6.1.3) |

`PluginConfig`: `min_version = "4.7.0"`, `max_version = "4.7.99"`.

Rationale for 4.7-only (verified, see
[NETBOX_EXTENSION_POINTS.md](NETBOX_EXTENSION_POINTS.md)):

- NetBox 4.7 introduced pluggable event-rule actions, breadcrumbs and the
  `MAILERS` e-mail configuration the plugin relies on, and changed GraphQL
  extension points.
- netbox-branching 1.2.x, netbox-change-control and
  netbox-maintenance-device also target 4.7 only.

A new NetBox minor (4.8) is supported after the plugin passes the matrix
against it; `max_version` is raised in a release that states so.

## 2. CI matrix

| Row | NetBox | Python | Blocking |
|---|---|---|---|
| minimum | `v4.7.0` | 3.12 | yes (migration dependencies pinned to the 4.7.0 baseline by `tests/test_compat_gfk.py`) |
| target | `v4.7.7` | 3.14 | yes |
| latest 4.7 patch | latest `v4.7.*` tag | 3.13 | yes (updated by hand when a patch ships) |
| next | `main` | 3.14 | no (`continue-on-error`, weekly schedule) |

## 3. Known version-specific behaviour

| Topic | Behaviour | Handling |
|---|---|---|
| Lazy translations in `EventType.text` and widget `default_title` | Break at v4.7.6; fixed after the tag (commit `3e130246c`) | Plain strings until the minimum version includes the fix |
| `apply_request_processors(propagate_abort=...)` | Added after v4.7.6 | Not used; the plugin enters `event_tracking` directly |
| rq 2.12 (4.7.6) → 3.0 (main) | Worker API change | Only `JobRunner` APIs are used |
| `Job.enqueue` passes `connection=get_rq_connection(queue)` to `django_rq.get_queue` | Added after v4.7.6 | No plugin change (the plugin calls `JobRunner.enqueue`); `tests/test_m5_notifications.py` accepts exactly that keyword besides the queue name |
| v1 API tokens | Deprecated since 4.6, removed in 5.0 | Feeds use plugin tokens; tests use v2 tokens (`API_TOKEN_PEPPERS`) |
| `NestedGroupModel` (MPTT) | Deprecated in 4.7 | Not used |

## 4. Coexistence with other plugins

| Plugin | Status | Notes |
|---|---|---|
| netbox-branching 1.2.x | Supported; verified with 1.2.4 on an isolated database (`tools/lab/branching_check.sh`) | Planning models kept in main via a branching resolver (AD-15: edits made while a branch is active are written to main; branches get no planning tables after `migrate`); apply refused inside a branch. Licence: NetBox Limited Use 1.0 (use within your own NetBox installation), so not vendored or copied and no CI row; the check runs locally. |
| netbox-notices 1.4.x | Compatible | No shared names: URL prefix `planning`, GraphQL fields prefixed. Read-only calendar adapter post-1.0. |
| netbox-calendar | Compatible | Different URL prefix (`calendar` vs `planning`). |
| netbox-change-control / netbox-change-approval | Compatible with configuration | Exempt `netbox_planning.*` from their approval gates to avoid double approval of task edits. |
| netbox-maintenance-device | Compatible | Different scope (recurring device maintenance). |
| netbox-vulnerabilities (planned) | Integration API 1.x | Optional; neither plugin requires the other. |

## 5. Browsers and frontend

| Component | Version | Licence |
|---|---|---|
| SortableJS | 1.15.x (pinned in `vendor.lock.json`) | MIT |
| FullCalendar standard bundle | 6.1.x (pinned) | MIT |
| HTMX, Bootstrap, TomSelect | provided by NetBox 4.7 | — |

Supported browsers: those NetBox 4.7 supports (current Chrome, Edge,
Firefox, Safari). No CDN access is needed at runtime.
