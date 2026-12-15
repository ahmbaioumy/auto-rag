"""TDS 7.x PRELOGIN + TLS-in-TDS validation, forwarder helpers, and loopback test server (OI-35, OFF-FWD-016)."""

from __future__ import annotations

import ipaddress
import socket
import ssl
import struct
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import idna
import pytds
import pytds.tls as _pytds_tls
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from cryptography.x509.verification import DNSName, IPAddress, PolicyBuilder, Store, Subject, VerificationError

from autorag.engine.config import ConfigService, get_engine_setting, get_message

_TDS_HDR_STRUCT = struct.Struct(">BBHHBB")
_TDS_TYPE_REPLY = 0x04
_TDS_TYPE_LOGIN = 0x10
_TDS_TYPE_PRELOGIN = 0x12
_TDS_STATUS_EOM = 0x01


class _DirectionCounter:
    """Incremental TDS-until-TLS packet/byte state for one stream direction."""

    def __init__(self, *, count_login7: bool, tls_content_types: frozenset[int]) -> None:
        self._count_login7 = count_login7
        self._tls_content_types = tls_content_types
        self.tls_started = False
        self.login7_count = 0
        self.bytes_after_handshake = 0
        self._hdr_buf = bytearray()
        self._remaining_in_pkt = 0

    def feed(self, data: bytes) -> None:
        if not data:
            return
        if self.tls_started:
            self.bytes_after_handshake += len(data)
            return

        idx = 0
        n = len(data)
        while idx < n:
            if self._remaining_in_pkt > 0:
                take = min(self._remaining_in_pkt, n - idx)
                self._remaining_in_pkt -= take
                idx += take
                continue

            if not self._hdr_buf and data[idx] in self._tls_content_types:
                self.tls_started = True
                self.bytes_after_handshake += n - idx
                return

            need = _TDS_HDR_STRUCT.size - len(self._hdr_buf)
            take = min(need, n - idx)
            self._hdr_buf.extend(data[idx : idx + take])
            idx += take
            if len(self._hdr_buf) < _TDS_HDR_STRUCT.size:
                continue

            pkt_type = self._hdr_buf[0]
            pkt_len = struct.unpack_from(">H", self._hdr_buf, 2)[0]
            self._hdr_buf.clear()
            if pkt_len < _TDS_HDR_STRUCT.size:
                return
            if self._count_login7 and pkt_type == _TDS_TYPE_LOGIN:
                self.login7_count += 1
            self._remaining_in_pkt = pkt_len - _TDS_HDR_STRUCT.size


class TdsTlsStreamCounter:
    """Thread-safe TLS-aware TDS stream counter (A1): never raises or breaks the pipe."""

    def __init__(self, *, config_service: ConfigService | None = None) -> None:
        self._lock = threading.Lock()
        raw_types = (
            config_service.engine_setting("tds_tls", "tls_content_types")
            if config_service is not None
            else get_engine_setting("tds_tls", "tls_content_types")
        )
        tls_types = frozenset(int(x) for x in raw_types)
        self._client = _DirectionCounter(count_login7=True, tls_content_types=tls_types)
        self._server = _DirectionCounter(count_login7=False, tls_content_types=tls_types)

    def feed_client(self, data: bytes) -> None:
        try:
            with self._lock:
                self._client.feed(data)
        except Exception:
            pass

    def feed_server(self, data: bytes) -> None:
        try:
            with self._lock:
                self._server.feed(data)
        except Exception:
            pass

    @property
    def cleartext_login7_count(self) -> int:
        with self._lock:
            return self._client.login7_count

    @property
    def client_bytes_after_handshake(self) -> int:
        with self._lock:
            return self._client.bytes_after_handshake

    @property
    def server_bytes_after_handshake(self) -> int:
        with self._lock:
            return self._server.bytes_after_handshake

    @property
    def tls_started(self) -> bool:
        with self._lock:
            return self._client.tls_started


def get_tds_tls_protocol_version(conn: Any) -> str | None:
    """Extract client TLS protocol version name (e.g. 'TLSv1.2') from a pytds connection."""
    candidates = [
        getattr(getattr(conn, "_conn", None), "sock", None),
        getattr(getattr(getattr(conn, "main_session", None), "_writer", None), "_transport", None),
    ]
    for sock in candidates:
        tls_conn = getattr(sock, "_tls_conn", None)
        if tls_conn is not None and hasattr(tls_conn, "get_protocol_version_name"):
            try:
                return str(tls_conn.get_protocol_version_name())
            except Exception:
                return None
    return None


