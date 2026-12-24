"""WO-G3-KNOW S5b round 5: SQL Server numeric parity of the metric guards.

SQL Server's AVG of an integer column returns an integer (AVG(1, 2) = 1) while SQLite's keeps the fraction, so a plan that only ran on
SQLite could be wrong on the real server. Two kinds of test:

* static: every allowed plan the suite produces (the recorded plans of the G3 cases, the guard rules and the later rounds' tests, plus
  AVG plans of every path) renders AVG only over a CAST to FLOAT, and every division casts both sides;
* live: the plans run on the owner's local dummy SQL Server Express through the SAME connection settings, egress guard, loopback
  forwarder and TLS-in-TDS connect the live SQL proof uses. Read-only: the data is fed through VALUES common table expressions inside
  the one SELECT; nothing is created or written. When the fixture is not configured (CI) or not reachable, the live tests skip with an
  explicit reason.
"""

from __future__ import annotations

import datetime as dt
import random
import re
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

import sqlglot
import sqlglot.expressions as sx

from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.tests import test_g3_metrics as tgm  # the module (not its classes): pytest must not collect them a second time here
from autorag.testsupport import g3_fixture, g3_formula_gen as gen

_TSQL = "tsql"
_SQLITE = "sqlite"
_SEED = 20261219
_LIVE_SKIP = "LIVE_SQL_NOT_CONFIGURED: the live SQL fixture state file or its keyring credential is missing (CI); the local run is the acceptance run"

_RECORDED: list[mg.Decision] | None = None


# ------------------------------------------------------------------------------------------------ recorded plans

def _recorded_plans() -> list[mg.Decision]:
    """Run the suite's own plan-producing tests under a recorder (same technique as TestDerivedTablesHaveUniqueColumns) and return
    every allowed decision. Cached: the recording takes a while."""
    global _RECORDED
    if _RECORDED is not None:
        return _RECORDED
    recorded: list[mg.Decision] = []
    real_metric, real_resolved = mg.plan_metric, mg.plan_resolved

    def metric(*args: Any, **kwargs: Any) -> mg.Decision:
        decision = real_metric(*args, **kwargs)
        recorded.append(decision)
        return decision

    def resolved(*args: Any, **kwargs: Any) -> mg.Decision:
        decision = real_resolved(*args, **kwargs)
        recorded.append(decision)
        return decision

    suite = unittest.TestSuite()
    for case in (
        tgm.TestG3Cases, tgm.TestGuardRules, tgm.TestRowRatiosOnlyDirectlyUnderArithmetic, tgm.TestSchemaQualifiedTables,
        tgm.TestColumnsOutsideAggregatesMustBeGroupColumns,
    ):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    for name in (
        "test_a_null_group_keeps_its_numbers_across_facts", "test_the_nullable_snapshot_key_totals_are_110_and_140_with_and_without_null_buckets",
        "test_the_formulas_own_fallback_and_unknown_numerator_follow_standard_sql", "test_sum_over_sum_stays_allowed_and_correct",
    ):
        suite.addTest(tgm.TestNullGroupsAndRowRatios(name))
    tgm.setUpModule()  # the G3 fixture database and the socket block the recorded tests expect
    try:
        with mock.patch.object(mg, "plan_metric", metric), mock.patch.object(mg, "plan_resolved", resolved):
            result = unittest.TestResult()
            suite.run(result)
    finally:
        tgm.tearDownModule()
    if result.failures or result.errors:
        raise AssertionError(f"the recorded tests failed: {(result.failures + result.errors)[:2]}")
    _RECORDED = [d for d in recorded if d.allowed and d.plan is not None]
    return _RECORDED


def _average_plans() -> list[mg.Decision]:
    """AVG plans of every path: ordinary, grouped, semi-additive average (plain, grouped, with a joined dimension), several facts,
    a flagged average of row ratios, an average inside CASE, a qualified table."""
    period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
    out: list[mg.Decision] = []

    def add(model: mg.Model, formula: str, **more: Any) -> None:
        decision = mg.plan_metric(model, mg.Request(metric="M", formula=formula, **more), dialect=_SQLITE)
        assert decision.allowed and decision.plan is not None, (formula, decision.message)
        out.append(decision)

    for table in ("samples", "dbo.samples"):
        model = mg.Model(
            tables=(mg.Table(table, ("item_id", "day"), time_column="day", time_unit="day"), mg.Table("groups", ("id",)), mg.Table("other", ("id",), time_column="day", time_unit="day")),
            measures=(
                mg.Measure("qty", table, "qty", additivity="additive"), mg.Measure("stock", table, "qty", additivity="semi_additive:avg"), mg.Measure("units", "other", "units", additivity="additive"),
                mg.Measure("top", table, "qty", additivity="additive"), mg.Measure("bottom", table, "qty2", additivity="additive"),
            ),
            dimensions=(mg.Dimension("grp", "groups", "label"), mg.Dimension("item", table, "item_id")),
            links=(mg.Link(table, "gid", "groups", "id", accepted=True), mg.Link("other", "gid", "groups", "id", accepted=True)),
            time_units=("day", "month"),
        )
        add(model, "AVG(qty)")
        add(model, "AVG(qty)", group_by=("grp",))
        add(model, "SUM(stock)", period=period)
        add(model, "SUM(stock)", group_by=("item",), period=period)
        add(model, "SUM(stock)", group_by=("grp",), period=period)
        add(model, "AVG(qty) + SUM(units)", group_by=("grp",), period=period)
        add(model, "SUM(stock) + AVG(units)", group_by=("grp",), period=period)
        add(model, "AVG(top / bottom)", row_ratio_average=True)
        add(model, "CASE WHEN grp = 'x' THEN AVG(qty) ELSE 0 END", group_by=("grp",))
        add(model, "AVG(CASE WHEN grp = 'x' THEN qty ELSE 0 END)")
    return out


def _avg_nodes(plan: sx.Expression) -> list[sx.Avg]:
    return list(plan.find_all(sx.Avg))


def _is_float_cast(node: sx.Expression | None) -> bool:
    return isinstance(node, sx.Cast) and node.args["to"].this in {sx.DataType.Type.DOUBLE, sx.DataType.Type.FLOAT}


class TestAveragesAndDivisionsAreFloatingInTsql(unittest.TestCase):
    def test_every_allowed_plan_averages_only_a_floating_cast_and_every_division_casts_both_sides(self) -> None:
        plans = [*_recorded_plans(), *_average_plans()]
        self.assertGreater(len(plans), 60)
        averages = divisions = 0
        for number, decision in enumerate(plans):
            text = decision.sql(_TSQL)
            self.assertEqual(re.findall(r"AVG\((?!CAST\()", text), [], f"plan {number}: {text}")
            for tree, where in ((decision.plan, "plan"), (sqlglot.parse_one(text, read=_TSQL), "re-parsed T-SQL")):
                for avg in _avg_nodes(tree):
                    averages += 1
                    self.assertTrue(_is_float_cast(avg.this), f"{where} {number}: AVG over {avg.this.sql(_TSQL)}")
                for div in tree.find_all(sx.Div):
                    divisions += 1
                    self.assertTrue(_is_float_cast(div.this), f"{where} {number}: {div.sql(_TSQL)}")
                    bottom = div.args["expression"]
                    self.assertTrue(isinstance(bottom, sx.Nullif) and _is_float_cast(bottom.this), f"{where} {number}: {div.sql(_TSQL)}")
        self.assertGreater(averages, 25)
        self.assertGreater(divisions, 20)

    def test_the_average_plans_of_every_path_are_present_and_render_float(self) -> None:
        for decision in _average_plans():
            text = decision.sql(_TSQL)
            self.assertIn("AVG(CAST(", text)
            self.assertIn("AS FLOAT)", text)
            self.assertNotIn("AS DOUBLE", text)

    def test_sqlite_keeps_the_same_numbers(self) -> None:
        """The cast must not change the SQLite answer: the plan of the integer-average case equals the exact mean."""
        conn = sqlite3.connect(":memory:")
        conn.executescript("CREATE TABLE s(item_id INTEGER, day TEXT, qty INTEGER); INSERT INTO s VALUES (1,'2026-02-01',1),(1,'2026-02-02',2),(2,'2026-02-01',3);")
        for additivity, formula, expected in (("additive", "AVG(qty)", 2.0), ("semi_additive:avg", "SUM(qty)", 1.5 + 3.0)):
            model = mg.Model(
                tables=(mg.Table("s", ("item_id", "day"), time_column="day", time_unit="day", entity_columns=("item_id",)),),
                measures=(mg.Measure("qty", "s", "qty", additivity=additivity),), dimensions=(), links=(), time_units=("day", "month"),
            )
            decision = mg.plan_metric(model, mg.Request(metric="M", formula=formula), dialect=_SQLITE)
            self.assertAlmostEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], expected)


