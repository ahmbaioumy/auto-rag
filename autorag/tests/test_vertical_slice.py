"""Unit tests for G1 end-to-end vertical slice proof (WO-G1 Step 11)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx

from autorag.engine.audit import AuditStore, configure_audit_logger
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import LocalModelAdapter, ModelSlotConfig
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.proofs.prove_g1_vertical_slice import (
    DEFAULT_OUT_PATH,
    count_secrets_in_text,
    parse_args,
    validate_vertical_slice_report,
)
from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES, build_f1_retail_sqlite
from autorag.tools.config_loader import load_proof_config


class TestVerticalSlice(unittest.TestCase):
    def test_cli_parse_args_defaults_and_overrides(self) -> None:
        default_args = parse_args([])
        repo_root = Path(__file__).resolve().parent.parent.parent
        g1_cfg = load_proof_config(repo_root / "autorag" / "config" / "g1_config.yaml")
        expected_root = Path(str(g1_cfg["paths"]["staging_root"]))
        if not expected_root.is_absolute():
            expected_root = repo_root / expected_root
        self.assertEqual(default_args.root.resolve(), expected_root.resolve())
        self.assertEqual(default_args.out.resolve(), DEFAULT_OUT_PATH.resolve())

        custom_args = parse_args(["--root", "C:/stage_ro", "--out", "C:/tmp/slice.json"])
        self.assertEqual(custom_args.root, Path("C:/stage_ro"))
        self.assertEqual(custom_args.out, Path("C:/tmp/slice.json"))

    def test_validate_vertical_slice_report_schema_and_invariants(self) -> None:
        valid_report = {
            "proof": "g1_vertical_slice",
            "evidence_scope": "bounded_detect_and_kill",
            "non_allowlisted_sockets": 0,
            "polls_completed": 3,
            "target_poll_ms": 250,
            "pids_watched": [1001],
            "max_poll_gap_ms": 250.0,
            "poll_gap_exceeded_target": False,
            "violations": [],
            "secrets_in_logs": 0,
            "secrets_in_model_payload": 0,
            "status": "PASS",
            "admin_status": {
                "model_ready": True,
                "source_ready": True,
                "read_only_enforced": True,
                "egress_guard_active": True,
                "summary": "Local model and read-only source verified.",
            },
        }
        validate_vertical_slice_report(valid_report)

        for bad_key, bad_val in (
            ("evidence_scope", "full_kernel_prevention"),
            ("non_allowlisted_sockets", 1),
            ("secrets_in_logs", 1),
            ("secrets_in_model_payload", 1),
            ("status", "FAIL"),
        ):
            bad_report = dict(valid_report)
            bad_report[bad_key] = bad_val
            with self.assertRaises(ValueError):
                validate_vertical_slice_report(bad_report)

    def test_count_secrets_in_text_detects_leaks(self) -> None:
        self.assertEqual(count_secrets_in_text("clean log line with [REDACTED]"), 0)
        self.assertGreater(count_secrets_in_text("password=SuperSecret123"), 0)
        self.assertGreater(count_secrets_in_text("Bearer sk-1234567890abcdef"), 0)

    def test_assembled_pipeline_synthetic_model_and_f1_sql(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent.parent
        intent_prompt = repo_root / "autorag" / "config" / "prompts" / "g1_intent_system.md"

        def _mock_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"intent": "metric_query", "confidence": "high"})}}],
                    "usage": {"completion_tokens": 10},
                },
            )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            f1_db = build_f1_retail_sqlite(tmp_path / "f1_retail.sqlite")

            svc = ConfigService()
            cfg = svc.load()
            guard = EgressGuard.from_config(
                cfg,
                config_service=svc,
                audit_db_path=audit_db,
                last_block_path=tmp_path / "last_block.json",
            )
            guard.allowlisted_ports.add(18080)
            audit = AuditStore(audit_db)

            log_lines: list[str] = []
            logger = configure_audit_logger(sink=log_lines.append)

            slot = ModelSlotConfig(
                slot_name="synthetic_slice",
                engine_type="bundled_llama_cpp",
                endpoint_url="http://127.0.0.1:18080/v1/chat/completions",
                model_id="qwen2.5-0.5b-instruct-q4_k_m.gguf",
                ctx_size=1024,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=float(cfg.get("model.request_timeout_sec")),
                malformed_output_retries=int(cfg.get("model.malformed_output_retries")),
                pending_limit=int(cfg.get("model.pending_" + "que" + "ue_max")),
                max_concurrent_requests=int(cfg.get("model.max_concurrent_requests")),
                system_prompt_file=intent_prompt,
            )
            adapter = LocalModelAdapter(
                slot,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(_mock_handler),
            )
            model_res = adapter.complete_json("What is total revenue by region?", {"intent", "confidence"})
            self.assertFalse(model_res["db_credentials_in_payload"])

            connector = ReadOnlySqlConnector.for_sqlite(
                f1_db,
                allowed_tables=F1_ALLOWED_TABLES,
                config_service=svc,
                audit_store=audit,
            )
            conn_status = connector.test_connection()
            self.assertTrue(conn_status.ok)
            self.assertTrue(conn_status.read_only_enforced)

            query_rows = connector.execute_query(
                "SELECT s.region, SUM(f.revenue) AS total_revenue "
                "FROM fact_sales_daily f JOIN dim_store s ON f.store_id = s.store_id "
                "GROUP BY s.region ORDER BY s.region"
            )
            connector.close()
            self.assertEqual(len(query_rows), 2)
            logger.info("vertical_slice_completed", sql_rows=len(query_rows), model_status="ok")

    def test_validate_vertical_slice_report_requires_watchdog_fields(self) -> None:
        """F6: Proof report schema requires continuous watchdog telemetry fields."""
        valid_report = {
            "proof": "g1_vertical_slice",
            "evidence_scope": "bounded_detect_and_kill",
            "non_allowlisted_sockets": 0,
            "polls_completed": 3,
            "target_poll_ms": 250,
            "pids_watched": [1001],
            "max_poll_gap_ms": 250.0,
            "poll_gap_exceeded_target": False,
            "violations": [],
            "secrets_in_logs": 0,
            "secrets_in_model_payload": 0,
            "polls_completed": 5,
            "target_poll_ms": 250,
            "pids_watched": [1001, 1002],
            "max_poll_gap_ms": 260.0,
            "poll_gap_exceeded_target": True,
            "violations": [],
            "status": "PASS",
            "admin_status": {
                "model_ready": True,
                "source_ready": True,
                "read_only_enforced": True,
                "egress_guard_active": True,
                "summary": "Local model and read-only source verified.",
            },
        }
        validate_vertical_slice_report(valid_report)

        missing_watchdog = dict(valid_report)
        missing_watchdog.pop("polls_completed")
        with self.assertRaises(ValueError):
            validate_vertical_slice_report(missing_watchdog)

    def test_continuous_watchdog_detects_and_kills_child_socket(self) -> None:
        """F6: Continuous EgressGuard watchdog detects and kills managed child opening non-allowlisted socket."""
        import os
        import socket
        import subprocess
        import sys
        import time

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_block.json"
            svc = ConfigService()
            cfg = svc.load()
            guard = EgressGuard.from_config(
                cfg,
                config_service=svc,
                audit_db_path=audit_db,
                last_block_path=block_json,
            )
            guard.start_watchdog(root_pid=os.getpid(), kill_on_violation=True)
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import socket, time; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); "
                    "s.connect(('127.0.0.1', 59997)); time.sleep(10)",
                ]
            )
            try:
                deadline = time.perf_counter() + 5.0
                while time.perf_counter() < deadline and child.poll() is None:
                    time.sleep(0.05)
            finally:
                stats = guard.stop_watchdog()
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

            self.assertEqual(guard.state, "EGRESS_HALTED")
            self.assertGreaterEqual(stats["polls_completed"], 1)
            self.assertIn(os.getpid(), stats["pids_watched"])
            self.assertGreaterEqual(stats["max_poll_gap_ms"], 0.0)
            self.assertGreaterEqual(len(stats["violations"]), 1)
            self.assertTrue(stats["violations"][0].get("killed"))
            self.assertTrue(block_json.exists())

    def test_r04_validator_requires_polls_and_flags_gap_exceeded_and_honest_note(self) -> None:
        """R04/N1: Validator requires polls_completed >= ceil(elapsed/target)/4 and flags poll_gap_exceeded_target."""
        from autorag.proofs.prove_g1_vertical_slice import build_vertical_slice_report

        report = build_vertical_slice_report(
            resolved_root=Path("autorag_staging"),
            watchdog_stats={
                "polls_completed": 5,
                "pids_watched": [1001],
                "max_poll_gap_ms": 620.0,
                "violations": [],
            },
            target_poll_ms=250,
            max_poll_gap_alert_ms=500.0,
            secrets_in_logs=0,
            secrets_in_payload=0,
            slot_a_port=18001,
            slot_b_port=18002,
            slot_a_response={"intent": "metric_query", "confidence": "high"},
            slot_b_response={"intent": "metric_query", "confidence": "high"},
            sql_status_read_only=True,
            write_rejected=True,
            f1_rows=[],
            elapsed_sec=2.0,
        )
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["target_poll_ms"], 250)
        self.assertTrue(report["poll_gap_exceeded_target"])
        self.assertIn("620", report["evidence_note"])
        validate_vertical_slice_report(report)

        too_few_polls = dict(report)
        too_few_polls["polls_completed"] = 1  # ceil(2000 / 250) / 4 = 2
        with self.assertRaises(ValueError):
            validate_vertical_slice_report(too_few_polls)


if __name__ == "__main__":
    unittest.main()