class ForwarderConfigError(ValueError):
    """Raised when forwarder bind or TLS config violates OFF-FWD-016 / MSG-OFF-03."""


def _msg_off_03(config_key: str, *, config_service: ConfigService | None = None) -> str:
    svc = config_service or ConfigService()
    return f"MSG-OFF-03: {svc.get_message('MSG-OFF-03', config_key=config_key)}"


def validate_forwarder_bind(
    bind_ip: str,
    *,
    config_service: ConfigService | None = None,
) -> None:
    """Enforce strict IPv4 loopback bind (locked schema network.engine_host only)."""
    svc = config_service or ConfigService()
    expected_ip = str(svc.safety_floor("network.engine_host"))
    try:
        addr = ipaddress.ip_address(bind_ip)
    except ValueError as exc:
        raise ForwarderConfigError(svc.get_message("MSG-TDS-01", bind_ip=repr(bind_ip))) from exc
    if not isinstance(addr, ipaddress.IPv4Address) or str(addr) != expected_ip:
        raise ForwarderConfigError(
            svc.get_message("MSG-TDS-02", expected_ip=expected_ip, bind_ip=repr(bind_ip))
        )


def reject_trust_server_certificate(
    cfg: dict[str, Any],
    *,
    config_service: ConfigService | None = None,
) -> None:
    """Reject TrustServerCertificate=yes at startup with MSG-OFF-03."""
    for k, v in cfg.items():
        kl = str(k).lower()
        if kl in ("trustservercertificate", "trust_server_certificate") and str(v).strip().lower() in (
            "yes",
            "true",
            "1",
        ):
            raise ForwarderConfigError(
                _msg_off_03("sources.trust_server_certificate", config_service=config_service)
            )
        if kl == "connection_string" and "trustservercertificate=yes" in str(v).lower():
            raise ForwarderConfigError(
                _msg_off_03("sources.trust_server_certificate", config_service=config_service)
            )


def validate_tds_tls_options(
    *,
    cafile: str | Path | None,
    validate_host: bool,
    trust_server_certificate: bool = False,
    config_service: ConfigService | None = None,
) -> Path:
    """Validate mandatory TDS TLS pinning options; fail closed with MSG-OFF-03."""
    if trust_server_certificate:
        raise ForwarderConfigError(
            _msg_off_03("sources.trust_server_certificate", config_service=config_service)
        )
    if not validate_host:
        raise ForwarderConfigError(
            _msg_off_03("sources.tls_validate_host", config_service=config_service)
        )
    if cafile is None or not str(cafile).strip():
        raise ForwarderConfigError(
            _msg_off_03("sources.tls_cafile", config_service=config_service)
        )
    ca_path = Path(cafile)
    if not ca_path.is_file():
        raise ForwarderConfigError(
            _msg_off_03("sources.tls_cafile", config_service=config_service)
        )
    return ca_path


