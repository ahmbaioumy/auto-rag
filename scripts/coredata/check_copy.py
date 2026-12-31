"""GitHub runner only: the complete local copy of invented SQL Server databases, checked against the server.

    python scripts/coredata/check_copy.py 2000 out      (after scripts/sqlserver/setup.ps1)
    python scripts/coredata/check_copy.py 20000 out
    python scripts/coredata/check_copy.py large out     (200,000 calls a month, two months)
    python scripts/coredata/check_copy.py types out     (every type, computed column, no key, empty, view, 1,200 columns)

Copies go through discovery, the packages and the one writer, into ONE file. Compared: row counts, filled counts and
sums per column, the 30 known answers calculated ON THE COPY, snapshot allowed and not allowed, a broken connection,
rows changed during the copy. Printed: seconds, rows per second, file size, highest memory.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from decimal import Context, Decimal
from dataclasses import replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver")]

import sqlsrv  # noqa: E402

from autorag.engine import discovery  # noqa: E402
from autorag.engine.audit import AuditStore  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from autorag.engine.copy_writer import NOT_ONE_MOMENT, CopyBuilder, copy_from_connector, register_exact_sum  # noqa: E402
from autorag.engine.egress_guard import EgressGuard  # noqa: E402
from autorag.engine.knowledge_model import sha256_hex  # noqa: E402
from autorag.engine.source_package import Rights  # noqa: E402
from autorag.engine.source_registry import SourceRegistry  # noqa: E402
from autorag.engine.sql_connector import ReadOnlySqlConnector  # noqa: E402
from autorag.engine.sql_package_adapter import (  # noqa: E402
    catalogue_from_connector, copy_columns, copy_template, package_snapshot,
)
from scripts.coredata import expected, handsql, make_data, sqlserver_check  # noqa: E402

PRIVATE_MARK = b"invented-line-"
# The administrator's knowing decision in this check: the two identifiers the known answers count with. Never the caller's
# number.
OPENED = ("call_id", "caller_id")
EXACT = Context(prec=60)
WRONG: list[str] = []
LINES: list[str] = []


def say(text: str) -> None:
    LINES.append(text)
    print(text.encode("ascii", "backslashreplace").decode("ascii"), flush=True)


def check(good: bool, text: str) -> None:
    if not good:
        WRONG.append(text)
        say("WRONG " + text)


def peak_mb() -> int:
    import psutil

    info = psutil.Process().memory_info()
    return int(getattr(info, "peak_wset", info.rss) // 1048576)


def sqlcmd(path: Path, script: str, *, wait: bool = True):
    path.write_text("SET NOCOUNT ON;\nSET ANSI_WARNINGS OFF;\n" + script + "\n", encoding="utf-8-sig")
    args = ["-I", "-f", "65001", "-h", "-1", "-W", "-w", "65535", "-s", "|", "-i", str(path)]
    if wait:
        return sqlserver_check.sqlcmd(args)
    return subprocess.Popen(["sqlcmd", "-E", "-S", r".\SQLEXPRESS", "-b", *args], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def build(folder: Path, size: int, months: int) -> None:
    """In its own process, so that the memory of the invented data is not counted as the copy's."""
    if months != 24:
        make_data.SETTINGS["month_count"]["default"] = months
        make_data.SETTINGS["small_table_count"]["default"] = 0
    built = make_data.build(folder, calls_per_month=size)
    built["answers"] = ({record["id"]: record["answer"] for record in expected.build_expected(calls_per_month=size)}
                        if months == 24 else {})
    (folder / "built.json").write_text(json.dumps(built), encoding="utf-8")


