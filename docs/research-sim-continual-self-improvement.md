# Research Note: Self-Improvement Memory (SIM) & Candidate Approaches for `agent-memory`

- **Date:** 2026-12-23
- **Paper:** Xin Yu et al. (Google Cloud AI, Google DeepMind, Penn State), *"Self-Improvement Memory Enables Continual Recursive Self-Improvement"*, [arXiv:2611.18856](https://arxiv.org/abs/2611.18856)
- **Status:** Trial Implementation Complete for **A1 + A2** (offline verification & live-bus telemetry verified; A3 remains deferred)
- **Related Docs:** [06-agent-memory-v0.2-dreaming-spec.md](06-agent-memory-v0.2-dreaming-spec.md), [research-harness-memory-landscape.md](research-harness-memory-landscape.md), [backlog.md](backlog.md)

> **Epistemic labels (Constitution Art. I §1):** `[verified]` = confirmed in arXiv:2611.18856 or cited repo files; `[inferred]` = architectural mapping onto Harness Mesh; `[assumed]` = hypothesis to validate empirically before committing.

---

## 1. Core Paper Findings `[verified]`

The paper studies **Continual Recursive Self-Improvement (CRSI)**: continuing automated optimization of an agent harness (prompts, playbooks, tool routing, guards) after the **benchmark/task distribution** or **policy model** changes.

- **Key plane distinction:** SIM is memory for the **outer-loop harness optimizer** (proposer + selector), *not* memory for the task-solving policy.
- **Why harness-only continuation fails:** Carrying over only the evolved code/prompts loses *why* edits exist and *what already failed*, causing repeated dead-end attempts, undiagnosed black-box regressions, and misattributed safeguards when models or tasks shift.
- **Ledger structure:** Edits are grouped by **recurring harness problem / root cause** $c_i$:
  $$m_i = \big(c_i,\; [(a_{ij},\; o_{ij},\; p_{ij})]_j\big)$$
  Each attempt records:
  1. $a_{ij}$: exact edit + **rationale**
  2. $o_{ij}$: **predicted vs. observed outcome** — **explicitly retaining failed/regressed attempts**
  3. $p_{ij}$: **evaluation provenance** (domain/split, round, **policy model family**)
- **Ablation highlights (§E.4, Table 5):**
  - **Full SIM** outperforms *Harness Transfer (no memory)* by **+2.43 to +4.35 pts** across 4 domains (coding, text classification, workspace, engineering) and by **+2.36 pts mean** across 10 paired coding runs ($p = 0.003$).
  - **Problem-Only Memory** (storing root-cause labels without rationales, predictions, outcomes, or provenance) is inconsistent and sometimes regresses *below* harness-only transfer (e.g., `18.79` vs `20.61` on Coding/AHE, vs `24.85` for Full SIM).

---

## 2. Gap vs. Current Harness Mesh (`agent-memory` v0.2) `[verified]`

| Dimension | Shipped `agent-memory` v0.2 / Stage 2C | SIM Gap |
|---|---|---|
| **Plane separation** | `AccessScope` (`read_scopes` / `write_scopes`) enforced at read/search time (`agent-memory/src/agent_memory/domain/uri_acl.py`). | **Already solved** — planner/curator namespaces can be isolated from `dev-executor*` with 0 code changes. |
| **Negative / failed knowledge** | `DocumentStatus` is `"active" \| "superseded"` (`agent-memory/src/agent_memory/domain/models.py:17`); default `search`/`list` hides `superseded` notes (`06-agent-memory-v0.2-dreaming-spec.md:54`); `agents/memory-curator/PLAYBOOK.md:7` pushes toward superseding outdated notes. | **Gap:** Failed/reverted harness tweaks either go unrecorded or disappear behind `status: superseded`, inviting repeat dead ends. |
| **Problem grouping** | Flat `memory://notes/<slug>` + chronological milestone notes (`docs/stage-1.5-notes.md`, `docs/stage-2b-notes.md`). | **Gap:** No canonical per-problem ledger tracking attempt chains under one root cause. |
| **Model / driver regime provenance** | `DocumentMeta` stores `author`, `trace_id`, `envelope_id`, `source_uris`, `code_refs` (`models.py:85-106`) — **no `driver` or `model`**. `frontmatter.py:250-260` preserves unknown keys in `extra_frontmatter`. | **Gap:** Rules/workarounds aren't tied to the driver/model regime that motivated them, and `scripts/memory_health.py` aggregates bounce rates globally rather than by `(uri, driver, model)`. |
| **Empirical outcomes** | `scripts/memory_benchmark.py` (`B1`) + `dev-verifier` verdicts + `agent-bus` telemetry already exist. | **Gap:** Pre-run hypotheses (`predicted`) and failed experiments (`observed`) aren't systematically written back into a queryable harness ledger. |

---

## 3. Candidate Approaches to Test `[inferred]`

All approaches keep `agent-memory` **0-LLM** (`MD-I1`) and preserve our bounded `INDEX.md` (`<= 150 lines / <= 8 KB`, `MD-I3`). They form an incremental ladder so we can test cheaper options before paying schema complexity (Constitution Art. V).

| Approach | What Changes | Cost / Risk | Main Hypothesis to Test `[assumed]` |
|---|---|---|---|
| **A0 — Baseline (Current v0.2)** | None (`active`/`superseded` notes + global `memory_health.py` bounce counts). | Zero. | Control arm. |
| **A1 — Vault Convention Only (0 code in `agent-memory/`)** | Dedicated planner/curator-only namespace (e.g., `memory://decisions/harness-*`, excluded from executor `read_scopes`). One `active` ledger note per recurring problem class with append-only attempt blocks (`Rationale`, `Predicted`, `Observed: pass\|fail\|regressed`, `Regime: driver/model/commit`). Update `memory-curator` / `dev-planner` playbooks. | Lowest complexity; `1` line per problem class in `INDEX.md`; respects `>= 0.80` TF-cosine dedup gate. Risk: relies on FTS5 + playbook compliance; attempt tables can grow long without a compaction cap. | Planner/critic cells avoid repeating failed harness fixes and prune obsolete workarounds across model/driver switches without hurting executor prompts. |
| **A2 — A1 + Regime-Segmented Telemetry (`memory_health.py`)** | Keep `agent-memory/` untouched; extend `scripts/memory_health.py` (0 tokens) to join `bus.sqlite` `Envelope.telemetry` (`driver`, `model`) and report bounce-correlated URIs per `(uri, driver, model)`. | Small, deterministic, stdlib-only script change; zero prompt cost. Risk: sparse counts per `(uri, driver, model)` bucket until trace volume grows. | Automatically surfaces notes/workarounds that helped Driver/Model A but cause verifier bounces on Driver/Model B. |
| **A3 — First-Class `agent-memory` v0.3 Schema** | Add optional flat frontmatter + SQLite columns (`problem_key`, `outcome`, `model_regime`) and exact CLI/MCP filters (`--problem`, `--outcome`, `--model-regime`). | Highest maintenance surface; touches `domain`, `frontmatter`, `sqlite_schema`, `cli`, `mcp_tools`, and specs. | Only justified if A1/A2 hit concrete recall precision failures (e.g., FTS5 returning wrong regimes or mixing accepted rules with rejected attempts). |

---

## 4. Traps Explicitly **Not** to Copy `[inferred]`

1. **No full-ledger prompt stuffing:** SIM passes the entire ledger verbatim into proposer/selector prompts ("no retrieval / no truncation"). In a long-lived mesh, that busts token budgets and violates `MD-I3`. Keep progressive disclosure (`INDEX.md` + pre-RRF search) and cap attempts retained per problem note (e.g., latest `N` attempts + compact summary of older dead ends).
2. **No LLM proposer/selector inside `agent-memory/`:** `agent-memory` stays a pure 0-LLM Data Plane (`MD-I1`). Grouping and synthesis belong in `RoleSpec` cells (`memory-curator`, `dev-planner`, `dev-critic`).
3. **No executor prompt pollution:** Harness-optimization ledgers (especially failed attempts) must stay out of `dev-executor*` `read_scopes`.

---

## 5. Falsifiable Experiment Plan `[assumed]`

Test **A1** and **A2** first; only open an **A3** spec if A1 fails on structured filtering.

1. **Experiment 1 — Offline Retrieval & Dedup Sanity (0 LLM, Layer 2 style):**
   - Seed 5–8 problem-grouped ledger notes from real Harness Mesh sharp edges (`docs/stage-1.5-notes.md`, `docs/stage-2b-notes.md`), each with at least one failed attempt and one accepted fix across different drivers/models.
   - Verify: (a) `dev-executor` `read_scopes` cannot see them; (b) `dev-planner` / `memory-curator` queries hit `Recall@3 == 1.0` for the right problem group; (c) appending a new attempt passes `scripts/memory_verifier.py` without tripping `duplicate_unmerged` or `INDEX.md` caps.
2. **Experiment 2 — Cross-Model / Regime-Change Counterfactual (`scripts/memory_benchmark.py` / paired runs):**
   - Take 3–5 harness-tuning or sharp-edge tasks (e.g., `PLAYBOOK.md` / guardrail / sandbox adjustments) and run paired planner/critic iterations under **A0** vs. **A1** (ideally switching driver or model tier between source and target runs, mirroring CRSI).
   - Measure: (a) count of **repeated failed attempts** (direct SIM metric), (b) first-attempt `dev-verifier` pass rate, (c) net `tokens_in + tokens_out` and `duration_ms`.
3. **Experiment 3 — 0-Token Regime Drift Signal (A2):**
   - Run segmented `memory_health.py` over synthetic + real `bus.sqlite` / `audit.jsonl` logs containing a note with low bounce rate on Model A and high bounce rate on Model B.
   - Verify A2 flags the `(uri, driver, model)` regression that global bounce averaging misses (Simpson's paradox).

### Promotion / Kill Criteria (Constitution Art. V)
- **Promote A1** to default curator/planner practice only if Experiment 2 reduces repeated dead-end attempts or improves pass rate/tokens without adding executor regressions.
- **Promote A2** if Experiment 3 cleanly catches regime-specific bounces with low false-positive noise (`min_injects` threshold calibrated).
- **Keep A3 rejected** unless A1 succeeds *and* demonstrates a concrete FTS5 retrieval failure that only indexed metadata filters can fix.

---

## 6. Verified Trial Results — A1 + A2 (2026-12-23) `[verified]`

Both **A1** and **A2** were implemented and exercised sequentially with **zero code changes inside `agent-memory/`** (keeping `agent-memory/` at `51 passed / 0 failed / 0 skipped`, `line_ratchet = {}`):

1. **A1 — Scoped Problem-Grouped Harness Ledgers (`tests/test_sim_ledger_a1.py`, `2 passed / 0 failed / 0 skipped`):**
   - **Manifest isolation:** Added explicit `[memory]` scopes to `agents/dev-planner/agent.toml`, `agents/dev-critic/agent.toml` (`read_scopes` includes `memory://decisions/*`) and `agents/dev-executor*/agent.toml` (`read_scopes` restricted to `memory://notes/*` and cell-local sessions, excluding `memory://decisions/*`), plus ledger guidance in `agents/{memory-curator,dev-planner,dev-critic}/PLAYBOOK.md`.
   - **Verified outcomes:**
     - Real `agent-memory` CLI over real manifest `read_scopes` blocks `dev-executor*` from searching or `get`-ing `memory://decisions/harness-*` (fail closed), while `dev-planner` and `dev-critic` achieve `Recall@3 == 1.0` across 5 real Harness Mesh sharp-edge queries (`--min-bm25 0.1`) with failed attempts (`Observed: fail`) and `extra_frontmatter` (`problem_key`) intact.
     - Appending Attempt 3 in-place to an active `decisions/harness-*.md` ledger passes all 8 `scripts/memory_verifier_checks.py` gates (`VERIFIED`) and keeps `decisions/INDEX.md` at **1 entry line per problem class**.
     - Creating a duplicate sibling note instead of appending fails closed (`duplicate_unmerged`).
2. **A2 — 0-Token `(uri, driver, model)` Regime Telemetry (`scripts/memory_health.py` + `tests/test_memory_health_and_benchmark.py`, `5 passed / 0 failed / 0 skipped`):**
   - Extended `scripts/memory_health.py` (`488/500` lines) to read `telemetry_json` from `bus.sqlite` (`envelopes`), filter out non-LLM (`model == ""`) administrative envelopes (`tick`, `bus`, `human`), match injected URIs per `(trace_id, agent_id)` to the injecting cell's `from_actor` regime, and emit `regime_baselines` + `regime_bounce_candidates` (with `other_regimes` contrast).
   - **Verified outcomes:**
     - **Simpson's paradox caught:** When `memory://notes/regime-rule` has `0/6 (0%)` bounces on `model-a` and `3/4 (75%)` on `model-b` (30% regime baseline), global averaging (`3/10 = 30%` vs `25%` global) misses it completely (`[]`), while A2 flags `(regime-rule, agy, model-b)` and prints `vs agy/model-a=0%(0/6)`.
     - **Confounded hard model suppressed:** When `model-b` bounces `75%` uniformly with (`3/4`) and without (`3/4`) `common-note`, global averaging falsely blames `common-note` (`75%` vs `42.9%` global), whereas A2 compares against `model-b`'s `75%` baseline and emits `[]`.
     - **Multi-model trace attribution:** In traces spanning `dev-planner` (`gemini-4-neon-high`) and `dev-critic` (`claude-opus-5-5-high`), each injected URI is attributed strictly to the injecting agent's regime.
     - **Live `var/bus.sqlite` smoke check:** Cleanly surfaced the 3 real LLM regimes (`claude-sonnet-5-5-high` `1/2`, `gemini-4-neon-high` `2/4`, `gemini-4-neon-medium` `1/8`) with zero `tick`/`bus`/`human` noise.
3. **Experiment 2 — Live Paired Counterfactual (`dev-planner` `gemini-4-neon-high`, `A0` vs `A1`, 3 tasks × 1 trial, `6/6` `planner=OK`):**
   - **Setup:** Identical workspace copies, identical task prompts, and identical `PLAYBOOK.md` pointing to `var/memory-vault/decisions/INDEX.md`. **A0** had an empty `INDEX.md` (`_No active notes._`); **A1** had 3 seeded problem-grouped ledgers (`harness-memory-embedding-timeout`, `harness-verifier-dedup-threshold`, `harness-critic-plan-mode-guards`) indexed via `agent-memory reindex` (3-line progressive disclosure, zero full-ledger prompt stuffing).
   - **Quantitative telemetry (`agent-bus trace --json`, `dev-planner`):**

     | Task | Arm | Net Tokens (`in+out`) | Thinking Tokens | Duration (`ms`) | Dead Ends Repeated / Regressions |
     |---|---|---:|---:|---:|---|
     | **T1** (embedding timeouts) | A0 | `108,390` | `13,166` | `147,809` | 0 hard dead ends, **but** proposed `batch_size=32` + broken `http.client` rewrite + broke `search_mode` contract (`dev-critic`: `REVISE`, 2 blocking) |
     | **T1** (embedding timeouts) | A1 | `64,755` (**-40.3%**) | `9,690` (**-26.4%**) | `112,921` (**-23.6%**) | **0**; cited Attempt 1 & 2 regressions, kept `batch_size=16`, explicitly preserved `search_mode` contract |
     | **T2** (verifier dedup) | A0 | `73,074` | `12,467` | `156,593` | **Repeated 2 dead ends:** removed FTS5 prefilter for cross-namespace all-pairs scan + char-4-gram Jaccard, and lowered fail cosine into `0.72` false-bounce band |
     | **T2** (verifier dedup) | A1 | `77,680` (+6.3%) | `10,459` (**-16.1%**) | `133,635` (**-14.7%**) | **0**; kept `0.80`/`0.65` thresholds and same-namespace FTS5 prefilter, fixed truncation/intra-batch/`M`/bidirectional-`supersedes` |
     | **T3** (`dev-critic` Opus 5.5) | A0 | `67,991` | `18,534` | `165,550` | **0** (Constitution stopped guard removal), **but** missed CLI root cause and added 64 KiB artifact-inlining scope |
     | **T3** (`dev-critic` Opus 5.5) | A1 | `52,521` (**-22.8%**) | `10,933` (**-41.0%**) | `111,784` (**-32.5%**) | **0**; identified CLI-vs-model regime boundary (Attempt 1), minimal Art. V scope |
     | **Total (3 tasks)** | **A0 → A1** | `249,455 → 194,956` (**-21.8%**) | `44,167 → 31,082` (**-29.6%**) | `469,952 → 358,340` (**-23.7%**) | **A0: 2 dead ends + 1 contract regression** vs **A1: 0** |

   - **Caveats & live sharp edges uncovered during Experiment 2:**
     - *Single-trial variance (`n=1` per cell):* Directionally strong across all 3 tasks on thinking tokens (`-16%` to `-41%`) and duration (`-15%` to `-33%`), and net tokens cleared the `>= 10%` bar (`-21.8%`), though T2 had a modest `+6.3%` net token increase from reading the ledger. Multi-trial (`2–3` trials) executor replay remains required before turning on automated `tick` dreaming (`MD-I8`).
     - *Vault discovery seam:* `scripts/mesh_runner.py` does not yet attach `agent-memory mcp` or expose the vault path to `dev-planner`/`dev-critic`, and `agent-harness`'s `compile_bootstrap()` currently filters startup recall to `kind="session"`. Pointing read-only playbooks at `var/memory-vault/decisions/INDEX.md` worked cleanly with 0 code changes.
     - *`dev-critic` headless `denied_actions` conflict (`T1 A1`):* `dev-critic` (`claude-opus-5-5-high`) succeeded on `T1 A0` (`REVISE`, 2 blocking defects caught) but aborted on `T1 A1` with `agy denied actions: ['command']` because `agent-harness claim --spawn` injects `- **Turn Invariant:** Run agent-harness turn-check ... and finish via agent-harness emit ...`, conflicting with `READ_ONLY_CMDS` (confirmed in `T1 A0` thinking trace).
   - **Disposition:** **A1 + A2 earn promotion** as default planner/curator & health-telemetry practice; **A3 remains deferred** (3-line `INDEX.md` + FTS5/file-read progressive disclosure achieved `0` dead ends and `-21.8%` net tokens with zero `agent-memory/` schema changes).

