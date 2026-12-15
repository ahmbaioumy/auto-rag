"""WO-G1-SQL Proof: Live read-only SQL Server over TLS-in-TDS via EgressGuard (S5 a-h, §4, E7, F1, F5, F7, G2, G3, G6)."""

from __future__ import annotations

import argparse
import io
import json
import logging
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import keyring
import OpenSSL.SSL
import psutil
import pytds

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard, LoopbackForwarder
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_guard import SqlSafetyError
from autorag.engine.tds_tls import (
    ForwarderConfigError,
    connect_tds_tls,
    get_tds_tls_peer_not_after,
    get_tds_tls_protocol_version,
)
from autorag.testsupport.sql_fixture_driver import capture_db_snapshot
from autorag.testsupport.tds_fixtures import _generate_ephemeral_ca_and_server_cert
from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES, build_f1_retail_sqlite

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_OUT_PATH = Path("PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_live_sql.json")
_PROOF_OVERRIDE_PATH = _REPO_ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"
_EVIDENCE_SCOPE = "live_sqlexpress_loopback_server_tls"
_CARRIED_ITEM = "OWNER-SQL-02"


def _resolve_path(raw: str | Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else _REPO_ROOT / p


def _load_proof_settings(svc: ConfigService) -> dict[str, Any]:
    keys = (
        "host",
        "port",
        "expected_hostname",
        "database",
        "tls_cafile",
        "keyring_service",
        "username",
        "fixture_state_path",
        "probe_table",
        "slow_probe_table",
        "slow_probe_rows",
        "slow_query_min_sec",
        "slow_query_max_sec",
        "dm_exec_requests_poll_pad_sec",
        "min_cert_validity_years",
        "halt_delay_sec",
    )
    return {k: svc.engine_setting("live_sql_proof", k) for k in keys}


def is_live_sql_configured(*, config_service: ConfigService | None = None) -> bool:
    """Return True only when both the fixture state file and OS keyring secret exist."""
    svc = config_service or ConfigService(proof_override_path=_PROOF_OVERRIDE_PATH)
    settings = _load_proof_settings(svc)
    state_path = _resolve_path(str(settings["fixture_state_path"]))
    if not state_path.is_file():
        return False
    try:
        secret = keyring.get_password(str(settings["keyring_service"]), str(settings["username"]))
    except Exception:
        return False
    return bool(secret)


def _compute_expected_fixture_counts() -> dict[str, int]:
    """Compute expected table row counts directly from f1_retail.py at proof time."""
    counts: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as tmp:
        db_path = build_f1_retail_sqlite(Path(tmp) / "f1_ref.sqlite")
        with closing(sqlite3.connect(db_path)) as conn:
            for tbl in F1_ALLOWED_TABLES:
                row = conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()
                counts[tbl] = int(row[0]) if row else 0
    return counts


def _collect_listener_evidence(target_host: str, target_port: int) -> dict[str, Any]:
    """Inspect local TCP listeners via psutil without elevated privileges."""
    listen_addrs: list[str] = []
    for c in psutil.net_connections(kind="tcp"):
        if c.status == psutil.CONN_LISTEN and c.laddr and int(c.laddr.port) == int(target_port):
            listen_addrs.append(str(c.laddr.ip))
    return {
        "target_port": int(target_port),
        "listening_ips": sorted(set(listen_addrs)),
        "loopback_only": listen_addrs == [target_host],
    }


def tds_obfuscate_password(secret: str) -> bytes:
    """Return TDS LOGIN7 obfuscated password bytes (UTF-16LE, nibble swap then XOR 0xA5)."""
    raw = secret.encode("utf-16-le")
    return bytes((((b << 4) | (b >> 4)) & 0xFF) ^ 0xA5 for b in raw)


def _count_secret_leaks(
    secret: str,
    *,
    captured_output: str,
    captured_logs: str = "",
    audit_db_path: Path,
    payload: dict[str, Any],
) -> int:
    if not secret:
        return 0
    obf_bytes = tds_obfuscate_password(secret)
    obf_hex = obf_bytes.hex()
    text_blob = captured_output + "\n" + captured_logs + "\n" + json.dumps(payload, sort_keys=True)
    total = text_blob.count(secret)
    total += text_blob.lower().count(obf_hex)
    if audit_db_path.is_file():
        raw_bytes = audit_db_path.read_bytes()
        total += raw_bytes.count(secret.encode("utf-8"))
        total += raw_bytes.count(secret.encode("utf-16-le"))
        total += raw_bytes.count(obf_bytes)
        total += raw_bytes.lower().count(obf_hex.encode("ascii"))
    return total


def _read_audit_events(audit_db_path: Path) -> list[dict[str, str]]:
    """Read (event_type, rule_id) rows from the SQLite AuditStore."""
    if not audit_db_path.is_file():
        return []
    with closing(sqlite3.connect(audit_db_path)) as conn:
        rows = conn.execute("SELECT event_type, rule_id FROM audit_events").fetchall()
    return [{"kind": str(k), "rule_id": str(r)} for k, r in rows]


def _count_non_allowlisted_sockets(audit_db_path: Path) -> int:
    """Count real egress refusals recorded in the audit store (G2)."""
    return sum(
        1
        for ev in _read_audit_events(audit_db_path)
        if ev.get("kind") == "egress_blocked" or ev.get("rule_id") == "OFF-EGRESS-001"
    )


def _build_slow_query(slow_probe_table: str) -> str:
    """Return the F5/G3 SELECT-only slow query over ro_slow_probe."""
    return (
        f"SELECT SUM(CAST(a.n AS BIGINT) + b.n + c.n) AS s "
        f"FROM {slow_probe_table} a CROSS JOIN {slow_probe_table} b CROSS JOIN {slow_probe_table} c"
    )


def _poll_dm_exec_requests_clear(username: str, max_wait_sec: float) -> tuple[bool, float]:
    """Poll sys.dm_exec_requests over lpc: until no request for *username* remains."""
    t0 = time.perf_counter()
    sql = (
        "SET NOCOUNT ON; "
        "SELECT COUNT(*) FROM sys.dm_exec_requests r "
        "JOIN sys.dm_exec_sessions s ON r.session_id = s.session_id "
        f"WHERE s.login_name = N'{username}';"
    )
    deadline = t0 + max_wait_sec
    while True:
        proc = subprocess.run(
            ["sqlcmd", "-E", "-S", r"lpc:.\SQLEXPRESS", "-b", "-h", "-1", "-W", "-Q", sql],
            text=True,
            capture_output=True,
        )
        if proc.returncode == 0:
            lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().isdigit()]
            if lines and int(lines[-1]) == 0:
                return True, round(time.perf_counter() - t0, 3)
        if time.perf_counter() >= deadline:
            return False, round(time.perf_counter() - t0, 3)
        time.sleep(1.0)