class Lab:
    def __init__(self, root: Path):
        self.root = root
        self.svc = ConfigService(proof_override_path=REPO / "autorag" / "proofs" / "live_sql_proof_overrides.yaml")
        self.config = self.svc.load()
        self.guard = EgressGuard.from_config(self.config, config_service=self.svc)
        self.audit = AuditStore(root / "audit.sqlite")
        self.registry = SourceRegistry(root / "source-identities.sqlite")
        self.script = root / "script.sql"

    def setting(self, key: str) -> int:
        return int(self.svc.engine_setting("copy_writer", key))

    def connect(self, database: str, names) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sql_server(host=sqlsrv.HOST, database=database, username=sqlsrv.READER,
            password=sqlsrv.PASSWORDS[sqlsrv.READER], allowed_tables=list(names), port=sqlsrv.PORT, tls_cafile=sqlsrv.CA,
            expected_hostname="localhost", config_service=self.svc, audit_store=self.audit, egress_guard=self.guard)

    def look(self, database: str, opened) -> dict:
        """Discovery and packages of one database. `opened(table, column)` = the administrator opens it."""
        catalog = [str(item) for item in self.svc.engine_setting("discovery_catalog", "sqlserver_tables")]
        started = time.monotonic()
        snapshot = discovery.scan(self.connect(database, catalog),
            data_connector_factory=lambda names: self.connect(database, names), config_service=self.svc,
            config=self.config, audit_store=self.audit, write_output=False)
        reader = self.connect(database, [f"{t.schema_name}.{t.name}" for t in snapshot.tables])
        if not reader.test_connection().ok:
            raise RuntimeError("read-only SQL connection was refused")
        rights = Rights(policy_id="coredata-test", revision=sha256_hex(database), resource_ids=(),
                        row_scope_id=self.registry.get_id("source", (sqlsrv.HOST, database, "rows")),
                        allowed_roles=("coredata-test",), deny_roles=(), admin_only=False)
        packages = package_snapshot(snapshot, registry=self.registry, server_name=sqlsrv.HOST, database_name=database,
            rights=rights, captured_at=dt.datetime.now(dt.timezone.utc),
            catalogue=catalogue_from_connector(snapshot, reader),
            opened_columns=frozenset((t.schema_name, t.name, c.name) for t in snapshot.tables for c in t.columns
                                     if opened(t.name, c.name)))
        say(f"{database}: discovery and packages {time.monotonic() - started:.1f} s, {len(packages)} tables, "
            f"{len(snapshot.views)} views")
        return {"database": database, "snapshot": snapshot, "open": lambda: self.connect(database, [f"{t.schema_name}.{t.name}" for t in snapshot.tables]),
                "packages": packages}

    def copy(self, target: Path, looked: list[dict], *, label: str, progress=None) -> dict:
        """All tables of all databases into one file. Returns table key -> (result, package, columns)."""
        done: dict = {}
        unsupported = frozenset(self.svc.engine_setting("copy_writer", "unsupported_types"))
        started = time.monotonic()
        opened_readers: list = []
        try:
            with CopyBuilder(target, batch_size=self.setting("batch_size"), largest_copy_bytes=self.setting("largest_copy_bytes"),
                             max_sqlite_columns=self.setting("max_sqlite_columns"), on_progress=progress) as builder:
                for source in looked:
                    database = source["database"]
                    # a copy reads all tables of a source in one transaction until its connector is closed: one per copy, as
                    # in the app's Build. A kept one holds the old moment and blocks ALTER DATABASE
                    reader = source["open"]()
                    opened_readers.append(reader)
                    if not reader.test_connection().ok:
                        raise RuntimeError("read-only SQL connection was refused")
                    for view in source["snapshot"].views:
                        builder.not_copied(f"{database}.{view.schema_name}.{view.name}", "view: its tables are copied")
                    for package in source["packages"]:
                        schema = next(t.schema_name for t in source["snapshot"].tables if t.name == package.payload.table.name)
                        table = package.payload.table.name
                        # this check compares values with the server: private columns stay out, as their codes are not values
                        columns = tuple(replace(found, coded=False, reason=found.reason or "private") if found.coded else found
                                        for found in copy_columns(package, unsupported_types=unsupported))
                        template = copy_template(package, columns,
                                                 data_time_id=self.registry.get_id("time", (database, table)))
                        result = copy_from_connector(builder, connector=reader, schema=schema, table=table,
                            accept_unaligned=True,
                            table_id=template.table_id, columns=columns, timeout_sec=self.setting("table_timeout_seconds"),
                            change_retries=self.setting("change_retries"), copy_table_template=template, name=f"{database}.{schema}.{table}")
                        done[(database, schema, table)] = (result, package, columns)
                size = builder.finish()
        finally:
            for reader in opened_readers:
                reader.close()
        seconds = time.monotonic() - started
        rows = sum(result.counts.source for result, _p, _c in done.values())
        bases = sorted({result.consistency_basis for result, _p, _c in done.values()})
        say(f"{label}: {len(done)} tables, {rows} rows, {seconds:.1f} s, {int(rows / max(seconds, 0.001))} rows/s, "
            f"{size} bytes, basis {bases}, highest memory so far {peak_mb()} MB")
        return done


