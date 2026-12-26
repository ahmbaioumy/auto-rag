"""One rule writes every figure: single values, lists and the figures the text part calculates."""

import random
import unittest
from decimal import Decimal

from autorag.engine import answer_engine as ae
from autorag.engine import answer_verifier as av
from autorag.engine import result_wording as rw


_SETTINGS = av.VerifierSettings(1000, Decimal(), Decimal(), 2, 2)
D = Decimal


def _places(column_type, calculated, value_formula="SUM(x)"):
    return ae._places("AVG(x)" if calculated else value_formula, "sqlite", (column_type,), _SETTINGS)


def _one(value, column_type, calculated):
    unit = "percent" if column_type == "PERCENT" else ""
    claim = av.ClaimRecord("c", "m", value, unit, places=_places(column_type, calculated))
    return av._shown(claim, _SETTINGS)


def _list(values, places=None):
    listed = av.list_places(values, _SETTINGS, places)
    return [av.number_text(value, _SETTINGS, places, listed) for value in values]


def _facts(values, column="DECIMAL(10,3)"):
    """The lines as the card writes them, then the finished sentences of the text part."""
    names = ("North", "South", "East", "West")
    shown = _list(values, _places(column, False))
    rows = tuple({"label": name, "value": text, "raw_value": value, "unit": "", "metric": "weight", "additive": True,
                  "summable": True} for name, text, value in zip(names, shown, values))
    item = rw.ResultInput(rows=rows, verifier_settings=_SETTINGS, measures=("weight",), groups=("country",))
    return shown, {fact.kind: fact.text for fact in rw.facts_of(item)}


class OneValueTests(unittest.TestCase):
    # value, column type, calculated > shown
    CASES = (
        (514.18, "REAL", False, "514.18"), (514.1800000000001, "REAL", False, "514.18"),
        (514.1800000000001, "REAL", True, "514.18"), (D("14535"), "DECIMAL(10,2)", False, "14535.00"),
        (14535.0, "DECIMAL(10,2)", False, "14535.00"), (30, "INTEGER", False, "30"), (-3, "INTEGER", False, "-3"),
        (14535, "DECIMAL(10,2)", False, "14535"), (30.0, "REAL", False, "30.00"),
        (9007199254740993, "INTEGER", False, "9007199254740993"), (2026, "INTEGER", False, "2026"),
        (D("0.125"), "DECIMAL(8,3)", False, "0.125"), (D("1.235"), "DECIMAL(8,3)", False, "1.235"),
        (D("-1.235"), "DECIMAL(8,3)", False, "-1.235"), (D("0.001"), "DECIMAL(10,3)", False, "0.001"),
        (D("0.01"), "DECIMAL(8,2)", False, "0.01"), (D("-0.01"), "DECIMAL(8,2)", False, "-0.01"),
        (0.5, "REAL", False, "0.50"), (5.3, "REAL", False, "5.30"), (D("0.5"), "DECIMAL(8,1)", False, "0.5"),
        (0.0049, "REAL", False, "0.0049"), (-0.0049, "REAL", False, "-0.0049"), (-0.004, "REAL", False, "-0.0040"),
        (0.005, "REAL", False, "0.0050"), (-0.005, "REAL", True, "-0.0050"), (0.125, "REAL", False, "0.13"),
        (D("0.0001"), "DECIMAL(10,2)", True, "0.00010"), (0.00000034, "REAL", False, "0.00000034"),
        (-0.00000034, "REAL", True, "-0.00000034"), (1e-12, "REAL", False, "0.0000000000010"),
        (0.0, "REAL", False, "0.00"), (-0.0, "REAL", False, "0.00"), (2.5, "REAL", True, "2.50"),
        (D("1.5"), "DECIMAL(10,0)", True, "1.50"), (D("2.345"), "DECIMAL(8,2)", False, "2.35"),
        (-2.345, "REAL", False, "-2.35"), (1234567.891, "REAL", False, "1234567.89"),
        (D("123456789012345.67"), "DECIMAL(20,2)", False, "123456789012345.67"),
        (-1e15, "REAL", False, "-1000000000000000.00"), (D("1E+30"), "REAL", True, "1" + "0" * 30 + ".00"),
        (D("0.000049"), "PERCENT", False, "0.0049%"), (1, "PERCENT", False, "100.00%"), (0.84, "PERCENT", False, "84.00%"),
        (D("-0.00000001"), "PERCENT", False, "-0.0000010%"), (None, "REAL", False, ""), ("2026", "YEAR", False, "2026"),
    )

    def test_table(self):
        self.assertGreaterEqual(len(self.CASES), 40)
        for value, column_type, calculated, expected in self.CASES:
            with self.subTest(value=value, column=column_type, calculated=calculated):
                self.assertEqual(_one(value, column_type, calculated), expected)

    def test_display_decimals_zero_still_rounds_a_value_above_one(self):
        settings = av.VerifierSettings(1000, Decimal(), Decimal(), 0, 2)
        self.assertEqual(av.number_text(D("2.5"), settings), "3")

    def test_the_figure_shown_decides_not_the_inner_sum(self):
        column = ("DECIMAL(10,0)",)
        self.assertEqual(ae._places("SUM(x)", "sqlite", column, _SETTINGS, outer="average"), 2)
        self.assertEqual(ae._places("SUM(x)", "sqlite", column, _SETTINGS), 0)


