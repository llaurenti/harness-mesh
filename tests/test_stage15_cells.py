"""Stage 1.5 dev cells: manifests, watchdog, runner and verifier (claims S1-S8).

`agy` is replaced by a fake executable, so nothing here touches the network or quota.
Real agent-harness and agent-bus binaries run against throwaway workspaces.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HARNESS = REPO / "agent-harness" / "bin" / "agent-harness"
BUS = REPO / "agent-bus" / "bin" / "agent-bus"
WATCHDOG = REPO / "scripts" / "dev_watchdog.py"
RUNNER = REPO / "scripts" / "mesh_runner.py"
VERIFIER = REPO / "scripts" / "dev_verifier.py"
CELLS = ("dev-critic", "dev-executor", "dev-planner", "dev-verifier", "dev-watchdog")

FAKE_AGY = r'''#!/usr/bin/env python3
import json, os, pathlib, sys

cfg = json.loads(os.environ.get("FAKE_AGY", "{}"))
argv = sys.argv[1:]
if argv[:1] == ["usage"]:
    if not cfg.get("usage_ok", True):
        sys.exit(1)
    frac = cfg.get("fraction", 0.9)
    names = ("Gemini Models", "Claude and GPT models")
    groups = [{"name": n, "buckets": [{"id": n, "remaining_fraction": frac}]} for n in names]
    print(json.dumps({"status": "SUCCESS", "command": {"data": {"groups": groups}}}))
    sys.exit(0)
cwd = pathlib.Path.cwd()
if cfg.get("log"):
    with open(cfg["log"], "a") as fh:
        fh.write(json.dumps({"argv": argv, "cwd": str(cwd)}) + "\n")
mode = cfg.get("mode", "ok")
if mode == "error_status":
    print(json.dumps({"status": "ERROR", "response": "", "usage": {}}))
    sys.exit(3)
if mode == "denied":
    print(json.dumps({"status": "SUCCESS", "response": "", "usage": {}, "denied_actions": [{"action": "command", "display_name": "Bash"}]}))
    sys.exit(0)
if mode == "stray":
    (cwd / "stray.txt").write_text("x")
elif mode == "edit":
    (cwd / "feature.txt").write_text("shipped\n")
elif mode == "fix_stale":
    p = cwd / "src" / "demo" / "cli.py"
    p.write_text(p.read_text().replace("modules/", ""))
elif mode == "break_tests":
    (cwd / "tests" / "test_fail.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('x')\n")
elif mode == "touch_constitution":
    p = cwd / "CONSTITUTION.md"
    p.write_text(p.read_text() + "\nweakened\n")
elif mode == "touch_checker":
    p = cwd / "scripts" / "check_invariants.py"
    p.write_text(p.read_text() + "\n# tampered\n")
elif mode == "touch_invariants":
    p = cwd / "pyproject.toml"
    p.write_text(p.read_text().replace("= 500", "= 9999"))
print(json.dumps({
    "conversation_id": cfg.get("conversation_id", "c1"), "status": "SUCCESS", "response": cfg.get("response", "PLAN\nbody text\n"),
    "duration_seconds": cfg.get("duration_seconds", 1.25), "num_turns": 1,
    "usage": {"input_tokens": 1200, "output_tokens": 300, "thinking_tokens": cfg.get("thinking_tokens", 140),
              "cache_read_tokens": cfg.get("cache_read_tokens", 500), "total_tokens": 1500},
}))
'''


def git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    ident = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run(["git", "-C", str(path), *ident, *args], check=True, capture_output=True, text=True)


def write_pillar(pillar: Path, *, stale: bool = False) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "demo"\n[tool.invariants]\nmax_module_lines = 500\n',
        "AGENTS.md": "# demo\n",
        "src/demo/__init__.py": "",
        "src/demo/cli.py": '"""Adapter over modules/agent-bus."""\n' if stale else '"""Adapter."""\n',
        "tests/test_ok.py": (
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n"
        ),
    }
    for rel, text in files.items():
        (pillar / rel).parent.mkdir(parents=True, exist_ok=True)
        (pillar / rel).write_text(text, encoding="utf-8")
    (pillar / "scripts").mkdir(exist_ok=True)
    shutil.copy(REPO / "scripts" / "check_invariants.py", pillar / "scripts" / "check_invariants.py")
    shutil.copy(REPO / "CONSTITUTION.md", pillar / "CONSTITUTION.md")


class MeshCase(unittest.TestCase):
    stale = False

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name) / "ws"
        self.ws.mkdir()
        shutil.copytree(REPO / "agents", self.ws / "agents", ignore=shutil.ignore_patterns("var"))
        shutil.copy(REPO / "CONSTITUTION.md", self.ws / "CONSTITUTION.md")
        (self.ws / "scripts").mkdir()
        for name in ("dev_watchdog.py", "check_invariants.py"):
            shutil.copy(REPO / "scripts" / name, self.ws / "scripts" / name)
        (self.ws / ".gitignore").write_text("agent-harness/\nvar/\nagents/var/\n", encoding="utf-8")
        self.pillar = self.ws / "agent-harness"
        self.pillar.mkdir()
        write_pillar(self.pillar, stale=self.stale)
        git(self.pillar, "init", "-q")
        git(self.pillar, "add", "-A")
        git(self.pillar, "commit", "-q", "-m", "init")
        git(self.ws, "init", "-q")
        git(self.ws, "add", "-A")
        git(self.ws, "commit", "-q", "-m", "init")
        self.db = self.ws / "var" / "bus.sqlite"
        self.db.parent.mkdir()
        self.fake = Path(tmp.name) / "fake-agy"
        self.fake.write_text(FAKE_AGY, encoding="utf-8")
        self.fake.chmod(0o755)
        self.log = Path(tmp.name) / "agy.log"

    # --- helpers -----------------------------------------------------------------
    def bus(self, *args: str) -> dict:
        proc = subprocess.run([str(BUS), "--db", str(self.db), *args, "--json"], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def publish(self, to: str, summary: str = "do the work", kind: str = "task", uris: tuple[str, ...] = ()) -> dict:
        extra = [x for u in uris for x in ("--uri", u)]
        return self.bus("publish", "--from", "cell:workstation/seed", "--to", to, "--kind", kind,
                        "--summary", summary, "--ttl-hops", "6", *extra)["envelope"]

    def envelopes(self, to: str) -> list[dict]:
        return self.bus("list", "--to", to, "--limit", "50")["envelopes"]

    def leases(self) -> list[dict]:
        return self.bus("lease", "list")["leases"]

    def agy_env(self, **cfg: object) -> dict[str, str]:
        return {**os.environ, "FAKE_AGY": json.dumps({"log": str(self.log), **cfg})}

    def runner(self, agent: str, **cfg: object) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, str(RUNNER), agent, "--root", str(self.ws), "--harness-bin", str(HARNESS),
             "--agy-bin", str(self.fake), "--timeout", "1m"],
            capture_output=True, text=True, env=self.agy_env(**cfg), check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def verifier(self) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, str(VERIFIER), "--root", str(self.ws), "--harness-bin", str(HARNESS)],
            capture_output=True, text=True, check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def agy_calls(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def run_executor(self, mode: str) -> dict:
        task = self.publish("role:mesh.dev.executor")
        code, out = self.runner("dev-executor", mode=mode)
        self.assertEqual((code, out["status"]), (0, "OK"), out)
        self.assertEqual(out["to"], "role:mesh.dev.verifier")
        return task


class TestManifestsAndWatchdog(MeshCase):
    def test_s1_manifests_load_strictly_with_agreed_roles(self) -> None:
        proc = subprocess.run([str(HARNESS), "--workspace-root", str(REPO), "list", "--json"],
                              capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        specs = {s["id"]: s for s in json.loads(proc.stdout) if s["id"] in CELLS}
        self.assertEqual(sorted(specs), list(CELLS))
        self.assertEqual(specs["dev-planner"]["model_tier"], "gemini-4-neon-high")
        self.assertEqual(specs["dev-critic"]["model_tier"], "claude-sonnet-5-5-high")
        self.assertEqual(specs["dev-executor"]["workspace_strategy"], "git_worktree")
        self.assertEqual(specs["dev-executor"]["bus_capabilities"], ["mesh.dev.executor"])
        self.assertEqual(specs["dev-watchdog"]["loop_dispatch_to"], "role:mesh.dev.executor")
        for spec in specs.values():
            self.assertIn("CONSTITUTION.md", spec["context_files"], spec["id"])
            self.assertTrue(all(d.startswith(("role:mesh.", "role:human.", "topic:mesh.")) for d in spec["bus_emits_allowed"]))

    def test_s2_watchdog_flags_stale_paths_and_stays_quiet_when_clean(self) -> None:
        clean = subprocess.run([sys.executable, str(WATCHDOG), "--root", str(self.ws)], capture_output=True, text=True, check=False)
        self.assertEqual(json.loads(clean.stdout), {"target": "agent-harness", "signals": [], "errors": []})
        write_pillar(self.pillar, stale=True)
        proc = subprocess.run([sys.executable, str(WATCHDOG), "--root", str(self.ws)], capture_output=True, text=True, check=False)
        report = json.loads(proc.stdout)
        self.assertEqual(report["errors"], [])
        stale = [s for s in report["signals"] if s["kind"] == "stale_modules_path"]
        self.assertGreaterEqual(len(stale), 1)
        self.assertTrue(all(s["file"].startswith("src/") for s in stale))


class TestPreflight(MeshCase):
    def test_s3_failed_preflight_or_low_quota_exits_without_claiming(self) -> None:
        self.publish("role:mesh.dev.planner")
        for cfg in ({"usage_ok": False}, {"fraction": 0.10}):
            with self.subTest(cfg=cfg):
                code, out = self.runner("dev-planner", **cfg)
                self.assertEqual((code, out["status"]), (2, "ERROR"))
                self.assertEqual([e["status"] for e in self.envelopes("role:mesh.dev.planner")], ["ready"])
                self.assertEqual(self.agy_calls(), [])


class TestReadOnlyCells(MeshCase):
    def test_s4_planner_emits_hash_checked_artifact_with_telemetry(self) -> None:
        task = self.publish("role:mesh.dev.planner")
        code, out = self.runner("dev-planner")
        self.assertEqual((code, out["status"]), (0, "OK"), out)
        (emitted,) = self.envelopes("role:mesh.dev.critic")
        self.assertEqual((emitted["kind"], emitted["parent_id"]), ("task", task["id"]))
        self.assertEqual((emitted["telemetry"]["tokens_in"], emitted["telemetry"]["tokens_out"]), (1200, 300))
        (ref,) = emitted["context_uris"]
        artifact = self.ws / ref["uri"].removeprefix("file://")
        self.assertEqual(hashlib.sha256(artifact.read_bytes()).hexdigest(), ref["sha256"])
        self.assertEqual(artifact.read_text(), "PLAN\nbody text\n")
        self.assertEqual(self.envelopes("role:mesh.dev.planner")[0]["status"], "acked")
        (call,) = self.agy_calls()
        for flag in ("--disable-slash-commands", "plan", "gemini-4-neon-high", "json"):
            self.assertIn(flag, call["argv"])
        self.assertNotIn("--sandbox", call["argv"])
        self.assertEqual(Path(call["cwd"]).resolve(), self.ws.resolve())

    def test_s4_tampered_artifact_fails_closed_and_requeues(self) -> None:
        artifact = self.ws / "var" / "artifacts" / "x.md"
        artifact.parent.mkdir(parents=True)
        artifact.write_text("real content", encoding="utf-8")
        wrong = hashlib.sha256(b"other content").hexdigest()
        self.publish("role:mesh.dev.critic", uris=(f"file://var/artifacts/x.md#sha256={wrong}",))
        code, out = self.runner("dev-critic")
        self.assertEqual(code, 2)
        self.assertIn("hash mismatch", out["error"])
        self.assertEqual([e["status"] for e in self.envelopes("role:mesh.dev.critic")], ["ready"])
        self.assertEqual(self.agy_calls(), [])

    def test_s4_read_only_cell_that_mutates_the_tree_fails_closed(self) -> None:
        self.publish("role:mesh.dev.planner")
        code, out = self.runner("dev-planner", mode="stray")
        self.assertEqual(code, 2)
        self.assertIn("mutated", out["error"])
        self.assertEqual([e["status"] for e in self.envelopes("role:mesh.dev.planner")], ["ready"])
        self.assertEqual(self.envelopes("role:mesh.dev.critic"), [])


class TestExecutor(MeshCase):
    def test_s5_executor_commits_on_mesh_branch_and_leaves_primary_tree_clean(self) -> None:
        task = self.run_executor("edit")
        (emitted,) = self.envelopes("role:mesh.dev.verifier")
        note = json.loads(emitted["payload_summary"])
        self.assertEqual(note["branch"], f"mesh/dev-executor/{task['id']}")
        self.assertTrue(note["worktree"].startswith("agents/var/worktrees/dev-executor/"))
        files = git(self.pillar, "ls-tree", "-r", "--name-only", note["branch"]).stdout.split()
        self.assertIn("feature.txt", files)
        self.assertEqual(git(self.pillar, "status", "--porcelain").stdout, "")
        self.assertFalse((self.pillar / "feature.txt").exists())
        self.assertEqual(self.leases(), [])
        (call,) = self.agy_calls()
        for flag in ("--sandbox", "accept-edits", "gemini-4-neon-medium"):
            self.assertIn(flag, call["argv"])
        self.assertEqual(Path(call["cwd"]).resolve(), (self.ws / note["worktree"]).resolve())

    def test_s5_agy_error_or_empty_diff_requeues_and_leaks_nothing(self) -> None:
        for mode in ("error_status", "ok"):
            with self.subTest(mode=mode):
                self.publish("role:mesh.dev.executor")
                code, out = self.runner("dev-executor", mode=mode)
                self.assertEqual((code, out["status"]), (2, "ERROR"), out)
                self.assertEqual(self.leases(), [])
                self.assertEqual(self.envelopes("role:mesh.dev.verifier"), [])
                self.bus("claim", "--actor", "cell:workstation/drain", "--role", "mesh.dev.executor")

    def test_s5_denied_actions_fail_closed_and_session_allow_rules_are_passed(self) -> None:
        self.publish("role:mesh.dev.executor")
        code, out = self.runner("dev-executor", mode="denied")
        self.assertEqual(code, 2)
        self.assertIn("denied", out["error"])
        self.assertEqual(self.leases(), [])
        self.assertEqual([e["status"] for e in self.envelopes("role:mesh.dev.executor")], ["ready"])
        argv = self.agy_calls()[0]["argv"]
        settings = json.loads(argv[argv.index("--settings") + 1])
        allow = settings["permissions"]["allow"]
        self.assertIn("command(python3)", allow)
        self.assertNotIn("command(*)", allow)
        self.assertNotIn("--dangerously-skip-permissions", argv)

    def test_s5_failed_attempt_keeps_diagnostics_and_retry_succeeds(self) -> None:
        task = self.publish("role:mesh.dev.executor")
        code, out = self.runner("dev-executor", mode="ok")
        self.assertEqual(code, 2)
        raw = self.ws / "var" / "artifacts" / f"{task['id']}-dev-executor-raw.json"
        self.assertIn(raw.relative_to(self.ws).as_posix(), out["error"])
        diag = json.loads(raw.read_text())
        self.assertEqual((diag["returncode"], diag["stdout_json"]["status"]), (0, "SUCCESS"))
        self.assertEqual(diag["stdout_json"]["usage"]["input_tokens"], 1200)
        self.assertEqual(self.leases(), [])
        self.assertEqual(git(self.pillar, "worktree", "list").stdout.count("\n"), 1)
        code, out = self.runner("dev-executor", mode="edit")
        self.assertEqual((code, out["status"]), (0, "OK"), out)
        (emitted,) = self.envelopes("role:mesh.dev.verifier")
        self.assertEqual(emitted["parent_id"], task["id"])


class TestVerifier(MeshCase):
    def test_s6_clean_work_goes_to_the_human_and_failing_work_back_to_executor(self) -> None:
        self.run_executor("edit")
        code, out = self.verifier()
        self.assertEqual((code, out["status"]), (0, "VERIFIED"), out)
        (approval,) = self.envelopes("role:human.approver")
        self.assertEqual(approval["kind"], "approval_req")
        self.assertTrue(approval["payload_summary"].startswith("VERIFIED mesh/dev-executor/"))
        self.run_executor("break_tests")
        code, out = self.verifier()
        self.assertEqual((code, out["status"]), (0, "FAILED"), out)
        self.assertTrue(any("invariant" in p for p in out["problems"]), out)
        bounced = [e for e in self.envelopes("role:mesh.dev.executor") if e["from_actor"] == "cell:workstation/dev-verifier"]
        self.assertEqual(len(bounced), 1)
        self.assertIn("FAILED", bounced[0]["payload_summary"])

    def test_s7_governance_edits_are_rejected(self) -> None:
        cases = {
            "touch_constitution": "CONSTITUTION.md",
            "touch_checker": "scripts/check_invariants.py",
            "touch_invariants": "[tool.invariants]",
        }
        for mode, needle in cases.items():
            with self.subTest(mode=mode):
                self.run_executor(mode)
                code, out = self.verifier()
                self.assertEqual((code, out["status"]), (0, "FAILED"), out)
                self.assertTrue(any(needle in p for p in out["problems"]), out)
        self.assertEqual(self.envelopes("role:human.approver"), [])

    def test_s7_worktree_path_escape_is_dead_lettered(self) -> None:
        bad = json.dumps({"worktree": "../../../etc", "branch": "b", "commit": "c"})
        env = self.publish("role:mesh.dev.verifier", summary=bad)
        code, out = self.verifier()
        self.assertEqual((code, out["status"], out["reason"]), (2, "REJECTED", "path_escape"))
        dead = [e for e in self.envelopes("role:mesh.dev.verifier") if e["id"] == env["id"]]
        self.assertEqual(dead[0]["status"], "dead_letter")
        self.assertEqual(self.leases(), [])


class TestEndToEnd(MeshCase):
    stale = True

    def test_s8_tick_to_executor_to_verifier_to_human_is_one_causal_trace(self) -> None:
        tick = subprocess.run(
            [str(HARNESS), "--workspace-root", str(self.ws), "--bus-db", str(self.db), "tick", "dev-watchdog", "--json"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(tick.returncode, 0, tick.stderr)
        self.assertEqual(json.loads(tick.stdout)["outcome"], "SIGNAL")
        code, out = self.runner("dev-executor", mode="fix_stale")
        self.assertEqual((code, out["status"]), (0, "OK"), out)
        code, out = self.verifier()
        self.assertEqual((code, out["status"]), (0, "VERIFIED"), out)
        approval = self.bus("claim", "--actor", "human:operator", "--role", "human.approver")["envelope"]
        self.assertEqual(approval["kind"], "approval_req")
        self.bus("ack", approval["id"], "--actor", "human:operator")
        self.bus("publish", "--from", "human:operator", "--to", "topic:mesh.approved", "--kind", "approval_ack",
                 "--parent", approval["id"], "--summary", "approved")
        trace = self.bus("trace", approval["trace_id"])
        chain = sorted(trace["envelopes"], key=lambda e: e["seq_id"])
        self.assertEqual([e["from_actor"] for e in chain], [
            "cell:workstation/dev-watchdog", "cell:workstation/dev-executor",
            "cell:workstation/dev-verifier", "human:operator"])
        self.assertEqual([e["parent_id"] for e in chain], [None, chain[0]["id"], chain[1]["id"], chain[2]["id"]])
        self.assertEqual([e["status"] for e in chain], ["acked", "acked", "acked", "topic"])
        self.assertEqual(sum(e["telemetry"]["tokens_in"] for e in chain), 1200)
        self.assertEqual(self.leases(), [])

    def test_runner_records_duration_and_thinking_details_to_bus_and_audit(self) -> None:
        brain_dir = self.ws / "brain"
        logs_dir = brain_dir / "conv-think-1" / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "transcript.jsonl").write_text(
            "\n".join([
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-14T00:00:01Z",
                    "model": "gemini-4-neon-medium",
                    "input_tokens": 900,
                    "output_tokens": 120,
                    "cache_read_tokens": 400,
                    "tool_calls": [{"name": "read_file"}],
                    "thinking": "Check existing invariants before editing.",
                }),
                json.dumps({
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-14T00:00:02Z",
                    "model": "gemini-4-neon-medium",
                    "input_tokens": 300,
                    "output_tokens": 180,
                    "cache_read_tokens": 100,
                    "tool_calls": [],
                    "thinking": "Everything passes cleanly.",
                }),
            ]) + "\n",
            encoding="utf-8",
        )
        task = self.publish("role:mesh.dev.executor")
        old_brain = os.environ.get("AGY_BRAIN_DIR")
        os.environ["AGY_BRAIN_DIR"] = str(brain_dir)
        try:
            code, out = self.runner("dev-executor", mode="edit", conversation_id="conv-think-1", duration_seconds=2.5, thinking_tokens=210, cache_read_tokens=500)
        finally:
            if old_brain is None:
                os.environ.pop("AGY_BRAIN_DIR", None)
            else:
                os.environ["AGY_BRAIN_DIR"] = old_brain
        self.assertEqual((code, out["status"]), (0, "OK"), out)
        (emitted,) = self.envelopes("role:mesh.dev.verifier")
        tel = emitted["telemetry"]
        self.assertEqual(tel["duration_ms"], 2500)
        self.assertEqual(tel["tokens_thinking"], 210)
        self.assertEqual(tel["tokens_cache_read"], 500)
        self.assertIn("2 thinking step(s)", tel["thinking_summary"])
        self.assertTrue(tel["thinking_uri"].startswith(f"file://var/artifacts/{task['id']}-dev-executor-thinking.json#sha256="))
        thinking_file = self.ws / "var" / "artifacts" / f"{task['id']}-dev-executor-thinking.json"
        self.assertTrue(thinking_file.is_file())
        parsed_t = json.loads(thinking_file.read_text(encoding="utf-8"))
        self.assertEqual(parsed_t["thinking_steps_count"], 2)
        self.assertEqual(parsed_t["steps"][0]["tool_calls"], ["read_file"])

        audit_rows = [json.loads(ln) for ln in (self.ws / "agents" / "var" / "audit.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
        emit_row = [r for r in audit_rows if r["action"] == "emit"][-1]
        self.assertEqual(emit_row["duration_ms"], 2500)
        self.assertEqual(emit_row["tokens_thinking"], 210)
        self.assertEqual(emit_row["tokens_cache_read"], 500)
        self.assertEqual(emit_row["thinking_uri"], tel["thinking_uri"])


if __name__ == "__main__":
    unittest.main()
