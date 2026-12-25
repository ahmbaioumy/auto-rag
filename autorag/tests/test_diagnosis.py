"""Card M5 maths (diagnosis.py): formula shape, exact split with Fraction, rounding that adds up, dimension choice,
too-little-data limits, claim level, data-only output. Pure: no SQL, no network."""

from __future__ import annotations

import ast
import datetime as dt
import random
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from autorag.engine import diagnosis as dg
from autorag.engine import formula_ast as fa

_M = frozenset({"score", "hit", "total", "amount", "fee", "peak"})
_D = frozenset({"region"})
_NPS = "(COUNT(CASE WHEN score >= 9 THEN score END) - COUNT(CASE WHEN score <= 6 THEN score END)) * 100 / COUNT(score)"
_SET = dg.Settings(min_rows=5, max_members=50, max_contributors=3, min_effect_pct=0.02, decimals=1)


def _shape(text: str, non_additive: tuple[str, ...] = ()) -> dg.Shape:
    res = fa.check_formula(text, measures=_M, dimensions=_D)
    assert res.ok, (text, res.reason, res.detail)
    return dg.formula_shape(res.ast, non_additive)


def _key(shape: dg.Shape, text: str) -> str:
    """Term key of the aggregate whose rendered text is `text`."""
    found = [k for k, node in shape.terms.items() if fa.normalized_formula_text(node) == text]
    assert len(found) == 1, (text, [fa.normalized_formula_text(n) for n in shape.terms.values()])
    return found[0]


def _split(shape: dg.Shape, dimension: str, before: dict, after: dict, settings: dg.Settings,
           counts=None, **kwargs):
    """Test-side reference: aggregate the supplied terms directly, outside split_change."""
    def figure(rows: dict):
        members = tuple(rows.values())
        def total(lin: dict) -> Fraction:
            return sum((coef * Fraction(row.get(term, 0)) for row in members for term, coef in lin.items()), Fraction(0))
        if shape.kind == dg.SHAPE_RATIO:
            return total(shape.top), total(shape.bottom)
        return total(shape.top)
    kwargs.setdefault("reference_totals", (figure(before), figure(after)))
    return dg.split_change(shape, dimension, before, after, settings, counts, **kwargs)


class TestShape(unittest.TestCase):
    def test_additive_forms(self) -> None:
        for text in ("SUM(amount)", "SUM(amount) - SUM(fee)", "2 * SUM(amount) + COUNT(hit)", "-SUM(amount)", "SUM(amount) / 100",
                     "COALESCE(SUM(amount), 0)", "CAST(SUM(amount) AS DECIMAL(18, 2))"):
            self.assertEqual(_shape(text).kind, dg.SHAPE_ADDITIVE, text)

    def test_ratio_forms(self) -> None:
        for text in (_NPS, "SUM(hit) * 100 / SUM(total)", "SUM(hit) / NULLIF(SUM(total), 0)", "100 * (SUM(hit) / SUM(total))",
                     "(SUM(hit) / SUM(total)) / 100", "CAST(SUM(hit) AS DOUBLE) / NULLIF(CAST(SUM(total) AS DOUBLE), 0)"):
            self.assertEqual(_shape(text).kind, dg.SHAPE_RATIO, text)
        nps = _shape(_NPS)
        self.assertEqual(sorted(nps.top.values()), [Fraction(-100), Fraction(100)])
        self.assertEqual(list(nps.bottom.values()), [Fraction(1)])
        self.assertEqual(set(nps.terms), set(nps.top) | set(nps.bottom))

    def test_not_splittable(self) -> None:
        cases = {"MAX(peak)": dg.REASON_AGGREGATE, "AVG(score)": dg.REASON_AGGREGATE, "COUNT(DISTINCT region)": dg.REASON_AGGREGATE,
                 "SUM(amount) + 5": dg.REASON_CONSTANT, "SUM(amount) * SUM(fee)": dg.REASON_FORM,
                 "SUM(hit) / SUM(total) + SUM(fee)": dg.REASON_FORM, "NULLIF(SUM(amount), 0)": dg.REASON_FORM,
                 "(SUM(hit) + 1) / SUM(total)": dg.REASON_CONSTANT}
        for text, reason in cases.items():
            shape = _shape(text)
            self.assertEqual((shape.kind, shape.reason), (dg.SHAPE_NONE, reason), text)
        self.assertEqual(_shape("SUM(amount)", ("amount",)).reason, dg.REASON_NON_ADDITIVE)
        self.assertEqual(dg.formula_shape(None).kind, dg.SHAPE_NONE)
        split = _split(_shape("MAX(peak)"), "region", {}, {}, _SET)
        self.assertEqual((split.status, split.contributors), (dg.STATUS_NOT_SPLITTABLE, ()))


