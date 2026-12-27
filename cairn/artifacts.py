"""Typed artifacts, receipts, hashing, and staleness."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cairn.errors import ValidationError
from cairn.hashing import sha256_canonical, sha256_file, sha256_text
from cairn.iojson import dump_json, load_json
from cairn.project import Project
from cairn.schema import validate_or_raise

STANDARD_KINDS = {"document", "dataset", "note", "brief", "draft", "quote_set"}


def parse_iso(ts: str) -> datetime:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def artifact_path(project: Project, artifact_id: str) -> Path:
    return project.artifacts_dir / f"{artifact_id}.json"


def load_artifact(project: Project, artifact_id: str) -> dict[str, Any]:
    path = artifact_path(project, artifact_id)
    if not path.exists():
        raise ValidationError(f"artifact not found: {artifact_id}")
    data = load_json(path)
    validate_artifact(project, data)
    return data


def list_artifacts(project: Project) -> list[dict[str, Any]]:
    if not project.artifacts_dir.is_dir():
        return []
    items = []
    for path in sorted(project.artifacts_dir.glob("*.json")):
        data = load_json(path)
        validate_artifact(project, data)
        items.append(data)
    return items


def content_digest(artifact: dict[str, Any]) -> str:
    kind = artifact.get("kind")
    if kind == "external_ref":
        payload = {
            "uri": artifact["uri"],
            "observed_at": artifact["observed_at"],
            "etag_or_sha256": artifact["etag_or_sha256"],
            "ttl_seconds": artifact["ttl_seconds"],
        }
        return sha256_canonical(payload)
    if kind == "detached_media":
        payload = {
            "remote_uri": artifact["remote_uri"],
            "byte_size": artifact["byte_size"],
            "sha256": artifact["sha256"],
        }
        return sha256_canonical(payload)
    body = artifact.get("body", "")
    if not isinstance(body, str):
        return sha256_canonical(body)
    return sha256_text(body)


def validate_artifact(project: Project, artifact: dict[str, Any]) -> None:
    validate_or_raise(
        artifact,
        project.schemas.get("artifact.schema.json"),
        registry=project.schemas,
        label=f"artifact {artifact.get('id', '?')}",
    )
    kind = artifact["kind"]
    if kind == "external_ref":
        for key in ("uri", "observed_at", "etag_or_sha256", "ttl_seconds"):
            if key not in artifact:
                raise ValidationError(f"external_ref missing {key}")
    elif kind == "detached_media":
        for key in ("remote_uri", "byte_size", "sha256"):
            if key not in artifact:
                raise ValidationError(f"detached_media missing {key}")
        local = artifact.get("local_path")
        if local:
            path = project.root / local
            if path.exists():
                digest = sha256_file(path)
                if digest != artifact["sha256"]:
                    raise ValidationError(
                        f"detached_media {artifact['id']} local sha256 mismatch"
                    )
                size = path.stat().st_size
                if size != artifact["byte_size"]:
                    raise ValidationError(
                        f"detached_media {artifact['id']} local byte_size mismatch"
                    )
    expected = content_digest(artifact)
    recorded = artifact.get("content_sha256")
    if recorded and recorded != expected:
        raise ValidationError(
            f"artifact {artifact['id']} content_sha256 mismatch: {recorded} != {expected}"
        )


def write_artifact(project: Project, artifact: dict[str, Any]) -> Path:
    artifact = dict(artifact)
    artifact.setdefault("schema_version", "1")
    artifact.setdefault("status", "ready")
    artifact.setdefault("input_hashes", {})
    artifact["content_sha256"] = content_digest(artifact)
    validate_artifact(project, artifact)
    path = artifact_path(project, artifact["id"])
    dump_json(path, artifact)
    return path


def current_hash(project: Project, artifact_id: str) -> str:
    artifact = load_artifact(project, artifact_id)
    return artifact.get("content_sha256") or content_digest(artifact)


def check_detached_media_before_cleanup(project: Project, artifact: dict[str, Any]) -> None:
    if artifact.get("kind") != "detached_media":
        raise ValidationError("not a detached_media receipt")
    local = artifact.get("local_path")
    if not local:
        raise ValidationError("detached_media has no local_path to verify")
    path = project.root / local
    if not path.exists():
        raise ValidationError(f"local media missing before cleanup: {local}")
    if sha256_file(path) != artifact["sha256"]:
        raise ValidationError("local media sha256 does not match receipt")
    if path.stat().st_size != artifact["byte_size"]:
        raise ValidationError("local media byte_size does not match receipt")


def external_ref_expired(artifact: dict[str, Any], now: datetime | None = None) -> bool:
    if artifact.get("kind") != "external_ref":
        return False
    now = now or datetime.now(timezone.utc)
    observed = parse_iso(artifact["observed_at"])
    ttl = int(artifact["ttl_seconds"])
    return (now - observed).total_seconds() > ttl


def check_staleness(
    project: Project,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return stale findings for artifacts whose inputs drifted or receipts expired."""
    now = now or datetime.now(timezone.utc)
    findings: list[dict[str, Any]] = []
    artifacts = {a["id"]: a for a in list_artifacts(project)}
    for artifact in artifacts.values():
        pinned = artifact.get("freshness") == "pinned"
        if artifact.get("kind") == "external_ref" and external_ref_expired(artifact, now=now):
            if not pinned:
                findings.append(
                    {
                        "artifact_id": artifact["id"],
                        "reason": "external_ref_ttl",
                        "uri": artifact["uri"],
                    }
                )
        if pinned:
            continue
        for input_id, expected in (artifact.get("input_hashes") or {}).items():
            source = artifacts.get(input_id)
            if source is None:
                findings.append(
                    {
                        "artifact_id": artifact["id"],
                        "reason": "missing_input",
                        "input_id": input_id,
                    }
                )
                continue
            if source.get("freshness") == "pinned":
                continue
            actual = source.get("content_sha256") or content_digest(source)
            if actual != expected:
                findings.append(
                    {
                        "artifact_id": artifact["id"],
                        "reason": "input_hash_mismatch",
                        "input_id": input_id,
                        "expected": expected,
                        "actual": actual,
                    }
                )
    return findings
