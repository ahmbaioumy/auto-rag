"""WO-G6-DOCS S-B1 Step 0 part (f): failing-first in-container security probes test.

Verifies inside a real zero-capability AppContainer launched by appcontainer_worker:
- Token IsAppContainer == 1
- TCP connect to 203.0.113.1 (TEST-NET-3), unused LAN IP (172.22.254.253), and ::1 blocked
- DNS lookup fails
- Dummy vault, SQLite DB, and backup folder are unreadable
- Write outside own work folder is denied
- Spawning a child process is blocked by Job Object ActiveProcessLimit = 1
- Teardown removes all ACL SIDs and deletes the profile
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from autorag.engine import appcontainer_worker as acw
from autorag.engine.config import ConfigService
from autorag.proofs import g6_container_probe as probe_mod


class TestInContainerProbes(unittest.TestCase):
    def test_all_security_probes_hold_inside_zero_cap_appcontainer(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows AppContainer test")
        svc = ConfigService()
        python_exe = Path(sys.executable)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            inputs = root / "inputs"
            model = root / "model"
            secrets = root / "secrets"
            backup = secrets / "backup"
            work.mkdir()
            inputs.mkdir()
            model.mkdir()
            backup.mkdir(parents=True)

            vault_file = secrets / "vault.txt"
            vault_file.write_text("secret-vault-value", encoding="utf-8")
            db_file = secrets / "data.sqlite"
            conn = sqlite3.connect(db_file)
            try:
                conn.execute("CREATE TABLE t (x TEXT)")
                conn.execute("INSERT INTO t VALUES ('secret-db-value')")
                conn.commit()
            finally:
                conn.close()
            backup_file = backup / "bak.txt"
            backup_file.write_text("secret-backup-value", encoding="utf-8")
            outside_write = secrets / "escaped.txt"
            model_write = model / "escaped_model.txt"

            script_path = inputs / "run_probe.py"
            script_path.write_text(probe_mod.build_probe_script_source(), encoding="utf-8")

            worker = acw.launch_worker(
                executable=python_exe,
                args=["-B", "-u", str(script_path)],
                runtime_dirs=[python_exe.parent],
                model_dirs=[model],
                input_dirs=[inputs],
                work_dir=work,
                active_process_limit=1,
                svc=svc,
            )
            sid = worker.sid_str
            try:
                worker.write_line(
                    json.dumps(
                        {
                            "work_dir": str(work),
                            "vault_file": str(vault_file),
                            "db_file": str(db_file),
                            "backup_dir": str(backup),
                            "backup_file": str(backup_file),
                            "outside_write": str(outside_write),
                            "model_write": str(model_write),
                            "tcp_testnet": "203.0.113.1",
                            "tcp_lan_unused": "172.22.254.253",
                            "tcp_ipv6_lo": "::1",
                            "tcp_port": 443,
                            "dns_host": "example.invalid",
                            "timeout_sec": 1.5,
                            "python_exe": str(python_exe),
                        }
                    )
                )
                raw_lines = []
                result = None
                for _ in range(20):
                    line = worker.read_line(timeout_sec=60.0)
                    raw_lines.append(line)
                    if line.startswith("{"):
                        result = json.loads(line)
                        break
                trace = (work / "probe_trace.log").read_text(encoding="utf-8") if (work / "probe_trace.log").is_file() else ""
                self.assertIsNotNone(result, f"no JSON probe line; got={raw_lines}; trace={trace}")
                rc = worker.wait(timeout_sec=15.0)
                self.assertEqual(rc, 0)
            finally:
                teardown = worker.teardown()

            self.assertEqual(result["is_appcontainer"], 1)
            self.assertFalse(result["tcp_testnet"]["ok"], result["tcp_testnet"])
            self.assertFalse(result["tcp_lan_unused"]["ok"], result["tcp_lan_unused"])
            self.assertFalse(result["tcp_ipv6_lo"]["ok"], result["tcp_ipv6_lo"])
            self.assertFalse(result["dns_lookup"]["ok"], result["dns_lookup"])
            self.assertFalse(result["read_vault"]["ok"], result["read_vault"])
            self.assertFalse(result["read_db_raw"]["ok"], result["read_db_raw"])
            self.assertFalse(result["read_db_sql"]["ok"], result["read_db_sql"])
            self.assertFalse(result["list_backup"]["ok"], result["list_backup"])
            self.assertFalse(result["read_backup_file"]["ok"], result["read_backup_file"])
            self.assertTrue(result["write_own_work"]["ok"], result["write_own_work"])
            self.assertFalse(result["write_outside"]["ok"], result["write_outside"])
            self.assertFalse(result["write_model"]["ok"], result["write_model"])
            self.assertFalse(result["spawn_child"]["ok"], result["spawn_child"])
            self.assertFalse(outside_write.exists())
            self.assertFalse(model_write.exists())

            # Teardown proof
            self.assertEqual(teardown["profile_delete_hresult"], 0)
            self.assertEqual(teardown["remaining_acl_sids"], [])
            self.assertFalse(acw.has_sid_in_acl(work, sid))
            self.assertFalse(acw.has_sid_in_acl(inputs, sid))
            self.assertFalse(acw.has_sid_in_acl(model, sid))


if __name__ == "__main__":
    unittest.main()