def named(done: dict) -> dict:
    return {key: {column.name: column for column in columns if not column.private and not column.reason}
            for key, (_r, _p, columns) in done.items()}


def compare_with_server(lab: Lab, copy: Path, done: dict, label: str) -> None:
    """Rows, filled values per column and sums per numeric column: server against copy."""
    by_database: dict[str, list] = {}
    for key, columns in named(done).items():
        by_database.setdefault(key[0], []).append((key, list(columns.values())))
    compared = 0
    with closing(sqlite3.connect(copy)) as connection:
        register_exact_sum(connection)
        for database, tables in by_database.items():
            statements = [f"USE [{database}];"]
            for number, ((_d, schema, table), columns) in enumerate(tables):
                parts = [f"{number}", "COUNT_BIG(*)"]
                for column in columns:
                    quoted = sqlsrv.q(column.name)
                    parts.append(f"COUNT_BIG({quoted})" if column.kind != "binary" else
                                 f"SUM(CASE WHEN {quoted} IS NULL THEN 0 ELSE 1 END)")
                    if column.kind in ("int", "decimal", "bool", "float64"):
                        kind = "float" if column.kind == "float64" else "decimal(38,9)"
                        parts.append(f"SUM(CONVERT({kind},{quoted}))")
                statements.append(f"SELECT {','.join(parts)} FROM [{schema}].[{table}];")
            lines = sqlcmd(lab.script, "\n".join(statements)).splitlines()
            server = {int(cells[0]): cells[1:] for line in lines if (cells := line.split("|")) and cells[0].isdigit()}
            for number, (key, columns) in enumerate(tables):
                result = done[key][0]
                layout = {row[0]: row[1:] for row in connection.execute(
                    "SELECT column_id,physical_table,physical_column,storage_kind,scale FROM copy_layout WHERE table_id=?",
                    (result.table_id,))}
                cells = iter(server.get(number, []))
                rows = int(next(cells, -1))
                check(rows == result.counts.source, f"{label} {key}: server {rows} rows, copy {result.counts.source}")
                for column in columns:
                    physical, short, kind, scale = layout[column.id]
                    filled = next(cells, "?")
                    have = connection.execute(f"SELECT COUNT({short}) FROM {physical}").fetchone()[0]
                    # SUM over no rows is NULL on the server
                    check(have == (0 if filled == "NULL" else int(filled)),
                          f"{label} {key} {column.name}: filled {filled} on server, {have} in copy")
                    if column.kind not in ("int", "decimal", "bool", "float64"):
                        continue
                    wanted = next(cells, "?")
                    if column.kind == "float64":
                        got = connection.execute(f"SELECT SUM({short}) FROM {physical}").fetchone()[0]
                        check((got is None and wanted == "NULL") or math.isclose(got, float(wanted), rel_tol=1e-9),
                              f"{label} {key} {column.name}: sum {wanted} on server, {got} in copy")
                    else:
                        got = connection.execute(f"SELECT exact_sum({short}) FROM {physical}").fetchone()[0]
                        if got is not None:
                            got = EXACT.create_decimal(got)
                            if kind == "scaled_integer":
                                got = got.scaleb(-(scale or 0), EXACT)
                        check((got is None and wanted == "NULL") or (got is not None and wanted != "NULL"
                              and got == Decimal(wanted)), f"{label} {key} {column.name}: sum {wanted} on server, {got} in copy")
                    compared += 1
    say(f"{label}: compared with the server, {len(done)} tables, {compared} column sums")


def check_private(copy: Path, label: str) -> None:
    """The caller's number is nowhere in the file."""
    found, tail = False, b""
    with open(copy, "rb") as handle:
        while block := handle.read(1 << 20):
            found = found or PRIVATE_MARK in tail + block
            tail = block[-len(PRIVATE_MARK):]
    check(not found, f"{label}: a private value stands in the copy file")
    with closing(sqlite3.connect(copy)) as connection:
        inside = connection.execute("SELECT COUNT(*) FROM copy_layout WHERE column_name=?",
                                    (make_data.PRIVATE_COLUMN,)).fetchone()[0]
        outside = connection.execute("SELECT COUNT(*),MIN(reason),MAX(reason) FROM copy_not_copied WHERE column_name=?",
                                     (make_data.PRIVATE_COLUMN,)).fetchone()
        reasons = connection.execute("SELECT column_name,substr(reason,1,40),COUNT(*) FROM copy_not_copied "
                                     "GROUP BY 1,2 ORDER BY 3 DESC LIMIT 12").fetchall()
    check(inside == 0, f"{label}: {make_data.PRIVATE_COLUMN} copied in {inside} tables")
    say(f"{label}: {make_data.PRIVATE_COLUMN} copied in {inside} tables, named as not copied in {outside[0]}; "
        f"not copied (column, reason, tables): {reasons}")


