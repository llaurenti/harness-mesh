"""Deterministic Layer 1 anti-pollution checks for memory-curator vault worktrees (MD-I5)."""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_AGENT_MEMORY_SRC = ROOT / "agent-memory" / "src"
if str(_AGENT_MEMORY_SRC) not in sys.path:
    sys.path.insert(0, str(_AGENT_MEMORY_SRC))


def _load_am() -> tuple[Any, ...]:
    fm = importlib.import_module("agent_memory.adapters.frontmatter")
    san = importlib.import_module("agent_memory.adapters.sanitizer_regex")
    idx = importlib.import_module("agent_memory.adapters.sqlite_index")
    dom = importlib.import_module("agent_memory.domain")
    return (
        fm.parse_markdown_document,
        san.RegexSanitizer,
        idx.SqliteSearchIndex,
        dom.AccessScope,
        dom.DocumentRecord,
        dom.IndexEntry,
        dom.ValidationError,
        dom.cosine_dot,
        dom.normalize_vector,
        dom.parse_memory_uri,
    )


(
    parse_markdown_document,
    RegexSanitizer,
    SqliteSearchIndex,
    AccessScope,
    DocumentRecord,
    IndexEntry,
    ValidationError,
    cosine_dot,
    normalize_vector,
    parse_memory_uri,
) = _load_am()

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_BODY_PATH_RE = re.compile(r"`((?:agent-[a-z]+/)?(?:src|scripts|docs|agents)/[A-Za-z0-9_./-]+)`")
_DUP_FAIL_THRESHOLD = 0.80
_DUP_WARN_THRESHOLD = 0.65
_WATERMARK_REL = ".curator/watermark.json"


def _run(cmd: list[str], *, cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(["git", "-C", str(repo), "-c", "core.fsmonitor=false", *args])


def fork_point(wt: Path) -> str:
    for branch in ("root", "main"):
        res = _git(wt, "merge-base", branch, "HEAD")
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    return "HEAD~1"


def _git_show_text(repo: Path, rev: str, rel_path: str) -> str | None:
    res = _git(repo, "show", f"{rev}:{rel_path}")
    return res.stdout if res.returncode == 0 else None


def _code_ref_exists(code_repo: Path, ref: str) -> bool:
    if not ref or ref.startswith("/") or ".." in Path(ref).parts:
        return False
    res = _git(code_repo, "cat-file", "-e", f"HEAD:{ref}")
    return res.returncode == 0


def _tf_vector(text: str, vocab: dict[str, int]) -> tuple[float, ...]:
    counts = Counter(_TOKEN_RE.findall(text.lower()))
    raw = [float(counts.get(tok, 0)) for tok in vocab]
    if not any(raw):
        return ()
    return normalize_vector(raw)


def _tf_cosine(text_a: str, text_b: str) -> float:
    toks_a = set(_TOKEN_RE.findall(text_a.lower()))
    toks_b = set(_TOKEN_RE.findall(text_b.lower()))
    shared = toks_a | toks_b
    if not shared:
        return 0.0
    vocab = {tok: idx for idx, tok in enumerate(sorted(shared))}
    va = _tf_vector(text_a, vocab)
    vb = _tf_vector(text_b, vocab)
    if not va or not vb:
        return 0.0
    return cosine_dot(va, vb)


def _doc_text(doc: DocumentRecord) -> str:
    return f"{doc.meta.title}\n{' '.join(doc.meta.tags)}\n{doc.body}"


def _is_note_md(rel_path: str) -> bool:
    return rel_path.endswith(".md") and "/" in rel_path and Path(rel_path).name != "INDEX.md"


def _parse_rel_doc(raw_text: str, rel_path: str) -> DocumentRecord:
    uri = parse_memory_uri(f"memory://{rel_path[:-3]}")
    return parse_markdown_document(raw_text.encode("utf-8"), uri)


def _parse_watermark(raw_text: str | None) -> tuple[int | None, str | None]:
    if raw_text is None:
        return (None, None)
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return (None, f"invalid JSON in {_WATERMARK_REL}: {exc.msg}")
    if not isinstance(data, dict):
        return (None, f"{_WATERMARK_REL} must be a JSON object")
    seq = data.get("last_seq_id")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        return (None, f"{_WATERMARK_REL} last_seq_id must be a non-negative integer")
    return (seq, None)


def _diff_entries(wt: Path, base: str) -> tuple[list[tuple[str, str]], list[str]]:
    res = _git(wt, "diff", "--name-status", "--no-renames", f"{base}..HEAD")
    if res.returncode != 0:
        return ([], [f"git diff failed against {base}: {res.stderr.strip()[:160]}"])
    entries: list[tuple[str, str]] = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 1)
        if len(parts) == 2:
            entries.append((parts[0].strip(), parts[1].strip()))
    return (entries, [])


