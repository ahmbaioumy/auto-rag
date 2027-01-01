"""target80m, no model: the menu form, its periods, the checks before any figure, the list, search, decoys, the score.
The station of test_target80c (invented, in no question set) and the two bench companies with their hand keys.

  python -m unittest scripts.bench.test_target80_menu
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_menu as M  # noqa: E402
import target80_second as T  # noqa: E402
from test_target80c import Base, Fake, TODAY  # noqa: E402

FIX = ("assert", "item", "default", "cover")
BACK = {v: k for k, v in M.OPS.items()}


def answer(figure, **more):
    return {"action": "answer", "figure": figure, **more}


def only(column, *values, op="in"):
    return {"filter": column, "op": op, "values": list(values)}


def menu_of_key(key):
    """A hand key said as a menu choice (inclusive labels)."""
    def leg_of(leg):
        out = {"figure": leg["figure"]}
        if leg.get("period"):
            first, until = (dt.date.fromisoformat(d) for d in leg["period"])
            out["period"] = {"from": first.isoformat(), "to": (until - dt.timedelta(days=1)).isoformat()}
        filters = []
        for column, wanted in {**(leg.get("where") or {}), **(leg.get("share") or {})}.items():
            if isinstance(wanted[0], list):
                filters += [only(column, value, op=BACK[op]) for op, value in wanted]
            else:
                filters.append(only(column, *wanted))
        if filters:
            out["filters"] = filters
        if leg.get("split"):
            out["split"] = leg["split"]
        return out

    first = key["legs"][key.get("subject", 0)]
    out = {"action": "answer", **leg_of(first)}
    if first.get("rank"):
        out["rank"] = {"order": first["rank"][0], "n": first["rank"][1]}
    if len(key["legs"]) > 1:
        out["compare"] = {"op": "difference", "other": leg_of(key["legs"][1 - key.get("subject", 0)])}
    return out


class Periods(unittest.TestCase):
    def days(self, label):
        return tuple(str(d) for d in M.label_days(label, "2027-01-01"))

    def test_labels(self):
        self.assertEqual(self.days("2026"), ("2026-01-01", "2026-12-31"))
        self.assertEqual(self.days("2026-Q4"), ("2026-10-01", "2026-12-31"))
        self.assertEqual(self.days("2028-02"), ("2028-02-01", "2028-02-29"))
        self.assertEqual(self.days("2026-12-05"), ("2026-12-05", "2026-12-05"))
        self.assertEqual(self.days("2026-W50"), ("2026-12-07", "2026-12-13"))

    def test_relative(self):
        self.assertEqual(self.days("last_month"), ("2026-12-01", "2026-12-31"))
        self.assertEqual(self.days("this_month"), ("2027-01-01", "2027-01-31"))
        self.assertEqual(self.days("last_quarter"), ("2026-10-01", "2026-12-31"))
        self.assertEqual(self.days("last_year"), ("2026-01-01", "2026-12-31"))
        self.assertEqual(self.days("last_week"), ("2026-12-21", "2026-12-27"))
        self.assertEqual(self.days("yesterday"), ("2026-12-31", "2026-12-31"))

    def test_not_a_label(self):
        for label in ("December", "2026-13", "2026-02-30", "2025-W53", 2026):
            with self.assertRaises(T.Refused, msg=label):
                M.label_days(label, "2027-01-01")

    def test_both_ends_included(self):
        part = M.period_part({"from": "2026-11", "to": "2026-12-05"}, "2027-01-01")
        self.assertEqual((part["from"], part["until"]), ("2026-11-01", "2026-12-06"))


class Menu(Base):
    def run_menu(self, menu, *fix):
        c = self.company(*fix)
        choice = M.wire(c, menu, TODAY)
        self.assertEqual(M.faults(c, choice, TODAY), [])
        return M.calculate(c, choice, TODAY, fix)

    def test_periods_and_compare(self):
        self.assertEqual(self.run_menu(answer("pots", period="2026-02"))["rows"][0]["value"], 18)
        got = self.run_menu(answer("pots", period="2026-02",
                                   compare={"op": "difference", "other": {"figure": "pots", "period": "2026-01"}}))
        self.assertEqual(got["derived"][0]["value"], -6)

    def test_strict_form(self):
        c = self.company()
        for menu in (answer("pots", until="2026-02-01"), answer("pots", period={"from": "2026-01"}),
                     answer("pots", filters=[only("kiln", "A", op="=")]), {"action": "ask"},
                     answer("pots", compare={"op": "difference", "other": {"figure": "pots", "rank": 1}})):
            with self.assertRaises(T.Refused, msg=menu):
                M.wire(c, menu, TODAY)

    def test_closed_column_stops_before_any_figure(self):
        c = self.company(*FIX)
        for menu in (answer("pots", filters=[only("observer", "Nim")]),
                     answer("pots", claims=[{"left": {"figure": "pots", "filters": [only("observer", "Nim")]},
                                             "relation": "gt", "right": {"number": 1}}])):
            with mock.patch.object(T, "statement", side_effect=AssertionError("calculated")):
                self.assertTrue(M.faults(c, M.wire(c, menu, TODAY), TODAY))

    def test_gap_stops_before_any_figure(self):
        c = self.company(*FIX)
        menu = answer("water", period={"from": "2026-01", "to": "2026-03"},
                      compare={"op": "values", "other": {"figure": "power", "period": "2026-Q1"}})
        with mock.patch.object(T, "statement", side_effect=AssertionError("calculated")):
            got = M.calculate(c, M.wire(c, menu, TODAY), TODAY, FIX)
        self.assertIn("2026-02", got["refusal"])

    def test_item_and_claim(self):
        got = self.run_menu(answer("movements", item="entry=Closing"), "item")
        self.assertIn("2", got["refusal"])
        left, right = {"figure": "pots", "period": "2026-02"}, {"figure": "pots", "period": "2026-01"}
        got = self.run_menu(answer("pots", period="2026-02",
                                   claims=[{"left": left, "relation": "gt", "right": right}]), "assert")
        self.assertEqual(got["claims"][0]["status"], "false")

    def test_list_only_grows_at_its_end(self):
        c = self.company(*FIX)
        short, long = (json.loads(M.menu_list(c, ids)) for ids in (["pots", "movements"], ["pots", "movements", "water"]))
        self.assertEqual(long[: len(short)], short)

    def test_schema_takes_offered_ids_only(self):
        c = self.company(*FIX)
        got = json.dumps(M.schema(c, ["pots"]))
        self.assertNotIn('"movements"', got)
        self.assertNotIn("observer", got)
        self.assertEqual(got.count('"additionalProperties": false'), got.count('"type": "object"'))


def no_thinking(name="settings.json"):
    """The settings with thinking off: the scripted model has no thinking call."""
    got = json.loads((M.DATA / name).read_text(encoding="utf-8"))
    return {**got, "think": 0} if name == "settings.json" else got


class Asked(Base):
    """The whole question through a scripted model."""

    def go(self, arm, *replies, ids=("pots",)):
        c = self.company(*FIX)
        server, out = Fake(*replies), {}
        with mock.patch.object(M, "config", no_thinking):
            M.ask_menu(server, c, [{"id": "u1", "text": "x"}], arm, list(ids), FIX, out)
        return out, server

    def test_one_repair(self):
        out, server = self.go("M1", answer("pots", period="2031"), answer("pots", period="2032"))
        self.assertNotIn("rows", out["result"])
        self.assertEqual((len(server.asked), out["repaired"]), (2, True))

    def test_wider_round_only_with_search(self):
        gone = {"action": "missing", "reason": "no_such_figure"}
        out, server = self.go("M2", gone, answer("water", period="2026-01"))
        self.assertEqual((out["wider"], out["result"]["rows"][0]["value"]), (True, 14))
        self.assertIn("more_figures", server.asked[1])
        out, server = self.go("M1", gone)
        self.assertEqual((len(server.asked), "rows" in out["result"]), (1, False))

    def test_second_check_sees_the_facts(self):
        no = {"match": False, "extra": [], "missing": ["a period"], "ambiguous": False}
        yes = {"match": True, "extra": [], "missing": [], "ambiguous": False}
        c = self.company(*FIX)
        server, out = Fake(answer("pots"), no, answer("pots", period="2026-02"), yes), {}
        with mock.patch.object(M, "config", no_thinking):
            M.ask_menu(server, c, [{"id": "u1", "text": "x"}], "M3", ["pots"], FIX, out)
        self.assertEqual(out["result"]["rows"][0]["value"], 18)
        self.assertIn("CALCULATED", server.asked[1])


class Found(Base):
    def test_words_find_and_earlier_stay(self):
        c = self.company(*FIX)
        search = M.Search(c, list(c.figures))
        with mock.patch.object(M, "config", lambda name="settings.json": {"rrf_k": 60, "top": 1}):
            self.assertEqual(search.top(["how much water"]), ["water"])
            self.assertEqual(search.offered(["how much water", "power"])[0], "water")

    def test_decoys(self):
        with tempfile.TemporaryDirectory() as folder:
            import shutil

            copy = Path(folder) / "kiln.sqlite"
            shutil.copy(self.database, copy)
            c = T.company(self.figures, copy, FIX)
            own = list(c.figures)
            added = M.add_decoys(c)
            self.assertEqual((len(added), len(set(added)), len(c.figures)), (200, 200, len(own) + 200))
            got = M.calculate(c, M.wire(c, answer("bakery-loaves-baked", period="2026-03"), TODAY), TODAY, FIX)
            self.assertTrue(got["rows"][0]["value"] > 0)
            self.assertTrue(M.schema(c, added[:8] + own))


class Score(unittest.TestCase):
    """Every hand key said as a menu choice gives the key SQL's figures and scores right."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.keys = M.keys_of(Path(cls.folder.name))

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def record(self, name, menu):
        c = T.company(T.figures_of(name), Path(self.folder.name) / f"{name}.sqlite", FIX)
        choice = M.wire(c, menu, "2027-01-01")
        self.assertEqual(M.faults(c, choice, "2027-01-01"), [])
        return {"choice": choice, "result": M.calculate(c, choice, "2027-01-01", FIX)}

    def test_every_key(self):
        seen = 0
        for (name, qid), (scorer, truth, due, _, key) in self.keys.items():
            if name == "hard" or key is None:
                continue
            record = self.record(name, menu_of_key(key))
            self.assertEqual(M.verdict(scorer, record, truth, due), ("right", ""), f"{qid} {record['result']}")
            seen += 1
        self.assertGreater(seen, 40)

    def test_corrections_and_wrong_ones(self):
        scorer, truth, due, _, key = self.keys["contact", "q03"]
        base = menu_of_key(key)
        false = [{"left": {"figure": "offered-calls", "period": "2026-12"}, "relation": "lt", "right": {"number": 1}}]
        record = self.record("contact", {**base, "claims": false})
        self.assertEqual(M.verdict(scorer, record, truth, "correction")[0], "corrected")
        self.assertEqual(M.verdict(scorer, record, truth, due), ("wrong", "false correction"))
        plain = self.record("contact", base)
        self.assertEqual(M.verdict(scorer, plain, truth, "correction"), ("wrong", "premise not corrected"))
        self.assertEqual(M.verdict(scorer, plain, truth, "none")[0], "wrong")
        other = self.record("contact", {**base, "period": "2026-11"})
        self.assertEqual(M.verdict(scorer, other, truth, due), ("wrong", "period"))
        nothing = {"choice": {}, "result": {"refusal": "timeout"}, "error": "timeout"}
        self.assertEqual(M.verdict(scorer, nothing, truth, "none"), ("rightly", ""))
        self.assertEqual(M.verdict(scorer, nothing, truth, due), ("no_number", "timeout"))


if __name__ == "__main__":
    unittest.main()
