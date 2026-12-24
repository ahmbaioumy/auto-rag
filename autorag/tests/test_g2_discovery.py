"""WO-G2-DISC S2: structure scan (SQLite vs answer key, SQL Server catalog via fake executor, leak safety)."""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from autorag.engine import discovery
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig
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


def _mini_world(tmp: str, main_sql: list[str], ext_sql: list[str] | None = None) -> Any:
    main, ext = Path(tmp) / "m.db", Path(tmp) / "e.db"
    for path, stmts in ((main, main_sql), (ext, ext_sql or [])):
        conn = sqlite3.connect(path)
        for stmt in stmts:
            conn.execute(stmt)
        conn.commit()
        conn.close()
    return types.SimpleNamespace(main_path=main, ext_path=ext, ext_alias="ext")


def _inserts(table: str, rows: list[tuple[Any, ...]]) -> list[str]:
    return [f"INSERT INTO {table} VALUES ({', '.join(repr(v) for v in row)})" for row in rows]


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

    def test_sample_rows_follow_the_admin_key_and_no_internal_key_remains(self) -> None:
        key = _key("base")
        counts = []
        for n in (2, 4):
            with tempfile.TemporaryDirectory() as tmp:
                g2 = build_g2_sqlite(Path(tmp) / "g2.db")
                snap = _sqlite_scan(g2, _key_cfg(key, sample_rows_shown=n))
            counts.append(len(next(t for t in snap.tables if t.name == "fact_events").samples))
        self.assertEqual(counts, [2, 4])
        path = Path(__file__).resolve().parents[1] / "config" / "g1_config.yaml"
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertNotIn("sample_rows", raw["discovery_catalog"])

    def test_profiling_runs_over_a_capped_subquery_and_flags_capped_tables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = _mini_world(
                tmp,
                ["CREATE TABLE big (id INTEGER PRIMARY KEY, v INTEGER)", "CREATE TABLE small (id INTEGER PRIMARY KEY, v INTEGER)"]
                + _inserts("big", [(i, i) for i in range(1, 31)])
                + _inserts("small", [(i, i) for i in range(1, 6)]),
            )
            snap = _sqlite_scan(world, _cfg(auto={"profile_sample_rows": 10}))
            capped = {b.table for b in snap.blind_spots if b.reason_id == "profiling_capped"}
            self.assertEqual(capped, {"big"})
            big = next(t for t in snap.tables if t.name == "big")
            self.assertEqual(next(c for c in big.columns if c.name == "v").distinct_count, 10)
            snap_default = _sqlite_scan(world, _cfg())
            self.assertNotIn("profiling_capped", {b.reason_id for b in snap_default.blind_spots})

    def test_same_table_name_in_two_schemas_keeps_separate_keys(self) -> None:
        main_codes = [(i, f"AB{1000 + i}") for i in range(1, 9)]
        ext_codes = [(f"ZY{9000 + i}", f"north{'x' * i}") for i in range(1, 9)]
        with tempfile.TemporaryDirectory() as tmp:
            world = _mini_world(
                tmp,
                ["CREATE TABLE dup (id INTEGER PRIMARY KEY, code TEXT)"] + _inserts("dup", main_codes),
                ["CREATE TABLE dup (code TEXT PRIMARY KEY, label TEXT)"] + _inserts("dup", ext_codes),
            )
            snap = _sqlite_scan(world, _cfg())
        by = {(t.schema_name, t.name, c.name): c for t in snap.tables for c in t.columns}
        self.assertTrue(by[("main", "dup", "code")].sensitive)
        self.assertFalse(by[("ext", "dup", "code")].sensitive)

    def test_tables_with_only_hidden_columns_leave_the_data_connection(self) -> None:
        seen: list[list[str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            world = _mini_world(
                tmp,
                ["CREATE TABLE sec_only (email TEXT, password TEXT)", "CREATE TABLE ok_t (id INTEGER PRIMARY KEY, n INTEGER)"]
                + _inserts("sec_only", [(f"a{i}@example.invalid", f"pw{i}") for i in range(1, 9)])
                + _inserts("ok_t", [(i, i * 10) for i in range(1, 9)]),
            )
            cfg = _cfg()

            def factory(allowed: Any) -> ReadOnlySqlConnector:
                seen.append(list(allowed))
                return _attached_connector(world, list(allowed), cfg)

            discovery.scan(_attached_connector(world, [], cfg), data_connector_factory=factory, config_service=_SVC, config=cfg)
        self.assertIn("sec_only", seen[0])
        self.assertNotIn("sec_only", seen[-1])
        self.assertIn("ok_t", seen[-1])

    def test_catalog_connector_with_a_user_table_allowlist_is_refused(self) -> None:
        key = _key("base")
        with tempfile.TemporaryDirectory() as tmp:
            g2 = build_g2_sqlite(Path(tmp) / "g2.db")
            cfg = _key_cfg(key)
            with self.assertRaises(ConfigError):
                discovery.scan(
                    _attached_connector(g2, ["fact_events"], cfg),
                    data_connector_factory=lambda allowed: _attached_connector(g2, list(allowed), cfg),
                    config_service=_SVC,
                    config=cfg,
                )
            phase_one = _attached_connector(g2, [], cfg)
            self.assertTrue(phase_one.test_connection().ok)
            with self.assertRaises(SqlSafetyError):
                phase_one.execute_query("SELECT * FROM fact_events")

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
        with self.assertRaisesRegex(Exception, r"(?i)read.?only"):
            self.reader._run('CREATE TABLE "zz" (x INTEGER)', "write")  # noqa: SLF001

    def test_master_table_and_schema_pragma_come_from_a_fixed_allowlist(self) -> None:
        for setting, bad in (("sqlite_master_table", "sqlite_master; DROP TABLE child"), ("sqlite_schema_pragma", "writable_schema")):

            class _BadSvc(ConfigService):
                def engine_setting(self, section: str, name: str) -> Any:
                    if name == setting:
                        return bad
                    return super().engine_setting(section, name)

            conn = ReadOnlySqlConnector.for_sqlite(self.path, allowed_tables=[], config_service=_BadSvc())
            self.assertTrue(conn.test_connection().ok)
            with self.assertRaises(ConnectorSecurityError):
                SqliteCatalogReader(conn)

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
        self.fail_when: Any = None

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
        if self.fail_when is not None and self.fail_when(sql):
            raise RuntimeError(f"driver failure with value {_SECRET_EMAIL}")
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
        cap = re.search(r"FROM \(SELECT TOP (\d+) ", sql)
        if cap:
            rows = rows[: int(cap.group(1))]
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
        if " IS NULL" in sql:
            wcols = re.findall(r"NOT \[(\w+)\] IS NULL", sql)
            return [{n: r[n] for n in names} for r in rows if any(r[w] is not None for w in wcols)][:top]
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
        20: [
            ("cust_id", "int", 1),
            ("email", "nvarchar", 2),
            ("note", "nvarchar", 3),
            ("secretcol", "int", 4),
            ("ref_code", "nvarchar", 5),
            ("rare", "nvarchar", 6),
        ],
        30: [("user_id", "int", 1), ("password_hash", "nvarchar", 2)],
        31: [("scratch_id", "int", 1)],
        40: [("order_id", "int", 1)],
        41: [("x", "int", 1)],
    }
    defs = {
        40: f"CREATE VIEW dbo.v_readable AS SELECT order_id FROM dbo.orders WHERE note = '{_SECRET_EMAIL}' AND ref = 'C000105'",
        41: None,
        50: f"CREATE PROCEDURE dbo.usp_count AS SELECT COUNT(*) FROM dbo.orders -- id {_SECRET_ID} ref C000107",
    }
    data = {
        "orders": [
            {"order_id": i, "cust_id": 1 + i % 3, "amount": 10 * i, "phone_big": _SECRET_PHONE + i}
            for i in range(1, 21)
        ],
        "cust": [
            {
                "cust_id": i,
                "email": f"p{i}@example.invalid",
                "note": f"n{i}",
                "secretcol": i,
                "ref_code": f"C0001{i:02d}",
                "rare": f"r{i}x" if i <= 3 else None,
            }
            for i in range(1, 11)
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
        {"oid": 20, "cid": 2, "txt": "Contact address, test account see C000103"},
    ]
    fake.cnt_rows = [{"oid": 10, "cnt": 20}, {"oid": 20, "cnt": 10}]
    return fake


def _tsql_scan(
    fake: FakeTsql,
    cfg: EngineConfig,
    store: AuditStore | None = None,
    seen: list[list[str]] | None = None,
    **kw: Any,
) -> discovery.Snapshot:
    guard = EgressGuard.from_config(cfg, config_service=_SVC)
    tables = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]

    def make(allowed: Any) -> ReadOnlySqlConnector:
        if seen is not None:
            seen.append(list(allowed))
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


class SqlServerFixRoundTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True)

    def _blob(self, snap: discovery.Snapshot) -> str:
        return snap.model_dump_json()

    def test_profile_aggregate_is_capped_and_capped_tables_are_flagged(self) -> None:
        fake = _tsql_world()
        cfg = _cfg(auto={"excluded_tables": ["ops_scratch"], "profile_sample_rows": 10}, auth={"users_table": "app_users"}, sql_server=True)
        snap = _tsql_scan(fake, cfg)
        aggregates = [s for s in fake.statements if "COUNT(*) AS n" in s]
        self.assertTrue(aggregates and all("SELECT TOP 10 " in s for s in aggregates), aggregates[:1])
        capped = {b.table for b in snap.blind_spots if b.reason_id == "profiling_capped"}
        self.assertIn("orders", capped)
        snap_default = _tsql_scan(_tsql_world(), self.cfg)
        self.assertNotIn("profiling_capped", {b.reason_id for b in snap_default.blind_spots})

    def test_known_values_of_hidden_columns_are_masked_in_comments_and_definitions(self) -> None:
        snap = _tsql_scan(_tsql_world(), self.cfg)
        blob = self._blob(snap)
        for code in ("C000103", "C000105", "C000107"):
            self.assertNotIn(code, blob, code)
        email_comment = next(c.comment for t in snap.tables if t.name == "cust" for c in t.columns if c.name == "email")
        self.assertIn("[hidden]", email_comment)

    def test_sensitive_columns_get_no_value_sample_and_no_distinct_count(self) -> None:
        fake = _tsql_world()
        snap = _tsql_scan(fake, self.cfg)
        cols = _col_map(snap)
        value_checks = [s for s in fake.statements if " IS NULL" in s]
        for hidden in ("email", "secretcol", "rare", "phone_big"):
            self.assertFalse(any(f"[{hidden}]" in s for s in value_checks), hidden)
        for key in (("cust", "email"), ("cust", "rare"), ("cust", "ref_code"), ("orders", "phone_big")):
            self.assertTrue(cols[key].sensitive, key)
            self.assertIsNone(cols[key].distinct_count, key)
        self.assertEqual(cols[("cust", "rare")].sensitive_reason, "too_few_values")

    def test_one_value_check_query_per_table(self) -> None:
        fake = _tsql_world()
        _tsql_scan(fake, self.cfg)
        for table in ("orders", "cust"):
            checks = [s for s in fake.statements if " IS NULL" in s and f"[dbo].[{table}]" in s]
            self.assertEqual(len(checks), 1, (table, checks))

    def test_phase_two_allowlist_drops_tables_with_only_hidden_columns(self) -> None:
        fake = _tsql_world()
        fake.objects.append({"oid": 60, "sch": "dbo", "nm": "tokens", "typ": "U"})
        fake.columns[60] = [("api_token", "nvarchar", 1), ("password_hash", "nvarchar", 2)]
        fake.data["tokens"] = [{"api_token": f"t{i}", "password_hash": f"h{i}"} for i in range(8)]
        seen: list[list[str]] = []
        _tsql_scan(fake, self.cfg, seen=seen)
        self.assertTrue(any("dbo.tokens" in a for a in seen[1:-1]))
        self.assertNotIn("dbo.tokens", seen[-1])
        self.assertIn("dbo.orders", seen[-1])

    def test_view_over_a_hidden_table_is_listed_by_name_only(self) -> None:
        fake = _tsql_world()
        fake.objects.append({"oid": 42, "sch": "dbo", "nm": "v_hidden", "typ": "V"})
        fake.columns[42] = [("scratch_id", "int", 1)]
        fake.defs[42] = "CREATE VIEW dbo.v_hidden AS SELECT scratch_id FROM dbo.ops_scratch"
        snap = _tsql_scan(fake, self.cfg)
        view = next(v for v in snap.views if v.name == "v_hidden")
        self.assertEqual(view.columns, [])
        self.assertIsNone(view.definition)
        self.assertIn("built_on_hidden_table", {b.reason_id for b in snap.blind_spots})
        blob = self._blob(snap)
        self.assertNotIn("scratch_id", blob)
        self.assertNotIn("ops_scratch", blob)

    def test_catalog_connection_with_extra_tables_is_refused(self) -> None:
        guard = EgressGuard.from_config(self.cfg, config_service=_SVC)
        base = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]
        fake = _tsql_world()

        def make(allowed: Any) -> ReadOnlySqlConnector:
            return ReadOnlySqlConnector(
                dialect="tsql", allowed_tables=list(allowed), config=self.cfg, egress_guard=guard,
                config_service=_SVC, executor=fake,
            )

        with self.assertRaises(ConfigError):
            discovery.scan(make(base + ["dbo.orders"]), data_connector_factory=make, config_service=_SVC, config=self.cfg)
        phase_one = make(base)
        self.assertTrue(phase_one.test_connection().ok)
        with self.assertRaises(SqlSafetyError):
            phase_one.execute_query("SELECT * FROM dbo.orders")

    def test_objects_query_failure_raises_a_plain_error_without_driver_text(self) -> None:
        fake = _tsql_world()
        fake.fail_when = lambda s: "FROM sys.objects AS o JOIN sys.schemas" in s
        with self.assertRaises(ConfigError) as cm:
            _tsql_scan(fake, self.cfg)
        self.assertNotIn(_SECRET_EMAIL, str(cm.exception))
        self.assertNotIn("driver failure", str(cm.exception))
        self.assertIn("RuntimeError", str(cm.exception))

    def test_value_check_failure_is_recorded_and_the_scan_continues(self) -> None:
        fake = _tsql_world()
        fake.fail_when = lambda s: " IS NULL" in s
        with tempfile.TemporaryDirectory() as tmp:
            store = AuditStore(Path(tmp) / "audit.db")
            snap = _tsql_scan(fake, self.cfg, store)
            audit_blob = (Path(tmp) / "audit.db").read_bytes().decode("latin-1")
        spots = [b for b in snap.blind_spots if b.reason_id == "value_check_failed"]
        self.assertTrue(spots and all(b.error_type == "RuntimeError" for b in spots))
        for blob in (self._blob(snap), audit_blob):
            self.assertNotIn(_SECRET_EMAIL, blob)
            self.assertNotIn("driver failure", blob)
        self.assertTrue(_col_map(snap)[("orders", "amount")].sensitive)

    def test_sample_failure_is_recorded_and_the_scan_continues(self) -> None:
        fake = _tsql_world()
        fake.fail_when = lambda s: "ORDER BY [order_id]" in s
        snap = _tsql_scan(fake, self.cfg)
        spots = [b for b in snap.blind_spots if b.reason_id == "sample_failed"]
        self.assertEqual([(b.table, b.error_type) for b in spots], [("orders", "RuntimeError")])
        self.assertEqual(next(t for t in snap.tables if t.name == "orders").samples, [])
        self.assertNotIn(_SECRET_EMAIL, self._blob(snap))