def _list_base_notes(wt: Path, base: str) -> dict[str, DocumentRecord]:
    res = _git(wt, "ls-tree", "-r", "--name-only", base)
    if res.returncode != 0:
        return {}
    docs: dict[str, DocumentRecord] = {}
    for rel in res.stdout.splitlines():
        if not _is_note_md(rel) or rel.startswith("."):
            continue
        text = _git_show_text(wt, base, rel)
        if text is None:
            continue
        try:
            doc = _parse_rel_doc(text, rel)
        except ValidationError:
            continue
        docs[doc.meta.uri] = doc
    return docs


def _check_prose_paths(rel_path: str, doc: DocumentRecord) -> list[str]:
    stripped = _FENCE_RE.sub("", doc.body)
    refs = set(doc.meta.code_refs)
    found: list[str] = []
    for match in sorted(set(_BODY_PATH_RE.findall(stripped))):
        if match not in refs:
            found.append(f"unreferenced_body_path: {rel_path} mentions `{match}` outside code_refs")
    return found


def _check_duplicates(
    new_docs: list[tuple[str, DocumentRecord]],
    base_docs: dict[str, DocumentRecord],
) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []
    active_base = [d for d in base_docs.values() if d.meta.status == "active"]
    if not active_base or not new_docs:
        return (problems, warnings)

    with tempfile.TemporaryDirectory() as tmp:
        idx = SqliteSearchIndex(Path(tmp) / "dup.sqlite")
        try:
            idx.replace_all([IndexEntry(doc=d) for d in active_base])
            full_scope = AccessScope(read_scopes=("memory://*",), write_scopes=("memory://*",))
            for rel, doc in new_docs:
                if doc.meta.status != "active" or rel.startswith("conflicts/"):
                    continue
                namespace = parse_memory_uri(doc.meta.uri).namespace
                query_text = f"{doc.meta.title} {' '.join(doc.meta.tags)} {doc.body}"[:1000]
                cands = idx.search_bm25(query=query_text, scope=full_scope, limit=5, namespace=namespace)
                supersedes = set(doc.meta.supersedes)
                new_text = _doc_text(doc)
                for meta, _, _ in cands:
                    if meta.uri in supersedes:
                        continue
                    other = base_docs.get(meta.uri)
                    if other is None:
                        continue
                    sim = _tf_cosine(new_text, _doc_text(other))
                    if sim >= _DUP_FAIL_THRESHOLD:
                        problems.append(
                            f"duplicate_unmerged: {rel} TF-cosine {sim:.2f} >= {_DUP_FAIL_THRESHOLD:.2f} with {meta.uri}"
                        )
                    elif sim >= _DUP_WARN_THRESHOLD:
                        warnings.append(
                            f"possible_duplicate: {rel} TF-cosine {sim:.2f} with {meta.uri} (review overlap)"
                        )
        finally:
            idx.close()
    return (problems, warnings)


