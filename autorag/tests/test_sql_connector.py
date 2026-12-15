"""Unit tests for synthetic read-only SQL connector & least-privilege identity (WO-G1 Step 7)."""

from __future__ import annotations

import inspect
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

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


if __name__ == "__main__":
    unittest.main()
