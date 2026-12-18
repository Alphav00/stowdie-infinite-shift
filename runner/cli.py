"""Command line for Runner Studio: validate, plan, run, dashboard, test."""

from __future__ import annotations

import argparse
import json
import sys
import unittest
from pathlib import Path
from typing import Any

from . import engine, guardian, schema

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GRAPH = ROOT / "graphs" / "replay-2026-12-17.json"
DEFAULT_CHECKPOINTS = ROOT / "runner_runs"


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        doc = schema.load_graph(args.graph)
    except schema.GraphError as exc:
        print(f"FAIL: {exc}")
        return 1
    result = schema.validate(doc)
    verdict = guardian.guardian_verdict(doc)
    print(f"Workorder: {result['workorder_id']}")
    print(f"Draft: {result['draft']}  Nodes: {result['node_count']}  Edges: {result['edge_count']}")
    print(f"Validation: {result['status']}  Guardian: {verdict['verdict']}")
    for err in result["errors"]:
        print(f"  - {err}")
    print("Rules:")
    for rule in verdict["rules"]:
        print(f"  [{rule['status'].upper()}] {rule['id']} {rule['name']}: {rule['note']}")
    return 0 if result["status"] == "pass" and verdict["verdict"] == "pass" else 1


def cmd_plan(args: argparse.Namespace) -> int:
    try:
        planned = engine.plan(schema.load_graph(args.graph))
    except (schema.GraphError, engine.EngineError) as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"Plan for {planned['workorder_id']} (status: {planned['status']})")
    print(f"Run id: {planned['run_id']}")
    for step in planned["steps"]:
        print(f"  {step['order']:>2}. [{step['lane']}] {step['node_id']} {step['kind']}: {step['title']}")
    print("Lanes: " + ", ".join(f"{k}={len(v)}" for k, v in planned["lanes"].items()))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        record = engine.run(schema.load_graph(args.graph), checkpoint_dir=args.checkpoint_dir, run_id=args.run_id)
    except (schema.GraphError, engine.EngineError) as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"Run {record['run_id']} recorded ({len(record['log'])} steps, status: {record['status']})")
    print(f"Checkpoint: {record['checkpoint_path']}")
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    try:
        summary = engine.dashboard(schema.load_graph(args.graph), checkpoint_dir=args.checkpoint_dir)
    except schema.GraphError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def _make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="runner", description="Runner Studio CLI (WO-RUNNER-SPRINT-001)")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_graph(p: argparse.ArgumentParser) -> None:
        p.add_argument("--graph", default=str(DEFAULT_GRAPH))

    p = sub.add_parser("validate", help="check contract, graph rules, and guardian rules")
    add_graph(p)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("plan", help="make an ordered plan from a valid graph")
    add_graph(p)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("run", help="plan and record a run with checkpoints")
    add_graph(p)
    p.add_argument("--checkpoint-dir", default=str(DEFAULT_CHECKPOINTS))
    p.add_argument("--run-id", default=None)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("dashboard", help="show summary counts for a graph; not a validation pass")
    add_graph(p)
    p.add_argument("--checkpoint-dir", default=str(DEFAULT_CHECKPOINTS))
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("test", help="run the test suite")
    p.set_defaults(func=cmd_test)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _make_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