def _sparse_world() -> FakeTsql:
    fake = _tsql_world()
    fake.objects.append({"oid": 70, "sch": "dbo", "nm": "events", "typ": "U"})
    fake.columns[70] = [
        ("event_id", "int", 1),
        ("status", "nvarchar", 2),
        ("sparse_code", "nvarchar", 3),
        ("sparse_mail", "nvarchar", 4),
    ]
    fake.data["events"] = [
        {
            "event_id": i,
            "status": "open" if i % 2 else "closed",
            "sparse_code": f"C{700000 + i}" if 300 <= i < 310 else None,
            "sparse_mail": f"late{i}@example.invalid" if 400 <= i < 410 else None,
        }
        for i in range(1, 451)
    ]
    fake.idx_rows.append({"oid": 70, "iid": 1, "nm": "pk_events", "pk": 1, "uq": 1, "uc": 0, "ko": 1, "cn": "event_id"})
    return fake


class SparseColumnTests(unittest.TestCase):
    def _cfg(self, mask: bool) -> EngineConfig:
        cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True)
        return cfg.model_copy(update={"privacy": cfg.privacy.model_copy(update={"mask_customer_data": mask})})

    def test_columns_filled_only_after_the_batch_window_are_hidden_never_sampled(self) -> None:
        for mask in (True, False):
            fake = _sparse_world()
            snap = _tsql_scan(fake, self._cfg(mask))
            cols = _col_map(snap)
            for name in ("sparse_code", "sparse_mail"):
                self.assertTrue(cols[("events", name)].sensitive, (mask, name))
                self.assertIsNone(cols[("events", name)].distinct_count, (mask, name))
            self.assertFalse(cols[("events", "status")].sensitive)
            blob = snap.model_dump_json()
            for leak in ("C700300", "late400@example.invalid"):
                self.assertNotIn(leak, blob, (mask, leak))
            events = next(t for t in snap.tables if t.name == "events")
            for row in events.samples:
                self.assertNotIn("sparse_code", row)
                self.assertNotIn("sparse_mail", row)

    def test_follow_up_is_one_budgeted_query_per_short_column(self) -> None:
        fake = _sparse_world()
        _tsql_scan(fake, self._cfg(True))
        follow = [s for s in fake.statements if "[dbo].[events]" in s and " IS NULL" in s and "[status]" not in s]
        self.assertEqual(len(follow), 2, follow)

    def test_column_still_too_short_after_the_follow_up_is_too_few_values(self) -> None:
        fake = _sparse_world()
        for r in fake.data["events"]:
            if r["event_id"] >= 303:
                r["sparse_code"] = None
        snap = _tsql_scan(fake, self._cfg(True))
        self.assertEqual(_col_map(snap)[("events", "sparse_code")].sensitive_reason, "too_few_values")

    def test_budget_exhausted_before_the_follow_up_hides_the_column(self) -> None:
        seen_events = 0
        for budget in range(1, 80):
            cfg = self._cfg(True)
            cfg = cfg.model_copy(update={"auto_build": cfg.auto_build.model_copy(update={"max_discovery_queries": budget})})
            fake = _sparse_world()
            snap = _tsql_scan(fake, cfg)
            if not any("[dbo].[events]" in s and "COUNT(*) AS n" in s for s in fake.statements):
                continue
            seen_events += 1
            cols = _col_map(snap)
            for name in ("sparse_code", "sparse_mail"):
                self.assertTrue(cols[("events", name)].sensitive, (budget, name))
            self.assertNotIn("C700300", snap.model_dump_json(), budget)
            self.assertNotIn("late400@example.invalid", snap.model_dump_json(), budget)
        self.assertGreater(seen_events, 3)

    def test_short_sample_values_are_masked_in_comments_and_definitions(self) -> None:
        """S2-m2: a column that becomes too_few_values after its follow-up keeps its short sample in memory so the
        known-value masker hides it in table text (the pattern masker alone does not know opaque codes)."""
        for mask in (True, False):
            fake = _sparse_world()

            def shrink(sql: str, fake: FakeTsql = fake) -> bool:
                # the column looks filled (10 values) in the profile, but the follow-up read finds only 3 (data changed in between)
                if "TOP 200 [sparse_code]" in sql:
                    for r in fake.data["events"]:
                        if r["event_id"] >= 303:
                            r["sparse_code"] = None
                return False

            fake.fail_when = shrink
            fake.ext_rows.append({"oid": 70, "cid": 0, "txt": "Event log. Test code C700301 was seen once."})
            fake.ext_rows.append({"oid": 70, "cid": 3, "txt": "Legacy value C700302 kept for audit."})
            fake.objects.append({"oid": 71, "sch": "dbo", "nm": "v_events", "typ": "V"})
            fake.columns[71] = [("event_id", "int", 1)]
            fake.defs[71] = "CREATE VIEW dbo.v_events AS SELECT event_id FROM dbo.events WHERE sparse_code = 'C700300'"
            snap = _tsql_scan(fake, self._cfg(mask))
            self.assertEqual(_col_map(snap)[("events", "sparse_code")].sensitive_reason, "too_few_values", mask)
            blob = snap.model_dump_json()
            for leak in ("C700300", "C700301", "C700302"):
                self.assertNotIn(leak, blob, (mask, leak))


