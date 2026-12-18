"""Control hub for Runner Studio: planning, execution, audit, dashboard.

A run log and checkpoints use plain JSON. No node is marked tested or
verified by this module. Status stays 'proposed'.
"""

from __future__ import annotations

import hashlib
import heapq
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import guardian, schema


class EngineError(Exception):
    """Raised when a graph cannot be planned or run."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nodes_by_id(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in doc["graph"]["nodes"] if isinstance(n, dict) and n.get("id")}


def _entry_hash(entry: dict[str, Any], prev_hash: str) -> str:
    """Hash one run-log entry with its previous hash."""
    payload = {key: value for key, value in entry.items() if key != "entry_hash"}
    payload["prev_hash"] = prev_hash
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan(doc: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic plan from real graph data. Fails on draft or invalid graphs."""
    result = schema.validate(doc)
    if result["errors"]:
        raise EngineError("Cannot plan: " + "; ".join(result["errors"][:5]))
    nodes = _nodes_by_id(doc)
    graph = doc["graph"]
    edges = graph["edges"]

    indegree = {nid: 0 for nid in nodes}
    adjacency: dict[str, list[str]] = {nid: [] for nid in nodes}
    for edge in edges:
        if edge.get("kind") == "revision":
            continue  # revision loops do not order the plan
        src, dst = edge["from"], edge["to"]
        adjacency[src].append(dst)
        indegree[dst] += 1

    ready = [nid for nid, deg in indegree.items() if deg == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        nid = heapq.heappop(ready)
        order.append(nid)
        for nxt in sorted(adjacency[nid]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(ready, nxt)
    if len(order) != len(nodes):
        raise EngineError("Cannot plan: graph has a cycle outside revision edges")

    lanes: dict[str, list[str]] = {lane: [] for lane in schema.LANES}
    steps = []
    for i, nid in enumerate(order, start=1):
        node = nodes[nid]
        lanes.setdefault(node.get("lane", "?"), []).append(nid)
        steps.append({
            "order": i,
            "node_id": nid,
            "lane": node.get("lane"),
            "kind": node.get("kind"),
            "title": node.get("title"),
            "status": "planned",
        })
    return {
        "workorder_id": schema.WORKORDER_ID,
        "status": "proposed",
        "run_id": doc.get("run_id"),
        "steps": steps,
        "lanes": lanes,
        "planned_at": _utc_now(),
    }


def audit(doc: dict[str, Any]) -> dict[str, Any]:
    """Audit the graph with the guardian rules. Status stays proposed."""
    verdict = guardian.guardian_verdict(doc)
    return {
        "workorder_id": schema.WORKORDER_ID,
        "source": "guardian",
        "status": "proposed",
        "verdict": verdict["verdict"],
        "failed_count": verdict["failed_count"],
        "rules": verdict["rules"],
        "checked_at": _utc_now(),
    }


def run(
    doc: dict[str, Any],
    checkpoint_dir: str | Path | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Plan and record a run. Writes a run log and checkpoints when a dir is given."""
    planned = plan(doc)
    rid = run_id or f"run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    log: list[dict[str, Any]] = []
    checkpoint_path: str | None = None
    base = Path(checkpoint_dir) if checkpoint_dir else None
    if base is not None:
        base = base / rid
        base.mkdir(parents=True, exist_ok=True)

    for step in planned["steps"]:
        prev_hash = log[-1]["entry_hash"] if log else "0" * 64
        entry = {
            "at": _utc_now(),
            "order": step["order"],
            "node_id": step["node_id"],
            "lane": step["lane"],
            "status": "pending",
            "note": "Execution is a plan record only. No node is self-certified.",
            "prev_hash": prev_hash,
        }
        entry["entry_hash"] = _entry_hash(entry, prev_hash)
        log.append(entry)
        if base is not None:
            checkpoint = {
                "run_id": rid,
                "workorder_id": schema.WORKORDER_ID,
                "status": "proposed",
                "saved_at": entry["at"],
                "planned_steps": len(planned["steps"]),
                "completed_steps": step["order"],
                "log": log,
                "guardian": guardian.guardian_verdict(doc),
            }
            checkpoint_path = str(base / "checkpoint.json")
            Path(checkpoint_path).write_text(json.dumps(checkpoint, indent=2) + "\n", encoding="utf-8")

    record = {
        "run_id": rid,
        "workorder_id": schema.WORKORDER_ID,
        "status": "proposed",
        "started_from_plan": planned["planned_at"],
        "finished_at": _utc_now(),
        "checkpoint_path": checkpoint_path,
        "log": log,
    }
    if base is not None:
        (base / "run-log.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def verify_log_chain(source: Any) -> bool:
    """Verify a run log's hash chain. Accepts a record, a list, or a path."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.is_dir():
            candidates = sorted(path.glob("*/run-log.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                return False
            path = candidates[0]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
    else:
        data = source

    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("log")
        if entries is None and isinstance(data.get("entries"), list):
            entries = data["entries"]
    else:
        entries = None
    if not isinstance(entries, list):
        return False

    prev_hash = "0" * 64
    for entry in entries:
        if not isinstance(entry, dict):
            return False
        if entry.get("prev_hash") != prev_hash:
            return False
        if entry.get("entry_hash") != _entry_hash(entry, prev_hash):
            return False
        prev_hash = entry["entry_hash"]
    return True


verify_run_log = verify_log_chain


def dashboard(doc: dict[str, Any], checkpoint_dir: str | Path | None = None) -> dict[str, Any]:
    """Summarize a graph without changing it."""
    validation = schema.validate(doc)
    gverdict = guardian.guardian_verdict(doc)
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    nodes = [n for n in (graph.get("nodes") or []) if isinstance(n, dict)]
    edges = graph.get("edges") if isinstance(graph.get("edges"), list) else []
    lanes = {lane: 0 for lane in schema.LANES}
    kinds: dict[str, int] = {}
    for n in nodes:
        if n.get("lane") in lanes:
            lanes[n["lane"]] += 1
        kinds[n.get("kind", "?")] = kinds.get(n.get("kind", "?"), 0) + 1
    checkpoint = None
    if checkpoint_dir:
        base = Path(checkpoint_dir)
        candidates = sorted(base.glob("*/checkpoint.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            try:
                data = json.loads(candidates[0].read_text(encoding="utf-8"))
                checkpoint = {
                    "path": str(candidates[0]),
                    "run_id": data.get("run_id"),
                    "completed_steps": data.get("completed_steps"),
                    "planned_steps": data.get("planned_steps"),
                }
            except (OSError, json.JSONDecodeError):
                checkpoint = {"path": str(candidates[0]), "error": "unreadable checkpoint"}
    return {
        "workorder_id": schema.WORKORDER_ID,
        "status": doc.get("status"),
        "draft": validation["draft"],
        "empty": validation["empty"],
        "validation": validation["status"],
        "guardian_verdict": gverdict["verdict"],
        "node_count": len(nodes),
        "edge_count": len(edges),
        "lanes": lanes,
        "kinds": kinds,
        "chi_taps": len(graph.get("chi_taps") or []),
        "external_waits": len(graph.get("external_waits") or []),
        "latest_checkpoint": checkpoint,
        "note": "Dashboard shows current state. Its exit code is not a validation pass. "
                f"Operative result: validation={validation['status']}, guardian={gverdict['verdict']}.",
    }
