"""Tests for scripts/check_invariants.py against real synthetic repositories."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_invariants.py"
CONSTITUTION = Path(__file__).resolve().parents[1] / "CONSTITUTION.md"
PASSING_TEST = (
    "import unittest\n"
    "class T(unittest.TestCase):\n"
    "    def test_ok(self):\n"
    "        self.assertTrue(True)\n"
)


def make_pillar(root: Path, files: dict[str, str] | None = None, invariants: str = "", tests: bool = True) -> Path:
    base = {
        "pyproject.toml": '[project]\nname = "demo"\n' + invariants,
        "CONSTITUTION.md": "# Constitution\n",
        "src/demo/__init__.py": "",
        "src/demo/domain.py": "X = 1\n",
        "src/demo/ports.py": "from demo.domain import X\n",
    }
    if tests:
        base["tests/test_ok.py"] = PASSING_TEST
    base.update(files or {})
    for rel, text in base.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def run_check(root: Path, *extra: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--json", *extra],
        capture_output=True, text=True, check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


class CheckerCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def assertFails(self, data: dict, fragment: str) -> None:
        self.assertFalse(data["ok"], data)
        self.assertTrue(any(fragment in e for e in data["errors"]), data["errors"])


class TestCleanAndImports(CheckerCase):
    def test_clean_pillar_passes_and_runs_tests(self) -> None:
        make_pillar(self.root)
        code, data = run_check(self.root)
        self.assertEqual((code, data["errors"], data["warnings"]), (0, [], []))
        self.assertEqual(data["suites"][0]["passed"], 1)

    def test_third_party_import_fails(self) -> None:
        make_pillar(self.root, {"src/demo/domain.py": "import requests\n"})
        code, data = run_check(self.root, "--no-tests")
        self.assertEqual(code, 2)
        self.assertFails(data, "non-stdlib import 'requests'")

    def test_missing_constitution_fails(self) -> None:
        make_pillar(self.root)
        (self.root / "CONSTITUTION.md").unlink()
        self.assertFails(run_check(self.root, "--no-tests")[1], "CONSTITUTION.md")

    def test_unknown_invariants_key_fails_closed(self) -> None:
        make_pillar(self.root, invariants="[tool.invariants]\nmax_lines = 9\n")
        self.assertFails(run_check(self.root, "--no-tests")[1], "unknown [tool.invariants]")


class TestHexagonalWalls(CheckerCase):
    def test_inner_layers_cannot_import_outward(self) -> None:
        make_pillar(
            self.root,
            {
                "src/demo/domain.py": "from demo import ports\n",
                "src/demo/services.py": "from demo.adapters import store\n",
            },
        )
        errors = run_check(self.root, "--no-tests")[1]["errors"]
        self.assertTrue(any("layer 'domain' must not import 'ports'" in e for e in errors), errors)
        self.assertTrue(any("layer 'services' must not import 'adapters'" in e for e in errors), errors)

    def test_relative_import_cannot_bypass_wall(self) -> None:
        make_pillar(self.root, {"src/demo/adapters/__init__.py": "", "src/demo/adapters/store.py": "from ..services import S\n"})
        self.assertFails(run_check(self.root, "--no-tests")[1], "layer 'adapters' must not import 'services'")

    def test_driving_adapter_may_import_services(self) -> None:
        files = {"src/demo/adapters/__init__.py": "", "src/demo/adapters/mcp.py": "from demo.services import S\n", "src/demo/services.py": "S = 1\n"}
        make_pillar(self.root, files, invariants='[tool.invariants]\ndriving_adapters = ["mcp"]\n')
        code, data = run_check(self.root, "--no-tests")
        self.assertEqual((code, data["errors"]), (0, []))


class TestComplexityRatchet(CheckerCase):
    BIG = "X = 1\n" * 6

    def test_new_oversized_module_fails(self) -> None:
        make_pillar(self.root, {"src/demo/big.py": self.BIG}, invariants="[tool.invariants]\nmax_module_lines = 5\n")
        self.assertFails(run_check(self.root, "--no-tests")[1], "6 lines exceeds cap 5")

    def test_grandfathered_module_may_not_grow(self) -> None:
        inv = '[tool.invariants]\nmax_module_lines = 5\n[tool.invariants.line_ratchet]\n"src/demo/big.py" = 6\n'
        make_pillar(self.root, {"src/demo/big.py": self.BIG}, invariants=inv)
        self.assertEqual(run_check(self.root, "--no-tests")[1]["errors"], [])
        (self.root / "src/demo/big.py").write_text(self.BIG + "Y = 2\n", encoding="utf-8")
        self.assertFails(run_check(self.root, "--no-tests")[1], "7 lines exceeds cap 6")

    def test_obsolete_ratchet_entry_warns(self) -> None:
        inv = '[tool.invariants]\nmax_module_lines = 5\n[tool.invariants.line_ratchet]\n"src/demo/domain.py" = 9\n'
        make_pillar(self.root, invariants=inv)
        code, data = run_check(self.root, "--no-tests")
        self.assertEqual(code, 0)
        self.assertTrue(any("obsolete" in w for w in data["warnings"]), data)


class TestExceptionHygiene(CheckerCase):
    def _errors_for(self, body: str) -> list[str]:
        make_pillar(self.root, {"src/demo/domain.py": body})
        return run_check(self.root, "--no-tests")[1]["errors"]

    def test_bare_except_fails(self) -> None:
        errs = self._errors_for("try:\n    pass\nexcept:\n    raise\n")
        self.assertTrue(any("bare 'except:'" in e for e in errs), errs)

    def test_silent_broad_except_fails(self) -> None:
        errs = self._errors_for("try:\n    pass\nexcept Exception:\n    pass\n")
        self.assertTrue(any("silent broad except" in e for e in errs), errs)

    def test_silent_broad_tuple_except_fails(self) -> None:
        errs = self._errors_for("try:\n    pass\nexcept (OSError, BaseException):\n    ...\n")
        self.assertTrue(any("silent broad except" in e for e in errs), errs)

    def test_annotated_and_typed_silent_excepts_pass(self) -> None:
        body = (
            "try:\n    pass\nexcept Exception:  # allow-silent-except: best-effort cleanup\n    pass\n"
            "try:\n    pass\nexcept OSError:\n    pass\n"
        )
        self.assertEqual(self._errors_for(body), [])


class TestScan(CheckerCase):
    def test_private_host_path_fails_even_in_ignored_files(self) -> None:
        leak = "/ho" + "me/alice/project"
        inv = '[tool.invariants]\nsecret_scan_ignore = ["notes.md"]\n'
        make_pillar(self.root, {"notes.md": f"see {leak}\n"}, invariants=inv)
        self.assertFails(run_check(self.root, "--no-tests")[1], "notes.md:1: private host path")

    def test_secret_token_fails_unless_ignored(self) -> None:
        token = "gh" + "p_" + "a" * 24
        make_pillar(self.root, {"notes.md": f"{token}\n"})
        self.assertFails(run_check(self.root, "--no-tests")[1], "notes.md:1: secret-like token")
        inv = '[tool.invariants]\nsecret_scan_ignore = ["notes.md"]\n'
        make_pillar(self.root, invariants=inv)
        self.assertEqual(run_check(self.root, "--no-tests")[1]["errors"], [])


class TestSkipGate(CheckerCase):
    SKIPPING = (
        "import unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self):\n"
        "        self.skipTest('needs a binary')\n"
    )

    def test_unallowlisted_skip_fails(self) -> None:
        make_pillar(self.root, {"tests/test_skip.py": self.SKIPPING})
        self.assertFails(run_check(self.root)[1], "unallowlisted skip test_skip.T.test_a")

    def test_allowlisted_skip_with_milestone_passes(self) -> None:
        inv = '[tool.invariants.allowed_skips."test_skip.T.test_a"]\nreason = "needs binary"\nremove_by = "v2"\n'
        make_pillar(self.root, {"tests/test_skip.py": self.SKIPPING}, invariants=inv)
        code, data = run_check(self.root)
        self.assertEqual((code, data["errors"]), (0, []))
        self.assertEqual(data["suites"][0]["skipped"], 1)

    def test_allowlist_without_remove_by_fails(self) -> None:
        inv = '[tool.invariants.allowed_skips."test_skip.T.test_a"]\nreason = "needs binary"\n'
        make_pillar(self.root, {"tests/test_skip.py": self.SKIPPING}, invariants=inv)
        self.assertFails(run_check(self.root)[1], "unallowlisted skip")

    def test_failing_test_fails_gate(self) -> None:
        failing = PASSING_TEST.replace("assertTrue(True)", "assertTrue(False)")
        make_pillar(self.root, {"tests/test_ok.py": failing})
        self.assertFails(run_check(self.root)[1], "test failed: test_ok.T.test_ok")


class TestUmbrellaSync(CheckerCase):
    def _umbrella(self) -> Path:
        umbrella = self.root
        (umbrella / "scripts").mkdir()
        (umbrella / "scripts" / "check_invariants.py").write_bytes(SCRIPT.read_bytes())
        (umbrella / "CONSTITUTION.md").write_bytes(CONSTITUTION.read_bytes())
        (umbrella / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        pillar = make_pillar(umbrella / "pillar")
        (pillar / "scripts").mkdir()
        (pillar / "scripts" / "check_invariants.py").write_bytes(SCRIPT.read_bytes())
        (pillar / "CONSTITUTION.md").write_bytes(CONSTITUTION.read_bytes())
        return pillar

    def test_synced_pillar_passes_strict(self) -> None:
        self._umbrella()
        code, data = run_check(self.root, "--strict-sync")
        self.assertEqual((code, data["errors"], data["warnings"]), (0, [], []))

    def test_drift_warns_by_default_and_fails_when_strict(self) -> None:
        pillar = self._umbrella()
        (pillar / "CONSTITUTION.md").write_text("# Forked constitution\n", encoding="utf-8")
        code, data = run_check(self.root, "--no-tests")
        self.assertEqual(code, 0)
        self.assertTrue(any("differs" in w for w in data["warnings"]), data)
        code, data = run_check(self.root, "--no-tests", "--strict-sync")
        self.assertEqual(code, 2)
        self.assertFails(data, "differs")


if __name__ == "__main__":
    unittest.main()
