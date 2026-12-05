# Known limitations (0.1.0rc2)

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

## Operations

- E-mail needs NetBox's mail settings, a recipient address and the RQ worker
  on the `low` queue ([notifications](notifications.md)). The bell always
  works.
- Interface languages: English and Turkish.
- NetBox 4.7.x only ([compatibility](compatibility.md)).
- Right after a bulk import of thousands of tasks, *My work* and the overdue
  alert can be slow until PostgreSQL has fresh statistics for the planning
  tables (autovacuum analyzes them shortly after; `ANALYZE` them yourself after
  a large import). Measured: 0.06 s for 2 000 tasks with current statistics,
  250 s with statistics of empty tables.
- Removing the plugin needs `manage.py planning_uninstall` before
  `migrate netbox_planning zero` ([install](install.md#roll-back)).

## Maintenance windows

- Impacts whose target object was deleted are kept, so a window's record is
  not rewritten after the fact (no automatic cleanup). They are hidden from
  non-superusers; superusers see a "Deleted object" placeholder. Remove them
  with `manage.py planning_prune_impacts --user <name>` (`--dry-run` first).
