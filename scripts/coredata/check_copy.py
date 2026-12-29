"""GitHub-only complete-copy check for both invented SQL Server databases."""

from __future__ import annotations

import json
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver")]

from autorag.engine import discovery
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import CopyColumn, copy_from_connector
from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.source_package import Coverage, Rights
from autorag.engine.source_registry import SourceRegistry
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_package_adapter import catalogue_from_connector, package_snapshot
import sqlsrv
from scripts.coredata import expected, handsql, make_data, sqlserver_check


def _copy_database(database: str, output: dict, root: Path, svc: ConfigService, audit: AuditStore) -> tuple[Path, list[tuple[str, int]]]:
    config = svc.load()
    guard = EgressGuard.from_config(config, config_service=svc)
    allowed = [f"{make_data.SCHEMA}.{table['name']}" for table in output["tables"]]
    catalog_tables = [str(item) for item in svc.engine_setting("discovery_catalog", "sqlserver_tables")]

    def connect(names):
        return ReadOnlySqlConnector.for_sql_server(host=sqlsrv.HOST, database=database,
            username=sqlsrv.READER, password=sqlsrv.PASSWORDS[sqlsrv.READER], allowed_tables=list(names),
            port=sqlsrv.PORT, tls_cafile=sqlsrv.CA, expected_hostname="localhost",
            config_service=svc, audit_store=audit, egress_guard=guard)

    started = time.monotonic()
    with guard.socket_guard.intercept_sockets():
        catalog_connector = connect(catalog_tables)
        snapshot = discovery.scan(catalog_connector, data_connector_factory=connect,
                                  config_service=svc, config=config, audit_store=audit, write_output=False)
        reader = connect(allowed)
        if not reader.test_connection().ok:
            raise RuntimeError("read-only SQL connection was refused")
        registry = SourceRegistry(root / "source-identities.sqlite")
        metadata = catalogue_from_connector(snapshot, reader,
            batch_size=int(svc.engine_setting("copy_writer", "batch_size")),
            timeout_sec=float(svc.engine_setting("copy_writer", "table_timeout_seconds")))
        rights = Rights(policy_id="coredata-test", revision=sha256_hex(database), resource_ids=(),
                        row_scope_id=registry.get_id("source", (sqlsrv.HOST, database, "rows")),
                        allowed_roles=("coredata-test",), deny_roles=(), admin_only=False)
        packages = package_snapshot(snapshot, registry=registry, server_name=sqlsrv.HOST,
            database_name=database, rights=rights, captured_at=dt.datetime.now(dt.timezone.utc),
            catalogue=metadata)
        by_name = {package.payload.table.name: package for package in packages}
        expected_tables = {table["name"]: table for table in output["tables"]}
        if set(by_name) != set(expected_tables):
            raise RuntimeError("discovery table inventory differs from generated database")
        year = database.rsplit("_", 1)[-1]
        year_copy = root / f"copy-{year}.sqlite"
        copied: list[tuple[str, int]] = []
        for table_name, package in by_name.items():
            payload = package.payload
            columns = tuple(CopyColumn(column.resource.id, column.resource.name, column.type.kind,
                precision=column.type.precision, scale=column.type.scale, private=column.privacy != "public")
                for column in payload.columns)
            table_id = payload.copy_table_id
            template = CopyTable(table_id=table_id, schema_hash=payload.schema_hash,
                source_column_ids=tuple(column.id for column in columns if not column.private), canonical_column_ids=(),
                group_id=None, map_hash=None, counts=Counts(source=0, accepted=0, superseded=0, rejected=0, excluded=0),
                rows_hash="0" * 64, coverage=package.coverage.model_copy(update={"copy_complete": False}),
                rights=package.rights, data_time_id=registry.get_id("time", (database, table_name)))
            table_file = root / "table-artifacts" / f"{table_id}.sqlite"
            table_file.parent.mkdir(parents=True, exist_ok=True)
            result = copy_from_connector(table_file, connector=reader, schema=make_data.SCHEMA, table=table_name,
                table_id=table_id, columns=columns,
                batch_size=int(svc.engine_setting("copy_writer", "batch_size")),
                timeout_sec=float(svc.engine_setting("copy_writer", "table_timeout_seconds")),
                largest_copy_bytes=int(svc.engine_setting("copy_writer", "largest_copy_bytes")),
                max_sqlite_columns=int(svc.engine_setting("copy_writer", "max_sqlite_columns")),
                copy_table_template=template)
            if result.counts.source != expected_tables[table_name]["rows"]:
                raise RuntimeError("copied table count differs from generated table count")
            _assemble_table(year_copy, table_file, table_id, table_name)
            copied.append((table_name, result.counts.source))
        print(f"{database}: copied {sum(count for _name, count in copied)} rows in {time.monotonic() - started:.1f}s; {year_copy.stat().st_size} bytes")
        reader.close()
        catalog_connector.close()
        return year_copy, copied


def _assemble_table(year_copy: Path, source_file: Path, source_table: str, target_table: str) -> None:
    with sqlite3.connect(year_copy) as connection:
        connection.execute("ATTACH DATABASE ? AS source_copy", (str(source_file),))
        connection.execute('CREATE TABLE ' + _quote(target_table) + ' AS SELECT * FROM source_copy.' + _quote(source_table))
        connection.execute("DETACH DATABASE source_copy")


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _check_answers(year_copies: tuple[Path, Path], size: int) -> int:
    with sqlite3.connect(":memory:") as connection:
        connection.execute("ATTACH DATABASE ? AS y2024", (str(year_copies[0]),))
        connection.execute("ATTACH DATABASE ? AS y2025", (str(year_copies[1]),))
        answers = {record["id"]: record["answer"] for record in expected.build_expected(calls_per_month=size)}
        matched = 0
        for name, (query, shape) in handsql.QUERIES.items():
            try:
                result = shape(connection.execute(handsql.statement("sqlite", query)).fetchall())
            except sqlite3.Error as exc:
                print(f"answer unavailable in permitted copy: {name} ({type(exc).__name__})")
                continue
            if sqlserver_check.same(result, answers[name]):
                matched += 1
            else:
                print(f"answer mismatch: {name}")
        print(f"copy answers: {matched} of {len(handsql.QUERIES)}; {sum(path.stat().st_size for path in year_copies)} bytes")
        return matched


def main() -> int:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    size = int(sys.argv[1])
    report_root = Path(sys.argv[2])
    report_root.mkdir(parents=True, exist_ok=True)
    svc = ConfigService(proof_override_path=REPO / "autorag" / "proofs" / "live_sql_proof_overrides.yaml")
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        generated = make_data.build(root / "generated", calls_per_month=size)
        audit = AuditStore(root / "audit.sqlite")
        for output in generated["outputs"]:
            sqlserver_check.drop(output["database"])
            sqlserver_check.sqlcmd(["-i", output["tsql"]])
            sqlserver_check.give_read(output["database"])
        copied = tuple(_copy_database(output["database"], output, root / output["database"], svc, audit)
                       for output in generated["outputs"])
        matched = _check_answers((copied[0][0], copied[1][0]), size)
        report = {"copies": [{"path": str(path), "tables": len(tables), "rows": sum(rows for _, rows in tables),
                              "bytes": path.stat().st_size} for path, tables in copied],
                  "answers_matched": matched, "answers_total": len(handsql.QUERIES)}
        (report_root / "check-copy.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 0 if matched == len(handsql.QUERIES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
