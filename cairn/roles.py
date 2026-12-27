"""Role contracts, ROLE.md loading, and bloat lint."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from cairn.errors import ValidationError
from cairn.iojson import load_json
from cairn.project import SLUG_PATTERN, Project
from cairn.schema import validate_or_raise
from cairn.tokens import ROLE_MD_LINE_CAP, ROLE_MD_TOKEN_CAP, estimate_tokens

_SLUG_RE = re.compile(SLUG_PATTERN)
_NUMBERED_PREFIX = re.compile(r"^\d+[_-]")


def list_role_slugs(project: Project) -> list[str]:
    if not project.roles_dir.is_dir():
        return []
    slugs = []
    for child in sorted(project.roles_dir.iterdir()):
        if child.is_dir() and not child.name.startswith("."):
            slugs.append(child.name)
    return slugs


def role_dir(project: Project, slug: str) -> Path:
    return project.roles_dir / slug


def load_contract(project: Project, slug: str) -> dict[str, Any]:
    directory = role_dir(project, slug)
    for name in ("contract.json", "contract.yaml"):
        path = directory / name
        if path.exists():
            if name.endswith(".yaml"):
                raise ValidationError(
                    f"{path}: YAML contracts are not supported; use contract.json "
                    "(Python stdlib has no YAML parser)"
                )
            data = load_json(path)
            validate_or_raise(
                data,
                project.schemas.get("contract.schema.json"),
                registry=project.schemas,
                label=f"contract {slug}",
            )
            return data
    raise ValidationError(f"contract.json missing for role {slug}")


def load_role_md(project: Project, slug: str) -> str:
    path = role_dir(project, slug) / "ROLE.md"
    if not path.exists():
        raise ValidationError(f"ROLE.md missing for role {slug}")
    return path.read_text(encoding="utf-8")


def lint_role(project: Project, slug: str) -> list[str]:
    errors: list[str] = []
    if _NUMBERED_PREFIX.match(slug):
        errors.append(f"role slug {slug!r} uses a numbered prefix; use stable kebab-case")
    if not _SLUG_RE.match(slug):
        errors.append(f"role slug {slug!r} is not kebab-case")
    try:
        contract = load_contract(project, slug)
    except ValidationError as exc:
        errors.append(str(exc))
        return errors
    if contract.get("role") != slug:
        errors.append(f"contract.role {contract.get('role')!r} does not match directory {slug!r}")
    try:
        text = load_role_md(project, slug)
    except ValidationError as exc:
        errors.append(str(exc))
        return errors
    lines = text.splitlines()
    if len(lines) > ROLE_MD_LINE_CAP:
        errors.append(f"{slug}/ROLE.md has {len(lines)} lines; cap is {ROLE_MD_LINE_CAP}")
    tokens = estimate_tokens(text)
    if tokens > ROLE_MD_TOKEN_CAP:
        errors.append(f"{slug}/ROLE.md estimates {tokens} tokens; cap is {ROLE_MD_TOKEN_CAP}")
    if not contract.get("anti_jobs"):
        errors.append(f"{slug}: anti_jobs must declare at least one hard exclusion")
    return errors


def load_all_roles(project: Project) -> dict[str, dict[str, Any]]:
    roles = {}
    for slug in list_role_slugs(project):
        roles[slug] = {
            "contract": load_contract(project, slug),
            "role_md": load_role_md(project, slug),
        }
    return roles
