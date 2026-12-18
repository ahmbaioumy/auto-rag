"""WO-G3-KNOW S5b: metric guards (SEMANTIC_CONTRACT 10.5) and the nine CORE-METRIC-02-G3 cases (10.8).

Each test was written from the contract text first; the expected numbers are then compared with the independently authored
fixtures/g3/answer_key.yaml (never edited here). Every allowed case EXECUTES the guard's own plan on the fixture database and
equals the key; the oracle SQL (autorag/testsupport/g3_oracle.py) is a separate cross-check. A refusal must run no SQL at all.
"""

from __future__ import annotations

import datetime as dt
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

import yaml

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService, get_message
from autorag.tests.test_g3_definition import _item as _definition_item
from autorag.testsupport import g3_fixture, g3_metric_model, g3_netguard, g3_oracle

_ROOT = Path(__file__).resolve().parents[2]
_G3 = Path(__file__).resolve().parent / "fixtures" / "g3"
_KIT = _ROOT / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
_BENCHMARK = _KIT / "docs" / "V6_1_BENCHMARK_RESULTS.md"
_SQLITE = "sqlite"
_TSQL = "tsql"
_SEED = 20261218

_GUARD: object | None = None
_TMP: tempfile.TemporaryDirectory[str] | None = None
_DB_PATH: Path | None = None
_KEY: dict[str, Any] = {}
_ITEMS: list[Any] = []


def setUpModule() -> None:
    global _GUARD, _TMP, _DB_PATH, _KEY, _ITEMS
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]
    _TMP = tempfile.TemporaryDirectory()
    _DB_PATH = g3_fixture.build_g3_sqlite(Path(_TMP.name) / "g3.sqlite")
    _KEY = yaml.safe_load((_G3 / "answer_key.yaml").read_text(encoding="utf-8"))["vectors"]
    _ITEMS = g3_metric_model.load_items()


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]
    if _TMP is not None:
        _TMP.cleanup()


# ---------------------------------------------------------------- the model of the fixture (test side only)

def _model() -> mg.Model:
    return g3_metric_model.build_model()


def _kpi_formula(kpi_id: str) -> str:
    return g3_metric_model.kpi_formula(_ITEMS, kpi_id)


def _item(item_id: str) -> Any:
    return next(i for i in _ITEMS if i.item_id == item_id)


def _key(vector: str) -> Any:
    return _KEY[vector]["result"]


