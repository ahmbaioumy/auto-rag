"""GitHub runner only: the source preview of a table on the real SQL Server (rows, count, private column covered).

    python scripts/coredata/preview_sqlserver.py      (after scripts/sqlserver/setup.ps1)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver"), str(REPO / "scripts" / "coredata")]

import sqlsrv  # noqa: E402
import sqlserver_check as check  # noqa: E402

from autorag.engine.config import ConfigService  # noqa: E402
from autorag.engine.egress_guard import EgressGuard  # noqa: E402
from autorag.engine.source_preview import read_sql_table  # noqa: E402
from autorag.engine.sql_connector import ReadOnlySqlConnector  # noqa: E402

DATABASE = "autorag_ci_preview"


def main() -> int:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    svc = ConfigService(proof_override_path=REPO / "autorag" / "proofs" / "live_sql_proof_overrides.yaml")
    check.drop(DATABASE)
    sqlsrv._admin(f"CREATE DATABASE [{DATABASE}];")
    for statement in (
            "CREATE TABLE dbo.visit (visit_id int PRIMARY KEY, place nvarchar(40), email nvarchar(80), amount decimal(10,2))",
            "CREATE TABLE dbo.note (place nvarchar(40), email nvarchar(80))",
            "CREATE TABLE dbo.empty_table (id int PRIMARY KEY, amount int)",
            "WITH n AS (SELECT TOP 40 ROW_NUMBER() OVER (ORDER BY (SELECT 1)) AS i FROM sys.all_objects) "
            "INSERT INTO dbo.visit SELECT i, CONCAT('place ', i % 7), CONCAT('p', i, '@example.invalid'), i * 1.5 FROM n",
            "INSERT INTO dbo.note SELECT place, email FROM dbo.visit"):
        sqlsrv._admin(statement + ";", DATABASE)
    check.give_read(DATABASE)
    guard = EgressGuard.from_config(svc.load(), config_service=svc)

    class Controller:
        def _connections(self):
            return [{"id": "s"}]

        def _connector(self, entry, password=None, allowed_tables=None):
            return ReadOnlySqlConnector.for_sql_server(
                host=sqlsrv.HOST, database=DATABASE, username=sqlsrv.READER, password=sqlsrv.PASSWORDS[sqlsrv.READER],
                allowed_tables=list(allowed_tables if allowed_tables is not None
                                    else svc.engine_setting("discovery_catalog", "sqlserver_tables")),
                port=sqlsrv.PORT, tls_cafile=sqlsrv.CA, expected_hostname="localhost", config_service=svc,
                egress_guard=guard)

    Controller.svc = svc
    wrong = []
    with guard.socket_guard.intercept_sockets():
        for name, rows in (("dbo.visit", 10), ("dbo.note", 10), ("dbo.empty_table", 0)):
            result = read_sql_table(Controller(), "s", name, 10)
            print(name, "columns", [c["name"] + ("*" if c["covered"] else "") for c in result["columns"]],
                  "count", result.get("row_count"), "rows", len(result["rows"]), result.get("reason") or "", flush=True)
            if result.get("unreadable") or len(result["rows"]) != rows:
                wrong.append(f"{name}: {result.get('reason')} {len(result['rows'])} rows")
            if "@example.invalid" in str(result):
                wrong.append(f"{name}: a private value is in the preview")
    check.drop(DATABASE)
    print("WRONG " + "; ".join(wrong) if wrong else "PREVIEW ON SQL SERVER OK", flush=True)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
