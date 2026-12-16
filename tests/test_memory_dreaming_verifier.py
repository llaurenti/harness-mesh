"""Deterministic tests for Slice 2C-2 dreaming cells and memory_verifier (MD-5..MD-8)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HARNESS = REPO / "agent-harness" / "bin" / "agent-harness"
BUS = REPO / "agent-bus" / "bin" / "agent-bus"
MEMORY = REPO / "agent-memory" / "bin" / "agent-memory"
VERIFIER = REPO / "scripts" / "memory_verifier.py"

if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from memory_verifier_checks import verify_vault_worktree


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    ident = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run(["git", "-C", str(path), *ident, *args], check=True, capture_output=True, text=True)


def _note_md(
    uri: str,
    title: str,
    body: str,
    *,
    author: str = "cell:workstation/memory-curator",
    pinned: bool = False,
    status: str = "active",
    trace_id: str = "trc_abc123",
    source_uris: tuple[str, ...] = ("memory://artifacts/env_001",),
    supersedes: tuple[str, ...] = (),
    superseded_by: str = "",
    code_refs: tuple[str, ...] = (),
    tags: tuple[str, ...] = ("dreaming",),
) -> str:
    lines = [
        "---",
        "schema_version: 1",
        f"uri: {uri}",
        "kind: note",
        f"title: {json.dumps(title)}",
        "tags:",
        *[f"  - {t}" for t in tags],
        f"author: {author}",
        "created_at: 2026-12-15T12:00:00Z",
        "updated_at: 2026-12-15T12:00:00Z",
    ]
    if trace_id:
        lines.append(f"trace_id: {trace_id}")
    if source_uris:
        lines.append("source_uris:")
        lines.extend(f"  - {s}" for s in source_uris)
    lines.append(f"pinned: {'true' if pinned else 'false'}")
    lines.append(f"status: {status}")
    if supersedes:
        lines.append("supersedes:")
        lines.extend(f"  - {s}" for s in supersedes)
    else:
        lines.append("supersedes: []")
    if superseded_by:
        lines.append(f"superseded_by: {superseded_by}")
    if code_refs:
        lines.append("code_refs:")
        lines.extend(f"  - {r}" for r in code_refs)
    else:
        lines.append("code_refs: []")
    lines.extend(["---", "", body, ""])
    return "\n".join(lines)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class MemoryDreamingVerifierTests(unittest.TestCase):
    """Covers MD-5 (protection/provenance), MD-6 (code_refs), MD-7 (TF-cosine), MD-8 (watermark/NOOP/bus)."""

    def _init_repos(self) -> tuple[Path, Path, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        code_repo = base / "code"
        code_repo.mkdir()
        _write(code_repo / "scripts" / "live.py", "print('ok')\n")
        _write(code_repo / "src" / "pkg" / "mod.py", "VALUE = 1\n")
        _git(code_repo, "init", "-q", "-b", "root")
        _git(code_repo, "add", "-A")
        _git(code_repo, "commit", "-q", "-m", "init code")

        vault = base / "vault"
        vault.mkdir()
        _write(
            vault / "notes" / "human-rule.md",
            _note_md(
                "memory://notes/human-rule",
                "Human pinned architecture rule",
                "Always preserve human authority on architectural decisions.",
                author="human:operator",
                pinned=False,
                code_refs=("scripts/live.py",),
            ),
        )
        _write(
            vault / "notes" / "pinned-cell.md",
            _note_md(
                "memory://notes/pinned-cell",
                "Pinned cell invariant",
                "Do not alter this pinned operational invariant note.",
                author="cell:workstation/dev-planner",
                pinned=True,
                code_refs=("scripts/live.py",),
            ),
        )
        _write(
            vault / "notes" / "old-cell.md",
            _note_md(
                "memory://notes/old-cell",
                "Sandbox runner uses temporary docker flag",
                "Sandbox runner uses temporary docker flag with read only root filesystem and zero sockets.",
                code_refs=("scripts/live.py",),
            ),
        )
        _write(
            vault / "notes" / "stale-existing.md",
            _note_md(
                "memory://notes/stale-existing",
                "Existing note pointing to removed path",
                "Historically referenced scripts/removed_legacy.py before cleanup.",
                code_refs=("scripts/removed_legacy.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 10}) + "\n")
        _git(vault, "init", "-q", "-b", "root")
        _git(vault, "add", "-A")
        _git(vault, "commit", "-q", "-m", "init vault")
        base_rev = _git(vault, "rev-parse", "HEAD").stdout.strip()
        _git(vault, "checkout", "-q", "-b", "mesh/memory-curator/batch-1")
        return code_repo, vault, base_rev

    def _commit_vault(self, vault: Path, msg: str = "curator batch") -> None:
        _git(vault, "add", "-A")
        _git(vault, "commit", "-q", "-m", msg)

    def _verify(self, vault: Path, code_repo: Path, base_rev: str, **kw) -> dict:
        return verify_vault_worktree(vault, code_repo=code_repo, base_rev=base_rev, memory_bin=MEMORY, **kw)

    def test_md5_protection_provenance_batch_index_secret_and_conflicts_pass(self) -> None:
        # 1. Passing conflicts/<slug>.md leaves protected notes untouched
        code, vault, base = self._init_repos()
        _write(
            vault / "conflicts" / "human-rule-conflict.md",
            _note_md(
                "memory://conflicts/human-rule-conflict",
                "Proposed conflict note",
                "New trace contradicts memory://notes/human-rule; requesting human review.",
                source_uris=("memory://notes/human-rule", "memory://artifacts/env_002"),
                code_refs=("scripts/live.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 11}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "VERIFIED", res)

        # 2. Protected edits, active deletion, missing provenance, INDEX.md, batch cap, secret
        code, vault, base = self._init_repos()
        _write(
            vault / "notes" / "human-rule.md",
            _note_md("memory://notes/human-rule", "Overwritten", "Bad overwrite.", author="cell:workstation/memory-curator"),
        )
        _write(
            vault / "notes" / "pinned-cell.md",
            _note_md("memory://notes/pinned-cell", "Overwritten", "Bad overwrite.", pinned=True),
        )
        (vault / "notes" / "old-cell.md").unlink()
        _write(vault / "notes" / "INDEX.md", "# manual edit\n")
        _write(
            vault / "notes" / "no-prov.md",
            _note_md("memory://notes/no-prov", "No provenance", "Missing trace and sources.", trace_id="", source_uris=()),
        )
        fake_key = "AKIA" + "1234567890ABCDEF"
        _write(
            vault / "notes" / "secret-note.md",
            _note_md("memory://notes/secret-note", "Leaky note", f"Key is {fake_key}."),
        )
        for idx in range(4):
            _write(
                vault / "notes" / f"extra-{idx}.md",
                _note_md(f"memory://notes/extra-{idx}", f"Extra {idx}", f"Filler body {idx}."),
            )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 12}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base, max_notes_per_batch=5)
        self.assertEqual(res["status"], "FAILED")
        joined = "\n".join(res["problems"])
        for tag in (
            "protected_note_modified: notes/human-rule.md",
            "protected_note_modified: notes/pinned-cell.md",
            "active_note_deleted: notes/old-cell.md",
            "index_md_modified: notes/INDEX.md",
            "batch_cap_exceeded",
            "missing_provenance: notes/no-prov.md",
            "secret_detected: notes/secret-note.md",
        ):
            self.assertIn(tag, joined)

    def test_md6_code_refs_liveness_prose_warnings_and_staleness(self) -> None:
        code, vault, base = self._init_repos()
        _write(
            vault / "notes" / "good-ref.md",
            _note_md(
                "memory://notes/good-ref",
                "Valid ref with prose path warning",
                "See `src/pkg/mod.py` for details.\n\n```text\n`scripts/ignored_in_fence.py`\n```\n",
                code_refs=("scripts/live.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 11}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "VERIFIED", res)
        self.assertTrue(any("src/pkg/mod.py" in w for w in res["warnings"]), res["warnings"])
        self.assertFalse(any("ignored_in_fence.py" in w for w in res["warnings"]), res["warnings"])
        self.assertTrue(any("stale-existing" in s for s in res["staleness_candidates"]), res["staleness_candidates"])

        # Now fail closed on broken code_ref
        code, vault, base = self._init_repos()
        _write(
            vault / "notes" / "broken-ref.md",
            _note_md(
                "memory://notes/broken-ref",
                "Broken code ref",
                "Points to nonexistent path.",
                code_refs=("scripts/does_not_exist.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 11}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "FAILED")
        self.assertTrue(any("broken_code_ref" in p for p in res["problems"]), res["problems"])

    def test_md7_duplicate_cosine_gate_warn_and_explicit_supersede(self) -> None:
        # 1. Near-identical non-superseding note -> fail closed (>= 0.80)
        code, vault, base = self._init_repos()
        _write(
            vault / "notes" / "dup-note.md",
            _note_md(
                "memory://notes/dup-note",
                "Sandbox runner uses temporary docker flag",
                "Sandbox runner uses temporary docker flag with read only root filesystem and zero sockets.",
                code_refs=("scripts/live.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 11}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "FAILED")
        self.assertTrue(any("duplicate_unmerged" in p for p in res["problems"]), res["problems"])

        # 2. Moderate overlap (0.65..0.79) -> advisory warning, VERIFIED
        code, vault, base = self._init_repos()
        _write(
            vault / "notes" / "overlap-note.md",
            _note_md(
                "memory://notes/overlap-note",
                "Podman sandbox networking egress rules",
                "Sandbox runner uses temporary docker flag with read only root filesystem and squid proxy sidecar allowlist configuration.",
                code_refs=("scripts/live.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 11}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "VERIFIED", res)
        self.assertTrue(any("possible_duplicate" in w for w in res["warnings"]), res["warnings"])

        # 3. Explicit supersedes + old note transitioned to status: superseded -> VERIFIED
        code, vault, base = self._init_repos()
        _write(
            vault / "notes" / "new-cell.md",
            _note_md(
                "memory://notes/new-cell",
                "Sandbox runner uses rootless podman",
                "Sandbox runner uses temporary docker flag with read only root filesystem and zero sockets.",
                supersedes=("memory://notes/old-cell",),
                code_refs=("scripts/live.py",),
            ),
        )
        _write(
            vault / "notes" / "old-cell.md",
            _note_md(
                "memory://notes/old-cell",
                "Sandbox runner uses temporary docker flag",
                "Sandbox runner uses temporary docker flag with read only root filesystem and zero sockets.",
                status="superseded",
                superseded_by="memory://notes/new-cell",
                code_refs=("scripts/live.py",),
            ),
        )
        _write(vault / ".curator" / "watermark.json", json.dumps({"last_seq_id": 11}) + "\n")
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "VERIFIED", res)

    def test_md8_watermark_noop_and_bus_worker_mode(self) -> None:
        # 1. 0-diff idempotency -> NOOP
        code, vault, base = self._init_repos()
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "NOOP", res)

        # 2. Stagnant watermark with changed notes -> FAILED
        _write(
            vault / "notes" / "wm-test.md",
            _note_md("memory://notes/wm-test", "Watermark check", "Distinct text about caching.", code_refs=("scripts/live.py",)),
        )
        self._commit_vault(vault)
        res = self._verify(vault, code, base)
        self.assertEqual(res["status"], "FAILED")
        self.assertTrue(any("watermark_not_monotonic" in p for p in res["problems"]), res["problems"])

        # 3. Real bus worker mode (VERIFIED -> human.approver; FAILED -> bounce to curator)
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()
            (ws / "agents" / "memory-verifier").mkdir(parents=True)
            (ws / "agents" / "memory-verifier" / "agent.toml").write_text(
                (REPO / "agents" / "memory-verifier" / "agent.toml").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (ws / "agents" / "memory-verifier" / "PLAYBOOK.md").write_text(
                (REPO / "agents" / "memory-verifier" / "PLAYBOOK.md").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (ws / "CONSTITUTION.md").write_text("ok\n", encoding="utf-8")
            wt_dir = ws / "agents" / "var" / "worktrees" / "memory-curator" / "env_ok"
            wt_dir.parent.mkdir(parents=True, exist_ok=True)
            code2, vault2, _ = self._init_repos()
            _git(vault2, "clone", "-q", str(vault2), str(wt_dir))
            _git(wt_dir, "checkout", "-q", "root")
            _git(wt_dir, "checkout", "-q", "-b", "mesh/memory-curator/env_ok")
            _write(
                wt_dir / "notes" / "bus-note.md",
                _note_md("memory://notes/bus-note", "Bus worker note", "Fresh orthogonal content.", code_refs=("scripts/live.py",)),
            )
            _write(wt_dir / ".curator" / "watermark.json", json.dumps({"last_seq_id": 15}) + "\n")
            self._commit_vault(wt_dir)

            bus_db = ws / "var" / "bus.sqlite"
            bus_db.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps({
                "worktree": "agents/var/worktrees/memory-curator/env_ok",
                "branch": "mesh/memory-curator/env_ok",
                "commit": _git(wt_dir, "rev-parse", "--short", "HEAD").stdout.strip(),
            })
            subprocess.run(
                [str(BUS), "--db", str(bus_db), "publish", "--from", "cell:workstation/memory-curator", "--to", "role:mesh.memory.verifier", "--kind", "task", "--summary", payload],
                check=True, capture_output=True, text=True,
            )
            proc = subprocess.run(
                [sys.executable, str(VERIFIER), "--root", str(ws), "--code-repo", str(code2), "--bus-db", str(bus_db), "--harness-bin", str(HARNESS), "--memory-bin", str(MEMORY)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["status"], "VERIFIED", out)


if __name__ == "__main__":
    unittest.main()