def _day(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def _tolerance() -> float:
    return float(ConfigService().load().get("verifier.decimal_abs_tol"))


class _Db:
    """A read-only connection that counts every statement it is asked to run."""

    def __init__(self, path: Path) -> None:
        self.conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        self.executed = 0
        self.conn.set_trace_callback(self._count)

    def _count(self, _statement: str) -> None:
        self.executed += 1

    def run(self, decision: mg.Decision) -> list[tuple[Any, ...]]:
        if not (decision.allowed and decision.plan is not None):
            raise AssertionError(f"refused decision has no plan to run: {decision.reason}")
        return self.conn.execute(decision.sql(_SQLITE)).fetchall()

    def scalar(self, sql: str, args: tuple[Any, ...] = ()) -> Any:
        return self.conn.execute(sql, args).fetchone()[0]

    def close(self) -> None:
        self.conn.close()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        assert _DB_PATH is not None
        self.db = _Db(_DB_PATH)
        self.addCleanup(self.db.close)
        self.model = _model()
        self.tol = _tolerance()

    def plan(self, metric: str, formula: str, **more: Any) -> mg.Decision:
        self.mark = self.db.executed  # statements run so far; planning (or refusing) must add none
        return mg.plan_metric(self.model, mg.Request(metric=metric, formula=formula, **more), dialect=_SQLITE)

    def assertSame(self, actual: Any, expected: Any, msg: str = "") -> None:
        if expected is None:
            self.assertIsNone(actual, msg)
        elif isinstance(expected, int) and not isinstance(expected, bool):
            self.assertEqual(actual, expected, msg)  # integer counts and sums are exact
        else:
            self.assertAlmostEqual(float(actual), float(expected), delta=self.tol, msg=msg)

    def assertRefusedWithoutSql(self, decision: mg.Decision, message_id: str) -> None:
        self.assertFalse(decision.allowed)
        self.assertIsNone(decision.plan)
        self.assertEqual(decision.message_id, message_id)
        self.assertEqual(self.db.executed, getattr(self, "mark", 0), "a refused request must run no SQL")
        with self.assertRaises(AssertionError):
            self.db.run(decision)


# ---------------------------------------------------------------- CORE-METRIC-02-G3-01 .. 09

class TestG3Cases(_Base):
    def test_01_distinct_count_is_recomputed_from_base_keys_never_summed(self) -> None:
        key = _key("CORE-METRIC-02-G3-01")
        for formula in (_kpi_formula("BUYER_COUNT"), "COUNT(DISTINCT buyer_code)"):
            with self.subTest(formula=formula):
                decision = self.plan("Buyer count", formula, period=None)
                self.assertTrue(decision.allowed)
                text = decision.sql(_SQLITE).upper()
                self.assertIn("COUNT(DISTINCT", text)
                self.assertNotIn("SUM(", text)
                self.assertSame(self.db.run(decision)[0][0], key)
        # the trap is real: summing the per-store distinct counts gives another number
        per_store = self.db.scalar("SELECT SUM(n) FROM (SELECT COUNT(DISTINCT buyer_code) AS n FROM orders GROUP BY store_id)")
        self.assertNotEqual(per_store, key)
        # by region the planner recomputes inside each group, and the groups' numbers do not add up to the total
        decision = self.plan("Buyer count", _kpi_formula("BUYER_COUNT"), group_by=("region",))
        rows = dict(self.db.run(decision))
        expected = dict(self.db.conn.execute(
            "SELECT s.region, COUNT(DISTINCT o.buyer_code) FROM orders o JOIN stores s ON s.store_id = o.store_id GROUP BY s.region"
        ).fetchall())
        self.assertEqual(rows, expected)
        self.assertNotEqual(sum(rows.values()), key)

    def test_01_adding_up_distinct_counts_across_groups_is_refused(self) -> None:
        before = self.db.executed
        decision = self.plan("Buyer count", _kpi_formula("BUYER_COUNT"), group_by=("region",), sum_across=("region",))
        self.assertEqual(before, self.db.executed)
        self.assertRefusedWithoutSql(decision, "MSG-GRD-01")
        self.assertIn("Buyer count", decision.message)

    def test_02_request_finer_than_the_stored_grain_is_refused_and_no_sql_runs(self) -> None:
        key = _key("CORE-METRIC-02-G3-02")
        decision = self.plan("Target total", _kpi_formula("TARGET_TOTAL"), time_unit="day")
        self.assertRefusedWithoutSql(decision, key["message_id"])
        self.assertEqual(decision.reason, "finer_than_grain")
        self.assertEqual(
            decision.message, get_message("MSG-SEM-04", metric="Target total", source_grain="store and month", requested_grain="day"),
        )
        # the declared grain is the verified grain: 16 rows, 16 distinct store+month pairs, no duplicates (key)
        table = next(t for t in self.model.tables if t.name == "store_month_targets")
        self.assertEqual(list(table.grain), key["verified_grain"])
        cols = ", ".join(table.grain)
        rows = self.db.scalar("SELECT COUNT(*) FROM store_month_targets")
        unique = self.db.scalar(f"SELECT COUNT(*) FROM (SELECT {cols} FROM store_month_targets GROUP BY {cols})")
        dup = self.db.scalar(f"SELECT COUNT(*) FROM (SELECT {cols} FROM store_month_targets GROUP BY {cols} HAVING COUNT(*) > 1)")
        self.assertEqual((rows, unique, dup), (key["row_count"], key["unique_grain_count"], key["duplicate_grain_groups"]))

    def test_02_the_stored_grain_or_coarser_is_allowed(self) -> None:
        for unit in ("month", None):
            with self.subTest(unit=unit):
                decision = self.plan("Target total", _kpi_formula("TARGET_TOTAL"), time_unit=unit)
                self.assertTrue(decision.allowed)
                self.assertSame(self.db.run(decision)[0][0], self.db.scalar("SELECT SUM(target_amount) FROM store_month_targets"))

    def test_03_join_that_fans_out_is_correct_after_pre_aggregation_to_the_fact_grain(self) -> None:
        key = _key("CORE-METRIC-02-G3-03")
        decision = self.plan("Shipping total", _kpi_formula("SHIPPING_TOTAL"), join_tables=("order_lines",))
        self.assertTrue(decision.allowed)
        self.assertNotIn("order_lines", decision.sql(_SQLITE))
        self.assertSame(self.db.run(decision)[0][0], key["value"])
        self.assertNotEqual(key["value"], key["trap_value"])
        # two measures recorded at different grains are each summed at their own grain, then combined
        both = self.plan("Shipping plus lines", f"{_kpi_formula('SHIPPING_TOTAL')} + {_kpi_formula('LINES_TOTAL')}")
        self.assertTrue(both.allowed)
        lines = self.db.scalar("SELECT SUM(line_amount) FROM order_lines")
        self.assertSame(self.db.run(both)[0][0], key["value"] + lines)

    def test_03_pre_aggregated_blocks_combine_per_group(self) -> None:
        decision = self.plan("Shipping plus sales", "SUM(shipping_fee) + SUM(sales_amount)", group_by=("region",))
        self.assertTrue(decision.allowed)
        rows = dict(self.db.run(decision))
        ship = dict(self.db.conn.execute(
            "SELECT s.region, SUM(o.shipping_fee) FROM orders o JOIN stores s ON s.store_id = o.store_id GROUP BY s.region").fetchall())
        sales = dict(self.db.conn.execute(
            "SELECT s.region, SUM(d.sales_amount) FROM daily_sales d JOIN stores s ON s.store_id = d.store_id GROUP BY s.region").fetchall())
        for region in set(ship) | set(sales):
            self.assertEqual(rows[region], ship.get(region, 0) + sales.get(region, 0), region)

    def test_03_a_dimension_or_filter_only_a_finer_table_has_is_refused(self) -> None:
        by_line = self.plan("Shipping total", _kpi_formula("SHIPPING_TOTAL"), group_by=("line_product",))
        self.assertRefusedWithoutSql(by_line, "MSG-SEM-04")
        self.assertEqual(by_line.reason, "finer_than_grain")
        filtered = self.plan("Shipping total", _kpi_formula("SHIPPING_TOTAL"), filters=(mg.Filter("line_product", "1"),))
        self.assertRefusedWithoutSql(filtered, "MSG-GRD-04")
        self.assertEqual(filtered.reason, "fan_out")

    def test_03_a_link_nobody_confirmed_is_not_used(self) -> None:
        loose = mg.Model(
            tables=self.model.tables, measures=self.model.measures, dimensions=self.model.dimensions, time_units=self.model.time_units,
            links=tuple(
                mg.Link(l.child_table, l.child_column, l.parent_table, l.parent_column, accepted=l.child_table != "orders")
                for l in self.model.links
            ),
        )
        self.mark = self.db.executed
        decision = mg.plan_metric(loose, mg.Request(metric="Shipping total", formula="SUM(shipping_fee)", group_by=("region",)), dialect=_SQLITE)
        self.assertRefusedWithoutSql(decision, "MSG-GRD-05")

    def test_04_definition_that_changes_on_a_date_answers_each_side_from_its_own_item(self) -> None:
        key = _key("CORE-METRIC-02-G3-04")
        settings = kr.ResolveSettings.from_config()
        windows = ((_day("2026-02-28"), (_day("2026-02-01"), _day("2026-03-01"))), (_day("2026-03-01"), (_day("2026-03-01"), _day("2026-04-01"))))
        values = []
        for expected, (as_of, period) in zip(key["resolution"], windows):
            out = kr.resolve("cm02_04", {}, as_of, _Reader(_ITEMS), settings)
            self.assertEqual((out.status, out.winner_ids[0]), (expected["status"], expected["winner_item_id"]))
            self.assertEqual(list(out.also_ids), expected["also_item_ids"])
            self.assertEqual(list(out.ignored_ids), expected["ignored_item_ids"])
            decision = mg.plan_resolved(out, _ITEMS, self.model, metric="Net sales", period=period, dialect=_SQLITE)
            self.assertTrue(decision.allowed, decision.reason)
            values.append(self.db.run(decision)[0][0])
        self.assertEqual(values, key["values"])
        self.assertNotEqual(values[0], values[1])

    def test_05_interval_is_half_open_and_the_end_date_belongs_to_the_next_period(self) -> None:
        key = _key("CORE-METRIC-02-G3-05")
        february = self.plan("Sales", _kpi_formula("SALES_SUM"), period=(_day("2026-02-01"), _day("2026-03-01")))
        self.assertSame(self.db.run(february)[0][0], key)
        text = february.sql(_SQLITE)
        self.assertIn(">= '2026-02-01'", text)
        self.assertIn("< '2026-03-01'", text)
        march = self.plan("Sales", _kpi_formula("SALES_SUM"), period=(_day("2026-03-01"), _day("2026-04-01")))
        both = self.db.run(february)[0][0] + self.db.run(march)[0][0]
        self.assertEqual(both, self.db.scalar("SELECT SUM(sales_amount) FROM daily_sales WHERE sale_date >= '2026-02-01' AND sale_date < '2026-04-01'"))
        # 2026-02-28 is inside February, 2026-03-01 is not
        one_day = self.plan("Sales", _kpi_formula("SALES_SUM"), period=(_day("2026-02-28"), _day("2026-03-01")))
        self.assertEqual(self.db.run(one_day)[0][0], self.db.scalar("SELECT SUM(sales_amount) FROM daily_sales WHERE sale_date = '2026-02-28'"))

    def test_05_an_empty_or_backwards_period_is_refused(self) -> None:
        for period in ((_day("2026-03-01"), _day("2026-03-01")), (_day("2026-03-02"), _day("2026-03-01"))):
            with self.subTest(period=period):
                self.assertRefusedWithoutSql(self.plan("Sales", _kpi_formula("SALES_SUM"), period=period), "MSG-GRD-08")

    def test_06_semi_additive_balance_takes_the_last_value_per_period_never_a_sum_over_time(self) -> None:
        key = _key("CORE-METRIC-02-G3-06")
        period = (_day("2026-02-01"), _day("2026-03-01"))
        decision = self.plan("Total balance", _kpi_formula("TOTAL_BALANCE"), additivity="semi_additive:last", period=period)
        self.assertTrue(decision.allowed)
        self.assertSame(self.db.run(decision)[0][0], key)
        every_row = self.db.scalar("SELECT SUM(balance) FROM account_balances WHERE snapshot_date >= '2026-02-01' AND snapshot_date < '2026-03-01'")
        self.assertNotEqual(every_row, key)
        first = self.plan("Total balance", _kpi_formula("TOTAL_BALANCE"), additivity="semi_additive:first", period=period)
        self.assertEqual(
            self.db.run(first)[0][0],
            self.db.scalar(
                "SELECT SUM(b.balance) FROM account_balances b JOIN (SELECT account_id, MIN(snapshot_date) AS d FROM account_balances "
                "WHERE snapshot_date >= '2026-02-01' AND snapshot_date < '2026-03-01' GROUP BY account_id) x "
                "ON x.account_id = b.account_id AND x.d = b.snapshot_date"
            ),
        )
        average = self.plan("Total balance", _kpi_formula("TOTAL_BALANCE"), additivity="semi_additive:avg", period=period)
        expected = self.db.scalar(
            "SELECT SUM(a) FROM (SELECT AVG(balance) AS a FROM account_balances WHERE snapshot_date >= '2026-02-01' "
            "AND snapshot_date < '2026-03-01' GROUP BY account_id)"
        )
        self.assertAlmostEqual(self.db.run(average)[0][0], expected, delta=self.tol)

    def test_06_adding_a_balance_up_over_time_is_refused(self) -> None:
        decision = self.plan("Total balance", _kpi_formula("TOTAL_BALANCE"), additivity="semi_additive:last", sum_across_time=True)
        self.assertRefusedWithoutSql(decision, "MSG-GRD-02")

    def test_07_ratio_is_sum_over_sum_in_the_contract_division_form(self) -> None:
        key = _key("CORE-METRIC-02-G3-07")
        decision = self.plan("Fulfilment rate", _kpi_formula("FULFIL_RATE"))
        self.assertTrue(decision.allowed)
        self.assertSame(self.db.run(decision)[0][0], key)
        text = " ".join(decision.sql(_SQLITE).upper().split())
        self.assertIn("CAST(SUM(DAILY_FULFILMENT.FULFILLED) AS REAL) / NULLIF(CAST(SUM(DAILY_FULFILMENT.REQUESTED) AS REAL), 0)", text)
        self.assertNotIn("AVG(", text)
        naive = self.db.scalar("SELECT AVG(CAST(fulfilled AS REAL) / requested) FROM daily_fulfilment WHERE requested > 0")
        self.assertGreater(abs(naive - key), 0.01)

    def test_07_the_division_form_in_the_tsql_dialect_uses_float_and_nullif(self) -> None:
        decision = self.plan("Fulfilment rate", _kpi_formula("FULFIL_RATE"))
        text = " ".join(decision.sql(_TSQL).upper().split())
        self.assertRegex(text, r"CAST\(SUM\(.+?\) AS FLOAT\) / NULLIF\(CAST\(SUM\(.+?\) AS FLOAT\), 0\)")
        self.assertEqual(_KEY["KNW-DIV-003"]["result"]["dialect"], _TSQL)

    def test_07_a_zero_denominator_is_null_never_zero_or_an_error(self) -> None:
        key = _KEY["KNW-DIV-002"]["result"]
        decision = self.plan("Fulfilment rate", _kpi_formula("FULFIL_RATE"), filters=(mg.Filter("fulfil_store", "4"),))
        self.assertTrue(decision.allowed)
        self.assertIs(self.db.run(decision)[0][0], key)
        one_row = self.plan("Fulfilment rate", _kpi_formula("FULFIL_RATE"), filters=(mg.Filter("fulfil_id", "3"),))
        self.assertSame(self.db.run(one_row)[0][0], _KEY["KNW-DIV-001"]["result"])  # integer 1 over integer 3 is not 0

    def test_07_an_average_of_row_ratios_is_refused_unless_it_is_its_own_flagged_metric(self) -> None:
        formula = "AVG(fulfilled / requested)"
        refused = self.plan("Fill rate", formula)
        self.assertRefusedWithoutSql(refused, "MSG-GRD-03")
        own = self.plan("Average of per-row fulfilment ratios", formula, where="requested > 0", row_ratio_average=True)
        self.assertTrue(own.allowed)
        expected = self.db.scalar("SELECT AVG(CAST(fulfilled AS REAL) / requested) FROM daily_fulfilment WHERE requested > 0")
        self.assertAlmostEqual(self.db.run(own)[0][0], expected, delta=self.tol)
        across = self.plan("Average of per-row fulfilment ratios", formula, where="requested > 0", row_ratio_average=True, sum_across=("region",))
        self.assertRefusedWithoutSql(across, "MSG-GRD-03")

    def test_08_conflict_is_refused_with_the_conflict_message_and_both_sides_listed(self) -> None:
        key = _key("CORE-METRIC-02-G3-08")
        out = kr.resolve("cm02_08", {}, _day("2026-06-01"), _Reader(_ITEMS), kr.ResolveSettings.from_config())
        decision = mg.plan_resolved(out, _ITEMS, self.model, metric="Sales", dialect=_SQLITE)
        self.assertRefusedWithoutSql(decision, key["message_id"])
        self.assertEqual(decision.reason, "conflict")
        self.assertEqual(sorted(decision.side_ids), sorted(s["item_id"] for s in key["sides"]))
        for side in key["sides"]:
            self.assertIn(km.definition_id(_item(side["item_id"])), decision.message)
            self.assertIn(side["source"]["locator"], decision.message)
        self.assertEqual(len(out.sides), len(key["sides"]))
        for side, wanted in zip(sorted(out.sides, key=lambda x: x.item_id), sorted(key["sides"], key=lambda x: x["item_id"])):
            self.assertEqual(side.item_id, wanted["item_id"])
            self.assertEqual((side.source.kind, side.source.file, side.source.locator), (wanted["source"]["kind"], wanted["source"]["file"], wanted["source"]["locator"]))
            self.assertEqual(side.effective_from.isoformat() if side.effective_from else None, wanted["effective_from"])
            self.assertEqual(side.effective_to.isoformat() if side.effective_to else None, wanted["effective_to"])
            self.assertEqual(side.authority, wanted["authority"])
        ids = [km.definition_id(_item(side["item_id"])) for side in key["sides"]]
        self.assertEqual(len(set(ids)), 2, "the two sides are different definitions")

    def test_09_fixed_sum_metric_through_the_registry_equals_core_metric_01(self) -> None:
        stated = re.search(r"Total ([\d,]+)", next(line for line in _BENCHMARK.read_text(encoding="utf-8").splitlines() if "Verified metric with composite" in line))
        assert stated is not None
        kit_value = int(stated.group(1).replace(",", ""))
        key = _key("CORE-METRIC-02-G3-09")
        self.assertEqual(kit_value, key)
        out = kr.resolve("cm02_09", {}, _day("2026-06-01"), _Reader(_ITEMS), kr.ResolveSettings.from_config())
        decision = mg.plan_resolved(out, _ITEMS, self.model, metric="Core amount", dialect=_SQLITE)
        self.assertTrue(decision.allowed, decision.reason)
        self.assertEqual(self.db.run(decision)[0][0], kit_value)
        self.assertEqual(g3_oracle.numeric_results(_DB_PATH)["CORE-METRIC-02-G3-09"], kit_value)  # type: ignore[arg-type]

    def test_every_numeric_key_value_also_matches_the_oracle(self) -> None:
        assert _DB_PATH is not None
        oracle = g3_oracle.numeric_results(_DB_PATH)
        self.assertEqual(oracle["CORE-METRIC-02-G3-01"], _key("CORE-METRIC-02-G3-01"))
        self.assertEqual(oracle["CORE-METRIC-02-G3-03"]["value"], _key("CORE-METRIC-02-G3-03")["value"])
        self.assertEqual(oracle["CORE-METRIC-02-G3-06"], _key("CORE-METRIC-02-G3-06"))
        self.assertAlmostEqual(oracle["CORE-METRIC-02-G3-07"], _key("CORE-METRIC-02-G3-07"), delta=self.tol)


class _Reader:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def read_items(self) -> list[Any]:
        return list(self._items)


# ---------------------------------------------------------------- guard rules that need no fixture case

class TestGuardRules(_Base):
    def test_summing_a_non_additive_measure_is_refused(self) -> None:
        for formula in ("unit_price", "SUM(unit_price)"):
            with self.subTest(formula=formula):
                self.assertRefusedWithoutSql(self.plan("Unit price", formula), "MSG-GRD-01")
        rolled = self.plan("Return gap", _kpi_formula("RETURN_GAP"), additivity="non_additive", sum_across=("region",))
        self.assertRefusedWithoutSql(rolled, "MSG-GRD-01")
        direct = self.plan("Return gap", _kpi_formula("RETURN_GAP"), additivity="non_additive")
        self.assertTrue(direct.allowed)

    def test_an_average_of_a_non_additive_measure_is_not_a_sum(self) -> None:
        decision = self.plan("Average unit price", "AVG(unit_price)")
        self.assertTrue(decision.allowed)
        self.assertSame(self.db.run(decision)[0][0], self.db.scalar("SELECT AVG(unit_price) FROM products"))

    def test_unknown_names_nested_aggregates_and_raw_sql_are_refused_before_any_sql(self) -> None:
        for formula in ("SUM(nothing_like_this)", "SUM(AVG(sales_amount))", "(SELECT MAX(sales_amount) FROM daily_sales)", ""):
            with self.subTest(formula=formula):
                decision = self.plan("Bad", formula)
                self.assertFalse(decision.allowed)
                self.assertIsNone(decision.plan)
                self.assertEqual(self.db.executed, 0)
                self.assertTrue(decision.message)

    def test_unknown_group_by_and_filter_dimensions_are_refused(self) -> None:
        self.assertFalse(self.plan("Sales", _kpi_formula("SALES_SUM"), group_by=("not_a_dimension",)).allowed)
        self.assertFalse(self.plan("Sales", _kpi_formula("SALES_SUM"), filters=(mg.Filter("not_a_dimension", "x"),)).allowed)

    def test_a_filter_value_can_never_become_sql(self) -> None:
        decision = self.plan("Sales", _kpi_formula("SALES_SUM"), filters=(mg.Filter("region", "x' OR '1'='1"),))
        self.assertTrue(decision.allowed)
        self.assertEqual(self.db.run(decision)[0][0] or 0, 0)
        self.assertIn("'x'' OR ''1''=''1'", decision.sql(_SQLITE))

    def test_a_case_formula_compiles_to_a_filtered_sum(self) -> None:
        decision = self.plan("Booked sales", "SUM(CASE WHEN status = 'booked' THEN sales_amount ELSE 0 END)")
        self.assertTrue(decision.allowed)
        self.assertSame(self.db.run(decision)[0][0], self.db.scalar("SELECT SUM(sales_amount) FROM daily_sales WHERE status = 'booked'"))

    def test_the_plan_is_one_read_only_select_the_sql_guard_accepts(self) -> None:
        from autorag.engine import sql_guard

        for formula, extra in (
            (_kpi_formula("SALES_SUM"), {}), (_kpi_formula("FULFIL_RATE"), {}), (_kpi_formula("BUYER_COUNT"), {"group_by": ("region",)}),
            (_kpi_formula("TOTAL_BALANCE"), {"additivity": "semi_additive:last"}), ("SUM(shipping_fee) + SUM(sales_amount)", {"group_by": ("region",)}),
        ):
            with self.subTest(formula=formula):
                decision = self.plan("Metric", formula, **extra)
                self.assertTrue(decision.allowed)
                tables = {t.name for t in self.model.tables}
                guarded = sql_guard.validate_and_bound_sql(decision.sql(_SQLITE), allowed_tables=tables, dialect=_SQLITE)
                self.assertTrue(guarded is not None)

    def test_the_plan_is_built_with_sqlglot_not_text(self) -> None:
        import sqlglot.expressions as exp

        decision = self.plan("Sales", _kpi_formula("SALES_SUM"))
        self.assertIsInstance(decision.plan, exp.Select)
        source = Path(mg.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"f?['\"]\s*SELECT\b")
        self.assertNotRegex(source, r"\.format\(|%s")

    def test_same_request_gives_same_plan(self) -> None:
        a = self.plan("Sales", _kpi_formula("SALES_SUM"), group_by=("region", "status")).sql(_SQLITE)
        b = self.plan("Sales", _kpi_formula("SALES_SUM"), group_by=("region", "status")).sql(_SQLITE)
        self.assertEqual(a, b)


# ---------------------------------------------------------------- seeded property loops

class TestProperties(unittest.TestCase):
    """Loops over random small tables (fixed seed): the guard's plan against a Python reference that shares no code with it."""

    def _world(self, rng: random.Random) -> tuple[sqlite3.Connection, mg.Model]:
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE f (rid INTEGER PRIMARY KEY, d TEXT, requested INTEGER, fulfilled INTEGER)")
        conn.execute("CREATE TABLE b (acct INTEGER, snap TEXT, bal INTEGER)")
        conn.execute("CREATE TABLE o (oid INTEGER PRIMARY KEY, grp TEXT, buyer TEXT)")
        model = mg.Model(
            tables=(
                mg.Table("f", ("rid",), time_column="d", time_unit="day"), mg.Table("b", ("acct", "snap"), time_column="snap", time_unit="day"),
                mg.Table("o", ("oid",)),
            ),
            measures=(
                mg.Measure("requested", "f", "requested"), mg.Measure("fulfilled", "f", "fulfilled"),
                mg.Measure("bal", "b", "bal", additivity="semi_additive:last"), mg.Measure("buyers", "o", "buyer", additivity="non_additive", aggregate="distinct_count"),
            ),
            dimensions=(mg.Dimension("grp", "o", "grp"),), links=(), time_units=g3_metric_model.TIME_UNITS,
        )
        return conn, model

    def test_ratio_is_always_sum_over_sum_and_equals_row_ratio_only_when_rows_agree(self) -> None:
        rng = random.Random(_SEED)
        for round_no in range(150):
            conn, model = self._world(rng)
            rows = [(n, "2026-01-01", rng.randint(0, 9), 0) for n in range(rng.randint(1, 8))]
            rows = [(n, d, r, rng.randint(0, r)) for n, d, r, _ in rows]
            conn.executemany("INSERT INTO f VALUES (?,?,?,?)", rows)
            decision = mg.plan_metric(model, mg.Request(metric="r", formula="SUM(fulfilled) / SUM(requested)"), dialect=_SQLITE)
            got = conn.execute(decision.sql(_SQLITE)).fetchone()[0]
            total_r = sum(r for _, _, r, _ in rows)
            if total_r == 0:
                self.assertIsNone(got, f"round={round_no}")
                continue
            self.assertAlmostEqual(got, sum(f for *_, f in rows) / total_r, places=12, msg=f"round={round_no}")
            ratios = {Fraction(f, r) for _, _, r, f in rows if r}
            if len(ratios) == 1:
                self.assertAlmostEqual(got, float(next(iter(ratios))), places=12)
            self.assertNotIn("AVG(", decision.sql(_SQLITE).upper())

    def test_semi_additive_last_never_sums_over_time(self) -> None:
        rng = random.Random(_SEED + 1)
        for round_no in range(150):
            conn, model = self._world(rng)
            snaps = {(a, f"2026-02-{d:02d}"): rng.randint(0, 50) for a in range(rng.randint(1, 4)) for d in rng.sample(range(1, 28), rng.randint(1, 4))}
            conn.executemany("INSERT INTO b VALUES (?,?,?)", [(a, s, v) for (a, s), v in snaps.items()])
            period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
            decision = mg.plan_metric(model, mg.Request(metric="b", formula="SUM(bal)", period=period, additivity="semi_additive:last"), dialect=_SQLITE)
            got = conn.execute(decision.sql(_SQLITE)).fetchone()[0]
            latest: dict[int, tuple[str, int]] = {}
            for (a, s), v in snaps.items():
                if a not in latest or s > latest[a][0]:
                    latest[a] = (s, v)
            self.assertEqual(got, sum(v for _, v in latest.values()), f"round={round_no}")
            if len(snaps) > len(latest) and any(v for v in snaps.values()):
                every = sum(snaps.values())
                self.assertTrue(got <= every, f"round={round_no}")

    def test_distinct_count_is_recomputed_so_groups_overlap_and_the_total_is_the_set_size(self) -> None:
        rng = random.Random(_SEED + 2)
        for round_no in range(150):
            conn, model = self._world(rng)
            rows = [(n, rng.choice("ab"), f"B{rng.randint(1, 5)}") for n in range(rng.randint(1, 12))]
            conn.executemany("INSERT INTO o VALUES (?,?,?)", rows)
            decision = mg.plan_metric(model, mg.Request(metric="n", formula="buyers"), dialect=_SQLITE)
            self.assertEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], len({b for *_, b in rows}), f"round={round_no}")
            by_group = mg.plan_metric(model, mg.Request(metric="n", formula="buyers", group_by=("grp",)), dialect=_SQLITE)
            got = dict(conn.execute(by_group.sql(_SQLITE)).fetchall())
            self.assertEqual(got, {g: len({b for _, gg, b in rows if gg == g}) for g in {g for _, g, _ in rows}}, f"round={round_no}")


