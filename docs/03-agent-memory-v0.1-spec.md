# `agent-memory` v0.1 — Stage 2A Specification

- **Date:** 2026-12-13
- **Status:** Agreed Specification (Stage 2A, Ready for Implementation — Constitution Art. IV §1)
- **Pillar Path:** `agent-memory/` (standalone AGPL-3.0-or-later Git repository, ignored by umbrella `.gitignore:4`)
- **Parent Governance & Blueprint:** `CONSTITUTION.md`, `HANDOFF.md`, `docs/README.md`, `docs/01-agent-bus-v0.1-spec.md`, `docs/02-agent-harness-v0.3-spec.md`, `docs/stage-1.5-notes.md`
- **Review Basis:** Synthesizes `dev-planner` Rev 2 (`var/artifacts/env_e65d3dc1dd9a-dev-planner.md`) and `dev-critic` Rev 2 fixes (`var/artifacts/env_a986359e7dcc-dev-critic.md`, B1–B5 and V1–V4).

> **Epistemic labels (Constitution Art. I §1):** Claims about current repository state cite verified repo-relative paths and line numbers and are marked *(verified)*. Design consequences derived from existing pillars are marked *(inferred)*. External runtime expectations not executed during spec drafting are marked *(assumed)*.

---

## 1. Purpose & Bounded Context

`agent-memory` v0.1 is the greenfield, zero-dependency (Python 3.12+ standard library only) **Data & Knowledge Plane** of Harness Mesh *(verified: `HANDOFF.md:11, 24-26`, `docs/README.md:16, 261`, `CONSTITUTION.md:21`)*.

It provides durable, human-inspectable, Git-backed Markdown storage and hybrid local retrieval so that:

1. **Control-plane packets stay tiny (Claim-Check discipline):** `agent-bus` caps `payload_summary` at `4,000` characters and routes lightweight `context_uris` (`uri` + `sha256`) *(verified: `docs/01-agent-bus-v0.1-spec.md:41`, `agent-bus/src/agent_bus/domain.py:39, 236-249`)*. `agent-memory` owns the durable backing documents addressed by `memory://` URIs and recomputes their SHA-256 digests directly from disk on read, verify, search, and list.
2. **Knowledge is vendor-agnostic and inspectable:** Notes, session handoffs, architecture decisions, and text artifacts live as Obsidian-friendly UTF-8 Markdown files with YAML frontmatter in a plain Git-trackable vault. Any derived SQLite index is strictly disposable *(verified: `HANDOFF.md:32-33`)*.
3. **Access is scoped per role (with honest trust boundaries):** Cells declare `[memory]` `read_scopes` and `write_scopes` in `agent.toml` *(verified: `docs/README.md:216-219`, `HANDOFF.md:36`)*. `agent-memory` enforces default-deny scope ACLs via explicit `--read-scope` / `--write-scope` flags: **runner-pinned** (both scopes and actor identity) on `agent-memory mcp`, and **advisory / runner-supplied** on the local CLI until Stage 2B `agent-sandbox` enforces OS-level vault isolation *(inferred from `HANDOFF.md:38-43`, `docs/stage-1.5-notes.md:9`)*.
4. **Pure Data Plane — zero scheduling or notification logic:** `agent-memory` contains **no reminders, no `due` queue, no notifiers, and no scheduler** *(verified: `HANDOFF.md:24`, `docs/README.md:261`)*.

### Relationship to Other Pillars

| Pillar | Bounded Context | Interface Boundary with `agent-memory` v0.1 |
|---|---|---|
| `agent-memory/` | Data & Knowledge Plane | Owns `memory://` Markdown vault, idempotent secret-scrub gate, disposable FTS5/RRF SQLite index, single-source-of-truth scope ACLs, CLI, and runner-pinned stdio MCP server. |
| `agent-bus/` | Communication, Discovery & Concurrency | Carries `ContextUri(uri, sha256)` references inside `Envelope.context_uris` *(verified: `agent-bus/src/agent_bus/domain.py:236-249`)*. Zero Python import coupling. |
| `agent-harness/` | Cell Lifecycle & Vendor Drivers | v0.3 currently holds a legacy `ai-memory`-shaped `MemoryPort` (`due`, `recall_sessions`, `remember_session`, `remind`) causing 3 allowlisted test skips *(verified: `agent-harness/src/agent_harness/ports.py:67-93`, `agent-harness/pyproject.toml:34-44`)*. Stage 2A part 2 (`agent-harness` v0.4) replaces it with a CLI/MCP adapter to `agent-memory` v0.1 and moves reminders/alerts onto `agent-bus` + a `human` driver *(verified: `HANDOFF.md:24, 27, 48`)*. |
| `agent-sandbox/` | Isolation Plane (Stage 2B) | Enforces OS/container filesystem boundaries so sandboxed cells reach `agent-memory` only through scoped MCP/runner boundaries rather than direct vault reads *(inferred from `HANDOFF.md:38-43`, `docs/stage-1.5-notes.md:9`)*. |

---

## 2. Locked Invariants

Every invariant below is load-bearing and maps to deterministic automated tests in Section 8 (Constitution Art. IV §2).

### I1. Pure Data Plane (No Reminders, Notifiers, or Scheduler)
- `agent-memory` MUST NOT implement `remind`, `due`, `notify`, `schedule`, delivery timestamps (`deliver_at`, `remind_in`), cron loops, or background daemon threads *(verified requirement: `HANDOFF.md:24`, `docs/README.md:261`)*.
- All operations are synchronous, deterministic request/response calls driven by CLI invocation or stdio MCP JSON-RPC requests.

### I2. Git-Backed, Obsidian-Friendly Markdown + YAML Frontmatter Source of Truth
- Every canonical record is stored as a UTF-8 Markdown file with `\n` (LF) line endings, no UTF-8 BOM, and deterministic YAML frontmatter at `<vault_root>/<namespace>/<subpath>.md` *(verified requirement: `HANDOFF.md:32`)*.
- **Atomic writes and torn-file safety:**
  - Every write creates a unique sibling temporary file using `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)`, writes the complete UTF-8 payload, calls `flush()` + `os.fsync()`, and publishes atomically:
    - For **create-only** (`expected_sha256 == ""`): publishes via `os.link(tmp_path, target_path)` (raising `PreconditionFailedError` on `FileExistsError`), then unlinks `tmp_path` in `finally`. This guarantees both kernel-atomic create-only exclusion and non-torn visibility to concurrent readers.
    - For **normal write / CAS update**: publishes via `os.replace(tmp_path, target_path)`, unlinking `tmp_path` on error.
  - Concurrent readers never observe empty or partially written files.
- **Canonical frontmatter schema (`schema_version: 1`):**
  ```yaml
  ---
  schema_version: 1
  uri: memory://notes/spec-123
  kind: note
  title: "Retry backoff design"
  tags:
    - architecture
    - http
  author: cell:workstation/dev-planner
  created_at: 2026-12-13T20:00:00Z
  updated_at: 2026-12-13T20:00:00Z
  trace_id: trc_01jxyz000001
  envelope_id: env_01jxyz9a2b3c
  source_uris:
    - memory://sessions/2026-12-13-kickoff
  ---

  Markdown body...
  ```
- **Allowed `kind` values:** `"note" | "session" | "decision" | "artifact"`.
- **Canonical key order:** `schema_version`, `uri`, `kind`, `title`, `tags`, `author`, `created_at`, `updated_at`, then optional `trace_id`, `envelope_id`, `source_uris` (omitted when empty), followed by any preserved unknown Obsidian frontmatter keys emitted verbatim in sorted key order. Fixed key order plus sorted, deduplicated `tags` and `source_uris` guarantees clean, noise-free `git diff` output.
- **No self-referential hash:** `sha256` MUST NOT be written into a document's own frontmatter; it is always computed over the exact persisted UTF-8 bytes of the Markdown file.
- **Pure-stdlib YAML frontmatter subset (`adapters/frontmatter.py`):**
  - Because third-party packages (`PyYAML`) are forbidden *(verified: `CONSTITUTION.md:21`, `scripts/check_invariants.py:150-161`)*, `adapters/frontmatter.py` implements a strict stdlib YAML frontmatter parser and serializer supporting:
    - `key: scalar` (JSON-compatible double-quoted strings with strict `\n`, `\t`, `\"`, `\\` escapes; single-quoted strings; safe unquoted scalars including unquoted ISO-8601 dates parsed as strings; integers; booleans)
    - Block lists (`key:\n  - item`) and inline flow lists (`key: [a, b]`) for Obsidian compatibility
  - **Edge-case rules:**
    - **UTF-8 BOM & CRLF:** Strip an optional leading UTF-8 BOM (`\ufeff`) and normalize `\r\n` to `\n` on parse (hand-authored Windows/Obsidian files); `put` always serializes LF without BOM.
    - **`#` comments:** Full-line `#` comments inside frontmatter are ignored during parsing (not preserved if rewritten by `put`).
    - **Duplicate keys:** Any duplicate top-level key (e.g., `uri` declared twice) MUST raise `ValidationError` (prevents URI-mismatch bypass).
    - **Missing closing `---`:** An opening `---` line without a matching closing `---` delimiter MUST fail closed with `ValidationError` on `put`/`get` (and skip with a structured warning on `reindex`).
  - **Unknown Obsidian frontmatter key preservation (no silent data loss):**
    - Unknown top-level keys conforming to the supported subset (e.g., Obsidian `aliases`, `cssclasses`, `publish`, custom scalar/list properties) capture their exact raw YAML key-value lines verbatim and are emitted unchanged in sorted key order after the canonical keys whenever `put` updates an existing document.
    - Preserved unknown frontmatter blocks are checked by `SanitizerPort.has_secrets()` before writing; if a secret pattern is detected inside a preserved unknown property, `put` fails closed with `SecretGateError` without modifying disk.
  - **Unsupported YAML constructs (nested mappings, multiline block scalars `|`/`>`, anchors/aliases `&`/`*`, malformed syntax):**
    - On `put` (updating an existing file) or `get`: **fail closed with `ValidationError`** without overwriting or mutating the file on disk.
    - On `reindex`: **skip that individual file** (`ReindexReport.skipped += 1`), emit a structured warning naming the relative path and parse reason, and continue indexing all other valid files.
