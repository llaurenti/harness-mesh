#!/usr/bin/env python3
"""Outer runner for LLM dev cells (Stage 1.5, option 2B).

claim -> heartbeat -> headless `agy -p` -> (host-side commit) -> emit, or fail-claim on
any error. The model never touches the bus, leases, or .git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_URI = "file://var/artifacts/"
READ_ONLY_CMDS = ["command(git status)", "command(git diff)", "command(git log)", "command(rg)", "command(grep)"]
ROLES: dict[str, dict[str, Any]] = {
    "dev-planner": {"mode": "plan", "sandbox": False, "to": "role:mesh.dev.critic", "kind": "task", "read_only": True, "allow": READ_ONLY_CMDS},
    "dev-critic": {"mode": "plan", "sandbox": False, "to": "role:human.approver", "kind": "approval_req", "read_only": True, "allow": READ_ONLY_CMDS},
    "dev-executor": {"mode": "accept-edits", "sandbox": True, "to": "role:mesh.dev.verifier", "kind": "task", "read_only": False, "allow": ["command(python3)", *READ_ONLY_CMDS]},
    "dev-executor-memory": {"mode": "accept-edits", "sandbox": True, "to": "role:mesh.dev.verifier", "kind": "task", "read_only": False, "allow": ["command(python3)", *READ_ONLY_CMDS]},
    "dev-executor-sandbox": {"mode": "accept-edits", "sandbox": True, "to": "role:mesh.dev.verifier", "kind": "task", "read_only": False, "allow": ["command(python3)", *READ_ONLY_CMDS]},
    "memory-curator": {"mode": "accept-edits", "sandbox": True, "to": "role:mesh.memory.verifier", "kind": "task", "read_only": False, "allow": ["command(python3)", *READ_ONLY_CMDS]},
}


def sh(cmd: list[str], *, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


def parse_duration_seconds(raw: str) -> int:
    units = {"s": 1, "m": 60, "h": 3600}
    if len(raw) < 2 or raw[-1] not in units or not raw[:-1].isdigit():
        raise ValueError(f"invalid duration {raw!r}; use e.g. 90s, 10m, 1h")
    return int(raw[:-1]) * units[raw[-1]]


def check_agy_preflight(agy_bin: str, model: str, min_quota: float) -> None:
    proc = sh([agy_bin, "usage", "--json"], timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"agy usage preflight failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[-200:]}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"cannot parse agy usage output: {type(exc).__name__}") from exc
    if payload.get("status") != "SUCCESS":
        raise RuntimeError(f"agy usage status={payload.get('status')!r}")
    try:
        groups = payload["command"]["data"]["groups"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"cannot parse agy usage output: {type(exc).__name__}") from exc
    wanted = "Claude and GPT models" if model.lower().startswith("claude-") else "Gemini Models"
    group = next((g for g in groups if g.get("name") == wanted), None)
    if group is None or not group.get("buckets"):
        raise RuntimeError(f"quota group {wanted!r} not found in agy usage")
    for bucket in group["buckets"]:
        fraction = bucket.get("remaining_fraction")
        if not isinstance(fraction, (int, float)) or fraction < min_quota:
            raise RuntimeError(f"quota bucket {bucket.get('id')!r} below {min_quota:.2f} (remaining {fraction})")


def verify_artifact_uris(root: Path, context_uris: list[dict[str, str]]) -> None:
    base = (root / "var" / "artifacts").resolve()
    for item in context_uris:
        uri = item.get("uri", "")
        if not uri.startswith(ARTIFACT_URI):
            continue
        path = (root / uri.removeprefix("file://")).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise RuntimeError(f"artifact outside var/artifacts or missing: {uri}")
        digest = item.get("sha256", "").lower()
        if digest and not hashlib.sha256(path.read_bytes()).hexdigest().startswith(digest):
            raise RuntimeError(f"artifact hash mismatch: {uri}")


def tree_snapshot(cwd: Path) -> str:
    status = sh(["git", "-C", str(cwd), "status", "--porcelain"])
    diff = sh(["git", "-C", str(cwd), "diff", "HEAD"])
    if status.returncode != 0 or diff.returncode != 0:
        raise RuntimeError("cannot snapshot git tree for read-only enforcement")
    return status.stdout + hashlib.sha256(diff.stdout.encode()).hexdigest()


def parse_agy_result(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    if proc.returncode != 0:
        raise RuntimeError(f"agy exited {proc.returncode}: {proc.stderr.strip()[-200:]}")
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("agy produced invalid JSON") from exc
    denied = out.get("denied_actions") or []
    if denied:
        raise RuntimeError(f"agy denied actions: {[d.get('action') or d for d in denied]}")
    if out.get("status") != "SUCCESS" or out.get("finished_reason") or out.get("error"):
        raise RuntimeError(f"agy turn not successful: status={out.get('status')} reason={out.get('finished_reason')}")
    return out


def commit_worktree(wt: Path, message: str) -> str:
    safe = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
    if not sh(["git", "-C", str(wt), "config", "user.email"]).stdout.strip():
        safe += ["-c", "user.name=mesh-runner", "-c", "user.email=mesh-runner@example.invalid"]
    sh(["git", "-C", str(wt), "add", "-A"])
    done = sh(["git", "-C", str(wt), *safe, "commit", "-q", "--no-verify", "-m", message])
    if done.returncode != 0:
        raise RuntimeError(f"git commit failed: {done.stderr.strip()[-200:]}")
    return sh(["git", "-C", str(wt), "rev-parse", "--short", "HEAD"]).stdout.strip()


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


def extract_thinking_details(conversation_id: str, brain_root: Path | None = None) -> tuple[list[dict[str, Any]], int]:
    """Collect per-step thinking blocks from an agy conversation transcript."""
    if not conversation_id:
        return [], 0
    base = brain_root or Path(os.environ.get("AGY_BRAIN_DIR") or (Path.home() / ".gemini" / "antigravity-cli" / "brain"))
    transcript = base / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not transcript.is_file():
        return [], 0
    steps: list[dict[str, Any]] = []
    total_chars = 0
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("type") != "PLANNER_RESPONSE" or not row.get("thinking"):
            continue
        thinking_text = str(row["thinking"])
        total_chars += len(thinking_text)
        steps.append({
            "step_index": row.get("step_index"),
            "created_at": row.get("created_at", ""),
            "model": row.get("model", ""),
            "input_tokens": int(row.get("input_tokens") or 0),
            "output_tokens": int(row.get("output_tokens") or 0),
            "cache_read_tokens": int(row.get("cache_read_tokens") or 0),
            "tool_calls": [tc.get("name") for tc in (row.get("tool_calls") or []) if isinstance(tc, dict) and tc.get("name")],
            "thinking": thinking_text,
        })
    return steps, total_chars


def write_diagnostics(raw_path: Path, info: dict[str, Any], proc: subprocess.CompletedProcess[str]) -> None:
    try:
        parsed: Any = json.loads(proc.stdout)
    except json.JSONDecodeError:
        parsed = None
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(json.dumps({
        **info, "returncode": proc.returncode, "stderr": proc.stderr[-2000:],
        "stdout_json": parsed, "stdout_raw": None if parsed is not None else proc.stdout[:4000],
    }, indent=2), encoding="utf-8")


def run_agy(args: argparse.Namespace, hx: Harness, agent_id: str, claim_lease: int, cwd: Path, prompt: str, model: str, role: dict[str, Any], lost: threading.Event, raw_path: Path) -> tuple[dict[str, Any], int]:
    cmd = [args.agy_bin, "-p", prompt, "--model", model, "--mode", args.mode or role["mode"],
           "--output-format", "json", "--disable-slash-commands", "--print-timeout", args.timeout]
    if args.sandbox if args.sandbox is not None else role["sandbox"]:
        cmd.append("--sandbox")
    cmd += ["--settings", json.dumps({"permissions": {"allow": role["allow"]}})]
    env = dict(os.environ)
    sibling_bus = args.root / "agent-bus" / "bin" / "agent-bus"
    if sibling_bus.is_file():
        env.setdefault("AGENT_BUS_BIN", str(sibling_bus))
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stop = threading.Event()
    interval = args.heartbeat_seconds or max(5, claim_lease // 3)

    def beat() -> None:
        while not stop.wait(interval):
            if hx.run("turn-check", agent_id, "--json").returncode != 0:
                lost.set()
                proc.terminate()
                return

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        out, err = proc.communicate(timeout=parse_duration_seconds(args.timeout) + 60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RuntimeError("agy exceeded the outer timeout") from None
    finally:
        stop.set()
        thread.join(timeout=5)
    wall_ms = int(round((time.monotonic() - t0) * 1000))
    finished = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    write_diagnostics(raw_path, {"agent_id": agent_id, "model": model, "mode": cmd[cmd.index("--mode") + 1], "wall_ms": wall_ms}, finished)
    if lost.is_set():
        raise RuntimeError("fence or claim lost during the turn")
    return parse_agy_result(finished), wall_ms


def execute(args: argparse.Namespace, hx: Harness, agent_id: str, role: dict[str, Any], model: str, claimed: dict[str, Any], claim_lease: int, lost: threading.Event) -> dict[str, Any]:
    root: Path = args.root
    env, session = claimed["envelope"], claimed["session"]
    verify_artifact_uris(root, env["context_uris"])
    cwd = Path(session["worktree_path"]) if session["worktree_path"] else root
    before = tree_snapshot(cwd) if role["read_only"] else ""
    prompt = claimed["runtime_output"] or env["payload_summary"]
    raw_path = root / "var" / "artifacts" / f"{env['id']}-{agent_id}-raw.json"
    result, wall_ms = run_agy(args, hx, agent_id, claim_lease, cwd, prompt, model, role, lost, raw_path)
    usage = result.get("usage") or {}
    reported_dur = result.get("duration_seconds")
    duration_ms = int(round(float(reported_dur) * 1000)) if isinstance(reported_dur, (int, float)) and reported_dur > 0 else wall_ms
    thinking_tokens = int(usage.get("thinking_tokens") or 0)
    cache_read_tokens = int(usage.get("cache_read_tokens") or 0)
    conv_id = str(result.get("conversation_id") or "")
    steps, thinking_chars = extract_thinking_details(conv_id)
    thinking_uri = ""
    thinking_summary = ""
    if steps:
        t_name = f"{env['id']}-{agent_id}-thinking.json"
        t_path = root / "var" / "artifacts" / t_name
        t_path.parent.mkdir(parents=True, exist_ok=True)
        t_path.write_text(json.dumps({
            "conversation_id": conv_id, "agent_id": agent_id, "model": model,
            "duration_ms": duration_ms, "usage": usage,
            "thinking_steps_count": len(steps), "thinking_chars": thinking_chars, "steps": steps,
        }, indent=2), encoding="utf-8")
        t_sha = hashlib.sha256(t_path.read_bytes()).hexdigest()
        thinking_uri = f"{ARTIFACT_URI}{t_name}#sha256={t_sha}"
        first_line = next((ln.strip() for ln in steps[0]["thinking"].splitlines() if ln.strip()), "")[:240]
        thinking_summary = f"{len(steps)} thinking step(s) ({thinking_chars} chars, {thinking_tokens} tok): {first_line}"[:450]
    elif thinking_tokens > 0:
        thinking_summary = f"{thinking_tokens} thinking tokens (transcript unavailable)"

    diag = json.loads(raw_path.read_text(encoding="utf-8"))
    diag.update({
        "duration_ms": duration_ms, "thinking_tokens": thinking_tokens,
        "cache_read_tokens": cache_read_tokens, "thinking_steps_count": len(steps),
        "thinking_artifact": thinking_uri,
    })
    raw_path.write_text(json.dumps(diag, indent=2), encoding="utf-8")

    emit = ["--to", args.to or role["to"], "--kind", args.kind or role["kind"], "--cost-usd", "0.0",
            "--tokens-in", str(int(usage.get("input_tokens") or 0)),
            "--tokens-out", str(int(usage.get("output_tokens") or 0)),
            "--duration-ms", str(duration_ms), "--thinking-tokens", str(thinking_tokens),
            "--cache-read-tokens", str(cache_read_tokens), "--model", model, "--tool", "agy"]
    if thinking_summary:
        emit += ["--thinking-summary", thinking_summary]
    if thinking_uri:
        emit += ["--thinking-uri", thinking_uri]
    response = str(result.get("response") or "")
    if role["read_only"]:
        if tree_snapshot(cwd) != before:
            raise RuntimeError("read-only cell mutated the workspace")
        name = f"{env['id']}-{agent_id}.md"
        artifact = root / "var" / "artifacts" / name
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(response, encoding="utf-8")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        first = next((ln.strip() for ln in response.splitlines() if ln.strip()), "(empty)")[:300]
        emit += ["--summary", f"{agent_id} artifact {name}: {first}", "--uri", f"{ARTIFACT_URI}{name}#sha256={digest}"]
    else:
        if not sh(["git", "-C", str(cwd), "status", "--porcelain"]).stdout.strip():
            preview = " ".join(response.split())[:200]
            raise RuntimeError(f"executor produced no worktree changes; see {raw_path.relative_to(root).as_posix()}; response: {preview}")
        commit = commit_worktree(cwd, f"mesh({agent_id}): {env['id']}")
        rel = cwd.resolve().relative_to(root.resolve()).as_posix()
        note = {"worktree": rel, "branch": session["worktree_branch"], "commit": commit, "parent_env": env["id"], "note": response.strip()[:300]}
        emit += ["--summary", json.dumps(note)]
    return hx.json("emit", agent_id, *emit, "--json")


def run(args: argparse.Namespace) -> dict[str, Any]:
    args.root = args.root.resolve()
    args.bus_db = (args.bus_db or args.root / "var" / "bus.sqlite").resolve()
    args.bus_db.parent.mkdir(parents=True, exist_ok=True)
    agent_id = args.agent_id
    if agent_id not in ROLES:
        raise RuntimeError(f"unknown LLM cell {agent_id!r}; expected one of {sorted(ROLES)}")
    role, hx = ROLES[agent_id], Harness(args)
    spec = next((s for s in hx.json("list", "--json") if s["id"] == agent_id), None)
    if spec is None:
        raise RuntimeError(f"agent {agent_id!r} is not registered")
    model = args.model or spec["model_tier"]
    if not args.skip_preflight:
        check_agy_preflight(args.agy_bin, model, args.min_quota)
    claimed = hx.json("claim", agent_id, "--spawn", "--runtime", "prompt", "--force", "--json")["claimed"]
    if claimed is None:
        return {"status": "NO_WORK", "agent_id": agent_id}
    lost = threading.Event()
    try:
        emitted = execute(args, hx, agent_id, role, model, claimed, spec["bus_claim_lease_seconds"], lost)
    except Exception as exc:  # fail closed: release the claim and leases, then report
        if not lost.is_set():
            cleanup = [] if role["read_only"] else ["--remove-worktree"]
            hx.run("fail-claim", agent_id, "--reason", str(exc)[:180], *cleanup, "--json")
        raise
    return {"status": "OK", "agent_id": agent_id, "envelope": emitted["envelope"]["id"], "to": emitted["envelope"]["to"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one LLM dev cell turn headlessly.")
    parser.add_argument("agent_id")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--bus-db", type=Path, default=None)
    parser.add_argument("--harness-bin", default=str(ROOT / "agent-harness" / "bin" / "agent-harness"))
    parser.add_argument("--agy-bin", default="agy")
    parser.add_argument("--model", default=None)
    parser.add_argument("--mode", choices=("plan", "accept-edits", "auto"), default=None)
    parser.add_argument("--to", default=None)
    parser.add_argument("--kind", default=None)
    parser.add_argument("--sandbox", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--timeout", default="10m")
    parser.add_argument("--heartbeat-seconds", type=int, default=0)
    parser.add_argument("--min-quota", type=float, default=0.15)
    parser.add_argument("--skip-preflight", action="store_true")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(run(args)))
        return 0
    except (RuntimeError, ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "ERROR", "agent_id": args.agent_id, "error": str(exc)[:300]}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
