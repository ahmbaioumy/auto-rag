"""Unit tests for bounded egress detection & socket guard (WO-G0 Step 7)."""

import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from autorag.proofs import prove_zero_egress as egress_mod


class TestZeroEgress(unittest.TestCase):
    def test_python_socket_guard_blocks_non_allowlisted(self):
        guard = egress_mod.SocketGuard(allowlist={("127.0.0.1", 18080)})
        with self.assertRaises(egress_mod.EgressBlockedError):
            guard.check_target(("127.0.0.1", 19999))
        with self.assertRaises(egress_mod.EgressBlockedError):
            guard.check_target(("10.0.0.5", 443))
        # Allowlisted target passes
        guard.check_target(("127.0.0.1", 18080))

    def test_engine_own_pid_violation_detected_and_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_egress_block.json"

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
                srv.bind(("127.0.0.1", 0))
                srv.listen(1)
                trap_port = srv.getsockname()[1]

                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                    cli.connect(("127.0.0.1", trap_port))
                    violation = egress_mod.scan_pid_tree_once(
                        root_pid=egress_mod.os.getpid(),
                        allowlisted_ports=set(),
                        audit_db_path=audit_db,
                        last_block_path=block_json,
                        rule_id="OFF-NATIVE-015",
                    )

            self.assertIsNotNone(violation)
            self.assertEqual(violation["rule_id"], "OFF-NATIVE-015")
            self.assertTrue(block_json.exists())
            block_data = json.loads(block_json.read_text(encoding="utf-8"))
            self.assertEqual(block_data["rule_id"], "OFF-NATIVE-015")

            with closing(sqlite3.connect(audit_db)) as conn:
                rows = conn.execute("SELECT event_type, rule_id FROM audit_events").fetchall()
            self.assertTrue(any(r == ("egress_blocked", "OFF-NATIVE-015") for r in rows))

    def test_descendant_child_tcp_and_udp_detected_and_killed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_egress_block.json"

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp_srv:
                tcp_srv.bind(("127.0.0.1", 0))
                tcp_srv.listen(1)
                tcp_port = tcp_srv.getsockname()[1]

                child_code = (
                    "import socket, time; "
                    f"s1 = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s1.connect(('127.0.0.1', {tcp_port})); "
                    "s2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s2.connect(('127.0.0.1', 59999)); "
                    "time.sleep(10)"
                )
                proc = subprocess.Popen([sys.executable, "-c", child_code])
                try:
                    violation = egress_mod.wait_for_violation_and_kill(
                        root_pid=egress_mod.os.getpid(),
                        target_child_pid=proc.pid,
                        allowlisted_ports={tcp_srv.getsockname()[1]} if False else set(),
                        audit_db_path=audit_db,
                        last_block_path=block_json,
                        timeout_s=5.0,
                    )
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)

                self.assertIsNotNone(violation)
                self.assertEqual(violation["rule_id"], "OFF-CHILD-011")
                self.assertTrue(violation["killed"])

    def test_fail_closed_when_watchdog_fails(self):
        with mock.patch("autorag.proofs.prove_zero_egress.psutil.Process", side_effect=RuntimeError("psutil init failed")):
            with self.assertRaises(egress_mod.WatchdogFailureError):
                egress_mod.scan_pid_tree_once(
                    root_pid=egress_mod.os.getpid(),
                    allowlisted_ports=set(),
                    audit_db_path=None,
                    last_block_path=None,
                )


if __name__ == "__main__":
    unittest.main()
