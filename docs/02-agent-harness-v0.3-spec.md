# `agent-harness` v0.3 & `agent-bus` v0.2 — Milestone 2 Specification

- **Date:** 2026-12-09
- **Status:** Milestone 2 Implementation Spec
- **Parent Docs:** [`docs/harness-mesh/README.md`](README.md), [`docs/harness-mesh/01-agent-bus-v0.1-spec.md`](01-agent-bus-v0.1-spec.md)

## 1. Purpose

Wire `modules/agent-harness/` (v0.3) onto `modules/agent-bus/` (v0.2) via a strict Hexagonal `BusPort` + subprocess `AgentBusCliAdapter` (zero cross-package Python coupling, 100% stdlib), enforcing the fenced-turn invariant surfaced during the live `agy <-> cursor` handshake:

1. **`agent-bus` v0.2 (`extend_claim` / `claim-renew` / `bus_claim_renew`):** Fail-closed renewal of an active consumer claim lease (`claim_expires_at > now_iso`) plus automatic discovery heartbeat refresh. Never resurrects an already-expired claim.
2. **Declarative `RoleSpec` Extensions (`agent.toml`):** Optional `[bus]`, `[resources]`, `[budget]`, and `[loop].on_signal = "dispatch"` tables (100% backward-compatible with v0.2 manifests).
3. **Automatic Workspace & Pool Lease Management (`in_place` + `git_worktree`):** `claim` atomically acquires `required_pools` (`SLOT`) and the workspace `READ`/`WRITE` lease (or isolated Copy-on-Write `git worktree` + `mesh/<agent>/<env>` branch), binding `(claimed_envelope_id, trace_id, claim_expires_at, fencing_resource, fencing_epoch, lease_id, pool_lease_ids, worktree_path, worktree_branch)` onto `SessionRecord`. On any lease/worktree failure, `claim` rolls back partial leases and `nack(requeue=True)`s immediately.
4. **Fenced-Turn Invariant (`turn-check` & `emit`):**
   - `turn-check` refreshes discovery TTL, consumer `claim_expires_at`, and workspace/pool leases before each tool turn; if the `WRITE` fence or consumer claim has expired or been superseded, it automatically `nack`s the task, releases remaining leases, clears session bindings, and raises `StaleFenceOrClaimError`.
   - `emit` checks `[bus].emits_allowed` (`RoutingPermissionError`) and secret/NDA `GuardrailPort` (`GuardrailBlockedError`), automatically attaches `(parent_id, fencing_resource, fencing_epoch)`, and on `StaleFenceOrClaimError` automatically `nack`s instead of `ack`ing.
5. **Rolling 24h `[budget]` Circuit-Breaker:** Evaluates `AuditLogPort` over the trailing 24 hours (`max_runs_per_day`, `max_cost_usd_per_day`) before `spawn`, `claim`, and `tick(on_signal="dispatch")`, failing closed with `BudgetCircuitOpenError` and recording `BUDGET_EXCEEDED`.

---

## 2. Claim-to-Test Verification Matrix

| ID | Invariant / Behavior | Test Module |
|---|---|---|
| M1 | `agent-bus` `extend_claim` / `claim-renew` / `bus_claim_renew` extends active claim + discovery heartbeat, and rejects expired or wrong-claimant claims fail-closed | `modules/agent-bus/tests/test_domain_and_routing.py` |
| M2 | `[bus]`, `[resources]`, `[budget]`, and `loop.dispatch_to` TOML manifest loading & validation reject invalid/unknown configs while keeping legacy manifests valid | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
| M3 | Rolling 24h `[budget]` circuit-breaker blocks `spawn` and `claim_work`, records `BUDGET_EXCEEDED`, and resets once the 24h window advances | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
| M4 | `claim_work` acquires `in_place` workspace lease + `required_pools` slots, persists fencing/claim state on `SessionRecord`, and rolls back (`nack` + release slots) when blocked | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
| M5 | Fenced-turn invariant: `heartbeat_turn` extends active claim/lease; stale `WRITE` epoch or expired claim auto-`nack`s (never `ack`s) and raises `StaleFenceOrClaimError` on both `heartbeat_turn` and `emit_on_bus` | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
| M6 | `emit_on_bus` enforces `[bus].emits_allowed` and secret/NDA guardrails before publish, attaches `fencing_epoch` + `parent_id`, `ack`s parent, releases leases, and logs USD spend | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
| M7 | `tick` with `loop.on_signal = "dispatch"` publishes structured signal onto `BusPort` (`to = loop.dispatch_to`) while respecting Kill Switch and `[budget]` | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
| M8 | Real multi-binary E2E (`bin/agent-harness` <-> `bin/agent-bus` <-> `bin/ai-memory` + real `git worktree`): `claim --spawn` -> `turn-check` -> commit on `mesh/...` branch -> `emit` -> verified fenced DAG, zero active leases, clean primary tree | `modules/agent-harness/tests/test_bus_mesh_v03.py` |
