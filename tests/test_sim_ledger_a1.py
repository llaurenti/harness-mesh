"""Offline verification for A1: problem-grouped harness ledgers over agent-memory v0.2.

Zero LLM calls, zero code changes inside agent-memory/. Exercises real agent-harness
manifests, real agent-memory CLI search/get/reindex, and real memory_verifier_checks.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HARNESS = REPO / "agent-harness" / "bin" / "agent-harness"
MEMORY = REPO / "agent-memory" / "bin" / "agent-memory"

if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from memory_verifier_checks import verify_vault_worktree


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    ident = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run(["git", "-C", str(path), *ident, *args], check=True, capture_output=True, text=True)


def _mem(
    vault: Path,
    index: Path,
    read_scopes: list[str],
    write_scopes: list[str],
    *args: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    cmd = [str(MEMORY), "--vault", str(vault), "--index", str(index), "--json"]
    for scope in read_scopes:
        cmd.extend(["--read-scope", scope])
    for scope in write_scopes:
        cmd.extend(["--write-scope", scope])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def _ledger_md(
    slug: str,
    title: str,
    problem_key: str,
    code_refs: tuple[str, ...],
    attempts_md: str,
    *,
    author: str = "cell:workstation/memory-curator",
    pinned: bool = False,
    trace_id: str = "trc_a1_seed",
    source_uris: tuple[str, ...] = ("memory://artifacts/env_seed",),
    tags: tuple[str, ...] = ("harness-ledger", "sim-a1"),
) -> str:
    uri = f"memory://decisions/{slug}"
    lines = [
        "---",
        "schema_version: 1",
        f"uri: {uri}",
        "kind: decision",
        f"title: {json.dumps(title)}",
        "tags:",
        *[f"  - {t}" for t in tags],
        f"author: {author}",
        "created_at: 2026-12-23T08:00:00Z",
        "updated_at: 2026-12-23T08:00:00Z",
        f"trace_id: {trace_id}",
        "source_uris:",
        *[f"  - {s}" for s in source_uris],
        f"pinned: {'true' if pinned else 'false'}",
        "status: active",
        "supersedes: []",
        "code_refs:",
        *[f"  - {r}" for r in code_refs],
        f"problem_key: {problem_key}",
        "---",
        "",
        f"# Problem Ledger: {title}",
        "",
        attempts_md.strip(),
        "",
    ]
    return "\n".join(lines)


_SEED_LEDGERS: tuple[tuple[str, str, str, tuple[str, ...], str, str], ...] = (
    (
        "harness-worktree-read-escape",
        "Sandbox worktree read_file escape on umbrella context_files",
        "worktree_read_escape",
        ("agents/dev-executor-sandbox/PLAYBOOK.md", "scripts/mesh_runner.py"),
        """## Attempt 1 (2026-12-14)
- Regime: agy / gemini-4-neon-high
- Rationale: Pass umbrella CONSTITUTION.md and docs spec paths directly in context_files.
- Predicted: Executor reads spec cleanly inside agy --sandbox.
- Observed: fail — aborted with denied_actions ['read_file'] outside worktree cwd.

## Attempt 2 (2026-12-14)
- Regime: agy / gemini-4-neon-medium
- Rationale: Mirror SPEC.md into pillar root and instruct worktree-local ./ reads in PLAYBOOK.md.
- Predicted: Zero denied_actions on read_file during Slice 2A/2B.
- Observed: pass — Slice 2A/2B completed in 5-7 min with 0 denied_actions.""",
        "agy sandbox denied_actions read_file umbrella context_files worktree",
    ),
    (
        "harness-verifier-ack-collision",
        "human decide default --to collides with dev-verifier task inbox",
        "verifier_ack_collision",
        ("scripts/dev_verifier.py",),
        """## Attempt 1 (2026-12-14)
- Regime: human / bus
- Rationale: Run human decide without --to so reply returns to sender cell:workstation/dev-verifier.
- Predicted: approval_ack routes cleanly without affecting next task.
- Observed: regressed — dev-verifier claimed approval_ack ahead of Slice 2A task and dead-lettered malformed_task.

