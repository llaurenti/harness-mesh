# `agent-memory` v0.1 — Progressive Disclosure & Offline "Dreaming" Curator Plan

- **Status:** Agreed design companion to [03-agent-memory-v0.1-spec.md](03-agent-memory-v0.1-spec.md) (feeds v0.1+ dreaming curator & `INDEX.md` follow-on)
- **Parents:** [03-agent-memory-v0.1-spec.md](03-agent-memory-v0.1-spec.md), [README.md](README.md), [../CONSTITUTION.md](../CONSTITUTION.md), [../HANDOFF.md](../HANDOFF.md), [backlog.md](backlog.md)

## 1. Purpose & Bounded-Context Seam

Enable continuous cross-session learning without retraining and without violating the core invariant that **`agent-memory` is a pure 0-LLM Data Plane**:

| Component | Pillar / Layer | Responsibility | Hard Invariant |
|---|---|---|---|
| **`agent-memory`** | Data & Knowledge Plane (stdlib-only) | Git-backed Markdown vault, YAML frontmatter validation, write-path secret scrubbing, Claim-Check `memory://` URIs + SHA-256, `read_scopes`/`write_scopes` ACLs, disposable SQLite FTS5 (+ optional local-embedding RRF) index, deterministic `reindex`. | **Zero LLM calls** on read, write, search, or `reindex`. |
| **`memory-curator`** | Ordinary `RoleSpec` Cell (`agent-harness`) | Offline "dreaming" consolidation: reads closed traces & artifacts, merges duplicate notes, records superseding updates, flags conflicts with human/pinned notes. | Runs in a `git_worktree` of the **vault repo** (separate from the `agent-memory` code repo), with **no** live external tools and **no** direct merge rights. |
| **`memory-verifier`** | 0-token deterministic verifier cell | Independently validates the curator's worktree diff before human review (Constitution Art. II.3). | Fail-closed on any pinned/human mutation, deleted active note, secret leak, missing provenance, batch cap breach, or schema error. |
| **`human:operator`** | `role:human.approver` | Reviews worktree diff + provenance summary via `approval_req` and approves merge. | Only `approval_ack` merges curator changes into the vault's primary branch. |

---

## 2. Frontmatter & Provenance Contract

