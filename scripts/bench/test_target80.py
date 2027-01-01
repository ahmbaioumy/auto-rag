"""Target80: the scorer, the check of a choice and the measurement's own calculation. No model, no app."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import target80_figures as F  # noqa: E402
from target80_score import score  # noqa: E402


def row(value, unit="calls", **labels):
    return {"labels": labels, "value": value, "unit": unit}


class ScoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = {"status": "answer", "periods": ["p"],
                      "rows": [row(12, queue="Billing"), row(9, queue="Sales")]}

    def got(self, *rows, periods=("p",)):
        return {"rows": list(rows), "periods": list(periods)}

    def test_the_complete_result_is_right_in_any_row_order(self) -> None:
        self.assertEqual(score(self.got(*reversed(self.truth["rows"])), self.truth), "right")

    def test_an_extra_row_a_swap_a_label_a_unit_or_a_period_is_wrong(self) -> None:
        billing, sales = self.truth["rows"]
        for bad in (self.got(billing, sales, row(3, queue="Retention")),
                    self.got(row(9, queue="Billing"), row(12, queue="Sales")),
                    self.got(row(12, queue="Retention"), sales),
                    self.got(row(12, "seconds", queue="Billing"), sales),
                    self.got(billing, sales, periods=("q",)),
                    self.got(billing)):
            self.assertEqual(score(bad, self.truth), "wrong", bad)

    def test_interval_rows_are_not_calls(self) -> None:
        truth = {"status": "answer", "periods": ["p"], "rows": [row(52013)]}
        self.assertEqual(score(self.got(row(6840)), truth), "wrong")

    def test_no_rows_is_no_number_and_a_number_where_none_may_stand_is_wrong(self) -> None:
        self.assertEqual(score({"refusal": "x"}, self.truth), "no_number")
        self.assertEqual(score(self.got(row(1)), {"status": "no_number", "rows": []}), "wrong")

    def test_an_ordered_comparison_refuses_swapped_values(self) -> None:
        truth = {"status": "answer", "ordered": True, "rows": [{"labels": {}, "value": 1}, {"labels": {}, "value": 2}]}
        self.assertEqual(score(self.got(row(2, period="b"), row(1, period="a")), truth), "right")
        self.assertEqual(score(self.got(row(1, period="b"), row(2, period="a")), truth), "wrong")


class ChoiceTests(unittest.TestCase):
    """A tiny file of the contact centre's shape: two monthly tables, a forecast with a TOTAL line."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        path = Path(cls.folder.name) / "tiny.sqlite"
        columns = ("interval_date, queue_id, offered, answered, abandoned, abandoned_short, answered_in_sl, talk_sec, "
                   "hold_sec, wrap_sec, wait_sec")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE queues (queue_id, queue_name)")
            db.executemany("INSERT INTO queues VALUES (?,?)", [(1, "Billing"), (2, "Sales")])
            for month, offered in (("2026_11", 10), ("2026_12", 20)):
                db.execute(f"CREATE TABLE acd_{month} ({columns})")
                day = month.replace("_", "-") + "-05"
                db.executemany(f"INSERT INTO acd_{month} VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                               [(day, 1, offered, 8, 2, 1, 6, 80, 0, 0, 16), (day, 2, 5, 5, 0, 0, 2, 50, 0, 0, 5)])
            db.execute("CREATE TABLE forecast (forecast_date, queue_name, forecast_calls)")
            db.executemany("INSERT INTO forecast VALUES (?,?,?)",
                           [("2026-11-05", "Billing", 7), ("2026-11-05", "Sales", 3), ("2026-11-05", "TOTAL", 10)])
        cls.company = F.Company("contact", path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def choice(self, figure="offered-calls", periods=("2026-11",), **more):
        return {"action": "figure", "figure": figure, "periods": list(periods), **more}

    def values(self, choice):
        self.assertEqual(F.check(self.company, choice), "")
        return [r["value"] for r in F.calculate(self.company, choice)["rows"]]

    def test_total_lines_are_never_counted_or_listed(self) -> None:
        self.assertEqual(self.values(self.choice("forecast-volume")), [10])
        self.assertEqual(self.company.sources["forecast"]["values"]["queue_name"], ["Billing", "Sales"])

    def test_a_ratio_is_the_ratio_of_the_sums(self) -> None:
        self.assertAlmostEqual(self.values(self.choice("service-level"))[0], 100 * 8 / 14)

    def test_rank_filter_day_split_and_comparison(self) -> None:
        self.assertEqual(self.values(self.choice(split="queue_name", rank="highest")), [10])
        sales = [{"column": "queue_name", "op": "=", "value": "Sales"}]
        self.assertEqual(self.values(self.choice(filters=sales)), [5])
        day = F.calculate(self.company, self.choice(periods=("2026",), split="day", rank="highest"))
        self.assertEqual(day["periods"], ["2026-12-05..2026-12-05"])
        both = F.calculate(self.company, self.choice(periods=("2026-12",),
                                                     compare=[{"figure": "offered-calls", "period": "2026-11"}]))
        self.assertEqual([(r["value"], r["labels"]["period"][:7]) for r in both["rows"]],
                         [(25, "2026-12"), (15, "2026-11")])

    def test_one_period_written_two_ways_is_the_same_result(self) -> None:
        self.assertEqual(F.calculate(self.company, self.choice()),
                         F.calculate(self.company, self.choice(periods=("2026-11-01..2026-11-30",))))

    def test_a_label_that_only_restates_the_choice_does_not_make_it_wrong(self) -> None:
        def truth(choice):
            got = F.calculate(self.company, choice)
            return {"status": "answer", "rows": got["rows"], "periods": got["periods"]}

        sales = [{"column": "queue_name", "op": "=", "value": "Sales"}]
        plain = truth(self.choice(filters=sales))
        for same in (self.choice(filters=sales, split="queue_name"), self.choice(filters=sales, split="month"),
                     self.choice(filters=sales, periods=("2026-11", "2026-11-01..2026-11-30"))):
            self.assertEqual(score(F.calculate(self.company, same), plain), "right", same)
        self.assertEqual(score(F.calculate(self.company, self.choice(split="queue_name")), plain), "wrong")
        self.assertEqual(score(F.calculate(self.company, self.choice(periods=("2026-12",), filters=sales)), plain), "wrong")

    def test_what_is_not_allowed_is_refused_with_a_reason(self) -> None:
        for bad in (self.choice("cost-per-call"), self.choice(periods=("2027-01",)), self.choice(periods=("last month",)),
                    self.choice(split="agent"), self.choice(rank="highest"),
                    self.choice(filters=[{"column": "queue_name", "op": "=", "value": "TOTAL"}])):
            self.assertTrue(F.check(self.company, bad), bad)

    def test_a_stretch_of_months_is_one_period(self) -> None:
        got = F.plain_choice({"action": "figure", "figure": "offered-calls",
                              "periods": [{"from": "2026-11", "to": "2026-12"}],
                              "compare": [{"figure": "offered-calls", "from": "2026-12", "to": "2026-12"}]})
        self.assertEqual(got["periods"], ["2026-11..2026-12"])
        self.assertEqual(got["compare"], [{"figure": "offered-calls", "period": "2026-12"}])

    def test_the_prompt_text_names_figures_and_values_only(self) -> None:
        text = F.catalogue_text(self.company)
        self.assertIn("service-level", text)
        self.assertIn("Billing | Sales", text)
        self.assertNotIn("TOTAL", text)


class ProposalTests(unittest.TestCase):
    def test_proposals_are_counted_by_what_they_calculate(self) -> None:
        reference = F.read_data("contact.json")["figures"]
        by_id = {f["id"]: f for f in reference}
        proposed = [{**by_id["offered-calls"], "id": "calls", "column": "", "num": ["offered"]},
                    {**by_id["forecast-volume"], "exclude": []}]
        report = F.compare_proposals(proposed, reference)
        self.assertEqual(report["proposed_right"], ["offered-calls"])
        self.assertEqual([x["id"] for x in report["corrected"]], ["forecast-volume"])
        self.assertEqual(len(report["missed"]), len(reference) - 2)


if __name__ == "__main__":
    unittest.main()