# ---------------------------------------------------------------- fix round 2: privacy exit, NULL groups, row ratios

_HIDDEN = frozenset({"store_costs", "hid_table"})


def _private_model() -> mg.Model:
    return mg.Model(
        tables=(mg.Table("f", ("id",), label="row"), mg.Table("store_costs", ("cid",)), mg.Table("hid_table", ("hid",))),
        measures=(mg.Measure("x", "f", "x"),),
        dimensions=(mg.Dimension("store_costs", "store_costs", "c"), mg.Dimension("hd", "hid_table", "h")),
        links=(mg.Link("store_costs", "f_id", "f", "id"), mg.Link("f", "hid_id", "hid_table", "hid", accepted=False)),
        time_units=g3_metric_model.TIME_UNITS,
    )


class TestHiddenNamesNeverShown(unittest.TestCase):
    """Every refusal leaves through one exit that redacts with the caller's registry."""

    def _assert_hidden(self, decision: mg.Decision) -> None:
        self.assertFalse(decision.allowed)
        self.assertIsNone(decision.plan)
        self.assertTrue(decision.message)
        shown = (decision.message + " ".join(decision.notes) + " ".join(decision.side_ids)).casefold()
        for name in _HIDDEN:
            self.assertNotIn(name, shown)

    def test_every_refusal_path_hides_every_hidden_name(self) -> None:
        model = _private_model()
        cases = {
            "unknown name in the formula": mg.Request(metric="Safe", formula="SUM(hid_table)"),
            "hidden name as formula identifier": mg.Request(metric="Safe", formula="SUM(store_costs)"),
            "unknown group-by": mg.Request(metric="Safe", formula="SUM(x)", group_by=("hid_table",)),
            "unknown filter": mg.Request(metric="Safe", formula="SUM(x)", filters=(mg.Filter("hid_table", "1"),)),
            "unknown time unit": mg.Request(metric="Safe", formula="SUM(x)", time_unit="store_costs"),
            "hidden metric name": mg.Request(metric="store_costs total", formula="SUM(x) / "),
            "finer dimension": mg.Request(metric="Safe", formula="SUM(x)", group_by=("store_costs",)),
            "fan-out filter": mg.Request(metric="Safe", formula="SUM(x)", filters=(mg.Filter("store_costs", "1"),)),
            "unconfirmed link": mg.Request(metric="Safe", formula="SUM(x)", group_by=("hd",)),
            "unconfirmed link filter": mg.Request(metric="Safe", formula="SUM(x)", filters=(mg.Filter("hd", "1"),)),
            "row ratios": mg.Request(metric="store_costs ratio", formula="SUM(x / x)"),
            "bad period": mg.Request(metric="store_costs", formula="SUM(x)", period=(dt.date(2026, 2, 1), dt.date(2026, 1, 1))),
        }
        for label, request in cases.items():
            with self.subTest(path=label):
                self._assert_hidden(mg.plan_metric(model, request, dialect=_SQLITE, hidden_names=_HIDDEN))

    def test_the_hidden_name_really_is_in_the_message_without_the_registry(self) -> None:
        bare = mg.plan_metric(_private_model(), mg.Request(metric="Safe", formula="SUM(x)", group_by=("store_costs",)), dialect=_SQLITE)
        self.assertIn("store_costs", bare.message)  # the test is not vacuous

    def test_a_resolved_formula_that_fails_in_the_guard_hides_its_names(self) -> None:
        item = next(i for i in _ITEMS if i.item_id == "icm08_a")
        out = NS(status=kr.STATUS_RESOLVED, winner_ids=(item.item_id,))
        broken = item.model_copy(update={"content": {**item.content, "formula_text": "SUM(store_costs)"}})
        self._assert_hidden(mg.plan_resolved(out, [broken], _private_model(), metric="Safe", dialect=_SQLITE, hidden_names=_HIDDEN))
        empty = item.model_copy(update={"content": {}})
        self._assert_hidden(mg.plan_resolved(out, [empty], _private_model(), metric="store_costs", dialect=_SQLITE, hidden_names=_HIDDEN))

    def test_a_resolver_refusal_hides_its_names_too(self) -> None:
        out = kr.resolve("cm02_08", {}, _day("2026-06-01"), _Reader(_ITEMS), kr.ResolveSettings.from_config())
        decision = mg.plan_resolved(out, _ITEMS, _private_model(), metric="Safe", dialect=_SQLITE, hidden_names={"cm02_08"})
        self.assertNotIn("cm02_08", decision.message.casefold())


