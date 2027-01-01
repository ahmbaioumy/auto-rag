"""The four repairs of target80c, no model, on an invented weather-and-pottery station that is in no question set.

  python -m unittest scripts.bench.test_target80c
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_second as T  # noqa: E402

TODAY = "2027-01-01"


def figure(fid, name, kind, column, source="log", unit="units", exclude=None):
    return {"id": fid, "name": name, "meaning": name, "unit": unit, "source": source, "kind": kind, "column": column,
            "num": [], "den": [], "key": "", "part": [], "exclude": exclude or {}}


DATA = {"sources": {
    "log": {"tables": ["log"], "join": None, "date": "day", "record": "one day at one kiln",
            "splits": ["kiln", "observer"], "filters": ["kiln", "observer", "checked"], "numbers": [], "closed": ["observer"]},
    "ledger": {"tables": ["ledger"], "join": None, "date": "month", "record": "one ledger line",
               "splits": ["entry"], "filters": ["entry"], "numbers": []}},
    "figures": [
        figure("pots", "Pots fired", "sum", "pots"), figure("power", "Power used", "sum", "kwh", unit="kWh"),
        figure("water", "Water used", "sum", "litres", unit="litres"), figure("firings", "Firings", "count", ""),
        figure("passed", "Firings passed", "sum", "passed"),
        figure("movements", "Stock movements", "sum", "amount", "ledger", exclude={"entry": "Closing"}),
        figure("yard", "Yard movements", "sum", "amount", "ledger", exclude={"entry": "Opening"})]}

# day, kiln, observer, checked, pots, kwh, litres, passed
LOG = [("2026-01-05", "A", "Nim", "yes", 12, 5, 7, 1), ("2026-01-20", "B", "Oto", "yes", 12, 5, 7, 1),
       ("2026-02-05", "A", "Nim", "yes", 9, None, 7, 1), ("2026-02-20", "B", "Oto", "no", 9, None, 7, 0),
       ("2026-03-05", "A", "Nim", "yes", 6, 5, 0, 1), ("2026-03-20", "B", "Oto", "yes", 6, 5, 0, 1),
       ("2026-04-05", "A", "Nim", "yes", 6, 0, 1, 0), ("2026-04-20", "B", "Oto", "yes", 6, 0, 1, 1)]
LEDGER = [("2026-01-01", "In", 40), ("2026-01-01", "Out", -10), ("2026-01-01", "Closing", 30), ("2026-01-01", "Closing", 99),
          ("2026-01-01", "Opening", 5)]


def span(turn="u1", quote="x"):
    return [{"turn": turn, "quote": quote}]


def period(a, b):
    return {"t": "period", "from": a, "until": b, "e": span()}


def answer(fid, *parts):
    return {"action": "answer", "figure": fid, "e": span(), "parts": list(parts)}


def of(fid, *parts, kind="figure"):
    return {"of": kind, "figure": fid, "parts": list(parts)}


def claim(left, relation, right):
    return {"t": "claim", "left": left, "relation": relation, "right": right, "e": span()}


def where(column, value):
    return {"t": "filter", "dimension": column, "op": "in", "values": [value], "e": span()}


Q1 = period("2026-01-01", "2026-02-01")
Q2 = period("2026-02-01", "2026-03-01")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        root = Path(cls.folder.name)
        cls.database = root / "kiln.sqlite"
        with closing(sqlite3.connect(cls.database)) as db:
            db.execute("CREATE TABLE log (day TEXT, kiln TEXT, observer TEXT, checked TEXT, pots INTEGER, kwh INTEGER, "
                       "litres INTEGER, passed INTEGER)")
            db.execute("CREATE TABLE ledger (month TEXT, entry TEXT, amount INTEGER)")
            db.executemany("INSERT INTO log VALUES (?,?,?,?,?,?,?,?)", LOG)
            db.executemany("INSERT INTO ledger VALUES (?,?,?)", LEDGER)
            db.commit()
        cls.figures = root / "kiln.json"
        cls.figures.write_text(json.dumps(DATA), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def company(self, *fix):
        return T.company(self.figures, self.database, fix)

    def calc(self, choice, *fix):
        return T.calculate(self.company(*fix), choice, TODAY, fix)


class Switches(Base):
    def test_off_changes_nothing(self):
        c = self.company()
        self.assertIn("observer", T.catalogue(c))
        for word in ("never_counted", "approved_defaults", "claim", "Item ="):
            self.assertNotIn(word, T.catalogue(c))
        self.assertNotIn('"claim"', json.dumps(T.choice_schema(c)))
        self.assertEqual(self.calc(answer("power", period("2026-01-01", "2026-04-01")))["rows"][0]["value"], 20)

    def test_each_alone(self):
        for fix, own in (("assert", "claim"), ("item", "never_counted")):
            text = T.catalogue(self.company(fix), (fix,))
            self.assertIn(own, text)
            self.assertNotIn("approved_defaults", text)
            self.assertIn("observer", text)


class Claims(Base):
    def test_false_premise_is_corrected(self):
        got = self.calc(answer("pots", Q2, claim(of("pots", Q2), "gt", of("pots", Q1))), "assert")
        self.assertEqual(got["rows"][0]["value"], 18)
        self.assertEqual(got["claims"][0]["status"], "false")
        self.assertIn("18", got["notes"][0])
        self.assertIn("24", got["notes"][0])

    def test_true_premise_says_nothing(self):
        got = self.calc(answer("pots", Q2, claim(of("pots", Q2), "lt", of("pots", Q1))), "assert")
        self.assertEqual((got["claims"][0]["status"], got["notes"]), ("true", []))

    def test_every_record(self):
        every = claim(of("passed"), "eq", of("firings", kind="records"))
        got = self.calc(answer("passed", every), "assert")
        self.assertEqual((got["claims"][0]["status"], got["claims"][0]["left"], got["claims"][0]["right"]), ("false", 6, 8))

    def test_stated_number_and_unequal_periods(self):
        got = self.calc(answer("pots", claim(of("pots", Q1), "eq", {"of": "number", "value": 24})), "assert")
        self.assertEqual(got["claims"][0]["status"], "true")
        got = self.calc(answer("passed", claim(of("passed", Q1), "eq", of("firings", Q2, kind="records"))), "assert")
        self.assertEqual(got["claims"][0]["status"], "unknown")

    def test_gap_is_unknown(self):
        got = self.calc(answer("pots", claim(of("power", Q2), "gt", {"of": "number", "value": 1})), "assert", "cover")
        self.assertEqual(got["claims"][0]["status"], "unknown")
        self.assertTrue(got["notes"])


class Items(Base):
    def item(self, value):
        return {"t": "item", "dimension": "entry", "value": value, "e": span()}

    def test_two_stored_entries_are_asked(self):
        got = self.calc(answer("movements", self.item("Closing")), "item")
        self.assertNotIn("rows", got)
        self.assertIn("2", got["refusal"])

    def test_one_stored_entry_is_not_the_figure(self):
        got = self.calc(answer("yard", self.item("Opening")), "item")
        self.assertNotIn("rows", got)
        self.assertIn("Opening", got["refusal"])

    def test_the_figure_still_works(self):
        self.assertEqual(self.calc(answer("movements"), "item")["rows"][0]["value"], 35)
        text = T.catalogue(self.company("item"), ("item",))
        self.assertIn('"never_counted":{"entry":"Closing"}', text)
        self.assertIn('"per_date":2', text)


class Coverage(Base):
    def test_gap_refuses_the_whole_period(self):
        got = self.calc(answer("power", period("2026-01-01", "2026-04-01")), "cover")
        self.assertIn("2026-02", got["refusal"])

    def test_other_measure_complete_month_and_known_zero_pass(self):
        self.assertEqual(self.calc(answer("water", period("2026-01-01", "2026-04-01")), "cover")["rows"][0]["value"], 28)
        self.assertEqual(self.calc(answer("power", Q1), "cover")["rows"][0]["value"], 10)
        self.assertEqual(self.calc(answer("power", period("2026-04-01", "2026-05-01")), "cover")["rows"][0]["value"], 0)

    def test_closed_column_is_not_there(self):
        c = self.company("cover")
        self.assertNotIn("observer", T.catalogue(c, ("cover",)))
        self.assertNotIn("Nim", T.catalogue(c, ("cover",)))
        self.assertNotIn("rows", T.calculate(c, answer("pots", where("observer", "Nim")), TODAY, ("cover",)))


class Fake:
    """The llama server's place: the replies in turn."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def post(self, path, body):
        if path == "/apply-template":
            return {"prompt": json.dumps(body["messages"])}
        self.asked.append(body["prompt"])
        return {"content": json.dumps(self.replies.pop(0)), "timings": {}}


