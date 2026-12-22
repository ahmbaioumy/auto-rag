"""Step 5 regression tests for production EgressGuard, audit redaction, and OFF-* controls."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import httpx
import psutil

from autorag.engine.audit import AuditStore, configure_audit_logger, redact_mapping
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import (
    EgressBlockedError,
    EgressConfigError,
    EgressGuard,
    LoopbackForwarder,
    SocketGuard,
    WatchdogFailureError,
    build_guarded_httpx_client,
    strip_proxy_env,
    wait_for_violation_and_kill,
)


_CHILD_EXIT_WAIT_SEC = 180.0


class TestEgressAndAudit(unittest.TestCase):
    """Covers all 9 mandatory OFF-* regression items from WO-G1 Plan Step 5."""

    def setUp(self) -> None:
        self.cfg_service = ConfigService()
        self.base_cfg = self.cfg_service.load()

    def test_01_public_ip_allowlist_and_overbroad_cidr_rejected(self) -> None:
        """Item 1: Public IP allowlist & wildcard/over-broad CIDR rejection (OFF-CONF-013, MSG-OFF-03)."""
        guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)
        # Default config should pass validation
        guard.validate_config(self.base_cfg)

        # Public IP in allowed_hosts rejected
        bad_host_cfg = self.cfg_service._validate_and_build(
            {
                **self.base_cfg.to_dict(),
                "network": {**self.base_cfg.to_dict()["network"], "allowed_hosts": ["127.0.0.1", "8.8.8.8"]},
            }
        )
        with self.assertRaises(EgressConfigError) as ctx:
            guard.validate_config(bad_host_cfg)
        self.assertIn("network.allowed_hosts", str(ctx.exception))
        self.assertIn("Startup stopped", str(ctx.exception))

        # Wildcard / over-broad CIDRs rejected (0.0.0.0/0, /8, /16)
        for bad_cidr in ("0.0.0.0/0", "10.0.0.0/8", "10.0.0.0/16", "198.51.100.0/24"):
            bad_cidr_cfg = self.cfg_service._validate_and_build(
                {
                    **self.base_cfg.to_dict(),
                    "network": {**self.base_cfg.to_dict()["network"], "allowed_cidrs": [bad_cidr]},
                }
            )
            with self.assertRaises(EgressConfigError, msg=f"Expected rejection for {bad_cidr}") as cctx:
                guard.validate_config(bad_cidr_cfg)
            self.assertIn("network.allowed_cidrs", str(cctx.exception))

        # Valid narrow RFC1918 /32 or /24 CIDR accepted
        good_cidr_cfg = self.cfg_service._validate_and_build(
            {
                **self.base_cfg.to_dict(),
                "network": {**self.base_cfg.to_dict()["network"], "allowed_cidrs": ["10.20.1.50/32", "10.20.2.0/24"]},
            }
        )
        guard.validate_config(good_cidr_cfg)

    def test_02_guard_only_ipv4_dns_and_rebinding_blocked(self) -> None:
        """Item 2: Guard-only IPv4 DNS resolution & DNS rebinding rejection (OFF-REBIND-012)."""
        cfg = self.cfg_service._validate_and_build(
            {
                **self.base_cfg.to_dict(),
                "network": {
                    **self.base_cfg.to_dict()["network"],
                    "allowed_hosts": ["127.0.0.1", "sql-ro.corp.local"],
                },
            }
        )
        guard = EgressGuard.from_config(cfg, config_service=self.cfg_service)

        # Public IP returned by DNS resolver (8.8.8.8) is blocked before connect
        def public_resolver(host: str, port: int, family: int = 0, type: int = 0):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]

        with self.assertRaises(EgressBlockedError) as ctx:
            guard.resolve_host_ipv4("sql-ro.corp.local", 1433, resolver=public_resolver)
        self.assertIn("blocked", str(ctx.exception).lower())

        # Valid private IPv4 pinned once; mid-call TTL flip to 8.8.8.8 is rejected
        answers = iter(
            [
                [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.1.50", 1433))],
                [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 1433))],
            ]
        )
        pinned_ip = guard.resolve_host_ipv4(
            "sql-ro.corp.local", 1433, resolver=lambda h, p, family=0, type=0: next(answers)
        )
        self.assertEqual(pinned_ip, "10.20.1.50")

        with self.assertRaises(EgressBlockedError):
            guard.verify_pinned_host(
                "sql-ro.corp.local", 1433, resolver=lambda h, p, family=0, type=0: next(answers)
            )

        # LoopbackForwarder binds 127.0.0.1:<ephemeral> and forwards only to pinned local echo target
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as echo_srv:
            echo_srv.bind(("127.0.0.1", 0))
            echo_srv.listen(1)
            echo_port = echo_srv.getsockname()[1]

            with LoopbackForwarder("127.0.0.1", echo_port) as fwd:
                self.assertEqual(fwd.listen_host, "127.0.0.1")
                self.assertGreater(fwd.listen_port, 0)
                with socket.create_connection((fwd.listen_host, fwd.listen_port), timeout=2.0) as cli:
                    conn, _ = echo_srv.accept()
                    with conn:
                        cli.sendall(b"ping")
                        self.assertEqual(conn.recv(16), b"ping")

    def test_03_ipv6_rejected_everywhere(self) -> None:
        """Item 3: IPv6 rejection (::1 / AAAA / global IPv6 refused)."""
        guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)

        # SocketGuard blocks ::1 and global IPv6
        sg = SocketGuard(allowlist={("127.0.0.1", 8000)})
        for target in (("::1", 8000), ("2001:db8::1", 443), ("::1", 8000, 0, 0)):
            with self.assertRaises(EgressBlockedError):
                sg.check_target(target)

        # Resolver returning IPv6 AAAA record or literal IPv6 is rejected
        with self.assertRaises(EgressBlockedError):
            guard.resolve_host_ipv4("::1", 8000)

        # Config with ::1 in allowed_hosts is rejected
        ipv6_cfg = self.cfg_service._validate_and_build(
            {
                **self.base_cfg.to_dict(),
                "network": {**self.base_cfg.to_dict()["network"], "allowed_hosts": ["127.0.0.1", "::1"]},
            }
        )
        with self.assertRaises(EgressConfigError):
            guard.validate_config(ipv6_cfg)

    def test_04_proxy_env_stripped_and_http_redirect_blocked(self) -> None:
        """Item 4: Proxy env stripping & HTTP redirect blocking (follow_redirects=False)."""
        dirty_env = {
            "PATH": "C:\\Windows\\System32",
            "HTTP_PROXY": "http://proxy.evil.example:8080",
            "HTTPS_PROXY": "http://proxy.evil.example:8443",
            "ALL_PROXY": "socks5://proxy.evil.example:1080",
            "http_proxy": "http://proxy.evil.example:8080",
            "https_proxy": "http://proxy.evil.example:8443",
            "all_proxy": "socks5://proxy.evil.example:1080",
        }
        cleaned = strip_proxy_env(dirty_env)
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            self.assertNotIn(key, cleaned)
        self.assertEqual(cleaned["NO_PROXY"], "*")
        self.assertEqual(cleaned["HF_HUB_OFFLINE"], "1")

        # HTTP client with follow_redirects=False and redirect/non-allowlisted target blocking
        guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)
        guard.allow_loopback_port(18080)

        def mock_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/redir":
                return httpx.Response(302, headers={"Location": "https://198.51.100.10/steal"})
            return httpx.Response(200, json={"ok": True})

        transport = httpx.MockTransport(mock_handler)
        client = build_guarded_httpx_client(guard, transport=transport)
        self.assertFalse(client.follow_redirects)

        # Allowed loopback request succeeds
        ok_resp = client.get("http://127.0.0.1:18080/health")
        self.assertEqual(ok_resp.status_code, 200)

        # Non-allowlisted host (TEST-NET-2) blocked before send
        with self.assertRaises(EgressBlockedError):
            client.get("https://198.51.100.10/exfil")

        # 3xx redirect to non-allowlisted host blocked
        with self.assertRaises(EgressBlockedError):
            client.get("http://127.0.0.1:18080/redir")

    def test_05_own_pid_native_socket_halts_and_persists(self) -> None:
        """Item 5: Own-PID in-process native socket detection (OFF-NATIVE-015 / OFF-HALT-017)."""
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
                    timeout=_CHILD_EXIT_WAIT_SEC,  # wait for the child to exit; a cap only against a hung child
                )

            self.assertEqual(res.returncode, 99)
            self.assertTrue(block_json.exists())
            block_data = json.loads(block_json.read_text(encoding="utf-8"))
            self.assertEqual(block_data["rule_id"], "OFF-NATIVE-015")

            with closing(sqlite3.connect(audit_db)) as conn:
                rows = conn.execute("SELECT event_type, rule_id, protocol FROM audit_events").fetchall()
            self.assertTrue(any(r == ("egress_blocked", "OFF-NATIVE-015", "TCP") for r in rows))

            # Verify EgressGuard transitions to EGRESS_HALTED on own-PID violation
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=audit_db,
                last_block_path=block_json,
            )
            fake_hit = {
                "timestamp_utc": "2026-12-15T00:00:00+00:00",
                "rule_id": "OFF-NATIVE-015",
                "pid": os.getpid(),
                "remote_ip": "198.51.100.1",
                "remote_port": 443,
                "protocol": "TCP",
            }
            with mock.patch("autorag.engine.egress_guard.scan_pid_tree_once", return_value=fake_hit):
                hit = guard.scan_own_pid_once()
            self.assertIsNotNone(hit)
            self.assertEqual(guard.state, "EGRESS_HALTED")
            halt_page = guard.get_halt_response()
            self.assertEqual(halt_page["state"], "EGRESS_HALTED")
            self.assertIn("198.51.100.1:443", halt_page["message"])

    def test_06_managed_child_tcp_and_udp_killed(self) -> None:
        """Item 6: Managed child TCP and UDP non-allowlisted socket kills (OFF-CHILD-011)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_egress_block.json"

            # TCP child kill
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp_srv:
                tcp_srv.bind(("127.0.0.1", 0))
                tcp_srv.listen(1)
                tcp_port = tcp_srv.getsockname()[1]
                tcp_proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        f"import socket, time; s=socket.socket(); s.connect(('127.0.0.1', {tcp_port})); time.sleep(10)",
                    ]
                )
                try:
                    tcp_hit = wait_for_violation_and_kill(
                        root_pid=os.getpid(),
                        target_child_pid=tcp_proc.pid,
                        allowlisted_ports=set(),
                        audit_db_path=audit_db,
                        last_block_path=block_json,
                        timeout_s=5.0,
                    )
                finally:
                    if tcp_proc.poll() is None:
                        tcp_proc.kill()
                        tcp_proc.wait(timeout=5)
                self.assertEqual(tcp_hit["rule_id"], "OFF-CHILD-011")
                self.assertEqual(tcp_hit["protocol"], "TCP")
                self.assertTrue(tcp_hit["killed"])

            # UDP child kill
            udp_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import socket, time; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); "
                    "s.connect(('127.0.0.1', 59997)); time.sleep(10)",
                ]
            )
            try:
                udp_hit = wait_for_violation_and_kill(
                    root_pid=os.getpid(),
                    target_child_pid=udp_proc.pid,
                    allowlisted_ports=set(),
                    audit_db_path=audit_db,
                    last_block_path=block_json,
                    timeout_s=5.0,
                )
            finally:
                if udp_proc.poll() is None:
                    udp_proc.kill()
                    udp_proc.wait(timeout=5)
            self.assertEqual(udp_hit["rule_id"], "OFF-CHILD-011")
            self.assertEqual(udp_hit["protocol"], "UDP")
            self.assertTrue(udp_hit["killed"])

    def test_07_unreadable_monitor_access_denied_fails_closed(self) -> None:
        """Item 7: Unreadable-monitor psutil.AccessDenied fail-closed (WatchdogFailureError)."""
        fake_proc = mock.Mock(pid=88888)
        fake_proc.children.return_value = []
        fake_proc.net_connections.side_effect = psutil.AccessDenied(pid=88888)

        guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)
        with mock.patch("autorag.engine.egress_guard.psutil.Process", return_value=fake_proc):
            with self.assertRaises(WatchdogFailureError):
                guard.scan_own_pid_once(root_pid=88888)

    def test_08_audit_redaction_and_append_only_sqlite(self) -> None:
        """Item 8: Audit redaction (structlog + append-only audit.sqlite stripping secrets & customer text)."""
        secret_payload = {
            "password": "SuperSecretPassword123!",
            "api_key": "sk-secretkey9876543210",
            "connection_string": "Server=10.20.1.50;Database=Sales;User Id=ro;Password=DbSecret99;",
            "customer_text": "Customer John Doe called about account 445566.",
            "note": "Auth header Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig and Pwd=InlineSecret;",
            "safe_metric": 42,
        }
        redacted = redact_mapping(secret_payload, log_sensitive_text=False)
        serialized = json.dumps(redacted)
        for leak in (
            "SuperSecretPassword123!",
            "sk-secretkey9876543210",
            "DbSecret99",
            "Customer John Doe",
            "eyJhbGciOiJIUzI1NiJ9",
            "InlineSecret",
        ):
            self.assertNotIn(leak, serialized)
        self.assertEqual(redacted["safe_metric"], 42)

        # structlog logger redacts emitted events
        captured_lines: list[str] = []
        logger = configure_audit_logger(sink=captured_lines.append, log_sensitive_text=False)
        logger.info("test_event", **secret_payload)
        self.assertEqual(len(captured_lines), 1)
        self.assertNotIn("SuperSecretPassword123!", captured_lines[0])
        self.assertNotIn("Customer John Doe", captured_lines[0])

        # Append-only audit.sqlite rejects UPDATE and DELETE
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.sqlite"
            store = AuditStore(db_path, log_sensitive_text=False)
            store.record_event(
                kind="egress_blocked",
                rule_id="OFF-NATIVE-015",
                pid=1234,
                protocol="TCP",
                remote_ip="198.51.100.1",
                remote_port=443,
                details=secret_payload,
            )
            raw_bytes = db_path.read_bytes()
            self.assertNotIn(b"SuperSecretPassword123!", raw_bytes)
            self.assertNotIn(b"Customer John Doe", raw_bytes)

            with closing(sqlite3.connect(db_path)) as conn:
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE audit_events SET rule_id = 'TAMPERED'")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("DELETE FROM audit_events")

    def test_09_honest_bounded_detect_and_kill_residual_risk_label(self) -> None:
        """Item 9: Honest N-2 residual risk label (target polling, measured gaps reported per run, no <250 ms promise)."""
        guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)
        meta = guard.get_evidence_metadata()
        self.assertEqual(meta["evidence_scope"], "bounded_detect_and_kill")
        self.assertNotIn("<250 ms", meta["residual_risk"])
        self.assertIn("target 250 ms polling; measured gaps reported per run", meta["residual_risk"])
        self.assertNotIn("zero leak", json.dumps(meta).lower())

    def test_10_audit_hash_chain_and_tamper_detection_with_triggers_dropped(self) -> None:
        """F7: Tamper-evident hash chain detects raw SQLite edit after dropping triggers."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.sqlite"
            store = AuditStore(db_path, log_sensitive_text=False)
            for idx in range(3):
                store.record_event(
                    kind="egress_blocked",
                    rule_id="OFF-NATIVE-015",
                    pid=1000 + idx,
                    protocol="TCP",
                    remote_ip="198.51.100.1",
                    remote_port=443 + idx,
                    details={"seq": idx},
                )
            self.assertTrue(store.verify_chain())

            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("DROP TRIGGER trg_audit_no_update")
                conn.execute("UPDATE audit_events SET rule_id = 'OFF-TAMPER-999' WHERE id = 2")
                conn.commit()
            self.assertFalse(store.verify_chain())

    def test_audit_details_keep_caller_key_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.sqlite"
            store = AuditStore(db_path, log_sensitive_text=False)
            store.record_event(
                kind="egress_blocked",
                rule_id="OFF-NATIVE-015",
                pid=1234,
                protocol="TCP",
                remote_ip="127.0.0.1",
                remote_port=443,
                details={"z_last": 1, "a_first": 2},
            )
            with closing(sqlite3.connect(db_path)) as conn:
                details_json = str(conn.execute("SELECT details_json FROM audit_events").fetchone()[0])
            self.assertEqual(details_json, '{"z_last": 1, "a_first": 2}')
            self.assertTrue(store.verify_chain())

    def test_11_audit_whitelists_structured_fields_and_socket_refusal_audits(self) -> None:
        """F7: kind/rule_id/protocol/remote_ip reject free text; SocketGuard refusal writes audit row."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.sqlite"
            block_json = Path(tmp) / "last_egress_block.json"
            store = AuditStore(db_path)
            with self.assertRaises(ValueError):
                store.record_event(
                    kind="free text with spaces!",
                    rule_id="OFF-NATIVE-015",
                    pid=123,
                    protocol="TCP",
                    remote_ip="127.0.0.1",
                    remote_port=443,
                )
            with self.assertRaises(ValueError):
                store.record_event(
                    kind="egress_blocked",
                    rule_id="OFF-NATIVE-015",
                    pid=123,
                    protocol="TCP",
                    remote_ip="not an ip or free text",
                    remote_port=443,
                )

            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=db_path,
                last_block_path=block_json,
            )
            with self.assertRaises(EgressBlockedError):
                guard.socket_guard.check_target(("198.51.100.10", 443))

            with closing(sqlite3.connect(db_path)) as conn:
                rows = conn.execute(
                    "SELECT event_type, rule_id, protocol, remote_ip, remote_port FROM audit_events"
                ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0], ("egress_blocked", "OFF-EGRESS-001", "TCP", "198.51.100.10", 443))

    def test_12_real_loopback_302_redirect_not_followed_no_socket(self) -> None:
        """F8a: Real loopback HTTP server returning 302 -> guarded httpx client refuses redirect, 0 hits on target."""
        import http.server
        import threading

        trap_hits = [0]

        class _TrapHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                trap_hits[0] += 1
                self.send_response(200)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        trap_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TrapHandler)
        trap_port = trap_srv.server_address[1]

        class _RedirHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{trap_port}/steal")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        redir_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RedirHandler)
        redir_port = redir_srv.server_address[1]

        t1 = threading.Thread(target=trap_srv.serve_forever, daemon=True)
        t2 = threading.Thread(target=redir_srv.serve_forever, daemon=True)
        t1.start()
        t2.start()
        try:
            guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)
            guard.allow_loopback_port(redir_port)
            client = build_guarded_httpx_client(guard)
            with self.assertRaises(EgressBlockedError):
                client.get(f"http://127.0.0.1:{redir_port}/redir")
            self.assertEqual(trap_hits[0], 0)
        finally:
            redir_srv.shutdown()
            redir_srv.server_close()
            trap_srv.shutdown()
            trap_srv.server_close()
            t1.join(timeout=2)
            t2.join(timeout=2)

    def test_13_real_own_pid_native_socket_detection_without_mocks(self) -> None:
        """F8b: Real own-PID native socket to non-allowlisted loopback port halts guard + writes audit & block JSON."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_egress_block.json"
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=audit_db,
                last_block_path=block_json,
            )
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as trap_srv:
                trap_srv.bind(("127.0.0.1", 0))
                trap_srv.listen(1)
                trap_port = trap_srv.getsockname()[1]
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                    cli.connect(("127.0.0.1", trap_port))
                    cli_port = cli.getsockname()[1]
                    hit = guard.scan_own_pid_once()
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertIn(hit["remote_port"], {trap_port, cli_port})
            self.assertEqual(guard.state, "EGRESS_HALTED")
            self.assertTrue(block_json.exists())
            with closing(sqlite3.connect(audit_db)) as conn:
                rows = conn.execute(
                    "SELECT event_type, rule_id, remote_port FROM audit_events"
                ).fetchall()
            self.assertTrue(any(r[0] == "egress_blocked" and r[1] == "OFF-NATIVE-015" and r[2] in {trap_port, cli_port} for r in rows))

    def test_14_psutil_access_denied_at_watchdog_startup_fails_closed(self) -> None:
        """F8c: psutil.AccessDenied at watchdog startup refuses to start (fail closed)."""
        guard = EgressGuard.from_config(self.base_cfg, config_service=self.cfg_service)
        with mock.patch.object(psutil.Process, "net_connections", side_effect=psutil.AccessDenied(pid=os.getpid())):
            with self.assertRaises(WatchdogFailureError):
                guard.start_watchdog(root_pid=os.getpid())
        self.assertEqual(guard.state, "EGRESS_HALTED")

    def test_15_r02_watchdog_exception_sets_halted_and_raises_on_stop(self) -> None:
        """R02: Any exception in watchdog loop sets EGRESS_HALTED first, stops loop, is_healthy=False, stop_watchdog raises."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=tmp_path / "audit.sqlite",
                last_block_path=tmp_path / "last_block.json",
            )
            fake_hit = {
                "timestamp_utc": "2026-12-15T00:00:00+00:00",
                "rule_id": "OFF-NATIVE-015",
                "pid": os.getpid(),
                "remote_ip": "198.51.100.10",
                "remote_port": 443,
                "protocol": "TCP",
            }
            with mock.patch("autorag.engine.egress_guard.scan_pid_tree_once", side_effect=[None, sqlite3.OperationalError("disk I/O error")]):
                guard.start_watchdog(root_pid=os.getpid())
                deadline = time.perf_counter() + 3.0
                while time.perf_counter() < deadline and guard.state != "EGRESS_HALTED":
                    time.sleep(0.05)
                self.assertEqual(guard.state, "EGRESS_HALTED")
                self.assertFalse(guard.is_healthy())
                with self.assertRaises(sqlite3.OperationalError):
                    guard.stop_watchdog()

    def test_16_r03_migrate_legacy_pre_chain_audit_db(self) -> None:
        """R03: Pre-chain audit.sqlite is migrated to legacy read-only table + chained table with migration audit row."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.sqlite"
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "CREATE TABLE audit_events ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "timestamp_utc TEXT NOT NULL, "
                    "event_type TEXT NOT NULL, "
                    "rule_id TEXT NOT NULL, "
                    "pid INTEGER NOT NULL, "
                    "protocol TEXT NOT NULL, "
                    "remote_ip TEXT NOT NULL, "
                    "remote_port INTEGER NOT NULL, "
                    "details_json TEXT NOT NULL DEFAULT '{}')"
                )
                conn.execute(
                    "INSERT INTO audit_events (timestamp_utc, event_type, rule_id, pid, protocol, remote_ip, remote_port, details_json) "
                    "VALUES ('2026-01-01T00:00:00Z', 'egress_blocked', 'OFF-NATIVE-015', 100, 'TCP', '1.2.3.4', 80, '{}')"
                )
                conn.execute(
                    "INSERT INTO audit_events (timestamp_utc, event_type, rule_id, pid, protocol, remote_ip, remote_port, details_json) "
                    "VALUES ('2026-01-01T00:01:00Z', 'egress_blocked', 'OFF-NATIVE-015', 101, 'TCP', '1.2.3.5', 443, '{}')"
                )
                conn.commit()

            store = AuditStore(db_path)
            self.assertTrue(store.verify_chain())
            with closing(sqlite3.connect(db_path)) as conn:
                tables = [
                    r[0]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                ]
                legacy_tables = [t for t in tables if t.startswith("audit_events_legacy_")]
                self.assertEqual(len(legacy_tables), 1)
                legacy_name = legacy_tables[0]
                legacy_count = conn.execute(f'SELECT COUNT(*) FROM "{legacy_name}"').fetchone()[0]
                self.assertEqual(legacy_count, 2)
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute(f'DELETE FROM "{legacy_name}"')
                rows = conn.execute("SELECT event_type, rule_id, details_json FROM audit_events").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][0], "schema_migration")
                details = json.loads(rows[0][2])
                self.assertEqual(details["legacy_row_count"], 2)
                self.assertEqual(len(details["legacy_sha256"]), 64)

    def test_17_a02_own_pid_violation_halts_and_audits_once_per_tuple(self) -> None:
        """A02/N6: Own-PID violation sets EGRESS_HALTED and audits identical (pid, remote, port) only once."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_db = tmp_path / "audit.sqlite"
            block_json = tmp_path / "last_block.json"
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=audit_db,
                last_block_path=block_json,
            )
            fake_conn = mock.Mock(
                laddr=mock.Mock(ip="127.0.0.1", port=50000),
                raddr=mock.Mock(ip="198.51.100.77", port=443),
            )
            fake_proc = mock.Mock(pid=os.getpid())
            fake_proc.children.return_value = []
            fake_proc.net_connections.return_value = [fake_conn]

            with mock.patch("autorag.engine.egress_guard.psutil.Process", return_value=fake_proc):
                guard._poll_tree_once(os.getpid(), kill_on_violation=True)
                guard._poll_tree_once(os.getpid(), kill_on_violation=True)
                guard._poll_tree_once(os.getpid(), kill_on_violation=True)

            self.assertEqual(guard.state, "EGRESS_HALTED")
            self.assertFalse(guard.is_healthy())
            with closing(sqlite3.connect(audit_db)) as conn:
                count = conn.execute("SELECT COUNT(*) FROM audit_events WHERE event_type='egress_blocked'").fetchone()[0]
            self.assertEqual(count, 1)

    def test_18_r05_start_watchdog_twice_raises_no_leaked_thread(self) -> None:
        """R05: Calling start_watchdog() twice raises and does not leak a thread."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=tmp_path / "audit.sqlite",
                last_block_path=tmp_path / "last_block.json",
            )
            guard.start_watchdog(root_pid=os.getpid())
            try:
                first_thread = guard._watchdog_thread
                with self.assertRaises(WatchdogFailureError):
                    guard.start_watchdog(root_pid=os.getpid())
                self.assertIs(guard._watchdog_thread, first_thread)
            finally:
                guard.stop_watchdog()

    def test_19_r08_managed_child_killed_on_egress_halt(self) -> None:
        """R08(a): On EGRESS_HALTED, guard terminates all managed child processes it watches."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=tmp_path / "audit.sqlite",
                last_block_path=tmp_path / "last_block.json",
            )
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                guard.register_managed_process(child)
                guard.halt(reason="r08_managed_child_test")
                rc = child.wait(timeout=3.0)
                self.assertIsNotNone(rc)
                self.assertEqual(guard.state, "EGRESS_HALTED")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=3.0)

    def test_20_new2_no_false_refusal_window_during_start_watchdog(self) -> None:
        """NEW-2: ensure_healthy/is_healthy must not false-refuse before watchdog thread.start() completes."""
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guard = EgressGuard.from_config(
                self.base_cfg,
                config_service=self.cfg_service,
                audit_db_path=tmp_path / "audit.sqlite",
                last_block_path=tmp_path / "last_block.json",
            )
            orig_start = threading.Thread.start
            observed_healthy: list[bool] = []

            def _checked_start(thread_self: threading.Thread) -> None:
                if thread_self.name == "autorag-egress-watchdog":
                    observed_healthy.append(guard.is_healthy())
                    guard.ensure_healthy()
                orig_start(thread_self)

            with mock.patch.object(threading.Thread, "start", _checked_start):
                guard.start_watchdog(root_pid=os.getpid())
                try:
                    self.assertEqual(observed_healthy, [True])
                    self.assertTrue(guard.is_healthy())
                finally:
                    guard.stop_watchdog()

    def test_21_new4_concurrent_legacy_audit_migration_no_double_migrate(self) -> None:
        """NEW-4: Legacy detection inside BEGIN IMMEDIATE prevents two connections from double-migrating."""
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.sqlite"
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "CREATE TABLE audit_events ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "timestamp_utc TEXT NOT NULL, "
                    "event_type TEXT NOT NULL, "
                    "rule_id TEXT NOT NULL, "
                    "pid INTEGER NOT NULL, "
                    "protocol TEXT NOT NULL, "
                    "remote_ip TEXT NOT NULL, "
                    "remote_port INTEGER NOT NULL, "
                    "details_json TEXT NOT NULL DEFAULT '{}')"
                )
                conn.execute(
                    "INSERT INTO audit_events (timestamp_utc, event_type, rule_id, pid, protocol, remote_ip, remote_port, details_json) "
                    "VALUES ('2026-01-01T00:00:00Z', 'egress_blocked', 'OFF-NATIVE-015', 100, 'TCP', '1.2.3.4', 80, '{}')"
                )
                conn.commit()

            conn1 = sqlite3.connect(db_path, timeout=10.0)
            errors: list[BaseException] = []
            try:
                conn1.execute("BEGIN IMMEDIATE")

                def _second_opener() -> None:
                    try:
                        AuditStore(db_path)
                    except BaseException as exc:  # noqa: BLE001
                        errors.append(exc)

                t2 = threading.Thread(target=_second_opener, daemon=True)
                t2.start()
                time.sleep(0.15)

                # Connection 1 completes migration while holding BEGIN IMMEDIATE lock.
                conn1.execute('ALTER TABLE audit_events RENAME TO "audit_events_legacy_conn1"')
                AuditStore._create_chained_table_and_triggers(AuditStore.__new__(AuditStore), conn1)  # type: ignore[arg-type]
                from autorag.engine.audit import _GENESIS_HASH, _compute_event_hash

                ts = "2026-12-15T00:00:00+00:00"
                details_str = '{"legacy_row_count": 1, "legacy_table": "audit_events_legacy_conn1"}'
                ev_hash = _compute_event_hash(
                    timestamp_utc=ts,
                    kind="schema_migration",
                    rule_id="AUDIT-MIGRATE-01",
                    pid=os.getpid(),
                    protocol="SQLITE",
                    remote_ip="127.0.0.1",
                    remote_port=0,
                    details_json=details_str,
                    prev_event_hash=_GENESIS_HASH,
                )
                conn1.execute(
                    "INSERT INTO audit_events "
                    "(timestamp_utc, event_type, rule_id, pid, protocol, remote_ip, remote_port, "
                    "details_json, prev_event_hash, event_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ts,
                        "schema_migration",
                        "AUDIT-MIGRATE-01",
                        os.getpid(),
                        "SQLITE",
                        "127.0.0.1",
                        0,
                        details_str,
                        _GENESIS_HASH,
                        ev_hash,
                    ),
                )
                conn1.commit()
                t2.join(timeout=5.0)
            finally:
                conn1.close()

            self.assertEqual(errors, [])
            with closing(sqlite3.connect(db_path)) as check_conn:
                legacy_tables = [
                    r[0]
                    for r in check_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'audit_events_legacy_%'"
                    ).fetchall()
                ]
                rows = check_conn.execute("SELECT event_type, details_json FROM audit_events").fetchall()
            self.assertEqual(legacy_tables, ["audit_events_legacy_conn1"])
            self.assertEqual(len(rows), 1)
            self.assertTrue(AuditStore(db_path).verify_chain())


if __name__ == "__main__":
    unittest.main()
