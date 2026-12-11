# `agent-bus` v0.1 — Milestone 1 Specification

- **Date:** 2026-12-09
- **Status:** Milestone 1 Implementation Spec
- **Parent Blueprint:** [`docs/harness-mesh/README.md`](README.md)

## 1. Purpose & Four-Pillar Bounded Context

`modules/agent-bus/` is a standalone, zero-dependency (Python 3.12+ standard library only) operational **Communication, Discovery & Concurrency Plane** for the decentralized Harness Mesh:

| Pillar | Path | Owns |
|---|---|---|
| **Communication, Discovery & Concurrency** | `modules/agent-bus/` | `Envelope` routing (`Unicast | Role-Anycast | Topic-PubSub`), active `CellRegistration` discovery, fenced `READ | WRITE | SLOT` `Lease`s, Causal Audit DAG, CLI + stdio MCP bridge. |
| **Cell Lifecycle & Drivers** | `modules/agent-harness/` | Declarative `RoleSpec` manifests, bootstrap compiler, vendor `HarnessDriver`s, guardrails, kill switches. *(Untouched in Milestone 1.)* |
| **Data & Knowledge Plane** | `modules/ai-memory/` | Durable Git-backed Markdown + FTS5/vector RAG referenced via `memory://` Claim-Check URIs. |
| **Isolation Plane** | `modules/agent-sandbox/` | Hardened container + Squid egress allowlist + worktree execution boundary. |

### Engineering Constraints
- Python 3.12+ standard library only (`sqlite3`, `dataclasses`, `typing.Protocol`, `datetime`, `json`, `re`, `argparse`, `sys`, `uuid`, `unittest`). Zero third-party packages.
- Strict Ports & Adapters (`domain.py` -> `ports.py` -> `services.py` -> `adapters/` -> `cli.py`).
- Zero PII or NDA terms in code, tests, docs, or examples.

---

## 2. Addressing & Polymorphic Actors

- **Actor IDs (`from_actor`, `claimant`, `holder`):**
  - `cell:<node>/<instance>` (e.g., `cell:workstation/cursor-planner`)
  - `human:<id>` (e.g., `human:operator`)
  - `system:<id>` (e.g., `system:cron-ci`)
- **Destination Addresses (`to`):**
  - `cell:<node>/<instance>` — **Unicast** (only that specific cell may claim).
  - `role:<capability>` — **Anycast / Competing Consumers** (any active cell advertising `<capability>` may atomically claim).
  - `topic:<topic_name>` — **Pub/Sub Broadcast** (immutable event replayed via monotonic `seq_id` cursor `after_seq`, supporting exact topic or trailing prefix wildcard `topic:repo.*`).

---

## 3. Core Invariants & Physics

1. **Claim-Check Discipline & Secret Scrubbing:**
   - `payload_summary` is capped at `4,000` characters (`PayloadTooLargeError` above cap); heavy blobs must be stored in `ai-memory` and referenced via `context_uris` (`scheme://...` + optional `sha256`).
   - All summaries, tool-call labels, dead-letter reasons, and cell metadata are scrubbed through `SanitizerPort` before persistence.
2. **Causal `ttl_hops` & Trace Budget Conservation:**
   - Root envelopes (`parent_id=None`) create or bind a `trace_id` with `ttl_hops` in `1..32` (default `8`) and optional `budget.max_cost_usd`.
   - Child envelopes (`parent_id != None`) inherit `parent.trace_id` and decrement `ttl_hops <= parent.ttl_hops - 1` (attempting to inflate `ttl_hops` raises `CausalIntegrityError`).
   - If `ttl_hops <= 0` or cumulative `trace_id` spend exceeds root `max_cost_usd`, the terminal envelope is persisted with `status="dead_letter"` (`ttl_exhausted` / `trace_budget_exceeded`) so the Causal Audit DAG preserves the exact termination edge, and the call raises `TtlExhaustedError` / `BudgetExceededError` fail-closed.
