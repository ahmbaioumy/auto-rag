"""GitHub runner only: the invented databases on SQL Server, read back with the app's own connector and discovery.

    python scripts/coredata/sqlserver_check.py out 2000 20000     (after scripts/sqlserver/setup.ps1)

For every size: build, load by sqlcmd, compare rows / columns / types / keys / links with what the generator wrote,
then the hand-written queries of handsql.py in T-SQL against the expected answers. Seconds are printed.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver")]

import sqlsrv  # noqa: E402  (certificate and sign-ins of the runner's server; passwords made in the run)

from autorag.engine import discovery  # noqa: E402
from autorag.engine.audit import AuditStore  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from autorag.engine.egress_guard import EgressGuard  # noqa: E402
from autorag.engine.sql_connector import ReadOnlySqlConnector  # noqa: E402
from scripts.coredata import expected, handsql, make_data  # noqa: E402

LINES: list[str] = []
WRONG: list[str] = []


def say(text: str) -> None:
    LINES.append(text)
    print(text, flush=True)


def wrong(text: str) -> None:
    WRONG.append(text)
    say("WRONG " + text)


def sqlcmd(args: list[str], timeout: int = 1800) -> str:
    done = subprocess.run(["sqlcmd", "-E", "-S", r".\SQLEXPRESS", "-b", *args], text=True, capture_output=True, timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError("sqlcmd failed: " + (done.stdout + done.stderr)[-800:])
    return done.stdout


def drop(database: str) -> None:
    sqlsrv._admin(f"IF DB_ID(N'{database}') IS NOT NULL BEGIN ALTER DATABASE [{database}] SET SINGLE_USER WITH ROLLBACK "
                  f"IMMEDIATE; DROP DATABASE [{database}]; END")


def give_read(database: str) -> None:
    name, password = sqlsrv.READER, sqlsrv.PASSWORDS[sqlsrv.READER]
    # a login left by an earlier step of the same job has that process's password: set this one's
    sqlsrv._admin(f"IF SUSER_ID('{name}') IS NULL CREATE LOGIN {name} WITH PASSWORD='{password}', CHECK_POLICY=OFF; "
                  f"ELSE ALTER LOGIN {name} WITH PASSWORD='{password}';")
    sqlsrv._admin(f"CREATE USER {name} FOR LOGIN {name};\nALTER ROLE db_datareader ADD MEMBER {name};", database)


def same(left, right) -> bool:
    if isinstance(right, float):
        return math.isclose(float(left), right, rel_tol=1e-12, abs_tol=1e-9)
    if isinstance(right, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in right)
    if isinstance(right, list):
        return len(left) == len(right) and all(map(same, left, right))
    return left == right


def cell(text: str):
    try:
        return int(text)
    except ValueError:
        return text


def query_rows(folder: Path, select: str) -> list[list]:
    path = folder / "query.sql"
    path.write_text("SET NOCOUNT ON;\nSET ANSI_WARNINGS OFF;\n" + handsql.statement("tsql", select) + ";\n", encoding="utf-8")
    text = sqlcmd(["-h", "-1", "-W", "-s", "|", "-i", str(path)])
    return [[cell(part) for part in line.split("|")] for line in text.splitlines() if line.strip()]


def read_back(output: dict, svc: ConfigService, audit: AuditStore) -> None:
    database = output["database"]
    cfg = svc.load()
    guard = EgressGuard.from_config(cfg, config_service=svc)
    made: list[ReadOnlySqlConnector] = []

    def connect(allowed):
        connector = ReadOnlySqlConnector.for_sql_server(
            host=sqlsrv.HOST, database=database, username=sqlsrv.READER, password=sqlsrv.PASSWORDS[sqlsrv.READER],
            allowed_tables=list(allowed), port=sqlsrv.PORT, tls_cafile=sqlsrv.CA, expected_hostname="localhost",
            config_service=svc, audit_store=audit, egress_guard=guard)
        made.append(connector)
        return connector

    expected_tables = {t["name"]: t for t in output["tables"]}
    catalog = [str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables")]
    with guard.socket_guard.intercept_sockets():
        started = time.monotonic()
        snapshot = discovery.scan(connect(catalog), data_connector_factory=connect, config_service=svc, config=cfg,
                                  audit_store=audit, write_output=False)
        say(f"{database}: discovery.scan {time.monotonic() - started:.1f} s, {len(snapshot.tables)} tables, "
            f"{sum(len(t.columns) for t in snapshot.tables)} columns, {snapshot.queries_used} queries")
        spots: dict[str, int] = {}
        for spot in snapshot.blind_spots:
            spots[spot.reason_id] = spots.get(spot.reason_id, 0) + 1
        say(f"{database}: blind spots {json.dumps(spots, sort_keys=True)}")
        found = {t.name: t for t in snapshot.tables if t.schema_name == make_data.SCHEMA}
        if set(found) != set(expected_tables):
            wrong(f"{database}: tables differ: missing {sorted(set(expected_tables) - set(found))[:5]}, "
                  f"more {sorted(set(found) - set(expected_tables))[:5]}")
        links = {(f.table, f.columns, f.ref_table, f.ref_columns) for f in snapshot.foreign_keys}
        wanted_links = {(t["name"], (column,), target, (there,)) for t in output["tables"]
                        for column, target, there in t["foreign_keys"]}
        if links != wanted_links:
            wrong(f"{database}: links differ: {len(links)} found, {len(wanted_links)} written")
        reader = connect([f"{make_data.SCHEMA}.{name}" for name in expected_tables])
        if not reader.test_connection().ok:
            wrong(f"{database}: the data connection was refused")
            return
        rows_read = 0
        for name, table in expected_tables.items():
            count = reader.execute_query(f"SELECT COUNT(*) AS n FROM [{make_data.SCHEMA}].[{name}]")[0]["n"]
            rows_read += count
            if count != table["rows"]:
                wrong(f"{database}.{name}: {count} rows read, {table['rows']} written")
            info = found.get(name)
            if info is None:
                continue
            if info.row_count != table["rows"]:
                wrong(f"{database}.{name}: discovery says {info.row_count} rows, {table['rows']} written")
            # a text column holding only dates is reported as "date"; the server's own type stays in declared_type_name
            columns = [(c.name, (c.declared_type_name or c.type_name).split("(")[0].lower())
                       for c in sorted(info.columns, key=lambda c: c.ordinal)]
            written = [(c, kind.split("(")[0].lower()) for c, kind in table["columns"]]
            if columns != written:
                wrong(f"{database}.{name}: columns or types differ: {sorted(set(columns) ^ set(written))[:6]}")
            if tuple(info.primary_key) != tuple(table["primary_key"]):
                wrong(f"{database}.{name}: key {info.primary_key}, written {table['primary_key']}")
            nullable = {c.name for c in info.columns if not c.nullable}
            if nullable != set(table["primary_key"]):
                wrong(f"{database}.{name}: NOT NULL columns {sorted(nullable)}")
        say(f"{database}: {len(expected_tables)} tables, {rows_read} rows counted through the app's connector")
        as_dates = sum(c.declared_type_name is not None and c.type_name == "date" for t in snapshot.tables for c in t.columns)
        say(f"{database}: text columns that discovery reads as dates: {as_dates}")
        hidden: dict[tuple[str, str], list[str]] = {}
        for t in snapshot.tables:
            group = "tiny tables" if t.name.startswith(make_data.SMALL_TABLE_PREFIX) else "other tables"
            for c in t.columns:
                if c.sensitive:
                    hidden.setdefault((group, f"{c.name} [{c.sensitive_reason}]"), []).append(t.name)
        for (group, what), tables in sorted(hidden.items()):
            say(f"{database}: hidden in {len(tables)} {group}: {what}, e.g. {tables[0]}")


def one_size(size: int, folder: Path, svc: ConfigService) -> None:
    say(f"== {size} calls in a middle month")
    started = time.monotonic()
    built = make_data.build(folder / "data", calls_per_month=size)
    say(f"build {time.monotonic() - started:.1f} s, counts {json.dumps(built['counts'])}")
    for output in built["outputs"]:
        drop(output["database"])
        started = time.monotonic()
        sqlcmd(["-i", output["tsql"]])
        say(f"{output['database']}: loaded in {time.monotonic() - started:.1f} s "
            f"({Path(output['tsql']).stat().st_size // 1024} KB script)")
        give_read(output["database"])
    answers = {record["id"]: record["answer"] for record in expected.build_expected(calls_per_month=size)}
    equal, started = 0, time.monotonic()
    for name, (select, shape) in handsql.QUERIES.items():
        try:
            got = shape(query_rows(folder, select))
        except Exception as exc:  # noqa: BLE001 - one broken query is reported, the others still run
            wrong(f"answer {name}: {type(exc).__name__}: {str(exc)[-300:]}")
            continue
        if same(got, answers[name]):
            equal += 1
        else:
            wrong(f"answer {name}: SQL Server {got}, expected {answers[name]}")
    say(f"T-SQL answers equal: {equal} of {len(handsql.QUERIES)} ({time.monotonic() - started:.1f} s)")
    audit = AuditStore(folder / "audit.sqlite")
    for output in built["outputs"]:
        try:
            read_back(output, svc, audit)
        except Exception as exc:  # noqa: BLE001 - reported with the reason, the other database still runs
            wrong(f"{output['database']}: {type(exc).__name__}: {str(exc)[:400]}")


def main() -> int:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    svc = ConfigService(proof_override_path=REPO / "autorag" / "proofs" / "live_sql_proof_overrides.yaml")
    for size in (int(text) for text in sys.argv[2:]):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            one_size(size, Path(folder), svc)
        say(f"differences so far: {len(WRONG)}")
        (out / "report.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return 1 if WRONG else 0


if __name__ == "__main__":
    sys.exit(main())