class TestTsqlRendering(unittest.TestCase):
    """Round 6: what SQL Server receives for literals, dates and identifiers (SQLite is untouched)."""

    _UNICODE = "\u5317"  # 北

    def _model(self, **names: str) -> mg.Model:
        return mg.Model(
            tables=(mg.Table(names.get("table", "facts"), ("id",), time_column="day", time_unit="day"), mg.Table("regions", ("id",))),
            measures=(mg.Measure("amount", names.get("table", "facts"), names.get("amount", "amount"), additivity="additive"),),
            dimensions=(mg.Dimension("region", names.get("table", "facts"), names.get("region", "region")),), links=(), time_units=("day", "month"),
        )

    def _plan(self, formula: str, model: mg.Model | None = None, **more: Any) -> mg.Decision:
        decision = mg.plan_metric(model or self._model(), mg.Request(metric="M", formula=formula, **more), dialect=_SQLITE)
        self.assertTrue(decision.allowed, decision.message)
        return decision

    def test_r1_every_non_ascii_string_literal_is_a_unicode_literal_in_tsql_and_plain_in_sqlite(self) -> None:
        target = self._UNICODE
        for label, formula, more in (
            ("filter", "SUM(amount)", {"filters": (mg.Filter("region", target),)}),
            ("where", "SUM(amount)", {"where": f"region = '{target}'"}),
            ("case", f"SUM(CASE WHEN region = '{target}' THEN amount ELSE 0 END)", {}),
            ("in list", f"SUM(CASE WHEN region IN ('{target}', 'abc') THEN amount ELSE 0 END)", {}),
            ("grouped case", f"CASE WHEN region = '{target}' THEN SUM(amount) ELSE 0 END", {"group_by": ("region",)}),
        ):
            with self.subTest(label=label):
                decision = self._plan(formula, **more)
                text, lite = decision.sql(_TSQL), decision.sql(_SQLITE)
                self.assertIn(f"N'{target}'", text)
                self.assertNotIn(f"'{target}'", text.replace(f"N'{target}'", ""))
                self.assertIn(f"'{target}'", lite)
                self.assertNotIn(f"N'{target}'", lite)
                reparsed = sqlglot.parse_one(text, read=_TSQL)
                self.assertTrue(list(reparsed.find_all(sx.National)))

    def test_r1_escaping_is_preserved_and_ascii_text_stays_a_plain_literal(self) -> None:
        decision = self._plan("SUM(amount)", filters=(mg.Filter("region", "x' OR '1'='1 " + self._UNICODE),))
        self.assertIn("N'x'' OR ''1''=''1 " + self._UNICODE + "'", decision.sql(_TSQL))
        self.assertIn("'x'' OR ''1''=''1 " + self._UNICODE + "'", decision.sql(_SQLITE))
        plain = self._plan("SUM(amount)", filters=(mg.Filter("region", "North"),))
        self.assertIn("IN ('North')", plain.sql(_TSQL))  # exact raw member spellings use the same safe predicate for ASCII
        self.assertNotIn("N'", plain.sql(_TSQL))

    def test_r1_several_facts_and_semi_additive_plans_convert_their_literals_too(self) -> None:
        model = mg.Model(
            tables=(
                mg.Table("facts", ("id",), time_column="day", time_unit="day"), mg.Table("other", ("id",), time_column="day", time_unit="day"),
                mg.Table("regions", ("id",)), mg.Table("snaps", ("account_id", "day"), time_column="day", time_unit="day", entity_columns=("account_id",)),
            ),
            measures=(
                mg.Measure("amount", "facts", "amount", additivity="additive"), mg.Measure("units", "other", "units", additivity="additive"),
                mg.Measure("bal", "snaps", "balance", additivity="semi_additive:last"),
            ),
            dimensions=(mg.Dimension("region", "regions", "label"),),
            links=(mg.Link("facts", "rid", "regions", "id", accepted=True), mg.Link("other", "rid", "regions", "id", accepted=True), mg.Link("snaps", "rid", "regions", "id", accepted=True)),
            time_units=("day", "month"),
        )
        period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
        for formula in ("SUM(amount) + SUM(units)", "SUM(bal)", "SUM(bal) + SUM(amount)"):
            with self.subTest(formula=formula):
                decision = mg.plan_metric(model, mg.Request(metric="M", formula=formula, filters=(mg.Filter("region", self._UNICODE),), period=period, group_by=("region",)), dialect=_SQLITE)
                self.assertTrue(decision.allowed, decision.message)
                text = decision.sql(_TSQL)
                literals = [n for n in sqlglot.parse_one(text, read=_TSQL).find_all(sx.Literal) if n.is_string]
                self.assertEqual([n for n in literals if not str(n.this).isascii()], [], text)  # none left as a plain non-ASCII literal
                self.assertGreaterEqual(len(list(sqlglot.parse_one(text, read=_TSQL).find_all(sx.National))), 1)
                self.assertNotIn(self._UNICODE, decision.sql(_SQLITE).replace(f"'{self._UNICODE}'", ""))

    def test_many_group_members_render_one_flat_selection_and_keep_all_sqlite_groups(self) -> None:
        members = (
            ("Site01", ("Site01", "SITE01", "site01 ")), ("Site02", ("Site02", "SITE02", "site02 ")),
            ("Site03", ("Site03", "SITE03", "site03 ")), ("Site04", ("Site04", "SITE04", "site04 ")),
            ("Site05", ("Site05", "SITE05", "site05 ")), ("Site06", ("Site06", "SITE06", "site06 ")),
            ("Site07", ("Site07", "SITE07", "site07 ")), ("Site08", ("Site08", "SITE08", "site08 ")),
            ("Site09", ("Site09", "SITE09", "site09 ")), ("Site10", ("Site10", "SITE10", "site10 ")),
            ("Site11", ("Site11", "SITE11", "site11 ")), ("Site12", ("Site12", "SITE12", "site12 ")),
            ("Site13", ("Site13", "SITE13", "site13 ")), ("Site14", ("Site14", "SITE14", "site14 ")),
            ("Site15", ("Site15", "SITE15", "site15 ")), ("Site16", ("Site16", "SITE16", "site16 ")),
            ("Site17", ("Site17", "SITE17", "site17 ")), ("Site18", ("Site18", "SITE18", "site18 ")),
            ("Site19", ("Site19", "SITE19", "site19 ")), ("Site20", ("Site20", "SITE20", "site20 ")),
            ("Site21", ("Site21", "SITE21", "site21 ")), ("Site22", ("Site22", "SITE22", "site22 ")),
            ("Site23", ("Site23", "SITE23", "site23 ")), ("Site24", ("Site24", "SITE24", "site24 ")),
            ("Site25", ("Site25", "SITE25", "site25 ")), ("Site26", ("Site26", "SITE26", "site26 ")),
            ("Site27", ("Site27", "SITE27", "site27 ")), ("Site28", ("Site28", "SITE28", "site28 ")),
            ("Site29", ("Site29", "SITE29", "site29 ")), ("Site30", ("Site30", "SITE30", "site30 ")),
            ("Site31", ("Site31", "SITE31", "site31 ")), ("Site32", ("Site32", "SITE32", "site32 ")),
            ("Site33", ("Site33", "SITE33", "site33 ")), ("Site34", ("Site34", "SITE34", "site34 ")),
            ("Site35", ("Site35", "SITE35", "site35 ")), ("Site36", ("Site36", "SITE36", "site36 ")),
            ("Site37", ("Site37", "SITE37", "site37 ")), ("Site38", ("Site38", "SITE38", "site38 ")),
            ("Site39", ("Site39", "SITE39", "site39 ")), ("Site40", ("Site40", "SITE40", "site40 ")),
            ("Site41", ("Site41", "SITE41", "site41 ")), ("Site42", ("Site42", "SITE42", "site42 ")),
            ("Site43", ("Site43", "SITE43", "site43 ")), ("Site44", ("Site44", "SITE44", "site44 ")),
            ("Site45", ("Site45", "SITE45", "site45 ")), ("Site46", ("Site46", "SITE46", "site46 ")),
            ("Site47", ("Site47", "SITE47", "site47 ")), ("Site48", ("Site48", "SITE48", "site48 ")),
            ("Site49", ("Site49", "SITE49", "site49 ")), ("Site50", ("Site50", "SITE50", "site50 ")),
            ("Site51", ("Site51", "SITE51", "site51 ")), ("Site52", ("Site52", "SITE52", "site52 ")),
            ("Site53", ("Site53", "SITE53", "site53 ")), ("Site54", ("Site54", "SITE54", "site54 ")),
            ("Site55", ("Site55", "SITE55", "site55 ")), ("Site56", ("Site56", "SITE56", "site56 ")),
            ("Site57", ("Site57", "SITE57", "site57 ")), ("Site58", ("Site58", "SITE58", "site58 ")),
            ("Site59", ("Site59", "SITE59", "site59 ")), ("Site60", ("Site60", "SITE60", "site60 ")),
        )
        model = mg.Model(
            tables=(mg.Table("facts", ("row_id",)),),
            measures=(mg.Measure("sales", "facts", "sales", additivity="additive"),),
            dimensions=(mg.Dimension("site", "facts", "site"),), links=(),
        )
        group_members = tuple(("site", label, spellings) for label, spellings in members)
        rows = [(group_index * 10 + raw_index, raw, raw_index)
                for group_index, (_, spellings) in enumerate(members, 1)
                for raw_index, raw in enumerate(spellings, 1)]
        rows.extend(((9001, None, 5), (9002, "", 7), (9003, "   ", 11), (9004, "unlisted", 13)))
        with sqlite3.connect(":memory:") as connection:
            connection.execute("CREATE TABLE facts (row_id INTEGER, site TEXT, sales INTEGER)")
            connection.executemany("INSERT INTO facts VALUES (?, ?, ?)", rows)
            decision = mg.plan_metric(model, mg.Request(metric="Sales", formula="SUM(sales)", group_by=("site",),
                                                        group_members=group_members), dialect=_SQLITE)
            self.assertTrue(decision.allowed, decision.message)
            groups = dict(connection.execute(decision.sql(_SQLITE)).fetchall())
            total = connection.execute("SELECT SUM(sales) FROM facts").fetchone()[0]
        self.assertEqual(len(groups), 62)
        self.assertTrue(all(groups[label] == 6 for label, _ in members))
        self.assertEqual(groups["MSG-SEM-23"], 23)
        self.assertEqual(groups["MSG-SEM-24"], 13)
        self.assertEqual(sum(groups.values()), total)
        text = decision.sql(_TSQL)
        tree = sqlglot.parse_one(text, read=_TSQL)
        branches = list(tree.find_all(sx.Case))
        self.assertEqual(len(branches), 2, text)  # the group column and its GROUP BY, the same flat selection
        for branch in branches:
            self.assertEqual(len(branch.args["ifs"]), 61, text)
            self.assertIsNone(branch.find_ancestor(sx.Case), text)  # SQL Server refuses more than ten levels of nesting
        self.assertNotIn("IIF(", text)

    def test_generated_names_do_not_shadow_columns_in_a_company_table(self) -> None:
        model = mg.Model(
            tables=(
                mg.Table("facts", ("entity_id", "latest_day"), time_column="latest_day", time_unit="day",
                         entity_columns=("entity_id",)),
                mg.Table("other", ("other_id",)), mg.Table("regions", ("region_id",)),
            ),
            measures=(
                mg.Measure("amount", "facts", "amount", additivity="additive"),
                mg.Measure("balance", "facts", "balance", additivity="semi_additive:avg"),
                mg.Measure("units", "other", "units", additivity="additive"),
            ),
            dimensions=(
                mg.Dimension("value", "regions", "label"),
                mg.Dimension("source_value", "facts", "value"),
                mg.Dimension("latest_day", "facts", "latest_day"),
                mg.Dimension("total_rows", "facts", "total_rows"),
                mg.Dimension("empty_rows", "facts", "empty_rows"),
                mg.Dimension("group_count", "facts", "group_count"),
                mg.Dimension("g3_dim_1", "facts", "g3_dim_1"),
                mg.Dimension("g3_grp_1", "facts", "g3_grp_1"),
                mg.Dimension("g3_avg_1", "facts", "g3_avg_1"),
            ),
            links=(mg.Link("facts", "region_id", "regions", "region_id", accepted=True),
                   mg.Link("other", "region_id", "regions", "region_id", accepted=True)),
            time_units=("day",),
        )
        request = mg.Request(metric="Combined", formula="SUM(amount) + SUM(balance) + SUM(units)",
                             group_by=("value",), group_members=(("value", "North", ("North",)),))
        with sqlite3.connect(":memory:") as connection:
            connection.executescript(
                "CREATE TABLE regions (region_id INTEGER PRIMARY KEY, label TEXT);"
                "CREATE TABLE facts (entity_id TEXT, latest_day TEXT, region_id INTEGER, amount INTEGER, balance REAL, "
                "total_rows INTEGER, empty_rows INTEGER, group_count INTEGER, g3_dim_1 TEXT, g3_grp_1 TEXT, "
                "g3_avg_1 TEXT, value TEXT, PRIMARY KEY (entity_id, latest_day));"
                "CREATE TABLE other (other_id INTEGER PRIMARY KEY, region_id INTEGER, units INTEGER);"
                "INSERT INTO regions VALUES (1, 'North');"
                "INSERT INTO facts VALUES ('A', '2026-12-01', 1, 10, 100, 1, 0, 1, 'x', 'y', 'z', 'source');"
                "INSERT INTO facts VALUES ('A', '2026-12-02', 1, 11, 120, 1, 0, 1, 'x', 'y', 'z', 'source');"
                "INSERT INTO other VALUES (1, 1, 5);"
            )
            decision = mg.plan_metric(model, request, dialect=_SQLITE)
            self.assertTrue(decision.allowed, decision.message)
            cursor = connection.execute(decision.sql(_SQLITE))
            columns = tuple(item[0] for item in cursor.description)
            rows = cursor.fetchall()
        self.assertEqual(len(set(columns)), 2)
        self.assertEqual(rows, [("North", 136.0)])
        self.assertEqual(columns[0], decision.columns[0])
        self.assertEqual(columns[-1], decision.columns[-1])
        text = decision.sql(_TSQL)
        self.assertIn("g3_dim_2", text)
        self.assertIn("g3_grp_2", text)
        self.assertIn("g3_avg_2", text)

    def test_r2a_period_boundaries_are_dates_in_tsql_so_dateformat_cannot_swap_day_and_month(self) -> None:
        period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
        decision = self._plan("SUM(amount)", period=period)
        text = decision.sql(_TSQL)
        self.assertIn(">= CAST('2026-02-01' AS DATE)", text)
        self.assertIn("< CAST('2026-03-01' AS DATE)", text)
        self.assertIn(">= '2026-02-01'", decision.sql(_SQLITE))  # SQLite stores ISO text: unchanged
        self.assertNotIn("CAST('2026", decision.sql(_SQLITE))
        # every plan form: the first/last/average rows, several facts and an ordinary filter all carry the same cast
        model = mg.Model(
            tables=(mg.Table("snaps", ("account_id", "day"), time_column="day", time_unit="day", entity_columns=("account_id",)),
                    mg.Table("other", ("id",), time_column="day", time_unit="day")),
            measures=(mg.Measure("bal", "snaps", "balance", additivity="semi_additive:last"), mg.Measure("units", "other", "units", additivity="additive")),
            dimensions=(), links=(), time_units=("day", "month"),
        )
        for formula in ("SUM(bal)", "SUM(bal) + SUM(units)"):
            text = mg.plan_metric(model, mg.Request(metric="M", formula=formula, period=period), dialect=_SQLITE).sql(_TSQL)
            self.assertNotRegex(text, r">= '2026|< '2026")
            self.assertGreaterEqual(text.count("AS DATE)"), 2)

    def test_r2b_every_reserved_word_used_as_a_table_or_column_name_is_quoted(self) -> None:
        words = sorted(mg._RESERVED)
        self.assertGreater(len(words), 150)
        for word in words:
            model = self._model(table=word.lower(), amount=word.lower(), region=word.lower())
            decision = self._plan(f"SUM(amount)", model, group_by=("region",), period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1)))
            text = decision.sql(_TSQL)
            self.assertIn(f"[{word.lower()}]", text, word)
            reparsed = sqlglot.parse_one(text, read=_TSQL)
            self.assertEqual(sorted({c.name for c in reparsed.find_all(sx.Column)} & {word.lower()}), [word.lower()], word)
            self.assertIn(f'"{word.lower()}"', decision.sql(_SQLITE), word)
        decision = self._plan("SUM(amount)", self._model(table="my facts", amount="my amount", region="order date"), group_by=("region",))
        self.assertIn("[my facts].[my amount]", decision.sql(_TSQL))
        self.assertIn("[order date]", decision.sql(_TSQL))

    def test_r2b_a_missing_or_damaged_reserved_word_file_refuses_instead_of_skipping_the_quoting(self) -> None:
        import tempfile
        from pathlib import Path
        self.assertGreater(len(mg._load_reserved(mg._RESERVED_FILE)), 150)  # the shipped file loads
        shipped = mg._RESERVED_FILE.read_text(encoding="utf-8").splitlines()
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "none.txt"
            empty = Path(folder) / "empty.txt"
            empty.write_text("# nothing\n", encoding="utf-8")
            junk = Path(folder) / "junk.txt"
            junk.write_bytes(b"\xff\xfe\x00bad")
            odd = Path(folder) / "odd.txt"
            odd.write_text("\n".join(f"WORD{i}" for i in range(200)) + "\n", encoding="utf-8")
            cut = Path(folder) / "cut.txt"  # cut at a line boundary: every remaining line is still a valid word
            cut.write_text("\n".join(shipped[:40]) + "\n", encoding="utf-8")
            no_end = Path(folder) / "no_end.txt"  # only the end line missing
            no_end.write_text("\n".join(shipped[:-1]) + "\n", encoding="utf-8")
            wrong = Path(folder) / "wrong.txt"  # a word dropped from the middle, end line kept
            wrong.write_text("\n".join(shipped[:50] + shipped[51:]) + "\n", encoding="utf-8")
            for path in (missing, empty, junk, odd, cut, no_end, wrong):
                with self.subTest(file=path.name):
                    with self.assertRaises((OSError, ValueError)):
                        mg._load_reserved(path)

    def test_r2b_a_plain_name_stays_unquoted(self) -> None:
        text = self._plan("SUM(amount)", group_by=("region",)).sql(_TSQL)
        self.assertEqual(text, "SELECT facts.region AS region, SUM(facts.amount) AS value FROM facts GROUP BY facts.region")


