"""Unit tests for unconditional SQL safety guard (WO-G1 Step 6)."""

from __future__ import annotations

import inspect
import unittest

from autorag.engine.config import ConfigService
from autorag.engine.sql_guard import GuardedQuery, SqlSafetyError, validate_and_bound_sql

ALLOWED_F1_TABLES = (
    "F1.fact_sales_daily",
    "F1.dim_store",
    "F1.dim_date",
    "fact_sales_daily",
    "dim_store",
    "dim_date",
    "مبيعات_يومية",
    "al_mabi_at_yawmiyya",
)


class TestSqlGuard(unittest.TestCase):
    """Red->Green contract tests for validate_and_bound_sql()."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.config = ConfigService().load()

    def test_no_read_only_opt_out_parameter(self) -> None:
        sig = inspect.signature(validate_and_bound_sql)
        forbidden_params = {"read_only", "readonly", "allow_write", "bypass", "skip_guard"}
        self.assertTrue(
            forbidden_params.isdisjoint(set(sig.parameters.keys())),
            f"Guard must be unconditional; found opt-out params: {set(sig.parameters.keys()) & forbidden_params}",
        )

    def test_positive_single_select(self) -> None:
        res = validate_and_bound_sql(
            "SELECT store_id, SUM(revenue) AS total_rev FROM F1.fact_sales_daily GROUP BY store_id",
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
        )
        self.assertIsInstance(res, GuardedQuery)
        self.assertEqual(res.max_rows, self.config.get("sources.max_rows_per_query"))
        self.assertEqual(res.timeout_sec, self.config.get("sources.query_timeout_sec"))
        self.assertIn("F1.fact_sales_daily", res.referenced_tables)

    def test_positive_cte_and_parameterized_query(self) -> None:
        sql = (
            "WITH store_rev AS ("
            "  SELECT store_id, SUM(revenue) AS rev "
            "  FROM F1.fact_sales_daily "
            "  WHERE date_id >= :start_date "
            "  GROUP BY store_id"
            ") "
            "SELECT s.store_name, r.rev "
            "FROM store_rev r "
            "JOIN F1.dim_store s ON s.store_id = r.store_id"
        )
        res = validate_and_bound_sql(
            sql,
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
        )
        self.assertIn("F1.fact_sales_daily", res.referenced_tables)
        self.assertIn("F1.dim_store", res.referenced_tables)

    def test_positive_arabic_and_transliterated_identifiers(self) -> None:
        sql = 'SELECT "معرف_المتجر", "al_iyradat" FROM "مبيعات_يومية" WHERE "al_iyradat" > 0'
        res = validate_and_bound_sql(
            sql,
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
            dialect="sqlite",
        )
        self.assertIn("مبيعات_يومية", res.referenced_tables)

    def test_row_and_time_bounds_applied_from_config(self) -> None:
        res = validate_and_bound_sql(
            "SELECT store_id, revenue FROM F1.fact_sales_daily",
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
            dialect="sqlite",
        )
        expected_cap = self.config.get("sources.max_rows_per_query")
        expected_timeout = self.config.get("sources.query_timeout_sec")
        self.assertEqual(res.max_rows, expected_cap)
        self.assertEqual(res.timeout_sec, expected_timeout)
        self.assertIn(str(expected_cap), res.sql)

        # Even if caller asks for a higher LIMIT, guard clamps down to max_rows_per_query.
        clamped = validate_and_bound_sql(
            f"SELECT store_id, revenue FROM F1.fact_sales_daily LIMIT {expected_cap + 9999}",
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
            dialect="sqlite",
        )
        self.assertIn(str(expected_cap), clamped.sql)
        self.assertNotIn(str(expected_cap + 9999), clamped.sql)

    def test_reject_dml_statements(self) -> None:
        dml_queries = [
            "INSERT INTO F1.dim_store (store_id, store_name, region) VALUES (9, 'X', 'North')",
            "UPDATE F1.fact_sales_daily SET revenue = 0 WHERE store_id = 1",
            "DELETE FROM F1.fact_sales_daily WHERE store_id = 1",
            "MERGE INTO F1.dim_store AS t USING F1.dim_store AS s ON t.store_id = s.store_id WHEN MATCHED THEN DELETE",
        ]
        for q in dml_queries:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(q, allowed_tables=ALLOWED_F1_TABLES, config=self.config)

    def test_reject_ddl_statements(self) -> None:
        ddl_queries = [
            "CREATE TABLE F1.evil (id INT)",
            "ALTER TABLE F1.dim_store ADD extra VARCHAR(50)",
            "DROP TABLE F1.fact_sales_daily",
            "TRUNCATE TABLE F1.fact_sales_daily",
        ]
        for q in ddl_queries:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(q, allowed_tables=ALLOWED_F1_TABLES, config=self.config)

    def test_reject_exec_and_xp_cmdshell(self) -> None:
        exec_queries = [
            "EXEC xp_cmdshell 'whoami'",
            "EXECUTE sp_executesql N'SELECT 1'",
            "SELECT * FROM F1.dim_store; EXEC xp_cmdshell 'dir'",
        ]
        for q in exec_queries:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(q, allowed_tables=ALLOWED_F1_TABLES, config=self.config)

    def test_reject_select_into(self) -> None:
        with self.assertRaises(SqlSafetyError):
            validate_and_bound_sql(
                "SELECT * INTO F1.copied_sales FROM F1.fact_sales_daily",
                allowed_tables=ALLOWED_F1_TABLES,
                config=self.config,
            )

    def test_reject_multi_statement(self) -> None:
        with self.assertRaises(SqlSafetyError):
            validate_and_bound_sql(
                "SELECT * FROM F1.dim_store; DROP TABLE F1.fact_sales_daily",
                allowed_tables=ALLOWED_F1_TABLES,
                config=self.config,
            )

    def test_reject_writes_hidden_in_cte_or_subquery(self) -> None:
        hidden_writes = [
            "WITH d AS (DELETE FROM F1.fact_sales_daily RETURNING *) SELECT * FROM d",
            "SELECT * FROM (UPDATE F1.dim_store SET region = 'X' RETURNING store_id) sub",
        ]
        for q in hidden_writes:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(
                        q,
                        allowed_tables=ALLOWED_F1_TABLES,
                        config=self.config,
                        dialect="postgres",
                    )

    def test_reject_unauthorized_physical_tables_and_auth_users_table(self) -> None:
        unauthorized = [
            "SELECT * FROM F1.fact_payroll",
            "SELECT * FROM app_users",
            "SELECT * FROM dbo.app_users",
            "SELECT * FROM auth.users_table",
            "WITH x AS (SELECT * FROM F1.fact_payroll) SELECT * FROM x",
        ]
        # Even if app_users were mistakenly passed in allowed_tables, it must still be blocked.
        for q in unauthorized:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(
                        q,
                        allowed_tables=(*ALLOWED_F1_TABLES, "app_users", "auth.users_table"),
                        config=self.config,
                    )

    def test_reject_unparseable_sql_fail_closed(self) -> None:
        bad_inputs = [
            "",
            "   ",
            "SELECT FROM WHERE (((",
            "NOT VALID SQL AT ALL ;;; ???",
        ]
        for q in bad_inputs:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(q, allowed_tables=ALLOWED_F1_TABLES, config=self.config)

    def test_reject_tvf_openrowset_openquery_and_4part_linked_server(self) -> None:
        dangerous_sources = [
            "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=x;Trusted_Connection=yes;', 'SELECT 1')",
            "SELECT * FROM OPENQUERY(LINKED_SRV, 'SELECT * FROM master.sys.tables')",
            "SELECT * FROM OPENDATASOURCE('SQLNCLI', 'Data Source=evil') .db.dbo.tbl",
            "SELECT * FROM dbo.my_table_valued_fn(1)",
            "SELECT * FROM linked_server.remote_db.dbo.fact_sales_daily",
        ]
        for q in dangerous_sources:
            with self.subTest(query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(q, allowed_tables=ALLOWED_F1_TABLES, config=self.config)


if __name__ == "__main__":
    unittest.main()
