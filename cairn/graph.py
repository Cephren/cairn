"""Offline self-contained SVG/HTML workflow graph. Zero CDN dependencies."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from cairn.artifacts import check_staleness
from cairn.iojson import load_json
from cairn.ledger import list_tasks
from cairn.project import Project
from cairn.topology import load_topology
from cairn.verify import load_waivers

STATE_COLORS = {
    "queued": "#d0d7de",
    "claimed": "#54aeff",
    "parked": "#bf8700",
    "waiting_external": "#bf8700",
    "verifying": "#8250df",
    "revision_needed": "#cf222e",
    "ready_for_human": "#bc4c00",
    "done": "#1a7f37",
    "escalated": "#a40e26",
    "waived": "#9a6700",
    "stale": "#cf222e",
}


def _overlay(project: Project, run_id: str | None) -> dict[str, str]:
    overlay: dict[str, str] = {}
    if not run_id:
        return overlay
    try:
        tasks = list_tasks(project, run_id)
    except Exception:
        tasks = []
    for task in tasks:
        overlay[task["node_id"]] = task["state"]
        overlay[task["id"]] = task["state"]
    verdict_path = project.run_dir(run_id) / "verdict.json"
    if verdict_path.exists():
        verdict = load_json(verdict_path)
        if verdict.get("status") == "waived":
            overlay["_verdict"] = "waived"
        if verdict.get("status") == "fail":
            overlay["_verdict"] = "revision_needed"
    stale = check_staleness(project)
    if stale:
        overlay["_stale"] = "stale"
        for finding in stale:
            overlay[finding["artifact_id"]] = "stale"
    waivers = load_waivers(project)
    if any(w.get("run_id") == run_id for w in waivers):
        overlay["_waived"] = "waived"
    return overlay


def render_graph_html(project: Project, run_id: str | None = None) -> str:
    topology = load_topology(project)
    overlay = _overlay(project, run_id)
    nodes = topology.get("nodes", [])
    edges = topology.get("edges", [])

    width = 920
    row_h = 90
    height = max(240, 80 + row_h * max(1, len(nodes)))
    positions: dict[str, tuple[int, int]] = {}
    for i, node in enumerate(nodes):
        positions[node["id"]] = (160 + (i % 3) * 260, 70 + (i // 3) * row_h)

    svg_parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="Cairn workflow graph">'
    ]
    svg_parts.append(
        "<defs><marker id='arrow' markerWidth='8' markerHeight='8' refX='6' refY='3' orient='auto'>"
        "<path d='M0,0 L0,6 L8,3 z' fill='#57606a'/></marker>"
        "<marker id='arrow-rev' markerWidth='8' markerHeight='8' refX='6' refY='3' orient='auto'>"
        "<path d='M0,0 L0,6 L8,3 z' fill='#cf222e'/></marker></defs>"
    )

    for edge in edges:
        src = positions.get(edge["from"])
        dst = positions.get(edge["to"])
        if not src or not dst:
            continue
        kind = edge.get("kind", "forward")
        color = "#cf222e" if kind == "revision" else "#57606a"
        marker = "arrow-rev" if kind == "revision" else "arrow"
        dash = "6 4" if kind == "revision" else "0"
        svg_parts.append(
            f"<line x1='{src[0]}' y1='{src[1]}' x2='{dst[0]}' y2='{dst[1]}' "
            f"stroke='{color}' stroke-width='2' stroke-dasharray='{dash}' marker-end='url(#{marker})'/>"
        )
        mx, my = (src[0] + dst[0]) // 2, (src[1] + dst[1]) // 2 - 8
        label = kind
        if kind == "revision":
            label = f"revision max_rounds={edge.get('max_rounds')}"
        svg_parts.append(
            f"<text x='{mx}' y='{my}' font-size='11' fill='{color}' text-anchor='middle'>"
            f"{html.escape(label)}</text>"
        )

    for node in nodes:
        x, y = positions[node["id"]]
        state = overlay.get(node["id"], "")
        fill = STATE_COLORS.get(state, "#f6f8fa")
        kind = node.get("kind", "role")
        svg_parts.append(
            f"<rect x='{x - 90}' y='{y - 24}' width='180' height='48' rx='8' "
            f"fill='{fill}' stroke='#24292f' stroke-width='1.5'/>"
        )
        svg_parts.append(
            f"<text x='{x}' y='{y - 4}' font-size='13' text-anchor='middle' fill='#24292f'>"
            f"{html.escape(node['id'])}</text>"
        )
        subtitle = kind if not state else f"{kind} · {state}"
        svg_parts.append(
            f"<text x='{x}' y='{y + 14}' font-size='11' text-anchor='middle' fill='#57606a'>"
            f"{html.escape(subtitle)}</text>"
        )
    svg_parts.append("</svg>")
    svg = "\n".join(svg_parts)

    legend_items = []
    for state, color in STATE_COLORS.items():
        legend_items.append(
            f"<span class='swatch' style='background:{color}'></span>{html.escape(state)}"
        )
    legend = " ".join(legend_items)

    overlay_bits = []
    if run_id:
        overlay_bits.append(f"<p>Run overlay: <code>{html.escape(run_id)}</code></p>")
        if overlay.get("_stale"):
            overlay_bits.append("<p class='flag stale'>stale artifacts detected</p>")
        if overlay.get("_waived") or overlay.get("_verdict") == "waived":
            overlay_bits.append("<p class='flag waived'>waived checks present</p>")
        if overlay.get("_verdict") == "revision_needed":
            overlay_bits.append("<p class='flag revision_needed'>revision_needed</p>")
        parked = [k for k, v in overlay.items() if v in {"parked", "waiting_external"}]
        if parked:
            overlay_bits.append("<p class='flag parked'>parked: " + html.escape(", ".join(parked)) + "</p>")
        done = [k for k, v in overlay.items() if v == "done"]
        if done:
            overlay_bits.append("<p class='flag done'>done: " + html.escape(", ".join(done)) + "</p>")

    title = html.escape(project.manifest.get("name", "Cairn"))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>{title} workflow graph</title>
<style>
body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 24px; color: #24292f; background: #fff; }}
h1 {{ font-size: 20px; }}
.legend {{ display: flex; flex-wrap: wrap; gap: 10px; font-size: 12px; margin: 12px 0 20px; }}
.swatch {{ display: inline-block; width: 10px; height: 10px; margin-right: 4px; border: 1px solid #24292f; }}
.flag {{ font-weight: 600; }}
.stale, .revision_needed {{ color: #cf222e; }}
.parked, .waived {{ color: #9a6700; }}
.done {{ color: #1a7f37; }}
svg {{ border: 1px solid #d0d7de; background: #fff; max-width: 100%; height: auto; }}
code {{ background: #f6f8fa; padding: 1px 4px; }}
</style>
</head>
<body>
<h1>{title} — Bounded Workflow Graph</h1>
<p>Offline render. No external scripts, stylesheets, or CDN assets.</p>
{''.join(overlay_bits)}
<div class="legend">{legend}</div>
{svg}
</body>
</html>
"""


def write_graph(project: Project, out_path: Path, run_id: str | None = None) -> Path:
    html_text = render_graph_html(project, run_id=run_id)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")
    return out_path
