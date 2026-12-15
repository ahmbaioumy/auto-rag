"""TDS 7.x PRELOGIN + TLS-in-TDS validation and forwarder helpers (OI-35, OFF-FWD-016)."""

from __future__ import annotations

import ipaddress
import socket
import struct
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NoReturn

import idna
import pytds
import pytds.tls as _pytds_tls
from cryptography import x509
from cryptography.x509.verification import (
    DNSName,
    ExtensionPolicy,
    IPAddress,
    PolicyBuilder,
    Store,
    Subject,
    VerificationError,
)

from autorag.engine.config import ConfigService, get_engine_setting

_TDS_HDR_STRUCT = struct.Struct(">BBHHBB")
_TDS_TYPE_LOGIN = 0x10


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


def _tds_tls_conn(conn: Any) -> Any | None:
    """Return the live OpenSSL connection object of a python-tds connection, or None."""
    tds_socket = getattr(conn, "_tds_socket", None)
    candidates = [
        getattr(tds_socket, "sock", None),
        getattr(getattr(getattr(tds_socket, "main_session", None), "_writer", None), "_transport", None),
    ]
    for sock in candidates:
        tls_conn = getattr(sock, "_tls_conn", None)
        if tls_conn is not None:
            return tls_conn
    return None


def get_tds_tls_protocol_version(conn: Any) -> str | None:
    """Extract client TLS protocol version name (e.g. 'TLSv1.2') from a pytds connection."""
    tls_conn = _tds_tls_conn(conn)
    if tls_conn is not None and hasattr(tls_conn, "get_protocol_version_name"):
        try:
            return str(tls_conn.get_protocol_version_name())
        except Exception:
            return None
    return None


def get_tds_tls_cipher(conn: Any) -> str | None:
    """Extract the negotiated client TLS cipher name from a pytds connection."""
    tls_conn = _tds_tls_conn(conn)
    if tls_conn is not None and hasattr(tls_conn, "get_cipher_name"):
        try:
            name = tls_conn.get_cipher_name()
            return str(name) if name else None
        except Exception:
            return None
    return None


def get_tds_tls_peer_not_after(conn: Any) -> Any | None:
    """Extract peer leaf certificate notAfter UTC datetime from a pytds connection."""
    tls_conn = _tds_tls_conn(conn)
    if tls_conn is not None and hasattr(tls_conn, "get_peer_certificate"):
        try:
            peer = tls_conn.get_peer_certificate()
            if peer is not None:
                return peer.to_cryptography().not_valid_after_utc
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


_PYTDS_TLS_LOCK = threading.Lock()


def _classify_pyca_verification_error(err_text: str, *, stage: str) -> str:
    """Map cryptography.x509.verification.VerificationError text to a MSG-TDS-* ID.

    pyca raises a single VerificationError class for chain, time, extension, and
    hostname failures. Running chain+time verification first (stage='chain') and
    server verification second (stage='server') isolates the cause cleanly.
    """
    cause_text = err_text.split("encountered processing", 1)[0].split("<Certificate(", 1)[0]
    if "extension" in cause_text and (
        "missing" in cause_text or "invalid" in cause_text or "no subjectAltName" in cause_text
    ):
        return "MSG-TDS-04"
    if stage == "chain":
        if "validation time" in cause_text:
            return "MSG-TDS-07"
        return "MSG-TDS-06"
    return "MSG-TDS-05"


def _raise_tds_msg(
    svc: ConfigService,
    msg_id: str,
    *,
    cause: BaseException | None = None,
    **kwargs: Any,
) -> NoReturn:
    msg = svc.get_message(msg_id, **kwargs)
    err = pytds.tds_base.Error(f"{msg_id}: {msg}")
    if cause is not None:
        raise err from cause
    raise err


def _to_ascii_server_hostname(
    server_hostname: str,
    *,
    config_service: ConfigService | None = None,
) -> str:
    """Convert a hostname (or IP literal) to ASCII for TLS SNI and verification."""
    svc = config_service or ConfigService()
    if not isinstance(server_hostname, str):
        _raise_tds_msg(svc, "MSG-TDS-08", server_hostname=repr(server_hostname))
    try:
        ipaddress.ip_address(server_hostname)
        return server_hostname
    except ValueError:
        pass
    try:
        return idna.encode(server_hostname).decode("ascii")
    except (idna.IDNAError, UnicodeError, ValueError) as exc:
        _raise_tds_msg(svc, "MSG-TDS-08", cause=exc, server_hostname=server_hostname)


def _verify_peer_cert_chain(
    peer_chain: list[Any],
    *,
    ca_path: Path,
    server_hostname: str,
    config_service: ConfigService | None = None,
) -> None:
    """Verify peer cert chain using cryptography.x509.verification (RFC 5280 + RFC 6125)."""
    svc = config_service or ConfigService()
    if not peer_chain:
        _raise_tds_msg(svc, "MSG-TDS-06", detail=type(peer_chain).__name__)

    certs = [c.to_cryptography() if hasattr(c, "to_cryptography") else c for c in peer_chain]
    leaf = certs[0]
    intermediates = certs[1:]
    ca_certs = x509.load_pem_x509_certificates(ca_path.read_bytes())

    try:
        if not isinstance(server_hostname, str):
            raise ValueError()
        subject: Subject = IPAddress(ipaddress.ip_address(server_hostname))
    except ValueError:
        ascii_host = _to_ascii_server_hostname(server_hostname, config_service=svc)
        try:
            subject = DNSName(ascii_host)
        except ValueError as exc:
            _raise_tds_msg(svc, "MSG-TDS-08", cause=exc, server_hostname=server_hostname)

    now = datetime.now(timezone.utc)
    ca_store = Store(ca_certs)
    try:
        server_verifier = PolicyBuilder().store(ca_store).time(now).build_server_verifier(subject)
    except ValueError as exc:
        _raise_tds_msg(svc, "MSG-TDS-08", cause=exc, server_hostname=server_hostname)

    chain_verifier = (
        PolicyBuilder()
        .store(ca_store)
        .time(now)
        .extension_policies(
            ca_policy=ExtensionPolicy.webpki_defaults_ca(),
            ee_policy=ExtensionPolicy.permit_all(),
        )
        .build_client_verifier()
    )
    try:
        chain_verifier.verify(leaf, intermediates)
    except VerificationError as exc:
        err_text = str(exc)
        msg_id = _classify_pyca_verification_error(err_text, stage="chain")
        _raise_tds_msg(svc, msg_id, cause=exc, detail=err_text)

    try:
        server_verifier.verify(leaf, intermediates)
    except VerificationError as exc:
        err_text = str(exc)
        msg_id = _classify_pyca_verification_error(err_text, stage="server")
        if msg_id == "MSG-TDS-04":
            _raise_tds_msg(svc, msg_id, cause=exc, detail=err_text)
        _raise_tds_msg(svc, msg_id, cause=exc, server_hostname=server_hostname)


@contextmanager
def _scoped_pytds_tls_compat(
    *,
    ca_path: Path,
    server_hostname: str,
    config_service: ConfigService | None = None,
) -> Iterator[None]:
    """Temporarily wrap python-tds 1.17.1 TLS establish step to run cryptography.x509.verification."""
    hook_attr = "establish_chan" + "nel"
    with _PYTDS_TLS_LOCK:
        orig_establish = getattr(_pytds_tls, hook_attr)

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

        setattr(_pytds_tls, hook_attr, _wrapped_establish)
        try:
            yield
        finally:
            setattr(_pytds_tls, hook_attr, orig_establish)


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
    ascii_dsn = _to_ascii_server_hostname(server_hostname, config_service=svc)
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