def _check_staleness(wt: Path, code_repo: Path, exclude_rels: set[str]) -> list[str]:
    candidates: list[str] = []
    for path in sorted(wt.rglob("*.md")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(wt).as_posix()
        if rel.startswith(".") or not _is_note_md(rel) or rel in exclude_rels:
            continue
        try:
            doc = _parse_rel_doc(path.read_text(encoding="utf-8"), rel)
        except (OSError, UnicodeDecodeError, ValidationError):
            continue
        if doc.meta.status != "active":
            continue
        for ref in doc.meta.code_refs:
            if not _code_ref_exists(code_repo, ref):
                candidates.append(f"{doc.meta.uri}: missing code_ref `{ref}` in HEAD")
    return candidates


def _check_reindex(wt: Path, memory_bin: Path) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        idx_path = Path(tmp) / "index.sqlite"
        proc = _run(
            [
                str(memory_bin),
                "--vault",
                str(wt),
                "--index",
                str(idx_path),
                "--read-scope",
                "memory://*",
                "--write-scope",
                "memory://*",
                "reindex",
                "--check",
                "--json",
            ],
            timeout=60,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        msg = detail[-1][:180] if detail else f"exit {proc.returncode}"
        return [f"reindex_check_failed: {msg}"]
    return []


def verify_vault_worktree(
    wt: Path,
    *,
    code_repo: Path,
    base_rev: str | None = None,
    max_notes_per_batch: int = 5,
    memory_bin: Path | None = None,
) -> dict[str, Any]:
    """Run all 8 deterministic MD-I5 anti-pollution gates over a vault worktree diff."""
    base = base_rev or fork_point(wt)
    entries, diff_errors = _diff_entries(wt, base)
    if diff_errors:
        return {
            "status": "FAILED",
            "problems": diff_errors,
            "warnings": [],
            "staleness_candidates": [],
            "changed_notes": [],
            "watermark": {"base_seq_id": None, "head_seq_id": None},
        }
    if not entries:
        base_seq, _ = _parse_watermark(_git_show_text(wt, base, _WATERMARK_REL))
        return {
            "status": "NOOP",
            "problems": [],
            "warnings": [],
            "staleness_candidates": [],
            "changed_notes": [],
            "watermark": {"base_seq_id": base_seq or 0, "head_seq_id": base_seq or 0},
        }

    problems: list[str] = []
    warnings: list[str] = []
    sanitizer = RegexSanitizer()
    base_docs = _list_base_notes(wt, base)

    # Gate 4: INDEX.md edits & batch cap
    changed_md = [rel for _, rel in entries if rel.endswith(".md")]
    for _, rel in entries:
        if Path(rel).name == "INDEX.md":
            problems.append(f"index_md_modified: {rel} must not be edited by memory-curator")
    changed_notes = [rel for rel in changed_md if _is_note_md(rel)]
    if len(changed_notes) > max_notes_per_batch:
        problems.append(f"batch_cap_exceeded: {len(changed_notes)} changed notes > max {max_notes_per_batch}")

    # Gates 1, 2, 3, 5, 6 (added/modified/deleted)
    added_docs: list[tuple[str, DocumentRecord]] = []
    touched_rels = set(changed_notes)
    for status, rel in entries:
        if not _is_note_md(rel):
            continue
        base_text = _git_show_text(wt, base, rel) if status in {"M", "D"} else None
        base_doc: DocumentRecord | None = None
        if base_text is not None:
            try:
                base_doc = _parse_rel_doc(base_text, rel)
            except ValidationError:
                base_doc = None
            if base_doc is not None and (base_doc.meta.pinned or base_doc.meta.author.startswith("human:")):
                problems.append(f"protected_note_modified: {rel} (pinned={base_doc.meta.pinned}, author={base_doc.meta.author})")

        if status == "D":
            if base_doc is not None and base_doc.meta.status == "active":
                problems.append(f"active_note_deleted: {rel} must be superseded, not deleted")
            continue

        file_path = wt / rel
        if not file_path.is_file() or file_path.is_symlink():
            problems.append(f"invalid_note_file: {rel} missing or symlink")
            continue
        raw_text = file_path.read_text(encoding="utf-8", errors="replace")

        # Gate 5: secret scan
        if sanitizer.has_secrets(raw_text):
            problems.append(f"secret_detected: {rel} contains unredacted secret material")

        # Gate 3: v0.2 frontmatter + mandatory provenance
        try:
            doc = _parse_rel_doc(raw_text, rel)
        except ValidationError as exc:
            problems.append(f"invalid_frontmatter: {rel}: {exc}")
            continue
        if not doc.meta.trace_id or not doc.meta.source_uris:
            problems.append(f"missing_provenance: {rel} requires non-empty trace_id and source_uris")

        # Gate 2: active -> superseded transition requires valid active superseded_by target
        if base_doc is not None and base_doc.meta.status == "active" and doc.meta.status == "superseded":
            target_uri = doc.meta.superseded_by
            if not target_uri:
                problems.append(f"invalid_superseded_by: {rel} transitioned to superseded without superseded_by")
            else:
                target_rel = target_uri.removeprefix("memory://") + ".md"
                target_path = wt / target_rel
                if not target_path.is_file():
                    problems.append(f"invalid_superseded_by: {rel} target {target_uri} does not exist")
                else:
                    try:
                        target_doc = _parse_rel_doc(target_path.read_text(encoding="utf-8"), target_rel)
                        if target_doc.meta.status != "active":
                            problems.append(f"invalid_superseded_by: {rel} target {target_uri} is not active")
                    except (OSError, ValidationError) as exc:
                        problems.append(f"invalid_superseded_by: {rel} target {target_uri} invalid: {exc}")

        # Gate 6: code_refs ground-truth liveness + advisory prose warnings
        for ref in doc.meta.code_refs:
            if not _code_ref_exists(code_repo, ref):
                problems.append(f"broken_code_ref: {rel} references missing `{ref}` in HEAD")
        warnings.extend(_check_prose_paths(rel, doc))

        if status == "A":
            added_docs.append((rel, doc))

    # Gate 7: TF-cosine duplicate gate
    dup_problems, dup_warnings = _check_duplicates(added_docs, base_docs)
    problems.extend(dup_problems)
    warnings.extend(dup_warnings)

    # Gate 6 (advisory): staleness candidates across existing active notes
    staleness = _check_staleness(wt, code_repo, touched_rels)

    # Gate 8: reindex --check + monotonic watermark
    mem_bin = memory_bin or (ROOT / "agent-memory" / "bin" / "agent-memory")
    if mem_bin.is_file():
        problems.extend(_check_reindex(wt, mem_bin))
    else:
        problems.append(f"reindex_check_failed: missing agent-memory binary at {mem_bin}")

    base_seq_raw, base_err = _parse_watermark(_git_show_text(wt, base, _WATERMARK_REL))
    head_path = wt / _WATERMARK_REL
    head_text = head_path.read_text(encoding="utf-8") if head_path.is_file() else None
    head_seq, head_err = _parse_watermark(head_text)
    base_seq = 0 if base_seq_raw is None else base_seq_raw
    if base_err:
        problems.append(f"watermark_not_monotonic: {base_err}")
    if changed_notes:
        if head_err:
            problems.append(f"watermark_not_monotonic: {head_err}")
        elif head_seq is None or head_seq <= base_seq:
            problems.append(f"watermark_not_monotonic: head={head_seq} must exceed base={base_seq}")
    elif head_err:
        problems.append(f"watermark_not_monotonic: {head_err}")
    elif head_seq is not None and head_seq < base_seq:
        problems.append(f"watermark_not_monotonic: head={head_seq} regressed below base={base_seq}")

    wm_changed = any(rel == _WATERMARK_REL for _, rel in entries)
    if not changed_notes and not problems and (not wm_changed or head_seq == base_seq):
        status_label = "NOOP"
    else:
        status_label = "FAILED" if problems else "VERIFIED"

    return {
        "status": status_label,
        "problems": problems,
        "warnings": warnings,
        "staleness_candidates": staleness,
        "changed_notes": changed_notes,
        "watermark": {"base_seq_id": base_seq, "head_seq_id": head_seq},
    }