def _ratio_rows(shape: dg.Shape, data: dict) -> dict:
    hit, total = _key(shape, "SUM(hit)"), _key(shape, "SUM(total)")
    return {m: {hit: h, total: t} for m, (h, t) in data.items()}


class TestExactSplit(unittest.TestCase):
    def test_seeded_random_parts_sum_exactly(self) -> None:
        rnd = random.Random(20261223)
        ratio, additive = _shape("SUM(hit) * 100 / SUM(total)"), _shape("SUM(amount) - SUM(fee)")
        for _ in range(300):
            names = [f"m{i}" for i in range(rnd.randint(1, 9))]
            before = {m: (rnd.randint(0, 50), rnd.randint(50, 400)) for m in names if rnd.random() < 0.9}
            after = {m: (rnd.randint(0, 50), rnd.randint(50, 400)) for m in names if rnd.random() < 0.9}
            settings = dg.Settings(min_rows=rnd.randint(0, 120), max_members=50, max_contributors=rnd.randint(0, 4),
                                   min_effect_pct=0.02, decimals=rnd.randint(0, 3))
            split = _split(ratio, "region", _ratio_rows(ratio, before), _ratio_rows(ratio, after), settings)
            if split.status != dg.STATUS_OK:
                continue
            exact = sum(Fraction(h) for h, _ in after.values()) * 100 / sum(t for _, t in after.values()) - \
                sum(Fraction(h) for h, _ in before.values()) * 100 / sum(t for _, t in before.values())
            self.assertEqual(sum(c.total for c in split.contributors), exact)
            self.assertEqual(sum(c.rate + c.mix for c in split.contributors), exact)
            self.assertEqual(sum(c.shown_total for c in split.contributors), split.shown_change)
            self.assertEqual(split.shown_rate + split.shown_mix, split.shown_change)
            for c in split.contributors:
                self.assertEqual(c.shown_rate + c.shown_mix, c.shown_total)
            a, f = _key(additive, "SUM(amount)"), _key(additive, "SUM(fee)")
            rows = [{m: {a: x, f: y} for m, (x, y) in side.items()} for side in (before, after)]
            counts = tuple({m: y for m, (_, y) in side.items()} for side in (before, after))
            add = _split(additive, "region", rows[0], rows[1], settings, counts)
            if add.status == dg.STATUS_OK:
                self.assertEqual(sum(c.total for c in add.contributors), add.after - add.before)
                self.assertEqual(sum(c.shown_total for c in add.contributors), add.shown_change)

    def test_known_rate_and_mix(self) -> None:
        shape = _shape("SUM(hit) * 100 / SUM(total)")
        before = _ratio_rows(shape, {"a": (80, 100), "b": (90, 100)})
        after = _ratio_rows(shape, {"a": (60, 100), "b": (90, 100)})
        split = _split(shape, "region", before, after, _SET)
        self.assertEqual((split.before, split.after), (Fraction(85), Fraction(75)))
        top = split.contributors[0]
        self.assertEqual((top.member, top.rate, top.mix, top.total), ("a", Fraction(-10), Fraction(0), Fraction(-10)))
        self.assertEqual(top.support, (Fraction(100), Fraction(100)))

    def test_nps_count_form_and_member_in_one_period(self) -> None:
        shape = _shape(_NPS)
        hi, lo, n = (_key(shape, t) for t in ("COUNT(CASE WHEN score >= 9 THEN score END)",
                                              "COUNT(CASE WHEN score <= 6 THEN score END)", "COUNT(score)"))
        before = {"x": {hi: 6, lo: 2, n: 10}}
        after = {"x": {hi: 5, lo: 3, n: 10}, "y": {hi: 0, lo: 8, n: 10}}
        split = _split(shape, "region", before, after, _SET)
        self.assertEqual(split.status, dg.STATUS_NO_DATA)

    def test_values_are_exact(self) -> None:
        self.assertEqual(dg.to_fraction(0.1), Fraction(1, 10))
        self.assertEqual(dg.to_fraction(Decimal("2.35")), Fraction(47, 20))
        for bad in (None, True, float("nan"), "3"):
            with self.assertRaises(ValueError):
                dg.to_fraction(bad)
        shape = _shape("SUM(hit) / SUM(total)")
        self.assertEqual(_split(shape, "r", {"a": {"other": 1}}, {}, _SET).status, dg.STATUS_NO_DATA)
        with self.assertRaises(ValueError):
            dg.rows_by_member([{"k": "a"}, {"k": "a"}], "k")

    def test_largest_remainder(self) -> None:
        thirds = [Fraction(1, 3)] * 3
        self.assertEqual(dg.largest_remainder(thirds, 10, 10), [Fraction(4, 10), Fraction(3, 10), Fraction(3, 10)])
        self.assertEqual(sum(dg.largest_remainder([Fraction(-7, 6), Fraction(1, 6)], -10, 10)), -1)


