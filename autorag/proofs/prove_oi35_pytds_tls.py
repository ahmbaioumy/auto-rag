"""WO-G1 Step 8 Proof: OI-35 real pytds.connect() TDS PRELOGIN + TLS-in-TDS via EgressGuard loopback forwarder."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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

DEFAULT_OUT_PATH = Path("PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_oi35_pytds_tls.json")
_EXPECTED_HOST = "sql-ro.corp.local"
_WRONG_HOST = "other-host.corp.local"
_FAKE_PROOF_USER = "oi35_proof_fake_user"
_FAKE_PROOF_PASS = "oi35_proof_fake_pass_not_real"


def _build_guard(tmp_dir: Path, svc: ConfigService) -> EgressGuard:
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


def run_proof(out_path: Path = DEFAULT_OUT_PATH) -> dict[str, Any]:
    """Execute real pytds.connect() OI-35 positive + negative TDS/TLS checks through EgressGuard forwarder."""
    t0 = time.perf_counter()
    svc = ConfigService()
    live_status = get_live_sql_status(config_service=svc)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        valid_dir = tmp_dir / "valid"
        wrong_dir = tmp_dir / "wrong_san"
        untrusted_dir = tmp_dir / "untrusted_ca"
        for d in (valid_dir, wrong_dir, untrusted_dir):
            d.mkdir(parents=True, exist_ok=True)

        ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(
            valid_dir, _EXPECTED_HOST, valid_hours=24
        )
        wrong_ca_pem, wrong_srv_pem, wrong_key_pem = _generate_ephemeral_ca_and_server_cert(
            wrong_dir, _WRONG_HOST, valid_hours=24
        )
        _, untrusted_srv_pem, untrusted_key_pem = _generate_ephemeral_ca_and_server_cert(
            untrusted_dir, _EXPECTED_HOST, valid_hours=24
        )

        guard = _build_guard(tmp_dir, svc)

        # Case 1: Positive real pytds.connect() through EgressGuard LoopbackForwarder
        positive_ok = False
        positive_handshakes = 0
        positive_sni: list[str] = []
        bytes_to_other_dest = -1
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
                            user=_FAKE_PROOF_USER,
                            password=_FAKE_PROOF_PASS,
                            config_service=svc,
                        )
                        try:
                            positive_ok = isinstance(conn, pytds.NonMarsConnection) and conn.tds_version == 0x74000004
                        finally:
                            conn.close()
                bytes_to_other_dest = egress_stats["bytes_to_other_dest"]
            positive_handshakes = srv.tls_handshakes_completed
            positive_sni = list(srv.client_sni_hostnames)

        # Case 2: Wrong SAN rejected before any LOGIN packet
        wrong_name_rejected = False
        wrong_name_leaked = True
        with LoopbackTdsTlsServer(cert_pem=wrong_srv_pem, key_pem=wrong_key_pem, prelogin_enc_flag=0x01) as srv_w:
            with LoopbackForwarder("127.0.0.1", srv_w.port) as fwd_w:
                guard.allow_loopback_port(fwd_w.listen_port)
                guard.allow_loopback_port(srv_w.port)
                with guard.socket_guard.intercept_sockets():
                    try:
                        connect_tds_tls(
                            forwarder_host="127.0.0.1",
                            forwarder_port=fwd_w.listen_port,
                            server_hostname=_EXPECTED_HOST,
                            cafile=wrong_ca_pem,
                            validate_host=True,
                            user=_FAKE_PROOF_USER,
                            password=_FAKE_PROOF_PASS,
                            config_service=svc,
                        )
                    except pytds.tds_base.Error as exc:
                        wrong_name_rejected = _EXPECTED_HOST in str(exc)
            wrong_name_login_packets = srv_w.login_packet_count
            wrong_name_leaked = srv_w.contains_credential_bytes(_FAKE_PROOF_USER, _FAKE_PROOF_PASS)

        # Case 3: Untrusted CA rejected before any LOGIN packet
        untrusted_ca_rejected = False
        untrusted_ca_leaked = True
        with LoopbackTdsTlsServer(
            cert_pem=untrusted_srv_pem, key_pem=untrusted_key_pem, prelogin_enc_flag=0x01
        ) as srv_u:
            with LoopbackForwarder("127.0.0.1", srv_u.port) as fwd_u:
                guard.allow_loopback_port(fwd_u.listen_port)
                guard.allow_loopback_port(srv_u.port)
                with guard.socket_guard.intercept_sockets():
                    try:
                        connect_tds_tls(
                            forwarder_host="127.0.0.1",
                            forwarder_port=fwd_u.listen_port,
                            server_hostname=_EXPECTED_HOST,
                            cafile=ca_pem,
                            validate_host=True,
                            user=_FAKE_PROOF_USER,
                            password=_FAKE_PROOF_PASS,
                            config_service=svc,
                        )
                    except OpenSSL.SSL.Error:
                        untrusted_ca_rejected = True
            untrusted_ca_login_packets = srv_u.login_packet_count
            untrusted_ca_leaked = srv_u.contains_credential_bytes(_FAKE_PROOF_USER, _FAKE_PROOF_PASS)

        # Case 4a: Encryption downgrade (ENCRYPT_NOT_SUP 0x02 & ENCRYPT_OFF 0x00) rejected before LOGIN
        downgrade_login_packets = 0
        downgrade_all_rejected = True
        downgrade_leaked = False
        for flag in (0x02, 0x00):
            rejected_this = False
            with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=flag) as srv_d:
                with LoopbackForwarder("127.0.0.1", srv_d.port) as fwd_d:
                    guard.allow_loopback_port(fwd_d.listen_port)
                    guard.allow_loopback_port(srv_d.port)
                    with guard.socket_guard.intercept_sockets():
                        try:
                            connect_tds_tls(
                                forwarder_host="127.0.0.1",
                                forwarder_port=fwd_d.listen_port,
                                server_hostname=_EXPECTED_HOST,
                                cafile=ca_pem,
                                validate_host=True,
                                user=_FAKE_PROOF_USER,
                                password=_FAKE_PROOF_PASS,
                                config_service=svc,
                            )
                        except pytds.tds_base.Error:
                            rejected_this = True
                downgrade_login_packets += srv_d.login_packet_count
                downgrade_leaked = downgrade_leaked or srv_d.contains_credential_bytes(
                    _FAKE_PROOF_USER, _FAKE_PROOF_PASS
                )
            downgrade_all_rejected = downgrade_all_rejected and rejected_this

        # Case 4b: Startup config guards fail with MSG-OFF-03 via get_message
        guard_results: dict[str, bool] = {}
        for label, fn in (
            (
                "trust_server_certificate_yes",
                lambda: reject_trust_server_certificate({"TrustServerCertificate": "yes"}, config_service=svc),
            ),
            (
                "validate_host_false",
                lambda: validate_tds_tls_options(
                    cafile=ca_pem, validate_host=False, trust_server_certificate=False, config_service=svc
                ),
            ),
            (
                "cafile_none",
                lambda: validate_tds_tls_options(
                    cafile=None, validate_host=True, trust_server_certificate=False, config_service=svc
                ),
            ),
        ):
            ok_msg = False
            try:
                fn()
            except ForwarderConfigError as exc:
                ok_msg = "MSG-OFF-03" in str(exc) and "Startup stopped:" in str(exc)
            guard_results[label] = ok_msg

    credential_leaked = wrong_name_leaked or untrusted_ca_leaked or downgrade_leaked
    all_pass = (
        positive_ok
        and positive_handshakes == 1
        and positive_sni == [_EXPECTED_HOST]
        and bytes_to_other_dest == 0
        and wrong_name_rejected
        and wrong_name_login_packets == 0
        and untrusted_ca_rejected
        and untrusted_ca_login_packets == 0
        and downgrade_all_rejected
        and downgrade_login_packets == 0
        and all(guard_results.values())
        and not credential_leaked
        and live_status["live_sql_status"] == "DEFERRED_TO_OWNER_SQL"
        and live_status["sql_server_enabled"] is False
        and live_status["python_tds_enabled"] is False
    )

    elapsed_sec = round(time.perf_counter() - t0, 3)
    report: dict[str, Any] = {
        "proof": "oi35_pytds_tls",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "python_tds_version": importlib.metadata.version("python-tds"),
        "pyopenssl_version": importlib.metadata.version("pyOpenSSL"),
        "server_hostname": _EXPECTED_HOST,
        "driver_tds_tls_negotiation": "PASS" if all_pass else "FAIL",
        "positive_tls_handshakes_completed": positive_handshakes,
        "positive_client_sni": positive_sni,
        "bytes_to_other_dest": bytes_to_other_dest,
        "wrong_name_login_packets_received": wrong_name_login_packets,
        "untrusted_ca_login_packets_received": untrusted_ca_login_packets,
        "downgrade_login_packets_received": downgrade_login_packets,
        "credential_bytes_leaked_on_failures": credential_leaked,
        "config_guards_msg_off_03": guard_results,
        "live_sql_status": live_status["live_sql_status"],
        "sql_server_enabled": live_status["sql_server_enabled"],
        "python_tds_enabled": live_status["python_tds_enabled"],
        "elapsed_sec": elapsed_sec,
        "status": "PASS" if all_pass else "FAIL",
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not all_pass:
        raise RuntimeError(f"OI-35 pytds TLS proof failed: {report}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="WO-G1 Step 8: OI-35 real pytds.connect() TDS/TLS negotiation proof through loopback forwarder."
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    args = parser.parse_args(argv)
    res = run_proof(args.out)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
