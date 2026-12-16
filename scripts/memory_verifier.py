#!/usr/bin/env python3
"""0-token deterministic anti-pollution verifier for memory-curator (Stage 2C, MD-I5).

Supports standalone `--verify-worktree <path>` mode and bus worker mode claiming
`role:mesh.memory.verifier`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from memory_verifier_checks import verify_vault_worktree

AGENT = "memory-verifier"


def sh(cmd: list[str], *, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


class Harness:
    def __init__(self, args: argparse.Namespace) -> None:
        self.base = [args.harness_bin, "--workspace-root", str(args.root), "--bus-db", str(args.bus_db)]

    def run(self, *sub: str) -> subprocess.CompletedProcess[str]:
        return sh([*self.base, *sub])

    def json(self, *sub: str) -> dict[str, Any]:
        proc = self.run(*sub)
        if proc.returncode != 0:
            raise RuntimeError(f"agent-harness {sub[0]} failed: {proc.stderr.strip()[-300:]}")
        return json.loads(proc.stdout)


def _format_verified_summary(label: str, result: dict[str, Any]) -> str:
    n_notes = len(result["changed_notes"])
    n_warn = len(result["warnings"])
    n_stale = len(result["staleness_candidates"])
    wm = result["watermark"]
    parts = [f"VERIFIED {label}; notes={n_notes} warnings={n_warn} stale={n_stale} wm={wm['base_seq_id']}->{wm['head_seq_id']}"]
    if result["warnings"]:
        parts.append("warnings: " + "; ".join(result["warnings"][:5]))
    if result["staleness_candidates"]:
        parts.append("staleness: " + "; ".join(result["staleness_candidates"][:5]))
    return " | ".join(parts)[:3500]


def verify_claimed(args: argparse.Namespace, hx: Harness, claimed: dict[str, Any]) -> dict[str, Any]:
    root: Path = args.root
    try:
        meta = json.loads(claimed["envelope"]["payload_summary"])
        rel, branch, commit = meta["worktree"], meta["branch"], meta["commit"]
    except (json.JSONDecodeError, KeyError, TypeError):
        hx.run("fail-claim", AGENT, "--no-requeue", "--reason", "malformed_task", "--json")
        return {"status": "REJECTED", "reason": "malformed_task"}
    wt = (root / rel).resolve(strict=False)
    allowed = (root / "agents" / "var" / "worktrees").resolve(strict=False)
    if not wt.is_relative_to(allowed) or not wt.is_dir():
        hx.run("fail-claim", AGENT, "--no-requeue", "--reason", "path_escape", "--json")
        return {"status": "REJECTED", "reason": "path_escape"}
    code_repo = (args.code_repo or root).resolve()
    result = verify_vault_worktree(
        wt,
        code_repo=code_repo,
        base_rev=args.base,
        max_notes_per_batch=args.max_notes_per_batch,
        memory_bin=args.memory_bin,
    )
    label = f"{branch}@{commit} ({rel})"
    if result["status"] == "VERIFIED":
        summary = _format_verified_summary(label, result)
        emitted = hx.json("emit", AGENT, "--to", "role:human.approver", "--kind", "approval_req", "--summary", summary, "--json")
        return {**result, "envelope": emitted["envelope"]["id"]}
    if result["status"] == "NOOP":
        emitted = hx.json("emit", AGENT, "--to", "topic:mesh.memory.verify", "--kind", "event", "--summary", f"NOOP {label}", "--json")
        return {**result, "envelope": emitted["envelope"]["id"]}
    summary = json.dumps({"verdict": "FAILED", "target": label, "problems": result["problems"][:10]})[:3500]
    bounced = hx.run("emit", AGENT, "--to", "role:mesh.memory.curator", "--kind", "task", "--summary", summary, "--json")
    if bounced.returncode != 0:
        hx.run("fail-claim", AGENT, "--no-requeue", "--reason", "verification_failed_unroutable", "--json")
        return {**result, "status": "FAILED_DEAD_LETTER"}
    return {**result, "envelope": json.loads(bounced.stdout)["envelope"]["id"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="0-token anti-pollution verifier for memory-curator.")
    parser.add_argument("--verify-worktree", type=Path, default=None, help="Verify a vault worktree directly without bus.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--code-repo", type=Path, default=None)
    parser.add_argument("--base", default=None)
    parser.add_argument("--max-notes-per-batch", type=int, default=5)
    parser.add_argument("--memory-bin", type=Path, default=ROOT / "agent-memory" / "bin" / "agent-memory")
    parser.add_argument("--bus-db", type=Path, default=None)
    parser.add_argument("--harness-bin", default=str(ROOT / "agent-harness" / "bin" / "agent-harness"))
    parser.add_argument("--json", action="store_true", default=False)
    args = parser.parse_args(argv)
    args.root = args.root.resolve()

    if args.verify_worktree is not None:
        wt = args.verify_worktree.resolve()
        code_repo = (args.code_repo or args.root).resolve()
        result = verify_vault_worktree(
            wt,
            code_repo=code_repo,
            base_rev=args.base,
            max_notes_per_batch=args.max_notes_per_batch,
            memory_bin=args.memory_bin,
        )
        print(json.dumps(result, indent=2 if args.json else None))
        return 0 if result["status"] in {"VERIFIED", "NOOP"} else 2

    args.bus_db = (args.bus_db or args.root / "var" / "bus.sqlite").resolve()
    args.bus_db.parent.mkdir(parents=True, exist_ok=True)
    hx = Harness(args)
    try:
        claimed = hx.json("claim", AGENT, "--json")["claimed"]
        if claimed is None:
            print(json.dumps({"status": "NO_WORK"}))
            return 0
        try:
            result = verify_claimed(args, hx, claimed)
        except Exception as exc:  # fail closed: release the claim, then report
            hx.run("fail-claim", AGENT, "--reason", str(exc)[:180], "--json")
            raise
    except (RuntimeError, OSError, KeyError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)[:300]}))
        return 2
    print(json.dumps(result))
    return 0 if result["status"] in {"VERIFIED", "NOOP", "FAILED"} else 2


if __name__ == "__main__":
    sys.exit(main())
