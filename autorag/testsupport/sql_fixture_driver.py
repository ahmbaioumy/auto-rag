"""Non-elevated Python driver for WO-G1-SQL D5/E5/E6/G7 fixture DB & 14-DB snapshot."""

from __future__ import annotations

import json
import secrets
import sqlite3
import string
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

import keyring

from autorag.tests.fixtures.f1_retail import build_f1_retail_sqlite

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DB_SCRIPT = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_db.ps1"

_UPPER = string.ascii_uppercase
_LOWER = string.ascii_lowercase
_DIGITS = string.digits
_SYMBOLS = "!@#$%^&*()-_=+[]"
_ALL_PW_CHARS = _UPPER + _LOWER + _DIGITS + _SYMBOLS


def generate_strong_password(length: int = 36) -> str:
    """Generate a random password >= 32 chars and <= 128 chars with >= 3 of 4 character classes."""
    if not (32 <= length <= 128):
        raise ValueError("Password length must be between 32 and 128.")
    while True:
        pw = "".join(secrets.choice(_ALL_PW_CHARS) for _ in range(length))
        classes = sum(
            [
                any(c in _UPPER for c in pw),
                any(c in _LOWER for c in pw),
                any(c in _DIGITS for c in pw),
                any(c in _SYMBOLS for c in pw),
            ]
        )
        if classes >= 3:
            return pw


def generate_and_store_ro_password(keyring_service: str, username: str) -> str:
    """Generate a strong password and store it in OS keyring (fail closed if keyring fails)."""
    pw = generate_strong_password(36)
    keyring.set_password(keyring_service, username, pw)
    stored = keyring.get_password(keyring_service, username)
    if stored != pw:
        raise RuntimeError("Keyring verification failed after set_password; no fallback.")
    return pw


def build_f1_rows_payload() -> dict[str, list[dict[str, Any]]]:
    """Extract F1 retail rows from f1_retail.py for JSON stdin transfer to sql_test_fixture_db.ps1."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = build_f1_retail_sqlite(Path(tmp) / "f1.sqlite")
        with closing(sqlite3.connect(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            dim_store = [dict(r) for r in conn.execute("SELECT store_id, store_name, region FROM dim_store ORDER BY store_id")]
            dim_date = [dict(r) for r in conn.execute("SELECT date_id, cal_date, month_id FROM dim_date ORDER BY date_id")]
            fact_sales = [
                dict(r)
                for r in conn.execute(
                    "SELECT store_id, date_id, revenue, gross_margin, units, avg_price, "
                    "opening_inventory, receipts, sales_qty, closing_inventory "
                    "FROM fact_sales_daily ORDER BY store_id, date_id"
                )
            ]
            arabic_sales = [
                {"store_id": r["معرف_المتجر"], "al_iyradat": r["al_iyradat"], "al_mintaqa": r["al_mintaqa"]}
                for r in conn.execute('SELECT "معرف_المتجر", "al_iyradat", "al_mintaqa" FROM "مبيعات_يومية"')
            ]
            translit_sales = [
                dict(r)
                for r in conn.execute("SELECT muarrif_al_matjar, al_iyradat FROM al_mabi_at_yawmiyya ORDER BY muarrif_al_matjar")
            ]
    return {
        "dim_store": dim_store,
        "dim_date": dim_date,
        "fact_sales_daily": fact_sales,
        "arabic_sales": arabic_sales,
        "al_mabi_at_yawmiyya": translit_sales,
    }


def run_fixture_db_setup(
    *,
    keyring_service: str = "autorag-sql",
    username: str = "autorag_ro",
    slow_probe_rows: int = 400,
) -> dict[str, Any]:
    """Non-elevated setup: generate password -> keyring -> pipe JSON to sql_test_fixture_db.ps1."""
    pw = generate_and_store_ro_password(keyring_service, username)
    payload = {
        "op": "setup",
        "password": pw,
        "rows": build_f1_rows_payload(),
        "slow_probe_rows": int(slow_probe_rows),
    }
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_DB_SCRIPT)],
        input=json.dumps(payload, ensure_ascii=True),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_fixture_db_teardown(
    *,
    keyring_service: str = "autorag-sql",
    username: str = "autorag_ro",
) -> dict[str, Any]:
    """Non-elevated teardown: drop DB + login via sql_test_fixture_db.ps1, then remove keyring entry."""
    payload = {"op": "teardown"}
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_DB_SCRIPT)],
        input=json.dumps(payload, ensure_ascii=True),
        text=True,
        capture_output=True,
        check=True,
    )
    try:
        keyring.delete_password(keyring_service, username)
    except Exception:
        pass
    return json.loads(proc.stdout.strip().splitlines()[-1])


def capture_db_snapshot(*, exclude_test_db: bool = True) -> list[dict[str, Any]]:
    """Read-only lpc: Windows-auth snapshot of user databases (names, states, recovery models, file sizes)."""
    where_extra = "AND d.name <> N'AutoRAG_G1_Test'" if exclude_test_db else ""
    sql = (
        "SET NOCOUNT ON; "
        "SELECT d.name, d.state_desc, d.recovery_model_desc, "
        "CAST(ISNULL(SUM(CAST(mf.size AS BIGINT)) * 8, 0) AS BIGINT) AS size_kb "
        "FROM sys.databases d "
        "LEFT JOIN sys.master_files mf ON d.database_id = mf.database_id "
        f"WHERE d.database_id > 4 {where_extra} "
        "GROUP BY d.name, d.state_desc, d.recovery_model_desc "
        "ORDER BY d.name;"
    )
    proc = subprocess.run(
        ["sqlcmd", "-E", "-S", r"lpc:.\SQLEXPRESS", "-b", "-h", "-1", "-W", "-s", "|", "-Q", sql],
        text=True,
        capture_output=True,
        check=True,
    )
    rows: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        if "|" not in line:
            continue
        name, state_desc, recovery_model_desc, size_kb = [part.strip() for part in line.split("|", 3)]
        rows.append(
            {
                "name": name,
                "state_desc": state_desc,
                "recovery_model_desc": recovery_model_desc,
                "size_kb": int(size_kb),
            }
        )
    return rows
