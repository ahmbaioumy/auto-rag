"""Unit tests for safe evidence-path formatting outside the repo root (wo-g1-fix1d)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path


class TestProofPaths(unittest.TestCase):
    def test_display_path_in_repo_and_external(self) -> None:
        from autorag.proofs._paths import REPO_ROOT, display_path

        in_repo = REPO_ROOT / "autorag_staging" / "models" / "sample.gguf"
        self.assertEqual(display_path(in_repo), "autorag_staging/models/sample.gguf")

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "external_staging"
            ext_model = ext_root / "models" / "qwen.gguf"
            ext_model.parent.mkdir(parents=True, exist_ok=True)
            ext_model.write_bytes(b"")

            root_disp = display_path(ext_root)
            self.assertEqual(root_disp, "<external>/external_staging")
            self.assertNotIn(":", root_disp)
            self.assertNotIn("\\", root_disp)

            model_disp = display_path(ext_model, staging_root=ext_root)
            self.assertEqual(model_disp, "<staging_root>/models/qwen.gguf")
            self.assertNotIn(":", model_disp)
            self.assertNotIn("\\", model_disp)

            standalone_disp = display_path(ext_model)
            self.assertEqual(standalone_disp, "<external>/qwen.gguf")
            self.assertNotIn(":", standalone_disp)

    def test_model_swap_report_builder_outside_repo_root(self) -> None:
        from autorag.proofs.prove_g1_model_swap import build_model_swap_report

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "autorag_staging"
            ext_gguf = ext_root / "models" / "qwen2.5-0.5b-instruct-q4_k_m.gguf"
            ext_gguf.parent.mkdir(parents=True, exist_ok=True)
            ext_gguf.write_bytes(b"")

            report = build_model_swap_report(
                resolved_root=ext_root,
                gguf_path=ext_gguf,
                slot_a_engine_type="bundled_llama_cpp",
                slot_a_port=51001,
                slot_a_ctx_size=1024,
                slot_a_response={"intent": "query", "confidence": ">0.9"},
                slot_b_engine_type="openai_compatible_local",
                slot_b_port=51002,
                slot_b_ctx_size=512,
                slot_b_response={"intent": "query", "confidence": ">0.9"},
                db_creds_present=False,
                orphans=0,
                elapsed_sec=1.23,
            )
            self.assertEqual(report["staging_root"], "<external>/autorag_staging")
            self.assertEqual(
                report["single_gguf_path"],
                "<staging_root>/models/qwen2.5-0.5b-instruct-q4_k_m.gguf",
            )
            self.assertNotIn("Users", report["staging_root"])
            self.assertNotIn("Users", report["single_gguf_path"])
            self.assertEqual(report["status"], "PASS")

    def test_vertical_slice_report_builder_outside_repo_root(self) -> None:
        from autorag.proofs.prove_g1_vertical_slice import build_vertical_slice_report

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "autorag_staging"
            ext_root.mkdir(parents=True, exist_ok=True)

            report = build_vertical_slice_report(
                resolved_root=ext_root,
                watchdog_stats={
                    "polls_completed": 5,
                    "pids_watched": [1234],
                    "max_poll_gap_ms": 12.5,
                    "violations": [],
                },
                secrets_in_logs=0,
                secrets_in_payload=0,
                slot_a_port=51011,
                slot_b_port=51012,
                slot_a_response={"intent": "query", "confidence": ">0.9"},
                slot_b_response={"intent": "query", "confidence": ">0.9"},
                sql_status_read_only=True,
                write_rejected=True,
                f1_rows=[{"region": "North", "total_revenue": 14400.0}],
                elapsed_sec=2.34,
            )
            self.assertEqual(report["staging_root"], "<external>/autorag_staging")
            self.assertNotIn("Users", report["staging_root"])
            self.assertEqual(report["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