Aligned with the canonical flat-scalar/list YAML subset in [03-agent-memory-v0.1-spec.md](03-agent-memory-v0.1-spec.md#L50-L88) (no nested mappings; unknown flat top-level properties are preserved in sorted key order after canonical keys):

```yaml
---
schema_version: 1
uri: memory://notes/retry-backoff-policy
kind: note
title: "Exponential backoff rules for outbound HTTP retries"
tags:
  - http
  - reliability
author: cell:workstation/memory-curator
created_at: 2026-12-13T18:00:00Z
updated_at: 2026-12-13T18:00:00Z
trace_id: trc_01jxyz000001
envelope_id: env_01jxyz9a2b3c
source_uris:
  - memory://artifacts/env_01-critic
pinned: false
status: active
supersedes: []
---
```

*(When `status: superseded`, add flat `superseded_by: memory://notes/<replacement>`; omit when `active` to stay strictly within the v0.1 string/int/bool/list YAML subset.)*

### Provenance & Immutability Rules
1. **No silent overwrites of human authority:** The curator MUST NEVER edit, supersede, or delete any file with `pinned: true` or `author: human:*`. If a newer trace contradicts such a note, the curator writes a separate conflict proposal under `conflicts/<slug>.md` citing both the existing URI and the contradicting `trace_id` / `source_uris` evidence for human resolution.
2. **Immutable supersede over deletion:** Active notes are never deleted by the curator. Replacing outdated cell-authored knowledge creates a new note with `supersedes: [memory://...]` and transitions the old note to `status: superseded` with `superseded_by: memory://...`.
3. **Mandatory provenance citations:** Every note created or modified by the curator MUST declare non-empty `trace_id` and `source_uris` referencing the closed trace and `memory://` Claim-Check URI(s) that motivated the change.

---

## 3. Progressive Disclosure (`INDEX.md`) & ACL Scoping

- **Per-namespace deterministic `INDEX.md`:** `agent-memory reindex` regenerates `<namespace>/INDEX.md` (e.g., `notes/INDEX.md`, `runbooks/INDEX.md`) sorted lexicographically by slug, one compact line per `status: active` note (`- [<slug>](<file>.md) — <title> [<tags>]`).
- **Natural `read_scopes` ACL enforcement:** Because each namespace folder owns its own `INDEX.md`, a cell restricted to `read_scopes = ["memory://notes/*"]` never sees titles from forbidden namespaces.
- **Superseded filtering with intact Claim-Checks:**
  - `INDEX.md` and default `search` / `recall` return `status: active` notes only (`--include-superseded` opts in for audits).
  - Direct `get memory://<uri>` resolves both `active` and `superseded` notes so historical bus envelopes and SHA-256 Claim-Checks never break.
- **Anti-merge-conflict invariant (locked):** The curator MUST NOT hand-edit or commit `INDEX.md` diffs inside its worktree. `memory-verifier` validates indexability via `agent-memory reindex --check`, and `agent-memory reindex` regenerates `INDEX.md` deterministically **post-merge**.

---

## 4. Dreaming Inputs, Cadence & End-to-End Flow

- **Inputs (100% vendor-agnostic):** Closed `agent-bus` trace summaries, Claim-Check artifacts (`memory://artifacts/*`), `human` `approval_ack` notes, and active `notes/*/INDEX.md` + referenced topic notes. Driver-specific raw logs (`var/artifacts/*-raw.json`) are excluded by default to minimize noise and secret-leakage surface.
- **Cadence:**
  - **v0.1:** Manual CLI trigger (`agent-harness run memory-curator`) during initial dogfooding.
  - **v0.2+:** 0-token `tick` watchdog gated by a monotonic watermark (`.curator/watermark.json`, tracking last processed `seq_id` / timestamp; dot-directory ignored by `agent-memory reindex`) firing when `>= N` new artifacts accumulate or on a daily schedule.
- **Blast-radius cap (anti-injection):** Each curator batch enforces a strict `max_notes_per_batch` ceiling (configured in the curator/verifier policy) so every `approval_req` diff stays small, human-auditable, and bounded against indirect prompt injection from artifacts.

```text
trigger (manual CLI in v0.1 -> watermark-gated 0-token tick in v0.2)
  -> role:mesh.memory.curator (vault git_worktree + WRITE lease)
       reads: closed bus traces, memory://artifacts/*, human approval_ack, active INDEX.md
       writes: consolidated notes (with trace_id + source_uris), status:superseded links,
               conflicts/<slug>.md (if contradicting pinned/human), monotonic watermark
       never edits: pinned/human notes, active deletions, or INDEX.md
  -> role:mesh.memory.verifier (0-token deterministic checks)
       1. zero edits/deletions to pinned:true or author:human:* files
       2. zero deleted active notes; every superseded note points to a valid target
       3. every added/modified note has valid v0.1 frontmatter + non-empty trace_id and source_uris
       4. changed note count <= max_notes_per_batch and zero INDEX.md edits in diff
       5. secret-scrub gate = 0 findings on all changed files
       6. agent-memory reindex --check passes cleanly
       7. watermark advances monotonically
  -> role:human.approver (approval_req with worktree diff + provenance summary)
  -> on approval_ack: merge worktree branch into vault primary + run `agent-memory reindex`
```

---

## 5. Seed Claim-to-Test Matrix (for dreaming curator & `INDEX.md` follow-on)

| ID | Invariant / Claim |
|---|---|
| M-D1 | `agent-memory reindex` deterministically generates per-namespace `INDEX.md` containing only `status: active` notes, sorted by slug, with zero LLM calls. |
| M-D2 | `search`/`recall` excludes `status: superseded` by default (unless `--include-superseded`), while direct `get memory://...` resolves superseded URIs with intact SHA-256 verification. |
| M-D3 | `read_scopes` ACL prevents a cell from reading either files or `INDEX.md` outside its permitted namespaces. |
| M-D4 | Write-path secret-scrub gate blocks/redacts secrets deterministically on every write, independent of prompt rules. |
| M-D5 | `memory-verifier` rejects any curator worktree diff that edits/deletes a `pinned: true` or `author: human:*` file, deletes an active note, omits `trace_id`/`source_uris`, edits `INDEX.md`, exceeds `max_notes_per_batch`, or fails secret-scrub / `reindex --check`. |
| M-D6 | Conflict against a `pinned: true` or `author: human:*` note succeeds only when emitted under `conflicts/<slug>.md` leaving the protected note untouched. |
| M-D7 | Watermark advances monotonically; re-running the curator with no new traces/artifacts is a deterministic 0-diff no-op. |
