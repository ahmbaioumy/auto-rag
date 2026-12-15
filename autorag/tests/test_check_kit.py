"""Unit tests for tools/check_kit.py (date validation & unknown group rejection)."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

_CHECK_KIT_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "AutoRAG_Opus_Handoff"
    / "auto_rag_v6_4_agent_kit"
    / "CX_Knowledge_Assistant_Build_Kit"
    / "tools"
    / "check_kit.py"
)


def _load_check_kit():
    if not _CHECK_KIT_PATH.is_file():
        return None
    spec = importlib.util.spec_from_file_location("check_kit", _CHECK_KIT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestCheckKit(unittest.TestCase):
    def test_date_type_validation_accepts_iso_and_rejects_invalid(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        self.assertEqual(ck._validate_declared_type("app.today_override", "2026-11-27", {"type": "date", "default": None}), [])
        self.assertEqual(ck._validate_declared_type("app.today_override", None, {"type": "date", "default": None}), [])
        self.assertTrue(ck._validate_declared_type("app.today_override", "2026-02-30", {"type": "date", "default": None}))
        self.assertTrue(ck._validate_declared_type("app.today_override", "not-a-date", {"type": "date", "default": None}))
        self.assertTrue(ck._validate_declared_type("app.today_override", 20261127, {"type": "date", "default": None}))

    def test_config_key_map_fails_on_unknown_group(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "SAMPLE_CONTRACT.md"
            md.write_text(
                "| Config Key | Status |\n|---|---|\n| `bogus_group.secret_knob` | New |\n",
                encoding="utf-8",
            )
            rows, errs = ck._check_config_key_map_tables([md], {"app", "auth"}, {"app.test_mode", "auth.method"})
            self.assertEqual(rows, 1)
            self.assertEqual(len(errs), 1)
            self.assertIn("unknown config group 'bogus_group'", errs[0])


if __name__ == "__main__":
    unittest.main()
