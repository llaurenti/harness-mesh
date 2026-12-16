#!/usr/bin/env python3
"""Opt-in Layer 3 two-stage multi-trial counterfactual benchmark (Stage 2C, MD-I8, B1).

Never executed inside check_invariants.py. Automated `tick` dreaming stays disabled
until Stage A and Stage B pass the empirical promotion bar.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VALID_CATEGORIES = frozenset({"past_bounce", "regime_change"})
VALID_ARMS = frozenset({"cold", "raw", "dreamed"})


def load_manifest(path: Path) -> dict[str, Any]:
    """Load and validate a frozen counterfactual benchmark manifest."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list) or not data["tasks"]:
        raise ValueError("Manifest must be a JSON object with a non-empty 'tasks' list.")
    seen_ids: set[str] = set()
    tasks: list[dict[str, Any]] = []
    for idx, raw in enumerate(data["tasks"]):
        if not isinstance(raw, dict):
            raise ValueError(f"Task #{idx} must be a JSON object.")
        tid = str(raw.get("id") or "").strip()
        if not tid or tid in seen_ids:
            raise ValueError(f"Task #{idx} has empty or duplicate id {tid!r}.")
        seen_ids.add(tid)
        cat = str(raw.get("category") or "").strip()
        if cat not in VALID_CATEGORIES:
            raise ValueError(f"Task {tid!r} category {cat!r} must be one of {sorted(VALID_CATEGORIES)}.")
        for req in ("repo", "base_commit", "executor", "summary"):
            if not str(raw.get(req) or "").strip():
                raise ValueError(f"Task {tid!r} missing required non-empty field {req!r}.")
        tasks.append(dict(raw))
    return {**data, "tasks": tasks}


def plan_trials(
    manifest: dict[str, Any],
    *,
    stage: str,
    trials: int,
    include_stage_a_arms: bool = True,
) -> list[dict[str, Any]]:
    """Expand manifest tasks into deterministic (task_id, arm, trial_idx) runs."""
    if stage not in {"A", "B"}:
        raise ValueError(f"stage must be 'A' or 'B', got {stage!r}.")
    if trials < 1:
        raise ValueError("trials must be >= 1.")
    if stage == "A":
        arms = ("cold", "dreamed")
    elif include_stage_a_arms:
        arms = ("cold", "raw", "dreamed")
    else:
        arms = ("raw",)
    plan: list[dict[str, Any]] = []
    for task in manifest["tasks"]:
        for arm in arms:
            for trial_idx in range(1, trials + 1):
                plan.append(
                    {
                        "task_id": task["id"],
                        "category": task["category"],
                        "arm": arm,
                        "trial": trial_idx,
                        "executor": task["executor"],
                    }
                )
    return plan


