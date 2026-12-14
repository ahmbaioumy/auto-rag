"""Unit tests for read-only standard-user dev PC inventory (Step 2)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.proofs import pc_inventory

REQUIRED_KEYS = {
    "os_version",
    "is_admin",
    "python_version",
    "ram_total_gb",
    "cpu_cores",
    "disk_free_gb",
    "avx2_supported",
    "timestamp_utc",
    "host_scope",
}


class TestPcInventory(unittest.TestCase):
    def test_collect_inventory_schema_and_mocked_values(self):
        fake_disk = mock.Mock(free=120 * 1024**3)
        with (
            mock.patch("autorag.proofs.pc_inventory.platform.platform", return_value="Windows-11-10.0.22631"),
            mock.patch("autorag.proofs.pc_inventory.platform.python_version", return_value="3.12.8"),
            mock.patch("autorag.proofs.pc_inventory.os.cpu_count", return_value=8),
            mock.patch("autorag.proofs.pc_inventory.shutil.disk_usage", return_value=fake_disk),
            mock.patch("autorag.proofs.pc_inventory._is_admin_windows", return_value=False),
            mock.patch("autorag.proofs.pc_inventory._get_ram_total_gb", return_value=16.0),
            mock.patch("autorag.proofs.pc_inventory._is_avx2_supported", return_value=True),
        ):
            data = pc_inventory.collect_inventory()

        self.assertTrue(REQUIRED_KEYS.issubset(data.keys()))
        self.assertEqual(data["is_admin"], False)
        self.assertEqual(data["host_scope"], "dev_pc_only")
        self.assertEqual(data["cpu_cores"], 8)
        self.assertEqual(data["ram_total_gb"], 16.0)
        self.assertEqual(data["disk_free_gb"], 120.0)
        self.assertEqual(data["avx2_supported"], True)
        self.assertIsInstance(data["timestamp_utc"], str)

    def test_write_inventory_creates_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "sub" / "pc_inventory.json"
            with (
                mock.patch("autorag.proofs.pc_inventory._is_admin_windows", return_value=False),
                mock.patch("autorag.proofs.pc_inventory._get_ram_total_gb", return_value=32.0),
                mock.patch("autorag.proofs.pc_inventory._is_avx2_supported", return_value=True),
            ):
                written = pc_inventory.run_and_write(out_path)
            self.assertEqual(written, out_path)
            self.assertTrue(out_path.exists())
            parsed = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(REQUIRED_KEYS.issubset(parsed.keys()))
            self.assertEqual(parsed["host_scope"], "dev_pc_only")


if __name__ == "__main__":
    unittest.main()
