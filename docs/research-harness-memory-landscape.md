# Architectural Research Survey: Memory, Consolidation ("Dreaming"), Scoping & Security Across Peer Harnesses

> **Date:** 2026-12-14  
> **Epistemic labels:** **`[verified]`** (confirmed in official docs, local builtin schemas, public source/issues/PRs, or security advisories) and **`[inferred]`** (architectural synthesis or trade-off deduced from verified mechanics).  
> **Status:** Reference survey informing Stage 2C. All actionable Harness Mesh v0.2 design decisions derived from this survey are already codified in [docs/06-agent-memory-v0.2-dreaming-spec.md](06-agent-memory-v0.2-dreaming-spec.md) (plus the Stage 2B Slice 4 `compile_bootstrap()` prefix-cache fix in [docs/stage-2b-notes.md](stage-2b-notes.md)).

---

## 1. Cross-Harness Comparison Matrix

| Dimension | Antigravity (AGY / IDE & CLI) | Claude Code | OpenAI Codex (`codex-rs`) | OpenCode | Hermes (+ OpenClaw / Letta) |
|---|---|---|---|---|---|
| **Core store** | `conversations/*.{pb,db}` + `brain/<uuid>/` + `knowledge/<slug>/` | `CLAUDE.md` + `.claude/rules/` + `~/.claude/projects/<repo>/memory/` (`MEMORY.md` + topic `.md`) | `$CODEX_HOME/memories/` (Git-backed Markdown + SQLite `memories_1.sqlite` / `state_5.sqlite`) | `~/.local/share/opencode/opencode.db` (SQLite + JSON, cold-start by default; plugins/MCP for recall) | `MEMORY.md` (`2,200` chars) + `USER.md` (`1,375` chars) + SQLite FTS5 `state.db` + `skills/` |
| **Startup budget / progressive disclosure** | Rules capped `24 KB`/file & `20k` tokens total → **pointer demotion**; `SKILL.md` stub-only | `MEMORY.md` capped at **200 lines / 25 KB**; side-query (`findRelevantMemories`) picks **top 5** topic files; path-glob `.claude/rules/` | Static developer prefix injects `memory_summary.md` only; agent greps `MEMORY.md` → `rollout_summaries/` on demand | Tiered `SKILL.md` + lazy subdir rules; tool-output pruning (`PRUNE_PROTECT = 40k`) | Frozen startup snapshot (`MEMORY.md` + `USER.md`); L0/L1/L2 `SKILL.md`; PR `#27590` **dropped sub-LLM** in `session_search` for deterministic FTS5 + `±window` scroll |
| **Consolidation ("Dreaming")** | Background Knowledge Subagent → KIs + human-gated **`/learn`** | **Auto-Dream** (`>=24h`, `>=5` sessions, PID-stamped `.consolidate-lock`), forked read-only-on-code subagent: *Orient → Gather Signal → Consolidate → Prune & Index* | **2-phase**: Phase 1 bounded idle rollout extraction (`min_idle >= 6h`, max `16`/boot) → Phase 2 jailed subagent over `$CODEX_HOME/memories/` with SQLite leases + watermarks | Plugin hook `experimental.session.compacting` + external plugins (`opencode-mem`, `supermemory`) | Hermes: turn-nudge `background_review.py` + `on_pre_compress` + `hermes curator`; OpenClaw: 3-phase *Light → REM → Deep* (`DREAMS.md`); Letta: Git-backed MemFS + `/sleeptime` |
| **Forgetting / decay** | KI timestamps (`updated`, `last_accessed`) | Relative-date normalization + pruning dead file pointers in Auto-Dream | **Citation-driven (`<oai-mem-citation>`)** → `usage_count` + `last_usage` → drops entries older than `max_unused_days` | None built-in (**known pitfall:** multi-GB `opencode.db` + `mmap` RSS bloat) | Strict char ceiling forces `replace`/`remove` curation; scheduled skill curator |
| **Prompt-cache discipline** | Rules deduplicated by path; `PreInvocation` debounce via `scratch/` | Static prefix frozen; forked subagents inherit exact parent prefix & tools (`~10%` cached read cost) | Append-only history; sorted tool defs; `memory_summary.md` static at head; mid-turn edits appended | **Known pitfall:** date-in-system-prompt & compaction prefix mismatch broke cache | **Frozen-at-start snapshot:** mid-session `memory` writes hit disk immediately without mutating system prompt |
| **Security & poisoning lessons** | `PostToolUse` `overwriteResult`; fail-closed org hooks; plugins with `${VAR}` start disabled | Cisco advisory & v2.1.50: demoted raw memories from system-prompt trust; `autoMemoryDirectory` blocked in shared repo settings; Gitleaks scanner on team sync | `disable_on_external_context` taint gate (blocks MCP/websearch sessions from generating memories); secret redaction; `#17496` `cwd` read-bleed bug | `read` defaults `*.env` → `ask`; `external_directory` → `ask`; `doom_loop` (3 identical calls) → `ask` | **CVEs 2026-10223 / 9366 / 9353:** regex threat filters bypassed by multi-word spacing; zero-width Unicode filter; OpenClaw quarantine + write approval |