- **Hand-authored Obsidian files & vault traversal rules on `reindex`:**
  - **Dot-directories, dot-files, and non-`.md` files:** Any directory or file component starting with `.` (e.g., `.git/`, `.obsidian/`, `.trash/`, `.DS_Store`, `.agent-memory.lock`) and any non-`.md` file are **silently ignored** during `reindex` traversal (never entered, never indexed, no warning).
  - **Root-level `.md` files (no namespace):** A `.md` file directly under `<vault_root>/` (e.g., `<vault_root>/README.md`) has no namespace segment and is **skipped with a structured warning** (`ReindexReport.skipped += 1`).
  - **Unmappable filenames / directory names:** A `.md` file whose relative path (minus `.md`) fails `parse_memory_uri()` (e.g., `My Note.md`, `Café.md`, uppercase letters, spaces, segments > 64 chars, total URI > 256 chars) is **skipped with a structured warning** (`ReindexReport.skipped += 1`) without mutating the file.
  - **Frontmatter URI mismatch:** If a file declares a frontmatter `uri` that disagrees with its relative vault path, `reindex` skips that file with a structured warning (and `put`/`get` fail closed with `ValidationError`), preventing URI spoofing.
  - **Valid hand-authored `.md` files lacking frontmatter (or missing fields):** Indexed/read **read-only** (never rewriting the Markdown file on disk) using deterministic derived defaults:
    - `uri`: `memory://<rel_path_without_md>`
    - `kind`: frontmatter `kind` if valid, else `"note"`
    - `title`: frontmatter `title` if non-empty, else first Markdown H1 heading (`^# +(.+)$`), else filename stem
    - `tags`: frontmatter `tags` if present, else `()`
    - `author`: frontmatter `author` if valid, else `"human:vault"`
    - `created_at` / `updated_at`: if one is present and the other absent, copy the present timestamp; if both are absent, use the deterministic epoch sentinel **`"1970-01-01T00:00:00Z"`**. Filesystem `mtime` MUST NEVER be used for canonical `created_at`/`updated_at` or `list` sort order, so `git checkout` cannot alter ordering (Constitution Art. VI §2).
- **Strict symlink & path-containment defense (cross-namespace ACL protection):**
  - Containment via `resolved.is_relative_to(vault_root.resolve())` alone is **insufficient**: an in-vault symlink such as `notes/x.md -> ../sessions/secret.md` stays inside `vault_root` while bypassing `memory://notes/*` namespace ACLs.
  - Therefore, every direct operation (`read_document`, `read_raw_bytes`, `write_document`, `delete_document`) MUST:
    1. verify every path component from `vault_root` down to the target (including the target file itself if it exists) via `os.lstat` and fail closed with `ValidationError` if any component is a symlink (`stat.S_ISLNK`),
    2. verify `resolved.is_relative_to(vault_root.resolve())`, and
    3. open files for reading with `os.O_RDONLY | os.O_NOFOLLOW`.
  - During `reindex`, `os.walk(..., followlinks=False)` MUST NOT follow symlinked directories, and any symlinked directory or `.md` file MUST be skipped with `ReindexReport.skipped += 1` and a structured warning.
