"""Tests for Runner Studio (WO-RUNNER-SPRINT-001).

The small graph below is a SYNTHETIC TEST FIXTURE. It is not replay data
and must never be used as evidence. The real replay file must stay empty
until the 32-node export is supplied.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runner import engine, guardian, revenue, schema  # noqa: E402
from runner import cli  # noqa: E402

REPLAY = ROOT / "graphs" / "replay-2026-12-17.json"
TEMPLATE = ROOT / "graphs" / "studio-template.v1.json"
JSON_SCHEMA = ROOT / "graphs" / "graph@1.schema.json"


def fixture_graph() -> dict:
    """Synthetic, small, valid graph for tests only."""
    return {
        "schema_version": "graph@1",
        "workorder_id": "WO-RUNNER-SPRINT-001",
        "status": "proposed",
        "reconciled": False,
        "draft_marker": None,
        "run_id": "fixture-run",
        "inputs": {
            "replay_export": {"path": "fixture", "present": True, "verified": True},
            "v1_1_spec": {"path": "fixture", "present": True, "verified": True},
        },
        "graph": {
            "nodes": [
                {"id": "N01", "kind": "start", "title": "Start", "lane": "A", "cost_ceiling": 0},
                {"id": "N02", "kind": "product", "title": "Product one", "lane": "B",
                 "cost_ceiling": 10, "day30_review": {"day": 30, "owner": "chi"}},
                {"id": "N03", "kind": "gate", "title": "Rate gate", "lane": "C", "cost_ceiling": 5,
                 "measure": "fill rate >= 90%", "kill_path": "stop lane C"},
                {"id": "N18", "kind": "gate", "title": "Visual gate", "lane": "C", "cost_ceiling": 5,
                 "measure": "visual checklist pass", "kill_path": "revert HUD"},
                {"id": "N19", "kind": "review", "title": "Review", "lane": "D", "cost_ceiling": 5,
                 "builder": "builder-a", "auditor": "auditor-b"},
                {"id": "N20", "kind": "end", "title": "End", "lane": "F", "cost_ceiling": 0},
            ],
            "edges": [
                {"from": "N01", "to": "N02", "kind": "flow"},
                {"from": "N02", "to": "N03", "kind": "flow"},
                {"from": "N03", "to": "N18", "kind": "flow"},
                {"from": "N18", "to": "N19", "kind": "flow"},
                {"from": "N19", "to": "N20", "kind": "flow"},
                {"from": "N03", "to": "N02", "kind": "revision"},
            ],
            "states": {"N01": "pending"},
            "chi_taps": [
                {"index": 1, "node_id": "N01", "text": "Start."},
                {"index": 2, "node_id": "N18", "text": "Visual verdict.", "visual_verdict": True},
                {"index": 3, "node_id": "N20", "text": "Close."},
            ],
            "external_waits": [
                {"id": "W1", "status": "open", "owner": "vendor", "clock": "2026-12-31",
                 "fallback": "do it by hand"},
            ],
            "audits": [{"node_id": "N18", "builder": "builder-a", "auditor": "auditor-b"}],
            "market_claims": [{"text": "claim", "source": "https://example.test/report"}],
        },
    }


class DraftFileTests(unittest.TestCase):
    def test_replay_placeholder_has_no_graph_data(self) -> None:
        doc = schema.load_graph(REPLAY)
        self.assertTrue(schema.empty_graph(doc))
        self.assertTrue(schema.has_draft_marker(doc))
        self.assertEqual(doc["graph"]["nodes"], [])
        self.assertEqual(doc["graph"]["edges"], [])
        self.assertEqual(doc["status"], "proposed")
        self.assertFalse(doc["reconciled"])

    def test_template_has_no_graph_data(self) -> None:
        doc = schema.load_graph(TEMPLATE)
        self.assertTrue(schema.empty_graph(doc))
        self.assertTrue(schema.has_draft_marker(doc))

    def test_replay_never_passes_validation(self) -> None:
        result = schema.validate(schema.load_graph(REPLAY))
        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["empty"])
        self.assertTrue(any("no nodes" in e for e in result["errors"]))
        self.assertTrue(any("inputs" in e for e in result["errors"]))

    def test_replay_guardian_verdict_is_fail(self) -> None:
        verdict = guardian.guardian_verdict(schema.load_graph(REPLAY))
        self.assertEqual(verdict["verdict"], "fail")
        self.assertGreater(verdict["failed_count"], 0)

    def test_json_schema_file_is_valid_json(self) -> None:
        data = json.loads(JSON_SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual(data["properties"]["schema_version"]["const"], "graph@1")


class SchemaRuleTests(unittest.TestCase):
    def test_fixture_is_valid(self) -> None:
        result = schema.validate(fixture_graph())
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["status"], "pass")

    def test_duplicate_node_id_fails(self) -> None:
        doc = fixture_graph()
        doc["graph"]["nodes"].append(dict(doc["graph"]["nodes"][0]))
        errors = schema.validate_graph(doc)
        self.assertTrue(any("duplicate node id" in e for e in errors))

    def test_edge_with_unknown_node_fails(self) -> None:
        doc = fixture_graph()
        doc["graph"]["edges"].append({"from": "N01", "to": "N99", "kind": "flow"})
        self.assertTrue(any("unknown to node" in e for e in schema.validate_graph(doc)))

    def test_self_loop_fails(self) -> None:
        doc = fixture_graph()
        doc["graph"]["edges"].append({"from": "N01", "to": "N01", "kind": "flow"})
        self.assertTrue(any("self-loop" in e for e in schema.validate_graph(doc)))

    def test_build_lane_limit(self) -> None:
        doc = fixture_graph()
        for nid, n in (("N30", "B"), ("N31", "B")):
            doc["graph"]["nodes"].append({
                "id": nid, "kind": "product", "title": "Extra", "lane": n,
                "cost_ceiling": 1, "day30_review": {"day": 30},
            })
        errors = schema.validate_graph(doc)
        self.assertTrue(any("build lane has 3 products" in e for e in errors))

    def test_product_needs_day30_review(self) -> None:
        doc = fixture_graph()
        for n in doc["graph"]["nodes"]:
            if n["id"] == "N02":
                n.pop("day30_review")
        self.assertTrue(any("day30_review" in e for e in schema.validate_graph(doc)))

    def test_gate_needs_measure_and_kill_path(self) -> None:
        doc = fixture_graph()
        for n in doc["graph"]["nodes"]:
            if n["id"] == "N03":
                n.pop("measure")
                n.pop("kill_path")
        errors = schema.validate_graph(doc)
        self.assertTrue(any("no measure" in e for e in errors))
        self.assertTrue(any("no kill_path" in e for e in errors))

    def test_one_revision_loop_per_gate(self) -> None:
        doc = fixture_graph()
        doc["graph"]["edges"].append({"from": "N03", "to": "N18", "kind": "revision"})
        self.assertTrue(any("revision loops; max is 1" in e for e in schema.validate_graph(doc)))

    def test_revision_loop_must_start_at_gate(self) -> None:
        doc = fixture_graph()
        doc["graph"]["edges"].append({"from": "N02", "to": "N01", "kind": "revision"})
        self.assertTrue(any("must start at a gate" in e for e in schema.validate_graph(doc)))

    def test_chi_taps_exactly_three(self) -> None:
        doc = fixture_graph()
        doc["graph"]["chi_taps"].pop()
        self.assertTrue(any("exactly 3" in e for e in schema.validate_graph(doc)))

    def test_tap_two_is_visual_verdict_at_node_18(self) -> None:
        doc = fixture_graph()
        doc["graph"]["chi_taps"][1]["node_id"] = "N03"
        doc["graph"]["chi_taps"][1]["visual_verdict"] = False
        errors = schema.validate_graph(doc)
        self.assertTrue(any("visual verdict" in e for e in errors))
        self.assertTrue(any("node N18" in e for e in errors))

    def test_external_wait_needs_all_fields(self) -> None:
        doc = fixture_graph()
        doc["graph"]["external_waits"][0].pop("fallback")
        self.assertTrue(any("no fallback" in e for e in schema.validate_graph(doc)))

    def test_builder_cannot_audit_own_work(self) -> None:
        doc = fixture_graph()
        doc["graph"]["audits"][0]["auditor"] = "builder-a"
        self.assertTrue(any("own work" in e for e in schema.validate_graph(doc)))

    def test_market_claim_needs_source(self) -> None:
        doc = fixture_graph()
        doc["graph"]["market_claims"][0]["source"] = ""
        self.assertTrue(any("source" in e for e in schema.validate_graph(doc)))

    def test_node_needs_cost_ceiling(self) -> None:
        doc = fixture_graph()
        doc["graph"]["nodes"][0].pop("cost_ceiling")
        self.assertTrue(any("cost_ceiling" in e for e in schema.validate_graph(doc)))

    def test_cost_ceiling_rejects_non_finite(self) -> None:
        for bad in (True, float("nan"), float("inf"), -1):
            doc = fixture_graph()
            doc["graph"]["nodes"][0]["cost_ceiling"] = bad
            self.assertTrue(any("cost_ceiling" in e for e in schema.validate_graph(doc)))

    def test_status_must_stay_proposed(self) -> None:
        doc = fixture_graph()
        doc["status"] = "verified"
        self.assertTrue(any("status must be 'proposed'" in e for e in schema.validate_contract(doc)))

    def test_draft_marker_blocks_pass(self) -> None:
        doc = fixture_graph()
        doc["draft_marker"] = schema.DRAFT_MARKER
        verdict = guardian.guardian_verdict(doc)
        self.assertEqual(verdict["verdict"], "fail")


class GuardianTests(unittest.TestCase):
    def test_fixture_guardian_passes(self) -> None:
        verdict = guardian.guardian_verdict(fixture_graph())
        self.assertEqual(verdict["verdict"], "pass", [r for r in verdict["rules"] if r["status"] != "pass"])

    def test_empty_doc_fails_all_data_rules(self) -> None:
        doc = fixture_graph()
        doc["graph"]["nodes"] = []
        doc["graph"]["edges"] = []
        verdict = guardian.guardian_verdict(doc)
        statuses = {r["id"]: r["status"] for r in verdict["rules"]}
        self.assertEqual(verdict["verdict"], "fail")
        self.assertEqual(statuses["R02"], "fail")
        self.assertEqual(statuses["R03"], "fail")
        self.assertEqual(statuses["R09"], "pass")


class EngineTests(unittest.TestCase):
    def test_plan_fails_on_empty_replay(self) -> None:
        with self.assertRaises(engine.EngineError):
            engine.plan(schema.load_graph(REPLAY))

    def test_plan_order_is_topological(self) -> None:
        planned = engine.plan(fixture_graph())
        order = [s["node_id"] for s in planned["steps"]]
        self.assertEqual(order, ["N01", "N02", "N03", "N18", "N19", "N20"])
        self.assertEqual(planned["lanes"]["B"], ["N02"])

    def test_plan_detects_non_revision_cycle(self) -> None:
        doc = fixture_graph()
        # N01 -> N02 already exists; add N02 -> N01 to make a flow cycle.
        doc["graph"]["edges"].append({"from": "N02", "to": "N01", "kind": "flow"})
        with self.assertRaises(engine.EngineError):
            engine.plan(doc)

    def test_run_writes_log_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = engine.run(fixture_graph(), checkpoint_dir=tmp, run_id="t1")
            self.assertEqual(len(record["log"]), 6)
            self.assertEqual(record["status"], "proposed")
            self.assertTrue(Path(record["checkpoint_path"]).exists())
            checkpoint = json.loads(Path(record["checkpoint_path"]).read_text(encoding="utf-8"))
            self.assertEqual(checkpoint["completed_steps"], 6)
            self.assertFalse(any(entry["status"] in ("tested", "verified") for entry in record["log"]))
            self.assertTrue((Path(tmp) / "t1" / "run-log.json").exists())

    def test_verify_log_chain_valid_and_tampered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = engine.run(fixture_graph(), checkpoint_dir=tmp, run_id="chain")
            self.assertTrue(engine.verify_log_chain(record))
            record["log"][0]["note"] = "tampered"
            self.assertFalse(engine.verify_log_chain(record))

    def test_verify_log_chain_deleted_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = engine.run(fixture_graph(), checkpoint_dir=tmp, run_id="chain2")
            del record["log"][1]
            self.assertFalse(engine.verify_log_chain(record))

    def test_run_fails_on_empty_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(engine.EngineError):
                engine.run(schema.load_graph(REPLAY), checkpoint_dir=tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_dashboard_on_empty_replay(self) -> None:
        summary = engine.dashboard(schema.load_graph(REPLAY))
        self.assertTrue(summary["empty"])
        self.assertEqual(summary["validation"], "fail")
        self.assertEqual(summary["guardian_verdict"], "fail")
        self.assertEqual(summary["node_count"], 0)
        self.assertEqual(summary["edge_count"], 0)
        self.assertIn("not a validation pass", summary["note"])
        self.assertIn("validation=fail", summary["note"])

    def test_audit_blocks_self_audit(self) -> None:
        doc = fixture_graph()
        doc["graph"]["audits"][0]["auditor"] = "builder-a"
        result = engine.audit(doc)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["status"], "proposed")


class RevenueTests(unittest.TestCase):
    def test_valid_record(self) -> None:
        rec = {"record_id": "R1", "source": "invoice-1", "amount": 10, "currency": "USD",
               "date": "2026-12-18", "status": "received"}
        self.assertEqual(revenue.validate_record(rec), [])

    def test_unsourced_record_fails(self) -> None:
        rec = {"record_id": "R1", "source": "", "amount": 10, "currency": "USD",
               "date": "2026-12-18", "status": "received"}
        self.assertTrue(any("source" in e for e in revenue.validate_record(rec)))

    def test_review_blocks_builder(self) -> None:
        rec = {"record_id": "R1", "source": "invoice-1", "amount": 10, "currency": "USD",
               "date": "2026-12-18", "status": "received", "builder": "maker"}
        result = revenue.review_record(rec, "maker", "accept")
        self.assertFalse(result["accepted"])
        self.assertTrue(any("own work" in e for e in result["errors"]))


class CliTests(unittest.TestCase):
    def test_validate_on_replay_returns_fail_exit(self) -> None:
        code = cli.main(["validate", "--graph", str(REPLAY)])
        self.assertEqual(code, 1)

    def test_plan_on_replay_returns_fail_exit(self) -> None:
        code = cli.main(["plan", "--graph", str(REPLAY)])
        self.assertEqual(code, 1)

    def test_dashboard_on_replay_returns_ok_exit(self) -> None:
        code = cli.main(["dashboard", "--graph", str(REPLAY)])
        self.assertEqual(code, 0)

    def test_validate_on_fixture_returns_pass_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"
            path.write_text(json.dumps(fixture_graph()), encoding="utf-8")
            code = cli.main(["validate", "--graph", str(path)])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
