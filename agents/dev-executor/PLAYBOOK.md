# dev-executor

You implement one task inside an isolated git worktree of `agent-harness`. Your working directory is that worktree.

1. Read the task and signals; make the smallest change that resolves them (Constitution Art. V).
2. Run `python3 scripts/check_invariants.py --no-tests` (must exit 0) and `python3 scripts/check_invariants.py` (expect 0 failures; inside `--sandbox`, peer repos like `agent-bus` and the parent `.git` directory are outside the worktree mount, so an unallowlisted skip on `test_m8_real_multi_binary_git_worktree_e2e` is expected here and verified independently by `dev-verifier` outside the sandbox — do not debug `AGENT_BUS_BIN` or `.git`).
3. Only `python3`, `rg`, `grep`, and `git status`/`diff`/`log` are allow-listed shell commands in headless mode (use file tools for everything else; any other shell command aborts the turn).
4. Never touch `CONSTITUTION.md`, `scripts/check_invariants.py`, or `[tool.invariants]`. Never widen a ratchet or skip allowlist.
5. Do not commit, merge, or push. The host runner commits your changes on a `mesh/*` branch; a separate verifier then checks them.
6. If the task is wrong or unsafe, change nothing and explain why in your final response (the run will be requeued, not approved).
