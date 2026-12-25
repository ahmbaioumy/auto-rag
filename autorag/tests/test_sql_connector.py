"""Unit tests for synthetic read-only SQL connector & least-privilege identity (WO-G1 Step 7)."""

from __future__ import annotations

import inspect
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import (
    ConnectionStatus,
    ConnectorSecurityError,
    CredentialVaultError,
    ReadOnlySqlConnector,
    check_sqlserver_least_privilege,
)
from autorag.engine.sql_guard import SqlSafetyError
from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES, build_f1_retail_sqlite


class TestSqlConnector(unittest.TestCase):
    """Red->Green contract tests for ReadOnlySqlConnector and least-privilege checks."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.db_path = build_f1_retail_sqlite(self.root / "f1_retail.sqlite")
        self.audit_db = self.root / "audit.sqlite"
        self.config_svc = ConfigService()
        self.config = self.config_svc.load()
        self.audit_store = AuditStore(self.audit_db)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_no_read_only_opt_out_parameter(self) -> None:
        for fn in (ReadOnlySqlConnector.__init__, ReadOnlySqlConnector.execute_query):
            sig = inspect.signature(fn)
            forbidden = {"read_only", "readonly", "allow_write", "bypass", "skip_guard"}
            self.assertTrue(forbidden.isdisjoint(set(sig.parameters.keys())))

    def test_f1_sum_revenue_and_oi13_arabic_queries(self) -> None:
        connector = ReadOnlySqlConnector.for_sqlite(
            self.db_path,
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            audit_store=self.audit_store,
        )
        status = connector.test_connection()
        self.assertIsInstance(status, ConnectionStatus)
        self.assertTrue(status.ok)
        self.assertEqual(status.dialect, "sqlite")
        self.assertTrue(status.read_only_enforced)

        rows = connector.execute_query("SELECT SUM(revenue) AS total_rev FROM fact_sales_daily")
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(float(rows[0]["total_rev"]), 45000.00, places=2)

        ar_rows = connector.execute_query(
            'SELECT "معرف_المتجر", "al_iyradat", "al_mintaqa" FROM "مبيعات_يومية" ORDER BY "معرف_المتجر"'
        )
        self.assertEqual(len(ar_rows), 3)
        self.assertEqual(ar_rows[0]["al_mintaqa"], "الشمال")
        self.assertAlmostEqual(sum(float(r["al_iyradat"]) for r in ar_rows), 45000.00, places=2)

    def test_write_blocked_at_guard_and_db_layer(self) -> None:
        connector = ReadOnlySqlConnector.for_sqlite(
            self.db_path,
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            audit_store=self.audit_store,
        )
        self.assertTrue(connector.test_connection().ok)
        # 1. Blocked at Step 6 SQL guard.
        with self.assertRaises(SqlSafetyError):
            connector.execute_query("DELETE FROM fact_sales_daily WHERE store_id = 1")

        # 2. Blocked at SQLite mode=ro DB layer even if bypassing execute_query().
        with connector._engine.connect() as conn:  # noqa: SLF001
            with self.assertRaises(OperationalError):
                conn.execute(text("INSERT INTO dim_store VALUES (99, 'Evil', 'West')"))

    def test_has_perms_by_name_rejects_write_or_admin_principals(self) -> None:
        # Read-only principal (only SELECT=1, write perms=0) passes.
        check_sqlserver_least_privilege(
            [
                {"permission_name": "SELECT", "has_permission": 1},
                {"permission_name": "INSERT", "has_permission": 0},
                {"permission_name": "UPDATE", "has_permission": 0},
                {"permission_name": "DELETE", "has_permission": 0},
                {"permission_name": "ALTER", "has_permission": 0},
                {"permission_name": "CONTROL", "has_permission": 0},
            ]
        )

        # Any forbidden write/DDL/control permission must fail closed.
        for bad_perm in ("INSERT", "UPDATE", "DELETE", "ALTER", "CONTROL"):
            with self.subTest(permission=bad_perm):
                with self.assertRaises(ConnectorSecurityError):
                    check_sqlserver_least_privilege(
                        [
                            {"permission_name": "SELECT", "has_permission": 1},
                            {"permission_name": bad_perm, "has_permission": 1},
                        ]
                    )

    def test_keyring_locked_fails_closed_with_msg_acc_04(self) -> None:
        expected_msg = self.config_svc.get_message("MSG-ACC-04")
        with patch("autorag.engine.sql_connector.keyring.get_password", side_effect=RuntimeError("vault locked")):
            with self.assertRaises(CredentialVaultError) as ctx:
                ReadOnlySqlConnector.fetch_vault_secret(
                    service_name="autorag-test",
                    username="ro_reader",
                    config_service=self.config_svc,
                    audit_store=self.audit_store,
                )
        self.assertEqual(str(ctx.exception), expected_msg)

    def test_sql_server_connect_blocked_when_disabled(self) -> None:
        self.assertFalse(self.config.get("sources.sql_server_enabled"))
        with self.assertRaises(ConnectorSecurityError):
            ReadOnlySqlConnector.for_sql_server(
                host="sql-ro.corp.local",
                database="retail_db",
                username="ro_user",
                password="SuperSecretPassword123!",
                allowed_tables=F1_ALLOWED_TABLES,
                config_service=self.config_svc,
                audit_store=self.audit_store,
            )

        # Verify audit_events logged the block with ZERO credentials.
        with closing(sqlite3.connect(self.audit_db)) as conn:
            rows = conn.execute("SELECT event_type, rule_id, details_json FROM audit_events").fetchall()
        self.assertGreaterEqual(len(rows), 1)
        joined = " ".join(str(r) for r in rows)
        self.assertNotIn("SuperSecretPassword123!", joined)

    def test_a02_n6_halted_guard_refuses_sql_connect_and_query(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError, EgressGuard

        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        guard.state = "EGRESS_HALTED"
        conn = ReadOnlySqlConnector.for_sqlite(
            self.db_path,
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            audit_store=self.audit_store,
            egress_guard=guard,
        )
        try:
            with self.assertRaises(EgressBlockedError):
                conn.test_connection()
            with self.assertRaises(EgressBlockedError):
                conn.execute_query("SELECT store_id FROM dim_store")
        finally:
            conn.close()

    def test_c01_direct_constructor_requires_guard_and_config_and_rejects_tsql_before_connect(self) -> None:
        from autorag.engine.egress_guard import EgressGuard

        class _RecordingFakeEngine:
            dialect = SimpleNamespace(name="tsql")
            connect_calls = 0

            def connect(self) -> None:
                self.connect_calls += 1
                raise AssertionError("engine.connect() must not be called")

            def dispose(self) -> None:
                return None

        fake_engine = _RecordingFakeEngine()
        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)

        # Missing guard or config -> refused before engine.connect()
        with self.assertRaises((TypeError, ConnectorSecurityError)):
            ReadOnlySqlConnector(
                engine=fake_engine,  # type: ignore[arg-type]
                dialect="tsql",
                allowed_tables=F1_ALLOWED_TABLES,
                config=self.config,
            )
        with self.assertRaises((TypeError, ConnectorSecurityError)):
            ReadOnlySqlConnector(
                engine=fake_engine,  # type: ignore[arg-type]
                dialect="tsql",
                allowed_tables=F1_ALLOWED_TABLES,
                config=self.config,
                egress_guard=None,  # type: ignore[arg-type]
            )
        with self.assertRaises((TypeError, ConnectorSecurityError)):
            ReadOnlySqlConnector(
                engine=fake_engine,  # type: ignore[arg-type]
                dialect="tsql",
                allowed_tables=F1_ALLOWED_TABLES,
                egress_guard=guard,
            )

        # Default config (sql_server_enabled=False) + tsql -> refused before engine.connect()
        with self.assertRaises(ConnectorSecurityError):
            ReadOnlySqlConnector(
                engine=fake_engine,  # type: ignore[arg-type]
                dialect="tsql",
                allowed_tables=F1_ALLOWED_TABLES,
                config=self.config,
                egress_guard=guard,
            )
        self.assertEqual(fake_engine.connect_calls, 0)

    def test_c01_writable_sqlite_engine_via_public_constructor_not_read_only(self) -> None:
        from autorag.engine.egress_guard import EgressGuard

        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        writable_engine = create_engine(f"sqlite:///{self.db_path}", poolclass=NullPool)
        try:
            connector = ReadOnlySqlConnector(
                engine=writable_engine,
                dialect="sqlite",
                allowed_tables=F1_ALLOWED_TABLES,
                config_service=self.config_svc,
                config=self.config,
                audit_store=self.audit_store,
                egress_guard=guard,
            )
            self.assertFalse(connector._principal_checked)  # noqa: SLF001
            status = connector.test_connection()
            self.assertFalse(status.read_only_enforced)
            self.assertFalse(status.ok)
            # Rolled-back write probe must leave zero extra tables behind.
            with closing(sqlite3.connect(self.db_path)) as raw:
                tables = {
                    r[0]
                    for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
            self.assertNotIn("__autorag_ro_probe__", tables)
        finally:
            writable_engine.dispose()

    def test_f4_sqlite_probe_collision_and_locked_database_are_not_verified(self) -> None:
        from autorag.engine.egress_guard import EgressGuard

        # A legacy probe-name table must not be confused with an actual refused write.
        with closing(sqlite3.connect(self.db_path)) as raw:
            raw.execute("CREATE TABLE __autorag_ro_probe__ (x INTEGER)")
            raw.commit()
        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        writable = create_engine(f"sqlite:///{self.db_path}", poolclass=NullPool)
        connector = ReadOnlySqlConnector(engine=writable, dialect="sqlite", allowed_tables=F1_ALLOWED_TABLES,
                                         config=self.config, egress_guard=guard, config_service=self.config_svc)
        try:
            status = connector.test_connection()
            self.assertFalse(status.ok)
            self.assertFalse(status.read_only_enforced)
            with closing(sqlite3.connect(self.db_path)) as raw:
                self.assertEqual(raw.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='__autorag_ro_probe__'").fetchone()[0], "__autorag_ro_probe__")
        finally:
            connector.close()

        # A lock error is not evidence that the connection is read-only.
        lock_db = self.root / "locked.sqlite"
        with closing(sqlite3.connect(lock_db)) as raw:
            raw.execute("CREATE TABLE sample (x INTEGER)")
        locker = sqlite3.connect(lock_db, timeout=0)
        locker.execute("BEGIN EXCLUSIVE")
        locked_engine = create_engine(f"sqlite:///{lock_db}", connect_args={"timeout": 0}, poolclass=NullPool)
        locked = ReadOnlySqlConnector(engine=locked_engine, dialect="sqlite", allowed_tables=("sample",),
                                      config=self.config, egress_guard=guard, config_service=self.config_svc)
        try:
            status = locked.test_connection()
            self.assertFalse(status.ok)
            self.assertFalse(status.read_only_enforced)
        finally:
            locker.rollback()
            locker.close()
            locked.close()

    def test_f4_sqlite_mode_ro_verifies_read_only(self) -> None:
        connector = ReadOnlySqlConnector.for_sqlite(self.db_path, allowed_tables=F1_ALLOWED_TABLES,
                                                    config_service=self.config_svc, audit_store=self.audit_store)
        try:
            status = connector.test_connection()
            self.assertTrue(status.ok)
            self.assertTrue(status.read_only_enforced)
        finally:
            connector.close()

    def test_f4_execute_requires_successful_connection_verification(self) -> None:
        connector = ReadOnlySqlConnector.for_sqlite(self.db_path, allowed_tables=F1_ALLOWED_TABLES,
                                                    config_service=self.config_svc, audit_store=self.audit_store)
        try:
            with self.assertRaises(ConnectorSecurityError) as caught:
                connector.execute_query("SELECT store_id FROM dim_store")
            self.assertEqual(str(caught.exception), self.config_svc.get_message("MSG-SQL-07", error_type="verification_required"))
            self.assertTrue(connector.test_connection().ok)
            self.assertEqual(len(connector.execute_query("SELECT store_id FROM dim_store")), 3)
        finally:
            connector.close()

    def test_f4_sql_success_audit_halt_discards_rows(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError, EgressGuard

        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        connector = ReadOnlySqlConnector.for_sqlite(self.db_path, allowed_tables=F1_ALLOWED_TABLES,
                                                    config_service=self.config_svc, audit_store=self.audit_store,
                                                    egress_guard=guard)
        self.assertTrue(connector.test_connection().ok)
        lock = sqlite3.connect(self.audit_db, timeout=0)
        lock.execute("BEGIN IMMEDIATE")
        entered = threading.Event()
        result: list[object] = []
        original_record = self.audit_store.record_event

        def _signal_then_record(**kwargs: object) -> None:
            entered.set()
            original_record(**kwargs)

        def _execute() -> None:
            try:
                result.append(connector.execute_query("SELECT store_id FROM dim_store"))
            except Exception as exc:
                result.append(exc)

        with patch.object(self.audit_store, "record_event", side_effect=_signal_then_record):
            worker = threading.Thread(target=_execute, daemon=True)
            worker.start()
            self.assertTrue(entered.wait(timeout=2.0))
            time.sleep(0.1)
            guard.state = "EGRESS_HALTED"
            lock.rollback()
            worker.join(timeout=3.0)
        lock.close()
        connector.close()
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0], EgressBlockedError)
        self.assertTrue(self.audit_store.verify_chain())
        conn = sqlite3.connect(self.audit_db)
        try:
            rows = conn.execute(
                "SELECT event_type, details_json FROM audit_events ORDER BY id ASC"
            ).fetchall()
        finally:
            conn.close()
        kinds = [r[0] for r in rows]
        self.assertIn("sql_query_executed", kinds)
        self.assertIn("result_discarded_on_halt", kinds)
        exec_details = json.loads(next(r[1] for r in rows if r[0] == "sql_query_executed"))
        comp_details = json.loads(next(r[1] for r in rows if r[0] == "result_discarded_on_halt"))
        self.assertTrue(exec_details.get("correlation_id"))
        self.assertEqual(comp_details.get("correlation_id"), exec_details.get("correlation_id"))
        self.assertEqual(comp_details.get("reason"), "EGRESS_HALTED")

    def test_c01_sqlserver_read_only_derived_from_live_has_perms_by_name(self) -> None:
        from autorag.engine.egress_guard import EgressGuard

        enabled_cfg = self.config.model_copy(
            update={
                "sources": self.config.sources.model_copy(update={"sql_server_enabled": True}),
            }
        )
        guard = EgressGuard.from_config(enabled_cfg, config_service=self.config_svc)

        def _make_fake_tsql_engine(perm_rows: list[dict[str, object]]) -> object:
            class _FakeMappings:
                def __init__(self, rows: list[dict[str, object]]) -> None:
                    self._rows = rows

                def all(self) -> list[dict[str, object]]:
                    return self._rows

            class _FakeResult:
                def __init__(self, scalar_val: object = 1, rows: list[dict[str, object]] | None = None) -> None:
                    self._scalar = scalar_val
                    self._rows = rows or []

                def scalar(self) -> object:
                    return self._scalar

                def mappings(self) -> _FakeMappings:
                    return _FakeMappings(self._rows)

            class _FakeConn:
                def __enter__(self) -> _FakeConn:
                    return self

                def __exit__(self, *_args: object) -> None:
                    return None

                def execute(self, stmt: object, _params: object = None) -> _FakeResult:
                    sql_txt = str(stmt)
                    if "HAS_PERMS_BY_NAME" in sql_txt:
                        return _FakeResult(rows=perm_rows)
                    return _FakeResult(scalar_val=1)

            class _FakeEngine:
                dialect = SimpleNamespace(name="mssql")

                def connect(self) -> _FakeConn:
                    return _FakeConn()

                def dispose(self) -> None:
                    return None

            return _FakeEngine()

        bad_engine = _make_fake_tsql_engine(
            [
                {"permission_name": "SELECT", "has_permission": 1},
                {"permission_name": "INSERT", "has_permission": 1},
            ]
        )
        bad_conn = ReadOnlySqlConnector(
            engine=bad_engine,  # type: ignore[arg-type]
            dialect="tsql",
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            config=enabled_cfg,
            egress_guard=guard,
        )
        bad_status = bad_conn.test_connection()
        self.assertFalse(bad_status.ok)
        self.assertFalse(bad_status.read_only_enforced)
        self.assertFalse(bad_status.principal_checked)

        good_engine = _make_fake_tsql_engine(
            [
                {"permission_name": "SELECT", "has_permission": 1},
                {"permission_name": "INSERT", "has_permission": 0},
                {"permission_name": "UPDATE", "has_permission": 0},
                {"permission_name": "DELETE", "has_permission": 0},
                {"permission_name": "ALTER", "has_permission": 0},
                {"permission_name": "CONTROL", "has_permission": 0},
            ]
        )
        good_conn = ReadOnlySqlConnector(
            engine=good_engine,  # type: ignore[arg-type]
            dialect="tsql",
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            config=enabled_cfg,
            egress_guard=guard,
        )
        good_status = good_conn.test_connection()
        self.assertTrue(good_status.ok)
        self.assertTrue(good_status.read_only_enforced)
        self.assertTrue(good_status.principal_checked)

    def test_r08_halt_during_slow_sqlite_query_aborts_and_discards_rows(self) -> None:
        import threading
        from autorag.engine.egress_guard import EgressBlockedError, EgressGuard

        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        connector = ReadOnlySqlConnector.for_sqlite(
            self.db_path,
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            audit_store=self.audit_store,
            egress_guard=guard,
        )
        try:
            self.assertTrue(connector.test_connection().ok)
            def _halt_soon() -> None:
                import time

                time.sleep(0.05)
                guard.halt(reason="r08_sqlite_inflight_test")

            t = threading.Thread(target=_halt_soon, daemon=True)
            t.start()
            with self.assertRaises(EgressBlockedError):
                connector.execute_query(
                    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 5000000) "
                    "SELECT COUNT(n) AS total FROM r"
                )
            t.join(timeout=2.0)
        finally:
            connector.close()


if __name__ == "__main__":
    unittest.main()


class TestSqlExecutorAndTdsPath(unittest.TestCase):
    """WO-G1-SQL S1 tests for _SqlExecutor interface, TdsReadOnlyExecutor, and for_sql_server gating."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.db_path = build_f1_retail_sqlite(self.root / "f1_retail.sqlite")
        self.audit_db = self.root / "audit.sqlite"
        self.config_svc = ConfigService()
        self.config = self.config_svc.load()
        self.audit_store = AuditStore(self.audit_db)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_executor_interface_shared_by_sqlite_and_tds(self) -> None:
        from autorag.engine.sql_connector import SqliteSqlAlchemyExecutor, TdsReadOnlyExecutor

        sqlite_conn = ReadOnlySqlConnector.for_sqlite(
            self.db_path,
            allowed_tables=F1_ALLOWED_TABLES,
            config_service=self.config_svc,
            audit_store=self.audit_store,
        )
        try:
            self.assertIsInstance(sqlite_conn._executor, SqliteSqlAlchemyExecutor)  # noqa: SLF001
            self.assertTrue(hasattr(sqlite_conn._executor, "_probe"))  # noqa: SLF001
            self.assertTrue(hasattr(sqlite_conn._executor, "_execute"))  # noqa: SLF001
            self.assertTrue(hasattr(TdsReadOnlyExecutor, "_probe"))
            self.assertTrue(hasattr(TdsReadOnlyExecutor, "_execute"))
        finally:
            sqlite_conn.close()

    def test_for_sql_server_requires_all_three_flags(self) -> None:
        from autorag.engine.egress_guard import EgressGuard

        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        base = self.config.to_dict()

        # Case 1: sql_server_enabled=True, python_tds_enabled=False, sql_driver=pymssql -> refused
        cfg1 = self.config_svc._model_cls.model_validate(  # noqa: SLF001
            {**base, "sources": {**base["sources"], "sql_server_enabled": True, "python_tds_enabled": False, "sql_driver": "pymssql"}}
        )
        with patch.object(self.config_svc, "load", return_value=cfg1):
            with self.assertRaises(ConnectorSecurityError):
                ReadOnlySqlConnector.for_sql_server(
                    host="127.0.0.1",
                    database="AutoRAG_G1_Test",
                    username="autorag_ro",
                    password="pw",
                    allowed_tables=F1_ALLOWED_TABLES,
                    config_service=self.config_svc,
                    audit_store=self.audit_store,
                    egress_guard=guard,
                )

        # Case 2: sql_server_enabled=True, python_tds_enabled=True, sql_driver=pymssql -> refused
        cfg2 = self.config_svc._model_cls.model_validate(  # noqa: SLF001
            {**base, "sources": {**base["sources"], "sql_server_enabled": True, "python_tds_enabled": True, "sql_driver": "pymssql"}}
        )
        with patch.object(self.config_svc, "load", return_value=cfg2):
            with self.assertRaises(ConnectorSecurityError):
                ReadOnlySqlConnector.for_sql_server(
                    host="127.0.0.1",
                    database="AutoRAG_G1_Test",
                    username="autorag_ro",
                    password="pw",
                    allowed_tables=F1_ALLOWED_TABLES,
                    config_service=self.config_svc,
                    audit_store=self.audit_store,
                    egress_guard=guard,
                )

        # Case 3: all three true -> returns connector backed by TdsReadOnlyExecutor
        from autorag.engine.sql_connector import TdsReadOnlyExecutor

        cfg3 = self.config_svc._model_cls.model_validate(  # noqa: SLF001
            {**base, "sources": {**base["sources"], "sql_server_enabled": True, "python_tds_enabled": True, "sql_driver": "python-tds"}}
        )
        with patch.object(self.config_svc, "load", return_value=cfg3):
            conn = ReadOnlySqlConnector.for_sql_server(
                host="127.0.0.1",
                port=14330,
                database="AutoRAG_G1_Test",
                username="autorag_ro",
                password="pw",
                tls_cafile=self.root / "ca.pem",
                expected_hostname="localhost",
                allowed_tables=F1_ALLOWED_TABLES,
                config_service=self.config_svc,
                audit_store=self.audit_store,
                egress_guard=guard,
            )
            self.assertIsInstance(conn._executor, TdsReadOnlyExecutor)  # noqa: SLF001

    def test_tds_executor_one_conn_per_op_timeout_execute_check_and_encrypt_prop(self) -> None:
        from autorag.engine.egress_guard import EgressGuard
        from autorag.engine.sql_connector import TdsReadOnlyExecutor

        ca_pem = self.root / "ca.pem"
        ca_pem.write_text("dummy", encoding="utf-8")
        guard = EgressGuard.from_config(self.config, config_service=self.config_svc)
        base = self.config.to_dict()
        cfg = self.config_svc._model_cls.model_validate(  # noqa: SLF001
            {
                **base,
                "sources": {
                    **base["sources"],
                    "sql_server_enabled": True,
                    "python_tds_enabled": True,
                    "sql_driver": "python-tds",
                    "query_timeout_sec": 17,
                },
            }
        )

        executed_sql: list[str] = []
        connect_calls: list[dict[str, object]] = []

        class _FakeCursor:
            def __init__(self) -> None:
                self._last_sql = ""
                self.description = [("col",)]

            def execute(self, sql: str, params: object = None) -> None:
                self._last_sql = sql
                executed_sql.append(sql)

            def fetchall(self) -> list[tuple[object, ...]]:
                if "VALUES ('SELECT')" in self._last_sql:
                    self.description = [("permission_name",), ("has_permission",)]
                    return [
                        ("SELECT", 1),
                        ("INSERT", 0),
                        ("UPDATE", 0),
                        ("DELETE", 0),
                        ("ALTER", 0),
                        ("CONTROL", 0),
                    ]
                if "'EXECUTE'" in self._last_sql:
                    self.description = [("permission_name",), ("has_permission",)]
                    return [("EXECUTE", 0)]
                if "CONNECTIONPROPERTY('encrypt_option')" in self._last_sql:
                    self.description = [("encrypt_option",)]
                    return [("TRUE",)]
                self.description = [("cnt",)]
                return [(3,)]

            def fetchmany(self, size: int) -> list[tuple[object, ...]]:
                return self.fetchall()[:size]

            def close(self) -> None:
                pass

        class _FakeTdsConn:
            def __init__(self) -> None:
                self.closed = False

            def cursor(self) -> _FakeCursor:
                return _FakeCursor()

            def close(self) -> None:
                self.closed = True

        fake_conns: list[_FakeTdsConn] = []

        def _fake_connect_tds_tls(**kwargs: object) -> _FakeTdsConn:
            connect_calls.append(kwargs)
            c = _FakeTdsConn()
            fake_conns.append(c)
            return c

        with patch.object(self.config_svc, "load", return_value=cfg):
            connector = ReadOnlySqlConnector.for_sql_server(
                host="127.0.0.1",
                port=14330,
                database="AutoRAG_G1_Test",
                username="autorag_ro",
                password="pw",
                tls_cafile=ca_pem,
                expected_hostname="localhost",
                allowed_tables=F1_ALLOWED_TABLES,
                config_service=self.config_svc,
                audit_store=self.audit_store,
                egress_guard=guard,
            )
            with patch("autorag.engine.sql_connector.connect_tds_tls", side_effect=_fake_connect_tds_tls), patch(
                "autorag.engine.sql_connector.get_tds_tls_protocol_version", return_value="TLSv1.2"
            ):
                status = connector.test_connection()
                self.assertTrue(status.ok)
                self.assertTrue(status.principal_checked)
                self.assertEqual(len(connect_calls), 1)
                self.assertEqual(connect_calls[0]["timeout"], 17.0)
                self.assertTrue(fake_conns[0].closed)

                rows = connector.execute_query("SELECT COUNT(*) AS cnt FROM dim_store")
                self.assertEqual(rows, [{"cnt": 3}])
                self.assertEqual(len(connect_calls), 2)
                self.assertTrue(fake_conns[1].closed)
                self.assertTrue(any("'EXECUTE'" in s for s in executed_sql))
                self.assertTrue(any("CONNECTIONPROPERTY('encrypt_option')" in s for s in executed_sql))
                self.assertEqual(connector._executor.last_encrypt_option, "TRUE")  # noqa: SLF001
                self.assertEqual(connector._executor.last_tls_version, "TLSv1.2")  # noqa: SLF001