3. **At-Least-Once Delivery & Dead-Letter Queue (`DLQ`):**
   - `cell:*` and `role:*` envelopes start `ready`, transition to `leased` on atomic `claim` (`attempt_count += 1`, `claim_expires_at`), and complete via `ack` -> `acked`.
   - Expired claim leases are automatically reclaimed on the next `claim`: reset to `ready` if `attempt_count < max_attempts`, or promoted to `dead_letter` once `attempt_count >= max_attempts`.
   - Wrong claimants cannot `ack` or `nack` another actor's lease (`ClaimConflictError`).
4. **Unified `READ | WRITE | SLOT` Leases, Kleppmann Fencing Tokens & Writer-Preference:**
   - Every lease has a mandatory `ttl_seconds` and expires deterministically on `ClockPort.now()` without background daemons.
   - `WRITE` leases increment a durable per-resource `fencing_epoch` (`1 -> 2 -> 3`, never resetting on release). Publishing with `fencing_resource` + `fencing_epoch` verifies the epoch is still current and actively held (`StaleFencingEpochError` if superseded or expired).
   - **Writer-Preference Fairness:** When a `WRITE` request is blocked by active `READ` leases, it records a TTL-bounded write-waiter; new `READ` requests from other holders are denied (`blocked_by_waiting_writer`) until the waiting writer acquires or its wait-TTL expires.
   - `SLOT` leases enforce counted pool capacity `K >= 1` and reject mixing `SLOT` with `READ`/`WRITE` or mismatched capacities on active resources (`LeaseModeConflictError`).

---

## 4. Interfaces

- **CLI (`modules/agent-bus/bin/agent-bus`):** `register`, `heartbeat`, `deregister`, `discover`, `publish`, `claim`, `ack`, `nack`, `poll`, `list`, `trace`, `lease acquire|renew|release|list`, `mcp`.
- **Stdio MCP Server (`agent-bus mcp`):** Zero-dependency JSON-RPC 2.0 supporting both newline-delimited JSON and `Content-Length` framing; exposes `bus_register`, `bus_discover`, `bus_publish`, `bus_claim`, `bus_ack`, `bus_poll_topic`, `bus_lease`, `bus_trace`.

---

## 5. Claim-to-Test Verification Matrix

| ID | Invariant / Behavior | Test Module |
|---|---|---|
| C1 | Address validation accepts valid `cell:`/`role:`/`topic:` and `cell:`/`human:`/`system:` actors and rejects malformed strings | `test_domain_and_routing.py` |
| C2 | Claim-Check rejects `payload_summary > 4000` chars & bad URIs; `RegexSanitizer` scrubs secrets before storage | `test_domain_and_routing.py` |
| C3 | Unicast (`cell:*`), Role-Anycast (`role:*` competing consumer), and Topic Pub/Sub (`topic:*` + wildcard `after_seq` replay) route accurately | `test_domain_and_routing.py` |
| C4 | Causal `trace_id` inheritance, `ttl_hops` non-inflation & exhaustion DLQ, and root `max_cost_usd` budget enforcement DLQ | `test_domain_and_routing.py` |
| C5 | At-least-once claim lease timeout reclamation, `nack` requeue vs. `max_attempts` DLQ, and wrong-claimant `ack`/`nack` rejection | `test_domain_and_routing.py` |
| C6 | Shared `READ` concurrency, exclusive `WRITE` exclusion, and deterministic TTL auto-expiry | `test_leases_and_fencing.py` |
| C7 | Kleppmann monotonic `fencing_epoch` across release/expiry cycles and fail-closed `StaleFencingEpochError` on stale publish | `test_leases_and_fencing.py` |
| C8 | Writer-preference fairness blocks new readers while a writer waits and unblocks automatically when wait-TTL expires | `test_leases_and_fencing.py` |
| C9 | `SLOT` semaphore enforces `capacity = K` and rejects `READ`/`WRITE` mode or capacity conflicts | `test_leases_and_fencing.py` |
| C10 | Full 2-harness E2E handshake: `cursor` (stdio MCP) <-> `agent-bus` <-> `agy` (CLI) + `human` approval + Causal Audit DAG rollup | `test_cli_and_mcp_e2e.py` |
| C11 | MCP stdio dual framing (newline JSON-RPC & `Content-Length`) and structured `isError: true` error resilience | `test_cli_and_mcp_e2e.py` |
