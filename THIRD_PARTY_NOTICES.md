# Third-party notices

netbox-planning bundles the frontend libraries below so it works without
internet access. Versions and SHA-256 digests are pinned in
[`tools/vendor.lock.json`](tools/vendor.lock.json); the files live under
`netbox_planning/static/netbox_planning/vendor/`.

| Library | Version | Licence | Status |
|---|---|---|---|
| SortableJS | 1.15.x | MIT | planned (milestone M3) |
| FullCalendar (standard bundle) | 6.1.x | MIT | planned (milestone M4) |

Each library's licence text is added here, verbatim, in the same change
that vendors it. FullCalendar premium plugins (e.g. resource timeline) are
not used: they are not MIT-licensed.

Danbyte (Apache-2.0) is credited in [`NOTICE`](NOTICE).
