"""Tests for generic domain pack contract validator (WO-G1 Step 4, D-01..D-10)."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from autorag.engine.pack_validator import PackValidationResult, validate_pack


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PACKS_DIR = (
    REPO_ROOT
    / "AutoRAG_Opus_Handoff"
    / "auto_rag_v6_4_agent_kit"
    / "CX_Knowledge_Assistant_Build_Kit"
    / "domain"
    / "packs"
)


class TestPackValidator(unittest.TestCase):
    def _copy_minimal(self, tmp: str) -> Path:
        dest = Path(tmp) / "contract_test_minimal"
        shutil.copytree(PACKS_DIR / "contract_test_minimal", dest)
        return dest

    def test_contract_test_minimal_validates_with_zero_errors(self) -> None:
        result = validate_pack(PACKS_DIR / "contract_test_minimal")
        self.assertIsInstance(result, PackValidationResult)
        self.assertTrue(result.valid, msg=f"Unexpected errors: {result.errors}")
        self.assertEqual(result.errors, [])
        self.assertEqual(result.pack_id, "contract_test_minimal")

    def test_contact_center_wfm_validates_with_zero_errors(self) -> None:
        result = validate_pack(PACKS_DIR / "contact_center_wfm")
        self.assertTrue(result.valid, msg=f"Unexpected errors: {result.errors}")
        self.assertEqual(result.errors, [])
        self.assertEqual(result.pack_id, "contact_center_wfm")

    def test_d01_rejects_missing_manifest_keys_or_bad_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            manifest_path = pack / "manifest.yaml"
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            del data["core_contract"]
            manifest_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-01" in e for e in result.errors))

    def test_d02_rejects_incompatible_core_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            manifest_path = pack / "manifest.yaml"
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            data["core_contract"] = ">=99.0 <100.0"
            manifest_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-02" in e for e in result.errors))

    def test_d03_rejects_unknown_identifier_in_kpi_formula(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            defs_path = pack / "definitions.yaml"
            data = yaml.safe_load(defs_path.read_text(encoding="utf-8"))
            data["kpis"][0]["formula"] = "nonexistent_field / transactions"
            defs_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-03" in e for e in result.errors))
            self.assertIn("AVG_BASKET", result.disabled_kpis)

    def test_d04_rejects_missing_active_variant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            defs_path = pack / "definitions.yaml"
            data = yaml.safe_load(defs_path.read_text(encoding="utf-8"))
            del data["kpis"][0]["formula"]
            data["kpis"][0]["formula_variants"] = {
                "V1": {"formula": "sales_amount / transactions"}
            }
            data["kpis"][0]["active_variant"] = "MISSING_VARIANT"
            defs_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-04" in e for e in result.errors))

    def test_d05_rejects_missing_plugin_entry_or_sha_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            manifest_path = pack / "manifest.yaml"
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            data["plugins"] = [
                {
                    "id": "retail.calc",
                    "kind": "calculation",
                    "version": "1.0.0",
                    "entry": "plugins/missing.py:compute",
                    "sha256": "0" * 64,
                    "dependencies": ["math"],
                    "timeout_ms": 1000,
                    "memory_mb": 64,
                    "supports_channels": ["Store"],
                }
            ]
            manifest_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-05" in e for e in result.errors))
            self.assertIn("retail.calc", result.disabled_plugins)

    def test_d06_warns_when_glossary_points_to_unknown_kpi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            defs_path = pack / "definitions.yaml"
            data = yaml.safe_load(defs_path.read_text(encoding="utf-8"))
            data["glossary"].append({"term": "ghost metric", "kpi": "DOES_NOT_EXIST"})
            defs_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertTrue(result.valid)
            self.assertTrue(any("D-06" in w for w in result.warnings))

    def test_d09_rejects_invalid_additivity_or_time_grain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            defs_path = pack / "definitions.yaml"
            data = yaml.safe_load(defs_path.read_text(encoding="utf-8"))
            data["standard_fields"]["sales_amount"]["additivity"] = "bogus_mode"
            data["time_grains"] = {"shift": {"rolls_up_to": "day"}}
            defs_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-09" in e for e in result.errors))

    def test_d10_rejects_plugin_without_supports_channels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = self._copy_minimal(tmp)
            (pack / "plugins").mkdir()
            plugin_file = pack / "plugins" / "calc.py"
            plugin_file.write_text("def compute(x):\n    return x\n", encoding="utf-8")
            import hashlib

            sha = hashlib.sha256(plugin_file.read_bytes()).hexdigest()
            manifest_path = pack / "manifest.yaml"
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            data["plugins"] = [
                {
                    "id": "retail.calc",
                    "kind": "calculation",
                    "version": "1.0.0",
                    "entry": "plugins/calc.py:compute",
                    "sha256": sha,
                    "dependencies": [],
                    "timeout_ms": 1000,
                    "memory_mb": 64,
                    "supports_channels": [],
                }
            ]
            manifest_path.write_text(yaml.safe_dump(data), encoding="utf-8")
            result = validate_pack(pack)
            self.assertFalse(result.valid)
            self.assertTrue(any("D-10" in e for e in result.errors))


if __name__ == "__main__":
    unittest.main()
