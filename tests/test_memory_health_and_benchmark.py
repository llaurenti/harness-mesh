"""Deterministic tests for scripts/memory_health.py (MD-10) and scripts/memory_benchmark.py (B1)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUS = REPO / "agent-bus" / "bin" / "agent-bus"
MEMORY = REPO / "agent-memory" / "bin" / "agent-memory"
HEALTH = REPO / "scripts" / "memory_health.py"
BENCHMARK = REPO / "scripts" / "memory_benchmark.py"

if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from memory_benchmark import evaluate_benchmark, load_manifest


def _mem(vault: Path, index: Path, usage: Path, *args: str) -> dict:
    proc = subprocess.run(
        [
            str(MEMORY), "--vault", str(vault), "--index", str(index), "--usage-log", str(usage),
            "--read-scope", "memory://*", "--write-scope", "memory://*", "--json", *args,
        ],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout)


def _bus(bus_db: Path, *args: str) -> dict:
    proc = subprocess.run(
        [str(BUS), "--db", str(bus_db), *args, "--json"],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout)


class MemoryHealthAndBenchmarkTests(unittest.TestCase):
    """Covers MD-10 (0-token health join) and B1 (Layer 3 two-stage promotion/kill gate)."""

    def test_md10_dead_weight_and_bounce_correlation_join(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault = base / "var" / "vault"
            index = base / "var" / "index.sqlite"
            usage = base / "var" / "usage.jsonl"
            audit = base / "audit.jsonl"
            bus_db = base / "bus.sqlite"

            for slug, title, body in (
                ("dead-weight", "Dead weight note", "Never read or cited."),
                ("active-useful", "Active useful note", "Frequently fetched and helpful."),
                ("stale-bounce", "Stale bounce note", "Outdated flag causing verifier bounces."),
            ):
                _mem(
                    vault, index, usage, "put",
                    "--uri", f"memory://notes/{slug}", "--kind", "note",
                    "--title", title, "--author", "cell:workstation/memory-curator", "--body", body,
                )

            # 12 injects on dead-weight (0 fetches), 12 on active-useful (2 fetches), 4 on stale-bounce
            for _ in range(12):
                _mem(vault, index, usage, "record-inject", "--actor", "cell:workstation/dev-executor", "--uri", "memory://notes/dead-weight")
                _mem(vault, index, usage, "record-inject", "--actor", "cell:workstation/dev-executor", "--uri", "memory://notes/active-useful")
            for _ in range(2):
                _mem(vault, index, usage, "get", "memory://notes/active-useful")
            _mem(vault, index, usage, "record-inject", "--actor", "cell:workstation/dev-executor", "--uri", "memory://notes/stale-bounce")
            _mem(vault, index, usage, "reindex")

            # Seed 10 traces in bus.sqlite + audit.jsonl: 3 FAILED bounces all injected with stale-bounce;
            # 7 clean traces injected with active-useful (and 1 clean trace with stale-bounce -> 75% vs 30% baseline)
            audit_rows: list[str] = []
            for idx in range(10):
                is_bounce = idx < 3
                injected = ["memory://notes/stale-bounce"] if (is_bounce or idx == 3) else ["memory://notes/active-useful"]
                pub = _bus(
                    bus_db, "publish", "--from", "human:operator", "--to", "role:mesh.dev.executor",
                    "--kind", "task", "--summary", f"task-{idx}",
                )
                env = pub["envelope"]
                if is_bounce:
                    _bus(
                        bus_db, "publish", "--from", "cell:workstation/dev-verifier", "--to", "role:mesh.dev.executor",
                        "--kind", "task", "--parent", env["id"],
                        "--summary", json.dumps({"verdict": "FAILED", "problems": ["test_failed"]}),
                    )
                audit_rows.append(json.dumps({
                    "timestamp": "2026-12-16T00:00:00Z",
                    "agent_id": "dev-executor",
                    "action": "claim",
                    "outcome": "OK",
                    "trace_id": env["trace_id"],
                    "detail": f"env={env['id']} trace={env['trace_id']}",
                    "injected_memory_uris": injected,
                }))
            audit.write_text("\n".join(audit_rows) + "\n", encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable, str(HEALTH),
                    "--bus-db", str(bus_db), "--audit-file", str(audit),
                    "--memory-bin", str(MEMORY), "--vault", str(vault), "--index", str(index), "--usage-log", str(usage),
                    "--min-injects", "10", "--json",
                ],
                capture_output=True, text=True, check=True,
            )
            rep = json.loads(proc.stdout)
            dead_uris = [d["uri"] for d in rep["dead_weight_candidates"]]
            bounce_uris = [b["uri"] for b in rep["bounce_correlated_candidates"]]
            self.assertEqual(dead_uris, ["memory://notes/dead-weight"])
            self.assertEqual(bounce_uris, ["memory://notes/stale-bounce"])
            self.assertEqual(rep["total_traces"], 10)
            self.assertEqual(rep["bounced_traces"], 3)

    def _manifest_file(self, tmp_dir: Path) -> Path:
        manifest = {
            "tasks": [
                {"id": "b1", "category": "past_bounce", "repo": "agent-harness", "base_commit": "HEAD", "executor": "dev-executor", "summary": "Fix b1"},
                {"id": "b2", "category": "past_bounce", "repo": "agent-harness", "base_commit": "HEAD", "executor": "dev-executor", "summary": "Fix b2"},
                {"id": "b3", "category": "past_bounce", "repo": "agent-harness", "base_commit": "HEAD", "executor": "dev-executor", "summary": "Fix b3"},
                {"id": "r1", "category": "regime_change", "repo": "agent-sandbox", "base_commit": "HEAD", "executor": "dev-executor-sandbox", "summary": "Migrate r1"},
                {"id": "r2", "category": "regime_change", "repo": "agent-sandbox", "base_commit": "HEAD", "executor": "dev-executor-sandbox", "summary": "Migrate r2"},
            ]
        }
        path = tmp_dir / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def _trial(self, task_id: str, category: str, arm: str, passed: bool, tokens: int, dur_ms: int) -> dict:
        return {
            "task_id": task_id, "category": category, "arm": arm, "trial": 1,
            "first_attempt_pass": passed, "tokens_in": tokens, "tokens_out": 0, "duration_ms": dur_ms,
        }

    def test_b1_dry_run_and_two_stage_promotion_kill_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mpath = self._manifest_file(Path(tmp))
            proc = subprocess.run(
                [sys.executable, str(BENCHMARK), "--manifest", str(mpath), "--stage", "A", "--trials", "2", "--dry-run", "--json"],
                capture_output=True, text=True, check=True,
            )
            dry = json.loads(proc.stdout)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["planned_count"], 20)

            manifest = load_manifest(mpath)
            cats = {t["id"]: t["category"] for t in manifest["tasks"]}

            # 1. Stage A pass via >= 10% net token reduction at equal pass rate -> PROCEED_TO_STAGE_B
            recs_a_pass = []
            for tid, cat in cats.items():
                recs_a_pass.append(self._trial(tid, cat, "cold", True, 10000, 10000))
                recs_a_pass.append(self._trial(tid, cat, "dreamed", True, 8500, 9500))
            ev_a = evaluate_benchmark(manifest, recs_a_pass, stage="A")
            self.assertTrue(ev_a["passed"])
            self.assertEqual(ev_a["decision"], "PROCEED_TO_STAGE_B")
            self.assertFalse(ev_a["tick_dreaming_promoted"])

            # 2. Stage A fail on regime_change regression -> KILL_KEEP_TICK_DISABLED
            recs_reg = [
                self._trial(tid, cat, "cold", True, 10000, 10000) for tid, cat in cats.items()
            ] + [
                self._trial(tid, cat, "dreamed", tid != "r1", 7000, 7000) for tid, cat in cats.items()
            ]
            ev_reg = evaluate_benchmark(manifest, recs_reg, stage="A")
            self.assertFalse(ev_reg["passed"])
            self.assertEqual(ev_reg["decision"], "KILL_KEEP_TICK_DISABLED")
            self.assertTrue(ev_reg["regime_change_regressions"])

            # 3. Stage A fail when reduction < 10% at equal pass rate -> KILL_KEEP_TICK_DISABLED
            recs_noise = [
                self._trial(tid, cat, "cold", True, 10000, 10000) for tid, cat in cats.items()
            ] + [
                self._trial(tid, cat, "dreamed", True, 9500, 9500) for tid, cat in cats.items()
            ]
            ev_noise = evaluate_benchmark(manifest, recs_noise, stage="A")
            self.assertFalse(ev_noise["passed"])
            self.assertEqual(ev_noise["decision"], "KILL_KEEP_TICK_DISABLED")

            # 4. Stage B pass -> PROMOTE_TICK_DREAMING
            recs_b_pass = recs_a_pass + [
                self._trial(tid, cat, "raw", True, 11000, 11000) for tid, cat in cats.items()
            ]
            ev_b = evaluate_benchmark(manifest, recs_b_pass, stage="B")
            self.assertTrue(ev_b["passed"])
            self.assertEqual(ev_b["decision"], "PROMOTE_TICK_DREAMING")
            self.assertTrue(ev_b["tick_dreaming_promoted"])

            # 5. Stage B fail when raw beats dreamed -> KILL_KEEP_TICK_DISABLED
            recs_b_fail = recs_a_pass + [
                self._trial(tid, cat, "raw", True, 8000, 8000) for tid, cat in cats.items()
            ]
            ev_bf = evaluate_benchmark(manifest, recs_b_fail, stage="B")
            self.assertFalse(ev_bf["passed"])
            self.assertEqual(ev_bf["decision"], "KILL_KEEP_TICK_DISABLED")
            self.assertFalse(ev_bf["tick_dreaming_promoted"])


if __name__ == "__main__":
    unittest.main()
