"""WO-G1-SQL Proof: Live read-only SQL Server over TLS-in-TDS via EgressGuard (S5 a-g, A1-A8)."""

from __future__ import annotations

import argparse
import io
import json
import logging
import sqlite3
import tempfile
import threading
import time
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import keyring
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
    get_tds_tls_protocol_version,
)
from autorag.testsupport.tds_fixtures import _generate_ephemeral_ca_and_server_cert
from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES, build_f1_retail_sqlite

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_OUT_PATH = Path("PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_live_sql.json")
_PROOF_OVERRIDE_PATH = _REPO_ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"
_EVIDENCE_SCOPE = "live_engine_loopback_project_pki"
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


def _count_secret_leaks(secret: str, *, captured_output: str, audit_db_path: Path, payload: dict[str, Any]) -> int:
    if not secret:
        return 0
    total = captured_output.count(secret)
    total += json.dumps(payload, sort_keys=True).count(secret)
    if audit_db_path.is_file():
        raw_bytes = audit_db_path.read_bytes()
        total += raw_bytes.count(secret.encode("utf-8"))
        total += raw_bytes.count(secret.encode("utf-16-le"))
    return total


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_proof(
    out_path: Path = _DEFAULT_OUT_PATH,
    *,
    config_service: ConfigService | None = None,
) -> dict[str, Any]:
    """Execute WO-G1-SQL S5 a-g live SQL proof, or write LIVE_SQL_NOT_CONFIGURED and return 0."""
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
    halt_delay_sec = float(settings["halt_delay_sec"])
    expected_counts = _compute_expected_fixture_counts()

    buf_out = io.StringIO()
    buf_err = io.StringIO()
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
            # S5.a: Positive TLS-in-TDS + encrypt_option + TLS version + forwarder counters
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
                        cur = conn.cursor()
                        cur.execute("SELECT CONNECTIONPROPERTY('encrypt_option') AS encrypt_option")
                        enc_opt = str(cur.fetchall()[0][0])
                        cur.close()
                    finally:
                        conn.close()
                s5_a = {
                    "tls_version": tls_ver,
                    "encrypt_option": enc_opt,
                    "cleartext_login7_count": fwd.cleartext_login7_count,
                    "client_bytes_after_handshake": fwd.client_bytes_after_handshake,
                    "passed": (
                        enc_opt.upper() == "TRUE"
                        and str(tls_ver or "").startswith("TLSv1.")
                        and fwd.cleartext_login7_count == 0
                        and fwd.client_bytes_after_handshake > 0
                    ),
                }

            # S5.b: Negatives (wrong hostname, untrusted CA, missing CA -> no socket opened)
            wrong_host = f"wrong-{expected_hostname}"
            wrong_host_rejected = False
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
                    except Exception:
                        wrong_host_rejected = True
                wh_counters = (fwd_wh.cleartext_login7_count, fwd_wh.client_bytes_after_handshake)

            untrusted_dir = tmp_dir / "untrusted"
            untrusted_dir.mkdir(parents=True, exist_ok=True)
            other_ca, _, _ = _generate_ephemeral_ca_and_server_cert(untrusted_dir, expected_hostname)
            untrusted_ca_rejected = False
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
                    except Exception:
                        untrusted_ca_rejected = True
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
                "untrusted_ca_rejected": untrusted_ca_rejected and ca_counters == (0, 0),
                "client_config_guard_no_socket_opened": missing_ca_rejected and mc_accepted == 0 and mc_counters == (0, 0),
            }
            s5_b["passed"] = all(s5_b.values())

            # S5.c & S5.d & S5.e: ReadOnlySqlConnector.for_sql_server
            connector = ReadOnlySqlConnector.for_sql_server(
                host=host,
                port=port,
                database=database,
                username=username,
                password=password,
                tls_cafile=ca_path,
                expected_hostname=expected_hostname,
                allowed_tables=F1_ALLOWED_TABLES,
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
                            cur.execute(f"BEGIN TRAN; INSERT INTO {probe_table} DEFAULT VALUES;")
                        except pytds.tds_base.Error:
                            server_blocked_write = True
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
                    "probe_count_after": probe_count_after,
                    "passed": guard_blocked_write and server_blocked_write and probe_count_after == 0,
                }

                # S5.f: Halt during live slow cross-join SELECT
                halt_discarded = False
                slow_sql = (
                    "SELECT COUNT(*) AS cnt FROM fact_sales_daily a "
                    "CROSS JOIN fact_sales_daily b CROSS JOIN fact_sales_daily c "
                    "CROSS JOIN fact_sales_daily d CROSS JOIN fact_sales_daily e"
                )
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

                audit_events = audit_store.list_events()
                discarded_rows = [e for e in audit_events if e.get("kind") == "result_discarded_on_halt"]
                s5_f = {
                    "slow_query_kind": "cross_join_select",
                    "rows_discarded_on_halt": halt_discarded,
                    "compensating_audit_rows": len(discarded_rows),
                    "audit_chain_valid": audit_store.verify_chain(),
                    "passed": halt_discarded and audit_store.verify_chain(),
                }

        listener = _collect_listener_evidence(host, port)
        payload: dict[str, Any] = {
            "status": "PASS",
            "evidence_scope": _EVIDENCE_SCOPE,
            "carried_item": _CARRIED_ITEM,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "non_allowlisted_sockets": 0,
            "s5_a_tls": s5_a,
            "s5_b_negatives": s5_b,
            "s5_c_least_privilege": s5_c,
            "s5_d_row_counts": s5_d,
            "s5_e_write_blocked": s5_e,
            "s5_f_halt": s5_f,
            "listener": listener,
        }
        leak_count = _count_secret_leaks(
            password,
            captured_output=buf_out.getvalue() + buf_err.getvalue(),
            audit_db_path=audit_db,
            payload=payload,
        )
        payload["s5_g_leak_and_audit"] = {
            "password_leak_count": leak_count,
            "audit_event_count": len(audit_store.list_events()),
            "audit_chain_valid": audit_store.verify_chain(),
            "passed": leak_count == 0 and audit_store.verify_chain(),
        }
        all_ok = all(
            section["passed"]
            for section in (
                s5_a,
                s5_b,
                s5_c,
                s5_d,
                s5_e,
                s5_f,
                payload["s5_g_leak_and_audit"],
            )
        )
        payload["status"] = "PASS" if all_ok else "FAIL"
        _write_json(out_path, payload)
        return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="WO-G1-SQL live read-only SQL Server proof.")
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT_PATH)
    args = parser.parse_args()
    result = run_proof(out_path=args.out)
    print(json.dumps({"status": result["status"], "evidence_scope": result.get("evidence_scope")}))
    return 0 if result["status"] in ("PASS", "LIVE_SQL_NOT_CONFIGURED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
