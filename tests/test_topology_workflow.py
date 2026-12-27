"""Bounded revision cycles, forward-cycle rejection, barriers, for_each, park, quotas."""

from __future__ import annotations

import time
import unittest
from pathlib import Path

from cairn.errors import QuotaError, ValidationError
from cairn.iojson import dump_json
from cairn.ledger import (
    claim,
    enqueue,
    frozen_park_does_not_expire,
    get_task,
    init_ledger,
    park,
    resume,
    set_state,
)
from cairn.project import Project
from cairn.quotas import check_quota, consume_quota
from cairn.topology import (
    barrier_ready,
    expand_for_each,
    sign_override,
    validate_topology,
)
from cairn.validate import validate_project
from cairn.verify import verify_run
from tests.helpers import make_project, temp_dir


class TopologyWorkflowTests(unittest.TestCase):
    def test_forward_cycle_rejected(self):
        topology = {
            "schema_version": "1",
            "nodes": [
                {"id": "a", "kind": "role", "role": "researcher"},
                {"id": "b", "kind": "role", "role": "researcher"},
            ],
            "edges": [
                {"from": "a", "to": "b", "kind": "forward"},
                {"from": "b", "to": "a", "kind": "forward"},
            ],
        }
        errors = validate_topology(topology, role_slugs={"researcher"})
        self.assertTrue(any("cycle" in e for e in errors))

    def test_revision_requires_bounds(self):
        topology = {
            "schema_version": "1",
            "nodes": [
                {"id": "a", "kind": "role", "role": "researcher"},
                {"id": "b", "kind": "role", "role": "researcher"},
            ],
            "edges": [
                {"from": "a", "to": "b", "kind": "forward"},
                {"from": "b", "to": "a", "kind": "revision"},
            ],
        }
        errors = validate_topology(topology, role_slugs={"researcher"})
        self.assertTrue(any("max_rounds" in e for e in errors))
        self.assertTrue(any("escalate_to" in e for e in errors))

    def test_revision_max_rounds_escalates(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            (project.gates_dir / "always-pass.py").unlink()
            (project.gates_dir / "always-fail.py").write_text(
                "def check(ctx):\n"
                "    return {'status': 'fail', 'tier': 'mechanical',"
                " 'failing_checks': [{'id': 'nope', 'artifact_id': 'brief'}],"
                " 'revision_lanes': ['researcher']}\n",
                encoding="utf-8",
            )
            run_id = "rev"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="review", role="researcher", node_id="review")
            # max_rounds is 2 on the review->research revision edge.
            verify_run(project, run_id, task_id="review")
            task = get_task(project, run_id, "review")
            self.assertEqual(task["state"], "queued")
            self.assertEqual(task["revision_round"], 1)

            set_state(project, run_id, "review", "verifying")
            verify_run(project, run_id, task_id="review")
            task = get_task(project, run_id, "review")
            self.assertEqual(task["revision_round"], 2)

            set_state(project, run_id, "review", "verifying")
            verify_run(project, run_id, task_id="review")
            task = get_task(project, run_id, "review")
            self.assertEqual(task["state"], "escalated")

    def test_barrier_join_and_signed_override(self):
        topology = {
            "schema_version": "1",
            "nodes": [
                {"id": "a", "kind": "role", "role": "writer"},
                {"id": "b", "kind": "role", "role": "writer"},
                {"id": "join", "kind": "barrier", "wait_for": ["a", "b"]},
            ],
            "edges": [
                {"from": "a", "to": "join", "kind": "forward"},
                {"from": "b", "to": "join", "kind": "forward"},
            ],
        }
        self.assertFalse(barrier_ready(topology, "join", {"a"}))
        self.assertTrue(barrier_ready(topology, "join", {"a", "b"}))
        override = {
            "barrier_id": "join",
            "approved_by": "human",
            "reason": "ship with one article",
            "created_at": "2026-12-27T00:00:00Z",
            "run_id": "r1",
        }
        override["signature"] = sign_override(override)
        self.assertTrue(barrier_ready(topology, "join", set(), overrides=[override]))
        bad = dict(override)
        bad["signature"] = "0" * 64
        self.assertFalse(barrier_ready(topology, "join", set(), overrides=[bad]))

    def test_for_each_fan_out(self):
        topology = {
            "schema_version": "1",
            "nodes": [
                {"id": "fanout", "kind": "for_each", "template": "article", "items_from": "issue-plan", "role": "writer"}
            ],
            "edges": [],
        }
        expanded = expand_for_each(topology, {"issue-plan": ["a1", "a2", "a3"]})
        child_ids = [n["id"] for n in expanded["nodes"] if n.get("parent") == "fanout"]
        self.assertEqual(child_ids, ["article:a1", "article:a2", "article:a3"])

    def test_parked_freezes_ttl_and_retries(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "park"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="job", role="researcher", node_id="research", ttl_seconds=5)
            t0 = 2_000_000.0
            claimed = claim(project, run_id, worker_id="w1", task_id="job", now=t0)
            park(
                project,
                run_id,
                task_id="job",
                worker_id="w1",
                claim_epoch=claimed["claim_epoch"],
                reason="waiting on CMS",
                waiting_external=True,
                now=t0 + 1,
            )
            self.assertTrue(frozen_park_does_not_expire(project, run_id, "job", now=t0 + 1000))
            parked = get_task(project, run_id, "job")
            self.assertEqual(parked["state"], "waiting_external")
            self.assertEqual(parked["retry_count"], 0)
            resume(project, run_id, task_id="job", now=t0 + 1000)
            queued = get_task(project, run_id, "job")
            self.assertEqual(queued["state"], "queued")
            self.assertEqual(queued["retry_count"], 0)

    def test_cross_run_quota(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            now = time.time()
            consume_quota(project, "daily", n=1, run_id="run-a", now=now)
            consume_quota(project, "daily", n=1, run_id="run-b", now=now + 1)
            status = check_quota(project, "daily", n=1, now=now + 2)
            self.assertFalse(status["allowed"])
            with self.assertRaises(QuotaError):
                consume_quota(project, "daily", n=1, run_id="run-c", now=now + 3)
            # Window rolls forward.
            later = check_quota(project, "daily", n=1, now=now + 90000)
            self.assertTrue(later["allowed"])


if __name__ == "__main__":
    unittest.main()
