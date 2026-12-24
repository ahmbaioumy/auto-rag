"""G4 typed SQL: narrow Unicode-literal allowance, safe integer widening, unknown column types fail closed."""

from __future__ import annotations

import sqlite3
import unittest

from autorag.engine import formula_ast as fa
from autorag.engine import metric_guards as mg
from autorag.engine.sql_guard import SqlSafetyError, validate_and_bound_sql
from autorag.testsupport import g3_netguard

_GUARD = None


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


def _model(kind: str | None, dim_kind: str | None = "nvarchar") -> mg.Model:
    return mg.Model(
        tables=(mg.Table("facts", ("row_id",), label="row"),),
        measures=(mg.Measure("talk", "facts", "talk", column_type=kind, additivity="additive"), mg.Measure("calls", "facts", "calls", column_type=kind, additivity="additive")),
        dimensions=(mg.Dimension("team", "facts", "team", column_type=dim_kind),),
        links=(),
    )


def _plan(kind: str | None, formula: str, **more: object) -> mg.Decision:
    return mg.plan_metric(_model(kind), mg.Request(metric="m", formula=formula, **more))


class GuardTests(unittest.TestCase):
    def _guard(self, sql: str) -> str:
        return validate_and_bound_sql(sql, allowed_tables=("facts",)).sql

    def test_unicode_literal_and_required_casts_pass(self) -> None:
        self.assertIn("N''", self._guard("SELECT N'' AS label"))
        self.assertIn("N'\u5317'", self._guard("SELECT calls FROM facts WHERE team = N'\u5317'"))
        for sql in (
            "SELECT CAST(SUM(calls) AS BIGINT) AS v FROM facts",
            "SELECT CAST(AVG(CAST(calls AS FLOAT)) AS FLOAT) AS v FROM facts",
            "SELECT CAST(team AS DATE) AS v FROM facts",
        ):
            self.assertIn("CAST(", self._guard(sql))

    def test_unicode_literal_does_not_open_anything_else(self) -> None:
        for sql in ("SELECT N'x' AS a; DELETE FROM facts", "SELECT xp_cmdshell(N'x') AS a", "SELECT calls FROM hidden WHERE team = N'x'"):
            with self.assertRaises(SqlSafetyError):
                self._guard(sql)


class WideningTests(unittest.TestCase):
    def test_integer_sum_is_widened_before_aggregation(self) -> None:
        for kind in ("int", "INT", "smallint", "tinyint", "bit", "bigint"):
            sql = _plan(kind, "talk / calls").sql("tsql")
            self.assertIn("SUM(CAST(facts.talk AS BIGINT))", sql, kind)
            self.assertIn("SUM(CAST(facts.calls AS BIGINT))", sql, kind)

    def test_non_integer_numeric_is_not_cast_to_integer(self) -> None:
        for kind in ("float", "decimal(18,2)", "money", "real"):
            sql = _plan(kind, "SUM(talk)").sql("tsql")
            self.assertNotIn("BIGINT", sql, kind)

    def test_widened_plan_executes_with_the_exact_total(self) -> None:
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE facts (row_id INTEGER, talk INTEGER, calls INTEGER, team TEXT)")
        conn.executemany("INSERT INTO facts VALUES (?, ?, 1, 'a')", [(1, 2147483640), (2, 100)])
        plan = _plan("int", "SUM(talk)")
        self.assertEqual(conn.execute(plan.sql("sqlite")).fetchone()[0], 2147483740)
        # SQLite integers are 64-bit, so the value alone can not fail without the cast (finding 9): the SQL Server text must widen
        # before it sums; the live T-SQL overflow case is a separate item (finding 8)
        self.assertIn("SUM(CAST(facts.talk AS BIGINT))", plan.sql("tsql"))
        self.assertNotIn("SUM(facts.talk)", plan.sql("tsql"))

    def test_unknown_or_unsummable_type_builds_no_sql(self) -> None:
        for kind in ("unregistered_vendor_scalar", "nvarchar", "date", ""):
            out = _plan(kind, "SUM(talk)")
            self.assertFalse(out.allowed, kind)
            self.assertIsNone(out.plan, kind)
            self.assertEqual(out.reason, mg.REASON_COLUMN_TYPE, kind)

    def test_unknown_filter_column_type_builds_no_sql(self) -> None:
        out = mg.plan_metric(_model("int", "sql_variant"), mg.Request(metric="m", formula="SUM(talk)", filters=(mg.Filter("team", "a"),)))
        self.assertEqual((out.allowed, out.reason), (False, mg.REASON_COLUMN_TYPE))


class ParameterGuardTests(unittest.TestCase):
    def test_only_finite_numbers_are_substituted(self) -> None:
        def check(value: object) -> bool:
            return fa.check_formula("SUM(a) / c", measures=("a",), parameters=("c",), parameter_values={"c": value}).ok

        self.assertTrue(check(2))
        self.assertTrue(check(1.5))
        for value in ("1); DROP TABLE facts; --", True, None, float("inf"), float("nan")):
            self.assertFalse(check(value), repr(value))


class UnicodeFilterTests(unittest.TestCase):
    def test_non_ascii_filter_value_is_a_unicode_literal_on_sql_server_only(self) -> None:
        out = _plan("int", "SUM(talk)", filters=(mg.Filter("team", "\u5317"),))
        self.assertIn("N'\u5317'", out.sql("tsql"))
        self.assertNotIn("N'", out.sql("sqlite"))


class CompletenessTests(unittest.TestCase):
    def _decide(self, kinds: tuple[str, str], formula: str) -> mg.Decision:
        model = mg.Model(
            tables=(mg.Table("a", ("id",), completeness=kinds[0]), mg.Table("b", ("id",), completeness=kinds[1])),
            measures=(mg.Measure("x", "a", "x", additivity="additive"), mg.Measure("y", "a", "y", additivity="additive"), mg.Measure("z", "b", "z", additivity="additive")),
            dimensions=(), links=(),
        )
        return mg.plan_metric(model, mg.Request(metric="m", formula=formula))

    def test_a_total_over_a_sample_is_refused_even_when_scaled(self) -> None:
        for formula in ("SUM(x)", "SUM(x) / 3600", "SUM(x) * 100", "SUM(x) + SUM(x) / SUM(y)"):
            out = self._decide(("sample", "sample"), formula)
            self.assertEqual((out.allowed, out.message_id), (False, "MSG-SEM-03"), formula)

    def test_a_rate_inside_one_sample_is_labelled(self) -> None:
        for formula in ("SUM(x) / SUM(y)", "100 * SUM(x) / SUM(y)", "1 - SUM(x) / SUM(y)", "AVG(x)"):
            out = self._decide(("sample", "sample"), formula)
            self.assertEqual((out.allowed, "sample" in out.notes), (True, True), formula)

    def test_sample_and_complete_facts_are_never_combined(self) -> None:
        out = self._decide(("complete", "sample"), "SUM(x) / SUM(z)")
        self.assertEqual((out.allowed, out.message_id), (False, "MSG-SEM-03"))


if __name__ == "__main__":
    unittest.main()
