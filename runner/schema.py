"""Schema and graph contract checks for Runner Studio graphs (graph@1).

No third-party dependencies. Rule helpers return lists of error strings.
Guardian and validation use the same helpers, so each rule lives in one place.
An empty graph is a draft placeholder. It never passes validation.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

WORKORDER_ID = "WO-RUNNER-SPRINT-001"
SCHEMA_VERSION = "graph@1"
DRAFT_MARKER = "no-evidence-draft"

LANES = ("A", "B", "C", "D", "E", "F")
BUILD_LANE = "B"
MAX_BUILD_PRODUCTS = 2
CHI_TAP_COUNT = 3
VISUAL_VERDICT_NODE = "N18"
VISUAL_VERDICT_TAP_INDEX = 2

NODE_KINDS = ("start", "task", "product", "gate", "wait", "review", "revenue", "end")
EDGE_KINDS = ("flow", "depends_on", "fallback", "revision")
WAIT_FIELDS = ("status", "owner", "clock", "fallback")
FORBIDDEN_FLAGS = ("spend", "spending", "deploy", "deployment")
ALLOWED_STATUS = ("proposed",)
SELF_CERTIFY_WORDS = ("tested", "verified", "done", "shipped")


class GraphError(Exception):
    """Raised when a graph file cannot be read or parsed."""


def load_graph(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise GraphError(f"Graph file not found: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GraphError(f"Graph file is not valid JSON: {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise GraphError(f"Graph file must hold a JSON object: {p}")
    return data


def nodes_of(doc: dict[str, Any]) -> list[dict[str, Any]]:
    graph = doc.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    return [n for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []


def edges_of(doc: dict[str, Any]) -> list[dict[str, Any]]:
    graph = doc.get("graph")
    edges = graph.get("edges") if isinstance(graph, dict) else None
    return [e for e in edges if isinstance(e, dict)] if isinstance(edges, list) else []


def empty_graph(doc: dict[str, Any]) -> bool:
    graph = doc.get("graph") or {}
    nodes = graph.get("nodes")
    edges = graph.get("edges")
    return (isinstance(nodes, list) and len(nodes) == 0
            and isinstance(edges, list) and len(edges) == 0)


def has_draft_marker(doc: dict[str, Any]) -> bool:
    return doc.get("draft_marker") == DRAFT_MARKER


def inputs_ready(doc: dict[str, Any]) -> bool:
    inputs = doc.get("inputs") if isinstance(doc.get("inputs"), dict) else {}
    replay = inputs.get("replay_export") if isinstance(inputs.get("replay_export"), dict) else {}
    spec = inputs.get("v1_1_spec") if isinstance(inputs.get("v1_1_spec"), dict) else {}
    return all(bool(x.get("present") and x.get("verified")) for x in (replay, spec))


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# --- Graph rule helpers ------------------------------------------------------
# Each helper returns a list of error strings. An empty list means the rule holds.

def build_lane_errors(nodes: list[dict[str, Any]]) -> list[str]:
    count = sum(1 for n in nodes if n.get("lane") == BUILD_LANE and n.get("kind") == "product")
    if count > MAX_BUILD_PRODUCTS:
        return [f"graph: build lane has {count} products; max is {MAX_BUILD_PRODUCTS}"]
    return []


def cost_ceiling_errors(nodes: list[dict[str, Any]]) -> list[str]:
    """Reject bool, NaN, inf, and negative cost ceilings."""
    errors: list[str] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        nid = node.get("id")
        ceiling = node.get("cost_ceiling")
        if (isinstance(ceiling, bool) or not isinstance(ceiling, (int, float))
                or not math.isfinite(ceiling) or ceiling < 0):
            errors.append(f"graph: node {nid} needs a numeric cost_ceiling >= 0")
    return errors


def build_kill_path_errors(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[str]:
    """Each build-lane product must reach a gate with a kill_path."""
    node_by_id = {n.get("id"): n for n in nodes
                  if isinstance(n, dict) and _nonempty_str(n.get("id"))}
    adjacency: dict[str, list[str]] = {nid: [] for nid in node_by_id}
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("kind") == "revision":
            continue
        src, dst = edge.get("from"), edge.get("to")
        if src in adjacency and dst in node_by_id:
            adjacency[src].append(dst)
    kill_gates = {nid for nid, node in node_by_id.items()
                  if _nonempty_str(node.get("kill_path"))}
    errors: list[str] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("lane") != BUILD_LANE or node.get("kind") != "product":
            continue
        start = node.get("id")
        seen: set[str] = set()
        stack = [start]
        reaches = False
        while stack:
            current = stack.pop()
            if current in kill_gates:
                reaches = True
                break
            for nxt in adjacency.get(current, []):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        if not reaches:
            errors.append(f"graph: build node {start} has no directed path to a kill gate")
    return errors


spend_cap_errors = cost_ceiling_errors
kill_path_errors = build_kill_path_errors


def revision_errors(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[str]:
    kinds = {n.get("id"): n.get("kind") for n in nodes}
    counts: dict[str, int] = {}
    errors: list[str] = []
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("kind") != "revision":
            continue
        src = str(edge.get("from"))
        counts[src] = counts.get(src, 0) + 1
        if kinds.get(src) != "gate":
            errors.append(f"graph: revision edge {src} -> {edge.get('to')} must start at a gate")
    for gate_id, count in counts.items():
        if count > 1:
            errors.append(f"graph: gate {gate_id} has {count} revision loops; max is 1")
    return errors


def gate_errors(nodes: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    for node in nodes:
        if node.get("kind") != "gate":
            continue
        nid = node.get("id")
        if not _nonempty_str(node.get("measure")):
            errors.append(f"graph: gate {nid} has no measure")
        if not _nonempty_str(node.get("kill_path")):
            errors.append(f"graph: gate {nid} has no kill_path")
    return errors


def chi_tap_errors(node_ids: set[str], taps: list[Any]) -> list[str]:
    errors: list[str] = []
    if len(taps) != CHI_TAP_COUNT:
        errors.append(f"graph: chi_taps has {len(taps)} entries; must be exactly {CHI_TAP_COUNT}")
    for i, tap in enumerate(taps):
        if not isinstance(tap, dict):
            errors.append(f"graph: chi_taps[{i}] must be an object")
            continue
        if tap.get("index") != i + 1:
            errors.append(f"graph: chi_taps[{i}].index must be {i + 1}")
        if tap.get("node_id") not in node_ids:
            errors.append(f"graph: chi_taps[{i}] points at unknown node {tap.get('node_id')!r}")
        if not _nonempty_str(tap.get("text")):
            errors.append(f"graph: chi_taps[{i}] has no text")
        if i + 1 == VISUAL_VERDICT_TAP_INDEX:
            if tap.get("visual_verdict") is not True:
                errors.append("graph: chi tap #2 must carry the visual verdict")
            if VISUAL_VERDICT_NODE in node_ids and tap.get("node_id") != VISUAL_VERDICT_NODE:
                errors.append(
                    f"graph: chi tap #2 must be at node {VISUAL_VERDICT_NODE} (v1.1 correction)"
                )
    return errors


def wait_errors(waits: list[Any]) -> list[str]:
    errors: list[str] = []
    for i, wait in enumerate(waits):
        if not isinstance(wait, dict):
            errors.append(f"graph: external_waits[{i}] must be an object")
            continue
        if not _nonempty_str(wait.get("id")):
            errors.append(f"graph: external_waits[{i}] has no id")
        for field in WAIT_FIELDS:
            if not _nonempty_str(wait.get(field)):
                errors.append(f"graph: external_waits[{i}] ({wait.get('id')!r}) has no {field}")
    return errors


def audit_conflict_errors(nodes: list[dict[str, Any]], audits: list[Any]) -> list[str]:
    errors: list[str] = []
    for node in nodes:
        builder, auditor = node.get("builder"), node.get("auditor")
        if _nonempty_str(builder) and _nonempty_str(auditor) and builder == auditor:
            errors.append(f"graph: node {node.get('id')} has the same builder and auditor")
    for i, audit in enumerate(audits):
        if not isinstance(audit, dict):
            errors.append(f"graph: audits[{i}] must be an object")
            continue
        builder, auditor = audit.get("builder"), audit.get("auditor")
        if not _nonempty_str(builder) or not _nonempty_str(auditor):
            errors.append(f"graph: audits[{i}] needs builder and auditor")
        elif builder == auditor:
            errors.append(f"graph: audits[{i}] has the builder auditing own work")
    return errors


def claim_errors(claims: list[Any]) -> list[str]:
    errors: list[str] = []
    for i, claim in enumerate(claims):
        if not isinstance(claim, dict):
            errors.append(f"graph: market_claims[{i}] must be an object")
        elif not _nonempty_str(claim.get("text")):
            errors.append(f"graph: market_claims[{i}] has no text")
        elif not _nonempty_str(claim.get("source")):
            errors.append(f"graph: market_claims[{i}] needs a source")
    return errors


def expected_count_errors(graph: dict[str, Any], node_count: int, edge_count: int) -> list[str]:
    expected = graph.get("expected")
    if not isinstance(expected, dict):
        return []
    errors: list[str] = []
    if expected.get("nodes") is not None and expected["nodes"] != node_count:
        errors.append(f"graph: expected {expected['nodes']} nodes, found {node_count}")
    if expected.get("edges") is not None and expected["edges"] != edge_count:
        errors.append(f"graph: expected {expected['edges']} edges, found {edge_count}")
    return errors


def forbidden_flag_errors(doc: dict[str, Any]) -> list[str]:
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    return [
        f"graph: '{flag}' is not allowed (no spending or deployment)"
        for flag in FORBIDDEN_FLAGS if doc.get(flag) or graph.get(flag)
    ]


# --- Contract and graph validation ------------------------------------------

def validate_contract(doc: dict[str, Any]) -> list[str]:
    """Check the top-level shape and types of a graph document."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["contract: document must be a JSON object"]

    if doc.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"contract: schema_version must be {SCHEMA_VERSION!r}")
    if doc.get("workorder_id") != WORKORDER_ID:
        errors.append(f"contract: workorder_id must be {WORKORDER_ID!r}")
    status = doc.get("status")
    if status not in ALLOWED_STATUS:
        errors.append(f"contract: status must be 'proposed', got {status!r} (agent never self-certifies)")
    elif any(w in status.lower() for w in SELF_CERTIFY_WORDS):
        errors.append("contract: status must not claim tested/verified")

    graph = doc.get("graph")
    if not isinstance(graph, dict):
        errors.append("contract: 'graph' must be an object")
    else:
        for key in ("nodes", "edges"):
            if not isinstance(graph.get(key), list):
                errors.append(f"contract: graph.{key} must be a list")
        if "states" in graph and graph["states"] is not None and not isinstance(graph["states"], dict):
            errors.append("contract: graph.states must be an object")
        for section in ("chi_taps", "external_waits", "audits", "market_claims"):
            if section in graph and not isinstance(graph[section], list):
                errors.append(f"contract: graph.{section} must be a list")

    inputs = doc.get("inputs")
    if inputs is not None and not isinstance(inputs, dict):
        errors.append("contract: 'inputs' must be an object")
    elif isinstance(inputs, dict):
        for name in ("replay_export", "v1_1_spec"):
            item = inputs.get(name)
            if not isinstance(item, dict):
                errors.append(f"contract: inputs.{name} must be an object")
                continue
            for field in ("present", "verified"):
                if not isinstance(item.get(field, False), bool):
                    errors.append(f"contract: inputs.{name}.{field} must be a boolean")
    return errors


