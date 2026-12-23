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
            self.assertEqual(rep["regime_baselines"], [])
            self.assertEqual(rep["regime_bounce_candidates"], [])

    def _run_health(
        self,
        bus_db: Path,
        audit: Path,
        vault: Path,
        index: Path,
        usage: Path,
        *,
        as_json: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [
            sys.executable, str(HEALTH),
            "--bus-db", str(bus_db), "--audit-file", str(audit),
            "--memory-bin", str(MEMORY), "--vault", str(vault), "--index", str(index), "--usage-log", str(usage),
            "--min-injects", "10",
        ]
        if as_json:
            cmd.append("--json")
        return subprocess.run(cmd, capture_output=True, text=True, check=True)

    def _seed_trace(
        self,
        bus_db: Path,
        audit_rows: list[str],
        *,
        agent_id: str,
        driver: str,
        model: str,
        injected: list[str],
        bounced: bool,
        label: str,
    ) -> None:
        pub = _bus(
            bus_db, "publish", "--from", "human:operator", "--to", f"role:mesh.{agent_id}",
            "--kind", "task", "--summary", label,
        )
        root = pub["envelope"]
        emitted = _bus(
            bus_db, "publish", "--from", f"cell:workstation/{agent_id}", "--to", "role:mesh.dev.verifier",
            "--kind", "task", "--parent", root["id"], "--driver", driver, "--model", model,
            "--summary", f"done-{label}",
        )["envelope"]
        if bounced:
            _bus(
                bus_db, "publish", "--from", "cell:workstation/dev-verifier", "--to", f"role:mesh.{agent_id}",
                "--kind", "task", "--parent", emitted["id"], "--driver", "bus",
                "--summary", json.dumps({"verdict": "FAILED", "problems": ["check_failed"]}),
            )
        audit_rows.append(json.dumps({
            "timestamp": "2026-12-23T08:00:00Z",
            "agent_id": agent_id,
            "action": "claim",
            "outcome": "OK",
            "trace_id": root["trace_id"],
            "detail": f"env={root['id']} trace={root['trace_id']}",
            "injected_memory_uris": injected,
        }))

    def test_a2_regime_bounce_catches_simpsons_paradox_missed_by_global(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault, index, usage = base / "vault", base / "index.sqlite", base / "usage.jsonl"
            audit, bus_db = base / "audit.jsonl", base / "bus.sqlite"
            _mem(
                vault, index, usage, "put",
                "--uri", "memory://notes/regime-rule", "--kind", "note",
                "--title", "regime-rule", "--author", "cell:workstation/memory-curator", "--body", "body regime-rule",
            )
            _mem(vault, index, usage, "reindex")

            audit_rows: list[str] = []
            # Model A (10 traces, 20% baseline): regime-rule 0/6 bounced, no-note 2/4 bounced
            for i in range(6):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-a",
                    injected=["memory://notes/regime-rule"], bounced=False, label=f"a-rule-{i}",
                )
            for i in range(4):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-a",
                    injected=[], bounced=(i < 2), label=f"a-base-{i}",
                )
            # Model B (10 traces, 30% baseline): regime-rule 3/4 (75%) bounced, no-note 0/6 bounced
            for i in range(4):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-b",
                    injected=["memory://notes/regime-rule"], bounced=(i < 3), label=f"b-rule-{i}",
                )
            for i in range(6):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-b",
                    injected=[], bounced=False, label=f"b-base-{i}",
                )
            audit.write_text("\n".join(audit_rows) + "\n", encoding="utf-8")

            rep = json.loads(self._run_health(bus_db, audit, vault, index, usage, as_json=True).stdout)
            # Global averaging misses regime-rule (3/10 = 30% vs 5/20 = 25% baseline)
            self.assertEqual(rep["bounce_correlated_candidates"], [])
            # Regime segmentation catches model-b regression and contrasts model-a
            self.assertEqual(len(rep["regime_bounce_candidates"]), 1, rep["regime_bounce_candidates"])
            cand = rep["regime_bounce_candidates"][0]
            self.assertEqual((cand["uri"], cand["driver"], cand["model"]), ("memory://notes/regime-rule", "agy", "model-b"))
            self.assertAlmostEqual(cand["bounce_rate"], 0.75)
            self.assertAlmostEqual(cand["regime_baseline_bounce_rate"], 0.3)
            self.assertEqual(len(cand["other_regimes"]), 1)
            self.assertEqual(cand["other_regimes"][0]["model"], "model-a")
            self.assertAlmostEqual(cand["other_regimes"][0]["bounce_rate"], 0.0)

            text_out = self._run_health(bus_db, audit, vault, index, usage, as_json=False).stdout
            self.assertIn("BOUNCE_REGIME memory://notes/regime-rule [agy/model-b]", text_out)
            self.assertIn("agy/model-a=0%(0/6)", text_out)

    def test_a2_regime_bounce_suppresses_confounded_hard_model_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault, index, usage = base / "vault", base / "index.sqlite", base / "usage.jsonl"
            audit, bus_db = base / "audit.jsonl", base / "bus.sqlite"
            _mem(
                vault, index, usage, "put",
                "--uri", "memory://notes/common-note", "--kind", "note",
                "--title", "common-note", "--author", "cell:workstation/memory-curator", "--body", "body common-note",
            )
            _mem(vault, index, usage, "reindex")

            audit_rows: list[str] = []
            # Model A: 6 clean traces without common-note (0% baseline)
            for i in range(6):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-a",
                    injected=[], bounced=False, label=f"a-{i}",
                )
            # Model B: 75% bounce rate regardless of note (3/4 with common-note, 3/4 without)
            for i in range(4):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-b",
                    injected=["memory://notes/common-note"], bounced=(i < 3), label=f"b-common-{i}",
                )
            for i in range(4):
                self._seed_trace(
                    bus_db, audit_rows, agent_id="dev-executor", driver="agy", model="model-b",
                    injected=[], bounced=(i < 3), label=f"b-other-{i}",
                )
            audit.write_text("\n".join(audit_rows) + "\n", encoding="utf-8")

            rep = json.loads(self._run_health(bus_db, audit, vault, index, usage, as_json=True).stdout)
            # Global baseline (6/14 = 42.9%) falsely blames common-note (3/4 = 75%)
            self.assertEqual([b["uri"] for b in rep["bounce_correlated_candidates"]], ["memory://notes/common-note"])
            # Regime baseline on model-b is 75%, so A2 does NOT falsely flag common-note
            self.assertEqual(rep["regime_bounce_candidates"], [])

    def test_a2_multi_model_trace_attributes_uri_to_injecting_agent_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault, index, usage = base / "vault", base / "index.sqlite", base / "usage.jsonl"
            audit, bus_db = base / "audit.jsonl", base / "bus.sqlite"
            for slug in ("planner-only", "critic-only", "safe"):
                _mem(
                    vault, index, usage, "put",
                    "--uri", f"memory://notes/{slug}", "--kind", "note",
                    "--title", slug, "--author", "cell:workstation/memory-curator", "--body", f"body {slug}",
                )
            _mem(vault, index, usage, "reindex")

            audit_rows: list[str] = []
            # 10 multi-model traces (dev-planner on gemini, dev-critic on claude):
            # traces 0..3 inject planner-only into planner and critic-only into critic (3/4 bounce);
            # traces 4..9 inject safe into both (0/6 bounce).
            for i in range(10):
                bounced = i < 3
                p_uri = "memory://notes/planner-only" if i < 4 else "memory://notes/safe"
                c_uri = "memory://notes/critic-only" if i < 4 else "memory://notes/safe"
                root = _bus(
                    bus_db, "publish", "--from", "human:operator", "--to", "role:mesh.dev.planner",
                    "--kind", "task", "--summary", f"plan-{i}",
                )["envelope"]
                p_env = _bus(
                    bus_db, "publish", "--from", "cell:workstation/dev-planner", "--to", "role:mesh.dev.critic",
                    "--kind", "task", "--parent", root["id"], "--driver", "prompt", "--model", "gemini-4-neon-high",
                    "--summary", f"draft-{i}",
                )["envelope"]
                c_env = _bus(
                    bus_db, "publish", "--from", "cell:workstation/dev-critic", "--to", "role:mesh.dev.verifier",
                    "--kind", "task", "--parent", p_env["id"], "--driver", "prompt", "--model", "claude-opus-5-5-high",
                    "--summary", f"review-{i}",
                )["envelope"]
                if bounced:
                    _bus(
                        bus_db, "publish", "--from", "cell:workstation/dev-verifier", "--to", "role:mesh.dev.planner",
                        "--kind", "task", "--parent", c_env["id"], "--driver", "bus",
                        "--summary", json.dumps({"verdict": "FAILED", "problems": ["spec_gap"]}),
                    )
                for aid, uri in (("dev-planner", p_uri), ("dev-critic", c_uri)):
                    audit_rows.append(json.dumps({
                        "timestamp": "2026-12-23T08:00:00Z",
                        "agent_id": aid,
                        "action": "claim",
                        "outcome": "OK",
                        "trace_id": root["trace_id"],
                        "detail": f"trace={root['trace_id']}",
                        "injected_memory_uris": [uri],
                    }))
            audit.write_text("\n".join(audit_rows) + "\n", encoding="utf-8")

            rep = json.loads(self._run_health(bus_db, audit, vault, index, usage, as_json=True).stdout)
            pairs = {(c["uri"], c["model"]) for c in rep["regime_bounce_candidates"]}
            self.assertEqual(
                pairs,
                {
                    ("memory://notes/planner-only", "gemini-4-neon-high"),
                    ("memory://notes/critic-only", "claude-opus-5-5-high"),
                },
            )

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