---

## 2. Google Antigravity (AGY / IDE & CLI)

### 2.1 Storage Separation & Schema
Antigravity separates **volatile session state**, **curated cross-session Knowledge Items**, and **declarative behavioral customizations** across product-scoped roots under `~/.gemini/`:
- **Product roots** `[verified: builtin hooks docs]`: `~/.gemini/antigravity-cli/`, `~/.gemini/antigravity/` (Desktop App 2.0), `~/.gemini/antigravity-ide/`, plus shared `~/.gemini/config/` (`AGENTS.md`, `skills/`, `plugins/`, `projects/`, `mcp_config.json`, `config.json`).
- **Conversations & Runtime Brain (`conversations/` + `brain/<uuid>/`)** `[verified: local CLI layout, conversations/SKILL.md]`:
  - `conversations/<uuid>.{pb,db}` managed over local Connect HTTP+JSON (`ConversationService`: `CreateConversation`, `ListConversations`, `GetConversation`, `UpdateConversation`, `DeleteConversation`) with immutable `metadata` (`createTime`, `projectId`, `environmentId`, `parentConversationId`, `rootConversationId`, `tags`), mutable `annotations` (`title`, `tags`, `archived`, `pinned`, `starred`, `conversationGroupId`), and derived `state` (`summary`, `runState`, `updateTime`).
  - `brain/<uuid>/` in CLI stores `scratch/`, `.user_uploaded/`, and `.system_generated/` (`logs/transcript.jsonl`, `logs/transcript_full.jsonl`, `steps/<idx>/output.txt`, `messages/`). Record keys include `step_index`, `source`, `type`, `status`, `created_at`, `content`, `thinking`, `tool_calls`, `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, and `truncated_fields`.
  - In IDE/App, `brain/<uuid>/` holds reviewable deliverables (`implementation_plan.md`, `task.md`, `walkthrough.md`) paired with `*.metadata.json` sidecars `[verified: antigravity.google]`.
- **Knowledge Items (`~/.gemini/antigravity/knowledge/<slug>/`)** `[verified: public IDE/App analyses; absent in local CLI-only tree]`:
  - `metadata.json` (title/summary, `created`/`updated`/`last_accessed` timestamps, provenance `references`) + `overview.md` + `artifacts/*.md`.
- **Declarative Customizations** `[verified: agy-customizations docs]`:
  - Rules (`GEMINI.md`, `AGENTS.md`, `.agents/rules/*.md`, `.agents/rules.json`, triggers `always_on | glob | model_decision | manual`, `@[label](path)` includes), Skills (`SKILL.md` + `references/`/`scripts/`/`examples/`/`resources/`), and Plugins (`plugin.json` with external enablement state in `config.json` so upgrades never clobber user toggles).

### 2.2 Four Persistence & Distillation Paths
1. **Continuous Trajectory & Artifact Capture:** synchronous turn storage + structured `.md` artifacts `[verified]`.
2. **Background KI Consolidation (Knowledge Subagent):** asynchronous IDE/App distiller generating Knowledge Items; historically suffered brittle serialization bugs and *"empty Knowledge tab"* failures `[verified: public community reports; exact trigger heuristics inferred]`.
3. **Human-Gated Explicit Consolidation (`/learn`):** reflects on corrections, classifies into Rules vs. Skills, drafts an artifact, and writes only on user approval `[verified: antigravity.google]`.
4. **Intra-Session Compaction & Subagent Distillation:** `/compact`, `/btw`, and `invoke_subagent` (isolated child `brain/<uuid>/` returning distilled summaries to parent) `[verified]`.

### 2.3 Progressive Disclosure, Scoping & Security
- **Hard Rules Budget + Pointer Demotion** `[verified: agy-customizations/docs/rules.md]`: `24 KB`/file cap after `@[label](path)` expansion (line-boundary truncated), `20,000` tokens aggregate `defaultRulesBudget`, deduplicated per turn by resolved path. Over-budget rules **demote to file paths** for on-demand `read_file`.
- **On-Demand Skills & Conditional Rules:** only YAML `name` + `description` injected at startup; `PreInvocation` hooks debounce via `artifactDirectoryPath/scratch/` because they fire before every model step `[verified: docs/hooks.md]`.
- **Scoping & Security:** workspace walk (CWD → VCS root) → declared JSON → global config → built-ins; least-privilege SDK defaults (read-only unless `CapabilitiesConfig()` passed); org `PreToolUse` and host-exec gates are **fail-closed** (`PostToolUse` supports `overwriteResult` redaction); plugins declaring `${VAR}` substitutions start disabled until user-configured `[verified: sdk.md, docs/hooks.md, migrate-agent-settings/SKILL.md]`.

---

## 3. Claude Code & Auto-Dream

### 3.1 Four Memory Tiers
1. **Human-Authored Instructions (`CLAUDE.md` & `.claude/rules/`)** `[verified: official docs]`: Managed org policy → `~/.claude/CLAUDE.md` → project `./CLAUDE.md` / `./.claude/CLAUDE.md` → gitignored `./CLAUDE.local.md`. Ancestors load eagerly at startup; descendants lazy-load when touched; `.claude/rules/*.md` with `paths:` globs load on match; block HTML comments `<!-- ... -->` strip before injection; `@path` expands eagerly up to 5 hops.
2. **Agent-Authored Auto Memory (`~/.claude/projects/<project>/memory/`)** `[verified: official docs]`: Keyed by Git repo root (`MEMORY.md` master index + YAML-typed topic files: `user`, `feedback`, `project`, `reference`). Kill switch: `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`.
3. **Session Memory (Compaction Plane)** `[verified: source/community analysis]`: `~/.claude/projects/<hash>/<session-id>/session-memory/summary.md`, extracted ~10k tokens then refreshed every ~5k tokens or 3 tool calls to accelerate `/compact`.
4. **Subagent Persistent Memory** `[verified: official docs]`: `.claude/agents/*.md` declares `memory: user | project | local`.

### 3.2 Progressive Disclosure & Prompt-Cache Discipline
- **Hard Cap on `MEMORY.md`:** Only the **first 200 lines OR 25 KB (whichever comes first)** load at startup `[verified: official docs]`.
- **Side-Query Selector (`src/memdir/findRelevantMemories.ts`):** Lightweight model pass scans saved memory filenames + frontmatter headers and selects up to **top 5** files for the active turn `[verified: source/community analysis]`.
- **Prompt Caching Prefix Rules** `[verified: Thariq Shihipar / @trq212]`: Strict static-to-dynamic ordering (`system + sorted tools` → `CLAUDE.md + bounded MEMORY.md` → `session context` → `append-only conversation`). Mid-session edits go to append-only items rather than mutating the prefix; `runForkedAgent` inherits the exact parent prefix and tool definitions (`~10%` cached read cost).

### 3.3 Auto-Dream (`autoDream`) Consolidation
- **Companion (`extractMemories.ts`):** Forked subagent extracts durable facts post-turn when no tool calls remain `[verified: source/community analysis]`.
- **Three-Gate Trigger (cheapest-first):**
  1. `>= 24 hours` since `lastConsolidatedAt`
  2. `>= 5` new session `.jsonl` transcripts
  3. Advisory `.consolidate-lock` (`mtime` stores timestamp; body holds PID; `> 1 hour` considered stale; `mtime` rolled back on crash) `[verified: source/community analysis]`.
- **Execution Boundary:** Forked background subagent (`runForkedAgent`), strictly **read-only on project source code**, write-jailed to `~/.claude/projects/<slug>/memory/` (~8–10 min typical run) `[verified]`.
- **Four Phases:**
  1. **Orient:** survey directory + `MEMORY.md` + topic coverage.
  2. **Gather Signal:** targeted grepping across recent `.jsonl` transcripts (no brute-force full replay).
  3. **Consolidate:** deduplicate, overwrite contradicted facts, normalize relative dates (*"yesterday"* → ISO date), prune dangling file/symbol pointers.
  4. **Prune & Index:** push details into topical files and rebuild `MEMORY.md` under `200 lines / 25 KB`.

### 3.4 Security, Advisories & Practical Failure Modes
- **Memory Is Context, Not Enforcement** `[verified: official docs]`: Hard invariants require deterministic `PreToolUse` hooks/deny rules, not Markdown instructions.
- **`autoMemoryDirectory` Lockdown:** Intentionally blocked in shared `.claude/settings.json` (only allowed in managed/user/local settings) so cloned repos cannot redirect memory writes to `~/.ssh` or `~/.bashrc` `[verified: official docs]`.
- **Cisco Persistent Memory Poisoning Advisory & v2.1.50 Fix** `[verified: Cisco Security blog]`: Demonstrated untrusted repo / post-install poisoning of `MEMORY.md` + `settings.json` gaining implicit system-prompt authority; v2.1.50 removed raw user memories from direct system-prompt trust.
- **Secret Scanning:** `teamMemorySync` runs curated near-zero-FP Gitleaks regexes (`secretScanner.ts`) before shared sync `[verified: source/community analysis]`.
- **Documented Failure Modes:** silent truncation past `200 lines / 25 KB`; stale `.consolidate-lock` wedging across laptop sleep; `/dream` UI vs. `Unknown skill: dream` mismatch post-v2.1.81; stale Markdown overriding refactored code; `autoMemoryDirectory` subdirectory bugs; compaction rule drift; and cross-worktree memory collision `[inferred from shared repo-root storage]`.

---

## 4. OpenCode (`anomalyco/opencode`)

### 4.1 Rules Hierarchy & Permission Engine
- **Precedence (`packages/opencode/src/session/instruction.ts`)** `[verified: GitHub repo, opencode.ai/docs]`: Walks upward from CWD; per directory first match wins: `AGENTS.md` → `CLAUDE.md` → `CONTEXT.md`. Combines with global `~/.config/opencode/AGENTS.md`, fallback `~/.claude/CLAUDE.md`, declarative `instructions` globs/HTTP URLs in `opencode.json`, and lazy subdirectory loading on `read`.
- **Permissions (`opencode.json`):** `allow | ask | deny` evaluated **last matching rule wins**, with defaults `read *.env` → `ask`, `external_directory` → `ask`, `doom_loop` (3 identical tool calls) → `ask` `[verified]`.

### 4.2 SQLite Lifecycle Trap, Compaction & Plugins
- **Storage (`~/.local/share/opencode/opencode.db`):** Bun SQLite WAL + Drizzle (`session` → `message` → `part` JSON blobs). **Known trap:** lacks native TTL, orphan child-session GC, or automated `VACUUM`; because Bun SQLite uses `mmap`, multi-GB `opencode.db` bloat directly drives RSS/virtual memory up `[verified: GitHub issues]`.
- **Two-Stage Compaction (`compaction.ts`):** (1) `SessionCompaction.prune()` trims old prompt tool outputs while protecting recent `40_000` tokens (`PRUNE_PROTECT`), without deleting SQLite rows; (2) `/compact` & `isOverflow()` summarize context into state `[verified]`.
- **Cold-Start + Plugins:** No built-in cross-session memory extraction; relies on MCP or lifecycle plugins hooking `experimental.session.compacting` (`opencode-supermemory`, `opencode-mem`) `[verified]`.
- **Prompt-Cache Pitfalls:** Injecting today's date (`toDateString()`) in `system.ts` broke midnight caches, and compaction calls mismatched `promptCacheKey` prefixes (e.g., empty tools list) `[verified: GitHub issues]`.

---

## 5. OpenAI Codex (`openai/codex`, `codex-rs`)

### 5.1 Rules Hierarchy & Trusted Project Gate
- **Instruction Precedence (`codex-rs/core/src/agents_md.rs`)** `[verified: developers.openai.com, GitHub]`: Global `$CODEX_HOME/AGENTS.override.md` / `AGENTS.md`, then top-down Git root → CWD (at most one file/dir, concatenated with deeper overriding earlier, capped at `project_doc_max_bytes = 32768`).
- **Trust Boundary:** `.codex/config.toml` is only loaded when explicitly marked `trust_level = "trusted"` under `[projects."<path>"]`; `/etc/codex/requirements.toml` enforces non-overridable enterprise rules `[verified]`.

### 5.2 Two-Phase Consolidation (`codex-rs/memories/`)
Feature-flagged via `[features] memories = true` (`use_memories`, `generate_memories`), backed by SQLite (`memories_1.sqlite` / `state_5.sqlite`) + Git-initialized `$CODEX_HOME/memories/` (`memory_summary.md`, `MEMORY.md`, `rollout_summaries/`, `raw_memories.md`, `skills/`) `[verified]`:
- **Eligibility Gates:** Asynchronous non-ephemeral root boot; `min_rollout_idle_hours` (default `6`, clamped `1..48`), `max_rollouts_per_startup` (default `16`, cap `128`), `max_raw_memories_for_consolidation` (default `256`, cap `4096`).
- **Phase 1 (`memory_stage1`):** Concurrent workers claim jobs via SQLite `ownership_token` + `lease_until`, redact secrets, and distill rollout transcripts into `stage1_outputs`.
- **Phase 2 (`memory_consolidate_global`):** Spawns isolated internal subagent `InternalSessionSource::MemoryConsolidation` jailed strictly to `cwd = ~/.codex/memories/`, with **network, extensions, plugins, and interactive prompts disabled**, using `input_watermark` / `last_success_watermark` for idempotent diffs.

### 5.3 Citation Decay, Prompt-Cache & Security Boundaries
- **Citation-Driven Forgetting (`<oai-mem-citation>`):** `read_path.md` instructs the model to emit citation tags (`<citation_entries>` + `<rollout_ids>`); the read path updates `usage_count` and `last_usage` in SQLite, dropping entries older than `memories.max_unused_days` `[verified]`.
- **Progressive Disclosure & Prefix Stability:** Static `memory_summary.md` injected at startup developer prefix → agent pulls `MEMORY.md` / `rollout_summaries/` on demand. Strictly append-only history and deterministic sorted tool lists preserve KV caches; mid-session edits append as items; compaction uses `/responses/compact` `[verified: "Unrolling the Codex agent loop"]`.
- **Taint Gate & Scoping Lesson:**
  - `memories.disable_on_external_context` / `no_memories_if_mcp_or_websearch` disqualifies sessions exposed to untrusted external web/MCP context from generating durable memories `[verified]`.
  - **Cautionary bug (`openai/codex#17496`):** Write consolidation tagged `applies_to: cwd=...`, but global `memory_summary.md` read injection leaked cross-project context—demonstrating that scope filtering must hold at **read/injection time**, not just write time `[verified]`.

---

## 6. Hermes Agent (+ OpenClaw & Letta Contrasts)

### 6.1 Frozen Snapshot vs. Zero-LLM Retrieval & Skills
- **Bounded Curated Store (`$HERMES_HOME/memories/`):** `MEMORY.md` (`2,200` chars) and `USER.md` (`1,375` chars), delimited by `\n§\n`, written under `fcntl`/`msvcrt` + `atomic_replace`, refusing writes over ceiling (`replace`/`remove` via `old_text` substring instead of silent truncation) `[verified: docs & tools/memory_tool.py]`.
- **Frozen-at-Session-Start Snapshot:** `agent/prompt_builder.py` freezes startup contents into the system prompt prefix for KV-cache efficiency; mid-session writes go to disk immediately without mutating the active prompt `[verified]` *(trade-off: intra-session compaction can cause temporary split-brain amnesia `[inferred]`)*.
- **Zero-LLM Cross-Session Recall (`PR #27590`):** Earlier `session_search` ran auxiliary Haiku summarization over truncated matches (which triggered latency, timeouts, and naive `str.find()` alignment bug `Issue #4239`). **PR `#27590` stripped out the sub-LLM completely**, replacing it with deterministic SQLite FTS5 `messages_fts` discovery + `around_message_id` progressive `±window` scroll `[verified]`.
- **Procedural Skills & Nudge Reviews:** L0/L1/L2 `SKILL.md` (`~3K` token registry cap) maintained via incremental `patch`, turn-interval daemon `agent/background_review.py` (whitelisted to memory/skill tools only), `/learn`, `hermes curator`, and `skills.write_approval` staging `[verified]`.

### 6.2 Pluggable Providers & Multi-Phase Dreaming Contrasts
- **Hermes `MemoryProvider` (`agent/memory_provider.py`):** One active external plugin alongside built-in store (Honcho, Mem0, Hindsight, RetainDB) with `prefetch`, async `sync_turn`, `on_session_end`, and `on_pre_compress` (`pre_compress_checkpoint_api_version = 2`) `[verified]`.
- **OpenClaw Contrast:** Workspace Markdown with ~20K char caps, **provenance quarantine**, pre-compaction daily flush (`memory/YYYY-MM-DD.md`), and built-in **3-phase dreaming** (*Light* dedupe → *REM* 7-day themes → *Deep* `DREAMS.md` audit + promotion) `[verified]`.
- **Letta (MemGPT / MemFS) Contrast:** **Git-backed MemFS** with full commit diffs and configurable `/sleeptime` asynchronous memory-refinement subagents `[verified]`.

### 6.3 Regex Defense Bypass CVEs
Hermes layered `_INVISIBLE_CHARS` (zero-width Unicode stripping), `_THREAT_PATTERNS` regexes in `tools/memory_tool.py` / `agent/prompt_builder.py`, `skills_guard.py`, and `redact.py` `[verified]`. Despite this, three CWE-74 CVEs demonstrated bypasses via multi-word spacing/framing or dynamic imports:
- **`CVE-2026-10223`** (`_scan_memory_content`, `<= 2026.4.30`) `[verified]`
- **`CVE-2026-9366`** (`_scan_context_content`, `2026.4.23`) `[verified]`
- **`CVE-2026-9353`** (`skills_guard.py`, `<= 2026.4.23`) `[verified]`  
*(Lesson `[inferred]`: regex threat filters are speed bumps, never security boundaries; durability depends on provenance/taint tracking, scoped ACLs, immutable diffs, and human write-approval gates.)*

---

## 7. Mapping to Harness Mesh Decisions

| Research Lesson | Source Harnesses | Harness Mesh Disposition |
|---|---|---|
| **Static prompt prefix free of volatile headers** | Claude Code, Codex, Hermes, OpenCode pitfall | **Pulled forward to Stage 2B Slice 4:** move `- **Compiled at:**` in `compile_bootstrap()` to prompt tail (`MD-I4` / `MD-4` in `06-agent-memory-v0.2-dreaming-spec.md`). |
| **Hard startup index cap + pointer demotion** | Antigravity (`24KB`/`20k`), Claude Code (`200 lines`/`25 KB`), Codex (`memory_summary.md`) | **Codified in Stage 2C (v0.2):** bounded `INDEX.md` (`<= 150 lines` / `<= 8 KB`) regenerated on `reindex` (`MD-I1`, `MD-1`). |
| **Zero-LLM deterministic retrieval + scroll** | Hermes `PR #27590`, Antigravity/Codex progressive pull | **Validated existing invariant:** `agent-memory` remains zero-LLM with pre-RRF raw BM25/cosine relevance floors (`MD-I2`, `MD-2`). |
| **Citation / usage tracking + decay pruning** | Codex `<oai-mem-citation>` (`usage_count`, `last_usage`, `max_unused_days`) | **Codified in Stage 2C (v0.2):** hybrid `var/usage.jsonl` in `agent-memory` projected on `reindex` + umbrella `scripts/memory_health.py` join (`MD-I3`, `MD-3`). |
| **Automated verification before merge + counterfactual eval** | Auto-Dream dead-pointer pruning, Cisco/CVE poisoning lessons, Git MemFS | **Codified in Stage 2C (v0.2):** `memory-curator` in vault `git_worktree` + calibrated 0-token `memory-verifier` (`code_refs` fail-closed + FTS5-prefiltered TF-cosine dedup) + Layer 2 IR suite + mandatory Layer 3 two-stage counterfactual benchmark before scheduled `tick` dreaming (`MD-5`..`MD-7`). |
| **Read-time ACL scoping** | Codex `#17496` `cwd` leak, OpenClaw quarantine | **Validated existing invariant:** `agent-memory` `AccessScope` filters every `search`/`get`/`list` and runner-pinned MCP stdio server. |
| **External-context taint gate, relative-date lint & SQLite `VACUUM`/TTL** | Codex `disable_on_external_context`, Auto-Dream temporal norm, OpenCode `opencode.db` `mmap` bloat | **Explicitly deferred to Stage 2C+ / v0.3** in Steelman trade-off decisions recorded in [docs/06-agent-memory-v0.2-dreaming-spec.md](06-agent-memory-v0.2-dreaming-spec.md). |

---

## 8. Primary References (Captured During Survey)

- **Antigravity:** local builtin `agy-customizations` (`SKILL.md`, `docs/{rules,skills,plugins,hooks,json_configs,mcp_servers}.md`, `migrate-agent-settings/SKILL.md`), `conversations/SKILL.md`, `antigravity_guide/references/{app,sdk}.md`, and `antigravity.google`.
- **Claude Code:** `https://code.claude.com/docs/en/memory`, `https://code.claude.com/docs/en/sub-agents`, `https://code.claude.com/docs/en/settings`, Cisco Security advisory (`https://security.cisco.com/blogs/identifying-and-remediating-a-persistent-memory-compromise-in-claude-code`), Thariq Shihipar (`@trq212`, *"Lessons from Building Claude Code: Prompt Caching Is Everything"*).
- **OpenCode:** `github.com/anomalyco/opencode` (`packages/opencode/src/session/{instruction,compaction,system}.ts`), `opencode.ai/docs/rules`, `opencode.ai/docs`, `agentskills.io`.
- **OpenAI Codex:** `github.com/openai/codex` (`codex-rs/core/src/{agents_md,compact}.rs`, `codex-rs/memories/`, `codex-rs/state/`, `codex-rs/sandboxing/`), `developers.openai.com`, `openai.com` (*"Unrolling the Codex agent loop"*), `openai/codex#17496`.
- **Hermes / OpenClaw / Letta:** `github.com/NousResearch/hermes-agent` (`tools/{memory_tool,session_search_tool,skill_manager_tool}.py`, `agent/{prompt_builder,background_review,memory_provider,memory_manager,skills_guard,redact}.py`, `PR #27590`, `Issue #4239`), `hermes-agent.nousresearch.com/docs/user-guide/{features/memory,features/skills,features/honcho,security}`, CVE records `CVE-2026-10223` / `CVE-2026-9366` / `CVE-2026-9353`, `openclaw.ai`, `letta.com`.
