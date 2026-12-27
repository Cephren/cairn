"""Concurrent claims and TTL split-brain fencing."""

from __future__ import annotations

import multiprocessing
import threading
import time
import unittest
from pathlib import Path

from cairn.errors import FenceError
from cairn.ledger import claim, commit, enqueue, get_task, init_ledger
from tests.helpers import make_project, temp_dir


def _claim_worker(root: str, run_id: str, worker_id: str, queue) -> None:
    from cairn.project import Project

    project = Project(root)
    got = []
    while True:
        task = claim(project, run_id, worker_id=worker_id, role="researcher")
        if task is None:
            break
        got.append(task["id"])
        time.sleep(0.01)
    queue.put(got)


class LedgerConcurrencyTests(unittest.TestCase):
    def test_threaded_claims_never_double_claim(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "race-threads"
            init_ledger(project, run_id)
            for i in range(20):
                enqueue(project, run_id, task_id=f"t{i}", role="researcher", node_id="research")

            claimed: list[str] = []
            lock = threading.Lock()

            def worker(name: str) -> None:
                while True:
                    task = claim(project, run_id, worker_id=name, role="researcher")
                    if task is None:
                        return
                    with lock:
                        claimed.append(task["id"])

            threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(len(claimed), 20)
            self.assertEqual(len(set(claimed)), 20)

    def test_multiprocess_claims_never_double_claim(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "race-procs"
            init_ledger(project, run_id)
            for i in range(16):
                enqueue(project, run_id, task_id=f"p{i}", role="researcher", node_id="research")

            ctx = multiprocessing.get_context("spawn")
            queue = ctx.Queue()
            procs = [
                ctx.Process(target=_claim_worker, args=(str(project.root), run_id, f"proc{i}", queue))
                for i in range(4)
            ]
            for p in procs:
                p.start()
            for p in procs:
                p.join(timeout=30)
                self.assertEqual(p.exitcode, 0)

            claimed: list[str] = []
            while not queue.empty():
                claimed.extend(queue.get())
            self.assertEqual(len(claimed), 16)
            self.assertEqual(len(set(claimed)), 16)

    def test_ttl_expiry_split_brain_fencing(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            run_id = "fence"
            init_ledger(project, run_id)
            enqueue(project, run_id, task_id="job", role="researcher", node_id="research", ttl_seconds=5)
            t0 = 1_000_000.0
            first = claim(project, run_id, worker_id="slow", task_id="job", ttl_seconds=5, now=t0)
            self.assertIsNotNone(first)
            epoch1 = first["claim_epoch"]

            # TTL expires; a second worker claims a new epoch.
            second = claim(project, run_id, worker_id="fast", task_id="job", ttl_seconds=5, now=t0 + 6)
            self.assertIsNotNone(second)
            self.assertGreater(second["claim_epoch"], epoch1)

            stage = project.run_dir(run_id) / ".tmp" / str(epoch1)
            stage.mkdir(parents=True, exist_ok=True)
            (stage / "late.txt").write_text("stale writer", encoding="utf-8")

            with self.assertRaises(FenceError):
                commit(
                    project,
                    run_id,
                    task_id="job",
                    worker_id="slow",
                    claim_epoch=epoch1,
                    now=t0 + 6,
                )

            live = get_task(project, run_id, "job")
            self.assertEqual(live["claimed_by"], "fast")
            self.assertEqual(live["claim_epoch"], second["claim_epoch"])
            self.assertFalse((project.root / "late.txt").exists())


if __name__ == "__main__":
    unittest.main()
