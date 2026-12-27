"""Offline graph HTML must not load CDN script or link tags."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from cairn.graph import write_graph
from cairn.ledger import enqueue, init_ledger, set_state
from tests.helpers import make_project, temp_dir

CDN_TAG = re.compile(
    r"<(?:script|link)\b[^>]*(?:src|href)\s*=\s*['\"]https?://",
    re.IGNORECASE,
)


class GraphOfflineTests(unittest.TestCase):
    def test_graph_run_overlay_has_no_cdn_tags(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "graph-1"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            set_state(project, run_id, "research", "done")
            out = project.root / "graph.html"
            write_graph(project, out, run_id=run_id)
            html = out.read_text(encoding="utf-8")
            self.assertIn("<svg", html)
            self.assertIn("done", html)
            self.assertIsNone(CDN_TAG.search(html))
            self.assertNotIn("cdn.", html.lower())
            self.assertNotIn("<script src=", html.lower())
            self.assertNotIn("<link ", html.lower())


if __name__ == "__main__":
    unittest.main()
