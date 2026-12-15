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
from autorag.testsupport.native_tools import sqlcmd_path
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard, LoopbackForwarder
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_guard import SqlSafetyError
from autorag.engine.tds_tls import (
    ForwarderConfigError,
    connect_tds_tls,
    get_tds_tls_cipher,
    get_tds_tls_peer_not_after,
    get_tds_tls_protocol_version,
)
from autorag.testsupport.sql_fixture_driver import capture_db_snapshot, read_sql_registry_snapshots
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
        "before_snapshot_path",
        "db_online_wait_sec",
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


def _observe_connection(spid: int) -> dict[str, str | None]:
    """Read sys.dm_exec_connections for *spid* via the owner's Windows login (lpc:, no elevation).

    autorag_ro has no VIEW SERVER STATE (by design), so CONNECTIONPROPERTY('encrypt_option')
    is NULL on its own session; the server-side truth must come from a separate observer.
    """
    sql = (
        "SET NOCOUNT ON; "
        "SELECT CAST(encrypt_option AS nvarchar(10)) + N'|' + CAST(net_transport AS nvarchar(40)) "
        "+ N'|' + CAST(auth_scheme AS nvarchar(40)) "
        f"FROM sys.dm_exec_connections WHERE session_id = {int(spid)};"
    )
    proc = subprocess.run(
        [sqlcmd_path(), "-E", "-S", r"lpc:.\SQLEXPRESS", "-b", "-h", "-1", "-W", "-Q", sql],
        text=True,
        capture_output=True,
    )
    if proc.returncode == 0:
        for ln in proc.stdout.splitlines():
            parts = ln.strip().split("|")
            if len(parts) == 3:
                return {"encrypt_option": parts[0], "net_transport": parts[1], "auth_scheme": parts[2]}
    return {"encrypt_option": None, "net_transport": None, "auth_scheme": None}


def evaluate_s5a(
    *,
    observed: dict[str, str | None],
    client_tls_version: str | None,
    client_cipher: str | None,
    not_after: datetime | None,
    min_not_after: datetime,
    cleartext_login7_count: int,
    client_bytes_after_handshake: int,
    spid: int | None,
) -> dict[str, Any]:
    """Build the S5.a result: server-side (observer) and client-side (TLS object) must agree."""
    enc_opt = observed.get("encrypt_option")
    net_transport = observed.get("net_transport")
    cert_lifetime_ok = bool(not_after is not None and not_after >= min_not_after)
    return {
        "session_id": spid,
        "encrypt_option": enc_opt,
        "net_transport": net_transport,
        "auth_scheme": observed.get("auth_scheme"),
        "observer": "sys.dm_exec_connections via owner Windows login (lpc:)",
        "tls_version": client_tls_version,
        "tls_cipher": client_cipher,
        "cert_not_after_utc": not_after.isoformat() if not_after else None,
        "cert_lifetime_ok": cert_lifetime_ok,
        "cleartext_login7_count": cleartext_login7_count,
        "client_bytes_after_handshake": client_bytes_after_handshake,
        "passed": (
            str(enc_opt or "").upper() == "TRUE"
            and str(net_transport or "").upper() == "TCP"
            and str(client_tls_version or "").startswith("TLSv1.")
            and bool(client_cipher)
            and cert_lifetime_ok
            and cleartext_login7_count == 0
            and client_bytes_after_handshake > 0
        ),
    }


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
            [sqlcmd_path(), "-E", "-S", r"lpc:.\SQLEXPRESS", "-b", "-h", "-1", "-W", "-Q", sql],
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


