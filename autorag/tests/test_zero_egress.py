"""Unit tests for bounded egress detection, real socket interception, UDP, and fail-closed AccessDenied."""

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

import psutil

from autorag.proofs import prove_zero_egress as egress_mod


class TestZeroEgress(unittest.TestCase):
    def test_python_socket_guard_real_connect_interception(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            trap_port = srv.getsockname()[1]

            guard = egress_mod.SocketGuard(allowlist={("127.0.0.1", trap_port + 1)})
            with guard.intercept_sockets():
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                    with self.assertRaises(egress_mod.EgressBlockedError):
                        cli.connect(("127.0.0.1", trap_port))

            # Allowlisted port succeeds under interception
            allow_guard = egress_mod.SocketGuard(allowlist={("127.0.0.1", trap_port)})
            with allow_guard.intercept_sockets():
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                    cli.connect(("127.0.0.1", trap_port))

    def test_engine_own_pid_violation_flushes_and_halts_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_egress_block.json"

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
                srv.bind(("127.0.0.1", 0))
                srv.listen(1)
                trap_port = srv.getsockname()[1]

                res = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "autorag.proofs.prove_zero_egress",
                        "--self-halt-probe",
                        "--trap-port",
                        str(trap_port),
                        "--audit-db",
                        str(audit_db),
                        "--last-block",
                        str(block_json),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )

            self.assertEqual(res.returncode, 99)
            self.assertTrue(block_json.exists())
            block_data = json.loads(block_json.read_text(encoding="utf-8"))
            self.assertEqual(block_data["rule_id"], "OFF-NATIVE-015")

            with closing(sqlite3.connect(audit_db)) as conn:
                rows = conn.execute("SELECT event_type, rule_id, protocol FROM audit_events").fetchall()
            self.assertTrue(any(r == ("egress_blocked", "OFF-NATIVE-015", "TCP") for r in rows))

    def test_descendant_child_tcp_only_detected_and_killed(self):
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
                    f"s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.connect(('127.0.0.1', {tcp_port})); "
                    "time.sleep(10)"
                )
                proc = subprocess.Popen([sys.executable, "-c", child_code])
                try:
                    violation = egress_mod.wait_for_violation_and_kill(
                        root_pid=egress_mod.os.getpid(),
                        target_child_pid=proc.pid,
                        allowlisted_ports=set(),
                        audit_db_path=audit_db,
                        last_block_path=block_json,
                        timeout_s=5.0,
                    )
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)

                self.assertEqual(violation["rule_id"], "OFF-CHILD-011")
                self.assertEqual(violation["protocol"], "TCP")
                self.assertTrue(violation["killed"])

    def test_descendant_child_udp_only_detected_and_killed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_egress_block.json"

            child_code = (
                "import socket, time; "
                "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('127.0.0.1', 59998)); "
                "time.sleep(10)"
            )
            proc = subprocess.Popen([sys.executable, "-c", child_code])
            try:
                violation = egress_mod.wait_for_violation_and_kill(
                    root_pid=egress_mod.os.getpid(),
                    target_child_pid=proc.pid,
                    allowlisted_ports=set(),
                    audit_db_path=audit_db,
                    last_block_path=block_json,
                    timeout_s=5.0,
                )
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

            self.assertEqual(violation["rule_id"], "OFF-CHILD-011")
            self.assertEqual(violation["protocol"], "UDP")
            self.assertTrue(violation["killed"])

    def test_fail_closed_on_init_failure_and_access_denied(self):
        with mock.patch("autorag.proofs.prove_zero_egress.psutil.Process", side_effect=RuntimeError("init fail")):
            with self.assertRaises(egress_mod.WatchdogFailureError):
                egress_mod.scan_pid_tree_once(
                    root_pid=egress_mod.os.getpid(),
                    allowlisted_ports=set(),
                    audit_db_path=None,
                    last_block_path=None,
                )

        fake_proc = mock.Mock(pid=99999)
        fake_proc.children.return_value = []
        fake_proc.net_connections.side_effect = psutil.AccessDenied(pid=99999)
        with mock.patch("autorag.proofs.prove_zero_egress.psutil.Process", return_value=fake_proc):
            with self.assertRaises(egress_mod.WatchdogFailureError):
                egress_mod.scan_pid_tree_once(
                    root_pid=99999,
                    allowlisted_ports=set(),
                    audit_db_path=None,
                    last_block_path=None,
                )
            # Documented system PID allow rule exempts only the explicitly allowlisted PID
            res = egress_mod.scan_pid_tree_once(
                root_pid=99999,
                allowlisted_ports=set(),
                audit_db_path=None,
                last_block_path=None,
                allowed_system_pids={99999},
            )
            self.assertIsNone(res)

    def test_soak_pass_marks_enforce_max_gap_health_and_disconnected(self):
        from autorag.testsupport.egress_fixtures import evaluate_soak_pass_marks

        ok = evaluate_soak_pass_marks(
            non_allowlisted_count=0,
            unreadable_socket_errors=0,
            max_poll_gap_ms=245.99,
            max_poll_gap_limit_ms=500.0,
            health_probes_ok=60,
            expected_health_probes=60,
            nic_disconnected=False,
            require_disconnected=False,
        )
        self.assertTrue(ok["all_passed"])

        # Fails when max_poll_gap_ms exceeds limit
        bad_gap = evaluate_soak_pass_marks(
            non_allowlisted_count=0,
            unreadable_socket_errors=0,
            max_poll_gap_ms=650.0,
            max_poll_gap_limit_ms=500.0,
            health_probes_ok=60,
            expected_health_probes=60,
            nic_disconnected=True,
        )
        self.assertFalse(bad_gap["all_passed"])
        self.assertFalse(bad_gap["checks"]["max_poll_gap_within_limit"])

        # Fails when health probes below expected
        bad_health = evaluate_soak_pass_marks(
            non_allowlisted_count=0,
            unreadable_socket_errors=0,
            max_poll_gap_ms=220.0,
            max_poll_gap_limit_ms=500.0,
            health_probes_ok=5,
            expected_health_probes=10,
            nic_disconnected=True,
        )
        self.assertFalse(bad_health["all_passed"])
        self.assertFalse(bad_health["checks"]["health_probes_meet_expected"])

        # Fails when require_disconnected=True and NIC is still connected
        bad_nic = evaluate_soak_pass_marks(
            non_allowlisted_count=0,
            unreadable_socket_errors=0,
            max_poll_gap_ms=220.0,
            max_poll_gap_limit_ms=500.0,
            health_probes_ok=10,
            expected_health_probes=10,
            nic_disconnected=False,
            require_disconnected=True,
        )
        self.assertFalse(bad_nic["all_passed"])
        self.assertFalse(bad_nic["checks"]["network_disconnected_required"])

    def test_wait_for_server_ready_ticks_egress_until_ready(self):
        ticks = {"n": 0}
        probes = {"n": 0}

        def on_tick() -> None:
            ticks["n"] += 1

        def probe() -> bool:
            probes["n"] += 1
            return probes["n"] >= 3

        result = egress_mod.wait_for_server_ready(
            probe=probe,
            on_tick=on_tick,
            timeout_s=5.0,
            poll_s=0.001,
        )
        self.assertEqual(result, 3)
        self.assertEqual(ticks["n"], 3)
        self.assertEqual(probes["n"], 3)

    def test_wait_for_server_ready_ticks_egress_more_often_than_probe(self):
        ticks = {"n": 0}
        probes = {"n": 0}

        def on_tick() -> None:
            ticks["n"] += 1

        def probe() -> bool:
            probes["n"] += 1
            return probes["n"] >= 3

        egress_mod.wait_for_server_ready(
            probe=probe,
            on_tick=on_tick,
            timeout_s=5.0,
            poll_s=0.002,
            probe_interval_s=0.02,
        )
        self.assertGreater(ticks["n"], probes["n"])

    def test_readiness_gap_over_limit_fails_even_when_soak_gap_clean(self):
        readiness_gap_ms = 600.0
        soak_gap_ms = 150.0
        effective = egress_mod.effective_max_poll_gap_ms(readiness_gap_ms, soak_gap_ms)
        self.assertEqual(effective, readiness_gap_ms)
        from autorag.testsupport.egress_fixtures import evaluate_soak_pass_marks

        marks = evaluate_soak_pass_marks(
            non_allowlisted_count=0,
            unreadable_socket_errors=0,
            max_poll_gap_ms=effective,
            max_poll_gap_limit_ms=500.0,
            health_probes_ok=6,
            expected_health_probes=6,
            nic_disconnected=False,
        )
        self.assertFalse(marks["checks"]["max_poll_gap_within_limit"])
        self.assertFalse(marks["all_passed"])

    def test_wait_for_server_ready_fails_clearly_on_timeout(self):
        ticks = {"n": 0}

        def on_tick() -> None:
            ticks["n"] += 1

        with self.assertRaises(RuntimeError) as ctx:
            egress_mod.wait_for_server_ready(
                probe=lambda: False,
                on_tick=on_tick,
                timeout_s=0.02,
                poll_s=0.005,
            )
        self.assertIn("not ready", str(ctx.exception))
        self.assertGreaterEqual(ticks["n"], 1)


if __name__ == "__main__":
    unittest.main()