class ListTests(unittest.TestCase):
    def test_all_lines_have_the_same_places(self):
        self.assertEqual(_list([30.0, 12.5]), ["30.00", "12.50"])
        self.assertEqual(_list([30, 12.5]), ["30.00", "12.50"])
        self.assertEqual(_list([30, 12]), ["30", "12"])
        self.assertEqual(_list([D("1.5"), D("1")], 2), ["1.50", "1.00"])
        self.assertEqual(_list([0.004, 12.5]), ["0.0040", "12.5000"])

    def test_claims_of_a_breakdown_are_one_list(self):
        claims = [av.ClaimRecord(str(i), "m", value, "", label=name, places=2)
                  for i, (name, value) in enumerate((("A", 30), ("B", 12.5)))]
        self.assertEqual(av.render(av.as_list(claims, _SETTINGS), _SETTINGS), "A: 30.00\nB: 12.50")

    def test_values_that_differ_look_different_up_to_the_limit(self):
        self.assertEqual(_list([12.344, 12.341]), ["12.344", "12.341"])
        near = _list([12.000000000001, 12.000000000002])  # they differ in the 12th place
        self.assertEqual(near, ["12.00", "12.00"])
        self.assertEqual(_list([1.000001, 1.000002, 2.5]), ["1.000001", "1.000002", "2.500000"])
        self.assertEqual(_list([1.0000001, 1.0000002, 1.5]), ["1.00", "1.00", "1.50"])


class DerivedTests(unittest.TestCase):
    def test_total_and_difference_have_the_places_of_their_lines(self):
        shown, facts = _facts([D("0.001"), D("0.002")])
        self.assertEqual(shown, ["0.001", "0.002"])
        self.assertIn("0.003", facts["total"])
        self.assertIn("0.001", facts["gap"])

    def test_total_is_built_from_the_exact_values(self):
        _, facts = _facts([0.1, 0.2], "REAL")
        self.assertIn("0.30", facts["total"])
        _, facts = _facts([D("1.004"), D("1.004")], "DECIMAL(10,2)")
        self.assertIn("2.01", facts["total"])

    def test_lines_that_look_equal_are_about_equal_and_never_higher(self):
        shown, facts = _facts([12.000000000001, 12.000000000002], "REAL")
        self.assertEqual(shown, ["12.00", "12.00"])
        self.assertIn("about equal", facts["highest"])
        self.assertNotIn("gap", facts)


class PropertyTests(unittest.TestCase):
    def _values(self):
        random.seed(7)
        for _ in range(3000):
            yield random.choice((-1, 1)) * random.randint(1, 10 ** 9) * 10.0 ** random.randint(-18, 6)

    def test_sign_kept_and_never_zero(self):
        for value in self._values():
            shown = D(av.number_text(value, _SETTINGS))
            self.assertNotEqual(shown, 0, value)
            self.assertEqual(shown > 0, value > 0, value)

    def test_order_of_a_list_never_contradicts_what_is_shown(self):
        values = list(self._values())
        for start in range(0, len(values), 5):
            group = values[start:start + 5]
            group.append(group[0] * (1 + 1e-9))
            shown = [D(text) for text in _list(group)]
            self.assertEqual(len({-text.as_tuple().exponent for text in shown}), 1)
            for a, x in zip(group, shown):
                for b, y in zip(group, shown):
                    if a < b:
                        self.assertLessEqual(x, y, (a, b))


if __name__ == "__main__":
    unittest.main()
