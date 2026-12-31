"""Cross-run windowed quota tracker stored in state/quotas.json."""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from cairn.errors import QuotaError, ValidationError
from cairn.iojson import dump_json, load_json
from cairn.project import Project
from cairn.schema import validate_or_raise

WINDOW_SECONDS = {
    "hour": 3600,
    "day": 86400,
    "week": 604800,
}

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]


def quotas_path(project: Project) -> Path:
    return project.state_dir / "quotas.json"


def _lock_path(project: Project) -> Path:
    return project.state_dir / "quotas.json.lock"


@contextmanager
def quota_lock(project: Project) -> Iterator[None]:
    project.state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = _lock_path(project)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:  # pragma: no cover - Windows fallback
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
            else:  # pragma: no cover - Windows fallback
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)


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


def _status(quota: dict[str, Any], quota_id: str, n: int) -> dict[str, Any]:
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


def check_quota(project: Project, quota_id: str, n: int = 1, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    with quota_lock(project):
        data = load_quotas(project)
        quota = find_quota(data, quota_id)
        _prune(quota, now)
        return _status(quota, quota_id, n)


def consume_quota(
    project: Project,
    quota_id: str,
    n: int = 1,
    *,
    run_id: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    with quota_lock(project):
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
        return _status(quota, quota_id, 0)


def upsert_quota(project: Project, quota: dict[str, Any]) -> None:
    with quota_lock(project):
        data = load_quotas(project)
        existing = [q for q in data.get("quotas", []) if q["id"] != quota["id"]]
        quota.setdefault("events", [])
        existing.append(quota)
        data["quotas"] = existing
        save_quotas(project, data)
