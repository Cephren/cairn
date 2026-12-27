"""Git-synced immutable per-event export/import (`events/<ulid>.json`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cairn.iojson import dump_json, load_json
from cairn.ledger import connect, list_events
from cairn.project import Project


def export_events(project: Project, run_id: str) -> list[Path]:
    project.events_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for event in list_events(project, run_id):
        path = project.events_dir / f"{event['ulid']}.json"
        if path.exists():
            continue
        dump_json(path, event)
        written.append(path)
    return written


def import_events(project: Project, run_id: str) -> int:
    if not project.events_dir.is_dir():
        return 0
    conn = connect(project.ledger_path(run_id))
    imported = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        for path in sorted(project.events_dir.glob("*.json")):
            event = load_json(path)
            if event.get("run_id") != run_id:
                continue
            existing = conn.execute(
                "SELECT 1 FROM events WHERE ulid = ?", (event["ulid"],)
            ).fetchone()
            if existing:
                continue
            import json

            conn.execute(
                "INSERT INTO events(ulid, run_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    event["ulid"],
                    event["run_id"],
                    event["kind"],
                    json.dumps(event["payload"], sort_keys=True),
                    event["created_at"],
                ),
            )
            imported += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return imported


def load_exported_event(path: Path) -> dict[str, Any]:
    return load_json(path)
