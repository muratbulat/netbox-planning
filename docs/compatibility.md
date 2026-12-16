# Compatibility

| netbox-planning | NetBox | Python | PostgreSQL | Redis |
|---|---|---|---|---|
| 0.3.0 | 4.7.0 to 4.7.x (`min_version` 4.7.0, `max_version` 4.7.99); full unit suite on 4.7.7 (isolated), CI on 4.7.0 and 4.7.7 | 3.12, 3.13, 3.14 | as required by NetBox 4.7 | as required by NetBox 4.7 |
| 0.2.0 | 4.7.0 to 4.7.x (`min_version` 4.7.0, `max_version` 4.7.99); tested on 4.7.7, CI also on 4.7.0 | 3.12, 3.13, 3.14 | as required by NetBox 4.7 | as required by NetBox 4.7 |
| 0.1.0 (and 0.1.0rc1 to 0.1.0rc3) | 4.7.0 to 4.7.x (`min_version` 4.7.0, `max_version` 4.7.99); tested on 4.7.6 and 4.7.7, CI also on 4.7.0 | 3.12, 3.13, 3.14 | as required by NetBox 4.7 | as required by NetBox 4.7 |

0.3.0: the full unit suite passes on NetBox 4.7.7; the CI matrix (4.7.0 / Python 3.12,
4.7.7 / Python 3.14) is the release gate. The repository's browser suites were not run;
the workspace and Kanban flows were checked in a browser on a synthetic preview.

0.2.0: NetBox 4.7.0 / Python 3.12 and 4.7.7 / Python 3.14 pass in CI; the
browser suites have not been run on 0.2.0.

Last results (0.1.0, December 2026): NetBox 4.7.0 / Python 3.12 and 4.7.6 /
Python 3.14 pass in CI; the full unit and browser suites pass on 4.7.6 in the
lab. The unit suite of the 0.1.0 code also passes on 4.7.7 (local run,
Python 3.14, PostgreSQL 18; the browser suites have not been run on 4.7.7).
The advisory row against NetBox `main` (unreleased 4.8 development) runs
weekly and is not a support statement.

NetBox 4.6 and older, and NetBox 4.8 and newer, are not supported: NetBox
refuses to load the plugin outside the version range. A new NetBox minor is
supported after the plugin passes its tests against it; the version range is
raised in a release that says so.

**NetBox 4.7.0 to 4.7.2**: supported and tested in CI (4.7.0), but 4.7.3 or
newer is recommended. In those releases a user created in a running NetBox
process shares the default preferences instead of getting a copy, so a
preference saved for that user (for example the calendar time zone) also
applies to every user created after it until NetBox restarts (a NetBox bug,
fixed in 4.7.3). The plugin only reads preferences.

## Browsers

Current releases of Chromium-based browsers, Firefox and Safari. The browser
test suites run in Chromium (Playwright). The interface follows NetBox's light
and dark themes.

## Other plugins

No other plugin is required.

- **netbox-branching** 1.2.x (checked with 1.2.4): planning data lives in
  the main schema, so tasks, windows and approvals are the same in every
  branch and edits made while a branch is active are written to main (run
  `manage.py migrate` after installing either plugin so new branches do not
  copy planning tables); applying a planned change is refused while a branch
  is active.
- Other plugins can create and link tasks through the
  [integration API](integration.md).

The full matrix and its reasoning are in
[COMPATIBILITY_MATRIX](architecture/COMPATIBILITY_MATRIX.md).
