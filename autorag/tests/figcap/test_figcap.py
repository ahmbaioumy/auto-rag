from __future__ import annotations

import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from typing import Any

from autorag.tests.figcap.data import build_database
from autorag.tests.figcap.truth import _assert_value, calculate_cases

ROOT = Path(__file__).parent


def _compile_choice(choice: dict[str, Any], figures: list[Any], binding: Any) -> Any:
    """Single adapter point for the ordered compile_choice interface. The cases' names become the app's ids."""
    from autorag.engine.figure_choice import compile_choice
    from autorag.tests.figcap.bind import translate
    return compile_choice(translate(choice, figures, binding), figures, binding)


def _execute_figure_plan(plan: Any, principal_id: str, handoff: Any) -> Any:
    """Single adapter point for the ordered execute_figure_plan interface (the answer together with its numbers)."""
    from autorag.engine.figure_execution import execute_rows
    return execute_rows(plan, principal_id, handoff)


def _cases() -> list[dict[str, Any]]:
    return json.loads((ROOT / "cases.json").read_text(encoding="utf-8-sig"))


class FigureCapabilityCases(unittest.TestCase):
    def test_case_file_has_typed_choices_and_independent_truth(self) -> None:
        cases = _cases()
        self.assertGreaterEqual(len(cases), 40)
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        self.assertEqual(sum(case["kind"] == "refusal" for case in cases), 12)
        refusal_kinds = {case["reason_kind"] for case in cases if case["kind"] == "refusal"}
        self.assertTrue({"zero_base", "unmatched_scope", "unknown_id", "split_not_allowed",
                         "period_outside_data", "unsupported_grain", "contradictory_conditions"}.issubset(refusal_kinds))
        self.assertIn("incomplete_measure", refusal_kinds)
        with tempfile.TemporaryDirectory() as folder:
            database = build_database(Path(folder) / "parcels.sqlite")
            actual = calculate_cases(database, cases)
        for case in cases:
            if case["kind"] == "refusal":
                self.assertIn(case["reason_kind"], {"zero_base", "unmatched_scope", "unknown_id",
                                                       "split_not_allowed", "period_outside_data",
                                                       "unsupported_grain", "contradictory_conditions",
                                                       "incomplete_measure"})
            else:
                self.assertTrue(case["expected"]["label"].strip(), case["id"])
                self.assertIn("value", case["expected"], case["id"])
                _assert_value(actual[case["id"]], case["expected"]["value"], case["id"])

    def test_database_contains_the_deliberate_edge_facts(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = build_database(Path(folder) / "parcels.sqlite")
            with closing(sqlite3.connect(database)) as conn:
                late_by_depot = dict(conn.execute("SELECT depot, SUM(late) FROM deliveries GROUP BY depot"))
                days = {row[0] for row in conn.execute("SELECT DISTINCT delivered_on FROM deliveries")}
                tied_counts = [row[0] for row in conn.execute(
                    "SELECT COUNT(*) FROM deliveries GROUP BY delivered_on HAVING COUNT(*) = 3")]
                total_rows = conn.execute("SELECT COUNT(*) FROM daily_plan WHERE depot = 'TOTAL'").fetchone()[0]
                leap_day = conn.execute("SELECT COUNT(*) FROM deliveries WHERE delivered_on = '2024-02-29'").fetchone()[0]
                blank_february = conn.execute("SELECT COUNT(*), COUNT(measured_kg) FROM daily_readings "
                                              "WHERE read_on >= '2024-02-01' AND read_on < '2024-03-01'").fetchone()
                april_values = [row[0] for row in conn.execute(
                    "SELECT measured_kg FROM daily_readings WHERE read_on >= '2024-04-01' AND read_on < '2024-05-01'")]
        self.assertEqual(late_by_depot["Hill"], 0)
        self.assertNotIn("2024-02-01", days)
        self.assertGreaterEqual(len(tied_counts), 2)
        self.assertGreater(total_rows, 0)
        self.assertEqual(leap_day, 1)
        self.assertEqual(blank_february, (2, 0))
        self.assertEqual(april_values, [0, 0])

    def test_case_kinds_are_counted_for_the_delivery_report(self) -> None:
        cases = _cases()
        counts: dict[str, int] = {}
        for case in cases:
            counts[case["kind"]] = counts.get(case["kind"], 0) + 1
        self.assertEqual(counts.get("refusal"), 12)
        self.assertEqual(sum(count for kind, count in counts.items() if kind != "refusal"), 38)


if __name__ == "__main__":
    unittest.main()