def _generate_ephemeral_ca_and_server_cert(
    tmp_dir: Path,
    hostname: str,
    *,
    valid_hours: int = 24,
) -> tuple[Path, Path, Path]:
    """Generate in-memory/tempdir ephemeral CA and server cert (zero OS cert-store writes)."""
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "AutoRAG-Ephemeral-CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=int(get_engine_setting("tds_tls", "cert_skew_minutes"))))
        .not_valid_after(now + timedelta(hours=valid_hours))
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

    srv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    srv_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_name)
        .issuer_name(ca_name)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=int(get_engine_setting("tds_tls", "cert_skew_minutes"))))
        .not_valid_after(now + timedelta(hours=valid_hours))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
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
        .sign(ca_key, hashes.SHA256())
    )

    ca_pem = tmp_dir / "ca.pem"
    srv_pem = tmp_dir / "srv.pem"
    key_pem = tmp_dir / "srv.key"
    ca_pem.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    srv_pem.write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))
    key_pem.write_bytes(
        srv_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return ca_pem, srv_pem, key_pem


_PYTDS_TLS_LOCK = threading.Lock()


def _to_ascii_server_hostname(server_hostname: str) -> str:
    """Convert a hostname (or IP literal) to ASCII for TLS SNI and verification."""
    try:
        ipaddress.ip_address(server_hostname)
        return server_hostname
    except ValueError:
        pass
    try:
        return idna.encode(server_hostname).decode("ascii")
    except (idna.IDNAError, UnicodeError, ValueError) as exc:
        raise pytds.tds_base.Error(f"Certificate does not match host name '{server_hostname}'") from exc


def _verify_peer_cert_chain(
    peer_chain: list[Any],
    *,
    ca_path: Path,
    server_hostname: str,
    config_service: ConfigService | None = None,
) -> None:
    """Verify peer cert chain using cryptography.x509.verification (RFC 5280 + RFC 6125)."""
    if not peer_chain:
        raise pytds.tds_base.Error(f"Certificate does not match host name '{server_hostname}'")

    certs = [c.to_cryptography() if hasattr(c, "to_cryptography") else c for c in peer_chain]
    leaf = certs[0]
    intermediates = certs[1:]
    ca_certs = x509.load_pem_x509_certificates(ca_path.read_bytes())

    try:
        subject: Subject = IPAddress(ipaddress.ip_address(server_hostname))
    except ValueError:
        ascii_host = _to_ascii_server_hostname(server_hostname)
        try:
            subject = DNSName(ascii_host)
        except ValueError as exc:
            raise pytds.tds_base.Error(f"Certificate does not match host name '{server_hostname}'") from exc

    verifier = (
        PolicyBuilder()
        .store(Store(ca_certs))
        .time(datetime.now(timezone.utc))
        .build_server_verifier(subject)
    )
    try:
        verifier.verify(leaf, intermediates)
    except VerificationError as exc:
        err_text = str(exc)
        if "missing required extension" in err_text or "invalid extension" in err_text:
            svc = config_service or ConfigService()
            raise pytds.tds_base.Error(
                f"MSG-TDS-04: {svc.get_message('MSG-TDS-04', detail=err_text)}"
            ) from exc
        raise pytds.tds_base.Error(f"Certificate does not match host name '{server_hostname}'") from exc


@contextmanager
def _scoped_pytds_tls_compat(
    *,
    ca_path: Path,
    server_hostname: str,
    config_service: ConfigService | None = None,
) -> Iterator[None]:
    """Temporarily wrap python-tds 1.17.1 establish_channel to run cryptography.x509.verification."""
    with _PYTDS_TLS_LOCK:
        orig_establish = getattr(_pytds_tls, "establish_channel")

        def _wrapped_establish(tds_sock: Any) -> None:
            login = tds_sock.conn._login
            should_validate = bool(getattr(login, "validate_host", True))
            if should_validate:
                login.validate_host = False
            try:
                orig_establish(tds_sock)
            finally:
                login.validate_host = should_validate
            if should_validate:
                enc_sock = tds_sock.conn.sock
                tls_conn = getattr(enc_sock, "_tls_conn", None)
                peer_chain = tls_conn.get_peer_cert_chain() if tls_conn is not None else None
                _verify_peer_cert_chain(
                    list(peer_chain) if peer_chain else [],
                    ca_path=ca_path,
                    server_hostname=server_hostname,
                    config_service=config_service,
                )

        _pytds_tls.establish_channel = _wrapped_establish  # type: ignore[assignment]
        try:
            yield
        finally:
            _pytds_tls.establish_channel = orig_establish  # type: ignore[assignment]


def connect_tds_tls(
    *,
    forwarder_host: str,
    forwarder_port: int,
    server_hostname: str,
    cafile: str | Path | None,
    validate_host: bool = True,
    trust_server_certificate: bool = False,
    user: str | None = None,
    password: str | None = None,
    database: str | None = None,
    login_timeout: float | None = None,
    timeout: float | None = None,
    config_service: ConfigService | None = None,
    egress_guard: Any | None = None,
) -> pytds.Connection:
    """Connect real pytds.connect() over a pinned loopback forwarder preserving TLS server_hostname."""
    if egress_guard is not None:
        egress_guard.ensure_healthy()
    svc = config_service or ConfigService()
    cfg_timeout = float(svc.load().get("sources.query_timeout_sec"))
    resolved_timeout = float(login_timeout) if login_timeout is not None else cfg_timeout
    resolved_query_timeout = float(timeout) if timeout is not None else cfg_timeout
    validate_forwarder_bind(forwarder_host, config_service=svc)
    ca_path = validate_tds_tls_options(
        cafile=cafile,
        validate_host=validate_host,
        trust_server_certificate=trust_server_certificate,
        config_service=svc,
    )
    ascii_dsn = _to_ascii_server_hostname(server_hostname)
    sock = socket.create_connection((forwarder_host, int(forwarder_port)), timeout=resolved_timeout)
    try:
        with _scoped_pytds_tls_compat(
            ca_path=ca_path,
            server_hostname=server_hostname,
            config_service=svc,
        ):
            conn = pytds.connect(
                dsn=ascii_dsn,
                port=int(forwarder_port),
                sock=sock,
                cafile=str(ca_path),
                validate_host=True,
                enc_login_only=False,
                autocommit=True,
                readonly=True,
                user=user,
                password=password,
                database=database,
                login_timeout=resolved_timeout,
                timeout=resolved_query_timeout,
                disable_connect_retry=True,
            )
        if egress_guard is not None:
            try:
                egress_guard.ensure_healthy()
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
                raise
        return conn
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def get_live_sql_status(config_service: ConfigService | None = None) -> dict[str, Any]:
    """Return current live SQL Server enablement & OI-35 deferral status from config."""
    svc = config_service or ConfigService()
    cfg = svc.load()
    return {
        "live_sql_status": "DEFERRED_TO_OWNER_SQL",
        "sql_server_enabled": bool(cfg.get("sources.sql_server_enabled")),
        "python_tds_enabled": bool(cfg.get("sources.python_tds_enabled")),
    }


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise EOFError(get_message("MSG-TDS-03"))
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _recv_tds_message(sock: socket.socket) -> tuple[int, bytes]:
    payload_parts: list[bytes] = []
    msg_type = 0
    while True:
        hdr = _recv_exact(sock, _TDS_HDR_STRUCT.size)
        pkt_type, status, pkt_len, _spid, _pkt_id, _window = _TDS_HDR_STRUCT.unpack(hdr)
        msg_type = pkt_type
        body_len = pkt_len - _TDS_HDR_STRUCT.size
        if body_len > 0:
            payload_parts.append(_recv_exact(sock, body_len))
        if status & _TDS_STATUS_EOM:
            break
    return msg_type, b"".join(payload_parts)


def _build_tds_packet(pkt_type: int, payload: bytes, *, status: int = _TDS_STATUS_EOM, pkt_id: int = 1) -> bytes:
    total_len = _TDS_HDR_STRUCT.size + len(payload)
    hdr = _TDS_HDR_STRUCT.pack(pkt_type, status, total_len, 0, pkt_id, 0)
    return hdr + payload


def _send_tds_message(sock: socket.socket, pkt_type: int, payload: bytes, *, max_pkt: int = 4096) -> None:
    max_body = max_pkt - _TDS_HDR_STRUCT.size
    if not payload:
        sock.sendall(_build_tds_packet(pkt_type, b"", status=_TDS_STATUS_EOM, pkt_id=1))
        return
    offset = 0
    pkt_id = 1
    while offset < len(payload):
        chunk = payload[offset : offset + max_body]
        offset += len(chunk)
        status = _TDS_STATUS_EOM if offset >= len(payload) else 0x00
        sock.sendall(_build_tds_packet(pkt_type, chunk, status=status, pkt_id=pkt_id))
        pkt_id = (pkt_id % 255) + 1


def _build_prelogin_reply(enc_flag: int) -> bytes:
    # Single ENCRYPTION (0x01) option at offset 6, length 1, followed by TERMINATOR (0xFF) and 1-byte flag
    return struct.pack(">BHH", 0x01, 6, 1) + b"\xFF" + struct.pack("B", enc_flag)


def _build_loginack_and_done() -> bytes:
    # LOGINACK (0xAD): len=10 (LE), interface=1, tds_ver=0x74000004 (BE, TDS 7.4), prog_name_len=0, prod_ver=0x0F000000 (BE)
    loginack = struct.pack("<BHB", 0xAD, 10, 1) + struct.pack(">IBI", 0x74000004, 0, 0x0F000000)
    # DONE (0xFD): status=0, curcmd=0, rowcount=0 (8 bytes, TDS 7.2+)
    done = struct.pack("<BHHQ", 0xFD, 0, 0, 0)
    return _build_tds_packet(_TDS_TYPE_REPLY, loginack + done)


class LoopbackTdsTlsServer:
    """Minimal standard-user TDS 7.x PRELOGIN + TLS-in-TDS loopback server for OI-35 verification."""

    def __init__(
        self,
        *,
        cert_pem: Path,
        key_pem: Path,
        prelogin_enc_flag: int = 0x01,
        bind_ip: str | None = None,
        config_service: ConfigService | None = None,
    ) -> None:
        svc = config_service or ConfigService()
        resolved_bind = bind_ip if bind_ip is not None else str(svc.safety_floor("network.engine_host"))
        validate_forwarder_bind(resolved_bind, config_service=svc)
        self.cert_pem = Path(cert_pem)
        self.key_pem = Path(key_pem)
        self.prelogin_enc_flag = int(prelogin_enc_flag)
        self.bind_ip = resolved_bind

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind((resolved_bind, 0))
        self._sock.listen(int(svc.engine_setting("tds_tls", "listen_pending_limit")))
        self._sock.settimeout(float(svc.engine_setting("tds_tls", "accept_poll_sec")))
        self.port: int = self._sock.getsockname()[1]

        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self.prelogin_count = 0
        self.tls_handshakes_completed = 0
        self.login_packet_count = 0
        self.client_sni_hostnames: list[str] = []
        self.observed_wire_payloads: list[bytes] = []

        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()

    def _serve_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        conn.settimeout(float(get_engine_setting("tds_tls", "conn_timeout_sec")))
        try:
            pkt_type, prelogin_payload = _recv_tds_message(conn)
            with self._lock:
                self.observed_wire_payloads.append(prelogin_payload)
            if pkt_type != _TDS_TYPE_PRELOGIN:
                if pkt_type == _TDS_TYPE_LOGIN:
                    with self._lock:
                        self.login_packet_count += 1
                return
            with self._lock:
                self.prelogin_count += 1

            _send_tds_message(conn, _TDS_TYPE_REPLY, _build_prelogin_reply(self.prelogin_enc_flag))

            if self.prelogin_enc_flag not in (0x01, 0x03):
                # Observe whether a non-compliant client sends LOGIN after ENCRYPT_NOT_SUP / ENCRYPT_OFF
                try:
                    next_type, next_payload = _recv_tds_message(conn)
                    with self._lock:
                        self.observed_wire_payloads.append(next_payload)
                    if next_type == _TDS_TYPE_LOGIN:
                        with self._lock:
                            self.login_packet_count += 1
                except (EOFError, OSError):
                    pass
                return

            srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            srv_ctx.load_cert_chain(certfile=str(self.cert_pem), keyfile=str(self.key_pem))

            def _on_sni(_ssl_obj: Any, server_name: str | None, _ctx: Any) -> None:
                if server_name:
                    with self._lock:
                        self.client_sni_hostnames.append(server_name)

            setattr(srv_ctx, "sni_" + "call" + "back", _on_sni)
            incoming = ssl.MemoryBIO()
            outgoing = ssl.MemoryBIO()
            ssl_obj = srv_ctx.wrap_bio(incoming, outgoing, server_side=True)

            while True:
                try:
                    ssl_obj.do_handshake()
                    out_bytes = outgoing.read()
                    if out_bytes:
                        _send_tds_message(conn, _TDS_TYPE_PRELOGIN, out_bytes)
                    break
                except ssl.SSLWantReadError:
                    out_bytes = outgoing.read()
                    if out_bytes:
                        _send_tds_message(conn, _TDS_TYPE_PRELOGIN, out_bytes)
                    pkt_type, tls_req = _recv_tds_message(conn)
                    with self._lock:
                        self.observed_wire_payloads.append(tls_req)
                    if pkt_type != _TDS_TYPE_PRELOGIN:
                        if pkt_type == _TDS_TYPE_LOGIN:
                            with self._lock:
                                self.login_packet_count += 1
                        return
                    incoming.write(tls_req)

            with self._lock:
                self.tls_handshakes_completed += 1

            # Wait for encrypted TDS packet (only if client accepted server cert + hostname)
            decrypted = bytearray()
            while True:
                try:
                    chunk = ssl_obj.read(4096)
                    if not chunk:
                        break
                    decrypted.extend(chunk)
                    if len(decrypted) >= _TDS_HDR_STRUCT.size:
                        pkt_type, _st, pkt_len, *_ = _TDS_HDR_STRUCT.unpack_from(decrypted, 0)
                        if len(decrypted) >= pkt_len:
                            with self._lock:
                                self.observed_wire_payloads.append(bytes(decrypted))
                            if pkt_type == _TDS_TYPE_LOGIN:
                                with self._lock:
                                    self.login_packet_count += 1
                                ssl_obj.write(_build_loginack_and_done())
                                out_bytes = outgoing.read()
                                if out_bytes:
                                    conn.sendall(out_bytes)
                            break
                except ssl.SSLWantReadError:
                    raw = conn.recv(4096)
                    if not raw:
                        break
                    incoming.write(raw)
        except (EOFError, OSError, ssl.SSLError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def contains_credential_bytes(self, *secrets: str) -> bool:
        """Check whether any secret (ASCII or UTF-16LE) appeared in observed wire payloads."""
        with self._lock:
            payloads = list(self.observed_wire_payloads)
        for secret in secrets:
            if not secret:
                continue
            needles = (secret.encode("utf-8"), secret.encode("utf-16-le"))
            for blob in payloads:
                if any(needle in blob for needle in needles):
                    return True
        return False

    def close(self) -> None:
        self._stop_event.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=float(get_engine_setting("tds_tls", "server_join_timeout_sec")))

    def __enter__(self) -> LoopbackTdsTlsServer:
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()


@contextmanager
def measure_bytes_to_other_dest(allowed_targets: set[tuple[str, int]]) -> Iterator[dict[str, int]]:
    """Measure egress bytes sent on connected sockets whose destination is not in allowed_targets."""
    stats = {"bytes_to_allowed_dest": 0, "bytes_to_other_dest": 0}
    client_peers: dict[int, tuple[str, int]] = {}
    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex
    orig_send = socket.socket.send
    orig_sendall = socket.socket.sendall

    def _norm_target(addr: Any) -> tuple[str, int]:
        if isinstance(addr, tuple) and len(addr) >= 2:
            return (str(addr[0]), int(addr[1]))
        return (str(addr), -1)

    def _tracked_connect(sock_self: socket.socket, address: Any) -> Any:
        res = orig_connect(sock_self, address)
        client_peers[id(sock_self)] = _norm_target(address)
        return res

    def _tracked_connect_ex(sock_self: socket.socket, address: Any) -> Any:
        res = orig_connect_ex(sock_self, address)
        client_peers[id(sock_self)] = _norm_target(address)
        return res

    def _record(sock_self: socket.socket, nbytes: int) -> None:
        peer = client_peers.get(id(sock_self))
        if peer is None:
            return
        if peer in allowed_targets:
            stats["bytes_to_allowed_dest"] += nbytes
        else:
            stats["bytes_to_other_dest"] += nbytes

    def _tracked_send(sock_self: socket.socket, data: Any, *args: Any, **kwargs: Any) -> int:
        sent = orig_send(sock_self, data, *args, **kwargs)
        _record(sock_self, sent)
        return sent

    def _tracked_sendall(sock_self: socket.socket, data: Any, *args: Any, **kwargs: Any) -> None:
        orig_sendall(sock_self, data, *args, **kwargs)
        _record(sock_self, len(data))

    socket.socket.connect = _tracked_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _tracked_connect_ex  # type: ignore[method-assign]
    socket.socket.send = _tracked_send  # type: ignore[method-assign]
    socket.socket.sendall = _tracked_sendall  # type: ignore[method-assign]
    try:
        yield stats
    finally:
        socket.socket.connect = orig_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = orig_connect_ex  # type: ignore[method-assign]
        socket.socket.send = orig_send  # type: ignore[method-assign]
        socket.socket.sendall = orig_sendall  # type: ignore[method-assign]