## Attempt 2 (2026-12-14)
- Regime: human / bus
- Rationale: Pass --to topic:mesh.verify on human decide for verifier approval requests.
- Predicted: Verifier task queue stays free of approval_ack packets.
- Observed: pass — subsequent slices claimed cleanly.""",
        "human decide approval_ack dev-verifier malformed_task queue collision",
    ),
    (
        "harness-agy-headless-denied-shell",
        "Headless agy auto-denies un-allowlisted shell commands with exit 0",
        "agy_headless_denied_shell",
        ("scripts/mesh_runner.py", "agents/dev-critic/PLAYBOOK.md"),
        """## Attempt 1 (2026-12-13)
- Regime: agy / claude-sonnet-5-5-high
- Rationale: Rely on --mode accept-edits or --mode plan without explicit permissions.allow list.
- Predicted: Shell commands execute or fail with non-zero exit code.
- Observed: fail — agy exited 0 with empty response and denied_actions Bash on ls/pipe commands.

## Attempt 2 (2026-12-13)
- Regime: agy / claude-sonnet-5-5-high
- Rationale: Pass session-only --settings permissions.allow, fail closed on non-empty denied_actions, document exact allow-list in playbooks.
- Predicted: Zero silent empty turns; playbooks avoid un-allowlisted shell probes.
- Observed: pass — runner fails closed on denied_actions and Loop B completed cleanly.""",
        "headless agy denied_actions Bash permissions.allow exit 0",
    ),
    (
        "harness-squid-run-tmpfs-mode",
        "Rootless Podman Squid proxy fails on root-owned /run tmpfs",
        "squid_run_tmpfs_mode",
        ("docs/05-agent-sandbox-v0.1-spec.md",),
        """## Attempt 1 (2026-12-14)
- Regime: podman-6.2.1 / agent-sandbox-v0.1
- Rationale: Mount /run tmpfs with default 0755 permissions under --read-only --cap-drop=ALL and ignore OSError in V7b.
- Predicted: Squid starts non-root and V7b blocks unallowlisted domains.
- Observed: regressed — Squid exited Permission denied on /run/squid.pid while V7b silently swallowed OSError.

## Attempt 2 (2026-12-14)
- Regime: podman-6.2.1 / agent-sandbox-v0.1
- Rationale: Set TmpfsMount mode=1777 on proxy /run, verify proxy_state.running, require non-200 HTTP in V7b.
- Predicted: Live V1..V7 passes 7/7 on both --net none and --net allowlist.
- Observed: pass — 7/7 live Podman verify checks green.""",
        "Podman Squid /run/squid.pid Permission denied tmpfs 1777 V7b",
    ),
    (
        "harness-bootstrap-cache-prefix",
        "Volatile Compiled at header in compile_bootstrap busts prompt cache",
        "bootstrap_cache_prefix",
        ("docs/06-agent-memory-v0.2-dreaming-spec.md",),
        """## Attempt 1 (2026-12-13)
- Regime: agy / gemini-4-neon-high
- Rationale: Emit Compiled at UTC timestamp on line 4 of compile_bootstrap output.
- Predicted: Minimal impact on prompt caching.
- Observed: regressed — prefix mutated on every turn, busting 1.2M-2.2M cached prefix tokens.