class Defaults(Base):
    OK = {"match": True, "extra": [], "missing": [], "ambiguous": False}
    TERMS = [{"id": "output", "concept": "output", "figure": "pots", "definition": "output = pots fired"}]

    def run_one(self, *replies, fix=("default",)):
        c = self.company(*fix)
        c.terms = self.TERMS
        server = Fake(*replies)
        turns = [{"id": "u1", "text": "x"}]
        return T.Asker(server, c, turns, 0, fix).arms(["A4"])["A4"], server

    def test_needless_question_is_repaired_once(self):
        ask = {"action": "ask", "issue": "which output?", "concept": "output"}
        got, server = self.run_one(ask, answer("pots"), self.OK)
        self.assertEqual(got["result"]["rows"][0]["value"], 66)
        self.assertEqual(len(server.asked), 3)
        self.assertIn("output = pots fired", server.asked[1])

    def test_asked_again_stays_asked(self):
        ask = {"action": "ask", "issue": "which output?", "concept": "output"}
        got, server = self.run_one(ask, ask)
        self.assertNotIn("rows", got["result"])
        self.assertEqual(len(server.asked), 2)

    def test_another_question_back_is_not_touched(self):
        got, server = self.run_one({"action": "ask", "issue": "which year?", "concept": ""})
        self.assertEqual((len(server.asked), got["choice"]["action"]), (1, "ask"))

    def test_an_explicit_other_word_wins(self):
        got, _ = self.run_one(answer("water"), self.OK)
        self.assertEqual(got["choice"]["figure"], "water")


if __name__ == "__main__":
    unittest.main()
