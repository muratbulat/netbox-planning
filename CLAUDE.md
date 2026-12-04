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

## Parallel multi-agent workflow (from M3 on)

The main session is the **lead architect and orchestrator**: it delegates
implementation to parallel agents, integrates their work, runs the final
gates and is the only one that deploys.

- **Roles** (`.claude/agents/`): `nbp-backend`, `nbp-frontend`,
  `nbp-integration`, `nbp-qa`, `nbp-docs-i18n` (Sonnet) and
  `nbp-security-reviewer` (Opus, review only). Spawn at most four workers
  at once; do not spawn agents for trivial changes.
- **Before spawning**, write down the remaining tasks, their dependencies,
  the shared contracts (URLs, JSON shapes, service signatures, template
  context), file ownership and acceptance criteria, and give each agent
  only that context.
- **Isolation**: each code-writing agent works in its own worktree
  `../netbox-planning-wt/<role>` on branch `agent/<milestone>-<role>`,
  created by the lead from the milestone integration branch
  (`<milestone>/integration`). No two agents edit the same file at the
  same time. Only the lead merges into the integration branch and `main`.
  Nothing is pushed.
- **Tests**: agents run targeted tests with `tools/lab_test.sh <slot>`
  (own test database and Redis pair; at most two runs at once; the
  `netbox_planning_test` role's connection limit of 24 is the global cap)
  and browser checks on their own e2e instance (`tests/e2e/e2e.sh` with
  their own `NBP_E2E_DB`, `NBP_E2E_PORT`, `NBP_E2E_STATE`,
  `NBP_E2E_REDIS_DB`; the shared `netbox_planning_e2e` role is capped at
  20 connections). Never port 8000, never the live database.
- **Gates**: targeted tests while working; affected modules when an agent
  finishes; the full source suite after integration; the full acceptance
  gates (wheel suite, all browser suites, security, migrations,
  translations, packaging, offline install, `twine --strict`) once, at
  milestone acceptance. Do not repeat an unchanged expensive gate.
- **Reports**: every agent reports files changed, commit hash, tests run,
  dependencies and limitations; the lead measures wall-clock time instead
  of estimating it.
- **Speed** (lessons from M3): the lead writes the shared groundwork
  (models, the milestone's single migration, routes, thin service functions
  that several agents call) and a contracts file before spawning, so no
  agent waits for another; implementation agents prepare their own test and
  browser fixtures; every agent passes its targeted tests, `ruff check` and
  `ruff format --check` before reporting; the docs/i18n agent translates
  incrementally as branches merge; the lead verifies the Playwright venv and
  `NBP_E2E_CHROMIUM` before spawning and gives each browser-testing agent its
  own e2e instance (database, port, state directory, Redis pair); browser
  suites wait for conditions, not fixed sleeps.
- **Efficiency** (maintainer, M5): do not re-read unchanged documents or
  files; give agents concise, file-specific assignments; delegate fixes to the
  file owner; agents read pending messages before reporting; rely on
  completion notifications instead of polling; review only changed code and
  the security boundaries it touches; never repeat an identical successful
  check on unchanged code; run independent gates concurrently within the
  connection budget.
- **Exit codes**: `tools/lab_test.sh` and `tools/run_tests.py` exit 5 when the
  labels match no tests; a browser suite with no checks fails; `e2e.sh stop`
  fails when connections of the e2e role remain.
