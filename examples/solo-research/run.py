#!/usr/bin/env python3
"""Run the solo-research example end-to-end through the Cairn CLI."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

from cairn.artifacts import content_digest, write_artifact  # noqa: E402
from cairn.iojson import dump_json, load_json  # noqa: E402
from cairn.project import Project  # noqa: E402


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
    brief = ROOT / "artifacts" / "research-brief.json"
    if brief.exists():
        brief.unlink()
    graph = ROOT / "graph.html"
    if graph.exists():
        graph.unlink()


CANONICAL_SOURCE_BODY = (
    "Field notes: the ridge trail stays open after first frost. "
    "Cairns mark the last reliable water."
)


def seed_source() -> str:
    project = Project(ROOT)
    artifact = {
        "id": "source-notes",
        "kind": "note",
        "schema_version": "1",
        "run_id": "seed",
        "produced_by": "researcher",
        "input_hashes": {},
        "status": "ready",
        "body": CANONICAL_SOURCE_BODY,
    }
    write_artifact(project, artifact)
    return content_digest(artifact)


def main() -> int:
    reset_runtime()
    source_hash = seed_source()
    run_id = "solo-1"

    print(cairn("validate").stdout.strip())
    cairn("ledger", "init", "--run", run_id)
    cairn("ledger", "enqueue", "--run", run_id, "--task", "research", "--role", "researcher", "--node", "research")
    claim = json.loads(cairn("ledger", "claim", "--run", run_id, "--worker", "solo", "--role", "researcher").stdout)
    epoch = claim["claim_epoch"]
    slice_bundle = json.loads(
        cairn("slice", "--role", "researcher", "--run", run_id, "--task", "research").stdout
    )
    if "source-notes" not in slice_bundle["input_hashes"]:
        raise SystemExit("slice missing source-notes hash")
    if slice_bundle["input_hashes"]["source-notes"] != source_hash:
        raise SystemExit("slice input hash mismatch")

    quote = "Cairns mark the last reliable water."
    brief = {
        "id": "research-brief",
        "kind": "brief",
        "schema_version": "1",
        "run_id": run_id,
        "produced_by": "researcher",
        "input_hashes": {"source-notes": source_hash},
        "status": "ready",
        "body": f"Water report: {quote} The ridge remains passable.",
        "quotes": [{"text": quote, "source_id": "source-notes", "check_id": "quote-water"}],
    }
    brief["content_sha256"] = content_digest(brief)
    stage = ROOT / "runs" / run_id / ".tmp" / str(epoch) / "artifacts"
    stage.mkdir(parents=True, exist_ok=True)
    dump_json(stage / "research-brief.json", brief)

    cairn(
        "ledger",
        "commit",
        "--run",
        run_id,
        "--task",
        "research",
        "--worker",
        "solo",
        "--epoch",
        str(epoch),
    )
    verdict = json.loads(
        cairn("verify", "--run", run_id, "--role", "researcher", "--task", "research").stdout
    )
    if verdict["status"] != "pass":
        raise SystemExit(f"expected pass, got {verdict}")

    # Mutate the source so staleness detection fires.
    project = Project(ROOT)
    source = load_json(ROOT / "artifacts" / "source-notes.json")
    source["body"] = source["body"] + " Note: the spring is now marked closed."
    write_artifact(project, source)
    stale = cairn("ledger", "check-staleness", check=False)
    findings = json.loads(stale.stdout)
    if not any(f.get("artifact_id") == "research-brief" for f in findings):
        raise SystemExit(f"expected research-brief staleness, got {findings}")

    cairn("graph", "--run", run_id, "--out", str(ROOT / "graph.html"))
    print("solo-research example: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