def validate_slow_query_bounds(
    measured_query_s: float | None,
    *,
    min_sec: float,
    max_sec: float,
    query_timeout_sec: float,
) -> dict[str, Any]:
    """Enforce G3 bounds: slow_query_min_sec <= measured_query_s <= slow_query_max_sec < query_timeout_sec."""
    if measured_query_s is None:
        return {
            "valid": False,
            "measured_query_s": None,
            "min_sec": min_sec,
            "max_sec": max_sec,
            "query_timeout_sec": query_timeout_sec,
            "reason": "missing_measured_query_s",
        }
    val = float(measured_query_s)
    if not (max_sec < query_timeout_sec):
        return {
            "valid": False,
            "measured_query_s": val,
            "min_sec": min_sec,
            "max_sec": max_sec,
            "query_timeout_sec": query_timeout_sec,
            "reason": "max_sec_not_below_query_timeout",
        }
    if not (min_sec <= val <= max_sec):
        return {
            "valid": False,
            "measured_query_s": val,
            "min_sec": min_sec,
            "max_sec": max_sec,
            "query_timeout_sec": query_timeout_sec,
            "reason": "measured_query_s_out_of_bounds",
        }
    return {
        "valid": True,
        "measured_query_s": val,
        "min_sec": min_sec,
        "max_sec": max_sec,
        "query_timeout_sec": query_timeout_sec,
        "reason": "ok",
    }


