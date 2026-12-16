# HANDOFF — Harness Mesh

Self-contained launchpad for a fresh session. Read this, then [docs/README.md](docs/README.md) (architecture blueprint).

## 1. Ecosystem map

| Pillar | Bounded context | Status |
|---|---|---|
| `agent-bus/` | Communication, discovery, concurrency | **v0.2 shipped** (AGPL-3.0, 23 tests) |
| `agent-harness/` | Cell lifecycle, drivers, guardrails, kill switch, budgets | **v0.4 shipped** (AGPL-3.0, 84 tests, 0 skips) |
| `agent-memory/` | Data & knowledge plane | **v0.2 shipped** (AGPL-3.0, 51 tests, 0 skips, 0 line ratchets) |
| `agent-sandbox/` | Isolation plane | **v0.1 shipped** (AGPL-3.0, 49 tests, 0 skips, 0 line ratchets) |

## 2. Verified current state (Stage 1.5, Stage 2A & Stage 2B complete)

- **agent-bus v0.2:** SQLite WAL bus (`Unicast | Role-Anycast | Topic-PubSub`), discovery heartbeats, targeted `claim --id` out-of-order support, unified `READ | WRITE | SLOT` leases with monotonic `fencing_epoch` and writer-preference fairness, fail-closed `claim-renew`, causal audit DAG (`ttl_hops` + trace budget DLQ), ping-pong detection (`feat/ping-pong-detection`), CLI + stdio MCP (JSON-RPC 2.0), and full telemetry (`duration_ms`, `tokens_thinking`, `tokens_cache_read`).
- **agent-harness v0.4:** declarative `agent.toml` manifests (`[memory]` scopes, `[sandbox]` `container_sandbox`/`docker_sandbox` + `policy_file`/`net`, `[loop]` `notify_to`/`dispatch_ttl_hops`/`dispatch_max_cost_usd`), cache-stable `compile_bootstrap()` static prefix (`MD-I4`), `AgentMemoryCliAdapter` (`search`/`put`/`get` Claim-Checks), expanded `SandboxPort`/`SandboxCliAdapter` with `verify_attestation_valid` gating + `sandbox up|status|exec|verify|down` subcommands + best-effort teardown on `prune-worktree`/`fail-claim`, bus-backed tick notifications + `HumanDriverAdapter` (`human inbox|deliver|decide` with write-ahead `fsync` 2.C idempotency), secret/forbidden-term guardrails, two-level fail-closed kill switch (`pause`/`resume`), `prune-worktree`, rolling 24h `[budget]` circuit breaker.
- **Stage 1.5 self-hosted dev cells:** 6 cell manifests under `agents/` (`dev-watchdog`, `dev-planner`, `dev-critic`, `dev-executor`, `dev-executor-sandbox`, `dev-verifier`) plus `scripts/mesh_runner.py` closed Loop A (worktree fix) and Loop B (`docs/03-agent-memory-v0.1-spec.md` review), recording 17 sharp edges in [docs/stage-1.5-notes.md](docs/stage-1.5-notes.md) and 5 Stage 2B sharp edges in [docs/stage-2b-notes.md](docs/stage-2b-notes.md).
- **agent-memory v0.1:** standalone Git repo (`agent-memory/`) implementing Markdown + YAML frontmatter vault, `lstat`/`O_NOFOLLOW` cross-namespace symlink rejection, `flock`/`O_EXCL` atomic IO, idempotent `_ALREADY_REDACTED_RE` scrub gate, disposable SQLite FTS5 BM25 + optional loopback `urllib` vector RRF (`k=60`) with lock-free `reindex` circuit-breaker, single-domain `AccessScope` ACLs, CLI, and dual-framed stdio MCP server.
- **agent-sandbox v0.1:** standalone Git repo (`agent-sandbox/`) implementing hardened rootless Podman isolation (`--userns=keep-id`, non-root, `--cap-drop=ALL`, `--read-only`, size-capped `tmpfs`, `--init`, zero sockets), host-trusted `policy.toml` + tighten-only `--net none|allowlist`, sanitized `.git/config` + isolated `git_worktree` projection, symlink-safe secret/harness masking + `0600` `--env-file` stripping, Squid egress allowlist sidecar (`mode="1777"` `/run` tmpfs, internal IPv4 wiring, RFC1918/loopback/metadata/raw-IP denies), and live `agent-sandbox verify` (`V1..V7` 7/7 passing with 0 failures on both `--net none` and `--net allowlist`, writing `verify-attestation.json`).
- **Specs:** [docs/01-agent-bus-v0.1-spec.md](docs/01-agent-bus-v0.1-spec.md), [docs/02-agent-harness-v0.3-spec.md](docs/02-agent-harness-v0.3-spec.md), [docs/03-agent-memory-v0.1-spec.md](docs/03-agent-memory-v0.1-spec.md), [docs/04-agent-harness-v0.4-spec.md](docs/04-agent-harness-v0.4-spec.md), [docs/05-agent-sandbox-v0.1-spec.md](docs/05-agent-sandbox-v0.1-spec.md), [docs/06-agent-memory-v0.2-dreaming-spec.md](docs/06-agent-memory-v0.2-dreaming-spec.md). (Historical bus/harness specs still use old `modules/...` paths.)

