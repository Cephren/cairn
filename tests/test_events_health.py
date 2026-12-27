"""Event export/import and healthcheck."""

from __future__ import annotations

import unittest
from pathlib import Path

from cairn.events import export_events, import_events
from cairn.ledger import enqueue, healthcheck, init_ledger, list_events
from tests.helpers import make_project, temp_dir


class EventHealthTests(unittest.TestCase):
    def test_export_writes_immutable_ulid_files(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "events-1"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            written = export_events(project, run_id)
            self.assertGreaterEqual(len(written), 2)
            for path in written:
                self.assertTrue(path.name.endswith(".json"))
                self.assertEqual(len(path.stem), 26)
            # Second export does not rewrite existing files.
            again = export_events(project, run_id)
            self.assertEqual(again, [])
            imported = import_events(project, run_id)
            self.assertEqual(imported, 0)
            self.assertGreaterEqual(len(list_events(project, run_id)), 2)

    def test_healthcheck_reports_ok_on_fresh_run(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "health-1"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            report = healthcheck(project, run_id)
            self.assertTrue(report["ok"])
            self.assertEqual(report["stale_claims"], [])


if __name__ == "__main__":
    unittest.main()