class NotCheckedTests(unittest.TestCase):
    """S2-m1: after a budget stop, columns that were never value-checked are hidden (`not_checked`), never shown as clean."""

    def _cfg(self, budget: int) -> EngineConfig:
        cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True)
        return cfg.model_copy(update={"auto_build": cfg.auto_build.model_copy(update={"max_discovery_queries": budget})})

    def test_every_column_is_checked_or_hidden_after_any_budget_stop(self) -> None:
        seen_not_checked = 0
        for budget in range(1, 60):
            snap = _tsql_scan(_sparse_world(), self._cfg(budget))
            spots = {(b.table, b.column) for b in snap.blind_spots if b.reason_id == "not_checked"}
            reasons = {b.reason_id for b in snap.blind_spots}
            hidden_now = 0
            for t in snap.tables:
                for c in t.columns:
                    self.assertTrue(c.checked or c.sensitive or c.unreadable, (budget, t.name, c.name))
                    if c.sensitive_reason == "not_checked":
                        hidden_now += 1
                        self.assertTrue(c.sensitive and not c.checked, (budget, t.name, c.name))
                        self.assertIn((t.name, c.name), spots, (budget, t.name, c.name))
                        self.assertIsNone(c.distinct_count)
                        self.assertIsNone(c.min_value)
                        self.assertTrue(all(c.name not in row for row in t.samples), (budget, t.name, c.name))
            self.assertEqual(len(spots), hidden_now, budget)
            if hidden_now:
                seen_not_checked += 1
                self.assertIn("limit_reached", reasons, budget)
        self.assertGreater(seen_not_checked, 3)

    def test_a_full_scan_has_no_unchecked_column(self) -> None:
        snap = _tsql_scan(_sparse_world(), self._cfg(5000))
        self.assertNotIn("not_checked", {b.reason_id for b in snap.blind_spots})
        for t in snap.tables:
            for c in t.columns:
                self.assertTrue(c.checked or c.unreadable, (t.name, c.name, c.sensitive_reason))

    def test_a_profile_that_fails_leaves_its_columns_hidden_as_not_checked(self) -> None:
        fake = _tsql_world()
        fake.fail_when = lambda s: "COUNT(*) AS n" in s and "[dbo].[cust]" in s
        snap = _tsql_scan(fake, _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True))
        cust = next(t for t in snap.tables if t.name == "cust")
        for c in cust.columns:
            self.assertTrue(c.checked or c.sensitive or c.unreadable, c.name)


