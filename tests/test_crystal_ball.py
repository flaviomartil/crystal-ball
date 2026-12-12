"""Comprehensive unit tests for Crystal Ball."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from crystal_ball.cli import main as cli_main
from crystal_ball.engine import (
    build_as_of_features,
    build_demo_sprint_fixture,
    fit_kaplan_meier_curve,
    forecast_sprint,
    generate_alerts,
    run_rolling_backtest,
)
from crystal_ball.mcp_server import process_jsonrpc_message
from crystal_ball.models import TaskEvent
from crystal_ball.policy import PolicyViolation, build_action_intent, resolve_safe_path, verify_action_intent
from crystal_ball.reports import render_output
from crystal_ball.storage import CrystalStorage, to_canonical_jsonld


class TestAsOfAndEngine(unittest.TestCase):
    def test_as_of_zero_leakage_and_missingness(self) -> None:
        events, origin, _ = build_demo_sprint_fixture()
        snap = build_as_of_features(events, origin)
        self.assertEqual(snap.leaks_prevented, 2)
        self.assertEqual(snap.completed_count, 10)
        self.assertEqual(snap.active_count, 8)
        self.assertGreaterEqual(snap.censored_count, 4)

        t12 = next(t for t in snap.tasks if t.task_id == "TASK-12")
        self.assertTrue(t12.missingness["missing_estimate"])
        self.assertFalse(t12.missingness["missing_assignee"])

        t15 = next(t for t in snap.tasks if t.task_id == "TASK-15")
        self.assertEqual(t15.dependency_readiness, 0.0)

    def test_kaplan_meier_monotonicity(self) -> None:
        records = [(10.0, True), (15.0, False), (20.0, True), (30.0, False), (40.0, True)]
        curve = fit_kaplan_meier_curve(records)
        self.assertEqual(curve[0], (0.0, 1.0))
        survivals = [s for _, s in curve]
        self.assertEqual(survivals, sorted(survivals, reverse=True))

    def test_deterministic_forecast_and_storm_windows(self) -> None:
        events, origin, _ = build_demo_sprint_fixture()
        r1, _ = forecast_sprint(events, origin, deadline_hours=72.0, seed=42)
        r2, _ = forecast_sprint(events, origin, deadline_hours=72.0, seed=42)
        self.assertEqual(r1.receipt_digest, r2.receipt_digest)
        self.assertLessEqual(r1.project_p10_hours, r1.project_p50_hours)
        self.assertLessEqual(r1.project_p50_hours, r1.project_p80_hours)
        self.assertLessEqual(r1.project_p80_hours, r1.project_p90_hours)
        self.assertTrue(any(sw.stage == "in_review" for sw in r1.storm_windows))

    def test_dag_cycle_raises_value_error(self) -> None:
        events = [
            TaskEvent("A", "Task A", "in_progress", "in_progress", "2026-03-01T10:00:00Z", "2026-03-01T10:00:00Z", ("B",)),
            TaskEvent("B", "Task B", "in_progress", "in_progress", "2026-03-01T10:00:00Z", "2026-03-01T10:00:00Z", ("A",)),
        ]
        with self.assertRaises(ValueError):
            forecast_sprint(events, "2026-03-01T12:00:00Z")

    def test_rolling_backtest_and_fallback(self) -> None:
        events, _, origins = build_demo_sprint_fixture()
        metrics = run_rolling_backtest(events, origins, deadline_hours=48.0, seed=42, min_samples=3)
        self.assertGreaterEqual(metrics.sample_count, 3)
        self.assertGreaterEqual(metrics.coverage_80, 0.0)
        self.assertLessEqual(metrics.brier_score, 1.0)

        # Force fallback when min_samples exceeds available samples
        fb_metrics = run_rolling_backtest(events, origins, deadline_hours=48.0, seed=42, min_samples=999)
        self.assertTrue(fb_metrics.fallback_triggered)
        self.assertIsNotNone(fb_metrics.fallback_reason)

    def test_alerts_generated(self) -> None:
        events, origin, origins = build_demo_sprint_fixture()
        metrics = run_rolling_backtest(events, origins, deadline_hours=48.0)
        receipt, snap = forecast_sprint(events, origin, deadline_hours=72.0)
        alerts = generate_alerts(receipt, snap, metrics)
        codes = {a.code for a in alerts}
        self.assertIn("RESOURCE_STORM_WINDOW", codes)
        self.assertIn("RIGHT_CENSORED_STUCK_TASK", codes)


class TestPolicyStorageReportsMCPCLI(unittest.TestCase):
    def test_policy_path_containment_and_intent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with self.assertRaises(PolicyViolation):
                resolve_safe_path(base, "../outside.txt")

            safe = resolve_safe_path(base, "sub/file.json")
            payload = {"x": 1}
            intent = build_action_intent("write", safe, payload, dry_run=False)
            verify_action_intent(intent, payload)

            with self.assertRaises(PolicyViolation):
                verify_action_intent(intent, {"x": 2})

            dry_intent = build_action_intent("write", safe, payload, dry_run=True)
            with self.assertRaises(PolicyViolation):
                verify_action_intent(dry_intent, payload)

    def test_sqlite_wal_storage_and_jsonld(self) -> None:
        events, origin, origins = build_demo_sprint_fixture()
        receipt, _ = forecast_sprint(events, origin)
        metrics = run_rolling_backtest(events, origins)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "crystal.db"
            storage = CrystalStorage(db_path)
            inserted = storage.append_events(events)
            self.assertEqual(inserted, len(events))
            loaded = storage.load_events()
            self.assertEqual(len(loaded), len(events))

            storage.save_receipt(receipt)
            receipts = storage.load_receipts()
            self.assertEqual(len(receipts), 1)
            self.assertEqual(receipts[0]["receipt_id"], receipt.receipt_id)

        jld = to_canonical_jsonld(receipt=receipt, metrics=metrics, events_count=len(events))
        self.assertIn("@context", jld)
        self.assertEqual(len(jld["@graph"]), 2)

    def test_html_and_markdown_reports(self) -> None:
        events, origin, origins = build_demo_sprint_fixture()
        receipt, snap = forecast_sprint(events, origin)
        metrics = run_rolling_backtest(events, origins)
        alerts = generate_alerts(receipt, snap, metrics)

        html_doc = render_output("html", receipt=receipt, snapshot=snap, metrics=metrics, alerts=alerts)
        self.assertIn("Fan-Chart &amp; Calibration Dossier", html_doc)
        self.assertIn("<svg", html_doc)

        md_doc = render_output("markdown", receipt=receipt, snapshot=snap, metrics=metrics, alerts=alerts)
        self.assertIn("## Sealed Forecast Receipt", md_doc)

    def test_mcp_jsonrpc_roundtrip(self) -> None:
        init_resp = process_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "crystal-ball")

        list_resp = process_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertIn("crystal_forecast", tools)
        self.assertIn("crystal_calibrate", tools)

        call_resp = process_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "crystal_forecast", "arguments": {"demo": True}},
            }
        )
        self.assertFalse(call_resp["result"]["isError"])
        body = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertIn("receipt", body)

    def test_cli_subcommands(self) -> None:
        self.assertEqual(cli_main(["--no-color", "doctor", "--quiet"]), 0)
        self.assertEqual(cli_main(["--dry-run", "demo", "--quiet"]), 0)
        self.assertEqual(cli_main(["verify", "--demo", "--quiet"]), 0)
        self.assertEqual(cli_main(["calibrate", "--demo", "--quiet"]), 0)
        self.assertEqual(cli_main(["alerts", "--demo", "--quiet"]), 0)
        self.assertEqual(cli_main(["install-host", "claude", "--quiet"]), 0)


if __name__ == "__main__":
    unittest.main()