class TestResolverMessageKeepsItsGeneratedIds(unittest.TestCase):
    """plan_resolved passes a rendered resolver message through without a second redaction: generated definition IDs survive."""

    def _clash(self) -> tuple[list[Any], Any]:
        a = _definition_item("a", content={"meaning": "Value from store_costs"})
        b = _definition_item("b", content={"meaning": "Value from account_users"})
        out = kr.resolve("s", {}, dt.date(2026, 6, 15), NS(read_items=lambda: [a, b]), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertEqual(out.message_id, "MSG-KNW-05")
        return [a, b], out

    def _refuse(self, items: list[Any], out: Any, hidden: set[str]) -> Any:
        empty = mg.Model(tables=(), measures=(), dimensions=(), links=())
        return mg.plan_resolved(out, items, empty, metric="Safe metric", dialect=_SQLITE, hidden_names=hidden)

    def test_generated_definition_ids_survive_the_guard_even_when_they_are_in_the_hidden_set(self) -> None:
        items, out = self._clash()
        ids = {km.definition_id(i) for i in items}
        self.assertEqual(len(ids), 2)
        hidden = {"store_costs", "account_users"} | ids
        direct = kr.render_message(out, hidden_names=hidden)
        decision = self._refuse(items, out, hidden)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.message_id, out.message_id)
        self.assertEqual(decision.message, direct, "the guard adds nothing to and removes nothing from the resolver's message")
        for identifier in ids:
            self.assertIn("definition id " + identifier, decision.message.lower())
        for name in ("store_costs", "account_users"):
            self.assertNotIn(name, decision.message)

    def test_a_hidden_name_that_looks_like_an_eight_hex_id_changes_nothing_more(self) -> None:
        items, out = self._clash()
        ids = sorted(km.definition_id(i) for i in items)
        hidden = {"store_costs", "account_users", "deadbeef", ids[0][:4], "x" + ids[1]}
        direct = kr.render_message(out, hidden_names=hidden)
        decision = self._refuse(items, out, hidden)
        self.assertEqual(decision.message, direct)
        for identifier in ids:
            self.assertIn("definition id " + identifier, decision.message.lower())

    def test_the_guards_own_notes_are_still_redacted(self) -> None:
        items, out = self._clash()
        decision = self._refuse(items, out, {"store_costs", "account_users", "Safe metric"})
        for note in decision.notes:
            self.assertNotIn("store_costs", note)
            self.assertNotIn("account_users", note)


