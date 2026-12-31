"""Run gates, apply scoped waivers, audit write globs, emit verdict.json."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from cairn.artifacts import check_staleness, list_artifacts, load_artifact
from cairn.errors import ValidationError, VerifyError
from cairn.globs import path_allowed
from cairn.iojson import dump_json, load_jsonl
from cairn.ledger import get_task, list_writes, set_state, workspace_integrity_violations
from cairn.project import Project
from cairn.roles import load_contract
from cairn.schema import validate_or_raise
from cairn.snapshot import integrity_findings
from cairn.topology import load_topology, revision_limit


def load_waivers(project: Project) -> list[dict[str, Any]]:
    path = project.root / "waivers.jsonl"
    rows = load_jsonl(path)
    schema = project.schemas.get("waiver.schema.json")
    for row in rows:
        validate_or_raise(row, schema, registry=project.schemas, label="waiver")
    return rows


def matching_waiver(
    waivers: list[dict[str, Any]],
    *,
    run_id: str,
    artifact_id: str,
    check_id: str,
) -> dict[str, Any] | None:
    for row in waivers:
        if (
            row.get("run_id") == run_id
            and row.get("artifact_id") == artifact_id
            and row.get("check_id") == check_id
        ):
            return row
    return None


def load_gate_module(path: Path):
    spec = importlib.util.spec_from_file_location(f"cairn_gate_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise VerifyError(f"cannot load gate {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def list_gates(project: Project) -> list[Path]:
    if not project.gates_dir.is_dir():
        return []
    return sorted(p for p in project.gates_dir.glob("*.py") if p.name != "__init__.py")


def audit_write_globs(project: Project, role: str, paths: list[str]) -> list[dict[str, Any]]:
    contract = load_contract(project, role)
    globs = contract.get("allowed_write_globs") or []
    failures = []
    for path in paths:
        if not path_allowed(path, globs):
            failures.append(
                {
                    "id": "allowed_write_globs",
                    "path": path,
                    "detail": f"{path} is outside allowed_write_globs for {role}",
                }
            )
    return failures


def check_verbatim_quotes(project: Project, artifact: dict[str, Any]) -> list[dict[str, Any]]:
    failures = []
    quotes = artifact.get("quotes") or []
    body = artifact.get("body") or ""
    for i, quote in enumerate(quotes):
        text = quote.get("text", "")
        source_id = quote.get("source_id")
        check_id = quote.get("check_id") or f"quote-{i}"
        if text and text not in body:
            failures.append(
                {
                    "id": check_id,
                    "artifact_id": artifact["id"],
                    "detail": "quote text is not present verbatim in artifact body",
                }
            )
        if source_id:
            try:
                source = load_artifact(project, source_id)
            except ValidationError:
                failures.append(
                    {
                        "id": check_id,
                        "artifact_id": artifact["id"],
                        "detail": f"quote source {source_id} missing",
                    }
                )
                continue
            source_body = source.get("body") or ""
            if text not in source_body:
                failures.append(
                    {
                        "id": check_id,
                        "artifact_id": artifact["id"],
                        "detail": f"quote is not verbatim in source {source_id}",
                    }
                )
    return failures


def apply_waivers(
    failing: list[dict[str, Any]],
    waivers: list[dict[str, Any]],
    run_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    remaining = []
    waived = []
    for check in failing:
        waiver = matching_waiver(
            waivers,
            run_id=run_id,
            artifact_id=check.get("artifact_id", ""),
            check_id=check.get("id", ""),
        )
        if waiver:
            waived.append({**check, "waiver": waiver})
        else:
            remaining.append(check)
    return remaining, waived


def run_gate(project: Project, gate_path: Path, ctx: dict[str, Any]) -> dict[str, Any]:
    module = load_gate_module(gate_path)
    if not hasattr(module, "check"):
        raise VerifyError(f"gate {gate_path.name} must define check(ctx)")
    result = module.check(ctx)
    if not isinstance(result, dict):
        raise VerifyError(f"gate {gate_path.name} must return a dict")
    result.setdefault("status", "fail")
    result.setdefault("tier", "mechanical")
    result.setdefault("failing_checks", [])
    result.setdefault("revision_lanes", [])
    result.setdefault("gate", gate_path.stem)
    return result


def verify_run(
    project: Project,
    run_id: str,
    *,
    gate: str | None = None,
    role: str | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    waivers = load_waivers(project)
    artifacts = list_artifacts(project)
    ctx = {
        "project_root": str(project.root),
        "run_id": run_id,
        "artifacts": artifacts,
        "role": role,
        "task_id": task_id,
    }
    gates = list_gates(project)
    if gate:
        gates = [p for p in gates if p.stem == gate]
        if not gates:
            raise VerifyError(f"gate not found: {gate}")

    failing: list[dict[str, Any]] = []
    revision_lanes: list[str] = []
    tier = "mechanical"
    gate_results = []

    for artifact in artifacts:
        for check in check_verbatim_quotes(project, artifact):
            failing.append(check)

    for finding in check_staleness(project):
        failing.append(
            {
                "id": "staleness",
                "artifact_id": finding.get("artifact_id", ""),
                "detail": (
                    f"{finding.get('artifact_id')} is stale"
                    + (f" ({finding.get('reason')})" if finding.get("reason") else "")
                ),
                "reason": finding.get("reason"),
            }
        )

    epoch = None
    if task_id:
        try:
            epoch = get_task(project, run_id, task_id).get("claim_epoch")
        except Exception:
            epoch = None
    for check in integrity_findings(
        workspace_integrity_violations(project, run_id, task_id=task_id, claim_epoch=epoch)
    ):
        failing.append(check)

    if role and task_id:
        writes = list_writes(project, run_id, task_id)
        for check in audit_write_globs(project, role, writes):
            check["artifact_id"] = check.get("artifact_id", "")
            failing.append(check)
    elif role:
        writes = list_writes(project, run_id)
        for check in audit_write_globs(project, role, writes):
            failing.append(check)

    for gate_path in gates:
        result = run_gate(project, gate_path, ctx)
        gate_results.append(result)
        if result.get("tier") == "human":
            tier = "human"
        elif result.get("tier") == "rubric" and tier == "mechanical":
            tier = "rubric"
        for check in result.get("failing_checks") or []:
            if "artifact_id" not in check:
                check = {**check, "artifact_id": check.get("artifact_id", "")}
            failing.append(check)
        for lane in result.get("revision_lanes") or []:
            if lane not in revision_lanes:
                revision_lanes.append(lane)

    remaining, waived = apply_waivers(failing, waivers, run_id)
    if remaining:
        status = "fail"
    elif waived:
        status = "waived"
    else:
        status = "pass"

    if any(r.get("status") == "blocked" for r in gate_results) and remaining:
        status = "blocked"

    verdict = {
        "schema_version": "1",
        "run_id": run_id,
        "status": status,
        "tier": tier,
        "failing_checks": remaining,
        "waived_checks": waived,
        "revision_lanes": revision_lanes,
        "gates": [{"gate": r.get("gate"), "status": r.get("status"), "tier": r.get("tier")} for r in gate_results],
    }
    validate_or_raise(
        {k: verdict[k] for k in ("schema_version", "run_id", "status", "tier", "failing_checks", "revision_lanes")},
        project.schemas.get("verdict.schema.json"),
        registry=project.schemas,
        label="verdict",
    )

    run_dir = project.run_dir(run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    dump_json(run_dir / "verdict.json", verdict)
    if task_id:
        dump_json(run_dir / f"verdict-{task_id}.json", verdict)

    if task_id:
        task = get_task(project, run_id, task_id)
        human_step = _is_human_review_node(project, task.get("node_id"))
        if status in {"pass", "waived"}:
            if human_step:
                set_state(project, run_id, task_id, "ready_for_human")
            else:
                set_state(project, run_id, task_id, "done")
        elif status == "fail":
            _handle_revision(project, run_id, task_id, revision_lanes)
        elif status == "blocked":
            set_state(project, run_id, task_id, "ready_for_human")

    return verdict


def _is_human_review_node(project: Project, node_id: str | None) -> bool:
    if not node_id:
        return False
    topology = load_topology(project)
    for node in topology.get("nodes", []):
        if node.get("id") == node_id:
            return node.get("kind") == "ready_for_human"
    return False


def _handle_revision(project: Project, run_id: str, task_id: str, lanes: list[str]) -> None:
    from cairn.ledger import get_task

    task = get_task(project, run_id, task_id)
    topology = load_topology(project)
    node_id = task["node_id"]
    max_rounds = None
    escalate_to = None
    for edge in topology.get("edges", []):
        if edge.get("kind") == "revision" and edge.get("from") == node_id:
            max_rounds = int(edge["max_rounds"])
            escalate_to = edge.get("escalate_to")
            break
        if edge.get("kind") == "revision" and edge.get("to") == node_id:
            max_rounds = int(edge["max_rounds"])
            escalate_to = edge.get("escalate_to")
    current_round = int(task.get("revision_round") or 0)
    if max_rounds is not None and current_round + 1 > max_rounds:
        set_state(project, run_id, task_id, "escalated", revision_lanes=lanes)
        return
    set_state(project, run_id, task_id, "revision_needed", revision_lanes=lanes or [task["role"]])
    # revision_needed tasks re-enter the queue for the head lane.
    set_state(project, run_id, task_id, "queued", revision_lanes=lanes or [task["role"]])
