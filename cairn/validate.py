"""Project validation: schemas, topology, role bloat, token budgets, L0 cap."""

from __future__ import annotations

from cairn.agents import write_agents_md
from cairn.artifacts import list_artifacts
from cairn.errors import ValidationError
from cairn.project import Project
from cairn.roles import lint_role, list_role_slugs, load_contract
from cairn.tokens import AGENTS_MD_TOKEN_CAP, estimate_tokens
from cairn.topology import load_topology, validate_topology
from cairn.verify import load_waivers
from cairn.slice import load_decisions, render_decisions


def validate_project(project: Project, *, write_agents: bool = True) -> list[str]:
    errors: list[str] = []
    slugs = list_role_slugs(project)
    if not slugs:
        errors.append("no roles found under roles/")
    for slug in slugs:
        errors.extend(lint_role(project, slug))
        try:
            contract = load_contract(project, slug)
            budget = int(contract.get("token_budget") or 0)
            if budget <= 0:
                errors.append(f"{slug}: token_budget must be positive")
        except ValidationError as exc:
            errors.append(str(exc))

    try:
        topology = load_topology(project)
        errors.extend(validate_topology(topology, role_slugs=set(slugs)))
    except ValidationError as exc:
        errors.append(str(exc))

    try:
        list_artifacts(project)
    except ValidationError as exc:
        errors.append(str(exc))

    try:
        load_waivers(project)
    except ValidationError as exc:
        errors.append(str(exc))

    try:
        decisions = load_decisions(project)
        render_decisions(decisions)
    except Exception as exc:
        errors.append(str(exc))

    if write_agents:
        text = write_agents_md(project)
    else:
        from cairn.agents import render_agents_md

        text = render_agents_md(project)
    tokens = estimate_tokens(text)
    if tokens > AGENTS_MD_TOKEN_CAP:
        errors.append(f"AGENTS.md estimates {tokens} tokens; L0 cap is {AGENTS_MD_TOKEN_CAP}")

    return errors


def validate_or_raise(project: Project) -> None:
    errors = validate_project(project)
    if errors:
        raise ValidationError("validation failed:\n" + "\n".join(errors))
