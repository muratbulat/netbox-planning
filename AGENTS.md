# AGENTS.md

Guidance for AI coding agents (and humans) working in this repository.

## What this is

`netbox-planning` is a NetBox **4.7** plugin (`netbox_planning`) providing
planning boards, tasks, milestones, a calendar, maintenance windows and
outages, and planned changes to NetBox objects with preview, conflict
detection, approval and audited apply. The implementation uses only
NetBox's supported plugin APIs.

Read before changing anything:

1. [`docs/architecture/ARCHITECTURE.md`](docs/architecture/ARCHITECTURE.md): design, decisions AD-1…AD-17.
2. [`docs/architecture/DATA_MODEL.md`](docs/architecture/DATA_MODEL.md): models and rules.
3. [`docs/architecture/NETBOX_EXTENSION_POINTS.md`](docs/architecture/NETBOX_EXTENSION_POINTS.md): verified NetBox APIs (cite these, do not guess).
4. [`docs/architecture/IMPLEMENTATION_ROADMAP.md`](docs/architecture/IMPLEMENTATION_ROADMAP.md): current milestone.

## Hard rules

- **No NetBox core changes**: no template overrides, monkey-patching or
  private-API imports beyond those listed in NETBOX_EXTENSION_POINTS.md.
  If you need another NetBox API, verify it at the `v4.7.6` tag
  (`git -C ../netbox show v4.7.6:<path>`) and add it to that document.
- **Never modify the reference checkout** `../netbox`; never switch,
  reset or fetch its branches.
- **Business rules live in `netbox_planning/services/` and model
  `clean()`**. Views, serializers, HTMX endpoints, jobs and the integration
  API call services; they do not re-implement rules.
- **Every queryset is permission-restricted**: `Model.objects.restrict(user, action)`.
  Writes to other NetBox objects (planned-change apply) require the
  target permission of the acting user and go through `snapshot()`,
  the target REST serializer, `full_clean()`, `save()` inside NetBox's
  change-logging context (`event_tracking`; in jobs use
  `utils.context.system_request(user)`).
- **No CDN and no runtime build**. Third-party JS/CSS is vendored through
  `tools/vendor_assets.py` with SHA-256 pins in `tools/vendor.lock.json`
  and listed in `THIRD_PARTY_NOTICES.md`.
- **Prefixed public names**: URL prefix `planning`, GraphQL `planning_*`,
  event types `netbox_planning.*`, CSS classes `.nbp-*`.
- **Plain strings** (not `gettext_lazy`) for `EventType.text` and
  dashboard widget `default_title` while NetBox 4.7.6 is supported.
- **Third-party code and content**: do not copy code, text or screenshots
  from other products. Vendored libraries go through `tools/vendor_assets.py`
  with their licence notices. netbox-branching code must never be copied
  (Limited Use licence).
- **No secrets** in the repo: no credentials, tokens, cookies, HAR files
  or raw network captures. Screenshots must have account names masked.
- **Do not push, tag or publish** without the maintainer's explicit
  authorisation (this includes moving `main`).

## Branches

The repository has exactly two branches, locally and on GitHub. **Never create
another one** (no feature, fix, release, agent or backup branches); a GitHub
ruleset refuses new branches.

- `dev`: all development, fixes and improvements are committed here.
- `main`: stable code only. It moves only by fast-forward to a `dev` commit
  whose CI checks have all passed:

  ```bash
  git push origin dev            # wait until every check on the commit is green
  git push origin dev:main       # refused unless the required checks passed
  git fetch origin main:main     # bring the local main up to date
  ```

  Do not merge through a pull request: a merge, squash or rebase commit makes
  `main` and `dev` diverge.
- `main` requires these checks by name: `lint`, `package`, `audit`, `secrets`,
  `NetBox v4.7.0 / Python 3.12` and `NetBox v4.7.7 / Python 3.14`. When a job
  or matrix row is renamed, update the protection of `main` on GitHub in the
  same change, or `main` can no longer move.
- Releases (annotated `vX.Y.Z` tags) and PyPI publishing come only from `main`.
- Never force-push, delete `main` or `dev`, or bypass a hook or a required
  check.
- Dependabot version updates are off because they open branches; update
  dependencies and actions on `dev` (the Security workflow audits them).

## Workflow

- Test-driven: write the failing test first (see
  [`docs/architecture/TEST_STRATEGY.md`](docs/architecture/TEST_STRATEGY.md)).
- Run `just lint` before committing; `just test` needs a NetBox checkout
  (see [`docs/development.md`](docs/development.md)). If you cannot run the
  NetBox tests locally, say so; do not claim they pass.
- Migrations: one per change set, reviewed; `just migrations-check` must be
  clean.
- Keep `CHANGELOG.md` (Keep a Changelog) and the docs in step with
  behaviour.
- Commit messages: Conventional Commits (`feat:`, `fix:`, `docs:`,
  `test:`, `build:`, `ci:`, `refactor:`). Local git identity is set per
  repository.

## Layout

```
netbox_planning/   plugin package (see ARCHITECTURE.md §3 for the target layout)
tests/             tests run inside NetBox by tools/run_tests.py
tools/             run_tests.py, verify_release.py, vendor_assets.py (+ vendor.lock.json)
docs/architecture/ design and specifications
```

## Commands

| Task | Command |
|---|---|
| Lint, format check, asset check | `just lint` |
| Tests inside NetBox | `NETBOX_ROOT=/path/to/netbox/netbox just test` |
| Migration drift | `just migrations-check` |
| Release gate | `just verify` |
| Fetch pinned JS assets | `python tools/vendor_assets.py fetch` |
