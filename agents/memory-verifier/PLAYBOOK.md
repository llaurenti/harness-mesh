# memory-verifier

0-token deterministic anti-pollution verifier run via `python3 scripts/memory_verifier.py` (Constitution Art. II §3).

Enforces all 8 `MD-I5` gates on every `memory-curator` vault worktree diff before `role:human.approver` review:
1. No edits, supersedes, or deletions of `pinned: true` or `author: human:*` notes.
2. No deletions of `status: active` notes; `active -> superseded` transitions require valid `superseded_by` target.
3. Valid v0.2 flat YAML frontmatter with non-empty `trace_id` and `source_uris`.
4. Changed note count `<= max_notes_per_batch` (default `5`), and zero `INDEX.md` diffs.
5. Zero secret findings via `agent-memory`'s `RegexSanitizer.has_secrets`.
6. Ground-truth `code_refs` liveness in target code repo `HEAD` (fail closed), plus advisory prose-path warnings and active staleness candidates.
7. Corpus-independent TF-cosine duplicate gate (`>= 0.80` fail closed `duplicate_unmerged`; `0.65..0.79` advisory warning; explicit `supersedes:` allowed).
8. `agent-memory reindex --check` succeeds and `.curator/watermark.json` advances monotonically.