class TestLimits(unittest.TestCase):
    def setUp(self) -> None:
        self.shape = _shape("SUM(hit) * 100 / SUM(total)")

    def test_zero_denominator(self) -> None:
        split = _split(self.shape, "r", _ratio_rows(self.shape, {"a": (0, 0)}), _ratio_rows(self.shape, {"a": (1, 10)}), _SET)
        self.assertEqual(split.status, dg.STATUS_NOT_DEFINED)
        bad = _ratio_rows(self.shape, {"a": (3, 0), "b": (1, 10)})
        self.assertEqual(_split(self.shape, "r", bad, bad, _SET).status, dg.STATUS_NOT_DEFINED)

    def test_null_missing_coverage_independent_total_and_rate_gap(self) -> None:
        add = _shape("SUM(amount)")
        amount = _key(add, "SUM(amount)")
        with self.assertRaises(ValueError):
            dg.to_fraction(None)
        self.assertEqual(dg.split_change(add, "r", {"A": {amount: 10}}, {"A": {amount: 11}}, _SET,
                                              ({"A": 1}, {"A": 1})).status,
                         dg.STATUS_REFERENCE_MISSING)
        self.assertEqual(_split(add, "r", {"A": {amount: 10}}, {}, _SET,
                                         ({"A": 1}, {})).status, dg.STATUS_COVERAGE_GAP)
        proven = _split(add, "r", {"A": {amount: 10}}, {}, dg.Settings(0, 50, 3, 0.02, 1),
                                 ({"A": 1}, {}), coverage=(True, True), reference_totals=(10, 0))
        self.assertEqual((proven.status, proven.before, proven.after), (dg.STATUS_OK, Fraction(10), Fraction(0)))
        self.assertEqual(proven.contributors[0].total, Fraction(-10))
        mismatch = _split(add, "r", {"A": {amount: 10}}, {"A": {amount: 12}}, _SET,
                                   ({"A": 1}, {"A": 1}), reference_totals=(10, 11))
        self.assertEqual((mismatch.status, mismatch.reason), (dg.STATUS_TOTAL_MISMATCH, dg.STATUS_TOTAL_MISMATCH))
        gap = _split(add, "r", {"A": {amount: 10}}, {}, _SET, ({"A": 1}, {}))
        self.assertEqual((gap.reason, gap.member_index, gap.period), (dg.STATUS_COVERAGE_GAP, 0, 1))
        self.assertNotIn("A", gap.reason)
        null_result = dg.split_change(add, "r", {"A": {amount: None}}, {"A": {amount: 11}}, _SET,
                                      ({"A": 1}, {"A": 1}), reference_totals=(0, 11))
        self.assertEqual((null_result.reason, null_result.member_index, null_result.period),
                         (dg.STATUS_NO_DATA, 0, 0))
        no_float_tolerance = _split(add, "r", {"A": {amount: Decimal("0.1")}, "B": {amount: Decimal("0.2")}},
                                    {"A": {amount: Decimal("0.3")}}, _SET,
                                    ({"A": 1, "B": 1}, {"A": 1}),
                                    reference_totals=(Decimal("0.30000000000000004"), Decimal("0.3")),
                                    coverage=(True, True))
        self.assertEqual(no_float_tolerance.status, dg.STATUS_TOTAL_MISMATCH)
        self.assertEqual(_split(self.shape, "r", _ratio_rows(self.shape, {"A": (1, 2)}), {}, _SET).status,
                         dg.STATUS_NO_DATA)

    def test_ratio_reference_uses_sums_and_float_sum_uses_setting_tolerance(self) -> None:
        ratio = _shape("SUM(hit) / SUM(total)")
        rows0, rows1 = _ratio_rows(ratio, {"A": (5.0, 6.0)}), _ratio_rows(ratio, {"A": (1.0, 1.0)})
        split = _split(ratio, "r", rows0, rows1, dg.Settings(0, 50, 3, 0.02, 1),
                       reference_totals=((5.0, 6.0), (1.0, 1.0)))
        self.assertEqual((split.status, split.before), (dg.STATUS_OK, Fraction(5, 6)))
        add = _shape("SUM(amount)")
        amount = _key(add, "SUM(amount)")
        floats = _split(add, "r", {"A": {amount: 0.1}, "B": {amount: 0.2}}, {"A": {amount: 0.4}},
                        dg.Settings(0, 50, 3, 0.02, 1, Fraction(1, 10**12)),
                        ({"A": 1, "B": 1}, {"A": 1}),
                        reference_totals=(0.30000000000000004, 0.4),
                        coverage=(True, True),
                        )
        self.assertEqual(floats.status, dg.STATUS_OK)
        decimals = _split(add, "r", {"A": {amount: Decimal("0.1")}, "B": {amount: Decimal("0.2")}},
                          {"A": {amount: Decimal("0.4")}}, dg.Settings(0, 50, 3, 0.02, 1),
                          ({"A": 1, "B": 1}, {"A": 1}),
                          reference_totals=(Decimal("0.30000000000000004"), Decimal("0.4")),
                          coverage=(True, True))
        self.assertEqual(decimals.status, dg.STATUS_TOTAL_MISMATCH)
        wrong = _split(add, "r", {"A": {amount: 10}}, {"A": {amount: 12}}, _SET,
                       ({"A": 1}, {"A": 1}), reference_totals=(10, 13))
        self.assertEqual(wrong.status, dg.STATUS_TOTAL_MISMATCH)

    def test_ratio_float_member_sums_match_sql_float_reference(self) -> None:
        shape = _shape("SUM(hit) / SUM(total)")
        hit, total = _key(shape, "SUM(hit)"), _key(shape, "SUM(total)")
        before = {"a": {hit: 0.1, total: 0.4}, "b": {hit: 0.2, total: 0.6}}
        after = {"a": {hit: 0.4, total: 1.0}, "b": {hit: 0.0, total: 0.0}}
        settings = dg.Settings(0, 10, 3, 0.02, 1, Fraction(1, 10**12))
        split = _split(shape, "r", before, after, settings,
                       reference_totals=((0.30000000000000004, 1.0), (0.4, 1.0)))
        self.assertEqual(split.status, dg.STATUS_OK)

    def test_null_counts_are_no_data_with_member_and_period(self) -> None:
        shape = _shape("SUM(amount)")
        amount = _key(shape, "SUM(amount)")
        split = dg.split_change(shape, "r", {"a": {amount: 1}}, {"a": {amount: 2}}, _SET,
                                ({"a": None}, {"a": 1}), reference_totals=(1, 2))
        self.assertEqual((split.status, split.member_index, split.period), (dg.STATUS_NO_DATA, 0, 0))

    def test_too_few_rows(self) -> None:
        split = _split(self.shape, "r", _ratio_rows(self.shape, {"a": (3, 12)}), _ratio_rows(self.shape, {"a": (1, 9)}),
                                dg.Settings(10, 50, 3, 0.02, 1))
        self.assertEqual((split.status, split.support, split.contributors), (dg.STATUS_TOO_FEW, (12, 9), ()))

    def test_few_member_goes_to_other_and_sums_stay_exact(self) -> None:
        before = _ratio_rows(self.shape, {"a": (50, 100), "b": (40, 100), "c": (1, 3), "d": (10, 100), "e": (30, 100)})
        after = _ratio_rows(self.shape, {"a": (20, 100), "b": (40, 100), "c": (3, 3), "d": (12, 100), "e": (29, 100)})
        split = _split(self.shape, "r", before, after, _SET)
        names = [c.member for c in split.contributors if not c.other]
        self.assertNotIn("c", names)
        self.assertEqual(len(names), 3)
        other = split.contributors[-1]
        self.assertTrue(other.other)
        self.assertIn(dg.FLAG_FEW, other.flags)
        self.assertEqual(other.members_inside, 2)
        self.assertEqual(sum(c.total for c in split.contributors), split.after - split.before)
        self.assertEqual(names[0], "a")
        self.assertTrue(all(abs(c.total) >= Fraction(2, 100) * split.before for c in split.contributors if not c.small))

    def test_too_many_members_and_no_change_and_counts_missing(self) -> None:
        rows = _ratio_rows(self.shape, {f"m{i}": (1, 10) for i in range(4)})
        self.assertEqual(_split(self.shape, "r", rows, rows, dg.Settings(0, 3, 3, 0.02, 1)).status, dg.STATUS_TOO_MANY)
        self.assertEqual(_split(self.shape, "r", rows, rows, _SET).status, dg.STATUS_NO_CHANGE)
        add = _shape("SUM(amount)")
        self.assertEqual(_split(add, "r", {}, {}, _SET).status, dg.STATUS_COUNTS_MISSING)


