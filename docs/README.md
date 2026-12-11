# Harness Mesh — Decentralized Control & Data-Plane Architecture (DNA Gist)

> **Status:** Exploratory Architecture Blueprint (Pre-Implementation DNA)  
> **Scope:** Cross-evolving four orthogonal open-source pillars — `agent-bus`, `agent-harness`, `agent-memory`, and `agent-sandbox` — into a workflow-stateless, vendor-agnostic peer mesh.

---

## 1. Core Thesis: Minimal "DNA" Over a Global Master

In network theory (End-to-End Principle, IP packet `TTL` + forwarding) and Wolfram-style local rewrite systems, resilient global topologies do **not** come from a fat central orchestrator ("God control plane"). A central master creates a single point of failure, couples domain workflows into infrastructure, and blocks **fracture evolution** (independent nodes evolving offline on a workstation, CI runner, or remote VPS).

Instead, every machine runs the **exact same workflow-stateless Peer Node kernel**. Planning, orchestration, execution, human-in-the-loop (HITL) approvals, and multi-node clustering emerge from **local routing & lease rules** over a tiny invariant primitive set:

- **Communication, Discovery & Concurrency Plane (`agent-bus/`):** Owns operational `Envelope` routing (`Unicast | Role-Anycast | Topic-PubSub`), active `ServiceDiscovery` heartbeats, unified `READ | WRITE | SLOT` `Lease`s with fencing tokens, and the append-only Causal Audit DAG (`trace_id` / `parent_id`). Zero LLM/IDE coupling.
- **Cell Lifecycle & Vendor Driver Plane (`agent-harness/`):** Declarative `RoleSpec` manifests, deterministic bootstrap compilation, `HarnessDriver`s (`agy`, `cursor`, `claude-code`, `exec`, `human`), guardrails, fail-closed Kill Switches, and budget circuit-breakers.
- **Data & Knowledge Plane (`agent-memory/`):** Durable Git-backed Markdown + artifact store + pluggable `SearchIndexPort` (SQLite FTS5 BM25 today, hybrid BM25 + vector RAG tomorrow). Control-plane packets carry lightweight **`memory://` Claim-Check URIs + SHA-256 hashes**, never multi-megabyte blobs.
- **Isolation Plane (`agent-sandbox/`):** OS/container/worktree execution boundary + default-deny Squid egress allowlist enforcing blast-radius limits per activation.

---

## 2. DDD Ubiquitous Language (Retiring the Overloaded Word "Agent")

"Agent" collapses five distinct concepts (prompt persona, running process, vendor IDE, cron loop, network actor). Splitting it along DDD bounded-context seams keeps the kernel tiny:

| Term | Bounded Context | What It Owns | Key Invariant |
|---|---|---|---|
| **`RoleSpec`** | Declarative Genome | Versioned manifest (`TOML`/`YAML`) declaring capabilities, subscribed roles/topics, allowed emissions, memory R/W scopes, sandbox policy, guardrails, and max budget. | **Personas (`planner`, `orchestrator`, `executor`, `critic`) are `RoleSpec` manifests, not hardcoded engine classes.** |
| **`HarnessDriver`** | Vendor Runtime Port | Adapter translating standard `Envelope`s into a concrete tool: `agy` (Antigravity `ConversationService` + CLI/MCP), `cursor` (Cursor CLI/MCP pull bridge), `claude-code` (`claude --print`), `exec` (0-token scripts), and `human` (CLI/`ntfy`). | **HITL is just a `human` driver on a `RoleSpec`**, never ad-hoc `if` spaghetti in the router. |
| **`Cell`** | Live Activation | A concrete running or leased instance of a `RoleSpec` bound to a `HarnessDriver` on a specific `Node`, isolated in `agent-sandbox`. | Holds explicit heartbeat-backed `Lease`s; never mutates unleased shared state. |
| **`Envelope`** | `agent-bus` Wire Unit | Immutable causal packet carrying `id`, `trace_id`, `parent_id`, `from`, `to`, `kind`, `ttl_hops`, `budget_remaining`, `payload_summary`, `context_uris`, and `telemetry`. | Every hop decrements `ttl_hops` and deducts spend; infinite loops terminate by protocol physics. *(DDD context mapping: transport uses `Envelope`/`Packet`/`Frame` internally; `agent-harness` projects to `Task`, `Event`, `Approval` at its boundary.)* |
| **`Lease`** | Concurrency & Pools | Heartbeat-backed `READ | WRITE | SLOT` lock with mandatory `expires_at` and monotonic `fencing_epoch`, governing live workspaces (`in_place`), `git_worktree` merge gates, memory namespaces, and shared pools (`pool:local-gpu`). | Auto-expires on missed heartbeat so crashed `Cell`s never deadlock; stale epochs fail closed. |
| **`Node`** | Decentralized Peer | Any host (laptop, WSL2, k3s VPS) running `agent-bus`, `agent-harness`, `agent-memory`, and `agent-sandbox`, optionally peering with other `Node`s over WireGuard/Headscale. | Runs 100% standalone offline; federation is additive, never required. |