class TestNullGroupsAndRowRatios(unittest.TestCase):
    def _two_facts(self, rows_a: list[tuple[int, Any, int]], rows_b: list[tuple[int, Any, int]], groups: list[tuple[int, Any]]) -> tuple[sqlite3.Connection, mg.Model]:
        conn = sqlite3.connect(":memory:")
        conn.executescript("CREATE TABLE d(id INTEGER PRIMARY KEY, g TEXT); CREATE TABLE a(id INTEGER PRIMARY KEY, did INTEGER, x INTEGER); CREATE TABLE b(id INTEGER PRIMARY KEY, did INTEGER, y INTEGER);")
        conn.executemany("INSERT INTO d VALUES (?,?)", groups)
        conn.executemany("INSERT INTO a VALUES (?,?,?)", rows_a)
        conn.executemany("INSERT INTO b VALUES (?,?,?)", rows_b)
        model = mg.Model(
            tables=(mg.Table("d", ("id",)), mg.Table("a", ("id",)), mg.Table("b", ("id",))),
            measures=(mg.Measure("x", "a", "x"), mg.Measure("y", "b", "y")), dimensions=(mg.Dimension("g", "d", "g"),),
            links=(mg.Link("a", "did", "d", "id"), mg.Link("b", "did", "d", "id")),
        )
        return conn, model

    def test_a_null_group_keeps_its_numbers_across_facts(self) -> None:
        conn, model = self._two_facts([(1, 1, 10), (2, 2, 20)], [(1, 1, 5), (2, 2, 7)], [(1, None), (2, "visible")])
        decision = mg.plan_metric(model, mg.Request(metric="Combined", formula="SUM(x) + SUM(y)", group_by=("g",)), dialect=_SQLITE)
        self.assertTrue(decision.allowed)
        self.assertEqual(dict(conn.execute(decision.sql(_SQLITE)).fetchall()), {None: 15, "visible": 27})

    def test_the_null_safe_join_passes_the_sql_guard(self) -> None:
        from autorag.engine import sql_guard

        _, model = self._two_facts([], [], [])
        decision = mg.plan_metric(model, mg.Request(metric="Combined", formula="SUM(x) + SUM(y)", group_by=("g",)), dialect=_SQLITE)
        self.assertIsNotNone(sql_guard.validate_and_bound_sql(decision.sql(_SQLITE), allowed_tables={"a", "b", "d"}, dialect=_SQLITE))

    def test_seeded_multi_fact_totals_equal_a_pure_python_reference_including_null_groups(self) -> None:
        rng = random.Random(_SEED + 7)
        seen_null = 0
        for round_no in range(150):
            groups = [(n, rng.choice([None, "p", "q"])) for n in range(1, rng.randint(2, 6))]
            ids = [n for n, _ in groups]
            rows_a = [(n, rng.choice([*ids, None]), rng.randint(0, 9)) for n in range(1, rng.randint(1, 8))]
            rows_b = [(n, rng.choice([*ids, None]), rng.randint(0, 9)) for n in range(1, rng.randint(1, 8))]
            conn, model = self._two_facts(rows_a, rows_b, groups)
            decision = mg.plan_metric(model, mg.Request(metric="c", formula="SUM(x) + SUM(y)", group_by=("g",)), dialect=_SQLITE)
            self.assertTrue(decision.allowed)
            got = dict(conn.execute(decision.sql(_SQLITE)).fetchall())
            label = dict(groups)
            expected: dict[Any, int] = {}
            for _, did, value in [*rows_a, *rows_b]:
                key = label.get(did)
                expected[key] = expected.get(key, 0) + value
            self.assertEqual(got, expected, f"round={round_no}")
            seen_null += None in expected
        self.assertGreater(seen_null, 30)

    def test_summing_minimum_or_maximum_of_row_ratios_is_refused_even_when_flagged(self) -> None:
        for formula in ("SUM(fulfilled / requested)", "MIN(fulfilled / requested)", "MAX(fulfilled / requested)"):
            for flagged in (False, True):
                with self.subTest(formula=formula, flagged=flagged):
                    decision = mg.plan_metric(
                        g3_metric_model.build_model(), mg.Request(metric="Rate", formula=formula, row_ratio_average=flagged), dialect=_SQLITE,
                    )
                    self.assertFalse(decision.allowed)
                    self.assertIsNone(decision.plan)
                    self.assertEqual(decision.message_id, "MSG-GRD-09")
                    self.assertEqual(decision.message, get_message("MSG-GRD-09", metric="Rate"))
                    self.assertIn("SUM(a) / SUM(b)", decision.message)

    def test_sum_over_sum_stays_allowed_and_correct(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.executescript("CREATE TABLE daily_fulfilment(fulfil_id INTEGER PRIMARY KEY, store_id INTEGER, fulfil_date TEXT, requested INTEGER, fulfilled INTEGER); INSERT INTO daily_fulfilment VALUES (1,1,'2026-01-01',1,1),(2,1,'2026-01-02',9,0);")
        decision = mg.plan_metric(g3_metric_model.build_model(), mg.Request(metric="Rate", formula="SUM(fulfilled) / SUM(requested)"), dialect=_SQLITE)
        self.assertTrue(decision.allowed)
        self.assertAlmostEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], 0.1, places=12)


