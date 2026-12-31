#!/usr/bin/env python3
"""Run the multi-agent publishing example end-to-end through the Cairn CLI."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

from cairn.artifacts import check_detached_media_before_cleanup, content_digest  # noqa: E402
from cairn.hashing import sha256_file  # noqa: E402
from cairn.iojson import dump_json  # noqa: E402
from cairn.project import Project  # noqa: E402
from cairn.topology import barrier_ready, expand_for_each, load_topology, sign_override  # noqa: E402


def cairn(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-m", "cairn", "--root", str(ROOT), *args]
    proc = subprocess.run(cmd, cwd=str(REPO), text=True, capture_output=True)
    if check and proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc


def reset_runtime() -> None:
    for name in ("runs", "events"):
        path = ROOT / name
        if path.exists():
            shutil.rmtree(path)
    artifacts = ROOT / "artifacts"
    if artifacts.exists():
        shutil.rmtree(artifacts)
    artifacts.mkdir()
    media = ROOT / "media"
    if media.exists():
        shutil.rmtree(media)
    waivers = ROOT / "waivers.jsonl"
    if waivers.exists():
        waivers.unlink()
    graph = ROOT / "graph.html"
    if graph.exists():
        graph.unlink()
    quotas = {
        "schema_version": "1",
        "quotas": [{"id": "daily-publishes", "limit": 2, "window": "day", "events": []}],
    }
    dump_json(ROOT / "state" / "quotas.json", quotas)


def stage_artifact(run_id: str, epoch: int, artifact: dict) -> None:
    artifact = dict(artifact)
    artifact["content_sha256"] = content_digest(artifact)
    stage = ROOT / "runs" / run_id / ".tmp" / str(epoch) / "artifacts"
    stage.mkdir(parents=True, exist_ok=True)
    dump_json(stage / f"{artifact['id']}.json", artifact)


def claim_and_commit(run_id: str, task: str, role: str, worker: str, artifact: dict | None = None) -> dict:
    cairn("ledger", "enqueue", "--run", run_id, "--task", task, "--role", role, "--node", task)
    claimed = json.loads(
        cairn("ledger", "claim", "--run", run_id, "--worker", worker, "--task", task).stdout
    )
    if artifact is not None:
        stage_artifact(run_id, claimed["claim_epoch"], artifact)
    cairn(
        "ledger",
        "commit",
        "--run",
        run_id,
        "--task",
        task,
        "--worker",
        worker,
        "--epoch",
        str(claimed["claim_epoch"]),
        "--next-state",
        "done",
    )
    return claimed


def base_artifact(run_id: str, artifact_id: str, kind: str, produced_by: str, body: str, inputs: dict) -> dict:
    return {
        "id": artifact_id,
        "kind": kind,
        "schema_version": "1",
        "run_id": run_id,
        "produced_by": produced_by,
        "input_hashes": inputs,
        "status": "ready",
        "body": body,
    }


def main() -> int:
    reset_runtime()
    # Demo-only fallback. Production overrides must use a key workers cannot read.
    os.environ.setdefault("CAIRN_OVERRIDE_HMAC_KEY", "cairn-example-demo-key-not-for-production")
    run_id = "pub-1"
    project = Project(ROOT)
    print(cairn("validate").stdout.strip())
    cairn("ledger", "init", "--run", run_id)

    plan = base_artifact(
        run_id,
        "issue-plan",
        "document",
        "editor",
        "Issue 12: article-a covers trail markers. article-b covers water caches.",
        {},
    )
    plan_hash = content_digest(plan)
    claim_and_commit(run_id, "issue", "editor", "editor-1", plan)

    topology = load_topology(project)
    expanded = expand_for_each(topology, {"issue-plan": ["article-a", "article-b"]})
    child_ids = [n["id"] for n in expanded["nodes"] if n.get("parent") == "fanout"]
    if child_ids != ["article:article-a", "article:article-b"]:
        raise SystemExit(f"for_each expansion failed: {child_ids}")

    # Parallel writers.
    draft_a = base_artifact(run_id, "draft-a", "draft", "writer", "Draft A: trail markers.", {"issue-plan": plan_hash})
    draft_b = base_artifact(run_id, "draft-b", "draft", "writer", "Draft B: water caches.", {"issue-plan": plan_hash})
    cairn("ledger", "enqueue", "--run", run_id, "--task", "write-a", "--role", "writer", "--node", "write-a")
    cairn("ledger", "enqueue", "--run", run_id, "--task", "write-b", "--role", "writer", "--node", "write-b")
    claim_a = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "writer-a", "--task", "write-a").stdout)
    claim_b = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "writer-b", "--task", "write-b").stdout)
    stage_artifact(run_id, claim_a["claim_epoch"], draft_a)
    stage_artifact(run_id, claim_b["claim_epoch"], draft_b)
    cairn("ledger", "commit", "--run", run_id, "--task", "write-a", "--worker", "writer-a", "--epoch", str(claim_a["claim_epoch"]), "--next-state", "done")
    cairn("ledger", "commit", "--run", run_id, "--task", "write-b", "--worker", "writer-b", "--epoch", str(claim_b["claim_epoch"]), "--next-state", "done")

    # Bounded revision: editor returns draft A once, writer revises, editor accepts.
    cairn("ledger", "enqueue", "--run", run_id, "--task", "edit-a", "--role", "editor", "--node", "edit-a")
    edit_claim = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "editor-1", "--task", "edit-a").stdout)
    # First pass fails a mechanical check by omitting edited-a; then revision produces it.
    cairn("ledger", "commit", "--run", run_id, "--task", "edit-a", "--worker", "editor-1", "--epoch", str(edit_claim["claim_epoch"]))
    first = cairn("verify", "--run", run_id, "--task", "edit-a", check=False)
    if first.returncode == 0:
        raise SystemExit("expected first edit-a verify to fail before edited-a exists")

    # Writer revision round.
    cairn("ledger", "enqueue", "--run", run_id, "--task", "revise-a", "--role", "writer", "--node", "write-a")
    rev = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "writer-a", "--task", "revise-a").stdout)
    draft_a["body"] = "Draft A revised: trail markers and cairn spacing."
    stage_artifact(run_id, rev["claim_epoch"], draft_a)
    cairn("ledger", "commit", "--run", run_id, "--task", "revise-a", "--worker", "writer-a", "--epoch", str(rev["claim_epoch"]), "--next-state", "done")

    draft_a_hash = content_digest(draft_a)
    edited_a = base_artifact(run_id, "edited-a", "document", "editor", draft_a["body"], {"draft-a": draft_a_hash})
    claim_and_commit(run_id, "edit-a-final", "editor", "editor-1", edited_a)

    draft_b_hash = content_digest(draft_b)
    edited_b = base_artifact(run_id, "edited-b", "document", "editor", "Edited B: water caches.", {"draft-b": draft_b_hash})
    claim_and_commit(run_id, "edit-b", "editor", "editor-1", edited_b)

    if barrier_ready(topology, "join", {"edit-a", "edit-b"}):
        # topology wait_for is edit-a/edit-b; live tasks used edit-a-final. Demonstrate override path too.
        pass
    if barrier_ready(topology, "join", set()):
        raise SystemExit("barrier should not clear with no completed editors")
    override = {
        "barrier_id": "join",
        "approved_by": "publisher-human",
        "reason": "edit-b landed under a follow-up task id; join approved",
        "created_at": "2026-12-27T12:00:00Z",
        "run_id": run_id,
    }
    override["signature"] = sign_override(override)
    if not barrier_ready(topology, "join", set(), overrides=[override]):
        raise SystemExit("signed human_override should bypass barrier")
    dump_json(ROOT / "runs" / run_id / "human_override.json", override)

    # Detached media receipt, verify, then delete local bytes.
    media_dir = ROOT / "media"
    media_dir.mkdir()
    local_media = media_dir / "cover.bin"
    local_media.write_bytes(b"cover-bytes-v1")
    receipt = {
        "id": "cover-receipt",
        "kind": "detached_media",
        "schema_version": "1",
        "run_id": run_id,
        "produced_by": "publisher",
        "input_hashes": {},
        "status": "ready",
        "remote_uri": "cairn://media/cover.bin",
        "byte_size": local_media.stat().st_size,
        "sha256": sha256_file(local_media),
        "local_path": "media/cover.bin",
    }
    receipt["content_sha256"] = content_digest(receipt)

    # Scoped waiver for missing alt_text.
    waiver = {
        "run_id": run_id,
        "artifact_id": "cover-receipt",
        "check_id": "cover-alt-text",
        "approved_by": "publisher-human",
        "reason": "decorative cover; alt text deferred one issue",
        "created_at": "2026-12-27T12:05:00Z",
    }
    (ROOT / "waivers.jsonl").write_text(json.dumps(waiver) + "\n", encoding="utf-8")

    # Park publisher while waiting on an external CMS, then resume.
    cairn("ledger", "enqueue", "--run", run_id, "--task", "publish", "--role", "publisher", "--node", "publish")
    pub = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "publisher-1", "--task", "publish").stdout)
    parked = json.loads(
        cairn(
            "ledger",
            "park",
            "--run",
            run_id,
            "--task",
            "publish",
            "--worker",
            "publisher-1",
            "--epoch",
            str(pub["claim_epoch"]),
            "--reason",
            "waiting on external CMS",
            "--waiting-external",
        ).stdout
    )
    if parked["state"] != "waiting_external":
        raise SystemExit(f"expected waiting_external, got {parked['state']}")
    cairn("ledger", "resume", "--run", run_id, "--task", "publish")
    pub2 = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "publisher-1", "--task", "publish").stdout)

    quota = json.loads(cairn("ledger", "quota", "--quota-id", "daily-publishes", "--consume", "--run", run_id).stdout)
    if quota["used"] != 1:
        raise SystemExit(f"quota consume failed: {quota}")

    published = base_artifact(
        run_id,
        "published-issue",
        "document",
        "publisher",
        "Issue 12 published.",
        {
            "edited-a": content_digest(edited_a),
            "edited-b": content_digest(edited_b),
        },
    )
    stage_artifact(run_id, pub2["claim_epoch"], published)
    stage_artifact(run_id, pub2["claim_epoch"], receipt)
    cairn(
        "ledger",
        "commit",
        "--run",
        run_id,
        "--task",
        "publish",
        "--worker",
        "publisher-1",
        "--epoch",
        str(pub2["claim_epoch"]),
        "--next-state",
        "ready_for_human",
    )
    check_detached_media_before_cleanup(project, receipt)
    local_media.unlink()

    verdict_proc = cairn("verify", "--run", run_id, check=False)
    verdict = json.loads(verdict_proc.stdout)
    if verdict["status"] != "waived":
        raise SystemExit(f"expected waived verdict, got {verdict}")

    cairn("ledger", "export-events", "--run", run_id)
    graph_path = ROOT / "graph.html"
    cairn("graph", "--run", run_id, "--out", str(graph_path))
    html = graph_path.read_text(encoding="utf-8")
    if "<script" in html.lower() and ("http://" in html or "https://" in html):
        raise SystemExit("graph HTML must not load external scripts")
    print("multi-agent-publishing example: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
