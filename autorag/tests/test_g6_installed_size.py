"""WO-G6-DOCS S-B1 Step 0 part (d): failing-first tests for installed-size measurement."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from autorag.tools import measure_g6_installed_size as m


class TestInstalledSizeMeasurement(unittest.TestCase):
    def test_measures_site_packages_and_model_files_by_component(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sp = root / "site-packages"
            pkg = sp / "alpha"
            dist = sp / "alpha-1.0.0.dist-info"
            pkg.mkdir(parents=True)
            dist.mkdir(parents=True)
            (pkg / "__init__.py").write_bytes(b"a" * 100)
            (dist / "METADATA").write_bytes(b"m" * 50)
            rec_text = "alpha/__init__.py,,100\nalpha-1.0.0.dist-info/METADATA,,50\n"
            (dist / "RECORD").write_text(rec_text, encoding="utf-8")
            rec_len = len((dist / "RECORD").read_bytes())

            model_dir = root / "model"
            model_dir.mkdir()
            (model_dir / "model.onnx").write_bytes(b"x" * 200)
            (model_dir / "tokenizer.json").write_bytes(b"y" * 80)

            notices_dir = root / "notices"
            notices_dir.mkdir()
            (notices_dir / "LICENSE.txt").write_bytes(b"l" * 25)

            report = m.measure_installed_size(
                site_packages=sp,
                model_dir=model_dir,
                notices_paths=[notices_dir],
                provisional_ceiling_bytes=1000,
            )
            self.assertEqual(report["packages"]["alpha"]["installed_bytes"], 150 + rec_len)
            self.assertEqual(report["packages_total_bytes"], 150 + rec_len)
            self.assertEqual(report["model_files_total_bytes"], 280)
            self.assertEqual(report["notices_total_bytes"], 25)
            self.assertEqual(report["grand_total_bytes"], 455 + rec_len)
            self.assertFalse(report["exceeds_provisional_ceiling"])

    def test_flags_overrun_without_trimming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / "model"
            model_dir.mkdir()
            (model_dir / "big.onnx").write_bytes(b"z" * 1024)
            report = m.measure_installed_size(
                site_packages=root / "no_sp",
                model_dir=model_dir,
                notices_paths=[],
                provisional_ceiling_bytes=512,
            )
            self.assertEqual(report["grand_total_bytes"], 1024)
            self.assertTrue(report["exceeds_provisional_ceiling"])
            self.assertEqual(report["overrun_bytes"], 512)

    def test_json_report_serializes_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "size.json"
            report = m.measure_installed_size(
                site_packages=Path(tmp) / "sp",
                model_dir=Path(tmp) / "model",
                notices_paths=[],
                provisional_ceiling_bytes=100,
            )
            out.write_text(json.dumps(report, indent=2), encoding="utf-8")
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["grand_total_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
