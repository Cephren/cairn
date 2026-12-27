"""Cross-run windowed quota tracker stored in state/quotas.json."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from cairn.errors import QuotaError, ValidationError
from cairn.iojson import dump_json, load_json
from cairn.project import Project
from cairn.schema import validate_or_raise

WINDOW_SECONDS = {
    "hour": 3600,
    "day": 86400,
    "week": 604800,
}


def quotas_path(project: Project) -> Path:
    return project.state_dir / "quotas.json"


def load_quotas(project: Project) -> dict[str, Any]:
    path = quotas_path(project)
    if not path.exists():
        data = {"schema_version": "1", "quotas": []}
        dump_json(path, data)
        return data
    data = load_json(path)
    validate_or_raise(
        data,
        project.schemas.get("quota.schema.json"),
        registry=project.schemas,
        label="quotas",
    )
    return data


def save_quotas(project: Project, data: dict[str, Any]) -> None:
    dump_json(quotas_path(project), data)


def _window_seconds(quota: dict[str, Any]) -> int:
    if "window_seconds" in quota:
        return int(quota["window_seconds"])
    window = quota.get("window", "day")
    if window not in WINDOW_SECONDS:
        raise ValidationError(f"unknown quota window {window}")
    return WINDOW_SECONDS[window]


def _prune(quota: dict[str, Any], now: float) -> None:
    horizon = now - _window_seconds(quota)
    quota["events"] = [e for e in quota.get("events", []) if e["at"] > horizon]


def find_quota(data: dict[str, Any], quota_id: str) -> dict[str, Any]:
    for quota in data.get("quotas", []):
        if quota["id"] == quota_id:
            return quota
    raise ValidationError(f"unknown quota {quota_id}")


def check_quota(project: Project, quota_id: str, n: int = 1, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    data = load_quotas(project)
    quota = find_quota(data, quota_id)
    _prune(quota, now)
    used = sum(int(e.get("n", 1)) for e in quota.get("events", []))
    remaining = int(quota["limit"]) - used
    return {
        "id": quota_id,
        "limit": quota["limit"],
        "used": used,
        "remaining": remaining,
        "allowed": remaining >= n,
        "window": quota.get("window", "day"),
    }


def consume_quota(
    project: Project,
    quota_id: str,
    n: int = 1,
    *,
    run_id: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    data = load_quotas(project)
    quota = find_quota(data, quota_id)
    _prune(quota, now)
    used = sum(int(e.get("n", 1)) for e in quota.get("events", []))
    if used + n > int(quota["limit"]):
        raise QuotaError(
            f"quota {quota_id} exceeded: used {used} + {n} > limit {quota['limit']}"
        )
    quota.setdefault("events", []).append({"at": now, "n": n, "run_id": run_id})
    save_quotas(project, data)
    return check_quota(project, quota_id, n=0, now=now)


def upsert_quota(project: Project, quota: dict[str, Any]) -> None:
    data = load_quotas(project)
    existing = [q for q in data.get("quotas", []) if q["id"] != quota["id"]]
    quota.setdefault("events", [])
    existing.append(quota)
    data["quotas"] = existing
    save_quotas(project, data)
