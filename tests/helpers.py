"""Shared helpers for Cairn tests."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from cairn.artifacts import content_digest, write_artifact
from cairn.iojson import dump_json
from cairn.ledger import init_ledger
from cairn.project import Project

REPO = Path(__file__).resolve().parents[1]
TEST_OVERRIDE_KEY = "cairn-test-override-hmac-key"
os.environ.setdefault("CAIRN_OVERRIDE_HMAC_KEY", TEST_OVERRIDE_KEY)


def make_project(tmp: Path, name: str = "test-cairn") -> Project:
    root = tmp / name
    (root / "roles" / "researcher").mkdir(parents=True)
    (root / "gates").mkdir()
    (root / "artifacts").mkdir()
    (root / "state").mkdir()
    (root / "events").mkdir()
    dump_json(
        root / "MANIFEST",
        {"name": name, "schema_version": "1", "topology": "topology.json"},
    )
    dump_json(
        root / "topology.json",
        {
            "schema_version": "1",
            "nodes": [
                {"id": "research", "kind": "role", "role": "researcher"},
                {"id": "review", "kind": "ready_for_human", "role": "researcher", "irreversible": True},
            ],
            "edges": [
                {"from": "research", "to": "review", "kind": "forward"},
                {
                    "from": "review",
                    "to": "research",
                    "kind": "revision",
                    "max_rounds": 2,
                    "escalate_to": "human",
                },
            ],
        },
    )
    dump_json(
        root / "roles" / "researcher" / "contract.json",
        {
            "role": "researcher",
            "job": "Write a brief from notes.",
            "anti_jobs": ["Do not invent quotes."],
            "inputs": ["notes"],
            "outputs": ["brief"],
            "allowed_write_globs": ["artifacts/brief.json", "artifacts/**"],
            "tools_allowed": ["read", "write"],
            "token_budget": 8000,
            "wake_mode": "claim",
        },
    )
    (root / "roles" / "researcher" / "ROLE.md").write_text("# researcher\n\nWrite the brief.\n", encoding="utf-8")
    (root / "gates" / "always-pass.py").write_text(
        "def check(ctx):\n    return {'status': 'pass', 'tier': 'mechanical', 'failing_checks': [], 'revision_lanes': []}\n",
        encoding="utf-8",
    )
    dump_json(root / "state" / "quotas.json", {"schema_version": "1", "quotas": [{"id": "daily", "limit": 2, "window": "day", "events": []}]})
    project = Project(root)
    notes = {
        "id": "notes",
        "kind": "note",
        "schema_version": "1",
        "run_id": "seed",
        "produced_by": "researcher",
        "input_hashes": {},
        "status": "ready",
        "body": "The cairn marks the pass.",
    }
    write_artifact(project, notes)
    return project


def temp_dir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory()


def copy_example(name: str, dest: Path) -> Path:
    src = REPO / "examples" / name
    target = dest / name
    shutil.copytree(src, target, ignore=shutil.ignore_patterns("runs", "events", "graph.html", "__pycache__"))
    return target