class MaskKeyTests(unittest.TestCase):
    def test_mask_key_names_a_privacy_bool_default_true_and_scanner_follows_it(self) -> None:
        key = str(_SVC.engine_setting("discovery_catalog", "mask_config_key"))
        self.assertTrue(key.startswith("privacy."), key)
        kit = Path(__file__).resolve().parents[2] / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
        schema = yaml.safe_load((kit / "config" / "config.schema.yaml").read_text(encoding="utf-8"))
        entry = schema["privacy"][key.split(".", 1)[1]]
        self.assertEqual(entry["type"], "bool")
        self.assertIs(entry["default"], True)
        base = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]
        for value in (True, False):
            cfg = _cfg(sql_server=True)
            cfg = cfg.model_copy(update={"privacy": cfg.privacy.model_copy(update={key.split(".", 1)[1]: value})})
            guard = EgressGuard.from_config(cfg, config_service=_SVC)

            def make(allowed: Any, cfg: EngineConfig = cfg, guard: EgressGuard = guard) -> ReadOnlySqlConnector:
                return ReadOnlySqlConnector(
                    dialect="tsql", allowed_tables=list(allowed), config=cfg, egress_guard=guard,
                    config_service=_SVC, executor=_tsql_world(),
                )

            scanner = discovery._Scanner(make(base), make, _SVC, cfg, None, None)
            self.assertIs(scanner.mask_on, value)


class MessageWordingTests(unittest.TestCase):
    def test_wording_matches_what_the_scan_really_does(self) -> None:
        hidden = _SVC.get_message("MSG-DISC-BS-sensitive_column_hidden")
        self.assertNotIn("never read", hidden)
        self.assertIn("never shown", hidden)
        for rid in ("unstable_sample_order", "table_without_primary_key"):
            self.assertNotIn("may differ", _SVC.get_message(f"MSG-DISC-BS-{rid}"), rid)
        self.assertIn("no sample rows are shown", _SVC.get_message("MSG-DISC-BS-unstable_sample_order"))
        names = _SVC.get_message("MSG-DISC-BS-person_names_limit")
        self.assertNotIn("mark the column as sensitive", names)
        self.assertIn("extra sensitive column name words", names)

    def test_every_discovery_message_is_used_by_the_engine(self) -> None:
        kit = Path(__file__).resolve().parents[2] / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
        strings = yaml.safe_load((kit / "config" / "strings.en.yaml").read_text(encoding="utf-8"))
        engine = "".join(p.read_text(encoding="utf-8") for p in (Path(__file__).resolve().parents[1] / "engine").rglob("*.py"))
        for mid in strings:
            if str(mid).startswith("MSG-DISC-") and not str(mid).startswith("MSG-DISC-BS-"):
                self.assertIn(f'"{mid}"', engine, mid)
            elif str(mid).startswith("MSG-DISC-BS-"):
                self.assertIn(f'"{str(mid)[len("MSG-DISC-BS-"):]}"', engine, mid)