## Attempt 2 (2026-12-14)
- Regime: agy / gemini-4-neon-medium
- Rationale: Move Compiled at and Live Workspace Status Snapshot to prompt tail (MD-I4).
- Predicted: Two timestamps yield byte-exact identical static prefixes.
- Observed: pass — MD-4 byte-equality test green.""",
        "compile_bootstrap Compiled at prompt cache prefix MD-I4 tail",
    ),
)


class SimLedgerA1Tests(unittest.TestCase):
    """Experiment 1: offline verification of A1 problem-grouped ledgers over v0.2."""

    def _load_manifest_specs(self) -> dict[str, dict]:
        proc = subprocess.run(
            [str(HARNESS), "--workspace-root", str(REPO), "list", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        return {spec["id"]: spec for spec in json.loads(proc.stdout)}

    def test_a1_manifest_scopes_isolate_harness_ledgers_from_executors(self) -> None:
        specs = self._load_manifest_specs()
        for meta_cell in ("dev-planner", "dev-critic", "memory-curator"):
            scopes = specs[meta_cell]["memory_read_scopes"]
            self.assertTrue(
                "memory://decisions/*" in scopes or "memory://*" in scopes,
                f"{meta_cell} must be able to read harness decision ledgers: {scopes}",
            )
        for exec_cell in ("dev-executor", "dev-executor-memory", "dev-executor-sandbox"):
            scopes = specs[exec_cell]["memory_read_scopes"]
            self.assertIn("memory://notes/*", scopes, exec_cell)
            self.assertNotIn("memory://decisions/*", scopes, exec_cell)
            self.assertNotIn("memory://*", scopes, exec_cell)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault = base / "vault"
            index = base / "index.sqlite"
            (vault / "decisions").mkdir(parents=True)
            (vault / "notes").mkdir(parents=True)

            for slug, title, pkey, refs, body, _ in _SEED_LEDGERS:
                (vault / "decisions" / f"{slug}.md").write_text(
                    _ledger_md(slug, title, pkey, refs, body),
                    encoding="utf-8",
                )
            (vault / "notes" / "worktree-clean-exit.md").write_text(
                "\n".join(
                    [
                        "---",
                        "schema_version: 1",
                        "uri: memory://notes/worktree-clean-exit",
                        "kind: note",
                        'title: "Keep worktree clean before verifier"',
                        "tags:",
                        "  - worktree",
                        "author: cell:workstation/memory-curator",
                        "created_at: 2026-12-23T08:00:00Z",
                        "updated_at: 2026-12-23T08:00:00Z",
                        "trace_id: trc_a1_seed",
                        "source_uris:",
                        "  - memory://artifacts/env_seed",
                        "pinned: false",
                        "status: active",
                        "supersedes: []",
                        "code_refs: []",
                        "---",
                        "",
                        "Do not leave untracked files inside the worktree before handoff.",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            _mem(vault, index, ["memory://*"], ["memory://*"], "reindex")

            # Executors see notes/* but get zero harness ledgers and fail closed on direct get
            exec_scopes = specs["dev-executor"]["memory_read_scopes"]
            exec_search = json.loads(
                _mem(vault, index, exec_scopes, [], "search", "worktree read_file denied_actions").stdout
            )
            exec_uris = [h["claim_check"]["uri"] for h in exec_search["hits"]]
            self.assertTrue(all(not u.startswith("memory://decisions/") for u in exec_uris), exec_uris)
            self.assertIn("memory://notes/worktree-clean-exit", exec_uris)

            denied = _mem(
                vault,
                index,
                exec_scopes,
                [],
                "get",
                "memory://decisions/harness-worktree-read-escape",
                check=False,
            )
            self.assertNotEqual(denied.returncode, 0, "executor must fail closed reading harness ledger")

            # Planner & critic achieve Recall@3 == 1.0 across all 5 sharp-edge queries and retain negative outcomes
            for reader in ("dev-planner", "dev-critic"):
                reader_scopes = specs[reader]["memory_read_scopes"]
                for slug, _, pkey, _, _, query in _SEED_LEDGERS:
                    res = json.loads(
                        _mem(
                            vault,
                            index,
                            reader_scopes,
                            [],
                            "search",
                            "--min-bm25",
                            "0.1",
                            "--limit",
                            "3",
                            query,
                        ).stdout
                    )
                    top3 = [h["claim_check"]["uri"] for h in res["hits"]]
                    target = f"memory://decisions/{slug}"
                    self.assertIn(target, top3, f"{reader} missed {target} for {query!r}: {top3}")

                fetched = json.loads(
                    _mem(
                        vault,
                        index,
                        reader_scopes,
                        [],
                        "get",
                        "memory://decisions/harness-worktree-read-escape",
                    ).stdout
                )
                self.assertIn("Observed: fail", fetched["body"])
                self.assertIn("Observed: pass", fetched["body"])
                extra_map = {item["key"]: item["raw"] for item in fetched.get("extra_frontmatter", [])}
                self.assertEqual(extra_map.get("problem_key"), "problem_key: worktree_read_escape")

    def test_a1_append_passes_memory_verifier_and_keeps_index_one_line_per_problem(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault = base / "vault"
            vault.mkdir()
            (vault / "decisions").mkdir()
            (vault / ".curator").mkdir()

            slug, title, pkey, refs, body, _ = _SEED_LEDGERS[0]
            ledger_path = vault / "decisions" / f"{slug}.md"
            ledger_path.write_text(_ledger_md(slug, title, pkey, refs, body), encoding="utf-8")
            (vault / ".curator" / "watermark.json").write_text('{"last_seq_id": 10}\n', encoding="utf-8")

            _git(vault, "init", "-q", "-b", "root")
            _git(vault, "add", "-A")
            _git(vault, "commit", "-q", "-m", "seed ledger")

            # 1. Appending Attempt 3 in-place to the active problem ledger passes all 8 MD-I5 gates
            _git(vault, "checkout", "-q", "-b", "append-attempt")
            attempt_3 = (
                body
                + "\n\n## Attempt 3 (2026-12-23)\n"
                + "- Regime: agy / claude-opus-5-5-high\n"
                + "- Rationale: Verify worktree-local SPEC.md rule holds after model upgrade.\n"
                + "- Predicted: Zero denied_actions on read_file under new model tier.\n"
                + "- Observed: pass — worktree-local reads succeeded on first attempt.\n"
            )
            ledger_path.write_text(
                _ledger_md(
                    slug,
                    title,
                    pkey,
                    refs,
                    attempt_3,
                    trace_id="trc_a1_attempt3",
                    source_uris=("memory://artifacts/env_seed", "memory://artifacts/env_attempt3"),
                ),
                encoding="utf-8",
            )
            (vault / ".curator" / "watermark.json").write_text('{"last_seq_id": 11}\n', encoding="utf-8")
            _git(vault, "add", "-A")
            _git(vault, "commit", "-q", "-m", "append attempt 3")

            ver = verify_vault_worktree(vault, code_repo=REPO, base_rev="root", memory_bin=MEMORY)
            self.assertEqual(ver["status"], "VERIFIED", ver)
            self.assertEqual(ver["problems"], [])
            self.assertEqual(ver["changed_notes"], [f"decisions/{slug}.md"])

            # Reindex keeps INDEX.md at exactly 1 entry line for the whole problem group
            index = base / "index.sqlite"
            _mem(vault, index, ["memory://*"], ["memory://*"], "reindex")
            index_lines = [
                ln for ln in (vault / "decisions" / "INDEX.md").read_text(encoding="utf-8").splitlines()
                if ln.startswith("- [")
            ]
            self.assertEqual(len(index_lines), 1, index_lines)
            self.assertIn(f"[{slug}]({slug}.md)", index_lines[0])

            # 2. Creating a duplicate sibling note instead of appending fails closed (duplicate_unmerged)
            _git(vault, "checkout", "-q", "root")
            _git(vault, "checkout", "-q", "-b", "dup-sprawl")
            dup_path = vault / "decisions" / f"{slug}-v2.md"
            dup_path.write_text(
                _ledger_md(
                    f"{slug}-v2",
                    title,
                    pkey,
                    refs,
                    attempt_3,
                    trace_id="trc_a1_dup",
                    source_uris=("memory://artifacts/env_dup",),
                ),
                encoding="utf-8",
            )
            (vault / ".curator" / "watermark.json").write_text('{"last_seq_id": 12}\n', encoding="utf-8")
            _git(vault, "add", "-A")
            _git(vault, "commit", "-q", "-m", "duplicate sprawl")

            ver_dup = verify_vault_worktree(vault, code_repo=REPO, base_rev="root", memory_bin=MEMORY)
            self.assertEqual(ver_dup["status"], "FAILED", ver_dup)
            self.assertTrue(
                any("duplicate_unmerged" in p for p in ver_dup["problems"]),
                ver_dup["problems"],
            )


if __name__ == "__main__":
    unittest.main()