def _sh(cmd: list[str], *, cwd: Path | None = None, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


def _prepare_arm_vault(task: dict[str, Any], arm: str, root: Path, vault_dir: Path, index_path: Path) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    if arm == "cold":
        return
    src_key = "raw_vault" if arm == "raw" else "dreamed_vault"
    raw_src = str(task.get(src_key) or "").strip()
    if not raw_src:
        return
    src_path = Path(raw_src) if Path(raw_src).is_absolute() else (root / raw_src)
    if src_path.is_dir():
        shutil.copytree(src_path, vault_dir, dirs_exist_ok=True)
        mem_bin = root / "agent-memory" / "bin" / "agent-memory"
        _sh([
            str(mem_bin), "--vault", str(vault_dir), "--index", str(index_path),
            "--read-scope", "memory://*", "--write-scope", "memory://*", "reindex", "--json",
        ])


def run_trial(
    task: dict[str, Any],
    *,
    arm: str,
    trial_idx: int,
    root: Path,
    timeout: str = "12m",
    model: str | None = None,
) -> dict[str, Any]:
    """Execute one isolated counterfactual trial using mesh_runner.py + dev_verifier.py."""
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / "ws"
        ws.mkdir()
        shutil.copytree(root / "agents", ws / "agents", ignore=shutil.ignore_patterns("var"))
        shutil.copy(root / "CONSTITUTION.md", ws / "CONSTITUTION.md")
        shutil.copytree(root / "scripts", ws / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        repo_name = str(task["repo"])
        repo_dst = ws / repo_name
        _sh(["git", "clone", "-q", str(root / repo_name), str(repo_dst)])
        _sh(["git", "-C", str(repo_dst), "checkout", "-q", str(task["base_commit"])])
        for bin_rel in ("agent-bus", "agent-harness", "agent-memory", "agent-sandbox"):
            src_dir = root / bin_rel
            if src_dir.is_dir() and bin_rel != repo_name:
                (ws / bin_rel).symlink_to(src_dir)

        vault_dir = ws / "var" / "vault"
        index_path = ws / "var" / "index.sqlite"
        _prepare_arm_vault(task, arm, root, vault_dir, index_path)
        bus_db = ws / "var" / "bus.sqlite"
        bus_bin = root / "agent-bus" / "bin" / "agent-bus"
        pub = _sh([
            str(bus_bin), "--db", str(bus_db), "publish",
            "--from", "human:operator", "--to", f"role:mesh.dev.{task['executor'].removeprefix('dev-')}",
            "--kind", "task", "--summary", str(task["summary"]), "--json",
        ])
        if pub.returncode != 0:
            raise RuntimeError(f"publish failed: {pub.stderr.strip()[:200]}")
        trace_id = json.loads(pub.stdout)["envelope"]["trace_id"]

        runner_cmd = [
            sys.executable, str(root / "scripts" / "mesh_runner.py"),
            str(task["executor"]), "--root", str(ws), "--bus-db", str(bus_db), "--timeout", timeout,
        ]
        if model:
            runner_cmd.extend(["--model", model])
        run_proc = _sh(runner_cmd, cwd=ws, timeout=960)
        ver_proc = _sh([sys.executable, str(root / "scripts" / "dev_verifier.py"), "--root", str(ws), "--bus-db", str(bus_db)], cwd=ws)
        passed = False
        if run_proc.returncode == 0 and ver_proc.returncode == 0:
            try:
                passed = json.loads(ver_proc.stdout).get("status") == "VERIFIED"
            except json.JSONDecodeError:
                passed = False

        trace_proc = _sh([str(bus_bin), "--db", str(bus_db), "trace", trace_id, "--json"])
        trace_data = json.loads(trace_proc.stdout) if trace_proc.returncode == 0 else {}
        return {
            "task_id": task["id"],
            "category": task["category"],
            "arm": arm,
            "trial": trial_idx,
            "trace_id": trace_id,
            "first_attempt_pass": passed,
            "attempt_count": 1 if passed else 2,
            "tokens_in": int(trace_data.get("total_tokens_in") or 0),
            "tokens_out": int(trace_data.get("total_tokens_out") or 0),
            "tokens_thinking": int(trace_data.get("total_tokens_thinking") or 0),
            "tokens_cache_read": int(trace_data.get("total_tokens_cache_read") or 0),
            "duration_ms": int(trace_data.get("total_duration_ms") or 0),
        }


def _arm_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    if not records:
        return {"trials": 0, "pass_rate": 0.0, "mean_net_tokens": 0.0, "mean_duration_ms": 0.0, "by_task": {}}
    n = len(records)
    pass_rate = sum(1 for r in records if r.get("first_attempt_pass")) / n
    mean_tokens = sum(int(r.get("tokens_in") or 0) + int(r.get("tokens_out") or 0) for r in records) / n
    mean_dur = sum(int(r.get("duration_ms") or 0) for r in records) / n
    by_task_raw: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        by_task_raw.setdefault(str(rec["task_id"]), []).append(rec)
    by_task = {
        tid: round(sum(1 for r in rs if r.get("first_attempt_pass")) / len(rs), 4)
        for tid, rs in by_task_raw.items()
    }
    return {
        "trials": n,
        "pass_rate": round(pass_rate, 4),
        "mean_net_tokens": round(mean_tokens, 2),
        "mean_duration_ms": round(mean_dur, 2),
        "by_task": by_task,
    }


def _pct_reduction(baseline: float, candidate: float) -> float:
    if baseline <= 0.0:
        return 0.0
    return round(((baseline - candidate) / baseline) * 100.0, 2)


def evaluate_benchmark(
    manifest: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    stage: str,
) -> dict[str, Any]:
    """Apply MD-I8 promotion and Art. V kill criteria over multi-trial arm means."""
    by_arm: dict[str, list[dict[str, Any]]] = {arm: [] for arm in VALID_ARMS}
    for rec in records:
        arm = str(rec.get("arm") or "")
        if arm in by_arm:
            by_arm[arm].append(rec)

    arm_stats = {arm: _arm_summary(rows) for arm, rows in by_arm.items() if rows}
    cold = arm_stats.get("cold")
    dreamed = arm_stats.get("dreamed")
    raw = arm_stats.get("raw")
    reasons: list[str] = []
    regressions: list[str] = []

    if cold is None or dreamed is None:
        reasons.append("Missing required 'cold' or 'dreamed' arm records.")
    if stage == "B" and raw is None:
        reasons.append("Stage B requires 'raw' arm records.")

    regime_ids = [t["id"] for t in manifest["tasks"] if t["category"] == "regime_change"]
    if cold and dreamed:
        for tid in regime_ids:
            c_rate = cold["by_task"].get(tid, 0.0)
            d_rate = dreamed["by_task"].get(tid, 0.0)
            if d_rate < c_rate:
                regressions.append(f"regime_change regression vs cold on {tid}: dreamed={d_rate} < cold={c_rate}")
            if stage == "B" and raw is not None:
                r_rate = raw["by_task"].get(tid, 0.0)
                if d_rate < r_rate:
                    regressions.append(f"regime_change regression vs raw on {tid}: dreamed={d_rate} < raw={r_rate}")
        reasons.extend(regressions)

        tok_red_cold = _pct_reduction(cold["mean_net_tokens"], dreamed["mean_net_tokens"])
        dur_red_cold = _pct_reduction(cold["mean_duration_ms"], dreamed["mean_duration_ms"])
        beats_cold = dreamed["pass_rate"] > cold["pass_rate"] or (
            dreamed["pass_rate"] >= cold["pass_rate"] and (tok_red_cold >= 10.0 or dur_red_cold >= 10.0)
        )
        if not beats_cold:
            reasons.append(
                f"dreamed did not clear bar vs cold (pass {dreamed['pass_rate']} vs {cold['pass_rate']}, "
                f"tok_red={tok_red_cold}%, dur_red={dur_red_cold}%)"
            )
    else:
        tok_red_cold = 0.0
        dur_red_cold = 0.0

    tok_red_raw = 0.0
    dur_red_raw = 0.0
    if stage == "B" and dreamed and raw:
        tok_red_raw = _pct_reduction(raw["mean_net_tokens"], dreamed["mean_net_tokens"])
        dur_red_raw = _pct_reduction(raw["mean_duration_ms"], dreamed["mean_duration_ms"])
        beats_raw = dreamed["pass_rate"] >= raw["pass_rate"] and (
            dreamed["pass_rate"] > raw["pass_rate"] or tok_red_raw >= 10.0 or dur_red_raw >= 10.0
        )
        if not beats_raw:
            reasons.append(
                f"dreamed did not clear bar vs raw (pass {dreamed['pass_rate']} vs {raw['pass_rate']}, "
                f"tok_red={tok_red_raw}%, dur_red={dur_red_raw}%)"
            )

    passed = len(reasons) == 0
    if not passed:
        decision = "KILL_KEEP_TICK_DISABLED"
        promoted = False
    elif stage == "A":
        decision = "PROCEED_TO_STAGE_B"
        promoted = False
    else:
        decision = "PROMOTE_TICK_DREAMING"
        promoted = True

    return {
        "stage": stage,
        "passed": passed,
        "decision": decision,
        "tick_dreaming_promoted": promoted,
        "regime_change_regressions": regressions,
        "reasons": reasons,
        "comparisons": {
            "vs_cold": {"token_reduction_pct": tok_red_cold, "duration_reduction_pct": dur_red_cold},
            "vs_raw": {"token_reduction_pct": tok_red_raw, "duration_reduction_pct": dur_red_raw} if stage == "B" else None,
        },
        "arms": arm_stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Opt-in Layer 3 two-stage counterfactual benchmark.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--stage", choices=("A", "B"), required=True)
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--stage-a-results", type=Path, default=None)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--timeout", default="12m")
    parser.add_argument("--model", default=None)
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--json", action="store_true", default=False)
    args = parser.parse_args(argv)

    manifest = load_manifest(args.manifest.resolve())
    prior_records: list[dict[str, Any]] = []
    if args.stage_a_results is not None:
        loaded = json.loads(args.stage_a_results.resolve().read_text(encoding="utf-8"))
        prior_records = list(loaded.get("trials") or [])

    planned = plan_trials(
        manifest,
        stage=args.stage,
        trials=args.trials,
        include_stage_a_arms=(args.stage == "A" or args.stage_a_results is None),
    )
    if args.dry_run:
        out = {"dry_run": True, "stage": args.stage, "trials": args.trials, "planned_count": len(planned), "planned": planned}
        print(json.dumps(out, indent=2 if args.json else None))
        return 0

    task_map = {t["id"]: t for t in manifest["tasks"]}
    records = list(prior_records)
    for item in planned:
        records.append(
            run_trial(
                task_map[item["task_id"]],
                arm=item["arm"],
                trial_idx=item["trial"],
                root=args.root.resolve(),
                timeout=args.timeout,
                model=args.model,
            )
        )

    evaluation = evaluate_benchmark(manifest, records, stage=args.stage)
    payload = {**evaluation, "trials": records}
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(evaluation, indent=2 if args.json else None))
    return 0 if evaluation["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