> **Emerging Polymorphic Concept (`Actor`):** Reserved (not prematurely abstracted) for the common protocol shared by anything that emits or claims packets on `agent-bus` — whether an LLM `Cell`, a `Human`, or a deterministic 0-token script.

---

## 3. Visual Architecture

### 3.1 Decentralized Peer Node & Plane Separation (Single Node -> Multi-Node Mesh)

```mermaid
flowchart TB
  subgraph nodeA["Node A (Workstation: agy, cursor, human)"]
    subgraph cpA["Control Plane Kernel (Workflow-Stateless)"]
      discA["Service Discovery Table (Capabilities and Heartbeats)"]
      busA["Local BusPort (SQLite WAL -> NATS or RabbitMQ)"]
      leaseA["Lease and Pool Manager (R/W Locks and Semaphores)"]
      gateA["Guardrail, Kill-Switch and Budget TTL Gate"]
      auditA["Append-Only Causal Audit DAG (Tokens, Cost, Tools)"]
    end
    subgraph cellsA["Active Cells via HarnessDriver"]
      cA1["Cell: planner (driver: cursor via MCP/CLI)"]
      cA2["Cell: executor (driver: agy via RPC/CLI)"]
      cA3["Cell: approver (driver: human via CLI/ntfy)"]
    end
    subgraph dpA["Data Plane (agent-memory)"]
      memA["Durable Notes and Artifacts (memory:// URIs)"]
      ragA["SearchIndexPort (FTS5 BM25 -> Hybrid Vector RAG)"]
    end
    subgraph isoA["Isolation Plane (agent-sandbox)"]
      sbxA["Hardened Container + Squid Egress + git worktree"]
    end

    cellsA <--> cpA
    cA2 --> isoA
    cellsA -. "Claim-Check URIs" .-> dpA
    cpA --> auditA
  end

  subgraph nodeB["Node B (Remote Peer / VPS: claude-code, exec)"]
    subgraph cpB["Control Plane Kernel (Identical Binary)"]
      discB["Service Discovery Table (Local + Peer Gossip)"]
      busB["Local BusPort (SQLite WAL -> NATS Leaf)"]
      leaseB["Lease and Pool Manager"]
      gateB["Guardrail, Kill-Switch and Budget TTL Gate"]
      auditB["Append-Only Causal Audit DAG"]
    end
    subgraph cellsB["Active Cells via HarnessDriver"]
      cB1["Cell: executor (driver: claude-code headless)"]
      cB2["Cell: verifier (driver: exec 0-token tests)"]
    end
    subgraph dpB["Data Plane (agent-memory)"]
      memB["Synced Memory / Artifacts"]
    end
    subgraph isoB["Isolation Plane"]
      sbxB["k3s Job or Container Sandbox"]
    end

    cellsB <--> cpB
    cB1 --> isoB
    cB2 --> isoB
    cellsB -. "Claim-Check URIs" .-> dpB
    cpB --> auditB
  end

  bridge["Optional Peer Mesh Bridge (Headscale WireGuard / NATS Leaf / HTTP Gossip)"]
  busA <--> bridge
  discA <--> bridge
  bridge <--> busB
  bridge <--> discB
```

### 3.2 Addressing, Service Discovery & HITL-as-a-Cell Routing

