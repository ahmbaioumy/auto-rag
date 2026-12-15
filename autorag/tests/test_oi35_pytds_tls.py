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
    connect_tds_tls,
    get_live_sql_status,
    reject_trust_server_certificate,
    validate_tds_tls_options,
)
from autorag.testsupport.tds_fixtures import (
    LoopbackTdsTlsServer,
    _generate_ephemeral_ca_and_server_cert,
    measure_bytes_to_other_dest,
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

            self.assertIn("MSG-TDS-05", str(ctx.exception))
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

            # Verify pyca layer directly distinguishes untrusted CA -> MSG-TDS-06
            from cryptography import x509 as _x509
            from autorag.engine.tds_tls import _verify_peer_cert_chain

            untrusted_leaf = _x509.load_pem_x509_certificate(untrusted_srv_pem.read_bytes())
            with self.assertRaises(pytds.tds_base.Error) as ctx_ca:
                _verify_peer_cert_chain(
                    [untrusted_leaf], ca_path=trusted_ca_pem, server_hostname=_EXPECTED_HOST
                )
            self.assertIn("MSG-TDS-06", str(ctx_ca.exception))
            self.assertIn("certificate is not issued by a trusted authority", str(ctx_ca.exception).lower())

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
    """F5: Strict RFC 6125 / IDNA / IP SAN verification and scoped monkeypatch."""

    @staticmethod
    def _build_ca_and_leaf(
        tmp_dir: Path,
        *,
        cn: str = _EXPECTED_HOST,
        san_entries: list[Any] | None = None,
    ) -> tuple[Path, Any]:
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

        now = datetime.now(timezone.utc)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test-F5-CA")])
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(ca_key, hashes.SHA256())
        )
        ca_pem = tmp_dir / "f5_ca.pem"
        ca_pem.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        builder = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=True,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        )
        if san_entries is not None:
            builder = builder.add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        return ca_pem, builder.sign(ca_key, hashes.SHA256())

    def test_sanless_cert_rejected(self) -> None:
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        with tempfile.TemporaryDirectory() as tmp:
            ca_pem, cert = self._build_ca_and_leaf(Path(tmp), cn=_EXPECTED_HOST, san_entries=None)
            with self.assertRaises(pytds.tds_base.Error) as ctx:
                _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname=_EXPECTED_HOST)
            self.assertIn("MSG-TDS-04", str(ctx.exception))

    def test_ip_san_match_and_mismatch_never_dns_san(self) -> None:
        import ipaddress
        from cryptography import x509
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem, ip_cert = self._build_ca_and_leaf(
                tmp_dir, san_entries=[x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            )
            _verify_peer_cert_chain([ip_cert], ca_path=ca_pem, server_hostname="127.0.0.1")
            with self.assertRaises(pytds.tds_base.Error) as ctx_ip_mis:
                _verify_peer_cert_chain([ip_cert], ca_path=ca_pem, server_hostname="127.0.0.2")
            self.assertIn("MSG-TDS-05", str(ctx_ip_mis.exception))

            # IP server_hostname must NEVER match a DNSName SAN
            ca_pem2, dns_ip_cert = self._build_ca_and_leaf(
                tmp_dir, san_entries=[x509.DNSName("127.0.0.1")]
            )
            with self.assertRaises(pytds.tds_base.Error) as ctx_dns_ip:
                _verify_peer_cert_chain([dns_ip_cert], ca_path=ca_pem2, server_hostname="127.0.0.1")
            self.assertIn("MSG-TDS-05", str(ctx_dns_ip.exception))

    def test_broad_wildcard_rejected(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        with tempfile.TemporaryDirectory() as tmp:
            ca_pem, cert = self._build_ca_and_leaf(Path(tmp), san_entries=[x509.DNSName("*")])
            with self.assertRaises(pytds.tds_base.Error) as ctx_star:
                _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname="evil.com")
            self.assertIn("MSG-TDS-05", str(ctx_star.exception))

    def test_ulabel_idna_and_invalid_hostname_rejected(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        alabel = "münchen.corp.local".encode("idna").decode("ascii")
        with tempfile.TemporaryDirectory() as tmp:
            ca_pem, cert = self._build_ca_and_leaf(Path(tmp), san_entries=[x509.DNSName(alabel)])
            _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname="münchen.corp.local")
            with self.assertRaises(pytds.tds_base.Error) as ctx_bad_chr:
                _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname="bad\ufffd.corp.local")
            self.assertIn("MSG-TDS-08", str(ctx_bad_chr.exception))
            with self.assertRaises(pytds.tds_base.Error) as ctx_bad_bytes:
                _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname=b"\xff\xfe.corp.local")  # type: ignore[arg-type]
            self.assertIn("MSG-TDS-08", str(ctx_bad_bytes.exception))

    def test_whitespace_and_multiple_trailing_dots_rejected(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        with tempfile.TemporaryDirectory() as tmp:
            ca_pem, cert = self._build_ca_and_leaf(Path(tmp), san_entries=[x509.DNSName(_EXPECTED_HOST)])
            with self.assertRaises(pytds.tds_base.Error) as ctx_ws:
                _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname=f" {_EXPECTED_HOST} ")
            self.assertIn("MSG-TDS-08", str(ctx_ws.exception))
            with self.assertRaises(pytds.tds_base.Error) as ctx_dots:
                _verify_peer_cert_chain([cert], ca_path=ca_pem, server_hostname=f"{_EXPECTED_HOST}..")
            self.assertIn("MSG-TDS-08", str(ctx_dots.exception))

    def test_pyca_cause_classification_unit(self) -> None:
        from autorag.engine.tds_tls import _classify_pyca_verification_error

        self.assertEqual(
            _classify_pyca_verification_error("candidates exhausted: signature does not match", stage="chain"),
            "MSG-TDS-06",
        )
        self.assertEqual(
            _classify_pyca_verification_error("cert is not valid at validation time", stage="chain"),
            "MSG-TDS-07",
        )
        self.assertEqual(
            _classify_pyca_verification_error("invalid extension: authorityKeyIdentifier", stage="chain"),
            "MSG-TDS-04",
        )
        self.assertEqual(
            _classify_pyca_verification_error("leaf server certificate has no subjectAltName extension", stage="server"),
            "MSG-TDS-04",
        )
        self.assertEqual(
            _classify_pyca_verification_error("no matching subjectAltName for other.corp.local", stage="server"),
            "MSG-TDS-05",
        )
        self.assertEqual(
            _classify_pyca_verification_error(
                "no matching subjectAltName encountered processing <Certificate(subject=<Name(CN=missing extension invalid)>)>",
                stage="server",
            ),
            "MSG-TDS-05",
        )

        # End-to-end pyca layer: a cert whose subject contains "missing extension invalid"
        # still maps a SAN name mismatch to MSG-TDS-05 (not MSG-TDS-04).
        from cryptography import x509 as _x509
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem, srv_pem, _ = _generate_ephemeral_ca_and_server_cert(
                tmp_dir, "missing extension invalid", valid_hours=24
            )
            leaf = _x509.load_pem_x509_certificate(srv_pem.read_bytes())
            with self.assertRaises(pytds.tds_base.Error) as ctx_subj:
                _verify_peer_cert_chain([leaf], ca_path=ca_pem, server_hostname=_EXPECTED_HOST)
            self.assertIn("MSG-TDS-05", str(ctx_subj.exception))

    def test_monkeypatch_scoped_and_restored_after_connect(self) -> None:
        import pytds.tls as _pytds_tls

        orig_establish = _pytds_tls.establish_channel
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
        self.assertIs(_pytds_tls.establish_channel, orig_establish)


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


