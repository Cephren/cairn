"""Bounded Workflow Graph validation and helpers."""

from __future__ import annotations

import hashlib
import hmac
import os
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from cairn.errors import ValidationError
from cairn.iojson import canonical_json, load_json
from cairn.project import Project
from cairn.schema import validate_or_raise


def load_topology(project: Project) -> dict[str, Any]:
    path = project.topology_path
    if not path.exists():
        raise ValidationError(f"topology not found: {path}")
    data = load_json(path)
    validate_or_raise(
        data,
        project.schemas.get("topology.schema.json"),
        registry=project.schemas,
        label="topology",
    )
    return data


def _nodes_by_id(topology: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in topology.get("nodes", [])}


def validate_topology(topology: dict[str, Any], role_slugs: set[str] | None = None) -> list[str]:
    errors: list[str] = []
    nodes = topology.get("nodes", [])
    edges = topology.get("edges", [])
    ids = [n["id"] for n in nodes]
    if len(ids) != len(set(ids)):
        errors.append("duplicate node ids in topology")
    node_ids = set(ids)
    by_id = _nodes_by_id(topology)

    for node in nodes:
        kind = node.get("kind", "role")
        if kind == "role" or kind == "ready_for_human":
            role = node.get("role")
            if not role:
                errors.append(f"node {node['id']} missing role")
            elif role_slugs is not None and role not in role_slugs:
                errors.append(f"node {node['id']} references unknown role {role}")
        if kind == "barrier":
            wait_for = node.get("wait_for") or []
            if not wait_for:
                errors.append(f"barrier {node['id']} must declare wait_for")
            for item in wait_for:
                if item not in node_ids:
                    errors.append(f"barrier {node['id']} wait_for unknown node {item}")
        if kind == "for_each":
            if not node.get("template"):
                errors.append(f"for_each {node['id']} must declare template")
            if not node.get("items_from"):
                errors.append(f"for_each {node['id']} must declare items_from")

    forward: dict[str, list[str]] = defaultdict(list)
    reverse_deg: dict[str, int] = {i: 0 for i in node_ids}
    connected: set[str] = set()

    for edge in edges:
        src, dst = edge.get("from"), edge.get("to")
        kind = edge.get("kind", "forward")
        if src not in node_ids:
            errors.append(f"edge from unknown node {src}")
            continue
        if dst not in node_ids:
            errors.append(f"edge to unknown node {dst}")
            continue
        connected.add(src)
        connected.add(dst)
        if kind == "forward":
            forward[src].append(dst)
            reverse_deg[dst] = reverse_deg.get(dst, 0) + 1
        elif kind == "revision":
            if "max_rounds" not in edge or edge["max_rounds"] is None:
                errors.append(f"revision edge {src}->{dst} missing max_rounds")
            elif int(edge["max_rounds"]) < 1:
                errors.append(f"revision edge {src}->{dst} max_rounds must be >= 1")
            if not edge.get("escalate_to"):
                errors.append(f"revision edge {src}->{dst} missing escalate_to")
        else:
            errors.append(f"edge {src}->{dst} has unknown kind {kind}")

    cycle = _forward_cycle(forward, node_ids)
    if cycle:
        errors.append("forward edges contain a cycle: " + " -> ".join(cycle))

    if len(node_ids) > 1:
        for nid in node_ids:
            node = by_id[nid]
            if nid not in connected and node.get("kind") != "for_each":
                errors.append(f"orphan node: {nid}")

    for node in nodes:
        if node.get("kind") == "ready_for_human" and not node.get("irreversible", True):
            errors.append(f"ready_for_human node {node['id']} should mark irreversible actions")

    return errors


def _forward_cycle(graph: dict[str, list[str]], node_ids: set[str]) -> list[str] | None:
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in node_ids}
    parent: dict[str, str | None] = {n: None for n in node_ids}

    def dfs(u: str) -> list[str] | None:
        color[u] = GRAY
        for v in graph.get(u, []):
            if color[v] == GRAY:
                cycle = [v, u]
                cur = u
                while cur != v and parent[cur] is not None:
                    cur = parent[cur]  # type: ignore[assignment]
                    cycle.append(cur)
                cycle.reverse()
                return cycle
            if color[v] == WHITE:
                parent[v] = u
                found = dfs(v)
                if found:
                    return found
        color[u] = BLACK
        return None

    for n in node_ids:
        if color[n] == WHITE:
            found = dfs(n)
            if found:
                return found
    return None


def expand_for_each(topology: dict[str, Any], parent_items: dict[str, list[str]]) -> dict[str, Any]:
    """Expand for_each nodes into concrete child nodes.

    parent_items maps items_from artifact/node id to child deliverable ids.
    """
    nodes = list(topology.get("nodes", []))
    edges = list(topology.get("edges", []))
    extra_nodes = []
    extra_edges = []
    for node in topology.get("nodes", []):
        if node.get("kind") != "for_each":
            continue
        items = parent_items.get(node["items_from"], [])
        template = node["template"]
        for item_id in items:
            child_id = f"{template}:{item_id}"
            extra_nodes.append(
                {
                    "id": child_id,
                    "kind": "role",
                    "role": node.get("role", template),
                    "parent": node["id"],
                    "item_id": item_id,
                }
            )
            extra_edges.append({"from": node["id"], "to": child_id, "kind": "forward"})
    return {"schema_version": topology.get("schema_version", "1"), "nodes": nodes + extra_nodes, "edges": edges + extra_edges}


