"""Compile L0 + L1 + L1.5 + L2 context slices and enforce token budgets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cairn.agents import render_agents_md
from cairn.artifacts import load_artifact
from cairn.errors import SliceError, ValidationError
from cairn.iojson import dump_json, load_jsonl
from cairn.ledger import get_task
from cairn.project import Project
from cairn.roles import load_contract, load_role_md
from cairn.schema import validate_or_raise
from cairn.tokens import DECISIONS_TOKEN_CAP, estimate_tokens


def load_decisions(project: Project) -> list[dict[str, Any]]:
    path = project.root / "decisions.jsonl"
    rows = load_jsonl(path)
    schema = project.schemas.get("decision.schema.json")
    for row in rows:
        validate_or_raise(row, schema, registry=project.schemas, label="decision")
    return rows


def render_decisions(decisions: list[dict[str, Any]]) -> str:
    if not decisions:
        return "No active decisions.\n"
    lines = ["# Active decisions (L1.5)", ""]
    for row in decisions:
        lines.append(f"- `{row['id']}`: {row['text']}")
    text = "\n".join(lines) + "\n"
    tokens = estimate_tokens(text)
    if tokens > DECISIONS_TOKEN_CAP:
        raise SliceError(
            f"L1.5 Active Decisions estimate {tokens} tokens; cap is {DECISIONS_TOKEN_CAP}"
        )
    return text


def _media_manifest(artifact: dict[str, Any]) -> dict[str, Any]:
    kind = artifact.get("kind")
    if kind == "detached_media":
        return {
            "id": artifact["id"],
            "kind": kind,
            "remote_uri": artifact["remote_uri"],
            "byte_size": artifact["byte_size"],
            "sha256": artifact["sha256"],
            "local_path": artifact.get("local_path"),
        }
    if kind == "external_ref":
        return {
            "id": artifact["id"],
            "kind": kind,
            "uri": artifact["uri"],
            "observed_at": artifact["observed_at"],
            "etag_or_sha256": artifact["etag_or_sha256"],
            "ttl_seconds": artifact["ttl_seconds"],
        }
    body = artifact.get("body", "")
    binary = artifact.get("media_type", "").startswith(("image/", "audio/", "video/"))
    if binary:
        return {
            "id": artifact["id"],
            "kind": kind,
            "path": artifact.get("local_path"),
            "media_type": artifact.get("media_type"),
            "content_sha256": artifact.get("content_sha256"),
        }
    return {
        "id": artifact["id"],
        "kind": kind,
        "content_sha256": artifact.get("content_sha256"),
        "body": body,
    }


def prior_gate_failures(project: Project, run_id: str, task_id: str) -> list[dict[str, Any]]:
    verdict_path = project.run_dir(run_id) / "verdict.json"
    if not verdict_path.exists():
        return []
    verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    failures = []
    if verdict.get("status") in {"fail", "blocked"}:
        failures.append(verdict)
    task_verdict = project.run_dir(run_id) / f"verdict-{task_id}.json"
    if task_verdict.exists():
        failures.append(json.loads(task_verdict.read_text(encoding="utf-8")))
    return failures


def compile_slice(
    project: Project,
    *,
    role: str,
    run_id: str,
    task_id: str,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    contract = load_contract(project, role)
    role_md = load_role_md(project, role)
    l0 = render_agents_md(project)
    l1 = (
        "# L1 contract\n\n"
        + json.dumps(contract, indent=2, sort_keys=True)
        + "\n\n# ROLE.md\n\n"
        + role_md
    )
    decisions = load_decisions(project)
    l15 = render_decisions(decisions)

    task = get_task(project, run_id, task_id)
    payload = task.get("payload") or {}
    input_ids = list(contract.get("inputs") or [])
    extra_inputs = payload.get("inputs") or []
    for item in extra_inputs:
        if item not in input_ids:
            input_ids.append(item)

    l2_parts = ["# L2 inputs", ""]
    input_hashes: dict[str, str] = {}
    for artifact_id in input_ids:
        try:
            artifact = load_artifact(project, artifact_id)
        except ValidationError:
            l2_parts.append(f"## {artifact_id}\nMISSING\n")
            continue
        digest = artifact.get("content_sha256")
        input_hashes[artifact_id] = digest
        manifest = _media_manifest(artifact)
        l2_parts.append(f"## {artifact_id}")
        l2_parts.append("```json")
        l2_parts.append(json.dumps(manifest, indent=2, sort_keys=True))
        l2_parts.append("```")
        l2_parts.append("")

    failures = prior_gate_failures(project, run_id, task_id)
    if failures or task.get("retry_count", 0) > 0 or task.get("state") == "revision_needed":
        l2_parts.append("# Prior gate failures")
        l2_parts.append("```json")
        l2_parts.append(json.dumps(failures, indent=2, sort_keys=True))
        l2_parts.append("```")
        l2_parts.append("")

    l2 = "\n".join(l2_parts)
    bundle_text = "\n\n".join([l0, l1, l15, l2])
    budget = int(contract["token_budget"])
    tokens = estimate_tokens(bundle_text)
    if tokens > budget:
        raise SliceError(
            f"slice for role {role} estimates {tokens} tokens; token_budget is {budget}"
        )

    if out_dir is None:
        out_dir = project.run_dir(run_id) / "slices" / task_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "L0.md").write_text(l0, encoding="utf-8")
    (out_dir / "L1.md").write_text(l1, encoding="utf-8")
    (out_dir / "L1.5.md").write_text(l15, encoding="utf-8")
    (out_dir / "L2.md").write_text(l2, encoding="utf-8")
    bundle = {
        "role": role,
        "run_id": run_id,
        "task_id": task_id,
        "token_budget": budget,
        "estimated_tokens": tokens,
        "input_hashes": input_hashes,
        "layers": ["L0", "L1", "L1.5", "L2"],
    }
    dump_json(out_dir / "bundle.json", bundle)
    (out_dir / "bundle.md").write_text(bundle_text, encoding="utf-8")
    return bundle