# ---------------------------------------------------------------- the proof script

class TestProof(unittest.TestCase):
    def test_the_proof_runs_all_nine_cases_and_every_one_passes(self) -> None:
        from autorag.proofs import prove_g3_knowledge

        with tempfile.TemporaryDirectory() as tmp:
            report = prove_g3_knowledge.build_report(Path(tmp))
        self.assertEqual(report["result"], "PASS", [c for c in report["metrics"]["cases"] if not c["passed"]])
        self.assertEqual((report["metrics"]["passed"], report["metrics"]["total"]), (9, 9))
        self.assertTrue(report["metrics"]["all_nine_present"])
        self.assertEqual(report["model_adapter_modules_loaded"], [])
        for case in report["metrics"]["cases"]:
            if case["decision"] and not case["decision"]["allowed"]:
                self.assertEqual(case["statements_run"], 0, case["case"])


# ---------------------------------------------------------------- zero LLM, zero network

class TestNoModel(unittest.TestCase):
    def test_the_guards_never_import_the_model_adapter(self) -> None:
        code = (
            f"import sys; sys.path.insert(0, {str(_ROOT)!r}); import autorag.engine.metric_guards as m; "
            "bad = [n for n in sys.modules if n.endswith('model_adapter') or n.split('.')[0] in ('httpx', 'requests', 'openai')]; "
            "print(bad); sys.exit(1 if bad else 0)"
        )
        done = subprocess.run([sys.executable, "-I", "-c", code], cwd=_ROOT, env={"PYTHONPATH": str(_ROOT), "SYSTEMROOT": str(__import__("os").environ.get("SYSTEMROOT", ""))},
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_guard_source_has_no_model_or_network_import(self) -> None:
        source = Path(mg.__file__).read_text(encoding="utf-8")
        for word in ("model_adapter", "httpx", "urllib", "socket", "requests", "openai"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