def validate_graph(doc: dict[str, Any]) -> list[str]:
    """Check graph rules from WO-RUNNER-SPRINT-001 and the v1.1 corrections."""
    errors: list[str] = []
    graph = doc.get("graph") or {}
    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return ["graph: nodes and edges must be lists"]

    if len(nodes) == 0:
        errors.append("graph: no nodes. Missing replay evidence is a fail, never a pass.")
        if len(edges) != 0:
            errors.append("graph: edges exist without nodes")
        return errors

    ids: set[str] = set()
    node_by_id: dict[str, dict[str, Any]] = {}
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(f"graph: node #{i} must be an object")
            continue
        nid = node.get("id")
        if not _nonempty_str(nid):
            errors.append(f"graph: node #{i} has no id")
            continue
        if node.get("kind") not in NODE_KINDS:
            errors.append(f"graph: node {nid} has bad kind {node.get('kind')!r}")
        if not _nonempty_str(node.get("title")):
            errors.append(f"graph: node {nid} has no title")
        if node.get("lane") not in LANES:
            errors.append(f"graph: node {nid} has bad lane {node.get('lane')!r}")
        ceiling = node.get("cost_ceiling")
        if (isinstance(ceiling, bool) or not isinstance(ceiling, (int, float))
                or not math.isfinite(ceiling) or ceiling < 0):
            errors.append(f"graph: node {nid} needs a numeric cost_ceiling >= 0")
        if node.get("kind") == "product":
            review = node.get("day30_review")
            if review in (None, False, "", {}):
                errors.append(f"graph: product {nid} has no day30_review")
        if nid in ids:
            errors.append(f"graph: duplicate node id {nid!r}")
            continue
        ids.add(nid)
        node_by_id[nid] = node

    seen_edges: set[tuple[str, str, str]] = set()
    for i, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"graph: edge #{i} must be an object")
            continue
        src, dst, kind = edge.get("from"), edge.get("to"), edge.get("kind")
        if src not in node_by_id:
            errors.append(f"graph: edge #{i} has unknown from node {src!r}")
        if dst not in node_by_id:
            errors.append(f"graph: edge #{i} has unknown to node {dst!r}")
        if src == dst:
            errors.append(f"graph: edge #{i} is a self-loop on {src!r}")
        if kind not in EDGE_KINDS:
            errors.append(f"graph: edge #{i} has bad kind {kind!r}")
        if src is not None and dst is not None and kind is not None:
            key = (str(src), str(dst), str(kind))
            if key in seen_edges:
                errors.append(f"graph: duplicate edge {src} -> {dst} ({kind})")
            seen_edges.add(key)

    states = graph.get("states")
    if isinstance(states, dict):
        for nid in states:
            if nid not in node_by_id:
                errors.append(f"graph: state for unknown node {nid!r}")

    valid_nodes = [node_by_id[nid] for nid in node_by_id]
    errors += build_lane_errors(valid_nodes)
    errors += revision_errors(valid_nodes, [e for e in edges if isinstance(e, dict)])
    errors += build_kill_path_errors(valid_nodes, [e for e in edges if isinstance(e, dict)])
    errors += gate_errors(valid_nodes)
    errors += chi_tap_errors(ids, graph.get("chi_taps") or [])
    errors += wait_errors(graph.get("external_waits") or [])
    errors += audit_conflict_errors(valid_nodes, graph.get("audits") or [])
    errors += claim_errors(graph.get("market_claims") or [])
    errors += expected_count_errors(graph, len(nodes), len(edges))
    errors += forbidden_flag_errors(doc)
    return errors


def validate(doc: dict[str, Any]) -> dict[str, Any]:
    """Run contract and graph checks. Return a result dict, never a silent pass."""
    errors = validate_contract(doc)
    errors += validate_graph(doc)
    if not inputs_ready(doc):
        errors.append("inputs: replay export and v1.1 spec are not both present and verified")
    nodes = nodes_of(doc)
    edges = edges_of(doc)
    return {
        "workorder_id": WORKORDER_ID,
        "draft": has_draft_marker(doc) or empty_graph(doc),
        "empty": empty_graph(doc),
        "inputs_ok": inputs_ready(doc),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "errors": errors,
        "status": "pass" if not errors else "fail",
    }
