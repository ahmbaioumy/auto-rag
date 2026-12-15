"""Non-elevated Python driver for WO-G1-SQL D5/E5/E6/G7 fixture DB & 14-DB snapshot."""

from __future__ import annotations

import base64
import json
import secrets
import sqlite3
import string
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import keyring

from autorag.tests.fixtures.f1_retail import build_f1_retail_sqlite
from autorag.testsupport.native_tools import powershell_env, powershell_path, sqlcmd_path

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
        [powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_DB_SCRIPT)],
        input=json.dumps(payload, ensure_ascii=True),
        env=powershell_env(),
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
        [powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_DB_SCRIPT)],
        input=json.dumps(payload, ensure_ascii=True),
        env=powershell_env(),
        text=True,
        capture_output=True,
        check=True,
    )
    try:
        keyring.delete_password(keyring_service, username)
    except Exception:
        pass
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _query_db_snapshot_once(*, exclude_test_db: bool = True) -> list[dict[str, Any]]:
    """Run one read-only lpc: SELECT against sys.databases and sys.master_files (per-file sizes)."""
    where_extra = "AND d.name <> N'AutoRAG_G1_Test'" if exclude_test_db else ""
    sql = (
        "SET NOCOUNT ON; "
        "SELECT d.name, d.state_desc, d.recovery_model_desc, "
        "ISNULL(mf.file_id, 0), ISNULL(mf.name, N''), ISNULL(mf.type_desc, N''), "
        "CAST(ISNULL(mf.size, 0) AS BIGINT) * 8 "
        "FROM sys.databases d "
        "LEFT JOIN sys.master_files mf ON d.database_id = mf.database_id "
        f"WHERE d.database_id > 4 {where_extra} "
        "ORDER BY d.name, mf.file_id;"
    )
    proc = subprocess.run(
        [sqlcmd_path(), "-E", "-S", r"lpc:.\SQLEXPRESS", "-b", "-h", "-1", "-W", "-s", "|", "-Q", sql],
        text=True,
        capture_output=True,
        check=True,
    )
    by_db: dict[str, dict[str, Any]] = {}
    for line in proc.stdout.splitlines():
        if "|" not in line:
            continue
        parts = [part.strip() for part in line.split("|", 6)]
        if len(parts) < 7:
            continue
        db_name, state_desc, recovery_model_desc, file_id_s, file_name, type_desc, file_kb_s = parts
        file_kb = int(file_kb_s)
        entry = by_db.get(db_name)
        if entry is None:
            entry = {
                "name": db_name,
                "state_desc": state_desc,
                "recovery_model_desc": recovery_model_desc,
                "size_kb": 0,
                "files": [],
            }
            by_db[db_name] = entry
        entry["size_kb"] += file_kb
        entry["files"].append(
            {
                "file_id": int(file_id_s),
                "name": file_name,
                "type_desc": type_desc,
                "size_kb": file_kb,
            }
        )
    return [by_db[k] for k in sorted(by_db)]


def capture_db_snapshot(
    *,
    exclude_test_db: bool = True,
    wait_online_sec: float = 300.0,
    poll_interval_sec: float = 2.0,
) -> list[dict[str, Any]]:
    """Read-only lpc: snapshot of user DBs (names, states, recovery models, per-file sizes), waiting up to wait_online_sec for ONLINE."""
    deadline = time.monotonic() + max(0.0, float(wait_online_sec))
    last_rows: list[dict[str, Any]] = []
    while True:
        try:
            last_rows = _query_db_snapshot_once(exclude_test_db=exclude_test_db)
            if last_rows and all(d.get("state_desc") == "ONLINE" for d in last_rows):
                return last_rows
        except subprocess.CalledProcessError:
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            return last_rows
        time.sleep(max(0.1, float(poll_interval_sec)))


_WINREG_KIND_MAP = {
    1: "String",
    2: "ExpandString",
    3: "Binary",
    4: "DWord",
    7: "MultiString",
    11: "QWord",
}

_BASE_SQL_KEY = r"SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQLServer"
_NETLIB_SUBKEY = rf"{_BASE_SQL_KEY}\SuperSocketNetLib"
_TCP_SUBKEY = rf"{_NETLIB_SUBKEY}\Tcp"
_NP_SUBKEY = rf"{_NETLIB_SUBKEY}\Np"


def _encode_winreg_value(val: Any, kind: str) -> Any:
    if kind == "DWord":
        return int(val)
    if kind == "QWord":
        return int(val)
    if kind in ("String", "ExpandString"):
        return "" if val is None else str(val)
    if kind == "MultiString":
        return [] if val is None else [str(x) for x in val]
    if kind == "Binary":
        return "" if val is None else base64.b64encode(bytes(val)).decode("ascii")
    return val


def read_sql_registry_snapshots() -> list[dict[str, Any]]:
    """Non-elevated read-only HKLM snapshot matching sql_test_fixture_admin.ps1's schema."""
    import winreg

    access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY

    def _read_key(subkey: str, only_names: tuple[str, ...] = ()) -> dict[str, Any] | None:
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, access)
        except OSError:
            return None
        values: dict[str, dict[str, Any]] = {}
        try:
            idx = 0
            while True:
                try:
                    name, val, reg_type = winreg.EnumValue(key, idx)
                except OSError:
                    break
                idx += 1
                if only_names and name not in only_names:
                    continue
                kind = _WINREG_KIND_MAP.get(reg_type, str(reg_type))
                safe_key = "__DEFAULT__" if name == "" else name
                values[safe_key] = {"kind": kind, "value": _encode_winreg_value(val, kind)}
        finally:
            winreg.CloseKey(key)
        return {"subkey": subkey, "only_names": list(only_names), "values": values}

    snapshots: list[dict[str, Any]] = []
    for subkey, only_names in (
        (_BASE_SQL_KEY, ("LoginMode",)),
        (_NETLIB_SUBKEY, ()),
        (_TCP_SUBKEY, ()),
        (_NP_SUBKEY, ()),
    ):
        snap = _read_key(subkey, only_names)
        if snap is not None:
            snapshots.append(snap)

    try:
        tcp_key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _TCP_SUBKEY, 0, access)
        sub_names: list[str] = []
        try:
            idx = 0
            while True:
                try:
                    sub_names.append(winreg.EnumKey(tcp_key, idx))
                except OSError:
                    break
                idx += 1
        finally:
            winreg.CloseKey(tcp_key)
        for sub in sorted(sub_names):
            snap = _read_key(rf"{_TCP_SUBKEY}\{sub}")
            if snap is not None:
                snapshots.append(snap)
    except OSError:
        pass
    return snapshots
