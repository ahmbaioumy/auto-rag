"""GitHub runner only, on a real SQL Server whose collation ignores letter case and accents:
a text means its bytes (filter, breakdown, distinct count, member list, link), a function column is not read, and a login that
may write anywhere below the database is refused. Prints one line per check; exit 1 when one fails."""
from __future__ import annotations

import dataclasses
import datetime as dt
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

import sqlsrv

from autorag.engine import answer_factory as fa
from autorag.engine import answer_model as am
from autorag.engine import app_sources as src
from autorag.engine import discovery
from autorag.engine import metric_guards as mg
from autorag.engine import sql_connector as sc
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard

DB = "gmx_exact"
FAILED: list[str] = []
SETUP = (
    "CREATE TABLE dbo.codes (code nvarchar(10) COLLATE Latin1_General_100_CI_AI NOT NULL PRIMARY KEY, town nvarchar(20) NOT NULL)",
    "INSERT INTO dbo.codes VALUES (N'ab', N'North'), (N'cd', N'South')",
    "CREATE TABLE dbo.items (id int NOT NULL PRIMARY KEY, item nvarchar(20) COLLATE Latin1_General_100_CI_AI NOT NULL, "
    "mark char(6) COLLATE Latin1_General_100_CI_AI NOT NULL, code nvarchar(10) COLLATE Latin1_General_100_CI_AI NOT NULL, "
    "amount int NOT NULL, stocked date NOT NULL)",
    "INSERT INTO dbo.items VALUES (1, N'cafe', 'ok', N'ab', 10, '2026-01-01'), (2, N'café', 'ok', N'ab', 20, '2026-01-01'), "
    "(3, N'cafe ', 'OK', N'cd', 5, '2026-01-01'), (4, N'Cafe', 'ok', N'cd', 1, '2026-01-01')",
)


def check(name: str, ok: bool, note: str) -> None:
    print(f"EXACT {'ok  ' if ok else 'FAIL'} {name}: {note}", flush=True)
    if not ok:
        FAILED.append(name)


