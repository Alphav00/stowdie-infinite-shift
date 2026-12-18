"""Guardian: static rules and final verdict for a Runner Studio graph.

Missing evidence is a fail, never a pass. An empty draft graph fails every
data rule and never reaches a pass verdict. Graph checks come from schema.py,
so each rule has one implementation.
"""

from __future__ import annotations

from typing import Any, Callable

from . import schema

PASS = "pass"
FAIL = "fail"


def _result(rule_id: str, name: str, ok: bool, note: str) -> dict[str, str]:
    return {"id": rule_id, "name": name, "status": PASS if ok else FAIL, "note": note}


def _graph_rule(
    rule_id: str,
    name: str,
    doc: dict[str, Any],
    check: Callable[[list[dict[str, Any]], dict[str, Any]], list[str]],
) -> dict[str, str]:
    nodes = schema.nodes_of(doc)
    if not nodes:
        return _result(rule_id, name, False, "no data")
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    errors = check(nodes, graph)
    return _result(rule_id, name, not errors, "checks passed" if not errors else "; ".join(errors))


def r01_inputs(doc: dict[str, Any]) -> dict[str, str]:
    ok = schema.inputs_ready(doc)
    return _result("R01", "Both required inputs are real and verified", ok,
                   "both inputs present and verified" if ok else "replay export or v1.1 spec missing")


def r02_graph_present(doc: dict[str, Any]) -> dict[str, str]:
    nodes = schema.nodes_of(doc)
    if not nodes:
        return _result("R02", "Graph has real node data", False, "graph is empty (draft placeholder)")
    if schema.has_draft_marker(doc):
        return _result("R02", "Graph has real node data", False, "graph still has a no-evidence draft marker")
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    errors = schema.expected_count_errors(graph, len(nodes), len(schema.edges_of(doc)))
    return _result("R02", "Graph has real node data", not errors,
                   f"{len(nodes)} nodes, {len(schema.edges_of(doc))} edges" if not errors else "; ".join(errors))


def r03_build_lane(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R03", "Max 2 products in build lane", doc,
                       lambda nodes, graph: schema.build_lane_errors(nodes))


def r04_revision_loops(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R04", "One revision loop per gate", doc,
                       lambda nodes, graph: schema.revision_errors(nodes, graph.get("edges") or []))


def r05_gates(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R05", "Gates are measurable and have a kill path", doc,
                       lambda nodes, graph: schema.gate_errors(nodes))


def r06_builder_not_auditor(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R06", "Builder never audits own work", doc,
                       lambda nodes, graph: schema.audit_conflict_errors(nodes, graph.get("audits") or []))


def r07_chi_taps(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R07", "Exactly 3 Chi taps; tap #2 is the visual verdict at node 18", doc,
                       lambda nodes, graph: schema.chi_tap_errors(
                           {n.get("id") for n in nodes}, graph.get("chi_taps") or []))


def r08_external_waits(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R08", "External waits are objects with status, owner, clock, fallback", doc,
                       lambda nodes, graph: schema.wait_errors(graph.get("external_waits") or []))


def r09_status_proposed(doc: dict[str, Any]) -> dict[str, str]:
    ok = doc.get("status") == "proposed" and not doc.get("reconciled")
    return _result("R09", "Status stays proposed; agent never self-certifies", ok,
                   f"status={doc.get('status')!r}, reconciled={doc.get('reconciled')!r}")


def r10_no_unsourced_claims(doc: dict[str, Any]) -> dict[str, str]:
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    claims = graph.get("market_claims") or []
    errors = schema.claim_errors(claims)
    note = "no claims" if not claims and not errors else (f"{len(claims)} claim(s), all sourced" if not errors else "; ".join(errors))
    return _result("R10", "No market claim without a source", not errors, note)


def r11_no_spend_or_deploy(doc: dict[str, Any]) -> dict[str, str]:
    errors = schema.forbidden_flag_errors(doc)
    return _result("R11", "No spending or deployment", not errors, "none" if not errors else "; ".join(errors))


def r12_cost_ceilings(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R12", "Cost ceilings are finite numbers >= 0", doc,
                       lambda nodes, graph: schema.cost_ceiling_errors(nodes))


def r13_kill_paths(doc: dict[str, Any]) -> dict[str, str]:
    return _graph_rule("R13", "Build nodes reach a kill gate", doc,
                       lambda nodes, graph: schema.build_kill_path_errors(nodes, graph.get("edges") or []))


RULES = (
    r01_inputs, r02_graph_present, r03_build_lane, r04_revision_loops, r05_gates,
    r06_builder_not_auditor, r07_chi_taps, r08_external_waits, r09_status_proposed,
    r10_no_unsourced_claims, r11_no_spend_or_deploy, r12_cost_ceilings,
    r13_kill_paths,
)


def guardian_verdict(doc: dict[str, Any]) -> dict[str, Any]:
    """Evaluate every static rule. Verdict is pass only if every rule passes."""
    rules = [rule(doc) for rule in RULES]
    failed = [r for r in rules if r["status"] == FAIL]
    return {
        "workorder_id": schema.WORKORDER_ID,
        "verdict": PASS if not failed else FAIL,
        "failed_count": len(failed),
        "rules": rules,
    }