# ------------------------------------------------------------------------------------------------ round 7: names are data

_PIECES = ("--", "/*", "*/", ";", "'", '"', "[", "]", " ", "select", "order", "Ab", "\u00e9", "\u5317", "x", "7", "_", "%", "(", ")", ",", "\\", "--x")
_MIN_ALLOWED = 150


def _nasty(rng: random.Random, *, dots: bool = False) -> str:
    pieces = [rng.choice(_PIECES) for _ in range(rng.randint(1, 4))]
    name = "".join(pieces)
    if dots and rng.random() < 0.3:
        name = name[: rng.randint(0, len(name))] + "." + name[rng.randint(0, len(name)):]
    return name if name.strip() else "q" + name


def _reductions(name: str) -> list[str]:
    """What a SQL parser would make of the spelling: text before a comment or `;`, stripped, the last dotted piece."""
    found = []
    for mark in ("--", "/*", ";", "'", " "):
        found.append(name.split(mark)[0])
    found += [name.strip(), name.strip("[]\""), name.lower(), name.split(".")[-1]]
    return [f for f in dict.fromkeys(found) if f and f != name]


def _name_case(rng: random.Random) -> dict[str, Any]:
    """Three nasty physical names and a decoy for each: the table, its value column and its dimension column."""
    def pick(used: list[str]) -> str:
        while True:
            name = _nasty(rng)
            if name.casefold() not in {u.casefold() for u in used} and "." not in name:
                used.append(name)
                return name

    used: list[str] = ["id"]
    table, amount, label = pick(used), pick(used), pick(used)
    return {"table": table, "amount": amount, "label": label, "schema": rng.choice((None, "dbo"))}


