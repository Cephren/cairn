"""Workspace snapshots used to detect writes that bypass the claim flow."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cairn.hashing import sha256_file
from cairn.iojson import dump_json, load_json
from cairn.project import Project

RUNTIME_PREFIXES = (
    "runs/",
    "events/",
    "state/",
    ".git/",
)
RUNTIME_NAMES = {
    "AGENTS.md",
    "graph.html",
    "waivers.jsonl",
}
RUNTIME_PARTS = {"__pycache__"}


def _ignored(rel: str) -> bool:
    if rel in RUNTIME_NAMES:
        return True
    if any(rel == prefix[:-1] or rel.startswith(prefix) for prefix in RUNTIME_PREFIXES):
        return True
    parts = Path(rel).parts
    return any(part in RUNTIME_PARTS or part.endswith(".pyc") for part in parts)


def snapshot_workspace(project: Project) -> dict[str, str]:
    files: dict[str, str] = {}
    root = project.root
    if not root.is_dir():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if _ignored(rel):
            continue
        files[rel] = sha256_file(path)
    return files


def snapshot_dir(project: Project, run_id: str) -> Path:
    path = project.run_dir(run_id) / "snapshots"
    path.mkdir(parents=True, exist_ok=True)
    return path


def init_snapshot_path(project: Project, run_id: str) -> Path:
    return snapshot_dir(project, run_id) / "init.json"


def claim_snapshot_path(project: Project, run_id: str, task_id: str, claim_epoch: int) -> Path:
    safe_task = task_id.replace("/", "_")
    return snapshot_dir(project, run_id) / f"claim-{safe_task}-{claim_epoch}.json"


def write_snapshot(path: Path, snapshot: dict[str, str]) -> None:
    dump_json(path, {"files": snapshot})


def read_snapshot(path: Path) -> dict[str, str] | None:
    if not path.exists():
        return None
    data = load_json(path)
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return None
    return {str(k): str(v) for k, v in files.items()}


def changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    changed = []
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) != after.get(rel):
            changed.append(rel)
    return changed


def unauthorized_changes(
    before: dict[str, str],
    after: dict[str, str],
    allowed_paths: set[str],
) -> list[str]:
    allowed = {p.replace("\\", "/") for p in allowed_paths}
    return [rel for rel in changed_paths(before, after) if rel not in allowed]


def integrity_findings(paths: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "id": "workspace_integrity",
            "path": path,
            "artifact_id": "",
            "detail": f"{path} changed outside an approved claim commit",
        }
        for path in paths
    ]
