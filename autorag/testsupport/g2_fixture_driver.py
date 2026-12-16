"""WO-G2-DISC S1: Python glue for the SQL Server discovery fixture (non-elevated).

Pattern of sql_fixture_driver.py. No secret is created, read from the repo, or printed here: the fixture
script maps the EXISTING read-only login; the verification reads that login's secret from the OS keyring
(only when the live check is run) and never logs it.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from autorag.tests.fixtures.g2_discovery import G2_DB_NAME, sqlserver_rows_payload
from autorag.testsupport.native_tools import powershell_env, powershell_path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DB_SCRIPT = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_g2_fixture_db.ps1"
_CA_PEM = _REPO_ROOT / "autorag_staging" / "sql_test_pki" / "ca.pem"


def _run_ps1(payload: dict[str, Any]) -> dict[str, Any]:
    proc = subprocess.run(
        [powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_DB_SCRIPT)],
        input=json.dumps(payload, ensure_ascii=True),
        env=powershell_env(),
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_g2_setup() -> dict[str, Any]:
    """Create (or recreate) ONLY the dummy fixture store and load its rows, as the caller's normal Windows login."""
    return _run_ps1({"op": "setup", "rows": sqlserver_rows_payload()})


def run_g2_teardown() -> dict[str, Any]:
    """Drop ONLY the dummy fixture store."""
    return _run_ps1({"op": "teardown"})


def run_g2_snapshot(db_name: str) -> dict[str, Any]:
    """Read-only snapshot (row count + checksum per table, list of stores) of one store."""
    return _run_ps1({"op": "snapshot", "db": db_name})


def run_g2_snapshot_all() -> dict[str, Any]:
    """Read-only snapshot of EVERY store on the instance except tempdb (user tables: row count + checksum).

    A store or table that cannot be read is listed with its reason. Names come back as ASCII-escaped JSON, so
    non-ASCII names (Arabic) are decoded exactly.
    """
    return _run_ps1({"op": "snapshot_all"})


def compare_g2_all_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare two all-store snapshots: store list, readability and reason, and every table (keyed by object id)."""
    bs = {s["name"]: s for s in before["stores"]}
    as_ = {s["name"]: s for s in after["stores"]}
    diffs: list[dict[str, Any]] = []
    for name in sorted(set(bs) | set(as_)):
        b, a = bs.get(name), as_.get(name)
        if b is None or a is None:
            diffs.append({"database": name, "change": "store_added_or_removed"})
            continue
        if (b["readable"], b["state"], b["reason"]) != (a["readable"], a["state"], a["reason"]):
            diffs.append({"database": name, "change": "readability_changed", "before": [b["readable"], b["reason"]], "after": [a["readable"], a["reason"]]})
        bt = {(t["schema"], t["name"], t["object_id"]): (t["rows"], t["checksum"], t["readable"]) for t in b["tables"]}
        at = {(t["schema"], t["name"], t["object_id"]): (t["rows"], t["checksum"], t["readable"]) for t in a["tables"]}
        for key in sorted(set(bt) | set(at), key=str):
            if bt.get(key) != at.get(key):
                diffs.append({"database": name, "table": f"{key[0]}.{key[1]}", "before": bt.get(key), "after": at.get(key)})
    bdb, adb = set(before["databases"]), set(after["databases"])
    return {
        "unchanged": not diffs and bdb == adb,
        "diffs": diffs,
        "new_databases": sorted(adb - bdb),
        "removed_databases": sorted(bdb - adb),
        "databases_snapshotted": len(bs),
        "tables_snapshotted": sum(len(s["tables"]) for s in before["stores"]),
        "unreadable": unreadable_report(before),
    }


def unreadable_report(snap: dict[str, Any]) -> list[dict[str, Any]]:
    """Every store or table that could not be read, with the reason (never skipped silently)."""
    out: list[dict[str, Any]] = []
    for s in snap["stores"]:
        if not s["readable"]:
            out.append({"database": s["name"], "scope": "database", "reason": s["reason"]})
        for t in s["tables"]:
            if not t["readable"]:
                out.append({"database": s["name"], "scope": f"{t['schema']}.{t['name']}", "reason": t["reason"]})
    return out


def compare_g2_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare two snapshots of the same store; report table changes and stores added/removed on the instance."""
    b = {(t["schema"], t["name"]): (t["rows"], t["checksum"]) for t in before["tables"]}
    a = {(t["schema"], t["name"]): (t["rows"], t["checksum"]) for t in after["tables"]}
    diffs = []
    for key in sorted(set(b) | set(a)):
        if b.get(key) != a.get(key):
            diffs.append({"table": f"{key[0]}.{key[1]}", "before": b.get(key), "after": a.get(key)})
    bdb, adb = set(before["databases"]), set(after["databases"])
    return {
        "tables_unchanged": not diffs,
        "table_diffs": diffs,
        "new_databases": sorted(adb - bdb),
        "removed_databases": sorted(bdb - adb),
    }


