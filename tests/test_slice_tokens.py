"""Slice L1.5 injection and token budget enforcement."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from cairn.errors import SliceError
from cairn.iojson import dump_json
from cairn.ledger import enqueue, init_ledger
from cairn.slice import compile_slice
from cairn.tokens import estimate_tokens
from tests.helpers import make_project, temp_dir


class SliceTokenTests(unittest.TestCase):
    def test_slice_injects_active_decisions(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            (project.root / "decisions.jsonl").write_text(
                json.dumps(
                    {
                        "id": "no-invented-quotes",
                        "text": "Quotes must be verbatim.",
                        "created_at": "2026-12-27T00:00:00Z",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            run_id = "slice-1"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            bundle = compile_slice(project, role="researcher", run_id=run_id, task_id="research")
            l15 = (project.run_dir(run_id) / "slices" / "research" / "L1.5.md").read_text(encoding="utf-8")
            self.assertIn("no-invented-quotes", l15)
            self.assertIn("Quotes must be verbatim.", l15)
            self.assertIn("L1.5", bundle["layers"])
            l2 = (project.run_dir(run_id) / "slices" / "research" / "L2.md").read_text(encoding="utf-8")
            self.assertIn("notes", l2)
            self.assertIn("The cairn marks the pass.", l2)

    def test_token_budget_failure(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            contract_path = project.roles_dir / "researcher" / "contract.json"
            contract = json.loads(contract_path.read_text(encoding="utf-8"))
            contract["token_budget"] = 20
            dump_json(contract_path, contract)
            run_id = "slice-budget"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            with self.assertRaises(SliceError):
                compile_slice(project, role="researcher", run_id=run_id, task_id="research")

    def test_estimator_is_conservative(self):
        text = "one two three four five"
        self.assertGreaterEqual(estimate_tokens(text), 5)


if __name__ == "__main__":
    unittest.main()
