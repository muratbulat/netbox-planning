# CLAUDE.md

Follow [AGENTS.md](AGENTS.md): it is the single source of instructions for
agents in this repository. Claude-specific notes:

- Before implementing a milestone, re-read the relevant sections of
  `docs/architecture/` and the parity matrix; do not redo research that is
  already recorded in `docs/research/`.
- Use the local reference checkouts read-only: `../netbox` (verify against
  tag `v4.7.6` with `git show v4.7.6:<path>`) and `../danbyte` (v0.20.0).
- Do not log in to, or automate a browser against, the Danbyte sandbox.
- Do not push, tag or publish to GitHub or PyPI unless the maintainer asks
  in the current conversation.

## Parallel multi-agent workflow (from M6 on)

The main session is the **lead**: it orchestrates, integrates, does the
focused security review and is the only one that merges and deploys.

- **Environment**: WSL NetBox-Lab only, native Linux git, Python, Bash and
  Playwright (`~/pw`). No Windows executables, no `wsl.exe`, nothing the
  workflow needs in temporary or scratchpad directories: build, test,
  backup, deploy and verification tooling is in `tools/` and `tools/lab/`
  (docs/development.md).
- **Roles** (`.claude/agents/`, Sonnet): `nbp-backend` (models, services,
  API, NetBox integration), `nbp-frontend` (UI, localization,
  documentation), `nbp-qa` (automated tests, browser verification). No
  other agents unless the maintainer approves them; do not spawn agents for
  trivial changes.
- **Before spawning**, write down the remaining tasks, their dependencies,
  the shared contracts (URLs, JSON shapes, service signatures, template
  context), file ownership and acceptance criteria, and give each agent
  only that context. The lead writes the shared groundwork (models, the
  milestone's single migration, routes, thin shared service functions)
  first, so no agent waits for another.
- **Isolation**: each agent works in its own worktree
  `../netbox-planning-wt/<role>` on branch `agent/<milestone>-<role>`,
  created by the lead from `<milestone>/integration`. No two agents edit the
  same file at the same time. Only the lead merges. Nothing is pushed. After
  acceptance the lead archives unmerged work (bundle or tag) and removes the
  worktrees and agent branches.
- **Resources**: unit tests through `tools/lab_test.sh <slot>` (own test
  database and Redis pair; at most two runs at once; the
  `netbox_planning_test` role's limit of 24 is the global cap); browser
  tests on the agent's own e2e instance (`NBP_E2E_DB`, `NBP_E2E_PORT`,
  `NBP_E2E_STATE`, `NBP_E2E_REDIS_DB`; the `netbox_planning_e2e` role is
  capped at 20). Never port 8000, never the live database, never raise
  PostgreSQL limits or share a Redis pair between concurrent runs.
- **Testing**: during development only the tests
  `tools/lab/changed_tests.py` selects for the changed files; the full
  acceptance gates (`tools/lab/gates.sh wheel`, `tools/lab/e2e_suites.sh
  --wheel`, `tools/lab/release.sh`, migrations, translations) run **once**
  on the final candidate. A later fix reruns only what covers its files;
  evidence for unchanged code or an identical wheel is reused. Independent
  checks run in parallel only within the limits above. Browser waits fail at
  once on timeout.
- **Security review**: the lead reviews every security-relevant change
  (`changed_tests.py` lists the files and added lines), whatever the file
  type: permissions and visibility, tokens and secrets, escaping and
  `innerHTML` in templates and JavaScript, CSRF, transactions and locking.
  Report findings ranked by severity with file:line and a failure scenario;
  fix release blockers before acceptance, record the rest in the M7 backlog
  (docs/architecture/IMPLEMENTATION_ROADMAP.md).
- **Deployment** (lead only): `tools/lab/backup.sh`, `tools/lab/deploy.sh`,
  `tools/lab/verify_live.sh`; never create records in the live database.
- **Reports and timing**: every agent reports files changed, commit hash,
  tests run, dependencies, limitations and security-relevant changes; the
  lead records milestone events with `tools/lab/timeline.sh` instead of
  estimating durations.
- **Efficiency**: do not re-read unchanged documents or files; concise,
  file-specific assignments; delegate fixes to the file owner; agents read
  pending messages before reporting; rely on completion notifications, not
  polling; never repeat an identical successful check on unchanged code.
- **Exit codes**: `tools/lab_test.sh` and `tools/run_tests.py` exit 5 when the
  labels match no tests; a browser suite with no checks fails; `e2e.sh stop`
  fails when connections of the e2e role remain; the `tools/lab/` scripts
  exit non-zero on any failed gate or refused safety check.