def _check_s5_h_untouched(state_path: Path) -> dict[str, Any]:
    """Verify S5.h: 14-DB snapshot online and registry state file valid."""
    try:
        state_data = json.loads(state_path.read_text(encoding="utf-8"))
        has_snapshots = bool(state_data.get("registry_snapshots"))
        db_snap = capture_db_snapshot(exclude_test_db=True)
        all_online = len(db_snap) >= 14 and all(d.get("state_desc") == "ONLINE" for d in db_snap)
        return {
            "db_count": len(db_snap),
            "all_online": all_online,
            "state_has_registry_snapshots": has_snapshots,
            "passed": bool(all_online and has_snapshots),
        }
    except Exception as exc:
        return {
            "db_count": 0,
            "all_online": False,
            "state_has_registry_snapshots": False,
            "error": type(exc).__name__,
            "passed": False,
        }


def compute_proof_status(payload: dict[str, Any]) -> str:
    """Compute PASS/FAIL strictly from all required gates including G2 listener, non_allowlisted_sockets, and S5.h."""
    required_sections = (
        "s5_a_tls",
        "s5_b_negatives",
        "s5_c_least_privilege",
        "s5_d_row_counts",
        "s5_e_write_blocked",
        "s5_f_halt",
        "s5_g_leak_and_audit",
        "s5_h_untouched",
    )
    sections_ok = all(bool(payload.get(sec, {}).get("passed")) for sec in required_sections)
    sockets_ok = payload.get("non_allowlisted_sockets") == 0
    listener_ok = bool(payload.get("listener", {}).get("loopback_only"))
    return "PASS" if (sections_ok and sockets_ok and listener_ok) else "FAIL"


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_proof(
    out_path: Path = _DEFAULT_OUT_PATH,
    *,
    config_service: ConfigService | None = None,
    measured_query_s: float | None = None,
) -> dict[str, Any]:
    """Execute WO-G1-SQL S5 a-h live SQL proof, or write LIVE_SQL_NOT_CONFIGURED and return 0."""
    logging.getLogger("pytds").setLevel(logging.WARNING)
    svc = config_service or ConfigService(proof_override_path=_PROOF_OVERRIDE_PATH)
    cfg = svc.load()
    settings = _load_proof_settings(svc)

    state_path = _resolve_path(str(settings["fixture_state_path"]))
    try:
        password = keyring.get_password(str(settings["keyring_service"]), str(settings["username"]))
    except Exception:
        password = None

    if not state_path.is_file() or not password:
        not_configured = {
            "status": "LIVE_SQL_NOT_CONFIGURED",
            "evidence_scope": _EVIDENCE_SCOPE,
            "carried_item": _CARRIED_ITEM,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "reason": "Missing fixture state file or keyring credential.",
        }
        _write_json(out_path, not_configured)
        return not_configured

    host = str(settings["host"])
    port = int(settings["port"])
    expected_hostname = str(settings["expected_hostname"])
    database = str(settings["database"])
    ca_path = _resolve_path(str(settings["tls_cafile"]))
    username = str(settings["username"])
    probe_table = str(settings["probe_table"])
    slow_probe_table = str(settings["slow_probe_table"])
    poll_pad_sec = float(settings["dm_exec_requests_poll_pad_sec"])
    min_cert_years = int(settings["min_cert_validity_years"])
    halt_delay_sec = float(settings["halt_delay_sec"])
    expected_counts = _compute_expected_fixture_counts()

    buf_out = io.StringIO()
    buf_err = io.StringIO()
    log_buf = io.StringIO()
    log_handler = logging.StreamHandler(log_buf)
    root_logger = logging.getLogger()
    root_logger.addHandler(log_handler)

    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            audit_db = tmp_dir / "live_sql_audit.sqlite"
            last_block = tmp_dir / "last_egress_block.json"
            audit_store = AuditStore(audit_db)
            guard = EgressGuard.from_config(
                cfg,
                config_service=svc,
                audit_db_path=audit_db,
                last_block_path=last_block,
            )
            guard.allow_loopback_port(port)

            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                # S5.a: Positive TLS-in-TDS + encrypt_option + net_transport + TLS version + cert lifetime
                s5_a: dict[str, Any] = {}
                with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
                    guard.allow_loopback_port(fwd.listen_port)
                    with guard.socket_guard.intercept_sockets():
                        conn = connect_tds_tls(
                            forwarder_host=fwd.listen_host,
                            forwarder_port=fwd.listen_port,
                            server_hostname=expected_hostname,
                            cafile=ca_path,
                            user=username,
                            password=password,
                            database=database,
                            config_service=svc,
                            egress_guard=guard,
                        )
                        try:
                            tls_ver = get_tds_tls_protocol_version(conn)
                            not_after = get_tds_tls_peer_not_after(conn)
                            cur = conn.cursor()
                            cur.execute(
                                "SELECT CONNECTIONPROPERTY('encrypt_option') AS encrypt_option, "
                                "CONNECTIONPROPERTY('net_transport') AS net_transport"
                            )
                            row_props = cur.fetchall()[0]
                            enc_opt = str(row_props[0])
                            net_transport = str(row_props[1])
                            cur.close()
                        finally:
                            conn.close()
                    min_not_after = datetime.now(timezone.utc) + timedelta(days=365 * min_cert_years)
                    cert_lifetime_ok = bool(not_after is not None and not_after >= min_not_after)
                    s5_a = {
                        "tls_version": tls_ver,
                        "encrypt_option": enc_opt,
                        "net_transport": net_transport,
                        "cert_not_after_utc": not_after.isoformat() if not_after else None,
                        "cert_lifetime_ok": cert_lifetime_ok,
                        "cleartext_login7_count": fwd.cleartext_login7_count,
                        "client_bytes_after_handshake": fwd.client_bytes_after_handshake,
                        "passed": (
                            enc_opt.upper() == "TRUE"
                            and net_transport.upper() == "TCP"
                            and str(tls_ver or "").startswith("TLSv1.")
                            and cert_lifetime_ok
                            and fwd.cleartext_login7_count == 0
                            and fwd.client_bytes_after_handshake > 0
                        ),
                    }

                # S5.b: Negatives (MSG-TDS-05 wrong hostname, MSG-TDS-06 / OpenSSL.SSL.Error wrong CA, ForwarderConfigError)
                wrong_host = f"wrong-{expected_hostname}"
                wrong_host_rejected = False
                wrong_host_msg_id = None
                with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd_wh:
                    guard.allow_loopback_port(fwd_wh.listen_port)
                    with guard.socket_guard.intercept_sockets():
                        try:
                            connect_tds_tls(
                                forwarder_host=fwd_wh.listen_host,
                                forwarder_port=fwd_wh.listen_port,
                                server_hostname=wrong_host,
                                cafile=ca_path,
                                user=username,
                                password=password,
                                database=database,
                                config_service=svc,
                                egress_guard=guard,
                            )
                        except pytds.tds_base.Error as exc:
                            if "MSG-TDS-05" in str(exc):
                                wrong_host_rejected = True
                                wrong_host_msg_id = "MSG-TDS-05"
                    wh_counters = (fwd_wh.cleartext_login7_count, fwd_wh.client_bytes_after_handshake)

                untrusted_dir = tmp_dir / "untrusted"
                untrusted_dir.mkdir(parents=True, exist_ok=True)
                other_ca, _, _ = _generate_ephemeral_ca_and_server_cert(untrusted_dir, expected_hostname)
                untrusted_ca_rejected = False
                untrusted_ca_detail = None
                with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd_ca:
                    guard.allow_loopback_port(fwd_ca.listen_port)
                    with guard.socket_guard.intercept_sockets():
                        try:
                            connect_tds_tls(
                                forwarder_host=fwd_ca.listen_host,
                                forwarder_port=fwd_ca.listen_port,
                                server_hostname=expected_hostname,
                                cafile=other_ca,
                                user=username,
                                password=password,
                                database=database,
                                config_service=svc,
                                egress_guard=guard,
                            )
                        except pytds.tds_base.Error as exc:
                            if "MSG-TDS-06" in str(exc):
                                untrusted_ca_rejected = True
                                untrusted_ca_detail = "MSG-TDS-06"
                        except OpenSSL.SSL.Error as exc:
                            untrusted_ca_rejected = True
                            untrusted_ca_detail = type(exc).__name__
                    ca_counters = (fwd_ca.cleartext_login7_count, fwd_ca.client_bytes_after_handshake)

                missing_ca_rejected = False
                with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd_mc:
                    try:
                        connect_tds_tls(
                            forwarder_host=fwd_mc.listen_host,
                            forwarder_port=fwd_mc.listen_port,
                            server_hostname=expected_hostname,
                            cafile=tmp_dir / "missing_ca.pem",
                            user=username,
                            password=password,
                            database=database,
                            config_service=svc,
                            egress_guard=guard,
                        )
                    except ForwarderConfigError:
                        missing_ca_rejected = True
                    mc_accepted = fwd_mc.accepted
                    mc_counters = (fwd_mc.cleartext_login7_count, fwd_mc.client_bytes_after_handshake)

                s5_b = {
                    "wrong_hostname_rejected": wrong_host_rejected and wh_counters == (0, 0),
                    "wrong_hostname_msg_id": wrong_host_msg_id,
                    "untrusted_ca_rejected": untrusted_ca_rejected and ca_counters == (0, 0),
                    "untrusted_ca_detail": untrusted_ca_detail,
                    "client_config_guard_no_socket_opened": missing_ca_rejected and mc_accepted == 0 and mc_counters == (0, 0),
                    "expected_refusal_count": sum(
                        1 for ok in (wrong_host_rejected, untrusted_ca_rejected, missing_ca_rejected) if ok
                    ),
                }
                s5_b["passed"] = bool(
                    s5_b["wrong_hostname_rejected"]
                    and s5_b["untrusted_ca_rejected"]
                    and s5_b["client_config_guard_no_socket_opened"]
                )

                # S5.c & S5.d & S5.e: ReadOnlySqlConnector.for_sql_server
                proof_tables = (*F1_ALLOWED_TABLES, slow_probe_table)
                connector = ReadOnlySqlConnector.for_sql_server(
                    host=host,
                    port=port,
                    database=database,
                    username=username,
                    password=password,
                    tls_cafile=ca_path,
                    expected_hostname=expected_hostname,
                    allowed_tables=proof_tables,
                    config_service=svc,
                    audit_store=audit_store,
                    egress_guard=guard,
                )
                with guard.socket_guard.intercept_sockets():
                    status = connector.test_connection()
                    s5_c = {
                        "ok": status.ok,
                        "read_only_enforced": status.read_only_enforced,
                        "principal_checked": status.principal_checked,
                        "passed": bool(status.ok and status.read_only_enforced and status.principal_checked),
                    }

                    actual_counts: dict[str, int] = {}
                    for tbl in F1_ALLOWED_TABLES:
                        rows = connector.execute_query(f'SELECT COUNT(*) AS cnt FROM "{tbl}"')
                        actual_counts[tbl] = int(rows[0]["cnt"])
                    s5_d = {
                        "expected_counts": expected_counts,
                        "actual_counts": actual_counts,
                        "passed": actual_counts == expected_counts,
                    }

                    guard_blocked_write = False
                    try:
                        connector.execute_query(f'INSERT INTO "{probe_table}" (id) VALUES (1)')
                    except SqlSafetyError:
                        guard_blocked_write = True

                    server_blocked_write = False
                    server_error_number: int | None = None
                    probe_count_after = -1
                    with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd_w:
                        guard.allow_loopback_port(fwd_w.listen_port)
                        raw_conn = connect_tds_tls(
                            forwarder_host=fwd_w.listen_host,
                            forwarder_port=fwd_w.listen_port,
                            server_hostname=expected_hostname,
                            cafile=ca_path,
                            user=username,
                            password=password,
                            database=database,
                            config_service=svc,
                            egress_guard=guard,
                        )
                        try:
                            cur = raw_conn.cursor()
                            try:
                                cur.execute(f"BEGIN TRAN; INSERT INTO {probe_table} (id) VALUES (1);")
                            except pytds.tds_base.Error as exc:
                                server_error_number = getattr(exc, "msg_no", getattr(exc, "number", None))
                                if server_error_number == 229 or "229" in str(exc):
                                    server_blocked_write = True
                                    server_error_number = 229
                            finally:
                                try:
                                    cur.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
                                except Exception:
                                    pass
                            cur.execute(f"SELECT COUNT(*) FROM {probe_table}")
                            probe_count_after = int(cur.fetchall()[0][0])
                            cur.close()
                        finally:
                            raw_conn.close()

                    s5_e = {
                        "sql_guard_blocked": guard_blocked_write,
                        "server_blocked": server_blocked_write,
                        "server_error_number": server_error_number,
                        "probe_count_after": probe_count_after,
                        "passed": guard_blocked_write and server_blocked_write and server_error_number == 229 and probe_count_after == 0,
                    }

                    # S5.f: Halt during live slow cross-join SELECT over ro_slow_probe
                    halt_discarded = False
                    slow_sql = _build_slow_query(slow_probe_table)

                    def _trigger_halt() -> None:
                        time.sleep(halt_delay_sec)
                        guard.halt(reason="s5_f_live_sql_halt_test")

                    t = threading.Thread(target=_trigger_halt, daemon=True)
                    t.start()
                    try:
                        connector.execute_query(slow_sql)
                    except EgressBlockedError:
                        halt_discarded = True
                    t.join(timeout=halt_delay_sec + 2.0)

                    max_poll = (measured_query_s if measured_query_s is not None else 25.0) + poll_pad_sec
                    dm_cleared, cleared_after_s = _poll_dm_exec_requests_clear(username, max_poll)
                    halt_cancelled_early = (
                        measured_query_s is not None
                        and dm_cleared
                        and cleared_after_s <= (measured_query_s - 5.0)
                    )

                    audit_events = _read_audit_events(audit_db)
                    discarded_rows = [e for e in audit_events if e.get("kind") == "result_discarded_on_halt"]
                    s5_f = {
                        "slow_query_kind": "ro_slow_probe_cross_join",
                        "measured_query_s": measured_query_s,
                        "request_cleared_after_s": cleared_after_s,
                        "dm_exec_requests_cleared": dm_cleared,
                        "server_request_disposition": (
                            "halt_cancelled_server_request" if halt_cancelled_early else "server_request_ran_to_natural_end"
                        ),
                        "rows_discarded_on_halt": halt_discarded,
                        "compensating_audit_rows": len(discarded_rows),
                        "audit_chain_valid": audit_store.verify_chain(),
                        "passed": (
                            halt_discarded
                            and len(discarded_rows) >= 1
                            and dm_cleared
                            and audit_store.verify_chain()
                        ),
                    }

            listener = _collect_listener_evidence(host, port)
            s5_h = _check_s5_h_untouched(state_path)
            non_allowlisted = _count_non_allowlisted_sockets(audit_db)
            payload: dict[str, Any] = {
                "status": "FAIL",
                "evidence_scope": _EVIDENCE_SCOPE,
                "carried_item": _CARRIED_ITEM,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "non_allowlisted_sockets": non_allowlisted,
                "s5_a_tls": s5_a,
                "s5_b_negatives": s5_b,
                "s5_c_least_privilege": s5_c,
                "s5_d_row_counts": s5_d,
                "s5_e_write_blocked": s5_e,
                "s5_f_halt": s5_f,
                "s5_h_untouched": s5_h,
                "listener": listener,
            }
            leak_count = _count_secret_leaks(
                password,
                captured_output=buf_out.getvalue() + buf_err.getvalue(),
                captured_logs=log_buf.getvalue(),
                audit_db_path=audit_db,
                payload=payload,
            )
            payload["s5_g_leak_and_audit"] = {
                "password_leak_count": leak_count,
                "audit_event_count": len(_read_audit_events(audit_db)),
                "audit_chain_valid": audit_store.verify_chain(),
                "passed": leak_count == 0 and audit_store.verify_chain(),
            }
            payload["status"] = compute_proof_status(payload)
            _write_json(out_path, payload)
            return payload
    finally:
        root_logger.removeHandler(log_handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="WO-G1-SQL live read-only SQL Server proof.")
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT_PATH)
    parser.add_argument("--measured-query-s", type=float, default=None)
    args = parser.parse_args()
    result = run_proof(out_path=args.out, measured_query_s=args.measured_query_s)
    print(json.dumps({"status": result["status"], "evidence_scope": result.get("evidence_scope")}))
    return 0 if result["status"] in ("PASS", "LIVE_SQL_NOT_CONFIGURED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