```mermaid
flowchart LR
  env["Incoming Envelope (id, trace_id, parent_id, to, ttl_hops)"] --> check["Budget, Kill-Switch and TTL Gate"]
  check -- "ttl_hops == 0 or budget exceeded" --> dlq["Dead-Letter + Audit ERROR + Notify Human"]
  check -- "valid" --> router["Address Router + Service Discovery"]

  router -- "to: role:planner (Anycast)" --> qRole["Competing-Consumer Role Queue (Atomic Lease Claim)"]
  qRole --> anyCell["First Idle Cell Advertising role:planner"]

  router -- "to: cell:nodeA/agy-42 (Unicast)" --> exactCell["Exact Stateful Cell (nodeA/agy-42)"]

  router -- "to: topic:ci.failed (Pub/Sub)" --> fanout["Topic Fan-Out (Offset Replayable)"]
  fanout --> sub1["Subscribed RoleSpec A"]
  fanout --> sub2["Subscribed RoleSpec B"]

  router -- "to: role:human.approver (HITL Gate)" --> hitl["Human Driver (CLI / ntfy) - Pauses Causal Branch"]
  hitl -- "emits approval_ack (parent_id = req.id)" --> router
```

### 3.3 Causal Task Execution, R/W Worktree Lease & Claim-Check Memory

```mermaid
sequenceDiagram
  participant Planner as Planner Cell (cursor or agy)
  participant Memory as Data Plane (agent-memory and RAG)
  participant Bus as agent-bus (Routing, Discovery, Audit)
  participant Lease as agent-bus Lease Manager (R/W and Pools)
  participant Exec as Executor Cell (agy or claude)
  participant Sandbox as agent-sandbox (in-place or worktree)
  participant Guard as Guardrail Gate
  participant Human as Human Actor (human.approver)

  Planner->>Memory: Save spec note (memory-uri notes/spec-123)
  Planner->>Bus: Publish task (to role executor.ts, ttl_hops=4, max_cost=1.00)
  Bus->>Bus: Check Kill-Switch, positive ttl_hops, budget, append Causal Audit DAG

  Exec->>Bus: Claim next task for role executor.ts (atomic consumer lease)
  Bus-->>Exec: Deliver task (id=env_01, fencing_epoch=7)
  Exec->>Lease: Acquire WRITE Lease (repo app, ttl=900s) and SLOT (sandbox-pool)
  Lease-->>Exec: Lease granted (lease_id, epoch=7, expires_at)

  Exec->>Memory: Read spec-123 and scoped RAG context
  Exec->>Sandbox: Run build and tests inside isolated boundary
  Sandbox-->>Exec: Tests passed with diff artifact
  Exec->>Memory: Save artifact (memory-uri artifacts/diff-123)

  Exec->>Guard: Scan outbound summary and artifact for secrets or forbidden terms
  Guard-->>Exec: PASS (zero error violations)
  Exec->>Lease: Release WRITE Lease and pool SLOT
  Exec->>Bus: Publish approval_req (parent_id=env_01, tokens_in, tokens_out, cost_usd)

  Bus->>Human: Deliver approval_req via CLI or ntfy
  Human->>Bus: Publish approval_ack (parent_id=env_02, decision=approved)
```

---

## 4. Concrete "DNA" Gists

### Gist A — Universal `Envelope` Wire Schema (JSON)

Every inter-cell message, tool-call audit record, and HITL gate shares one causal packet shape:

```json
{
  "schema_version": 1,
  "id": "env_01JXYZ9A2B3C",
  "trace_id": "trc_01JXYZ000001",
  "parent_id": "env_01JXYZ800000",
  "timestamp_utc": "2026-12-09T18:45:00Z",
  "from": "cell:workstation/cursor-planner-01",
  "to": "role:executor.typescript",
  "kind": "task",
  "ttl_hops": 4,
  "budget": {
    "max_cost_usd": 1.0,
    "max_wall_seconds": 600
  },
  "payload_summary": "Implement retry backoff in HTTP client and pass unit tests.",
  "context_uris": [
    {
      "uri": "memory://notes/spec-123",
      "sha256": "e3b0c44298fc1c14"
    }
  ],
  "telemetry": {
    "driver": "cursor",
    "model": "sonnet",
    "tokens_in": 4200,
    "tokens_out": 850,
    "cost_usd": 0.024
  }
}
```

### Gist B — Declarative `RoleSpec` Manifest (`role.toml`)

Personas (`planner`, `orchestrator`, `executor`) are pure capability & permission manifests — zero custom subclasses in the engine:

