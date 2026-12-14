# `agent-harness` v0.4 — Stage 2A Part 2 Specification

- **Date:** 2026-12-13
- **Status:** Agreed Specification (Stage 2A Part 2 — Implemented)
- **Pillar Path:** `agent-harness/` (standalone AGPL-3.0-or-later Git repository)
- **Parent Governance & Specs:** [CONSTITUTION.md](../CONSTITUTION.md), [HANDOFF.md](../HANDOFF.md), [docs/README.md](README.md), [01-agent-bus-v0.1-spec.md](01-agent-bus-v0.1-spec.md), [02-agent-harness-v0.3-spec.md](02-agent-harness-v0.3-spec.md), [03-agent-memory-v0.1-spec.md](03-agent-memory-v0.1-spec.md), [stage-1.5-notes.md](stage-1.5-notes.md), [backlog.md](backlog.md)

> **Epistemic labels (Constitution Art. I §1):** Repo facts cite verified paths and line numbers *(verified)*. Design consequences are marked *(inferred)*.

---

## 1. Purpose & Scope

Complete **Stage 2A** by retiring all legacy `ai-memory` coupling in `agent-harness` v0.3, wiring `agent-harness` v0.4 onto the shipped `agent-memory` v0.1 Data Plane *(verified: `agent-memory` commit `19c565a`, 33/33 tests passing under `--strict-sync`)*, migrating reminders/alerts onto `agent-bus` + a new **`human` driver** with crash-recovery idempotency keys (**backlog 2.C**), and closing the highest-friction Stage 1.5 sharp edges (#1 and #4 in [stage-1.5-notes.md](stage-1.5-notes.md)).

### Concrete Deliverables
1. **Pure Data-Plane `MemoryPort` + `AgentMemoryCliAdapter`:** Replace `AiMemoryCliAdapter` (`due`, `remind`, `recall_sessions`, `remember_session`) *(verified: `agent-harness/src/agent_harness/ports.py:67-93`, `adapters/memory_cli.py:23-205`)* with scoped `agent-memory` v0.1 CLI calls (`search`, `put`, `get`) returning Claim-Check `memory://...#sha256=...` receipts. Remove all 3 allowlisted `ai-memory` skips in `agent-harness/pyproject.toml:34-44` so the entire mesh runs with **0 skips**.
2. **Bus-Backed Tick Notifications & `human` Driver (with 2.C Idempotency):** Move `tick(on_signal="notify")` and `tick` error alerts off `MemoryPort.remind()` onto `agent-bus` (`to = loop.notify_to`, default `role:human.approver`). Add `HumanNotifierPort` + `adapters/human_driver.py` (`outbox` JSONL default + optional stdlib `urllib` `ntfy` backend) with deterministic write-ahead idempotency deduplication, plus `agent-harness human inbox|deliver|decide`.
3. **Manifest `[memory]` & `[loop]` Extensions (Stage 1.5 Sharp Edge #1):**
   - `[memory]`: add `read_scopes`, `write_scopes`, `rag_enabled` (defaulting safely from `id`/`namespace` for backward compatibility with existing manifests).
   - `[loop]`: add `notify_to` (default `"role:human.approver"`), `dispatch_ttl_hops` (`1..32`), and `dispatch_max_cost_usd` (`>= 0.0`), forwarded to `agent-bus publish`. Retire dead `remind_in` *(breaking cleanup—see §5)*.
4. **Post-Merge Worktree Cleanup (Stage 1.5 Sharp Edge #4):** Add `prune_worktree()` + CLI `agent-harness prune-worktree <agent_id> [--session <id>] [--delete-branch]`, failing closed if the session still holds an active claim/lease or if the path escapes `<var_dir>/worktrees/`.

### Explicit Non-Goals (Deferred per [backlog.md](backlog.md))
- Ordered `Deny`/`Transform` before `Confirm` and raw-artifact PII audit (**2.D** — deferred).
- `agent-sandbox` container/egress enforcement (**2.E** — Stage 2B).
- Dreaming curator cell & per-namespace `INDEX.md` (**2.B** — Stage 2A follow-on per [03-agent-memory-dreaming-plan.md](03-agent-memory-dreaming-plan.md)).
- Causal ancestor preconditions on `agent-bus` (**2.G** — Stage 2+).

---

## 2. Locked Invariants

### H1. Pure Data-Plane Memory Boundary (Zero Reminder/Scheduler Coupling)
- `MemoryPort` exposes ONLY `search`, `put`, and `get`. `due()`, `remind()`, and `DueReminder` are deleted *(Constitution Art. V)*.
- `compile_bootstrap()` removes `## Due Reminders (ai-memory)` *(verified: `services.py:348-366`)* and renders `## Latest Session Handoffs (agent-memory)` via `MemoryPort.search(..., kind="session", read_scopes=...)`, displaying canonical `uri` and short `sha256[:12]`. If the `agent-memory` binary is missing or fails, bootstrap degrades to a structured warning (never crashing `spawn`).
- `checkpoint()` scrubs secrets via `GuardrailPort`, writes `kind="session"` to `memory://sessions/<agent_id>/<note_id>` with `author = cell:<node>/<agent_id>`, `write_scopes = spec.memory_write_scopes`, and active session `trace_id`/`envelope_id` (if bound), and persists the canonical Claim-Check fragment `memory://...#sha256=<hex>` in `SessionRecord.last_handoff_id`.
- `AgentMemoryCliAdapter` invokes `agent-memory` with `shell=False`, strips `ANTIGRAVITY_CSRF_TOKEN` from child env, and passes explicit `--vault`, `--index`, `--read-scope`, `--write-scope`, and `--json`.

### H2. Manifest Scope & Loop Validation
- `[memory].read_scopes` and `[memory].write_scopes` accept lists of `memory://` scope patterns (validated fail-closed at load time). When omitted in existing manifests, defaults are:
  - `read_scopes = (f"memory://sessions/{spec.id}/*",)` (plus `f"memory://{spec.memory_namespace}/*"` when `namespace` is non-empty and distinct)
  - `write_scopes = (f"memory://sessions/{spec.id}/*",)`
- `[loop].notify_to` defaults to `"role:human.approver"` and must match a valid bus destination (`role:*`, `cell:*`, `topic:*`).
- `[loop].dispatch_ttl_hops` (optional int) must be in `1..32` when set; `[loop].dispatch_max_cost_usd` (optional float) must be `>= 0.0` when set. Both are forwarded to `BusPort.publish` on `tick(on_signal="dispatch")`.
- `[loop].remind_in` is **retired** (rejected as an unknown key by strict TOML loading; no workspace manifests in `agents/*/agent.toml` use it *(verified)*).

### H3. Bus-Backed Notifications & `human` Driver with Crash-Recovery Idempotency (2.C)
- On `tick` outcome `SIGNAL` (with `on_signal="notify"`) or `ERROR`:
  - **Primary path (bus wired):** Publishes a scrubbed envelope to `spec.loop_notify_to` (`kind="event"` if destination is `topic:*`, else `kind="approval_req"`), recording `dispatched.id` as `TickResult.reminder_id` and `notified=True`.
  - **Fallback path (no bus wired, `HumanNotifierPort` wired):** Delivers directly via `HumanNotifierPort` with deterministic `idempotency_key = f"tick:{spec.id}:{outcome.lower()}:{payload_sha256[:12]}"`.
  - **Neither wired:** Records `notified=False` honestly without calling `agent-memory`.
- **`human` driver (`HumanNotifierPort` + `adapters/human_driver.py`):**
  - `human inbox` lists ready envelopes addressed to `role:<role>` (default `role:human.approver`) via `BusPort.list_envelopes(status="ready", to=...)`.
  - `human deliver` scans ready envelopes for the target role and notifies via the selected backend (`outbox` JSONL at `<var_dir>/human-outbox.jsonl` or `ntfy` HTTP POST via stdlib `urllib.request`) **without prematurely `ack`ing the bus envelope** (preserving open HITL state until the human decides).
  - **Crash-recovery idempotency (backlog 2.C):** Every delivery is keyed by `idempotency_key = envelope.id` (or `tick:...` on direct fallback) in `<var_dir>/human-outbox.jsonl`. Before firing an external backend (`ntfy`), the adapter checks the journal and records a write-ahead `"dispatched"` entry atomically (`O_APPEND` + `fsync`, plus `X-Idempotency-Key` header on `ntfy`). Re-running `human deliver` after a crash or on cron **never duplicates** a previously delivered alert.
  - `human decide <envelope_id> --actor human:<id> --decision approved|rejected --note "..." [--to <dest>]`:
    1. Claims the target envelope (or verifies the caller's active claim),
    2. Runs `GuardrailPort.scrub_secrets` on the decision note,
    3. Publishes `kind="approval_ack"` with `parent_id=<envelope_id>`, `to=<dest or sender_of_req>`, and summary `"[APPROVED|REJECTED] <note>"`,
    4. `ack`s `<envelope_id>` and appends a `HUMAN_DECIDE` audit event.
  - Rejects non-`http://`/`https://` URLs for `ntfy` fail-closed.

### H4. Safe Post-Merge Worktree Pruning
- `HarnessService.prune_worktree(agent_id, *, session_id=None, delete_branch=False)` locates the target session (default: latest session with a `worktree_path`), and fails closed (`WorkspaceLeaseError`) if:
  - the session still holds an active `claimed_envelope_id` or `lease_id`, OR
  - `worktree_path` resolves outside `<var_dir>/worktrees/`.
- Removes the worktree via `git -C <base_repo> worktree remove --force <wt_path>` (tolerant if directory was already manually deleted, running `git worktree prune`), optionally deletes the `mesh/*` branch via `git -C <base_repo> branch -D <branch>` only when `delete_branch=True` and branch starts with `mesh/`, clears `worktree_path=None` on `SessionRecord`, and logs `WORKTREE_PRUNED`.

### H5. Structural Integrity & Line Ratchets (Constitution Art. III)
- Python 3.12+ stdlib only; strict hexagonal layers (`domain -> ports -> services -> adapters -> cli`).
- **Zero `[tool.invariants.line_ratchet]` increases** in `agent-harness/pyproject.toml` (`cli.py <= 1028`, `domain.py <= 822`, `services.py <= 1685`, `guardrails_regex.py <= 590`). New adapter code lives in `adapters/memory_cli.py` and `adapters/human_driver.py` (`<= 500` lines each).
- All 3 `[tool.invariants.allowed_skips]` entries in `agent-harness/pyproject.toml` are deleted.

---

## 3. Public Interface Changes

### Ports (`src/agent_harness/ports.py`)
- **`MemoryPort`** (replaces legacy `due`/`recall_sessions`/`remember_session`/`remind`):
  - `search(query, *, limit, read_scopes, namespace=None, kind=None, tags=()) -> list[MemoryHit]`
  - `put(*, uri, kind, title, body, author, write_scopes, tags=(), trace_id="", envelope_id="", source_uris=(), create_only=False) -> MemoryPutReceipt`
  - `get(uri, *, read_scopes, expected_sha256=None) -> MemoryDocument`
- **`BusPort`** (additive):
  - `publish(...)` gains optional `ttl_hops: int | None = None`, `max_cost_usd: float = 0.0`.
  - `list_envelopes(*, status: str | None = None, to: str | None = None, limit: int = 50) -> list[BusEnvelopeView]`
- **`HumanNotifierPort`** (new):
  - `deliver(*, idempotency_key: str, title: str, body: str, metadata: tuple[tuple[str, str], ...] = ()) -> HumanDeliveryRecord`
  - `list_deliveries(*, limit: int = 50) -> list[HumanDeliveryRecord]`

### CLI (`bin/agent-harness`)
- Global memory flags updated to match `agent-memory` v0.1:
  - `--memory-bin` (default: `AGENT_MEMORY_BIN` or sibling `agent-memory/bin/agent-memory`)
  - `--memory-vault` (replaces `--memory-dir`)
  - `--memory-index` (replaces `--memory-db`)
- New subcommands:
  - `agent-harness human inbox [--role <cap>] [--limit N] [--json]`
  - `agent-harness human deliver [--role <cap>] [--backend outbox|ntfy] [--ntfy-url URL] [--limit N] [--json]`
  - `agent-harness human decide <envelope_id> --actor human:<id> --decision approved|rejected --note <text> [--to <dest>] [--json]`
  - `agent-harness prune-worktree <agent_id> [--session <id>] [--delete-branch] [--json]`

---

## 4. Steelmanning Key Design Trade-Offs (Constitution Art. I §4)

1. **`human deliver` notifies without `ack`ing vs. claiming & `ack`ing immediately:**
   - *Competing option:* Claim and `ack` the `approval_req` inside `human deliver` so it cannot be re-notified.
   - *Why rejected:* Prematurely `ack`ing destroys the bus's open HITL queue state—an operator running `human inbox` later would see an empty queue even though no decision was made. Keeping the envelope `ready` and deduplicating delivery via `idempotency_key = envelope.id` in `<var_dir>/human-outbox.jsonl` preserves both clean queue semantics and crash-safe at-most-once notifications.
2. **Retiring `[loop].remind_in` & `--memory-dir`/`--memory-db` cleanly vs. keeping shims:**
   - *Competing option:* Keep `remind_in` and `--memory-dir`/`--memory-db` as deprecated no-op aliases until v0.5.
   - *Why rejected:* No tracked manifests in `agents/*/agent.toml` use `remind_in` *(verified)*, and keeping dead flags adds silent misconfiguration risk (a user setting `remind_in = "2h"` would silently expect delayed delivery that no longer exists) and burns line-ratchet budget in `cli.py` and `registry_toml.py`. Failing closed immediately is cleaner *(Constitution Art. V & VI)*.
3. **Where `human decide` claims the target envelope:**
   - *Failure mode to watch:* `agent-bus claim` claims the *oldest* ready envelope for a role, not an arbitrary `envelope_id`. If two `approval_req` envelopes are queued and the human decides the second one first, `claim(role)` would claim the first one!
   - *Clean resolution:* Check if `agent-bus` needs an optional `--id <envelope_id>` filter on `claim` (a ~5-line additive filter in `agent-bus`!) OR let `human decide` publish `approval_ack` with `parent_id=<envelope_id>` and claim+ack `<envelope_id>` when targeted. Adding optional `envelope_id: str | None = None` to `agent-bus claim` (backward-compatible) makes `human decide <envelope_id>` work cleanly out-of-order with zero race conditions.

---

## 5. Claim-to-Test Verification Matrix

All tests run under `python3 scripts/check_invariants.py --strict-sync` with **0 skips** and zero network access (stdlib local HTTP test server for `ntfy`).

| ID | Invariant / Claim | Target Test Module |
|---|---|---|
| H4-1 | `AgentMemoryCliAdapter` round-trips real `bin/agent-memory` `put`, `get` (with SHA-256 verification), and `search` with `read_scopes`/`write_scopes` ACL enforcement and secret-scrub rejection. | `agent-harness/tests/test_adapters_and_cli.py` |
| H4-2 | `compile_bootstrap` renders `## Latest Session Handoffs (agent-memory)` with `memory://` Claim-Checks, omits legacy `Due Reminders`, and degrades cleanly to a warning when `agent-memory` binary is missing. | `agent-harness/tests/test_services.py` |
| H4-3 | `checkpoint` writes a secret-scrubbed `kind=session` note to `agent-memory` under `memory://sessions/<agent>/<id>` and records `memory://...#sha256=...` on `SessionRecord.last_handoff_id`. | `agent-harness/tests/test_services.py`, `test_adapters_and_cli.py` |
| H4-4 | Manifest loading validates `[memory].read_scopes`/`write_scopes`/`rag_enabled` and `[loop].notify_to`/`dispatch_ttl_hops`/`dispatch_max_cost_usd`, supplies safe scope defaults for legacy manifests, and rejects retired `remind_in`. | `agent-harness/tests/test_bus_mesh_v04.py` |
| H4-5 | `tick(on_signal="dispatch")` forwards `dispatch_ttl_hops` and `dispatch_max_cost_usd` to `agent-bus publish`; `tick(on_signal="notify")` and `ERROR` publish alerts to `loop.notify_to` on `agent-bus` (or fall back to `HumanNotifierPort` when bus is unwired). | `agent-harness/tests/test_kill_switch_and_tick.py`, `test_bus_mesh_v04.py` |
| H4-6 | `human deliver` delivers pending `role:human.approver` envelopes to `outbox` and loopback `ntfy` HTTP server without premature `ack`, and is strictly idempotent across retries/restarts keyed by `envelope.id` (2.C). | `agent-harness/tests/test_bus_mesh_v04.py` |
| H4-7 | `human decide` claims the exact target `envelope_id`, publishes a scrubbed `approval_ack` linked via `parent_id`, `ack`s the `approval_req`, and works out-of-order when multiple approvals are queued. | `agent-harness/tests/test_bus_mesh_v04.py` |
| H4-8 | `prune-worktree` removes an emitted worktree (and optional `mesh/*` branch), clears `SessionRecord.worktree_path`, logs `WORKTREE_PRUNED`, and fails closed on active claim/lease or path escape. | `agent-harness/tests/test_bus_mesh_v04.py` |
| H4-9 | Real multi-binary E2E (`bin/agent-harness` + `bin/agent-bus` + `bin/agent-memory`): `tick(notify)` → `human deliver` (idempotent repeat) → `human decide` → `checkpoint` → `spawn` recalls Claim-Check handoff; **0 skipped tests** across the entire mesh. | `agent-harness/tests/test_adapters_and_cli.py`, `test_kill_switch_and_tick.py`, `test_bus_mesh_v04.py` |
