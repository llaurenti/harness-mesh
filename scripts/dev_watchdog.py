#!/usr/bin/env python3
"""0-token detector for the dev-watchdog cell (Stage 1.5).

Prints {"target", "signals", "errors"} for `agent-harness tick` (signal_mode =
nonempty_json). Signals are actionable work; errors mean the detector itself broke.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = Path(__file__).resolve().parent / "check_invariants.py"
STALE = "modules/"


def stale_path_signals(target: Path) -> list[dict[str, object]]:
    signals: list[dict[str, object]] = []
    for path in sorted((target / "src").rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if STALE in line:
                signals.append(
                    {
                        "kind": "stale_modules_path",
                        "file": path.relative_to(target).as_posix(),
                        "line": lineno,
                        "detail": line.strip()[:160],
                    }
                )
    return signals


def invariant_signals(target: Path, errors: list[str]) -> list[dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(target), "--no-tests", "--json"],
        capture_output=True, text=True, timeout=120, check=False,
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        errors.append(f"check_invariants produced no JSON (exit {proc.returncode})")
        return []
    return [{"kind": "invariant_violation", "detail": str(e)[:200]} for e in report["errors"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dev watchdog detector.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--target-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    target = (args.target_dir or args.root / "agent-harness").resolve()
    errors: list[str] = []
    signals: list[dict[str, object]] = []
    if not (target / "src").is_dir():
        errors.append(f"target has no src/: {target.name}")
    else:
        signals += stale_path_signals(target)
        signals += invariant_signals(target, errors)
    print(json.dumps({"target": target.name, "signals": signals, "errors": errors}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
