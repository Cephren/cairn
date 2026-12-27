"""Generate the L0 AGENTS.md routing index from MANIFEST and roles."""

from __future__ import annotations

from cairn.project import Project
from cairn.roles import list_role_slugs, load_contract
from cairn.tokens import AGENTS_MD_TOKEN_CAP, estimate_tokens
from cairn.topology import load_topology


def render_agents_md(project: Project) -> str:
    manifest = project.manifest
    lines = [
        f"# {manifest.get('name', 'Cairn')} — L0 routing index",
        "",
        "Structural enforcement over prose obedience. Load only the slice for your claim.",
        "",
        "## Roles",
    ]
    for slug in list_role_slugs(project):
        contract = load_contract(project, slug)
        job = contract.get("job", "").replace("\n", " ")
        lines.append(f"- `{slug}`: {job}")
    lines.extend(["", "## Topology"])
    try:
        topology = load_topology(project)
        for node in topology.get("nodes", []):
            kind = node.get("kind", "role")
            lines.append(f"- `{node['id']}` ({kind})")
        for edge in topology.get("edges", []):
            ek = edge.get("kind", "forward")
            extra = ""
            if ek == "revision":
                extra = f" max_rounds={edge.get('max_rounds')} escalate_to={edge.get('escalate_to')}"
            lines.append(f"- {edge['from']} -> {edge['to']} [{ek}]{extra}")
    except Exception:
        lines.append("- topology unavailable")
    lines.extend(
        [
            "",
            "## Commands",
            "- `python3 -m cairn validate`",
            "- `python3 -m cairn slice --role <slug> --task <id> --run <run-id>`",
            "- `python3 -m cairn verify --run <run-id>`",
            "- `python3 -m cairn graph --run <run-id>`",
            "",
            "Do not freelance outside `allowed_write_globs`. Gates decide pass/fail.",
            "",
        ]
    )
    text = "\n".join(lines)
    tokens = estimate_tokens(text)
    if tokens > AGENTS_MD_TOKEN_CAP:
        # Keep a shorter index if the full render exceeds the L0 cap.
        short = [
            f"# {manifest.get('name', 'Cairn')} — L0 routing index",
            "",
            "Load `python3 -m cairn slice` for your claim. Roles:",
        ]
        for slug in list_role_slugs(project):
            short.append(f"- `{slug}`")
        short.append("")
        text = "\n".join(short)
    return text


def write_agents_md(project: Project) -> str:
    text = render_agents_md(project)
    (project.root / "AGENTS.md").write_text(text, encoding="utf-8")
    return text