def answers(copy: Path, done: dict, wanted: dict, label: str) -> int:
    """The hand-written queries on the copy, through views with the real names. A decimal is shown with its scale."""
    with closing(sqlite3.connect(copy)) as connection:
        for (database, _schema, table), (result, _package, _columns) in done.items():
            year = database.rsplit("_", 1)[-1]
            layout = connection.execute("SELECT column_name,physical_table,physical_column,storage_kind,scale FROM "
                                        "copy_layout WHERE table_id=? ORDER BY column_ordinal", (result.table_id,)).fetchall()
            if not layout or len({row[1] for row in layout}) != 1:
                continue
            shown = ",".join((f"{short}*1.0/{10 ** scale}" if kind == "scaled_integer" and scale else short)
                             + f' AS "{name}"' for name, _t, short, kind, scale in layout)
            connection.execute(f'CREATE TEMP VIEW "y{year}__{table}" AS SELECT {shown} FROM {layout[0][1]}')
        matched, unavailable = 0, 0
        for name, (query, shape) in handsql.QUERIES.items():
            statement = handsql.statement("sqlite", query)
            for year in ("2024", "2025"):
                statement = statement.replace(f'y{year}."', f'"y{year}__')
            try:
                got = shape(connection.execute(statement).fetchall())
            except sqlite3.Error:
                unavailable += 1
                continue
            if sqlserver_check.same(got, wanted[name]):
                matched += 1
            else:
                check(False, f"{label} answer {name}: copy {got}, expected {wanted[name]}")
    say(f"{label}: answers on the copy {matched} right, {unavailable} unavailable, of {len(handsql.QUERIES)}")
    return matched


def allow_snapshot(lab: Lab, databases: list[str], on: bool) -> None:
    """The TEST sets its own server both ways; the app never changes a setting."""
    for database in databases:
        sqlsrv._admin(f"ALTER DATABASE [{database}] SET ALLOW_SNAPSHOT_ISOLATION {'ON' if on else 'OFF'};")


def biggest(looked: list[dict]) -> tuple[str, str, str, int]:
    return max(((source["database"], t.schema_name, t.name, t.row_count or 0) for source in looked[:1]
                for t in source["snapshot"].tables), key=lambda item: item[3])


def break_connection(lab: Lab, target: Path, looked: list[dict]) -> None:
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    database, schema, table, _rows = biggest(looked)
    killed: list[int] = []

    def kill(name: str, rows: int) -> None:
        if name == f"{database}.{schema}.{table}" and not killed:
            killed.append(rows)
            sqlcmd(lab.script, "DECLARE @k nvarchar(max)=N''; SELECT @k+=N'KILL '+CAST(session_id AS nvarchar(10))+N';' "
                   f"FROM sys.dm_exec_sessions WHERE login_name=N'{sqlsrv.READER}'; EXEC(@k);")

    try:
        lab.copy(target, looked, label="broken connection", progress=kill)
        check(False, f"broken connection: the copy finished although the session was ended at row {killed}")
    except Exception as exc:  # noqa: BLE001 - the kind of refusal is the result
        say(f"broken connection at row {killed} of {table}: refused with {type(exc).__name__}")
    check(hashlib.sha256(target.read_bytes()).hexdigest() == before, "broken connection: the old copy changed")
    check(not list(target.parent.glob("copy-stage-*")), "broken connection: a staging file is left")


