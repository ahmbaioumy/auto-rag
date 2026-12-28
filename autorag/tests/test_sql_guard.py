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

    def test_r07_rejects_quoted_whitespace_and_control_char_identifiers(self) -> None:
        bad_cases = (
            'SELECT * FROM " sales "',
            "SELECT * FROM [ sales ]",
            'WITH "secret " AS (SELECT 1 AS x) SELECT * FROM secret',
            "WITH [secret ] AS (SELECT 1 AS x) SELECT * FROM secret",
            'SELECT * FROM "sales\x00"',
            'SELECT * FROM "sales\u200b"',
            'SELECT * FROM "\tsales"',
            'SELECT * FROM "[sales]"',
            'SELECT * FROM "\uff53\uff41\uff4c\uff45\uff53 "',
        )
        for dialect in ("sqlite", "tsql"):
            for bad_sql in bad_cases:
                with self.subTest(dialect=dialect, sql=bad_sql):
                    with self.assertRaises(SqlSafetyError):
                        validate_and_bound_sql(
                            bad_sql,
                            allowed_tables=("sales", "secret", "F1.dim_store"),
                            config=self.config,
                            dialect=dialect,
                        )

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

    def test_f1_reject_cte_scope_bypass_runner_and_sol_probes(self) -> None:
        probes = [
            "WITH x AS (SELECT 1 a) SELECT * FROM (WITH app_users AS (SELECT 1 a) SELECT * FROM app_users) s, app_users",
            "WITH x AS (SELECT 1 a) SELECT * FROM (WITH secret_table AS (SELECT 1 a) SELECT * FROM secret_table) s, secret_table",
            "SELECT * FROM app_users WHERE EXISTS (WITH app_users AS (SELECT 1 AS x) SELECT 1 FROM app_users)",
            "WITH app_users AS (SELECT 1 AS x) SELECT * FROM app_users",
        ]
        for dialect in ("sqlite", "tsql"):
            for q in probes:
                with self.subTest(dialect=dialect, query=q):
                    with self.assertRaises(SqlSafetyError):
                        validate_and_bound_sql(
                            q,
                            allowed_tables=ALLOWED_F1_TABLES,
                            config=self.config,
                            dialect=dialect,
                        )

    def test_f1_reject_cte_scope_leaks_comments_quotes_and_homoglyphs(self) -> None:
        bad_queries = [
            ("sqlite", "SELECT * FROM (WITH c1 AS (SELECT 1 AS x) SELECT * FROM c1) s JOIN c1 ON 1=1"),
            ("sqlite", "SELECT * FROM (WITH c1 AS (SELECT 1 AS x) SELECT * FROM c1) s UNION SELECT * FROM c1"),
            ("tsql", "SELECT /* comment */ * FROM /* inner */ app_users -- tail"),
            ("tsql", "SELECT * FROM [app_users]"),
            ("sqlite", 'SELECT * FROM "app_users"'),
            ("tsql", "WITH [app_users] AS (SELECT 1 AS x) SELECT * FROM [app_users]"),
            ("sqlite", "SELECT * FROM \u0430\u0440\u0440_users"),  # Cyrillic homoglyphs
            ("tsql", "SELECT * FROM \uff41\uff50\uff50\uff3f\uff55\uff53\uff45\uff52\uff53"),  # Fullwidth
            ("tsql", "WITH \uff41\uff50\uff50\uff3f\uff55\uff53\uff45\uff52\uff53 AS (SELECT 1 AS x) SELECT * FROM \uff41\uff50\uff50\uff3f\uff55\uff53\uff45\uff52\uff53"),
        ]
        for dialect, q in bad_queries:
            with self.subTest(dialect=dialect, query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(
                        q,
                        allowed_tables=ALLOWED_F1_TABLES,
                        config=self.config,
                        dialect=dialect,
                    )

    def test_f1_positive_enclosing_cte_visible_in_subquery(self) -> None:
        sql = (
            "WITH outer_cte AS (SELECT store_id FROM F1.dim_store) "
            "SELECT * FROM (SELECT store_id FROM outer_cte) sub"
        )
        res = validate_and_bound_sql(sql, allowed_tables=ALLOWED_F1_TABLES, config=self.config, dialect="tsql")
        self.assertIn("F1.dim_store", res.referenced_tables)

    def test_f2_reject_non_allowlisted_functions_and_dangerous_tsql_clauses(self) -> None:
        bad_queries = [
            ("tsql", "SELECT NEXT VALUE FOR dbo.seq"),
            ("tsql", "SELECT * FROM F1.dim_store WITH (NOLOCK)"),
            ("tsql", "SELECT * FROM F1.dim_store WITH (UPDLOCK)"),
            ("tsql", "SELECT * FROM F1.dim_store WITH (HOLDLOCK)"),
            ("tsql", "SELECT * FROM F1.dim_store WITH (TABLOCKX)"),
            ("tsql", "SELECT * FROM F1.dim_store FOR XML PATH('')"),
            ("tsql", "SELECT * FROM F1.dim_store FOR JSON AUTO"),
            ("tsql", "SELECT * FROM F1.dim_store FOR BROWSE"),
            ("tsql", "SELECT * FROM F1.dim_store OPTION (RECOMPILE)"),
            ("tsql", "SELECT SUSER_SNAME()"),
            ("tsql", "SELECT HOST_NAME()"),
            ("tsql", "SELECT DB_NAME()"),
            ("tsql", "SELECT CURRENT_USER"),
            ("sqlite", "SELECT unknown_evil_fn(store_id) FROM F1.dim_store"),
            ("tsql", "SELECT unknown_evil_fn(store_id) FROM F1.dim_store"),
        ]
        for dialect, q in bad_queries:
            with self.subTest(dialect=dialect, query=q):
                with self.assertRaises(SqlSafetyError):
                    validate_and_bound_sql(
                        q,
                        allowed_tables=ALLOWED_F1_TABLES,
                        config=self.config,
                        dialect=dialect,
                    )

    def test_f2_allowlisted_functions_and_top_n_clamp(self) -> None:
        sql = (
            "SELECT COUNT(*), SUM(revenue), AVG(revenue), MIN(revenue), MAX(revenue), "
            "COALESCE(region, 'N/A'), LOWER(region), ROUND(revenue, 2) "
            "FROM F1.fact_sales_daily "
            "JOIN F1.dim_store ON F1.fact_sales_daily.store_id = F1.dim_store.store_id"
        )
        res = validate_and_bound_sql(sql, allowed_tables=ALLOWED_F1_TABLES, config=self.config, dialect="tsql")
        self.assertIn("F1.fact_sales_daily", res.referenced_tables)

        top_ok = validate_and_bound_sql(
            "SELECT TOP 5 store_id FROM F1.dim_store",
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
            dialect="tsql",
        )
        self.assertIn("TOP 5", top_ok.sql.upper())

        expected_cap = self.config.get("sources.max_rows_per_query")
        top_clamped = validate_and_bound_sql(
            f"SELECT TOP {expected_cap + 9999} store_id FROM F1.dim_store",
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
            dialect="tsql",
        )
        self.assertIn(str(expected_cap), top_clamped.sql)
        self.assertNotIn(str(expected_cap + 9999), top_clamped.sql)

    def test_r01_nfkc_does_not_merge_cte_or_allowlist_sqlite_and_tsql(self) -> None:
        # Sol case 1: fullwidth CTE must NOT exempt ASCII physical table `secret`
        # Sol case 2: ASCII allowlisted `sales` must NOT authorize fullwidth physical table
        # Confusable ambiguity & mixed-script confusables must fail closed
        for dialect in ("sqlite", "tsql"):
            for bad_sql in (
                'WITH "\uff53\uff45\uff43\uff52\uff45\uff54" AS (SELECT 1 AS x) SELECT * FROM secret',
                'SELECT * FROM "\uff53\uff41\uff4c\uff45\uff53"',
                'WITH "\uff53\uff41\uff4c\uff45\uff53" AS (SELECT 1 AS x) SELECT * FROM sales',
                'SELECT * FROM "s\u0430les"',  # Cyrillic 'а' (\u0430) mixed-script confusable
                'WITH "d\u0456m_store" AS (SELECT 1 AS x) SELECT * FROM sales',  # Cyrillic 'і'
            ):
                with self.subTest(dialect=dialect, sql=bad_sql):
                    with self.assertRaises(SqlSafetyError):
                        validate_and_bound_sql(
                            bad_sql,
                            allowed_tables=("sales", "F1.dim_store"),
                            config=self.config,
                            dialect=dialect,
                        )

        # Arabic identifiers (OI-13) must keep working exactly
        arabic_sql = 'WITH "المبيعات_مؤقت" AS (SELECT "معرف_المتجر" FROM "مبيعات_يومية") SELECT "معرف_المتجر" FROM "المبيعات_مؤقت"'
        res = validate_and_bound_sql(
            arabic_sql,
            allowed_tables=ALLOWED_F1_TABLES,
            config=self.config,
            dialect="sqlite",
        )
        self.assertIn("مبيعات_يومية", res.referenced_tables)

    def test_r07_rejects_quoted_whitespace_and_control_char_identifiers(self) -> None:
        bad_cases = (
            'SELECT * FROM " sales "',
            "SELECT * FROM [ sales ]",
            'WITH "secret " AS (SELECT 1 AS x) SELECT * FROM secret',
            "WITH [secret ] AS (SELECT 1 AS x) SELECT * FROM secret",
            'SELECT * FROM "sales\x00"',
            'SELECT * FROM "sales\u200b"',
            'SELECT * FROM "\tsales"',
            'SELECT * FROM "[sales]"',
            'SELECT * FROM "\uff53\uff41\uff4c\uff45\uff53 "',
        )
        for dialect in ("sqlite", "tsql"):
            for bad_sql in bad_cases:
                with self.subTest(dialect=dialect, sql=bad_sql):
                    with self.assertRaises(SqlSafetyError):
                        validate_and_bound_sql(
                            bad_sql,
                            allowed_tables=("sales", "secret", "F1.dim_store"),
                            config=self.config,
                            dialect=dialect,
                        )

    def test_the_one_server_collation_of_the_member_read_passes(self) -> None:
        # join3 SQL proof: the app's own member statements were refused by its own guard, so SQL Server gave no number at all
        from autorag.engine import answer_factory as af

        for query in (af._member_query("dbo.shops", "shop_name", "tsql"), af._member_count_query("dbo.shops", "shop_name", "tsql")):
            sql = query.sql(dialect="tsql")
            with self.subTest(sql=sql):
                self.assertIn("COLLATE Latin1_General_100_BIN2", sql)
                res = validate_and_bound_sql(sql, allowed_tables=("dbo.shops",), config=self.config, dialect="tsql")
                self.assertIn("COLLATE Latin1_General_100_BIN2", res.sql)

    def test_a_number_or_date_column_is_read_without_a_collation(self) -> None:
        # rates37: SQL Server refuses "COLLATE" on an int column, so one number column among the values stopped every question
        from autorag.engine import answer_factory as af

        for kind in ("int", "BIGINT", "bit", "date", "datetime2(3)", "decimal(19,4)"):
            for make in (af._member_query, af._member_count_query):
                self.assertNotIn("COLLATE", make("dbo.calls", "offered", "tsql", column_type=kind).sql(dialect="tsql"), kind)
        for kind in ("", "nvarchar(100)", "varchar", "text"):
            self.assertIn("COLLATE", af._member_query("dbo.calls", "outcome", "tsql", column_type=kind).sql(dialect="tsql"), kind)

    def test_every_other_form_of_collate_is_refused(self) -> None:
        name = "Latin1_General_100_BIN2"
        refused = (
            "SELECT a COLLATE Latin1_General_100_CI_AS AS m FROM t",  # another collation
            f"SELECT a COLLATE {name.lower()} AS m FROM t",  # not exactly the name
            f"SELECT UPPER(a) COLLATE {name} AS m FROM t",  # on a function
            f"SELECT COUNT(a) COLLATE {name} AS m FROM t",
            f"SELECT 'x' COLLATE {name} AS m FROM t",  # a text value
            f"SELECT (SELECT a FROM t) COLLATE {name} AS m FROM t",  # a subquery
            f"SELECT (a) COLLATE {name} AS m FROM t",
            f"SELECT t.a COLLATE {name} AS m FROM t",  # not a plain column
            f"SELECT a COLLATE [{name}] AS m FROM t",  # quoted name
            f'SELECT a COLLATE "{name}" AS m FROM t',
            f"SELECT a COLLATE L\u0430tin1_General_100_BIN2 AS m FROM t",  # homoglyph
            f"SELECT a FROM t ORDER BY a COLLATE {name}",
            f"SELECT a FROM t WHERE a COLLATE {name} = 'x'",
            f"SELECT a FROM t GROUP BY a COLLATE {name}",
            f"SELECT MAX(a COLLATE {name}) AS m FROM t",
            f"SELECT a COLLATE {name} COLLATE {name} AS m FROM t",
        )
        for sql in refused:
            with self.subTest(sql=sql), self.assertRaises(SqlSafetyError):
                validate_and_bound_sql(sql, allowed_tables=("t",), config=self.config, dialect="tsql")
        with self.assertRaises(SqlSafetyError):  # the same form in SQLite
            validate_and_bound_sql(f"SELECT a COLLATE {name} AS m FROM t", allowed_tables=("t",), config=self.config,
                                   dialect="sqlite")
        self.assertNotIn("collate", {str(f).lower() for f in ConfigService().sql_allowed_functions()})


if __name__ == "__main__":
    unittest.main()
