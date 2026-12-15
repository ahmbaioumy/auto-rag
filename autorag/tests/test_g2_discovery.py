"""WO-G2-DISC S2: structure scan (SQLite vs answer key, SQL Server catalog via fake executor, leak safety)."""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from autorag.engine import discovery
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.sql_connector import (
    ConnectorSecurityError,
    ReadOnlySqlConnector,
    SqliteCatalogReader,
    _ProbeResult,
)
from autorag.engine.sql_guard import SqlSafetyError, validate_and_bound_sql
from autorag.tests.fixtures.g2_discovery import G2Sqlite, build_g2_sqlite

_FIX = Path(__file__).parent / "fixtures"
_KEYS = {"base": "g2_answer_key.json", "renamed": "g2_answer_key_renamed.json"}
_SVC = ConfigService()


def _key(variant: str) -> dict[str, Any]:
    return json.loads((_FIX / _KEYS[variant]).read_text(encoding="utf-8"))


def _cfg(*, auto: dict[str, Any] | None = None, auth: dict[str, Any] | None = None, sql_server: bool = False) -> EngineConfig:
    cfg = _SVC.load()
    upd: dict[str, Any] = {}
    if auto:
        upd["auto_build"] = cfg.auto_build.model_copy(update=auto)
    if auth:
        upd["auth"] = cfg.auth.model_copy(update=auth)
    if sql_server:
        upd["sources"] = cfg.sources.model_copy(update={"sql_server_enabled": True})
    return cfg.model_copy(update=upd)


def _key_cfg(key: dict[str, Any], **extra: Any) -> EngineConfig:
    return _cfg(
        auto={"excluded_tables": key["excluded_tables"], **extra},
        auth={"users_table": key["users_table"]},
    )