def change_during_copy(lab: Lab, root: Path, looked: list[dict], *, snapshot: bool) -> None:
    database, schema, table, _rows = biggest(looked)
    label = f"rows changed during the copy, snapshot {'allowed' if snapshot else 'not allowed'}"
    count = lambda: int(sqlcmd(lab.script, f"SELECT COUNT_BIG(*) FROM [{database}].[{schema}].[{table}];").split()[0])
    before = count()
    writers: list = []

    def change(name: str, rows: int) -> None:
        if name == f"{database}.{schema}.{table}" and not writers:
            # not waited for without end: under read committed the writer may wait for the reader
            writers.append(sqlcmd(root / "change.sql", f"USE [{database}]; INSERT INTO [{schema}].[{table}] (call_id) "
                                  "VALUES (N'ZZZ-changed-1'),(N'ZZZ-changed-2');", wait=False))
            try:
                writers[0].wait(timeout=20)
            except subprocess.TimeoutExpired:
                pass

    target = root / "changed.sqlite"
    target.unlink(missing_ok=True)
    try:
        done = lab.copy(target, looked, label=label, progress=change)
        result = done[(database, schema, table)][0]
        say(f"{label}: copy of {table} has {result.counts.source} rows (server before {before}), basis "
            f"{result.consistency_basis}")
        if snapshot:
            check(result.counts.source == before and result.consistency_basis == "transaction_snapshot",
                  f"{label}: not the state of the start")
        else:
            check(result.consistency_basis == NOT_ONE_MOMENT, f"{label}: basis claims {result.consistency_basis}")
    except Exception as exc:  # noqa: BLE001
        say(f"{label}: refused, {type(exc).__name__}: {getattr(exc, 'reason', '')}; no copy replaced")
        check(not snapshot and getattr(exc, "reason", "") == "count_mismatch", f"{label}: unexpected refusal")
    for writer in writers:
        writer.wait(timeout=120)
    say(f"{label}: server rows afterwards {count()}")
    sqlcmd(lab.script, f"DELETE FROM [{database}].[{schema}].[{table}] WHERE call_id LIKE N'ZZZ-changed-%';")


def load(outputs: list[dict]) -> None:
    for output in outputs:
        sqlserver_check.drop(output["database"])
        started = time.monotonic()
        sqlserver_check.sqlcmd(["-i", output["tsql"]], timeout=3600)
        sqlserver_check.give_read(output["database"])
        say(f"{output['database']}: loaded on the server in {time.monotonic() - started:.1f} s")


def calls(lab: Lab, mode: str) -> None:
    size, months = (200000, 2) if mode == "large" else (int(mode), 24)
    folder = lab.root / "generated"
    folder.mkdir()
    subprocess.run([sys.executable, "-u", str(Path(__file__)), "--build", str(folder), str(size), str(months)], check=True)
    built = json.loads((folder / "built.json").read_text(encoding="utf-8"))
    load(built["outputs"])
    databases = [output["database"] for output in built["outputs"]]
    generated = {(o["database"], t["name"]): t["rows"] for o in built["outputs"] for t in o["tables"]}
    target = lab.root / "copy" / "copy.sqlite"
    with lab.guard.socket_guard.intercept_sockets():
        if mode == "2000":
            untouched = [lab.look(database, lambda _t, _c: False) for database in databases]
            done = lab.copy(target, untouched, label="nothing opened by the admin")
            check_private(target, "nothing opened")
            answers(target, done, built["answers"], "nothing opened")
        looked = [lab.look(database, lambda _t, column: column in OPENED) for database in databases]
        hashes = {}
        for snapshot in (False, True):
            allow_snapshot(lab, databases, snapshot)
            label = f"{mode} snapshot {'allowed' if snapshot else 'not allowed'}"
            done = lab.copy(target, looked, label=label)
            hashes[snapshot] = {key: result.rows_hash for key, (result, _p, _c) in done.items()}
            basis = "transaction_snapshot" if snapshot else NOT_ONE_MOMENT
            check(all(r.consistency_basis == basis for r, _p, _c in done.values()), f"{label}: basis is not {basis}")
            check({(k[0], k[2]): r.counts.source for k, (r, _p, _c) in done.items()} == generated,
                  f"{label}: tables or row counts differ from the generator")
            compare_with_server(lab, target, done, label)
            check_private(target, label)
            if built["answers"]:
                matched = answers(target, done, built["answers"], label)
                check(matched == len(handsql.QUERIES), f"{label}: {matched} of {len(handsql.QUERIES)} answers")
        check(hashes[False] == hashes[True], f"{mode}: the two copies of unchanged data differ")
        if mode != "2000":
            break_connection(lab, target, looked)
            for snapshot in (True, False):
                allow_snapshot(lab, databases, snapshot)
                change_during_copy(lab, lab.root, looked, snapshot=snapshot)


