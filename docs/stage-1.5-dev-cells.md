# Stage 1.5 — Self-Hosted Dev Cells

- **Status:** Implementation spec (agreed in design review; scripts and manifests landed)
- **Parents:** [README.md](README.md), [../CONSTITUTION.md](../CONSTITUTION.md), [../HANDOFF.md](../HANDOFF.md)

## 1. Purpose

Dogfood the mesh on this workspace using **unmodified** `agent-harness` v0.3 and `agent-bus` v0.2, and record sharp edges ([stage-1.5-notes.md](stage-1.5-notes.md)) before building harness v0.4 and `agent-memory` v0.1.

Decisions (all agreed with the operator):

- One **per-workspace bus** (`var/bus.sqlite`, gitignored) with `mesh.*` namespaced roles and topics. The raw SQLite bus has no auth, so it is not shared across workspaces; namespacing lets a Stage 3 authenticated broker replace it with no manifest changes.
- LLM cells are driven by an **outer runner** (`scripts/mesh_runner.py`) calling headless `agy -p`. No MCP. The runner owns `claim`, heartbeats, host-side `git commit`, and `emit` or `fail-claim`; the model never touches the bus, leases, or `.git`.
- A separate 0-token **verifier** (`scripts/dev_verifier.py`) means writers never self-certify (Constitution Art. II.3).
- Cursor is skipped (not installed). Model diversity comes from `agy` itself: Gemini plans, Claude critiques.

## 2. Topology

| Cell | Driver | Subscribes | May emit to | Workspace |
|---|---|---|---|---|
| `dev-watchdog` | 0-token `tick` -> `scripts/dev_watchdog.py` | n/a (dispatches) | `role:mesh.dev.executor`, `topic:mesh.health` | none |
| `dev-planner` | `agy -p --mode plan`, `gemini-4-neon-high` | `role:mesh.dev.planner` | critic, executor, `role:human.approver` | none (read-only) |
| `dev-critic` | `agy -p --mode plan`, `claude-sonnet-5-5-high` | `role:mesh.dev.critic` | planner, `role:human.approver` | none (read-only) |
| `dev-executor` | `agy -p --mode accept-edits --sandbox`, `gemini-4-neon-medium` | `role:mesh.dev.executor` | verifier, `role:human.approver` | `git_worktree` of `agent-harness`, WRITE lease |
| `dev-verifier` | 0-token `scripts/dev_verifier.py` | `role:mesh.dev.verifier` | `role:human.approver`, executor, `topic:mesh.verify` | none |
| `human:operator` | CLI (`agent-bus claim/publish`) | `role:human.approver` | `approval_ack` | n/a |

Envelope kinds used (the bus accepts only its fixed set): `task`, `approval_req`, `approval_ack`. Large outputs travel as Claim-Check artifacts: `file://var/artifacts/<envelope>-<agent>.md#sha256=<hex>`.

```text
watchdog --task--> executor --task(branch,commit)--> verifier --approval_req--> human
planner  --task--> critic   --approval_req--------------------------------------> human
verifier --task(failure details)--> executor        (bounded by ttl_hops)
```

## 3. Invariants

1. **Quota preflight.** Before claiming, the runner requires `agy usage --json` to exit 0 with `status == "SUCCESS"` and every bucket of the model's group to have `remaining_fraction >= 0.15`; otherwise it exits 2 without claiming.
2. **Outer-runner ownership.** `claim` -> heartbeat thread (`turn-check` every third of the claim lease) -> `agy -p ... --disable-slash-commands --output-format json --print-timeout 10m` -> `emit`. Any failure after the claim runs `fail-claim`, so no claim or lease leaks.
3. **Strict result parsing.** Success requires exit 0, valid JSON, `status == "SUCCESS"`, and no `finished_reason` or `error` (agy exits 0 even when tools were denied).
4. **Read-only cells.** Planner and critic run in the workspace root; the runner snapshots `git status` and `git diff` before and after and fails closed if they differ.
5. **Executor.** Runs only inside its leased worktree under `agents/var/worktrees/`. The host runner (not the model) commits on `mesh/dev-executor/<envelope>` with git hooks disabled, and rejects an empty diff.
6. **Claim-Check integrity.** Artifact URIs must stay under `var/artifacts/` and match their SHA-256 before a cell consumes them.
7. **Independent verification.** The verifier requires the worktree to live under `agents/var/worktrees/`, rejects diffs touching `CONSTITUTION.md`, `scripts/check_invariants.py`, or `[tool.invariants]`, and runs `scripts/check_invariants.py --root <worktree>` itself.
8. **Honest telemetry.** `agy` reports tokens but no USD: `usage.input_tokens`/`output_tokens` map to `emit --tokens-in/--tokens-out`; `cost_usd` stays `0.0`. `max_runs_per_day` is the effective breaker.

## 4. Exit criteria

- **Loop A (code):** watchdog finds the stale `modules/` wording in `agent-harness` -> executor fixes it in a worktree -> verifier passes -> operator approves and merges.
- **Loop B (review):** planner (Gemini) drafts `docs/03-agent-memory-v0.1-spec.md` -> critic (Claude) reviews it against the Constitution -> operator decides.
- Sharp edges recorded in [stage-1.5-notes.md](stage-1.5-notes.md).

## 5. Claim-to-test matrix

All in [../tests/test_stage15_cells.py](../tests/test_stage15_cells.py); `agy` is replaced by a fake executable, so no test touches the network or quota.

| ID | Claim |
|---|---|
| S1 | All five manifests load under the strict registry with the agreed roles, models, and Constitution mount. |
| S2 | The watchdog reports the stale-path signals on a dirty target and none on a clean one. |
| S3 | A failed `agy usage --json` preflight or low quota exits 2 and leaves the task unclaimed. |
| S4 | Planner emits a hash-verified artifact with token telemetry; a tampered URI or a mutated tree fails closed and requeues. |
| S5 | Executor commits on a `mesh/*` branch, leaves the primary tree untouched, leaks no leases; an agy error requeues and leaks nothing. |
| S6 | Verifier sends clean work to the human and failing work back to the executor. |
| S7 | Edits to governance files are rejected; a path escape is dead-lettered. |
| S8 | End to end: tick -> executor -> verifier -> human approval yields one causal trace with no lingering leases. |
