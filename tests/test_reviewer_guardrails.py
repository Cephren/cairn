"""Regression tests for the Dec 31 2026 reviewer bypasses and bugs."""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from cairn.artifacts import check_staleness, content_digest, write_artifact
from cairn.errors import LedgerError, QuotaError
from cairn.iojson import canonical_json, dump_json
from cairn.ledger import claim, commit, enqueue, get_task, init_ledger, set_state
from cairn.quotas import check_quota, consume_quota
from cairn.topology import barrier_ready, sign_override, verify_override_signature
from cairn.verify import verify_run
from tests.helpers import TEST_OVERRIDE_KEY, make_project, temp_dir


JOIN_TOPOLOGY = {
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


def _legacy_sha256_signature(record: dict) -> str:
    payload = {
        "barrier_id": record["barrier_id"],
        "approved_by": record["approved_by"],
        "reason": record["reason"],
        "created_at": record["created_at"],
        "run_id": record.get("run_id", ""),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _consume_quota_worker(root: str, quota_id: str, run_id: str, queue) -> None:
    from cairn.project import Project

    project = Project(root)
    try:
        consume_quota(project, quota_id, n=1, run_id=run_id)
        queue.put(("ok", run_id))
    except QuotaError:
        queue.put(("denied", run_id))
    except Exception as exc:  # pragma: no cover - surfaced by the parent assertion
        queue.put(("error", f"{type(exc).__name__}: {exc}"))


class ReviewerGuardrailTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["CAIRN_OVERRIDE_HMAC_KEY"] = TEST_OVERRIDE_KEY

    def test_01_commit_rejects_out_of_scope_write_before_moving_files(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "perm-before-write"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            claimed = claim(project, run_id, worker_id="w1", task_id="research")
            stage = project.run_dir(run_id) / ".tmp" / str(claimed["claim_epoch"])
            forbidden = stage / "secrets" / "leak.txt"
            forbidden.parent.mkdir(parents=True)
            forbidden.write_text("nope", encoding="utf-8")
            allowed = stage / "artifacts" / "brief.json"
            allowed.parent.mkdir(parents=True, exist_ok=True)
            allowed.write_text("{}", encoding="utf-8")

            with self.assertRaises(LedgerError):
                commit(
                    project,
                    run_id,
                    task_id="research",
                    worker_id="w1",
                    claim_epoch=claimed["claim_epoch"],
                )

            self.assertFalse((project.root / "secrets" / "leak.txt").exists())
            self.assertFalse((project.root / "artifacts" / "brief.json").exists())
            self.assertTrue(forbidden.exists())
            self.assertEqual(get_task(project, run_id, "research")["state"], "claimed")

    def test_02_direct_project_write_fails_snapshot_compare(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "direct-write"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            claimed = claim(project, run_id, worker_id="w1", task_id="research")
            write_artifact(
                project,
                {
                    "id": "brief",
                    "kind": "brief",
                    "schema_version": "1",
                    "run_id": run_id,
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "written outside the claim staging directory",
                },
            )
            with self.assertRaises(LedgerError):
                commit(
                    project,
                    run_id,
                    task_id="research",
                    worker_id="w1",
                    claim_epoch=claimed["claim_epoch"],
                )
            verdict = verify_run(project, run_id, role="researcher", task_id="research")
            self.assertEqual(verdict["status"], "fail")
            self.assertTrue(any(c["id"] == "workspace_integrity" for c in verdict["failing_checks"]))
            self.assertNotEqual(get_task(project, run_id, "research")["state"], "done")

    def test_03_claim_rejects_later_step_before_prerequisites(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "early-claim"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            enqueue(project, run_id, task_id="review", role="researcher", node_id="review")
            with self.assertRaises(LedgerError):
                claim(project, run_id, worker_id="w1", task_id="review")
            self.assertEqual(get_task(project, run_id, "review")["state"], "queued")
            claimed = claim(project, run_id, worker_id="w1", task_id="research")
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed["id"], "research")

    def test_04_human_review_step_requires_named_approval(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "human-gate"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            set_state(project, run_id, "research", "done")
            enqueue(project, run_id, task_id="review", role="researcher", node_id="review")
            claimed = claim(project, run_id, worker_id="w1", task_id="review")
            commit(
                project,
                run_id,
                task_id="review",
                worker_id="w1",
                claim_epoch=claimed["claim_epoch"],
            )
            verdict = verify_run(project, run_id, role="researcher", task_id="review")
            self.assertEqual(verdict["status"], "pass")
            task = get_task(project, run_id, "review")
            self.assertEqual(task["state"], "ready_for_human")

            from cairn.ledger import approve_human

            with self.assertRaises(LedgerError):
                approve_human(project, run_id, task_id="review", approved_by="")
            approved = approve_human(
                project,
                run_id,
                task_id="review",
                approved_by="Thayne",
                reason="irreversible step reviewed",
            )
            self.assertEqual(approved["state"], "done")
            self.assertEqual(approved["approved_by"], "Thayne")

    def test_05_worker_cannot_forge_override_signature(self):
        override = {
            "barrier_id": "join",
            "approved_by": "worker-bot",
            "reason": "self-approved",
            "created_at": "2026-12-31T00:00:00Z",
            "run_id": "r5",
        }
        forged = dict(override)
        forged["signature"] = _legacy_sha256_signature(forged)
        self.assertFalse(verify_override_signature(forged))
        self.assertFalse(barrier_ready(JOIN_TOPOLOGY, "join", set(), overrides=[forged]))

        unsigned = dict(override)
        self.assertFalse(verify_override_signature(unsigned))
        self.assertFalse(barrier_ready(JOIN_TOPOLOGY, "join", set(), overrides=[unsigned]))

        signed = dict(override)
        signed["signature"] = sign_override(signed)
        self.assertTrue(verify_override_signature(signed))
        self.assertTrue(barrier_ready(JOIN_TOPOLOGY, "join", set(), overrides=[signed]))

        previous = os.environ.pop("CAIRN_OVERRIDE_HMAC_KEY")
        try:
            worker_signed = dict(override)
            worker_signed["signature"] = _legacy_sha256_signature(worker_signed)
            self.assertFalse(verify_override_signature(worker_signed))
            with self.assertRaises(Exception):
                sign_override(worker_signed)
        finally:
            os.environ["CAIRN_OVERRIDE_HMAC_KEY"] = previous

        wrong = dict(signed)
        os.environ["CAIRN_OVERRIDE_HMAC_KEY"] = "some-other-key"
        self.assertFalse(verify_override_signature(wrong))
        os.environ["CAIRN_OVERRIDE_HMAC_KEY"] = TEST_OVERRIDE_KEY

    def test_06_failed_commit_rolls_back_moved_files(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "atomic-save"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            claimed = claim(project, run_id, worker_id="w1", task_id="research")
            stage = project.run_dir(run_id) / ".tmp" / str(claimed["claim_epoch"]) / "artifacts"
            stage.mkdir(parents=True, exist_ok=True)
            (stage / "a.json").write_text('{"id":"a"}\n', encoding="utf-8")
            (stage / "b.json").write_text('{"id":"b"}\n', encoding="utf-8")

            real_replace = os.replace
            calls = {"n": 0}

            def boom(src, dst):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise OSError("disk full")
                return real_replace(src, dst)

            with patch("cairn.ledger.os.replace", side_effect=boom):
                with self.assertRaises(OSError):
                    commit(
                        project,
                        run_id,
                        task_id="research",
                        worker_id="w1",
                        claim_epoch=claimed["claim_epoch"],
                    )

            self.assertFalse((project.root / "artifacts" / "a.json").exists())
            self.assertFalse((project.root / "artifacts" / "b.json").exists())
            self.assertEqual(get_task(project, run_id, "research")["state"], "claimed")
            self.assertTrue((stage / "a.json").exists())
            self.assertTrue((stage / "b.json").exists())

    def test_07_concurrent_quota_spend_is_atomic(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            dump_json(
                project.root / "state" / "quotas.json",
                {"schema_version": "1", "quotas": [{"id": "daily", "limit": 1, "window": "day", "events": []}]},
            )
            ctx = multiprocessing.get_context("spawn")
            for trial in range(12):
                dump_json(
                    project.root / "state" / "quotas.json",
                    {"schema_version": "1", "quotas": [{"id": "daily", "limit": 1, "window": "day", "events": []}]},
                )
                queue = ctx.Queue()
                procs = [
                    ctx.Process(
                        target=_consume_quota_worker,
                        args=(str(project.root), "daily", f"run-{trial}-{i}", queue),
                    )
                    for i in range(6)
                ]
                for proc in procs:
                    proc.start()
                for proc in procs:
                    proc.join(timeout=30)
                    self.assertEqual(proc.exitcode, 0)

                outcomes = [queue.get(timeout=5) for _ in procs]
                oks = [row for row in outcomes if row[0] == "ok"]
                errors = [row for row in outcomes if row[0] == "error"]
                self.assertEqual(errors, [], outcomes)
                self.assertEqual(len(oks), 1, outcomes)
                status = check_quota(project, "daily", n=1)
                self.assertEqual(status["used"], 1)
                self.assertFalse(status["allowed"])

            dump_json(
                project.root / "state" / "quotas.json",
                {"schema_version": "1", "quotas": [{"id": "daily", "limit": 1, "window": "day", "events": []}]},
            )
            results: list[str] = []
            lock = threading.Lock()

            def worker(name: str) -> None:
                try:
                    consume_quota(project, "daily", n=1, run_id=name)
                    with lock:
                        results.append("ok")
                except QuotaError:
                    with lock:
                        results.append("denied")
                except Exception as exc:
                    with lock:
                        results.append(f"error:{type(exc).__name__}:{exc}")

            threads = [threading.Thread(target=worker, args=(f"t{i}",)) for i in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual([row for row in results if row.startswith("error:")], [])
            self.assertEqual(results.count("ok"), 1)
            self.assertEqual(check_quota(project, "daily")["used"], 1)

    def test_verify_fails_when_action_inputs_are_stale(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            notes_hash = content_digest({"id": "notes", "kind": "note", "body": "The cairn marks the pass."})
            write_artifact(
                project,
                {
                    "id": "brief",
                    "kind": "brief",
                    "schema_version": "1",
                    "run_id": "r1",
                    "produced_by": "researcher",
                    "input_hashes": {"notes": notes_hash},
                    "status": "ready",
                    "body": "Brief citing the cairn.",
                },
            )
            write_artifact(
                project,
                {
                    "id": "notes",
                    "kind": "note",
                    "schema_version": "1",
                    "run_id": "seed",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "Customer replied: the spring is closed.",
                },
            )
            findings = check_staleness(project)
            self.assertTrue(findings)
            run_id = "stale-action"
            init_ledger(project, run_id)
            verdict = verify_run(project, run_id)
            self.assertEqual(verdict["status"], "fail")
            self.assertTrue(any(c["id"] == "staleness" for c in verdict["failing_checks"]))

    def test_human_review_cannot_commit_directly_to_done(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "no-skip-human"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="research", role="researcher", node_id="research")
            set_state(project, run_id, "research", "done")
            enqueue(project, run_id, task_id="review", role="researcher", node_id="review")
            claimed = claim(project, run_id, worker_id="w1", task_id="review")
            with self.assertRaises(LedgerError):
                commit(
                    project,
                    run_id,
                    task_id="review",
                    worker_id="w1",
                    claim_epoch=claimed["claim_epoch"],
                    next_state="done",
                )
            self.assertEqual(get_task(project, run_id, "review")["state"], "claimed")


if __name__ == "__main__":
    unittest.main()