TYPES_DB = "call_lab_types"
LONG = "مرحبا " + "x" * 100000
# column -> (server type, [(literal, stored value in the copy), ...] for the three rows)
TYPES = {
    "d_dec": ("decimal(38,9)", [("12345678901234567890123456789.123456789", "12345678901234567890123456789.123456789"),
                                ("-0.000000001", "-0.000000001")]),
    "d_dec_small": ("decimal(18,4)", [("99999999999999.9999", 999999999999999999), ("-0.0001", -1)]),
    "d_money": ("money", [("922337203685477.5807", 2 ** 63 - 1), ("-922337203685477.5808", -(2 ** 63))]),
    "d_big": ("bigint", [("9223372036854775807", 2 ** 63 - 1), ("-9223372036854775808", -(2 ** 63))]),
    "d_float": ("float", [("1.7976931348623157E308", 1.7976931348623157e308), ("0.1E0", 0.1)]),
    "d_bit": ("bit", [("1", 1), ("0", 0)]),
    "d_date": ("date", [("'0001-01-01'", "0001-01-01"), ("'9999-12-31'", "9999-12-31")]),
    "d_time": ("time(7)", [("'23:59:59.9999999'", "23:59:59.9999999"), ("'00:00:00.0000001'", "00:00:00.0000001")]),
    "d_dt2": ("datetime2(7)", [("'9999-12-31T23:59:59.9999999'", "9999-12-31T23:59:59.9999999"),
                               ("'0001-01-01T00:00:00.0000001'", "0001-01-01T00:00:00.0000001")]),
    "d_dto": ("datetimeoffset(7)", [("'2025-05-21 10:11:12.1234567 +03:00'", "2025-05-21 10:11:12.1234567 +03:00"),
                                    ("'2025-01-01 00:00:00.0000000 -11:30'", "2025-01-01 00:00:00.0000000 -11:30")]),
    "d_guid": ("uniqueidentifier", [("'6F9619FF-8B86-D011-B42D-00CF4FC964FF'", "6F9619FF-8B86-D011-B42D-00CF4FC964FF"),
                                    ("'00000000-0000-0000-0000-000000000000'", "00000000-0000-0000-0000-000000000000")]),
    "d_text": ("nvarchar(max)", [("N'مرحبا ' + REPLICATE(CAST(N'x' AS nvarchar(max)),100000)", LONG), ("N''", "")]),
    "d_bytes": ("varbinary(max)", [("0x00FF10", b"\x00\xff\x10"), ("0x", b"")]),
    "d_xml": ("xml", [("N'<a b=\"1\">t</a>'", '<a b="1">t</a>'), ("N'<e/>'", "<e/>")]),
    "d_variant": ("sql_variant", [("1", None), ("'a'", None)]),
    "d_geo": ("geography", [("geography::Point(47.6,-122.3,4326)", None), ("NULL", None)]),
    "d_tree": ("hierarchyid", [("'/1/'", None), ("'/2/'", None)]),
}
WIDE = 1200