def _attached_connector(
    g2: G2Sqlite, allowed: list[str], cfg: EngineConfig, store: AuditStore | None = None
) -> ReadOnlySqlConnector:
    main_uri = f"{g2.main_path.resolve().as_uri()}?mode=ro"
    ext_uri = f"{g2.ext_path.resolve().as_uri()}?mode=ro"

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(main_uri, uri=True)
        conn.execute("ATTACH DATABASE ? AS " + '"' + g2.ext_alias + '"', (ext_uri,))
        return conn

    engine = create_engine("sqlite://", creator=_connect, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _ro(dbapi_conn: Any, record: Any) -> None:
        record.info["sqlite_uri_mode_ro"] = True
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        cur.close()

    return ReadOnlySqlConnector(
        engine=engine,
        dialect="sqlite",
        allowed_tables=allowed,
        config=cfg,
        egress_guard=EgressGuard.from_config(cfg, config_service=_SVC),
        config_service=_SVC,
        audit_store=store,
    )


def _sqlite_scan(
    g2: G2Sqlite, cfg: EngineConfig, store: AuditStore | None = None, **kw: Any
) -> discovery.Snapshot:
    catalog = _attached_connector(g2, [], cfg, store)
    return discovery.scan(
        catalog,
        data_connector_factory=lambda allowed: _attached_connector(g2, list(allowed), cfg, store),
        config_service=_SVC,
        config=cfg,
        audit_store=store,
        **kw,
    )


def _col_map(snap: discovery.Snapshot) -> dict[tuple[str, str], Any]:
    return {(t.name, c.name): c for t in snap.tables for c in t.columns}


class SqliteScanTests(unittest.TestCase):
    def _run(self, variant: str) -> tuple[discovery.Snapshot, dict[str, Any]]:
        key = _key(variant)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        g2 = build_g2_sqlite(Path(tmp.name) / "g2.db", variant)
        return _sqlite_scan(g2, _key_cfg(key)), key

    def _check_against_key(self, variant: str) -> None:
        snap, key = self._run(variant)
        hidden = set(key["excluded_tables"]) | {key["users_table"]}
        want = {t["name"] for t in key["tables"] if t["name"] not in hidden}
        self.assertEqual({t.name for t in snap.tables}, want)
        self.assertEqual({v.name for v in snap.views}, {v["name"] for v in key["views"]})
        cols = _col_map(snap)
        for t in key["tables"]:
            if t["name"] in hidden:
                continue
            tinfo = next(x for x in snap.tables if x.name == t["name"])
            self.assertEqual(tinfo.primary_key, tuple(t["primary_key"] or ()), t["name"])
            self.assertEqual(tinfo.row_count, t["row_count"], t["name"])
            for c in t["columns"]:
                self.assertIn((t["name"], c["name"]), cols)
                self.assertEqual(cols[(t["name"], c["name"])].nullable, c["nullable"], (t["name"], c["name"]))
        fk_key = {
            (f["table"], tuple(f["columns"]), f["ref_table"], tuple(f["ref_columns"]))
            for f in key["foreign_keys"]
        }
        fk_got = {(f.table, f.columns, f.ref_table, f.ref_columns) for f in snap.foreign_keys}
        self.assertEqual(fk_got, fk_key)
        want_sens = {(s["table"], s["column"]) for s in key["sensitive_set"] if s["table"] not in hidden}
        got_sens = {k for k, c in cols.items() if c.sensitive}
        self.assertEqual(got_sens, want_sens)
        types = {b.reason_id for b in snap.blind_spots}
        needed = set(key["expected_blind_spots"]["sqlite"]) - {"relationship_label_items"}
        self.assertTrue(needed <= types, needed - types)
        self.assertNotIn("view_definition_unreadable", types)
        blob = snap.model_dump_json()
        absent = key["names_must_be_absent_from_outputs"]
        for ident in absent["tables"] + absent["columns"]:
            self.assertIsNone(re.search(rf"(?<![A-Za-z0-9_]){re.escape(ident)}(?![A-Za-z0-9_])", blob), ident)

    def test_base_variant_matches_answer_key(self) -> None:
        self._check_against_key("base")

    def test_renamed_variant_matches_answer_key(self) -> None:
        self._check_against_key("renamed")

    def test_opaque_ids_hidden_unless_key_and_no_values_in_output(self) -> None:
        snap, _ = self._run("base")
        cols = _col_map(snap)
        self.assertTrue(cols[("contact", "cust_ref")].sensitive)
        self.assertFalse(cols[("fact_events", "item_id")].sensitive)
        blob = snap.model_dump_json()
        for needle in ("@example.invalid", "$2b$", "+1-555-0100"):
            self.assertNotIn(needle, blob)
        self.assertIsNone(cols[("contact", "email")].min_value)

    def test_samples_ordered_by_pk_masked_and_no_pk_flagged(self) -> None:
        snap, _ = self._run("base")
        events = next(t for t in snap.tables if t.name == "fact_events")
        self.assertTrue(events.samples)
        contact = next(t for t in snap.tables if t.name == "contact")
        for row in contact.samples:
            self.assertNotIn("email", row)
        flagged = [b for b in snap.blind_spots if b.reason_id == "unstable_sample_order"]
        self.assertTrue(any(b.table == "import_log" for b in flagged))
        imp = next(t for t in snap.tables if t.name == "import_log")
        self.assertEqual(imp.samples, [])

    def test_profile_numbers(self) -> None:
        snap, _ = self._run("base")
        c = _col_map(snap)[("fact_events", "amount")]
        self.assertIsNotNone(c.min_value)
        self.assertGreaterEqual(c.fill_rate, 0.0)
        self.assertLessEqual(c.fill_rate, 1.0)
        self.assertGreater(c.distinct_count, 1)

    def test_query_budget_limit_reached(self) -> None:
        key = _key("base")
        with tempfile.TemporaryDirectory() as tmp:
            g2 = build_g2_sqlite(Path(tmp) / "g2.db")
            snap = _sqlite_scan(g2, _key_cfg(key, max_discovery_queries=50))
        self.assertIn("limit_reached", {b.reason_id for b in snap.blind_spots})
        self.assertLessEqual(snap.queries_used, 50)

    def test_phase2_cannot_reach_users_or_excluded_tables(self) -> None:
        key = _key("base")
        seen: list[list[str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            g2 = build_g2_sqlite(Path(tmp) / "g2.db")
            cfg = _key_cfg(key)

            def factory(allowed: Any) -> ReadOnlySqlConnector:
                seen.append(list(allowed))
                return _attached_connector(g2, list(allowed), cfg)

            discovery.scan(_attached_connector(g2, [], cfg), data_connector_factory=factory, config_service=_SVC, config=cfg)
            self.assertTrue(seen and seen[0])
            for allowed in seen:
                self.assertNotIn("app_users", allowed)
                self.assertNotIn("ops_scratch", allowed)
            conn = _attached_connector(g2, seen[0], cfg)
            self.assertTrue(conn.test_connection().ok)
            for bad in ("app_users", "ops_scratch"):
                with self.assertRaises(SqlSafetyError):
                    conn.execute_query(f"SELECT * FROM {bad}")

    def test_snapshot_written_when_output_dir_set(self) -> None:
        key = _key("base")
        with tempfile.TemporaryDirectory() as tmp:
            g2 = build_g2_sqlite(Path(tmp) / "g2.db")
            out = Path(tmp) / "out"
            cfg = _key_cfg(key)
            cfg = cfg.model_copy(update={"discovery": cfg.discovery.model_copy(update={"output_dir": str(out)})})
            _sqlite_scan(g2, cfg)
            name = _SVC.engine_setting("discovery_catalog", "snapshot_filename")
            data = json.loads((out / name).read_text(encoding="utf-8"))
            self.assertIn("tables", data)


class SqliteCatalogReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "q.db"
        conn = sqlite3.connect(self.path)
        conn.execute('CREATE TABLE "we""ird" (id INTEGER PRIMARY KEY, "co""l" TEXT)')
        conn.execute('CREATE TABLE child (id INTEGER PRIMARY KEY, p INTEGER REFERENCES "we""ird"(id))')
        conn.commit()
        conn.close()
        self.conn = ReadOnlySqlConnector.for_sqlite(self.path, allowed_tables=[], config_service=_SVC)
        self.assertTrue(self.conn.test_connection().ok)
        self.reader = SqliteCatalogReader(self.conn)

    def test_table_name_with_quote_is_quoted_not_injected(self) -> None:
        self.assertEqual([c.name for c in self.reader.list_columns('we"ird')], ["id", 'co"l'])
        self.assertEqual(self.reader.list_foreign_keys("child")[0].ref_table, 'we"ird')
        self.assertEqual(self.reader.list_columns('we"ird); DROP TABLE child; --'), [])
        self.assertEqual(len(self.reader.list_columns("child")), 2)

    def test_other_pragma_raises(self) -> None:
        for name in ("writable_schema", "journal_mode", "user_version", "table_xinfo"):
            with self.assertRaises(ConnectorSecurityError):
                self.reader._pragma(name, "main", "child")  # noqa: SLF001

    def test_write_fails_through_reader_path(self) -> None:
        with self.assertRaises(Exception):
            self.reader._run('CREATE TABLE "zz" (x INTEGER)', "write")  # noqa: SLF001

    def test_reader_audits_counts_only(self) -> None:
        store = AuditStore(Path(self.tmp.name) / "audit.db")
        conn = ReadOnlySqlConnector.for_sqlite(self.path, allowed_tables=[], config_service=_SVC, audit_store=store)
        self.assertTrue(conn.test_connection().ok)
        SqliteCatalogReader(conn).list_objects()
        blob = (Path(self.tmp.name) / "audit.db").read_bytes().decode("latin-1")
        self.assertIn("discovery_catalog_read", blob)
        self.assertNotIn("we\"ird", blob)


# ----------------------------------------------------------------------------------------------
# SQL Server catalog via a fake executor (hand-written catalog rows)
# ----------------------------------------------------------------------------------------------
_SECRET_EMAIL = "leak.person@example.invalid"
_SECRET_PHONE = 15550100123
_SECRET_ID = "A1234567890"


class FakeTsql:
    """Answers catalog queries from hand-written rows; data queries from a small table dict."""

    def __init__(
        self,
        *,
        objects: list[dict[str, Any]],
        defs: dict[int, str | None],
        columns: dict[int, list[tuple[str, str, int]]],
        data: dict[str, list[dict[str, Any]]],
        denied: set[str] | None = None,
    ) -> None:
        self.objects, self.defs, self.columns, self.data = objects, defs, columns, data
        self.denied = denied or set()
        self.statements: list[str] = []
        self.users_touched = False
        self.fk_rows: list[dict[str, Any]] = []
        self.idx_rows: list[dict[str, Any]] = []
        self.ext_rows: list[dict[str, Any]] = []
        self.cnt_rows: list[dict[str, Any]] = []

    def _probe(self) -> _ProbeResult:
        return _ProbeResult(ok=True, read_only_enforced=True, principal_checked=True)

    def close(self) -> None:
        return None

    @staticmethod
    def _page(rows: list[dict[str, Any]], sql: str, key: str) -> list[dict[str, Any]]:
        top = int(re.search(r"TOP (\d+)", sql).group(1))  # type: ignore[union-attr]
        cur = int(re.search(r"(?:object_id|major_id) > (\d+)", sql).group(1))  # type: ignore[union-attr]
        return [r for r in rows if r[key] > cur][:top]

    def _execute(self, sql: str, params: Any, timeout: float, *, max_rows: int | None = None) -> list[dict[str, Any]]:
        self.statements.append(sql)
        low = sql.lower()
        if "sys.foreign_keys" in low:
            return self._page(self.fk_rows, sql, "oid")
        if "sys.index_columns" in low:
            return self._page(self.idx_rows, sql, "oid")
        if "sys.sql_modules" in low:
            return self._page([{"oid": o, "def": d} for o, d in sorted(self.defs.items())], sql, "oid")
        if "sys.extended_properties" in low:
            return self._page(self.ext_rows, sql, "oid")
        if "sys.partitions" in low:
            return self._page(self.cnt_rows, sql, "oid")
        if "sys.types" in low:
            rows = [
                {"oid": o, "cid": cid, "nm": n, "tp": tp, "nul": 1}
                for o, cols in sorted(self.columns.items())
                for n, tp, cid in cols
            ]
            return self._page(rows, sql, "oid")
        if "sys.schemas" in low:
            return self._page(self.objects, sql, "oid")
        return self._data(sql)

    def _data(self, sql: str) -> list[dict[str, Any]]:
        m = re.search(r"FROM \[(\w+)\]\.\[(\w+)\]", sql)
        assert m, sql
        table = m.group(2)
        if table in ("app_users", "ops_scratch"):
            self.users_touched = True
        for col in re.findall(r"\[(\w+)\]", sql):
            if col in self.denied:
                raise RuntimeError(f"The SELECT permission was denied on the column '{col}' value {_SECRET_EMAIL}")
        rows = self.data[table]
        if "COUNT(*) AS n" in sql:
            out: dict[str, Any] = {"n": len(rows)}
            for col, i in re.findall(r"COUNT\(\[(\w+)\]\) AS c(\d+)", sql):
                vals = [r[col] for r in rows if r[col] is not None]
                out[f"c{i}"] = len(vals)
                out[f"d{i}"] = len(set(vals))
            return [out]
        if "MIN(" in sql:
            out = {}
            for col, i in re.findall(r"MIN\(\[(\w+)\]\) AS lo(\d+)", sql):
                vals = [r[col] for r in rows if r[col] is not None]
                out[f"lo{i}"], out[f"hi{i}"] = min(vals), max(vals)
            return [out]
        m = re.search(r"COUNT\(\[(\w+)\]\) AS c\b", sql)
        if m:
            return [{"c": len([r for r in rows if r[m.group(1)] is not None])}]
        top = int(re.search(r"TOP (\d+)", sql).group(1))  # type: ignore[union-attr]
        sel = re.search(r"SELECT TOP \d+ (.*?) FROM", sql).group(1)  # type: ignore[union-attr]
        names = re.findall(r"\[(\w+)\]", sel)
        if "IS NULL" in sql:
            return [{names[0]: r[names[0]]} for r in rows if r[names[0]] is not None][:top]
        return [{n: r[n] for n in names} for r in rows][:top]


def _tsql_world() -> FakeTsql:
    objs = [
        {"oid": 10, "sch": "dbo", "nm": "orders", "typ": "U"},
        {"oid": 20, "sch": "dbo", "nm": "cust", "typ": "U"},
        {"oid": 30, "sch": "dbo", "nm": "app_users", "typ": "U"},
        {"oid": 31, "sch": "dbo", "nm": "ops_scratch", "typ": "U"},
        {"oid": 40, "sch": "dbo", "nm": "v_readable", "typ": "V"},
        {"oid": 41, "sch": "dbo", "nm": "v_blocked", "typ": "V"},
        {"oid": 50, "sch": "dbo", "nm": "usp_count", "typ": "P"},
    ]
    cols = {
        10: [("order_id", "int", 1), ("cust_id", "int", 2), ("amount", "decimal", 3), ("phone_big", "bigint", 4)],
        20: [("cust_id", "int", 1), ("email", "nvarchar", 2), ("note", "nvarchar", 3), ("secretcol", "int", 4)],
        30: [("user_id", "int", 1), ("password_hash", "nvarchar", 2)],
        31: [("scratch_id", "int", 1)],
        40: [("order_id", "int", 1)],
        41: [("x", "int", 1)],
    }
    defs = {
        40: f"CREATE VIEW dbo.v_readable AS SELECT order_id FROM dbo.orders WHERE note = '{_SECRET_EMAIL}'",
        41: None,
        50: f"CREATE PROCEDURE dbo.usp_count AS SELECT COUNT(*) FROM dbo.orders -- id {_SECRET_ID}",
    }
    data = {
        "orders": [
            {"order_id": i, "cust_id": 1 + i % 3, "amount": 10 * i, "phone_big": _SECRET_PHONE + i}
            for i in range(1, 21)
        ],
        "cust": [
            {"cust_id": i, "email": f"p{i}@example.invalid", "note": f"n{i}", "secretcol": i} for i in range(1, 11)
        ],
        "app_users": [{"user_id": 1, "password_hash": "x"}],
        "ops_scratch": [{"scratch_id": 1}],
    }
    fake = FakeTsql(objects=objs, defs=defs, columns=cols, data=data, denied={"secretcol"})
    fake.idx_rows = [
        {"oid": 10, "iid": 1, "nm": "pk_orders", "pk": 1, "uq": 1, "uc": 0, "ko": 1, "cn": "order_id"},
        {"oid": 20, "iid": 1, "nm": "pk_cust", "pk": 1, "uq": 1, "uc": 0, "ko": 1, "cn": "cust_id"},
        {"oid": 20, "iid": 2, "nm": "ix_note", "pk": 0, "uq": 0, "uc": 0, "ko": 1, "cn": "note"},
    ]
    fake.fk_rows = [
        {"fid": 900, "oid": 10, "roid": 20, "dis": 0, "nt": 0, "ord": 1, "pcn": "cust_id", "rcn": "cust_id"},
    ]
    fake.ext_rows = [
        {"oid": 10, "cid": 0, "txt": f"Order header. Contact {_SECRET_EMAIL}"},
        {"oid": 10, "cid": 3, "txt": "Amount in units."},
    ]
    fake.cnt_rows = [{"oid": 10, "cnt": 20}, {"oid": 20, "cnt": 10}]
    return fake


def _tsql_scan(fake: FakeTsql, cfg: EngineConfig, store: AuditStore | None = None, **kw: Any) -> discovery.Snapshot:
    guard = EgressGuard.from_config(cfg, config_service=_SVC)
    tables = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]

    def make(allowed: Any) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector(
            dialect="tsql",
            allowed_tables=list(allowed),
            config=cfg,
            egress_guard=guard,
            config_service=_SVC,
            audit_store=store,
            executor=fake,
        )

    return discovery.scan(
        make(tables), data_connector_factory=make, config_service=_SVC, config=cfg, audit_store=store, **kw
    )


class SqlServerCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True)

    def test_every_planned_catalog_statement_passes_the_guard(self) -> None:
        stmts = discovery.sqlserver_catalog_statements(page_rows=1000, cursor=0)
        self.assertGreaterEqual(len(stmts), 7)
        allowed = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]
        for name, sql in stmts.items():
            self.assertNotIn("OBJECT_ID(", sql.upper(), name)
            self.assertNotIn("SCHEMA_NAME(", sql.upper(), name)
            self.assertNotIn("N'", sql, name)
            validate_and_bound_sql(sql, allowed_tables=allowed, config=self.cfg, dialect="tsql", config_service=_SVC)

    def test_parse_and_blind_spots_from_hand_written_rows(self) -> None:
        fake = _tsql_world()
        snap = _tsql_scan(fake, self.cfg)
        self.assertEqual({t.name for t in snap.tables}, {"orders", "cust"})
        self.assertEqual({v.name for v in snap.views}, {"v_readable", "v_blocked"})
        self.assertEqual({p.name for p in snap.procedures}, {"usp_count"})
        orders = next(t for t in snap.tables if t.name == "orders")
        self.assertEqual(orders.primary_key, ("order_id",))
        self.assertEqual(orders.row_count, 20)
        self.assertIsNotNone(orders.comment)
        self.assertEqual(
            [(f.table, f.columns, f.ref_table) for f in snap.foreign_keys], [("orders", ("cust_id",), "cust")]
        )
        types = {b.reason_id for b in snap.blind_spots}
        for needed in (
            "standing_visibility_limit",
            "view_definition_unreadable",
            "column_not_readable",
            "missing_comment",
            "sensitive_column_hidden",
        ):
            self.assertIn(needed, types)
        cols = _col_map(snap)
        self.assertTrue(cols[("orders", "phone_big")].sensitive)
        self.assertIsNone(cols[("orders", "phone_big")].min_value)
        self.assertTrue(cols[("cust", "email")].sensitive)
        self.assertFalse(cols[("orders", "amount")].sensitive)
        self.assertEqual(cols[("orders", "amount")].min_value, 10)
        self.assertEqual(cols[("orders", "amount")].max_value, 200)
        self.assertTrue(cols[("cust", "secretcol")].unreadable)
        self.assertFalse(fake.users_touched)
        self.assertTrue(any("COUNT(" in s and "secretcol" in s for s in fake.statements))

    def test_all_executed_statements_pass_the_guard_again(self) -> None:
        fake = _tsql_world()
        _tsql_scan(fake, self.cfg)
        allowed = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")] + [
            "dbo.orders",
            "dbo.cust",
        ]
        for sql in fake.statements:
            validate_and_bound_sql(sql, allowed_tables=allowed, config=self.cfg, dialect="tsql", config_service=_SVC)

    def test_truncation_flag_when_one_object_fills_a_page(self) -> None:
        fake = _tsql_world()
        fake.columns[10] = [(f"c{i}", "int", i + 1) for i in range(12)]
        fake.data["orders"] = [{f"c{i}": r for i in range(12)} for r in range(1, 5)]
        snap = _tsql_scan(fake, self.cfg, catalog_page_rows=5)
        self.assertIn("scan_possibly_incomplete", {b.reason_id for b in snap.blind_spots})

    def test_paging_does_not_lose_objects(self) -> None:
        fake = _tsql_world()
        snap = _tsql_scan(fake, self.cfg, catalog_page_rows=5)
        self.assertEqual({t.name for t in snap.tables}, {"orders", "cust"})
        object_queries = [s for s in fake.statements if "sys.schemas" in s.lower() and "sys.sql_modules" not in s.lower()]
        self.assertGreater(len(object_queries), 1)

    def test_leak_injection_no_sensitive_value_anywhere(self) -> None:
        fake = _tsql_world()
        with tempfile.TemporaryDirectory() as tmp:
            store = AuditStore(Path(tmp) / "audit.db")
            stream = io.StringIO()
            handler = logging.StreamHandler(stream)
            root = logging.getLogger()
            old = root.level
            root.addHandler(handler)
            root.setLevel(logging.DEBUG)
            try:
                snap = _tsql_scan(fake, self.cfg, store)
            finally:
                root.removeHandler(handler)
                root.setLevel(old)
            audit_blob = (Path(tmp) / "audit.db").read_bytes().decode("latin-1")
            blob = snap.model_dump_json()
            for secret in (_SECRET_EMAIL, str(_SECRET_PHONE), str(_SECRET_PHONE + 20), _SECRET_ID, "p1@example.invalid"):
                self.assertNotIn(secret, blob, secret)
                self.assertNotIn(secret, audit_blob, secret)
                self.assertNotIn(secret, stream.getvalue(), secret)
            self.assertNotIn("permission was denied", blob)
            self.assertNotIn("permission was denied", audit_blob)


class EngineBoundaryTests(unittest.TestCase):
    def test_engine_never_reads_the_answer_key(self) -> None:
        engine_dir = Path(__file__).resolve().parents[1] / "engine"
        for py in engine_dir.rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            self.assertNotIn("g2_answer_key", text, py.name)
            self.assertNotIn("fixtures", text, py.name)


if __name__ == "__main__":
    unittest.main()
