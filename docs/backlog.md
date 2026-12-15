# Harness Mesh — Architectural Backlog & Deferred TODOs

Tracked items captured from comparative review (including `Busson/agent_harness_2027`), aligned with [CONSTITUTION.md](../CONSTITUTION.md) (Python 3.12+ stdlib-only, hexagonal walls, subtraction over addition, fail-closed determinism).

> **Long-term direction note:** Converging toward a stdlib-only inside-the-loop harness remains a future option, but only as organically demanded *after* the greenfield pillars (`agent-memory`, `agent-sandbox`) ship.

---

## Agreed (queued for upcoming milestones)

### 2.C — Crash-recovery idempotency keys (`agent-harness` v0.4 / `agent-bus`)
- **Problem:** Bus claims and lease expiration provide at-least-once delivery. If a runner or driver crashes *after* an external side-effect (e.g., `ntfy` human alert, git push, webhook) and *before* `ack`/`emit`, retry executes the side-effect twice.
- **Target invariant:** Every side-effecting adapter (starting with the `human` driver in `agent-harness` v0.4 and `scripts/mesh_runner.py`) receives a deterministic idempotency key derived from `envelope.id` (or `envelope.id:attempt`) and deduplicates against its local outbox/journal before re-firing.
- **Follow-up to decide:** Whether `agent-bus publish` itself should also accept an optional `idempotency_key` column so crashing between `publish` and `ack` returns the existing child envelope instead of appending a duplicate.

---

## Deferred TODOs

### 2.D — Ordered gate precedence, telemetry PII hygiene & actionable bounce feedback (`agent-harness` v0.4)
- [ ] **Strict gate precedence:** Enforce deterministic `Deny` and `Transform` (secret/PII redaction) *before* emitting `approval_req` to `role:human.approver`, so humans are never prompted to approve actions that deterministic guardrails will reject anyway.
- [ ] **Per-rule `on_error` policy:** Keep security/fencing/guardrail rules strictly `on_error = "deny"` (fail-closed); allow non-security style lints to declare explicit `on_error` behavior if introduced.
- [ ] **Telemetry & raw-artifact PII scrub:** Audit `audit.jsonl` and `var/artifacts/*-raw.json` to ensure raw secrets/PII masked at the prompt boundary do not leak into observability logs.
- [ ] **Actionable verifier feedback:** Standardize `dev-verifier` → `dev-executor` rejection payloads so every failure states *what* failed and *what concrete condition must hold* on retry (avoiding vague rejection loops).

### 2.E — Hardened `agent-sandbox` `verify` self-test traps & policies (`docs/05-agent-sandbox-v0.1-spec.md`, Stage 2B)
- [ ] **Public-internet default-deny check:** `verify` must test that unallowlisted *public* hosts fail closed in addition to RFC1918, loopback, and link-local cloud metadata (`169.254.169.254`), preventing allowlist-only-on-private-IP bugs.
- [ ] **Project `.env` deny:** Explicitly deny reading `*/.env` (and similar secret dotfiles) even inside the mounted project directory unless explicitly opted in.
- [ ] **Strip host harness extensions:** When running a full coding CLI inside `agent-sandbox`, strip/disable host-inherited MCP servers, hooks, and settings so the container cannot silently reach host integrations.
- [ ] **Proxy-injected credentials & echo-leak protection:** If egress proxies inject provider API keys outside the container, add a `verify` test confirming echoed response headers cannot leak the injected credential back into the sandbox.

### 2.F — Chaos verification & role-consolidation discipline (Stage 2A/2B)
- [ ] **Stdlib chaos `unittest` cases:** Add deterministic fault-injection tests for every new pillar:
  - `agent-memory`: offline or corrupted local embedding server → clean degradation to BM25-only without fabricated results.
  - `agent-harness` / runner: corrupted/tampered Claim-Check artifact hash and mid-turn driver timeout → fail-closed `fail-claim` with zero lease leaks.
- [ ] **Role-consolidation check (Constitution Art. V):** Keep `RoleSpec` cells split only where separation of powers (writer ≠ verifier), isolation boundaries, model diversity, or async/HITL scheduling require it—fix misleading tool/CLI contracts and use scoped `memory://` docs instead of multiplying redundant specialist cells.

### 2.G — Declarative causal preconditions on the trace DAG (`agent-bus` Stage 2+)
- [ ] **Ancestor-role precondition gate:** Support lightweight declarative preconditions queried directly against the existing SQLite `envelopes` causal DAG (e.g., `requires_ancestor_from = ["role:mesh.dev.verifier"]` before a merge/release cell may act or emit), giving temporal workflow enforcement in ~15 lines of stdlib Python with zero external policy DSLs.

---

## Status of sibling items from the same review
- **2.A (Causal ping-pong detection):** Implemented in `agent-bus` branch `feat/ping-pong-detection` (fail-closed `PingPongLoopError` + terminal DLQ record, default `window=6, min_unique=3`).
- **2.B (Memory progressive disclosure & offline "Dreaming" curator cell):** Agreed specification in [06-agent-memory-v0.2-dreaming-spec.md](06-agent-memory-v0.2-dreaming-spec.md) (Stage 2C, superseding the seed in [03-agent-memory-dreaming-plan.md](03-agent-memory-dreaming-plan.md)).