## 3. Locked decisions

- Umbrella repo tracks `AGENTS.md`, `HANDOFF.md`, `.gitignore`, `docs/`, and local dev `agents/`. The four pillar directories are gitignored standalone repos.
- **`agent-memory` is a pure Data & Knowledge Plane.** No reminders, no notifiers, no scheduler inside it. Reminders, scheduled alerts and human notifications move to `agent-bus` plus a `human` driver in `agent-harness` v0.4.
- **Python 3.12+ stdlib only, everywhere, permanently.** Hybrid retrieval = SQLite FTS5 BM25 + optional local embedding server over stdlib `urllib` + stdlib cosine similarity + Reciprocal Rank Fusion; must degrade cleanly to BM25-only when offline.
- `agent-memory` and `agent-sandbox` are **built fresh from the invariants below**, not ported from earlier prototypes.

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

1. **Stage 1.5 — self-hosted dev cells (complete).** Manifests under `agents/`, `scripts/mesh_runner.py`, Loop A + Loop B closed, 17 sharp edges captured.
2. **Stage 2A — `agent-memory` v0.1 + `agent-harness` v0.4 (complete).** Shipped `agent-memory` v0.1, wired `agent-memory` into `agent-harness` v0.4 with `[memory]` scopes/`[loop]` bounds, migrated tick alerts onto `agent-bus` + `human` driver (`inbox`/`deliver`/`decide` with 2.C idempotency), added `prune-worktree` and bus `claim --id`, and removed all 3 skips.
3. **Stage 2B — `agent-sandbox` v0.1 (complete).** Shipped standalone `agent-sandbox/` v0.1 via Loop A (`dev-executor-sandbox` -> `dev-verifier`), passed live rootless Podman `verify` (`V1..V7`, 0 failures on `--net none` and `--net allowlist`), wired expanded `SandboxPort` / `SandboxCliAdapter` / `sandbox` CLI into `agent-harness`, and pulled forward the `compile_bootstrap()` cache-prefix fix (`MD-I4`).
4. **Stage 2C — Empirically-Gated Memory Consolidation (`agent-memory` v0.2 + Dreaming `2.B`, complete; `tick` dreaming gated on opt-in Layer 3 `B1` replay).** Shipped `agent-memory` v0.2 (51 tests, `MD-1..3`, `MD-9`, `MD-11`), `agent-harness` injection telemetry + pre-RRF floor forwarding (84 tests), `memory-curator` / `memory-verifier` cells + 0-token `scripts/memory_verifier.py` (`MD-5..8`), `scripts/memory_health.py` (`MD-10`), and opt-in `scripts/memory_benchmark.py` (`B1`). Automated `tick` dreaming remains disabled until `memory_benchmark.py` passes live Stage A + Stage B.
5. **Stage 3 — multi-node mesh (v1.0).** Pluggable broker adapter (NATS JetStream leaf nodes or WireGuard/Headscale HTTP gossip) with no change to `RoleSpec`, `Envelope` or drivers.

## 6. First session checklist

1. Read [CONSTITUTION.md](CONSTITUTION.md), then run `python3 scripts/check_invariants.py --strict-sync` (invariants + every pillar's tests; expect 40 umbrella, 23 bus, 80 harness, 33 memory, 49 sandbox passing, 0 skips, 0 errors/warnings).
2. Explore interactively with `./bin/docs-nav` (or read `docs/README.md` sections 1–3).
3. Start Stage 2C implementation from [docs/06-agent-memory-v0.2-dreaming-spec.md](docs/06-agent-memory-v0.2-dreaming-spec.md) (Slice 2C-1: `agent-memory` v0.2).