class TestChoiceAndOutput(unittest.TestCase):
    def test_dimension_choice_and_ties(self) -> None:
        shape = _shape("SUM(hit) * 100 / SUM(total)")
        by_a = _split(shape, "dim_b", _ratio_rows(shape, {"p": (50, 100), "q": (50, 100)}),
                               _ratio_rows(shape, {"p": (40, 100), "q": (40, 100)}), _SET)
        by_b = _split(shape, "dim_a", _ratio_rows(shape, {"s": (100, 200)}), _ratio_rows(shape, {"s": (80, 200)}), _SET)
        self.assertEqual(dg.choose_dimension([by_a, by_b]).dimension, "dim_a")
        self.assertEqual(dg.choose_dimension([by_a, by_b], allowed=("dim_b",)).dimension, "dim_b")
        twin = _split(shape, "dim_c", _ratio_rows(shape, {"s": (100, 200)}), _ratio_rows(shape, {"s": (80, 200)}), _SET)
        self.assertEqual(dg.choose_dimension([twin, by_b]).dimension, "dim_a")
        odd = _split(shape, "dim_d", _ratio_rows(shape, {"s": (10, 200)}), _ratio_rows(shape, {"s": (80, 200)}), _SET)
        self.assertIsNone(dg.choose_dimension([odd, by_b]))

    def test_together_and_claim_level(self) -> None:
        shape = _shape("SUM(hit) * 100 / SUM(total)")
        fall = _split(shape, "d", _ratio_rows(shape, {"s": (100, 200)}), _ratio_rows(shape, {"s": (80, 200)}), _SET)
        rise = _split(shape, "d", _ratio_rows(shape, {"s": (80, 200)}), _ratio_rows(shape, {"s": (100, 200)}), _SET)
        self.assertEqual(dg.together([fall, fall]), {"direction": dg.TOGETHER_FELL, "same_top": ("d", "s")})
        self.assertIsNone(dg.together([fall, rise])["direction"])
        self.assertEqual((dg.claim_level(False), dg.claim_level(True)), (dg.LEVEL_CONTRIBUTED, dg.LEVEL_CORRELATION))

    def test_baseline(self) -> None:
        day = dt.date(2026, 12, 22)
        self.assertEqual(dg.baseline_day(day, dg.BASELINE_SAME_WEEKDAY), dt.date(2026, 12, 15))
        self.assertEqual(dg.baseline_day(day, dg.BASELINE_PREVIOUS_DAY), dt.date(2026, 12, 21))
        self.assertEqual((dg.baseline_month(2026, 1), dg.baseline_month(2026, 12)), ((2025, 12), (2026, 11)))
        with self.assertRaises(ValueError):
            dg.baseline_day(day, "other")

    def test_output_is_data_and_settings_listed(self) -> None:
        source = Path(dg.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        docs = {ast.get_docstring(n, clean=False) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef))}
        self.assertEqual([t for t in texts if t not in docs and " " in t.strip()], [])
        for word in ("cause", "because", "due to", "root", "proven"):
            self.assertNotIn(word, " ".join(t for t in texts if t not in docs).lower())
        self.assertTrue(all(k.startswith("diagnosis.") for k in dg.SETTING_KEYS))


if __name__ == "__main__":
    unittest.main()