def main() -> int:
    work = Path(tempfile.mkdtemp())
    seed = work / "seed.sqlite"
    sqlite3.connect(seed).close()
    sqlsrv.load(seed, DB)
    for statement in SETUP:
        sqlsrv.execute(DB, statement)
    svc = ConfigService(user_config_path=work / "settings.yaml")
    svc.save(src.sql_switch_updates(svc, True))
    cfg = svc.load()
    guard = EgressGuard.from_config(cfg, config_service=svc)
    asked: list[str] = []

    def connect(allowed):
        connector = sc.ReadOnlySqlConnector.for_sql_server(
            host=sqlsrv.HOST, port=sqlsrv.PORT, database=DB, username=sqlsrv.READER,
            password=lambda: sqlsrv.PASSWORDS[sqlsrv.READER], allowed_tables=list(allowed), tls_cafile=sqlsrv.CA,
            expected_hostname="localhost", config_service=svc, egress_guard=guard)
        run = connector.execute_query

        def recorded(sql, *args, **kwargs):
            asked.append(sql)
            return run(sql, *args, **kwargs)

        connector.execute_query = recorded
        return connector

    with guard.socket_guard.intercept_sockets():
        connector = connect(["dbo.items", "dbo.codes"])
        status = connector.test_connection()
        check("reader_accepted", status.ok, str(status.message))
        texts = (("dbo.items", "item", "var"), ("dbo.items", "mark", "fixed"), ("dbo.items", "code", "var"),
                 ("dbo.codes", "code", "var"), ("dbo.codes", "town", "var"))
        model = dataclasses.replace(mg.Model(
            tables=(mg.Table("dbo.items", ("id",)), mg.Table("dbo.codes", ("code",))),
            measures=(mg.Measure("amount", "dbo.items", "amount", additivity="additive", column_type="int"),),
            dimensions=(mg.Dimension("item", "dbo.items", "item", column_type="nvarchar"),
                        mg.Dimension("mark", "dbo.items", "mark", column_type="char"),
                        mg.Dimension("town", "dbo.codes", "town", column_type="nvarchar")),
            links=(mg.Link("dbo.items", "code", "dbo.codes", "code", accepted=True),)), text_columns=texts)

        def ask(**request):
            request.setdefault("formula", "SUM(amount)")
            decision = mg._plan(mg._World(model), mg.Request("m", **request), "tsql")  # noqa: SLF001
            rows = connector.execute_query(decision.sql("tsql"))
            failed, _notes = mg.check_result(decision, rows)
            return rows, failed

        def value(rows):
            return int(rows[0][mg.VALUE_COLUMN] or 0)

        def groups(rows, name="item"):
            out = {}
            for row in rows:
                cells = [v for k, v in row.items() if not k.startswith("__") and k != mg.VALUE_COLUMN]
                out[str(cells[0])] = int(row[mg.VALUE_COLUMN])
            return out

        for word, want in (("cafe", 10), ("café", 20), ("cafe ", 5), ("Cafe", 1)):
            got = value(ask(filters=(mg.Filter("item", word),))[0])
            check("filter " + repr(word), got == want, f"want {want} got {got}")
        got = value(ask(filters=(mg.Filter("item", "cafe", op="!="),))[0])
        check("filter not cafe", got == 26, f"want 26 got {got}")
        got = value(ask(filters=(mg.Filter("mark", "ok    "),))[0])
        check("fixed width mark ok", got == 31, f"want 31 got {got}")
        got = value(ask(filters=(mg.Filter("mark", "ok"),))[0])
        check("fixed width typed without padding", got == 31, f"want 31 got {got}")
        by_item = groups(ask(group_by=("item",))[0])
        check("breakdown", by_item == {"cafe": 10, "café": 20, "cafe ": 5, "Cafe": 1}, repr(by_item))
        members = (("item", "cafe", ("cafe",)), ("item", "café", ("café",)), ("item", "cafe ", ("cafe ",)), ("item", "Cafe", ("Cafe",)))
        by_item = groups(ask(group_by=("item",), group_members=members)[0])
        check("breakdown with members", by_item == {"cafe": 10, "café": 20, "cafe ": 5, "Cafe": 1}, repr(by_item))
        got = value(ask(formula="COUNT(DISTINCT item)")[0])
        check("distinct count", got == 4, f"want 4 got {got}")
        listed = connector.execute_query(mg.Decision(True, plan=fa._member_query("dbo.items", "item", "tsql")).sql("tsql"))  # noqa: SLF001
        names = sorted(row[fa._MEMBER_ALIAS] for row in listed)  # noqa: SLF001
        check("member list", names == sorted(["cafe", "café", "cafe ", "Cafe"]), repr(names))
        counted = connector.execute_query(mg.Decision(True, plan=fa._member_count_query("dbo.items", "item", "tsql")).sql("tsql"))  # noqa: SLF001
        check("member count", int(counted[0][fa._MEMBER_COUNT_ALIAS]) == 4, repr(counted))  # noqa: SLF001
        rows, failed = ask(group_by=("town",))
        check("link keys written alike", failed is None and groups(rows) == {"North": 30, "South": 6}, repr(groups(rows)))
        sqlsrv.execute(DB, "UPDATE dbo.items SET code = N'AB ' WHERE id = 2")
        _rows, failed = ask(group_by=("town",))
        check("link keys written differently are refused", failed is not None and failed.kind == mg.CHECK_SPELLING,
              str(failed and failed.kind))
        sqlsrv.execute(DB, "UPDATE dbo.items SET code = N'ab' WHERE id = 2")

        # computed columns: one by a function of the database, one plain
        sqlsrv._admin("CREATE FUNCTION dbo.f_double(@a int) RETURNS int AS BEGIN RETURN @a * 2 END", DB)  # noqa: SLF001
        sqlsrv._admin("ALTER TABLE dbo.items ADD by_function AS dbo.f_double(amount), plain AS amount * 3", DB)  # noqa: SLF001
        sqlsrv._admin("CREATE SYNONYM dbo.far_away FOR [elsewhere].[db].[dbo].[t]", DB)  # noqa: SLF001

        def scan():
            asked.clear()
            catalog = [str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables")]
            return discovery.scan(connect(catalog), data_connector_factory=connect, config_service=svc, config=cfg,
                                  write_output=False)

        def reads():
            return [s for s in asked if "[dbo].[items]" in s]

        for granted in (False, True):
            if granted:
                sqlsrv._admin(f"GRANT VIEW DEFINITION TO {sqlsrv.READER}", DB)  # noqa: SLF001
            snap = scan()
            table = next(t for t in snap.tables if t.name == "items")
            columns = {c.name for c in table.columns}
            spots = {(b.reason_id, b.table, b.column) for b in snap.blind_spots}
            reason = "computed_column_calls_function" if granted else "computed_column_definition_unreadable"
            check(f"function column left out (view definition {'granted' if granted else 'not granted'})",
                  "by_function" not in columns and (reason, "items", "by_function") in spots
                  and ("plain" in columns) == granted, f"columns {sorted(columns)}")
            check("function column never selected", bool(reads()) and not any("by_function" in s for s in reads()),
                  f"{len(reads())} reads")
            check("remote synonym named", ("remote_object_not_read", "far_away", None) in spots, "")
        texts_found = am._server_texts(snap, ("char", "nchar", "varchar", "nvarchar", "text"))  # noqa: SLF001
        check("model knows the text columns", ("dbo.items", "mark", "fixed") in texts_found
              and ("dbo.items", "item", "var") in texts_found, repr(texts_found))

        # rights below the database level
        for given in ("INSERT ON dbo.items", "UPDATE ON dbo.items(amount)", "DELETE ON dbo.codes", "ALTER ON dbo.items",
                      "INSERT ON SCHEMA::dbo", "EXECUTE ON SCHEMA::dbo"):
            sqlsrv._admin(f"GRANT {given} TO {sqlsrv.READER}", DB)  # noqa: SLF001
            status = connect(["dbo.items"]).test_connection()
            check("refused with " + given, not status.ok and status.error_code == "WRITE_PERMISSION",
                  f"{status.ok} {status.error_code}")
            sqlsrv._admin(f"REVOKE {given} TO {sqlsrv.READER}", DB)  # noqa: SLF001
        status = connect(["dbo.items"]).test_connection()
        check("accepted again after the grants are taken back", status.ok, str(status.message))
    print(f"EXACT {len(FAILED)} failed", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
