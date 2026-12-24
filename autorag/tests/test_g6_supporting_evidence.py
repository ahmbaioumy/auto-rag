"""WO-G6-DOCS S-B1 Step 0 part (h): unit tests for static PE & supporting evidence helpers."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from autorag.proofs import g6_supporting_evidence as se


class TestSupportingEvidence(unittest.TestCase):
    def test_parse_pe_imports_on_python_exe(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows PE test")
        info = se.parse_pe_imports(Path(sys.executable))
        self.assertIsInstance(info["imports"], list)
        self.assertTrue(len(info["imports"]) > 0)

    def test_list_loaded_modules_self_returns_python_dll_or_exe(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows EnumProcessModules test")
        mods = se.list_loaded_modules_self()
        self.assertTrue(any("python" in m for m in mods), mods[:10])


if __name__ == "__main__":
    unittest.main()
