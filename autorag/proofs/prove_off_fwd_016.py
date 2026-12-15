"""Proof (d): OFF-FWD-016 component evidence only (WO-G0 Step 9, DEFERRED_LIVE_SQL_TO_G1)."""

from __future__ import annotations

import argparse
import inspect
import json
import socket
import ssl
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymssql

from autorag.engine.tds_tls import (
    ForwarderConfigError,
    reject_trust_server_certificate,
    validate_forwarder_bind,
)
from autorag.testsupport.tds_fixtures import _generate_ephemeral_ca_and_server_cert
from autorag.tools.config_loader import load_proof_config


def inspect_pymssql_capability() -> dict[str, Any]:
    """Inspect pymssql / FreeTDS connect signature for explicit TLS hostname pinning."""
    sig = inspect.signature(pymssql.connect)
    params = list(sig.parameters.keys())
    pin_params = [p for p in params if "host" in p.lower() and "cert" in p.lower() or "ca_" in p.lower()]
    supported = len(pin_params) > 0
    return {
        "pymssql_version": pymssql.__version__,
        "connect_params": params,
        "pymssql_hostname_pin_supported": supported,
        "od_04_flagged": not supported,
        "g1_fallback_candidate": "python-tds (MIT, pure-Python TDS)" if not supported else None,
    }


def _bridge_pair(a: socket.socket, b: socket.socket, *, join_timeout_s: float) -> None:
    def _pipe(src: socket.socket, dst: socket.socket) -> None:
        try:
            while True:
                data = src.recv(4096)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    t1 = threading.Thread(target=_pipe, args=(a, b), daemon=True)
    t2 = threading.Thread(target=_pipe, args=(b, a), daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=join_timeout_s)
    t2.join(timeout=join_timeout_s)
    for sock in (a, b):
        try:
            sock.close()
        except OSError:
            pass


def run_tls_forwarder_component_checks(config_path: Path | None = None) -> dict[str, Any]:
    """Run local ephemeral TLS endpoint + IPv4 127.0.0.1 byte-passthrough forwarder checks."""
    cfg = load_proof_config(config_path)["off_fwd_016"]
    bind_ip = str(cfg["bind_ip"])
    target_hostname = str(cfg["target_hostname"])
    wrong_hostname = str(cfg["wrong_hostname"])
    sock_timeout = float(cfg["socket_timeout_sec"])
    upstream_connect_timeout_s = float(cfg["fwd_upstream_connect_timeout_sec"])
    shutdown_join_timeout_s = float(cfg["fwd_shutdown_join_timeout_sec"])
    bridge_join_timeout_s = float(cfg["fwd_bridge_join_timeout_sec"])
    accept_poll_s = float(cfg["fwd_accept_poll_sec"])
    valid_hours = int(cfg["cert_valid_hours"])
    validate_forwarder_bind(bind_ip)

    with tempfile.TemporaryDirectory() as tmp:
        ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
            Path(tmp), target_hostname, valid_hours=valid_hours
        )

        srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        srv_ctx.load_cert_chain(certfile=str(srv_pem), keyfile=str(key_pem))

        tls_srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tls_srv_sock.bind((bind_ip, 0))
        tls_srv_sock.listen(5)
        tls_port = tls_srv_sock.getsockname()[1]

        fwd_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        fwd_sock.bind((bind_ip, 0))
        fwd_sock.listen(5)
        fwd_port = fwd_sock.getsockname()[1]

        stop_evt = threading.Event()

        def _tls_server_loop() -> None:
            tls_srv_sock.settimeout(accept_poll_s)
            while not stop_evt.is_set():
                try:
                    raw_conn, _ = tls_srv_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                try:
                    with srv_ctx.wrap_socket(raw_conn, server_side=True) as tls_conn:
                        msg = tls_conn.recv(1024)
                        if msg:
                            tls_conn.sendall(b"OK:" + msg)
                except ssl.SSLError:
                    pass
                except OSError:
                    pass

        def _forwarder_loop() -> None:
            fwd_sock.settimeout(accept_poll_s)
            while not stop_evt.is_set():
                try:
                    cli_conn, _ = fwd_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                try:
                    up_conn = socket.create_connection(
                        ("127.0.0.1", tls_port), timeout=upstream_connect_timeout_s
                    )
                except OSError:
                    cli_conn.close()
                    continue
                threading.Thread(
                    target=_bridge_pair,
                    args=(cli_conn, up_conn),
                    kwargs={"join_timeout_s": bridge_join_timeout_s},
                    daemon=True,
                ).start()

        t_srv = threading.Thread(target=_tls_server_loop, daemon=True)
        t_fwd = threading.Thread(target=_forwarder_loop, daemon=True)
        t_srv.start()
        t_fwd.start()

        try:
            cli_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            cli_ctx.load_verify_locations(cafile=str(ca_pem))
            cli_ctx.check_hostname = True
            cli_ctx.verify_mode = ssl.CERT_REQUIRED

            # (a) Valid-certificate positive control
            with socket.create_connection((bind_ip, fwd_port), timeout=sock_timeout) as raw:
                with cli_ctx.wrap_socket(raw, server_hostname=target_hostname) as tls_cli:
                    tls_cli.sendall(b"PING")
                    reply = tls_cli.recv(1024)
                    valid_ok = reply == b"OK:PING"

            # (b) Mismatched-hostname negative control
            mismatch_refused = False
            try:
                with socket.create_connection((bind_ip, fwd_port), timeout=sock_timeout) as raw:
                    with cli_ctx.wrap_socket(raw, server_hostname=wrong_hostname):
                        pass
            except ssl.SSLCertVerificationError:
                mismatch_refused = True
        finally:
            stop_evt.set()
            fwd_sock.close()
            tls_srv_sock.close()
            t_srv.join(timeout=shutdown_join_timeout_s)
            t_fwd.join(timeout=shutdown_join_timeout_s)

    # (c) Config negative control: TrustServerCertificate=yes rejected
    tsc_rejected = False
    try:
        reject_trust_server_certificate({"TrustServerCertificate": "yes"})
    except ForwarderConfigError as exc:
        tsc_rejected = "MSG-OFF-03" in str(exc)

    return {
        "forwarder_bind": "127.0.0.1:<ephemeral>",
        "valid_cert_positive_control": valid_ok,
        "mismatched_hostname_negative_control": mismatch_refused,
        "trust_server_cert_rejected_msg_off_03": tsc_rejected,
    }


def run_proof(out_path: Path) -> dict[str, Any]:
    cap = inspect_pymssql_capability()
    tls_checks = run_tls_forwarder_component_checks()
    all_component_pass = (
        tls_checks["valid_cert_positive_control"]
        and tls_checks["mismatched_hostname_negative_control"]
        and tls_checks["trust_server_cert_rejected_msg_off_03"]
    )
    report = {
        "proof": "off_fwd_016",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "evidence_scope": "component_evidence_only",
        "sql_connectivity_enabled": False,
        "status": "DEFERRED_LIVE_SQL_TO_G1",
        "component_checks_pass": all_component_pass,
        "capability_inspection": cap,
        "forwarder_component_tests": tls_checks,
        "notes": "Zero OS cert-store writes; zero IT/admin installs; live SQL proof deferred to G1.",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not all_component_pass:
        raise RuntimeError(f"Component checks failed: {report}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G0 Step 9: OFF-FWD-016 component evidence.")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    res = run_proof(args.out)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
