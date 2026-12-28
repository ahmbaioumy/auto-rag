"""N7 regressions: calendar quarters, named days, and measure-name breakdown masking."""

from __future__ import annotations

import datetime as dt
import sqlite3
import unittest

from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
from autorag.tests.test_g4_engine import World


class PeriodWordTests(unittest.TestCase):
    def test_calendar_quarter_spellings_and_dates(self) -> None:
        world = World(self)
        cases = {
            "second quarter of 2025": (dt.date(2025, 4, 1), dt.date(2025, 7, 1)),
            "Q2 2025": (dt.date(2025, 4, 1), dt.date(2025, 7, 1)),
            "2nd quarter 2025": (dt.date(2025, 4, 1), dt.date(2025, 7, 1)),
        }
        for text, expected in cases.items():
            actual, _ = world.engine._period_in(text, "measure")
            self.assertEqual(actual, expected, text)
        actual, _ = world.engine._period_in("Q2", "measure")
        self.assertEqual(actual, (dt.date(2026, 4, 1), dt.date(2026, 7, 1)))
        self.assertIsNone(world.engine._period_in("quarterly", "measure")[0])
        with self.assertRaises(ae._Stop):
            world.engine._period_in("second quarter of 2025 and March", "measure")

    def test_quarter_question_uses_scoped_sql_and_independent_reference(self) -> None:
        rows = (("R3", "2025-05-10", "Tier1", 2, 200, 0, 0),)
        world = World(self, rows=rows)
        answer = world.ask("What was AHT in second quarter of 2025?")
        with sqlite3.connect(world.db) as connection:
            expected = connection.execute("SELECT SUM(talk) * 1.0 / SUM(answered) FROM obs WHERE day >= ? AND day < ?",
                                          ("2025-04-01", "2025-07-01")).fetchone()[0]
        self.assertIsNone(answer.message_id)
        self.assertIn(f"{expected:.2f}", answer.text)
        reads_before_denial = len(world.sql)
        denied = world.engine.answer("What was AHT in second quarter of 2025?", "eve")
        self.assertIsNotNone(denied.message_id)
        self.assertEqual(len(world.sql), reads_before_denial)

    def test_month_name_days_require_a_valid_year_date(self) -> None:
        world = World(self)
        cases = {
            "31 March 2025": (dt.date(2025, 3, 31), dt.date(2025, 4, 1)),
            "March 31, 2025": (dt.date(2025, 3, 31), dt.date(2025, 4, 1)),
            "31st of March 2025": (dt.date(2025, 3, 31), dt.date(2025, 4, 1)),
        }
        for text, expected in cases.items():
            actual, _ = world.engine._period_in(text, "measure")
            self.assertEqual(actual, expected, text)
        actual, _ = world.engine._period_in("March 2025", "measure")
        self.assertEqual(actual, (dt.date(2025, 3, 1), dt.date(2025, 4, 1)))
        self.assertIsNone(world.engine._period_in("may", "measure")[0])
        self.assertEqual(world.engine._period_in("May", "measure")[0], (dt.date(2026, 5, 1), dt.date(2026, 6, 1)))
        for text in ("31 February 2025", "31 March"):
            with self.assertRaises(ae._Stop, msg=text):
                world.engine._period_in(text, "measure")

    def test_named_day_question_uses_scoped_sql_and_independent_reference(self) -> None:
        rows = (("R3", "2025-03-31", "Tier1", 2, 200, 0, 0),)
        world = World(self, rows=rows)
        answer = world.ask("What was AHT on 31 March 2025?")
        with sqlite3.connect(world.db) as connection:
            expected = connection.execute("SELECT SUM(talk) * 1.0 / SUM(answered) FROM obs WHERE day = ?", ("2025-03-31",)).fetchone()[0]
        self.assertIsNone(answer.message_id)
        self.assertIn(f"{expected:.2f}", answer.text)

    def test_per_inside_measure_name_is_not_a_breakdown(self) -> None:
        measure = mb.MetricSpec("PRICE", "v", "talk / answered", None, ("average price per unit",), "count", "Average price per unit")
        world = World(self, extra_metrics=(measure,), dimension_aliases={"team": ("shop",)})
        answer = world.ask("What was average price per unit?")
        self.assertIsNone(answer.message_id)
        self.assertTrue(world.sql)

    def test_per_after_measure_name_remains_a_breakdown(self) -> None:
        measure = mb.MetricSpec("PRICE", "v", "talk / answered", None, ("average price per unit",), "count", "Average price per unit")
        for suffix in ("per shop", "by shop"):
            world = World(self, extra_metrics=(measure,), dimension_aliases={"team": ("shop",)})
            answer = world.ask(f"What was average price per unit {suffix}?")
            self.assertIsNone(answer.message_id, suffix)
            self.assertTrue(world.sql, suffix)
            self.assertIn("90.00", answer.text)
            self.assertIn("66.00", answer.text)

    def test_per_without_a_matching_measure_still_refuses(self) -> None:
        sales = mb.MetricSpec("SALES", "v", "SUM(answered)", None, ("sales",), "count", "Sales")
        world = World(self, extra_metrics=(sales,))
        answer = world.ask("What were sales per unit?")
        self.assertEqual(answer.message_id, ae.MSG_BREAKDOWN)
        self.assertFalse(world.sql)


if __name__ == "__main__":
    unittest.main()