def verify_ro_readonly(*, keyring_service: str = "autorag-sql", username: str = "autorag_ro") -> dict[str, Any]:
    """Live check as the read-only login over TLS (loopback TDS, as in G2-probe Part A). Never prints the secret."""
    import keyring
    import pytds

    secret = keyring.get_password(keyring_service, username)
    if not secret:
        raise RuntimeError("Read-only login secret not found in the OS keyring.")

    def connect():
        return pytds.connect(
            server="localhost",
            port=14330,
            database=G2_DB_NAME,
            user=username,
            password=secret,
            cafile=str(_CA_PEM),
            validate_host=True,
            autocommit=False,
            login_timeout=15,
            timeout=30,
        )

    def scalar(conn, sql: str):
        with conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()
            return row[0] if row else None

    def refused(sql: str) -> tuple[bool, str]:
        conn = connect()
        try:
            try:
                with conn.cursor() as cur:
                    cur.execute(sql)
                    try:
                        cur.fetchall()
                    except Exception:
                        pass
                conn.rollback()
                return False, "statement ran"
            except Exception as exc:  # permission errors surface as pytds errors
                try:
                    conn.rollback()
                except Exception:
                    pass
                return True, type(exc).__name__ + ":" + str(getattr(exc, "number", ""))
        finally:
            conn.close()

    result: dict[str, Any] = {"database": G2_DB_NAME, "login": username}
    conn = connect()
    try:
        result["select_count_ok"] = scalar(conn, "SELECT COUNT(*) FROM dbo.dim_item") == 40
        result["amount_column_readable"] = scalar(conn, "SELECT COUNT(amount) FROM dbo.fact_events") == 200
        result["tables_visible"] = scalar(conn, "SELECT COUNT(*) FROM sys.tables")
        result["views_visible"] = scalar(conn, "SELECT COUNT(*) FROM sys.views")
        result["procedures_visible"] = scalar(conn, "SELECT COUNT(*) FROM sys.procedures")
        result["foreign_keys_visible"] = scalar(conn, "SELECT COUNT(*) FROM sys.foreign_keys")
        result["fk_not_trusted"] = scalar(conn, "SELECT COUNT(*) FROM sys.foreign_keys WHERE is_not_trusted = 1")
        result["fk_disabled"] = scalar(conn, "SELECT COUNT(*) FROM sys.foreign_keys WHERE is_disabled = 1")
        result["comments_visible"] = scalar(conn, "SELECT COUNT(*) FROM sys.extended_properties WHERE class = 1 AND name = 'MS_Description'")
        result["view_definition_visible_in_dbo"] = (
            scalar(
                conn,
                "SELECT COUNT(*) FROM sys.sql_modules AS m INNER JOIN sys.objects AS o ON o.object_id = m.object_id "
                "INNER JOIN sys.schemas AS s ON s.schema_id = o.schema_id "
                "WHERE s.name = 'dbo' AND o.type = 'V' AND m.definition IS NOT NULL",
            )
            == 2
        )
        result["view_definition_hidden_in_ext"] = (
            scalar(
                conn,
                "SELECT COUNT(*) FROM sys.views AS v INNER JOIN sys.schemas AS s ON s.schema_id = v.schema_id "
                "LEFT JOIN sys.sql_modules AS m ON m.object_id = v.object_id "
                "WHERE s.name = 'ext' AND m.definition IS NULL",
            )
            == 1
        )
        result["view_definition_visible_in_dbo"] = bool(result["view_definition_visible_in_dbo"])
        result["procedure_definition_visible_in_dbo"] = (
            scalar(
                conn,
                "SELECT COUNT(*) FROM sys.sql_modules AS m INNER JOIN sys.objects AS o ON o.object_id = m.object_id "
                "INNER JOIN sys.schemas AS s ON s.schema_id = o.schema_id "
                "WHERE s.name = 'dbo' AND o.type = 'P' AND m.definition IS NOT NULL",
            )
            == 1
        )
    finally:
        conn.close()
    result["insert_refused"], result["insert_detail"] = refused("INSERT INTO dbo.ops_scratch (scratch_id, scratch_text, scratch_email) VALUES (9999, 'x', 'x@example.invalid')")
    result["update_refused"], result["update_detail"] = refused("UPDATE dbo.dim_item SET item_name = 'x' WHERE item_id = 1000")
    result["deny_column_refused"], result["deny_detail"] = refused("SELECT internal_flag FROM dbo.fact_events")
    return result