def barrier_ready(
    topology: dict[str, Any],
    barrier_id: str,
    done_nodes: set[str],
    overrides: list[dict[str, Any]] | None = None,
) -> bool:
    by_id = _nodes_by_id(topology)
    node = by_id.get(barrier_id)
    if node is None or node.get("kind") != "barrier":
        raise ValidationError(f"unknown barrier {barrier_id}")
    if overrides:
        for rec in overrides:
            if rec.get("barrier_id") == barrier_id and rec.get("signature"):
                if verify_override_signature(rec):
                    return True
    return all(
        node_complete(topology, item, done_nodes, overrides=overrides)
        for item in node.get("wait_for", [])
    )


def override_hmac_key() -> bytes:
    env = (os.environ.get("CAIRN_OVERRIDE_HMAC_KEY") or "").strip()
    if env:
        return env.encode("utf-8")
    key_file = (os.environ.get("CAIRN_OVERRIDE_KEY_FILE") or "").strip()
    if key_file:
        path = Path(key_file).expanduser()
        if not path.is_file():
            raise ValidationError(f"override HMAC key file not found: {path}")
        data = path.read_bytes().strip()
        if not data:
            raise ValidationError("override HMAC key file is empty")
        return data
    raise ValidationError(
        "override HMAC key missing; set CAIRN_OVERRIDE_HMAC_KEY or CAIRN_OVERRIDE_KEY_FILE "
        "to a secret workers cannot read"
    )


def _override_payload(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "barrier_id": record["barrier_id"],
        "approved_by": record["approved_by"],
        "reason": record["reason"],
        "created_at": record["created_at"],
        "run_id": record.get("run_id", ""),
    }


def sign_override(record: dict[str, Any]) -> str:
    key = override_hmac_key()
    digest = hmac.new(key, canonical_json(_override_payload(record)).encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()


def verify_override_signature(record: dict[str, Any]) -> bool:
    signature = record.get("signature")
    if not signature or not isinstance(signature, str):
        return False
    try:
        expected = sign_override(record)
    except (ValidationError, KeyError):
        return False
    return hmac.compare_digest(signature, expected)


def load_run_overrides(project: Project, run_id: str) -> list[dict[str, Any]]:
    path = project.run_dir(run_id) / "human_override.json"
    if not path.exists():
        return []
    data = load_json(path)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def forward_predecessors(topology: dict[str, Any], node_id: str) -> list[str]:
    preds = []
    for edge in topology.get("edges", []):
        if edge.get("kind", "forward") == "forward" and edge.get("to") == node_id:
            preds.append(edge["from"])
    return preds


def node_complete(
    topology: dict[str, Any],
    node_id: str,
    done_nodes: set[str],
    *,
    overrides: list[dict[str, Any]] | None = None,
    _seen: set[str] | None = None,
) -> bool:
    by_id = _nodes_by_id(topology)
    node = by_id.get(node_id)
    if node is None:
        return node_id in done_nodes
    seen = set() if _seen is None else _seen
    if node_id in seen:
        return False
    seen.add(node_id)
    kind = node.get("kind", "role")
    if kind == "barrier":
        return barrier_ready(topology, node_id, done_nodes, overrides=overrides)
    if kind == "for_each":
        return all(
            node_complete(topology, pred, done_nodes, overrides=overrides, _seen=seen)
            for pred in forward_predecessors(topology, node_id)
        )
    return node_id in done_nodes


def prerequisites_complete(
    topology: dict[str, Any],
    node_id: str,
    done_nodes: set[str],
    *,
    overrides: list[dict[str, Any]] | None = None,
) -> tuple[bool, list[str]]:
    if node_id not in _nodes_by_id(topology):
        return True, []
    missing = [
        pred
        for pred in forward_predecessors(topology, node_id)
        if not node_complete(topology, pred, done_nodes, overrides=overrides)
    ]
    return (not missing), missing


def revision_limit(topology: dict[str, Any], src: str, dst: str) -> dict[str, Any] | None:
    for edge in topology.get("edges", []):
        if edge.get("kind") == "revision" and edge.get("from") == src and edge.get("to") == dst:
            return edge
    return None


def topological_forward_order(topology: dict[str, Any]) -> list[str]:
    nodes = [n["id"] for n in topology.get("nodes", [])]
    indeg = {n: 0 for n in nodes}
    graph: dict[str, list[str]] = defaultdict(list)
    for edge in topology.get("edges", []):
        if edge.get("kind", "forward") != "forward":
            continue
        graph[edge["from"]].append(edge["to"])
        indeg[edge["to"]] += 1
    queue = deque([n for n in nodes if indeg[n] == 0])
    order = []
    while queue:
        u = queue.popleft()
        order.append(u)
        for v in graph[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    return order
