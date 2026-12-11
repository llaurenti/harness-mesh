# HANDOFF — Harness Mesh

Self-contained launchpad for a fresh session. Read this, then [docs/README.md](docs/README.md) (architecture blueprint).

## 1. Ecosystem map

| Pillar | Bounded context | Status |
|---|---|---|
| `agent-bus/` | Communication, discovery, concurrency | **v0.2 shipped** (AGPL-3.0, 16 tests) |
| `agent-harness/` | Cell lifecycle, drivers, guardrails, kill switch, budgets | **v0.3 shipped** (AGPL-3.0, 60 tests: 57 run incl. M8 worktree E2E, 3 allowlisted `ai-memory` skips until v0.4) |
| `agent-memory/` | Data & knowledge plane | **Greenfield** |
| `agent-sandbox/` | Isolation plane | **Greenfield** |

## 2. Verified current state (Stage 1 complete)

- **agent-bus v0.2:** SQLite WAL bus (`Unicast | Role-Anycast | Topic-PubSub`), discovery heartbeats, unified `READ | WRITE | SLOT` leases with monotonic `fencing_epoch` and writer-preference fairness, fail-closed `claim-renew`, causal audit DAG (`ttl_hops` + trace budget DLQ), CLI + stdio MCP (JSON-RPC 2.0).
- **agent-harness v0.3:** declarative `agent.toml` manifests, deterministic bootstrap compilation, atomic `sessions.json`, `antigravity` and `prompt` runtimes, secret/forbidden-term guardrails, two-level fail-closed kill switch (`pause`/`resume`), 0-token `tick` (`notify` / `dispatch`), `audit.jsonl`, bus integration (`claim`, `turn-check`, `emit`, `fail-claim`), fenced `in_place` / `git_worktree` isolation, rolling 24h `[budget]` circuit breaker.
- **Live proofs already done:** a cross-vendor handshake (Antigravity <-> agent-bus <-> Cursor) that produced the fenced-turn invariant, and an autonomous loop: watchdog tick -> dispatch -> fenced `git_worktree` executor -> human approval.
- Specs: [docs/01-agent-bus-v0.1-spec.md](docs/01-agent-bus-v0.1-spec.md), [docs/02-agent-harness-v0.3-spec.md](docs/02-agent-harness-v0.3-spec.md). (These historical specs still use old `modules/...` paths.)

## 3. Locked decisions

- Umbrella repo tracks `AGENTS.md`, `HANDOFF.md`, `.gitignore`, `docs/`, and local dev `agents/`. The four pillar directories are gitignored standalone repos.
- **`agent-memory` is a pure Data & Knowledge Plane.** No reminders, no notifiers, no scheduler inside it. Reminders, scheduled alerts and human notifications move to `agent-bus` plus a `human` driver in `agent-harness` v0.4.
- **Python 3.12+ stdlib only, everywhere, permanently.** Hybrid retrieval = SQLite FTS5 BM25 + optional local embedding server over stdlib `urllib` + stdlib cosine similarity + Reciprocal Rank Fusion; must degrade cleanly to BM25-only when offline.
- `agent-memory` and `agent-sandbox` are **built fresh from the invariants below**, not ported from earlier prototypes.
- Heads-up: `agent-harness` v0.3 still has an `ai-memory`-shaped `MemoryPort` adapter (`due`, `recall`, `remember`, `remind`) and defaults to looking for an `ai-memory` binary. It degrades to warnings when absent. v0.4 replaces it.

## 4. Invariants to carry forward (requirements, not code)

**agent-memory**
- Git-backed, Obsidian-friendly Markdown + YAML frontmatter is the canonical source of truth.
- Derived SQLite index is disposable; `reindex` rebuilds it from Markdown at any time.
- Zero LLM calls on default write/read/search paths.
- Secret-scrub gate before every write.
- New: `memory://` Claim-Check URIs with SHA-256 integrity hashes (bus envelopes carry URIs, never blobs); role-scoped `read_scopes` / `write_scopes` ACLs; hybrid BM25 + vector RRF behind a `SearchIndexPort`; stdio MCP server consistent with `agent-bus mcp`.

**agent-sandbox**
- Only the project directory is mounted; host home, SSH/cloud credentials and agent auth/history dirs are invisible.
- Non-root, all capabilities dropped, `no-new-privileges`, read-only rootfs, no container-runtime socket, memory/CPU/PID limits.
- Default-deny egress: workload on an internal-only network, sole exit via an allowlist proxy (80/443, no raw IPs); explicit `--net none` mode.
- Anti-tamper: the policy directory is mounted read-only; `.git/hooks` and `.git/config` read-only, with `core.hooksPath` and `core.fsmonitor` pinned off inside.
- Ships a `verify` self-test suite that must report 0 failures; first-class `git_worktree` support and a design for running the whole agent inside the container.

## 5. Roadmap

1. **Stage 1.5 — self-hosted dev cells (start here).** Create minimal `agents/` manifests in this workspace (e.g. watchdog, planner, fenced worktree executor, human approver) on harness v0.3 + bus v0.2. Dogfood multiple drivers (`agy`, `cursor`, `claude-code`, `exec`) and record sharp edges.
2. **Stage 2A — `agent-memory` v0.1 + `agent-harness` v0.4.** Write `docs/03-agent-memory-v0.1-spec.md` first; implement TDD; then harness v0.4 wires it in and migrates reminders/alerts to bus + `human` driver.
3. **Stage 2B — `agent-sandbox` v0.1.** Write `docs/04-agent-sandbox-v0.1-spec.md`; build; wire into harness `SandboxPort`.
4. **Stage 3 — multi-node mesh (v1.0).** Pluggable broker adapter (NATS JetStream leaf nodes or WireGuard/Headscale HTTP gossip) with no change to `RoleSpec`, `Envelope` or drivers.

## 6. First session checklist

1. Read [CONSTITUTION.md](CONSTITUTION.md), then run `python3 scripts/check_invariants.py --strict-sync` (invariants + every pillar's tests; expect 16 bus + 57 harness passing, 3 allowlisted skips, 0 errors/warnings).
2. Skim `docs/README.md` sections 1–3.
3. Propose the Stage 1.5 dev-cell design (roles, drivers, bus topics, approval gates) and agree on it before writing code.
