"""Scoped waivers and allowed_write_globs audits."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from cairn.artifacts import content_digest, write_artifact
from cairn.ledger import claim, commit, enqueue, init_ledger
from cairn.verify import verify_run
from tests.helpers import make_project, temp_dir


class VerifyWaiverTests(unittest.TestCase):
    def test_write_glob_audit_fails_outside_scope(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "audit"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            claimed = claim(project, run_id, worker_id="w1", task_id="research")
            stage = project.run_dir(run_id) / ".tmp" / str(claimed["claim_epoch"])
            forbidden = stage / "secrets" / "leak.txt"
            forbidden.parent.mkdir(parents=True)
            forbidden.write_text("nope", encoding="utf-8")
            from cairn.errors import LedgerError

            with self.assertRaises(LedgerError):
                commit(
                    project,
                    run_id,
                    task_id="research",
                    worker_id="w1",
                    claim_epoch=claimed["claim_epoch"],
                )
            self.assertFalse((project.root / "secrets" / "leak.txt").exists())
            self.assertEqual(claimed["state"], "claimed")

    def test_scoped_waiver_marks_verdict_waived(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            (project.gates_dir / "always-pass.py").unlink()
            (project.gates_dir / "needs-title.py").write_text(
                "def check(ctx):\n"
                "    return {\n"
                "        'status': 'fail',\n"
                "        'tier': 'mechanical',\n"
                "        'failing_checks': [{'id': 'needs-title', 'artifact_id': 'brief', 'detail': 'missing title'}],\n"
                "        'revision_lanes': ['researcher'],\n"
                "    }\n",
                encoding="utf-8",
            )
            write_artifact(
                project,
                {
                    "id": "brief",
                    "kind": "brief",
                    "schema_version": "1",
                    "run_id": "r1",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "untitled",
                },
            )
            run_id = "waiver-run"
            init_ledger(project, run_id)
            waiver = {
                "run_id": run_id,
                "artifact_id": "brief",
                "check_id": "needs-title",
                "approved_by": "human",
                "reason": "internal draft",
                "created_at": "2026-12-27T00:00:00Z",
            }
            (project.root / "waivers.jsonl").write_text(json.dumps(waiver) + "\n", encoding="utf-8")
            verdict = verify_run(project, run_id)
            self.assertEqual(verdict["status"], "waived")
            self.assertEqual(verdict["failing_checks"], [])
            self.assertEqual(len(verdict["waived_checks"]), 1)

            # A different run_id does not inherit the waiver.
            verdict2 = verify_run(project, "other-run")
            self.assertEqual(verdict2["status"], "fail")

    def test_verbatim_quote_check(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            write_artifact(
                project,
                {
                    "id": "brief",
                    "kind": "brief",
                    "schema_version": "1",
                    "run_id": "r1",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "The cairn marks the pass.",
                    "quotes": [
                        {
                            "text": "The cairn marks the pass.",
                            "source_id": "notes",
                            "check_id": "quote-1",
                        }
                    ],
                },
            )
            run_id = "quotes"
            init_ledger(project, run_id)
            verdict = verify_run(project, run_id)
            self.assertEqual(verdict["status"], "pass")

            write_artifact(
                project,
                {
                    "id": "brief",
                    "kind": "brief",
                    "schema_version": "1",
                    "run_id": "r1",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "A paraphrase.",
                    "quotes": [
                        {
                            "text": "The cairn marks the pass.",
                            "source_id": "notes",
                            "check_id": "quote-1",
                        }
                    ],
                },
            )
            verdict = verify_run(project, run_id)
            self.assertEqual(verdict["status"], "fail")


if __name__ == "__main__":
    unittest.main()
