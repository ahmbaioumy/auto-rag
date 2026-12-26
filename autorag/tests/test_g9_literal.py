"""G9 S-A: literal scan (OWN-10) covers the new G9 engine files and catches planted literals there."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from autorag.tests.test_literal_scan import _ENGINE_DIR, scan_engine_directory, scan_python_file

_NEW = ("auth_session.py", "auth_store.py")


class TestG9Literal(unittest.TestCase):
    def test_new_files_exist_and_are_inside_scanned_tree(self) -> None:
        scanned = {p.name for p in _ENGINE_DIR.rglob("*.py")}
        for name in _NEW:
            self.assertIn(name, scanned)

    def test_new_files_have_zero_violations(self) -> None:
        for name in _NEW:
            self.assertEqual(scan_python_file(_ENGINE_DIR / name), [], name)
        self.assertEqual(scan_engine_directory(_ENGINE_DIR), [])

    def test_planted_literals_in_a_g9_style_file_are_caught(self) -> None:
        bad = "session_timeout_sec = 1800\nlockout_after_failures = 5\nmsg = 'Your session has expired please sign in again'\n"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "auth_session.py"
            p.write_text(bad, encoding="utf-8")
            kinds = {v.kind for v in scan_python_file(p)}
        self.assertIn("operational_assignment", kinds)
        self.assertIn("hardcoded_user_message", kinds)

    def test_g9_config_block_present_with_manual_text(self) -> None:
        from autorag.engine.config import ConfigService

        svc = ConfigService()
        for key in ("signing_key_bytes", "password_salt_bytes", "bootstrap_token_bytes", "ledger_genesis"):
            self.assertIsNotNone(svc.engine_setting("g9_security", key))
        for mid in ("MSG-ACC-02", "MSG-ACC-03", "MSG-ACC-05", "MSG-SEC-01", "MSG-SEC-03", "MSG-SEC-04", "MSG-SEC-05"):
            self.assertTrue(svc.get_message(mid, minutes=1, config_key="x", role="r"))


if __name__ == "__main__":
    unittest.main()
