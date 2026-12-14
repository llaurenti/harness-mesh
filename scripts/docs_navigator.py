#!/usr/bin/env python3
"""Interactive architecture & documentation navigator for Harness Mesh (stdlib only)."""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tomllib
import urllib.parse
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ASSET_CONTENT_TYPES = {
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}
_TEST_DEF_RE = re.compile(r"^\s*def\s+test_[A-Za-z0-9_]+\s*\(", re.MULTILINE)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _git_info(repo_dir: Path) -> dict[str, str] | None:
    if not (repo_dir / ".git").exists():
        return None
    try:
        branch = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
        log_out = subprocess.run(
            ["git", "-C", str(repo_dir), "log", "-1", "--format=%h%n%s"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.splitlines()
        head = log_out[0].strip() if log_out else ""
        subject = log_out[1].strip() if len(log_out) > 1 else ""
        return {"branch": branch, "head": head, "subject": subject}
    except (OSError, subprocess.SubprocessError):
        return None


def _classify_layer(in_pkg: Path) -> str:
    head = in_pkg.parts[0].removesuffix(".py")
    if head in {"domain", "ports", "services", "adapters", "cli"}:
        return head
    if head == "__main__":
        return "cli"
    return "other"


def _scan_pillar(root: Path, spec_meta: dict[str, Any]) -> dict[str, Any]:
    pid = str(spec_meta["id"])
    pdir = root / pid
    exists = pdir.is_dir() and (pdir / "pyproject.toml").is_file()
    info: dict[str, Any] = {
        **spec_meta,
        "exists": exists,
        "git": _git_info(pdir) if exists else None,
        "package_version": spec_meta.get("version_label", ""),
        "description": spec_meta.get("bounded_context", ""),
        "max_module_lines": 500,
        "line_ratchet": {},
        "allowed_skips": {},
        "driving_adapters": [],
        "modules": [],
        "test_files": 0,
        "test_cases": 0,
    }
    if not exists:
        return info

    try:
        pyproject = tomllib.loads((pdir / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        pyproject = {}

    proj = pyproject.get("project", {})
    inv = pyproject.get("tool", {}).get("invariants", {})
    max_lines = int(inv.get("max_module_lines", 500))
    ratchet = dict(inv.get("line_ratchet", {}))
    info["package_version"] = str(proj.get("version", info["package_version"]))
    if proj.get("description"):
        info["description"] = str(proj["description"])
    info["max_module_lines"] = max_lines
    info["line_ratchet"] = ratchet
    info["allowed_skips"] = dict(inv.get("allowed_skips", {}))
    info["driving_adapters"] = list(inv.get("driving_adapters", []))

    src_dir = pdir / "src"
    pkg_dir: Path | None = None
    if src_dir.is_dir():
        for entry in sorted(src_dir.iterdir()):
            if entry.is_dir() and (entry / "__init__.py").is_file():
                pkg_dir = entry
                break
    modules: list[dict[str, Any]] = []
    if pkg_dir is not None:
        for py in sorted(pkg_dir.rglob("*.py")):
            rel = py.relative_to(pdir).as_posix()
            in_pkg = py.relative_to(pkg_dir)
            lines = len(py.read_text(encoding="utf-8").splitlines())
            cap = int(ratchet.get(rel, max_lines))
            modules.append({
                "path": rel,
                "layer": _classify_layer(in_pkg),
                "lines": lines,
                "cap": cap,
                "ratcheted": rel in ratchet,
            })
    info["modules"] = modules

    tests_dir = pdir / "tests"
    if tests_dir.is_dir():
        t_files = sorted(tests_dir.rglob("*.py"))
        info["test_files"] = len(t_files)
        info["test_cases"] = sum(
            len(_TEST_DEF_RE.findall(p.read_text(encoding="utf-8"))) for p in t_files
        )
    return info


def _scan_dev_cells(root: Path) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    agents_dir = root / "agents"
    if not agents_dir.is_dir():
        return cells
    for toml_path in sorted(agents_dir.glob("*/agent.toml")):
        try:
            data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        agent = data.get("agent", {})
        bus = data.get("bus", {})
        sandbox = data.get("sandbox", {})
        resources = data.get("resources", {})
        budget = data.get("budget", {})
        instructions = data.get("instructions", {})
        cells.append({
            "id": str(agent.get("id", toml_path.parent.name)),
            "name": str(agent.get("name", toml_path.parent.name)),
            "role": str(agent.get("role", "")),
            "model_tier": str(agent.get("model_tier", "")),
            "tags": list(agent.get("tags", [])),
            "playbook": str(instructions.get("playbook", "")),
            "manifest": toml_path.relative_to(root).as_posix(),
            "sandbox_policy": str(sandbox.get("policy", "")),
            "workspace_strategy": str(resources.get("workspace_strategy", "none")),
            "subscribes": list(bus.get("subscribes", [])),
            "emits_allowed": list(bus.get("emits_allowed", [])),
            "max_runs_per_day": budget.get("max_runs_per_day"),
        })
    return cells


def _doc_meta(root: Path, path: Path, category: str) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    title = path.stem
    headings: list[str] = []
    for line in lines:
        if line.startswith("# ") and title == path.stem:
            title = line[2:].strip()
        elif line.startswith("## "):
            headings.append(line[3:].strip())
    return {
        "path": path.relative_to(root).as_posix(),
        "title": title,
        "category": category,
        "headings": headings[:16],
        "lines": len(lines),
        "words": len(text.split()),
    }


def _scan_docs(root: Path) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for name in ("README.md", "HANDOFF.md", "CONSTITUTION.md", "AGENTS.md"):
        p = root / name
        if p.is_file():
            docs.append(_doc_meta(root, p, "core"))
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        for p in sorted(docs_dir.glob("*.md")):
            cat = "spec" if re.match(r"^\d{2}-", p.name) else "blueprint"
            docs.append(_doc_meta(root, p, cat))
    for pillar in ("agent-bus", "agent-harness", "agent-memory", "agent-sandbox"):
        p = root / pillar / "README.md"
        if p.is_file():
            docs.append(_doc_meta(root, p, "pillar"))
    return docs


def _run_invariants_gate(root: Path) -> dict[str, Any]:
    checker = root / "scripts" / "check_invariants.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(checker), "--strict-sync", "--json"],
            cwd=root, capture_output=True, text=True, timeout=180, check=False,
        )
        data = json.loads(proc.stdout)
        data["exit_code"] = proc.returncode
        return data
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return {"ok": False, "errors": [f"Gate execution failed: {exc}"], "warnings": [], "suites": [], "exit_code": 2}


def build_snapshot(
    root: Path,
    *,
    with_tests: bool = False,
    cached_verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    topo_path = root / "docs" / "navigator" / "topology.json"
    topo = json.loads(topo_path.read_text(encoding="utf-8"))
    pillars = [_scan_pillar(root, meta) for meta in topo.get("planes", [])]
    dev_cells = _scan_dev_cells(root)
    docs = _scan_docs(root)
    verification = _run_invariants_gate(root) if with_tests else cached_verification

    total_modules = sum(len(p["modules"]) for p in pillars)
    total_tests = sum(p["test_cases"] for p in pillars)
    shipped = sum(1 for p in pillars if p["exists"] and p["status"] == "shipped")
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "project": topo.get("project", {}),
        "umbrella_git": _git_info(root),
        "summary": {
            "shipped_pillars": shipped,
            "total_pillars": len(pillars),
            "total_modules": total_modules,
            "total_pillar_tests": total_tests,
            "dev_cells": len(dev_cells),
            "docs_count": len(docs),
        },
        "pillars": pillars,
        "flows": topo.get("flows", []),
        "dev_cells": dev_cells,
        "expected_dev_cells": topo.get("expected_dev_cells", []),
        "roadmap": topo.get("roadmap", []),
        "backlog": topo.get("backlog", []),
        "docs": docs,
        "verification": verification,
    }


def _make_handler(root: Path, state: dict[str, Any], lock: threading.Lock):
    nav_dir = root / "docs" / "navigator"

    class _Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            route = parsed.path
            if route == "/":
                html_path = nav_dir / "index.html"
                if not html_path.is_file():
                    self._send(404, "text/plain; charset=utf-8", b"Navigator index.html missing")
                    return
                self._send(200, "text/html; charset=utf-8", html_path.read_bytes())
                return

            if route.startswith("/assets/"):
                name = route[len("/assets/") :]
                ctype = ASSET_CONTENT_TYPES.get(name)
                asset_path = nav_dir / name if ctype else None
                if not ctype or asset_path is None or not asset_path.is_file():
                    self._send(404, "text/plain; charset=utf-8", b"Asset not found")
                    return
                self._send(200, ctype, asset_path.read_bytes())
                return

            if route == "/api/snapshot":
                with lock:
                    ver = state.get("verification")
                self._send_json(200, build_snapshot(root, with_tests=False, cached_verification=ver))
                return

            if route == "/api/doc":
                qs = urllib.parse.parse_qs(parsed.query)
                rel = (qs.get("path") or [""])[0]
                allowed = {d["path"]: d for d in _scan_docs(root)}
                if rel not in allowed:
                    self._send_json(403, {"error": "DocPathDenied", "message": f"Unknown or disallowed doc path: {rel!r}"})
                    return
                content = (root / rel).read_text(encoding="utf-8")
                self._send_json(200, {"path": rel, "title": allowed[rel]["title"], "content": content})
                return

            self._send_json(404, {"error": "NotFound", "message": f"Unknown route: {route}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/verify":
                res = _run_invariants_gate(root)
                with lock:
                    state["verification"] = res
                self._send_json(200, res)
                return
            self._send_json(404, {"error": "NotFound", "message": f"Unknown route: {parsed.path}"})

        def log_message(self, format: str, *args: Any) -> None:
            return

    return _Handler


def create_server(
    root: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    with_tests: bool = False,
) -> http.server.ThreadingHTTPServer:
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"Refusing non-loopback host {host!r}; allowed: {sorted(LOOPBACK_HOSTS)}")
    state: dict[str, Any] = {
        "verification": _run_invariants_gate(root) if with_tests else None,
    }
    lock = threading.Lock()
    handler = _make_handler(root, state, lock)
    return http.server.ThreadingHTTPServer((host, port), handler)


def export_static_html(root: Path, out_path: Path, *, with_tests: bool = False) -> Path:
    nav_dir = root / "docs" / "navigator"
    html = (nav_dir / "index.html").read_text(encoding="utf-8")
    css = (nav_dir / "styles.css").read_text(encoding="utf-8")
    js = (nav_dir / "app.js").read_text(encoding="utf-8")
    snapshot = build_snapshot(root, with_tests=with_tests)
    docs_map = {
        d["path"]: {
            "path": d["path"],
            "title": d["title"],
            "content": (root / d["path"]).read_text(encoding="utf-8"),
        }
        for d in snapshot["docs"]
    }
    bootstrap = json.dumps({"snapshot": snapshot, "docs": docs_map}).replace("</", "<\\/")
    html = html.replace('<link rel="stylesheet" href="/assets/styles.css">', f"<style>\n{css}\n</style>")
    html = html.replace(
        '<script src="/assets/app.js"></script>',
        f"<script>window.__NAVIGATOR_BOOTSTRAP__ = {bootstrap};</script>\n<script>\n{js}\n</script>",
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


def render_terminal_summary(snapshot: dict[str, Any]) -> str:
    proj = snapshot["project"]
    lines = [
        f"{proj.get('name', 'Harness Mesh')} — {proj.get('current_stage', '')}",
        f"Next milestone: {proj.get('next_milestone', '')}",
        "",
        "Pillars:",
    ]
    for p in snapshot["pillars"]:
        git = p.get("git") or {}
        head = f" ({git.get('branch', '')}@{git.get('head', '')})" if git else ""
        lines.append(
            f"  - {p['id']:14s} [{p['status']:10s}] {p['package_version']:14s} "
            f"modules={len(p['modules']):2d} tests={p['test_cases']:2d}{head}"
        )
    lines.append(f"\nDev cells ({len(snapshot['dev_cells'])}): " + ", ".join(c["id"] for c in snapshot["dev_cells"]))
    lines.append(f"Indexed docs ({len(snapshot['docs'])}): " + ", ".join(d["path"] for d in snapshot["docs"][:6]) + " ...")
    ver = snapshot.get("verification")
    if isinstance(ver, dict):
        lines.append("\nInvariant Gate (--strict-sync): " + ("OK" if ver.get("ok") else "FAILED"))
        for s in ver.get("suites", []):
            lines.append(f"  - {s['name']}: {s['passed']} passed, {s['failed']} failed, {s['skipped']} skipped")
    return "\n".join(lines)


def _open_browser(url: str) -> None:
    opener = shutil.which("xdg-open")
    if opener:
        try:
            subprocess.Popen([opener, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interactive Harness Mesh docs & architecture navigator.")
    parser.add_argument("--root", type=Path, default=_repo_root(), help="Umbrella workspace root.")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Loopback bind port (default: 8765).")
    parser.add_argument("--with-tests", action="store_true", help="Run check_invariants.py --strict-sync on startup.")
    parser.add_argument("--no-open", action="store_true", help="Do not launch browser automatically.")
    parser.add_argument("--export", type=Path, default=None, help="Write standalone single-file HTML snapshot and exit.")
    parser.add_argument("--summary", action="store_true", help="Print terminal summary and exit.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print snapshot JSON and exit.")
    args = parser.parse_args(argv)
    root = args.root.resolve()

    if args.as_json:
        print(json.dumps(build_snapshot(root, with_tests=args.with_tests), indent=2))
        return 0
    if args.summary:
        print(render_terminal_summary(build_snapshot(root, with_tests=args.with_tests)))
        return 0
    if args.export is not None:
        out = export_static_html(root, args.export, with_tests=args.with_tests)
        print(f"Exported standalone docs navigator to {out}")
        return 0

    server = create_server(root, host=args.host, port=args.port, with_tests=args.with_tests)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"
    print(f"Harness Mesh Docs Navigator listening on {url} (Ctrl+C to stop)")
    sys.stdout.flush()
    if not args.no_open:
        _open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Docs Navigator.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