class UniqueIndexKeyTests(unittest.TestCase):
    """S1b m3: a unique index is a key like a unique constraint; a filtered / partial / expression one is not."""

    def _scan(self, extra: list[str]) -> discovery.Snapshot:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        sql = [
            "CREATE TABLE t (id INTEGER PRIMARY KEY, code TEXT NOT NULL, region TEXT, pair_a INTEGER, pair_b INTEGER, cons TEXT UNIQUE)",
            *extra,
        ]
        return _sqlite_scan(_mini_world(tmp.name, sql), _cfg())

    def test_sqlite_unique_index_counts_as_a_key_and_partial_or_expression_ones_do_not(self) -> None:
        snap = self._scan(
            [
                "CREATE UNIQUE INDEX ux_code ON t (code)",
                "CREATE UNIQUE INDEX ux_pair ON t (pair_a, pair_b)",
                "CREATE UNIQUE INDEX ux_region_partial ON t (region) WHERE region IS NOT NULL",
                "CREATE UNIQUE INDEX ux_expr ON t (lower(region))",
                "CREATE INDEX ix_plain ON t (pair_a)",
            ]
        )
        t = snap.tables[0]
        self.assertEqual(sorted(t.unique_keys), sorted([("cons",), ("code",), ("pair_a", "pair_b")]))
        self.assertEqual(len(t.unique_keys), len(set(t.unique_keys)))

    def test_sqlite_catalog_reader_flags_partial_and_expression_indexes(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "k.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, code TEXT, region TEXT)")
        conn.execute("CREATE UNIQUE INDEX ux_code ON t (code)")
        conn.execute("CREATE UNIQUE INDEX ux_part ON t (region) WHERE region IS NOT NULL")
        conn.execute("CREATE UNIQUE INDEX ux_expr ON t (lower(region))")
        conn.commit()
        conn.close()
        ro = ReadOnlySqlConnector.for_sqlite(path, allowed_tables=[], config_service=_SVC)
        self.assertTrue(ro.test_connection().ok)
        keys = SqliteCatalogReader(ro).list_keys("t")
        self.assertEqual([(k.kind, k.columns) for k in keys if k.kind == "unique"], [("unique", ("code",))])

    def _fake_with_unique_rows(self, rows: list[dict[str, Any]]) -> discovery.Snapshot:
        cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True)
        fake = _tsql_world()
        fake.idx_rows += rows
        return _tsql_scan(fake, cfg)

    def test_sqlserver_unique_index_counts_and_a_filtered_one_does_not(self) -> None:
        base = {"oid": 10, "pk": 0, "uc": 0, "ko": 1}
        snap = self._fake_with_unique_rows(
            [
                {**base, "iid": 2, "nm": "ux_phone_big", "uq": 1, "hf": 0, "dis": 0, "hyp": 0, "cn": "phone_big"},
                {**base, "iid": 3, "nm": "ux_amount", "uq": 1, "hf": 1, "dis": 0, "hyp": 0, "cn": "amount"},
                {**base, "iid": 4, "nm": "ux_pair", "uq": 1, "hf": 0, "dis": 0, "hyp": 0, "ko": 1, "cn": "order_id"},
                {**base, "iid": 4, "nm": "ux_pair", "uq": 1, "hf": 0, "dis": 0, "hyp": 0, "ko": 2, "cn": "cust_id"},
                {**base, "iid": 5, "nm": "uc_cust", "uq": 1, "uc": 1, "hf": 0, "dis": 0, "hyp": 0, "cn": "cust_id"},
                {**base, "iid": 6, "nm": "ix_plain", "uq": 0, "hf": 0, "dis": 0, "hyp": 0, "cn": "cust_id"},
            ]
        )
        orders = next(t for t in snap.tables if t.name == "orders")
        self.assertEqual(sorted(orders.unique_keys), sorted([("phone_big",), ("order_id", "cust_id"), ("cust_id",)]))
        self.assertNotIn(("amount",), orders.unique_keys)

    def test_sqlserver_statement_asks_for_the_filter_flag(self) -> None:
        sql = discovery.sqlserver_catalog_statements(page_rows=10)["indexes"]
        for flag in ("has_filter", "is_disabled", "is_hypothetical"):
            self.assertIn(flag, sql)

    def test_sqlserver_disabled_or_hypothetical_unique_index_is_not_a_key(self) -> None:
        base = {"oid": 10, "pk": 0, "uc": 0, "uq": 1, "hf": 0, "ko": 1}
        snap = self._fake_with_unique_rows(
            [
                {**base, "iid": 2, "nm": "ux_ok", "dis": 0, "hyp": 0, "cn": "phone_big"},
                {**base, "iid": 3, "nm": "ux_off", "dis": 1, "hyp": 0, "cn": "amount"},
                {**base, "iid": 4, "nm": "ux_hyp", "dis": 0, "hyp": 1, "cn": "cust_id"},
                {**base, "iid": 5, "nm": "ux_nodis", "hyp": 0, "cn": "order_id"},
                {**base, "iid": 6, "nm": "ux_nohyp", "dis": 0, "cn": "order_id"},
            ]
        )
        orders = next(t for t in snap.tables if t.name == "orders")
        self.assertEqual(orders.unique_keys, [("phone_big",)])

    def test_sqlite_unique_index_on_a_nullable_column_with_several_nulls_is_a_key_and_a_join_parent(self) -> None:
        from autorag.engine import join_evidence as je

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        sql = [
            "CREATE TABLE t (id INTEGER PRIMARY KEY, ref TEXT)",
            "CREATE UNIQUE INDEX ux_ref ON t (ref)",
            "INSERT INTO t VALUES (1, NULL)",
            "INSERT INTO t VALUES (2, NULL)",
            "INSERT INTO t VALUES (3, NULL)",
            "INSERT INTO t VALUES (4, 'a')",
        ]
        snap = _sqlite_scan(_mini_world(tmp.name, sql), _cfg())
        t = snap.tables[0]
        self.assertTrue(next(c for c in t.columns if c.name == "ref").nullable)
        self.assertIn(("ref",), t.unique_keys)
        joiner = je._Joiner(snap, lambda allowed: None, _SVC, _cfg(), None)  # type: ignore[arg-type,return-value]
        self.assertIn("ref", joiner.single_keys(t))

    def test_sqlserver_row_without_a_filter_flag_is_not_trusted_as_a_key(self) -> None:
        snap = self._fake_with_unique_rows([{"oid": 10, "iid": 2, "nm": "ux_a", "pk": 0, "uq": 1, "uc": 0, "ko": 1, "cn": "amount"}])
        orders = next(t for t in snap.tables if t.name == "orders")
        self.assertEqual(orders.unique_keys, [])

    def test_a_unique_index_column_is_a_parent_key_for_join_evidence(self) -> None:
        from autorag.engine import join_evidence as je

        snap = self._scan(["CREATE UNIQUE INDEX ux_code ON t (code)", "CREATE UNIQUE INDEX ux_pair ON t (pair_a, pair_b)"])
        joiner = je._Joiner(snap, lambda allowed: None, _SVC, _cfg(), None)  # type: ignore[arg-type,return-value]
        keys = joiner.single_keys(snap.tables[0])
        self.assertIn("code", keys)
        self.assertNotIn("pair_a", keys)
        self.assertNotIn("region", keys)


