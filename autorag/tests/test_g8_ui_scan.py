from __future__ import annotations

import re
import unittest
from pathlib import Path


UI_ROOT = Path(__file__).resolve().parents[1] / "ui"
_URL = re.compile(r"(?:https?:|wss?:|ftp:)?//", re.IGNORECASE)
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_REMOTE_ASSET = re.compile(r"@font-face|@import|\bcdn\b|<script\b[^>]*\bsrc\s*=\s*[\"']https?://", re.IGNORECASE)


class G8UiScanTests(unittest.TestCase):
    def test_ui_python_has_no_network_or_ip_literals(self) -> None:
        for path in sorted(UI_ROOT.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            self.assertIsNone(_URL.search(source), str(path))
            self.assertIsNone(_IP.search(source), str(path))

    def test_ui_assets_are_local_and_have_no_remote_font_or_cdn(self) -> None:
        assets = [*UI_ROOT.rglob("*.html"), *UI_ROOT.rglob("*.css"), *UI_ROOT.rglob("*.js")]
        for path in sorted(assets):
            source = path.read_text(encoding="utf-8")
            self.assertIsNone(_URL.search(source), str(path))
            self.assertIsNone(_REMOTE_ASSET.search(source), str(path))


if __name__ == "__main__":
    unittest.main()
