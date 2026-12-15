"""Tests for scripts/docs_navigator.py and docs/navigator/ drift invariants."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from docs_navigator import (
    build_snapshot,
    create_server,
    export_static_html,
    render_terminal_summary,
)


class DocsNavigatorTests(unittest.TestCase):
    """Verify live snapshot scanning, topology drift checks, loopback server, and static export."""

    def test_snapshot_discovers_pillars_cells_docs_and_matches_topology(self) -> None:
        snap = build_snapshot(REPO, with_tests=False)
        pillars_by_id = {p["id"]: p for p in snap["pillars"]}
        self.assertEqual(set(pillars_by_id), {"agent-bus", "agent-harness", "agent-memory", "agent-sandbox"})
        self.assertTrue(pillars_by_id["agent-bus"]["exists"])
        self.assertTrue(pillars_by_id["agent-harness"]["exists"])
        self.assertTrue(pillars_by_id["agent-memory"]["exists"])
        self.assertTrue(pillars_by_id["agent-sandbox"]["exists"])
        self.assertEqual(pillars_by_id["agent-sandbox"]["line_ratchet"], {})
        self.assertEqual(pillars_by_id["agent-memory"]["line_ratchet"], {})
        self.assertGreaterEqual(pillars_by_id["agent-memory"]["test_cases"], 20)

        # Drift checks: dev cells & shipped spec docs match disk
        discovered_cells = sorted(c["id"] for c in snap["dev_cells"])
        self.assertEqual(discovered_cells, sorted(snap["expected_dev_cells"]))
        for p in snap["pillars"]:
            if p["exists"] and p.get("spec_doc"):
                self.assertTrue((REPO / p["spec_doc"]).is_file(), f"Missing spec_doc: {p['spec_doc']}")

        doc_paths = {d["path"] for d in snap["docs"]}
        self.assertIn("CONSTITUTION.md", doc_paths)
        self.assertIn("HANDOFF.md", doc_paths)
        self.assertIn("docs/03-agent-memory-v0.1-spec.md", doc_paths)
        self.assertIn("agent-memory/README.md", doc_paths)

        summary = render_terminal_summary(snap)
        self.assertIn("agent-memory", summary)
        self.assertIn("Stage 2B", summary)

    def test_loopback_http_server_and_path_allowlist_security(self) -> None:
        with self.assertRaises(ValueError):
            create_server(REPO, host="0.0.0.0", port=0)

        server = create_server(REPO, host="127.0.0.1", port=0, with_tests=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            for route in ("/", "/assets/styles.css", "/assets/app.js", "/api/snapshot", "/api/doc?path=CONSTITUTION.md"):
                with urllib.request.urlopen(base + route, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertTrue(body)

            for bad_route in ("/api/doc?path=../etc/passwd", "/api/doc?path=docs/navigator/topology.json", "/assets/topology.json"):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(base + bad_route, timeout=5)
                cm.exception.close()
                self.assertIn(cm.exception.code, (403, 404))
        finally:
            server.shutdown()
            server.server_close()

    def test_static_export_and_cli_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "navigator.html"
            export_static_html(REPO, out, with_tests=False)
            html = out.read_text(encoding="utf-8")
            self.assertIn("window.__NAVIGATOR_BOOTSTRAP__", html)
            self.assertIn("agent-memory", html)
            self.assertNotIn("/assets/app.js", html)

        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "docs_navigator.py"), "--summary"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("agent-memory", proc.stdout)


if __name__ == "__main__":
    unittest.main()