class TestOi35X509VerificationV4(unittest.TestCase):
    """WO-G1-REUSE V3/V4/V5: cryptography.x509.verification RFC 5280/6125 tests + AST guard."""

    @staticmethod
    def _build_chain(
        tmp_dir: Path,
        *,
        leaf_cn: str = _EXPECTED_HOST,
        leaf_sans: list[Any] | None = None,
        with_intermediate: bool = False,
        leaf_hours: int = 24,
        leaf_expired: bool = False,
        self_signed_leaf: bool = False,
        omit_leaf_eku: bool = False,
        prefix: str = "v4",
    ) -> tuple[Path, Path, Path]:
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

        now = datetime.now(timezone.utc)

        def _write_pem(path: Path, certs: list[x509.Certificate]) -> Path:
            path.write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs))
            return path

        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, leaf_cn)])
        nb = now - timedelta(hours=2) if leaf_expired else now - timedelta(minutes=5)
        na = now - timedelta(minutes=1) if leaf_expired else now + timedelta(hours=leaf_hours)

        if self_signed_leaf:
            builder = (
                x509.CertificateBuilder()
                .subject_name(leaf_name)
                .issuer_name(leaf_name)
                .public_key(leaf_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(nb)
                .not_valid_after(na)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
                .add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(leaf_key.public_key()), critical=False
                )
                .add_extension(
                    x509.KeyUsage(
                        digital_signature=True,
                        content_commitment=False,
                        key_encipherment=True,
                        data_encipherment=False,
                        key_agreement=False,
                        key_cert_sign=False,
                        crl_sign=False,
                        encipher_only=False,
                        decipher_only=False,
                    ),
                    critical=True,
                )
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            )
            if leaf_sans is not None:
                builder = builder.add_extension(x509.SubjectAlternativeName(leaf_sans), critical=False)
            leaf_cert = builder.sign(leaf_key, hashes.SHA256())
            ca_pem = _write_pem(tmp_dir / f"{prefix}_ca.pem", [leaf_cert])
            srv_pem = _write_pem(tmp_dir / f"{prefix}_srv.pem", [leaf_cert])
            key_pem = tmp_dir / f"{prefix}_srv.key"
            key_pem.write_bytes(
                leaf_key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            return ca_pem, srv_pem, key_pem

        root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{prefix}-Root-CA")])
        root_cert = (
            x509.CertificateBuilder()
            .subject_name(root_name)
            .issuer_name(root_name)
            .public_key(root_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(hours=2))
            .not_valid_after(now + timedelta(hours=48))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), critical=False)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(root_key, hashes.SHA256())
        )

        issuer_key = root_key
        issuer_name = root_name
        chain_certs: list[x509.Certificate] = []

        if with_intermediate:
            inter_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            inter_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{prefix}-Intermediate-CA")])
            inter_cert = (
                x509.CertificateBuilder()
                .subject_name(inter_name)
                .issuer_name(root_name)
                .public_key(inter_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(hours=1))
                .not_valid_after(now + timedelta(hours=36))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(inter_key.public_key()), critical=False)
                .add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False
                )
                .add_extension(
                    x509.KeyUsage(
                        digital_signature=False,
                        content_commitment=False,
                        key_encipherment=False,
                        data_encipherment=False,
                        key_agreement=False,
                        key_cert_sign=True,
                        crl_sign=True,
                        encipher_only=False,
                        decipher_only=False,
                    ),
                    critical=True,
                )
                .sign(root_key, hashes.SHA256())
            )
            issuer_key = inter_key
            issuer_name = inter_name
            chain_certs.append(inter_cert)

        builder = (
            x509.CertificateBuilder()
            .subject_name(leaf_name)
            .issuer_name(issuer_name)
            .public_key(leaf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(nb)
            .not_valid_after(na)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=True,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
        )
        if not omit_leaf_eku:
            builder = builder.add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
        if leaf_sans is not None:
            builder = builder.add_extension(x509.SubjectAlternativeName(leaf_sans), critical=False)
        leaf_cert = builder.sign(issuer_key, hashes.SHA256())

        ca_pem = _write_pem(tmp_dir / f"{prefix}_ca.pem", [root_cert])
        srv_pem = _write_pem(tmp_dir / f"{prefix}_srv.pem", [leaf_cert, *chain_certs])
        key_pem = tmp_dir / f"{prefix}_srv.key"
        key_pem.write_bytes(
            leaf_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        return ca_pem, srv_pem, key_pem

    def _connect_with_server(self, tmp_dir: Path, srv_pem: Path, key_pem: Path, ca_pem: Path, host: str) -> None:
        guard = _make_guard(tmp_dir)
        with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=0x01) as srv:
            with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                guard.allow_loopback_port(fwd.listen_port)
                guard.allow_loopback_port(srv.port)
                with guard.socket_guard.intercept_sockets():
                    conn = connect_tds_tls(
                        forwarder_host="127.0.0.1",
                        forwarder_port=fwd.listen_port,
                        server_hostname=host,
                        cafile=ca_pem,
                        validate_host=True,
                        user=_FAKE_TEST_USER,
                        password=_FAKE_TEST_PASS,
                    )
                    conn.close()

    def test_v3_self_signed_leaf_as_own_anchor_with_full_extensions(self) -> None:
        from cryptography import x509

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_ok, srv_ok, key_ok = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName(_EXPECTED_HOST)], prefix="ok"
            )
            self._connect_with_server(tmp_dir, srv_ok, key_ok, ca_ok, _EXPECTED_HOST)

            # F2: With SKI + self-referencing AKI + KeyUsage + EKU, pyca accepts a self-signed leaf
            # when explicitly pinned as its own trust anchor in cafile (no hand-coded check added).
            ca_ss, srv_ss, key_ss = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName(_EXPECTED_HOST)], self_signed_leaf=True, prefix="ss"
            )
            self._connect_with_server(tmp_dir, srv_ss, key_ss, ca_ss, _EXPECTED_HOST)

    def test_v3_self_signed_unpinned_refused_and_pinned_accepted(self) -> None:
        from cryptography import x509
        from autorag.engine.tds_tls import _verify_peer_cert_chain

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_other, _, _ = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName(_EXPECTED_HOST)], prefix="other_ca"
            )
            ca_ss, srv_ss, key_ss = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName(_EXPECTED_HOST)], self_signed_leaf=True, prefix="ss_pin"
            )

            # Negative: server presents valid self-signed cert (SAN, SKI, self-AKI, KeyUsage, EKU)
            # that is NOT in the configured CA file (which holds a different CA) -> refused.
            with self.assertRaises(OpenSSL.SSL.Error):
                self._connect_with_server(tmp_dir, srv_ss, key_ss, ca_other, _EXPECTED_HOST)

            ss_leaf = x509.load_pem_x509_certificate(srv_ss.read_bytes())
            with self.assertRaises(pytds.tds_base.Error) as ctx_unpinned:
                _verify_peer_cert_chain([ss_leaf], ca_path=ca_other, server_hostname=_EXPECTED_HOST)
            self.assertIn("MSG-TDS-06", str(ctx_unpinned.exception))

            # Paired positive: the exact same self-signed certificate configured as the pinned anchor is accepted.
            self._connect_with_server(tmp_dir, srv_ss, key_ss, ca_ss, _EXPECTED_HOST)

    def test_v4_wildcard_and_apex_cases_with_positive_controls(self) -> None:
        from cryptography import x509

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_w, srv_w, key_w = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName("*.corp.local")], prefix="wc"
            )
            # Positive control
            self._connect_with_server(tmp_dir, srv_w, key_w, ca_w, "a.corp.local")
            # Multi-label wildcard must fail
            with self.assertRaises(pytds.tds_base.Error) as ctx_multi:
                self._connect_with_server(tmp_dir, srv_w, key_w, ca_w, "a.b.corp.local")
            self.assertIn("MSG-TDS-05", str(ctx_multi.exception))
            # Bare apex must fail against *.corp.local
            with self.assertRaises(pytds.tds_base.Error) as ctx_apex:
                self._connect_with_server(tmp_dir, srv_w, key_w, ca_w, "corp.local")
            self.assertIn("MSG-TDS-05", str(ctx_apex.exception))

            # Partial-label wildcard must fail
            ca_p, srv_p, key_p = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName("sql-*.corp.local")], prefix="wp"
            )
            with self.assertRaises(pytds.tds_base.Error) as ctx_part:
                self._connect_with_server(tmp_dir, srv_p, key_p, ca_p, "sql-ro.corp.local")
            self.assertIn("MSG-TDS-05", str(ctx_part.exception))

            # Broad single-label * wildcard must fail (RFC 6125)
            ca_c, srv_c, key_c = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName("*")], prefix="wstar"
            )
            with self.assertRaises(pytds.tds_base.Error) as ctx_com:
                self._connect_with_server(tmp_dir, srv_c, key_c, ca_c, "evil.com")
            self.assertIn("MSG-TDS-05", str(ctx_com.exception))

            # F3: *.com vs evil.com is accepted by pyca (no PSL in cryptography.x509.verification).
            # PM ruling (2026-12-15): ACCEPTED risk; do not add custom wildcard/PSL matcher code.
            ca_tld, srv_tld, key_tld = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName("*.com")], prefix="wtld"
            )
            self._connect_with_server(tmp_dir, srv_tld, key_tld, ca_tld, "evil.com")

    def test_v4_ip_ipv6_and_dns_mismatch_with_positive_controls(self) -> None:
        import ipaddress
        from cryptography import x509

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_ip4, srv_ip4, key_ip4 = self._build_chain(
                tmp_dir,
                leaf_cn="127.0.0.1",
                leaf_sans=[x509.IPAddress(ipaddress.ip_address("127.0.0.1"))],
                prefix="ip4",
            )
            self._connect_with_server(tmp_dir, srv_ip4, key_ip4, ca_ip4, "127.0.0.1")
            with self.assertRaises(pytds.tds_base.Error) as ctx_ip4_mis:
                self._connect_with_server(tmp_dir, srv_ip4, key_ip4, ca_ip4, "127.0.0.2")
            self.assertIn("MSG-TDS-05", str(ctx_ip4_mis.exception))

            # IPv6 literal
            ca_ip6, srv_ip6, key_ip6 = self._build_chain(
                tmp_dir,
                leaf_cn="::1",
                leaf_sans=[x509.IPAddress(ipaddress.ip_address("::1"))],
                prefix="ip6",
            )
            self._connect_with_server(tmp_dir, srv_ip6, key_ip6, ca_ip6, "::1")
            with self.assertRaises(pytds.tds_base.Error) as ctx_ip6_mis:
                self._connect_with_server(tmp_dir, srv_ip6, key_ip6, ca_ip6, "::2")
            self.assertIn("MSG-TDS-05", str(ctx_ip6_mis.exception))

            # IP literal against DNSName SAN must fail
            ca_dns_ip, srv_dns_ip, key_dns_ip = self._build_chain(
                tmp_dir,
                leaf_cn="127.0.0.1",
                leaf_sans=[x509.DNSName("127.0.0.1")],
                prefix="dnsip",
            )
            with self.assertRaises(pytds.tds_base.Error) as ctx_dns_ip:
                self._connect_with_server(tmp_dir, srv_dns_ip, key_dns_ip, ca_dns_ip, "127.0.0.1")
            self.assertIn("MSG-TDS-05", str(ctx_dns_ip.exception))

    def test_v4_idna_uppercase_trailing_dot_expired_missing_san_and_intermediate_chain(self) -> None:
        from cryptography import x509

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Uppercase host vs lowercase SAN, and trailing dot rejected with MSG-TDS-08
            ca_up, srv_up, key_up = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName("sql-ro.corp.local")], prefix="up"
            )
            self._connect_with_server(tmp_dir, srv_up, key_up, ca_up, "SQL-RO.CORP.LOCAL")
            with self.assertRaises(pytds.tds_base.Error) as ctx_tdot:
                self._connect_with_server(tmp_dir, srv_up, key_up, ca_up, "sql-ro.corp.local.")
            self.assertIn("MSG-TDS-08", str(ctx_tdot.exception))

            # Uppercase SAN vs lowercase host
            ca_upsan, srv_upsan, key_upsan = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName("SQL-RO.CORP.LOCAL")], prefix="upsan"
            )
            self._connect_with_server(tmp_dir, srv_upsan, key_upsan, ca_upsan, "sql-ro.corp.local")

            # U-label host vs A-label SAN
            alabel = "münchen.corp.local".encode("idna").decode("ascii")
            ca_idn, srv_idn, key_idn = self._build_chain(
                tmp_dir, leaf_cn=alabel, leaf_sans=[x509.DNSName(alabel)], prefix="idn"
            )
            self._connect_with_server(tmp_dir, srv_idn, key_idn, ca_idn, "münchen.corp.local")
            with self.assertRaises(pytds.tds_base.Error) as ctx_idn_bad:
                self._connect_with_server(tmp_dir, srv_idn, key_idn, ca_idn, "berlin.corp.local")
            self.assertIn("MSG-TDS-05", str(ctx_idn_bad.exception))

            # Expired leaf rejected (OpenSSL.SSL.Error at handshake, MSG-TDS-07 at pyca layer)
            ca_exp, srv_exp, key_exp = self._build_chain(
                tmp_dir, leaf_sans=[x509.DNSName(_EXPECTED_HOST)], leaf_expired=True, prefix="exp"
            )
            with self.assertRaises(OpenSSL.SSL.Error):
                self._connect_with_server(tmp_dir, srv_exp, key_exp, ca_exp, _EXPECTED_HOST)
            from autorag.engine.tds_tls import _verify_peer_cert_chain

            exp_leaf = x509.load_pem_x509_certificate(srv_exp.read_bytes())
            with self.assertRaises(pytds.tds_base.Error) as ctx_exp_pyca:
                _verify_peer_cert_chain([exp_leaf], ca_path=ca_exp, server_hostname=_EXPECTED_HOST)
            self.assertIn("MSG-TDS-07", str(ctx_exp_pyca.exception))

            # Missing SAN with matching CN refused with RFC 5280 profile error
            ca_nosan, srv_nosan, key_nosan = self._build_chain(
                tmp_dir, leaf_cn=_EXPECTED_HOST, leaf_sans=None, prefix="nosan"
            )
            with self.assertRaises(pytds.tds_base.Error) as ctx_nosan:
                self._connect_with_server(tmp_dir, srv_nosan, key_nosan, ca_nosan, _EXPECTED_HOST)
            self.assertIn("MSG-TDS-04", str(ctx_nosan.exception))

            # Intermediate CA chain positive control
            ca_int, srv_int, key_int = self._build_chain(
                tmp_dir,
                leaf_sans=[x509.DNSName(_EXPECTED_HOST)],
                with_intermediate=True,
                prefix="int",
            )
            self._connect_with_server(tmp_dir, srv_int, key_int, ca_int, _EXPECTED_HOST)

    def test_v5_no_handwritten_matcher_in_tds_tls(self) -> None:
        import ast

        tds_tls_path = Path(__file__).resolve().parents[1] / "engine" / "tds_tls.py"
        src = tds_tls_path.read_text(encoding="utf-8")
        for forbidden in ("_match_dns_hostname", "_to_idna_ascii", "_validate_host_cryptography"):
            self.assertNotIn(forbidden, src)

        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "*":
                self.fail("tds_tls.py must not contain '*' wildcard literal")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "split"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "."
            ):
                self.fail("tds_tls.py must not contain .split('.') label-splitting logic")