- **Git decoupling:** The derived SQLite index lives outside canonical Markdown content (default `<module_root>/var/index.sqlite` or `--index`), and `agent-memory` does **not** run `git commit` inside `put`/`delete` (see Section 9 Steelman #3). The per-vault lockfile `<vault_root>/.agent-memory.lock` is dot-prefixed so `reindex` ignores it and vault `.gitignore` can ignore it cleanly.

### I3. Disposable SQLite FTS5 + Optional Loopback Embedding RRF Index with Freshness Check & Offline BM25 Degradation
- The SQLite database (`WAL` mode, `busy_timeout=5000`) is a **strictly derived, disposable cache** *(verified requirement: `HANDOFF.md:33`)*. Deleting the SQLite file loses zero canonical data; `reindex` reconstructs all metadata, digests, FTS5 tables, and optional embeddings from Markdown files on disk.
- **Atomic single-transaction `reindex`:** `SearchIndexPort.replace_all(entries)` MUST replace `documents`, `docs_fts`, and `doc_embeddings` inside a **single** `BEGIN IMMEDIATE ... COMMIT` SQLite transaction. Concurrent lockless WAL `search`/`list` readers therefore observe either the complete pre-reindex snapshot or the complete post-reindex snapshot — never an empty or partial index.
- **Freshness check & on-disk SHA-256 authority:**
  - Because the vault may be edited or deleted out-of-band (Obsidian, `git pull`), `search` and `list` MUST NOT blindly trust indexed `sha256` or existence:
    - Both fetch an over-fetched ACL-authorized candidate pool (`max(limit * 4, 40)`).
    - For each ranked candidate until `limit` live results are collected, `MemoryService` checks the backing file on disk via `DocumentStorePort.read_raw_bytes(uri)`.
    - If the file is missing on disk (or fails containment/symlink validation), the candidate is **dropped** and its stale index row is pruned best-effort (so deleted files never appear as hits and do not starve `limit`).
    - For every returned live hit (at most `limit` files), `sha256` and `size_bytes` are **recomputed directly from on-disk raw bytes** so `SearchHit.claim_check.sha256` always matches `get(..., expected_sha256=...)`, even after an out-of-band edit. *(Note: search ranking and snippet text reflect the last indexed text until `reindex` runs.)*
- **Lexical leg (always on, offline):** SQLite FTS5 virtual table (`unicode61` tokenizer) indexing `title`, `tags`, and `body` with BM25 ranking (`bm25(docs_fts, 0.0, 2.0, 1.5, 1.0)` — lower/more-negative is better). Raw user queries MUST be safely tokenized/escaped so punctuation (`memory://...`, `foo-bar`, unbalanced quotes, FTS5 operators `AND`/`OR`/`NOT`/`NEAR`) never raises `sqlite3.OperationalError`.
- **Vector leg (optional, stdlib `urllib` only, strictly loopback):**
  - Invoked only when an embedding endpoint URL and model name are explicitly configured (`--embed-url` + `--embed-model`, or env `AGENT_MEMORY_EMBED_URL` + `AGENT_MEMORY_EMBED_MODEL`).
  - Uses Python stdlib `urllib.request` with an OpenAI-compatible JSON request (`{"model": ..., "input": [...]}`) and response (`{"data": [{"index": i, "embedding": [...]}]}`) *(verified requirement: `HANDOFF.md:25`)*.
  - **Strictly loopback-only, zero redirects, zero proxies:**
    - Validates URL via `urllib.parse.urlparse(url)`: rejects any scheme other than `http`/`https` and any `parsed.hostname` not in `{"127.0.0.1", "::1", "localhost"}` fail-closed at client construction (`ValidationError`), catching userinfo/domain tricks such as `http://127.0.0.1@evil.example/` and `http://127.0.0.1.evil.example/`. There is no remote-embed escape hatch in v0.1 (Art. V).
    - Uses a dedicated `urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())` that **disables environment proxies** and **refuses all HTTP 3xx redirects** (`301`, `302`, `303`, `307`, `308`) fail-closed, preventing redirect or proxy exfiltration off loopback.
  - **Bounds & cold-start tolerance:** Default `EMBED_TIMEOUT_SECONDS = 5.0` (overridable via `AGENT_MEMORY_EMBED_TIMEOUT` env var or constructor parameter in tests; not a CLI flag) so cold local-model loads do not spuriously trip the circuit-breaker while bounded against hangs; maximum response body `MAX_EMBED_RESPONSE_BYTES = 4 MiB`.
  - **Unit-normalized `float32` storage & mandatory stale-vector clearing:**
    - Vectors are L2-normalized and packed with stdlib `struct` (`<Nf`) alongside `(model, dims, content_sha256)`.
    - **Mandatory clearing:** Whenever `put` succeeds without a fresh embedding (`embedding_status in {"disabled", "degraded"}`), `SearchIndexPort.upsert()` MUST **delete** any existing row in `doc_embeddings` for that `uri`. `delete` likewise deletes the `doc_embeddings` row.
    - **Query-time defense-in-depth & coverage visibility:** `search_vectors` joins `doc_embeddings` with `documents` requiring `e.content_sha256 = d.sha256 AND e.model = ? AND e.dims = ?`, and computes cosine similarity in pure stdlib `math`/generator dot product. `SearchResponse` reports `vector_indexed_count` (rows matching active `(model, dims)`) and `total_indexed_count` so switching embedding models visibly indicates partial vector coverage until `reindex` runs.
  - **v0.1 scale ceiling:** Pure-Python brute-force cosine similarity over `float32` vectors targets vaults of **`<= 10,000` documents** in v0.1 *(documented scaling bound; ANN indexing is out of scope for v0.1)*.
- **Reciprocal Rank Fusion (RRF):** Pure domain function combining 1-based BM25 rank and 1-based vector rank:
  $$\text{RRF}(d) = \sum_{r \in \{\text{bm25}, \text{vector}\}} \frac{1}{k + \text{rank}_r(d)}, \quad k = 60$$
  - Candidate pool per leg is `max(limit * 4, 40)` **after** ACL and metadata filtering.
  - Deterministic tie-breaking: `(-rrf_score, uri)` *(Constitution Art. VI §2)*.
- **Clean offline degradation & `reindex` circuit-breaker:**
  - Unconfigured embedding endpoint -> `search_mode = "bm25"`, `degraded = False`.
  - Configured endpoint unreachable, timed out, 3xx redirect, non-2xx, malformed JSON, empty/zero-norm vector, or dimension mismatch -> **never fails the write, reindex, or search**:
    - On `search`: degrades cleanly to BM25-only with `search_mode = "bm25_fallback"`, `degraded = True`, and a sanitized `degraded_reason`.
    - On `put`: persists Markdown + FTS5 normally, **deletes** any stale `doc_embeddings` row for `uri`, and reports `embedding_status = "degraded"`.
    - On `reindex`: runs a **per-run circuit-breaker** outside `write_lock()` — on the **first** embedding failure, trips the breaker for the remainder of that `reindex` run, skips all further `EmbeddingPort.embed()` calls (avoiding $N \times \text{timeout}$ stalls), continues preparing all remaining documents for FTS5, records one sanitized warning, and sets `ReindexReport.embedding_status = "degraded"`.

### I4. Zero LLM Calls on Default Write / Read / Search Paths
- `agent-memory` contains **zero LLM clients, zero prompts, zero auto-summarizers, and zero LLM re-rankers** *(verified requirement: `HANDOFF.md:34`)*.
- Default `put`, `get`, `verify`, `search`, `list`, `delete`, and `reindex` execute with **zero network I/O** (the optional loopback embedding HTTP client is invoked only when explicitly configured and degrades to offline BM25).

### I5. Idempotent Secret-Scrub Gate (`put`) & Secret-Rejection Gate (`reindex`)
- **Write path (`put`):** Every `put` MUST pass `title`, `tags`, `body`, `trace_id`, and `envelope_id` through `SanitizerPort.scrub()` and post-scrub verification `SanitizerPort.has_secrets()` **before**:
  1. computing the canonical `sha256`,
  2. persisting Markdown to disk,
  3. updating the SQLite FTS5 index, and
  4. sending any text to the optional loopback embedding endpoint *(verified requirement: `HANDOFF.md:35`)*.
  - Preserved unknown frontmatter blocks on update are also checked with `SanitizerPort.has_secrets()` before disk write.
- **Reindex path (`reindex` — skip un-scrubbed secrets without mutating disk):**
  - Every document discovered by `reindex` (including hand-authored Obsidian or `git pull`ed files) MUST pass `SanitizerPort.has_secrets()` across `title`, `tags`, `body`, and preserved frontmatter **before** entering SQLite FTS5 or `EmbeddingPort`.
  - If `has_secrets()` returns `True` (or `SanitizerPort` raises any exception), `reindex` **fails closed for that document**: skips indexing and embedding it, increments `ReindexReport.skipped`, and appends a warning naming the URI and triggered rule IDs (never echoing raw secret text), without modifying the Markdown file on disk.
  - **Honest residual-risk boundary (Art. I §1):** Out-of-band edits on disk containing secrets remain untouched on disk (still readable via direct `get` so Claim-Check SHA-256 verification remains sound), while zero raw secrets ever enter SQLite FTS5, search snippets, or the embedder.
- **Baseline regex rules & `_ALREADY_REDACTED_RE` guard:**
  - Mirrors `agent-harness`'s guarded secret rule structure *(verified: `agent-harness/src/agent_harness/adapters/guardrails_regex.py:19, 34-97, 117-157, 495-503`)* — **not** `agent-bus`'s unguarded `RegexSanitizer` *(verified: `agent-bus/src/agent_bus/adapters/sanitizer_regex.py:21-37` lacks `has_secrets` and an already-redacted guard)*:
    - Complete or truncated/unclosed PEM private key blocks -> `[REDACTED:PRIVATE_KEY]`
    - Provider API keys (`sk-`, `sk-or-v1-`, `sk-ant-`, `sk-proj-`) -> `[REDACTED:API_KEY]`
    - GitHub classic (`ghp_`/`gho_`/`ghu_`/`ghs_`/`ghr_`) & fine-grained (`github_pat_`) tokens -> `[REDACTED:GITHUB_TOKEN]`
    - AWS access key IDs (`AKIA` / `ASIA`) -> `[REDACTED:AWS_KEY]`
    - Slack tokens (`xox[baprs]-`) -> `[REDACTED:SLACK_TOKEN]`
    - `Bearer` authorization tokens (RFC 6750 b64token charset) -> `Bearer [REDACTED:TOKEN]`
    - Env-style secret assignments (`*API_KEY`, `*SECRET`, `*TOKEN`, `*PASSWORD`, `*PASSWD` with `=` or `:`, quoted or unquoted) -> replaces only the extracted value span with `[REDACTED]`
  - **Mandatory `_ALREADY_REDACTED_RE` guard:** Both `scrub()` and `has_secrets()` MUST extract the env-assignment value span (matching `guardrails_regex.py:117-133`) and skip any value matching `_ALREADY_REDACTED_RE = re.compile(r"\A\[(?:MATCH:)?REDACTED(?::[A-Z0-9_]+)?\]\Z")` *(verified: `guardrails_regex.py:19, 147, 502`)*. This ensures `FOO_TOKEN=[REDACTED]` and `API_KEY=[REDACTED:API_KEY]` never re-trigger the env-assignment rule.
- **Scrub idempotence & fail-closed gate invariants:**
  1. **Idempotence:** For every input `x`, `scrub(scrub(x).text).text == scrub(x).text` and `scrub(scrub(x).text).redaction_count == 0`.
  2. **Zero-residue postcondition:** For every input `x`, `has_secrets(scrub(x).text) is False`.
  3. **Fail-closed on gate fault (Constitution Art. VI §1):** If `SanitizerPort` raises any exception or `has_secrets(scrubbed_text)` returns `True`, `put` fails closed with `SecretGateError` and writes zero bytes to disk, SQLite, or the embedder.
  4. `PutResult` reports `redactions_applied` and `redacted_rules` so callers/auditors know redaction occurred.

### I6. `memory://` Claim-Check URIs, SHA-256 Integrity & Atomic CAS Concurrency
- **Canonical URI grammar:**
  - `memory://<namespace>/<segment>(/<segment>)*`
  - `<namespace>` and each `<segment>` MUST match `\A[a-z0-9][a-z0-9._-]{0,63}\Z`, MUST NOT be `.` or `..`, MUST NOT end with `.md` (matching `docs/README.md:187` `memory://notes/spec-123` and `docs/README.md:218` `memory://artifacts/executor-typescript/*`), and total URI length `<= 256` chars.
  - Canonical URIs always satisfy `agent-bus`'s `_URI_RE = r"\A[a-z][a-z0-9+.-]*://[^\s]+\Z"` *(verified: `agent-bus/src/agent_bus/domain.py:47`)*.
- **Actor IDs (`author`):** Validated with the exact `agent-bus` polymorphic actor grammar: `cell:<node>/<instance>`, `human:<id>`, or `system:<id>` *(verified: `agent-bus/src/agent_bus/domain.py:146-172`, `docs/01-agent-bus-v0.1-spec.md:27-30`)*.
- **SHA-256 Claim-Check discipline:**
  - `put`, `get`, `verify`, `list`, and `search` emit the full **64-character lowercase hex SHA-256** digest computed directly from the exact persisted UTF-8 Markdown file bytes on disk (compatible with `agent-bus/src/agent_bus/domain.py:48` `_SHA256_RE = r"\A[0-9a-fA-F]{8,64}\Z"` and `agent-bus/src/agent_bus/cli.py:66-70` `URI#sha256=HEX`).
  - `get(..., expected_sha256=...)` and `verify(uri, expected_sha256=...)` recompute SHA-256 directly from the Markdown file on disk, require a valid 64-character hex digest (`ValidationError` on malformed/truncated hashes), and fail closed with `IntegrityError` on mismatch.
- **Overwrite semantics & atomic optimistic concurrency (`put` CAS/create-only & `delete` CAS):**
  - **Default overwrite:** Calling `put` with `expected_sha256=None` (omitting `--if-match` and `--create-only`) is an explicit unconditional overwrite (preserving `created_at` and unknown Obsidian frontmatter keys); calling `delete` with `expected_sha256=None` (omitting `--if-match`) is an unconditional delete.
  - **Vault mutation lock:** All vault mutations (`put`, `delete`, and the final SQLite swap in `reindex`) execute inside a per-vault exclusive advisory lock (`fcntl.flock(LOCK_EX)` on `<vault_root>/.agent-memory.lock`) held across the disk check -> write/unlink -> SQLite update critical section (never across embedding HTTP calls).
  - **Optional `expected_sha256` on `put`:**
    - `expected_sha256 == ""` (**create-only**): checks absence under `write_lock()` AND publishes atomically via `os.link(fsynced_tmp, target)` (failing closed with `FileExistsError` -> `PreconditionFailedError`).
    - `expected_sha256 == <64-hex>` (**compare-and-swap**): verifies current on-disk SHA-256 equals `expected_sha256` under `write_lock()` before `os.replace` + index upsert; mismatch raises `PreconditionFailedError` without modifying disk or index.
  - **Optional `expected_sha256` on `delete`:** When provided (64-hex), verifies current on-disk SHA-256 equals `expected_sha256` under `write_lock()` before unlinking; mismatch raises `PreconditionFailedError` without deleting disk or index rows.
- **Document size bound:** Default `max_document_bytes = 1_048_576` (1 MiB UTF-8); larger writes fail closed with `DocumentTooLargeError`.

### I7. Role-Scoped `read_scopes` / `write_scopes` ACLs (Single Domain Matcher, Default-Deny, Honest Trust Tiers)
- **Scope pattern grammar (validated by `validate_scope_pattern`):**
  1. `ALL`: `memory://*` (full-vault scope; matches every canonical URI)
  2. `PREFIX(p)`: `memory://<p>/*` where `<p>` is one or more valid segments (`seg(/seg)*`, matching the canonical segment grammar — `%` and whitespace are rejected) — matches canonical URI `u` iff `u.startswith(f"memory://{p}/")` (never matches sibling prefixes like `memory://notes-private/a` or underscore substitutions like `memory://myXnotes/a`)
  3. `EXACT(u0)`: canonical URI `memory://<ns>/<seg>(/<seg>)*` — matches canonical URI `u` iff `u == u0`
  - Mid-path wildcards (`memory://*/secret`), empty patterns, trailing non-`/*` wildcards (`memory://notes*`), or non-`memory://` schemes are rejected with `ValidationError`.
- **Single source of truth — SQL `LIKE` / `GLOB` ban:**
  - `AccessScope.can_read(uri)` and `AccessScope.can_write(uri)` are pure domain functions accepting **canonical URIs only** (passing a wildcard pattern such as `"memory://*"` raises `ValidationError`).
  - **Mandatory ban on SQL `LIKE` / `GLOB`:** `adapters/sqlite_index.py` MUST NEVER use SQL `LIKE` or `GLOB` for ACLs (where `_` acts as a single-char wildcard and leaks `memory://my_notes/*` into `memory://myXnotes/*`). `sqlite_index.py` MAY use exact non-wildcard SQL pre-filters (`uri = ?` for exact scopes, `substr(uri, 1, ?) = ?` for prefix scopes) to bound cursor scans on sparse vaults, **and** MUST always run `scope.can_read(uri)` as the authoritative post-filter on every returned candidate.
- **Maintenance privilege for `reindex`:**
  - Because `"memory://*"` is a scope pattern rather than a canonical URI, `reindex` MUST NOT call `scope.can_write("memory://*")`.
  - Instead, `domain.AccessScope.can_reindex() -> bool` returns `True` iff `"memory://*" in self.read_scopes and "memory://*" in self.write_scopes`. `MemoryService.reindex(scope)` requires `scope.can_reindex()`, else raises `AccessDeniedError`.
- **Fail-closed semantics & Art. V scope source:**
  - `AccessScope` is a **mandatory explicit argument** to every `MemoryService` method — there is no implicit allow-all default in `MemoryService`.
  - Scopes come directly from `--read-scope` / `--write-scope` CLI/MCP flags (matching `[memory] read_scopes` / `write_scopes` in `agent-harness` manifests). There is no duplicate `acl.toml` policy file in v0.1 (Art. V; see Section 9 Steelman #5).
  - Empty `read_scopes` denies all `get`, `verify`, `search`, and `list` calls with `AccessDeniedError`. Empty `write_scopes` denies all `put`, `delete`, and `reindex` calls with `AccessDeniedError`.
  - **No existence oracle:** `get`, `verify`, `put`, and `delete` check ACLs *before* touching the filesystem or SQLite index, raising `AccessDeniedError` identically whether or not the target URI exists.
  - **Pre-limit search/list filtering:** `search` and `list` filter strictly via `scope.can_read(uri)` *before* applying `limit`, so unauthorized high-scoring documents never appear, leak snippets, or crowd out authorized hits.
- **Honest trust boundaries (Constitution Art. I §1):**
  - **CLI ACLs and `--author` are *advisory* (caller-supplied):** An unsandboxed local process invoking `bin/agent-memory` directly can pass any `--read-scope`/`--write-scope`/`--author` or read `<vault_root>` directly *(verified parallel: `docs/stage-1.5-notes.md:9`)*. On the CLI, ACLs act as an explicit safety guardrail for trusted host runners (`agent-harness` v0.4) and operator scripts.
  - **MCP session scopes and actor identity are *runner-pinned*:** When the host runner spawns `agent-memory mcp --actor <actor_id> ...`, both `AccessScope` and `actor` are pinned at process startup. Connected MCP clients cannot widen scopes or spoof `author` via any JSON-RPC call. Starting `agent-memory mcp` without a valid `--actor` or without any configured scope fails closed with exit code `2`.
  - **OS-level vault isolation** is explicitly deferred to Stage 2B `agent-sandbox` *(inferred from `HANDOFF.md:38-43`)*.

### I8. Stdio MCP Server Consistent with `agent-bus mcp`
- Zero-dependency JSON-RPC 2.0 server over stdio supporting both newline-delimited JSON and `Content-Length` framing, replying in the framing detected on each request *(verified pattern: `agent-bus/src/agent_bus/adapters/mcp_stdio.py:514-567`, `docs/01-agent-bus-v0.1-spec.md:62`)*.
- Implements `initialize` (echoing client `protocolVersion` or defaulting to `"2024-11-05"`, `capabilities: {"tools": {}}`, `serverInfo: {"name": "agent-memory", "version": "0.1.0"}`), `notifications/*` (no response), `ping`, `tools/list`, and `tools/call` *(verified pattern: `agent-bus/src/agent_bus/adapters/mcp_stdio.py:295-351`)*.
- Domain/input errors inside `tools/call` return structured JSON payloads `{"error": "<ErrorClass>", "message": "..."}` with `"isError": true` rather than crashing the stdio loop *(verified pattern: `agent-bus/src/agent_bus/adapters/mcp_stdio.py:332-341`)*.
- Pre-split across `adapters/mcp_stdio.py` (framing & JSON-RPC loop) and `adapters/mcp_tools.py` (tool schemas, dispatch, pinned actor/scope enforcement), both declared in `driving_adapters = ["mcp_stdio", "mcp_tools"]` in `agent-memory/pyproject.toml` `[tool.invariants]` *(verified requirement: `scripts/check_invariants.py:167-170`, `agent-bus/pyproject.toml:25`)*.

### I9. Constitutional Structural & Governance Invariants
- Python 3.12+ standard library only in `src/`, `tests/`, and `scripts/` *(verified: `CONSTITUTION.md:21`, `scripts/check_invariants.py:150-161`)*.
- Strict hexagonal import walls enforced by `scripts/check_invariants.py:35-40, 164-175`.
- Every module under `src/` and `scripts/` `<= 500` lines (`max_module_lines = 500`, `line_ratchet = {}`, `allowed_skips = {}`) *(verified: `CONSTITUTION.md:15, 23`, `scripts/check_invariants.py:44-48`)*.
- Mirrors umbrella `CONSTITUTION.md` and `scripts/check_invariants.py` byte-for-byte so `python3 scripts/check_invariants.py --strict-sync` passes with 0 errors and 0 warnings *(verified: `scripts/check_invariants.py:296-301`)*.
- No bare `except:`, no silent broad `except Exception`, no PII/secrets/private host paths *(verified: `CONSTITUTION.md:24-25`, `scripts/check_invariants.py:25-34, 138-148`)*. Synthetic secret test fixtures in `tests/` are either assembled dynamically or listed in `[tool.invariants] secret_scan_ignore` *(verified pattern: `agent-bus/pyproject.toml:26`, `agent-harness/pyproject.toml:26`)*.
- Deterministic core: `MemoryService` receives `ClockPort` strictly by injection (no `utc_now()` helper inside `domain`); unit tests require no wall clock (save the single bounded `0.05s` loopback timeout test in C10) and no external network *(verified: `CONSTITUTION.md:42`)*.

---

## 3. Repository Layout, Hexagonal Architecture & Module Line Budgets

Every module is pre-split to stay well under `max_module_lines = 500` with `line_ratchet = {}`:

```text
agent-memory/
├── CONSTITUTION.md                  # byte-for-byte mirror of umbrella CONSTITUTION.md
├── LICENSE                          # AGPL-3.0-or-later
├── README.md                        # quickstart & verified snippets (Art. IV §3)
├── pyproject.toml                   # [project], [project.scripts], [tool.invariants]
├── bin/
│   └── agent-memory                 # bash shim matching agent-bus/bin/agent-bus:1-5
├── scripts/
│   └── check_invariants.py          # byte-for-byte mirror of umbrella checker
├── src/
│   └── agent_memory/
│       ├── __init__.py              # (<= 20 lines)
│       ├── __main__.py              # `python3 -m agent_memory` -> cli.main() (<= 20 lines)
│       ├── domain/                  # pure package; imports stdlib only
│       │   ├── __init__.py          # re-exports public domain symbols (<= 60 lines)
│       │   ├── models.py            # frozen dataclasses, AgentMemoryError hierarchy (<= 220 lines)
│       │   ├── uri_acl.py           # parse_memory_uri, parse_actor_id, validate_sha256, AccessScope (<= 180 lines)
│       │   └── rrf.py               # rrf_fuse, normalize_vector, cosine_dot (<= 120 lines)
│       ├── ports.py                 # typing.Protocol definitions; imports domain only (<= 120 lines)
│       ├── services.py              # deterministic MemoryService; imports domain + ports (<= 350 lines)
│       ├── cli.py                   # composition root + argparse CLI + _SystemClock (<= 350 lines)
│       └── adapters/
│           ├── __init__.py          # (<= 20 lines)
│           ├── frontmatter.py       # pure-stdlib YAML frontmatter subset parser/serializer (<= 250 lines)
│           ├── markdown_store.py    # DocumentStorePort: lstat/O_NOFOLLOW, flock, atomic IO (<= 250 lines)
│           ├── sqlite_index.py      # SearchIndexPort: WAL, FTS5, float32 vectors, atomic replace_all (<= 350 lines)
│           ├── embedding_http.py    # EmbeddingPort: loopback urllib HTTP, no-redirect, no-proxy (<= 180 lines)
│           ├── sanitizer_regex.py   # SanitizerPort: idempotent scrubber + _ALREADY_REDACTED_RE (<= 180 lines)
│           ├── mcp_stdio.py         # driving adapter: dual-framed JSON-RPC 2.0 stdio loop (<= 250 lines)
│           └── mcp_tools.py         # driving adapter: tool schemas, dispatch, pinned actor/scope (<= 250 lines)
└── tests/
    ├── test_domain_and_acl.py
    ├── test_markdown_and_sanitizer.py
    ├── test_sqlite_index_and_rrf.py
    └── test_cli_and_mcp_e2e.py
```

```mermaid
flowchart LR
  cli["cli.py + bin/agent-memory"] --> svc["MemoryService (services.py)"]
  mcp["adapters/mcp_stdio.py (driving)"] --> tools["adapters/mcp_tools.py (driving)"]
  tools --> svc
  svc --> dom["domain/ (models, uri_acl, rrf)"]
  svc --> pDoc["DocumentStorePort"]
  svc --> pIdx["SearchIndexPort"]
  svc --> pEmb["EmbeddingPort (optional)"]
  svc --> pSan["SanitizerPort"]
  svc --> pClk["ClockPort"]

  pDoc -.-> aMd["adapters/markdown_store.py (lstat + flock + atomic IO)"]
  aMd --> aFm["adapters/frontmatter.py (YAML subset)"]
  pIdx -.-> aSql["adapters/sqlite_index.py (FTS5 + vectors)"]
  pEmb -.-> aHttp["adapters/embedding_http.py (loopback urllib)"]
  pSan -.-> aSan["adapters/sanitizer_regex.py"]
```

---

## 4. Domain Model & Typed Errors (`domain/`)

### Core Value Objects (`domain/models.py`, all `@dataclass(frozen=True)`)

- **`MemoryUri(raw: str, namespace: str, rel_path: str)`** — parsed, validated canonical URI (`memory://notes/spec-123` -> `namespace="notes"`, `rel_path="notes/spec-123.md"`).
- **`ClaimCheckRef(uri: str, sha256: str)`** — canonical Claim-Check reference emitted for `agent-bus` `Envelope.context_uris` (full 64-char lowercase hex SHA-256).
- **`AccessScope(read_scopes: tuple[str, ...], write_scopes: tuple[str, ...])`** — validated scope patterns with pure helpers:
  - `can_read(uri: str | MemoryUri) -> bool` (canonical URIs only; rejects wildcards with `ValidationError`)
  - `can_write(uri: str | MemoryUri) -> bool` (canonical URIs only; rejects wildcards with `ValidationError`)
  - `can_reindex() -> bool` (`"memory://*" in self.read_scopes and "memory://*" in self.write_scopes`)
- **`DocumentMeta`** — `uri`, `kind`, `title`, `tags: tuple[str, ...]`, `author`, `created_at`, `updated_at`, `trace_id: str = ""`, `envelope_id: str = ""`, `source_uris: tuple[str, ...] = ()`, `sha256: str = ""`, `size_bytes: int = 0`, `schema_version: int = 1`.
- **`DocumentRecord`** — `meta: DocumentMeta`, `body: str`, `extra_frontmatter: tuple[tuple[str, str], ...] = ()` (preserved unknown top-level Obsidian frontmatter `(key, verbatim_yaml_block)` pairs).
- **`IndexEntry`** — `(doc: DocumentRecord, embedding: tuple[float, ...] | None = None, embedding_model: str = "")` passed atomically to `SearchIndexPort.replace_all()`.
- **`ScrubResult`** — `text: str`, `redaction_count: int`, `rules_triggered: tuple[str, ...]`.
- **`PutResult`** — `claim_check: ClaimCheckRef`, `meta: DocumentMeta`, `created: bool`, `redactions_applied: int`, `redacted_rules: tuple[str, ...]`, `embedding_status: Literal["disabled", "indexed", "degraded"]`, `embedding_reason: str = ""`.
- **`VerifyResult`** — `uri: str`, `expected_sha256: str`, `actual_sha256: str`, `ok: bool`, `size_bytes: int`.
- **`SearchHit`** — `claim_check: ClaimCheckRef`, `kind: str`, `title: str`, `tags: tuple[str, ...]`, `author: str`, `updated_at: str`, `snippet: str`, `score: float`, `bm25_rank: int | None`, `vector_rank: int | None`.
- **`SearchResponse`** — `query: str`, `hits: tuple[SearchHit, ...]`, `search_mode: Literal["bm25", "hybrid_rrf", "bm25_fallback"]`, `degraded: bool`, `degraded_reason: str = ""`, `vector_indexed_count: int = 0`, `total_indexed_count: int = 0`.
- **`ReindexReport`** — `indexed: int`, `skipped: int`, `warnings: tuple[str, ...]`, `embedding_status: Literal["disabled", "indexed", "degraded"]`.

### Pure Functions (`domain/uri_acl.py`, `domain/rrf.py`, `domain/models.py`)

- `parse_memory_uri(raw: str) -> MemoryUri` and `split_claim_check_arg(raw: str) -> tuple[str, str | None]` (supports `URI#sha256=HEX`)
- `parse_actor_id(raw: str) -> str` (exact `cell:<node>/<instance> | human:<id> | system:<id>` grammar matching `agent-bus/src/agent_bus/domain.py:146-172`)
- `validate_scope_pattern(raw: str) -> str`
- `validate_sha256(raw: str) -> str` (strict 64-char hex, normalized lowercase)
- `format_utc_iso(dt: datetime) -> str` (formatting helper only; no wall-clock `utc_now()` inside `domain/`)
- `rrf_fuse(bm25_uris: Sequence[str], vector_uris: Sequence[str], *, k: int = 60, limit: int = 10) -> list[tuple[str, float, int | None, int | None]]`
- `normalize_vector(vec: Sequence[float]) -> tuple[float, ...]` and `cosine_dot(a: Sequence[float], b: Sequence[float]) -> float`

### Typed Error Hierarchy (`domain/models.py`)

Base class is named `AgentMemoryError` (never shadowing Python's built-in `MemoryError`):

```text
AgentMemoryError(Exception)
├── ValidationError           # malformed URI, actor, kind, tag, scope, sha256, symlink, or unsupported/malformed frontmatter
├── DocumentTooLargeError     # exceeds max_document_bytes
├── AccessDeniedError         # fail-closed read_scopes / write_scopes / reindex violation
├── DocumentNotFoundError     # URI does not exist (raised only after ACL pass)
├── IntegrityError            # Claim-Check sha256 mismatch on get/verify
├── PreconditionFailedError   # atomic create-only (O_EXCL/os.link) or CAS expected_sha256 mismatch on put/delete
├── SecretGateError           # SanitizerPort failure or post-scrub secret residue
└── StorageError              # unexpected filesystem, lock, or SQLite I/O failure
```

---

## 5. Hexagonal Ports (`ports.py`) & `MemoryService` (`services.py`)

`ports.py` imports only `domain` and stdlib (`contextlib.AbstractContextManager`, `typing.Protocol`, `collections.abc`, `datetime`).

```python
class DocumentStorePort(Protocol):
    """Canonical Git-backed Markdown + YAML frontmatter store (rejects symlinks via lstat/O_NOFOLLOW)."""
    def write_lock(self) -> AbstractContextManager[None]: ...
    def write_document(
        self,
        doc: DocumentRecord,
        *,
        create_only: bool = False,
    ) -> tuple[DocumentMeta, bytes]:
        """Atomically persist doc; returns (meta, raw_bytes)."""
        ...
    def read_document(self, uri: MemoryUri) -> tuple[DocumentRecord, bytes] | None: ...
    def read_raw_bytes(self, uri: MemoryUri) -> bytes | None:
        """Containment- and symlink-checked raw bytes for freshness check without YAML re-parse."""
        ...
    def delete_document(self, uri: MemoryUri) -> bool: ...
    def iter_documents(self) -> Iterator[tuple[DocumentRecord, bytes] | tuple[str, str]]:
        """Yields (DocumentRecord, raw_bytes) or ('warning', message) for skipped files/symlinks."""
        ...

class SearchIndexPort(Protocol):
    """Disposable derived index (SQLite FTS5 BM25 + optional stored float32 vectors).
    Implementations MUST NEVER use SQL LIKE/GLOB for ACLs and MUST enforce scope.can_read(uri).
    """
    def upsert(
        self,
        doc: DocumentRecord,
        *,
        embedding: tuple[float, ...] | None = None,
        embedding_model: str = "",
    ) -> None: ...
    def delete(self, uri: str) -> None: ...
    def replace_all(self, entries: Sequence[IndexEntry]) -> None:
        """Atomically replace all index + embedding rows in a single transaction."""
        ...
    def search_bm25(
        self,
        *,
        query: str,
        scope: AccessScope,
        limit: int,
        namespace: str | None = None,
        kind: str | None = None,
        tags: tuple[str, ...] = (),
    ) -> list[tuple[DocumentMeta, str, float]]: ...
    def search_vectors(
        self,
        *,
        query_vector: tuple[float, ...],
        model: str,
        scope: AccessScope,
        limit: int,
        namespace: str | None = None,
        kind: str | None = None,
        tags: tuple[str, ...] = (),
    ) -> list[tuple[DocumentMeta, float]]: ...
    def list_documents(
        self,
        *,
        scope: AccessScope,
        namespace: str | None = None,
        kind: str | None = None,
        tags: tuple[str, ...] = (),
        limit: int = 50,
    ) -> list[DocumentMeta]: ...
    def coverage(self, *, model: str, dims: int) -> tuple[int, int]:
        """Returns (matching_model_embedding_count, total_indexed_count)."""
        ...

class EmbeddingPort(Protocol):
    """Optional loopback-only embedding provider (must degrade cleanly when offline)."""
    model: str
    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...

class SanitizerPort(Protocol):
    """Idempotent secret scrubber and post-scrub verification gate."""
    def scrub(self, text: str) -> ScrubResult: ...
    def has_secrets(self, text: str) -> bool: ...

class ClockPort(Protocol):
    def now(self) -> datetime: ...
```

### `MemoryService` Operations (`services.py`)

`MemoryService` takes `(store, index, sanitizer, clock, embedder: EmbeddingPort | None = None, max_document_bytes: int = 1_048_576)` and exposes:

- **`put(*, uri, kind, title, body, author, scope, tags=(), trace_id="", envelope_id="", source_uris=(), expected_sha256=None) -> PutResult`**
  1. Validate inputs (`uri`, `kind`, `author`, `tags`, `source_uris`, `expected_sha256`) and enforce `scope.can_write(parsed_uri)` fail-closed before touching disk.
  2. Scrub `title`, `tags`, `body`, `trace_id`, `envelope_id` via `SanitizerPort.scrub()` and verify `SanitizerPort.has_secrets()` returns `False` on every scrubbed field (fail closed with `SecretGateError` on any error or residual secret).
  3. **Embed outside lock (B2):** If `embedder` is configured, compute `embed([f"{title}\n{' '.join(tags)}\n{body}"])` with scrubbed text *before* acquiring `store.write_lock()`, catching provider/network/redirect/validation errors into `embedding = None`, `embedding_status = "degraded"`.
  4. Acquire `with self._store.write_lock():` (per-vault `fcntl.flock(LOCK_EX)`):
     - Read existing on-disk document via `store.read_document(parsed_uri)` (fails closed with `ValidationError` on symlinks, unsupported YAML frontmatter, or mismatched frontmatter `uri`).
     - Enforce `expected_sha256`: `""` requires `existing is None`; 64-hex requires `existing is not None` and `sha256(existing_bytes) == expected_sha256` (else `PreconditionFailedError`).
     - Preserve original `created_at` and `existing.extra_frontmatter` on update; check `sanitizer.has_secrets()` on each preserved unknown frontmatter block (fail closed with `SecretGateError` if residue detected); set `updated_at = format_utc_iso(clock.now())`.
     - Enforce `size_bytes <= max_document_bytes` (`DocumentTooLargeError` before touching target path).
     - Write atomically via `store.write_document(doc, create_only=(expected_sha256 == ""))` and compute `sha256` over exact persisted bytes.
     - Upsert into `SearchIndexPort` (which **deletes** any stale `doc_embeddings` row whenever `embedding is None`) and return `PutResult`.
- **`get(*, uri, scope, expected_sha256=None) -> DocumentRecord`**
  1. Validate `uri` and `expected_sha256`; enforce `scope.can_read(parsed_uri)` *before* disk lookup (no existence oracle).
  2. Read canonical Markdown + raw bytes directly from `DocumentStorePort` (rejecting symlinks); raise `DocumentNotFoundError` if absent.
  3. Compute `actual_sha256 = sha256(raw_bytes)`; if `expected_sha256` is given and `actual_sha256 != expected_sha256`, raise `IntegrityError`. Return `DocumentRecord` with fresh `sha256` and `size_bytes`.
- **`verify(*, uri, expected_sha256, scope) -> VerifyResult`**
  - Same ACL-first, disk-backed SHA-256 check; returns `VerifyResult(uri, expected_sha256, actual_sha256, ok, size_bytes)`.
- **`search(*, query, scope, limit=10, namespace=None, kind=None, tags=()) -> SearchResponse`**
  1. Validate inputs (`limit >= 1`, optional filters) and enforce non-empty `scope.read_scopes` (fail closed with `AccessDeniedError`).
  2. Run `index.search_bm25(..., limit=max(limit * 4, 40))`.
  3. If `embedder` is configured, embed `query`; on success run `index.search_vectors(..., limit=max(limit * 4, 40))` and fuse via `rrf_fuse(..., limit=max(limit * 4, 40))` (`search_mode="hybrid_rrf"`); on any failure degrade to BM25 (`search_mode="bm25_fallback"`, `degraded=True`). Query `index.coverage(...)` for `vector_indexed_count` and `total_indexed_count`.
  4. **Freshness check & SHA-256 recomputation:** Iterate ranked candidates until `limit` live hits are collected; for each candidate call `store.read_raw_bytes(uri)`. If missing on disk or invalid symlink, drop candidate and prune stale row via `index.delete(uri)`. Otherwise recompute `sha256` and `size_bytes` from on-disk bytes for `SearchHit.claim_check`.
- **`list_documents(*, scope, namespace=None, kind=None, tags=(), limit=50) -> list[DocumentMeta]`**
  - Requires non-empty `scope.read_scopes` (`AccessDeniedError`). Fetches up to `max(limit * 4, 40)` ACL-filtered rows ordered by `updated_at DESC, uri ASC`, runs the same on-disk freshness check (dropping deleted/invalid files and recomputing `sha256` + `size_bytes` from disk bytes), and returns up to `limit` items.
- **`delete(*, uri, scope, expected_sha256=None) -> bool`**
  - Validates `uri` and optional `expected_sha256`; enforces `scope.can_write(parsed_uri)` first. Under `store.write_lock()`, if `expected_sha256` is provided verifies current on-disk SHA-256 (`PreconditionFailedError` on mismatch; `False` if absent when unconditional), then unlinks Markdown file and deletes SQLite index + embedding rows.
- **`reindex(*, scope) -> ReindexReport`**
  - Requires `scope.can_reindex()` (`memory://*` in both `read_scopes` and `write_scopes`, else `AccessDeniedError`).
  - **Walk, secret-check & embed outside `write_lock()` (B2, V4):**
    - Walks `store.iter_documents()` (`followlinks=False`; warnings increment `skipped` and append to `warnings`).
    - For each yielded `(doc, raw_bytes)`: checks `sanitizer.has_secrets()` across `title`, `tags`, `body`, and `extra_frontmatter` without mutating disk; if `True` or sanitizer raises, increments `skipped`, appends warning (URI + rule IDs), and omits the document from `entries`.
    - If `embedder` is configured and circuit-breaker is not tripped, embeds clean text; on first error trips circuit-breaker for the rest of the run, appends one sanitized warning, and sets `embedding_status = "degraded"`.
  - **Single-transaction SQLite swap under `store.write_lock()` (B3):** Calls `index.replace_all(entries)` (`BEGIN IMMEDIATE ... DELETE ... INSERT ... COMMIT`) so concurrent readers never observe a partial index.

---

## 6. CLI & Stdio MCP Contract

### 6.1 CLI Contract (`bin/agent-memory` / `python3 -m agent_memory`)

Consistent with `agent-bus/src/agent_bus/cli.py:73-228, 446, 476-480` and `agent-bus/bin/agent-bus:1-5`.
> **Trust notice:** Local CLI scope flags (`--read-scope`, `--write-scope`) and `--author` are **advisory / caller-supplied** when invoked directly by an unsandboxed process (I7).

**Global flags:**
- `--vault PATH` (default: `AGENT_MEMORY_VAULT` env var, else `<module_root>/var/vault`)
- `--index PATH` (default: `AGENT_MEMORY_INDEX` env var, else `<module_root>/var/index.sqlite`)
- `--read-scope PATTERN` (repeatable)
- `--write-scope PATTERN` (repeatable)
- `--embed-url URL` / `--embed-model NAME` (optional strictly-loopback embedding server; env `AGENT_MEMORY_EMBED_URL`, `AGENT_MEMORY_EMBED_MODEL`, timeout `AGENT_MEMORY_EMBED_TIMEOUT` defaulting to `5.0`)
- `--json` (structured JSON output, supported globally and on every subcommand)

*(Art. V cuts: no `acl.toml`, `--policy`, `--role`, `stats`, `--operator`, `--now`, `--allow-remote-embed`, or `--embed-timeout` flags.)*

**Subcommands:**

| Subcommand | Required / Key Arguments | Behavior |
|---|---|---|
| `put` | `--uri`, `--kind`, `--title`, `--author` (or `AGENT_MEMORY_ACTOR`), `--body TEXT \| --body-file PATH \| --body -` (stdin), optional `--tag` (repeatable), `--trace`, `--envelope`, `--source-uri` (repeatable), `--if-match SHA256 \| --create-only` | Runs idempotent secret scrub gate, embeds outside lock, acquires per-vault `flock`, writes atomic Markdown (preserving unknown Obsidian keys), updates index, outputs `ClaimCheckRef` (`uri`, `sha256`, `URI#sha256=HEX`) and redaction summary. Default without `--if-match`/`--create-only` overwrites unconditionally. |
| `get` | `URI` (supports `URI#sha256=HEX`), optional `--sha256 HEX` | Checks `read_scopes`, reads Markdown from disk (rejecting symlinks), recomputes/verifies SHA-256 if provided, prints document (or JSON). |
| `verify` | `URI` (supports `URI#sha256=HEX`), `--sha256 HEX` (required if not in URI fragment) | Checks `read_scopes`, verifies on-disk SHA-256, prints `VerifyResult`, exits `0` on match / `2` on mismatch. |
| `search` | `QUERY`, optional `--limit` (default `10`), `--namespace`, `--kind`, `--tag` (repeatable) | Checks `read_scopes`, executes BM25 or hybrid RRF (degrading cleanly offline), runs on-disk freshness check + SHA-256 recomputation, returns scoped `SearchResponse` (including `vector_indexed_count`, `total_indexed_count`). |
| `list` | optional `--namespace`, `--kind`, `--tag` (repeatable), `--limit` (default `50`) | Lists scoped `DocumentMeta` records ordered by `updated_at DESC, uri ASC`, dropping deleted files and recomputing on-disk `sha256`. |
| `delete` | `URI`, optional `--if-match SHA256` | Checks `write_scopes`, enforces optional CAS digest, removes canonical Markdown file and index/embedding rows under per-vault `flock`. |
| `reindex` | *(none; requires `memory://*` in both read and write scopes)* | Walks vault + checks secrets (skipping secret-bearing docs) + embeds outside lock, then atomically swaps SQLite FTS5 (+ vectors) in one transaction under `flock`. |
| `mcp` | `--actor ACTOR_ID` (or `AGENT_MEMORY_ACTOR`) + `--read-scope` / `--write-scope` (at least one scope required); fails closed if unscoped or missing valid `--actor` | Runs runner-pinned JSON-RPC 2.0 stdio MCP server. |

**Exit codes (aligned with `agent-bus/src/agent_bus/cli.py:446, 476-480` and `scripts/check_invariants.py:6, 357`):**
- `0` = success
- `2` = CLI usage error (`argparse`), domain/ACL/integrity/validation/storage error (`AgentMemoryError`, `OSError`, `ValueError`), or `verify` digest mismatch
- `1` = unexpected internal error
- When `--json` is set, domain errors emit structured `{"error": "<ErrorClass>", "message": "..."}` to stderr (and `verify --json` mismatch emits `VerifyResult` with `"ok": false` on stdout) so programmatic callers distinguish exact failure classes deterministically while staying exit-code consistent with `agent-bus`.

### 6.2 Stdio MCP Tool Contract (`agent-memory mcp`)

Aligned with `agent-bus/src/agent_bus/adapters/mcp_stdio.py:111-258`:
- Both `AccessScope` and `actor` (`--actor <actor_id>`) are **runner-pinned at process startup**.
- No MCP tool accepts `read_scopes`, `write_scopes`, `role`, or `author`; passing unknown/override keys (including `author`) fails closed with `ValidationError` (`"isError": true`).

| MCP Tool | Required Arguments | Optional Arguments | Scope Required |
|---|---|---|---|
| `memory_put` | `uri`, `kind`, `title`, `body` | `tags`, `trace_id`, `envelope_id`, `source_uris`, `expected_sha256` | `write_scopes` matches `uri` (`author` injected from pinned startup `--actor`) |
| `memory_get` | `uri` | `expected_sha256` | `read_scopes` matches `uri` |
| `memory_verify` | `uri`, `expected_sha256` | — | `read_scopes` matches `uri` |
| `memory_search` | `query` | `limit` (default `10`), `namespace`, `kind`, `tags` | non-empty `read_scopes` |
| `memory_list` | — | `namespace`, `kind`, `tags`, `limit` (default `50`) | non-empty `read_scopes` |
| `memory_delete` | `uri` | `expected_sha256` | `write_scopes` matches `uri` |

- `reindex` is intentionally **not** exposed as an MCP tool in v0.1 (host/operator CLI maintenance only, Art. V).

---

## 7. Stage 2A Part 2 Handoff Boundary (`agent-harness` v0.4)

To keep Stage 2A cleanly staged without coupling `agent-memory` to `agent-harness`:

1. **Peer binary discovery:** `agent-harness` v0.4 will resolve `agent-memory/bin/agent-memory` via `AGENT_MEMORY_BIN` -> sibling repo layout -> `PATH`, matching `_resolve_peer_binary` *(verified: `agent-harness/src/agent_harness/cli.py:85-106`, `docs/stage-1.5-notes.md:12`)*.
2. **Manifest `[memory]` evolution (deferred to `agent-harness` v0.4 spec):** `agent-harness` v0.3 currently allows `[memory]` keys `namespace`, `tags`, `recall_query`, `recall_limit` *(verified: `agent-harness/src/agent_harness/adapters/registry_toml.py:30`)*. `agent-harness` v0.4 will add `read_scopes`, `write_scopes`, and `rag_enabled` *(verified blueprint: `docs/README.md:216-219`)*, replace `AiMemoryCliAdapter`, migrate reminders/alerts to `agent-bus` + `human` driver, and remove all 3 allowlisted skips in `agent-harness/pyproject.toml:34-44`.
3. **Bootstrap & Claim-Check flow:** `agent-harness` v0.4 calls `agent-memory search --read-scope ... --json` for session recall, `agent-memory put --write-scope ... --author ... --json` for session handoffs/artifacts (returning `uri` + `sha256` for `agent-bus publish --uri URI#sha256=HEX`), and `agent-memory get --read-scope ... --sha256 ... --json` to hydrate incoming `Envelope.context_uris` (or launches `agent-memory mcp --actor <cell_id> --read-scope ... --write-scope ...` for MCP-capable cells).

---

## 8. Claim-to-Test Verification Matrix

Every invariant and interface claim maps to a deterministic, non-skipped `unittest` test using injected `ClockPort`, temp directories, and a stdlib `http.server` loopback stub (zero external network; zero wall-clock sleeps save the single bounded `0.05s` timeout check in C10 — Constitution Art. IV §2 & Art. VI §2).

| ID | Claim / Invariant | Verification Assertion | Test Module |
|---|---|---|---|
| C1 | **URI, Actor & SHA-256 validation (I6)** | Accepts canonical `memory://<ns>/<path>`, rejects traversal (`..`, `\`, `.md` suffix, whitespace, NUL, `%`, wrong scheme, > 256 chars); validates `cell:`/`human:`/`system:` actor IDs; rejects truncated/non-hex SHA-256 digests on verification; confirms base error class is `AgentMemoryError` (not shadowing builtin `MemoryError`) and no `domain.utc_now()` exists. | `tests/test_domain_and_acl.py` |
| C2 | **Scope ACL grammar, `can_reindex()`, & `_`/`%` boundaries (I7)** | Exact, `memory://<prefix>/*`, and `memory://*` matching; rejects sibling prefix collision (`memory://notes/*` vs `memory://notes-private/a`), underscore wildcard collision (`memory://my_notes/*` MUST NOT match `memory://myXnotes/a`), `%` patterns, mid-path wildcards, and wildcard passed to `can_read`/`can_write`; exercises `can_reindex()` requiring `memory://*` in both `read_scopes` and `write_scopes`. | `tests/test_domain_and_acl.py` |
| C3 | **No existence oracle, pre-limit search ACL & no-SQL-LIKE collision test (I7)** | Unauthorized `get`/`verify`/`delete` raises `AccessDeniedError` identically for existing and non-existing URIs; unauthorized high-scoring docs are excluded *before* `limit` in `search` and `list`; SQLite `search` and `list` with scope `memory://my_notes/*` return `memory://my_notes/a` and MUST NOT leak `memory://myXnotes/a`. | `tests/test_domain_and_acl.py`, `tests/test_sqlite_index_and_rrf.py` |
| C4 | **Pure RRF & cosine math (I3)** | Deterministic RRF fusion (`k=60`) boosts documents ranked in both legs, handles disjoint legs, breaks ties by `uri ASC`, and normalizes vectors safely (rejecting zero-norm vectors). | `tests/test_domain_and_acl.py` |
| C5 | **Markdown + YAML subset edge cases, unknown-key preservation, symlink rejection & torn-file safety (I2)** | Atomic writes produce LF UTF-8 Markdown without BOM in canonical key order, no self-embedded `sha256`, preserved `created_at` and verbatim preserved unknown Obsidian keys (`aliases`, `cssclasses`) in sorted order on `put` update; parses CRLF, BOM, `#` comments, and unquoted ISO dates; fails closed (`ValidationError`, file untouched) on duplicate YAML keys, missing closing `---`, and nested/multiline YAML on `put`/`get`; **rejects both external symlinks and cross-namespace in-vault symlinks** (`notes/x.md -> ../sessions/secret.md`) via `lstat`/`O_NOFOLLOW`; rejects oversized docs; torn-file test proves injected write failure leaves prior file intact with zero temp leftovers and concurrent reader sees only complete, hash-valid documents. | `tests/test_markdown_and_sanitizer.py` |
| C6 | **Idempotent secret-scrub gate (`put`), `reindex` secret rejection & seeded property test (I5)** | Scrubs PEM private keys (complete & truncated), API keys, GitHub/AWS/Slack/Bearer tokens, and env assignments across `title`, `tags`, and `body` *before* SHA-256, disk write, FTS5 indexing, and embedding call; **deterministic property test (`random.Random(0x5EED)`)** over an adversarial corpus (adjacent-secret concatenation, truncated PEM, `Bearer [REDACTED:TOKEN]`, mixed env assignments) asserts `scrub(scrub(x)).text == scrub(x).text`, `redaction_count == 0`, and `has_secrets(scrub(x).text) is False`; fails closed (`SecretGateError`, zero bytes written) if sanitizer raises or leaves residue; `reindex` skips secret-bearing hand-edited files (including preserved frontmatter) with warning without modifying disk and writes zero secret text to SQLite or embedder. | `tests/test_markdown_and_sanitizer.py` |
| C7 | **Claim-Check SHA-256 integrity & atomic two-process `put`/`delete` CAS race (I6)** | `get`/`verify` recompute SHA-256 from disk bytes and fail closed with `IntegrityError` on tampering; `delete` with mismatched `expected_sha256` raises `PreconditionFailedError` leaving file intact; two-process concurrent race test proves (a) concurrent `expected_sha256=""` (`O_EXCL`/`os.link` + `flock`) produces 1 winner and 1 `PreconditionFailedError`, and (b) concurrent CAS `expected_sha256=<v1_sha>` produces 1 winner and 1 `PreconditionFailedError` with consistent disk and SQLite state. | `tests/test_markdown_and_sanitizer.py` |
| C8 | **Disposable SQLite FTS5, atomic `reindex` concurrency, symlink skip & tamper-then-search freshness (I2, I3)** | Deleting `index.sqlite` + `reindex` reconstructs identical search/list results; dot-dirs (`.obsidian/`, `.git/`) and non-`.md` files silently ignored; root-level `.md`, unmappable filenames (`My Note.md`, `Café.md`), URI mismatch, duplicate YAML keys, missing closing `---`, unsupported nested YAML, and **cross-namespace in-vault symlinks** are skipped with warning without aborting `reindex`; hand-authored valid `.md` indexed read-only with deterministic `"1970-01-01T00:00:00Z"` timestamps invariant under `os.utime`; hostile FTS5 punctuation/operators never raise SQLite errors; **concurrent `search` mid-`reindex`** (holding `replace_all` behind a sync hook) always observes a complete non-empty snapshot; **tamper-then-search** and **delete-then-search** prove `search`/`list` emit freshly recomputed on-disk `sha256` (passing subsequent `get`) and drop deleted files without starving `limit`. | `tests/test_sqlite_index_and_rrf.py` |
| C9 | **Hybrid BM25 + loopback HTTP embedding RRF, `urlparse` & redirect block, coverage & stale-vector clearing (I3)** | Against a stdlib loopback `http.server` stub, `put` stores normalized `float32` vectors, `search` returns `search_mode="hybrid_rrf"` and accurate `(vector_indexed_count, total_indexed_count)` (dropping noticeably on model switch until `reindex`); non-loopback URLs plus `http://127.0.0.1@evil.example/` and `http://127.0.0.1.evil.example/` fail closed at construction; **302 redirect stub** targeting a second loopback listener fails closed with zero requests to the redirect target; updating a doc while embedder is offline/disabled deletes its stale `doc_embeddings` row. | `tests/test_sqlite_index_and_rrf.py` |
| C10 | **Offline / timeout / HTTP-error BM25 degradation & lock-free `reindex` circuit-breaker (I3, I4)** | Unreachable loopback port, slow-handler timeout (one bounded `0.05s` loopback stub test), HTTP 500, 302 redirect, and malformed JSON never fail `put`, `reindex`, or `search`; `search` returns `search_mode="bm25_fallback"`, `degraded=True` with accurate BM25 hits; `reindex` over 5 docs against a failing stub invokes `embed()` **at most once** (circuit-breaker trips on first failure), runs `embed()` outside `write_lock()`, atomically swaps all 5 docs in FTS5, and reports `embedding_status="degraded"`; default unconfigured path makes zero socket calls. | `tests/test_sqlite_index_and_rrf.py` |
| C11 | **Pure Data Plane & Art. V CLI surface boundary (I1)** | CLI parser and MCP `tools/list` expose zero reminder/scheduler/notifier commands (`remind`, `due`, `notify`, `schedule`) and none of the cut flags/commands (`acl.toml`, `--policy`, `--role`, `stats`, `--operator`, `--now`, `--allow-remote-embed`, `--embed-timeout`). | `tests/test_cli_and_mcp_e2e.py` |
| C12 | **CLI E2E, `agent-bus` Claim-Check interop & exit-code alignment (I6, I7)** | `bin/agent-memory` subprocess E2E (`put` -> `get` -> `verify` -> `search` -> `list` -> `delete` -> `reindex`) using `--read-scope`/`--write-scope` and `--json`, confirming `URI#sha256=HEX` compatibility, exit `0` on success, exit `2` + structured JSON error on ACL/integrity/usage failures (aligned with `agent-bus/src/agent_bus/cli.py:446, 476-480`). | `tests/test_cli_and_mcp_e2e.py` |
| C13 | **Stdio MCP dual framing, pinned scopes & pinned actor identity (I7, I8)** | `agent-memory mcp` handles both newline-delimited JSON-RPC 2.0 and `Content-Length` framing (`initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`), returns `isError: true` on domain/ACL errors, fails closed at startup (exit `2`) if unscoped or missing valid `--actor`, injects pinned `--actor` on `memory_put`, and rejects spoofed `author` or scope override tool arguments. | `tests/test_cli_and_mcp_e2e.py` |
| C14 | **Documentation snippet verification (Constitution Art. IV §3)** | Parses and validates the canonical YAML frontmatter snippet from `docs/03-agent-memory-v0.1-spec.md` and `agent-memory/README.md` via `adapters/frontmatter.py` with zero errors. | `tests/test_cli_and_mcp_e2e.py` |
| C15 | **Governance gate clean (I9)** | `python3 scripts/check_invariants.py --strict-sync` passes with 0 errors, 0 warnings, 0 skips, all `src/` modules `<= 500` lines, stdlib-only imports, and hexagonal layer compliance. | `scripts/check_invariants.py` |

---

## 9. Steelman Analysis of Key Design Choices (Constitution Art. I §4)

1. **Idempotent scrub on `put` + fail-closed skip on `reindex` vs. scrub-and-index on `reindex` (I5):**
   - *Strongest competing option:* Scrub hand-edited files in-memory inside `reindex` and store the redacted version in FTS5/vectors while leaving raw secrets on disk.
   - *Why skipping secret-bearing files on `reindex` wins for v0.1:* Scrubbing only in the index creates silent divergence between what `search` snippets show and what `get` returns from disk, while adding a second scrub-and-warning path. Skipping any file where `has_secrets()` triggers (with a clear warning naming URI and rule IDs) keeps the invariant simpler, writes zero secrets to SQLite or the embedder, and prompts the human to clean the out-of-band file, while `put` remains idempotently scrubbed via `_ALREADY_REDACTED_RE`.
2. **Pre-filter (`substr`/equality) + `scope.can_read` post-filter vs. pure unscoped index + Stage 2B-only isolation (I3, I7):**
   - *Strongest competing option:* Keep `SearchIndexPort` completely ACL-unaware (returning unscoped candidates for `MemoryService` to filter) and defer all role ACLs to Stage 2B container namespace-dir mounts.
   - *Why exact SQL pre-filters + `scope.can_read` post-filter + runner-pinned MCP ACLs wins for v0.1:* Banning SQL `LIKE`/`GLOB` eliminates `_`/`%` wildcard leaks while permitting exact `uri = ?` / `substr(uri, 1, ?) = ?` pre-filters so sparse authorized namespaces do not force full-table Python scans, with `domain.uri_acl.AccessScope.can_read` remaining the single authoritative check. Combining that with `lstat`/`O_NOFOLLOW` symlink rejection and on-disk SHA-256 freshness prevents cross-namespace symlink leaks and stale Claim-Checks today.
3. **Decoupled Git commits vs. automatic `git commit` inside `put` (I2):**
   - *Strongest competing option:* Run `git add && git commit` on every `put`/`delete`.
   - *Why decoupled Git wins for v0.1:* Auto-committing inside `put` introduces `.git/index.lock` contention across concurrent cells, breaks inside sandboxes where `.git/hooks` and `.git/config` are read-only or hidden *(verified: `HANDOFF.md:42`, `docs/stage-1.5-notes.md:19`)*, and creates noisy history. Deterministic LF Markdown + sorted YAML frontmatter + external SQLite index makes the vault natively Git-backed while letting operators or workflow boundaries commit clean snapshots.
4. **Stdlib YAML frontmatter subset with unknown-key preservation vs. TOML frontmatter (`+++`) (I2):**
   - *Strongest competing option:* Use `+++` TOML frontmatter so parsing delegates directly to stdlib `tomllib`.
   - *Why YAML subset wins:* `HANDOFF.md:32` locks "Obsidian-friendly Markdown + YAML frontmatter". Obsidian's Properties UI natively parses `---` YAML frontmatter, not TOML. Splitting `adapters/frontmatter.py` keeps the subset parser small, preserves unknown Obsidian properties verbatim on update, and fails closed on unsupported nested/multiline constructs or duplicate keys.
5. **Direct `--read-scope` / `--write-scope` flags (cutting `acl.toml` and `intersect()`) vs. a separate `acl.toml` policy file (I7, Art. V):**
   - *Strongest competing option:* Ship `acl.toml` + `AccessPolicyPort` + `--role` + `AccessScope.intersect()` inside `agent-memory` v0.1.
   - *Why direct scope flags win for v0.1:* `agent-harness` manifests already own `[memory] read_scopes` / `write_scopes` *(verified: `docs/README.md:216-219`)*. Maintaining a second role-to-scope table inside `agent-memory` creates two sources of truth that drift, and `intersect()` existed only to merge `--role` with `--read-scope`. Cutting `acl.toml` and `intersect()` removes `AccessPolicyPort`, `adapters/acl_toml.py`, and `PolicyConfigError` with zero loss to Stage 2A `agent-harness` v0.4.

---

## 10. Explicit Assumptions, Tracked Limitations & Non-Goals

### Assumptions & Unverified Items
- *(assumed)* Local embedding servers targeted by users (e.g., Ollama `/v1/embeddings`, `llama-server`, local TEI) implement the OpenAI-compatible JSON request/response shape `{"model", "input"}` -> `{"data": [{"index", "embedding"}]}`. Tests validate the adapter against a stdlib `http.server` loopback stub.
- *(assumed)* SQLite compiled into the host Python 3.12+ binary includes the `fts5` extension. If `fts5` is absent at runtime, `SqliteSearchIndex` MUST fail closed with a clear `StorageError`.
- *(assumed)* Target hosts are POSIX/Linux environments supporting `fcntl.flock`, `os.lstat`, `os.O_NOFOLLOW`, and `os.link` on the vault filesystem (matching this Linux workspace); non-POSIX locking backends are out of scope for v0.1.
- *(inferred)* `agent-harness` v0.4 will introduce `read_scopes`/`write_scopes` on `[memory]` in `agent.toml` and pass them (plus pinned cell `--actor` for MCP) to `agent-memory`; exact v0.4 manifest migration details belong to the subsequent `agent-harness` v0.4 spec (Stage 2A part 2).

### Tracked Limitations (Constitution Art. VI §3)
- **Out-of-band additions and crash window between disk write and index upsert:** A process crash between `os.replace` and SQLite `upsert`, or a new file introduced via `git pull` / Obsidian, leaves that document readable via `get` (once known) but invisible to `search`/`list` until `reindex` runs (`reindex` is operator-only in v0.1).
  - **Owner:** `agent-memory`
  - **Removal milestone:** `agent-memory-v0.2` (incremental stat-based repair / on-read reconciliation). Until then, operators run `agent-memory reindex` after `git pull` or unexpected crash recovery.
- **Scale bound:** Brute-force pure-Python cosine similarity over all matching `doc_embeddings` rows targets vaults `<= 10,000` documents in v0.1.

### Explicit Non-Goals for `agent-memory` v0.1
- **No reminders, `due` queries, notifiers, or background schedulers** (`HANDOFF.md:24`).
- **No LLM calls** (no summarization, query rewriting, entity extraction, or LLM re-ranking; `HANDOFF.md:34`).
- **No third-party Python dependencies** (no `PyYAML`, `numpy`, `sqlite-vec`, `fastmcp`, `httpx`; `CONSTITUTION.md:21`).
- **No `acl.toml` policy registry** (scopes are passed directly via flags from `agent-harness` or operator).
- **No remote embedding endpoints** (strictly loopback-only in v0.1; `HANDOFF.md:25`).
- **No binary blob storage** (UTF-8 Markdown documents only in v0.1).
- **No multi-node replication or CRDT sync engine** (single-node vault + Git; federation is Stage 3, `HANDOFF.md:50`).
- **No OS-level sandboxing inside `agent-memory`** (owned by Stage 2B `agent-sandbox`, `HANDOFF.md:38-43`).
- **No `agent-harness` v0.4 edits in this milestone's first step** (`agent-memory` v0.1 ships standalone and passes `check_invariants.py --strict-sync` before `agent-harness` v0.4 wires it in).
