#!/usr/bin/env python3
"""0-token independent verifier for executor work (Stage 1.5, Constitution Art. II).

Claims one `role:mesh.dev.verifier` task whose summary is JSON
{"worktree", "branch", "commit"}, then re-checks the worktree without trusting the writer.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AGENT = "dev-verifier"
PROTECTED = ("CONSTITUTION.md", "scripts/check_invariants.py")


def sh(cmd: list[str], *, cwd: Path | None = None, timeout: int = 300, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False, env=env)


def git(wt: Path, *a: str) -> subprocess.CompletedProcess[str]:
    return sh(["git", "-C", str(wt), "-c", "core.fsmonitor=false", *a])


def fork_point(wt: Path) -> str:
    base = git(wt, "merge-base", "root", "HEAD")
    return base.stdout.strip() if base.returncode == 0 and base.stdout.strip() else "HEAD~1"


def invariants_table(text: str) -> Any:
    try:
        return tomllib.loads(text).get("tool", {}).get("invariants", {})
    except tomllib.TOMLDecodeError:
        return None


def protected_violations(wt: Path, base: str) -> list[str]:
    diff = git(wt, "diff", "--name-only", f"{base}..HEAD")
    changed = [ln for ln in diff.stdout.splitlines() if ln.strip()]
    if diff.returncode != 0 or not changed:
        return ["no changes between the fork point and HEAD"]
    found = [f"protected file modified: {p}" for p in PROTECTED if p in changed]
    if "pyproject.toml" in changed:
        old = git(wt, "show", f"{base}:pyproject.toml")
        before = invariants_table(old.stdout) if old.returncode == 0 else {}
        after = invariants_table((wt / "pyproject.toml").read_text(encoding="utf-8"))
        if before != after:
            found.append("[tool.invariants] in pyproject.toml was modified")
    return found


def invariant_gate(wt: Path, root: Path) -> tuple[list[str], str]:
    env = dict(os.environ)
    for env_key, rel in (
        ("AGENT_BUS_BIN", ("agent-bus", "bin", "agent-bus")),
        ("AGENT_MEMORY_BIN", ("agent-memory", "bin", "agent-memory")),
        ("AGENT_SANDBOX_BIN", ("agent-sandbox", "bin", "agent-sandbox")),
    ):
        sibling_bin = root.joinpath(*rel)
        if sibling_bin.is_file():
            env.setdefault(env_key, str(sibling_bin))
    proc = sh([sys.executable, str(wt / "scripts" / "check_invariants.py"), "--root", str(wt), "--json"], timeout=1800, env=env)
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return [f"check_invariants produced no JSON (exit {proc.returncode})"], ""
    counts = ", ".join(f"{s['name']} {s['passed']}p/{s['failed']}f/{s['skipped']}s" for s in report["suites"])
    return ([] if report["ok"] and proc.returncode == 0 else [f"invariant: {e}" for e in report["errors"][:10]]), counts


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


def verify(args: argparse.Namespace, hx: Harness, claimed: dict[str, Any]) -> dict[str, Any]:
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
    problems = protected_violations(wt, fork_point(wt))
    gate, counts = invariant_gate(wt, root)
    problems += gate
    label = f"{branch}@{commit} ({rel})"
    if not problems:
        summary = f"VERIFIED {label}; invariants ok; {counts}"
        emitted = hx.json("emit", AGENT, "--to", "role:human.approver", "--kind", "approval_req", "--summary", summary, "--json")
        return {"status": "VERIFIED", "envelope": emitted["envelope"]["id"]}
    from_actor = str(claimed["envelope"].get("from_actor", ""))
    if from_actor.endswith("/dev-executor-memory"):
        bounce_to = "role:mesh.dev.executor.memory"
    elif from_actor.endswith("/dev-executor-sandbox"):
        bounce_to = "role:mesh.dev.executor.sandbox"
    else:
        bounce_to = "role:mesh.dev.executor"
    summary = json.dumps({"verdict": "FAILED", "target": label, "problems": problems[:10]})[:3500]
    bounced = hx.run("emit", AGENT, "--to", bounce_to, "--kind", "task", "--summary", summary, "--json")
    if bounced.returncode != 0:
        hx.run("fail-claim", AGENT, "--no-requeue", "--reason", "verification_failed_unroutable", "--json")
        return {"status": "FAILED_DEAD_LETTER", "problems": problems}
    return {"status": "FAILED", "problems": problems, "envelope": json.loads(bounced.stdout)["envelope"]["id"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent verifier for executor work.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--bus-db", type=Path, default=None)
    parser.add_argument("--harness-bin", default=str(ROOT / "agent-harness" / "bin" / "agent-harness"))
    args = parser.parse_args(argv)
    args.root = args.root.resolve()
    args.bus_db = (args.bus_db or args.root / "var" / "bus.sqlite").resolve()
    args.bus_db.parent.mkdir(parents=True, exist_ok=True)
    hx = Harness(args)
    try:
        claimed = hx.json("claim", AGENT, "--json")["claimed"]
        if claimed is None:
            print(json.dumps({"status": "NO_WORK"}))
            return 0
        try:
            result = verify(args, hx, claimed)
        except Exception as exc:  # fail closed: release the claim, then report
            hx.run("fail-claim", AGENT, "--reason", str(exc)[:180], "--json")
            raise
    except (RuntimeError, OSError, KeyError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)[:300]}))
        return 2
    print(json.dumps(result))
    return 0 if result["status"] in {"VERIFIED", "FAILED"} else 2


if __name__ == "__main__":
    sys.exit(main())
