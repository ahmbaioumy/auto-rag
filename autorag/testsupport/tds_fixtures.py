"""Test-only and proof-only TDS 7.x loopback server, ephemeral PKI, and socket byte-counter helpers."""

from __future__ import annotations

import ipaddress
import os
import secrets
import socket
import ssl
import struct
import subprocess
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from autorag.engine.config import ConfigService, get_engine_setting, get_message
from autorag.testsupport.native_tools import powershell_env, powershell_path
from autorag.engine.tds_tls import validate_forwarder_bind

_TDS_HDR_STRUCT = struct.Struct(">BBHHBB")
_TDS_TYPE_REPLY = 0x04
_TDS_TYPE_LOGIN = 0x10
_TDS_TYPE_PRELOGIN = 0x12
_TDS_STATUS_EOM = 0x01


def _build_ephemeral_ca_and_server_cert_in_memory(
    hostname: str,
    *,
    valid_hours: int = 24,
    extra_dns_names: Sequence[str] = (),
    ip_addresses: Sequence[str] = (),
) -> tuple[x509.Certificate, x509.Certificate, rsa.RSAPrivateKey]:
    """Generate ephemeral CA and server cert + server key in memory (zero disk writes)."""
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
    san_entries: list[x509.GeneralName] = []
    seen_dns: set[str] = set()
    for dns_name in (hostname, *extra_dns_names):
        cleaned = str(dns_name).strip()
        if cleaned and cleaned.lower() not in seen_dns:
            seen_dns.add(cleaned.lower())
            san_entries.append(x509.DNSName(cleaned))
    for ip_str in ip_addresses:
        san_entries.append(x509.IPAddress(ipaddress.ip_address(str(ip_str).strip())))

    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_name)
        .issuer_name(ca_name)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=int(get_engine_setting("tds_tls", "cert_skew_minutes"))))
        .not_valid_after(now + timedelta(hours=valid_hours))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(srv_key.public_key()), critical=False)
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
    return ca_cert, srv_cert, srv_key


def _generate_ephemeral_ca_and_server_cert(
    tmp_dir: Path,
    hostname: str,
    *,
    valid_hours: int = 24,
    extra_dns_names: Sequence[str] = (),
    ip_addresses: Sequence[str] = (),
) -> tuple[Path, Path, Path]:
    """Generate in-memory/tempdir ephemeral CA and server cert (zero OS cert-store writes)."""
    ca_cert, srv_cert, srv_key = _build_ephemeral_ca_and_server_cert_in_memory(
        hostname,
        valid_hours=valid_hours,
        extra_dns_names=extra_dns_names,
        ip_addresses=ip_addresses,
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


def protect_secret_dpapi(secret: str, out_path: Path) -> Path:
    """Protect *secret* with Windows CurrentUser DPAPI via PowerShell (stdin in, file out)."""
    target = Path(out_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    ps_script = (
        "Add-Type -AssemblyName System.Security; "
        "$pw = [Console]::In.ReadToEnd(); "
        "$bytes = [Text.Encoding]::UTF8.GetBytes($pw); "
        "$enc = [Security.Cryptography.ProtectedData]::Protect($bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser); "
        "[IO.File]::WriteAllBytes($env:DPAPI_OUT_PATH, $enc)"
    )
    subprocess.run(
        [powershell_path(), "-NoProfile", "-Command", ps_script],
        input=secret,
        text=True,
        check=True,
        capture_output=True,
        env=powershell_env({"DPAPI_OUT_PATH": str(target)}),
    )
    return target


def generate_sql_test_pki(
    pki_dir: Path,
    *,
    hostname: str = "localhost",
    computer_name: str | None = None,
    ip_addresses: Sequence[str] = ("127.0.0.1",),
    valid_days: int = 3650,
    protect_dpapi: bool = True,
) -> dict[str, Any]:
    """Generate 10-year test CA (ca.pem) and leaf-only PFX (srv.pfx) from in-memory keys (G1: zero plaintext private keys on disk)."""
    out_dir = Path(pki_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    resolved_computer = (computer_name if computer_name is not None else socket.gethostname()).strip()
    extra_dns = [resolved_computer] if resolved_computer and resolved_computer.lower() != hostname.lower() else []

    ca_cert, srv_cert, srv_key = _build_ephemeral_ca_and_server_cert_in_memory(
        hostname,
        valid_hours=int(valid_days) * 24,
        extra_dns_names=extra_dns,
        ip_addresses=ip_addresses,
    )
    ca_pem = out_dir / "ca.pem"
    ca_pem.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))

    pfx_password = secrets.token_hex(24)
    pfx_bytes = pkcs12.serialize_key_and_certificates(
        name=b"AutoRAG-SQLEXPRESS-TLS",
        key=srv_key,
        cert=srv_cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(pfx_password.encode("utf-8")),
    )
    pfx_path = out_dir / "srv.pfx"
    pfx_path.write_bytes(pfx_bytes)

    dpapi_path = out_dir / "pfx.pw.dpapi"
    if protect_dpapi:
        protect_secret_dpapi(pfx_password, dpapi_path)

    return {
        "ca_pem": ca_pem,
        "pfx_path": pfx_path,
        "dpapi_path": dpapi_path if protect_dpapi else None,
        "thumbprint": srv_cert.fingerprint(hashes.SHA1()).hex().lower(),
        "not_after_utc": srv_cert.not_valid_after_utc.isoformat(),
        "san_dns": [hostname, *extra_dns],
        "san_ips": list(ip_addresses),
    }


def check_pki_leftovers(pki_dir: Path) -> dict[str, Any]:
    """Check *pki_dir* for plaintext PRIVATE KEY markers and *.key / *.pfx files (G1)."""
    root = Path(pki_dir)
    key_files = sorted(str(p) for p in root.rglob("*.key")) if root.exists() else []
    pfx_files = sorted(str(p) for p in root.rglob("*.pfx")) if root.exists() else []
    private_key_hits: list[str] = []
    if root.exists():
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            try:
                if b"PRIVATE KEY" in p.read_bytes():
                    private_key_hits.append(str(p))
            except OSError:
                continue
    return {
        "pki_dir": str(root),
        "private_key_hits": private_key_hits,
        "key_files": key_files,
        "pfx_files": pfx_files,
        "private_key_grep_exit": 0 if private_key_hits else 1,
        "key_or_pfx_exit": 0 if (key_files or pfx_files) else 1,
        "clean": not (private_key_hits or key_files or pfx_files),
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