def types(lab: Lab) -> None:
    names = list(TYPES)
    script = [f"IF DB_ID(N'{TYPES_DB}') IS NOT NULL DROP DATABASE [{TYPES_DB}];", f"CREATE DATABASE [{TYPES_DB}];", "GO",
              f"USE [{TYPES_DB}];", "GO", "CREATE SCHEMA calls;", "GO",
              "CREATE TABLE calls.types_all (id int NOT NULL, "
              + ", ".join(f"{name} {TYPES[name][0]} NULL" for name in names) + ", d_computed AS (id * 2));", "GO"]
    for row in range(2):
        script.append(f"INSERT INTO calls.types_all (id,{','.join(names)}) SELECT {row + 1},"
                      + ",".join(TYPES[name][1][row][0] for name in names) + ";")
    script += [f"INSERT INTO calls.types_all (id) VALUES (3);", "GO",
               "CREATE TABLE calls.nothing (id int NOT NULL PRIMARY KEY, note nvarchar(10) NULL);", "GO",
               "CREATE VIEW calls.v_types AS SELECT id, d_dec FROM calls.types_all;", "GO",
               "CREATE TABLE calls.wide_1200 (id int NOT NULL PRIMARY KEY, "
               + ", ".join(f"c{i} int SPARSE NULL" for i in range(1, WIDE))
               + ", all_sparse xml COLUMN_SET FOR ALL_SPARSE_COLUMNS);", "GO"]
    for row in (1, 2):  # every other column, so that a row stays under the server's row size
        filled = [i for i in range(1, WIDE) if i % 2 == row % 2]
        script.append(f"INSERT INTO calls.wide_1200 (id,{','.join(f'c{i}' for i in filled)}) VALUES "
                      f"({row},{','.join(str(i * row) for i in filled)});")
    sqlcmd(lab.script, "\n".join(script))
    sqlserver_check.give_read(TYPES_DB)
    # since the join with the SQL Server switch, a computed column whose text the login may not read is left out of the
    # scan (it could call a function). The login of this check may read it, so the plain computed column is copied.
    sqlsrv._admin(f"GRANT VIEW DEFINITION TO {sqlsrv.READER}", TYPES_DB)  # noqa: SLF001
    target = lab.root / "copy" / "types.sqlite"
    with lab.guard.socket_guard.intercept_sockets():
        looked = lab.look(TYPES_DB, lambda _t, _c: True)
        hidden = {}
        for t in looked["snapshot"].tables:
            for c in t.columns:
                if c.sensitive or c.unreadable:
                    hidden.setdefault(c.sensitive_reason or "unreadable", []).append(f"{t.name}.{c.name}")
        say("types: discovery would withhold (the check opens them as the admin): "
            + json.dumps({reason: (len(found), found[:6]) for reason, found in hidden.items()}))
        done = lab.copy(target, [looked], label="types")
    tables = {key[2]: value for key, value in done.items()}
    with closing(sqlite3.connect(target)) as connection:
        def column_values(table: str, column: str):
            result = tables[table][0]
            found = connection.execute("SELECT physical_table,physical_column FROM copy_layout WHERE table_id=? AND "
                                       "column_name=?", (result.table_id, column)).fetchone()
            if found is None:
                return None
            return [row[0] for row in connection.execute(f"SELECT {found[1]} FROM {found[0]} ORDER BY row_ordinal")]

        not_copied = connection.execute("SELECT source_name,column_name,reason FROM copy_not_copied").fetchall()
        by_id = column_values("types_all", "id") or []
        order = sorted(range(len(by_id)), key=by_id.__getitem__)
        for name, (server_type, rows) in TYPES.items():
            got = column_values("types_all", name)
            if got is None:
                reason = next((r for _s, c, r in not_copied if c == name), None)
                check(reason is not None, f"type {server_type}: neither copied nor named")
                say(f"type {server_type}: not copied, {reason}")
                continue
            got = [got[i] for i in order]
            wanted = [rows[0][1], rows[1][1], None]
            check(got == wanted, f"type {server_type}: {str(got)[:200]} instead of {str(wanted)[:200]}")
            say(f"type {server_type}: {'exact' if got == wanted else 'DIFFERENT'}")
        computed = column_values("types_all", "d_computed")
        check(computed is not None and sorted(computed) == [2, 4, 6], f"computed column: {computed}")
        say(f"computed column: {computed}; table without key: {len(by_id)} rows")
        check(tables["nothing"][0].counts.source == 0, "empty table")
        say(f"empty table: {tables['nothing'][0].counts.source} rows, columns {[c.name for c in tables['nothing'][2]]}")
        views = [(s, r) for s, c, r in not_copied if c is None]
        check(len(views) == 1, f"view not named: {views}")
        say(f"view: {views}")
        wide_ids = column_values("wide_1200", "id")
        copied = exact = 0
        for i in range(1, WIDE):
            got = column_values("wide_1200", f"c{i}")
            copied += got is not None
            exact += got == [i * row if i % 2 == row % 2 else None for row in wide_ids]
        check(copied == exact == WIDE - 1, f"1,200 columns: {copied} copied, {exact} exact")
        say(f"1,200 columns: {copied + 1} of {WIDE} data columns copied, {exact} of {WIDE - 1} exact, column set "
            f"{'copied' if column_values('wide_1200', 'all_sparse') else 'not copied'}")


def main() -> int:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    if sys.argv[1] == "--build":
        build(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
        return 0
    mode, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        lab = Lab(root)
        try:
            types(lab) if mode == "types" else calls(lab, mode)
        except Exception:
            import traceback

            check(False, traceback.format_exc()[-3000:])
        finally:
            say(f"{mode}: differences {len(WRONG)}, highest memory of the check {peak_mb()} MB")
            (out / f"copy-{mode}.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return 1 if WRONG else 0


if __name__ == "__main__":
    raise SystemExit(main())