def compare_db_snapshots(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare before/after user DB snapshots (names, state ONLINE, recovery model, per-file sizes)."""
    diffs: list[str] = []
    if not before:
        diffs.append("empty_before_snapshot")
    before_map = {str(d["name"]): d for d in before}
    after_map = {str(d["name"]): d for d in after}
    if set(before_map) != set(after_map):
        missing = sorted(set(before_map) - set(after_map))
        added = sorted(set(after_map) - set(before_map))
        if missing:
            diffs.append(f"missing_dbs:{missing}")
        if added:
            diffs.append(f"added_dbs:{added}")
    for name in sorted(set(before_map) & set(after_map)):
        b = before_map[name]
        a = after_map[name]
        if a.get("state_desc") != "ONLINE":
            diffs.append(f"db_not_online:{name}:{a.get('state_desc')}")
        if b.get("state_desc") != a.get("state_desc"):
            diffs.append(f"state_changed:{name}:{b.get('state_desc')}->{a.get('state_desc')}")
        if b.get("recovery_model_desc") != a.get("recovery_model_desc"):
            diffs.append(f"recovery_changed:{name}:{b.get('recovery_model_desc')}->{a.get('recovery_model_desc')}")
        if int(b.get("size_kb", -1)) != int(a.get("size_kb", -2)):
            diffs.append(f"total_size_changed:{name}:{b.get('size_kb')}->{a.get('size_kb')}")
        b_files = sorted(b.get("files", []), key=lambda f: (int(f.get("file_id", 0)), str(f.get("name", ""))))
        a_files = sorted(a.get("files", []), key=lambda f: (int(f.get("file_id", 0)), str(f.get("name", ""))))
        if b_files != a_files:
            diffs.append(f"files_changed:{name}")
    return {
        "expected_count": len(before),
        "actual_count": len(after),
        "diffs": diffs,
        "passed": len(before) > 0 and len(diffs) == 0,
    }


def compare_registry_diff(
    saved_snapshots: list[dict[str, Any]],
    current_snapshots: list[dict[str, Any]],
    *,
    loopback_ip_subkey: str,
    target_port: int,
    expected_thumbprint: str,
) -> dict[str, Any]:
    """Verify current HKLM registry differs from saved snapshot ONLY on intended D1 + Certificate keys."""
    saved_by_sub = {str(s["subkey"]).lower(): s for s in saved_snapshots}
    curr_by_sub = {str(s["subkey"]).lower(): s for s in current_snapshots}

    # Build intended target values map: (subkey_lower, val_name) -> (kind, value)
    intended: dict[tuple[str, str], tuple[str, Any]] = {}
    for sub_lower in saved_by_sub:
        if sub_lower.endswith(r"\supersocketnetlib"):
            intended[(sub_lower, "Certificate")] = ("String", expected_thumbprint.lower())
        elif sub_lower.endswith(r"\supersocketnetlib\tcp"):
            intended[(sub_lower, "Enabled")] = ("DWord", 1)
            intended[(sub_lower, "ListenOnAllIPs")] = ("DWord", 0)
        elif sub_lower.endswith(r"\supersocketnetlib\tcp\ipall"):
            intended[(sub_lower, "TcpPort")] = ("String", "")
            intended[(sub_lower, "TcpDynamicPorts")] = ("String", "")
        elif "\\supersocketnetlib\\tcp\\" in sub_lower:
            leaf = sub_lower.rsplit("\\", 1)[-1]
            if leaf == loopback_ip_subkey.lower():
                intended[(sub_lower, "Enabled")] = ("DWord", 1)
                intended[(sub_lower, "TcpPort")] = ("String", str(target_port))
                intended[(sub_lower, "TcpDynamicPorts")] = ("String", "")
            else:
                intended[(sub_lower, "Enabled")] = ("DWord", 0)

    unexpected_diffs: list[str] = []
    mismatched_intended: list[str] = []
    applied_diff_count = 0

    for sub_lower in sorted(set(saved_by_sub) | set(curr_by_sub)):
        if sub_lower not in saved_by_sub:
            unexpected_diffs.append(f"added_subkey:{sub_lower}")
            continue
        if sub_lower not in curr_by_sub:
            unexpected_diffs.append(f"missing_subkey:{sub_lower}")
            continue
        s_vals = saved_by_sub[sub_lower].get("values", {})
        c_vals = curr_by_sub[sub_lower].get("values", {})
        for vname in sorted(set(s_vals) | set(c_vals)):
            key_pair = (sub_lower, vname)
            s_entry = s_vals.get(vname)
            c_entry = c_vals.get(vname)
            if key_pair in intended:
                exp_kind, exp_val = intended[key_pair]
                if c_entry is None or c_entry.get("kind") != exp_kind or str(c_entry.get("value", "")).lower() != str(exp_val).lower():
                    mismatched_intended.append(f"{sub_lower}\\{vname}:got={c_entry}!={exp_kind}:{exp_val}")
                elif s_entry != c_entry:
                    applied_diff_count += 1
            else:
                if s_entry != c_entry:
                    unexpected_diffs.append(f"unexpected_change:{sub_lower}\\{vname}")

    for (sub_lower, vname), (exp_kind, exp_val) in sorted(intended.items()):
        c_entry = curr_by_sub.get(sub_lower, {}).get("values", {}).get(vname)
        if c_entry is None or c_entry.get("kind") != exp_kind or str(c_entry.get("value", "")).lower() != str(exp_val).lower():
            msg = f"{sub_lower}\\{vname}:got={c_entry}!={exp_kind}:{exp_val}"
            if msg not in mismatched_intended:
                mismatched_intended.append(msg)

    return {
        "unexpected_diffs": unexpected_diffs,
        "mismatched_intended": mismatched_intended,
        "applied_diff_count": applied_diff_count,
        "passed": len(saved_snapshots) > 0 and len(unexpected_diffs) == 0 and len(mismatched_intended) == 0,
    }


def _check_s5_h_untouched(
    state_path: Path,
    before_snapshot_path: Path,
    *,
    target_port: int,
    db_online_wait_sec: float,
) -> dict[str, Any]:
    """Verify S5.h: real before/after DB snapshot equality + HKLM registry diff limited to D1/Certificate."""
    try:
        state_data = json.loads(state_path.read_text(encoding="utf-8"))
        saved_reg = state_data.get("registry_snapshots", [])
        loopback_ip_subkey = str(state_data.get("loopback_ip_subkey", ""))
        imported_thumb = str(state_data.get("imported_thumbprint", ""))
        if not before_snapshot_path.is_file():
            return {
                "passed": False,
                "error": "missing_before_snapshot",
                "before_snapshot_path": str(before_snapshot_path),
            }
        before_db = json.loads(before_snapshot_path.read_text(encoding="utf-8"))
        after_db = capture_db_snapshot(exclude_test_db=True, wait_online_sec=db_online_wait_sec)
        db_cmp = compare_db_snapshots(before_db, after_db)

        current_reg = read_sql_registry_snapshots()
        reg_cmp = compare_registry_diff(
            saved_reg,
            current_reg,
            loopback_ip_subkey=loopback_ip_subkey,
            target_port=target_port,
            expected_thumbprint=imported_thumb,
        )
        return {
            "db_snapshot_comparison": db_cmp,
            "registry_diff": reg_cmp,
            "passed": bool(db_cmp["passed"] and reg_cmp["passed"]),
        }
    except Exception as exc:
        return {
            "passed": False,
            "error": type(exc).__name__,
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
    slow_query_min_sec = float(settings["slow_query_min_sec"])
    slow_query_max_sec = float(settings["slow_query_max_sec"])
    poll_pad_sec = float(settings["dm_exec_requests_poll_pad_sec"])
    min_cert_years = int(settings["min_cert_validity_years"])
    halt_delay_sec = float(settings["halt_delay_sec"])
    before_snapshot_path = _resolve_path(str(settings["before_snapshot_path"]))
    db_online_wait_sec = float(settings["db_online_wait_sec"])
    query_timeout_sec = float(cfg.get("sources.query_timeout_sec"))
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
                            tls_cipher = get_tds_tls_cipher(conn)
                            not_after = get_tds_tls_peer_not_after(conn)
                            cur = conn.cursor()
                            cur.execute("SELECT @@SPID")
                            spid = int(cur.fetchall()[0][0])
                            cur.close()
                            observed = _observe_connection(spid)  # while the session is open
                        finally:
                            conn.close()
                    min_not_after = datetime.now(timezone.utc) + timedelta(days=365 * min_cert_years)
                    s5_a = evaluate_s5a(
                        observed=observed,
                        client_tls_version=tls_ver,
                        client_cipher=tls_cipher,
                        not_after=not_after,
                        min_not_after=min_not_after,
                        cleartext_login7_count=fwd.cleartext_login7_count,
                        client_bytes_after_handshake=fwd.client_bytes_after_handshake,
                        spid=spid,
                    )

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
                                raw_no = getattr(exc, "msg_no", None)
                                if raw_no is None:
                                    raw_no = getattr(exc, "number", None)
                                server_error_number = int(raw_no) if raw_no is not None else None
                                server_blocked_write = server_error_number == 229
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

                    bounds_check = validate_slow_query_bounds(
                        measured_query_s,
                        min_sec=slow_query_min_sec,
                        max_sec=slow_query_max_sec,
                        query_timeout_sec=query_timeout_sec,
                    )
                    max_poll = (float(measured_query_s) if measured_query_s is not None else slow_query_max_sec) + poll_pad_sec
                    dm_cleared, cleared_after_s = _poll_dm_exec_requests_clear(username, max_poll)
                    halt_cancelled_early = (
                        bounds_check["valid"]
                        and measured_query_s is not None
                        and dm_cleared
                        and cleared_after_s <= (float(measured_query_s) - 5.0)
                    )

                    audit_events = _read_audit_events(audit_db)
                    discarded_rows = [e for e in audit_events if e.get("kind") == "result_discarded_on_halt"]
                    s5_f = {
                        "slow_query_kind": "ro_slow_probe_cross_join",
                        "measured_query_s": measured_query_s,
                        "bounds_check": bounds_check,
                        "request_cleared_after_s": cleared_after_s,
                        "dm_exec_requests_cleared": dm_cleared,
                        "server_request_disposition": (
                            "halt_cancelled_server_request" if halt_cancelled_early else "server_request_ran_to_natural_end"
                        ),
                        "rows_discarded_on_halt": halt_discarded,
                        "compensating_audit_rows": len(discarded_rows),
                        "audit_chain_valid": audit_store.verify_chain(),
                        "passed": (
                            bounds_check["valid"]
                            and halt_discarded
                            and len(discarded_rows) >= 1
                            and dm_cleared
                            and audit_store.verify_chain()
                        ),
                    }

            listener = _collect_listener_evidence(host, port)
            s5_h = _check_s5_h_untouched(
                state_path,
                before_snapshot_path,
                target_port=port,
                db_online_wait_sec=db_online_wait_sec,
            )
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
