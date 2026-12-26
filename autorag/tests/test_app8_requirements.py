"""WO-APP8 A6: the product requirements install offline: opentelemetry-api (needed by fastapi) is pinned with its hash, in the
version the web-chat branch already uses (8e9830f), in both requirement lists. Untested when written (builder runs no tests).

RED FIRST: requirements-ci.txt and pyproject.toml had no opentelemetry-api line, so a clean install of fastapi failed offline."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_PIN = "opentelemetry-api==1.46.2"


class RequirementPins(unittest.TestCase):
    def test_opentelemetry_api_is_pinned_with_a_hash(self) -> None:
        text = (_ROOT / "requirements-ci.txt").read_text(encoding="utf-8")
        found = re.search(rf"^{re.escape(_PIN)} \\\n\s+--hash=sha256:([0-9a-f]{{64}})$", text, re.M)
        self.assertIsNotNone(found, "requirements-ci.txt")

    def test_pyproject_names_the_same_version(self) -> None:
        self.assertIn(f'"{_PIN}"', (_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
