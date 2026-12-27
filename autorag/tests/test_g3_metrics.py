"""WO-G3-KNOW S5b: metric guards (SEMANTIC_CONTRACT 10.5) and the nine CORE-METRIC-02-G3 cases (10.8).

Each test was written from the contract text first; the expected numbers are then compared with the independently authored
fixtures/g3/answer_key.yaml (never edited here). Every allowed case EXECUTES the guard's own plan on the fixture database and
equals the key; the oracle SQL (autorag/testsupport/g3_oracle.py) is a separate cross-check. A refusal must run no SQL at all.
"""

from __future__ import annotations

import datetime as dt
import json
import random
import re
import sqlite3
import threading
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

import yaml

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine import metric_guards as mg
from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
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
        self.assertTrue(decision.allowed, decision.message)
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
        self.assertTrue(decision.allowed, decision.message)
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
    def test_measured_parent_duplicate_guard_runs_in_the_metric_read(self) -> None:
        model = mg.Model(
            tables=(mg.Table("facts", ("id",)), mg.Table("customers", ("customer_id",))),
            measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(mg.Dimension("customer", "customers", "customer_id"),),
            links=(mg.Link("facts", "customer_id", "customers", "customer_id", True,
                           parent_key_origin="measured", rel_id="rel_measured"),),
        )
        request = mg.Request(metric="Total", formula="SUM(amount)", group_by=("customer",))
        decision = mg.plan_metric(model, request, dialect=_SQLITE)
        self.assertTrue(decision.allowed, decision.reason)
        sql = decision.sql(_SQLITE)
        self.assertIn("GROUP BY", sql.upper())
        self.assertIn("HAVING COUNT(*) > 1", sql.upper())
        self.assertIn(mg.MEASURED_KEY_DUPLICATE_PREFIX + "rel_measured", sql)
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE customers(customer_id INTEGER, label TEXT);"
            "CREATE TABLE facts(id INTEGER PRIMARY KEY, customer_id INTEGER, amount INTEGER);"
        )
        conn.executemany("INSERT INTO customers VALUES (?,?)", [(value, str(value)) for value in range(1, 101)])
        conn.executemany("INSERT INTO facts VALUES (?,?,?)", [(value, value % 100 + 1, 1) for value in range(1, 1001)])
        cursor = conn.execute(sql)
        rows = cursor.fetchall()
        marker = next(i for i, column in enumerate(cursor.description) if column[0] == mg.MEASURED_KEY_DUPLICATE_PREFIX + "rel_measured")
        self.assertTrue(rows)
        self.assertTrue(all(row[marker] == 0 for row in rows))
        baseline_sql = "SELECT c.label, SUM(f.amount) FROM facts AS f LEFT JOIN customers AS c ON c.customer_id=f.customer_id GROUP BY c.label"
        repetitions = 100
        started = time.perf_counter()
        for _ in range(repetitions):
            conn.execute(baseline_sql).fetchall()
        baseline_ms = (time.perf_counter() - started) * 1000 / repetitions
        started = time.perf_counter()
        for _ in range(repetitions):
            conn.execute(sql).fetchall()
        guarded_ms = (time.perf_counter() - started) * 1000 / repetitions
        print("MEASURED_KEY_QUERY_COST_MS", {"baseline": round(baseline_ms, 3), "guarded": round(guarded_ms, 3),
                                             "added": round(guarded_ms - baseline_ms, 3)})
        with conn:
            conn.execute("INSERT INTO customers VALUES (1, 'duplicate')")
        rows = conn.execute(sql).fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(row[marker] == 1 for row in rows))
        conn.close()

    def test_answer_claims_refuse_a_duplicate_measured_parent_key(self) -> None:
        model = mg.Model(
            tables=(mg.Table("facts", ("id",)), mg.Table("customers", ("customer_id",))),
            measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(mg.Dimension("customer", "customers", "customer_id"),),
            links=(mg.Link("facts", "customer_id", "customers", "customer_id", True,
                           parent_key_origin="measured", rel_id="rel_measured"),),
        )
        decision = mg.plan_metric(model, mg.Request(metric="Total", formula="SUM(amount)", group_by=("customer",)), dialect=_SQLITE)
        self.assertTrue(decision.allowed, decision.reason)
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE customers(customer_id INTEGER, label TEXT);"
            "CREATE TABLE facts(id INTEGER PRIMARY KEY, customer_id INTEGER, amount INTEGER);"
            "INSERT INTO customers VALUES (1,'one'),(1,'duplicate');"
            "INSERT INTO facts VALUES (1,1,10);"
        )

        class _Connector:
            dialect = "sqlite"

            def execute_query(self, sql: str) -> list[dict[str, Any]]:
                cursor = conn.execute(sql)
                names = [column[0] for column in cursor.description or ()]
                return [dict(zip(names, row)) for row in cursor.fetchall()]

        spec = mb.MetricSpec("total", "base", "SUM(amount)", None, (), name="Total")
        engine = object.__new__(ae.AnswerEngine)
        engine._tls = threading.local()
        engine._connector = _Connector()
        engine._catalogue = ae.Catalogue((spec,), model, {}, "pack", "1", "source")
        with self.assertRaises(ae._Stop) as refused:
            engine._claims([(spec, mb.Built(decision, {"certificate_id": "cert"}))], None, {}, ae._Call())
        self.assertEqual(refused.exception.answer.message_id, ae.MSG_KEY_REPEATS)  # the true reason, not "not confirmed"
        self.assertIn("facts.customer_id -> customers.customer_id", refused.exception.answer.admin_record["missing_link"])
        conn.close()

    def test_unconfirmed_detours_and_second_roles_refuse_metric_paths(self) -> None:
        for depth in (3, 4):
            with self.subTest(route_tables=depth):
                tables = [mg.Table("facts", ("id",)), mg.Table("regions", ("id",)), mg.Table("relay", ("id",))]
                links = [
                    mg.Link("facts", "primary_region", "regions", "id", accepted=True),
                    mg.Link("facts", "relay_id", "relay", "id", accepted=False),
                    mg.Link("relay", "region_id", "regions", "id", accepted=True),
                ]
                if depth == 4:
                    tables.append(mg.Table("bridge", ("id",)))
                    links = [
                        mg.Link("facts", "primary_region", "regions", "id", accepted=True),
                        mg.Link("facts", "relay_id", "relay", "id", accepted=False),
                        mg.Link("relay", "bridge_id", "bridge", "id", accepted=True),
                        mg.Link("bridge", "region_id", "regions", "id", accepted=True),
                    ]
                model = mg.Model(
                    tables=tuple(tables),
                    measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
                    dimensions=(mg.Dimension("region", "regions", "label"),),
                    links=tuple(links),
                )
                decision = mg.plan_metric(model, mg.Request(metric="Total", formula="SUM(amount)", group_by=("region",)), dialect=_SQLITE)
                self.assertFalse(decision.allowed, decision.sql(_SQLITE) if decision.allowed else decision.reason)
                self.assertIsNone(decision.plan)
                self.assertEqual(decision.reason, mg.REASON_LINK)
                details = dict(decision.details)
                self.assertIn("candidate_links", details)
                self.assertIn("missing_link", details)
                self.assertIn("relay_id", details["candidate_links"])
                self.assertEqual(details["missing_link"], details["candidate_links"])

        role_model = mg.Model(
            tables=(mg.Table("facts", ("id",)), mg.Table("regions", ("id",))),
            measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
            dimensions=(mg.Dimension("region", "regions", "label"),),
            links=(
                mg.Link("facts", "home_region_id", "regions", "id", accepted=True),
                mg.Link("facts", "away_region_id", "regions", "id", accepted=True),
            ),
        )
        roles = mg.plan_metric(role_model, mg.Request(metric="Total", formula="SUM(amount)", group_by=("region",)), dialect=_SQLITE)
        self.assertFalse(roles.allowed)
        self.assertEqual(roles.reason, mg.REASON_AMBIGUOUS)
        self.assertIn("home_region_id", dict(roles.details)["first_links"])
        self.assertIn("away_region_id", dict(roles.details)["first_links"])

        rng = random.Random(20261224)
        wrong_totals = 0
        for world in range(50):
            conn = sqlite3.connect(":memory:")
            conn.executescript(
                "CREATE TABLE regions(id INTEGER PRIMARY KEY, label TEXT);"
                "CREATE TABLE relay(id INTEGER PRIMARY KEY, region_id INTEGER);"
                "CREATE TABLE facts(id INTEGER PRIMARY KEY, primary_region INTEGER, relay_id INTEGER, amount INTEGER);"
                "INSERT INTO regions VALUES (1,'north'),(2,'south');"
                "INSERT INTO relay VALUES (1,1),(2,2);"
            )
            rows = []
            for row_id in range(1, 13):
                relay_id = rng.randint(1, 2)
                direct_region = 3 - relay_id
                rows.append((row_id, direct_region, relay_id, rng.randint(1, 30)))
            conn.executemany("INSERT INTO facts VALUES (?,?,?,?)", rows)
            model = mg.Model(
                tables=(mg.Table("facts", ("id",)), mg.Table("relay", ("id",)), mg.Table("regions", ("id",))),
                measures=(mg.Measure("amount", "facts", "amount", additivity="additive"),),
                dimensions=(mg.Dimension("region", "regions", "label"),),
                links=(
                    mg.Link("facts", "primary_region", "regions", "id", accepted=True),
                    mg.Link("facts", "relay_id", "relay", "id", accepted=False),
                    mg.Link("relay", "region_id", "regions", "id", accepted=True),
                ),
            )
            decision = mg.plan_metric(model, mg.Request(metric="Total", formula="SUM(amount)", group_by=("region",)), dialect=_SQLITE)
            if decision.allowed:
                actual = dict(conn.execute(decision.sql(_SQLITE)).fetchall())
                expected = dict(conn.execute(
                    "SELECT r.label, SUM(f.amount) FROM facts f JOIN relay x ON f.relay_id=x.id JOIN regions r ON x.region_id=r.id GROUP BY r.label"
                ).fetchall())
                wrong_totals += actual != expected
            conn.close()
        print("UNCONFIRMED_DETOUR_TOTALS", {"worlds": 50, "wrong_totals": wrong_totals})
        self.assertEqual(wrong_totals, 0)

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
                self.assertTrue(decision.allowed, decision.message)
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
                mg.Table("f", ("rid",), time_column="d", time_unit="day"),
                mg.Table("b", ("acct", "snap"), time_column="snap", time_unit="day", entity_columns=("acct",)),
                mg.Table("o", ("oid",)),
            ),
            measures=(
                mg.Measure("requested", "f", "requested", additivity="additive"), mg.Measure("fulfilled", "f", "fulfilled", additivity="additive"),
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
        measures=(mg.Measure("x", "f", "x", additivity="additive"),),
        dimensions=(mg.Dimension("store_costs", "store_costs", "c"), mg.Dimension("hd", "hid_table", "h")),
        links=(mg.Link("store_costs", "f_id", "f", "id", accepted=True), mg.Link("f", "hid_id", "hid_table", "hid", accepted=False)),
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

    def test_a_refusal_has_no_notes_by_contract(self) -> None:
        # documented behaviour: notes are only set for an allowed plan, so a refusal carries none
        items, out = self._clash()
        decision = self._refuse(items, out, {"store_costs", "account_users", "Safe metric"})
        self.assertEqual(decision.notes, ())

    def test_the_guards_own_notes_are_still_redacted(self) -> None:
        # S6 amendment 9: an ALLOWED public-API case that really emits a note, and the redaction of it
        request = mg.Request(metric="Safe", formula="SUM(x)", join_tables=("store_costs",))
        bare = mg.plan_metric(_private_model(), request, dialect=_SQLITE)
        self.assertTrue(bare.allowed)
        self.assertEqual(bare.notes, ("pre_aggregated:store_costs",))  # not vacuous: the note exists and names the table
        shown = mg.plan_metric(_private_model(), request, dialect=_SQLITE, hidden_names=_HIDDEN)
        self.assertTrue(shown.allowed)
        self.assertTrue(shown.notes)
        for note in shown.notes:
            self.assertNotIn("store_costs", note)
        self.assertEqual(shown.notes, ("pre_aggregated:" + get_message("MSG-KRP-HIDDEN-FIELD"),))

    def test_the_private_exit_also_redacts_notes(self) -> None:
        # supplement only: the public path above is the real proof
        raw = mg.Decision(True, notes=("pre_aggregated:store_costs",))
        for note in mg._finish(raw, _HIDDEN).notes:
            self.assertNotIn("store_costs", note)


class TestNullGroupsAndRowRatios(unittest.TestCase):
    def _two_facts(self, rows_a: list[tuple[int, Any, int]], rows_b: list[tuple[int, Any, int]], groups: list[tuple[int, Any]]) -> tuple[sqlite3.Connection, mg.Model]:
        conn = sqlite3.connect(":memory:")
        conn.executescript("CREATE TABLE d(id INTEGER PRIMARY KEY, g TEXT); CREATE TABLE a(id INTEGER PRIMARY KEY, did INTEGER, x INTEGER); CREATE TABLE b(id INTEGER PRIMARY KEY, did INTEGER, y INTEGER);")
        conn.executemany("INSERT INTO d VALUES (?,?)", groups)
        conn.executemany("INSERT INTO a VALUES (?,?,?)", rows_a)
        conn.executemany("INSERT INTO b VALUES (?,?,?)", rows_b)
        model = mg.Model(
            tables=(mg.Table("d", ("id",)), mg.Table("a", ("id",)), mg.Table("b", ("id",))),
            measures=(mg.Measure("x", "a", "x", additivity="additive"), mg.Measure("y", "b", "y", additivity="additive")), dimensions=(mg.Dimension("g", "d", "g"),),
            links=(mg.Link("a", "did", "d", "id", accepted=True), mg.Link("b", "did", "d", "id", accepted=True)),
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

    def test_seeded_multi_fact_results_equal_a_pure_python_reference_with_standard_sql_null_rules(self) -> None:
        """Random small datasets: NULL amounts, empty facts, NULL group links, groups present in one fact only. Missing or all-NULL
        aggregates stay NULL (never zero-filled), so a formula's own COALESCE fallback applies; reference written independently."""
        rng = random.Random(_SEED + 7)
        formulas = (
            ("SUM(x) + SUM(y)", lambda x, y: None if x is None or y is None else x + y),
            ("COALESCE(SUM(x), 7) + SUM(y)", lambda x, y: None if y is None else (7 if x is None else x) + y),
            ("SUM(x) / SUM(y)", lambda x, y: None if x is None or y is None or y == 0 else x / y),
        )
        seen = {"null_group": 0, "one_fact_only": 0, "null_amount_group": 0, "empty_fact": 0}

        def totals(rows: list[tuple[int, Any, Any]], label: dict[Any, Any]) -> dict[Any, Any]:
            out: dict[Any, Any] = {}
            for _, did, value in rows:
                key = label.get(did)
                if value is None:
                    out.setdefault(key, None)
                else:
                    out[key] = (out.get(key) or 0) + value
            return out

        for round_no in range(150):
            groups = [(n, rng.choice([None, "p", "q"])) for n in range(1, rng.randint(2, 6))]
            ids = [n for n, _ in groups]
            amount = lambda: rng.choice([None, None, None, *range(0, 10)])  # noqa: E731
            rows_a = [(n, rng.choice([*ids, None]), amount()) for n in range(1, rng.randint(1, 8))] if rng.random() > 0.15 else []
            rows_b = [(n, rng.choice([*ids, None]), amount()) for n in range(1, rng.randint(1, 8))] if rng.random() > 0.15 else []
            conn, model = self._two_facts(rows_a, rows_b, groups)
            label = dict(groups)
            by_a, by_b = totals(rows_a, label), totals(rows_b, label)
            seen["empty_fact"] += not rows_a or not rows_b
            seen["null_group"] += None in {*by_a, *by_b}
            seen["one_fact_only"] += bool(set(by_a) ^ set(by_b))
            seen["null_amount_group"] += any(v is None for v in (*by_a.values(), *by_b.values()))
            for formula, reference in formulas:
                grouped = mg.plan_metric(model, mg.Request(metric="c", formula=formula, group_by=("g",)), dialect=_SQLITE)
                self.assertTrue(grouped.allowed, grouped.message)
                got = dict(conn.execute(grouped.sql(_SQLITE)).fetchall())
                expected = {key: reference(by_a.get(key), by_b.get(key)) for key in {*by_a, *by_b}}
                self.assertEqual(set(got), set(expected), f"round={round_no} {formula}")
                for key, value in expected.items():
                    if value is None:
                        self.assertIsNone(got[key], f"round={round_no} {formula} group={key}")
                    else:
                        self.assertAlmostEqual(got[key], value, places=9, msg=f"round={round_no} {formula} group={key}")
                total = mg.plan_metric(model, mg.Request(metric="c", formula=formula), dialect=_SQLITE)
                self.assertTrue(total.allowed, total.message)
                got_total = conn.execute(total.sql(_SQLITE)).fetchall()
                every_x = [v for _, _, v in rows_a if v is not None]
                every_y = [v for _, _, v in rows_b if v is not None]
                expected_total = reference(sum(every_x) if every_x else None, sum(every_y) if every_y else None)
                self.assertEqual(len(got_total), 1)
                if expected_total is None:
                    self.assertIsNone(got_total[0][0], f"round={round_no} {formula}")
                else:
                    self.assertAlmostEqual(got_total[0][0], expected_total, places=9, msg=f"round={round_no} {formula}")
        for name, count in seen.items():
            self.assertGreater(count, 30, name)

    def test_seeded_first_and_last_balances_equal_a_reference_with_nullable_grain_parts_and_null_balances(self) -> None:
        rng = random.Random(_SEED + 11)
        dates = ["2026-02-01", "2026-02-10", "2026-02-20", "2026-02-28", "2026-03-05", "2026-01-15"]
        seen = {"null_bucket": 0, "null_balance": 0, "all_null": 0}
        for round_no in range(150):
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE balances(account_id TEXT NOT NULL, bucket TEXT, snapshot_date TEXT NOT NULL, balance REAL, UNIQUE(account_id, bucket, snapshot_date))")
            rows: list[tuple[str, Any, str, Any]] = []
            for account in rng.sample("ABCDE", rng.randint(0, 4)):
                bucket = rng.choice([None, "x", "y"])
                for day in rng.sample(dates, rng.randint(1, 5)):
                    rows.append((account, bucket, day, rng.choice([None, None, None, *range(1, 50)])))
            conn.executemany("INSERT INTO balances VALUES (?,?,?,?)", rows)
            seen["null_bucket"] += any(r[1] is None for r in rows)
            seen["null_balance"] += any(r[3] is None for r in rows)
            model = mg.Model(
                tables=(mg.Table("balances", ("account_id", "bucket", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                                 entity_columns=("account_id", "bucket")),),
                measures=(), dimensions=(), links=(), time_units=("day", "month"),
            )
            for mode, pick in (("first", min), ("last", max)):
                model = mg.Model(
                    tables=model.tables, measures=(mg.Measure("bal", "balances", "balance", additivity="semi_additive:" + mode),),
                    dimensions=(), links=(), time_units=("day", "month"),
                )
                decision = mg.plan_metric(
                    model, mg.Request(metric="t", formula="SUM(bal)", period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_SQLITE,
                )
                self.assertTrue(decision.allowed, decision.message)
                inside = [r for r in rows if "2026-02-01" <= r[2] < "2026-03-01"]
                chosen = []
                for entity in {(r[0], r[1]) for r in inside}:
                    mine = [r for r in inside if (r[0], r[1]) == entity]
                    chosen.append(next(r for r in mine if r[2] == pick(x[2] for x in mine)))
                values = [r[3] for r in chosen if r[3] is not None]
                expected = sum(values) if values else None
                got = conn.execute(decision.sql(_SQLITE)).fetchone()[0]
                seen["all_null"] += expected is None
                if expected is None:
                    self.assertIsNone(got, f"round={round_no} {mode}")
                else:
                    self.assertAlmostEqual(got, expected, places=9, msg=f"round={round_no} {mode} rows={rows}")
        for name, count in seen.items():
            self.assertGreater(count, 30, name)

    def test_the_nullable_snapshot_key_totals_are_110_and_140_with_and_without_null_buckets(self) -> None:
        for bucket in (None, "assigned"):
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE balances(account_id TEXT NOT NULL, bucket TEXT, snapshot_date TEXT NOT NULL, balance REAL NOT NULL, UNIQUE(account_id, bucket, snapshot_date))")
            conn.executemany(
                "INSERT INTO balances VALUES (?,?,?,?)",
                [("A", bucket, "2026-02-01", 100), ("A", bucket, "2026-02-28", 120), ("B", "regular", "2026-02-01", 10), ("B", "regular", "2026-02-28", 20)],
            )
            for mode, expected in (("first", 110), ("last", 140)):
                model = mg.Model(
                    tables=(mg.Table("balances", ("account_id", "bucket", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                                     entity_columns=("account_id", "bucket")),),
                    measures=(mg.Measure("bal", "balances", "balance", additivity="semi_additive:" + mode),), dimensions=(), links=(),
                    time_units=("day", "month"),
                )
                decision = mg.plan_metric(model, mg.Request(metric="t", formula="SUM(bal)", period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_SQLITE)
                self.assertEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], expected, f"{bucket} {mode}")

    def test_the_formulas_own_fallback_and_unknown_numerator_follow_standard_sql(self) -> None:
        conn, model = self._two_facts([(1, 1, None)], [(1, 1, 10)], [(1, "p")])
        for formula, expected in (("COALESCE(SUM(x), 7) + SUM(y)", 17), ("SUM(x) / SUM(y)", None), ("SUM(x) + SUM(y)", None)):
            decision = mg.plan_metric(model, mg.Request(metric="c", formula=formula), dialect=_SQLITE)
            self.assertEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], expected, formula)
            self.assertNotRegex(decision.sql(_SQLITE), r"COALESCE\(b\d\.\w+, 0\)", "no injected zero-fill")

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

class TestDerivedTablesHaveUniqueColumns(unittest.TestCase):
    """SQL Server rejects a derived table that exposes one column name twice (SQLite tolerates it): check every allowed plan."""

    @staticmethod
    def _duplicates(plan: Any) -> list[str]:
        import sqlglot.expressions as exp

        found: list[str] = []
        for select in plan.find_all(exp.Select):
            names = [p.alias_or_name for p in select.expressions if not p.is_star and p.alias_or_name]
            stars = [p for p in select.expressions if p.is_star or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))]
            if stars and isinstance(select.parent, exp.Subquery):
                found.append("star projection inside a derived table")
            folded = [n.casefold() for n in names]
            found.extend(sorted({n for n in folded if folded.count(n) > 1}))
        return found

    @staticmethod
    def _generated_names(plan: Any) -> set[str]:
        """The names this plan invents: every alias projected by a select other than the root (the root names the visible result)."""
        import sqlglot.expressions as exp

        return {
            p.alias.casefold() for select in plan.find_all(exp.Select) if select is not plan
            for p in select.expressions if isinstance(p, exp.Alias)
        }

    def _check(self, decision: mg.Decision, tables: set[str], label: str) -> None:
        from autorag.engine import sql_guard

        self.assertTrue(decision.allowed, f"{label}: {decision.message}")
        self.assertEqual(self._duplicates(decision.plan), [], label)
        text = decision.sql(_TSQL)
        import sqlglot

        reparsed = sqlglot.parse_one(text, read=_TSQL)
        self.assertEqual(self._duplicates(reparsed), [], f"{label}: {text}")
        self.assertIsNotNone(sql_guard.validate_and_bound_sql(text, allowed_tables=tables, dialect=_TSQL), label)

    def test_the_rr3_plan_last_balance_by_region_has_unique_columns_and_is_accepted(self) -> None:
        model = mg.Model(
            tables=(mg.Table("balances", ("account_id", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                             entity_columns=("account_id",)), mg.Table("regions", ("id",))),
            measures=(mg.Measure("bal", "balances", "balance", additivity="semi_additive:last"),),
            dimensions=(mg.Dimension("region", "regions", "label"),), links=(mg.Link("balances", "region_id", "regions", "id", accepted=True),),
            time_units=("day", "month"),
        )
        for mode in ("first", "last", "avg"):
            model = mg.Model(
                tables=model.tables, measures=(mg.Measure("bal", "balances", "balance", additivity="semi_additive:" + mode),),
                dimensions=model.dimensions, links=model.links, time_units=model.time_units,
            )
            decision = mg.plan_metric(
                model, mg.Request(metric="b", formula="SUM(bal)", group_by=("region",), period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_TSQL,
            )
            self._check(decision, {"balances", "regions"}, mode)

    def test_the_round_two_challenge_models_split_nothing_and_collide_with_nothing(self) -> None:
        """A physical grain column named like the old generated alias (`d_region`), and a dimension that is an entity column."""
        for mode, expected in (("first", 110), ("last", 140)):
            conn = sqlite3.connect(":memory:")
            conn.executescript(
                "CREATE TABLE regions(id INTEGER PRIMARY KEY, label TEXT NOT NULL); INSERT INTO regions VALUES (1,'North'),(2,'North');"
                "CREATE TABLE balances(account_id TEXT NOT NULL, d_region INTEGER NOT NULL, snapshot_date TEXT NOT NULL, balance REAL NOT NULL,"
                " PRIMARY KEY(account_id, d_region, snapshot_date));"
                "INSERT INTO balances VALUES ('A',1,'2026-02-01',100),('A',1,'2026-02-28',120),('B',2,'2026-02-01',10),('B',2,'2026-02-28',20);"
            )
            model = mg.Model(
                tables=(mg.Table("balances", ("account_id", "d_region", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                                 entity_columns=("account_id",)), mg.Table("regions", ("id",))),
                measures=(mg.Measure("bal", "balances", "balance", additivity="semi_additive:" + mode),),
                dimensions=(mg.Dimension("region", "regions", "label"),), links=(mg.Link("balances", "d_region", "regions", "id", accepted=True),),
                time_units=("day", "month"),
            )
            decision = mg.plan_metric(model, mg.Request(metric="b", formula="SUM(bal)", group_by=("region",), period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_SQLITE)
            self._check(mg.plan_metric(model, mg.Request(metric="b", formula="SUM(bal)", group_by=("region",), period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_TSQL), {"balances", "regions"}, mode)
            self.assertEqual(conn.execute(decision.sql(_SQLITE)).fetchall(), [("North", expected)])
        average = mg.Model(
            tables=(mg.Table("balances", ("account_id", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                             entity_columns=("account_id",)),),
            measures=(mg.Measure("bal", "balances", "balance", additivity="semi_additive:avg"),),
            dimensions=(mg.Dimension("account", "balances", "account_id"),), links=(), time_units=("day", "month"),
        )
        decision = mg.plan_metric(average, mg.Request(metric="a", formula="SUM(bal)", group_by=("account",), period=(dt.date(2026, 2, 1), dt.date(2026, 3, 1))), dialect=_TSQL)
        self._check(decision, {"balances"}, "average by entity")

    def test_seeded_physical_names_that_look_like_generated_names_never_collide_and_results_match_a_reference(self) -> None:
        import sqlglot

        from autorag.engine import sql_guard

        service = ConfigService()  # one shared service: loading the YAML config on every call dominates the run time
        rng = random.Random(_SEED + 23)
        traps = ["d_region", "g3_dim_1", "g3_dim_2", "g3_grp_1", "g3_avg_1", "m0", "m1", "value", "edge_time", "e", "r", "k", "b0", "b1"]
        period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
        seen = {"trap_name": 0, "case_twin": 0, "dimension_is_entity": 0, "multi_fact": 0, "avg": 0, "first": 0, "last": 0, "fk_in_grain": 0}
        for round_no in range(160):
            used: set[str] = set()

            def pick(options: list[str]) -> str:
                free = [o for o in options if o.casefold() not in used]
                choice = rng.choice(free)
                used.add(choice.casefold())
                return choice

            account = pick(["account_id", "Account_ID", *traps])
            fk = pick(["region_id", "REGION_ID", *traps])
            when = pick(["snapshot_date", "SNAPSHOT_DATE", "g3_dim_3"])
            amount = pick(["balance", "Balance", *traps])
            bucket = pick(["bucket", "BUCKET", *traps]) if rng.random() < 0.4 else None
            parent_id = rng.choice(["id", "ID", "g3_dim_1", "d_region"])
            parent_label = rng.choice([c for c in ["label", "LABEL", *traps] if c.casefold() != parent_id.casefold()])
            sales_id, sales_fk, sales_amount = "sid", rng.choice(["region_id", "d_region", "g3_dim_1"]), rng.choice(["y", "m0", "value"])
            sales_extra = sales_amount if sales_amount.casefold() != sales_fk.casefold() else "yy"
            mode = rng.choice(["first", "last", "avg"])
            fk_in_grain = rng.random() < 0.5
            grain = [account, *([bucket] if bucket else []), *([fk] if fk_in_grain else []), when]
            seen["trap_name"] += any(n in traps for n in (account, fk, amount, bucket or "", parent_label))
            seen["case_twin"] += any(c != c.lower() and c.lower() != c for c in (account, fk, when, amount))
            seen["fk_in_grain"] += fk_in_grain
            seen[mode] += 1

            conn = sqlite3.connect(":memory:")
            conn.execute(f'CREATE TABLE regions("{parent_id}" INTEGER PRIMARY KEY, "{parent_label}" TEXT)')
            labels = {n: rng.choice(["North", "South", None]) for n in range(1, rng.randint(2, 5))}
            conn.executemany("INSERT INTO regions VALUES (?,?)", list(labels.items()))
            columns = [account, *([bucket] if bucket else []), fk, when, amount]
            conn.execute(f'CREATE TABLE balances({", ".join(chr(34) + c + chr(34) for c in columns)})')
            conn.execute(f'CREATE TABLE sales("{sales_id}" INTEGER PRIMARY KEY, "{sales_fk}" INTEGER, "{sales_extra}" INTEGER, sday TEXT)')
            region_of: dict[str, int] = {}
            rows: list[dict[str, Any]] = []
            for who in rng.sample("ABCDEF", rng.randint(1, 4)):
                region_of[who] = rng.choice(list(labels))
                bucket_value = rng.choice([None, "x"]) if bucket else None
                for day in rng.sample(["2026-02-01", "2026-02-10", "2026-02-20", "2026-02-28", "2026-03-05", "2026-01-15"], rng.randint(1, 4)):
                    rows.append({"who": who, "bucket": bucket_value, "fk": region_of[who], "day": day, "amount": rng.randint(1, 40)})
            conn.executemany(
                f"INSERT INTO balances VALUES ({', '.join('?' for _ in columns)})",
                [(r["who"], *([r["bucket"]] if bucket else []), r["fk"], r["day"], r["amount"]) for r in rows],
            )
            sales = [(n, rng.choice(list(labels)), rng.randint(1, 9)) for n in range(1, rng.randint(1, 6))]
            conn.executemany("INSERT INTO sales VALUES (?,?,?,'2026-02-14')", sales)
            model = mg.Model(
                tables=(
                    mg.Table("balances", tuple(grain), time_column=when, time_unit="day"), mg.Table("regions", (parent_id,)), mg.Table("sales", (sales_id,), time_column="sday", time_unit="day"),
                ),
                measures=(mg.Measure("bal", "balances", amount, additivity="semi_additive:" + mode), mg.Measure("sold", "sales", sales_extra, additivity="additive")),
                dimensions=(mg.Dimension("region", "regions", parent_label), mg.Dimension("account", "balances", account)),
                links=(mg.Link("balances", fk, "regions", parent_id, accepted=True), mg.Link("sales", sales_fk, "regions", parent_id, accepted=True)),
                time_units=("day", "month"),
            )
            seen["dimension_is_entity"] += 1
            physical = {c.casefold() for c in (*columns, parent_id, parent_label, sales_id, sales_fk, sales_extra, "balances", "regions", "sales")}

            inside = [r for r in rows if "2026-02-01" <= r["day"] < "2026-03-01"]
            per_entity: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
            for r in inside:
                per_entity.setdefault((r["who"], r["bucket"], r["fk"] if fk_in_grain else None), []).append(r)
            value_of: dict[tuple[Any, ...], float] = {}
            for entity, entity_rows in per_entity.items():
                if mode == "avg":
                    value_of[entity] = sum(r["amount"] for r in entity_rows) / len(entity_rows)
                else:
                    edge = (min if mode == "first" else max)(r["day"] for r in entity_rows)
                    value_of[entity] = float(sum(r["amount"] for r in entity_rows if r["day"] == edge))
            by_label: dict[Any, float] = {}
            by_account: dict[Any, float] = {}
            for entity, value in value_of.items():
                label = labels[region_of[entity[0]]]
                by_label[label] = by_label.get(label, 0.0) + value
                by_account[entity[0]] = by_account.get(entity[0], 0.0) + value
            sold: dict[Any, float] = {}
            for _, region, amount_value in sales:
                sold[labels[region]] = sold.get(labels[region], 0.0) + amount_value

            cases = [("SUM(bal)", ("region",), by_label), ("SUM(bal)", ("account",), by_account), ("SUM(bal)", (), {(): sum(value_of.values()) if value_of else None})]
            if rng.random() < 0.5:
                seen["multi_fact"] += 1
                keys = {*by_label, *sold}
                cases.append(("SUM(bal) + SUM(sold)", ("region",), {k: (by_label[k] + sold[k]) if k in by_label and k in sold else None for k in keys}))
            for formula, group_by, expected in cases:
                decision = mg.plan_metric(model, mg.Request(metric="t", formula=formula, group_by=group_by, period=period), dialect=_SQLITE)
                self.assertTrue(decision.allowed, f"round={round_no} {formula} {group_by}: {decision.message}")
                got = {(row[0] if group_by else ()): row[-1] for row in conn.execute(decision.sql(_SQLITE)).fetchall()}
                self.assertEqual(set(got), set(expected), f"round={round_no} {mode} {formula} {group_by} grain={grain}")
                for key, value in expected.items():
                    if value is None:
                        self.assertIsNone(got[key], f"round={round_no} {formula} {key}")
                    else:
                        self.assertAlmostEqual(got[key], value, places=9, msg=f"round={round_no} {mode} {formula} {group_by} key={key}")
                self.assertEqual(self._duplicates(decision.plan), [], f"round={round_no} {formula} {group_by}")
                self.assertFalse(self._generated_names(decision.plan) & physical, f"round={round_no} {self._generated_names(decision.plan) & physical}")
                text = decision.sql(_TSQL)
                self.assertEqual(self._duplicates(sqlglot.parse_one(text, read=_TSQL)), [], f"round={round_no}: {text}")
                own = {t.name for t in decision.plan.find_all(__import__("sqlglot").expressions.Table)}
                self.assertIsNotNone(sql_guard.validate_and_bound_sql(text, allowed_tables=own, dialect=_TSQL, config_service=service), text)
        for name, count in seen.items():
            if name != "dimension_is_entity":
                self.assertGreater(count, 20, name)

    def test_every_allowed_plan_of_the_g3_cases_and_the_guard_rules_is_unique_in_tsql_and_passes_the_guard(self) -> None:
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
        for case in (TestG3Cases, TestGuardRules):
            suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
        for name in (
            "test_a_null_group_keeps_its_numbers_across_facts", "test_the_nullable_snapshot_key_totals_are_110_and_140_with_and_without_null_buckets",
            "test_the_formulas_own_fallback_and_unknown_numerator_follow_standard_sql", "test_sum_over_sum_stays_allowed_and_correct",
        ):
            suite.addTest(TestNullGroupsAndRowRatios(name))
        def _iter_cases(node: unittest.TestSuite | unittest.TestCase) -> list[unittest.TestCase]:
            if isinstance(node, unittest.TestCase):
                return [node]
            out: list[unittest.TestCase] = []
            for child in node:
                out.extend(_iter_cases(child))
            return out

        with mock.patch.object(mg, "plan_metric", metric), mock.patch.object(mg, "plan_resolved", resolved):
            result = unittest.TestResult()
            for test_case in _iter_cases(suite):
                test_case.run(result)
        self.assertEqual(result.failures + result.errors, [])
        allowed = [d for d in recorded if d.allowed and d.plan is not None]
        self.assertGreater(len(allowed), 40)
        for number, decision in enumerate(allowed):
            self.assertEqual(self._duplicates(decision.plan), [], f"plan {number}")
            text = decision.sql(_TSQL)
            import sqlglot

            self.assertEqual(self._duplicates(sqlglot.parse_one(text, read=_TSQL)), [], f"plan {number}: {text}")
        checked = 0
        import sqlglot.expressions as sqlglot_exp
        from autorag.engine import sql_guard

        for decision in allowed:

            try:
                own = {t.name for t in decision.plan.find_all(sqlglot_exp.Table)}
                guarded = sql_guard.validate_and_bound_sql(decision.sql(_TSQL), allowed_tables=own, dialect=_TSQL)
            except Exception as error:  # a plan using a table outside the test list is reported, not hidden
                self.fail(f"sql_guard rejected an allowed plan: {error}: {decision.sql(_TSQL)}")
            self.assertIsNotNone(guarded)
            checked += 1
        self.assertEqual(checked, len(allowed))


def _physical_tables(plan: Any) -> set[str]:
    """The physical tables a plan reads, schema-qualified where the model says so (`dbo.sales`)."""
    return {".".join(part for part in (t.db, t.name) if part) for t in plan.find_all(mg.exp.Table)}


class TestRowRatiosOnlyDirectlyUnderArithmetic(unittest.TestCase):
    """Round 3 (F1): a division with no aggregate in either operand is a ratio of totals only directly under + - * / and negation.
    Under CASE (branch or condition), a comparison, and / or / not / in, or any scalar function it is refused, never wrapped in SUM."""

    def _facts(self) -> tuple[sqlite3.Connection, mg.Model]:
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE facts(id INTEGER PRIMARY KEY, fulfilled INTEGER, requested INTEGER, x INTEGER);"
            "INSERT INTO facts VALUES (1,1,2,3),(2,9,10,-1);"
        )
        model = mg.Model(
            tables=(mg.Table("facts", ("id",)),),
            measures=(mg.Measure("a", "facts", "fulfilled", additivity="additive"), mg.Measure("b", "facts", "requested", additivity="additive"), mg.Measure("x", "facts", "x", additivity="additive")),
            dimensions=(), links=(),
        )
        return conn, model

    def _plan(self, model: mg.Model, formula: str, **more: Any) -> mg.Decision:
        return mg.plan_metric(model, mg.Request(metric="Rate", formula=formula, **more), dialect=_SQLITE)

    def test_a_division_under_case_a_comparison_or_a_function_is_refused_with_the_row_ratio_reason(self) -> None:
        _, model = self._facts()
        for formula in (
            "CASE WHEN b > 0 THEN a / b ELSE 0 END", "CASE WHEN 1 = 1 THEN a / b ELSE 0 END", "CASE WHEN a / b > 1 THEN 1 ELSE 0 END",
            "CASE WHEN x > 0 THEN SUM(a) ELSE a / b END", "ABS(a / b)", "COALESCE(a / b, 0)", "NULLIF(a / b, 0)", "CAST(a / b AS DOUBLE)",
            "COALESCE(a / b, SUM(x))", "CASE WHEN SUM(x) > 0 THEN a / b ELSE 0 END", "ABS(a / b) + SUM(x)", "SUM(x) * CASE WHEN x > 0 THEN a / b ELSE 0 END",
        ):
            with self.subTest(formula=formula):
                decision = self._plan(model, formula)
                self.assertFalse(decision.allowed)
                self.assertIsNone(decision.plan)
                self.assertTrue(decision.message_id)
                if "SUM(x) > 0" not in formula:  # that one is already refused earlier (an aggregate in a condition)
                    self.assertEqual(decision.reason, mg.REASON_ROW_RATIO_TOTAL, formula)
                    self.assertEqual(decision.message_id, mg.MSG_ROW_RATIO_TOTAL)

    def test_the_astra_round_three_case_is_refused_and_the_bare_ratio_is_ten_twelfths(self) -> None:
        conn, model = self._facts()
        bare = self._plan(model, "a / b")
        self.assertTrue(bare.allowed)
        self.assertAlmostEqual(conn.execute(bare.sql(_SQLITE)).fetchone()[0], 10 / 12)
        self.assertFalse(self._plan(model, "CASE WHEN b > 0 THEN a / b ELSE 0 END").allowed)

    def test_the_allowed_ratio_shapes_stay_allowed_and_give_the_ratio_of_totals(self) -> None:
        conn, model = self._facts()
        for formula, expected in (
            ("a / b", 10 / 12), ("a / b + x", 10 / 12 + 2), ("SUM(a) / SUM(b)", 10 / 12), ("a / b * 2", 20 / 12), ("-(a / b)", -10 / 12),
            ("ABS(SUM(a) / SUM(b))", 10 / 12), ("a / SUM(b)", 10 / 12), ("(a - x) / b", 8 / 12),
        ):
            with self.subTest(formula=formula):
                decision = self._plan(model, formula)
                self.assertTrue(decision.allowed, f"{formula}: {decision.message}")
                self.assertAlmostEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], expected)

    def test_a_case_that_holds_only_aggregate_ratios_stays_allowed_and_the_flagged_average_of_ratios_still_works(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE d(id INTEGER PRIMARY KEY, g TEXT); INSERT INTO d VALUES (1,'N'),(2,'S');"
            "CREATE TABLE facts(id INTEGER PRIMARY KEY, did INTEGER, a INTEGER, b INTEGER); INSERT INTO facts VALUES (1,1,1,2),(2,1,9,10),(3,2,3,4);"
        )
        model = mg.Model(
            tables=(mg.Table("d", ("id",)), mg.Table("facts", ("id",))),
            measures=(mg.Measure("a", "facts", "a", additivity="additive"), mg.Measure("b", "facts", "b", additivity="additive")),
            dimensions=(mg.Dimension("g", "d", "g"),), links=(mg.Link("facts", "did", "d", "id", accepted=True),),
        )
        decision = self._plan(model, "CASE WHEN g = 'N' THEN SUM(a) / SUM(b) ELSE 0 END", group_by=("g",))
        self.assertTrue(decision.allowed, decision.message)
        self.assertEqual(dict(conn.execute(decision.sql(_SQLITE)).fetchall()), {"N": 10 / 12, "S": 0})
        average = self._plan(model, "AVG(a / b)", row_ratio_average=True)
        self.assertTrue(average.allowed)
        self.assertAlmostEqual(conn.execute(average.sql(_SQLITE)).fetchone()[0], (0.5 + 0.9 + 0.75) / 3)
        self.assertEqual(self._plan(model, "AVG(a / b)").reason, mg.REASON_ROW_RATIO)

    def test_lift_itself_refuses_a_misplaced_division_it_never_wraps_it(self) -> None:
        _, model = self._facts()
        world = mg._World(model)
        misplaced = {"t": "switch", "w": [{"c": {"t": "gt", "a": [{"t": "col", "n": "b"}, {"t": "num", "v": "0", "k": "int"}]},
                                           "v": {"t": "div", "a": [{"t": "col", "n": "a"}, {"t": "col", "n": "b"}]}}], "e": None}
        for node in (misplaced, {"t": "fn", "n": "ABS", "a": [{"t": "div", "a": [{"t": "col", "n": "a"}, {"t": "col", "n": "b"}]}]}):
            with self.assertRaises(mg._Refusal) as caught:
                mg._lift(node, world, "Rate")
            self.assertEqual(caught.exception.decision.reason, mg.REASON_ROW_RATIO_TOTAL)
        # a CASE that holds an aggregate must not read a measure outside it: that would pick an arbitrary row
        with self.assertRaises(mg._Refusal):
            mg._lift({"t": "switch", "w": [{"c": {"t": "gt", "a": [{"t": "col", "n": "x"}, {"t": "num", "v": "0", "k": "int"}]},
                                            "v": {"t": "fn", "n": "SUM", "a": [{"t": "col", "n": "a"}]}}], "e": None}, world, "Rate")


class TestSchemaQualifiedTables(unittest.TestCase):
    """Round 3 (F2): `dbo.sales` is a schema + table, not one identifier. Every column reference goes through one generated alias."""

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        conn.execute("ATTACH DATABASE ':memory:' AS dbo")
        conn.executescript(
            "CREATE TABLE dbo.regions(id INTEGER PRIMARY KEY, label TEXT);"
            "INSERT INTO dbo.regions VALUES (1,'North'),(2,'North'),(3,'South');"
            "CREATE TABLE dbo.sales(id INTEGER PRIMARY KEY, rid INTEGER, amount INTEGER, t INTEGER, day TEXT);"
            "INSERT INTO dbo.sales VALUES (1,1,10,1,'2026-02-03'),(2,2,20,2,'2026-02-04'),(3,3,5,3,'2026-02-05');"
            "CREATE TABLE dbo.returns(id INTEGER PRIMARY KEY, rid INTEGER, back INTEGER, day TEXT);"
            "INSERT INTO dbo.returns VALUES (1,1,1,'2026-02-03'),(2,3,2,'2026-02-05'),(3,3,3,'2026-02-06');"
            "CREATE TABLE dbo.balances(account_id TEXT NOT NULL, rid INTEGER NOT NULL, snapshot_date TEXT NOT NULL, balance REAL NOT NULL,"
            " PRIMARY KEY(account_id, snapshot_date));"
            "INSERT INTO dbo.balances VALUES ('A',1,'2026-02-01',100),('A',1,'2026-02-28',120),('B',2,'2026-02-01',10),('B',2,'2026-02-28',20),"
            "('C',3,'2026-02-10',7);"
        )
        return conn

    def _model(self, *, semi: str | None = None) -> mg.Model:
        return mg.Model(
            tables=(
                mg.Table("dbo.sales", ("id",), time_column="day", time_unit="day"), mg.Table("dbo.regions", ("id",)),
                mg.Table("dbo.returns", ("id",), time_column="day", time_unit="day"),
                mg.Table("dbo.balances", ("account_id", "snapshot_date"), time_column="snapshot_date", time_unit="day"),
            ),
            measures=(
                mg.Measure("revenue", "dbo.sales", "amount", additivity="additive"), mg.Measure("tee", "dbo.sales", "t", additivity="additive"), mg.Measure("back", "dbo.returns", "back", additivity="additive"),
                mg.Measure("bal", "dbo.balances", "balance", additivity="semi_additive:" + (semi or "last")),
            ),
            dimensions=(mg.Dimension("region", "dbo.regions", "label"), mg.Dimension("account", "dbo.balances", "account_id")),
            links=(
                mg.Link("dbo.sales", "rid", "dbo.regions", "id", accepted=True), mg.Link("dbo.returns", "rid", "dbo.regions", "id", accepted=True),
                mg.Link("dbo.balances", "rid", "dbo.regions", "id", accepted=True),
            ),
            time_units=("day", "month"),
        )

    def _run(self, conn: sqlite3.Connection, model: mg.Model, formula: str, group_by: tuple[str, ...]) -> list[tuple[Any, ...]]:
        from autorag.engine import sql_guard

        period = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))
        decision = mg.plan_metric(model, mg.Request(metric="M", formula=formula, group_by=group_by, period=period), dialect=_SQLITE)
        self.assertTrue(decision.allowed, f"{formula} {group_by}: {decision.message}")
        text = decision.sql(_TSQL)
        self.assertNotIn("[dbo.", text)
        self.assertNotIn('"dbo.', decision.sql(_SQLITE))
        self.assertRegex(text, r"dbo\.\w+ AS \w+")  # the schema-qualified table carries a generated alias
        self.assertIsNotNone(sql_guard.validate_and_bound_sql(text, allowed_tables=_physical_tables(decision.plan), dialect=_TSQL))
        return conn.execute(decision.sql(_SQLITE)).fetchall()

    def test_the_astra_round_three_source_binds_and_sums_to_thirty(self) -> None:
        conn = self._connect()
        model = mg.Model(tables=(mg.Table("dbo.sales", ("id",)),), measures=(mg.Measure("revenue", "dbo.sales", "amount", additivity="additive"),), dimensions=(), links=())
        decision = mg.plan_metric(model, mg.Request(metric="Revenue", formula="SUM(revenue)"), dialect=_TSQL)
        self.assertTrue(decision.allowed)
        self.assertEqual(conn.execute(decision.sql(_SQLITE)).fetchone()[0], 35)
        self.assertIn("dbo.sales AS ", decision.sql(_TSQL))

    def test_a_qualified_table_with_a_joined_qualified_dimension_groups_correctly_and_an_alias_never_equals_a_model_column(self) -> None:
        conn = self._connect()
        model = self._model()
        # the generated alias is `t`, which is also a measure column of dbo.sales: the allocator must move away from it
        self.assertEqual(sorted(self._run(conn, model, "SUM(revenue)", ("region",))), [("North", 30), ("South", 5)])
        self.assertEqual(self._run(conn, model, "SUM(tee)", ()), [(6,)])
        decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(revenue)", group_by=("region",)), dialect=_SQLITE)
        aliases = {t.alias for t in decision.plan.find_all(mg.exp.Table) if t.alias}
        self.assertTrue(aliases)
        self.assertFalse({a.casefold() for a in aliases} & {"t", "amount", "rid", "id", "day", "label"})

    def test_a_multi_fact_plan_over_qualified_tables_matches_a_pure_python_reference(self) -> None:
        conn = self._connect()
        model = self._model()
        rows = self._run(conn, model, "SUM(revenue) + SUM(back)", ("region",))
        self.assertEqual(sorted(rows), [("North", 10 + 20 + 1), ("South", 5 + 2 + 3)])

    def test_first_last_and_average_balances_over_a_qualified_table_with_a_joined_qualified_dimension(self) -> None:
        conn = self._connect()
        for mode, by_region, by_account in (
            ("first", {"North": 110.0, "South": 7.0}, {"A": 100.0, "B": 10.0, "C": 7.0}),
            ("last", {"North": 140.0, "South": 7.0}, {"A": 120.0, "B": 20.0, "C": 7.0}),
            ("avg", {"North": 125.0, "South": 7.0}, {"A": 110.0, "B": 15.0, "C": 7.0}),
        ):
            with self.subTest(mode=mode):
                model = self._model(semi=mode)
                self.assertEqual(dict(self._run(conn, model, "SUM(bal)", ("region",))), by_region)
                self.assertEqual(dict(self._run(conn, model, "SUM(bal)", ("account",))), by_account)
                self.assertEqual(self._run(conn, model, "SUM(bal)", ()), [(sum(by_region.values()),)])

    def test_unqualified_plans_keep_their_own_table_names_as_qualifiers(self) -> None:
        model = mg.Model(tables=(mg.Table("sales", ("id",)),), measures=(mg.Measure("revenue", "sales", "amount", additivity="additive"),), dimensions=(), links=())
        self.assertEqual(mg.plan_metric(model, mg.Request(metric="R", formula="SUM(revenue)"), dialect=_SQLITE).sql(_SQLITE), "SELECT SUM(sales.amount) AS value FROM sales")


class TestColumnsOutsideAggregatesMustBeGroupColumns(unittest.TestCase):
    """Round 4: a column read outside every aggregate (here: inside a CASE that also holds an aggregate) has one value only if it is a
    group column. A measure, or a dimension the request does not group by, is refused: SQL Server rejects it and SQLite would read an
    arbitrary row. A dimension INSIDE an aggregate argument stays fine."""

    _PERIOD = (dt.date(2026, 2, 1), dt.date(2026, 3, 1))

    def _connect(self, order: tuple[int, ...] = (1, 2)) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE regions(id INTEGER PRIMARY KEY, label TEXT NOT NULL, code TEXT);"
            "INSERT INTO regions VALUES (1,'N','x'),(2,'S','y');"
            "CREATE TABLE facts(id INTEGER PRIMARY KEY, rid INTEGER NOT NULL, amount INTEGER, back INTEGER, day TEXT NOT NULL);"
            "CREATE TABLE refunds(id INTEGER PRIMARY KEY, rid INTEGER NOT NULL, refund INTEGER, day TEXT NOT NULL);"
            "INSERT INTO refunds VALUES (1,1,4,'2026-02-03'),(2,1,1,'2026-02-04'),(3,2,2,'2026-02-05');"
            "CREATE TABLE balances(account_id TEXT NOT NULL, rid INTEGER NOT NULL, snapshot_date TEXT NOT NULL, balance REAL NOT NULL,"
            " PRIMARY KEY(account_id, snapshot_date));"
            "INSERT INTO balances VALUES ('A',1,'2026-02-01',100),('A',1,'2026-02-28',120),('B',2,'2026-02-01',10),('B',2,'2026-02-28',20);"
        )
        rows = {1: (1, 1, 10, 1, "2026-02-01"), 2: (2, 2, 20, 2, "2026-02-02")}
        conn.executemany("INSERT INTO facts VALUES (?,?,?,?,?)", [(n, *rows[n][1:]) for n in order])
        return conn

    def _model(self, *, semi: str = "last") -> mg.Model:
        return mg.Model(
            tables=(
                mg.Table("facts", ("id",), time_column="day", time_unit="day"), mg.Table("regions", ("id",)),
                mg.Table("refunds", ("id",), time_column="day", time_unit="day"),
                mg.Table("balances", ("account_id", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                         entity_columns=("account_id",)),
            ),
            measures=(
                mg.Measure("amount", "facts", "amount", additivity="additive"), mg.Measure("back", "facts", "back", additivity="additive"), mg.Measure("refund", "refunds", "refund", additivity="additive"),
                mg.Measure("bal", "balances", "balance", additivity="semi_additive:" + semi),
            ),
            dimensions=(
                mg.Dimension("region", "regions", "label"), mg.Dimension("zone", "regions", "label"), mg.Dimension("other", "regions", "code"),
                mg.Dimension("rid", "facts", "rid"), mg.Dimension("day", "facts", "day"),
            ),
            links=(mg.Link("facts", "rid", "regions", "id", accepted=True), mg.Link("refunds", "rid", "regions", "id", accepted=True), mg.Link("balances", "rid", "regions", "id", accepted=True)),
            time_units=("day", "month"),
        )

    def _plan(self, formula: str, group_by: tuple[str, ...] = (), *, model: mg.Model | None = None) -> mg.Decision:
        return mg.plan_metric(model or self._model(), mg.Request(metric="Conditional total", formula=formula, group_by=group_by, period=self._PERIOD), dialect=_SQLITE)

    def _refused(self, formula: str, group_by: tuple[str, ...] = (), *, model: mg.Model | None = None) -> None:
        decision = self._plan(formula, group_by, model=model)
        self.assertFalse(decision.allowed, f"{formula} {group_by}")
        self.assertIsNone(decision.plan)
        self.assertEqual(decision.message_id, mg.MSG_CANNOT_PLAN, f"{formula} {group_by}")
        self.assertEqual(decision.reason, mg.REASON_CANNOT)

    def _values(self, conn: sqlite3.Connection, formula: str, group_by: tuple[str, ...], *, model: mg.Model | None = None) -> Any:
        from autorag.engine import sql_guard

        decision = self._plan(formula, group_by, model=model)
        self.assertTrue(decision.allowed, f"{formula} {group_by}: {decision.message}")
        text = decision.sql(_TSQL)
        self.assertIsNotNone(sql_guard.validate_and_bound_sql(text, allowed_tables=_physical_tables(decision.plan), dialect=_TSQL))
        rows = conn.execute(decision.sql(_SQLITE)).fetchall()
        return dict(rows) if group_by else rows[0][0]

    def test_the_astra_round_four_case_is_refused_in_both_physical_orders_with_no_plan(self) -> None:
        for order in ((1, 2), (2, 1)):
            with self.subTest(order=order):
                conn = self._connect(order)  # same business rows, different physical order: the answer must not depend on it
                self._refused("CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END")
                self.assertEqual(self._values(conn, "CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END", ("region",)), {"N": 10, "S": 0})
                conn.close()

    def test_the_grouped_counterpart_gives_north_ten_south_zero_and_its_tsql_passes_the_guard(self) -> None:
        conn = self._connect()
        self.assertEqual(self._values(conn, "CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END", ("region",)), {"N": 10, "S": 0})
        text = self._plan("CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END", ("region",)).sql(_TSQL)
        self.assertIn("GROUP BY regions.label", text)
        self.assertIn("CASE WHEN regions.label = 'N' THEN SUM(facts.amount) ELSE 0 END", text)

    def test_a_dimension_inside_an_aggregate_argument_needs_no_grouping(self) -> None:
        conn = self._connect()
        self.assertEqual(self._values(conn, "SUM(CASE WHEN region = 'N' THEN amount ELSE 0 END)", ()), 10)
        # an aggregate-free CASE next to an aggregate is summed as a whole, so its dimension is inside an aggregate too
        self.assertEqual(self._values(conn, "CASE WHEN region = 'N' THEN amount ELSE 0 END + SUM(back)", ()), 13)

    def test_every_shape_that_reads_a_dimension_outside_an_aggregate_is_refused_ungrouped_and_right_when_grouped(self) -> None:
        conn = self._connect()
        for formula, group_by, expected in (
            ("CASE WHEN region IN ('N', 'S') THEN SUM(amount) ELSE 0 END", ("region",), {"N": 10, "S": 20}),
            ("CASE WHEN region <> 'N' THEN SUM(amount) ELSE 0 END", ("region",), {"N": 0, "S": 20}),
            ("CASE WHEN NOT region = 'N' THEN SUM(amount) ELSE 0 END", ("region",), {"N": 0, "S": 20}),
            ("COALESCE(CASE WHEN region = 'N' THEN SUM(amount) END, 0)", ("region",), {"N": 10, "S": 0}),
            ("NULLIF(CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END, 0)", ("region",), {"N": 10, "S": None}),
            ("CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END + 5", ("region",), {"N": 15, "S": 5}),
            ("ABS(CASE WHEN region = 'N' THEN SUM(amount) ELSE 0 END)", ("region",), {"N": 10, "S": 0}),
            ("CASE WHEN region = 'N' THEN CASE WHEN region = 'N' THEN SUM(amount) ELSE 1 END ELSE 0 END", ("region",), {"N": 10, "S": 0}),
            ("CASE WHEN region = 'N' THEN SUM(amount) / SUM(back) ELSE 0 END", ("region",), {"N": 10.0, "S": 0}),
            # the link column and the time column are dimensions too
            ("CASE WHEN rid = 1 THEN SUM(amount) ELSE 0 END", ("rid",), {1: 10, 2: 0}),
            ("CASE WHEN day = '2026-02-01' THEN SUM(amount) ELSE 0 END", ("day",), {"2026-02-01": 10, "2026-02-02": 0}),
        ):
            with self.subTest(formula=formula):
                self._refused(formula, ())
                self._refused(formula, ("other",))  # grouping by a different column does not make it a group column
                self.assertEqual(self._values(conn, formula, group_by), expected)

    def test_a_dimension_on_the_same_physical_column_as_the_group_by_counts_as_grouped_and_a_different_column_does_not(self) -> None:
        conn = self._connect()
        formula = "CASE WHEN zone = 'N' THEN SUM(amount) ELSE 0 END"
        self.assertEqual(self._values(conn, formula, ("region",)), {"N": 10, "S": 0})  # zone and region are both regions.label
        self._refused("CASE WHEN other = 'x' THEN SUM(amount) ELSE 0 END", ("region",))  # regions.code is another column
        self.assertEqual(self._values(conn, "CASE WHEN other = 'x' THEN SUM(amount) ELSE 0 END", ("other",)), {"x": 10, "y": 0})

    def test_a_measure_outside_an_aggregate_is_still_refused_grouped_or_not(self) -> None:
        for group_by in ((), ("region",)):
            self._refused("CASE WHEN amount > 0 THEN SUM(back) ELSE 0 END", group_by)
            self._refused("CASE WHEN region = 'N' THEN amount + SUM(back) ELSE 0 END", group_by)

    def test_several_facts_and_semi_additive_measures_use_the_group_column_never_a_bare_name(self) -> None:
        conn = self._connect()
        formula = "CASE WHEN region = 'N' THEN SUM(amount) + SUM(refund) ELSE 0 END"
        self.assertEqual(self._values(conn, formula, ("region",)), {"N": 10 + 5, "S": 0})
        text = self._plan(formula, ("region",)).sql(_TSQL)
        self.assertNotIn("WHEN region", text)  # an output alias can not be read in the same select list
        self._refused(formula, ())
        for mode, north in (("last", 120.0), ("first", 100.0)):
            model = self._model(semi=mode)
            semi = "CASE WHEN region = 'N' THEN SUM(bal) ELSE 0 END"
            self.assertEqual(self._values(conn, semi, ("region",), model=model), {"N": north, "S": 0})
            self._refused(semi, (), model=model)
        average = self._model(semi="avg")
        self.assertEqual(self._values(conn, "CASE WHEN region = 'N' THEN SUM(bal) ELSE 0 END", ("region",), model=average), {"N": 110.0, "S": 0})

    def test_the_grounding_step_itself_renames_a_shared_column_and_refuses_the_rest(self) -> None:
        world = mg._World(self._model())
        grouped = mg._grouped_dimensions(world, ("region",))
        node = {"t": "switch", "w": [{"c": {"t": "eq", "a": [{"t": "col", "n": "zone"}, {"t": "str", "v": "N"}]}, "v": {"t": "num", "v": "1", "k": "int"}}], "e": None}
        self.assertEqual(mg._ground(node, world, "M", grouped)["w"][0]["c"]["a"][0]["n"], "region")
        with self.assertRaises(mg._Refusal):
            mg._ground(node, world, "M", {})
        with self.assertRaises(mg._Refusal):
            mg._ground({"t": "col", "n": "amount"}, world, "M", grouped)


class TestSeededFormulaTreesAreRefusedOrEqualTheReference(unittest.TestCase):
    """Round 3 (F3): random formula trees (autorag/testsupport/g3_formula_gen.py) over random tables, some of them `dbo.`-qualified and
    some grouped by a joined dimension. Every plan is either REFUSED with a message id, or its SQLite result equals an independent
    Python evaluator; a tree the contract gives no meaning must always be refused."""

    TREES = 300

    def _run_seed(self, seed: int) -> dict[str, int]:
        from autorag.engine import sql_guard
        from autorag.testsupport import g3_formula_gen as gen

        service = ConfigService()
        rng = random.Random(seed)
        counts = {
            "refused": 0, "allowed": 0, "undefined": 0, "unspecified": 0, "qualified": 0, "grouped": 0, "ratio_allowed": 0, "guarded": 0,
            "dimension_trees": 0, "dimension_allowed_grouped": 0, "dimension_refused_ungrouped": 0,
        }
        for number in range(self.TREES):
            tree = gen.generate(rng, rng.randint(1, 4))
            text = gen.render(tree)
            rows = gen.random_rows(rng)
            qualified, grouped = rng.random() < 0.5, rng.random() < 0.4
            fact, region = ("dbo.facts", "dbo.regions") if qualified else ("facts", "regions")
            prefix = "dbo." if qualified else ""
            conn = sqlite3.connect(":memory:")
            if qualified:
                conn.execute("ATTACH DATABASE ':memory:' AS dbo")
            conn.executescript(
                f"CREATE TABLE {prefix}regions(id INTEGER PRIMARY KEY, label TEXT); INSERT INTO {prefix}regions VALUES (1,'N'),(2,'S');"
                f"CREATE TABLE {prefix}facts(id INTEGER PRIMARY KEY, rid INTEGER, va INTEGER, vb INTEGER, t INTEGER);"
            )
            ids = {"N": 1, "S": 2, None: None}
            conn.executemany(
                f"INSERT INTO {prefix}facts VALUES (?,?,?,?,?)", [(i, ids[r["group"]], r["a"], r["b"], r["c"]) for i, r in enumerate(rows, 1)],
            )
            model = mg.Model(
                tables=(mg.Table(fact, ("id",)), mg.Table(region, ("id",))),
                measures=(mg.Measure("a", fact, "va", additivity="additive"), mg.Measure("b", fact, "vb", additivity="additive"), mg.Measure("c", fact, "t", additivity="additive")),
                dimensions=(mg.Dimension("region", region, "label"),), links=(mg.Link(fact, "rid", region, "id", accepted=True),),
            )
            where = f"seed={seed} tree={number} qualified={qualified} grouped={grouped} formula={text}"
            decision = mg.plan_metric(model, mg.Request(metric="M", formula=text, group_by=("region",) if grouped else ()), dialect=_SQLITE)
            expected = gen.evaluate_by_group(tree, rows) if grouped else gen.evaluate(tree, rows)
            counts["qualified"] += qualified
            counts["grouped"] += grouped
            counts["dimension_trees"] += "region" in text
            if expected is gen.UNSPECIFIED:
                # a tree that reads only the dimension (an aggregate over the dimension's own table): any outcome but a crash
                counts["unspecified"] += 1
                if decision.allowed:
                    conn.execute(decision.sql(_SQLITE)).fetchall()
                continue
            if expected is gen.UNDEFINED:
                counts["undefined"] += 1
                self.assertFalse(decision.allowed, f"the contract defines no answer, so it must be refused: {where}")
            if not decision.allowed:
                self.assertIsNone(decision.plan, where)
                self.assertTrue(decision.message_id, where)
                counts["refused"] += 1
                counts["dimension_refused_ungrouped"] += bool("region" in text and not grouped)
                continue
            counts["allowed"] += 1
            counts["dimension_allowed_grouped"] += bool("region" in text and grouped)
            counts["ratio_allowed"] += "/" in text
            self.assertIsNot(expected, gen.UNDEFINED, where)
            actual = conn.execute(decision.sql(_SQLITE)).fetchall()
            if grouped:
                got = {row[0]: row[-1] for row in actual}
                # a group exists when a row has it; the join is a LEFT join so a NULL region is a group of its own
                self.assertEqual(set(got), set(expected), where)
                pairs = [(got[key], expected[key]) for key in expected]
            else:
                self.assertEqual(len(actual), 1, where)
                pairs = [(actual[0][0], expected)]
            for have, want in pairs:
                if want is None:
                    self.assertIsNone(have, where)
                else:
                    self.assertIsNotNone(have, where)
                    self.assertAlmostEqual(float(have), float(want), places=9, msg=where)
            tsql = decision.sql(_TSQL)
            self.assertNotIn("[dbo.", tsql)
            if number % 20 == 0:  # the guard re-reads the whole plan; a sample keeps the run short
                counts["guarded"] += 1
                self.assertIsNotNone(sql_guard.validate_and_bound_sql(tsql, allowed_tables=_physical_tables(decision.plan), dialect=_TSQL, config_service=service), where)
        return counts

    def test_seed_one(self) -> None:
        counts = self._run_seed(_SEED + 31)
        print("formula property seed 1:", counts)
        self._coverage(counts)

    def test_seed_two(self) -> None:
        counts = self._run_seed(_SEED + 32)
        print("formula property seed 2:", counts)
        self._coverage(counts)

    def _coverage(self, counts: dict[str, int]) -> None:
        self.assertGreater(counts["refused"], 40, counts)
        self.assertGreater(counts["allowed"], 40, counts)
        self.assertGreater(counts["undefined"], 10, counts)
        self.assertGreater(counts["qualified"], 80, counts)
        self.assertGreater(counts["grouped"], 60, counts)
        self.assertGreater(counts["ratio_allowed"], 10, counts)
        self.assertGreater(counts["guarded"], 5, counts)
        self.assertGreater(counts["unspecified"], 0, counts)
        self.assertGreater(counts["dimension_trees"], 80, counts)
        self.assertGreater(counts["dimension_allowed_grouped"], 12, counts)
        self.assertGreater(counts["dimension_refused_ungrouped"], 12, counts)


class TestProof(unittest.TestCase):
    def test_the_proof_runs_all_nine_cases_and_every_one_passes(self) -> None:
        """S6: the proof's `metrics` part (published-generation items, oracle SQL, frozen key) passes and its run is non-vacuous."""
        from autorag.proofs import prove_g3_knowledge

        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(prove_g3_knowledge.run_part("metrics", Path(tmp)), 0)
            report = json.loads((Path(tmp) / "proof_part_metrics.json").read_text(encoding="utf-8"))
        cases = report["data"]["cases"]
        self.assertEqual(report["result"], "PASS", [c["case"] for c in cases if not c["passed"]])
        self.assertEqual((report["data"]["passed"], report["data"]["total"]), (9, 9))
        self.assertEqual(report["missing_check_ids"], [])
        for case in cases:
            if case["decision"] and not case["decision"]["allowed"]:
                self.assertEqual(case["statements_run"], 0, case["case"])


# ---------------------------------------------------------------- zero LLM, zero network

class TestCanonicalMemberGrouping(unittest.TestCase):
    def test_grouping_combines_raw_site_spellings_and_aggregates_ratio_parts(self) -> None:
        model = mg.Model(
            tables=(mg.Table("facts", ("row_id",)),),
            measures=(mg.Measure("sales", "facts", "sales", additivity="additive", column_type="int"),
                      mg.Measure("orders", "facts", "orders", additivity="additive", column_type="int")),
            dimensions=(mg.Dimension("site", "facts", "site", column_type="nvarchar"),), links=(),
        )
        group_members = (("site", "North", ("North", "NORTH", "North ")), ("site", "South", ("South",)))
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE facts (row_id TEXT, site TEXT, sales INTEGER, orders INTEGER)")
            conn.executemany("INSERT INTO facts VALUES (?, ?, ?, ?)", (
                ("1", "North", 90, 10), ("2", "NORTH", 10, 10), ("3", "North ", 10, 20), ("4", "South", 15, 10),
            ))
            total = mg.plan_metric(model, mg.Request(metric="SALES", formula="SUM(sales)", group_by=("site",),
                                                     group_members=group_members), dialect="sqlite")
            ratio = mg.plan_metric(model, mg.Request(metric="RATE", formula="SUM(sales) / SUM(orders)", group_by=("site",),
                                                     group_members=group_members), dialect="sqlite")
            self.assertTrue(total.allowed, total.message)
            self.assertTrue(ratio.allowed, ratio.message)
            totals = dict(conn.execute(total.sql("sqlite")).fetchall())
            rates = dict(conn.execute(ratio.sql("sqlite")).fetchall())
        self.assertEqual(totals, {"North": 110, "South": 15})
        self.assertEqual(rates, {"North": 2.75, "South": 1.5})
        self.assertEqual(sum(totals.values()), 125)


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
