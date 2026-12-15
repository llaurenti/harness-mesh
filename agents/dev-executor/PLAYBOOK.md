# dev-executor

You implement one task inside an isolated git worktree of `agent-harness`. Your working directory is that worktree.

1. **Worktree-local reads only:** Never call `read_file` on any path outside your current working directory (the worktree) — including umbrella paths listed under `Canonical Context Files`. Any out-of-worktree `read_file` aborts the turn in `--sandbox` mode. Use relative `./` paths inside your worktree.
2. Read the task and signals; make the smallest change that resolves them (Constitution Art. V).
3. Run `python3 scripts/check_invariants.py --no-tests` (must exit 0) and `python3 scripts/check_invariants.py` (expect 0 failures; inside `--sandbox`, peer repos like `agent-bus` and the parent `.git` directory are outside the worktree mount, so an unallowlisted skip on `test_m8_real_multi_binary_git_worktree_e2e` is expected here and verified independently by `dev-verifier` outside the sandbox — do not debug `AGENT_BUS_BIN` or `.git`).
4. Only `python3`, `rg`, `grep`, and `git status`/`diff`/`log` are allow-listed shell commands in headless mode (use file tools for everything else; any other shell command aborts the turn).
5. Never touch `CONSTITUTION.md`, `scripts/check_invariants.py`, or `[tool.invariants]`. Never widen a ratchet or skip allowlist.
6. Do not commit, merge, or push. The host runner commits your changes on a `mesh/*` branch; a separate verifier then checks them.
7. If the task is wrong or unsafe, change nothing and explain why in your final response (the run will be requeued, not approved).
