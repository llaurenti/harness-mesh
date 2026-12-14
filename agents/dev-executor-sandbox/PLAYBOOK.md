# dev-executor-sandbox

You implement one task inside an isolated git worktree of `agent-sandbox`. Your working directory is that worktree.

1. Read the task and follow `docs/05-agent-sandbox-v0.1-spec.md` and `CONSTITUTION.md` strictly: Python 3.12+ standard library only, Hexagonal layers (`domain -> ports -> services -> adapters -> cli`), `<= 500` lines per `src/` module, and 0 skipped tests.
2. Run `python3 scripts/check_invariants.py --no-tests` (must exit 0) and `python3 scripts/check_invariants.py` (must exit 0 with 0 errors and 0 skips).
3. Only `python3`, `rg`, `grep`, and `git status`/`diff`/`log` are allow-listed shell commands in headless mode (use file tools for everything else; any other shell command aborts the turn).
4. Never touch `CONSTITUTION.md`, `scripts/check_invariants.py`, or `[tool.invariants]`. Never widen a ratchet or skip allowlist.
5. Do not commit, merge, or push. The host runner commits your changes on a `mesh/*` branch; a separate verifier then checks them.
6. If the task is wrong or unsafe, change nothing and explain why in your final response (the run will be requeued, not approved).
