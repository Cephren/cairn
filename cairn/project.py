"""Cairn project discovery and MANIFEST loading."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cairn.errors import ValidationError
from cairn.iojson import load_json
from cairn.schema import SchemaRegistry, validate_or_raise

SLUG_PATTERN = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"


def find_schemas_dir(start: Path | None = None) -> Path:
    here = Path(__file__).resolve().parent.parent / "schemas"
    if here.is_dir():
        return here
    if start is not None:
        candidate = Path(start) / "schemas"
        if candidate.is_dir():
            return candidate
    raise ValidationError("schemas/ directory not found")


def load_manifest(root: Path) -> dict[str, Any]:
    path = root / "MANIFEST"
    if not path.exists():
        alt = root / "MANIFEST.json"
        if alt.exists():
            path = alt
        else:
            raise ValidationError(f"MANIFEST not found in {root}")
    data = load_json(path)
    registry = SchemaRegistry(find_schemas_dir(root))
    validate_or_raise(data, registry.get("manifest.schema.json"), registry=registry, label="MANIFEST")
    return data


class Project:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.manifest = load_manifest(self.root)
        self.schemas = SchemaRegistry(find_schemas_dir(self.root))

    @property
    def roles_dir(self) -> Path:
        return self.root / self.manifest.get("roles_dir", "roles")

    @property
    def artifacts_dir(self) -> Path:
        return self.root / self.manifest.get("artifacts_dir", "artifacts")

    @property
    def gates_dir(self) -> Path:
        return self.root / self.manifest.get("gates_dir", "gates")

    @property
    def runs_dir(self) -> Path:
        return self.root / self.manifest.get("runs_dir", "runs")

    @property
    def state_dir(self) -> Path:
        return self.root / self.manifest.get("state_dir", "state")

    @property
    def events_dir(self) -> Path:
        return self.root / self.manifest.get("events_dir", "events")

    @property
    def topology_path(self) -> Path:
        return self.root / self.manifest.get("topology", "topology.json")

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def ledger_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "ledger.db"
