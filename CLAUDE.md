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