class ViewOnViewHiddenTests(unittest.TestCase):
    """S1b m5: a view built on a withheld view is withheld too (any depth, cycles safe)."""

    def setUp(self) -> None:
        self.cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]}, auth={"users_table": "app_users"}, sql_server=True)

    def _world(self, defs: dict[str, str], procs: dict[str, str] | None = None) -> discovery.Snapshot:
        fake = _tsql_world()
        for i, (name, text) in enumerate(defs.items()):
            oid = 100 + i
            fake.objects.append({"oid": oid, "sch": "dbo", "nm": name, "typ": "V"})
            fake.columns[oid] = [("self_id" if name == "v_c" else "scratch_id", "int", 1)]
            fake.defs[oid] = text
        for i, (name, text) in enumerate((procs or {}).items()):
            oid = 200 + i
            fake.objects.append({"oid": oid, "sch": "dbo", "nm": name, "typ": "P"})
            fake.defs[oid] = text
        return _tsql_scan(fake, self.cfg)

    def test_procedure_built_on_a_withheld_view_chain_is_withheld_like_a_view(self) -> None:
        snap = self._world(
            {
                "v_mid": "CREATE VIEW dbo.v_mid AS SELECT scratch_id FROM dbo.v_base",
                "v_base": "CREATE VIEW dbo.v_base AS SELECT scratch_id FROM dbo.ops_scratch",
            },
            {
                "usp_on_view": "CREATE PROCEDURE dbo.usp_on_view AS SELECT scratch_id FROM dbo.v_mid",
                "usp_quoted": "CREATE PROCEDURE dbo.usp_quoted AS SELECT scratch_id FROM [DBO].[V_BASE]",
                "usp_fine": "CREATE PROCEDURE dbo.usp_fine AS SELECT order_id FROM dbo.orders",
            },
        )
        for name in ("usp_on_view", "usp_quoted"):
            proc = next(p for p in snap.procedures if p.name == name)
            self.assertIsNone(proc.definition, name)
        flagged = {b.table for b in snap.blind_spots if b.reason_id == "built_on_hidden_table"}
        self.assertTrue({"usp_on_view", "usp_quoted", "v_mid", "v_base"} <= flagged, flagged)
        self.assertNotIn("usp_fine", flagged)
        self.assertIsNotNone(next(p for p in snap.procedures if p.name == "usp_fine").definition)
        blob = snap.model_dump_json()
        for word in ("scratch_id", "ops_scratch"):
            self.assertNotIn(word, blob)

    def test_mixed_case_quoted_reference_to_a_withheld_view_withholds_the_view_on_it(self) -> None:
        snap = self._world(
            {
                "v_top": "CREATE VIEW dbo.v_top AS SELECT scratch_id FROM [DBO].[V_BASE]",
                "v_base": "CREATE VIEW dbo.v_base AS SELECT scratch_id FROM dbo.ops_scratch",
            }
        )
        self._assert_withheld(snap, ["v_top", "v_base"])

    def _assert_withheld(self, snap: discovery.Snapshot, names: list[str]) -> None:
        for name in names:
            view = next(v for v in snap.views if v.name == name)
            self.assertEqual(view.columns, [], name)
            self.assertIsNone(view.definition, name)
        flagged = {b.table for b in snap.blind_spots if b.reason_id == "built_on_hidden_table"}
        self.assertTrue(set(names) <= flagged, (names, flagged))
        blob = snap.model_dump_json()
        self.assertNotIn("scratch_id", blob)
        self.assertNotIn("ops_scratch", blob)

    def test_view_on_view_on_hidden_table_is_withheld_even_when_listed_first(self) -> None:
        snap = self._world(
            {
                "v_top": "CREATE VIEW dbo.v_top AS SELECT scratch_id FROM dbo.v_mid",
                "v_mid": "CREATE VIEW dbo.v_mid AS SELECT scratch_id FROM [dbo].[v_base]",
                "v_base": "CREATE VIEW dbo.v_base AS SELECT scratch_id FROM dbo.ops_scratch",
            }
        )
        self._assert_withheld(snap, ["v_top", "v_mid", "v_base"])

    def test_cycle_of_views_terminates_and_unrelated_views_stay_visible(self) -> None:
        snap = self._world(
            {
                "v_a": "CREATE VIEW dbo.v_a AS SELECT scratch_id FROM dbo.v_b",
                "v_b": "CREATE VIEW dbo.v_b AS SELECT scratch_id FROM dbo.v_a UNION SELECT scratch_id FROM dbo.ops_scratch",
                "v_c": "CREATE VIEW dbo.v_c AS SELECT self_id FROM dbo.v_c",
            }
        )
        self._assert_withheld(snap, ["v_a", "v_b"])
        v_c = next(v for v in snap.views if v.name == "v_c")
        self.assertIsNotNone(v_c.definition)
        readable = next(v for v in snap.views if v.name == "v_readable")
        self.assertEqual(readable.columns, ["order_id"])

    def test_sqlite_view_on_view_on_hidden_table(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        sql = [
            "CREATE TABLE ops_scratch (scratch_id INTEGER PRIMARY KEY, note TEXT)",
            "CREATE TABLE ok_t (ok_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE VIEW v_one AS SELECT scratch_id FROM ops_scratch",
            "CREATE VIEW v_two AS SELECT scratch_id FROM v_one",
            "CREATE VIEW v_ok AS SELECT ok_id FROM ok_t",
        ]
        cfg = _cfg(auto={"excluded_tables": ["ops_scratch"]})
        snap = _sqlite_scan(_mini_world(tmp.name, sql), cfg)
        self._assert_withheld(snap, ["v_one", "v_two"])
        self.assertEqual(next(v for v in snap.views if v.name == "v_ok").columns, ["ok_id"])


class SnapshotIntegrityTests(unittest.TestCase):
    """S1b: schema_version + content_sha256; old snapshots read as version 1."""

    def _snap(self) -> discovery.Snapshot:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        sql = ["CREATE TABLE t (id INTEGER PRIMARY KEY, v INTEGER)", *_inserts("t", [(i, i * 3) for i in range(1, 12)])]
        return _sqlite_scan(_mini_world(tmp.name, sql), _cfg())

    def test_scan_writes_version_two_and_a_hash_that_matches_the_canonical_text(self) -> None:
        snap = self._snap()
        self.assertEqual(snap.schema_version, 2)
        self.assertRegex(snap.content_sha256 or "", r"^[0-9a-f]{64}$")
        self.assertEqual(snap.content_sha256, discovery.snapshot_content_sha256(snap))
        doc = snap.model_dump(mode="json")
        doc.pop("content_sha256")
        doc.pop("hash_source", None)
        import hashlib

        canon = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(snap.content_sha256, hashlib.sha256(canon).hexdigest())

    def test_hash_is_stable_across_two_writes_and_two_scans(self) -> None:
        snap = self._snap()
        first = snap.model_dump_json(indent=2)
        again = discovery.read_snapshot(first)
        self.assertEqual(again.content_sha256, snap.content_sha256)
        self.assertEqual(again.model_dump_json(indent=2), first)
        self.assertEqual(self._snap().content_sha256, snap.content_sha256)

    def test_hash_changes_when_content_changes(self) -> None:
        snap = self._snap()
        other = snap.model_copy(deep=True)
        other.tables[0].name = "renamed"
        self.assertNotEqual(discovery.snapshot_content_sha256(other), snap.content_sha256)

    def test_snapshot_without_the_new_fields_reads_as_version_one_with_a_computed_hash(self) -> None:
        snap = self._snap()
        old = snap.model_dump(mode="json")
        for k in ("schema_version", "content_sha256", "hash_source"):
            old.pop(k, None)
        for raw in (old, json.dumps(old)):
            got = discovery.read_snapshot(raw)
            self.assertEqual(got.schema_version, 1)
            self.assertEqual(got.hash_source, "computed")
            self.assertRegex(got.content_sha256 or "", r"^[0-9a-f]{64}$")
            self.assertEqual(got.content_sha256, discovery.snapshot_content_sha256(got))
            self.assertEqual(got.tables[0].name, "t")

    def test_stored_hash_that_does_not_match_is_refused(self) -> None:
        doc = self._snap().model_dump(mode="json")
        doc["tables"][0]["name"] = "tampered"
        with self.assertRaises(discovery.SnapshotHashMismatchError):
            discovery.read_snapshot(doc)

    def _written(self, sql: list[str]) -> tuple[discovery.Snapshot, bytes]:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "out"
        cfg = _cfg()
        cfg = cfg.model_copy(update={"discovery": cfg.discovery.model_copy(update={"output_dir": str(out)})})
        snap = _sqlite_scan(_mini_world(tmp.name, sql), cfg)
        return snap, next(out.glob("*.json")).read_bytes()

    @staticmethod
    def _third_party_hash(raw: bytes) -> str:
        import hashlib

        doc = json.loads(raw.decode("utf-8"))
        doc.pop("content_sha256")
        doc.pop("hash_source")
        return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()

    def test_hash_recomputes_from_the_written_file_with_plain_json_and_hashlib(self) -> None:
        sql = ["CREATE TABLE t (id INTEGER PRIMARY KEY, v INTEGER)", *_inserts("t", [(i, i * 3) for i in range(1, 12)])]
        snap, raw = self._written(sql)
        self.assertEqual(json.loads(raw)["content_sha256"], self._third_party_hash(raw))
        self.assertEqual(snap.content_sha256, self._third_party_hash(raw))

    def test_non_finite_numbers_never_reach_the_snapshot_and_the_file_hash_still_matches(self) -> None:
        sql = [
            "CREATE TABLE t (id INTEGER PRIMARY KEY, f REAL)",
            *[f"INSERT INTO t VALUES ({i}, {v})" for i, v in enumerate(["1e999", "-1e999", "2.5", "3.5", "4.5", "5.5", "6.5", "7.5", "8.5", "9.5", "1.5", "0.5"], 1)],
        ]
        snap, raw = self._written(sql)
        text = raw.decode("utf-8")
        for bad in ("Infinity", "NaN"):
            self.assertNotIn(bad, text)
        col = next(c for c in snap.tables[0].columns if c.name == "f")
        self.assertEqual((col.min_value, col.max_value), ("-inf", "inf"))
        self.assertEqual(snap.content_sha256, self._third_party_hash(raw))
        self.assertEqual(snap.content_sha256, discovery.snapshot_content_sha256(snap))

    def test_binary_samples_are_not_stored_and_column_is_not_usable(self) -> None:
        sql = ["CREATE TABLE files (id INTEGER PRIMARY KEY, payload BLOB)"]
        sql.extend(f"INSERT INTO files VALUES ({i}, X'{(bytes([i % 256, 255, 0, 1, 2]) if i == 11 else bytes([i % 256, 255, 0])).hex()}')" for i in range(1, 12))
        snap, raw = self._written(sql)
        col = next(c for c in snap.tables[0].columns if c.name == "payload")
        self.assertTrue(col.sensitive or col.unreadable or col.not_comparable)
        self.assertEqual(col.max_length, 5)
        self.assertTrue(all("payload" not in row for row in snap.tables[0].samples))
        self.assertNotIn(b"\xff", raw)
        self.assertEqual(snap.content_sha256, discovery.snapshot_content_sha256(snap))
        self.assertTrue(any("binary" in b.reason_id for b in snap.blind_spots))

    def test_sqlite_timestamp_text_stays_usable(self) -> None:
        sql = ["CREATE TABLE events (id INTEGER PRIMARY KEY, occurred_at TIMESTAMP)"]
        sql.extend(f"INSERT INTO events VALUES ({i}, '2026-12-{i:02d} 12:00:00')" for i in range(1, 12))
        snap, _ = self._written(sql)
        col = next(c for c in snap.tables[0].columns if c.name == "occurred_at")
        self.assertFalse(col.sensitive)
        self.assertNotEqual(col.sensitive_reason, "binary_value")
        self.assertTrue(col.checked)
        self.assertTrue(any("occurred_at" in sample for sample in snap.tables[0].samples))

    def test_text_dates_are_profiled_as_complete_calendar_dates(self) -> None:
        cases = {
            "ymd_dash": [f"2026-01-{day:02d}" for day in range(1, 21)],
            "ymd_slash": [f"2026/01/{day:02d}" for day in range(1, 21)],
            "ymd_compact": [f"2026{month:02d}{day:02d}" for month in (1, 2) for day in range(1, 11)],
            "dmy_slash": [f"31/12/{year}" for year in range(2001, 2021)],
            "mdy_slash": [f"12/31/{year}" for year in range(2001, 2021)],
            "mdy_dash": [f"12-31-{year}" for year in range(2001, 2021)],
            "mdy_dot": [f"12.31.{year}" for year in range(2001, 2021)],
            "dmy_dot": [f"13.12.{year}" for year in range(2001, 2021)],
            "dmy_dash": [f"13-12-{year}" for year in range(2001, 2021)],
        }
        for expected, dates in cases.items():
            with self.subTest(form=expected):
                column_name = "order_date" if expected == "ymd_compact" else "happened"
                sql = [f"CREATE TABLE events (id INTEGER PRIMARY KEY, {column_name} TEXT)"]
                sql.extend(f"INSERT INTO events VALUES ({i}, '{value}')" for i, value in enumerate(dates, 1))
                snap, _ = self._written(sql)
                column = next(c for c in snap.tables[0].columns if c.name == column_name)
                self.assertEqual(column.date_text_form, expected, snap.blind_spots)

        sql = ["CREATE TABLE events (id INTEGER PRIMARY KEY, happened TEXT)"]
        sql.extend(f"INSERT INTO events VALUES ({i}, '01/02/{year}')" for i, year in enumerate(range(2001, 2021), 1))
        snap, _ = self._written(sql)
        column = next(c for c in snap.tables[0].columns if c.name == "happened")
        self.assertEqual(column.date_text_form, "ambiguous_slash")

    def test_broken_empty_and_numeric_code_text_remain_text(self) -> None:
        cases = {
            "empty": [f"2026-01-{day:02d}" for day in range(1, 20)] + [""],
            "broken": [f"2026-01-{day:02d}" for day in range(1, 19)] + ["2026-02-30", "2026-02-31"],  # 2 of 20: above the share
        }
        for name, values in cases.items():
            with self.subTest(name=name):
                sql = [f"CREATE TABLE events (id INTEGER PRIMARY KEY, {name} TEXT)"]
                sql.extend(f"INSERT INTO events VALUES ({i}, '{value}')" for i, value in enumerate(values, 1))
                snap, _ = self._written(sql)
                column = next(c for c in snap.tables[0].columns if c.name == name)
                self.assertIsNone(column.date_text_form)
                self.assertEqual(column.type_name, "TEXT")

    def _form_of(self, name: str, values: list) -> str | None:
        sql = [f"CREATE TABLE events (id INTEGER PRIMARY KEY, {name} TEXT)"]
        sql.extend(f"INSERT INTO events VALUES ({i}, '{value}')" for i, value in enumerate(values, 1))
        snap, _ = self._written(sql)
        return next(c for c in snap.tables[0].columns if c.name == name).date_text_form

    def _column_of(self, values: list):
        sql = ["CREATE TABLE events (id INTEGER PRIMARY KEY, happened TEXT)"]
        sql.extend(f"INSERT INTO events VALUES ({i}, '{value}')" for i, value in enumerate(values, 1))
        snap, _ = self._written(sql)
        return next(c for c in snap.tables[0].columns if c.name == "happened")

    def test_a_few_unreadable_values_make_a_candidate_with_count_and_cleaned_examples(self) -> None:
        good = [f"2026-01-{day:02d}" for day in range(1, 21)]
        clean = self._column_of(good)
        self.assertEqual((clean.date_text_form, clean.date_text_unreadable, list(clean.date_text_examples)), ("ymd_dash", None, []))
        one = self._column_of([*good[:19], "2026-02-30"])  # 1 of 20: exactly the share
        self.assertEqual((one.date_text_form, one.date_text_unreadable, list(one.date_text_examples)), ("ymd_dash", 1, ["2026-02-30"]))
        many = self._column_of([*(good * 5), "bad a", "bad b", "bad c", "ask leak.person@example.invalid"])  # 4 of 104
        self.assertEqual((many.date_text_form, many.date_text_unreadable, len(many.date_text_examples)), ("ymd_dash", 4, 3))
        self.assertNotIn("@", "".join(many.date_text_examples))
        unclear = self._column_of([*(f"01/02/{year}" for year in range(2001, 2021)), "soon"])
        self.assertEqual((unclear.date_text_form, unclear.date_text_unreadable), ("ambiguous_slash", 1))
        self.assertIsNone(self._column_of([*good[:18], "2026-02-30", "2026-02-31"]).date_text_form)

    def test_empty_and_blank_text_do_not_stop_date_recognition(self) -> None:
        dates = [f"2026-01-{day:02d}" for day in range(1, 21)]
        self.assertEqual(self._form_of("happened", [*dates, "", "   "]), "ymd_dash")

    def test_compact_dates_are_told_by_their_values_never_by_the_column_name(self) -> None:
        over_months = [f"2026{month:02d}{day:02d}" for month in (1, 2) for day in range(1, 11)]
        one_month = [f"202601{day:02d}" for day in range(1, 21)]  # could as well be a running number: a question
        far = [f"3026{month:02d}{day:02d}" for month in (1, 2) for day in range(1, 11)]
        for name in ("order_date", "customer_number"):
            with self.subTest(name=name):
                self.assertEqual(self._form_of(name, over_months), "ymd_compact")
                self.assertEqual(self._form_of(name, one_month), "ambiguous_compact")
                self.assertIsNone(self._form_of(name, far))

    def test_one_value_decides_the_order_and_contradicting_values_ask(self) -> None:
        unclear = [f"01/02/{year}" for year in range(2001, 2020)]
        self.assertEqual(self._form_of("happened", [*unclear, "13/04/2026"]), "dmy_slash")
        self.assertEqual(self._form_of("happened", [*unclear, "13/04/2026", "04/13/2026"]), "mixed_slash")
        # also when one order reads all but the contradicting value, and with an unreadable value beside them
        self.assertEqual(self._form_of("happened", [*(unclear * 2), "13/04/2026", "04/13/2026", "soon"]), "mixed_slash")

    def test_text_dates_with_time_keep_seconds(self) -> None:
        sql = ["CREATE TABLE events (id INTEGER PRIMARY KEY, happened TEXT)"]
        sql.extend(f"INSERT INTO events VALUES ({day}, '2026-12-{day:02d} 23:59:59')" for day in range(1, 21))
        snap, _ = self._written(sql)
        column = next(c for c in snap.tables[0].columns if c.name == "happened")
        self.assertEqual(column.date_text_form, "ymd_dash")

    def test_text_dates_with_hour_and_minute_are_recognized(self) -> None:
        sql = ["CREATE TABLE events (id INTEGER PRIMARY KEY, happened TEXT)"]
        sql.extend(f"INSERT INTO events VALUES ({day}, '2026-12-{day:02d} 23:59')" for day in range(1, 21))
        snap, _ = self._written(sql)
        column = next(c for c in snap.tables[0].columns if c.name == "happened")
        self.assertEqual(column.date_text_form, "ymd_dash")

    def test_hash_handles_lone_surrogates_nul_and_very_long_text(self) -> None:
        snap = self._snap()
        snap.tables[0].samples = [{"v": "nul\x00" + ("x" * 200_000) + "\ud800"}]
        first = discovery.snapshot_content_sha256(snap)
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.assertEqual(first, discovery.snapshot_content_sha256(snap))

    def test_snapshot_with_an_unknown_field_is_refused_not_silently_dropped(self) -> None:
        doc = self._snap().model_dump(mode="json")
        doc["tables"][0]["surprise"] = 1
        with self.assertRaises(ValueError):
            discovery.read_snapshot(doc)
        doc = self._snap().model_dump(mode="json")
        doc["surprise_top"] = 1
        with self.assertRaises(ValueError):
            discovery.read_snapshot(doc)

    def test_scan_output_file_carries_both_fields(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "out"
        cfg = _cfg()
        cfg = cfg.model_copy(update={"discovery": cfg.discovery.model_copy(update={"output_dir": str(out)})})
        sql = ["CREATE TABLE t (id INTEGER PRIMARY KEY)"]
        snap = _sqlite_scan(_mini_world(tmp.name, sql), cfg)
        written = json.loads(next(out.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(written["schema_version"], 2)
        self.assertEqual(written["content_sha256"], snap.content_sha256)


class EngineBoundaryTests(unittest.TestCase):
    def test_engine_never_reads_the_answer_key(self) -> None:
        engine_dir = Path(__file__).resolve().parents[1] / "engine"
        for py in engine_dir.rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            self.assertNotIn("g2_answer_key", text, py.name)
            self.assertNotIn("fixtures", text, py.name)


if __name__ == "__main__":
    unittest.main()
