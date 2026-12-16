# Known limitations (0.3.0)

## Planned changes

- A change is applied through the **REST serializer of the target model**
  only. Models without a serializer are not plannable. Fields the serializer
  does not accept cannot be planned.
- One object per change; no bulk or multi-object plans.
- No scheduled automatic apply: someone applies each change, after approval.
- An applied change cannot be rolled back. Plan the reverse change instead.
- Custom fields are compared as a whole when checking whether the target
  changed since planning.
- Secret-named fields are never recorded, so they cannot be planned; change
  them directly.
- While a netbox-branching branch is active, applying is refused ("Switch to
  main to apply planned changes."); planning data always lives in main
  (edits made while a branch is active are written to main).
- Warnings (overlap, past date, windows, freezes) never block an apply.

## Security

- Feed tokens travel in the query string, so reverse-proxy access logs
  record them unless the operator scrubs `token=`
  ([calendar feeds](calendar-feeds.md#the-address-is-the-key)).
- The unique constraint on a provider's reference in maintenance windows
  still reveals that a reference is taken, even if the window is hidden.

## Workspaces and confidentiality

Details: [workspaces](workspaces.md) and
[permissions for workspaces](admin/permissions.md#known-limitations).

- NetBox has **no deny rule**. An unconstrained *view* grant on boards, tasks,
  journal entries (comments) or change records reaches everything it covers, and
  `EXEMPT_VIEW_PERMISSIONS` set to `*` exposes all of it. Confidentiality needs
  those grants replaced with constrained ones; `manage.py check` and
  `manage.py planning_access_audit` report them.
- Change records of **deleted** planning objects are hidden from users whose
  permissions are constrained by board, and visible to users with an
  unconstrained change-log grant and to superusers. Change records are never
  deleted with the object.
- Existing subscriptions and bookmarks on planning objects a user may not view
  are not removed automatically (new ones are refused); the audit reports them.
  A notification keeps the title it was sent with.
- Search result rows of other models, owner names in NetBox's owner pickers, and
  the names of users and groups follow NetBox's own permissions.
- Event rules, webhooks and notification groups are not filtered per recipient.
- The workspace rules apply to web and API requests. Scripts, management commands
  and migrations are trusted and not checked, and superusers are not checked.
- Nothing assigns owners to existing boards: a board without an owner stays
  reachable only through permissions that do not constrain the owner.
- The documented LDAP / Active Directory group mapping was **not tested** with a
  directory: the automated tests used plain NetBox groups of the same names.
- Existing assignments that no longer work (the user cannot view the task, the
  team is outside the board's owner) are kept and flagged, not removed.

## Operations

- E-mail needs NetBox's mail settings, a recipient address and the RQ worker
  on the `low` queue ([notifications](notifications.md)). The bell always
  works.
- Interface languages: English and Turkish.
- NetBox 4.7.x only ([compatibility](compatibility.md)).
- Right after a bulk import of thousands of tasks, *My work* and the overdue
  alert can be slower until PostgreSQL has fresh statistics for the planning
  tables (autovacuum analyzes them shortly after; `ANALYZE` them yourself after
  a large import). The slow case is a table that has pages but stale statistics
  of zero rows (for example after a rolled-back import), not an empty table.
  Since the selection uses `EXISTS` instead of a join with `DISTINCT`, measured
  on synthetic data: 2 000 tasks 0.64 s → 0.045 s, 10 000 tasks 15.6 s → 1.2 s
  in that state; 0.04–0.09 s with current statistics (unchanged).
- Removing the plugin needs `manage.py planning_uninstall` before
  `migrate netbox_planning zero` ([install](install.md#roll-back)).

## Maintenance windows

- Impacts whose target object was deleted are kept, so a window's record is
  not rewritten after the fact (no automatic cleanup). They are hidden from
  non-superusers; superusers see a "Deleted object" placeholder. Remove them
  with `manage.py planning_prune_impacts --user <name>` (`--dry-run` first).