```toml
[role]
id = "executor-typescript"
version = "0.1.0"
capabilities = ["executor", "executor.typescript"]
preferred_drivers = ["agy", "cursor", "claude-code"]

[routing]
subscribes = ["role:executor.typescript", "topic:repo.tests.failed"]
emits_allowed = ["role:verifier", "role:human.approver", "topic:task.completed"]

[memory]
read_scopes = ["memory://notes/*", "memory://sessions/*"]
write_scopes = ["memory://artifacts/executor-typescript/*"]
rag_enabled = true

[resources]
sandbox_profile = "docker_sandbox"
workspace_strategy = "git_worktree"     # "in_place" (direct R/W lease) | "git_worktree" (CoW + branch merge lease)
required_pools = ["pool:sandbox-slots"]
max_concurrent_cells = 2
lease_ttl_seconds = 900

[safety]
max_cost_usd_per_day = 5.0
approval_required_for = ["git_push", "external_message", "prod_deploy"]
local_guardrails_file = "agents/executor-typescript/guardrails.local.toml"
```

### Gist C — Push + Pull (MCP / CLI) Vendor-Agnostic Driver Symmetry

Different coding harnesses expose different control surfaces (`agy` supports local RPC push via `ConversationService`; `cursor` is primarily interactive IDE + CLI/MCP). Instead of brittle UI automation, both speak the same protocol via a **Push Driver** or a **Pull MCP/CLI Bridge**:

```text
Push Mode (daemon/tick spawns a Cell):
  HarnessDriver.spawn(role_spec, envelope) -> agy RPC | claude --print | exec script

Pull Mode (interactive IDE joins the local Node as a peer Cell via MCP or CLI):
  mesh register --role planner --driver cursor   # registers heartbeat in Service Discovery
  mesh claim    --role planner                   # atomically leases next matching Envelope
  mesh lease    --resource repo:app/wt-1 --rw write --ttl 900
  mesh recall   --query "retry backoff"          # queries agent-memory SearchIndexPort
  mesh emit     --parent env_01 --to role:executor.typescript --uri memory://notes/spec-123
```

---

## 5. Anti-Overengineering Evolution Ladder

Every stage is independently useful and keeps `BusPort`, `LeasePort`, `DiscoveryPort`, `SearchIndexPort`, and `DriverPort` stable so infrastructure can swap without rewriting manifests or tools:

| Stage | Target | Storage / Transport | What It Unlocks |
|---|---|---|---|
| **Stage 0 (historical)** | `agent-harness` v0.2 | `sessions.json` + `audit.jsonl` | Single-shot `spawn`, 0-token `tick`, fail-closed `pause`/`resume`, regex/NDA `guard`. |
| **Stage 1 (shipped)** | `agent-bus` v0.2 + `agent-harness` v0.3 | Stdlib SQLite WAL (`bus` + `leases` + `discovery`) | Competing-consumer role queues, `seq_id` replay, fenced `READ \| WRITE \| SLOT` leases (`in_place` / `git_worktree`), stdio MCP/CLI bridge, fenced-turn invariant, rolling 24h budget breaker. |
| **Stage 1.5 (next)** | Self-hosted dev cells | Existing v0.3 + v0.2 | Dogfood real multi-driver workflows (`agy`, `cursor`, `claude-code`, `exec`, `human`) inside this workspace and capture sharp edges before v0.4. |
| **Stage 2A** | `agent-memory` v0.1 + `agent-harness` v0.4 | Markdown source of truth + derived SQLite FTS5 (+ optional local-embedding vectors, RRF) | **Pure Data Plane** (no reminders/notifiers): `memory://` Claim-Check URIs + SHA-256, role-scoped R/W ACLs, stdio MCP. Reminders/alerts migrate onto `agent-bus` + a `human` driver in harness v0.4. Stdlib only. |
| **Stage 2B** | `agent-sandbox` v0.1 (greenfield) | Container + egress allowlist + worktree | Default-deny egress, single-project mount, anti-tamper policy mounts, `verify` self-test suite, harness `SandboxPort` wiring. |
| **Stage 3 (`v1.0`)** | Multi-Node Decentralized Mesh | Pluggable broker adapter (**NATS JetStream** leaf nodes or WireGuard HTTP gossip over Headscale) | Seamless workstation <-> VPS peer routing with zero changes to `RoleSpec`, `Envelope`, or drivers. |
