# Known limitations (0.1.0rc1)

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
  main to apply planned changes."); planned changes always live in main.
- The plan page does not offer to create a new task; the task must exist.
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
- No screenshots in the documentation of this release candidate.

## Not yet done (M7 backlog)

Still open according to the
[roadmap](architecture/IMPLEMENTATION_ROADMAP.md):

- `schedule_maintenance` is not in the Python integration API yet (the REST
  `ingest` action covers provider notices).
- A dedicated accessibility pass and a mobile layout review.
- Impacts whose target was deleted are kept and hidden from non-superusers;
  no cleanup or placeholder yet.
- Due-reminder receipts are pruned after 90 days, which can let a bell fire
  again for a task that stayed overdue that long.