def _model_for(case: dict[str, Any]) -> mg.Model:
    table = f"{case['schema']}.{case['table']}" if case["schema"] else case["table"]
    return mg.Model(
        tables=(mg.Table(table, ("id",)),), measures=(mg.Measure("amount", table, case["amount"], additivity="additive"),),
        dimensions=(mg.Dimension("region", table, case["label"]),), links=(),
    )


def _sqlite_quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _run_sqlite(case: dict[str, Any], sql: str) -> list[tuple[Any, ...]] | None:
    """Run the plan on SQLite with the real table beside decoys named what a parser would reduce the spelling to."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("ATTACH DATABASE ':memory:' AS dbo")
        where = "dbo." if case["schema"] else ""
        taken: set[str] = set()

        def make(table: str, amount: str, label: str, rows: list[tuple[Any, ...]]) -> bool:
            if table.casefold() in taken:
                return False
            columns = [("id", "INTEGER"), (amount, "INTEGER"), (label, "TEXT")]
            if len({c.casefold() for c, _ in columns}) < 3:
                return False
            taken.add(table.casefold())
            db.execute(f"CREATE TABLE {where}{_sqlite_quote(table)}({', '.join(_sqlite_quote(c) + ' ' + t for c, t in columns)})")
            db.executemany(f"INSERT INTO {where}{_sqlite_quote(table)} VALUES (?,?,?)", rows)
            return True

        if not make(case["table"], case["amount"], case["label"], [(1, 10, "x"), (2, 5, "y"), (3, 1, "x")]):
            return None
        for decoy in _reductions(case["table"]):
            make(decoy, case["amount"], case["label"], [(1, 1000, "x"), (2, 2000, "z")])
        return sorted(db.execute(sql).fetchall())
    finally:
        db.close()


class TestNamesAreDataNeverSql(unittest.TestCase):
    """Round 7 (Astra): a physical name is never parsed as SQL. `dbo.sales--archive` must stay that table, not become `dbo.sales`."""

    def test_the_astra_scenario_reads_the_named_table_not_its_reduction(self) -> None:
        for leaf in ("sales--archive", "sales/*archive*/", " sales", "sales;", "sa'les", 'sa"les', "sa]les", "sa[les"):
            with self.subTest(leaf=leaf):
                case = {"table": leaf, "amount": "amount", "label": "label", "schema": "dbo"}
                decision = mg.plan_metric(_model_for(case), mg.Request(metric="M", formula="SUM(amount)"), dialect=_SQLITE)
                self.assertTrue(decision.allowed, decision.message)
                self.assertEqual(_run_sqlite(case, decision.sql(_SQLITE)), [(16,)])

    def test_ambiguous_table_spellings_are_refused_with_a_plain_message(self) -> None:
        for name in ("", ".sales", "dbo.", "a.b.c", "dbo.[sales]", '"dbo".sales', "dbo.`sales`", "dbo.sa\nles", "sa\x00les", "[sales]"):
            with self.subTest(name=name):
                model = mg.Model(tables=(mg.Table(name, ("id",)),), measures=(mg.Measure("amount", name, "amount", additivity="additive"),), dimensions=(), links=())
                decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)"), dialect=_SQLITE)
                self.assertFalse(decision.allowed)
                self.assertTrue(decision.message)
                self.assertNotIn("Traceback", decision.message)

    def test_ordinary_names_render_the_same_sql_as_before(self) -> None:
        model = mg.Model(
            tables=(mg.Table("dbo.sales", ("id",)), mg.Table("regions", ("id",))), measures=(mg.Measure("amount", "dbo.sales", "amount", additivity="additive"),),
            dimensions=(mg.Dimension("region", "regions", "label"),), links=(mg.Link("dbo.sales", "rid", "regions", "id", accepted=True),),
        )
        decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", group_by=("region",)), dialect=_SQLITE)
        self.assertEqual(
            decision.sql(_TSQL),
            "SELECT regions.label AS region, SUM(t.amount) AS value FROM dbo.sales AS t LEFT JOIN regions ON regions.id = t.rid GROUP BY regions.label",
        )

    def test_seeded_nasty_names_for_table_column_and_dimension_give_the_right_rows(self) -> None:
        rng = random.Random(_SEED)
        allowed = refused = 0
        for index in range(_MIN_ALLOWED * 2):
            case = _name_case(rng)
            with self.subTest(index=index, case=case):
                for request in (
                    mg.Request(metric="M", formula="SUM(amount)"),
                    mg.Request(metric="M", formula="SUM(amount)", group_by=("region",)),
                    mg.Request(metric="M", formula="SUM(amount)", filters=(mg.Filter("region", "x"),)),
                ):
                    decision = mg.plan_metric(_model_for(case), request, dialect=_SQLITE)
                    spelled_quoted = (case["table"][0], case["table"][-1]) in {("[", "]"), ('"', '"'), ("`", "`")}  # ambiguous: refused by design
                    self.assertEqual(decision.allowed, not spelled_quoted, decision.message)
                    if not decision.allowed:
                        refused += 1
                        self.assertTrue(decision.message)
                        continue
                    allowed += 1
                    rows = _run_sqlite(case, decision.sql(_SQLITE))
                    if rows is None:
                        continue  # the real table and its decoy columns collide in SQLite: nothing to compare
                    expected = {(): [(16,)], ("region",): [("x", 11), ("y", 5)], ("filter",): [(11,)]}
                    key = request.group_by or (("filter",) if request.filters else ())
                    self.assertEqual(rows, expected[key], decision.sql(_SQLITE))
                    # the T-SQL text names exactly the intended table and columns (read back with the T-SQL parser)
                    tree = sqlglot.parse_one(decision.sql(_TSQL), read=_TSQL)
                    tables = {t.name for t in tree.find_all(sx.Table)}
                    columns = {c.name for c in tree.find_all(sx.Column)}
                    self.assertIn(case["table"], tables, decision.sql(_TSQL))
                    self.assertIn(case["amount"], columns, decision.sql(_TSQL))
        print(f"names property: allowed={allowed} refused={refused}")
        self.assertGreaterEqual(allowed, _MIN_ALLOWED)
        self.assertLess(refused, allowed // 4)  # refusal is the rare, explained case, not the way out


# ------------------------------------------------------------------------------------------------ live SQL Server

@contextmanager
def _live_connection() -> Iterator[Any]:
    """The live SQL proof's own settings, egress guard, loopback forwarder and TLS-in-TDS connect (read-only login). Yields a pytds
    connection, or raises unittest.SkipTest with an explicit reason. No connection setting is ever printed."""
    import keyring

    from autorag.engine.egress_guard import EgressGuard, LoopbackForwarder
    from autorag.engine.tds_tls import connect_tds_tls
    from autorag.proofs import prove_g1_live_sql as live

    svc = ConfigService(proof_override_path=live._PROOF_OVERRIDE_PATH)
    if not live.is_live_sql_configured(config_service=svc):
        raise unittest.SkipTest(_LIVE_SKIP)
    cfg = svc.load()
    settings = live._load_proof_settings(svc)
    password = keyring.get_password(str(settings["keyring_service"]), str(settings["username"]))
    host, port = str(settings["host"]), int(settings["port"])
    with tempfile.TemporaryDirectory() as tmp:
        guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=Path(tmp) / "audit.sqlite", last_block_path=Path(tmp) / "block.json")
        guard.allow_loopback_port(port)
        with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as forwarder:
            guard.allow_loopback_port(forwarder.listen_port)
            with guard.socket_guard.intercept_sockets():
                try:
                    connection = connect_tds_tls(
                        forwarder_host=forwarder.listen_host, forwarder_port=forwarder.listen_port, server_hostname=str(settings["expected_hostname"]),
                        cafile=live._resolve_path(str(settings["tls_cafile"])), user=str(settings["username"]), password=password,
                        database=str(settings["database"]), config_service=svc, egress_guard=guard,
                    )
                except Exception as error:  # the type only: a message could carry connection details
                    raise unittest.SkipTest(f"LIVE_SQL_UNREACHABLE: the configured SQL Server fixture did not accept the connection ({type(error).__name__})")
                try:
                    yield connection
                finally:
                    connection.close()


def _cell(value: Any, sql_type: str) -> str:
    if value is None:
        return f"CAST(NULL AS {sql_type})"
    if isinstance(value, str):
        return "CAST('" + value.replace("'", "''") + f"' AS {sql_type})"
    return f"CAST({value!r} AS {sql_type})"


def _values_cte(name: str, columns: list[str], types: list[str], rows: list[tuple[Any, ...]]) -> str:
    """`name AS (SELECT * FROM (VALUES ...) AS v(columns))`: a typed read-only input relation (at most 1000 rows)."""
    body = ", ".join("(" + ", ".join(_cell(v, t) for v, t in zip(row, types)) + ")" for row in rows)
    return f"{name} AS (SELECT * FROM (VALUES {body}) AS v({', '.join(columns)}))"


_SQL_TYPE = {"INTEGER": "int", "TEXT": "varchar(200)", "REAL": "float"}


def _run(connection: Any, with_clause: str, plan_sql: str) -> list[tuple[Any, ...]]:
    cursor = connection.cursor()
    try:
        cursor.execute(f"WITH {with_clause} {plan_sql}" if with_clause else plan_sql)
        return [tuple(float(v) if isinstance(v, Decimal) else v for v in row) for row in cursor.fetchall()]
    finally:
        cursor.close()


def _set(connection: Any, statement: str) -> None:
    """A session setting (no data read or written). One cursor at a time on a pytds connection."""
    cursor = connection.cursor()
    try:
        cursor.execute(statement)
    finally:
        cursor.close()


def _near(left: Any, right: Any, tolerance: float) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, str) or isinstance(right, str):
        return str(left) == str(right)
    return abs(float(left) - float(right)) <= tolerance


def _same_rows(left: list[tuple[Any, ...]], right: list[tuple[Any, ...]], tolerance: float) -> bool:
    def key(row: tuple[Any, ...]) -> tuple[Any, ...]:
        return tuple((0, "") if v is None else ((2, v) if isinstance(v, str) else (1, round(float(v), 4))) for v in row)

    if len(left) != len(right):
        return False
    return all(len(a) == len(b) and all(_near(x, y, tolerance) for x, y in zip(a, b)) for a, b in zip(sorted(left, key=key), sorted(right, key=key)))


class TestLiveSqlServerParity(unittest.TestCase):
    """Runs on the local dummy SQL Server Express (read-only; data through VALUES). Skips with an explicit reason when it is not there."""

    def setUp(self) -> None:
        self.tolerance = float(ConfigService().load().get("verifier.decimal_abs_tol"))

    def _plan(self, model: mg.Model, formula: str, **more: Any) -> str:
        decision = mg.plan_metric(model, mg.Request(metric="Parity", formula=formula, **more), dialect=_SQLITE)
        self.assertTrue(decision.allowed, f"{formula}: {decision.message}")
        return decision.sql(_TSQL)

    def test_astra_integer_average_both_forms_give_one_and_a_half(self) -> None:
        source = (
            "stock_samples AS (SELECT item_id, sample_day, qty FROM (VALUES (1, CAST('2026-02-01' AS date), CAST(1 AS int)), "
            "(1, CAST('2026-02-02' AS date), CAST(2 AS int))) AS v(item_id, sample_day, qty))"
        )
        with _live_connection() as connection:
            for additivity, formula in (("additive", "AVG(qty)"), ("semi_additive:avg", "SUM(qty)")):
                with self.subTest(additivity=additivity):
                    model = mg.Model(
                        tables=(mg.Table("stock_samples", ("item_id", "sample_day"), time_column="sample_day", time_unit="day"),),
                        measures=(mg.Measure("qty", "stock_samples", "qty", additivity=additivity),), dimensions=(), links=(), time_units=("day", "month"),
                    )
                    rows = _run(connection, source, self._plan(model, formula))
                    self.assertEqual(len(rows), 1)
                    self.assertAlmostEqual(float(rows[0][0]), 1.5, delta=self.tolerance)

    def test_every_average_path_gives_the_exact_mean_on_integer_data(self) -> None:
        samples = _values_cte(
            "samples", ["item_id", "day", "qty", "qty2", "gid"], ["int", "varchar(20)", "int", "int", "int"],
            [(1, "2026-02-01", 1, 2, 1), (1, "2026-02-02", 2, 8, 1), (2, "2026-02-01", 3, 4, 2), (2, "2026-02-02", 4, 4, 2), (3, "2026-02-03", 1, 1, None)],
        )
        groups = _values_cte("groups", ["id", "label"], ["int", "varchar(20)"], [(1, "x"), (2, "y")])
        other = _values_cte("other", ["id", "units", "gid", "day"], ["int", "int", "int", "varchar(20)"], [(1, 1, 1, "2026-02-01"), (2, 2, 1, "2026-02-02"), (3, 7, 2, "2026-02-03")])
        period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
        model = mg.Model(
            tables=(mg.Table("samples", ("item_id", "day"), time_column="day", time_unit="day"), mg.Table("groups", ("id",)), mg.Table("other", ("id",), time_column="day", time_unit="day")),
            measures=(
                mg.Measure("qty", "samples", "qty", additivity="additive"), mg.Measure("stock", "samples", "qty", additivity="semi_additive:avg"), mg.Measure("units", "other", "units", additivity="additive"),
                mg.Measure("top", "samples", "qty", additivity="additive"), mg.Measure("bottom", "samples", "qty2", additivity="additive"),
            ),
            dimensions=(mg.Dimension("grp", "groups", "label"), mg.Dimension("item", "samples", "item_id")),
            links=(mg.Link("samples", "gid", "groups", "id", accepted=True), mg.Link("other", "gid", "groups", "id", accepted=True)),
            time_units=("day", "month"),
        )
        # per item the mean of the snapshots: item 1 -> 1.5, item 2 -> 3.5, item 3 -> 1 (no group: its group is NULL, and no `other` row has it: NULL);
        # the ordinary mean of qty is 11/5
        cases: list[tuple[str, dict[str, Any], list[tuple[Any, ...]]]] = [
            ("AVG(qty)", {}, [(2.2,)]),
            ("AVG(qty)", {"group_by": ("grp",)}, [("x", 1.5), ("y", 3.5), (None, 1.0)]),
            ("SUM(stock)", {"period": period}, [(1.5 + 3.5 + 1.0,)]),
            ("SUM(stock)", {"group_by": ("item",), "period": period}, [(1, 1.5), (2, 3.5), (3, 1.0)]),
            ("SUM(stock)", {"group_by": ("grp",), "period": period}, [("x", 1.5), ("y", 3.5), (None, 1.0)]),
            ("AVG(qty) + SUM(units)", {"group_by": ("grp",), "period": period}, [("x", 1.5 + 3), ("y", 3.5 + 7), (None, None)]),
            ("SUM(stock) + AVG(units)", {"group_by": ("grp",), "period": period}, [("x", 1.5 + 1.5), ("y", 3.5 + 7.0), (None, None)]),
            ("AVG(top / bottom)", {"row_ratio_average": True}, [((0.5 + 0.25 + 0.75 + 1.0 + 1.0) / 5,)]),
        ]
        with _live_connection() as connection:
            for formula, more, expected in cases:
                with self.subTest(formula=formula, more=sorted(more)):
                    rows = _run(connection, f"{samples}, {groups}, {other}", self._plan(model, formula, **more))
                    self.assertTrue(_same_rows(rows, expected, self.tolerance), f"{formula} {more}: {rows} != {expected}")

    def test_the_fixture_case_plans_give_on_sql_server_what_they_give_on_sqlite(self) -> None:
        compared = skipped = 0
        with tempfile.TemporaryDirectory() as tmp:
            db_path = g3_fixture.build_g3_sqlite(Path(tmp) / "g3.sqlite")
            lite = sqlite3.connect(db_path)
            try:
                tables: dict[str, tuple[list[str], list[str], list[tuple[Any, ...]]]] = {}
                for (name,) in lite.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                    info = lite.execute(f"PRAGMA table_info({name})").fetchall()
                    tables[name] = (
                        [c[1] for c in info], [_SQL_TYPE.get(str(c[2]).upper(), "varchar(200)") for c in info],
                        lite.execute(f"SELECT * FROM {name}").fetchall(),
                    )
                plans = _recorded_plans()
                fixture_plans = [d for d in plans if {t.name for t in d.plan.find_all(sx.Table)} <= set(tables)]
                self.assertGreaterEqual(len(fixture_plans), 9)
                with _live_connection() as connection:
                    for number, decision in enumerate(fixture_plans):
                        used = sorted({t.name for t in decision.plan.find_all(sx.Table)})
                        if any(len(tables[n][2]) > 1000 for n in used):
                            skipped += 1  # a VALUES list holds at most 1000 rows (core_metric_sales has 50000)
                            continue
                        try:
                            expected = lite.execute(decision.sql(_SQLITE)).fetchall()
                        except sqlite3.Error:
                            skipped += 1  # recorded against a modified fixture in its own test: not comparable here
                            continue
                        with_clause = ", ".join(_values_cte(n, *tables[n]) for n in used)
                        rows = _run(connection, with_clause, decision.sql(_TSQL))
                        compared += 1
                        self.assertTrue(_same_rows(rows, expected, self.tolerance), f"fixture plan {number}: {decision.sql(_TSQL)}\n{rows} != {expected}")
            finally:
                lite.close()
        print(f"fixture plans compared on SQL Server: {compared}, skipped (more than 1000 rows or not on the fixture): {skipped}")
        self.assertGreaterEqual(compared, 9)

    def test_generated_formula_trees_give_on_sql_server_what_the_independent_evaluator_says(self) -> None:
        rng = random.Random(_SEED)
        facts_cols, regions_cols = ["id", "rid", "va", "vb", "t"], ["id", "label"]
        counts = {"trees": 0, "compared": 0, "refused": 0, "unspecified": 0, "grouped": 0, "average": 0}
        with _live_connection() as connection:
            while (counts["compared"] < 120 or counts["average"] < 15) and counts["trees"] < 900:
                counts["trees"] += 1
                tree = gen.generate(rng, rng.randint(1, 4))
                text = gen.render(tree)
                rows = gen.random_rows(rng)
                grouped = rng.random() < 0.4
                ids = {"N": 1, "S": 2, None: None}
                facts = [(i, ids[r["group"]], r["a"], r["b"], r["c"]) for i, r in enumerate(rows, 1)]
                model = mg.Model(
                    tables=(mg.Table("facts", ("id",)), mg.Table("regions", ("id",))),
                    measures=(mg.Measure("a", "facts", "va", additivity="additive"), mg.Measure("b", "facts", "vb", additivity="additive"), mg.Measure("c", "facts", "t", additivity="additive")),
                    dimensions=(mg.Dimension("region", "regions", "label"),), links=(mg.Link("facts", "rid", "regions", "id", accepted=True),),
                )
                where = f"seed={_SEED} tree={counts['trees']} grouped={grouped} formula={text}"
                decision = mg.plan_metric(model, mg.Request(metric="M", formula=text, group_by=("region",) if grouped else ()), dialect=_SQLITE)
                expected = gen.evaluate_by_group(tree, rows) if grouped else gen.evaluate(tree, rows)
                if expected is gen.UNSPECIFIED:
                    counts["unspecified"] += 1
                    continue
                if expected is gen.UNDEFINED:
                    self.assertFalse(decision.allowed, where)
                if not decision.allowed:
                    counts["refused"] += 1
                    continue
                self.assertIsNot(expected, gen.UNDEFINED, where)
                with_clause = ", ".join((
                    _values_cte("facts", facts_cols, ["int"] * 5, facts),
                    _values_cte("regions", regions_cols, ["int", "varchar(20)"], [(1, "N"), (2, "S")]),
                ))
                actual = _run(connection, with_clause, decision.sql(_TSQL))
                counts["compared"] += 1
                counts["grouped"] += grouped
                counts["average"] += "AVG" in text
                if grouped:
                    got = {row[0]: row[-1] for row in actual}
                    self.assertEqual(set(got), set(expected), where)
                    pairs = [(got[key], expected[key]) for key in expected]
                else:
                    self.assertEqual(len(actual), 1, where)
                    pairs = [(actual[0][0], expected)]
                for have, want in pairs:
                    self.assertTrue(_near(have, want, 1e-6), f"{where}: SQL Server {have!r} != evaluator {want!r}")
        print("live generated trees:", counts)
        self.assertGreaterEqual(counts["compared"], 100, counts)
        self.assertGreater(counts["average"], 10, counts)
        self.assertGreater(counts["grouped"], 20, counts)

    # ------------------------------------------------------------------ round 6 sweep

    def test_r1_unicode_filters_where_and_case_literals_select_the_right_rows_whatever_the_code_page(self) -> None:
        target = "\u5317"
        model = mg.Model(
            tables=(mg.Table("facts", ("id",)),), measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(mg.Dimension("region", "facts", "region"),), links=(),
        )
        source = (
            "facts AS (SELECT id, region, amount FROM (VALUES (1, CAST(NCHAR(0x5317) AS nvarchar(10)), 10), "
            "(2, CAST(N'?' AS nvarchar(10)), 90)) AS v(id, region, amount))"
        )
        requests = (
            ("filter", mg.Request(metric="Regional total", formula="SUM(amount)", filters=(mg.Filter("region", target),))),
            ("where", mg.Request(metric="Regional total", formula="SUM(amount)", where=f"region = '{target}'")),
            ("conditional aggregate", mg.Request(metric="Regional total", formula=f"SUM(CASE WHEN region = '{target}' THEN amount ELSE 0 END)")),
        )
        with _live_connection() as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT CAST(DATABASEPROPERTYEX(DB_NAME(), 'Collation') AS varchar(80)), "
                "CAST(COLLATIONPROPERTY(CAST(DATABASEPROPERTYEX(DB_NAME(), 'Collation') AS varchar(80)), 'CodePage') AS int), "
                f"CONVERT(nvarchar(10), '{target}')"
            )
            collation, code_page, converted = cursor.fetchone()
            cursor.close()
            print(f"observed database: collation={collation} code page={code_page}; a plain literal of {ascii(target)} reads as {ascii(converted)}")
            for label, request in requests:
                with self.subTest(label=label):
                    decision = mg.plan_metric(model, request, dialect=_SQLITE)
                    self.assertTrue(decision.allowed, decision.message)
                    self.assertIn(f"N'{target}'", decision.sql(_TSQL))
                    self.assertEqual(_run(connection, source, decision.sql(_TSQL)), [(10,)])

    def test_r2a_a_datetime_column_is_filtered_by_the_right_days_under_a_day_month_year_dateformat(self) -> None:
        # dates written as 'YYYYMMDD' (language independent); the days 1..3 would swap with the month under `SET DATEFORMAT dmy`
        source = (
            "facts AS (SELECT id, day, amount FROM (VALUES (1, CONVERT(datetime, '20260102', 112), 1), (2, CONVERT(datetime, '20260201', 112), 10), "
            "(3, CONVERT(datetime, '20260203', 112), 100), (4, CONVERT(datetime, '20260301', 112), 1000)) AS v(id, day, amount))"
        )
        model = mg.Model(
            tables=(mg.Table("facts", ("id",), time_column="day", time_unit="day"),), measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(), links=(), time_units=("day", "month"),
        )
        decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_SQLITE)
        with _live_connection() as connection:
            try:
                for setting in ("mdy", "dmy", "ymd"):
                    _set(connection, f"SET DATEFORMAT {setting}")
                    with self.subTest(dateformat=setting):
                        self.assertEqual(_run(connection, source, decision.sql(_TSQL)), [(110,)])
                # the premise: the bare ISO string literal IS misread under dmy (it is the reason for the cast)
                _set(connection, "SET DATEFORMAT dmy")
                cursor = connection.cursor()
                cursor.execute(f"WITH {source} SELECT SUM(facts.amount) AS value FROM facts WHERE facts.day >= '2026-02-01' AND facts.day < '2026-03-01'")
                bare = [tuple(row) for row in cursor.fetchall()]
                cursor.close()
                print(f"bare 'YYYY-MM-DD' literal under DATEFORMAT dmy gives {bare}; the cast gives [(110,)]")
                self.assertNotEqual(bare, [(110,)])
            finally:
                _set(connection, "SET DATEFORMAT mdy")

    def test_r2a_a_date_and_a_text_date_column_give_the_same_rows(self) -> None:
        period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
        model = mg.Model(
            tables=(mg.Table("facts", ("id",), time_column="day", time_unit="day"),), measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(), links=(), time_units=("day", "month"),
        )
        decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", period=period), dialect=_SQLITE)
        days = ("2026-01-31", "2026-02-01", "2026-02-28", "2026-03-01")
        with _live_connection() as connection:
            for sql_type in ("date", "datetime2", "datetime", "varchar(10)"):
                rows = ", ".join(f"({i}, CAST('{d}' AS {sql_type}), {10 ** i})" for i, d in enumerate(days))
                with self.subTest(column_type=sql_type):
                    self.assertEqual(_run(connection, f"facts AS (SELECT * FROM (VALUES {rows}) AS v(id, day, amount))", decision.sql(_TSQL)), [(110,)])

    def test_r2b_reserved_word_and_spaced_names_run_on_sql_server(self) -> None:
        model = mg.Model(
            tables=(mg.Table("select", ("id",), time_column="order", time_unit="day"),),
            measures=(mg.Measure("amount", "select", "group", additivity="additive"),), dimensions=(mg.Dimension("region", "select", "my label"),), links=(), time_units=("day", "month"),
        )
        source = (
            "[select] AS (SELECT * FROM (VALUES (1, CAST('2026-02-03' AS date), 5, 'x'), (2, CAST('2026-02-04' AS date), 7, 'x'), "
            "(3, CAST('2026-02-05' AS date), 11, 'y'), (4, CAST('2025-12-05' AS date), 1000, 'y')) AS v(id, [order], [group], [my label]))"
        )
        decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", group_by=("region",), period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_SQLITE)
        self.assertIn("[select]", decision.sql(_TSQL))
        with _live_connection() as connection:
            self.assertTrue(_same_rows(_run(connection, source, decision.sql(_TSQL)), [("x", 12), ("y", 11)], self.tolerance))

    def test_r2c_case_and_trailing_space_are_equal_on_sql_server_and_different_on_sqlite_a_pinned_dialect_difference(self) -> None:
        """Known dialect difference, NOT changed: SQL Server's default collation is case-insensitive and ignores trailing spaces in
        comparisons; SQLite compares exactly. The same plan therefore groups 'North' and 'north' together on SQL Server only."""
        model = mg.Model(
            tables=(mg.Table("facts", ("id",)),), measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(mg.Dimension("region", "facts", "region"),), links=(),
        )
        data = [(1, "North", 1), (2, "north", 10), (3, "NORTH ", 100), (4, "South", 1000)]
        grouped = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", group_by=("region",)), dialect=_SQLITE)
        filtered = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", filters=(mg.Filter("region", "north"),)), dialect=_SQLITE)
        lite = sqlite3.connect(":memory:")
        lite.executescript("CREATE TABLE facts(id INTEGER, region TEXT, amount INTEGER);")
        lite.executemany("INSERT INTO facts VALUES (?,?,?)", data)
        self.assertEqual(sorted(lite.execute(grouped.sql(_SQLITE)).fetchall()), [("NORTH ", 100), ("North", 1), ("South", 1000), ("north", 10)])
        self.assertEqual(lite.execute(filtered.sql(_SQLITE)).fetchall(), [(10,)])
        source = _values_cte("facts", ["id", "region", "amount"], ["int", "varchar(20)", "int"], data)
        with _live_connection() as connection:
            cursor = connection.cursor()
            cursor.execute("SELECT CAST(DATABASEPROPERTYEX(DB_NAME(), 'Collation') AS varchar(80))")
            collation = cursor.fetchone()[0]
            cursor.close()
            if "_CI_" not in str(collation):
                self.skipTest(f"the pinned behaviour is the case-insensitive default; this database uses {collation}")
            rows = _run(connection, source, grouped.sql(_TSQL))
            self.assertEqual(sorted(r[1] for r in rows), [111, 1000])  # the three spellings are ONE group on SQL Server
            self.assertEqual(_run(connection, source, filtered.sql(_TSQL)), [(111,)])

    def test_r2d_a_sum_over_int_that_passes_two_billion_fails_loudly_on_sql_server_never_silently(self) -> None:
        """Known limit, reported to the PM: the model does not know column types, and no exact widening exists that is safe for every
        type (BIGINT truncates decimals, FLOAT loses exactness). SUM(int) overflow is an error (never a wrong number)."""
        model = mg.Model(
            tables=(mg.Table("facts", ("id",)),), measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),), dimensions=(), links=(),
        )
        decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)"), dialect=_SQLITE)
        source = _values_cte("facts", ["id", "amount"], ["int", "int"], [(1, 2_000_000_000), (2, 2_000_000_000)])
        with _live_connection() as connection:
            with self.assertRaises(Exception) as caught:
                _run(connection, source, decision.sql(_TSQL))
            self.assertIn("overflow", str(caught.exception).lower())
            wide = _values_cte("facts", ["id", "amount"], ["int", "bigint"], [(1, 2_000_000_000), (2, 2_000_000_000)])
            self.assertEqual(_run(connection, wide, decision.sql(_TSQL)), [(4_000_000_000,)])

    def test_r7_nasty_names_run_on_sql_server_and_decoys_stay_unread(self) -> None:
        rng = random.Random(_SEED + 7)
        ran = 0
        with _live_connection() as connection:
            while ran < 12:
                case = _name_case(rng)
                case["schema"] = None
                if any(ch in case["table"] for ch in ("\u00e9", "\u5317")):
                    pass  # non-ASCII names are fine in an nvarchar identifier
                taken = {case["table"].casefold()}
                cte_ok = True
                parts = [self._cte(case["table"], case["amount"], case["label"], [(1, 10, "x"), (2, 5, "y"), (3, 1, "x")])]
                for decoy in _reductions(case["table"]):
                    if decoy.casefold() not in taken and decoy.strip():
                        taken.add(decoy.casefold())
                        parts.append(self._cte(decoy, case["amount"], case["label"], [(1, 1000, "x"), (2, 2000, "z")]))
                if len({case["amount"].casefold(), case["label"].casefold(), "id"}) < 3:
                    cte_ok = False
                if not cte_ok:
                    continue
                for request, expected in (
                    (mg.Request(metric="M", formula="SUM(amount)"), [(16,)]),
                    (mg.Request(metric="M", formula="SUM(amount)", group_by=("region",)), [("x", 11), ("y", 5)]),
                ):
                    decision = mg.plan_metric(_model_for(case), request, dialect=_SQLITE)
                    self.assertTrue(decision.allowed, decision.message)
                    try:
                        rows = sorted(_run(connection, ", ".join(parts), decision.sql(_TSQL)))
                    except Exception as error:  # SQL Server also folds trailing spaces and accents: a decoy equal to the table under its collation
                        if "Duplicate common table expression" in str(error) or "specified more than once" in str(error):
                            break
                        raise
                    self.assertEqual(rows, expected, decision.sql(_TSQL))
                else:
                    ran += 1

    @staticmethod
    def _cte(table: str, amount: str, label: str, rows: list[tuple[Any, ...]]) -> str:
        def bracket(name: str) -> str:
            return "[" + name.replace("]", "]]") + "]"

        values = ", ".join("(" + ", ".join(str(v) if isinstance(v, int) else "N'" + str(v).replace("'", "''") + "'" for v in row) + ")" for row in rows)
        return f"{bracket(table)} AS (SELECT * FROM (VALUES {values}) AS v(id, {bracket(amount)}, {bracket(label)}))"


if __name__ == "__main__":
    unittest.main()
