"""Tests for OI-35: real pytds.connect() TDS PRELOGIN + TLS-in-TDS through Step 5 EgressGuard forwarder."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import OpenSSL.SSL
import pytds
import pytds.tds_base

from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard, LoopbackForwarder
from autorag.engine.tds_tls import (
    ForwarderConfigError,
    LoopbackTdsTlsServer,
    _generate_ephemeral_ca_and_server_cert,
    connect_tds_tls,
    get_live_sql_status,
    measure_bytes_to_other_dest,
    reject_trust_server_certificate,
    validate_tds_tls_options,
)

# Fake test-only credentials (never used against any real database)
_FAKE_TEST_USER = "oi35_fake_ro_user"
_FAKE_TEST_PASS = "oi35_fake_ro_pass_not_real"
_EXPECTED_HOST = "sql-ro.corp.local"
_WRONG_HOST = "other-host.corp.local"


def _make_guard(tmp_dir: Path) -> EgressGuard:
    svc = ConfigService()
    return EgressGuard(
        allowed_hosts=["127.0.0.1", _EXPECTED_HOST],
        allowed_cidrs=[],
        resolve_and_check_ip=True,
        engine_host="127.0.0.1",
        poll_ms=250,
        config_service=svc,
        audit_db_path=tmp_dir / "audit.sqlite",
        last_block_path=tmp_dir / "last_egress_block.json",
    )


class TestOi35PytdsTls(unittest.TestCase):
    def test_case1_positive_pytds_tls_through_egress_forwarder(self) -> None:
        """Case 1: Real pytds.connect() with valid CA + matching SAN completes TLS-in-TDS via EgressGuard forwarder."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
                tmp_dir, _EXPECTED_HOST, valid_hours=24
            )
            guard = _make_guard(tmp_dir)

            with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=0x01) as srv:
                with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                    guard.allow_loopback_port(fwd.listen_port)
                    guard.allow_loopback_port(srv.port)
                    allowed = {("127.0.0.1", fwd.listen_port), ("127.0.0.1", srv.port)}
                    with guard.socket_guard.intercept_sockets():
                        with measure_bytes_to_other_dest(allowed) as egress_stats:
                            conn = connect_tds_tls(
                                forwarder_host="127.0.0.1",
                                forwarder_port=fwd.listen_port,
                                server_hostname=_EXPECTED_HOST,
                                cafile=ca_pem,
                                validate_host=True,
                                user=_FAKE_TEST_USER,
                                password=_FAKE_TEST_PASS,
                            )
                            try:
                                self.assertIsInstance(conn, pytds.NonMarsConnection)
                                self.assertEqual(conn.tds_version, 0x74000004)
                            finally:
                                conn.close()

            self.assertEqual(srv.prelogin_count, 1)
            self.assertEqual(srv.tls_handshakes_completed, 1)
            self.assertEqual(srv.login_packet_count, 1)
            self.assertEqual(srv.client_sni_hostnames, [_EXPECTED_HOST])
            self.assertGreater(egress_stats["bytes_to_allowed_dest"], 0)
            self.assertEqual(egress_stats["bytes_to_other_dest"], 0)

    def test_case2_wrong_san_rejected_before_login(self) -> None:
        """Case 2: Wrong SAN (other-host.corp.local) fails TLS verification before any LOGIN packet."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_dir = tmp_dir / "ca"
            ca_dir.mkdir()
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
                ca_dir, _WRONG_HOST, valid_hours=24
            )
            guard = _make_guard(tmp_dir)

            with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=0x01) as srv:
                with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                    guard.allow_loopback_port(fwd.listen_port)
                    guard.allow_loopback_port(srv.port)
                    with guard.socket_guard.intercept_sockets():
                        with self.assertRaises(pytds.tds_base.Error) as ctx:
                            connect_tds_tls(
                                forwarder_host="127.0.0.1",
                                forwarder_port=fwd.listen_port,
                                server_hostname=_EXPECTED_HOST,
                                cafile=ca_pem,
                                validate_host=True,
                                user=_FAKE_TEST_USER,
                                password=_FAKE_TEST_PASS,
                            )

            self.assertIn(_EXPECTED_HOST, str(ctx.exception))
            self.assertEqual(srv.prelogin_count, 1)
            self.assertEqual(srv.login_packet_count, 0)
            self.assertFalse(srv.contains_credential_bytes(_FAKE_TEST_USER, _FAKE_TEST_PASS))

    def test_case3_untrusted_ca_rejected_before_login(self) -> None:
        """Case 3: Server cert signed by an untrusted CA fails TLS verification before any LOGIN packet."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            trusted_dir = tmp_dir / "trusted"
            untrusted_dir = tmp_dir / "untrusted"
            trusted_dir.mkdir()
            untrusted_dir.mkdir()

            trusted_ca_pem, _, _ = _generate_ephemeral_ca_and_server_cert(
                trusted_dir, _EXPECTED_HOST, valid_hours=24
            )
            _, untrusted_srv_pem, untrusted_key_pem = _generate_ephemeral_ca_and_server_cert(
                untrusted_dir, _EXPECTED_HOST, valid_hours=24
            )
            guard = _make_guard(tmp_dir)

            with LoopbackTdsTlsServer(
                cert_pem=untrusted_srv_pem, key_pem=untrusted_key_pem, prelogin_enc_flag=0x01
            ) as srv:
                with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                    guard.allow_loopback_port(fwd.listen_port)
                    guard.allow_loopback_port(srv.port)
                    with guard.socket_guard.intercept_sockets():
                        with self.assertRaises(OpenSSL.SSL.Error):
                            connect_tds_tls(
                                forwarder_host="127.0.0.1",
                                forwarder_port=fwd.listen_port,
                                server_hostname=_EXPECTED_HOST,
                                cafile=trusted_ca_pem,
                                validate_host=True,
                                user=_FAKE_TEST_USER,
                                password=_FAKE_TEST_PASS,
                            )

            self.assertEqual(srv.prelogin_count, 1)
            self.assertEqual(srv.login_packet_count, 0)
            self.assertFalse(srv.contains_credential_bytes(_FAKE_TEST_USER, _FAKE_TEST_PASS))

    def test_case4_downgrade_and_config_guards_rejected(self) -> None:
        """Case 4: ENCRYPT_NOT_SUP / ENCRYPT_OFF refused before login; unsafe TLS options fail with MSG-OFF-03."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
                tmp_dir, _EXPECTED_HOST, valid_hours=24
            )
            guard = _make_guard(tmp_dir)

            for enc_flag in (0x02, 0x00):  # ENCRYPT_NOT_SUP, ENCRYPT_OFF
                with self.subTest(enc_flag=enc_flag):
                    with LoopbackTdsTlsServer(
                        cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=enc_flag
                    ) as srv:
                        with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                            guard.allow_loopback_port(fwd.listen_port)
                            guard.allow_loopback_port(srv.port)
                            with guard.socket_guard.intercept_sockets():
                                with self.assertRaises(pytds.tds_base.Error):
                                    connect_tds_tls(
                                        forwarder_host="127.0.0.1",
                                        forwarder_port=fwd.listen_port,
                                        server_hostname=_EXPECTED_HOST,
                                        cafile=ca_pem,
                                        validate_host=True,
                                        user=_FAKE_TEST_USER,
                                        password=_FAKE_TEST_PASS,
                                    )
                    self.assertEqual(srv.prelogin_count, 1)
                    self.assertEqual(srv.login_packet_count, 0)
                    self.assertFalse(srv.contains_credential_bytes(_FAKE_TEST_USER, _FAKE_TEST_PASS))

            svc = ConfigService()
            expected_tsc = svc.get_message("MSG-OFF-03", config_key="sources.trust_server_certificate")
            with self.assertRaises(ForwarderConfigError) as ctx_dict:
                reject_trust_server_certificate({"TrustServerCertificate": "yes"}, config_service=svc)
            self.assertEqual(str(ctx_dict.exception), f"MSG-OFF-03: {expected_tsc}")

            with self.assertRaises(ForwarderConfigError) as ctx_tsc:
                validate_tds_tls_options(
                    cafile=ca_pem, validate_host=True, trust_server_certificate=True, config_service=svc
                )
            self.assertEqual(str(ctx_tsc.exception), f"MSG-OFF-03: {expected_tsc}")

            expected_vh = svc.get_message("MSG-OFF-03", config_key="sources.tls_validate_host")
            with self.assertRaises(ForwarderConfigError) as ctx_vh:
                validate_tds_tls_options(
                    cafile=ca_pem, validate_host=False, trust_server_certificate=False, config_service=svc
                )
            self.assertEqual(str(ctx_vh.exception), f"MSG-OFF-03: {expected_vh}")

            expected_ca = svc.get_message("MSG-OFF-03", config_key="sources.tls_cafile")
            with self.assertRaises(ForwarderConfigError) as ctx_ca:
                validate_tds_tls_options(
                    cafile=None, validate_host=True, trust_server_certificate=False, config_service=svc
                )
            self.assertEqual(str(ctx_ca.exception), f"MSG-OFF-03: {expected_ca}")

    def test_case5_live_sql_deferred_and_disabled(self) -> None:
        """Case 5: Live SQL Server stays disabled and deferred until OWNER-SQL-01."""
        status = get_live_sql_status()
        self.assertEqual(status["live_sql_status"], "DEFERRED_TO_OWNER_SQL")
        self.assertFalse(status["sql_server_enabled"])
        self.assertFalse(status["python_tds_enabled"])


class TestOi35HostnameMatcherFix(unittest.TestCase):
    """F5: Strict RFC 6125 / IDNA / IP SAN hostname matcher and scoped monkeypatch."""

    @staticmethod
    def _build_cert(
        *,
        cn: str = _EXPECTED_HOST,
        san_entries: list[Any] | None = None,
    ) -> Any:
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        now = datetime.now(timezone.utc)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        builder = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=1))
        )
        if san_entries is not None:
            builder = builder.add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        return builder.sign(key, hashes.SHA256())

    def test_sanless_cert_rejected(self) -> None:
        from autorag.engine.tds_tls import _validate_host_cryptography

        cert = self._build_cert(cn=_EXPECTED_HOST, san_entries=None)
        self.assertFalse(_validate_host_cryptography(cert, _EXPECTED_HOST.encode("ascii")))

    def test_ip_san_match_and_mismatch_never_dns_san(self) -> None:
        import ipaddress
        from cryptography import x509
        from autorag.engine.tds_tls import _validate_host_cryptography

        ip_cert = self._build_cert(san_entries=[x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
        self.assertTrue(_validate_host_cryptography(ip_cert, b"127.0.0.1"))
        self.assertFalse(_validate_host_cryptography(ip_cert, b"127.0.0.2"))

        # IP server_hostname must NEVER match a DNSName SAN
        dns_ip_cert = self._build_cert(san_entries=[x509.DNSName("127.0.0.1")])
        self.assertFalse(_validate_host_cryptography(dns_ip_cert, b"127.0.0.1"))

    def test_broad_wildcard_rejected(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _validate_host_cryptography

        cert = self._build_cert(san_entries=[x509.DNSName("*.com")])
        self.assertFalse(_validate_host_cryptography(cert, b"evil.com"))

    def test_ulabel_idna_and_non_ascii_bytes_never_raise(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _validate_host_cryptography

        alabel = "münchen.corp.local".encode("idna").decode("ascii")
        cert = self._build_cert(san_entries=[x509.DNSName(alabel)])
        self.assertTrue(_validate_host_cryptography(cert, "münchen.corp.local".encode("utf-8")))
        self.assertFalse(_validate_host_cryptography(cert, b"\xff\xfe.corp.local"))

    def test_whitespace_and_multiple_trailing_dots_rejected(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _validate_host_cryptography

        cert = self._build_cert(san_entries=[x509.DNSName(_EXPECTED_HOST)])
        self.assertFalse(_validate_host_cryptography(cert, f" {_EXPECTED_HOST} ".encode("ascii")))
        self.assertFalse(_validate_host_cryptography(cert, f"{_EXPECTED_HOST}..".encode("ascii")))

    def test_monkeypatch_scoped_and_restored_after_connect(self) -> None:
        import pytds.tls as _pytds_tls

        orig_validate_host = _pytds_tls.validate_host
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
                tmp_dir, _EXPECTED_HOST, valid_hours=24
            )
            guard = _make_guard(tmp_dir)
            with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=0x01) as srv:
                with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                    guard.allow_loopback_port(fwd.listen_port)
                    guard.allow_loopback_port(srv.port)
                    with guard.socket_guard.intercept_sockets():
                        conn = connect_tds_tls(
                            forwarder_host="127.0.0.1",
                            forwarder_port=fwd.listen_port,
                            server_hostname=_EXPECTED_HOST,
                            cafile=ca_pem,
                            validate_host=True,
                            user=_FAKE_TEST_USER,
                            password=_FAKE_TEST_PASS,
                        )
                        conn.close()
        self.assertIs(_pytds_tls.validate_host, orig_validate_host)


if __name__ == "__main__":
    unittest.main()


class TestS1ForwarderCounterAndClientGuard(unittest.TestCase):
    """WO-G1-SQL S1 tests for TLS-aware forwarder counter, stop() on halt, and A3 client config guard."""

    def test_tds_tls_stream_counter_synthetic_and_captured_bytes(self) -> None:
        import struct
        from autorag.engine.tds_tls import TdsTlsStreamCounter

        def _tds_pkt(pkt_type: int, payload: bytes) -> bytes:
            hdr = struct.pack(">BBHHBB", pkt_type, 0x01, 8 + len(payload), 0, 1, 0)
            return hdr + payload

        # Case 1: PRELOGIN (0x12), then TLS ClientHello (0x16) and Application Data (0x17)
        c1 = TdsTlsStreamCounter()
        c1.feed_client(_tds_pkt(0x12, b"\x00\x01\x02"))
        c1.feed_server(_tds_pkt(0x04, b"\x01\x00"))
        # Raw TLS record (starts with 0x16 Handshake) followed by 0x17 AppData split across chunks
        c1.feed_client(b"\x16\x03\x01\x00\x05hello")
        c1.feed_client(b"\x17\x03\x03\x00\x04data")
        self.assertEqual(c1.cleartext_login7_count, 0)
        self.assertEqual(c1.client_bytes_after_handshake, 10 + 9)

        # Case 2: Cleartext LOGIN7 (0x10) before TLS starts
        c2 = TdsTlsStreamCounter()
        c2.feed_client(_tds_pkt(0x12, b"\x00\x01"))
        c2.feed_client(_tds_pkt(0x10, b"cleartext_login"))
        self.assertEqual(c2.cleartext_login7_count, 1)
        self.assertEqual(c2.client_bytes_after_handshake, 0)

        # Case 3: Malformed/truncated header never raises or breaks pipe
        c3 = TdsTlsStreamCounter()
        c3.feed_client(b"\x99\x00\x00\x02")
        self.assertEqual(c3.cleartext_login7_count, 0)

    def test_forwarder_counter_with_synthetic_tds_tls_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
                tmp_dir, _EXPECTED_HOST, valid_hours=24
            )
            guard = _make_guard(tmp_dir)
            with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=0x01) as srv:
                with LoopbackForwarder("127.0.0.1", srv.port, config_service=guard.config_service) as fwd:
                    guard.allow_loopback_port(fwd.listen_port)
                    guard.allow_loopback_port(srv.port)
                    with guard.socket_guard.intercept_sockets():
                        conn = connect_tds_tls(
                            forwarder_host="127.0.0.1",
                            forwarder_port=fwd.listen_port,
                            server_hostname=_EXPECTED_HOST,
                            cafile=ca_pem,
                            user=_FAKE_TEST_USER,
                            password=_FAKE_TEST_PASS,
                            config_service=guard.config_service,
                        )
                        conn.close()
                    self.assertEqual(fwd.cleartext_login7_count, 0)
                    self.assertGreater(fwd.client_bytes_after_handshake, 0)
                    self.assertEqual(fwd.accepted, 1)

    def test_forwarder_stop_registered_with_egress_guard_halt(self) -> None:
        import socket as _socket
        import time

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            guard = _make_guard(tmp_dir)
            # Echo/blackhole server
            srv = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(4)
            srv_port = srv.getsockname()[1]
            try:
                fwd = LoopbackForwarder("127.0.0.1", srv_port, config_service=guard.config_service, egress_guard=guard)
                try:
                    client = _socket.create_connection(("127.0.0.1", fwd.listen_port), timeout=2.0)
                    peer, _ = srv.accept()
                    time.sleep(0.05)
                    guard.halt(reason="test_stop_forwarder")
                    client.settimeout(1.0)
                    data = client.recv(1024)
                    self.assertEqual(data, b"")
                    client.close()
                    peer.close()
                finally:
                    fwd.close()
            finally:
                srv.close()

    def test_client_config_guard_a3_pins_cafile_and_enc_login_only_false(self) -> None:
        import inspect
        from unittest.mock import patch

        sig = inspect.signature(connect_tds_tls)
        self.assertNotIn("enc_login_only", sig.parameters)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            guard = _make_guard(tmp_dir)
            with LoopbackForwarder("127.0.0.1", 14330, config_service=guard.config_service) as fwd:
                with patch("autorag.engine.tds_tls.socket.create_connection") as mock_conn:
                    with self.assertRaises(ForwarderConfigError):
                        connect_tds_tls(
                            forwarder_host="127.0.0.1",
                            forwarder_port=fwd.listen_port,
                            server_hostname=_EXPECTED_HOST,
                            cafile=None,
                            config_service=guard.config_service,
                        )
                    with self.assertRaises(ForwarderConfigError):
                        connect_tds_tls(
                            forwarder_host="127.0.0.1",
                            forwarder_port=fwd.listen_port,
                            server_hostname=_EXPECTED_HOST,
                            cafile=tmp_dir / "missing_ca.pem",
                            config_service=guard.config_service,
                        )
                    mock_conn.assert_not_called()
                self.assertEqual(fwd.accepted, 0)

        # Verify pytds.connect receives cafile and enc_login_only=False
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem = tmp_dir / "ca.pem"
            ca_pem.write_text("dummy", encoding="utf-8")
            with patch("autorag.engine.tds_tls.socket.create_connection"), patch(
                "autorag.engine.tds_tls.pytds.connect"
            ) as mock_pytds:
                connect_tds_tls(
                    forwarder_host="127.0.0.1",
                    forwarder_port=14330,
                    server_hostname=_EXPECTED_HOST,
                    cafile=ca_pem,
                )
                kwargs = mock_pytds.call_args.kwargs
                self.assertEqual(kwargs["cafile"], str(ca_pem))
                self.assertIs(kwargs["enc_login_only"], False)
