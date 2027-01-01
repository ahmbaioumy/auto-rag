"""Target80, second experiment: checks, calculation, scope scoring, turns. No model, no app."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import target80_second as R  # noqa: E402
import target80_second_score as S  # noqa: E402

TODAY = "2027-01-01"


def E(turn="u1", quote="jobs"):
    return [{"turn": turn, "quote": quote}]


def period(a, b):
    return {"t": "period", "from": a, "until": b, "e": E()}


def only(dimension, *values, op="in"):
    return {"t": "filter", "dimension": dimension, "op": op, "values": list(values), "e": E()}


def split(*dimensions):
    return {"t": "split", "dimensions": list(dimensions), "e": E()}


def answer(figure, *parts):
    return {"action": "answer", "figure": figure, "e": E(), "parts": list(parts)}


TURNS = [{"id": "u1", "text": "jobs"}]


class Repairs(unittest.TestCase):
    """2018 and 2019 hold the same jobs: a scope can be wrong while its number is right."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        path = Path(cls.folder.name) / "repairs.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE workshops (workshop_id INTEGER, workshop_name TEXT, town TEXT)")
            db.execute("CREATE TABLE jobs (job_id INTEGER, workshop_id INTEGER, state TEXT, opened TEXT, hours INTEGER)")
            db.execute("CREATE TABLE fittings (job_id INTEGER, piece_no INTEGER, pieces INTEGER)")
            db.executemany("INSERT INTO workshops VALUES (?,?,?)", [(1, "Yard A", "Alderby"), (2, "Yard B", "Brackwell")])
            rows = []
            for year in (2018, 2019):
                rows += [(year * 10 + i, 1 + i % 2, state, f"{year}-03-0{i + 1}", 3 + i)
                         for i, state in enumerate(("Finished", "Waiting", "Cancelled"))]
            db.executemany("INSERT INTO jobs VALUES (?,?,?,?,?)", rows)
            db.execute("INSERT INTO fittings VALUES (20180,1,2)")
        cls.path = path
        cls.figures = Path(__file__).resolve().parent / "target80_data" / "repairs.json"
        cls.company = R.company(cls.figures, path)
        cls.scorer = S.Scorer(cls.figures, path, TODAY)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def verdict(self, choice, key, sql_rows):
        result = R.calculate(self.company, choice, TODAY)
        return S.score(self.scorer, choice, result, self.scorer.truth(key, sql_rows))

    def test_a_right_number_with_a_wrong_period_is_wrong(self) -> None:
        share = only("state", "Finished")
        key = {"legs": [{"figure": "job-share", "period": None, "share": {"state": ["Finished"]}}]}
        rows = [[[100 / 3]]]
        self.assertEqual(self.verdict(answer("job-share", share), key, rows), "right")
        self.assertEqual(self.verdict(answer("job-share", share, period("2019-01-01", "2020-01-01")), key, rows), "wrong")

    def test_a_label_that_only_repeats_the_choice_is_right(self) -> None:
        key = {"legs": [{"figure": "jobs", "period": None, "where": {"town": ["Alderby"]}}]}
        choice = answer("jobs", only("town", "Alderby"), split("town"))
        self.assertEqual(self.verdict(choice, key, [[[4]]]), "right")

    def test_a_period_that_covers_only_part_of_the_asked_one_is_wrong(self) -> None:
        key = {"legs": [{"figure": "jobs", "period": ["2019-01-01", "2020-01-01"]}]}
        self.assertEqual(self.verdict(answer("jobs", period("2019-01-01", "2020-01-01")), key, [[[3]]]), "right")
        self.assertEqual(self.verdict(answer("jobs", period("2019-03-01", "2019-03-03")), key, [[[3]]]), "wrong")

    def test_two_contradicting_equalities_give_no_number_and_are_named(self) -> None:
        choice = answer("jobs", only("state", "Waiting"), only("state", "Finished"))
        self.assertIn("refusal", R.calculate(self.company, choice, TODAY))
        self.assertTrue(R.check(self.company, choice, TURNS, TODAY))

    def test_one_set_filter_and_an_exclusion_are_calculated(self) -> None:
        self.assertEqual(R.calculate(self.company, answer("jobs", only("state", "Waiting", "Finished")), TODAY)["rows"][0]["value"], 4)
        self.assertEqual(R.calculate(self.company, answer("jobs", only("state", "Waiting", op="not_in")), TODAY)["rows"][0]["value"], 4)

    def test_quotation_must_be_exact_and_of_a_supplied_turn(self) -> None:
        good = answer("jobs")
        self.assertEqual(R.check(self.company, good, TURNS, TODAY), [])
        for e in (E(quote="Jobs"), E(turn="u2"), [], E(quote="")):
            self.assertTrue(R.check(self.company, {**good, "e": e}, TURNS, TODAY), e)

    def test_capabilities_are_checked(self) -> None:
        for bad in (answer("jobs", only("queue_name", "x")), answer("jobs", only("town", "Nowhere")),
                    answer("workshops", split("state")), answer("job-share"),
                    answer("jobs", {"t": "rank", "direction": "desc", "n": 1, "ties": "all", "e": E()}),
                    answer("jobs", period("2019-01-01", "2019-01-01")), answer("jobs", period("2030-01-01", "2031-01-01"))):
            self.assertTrue(R.check(self.company, bad, TURNS, TODAY), bad)

    def test_a_relative_year_is_a_calendar_year_of_the_clock(self) -> None:
        part = {"t": "relative", "unit": "year", "offset": -8, "count": 1, "e": E()}
        self.assertEqual(R.calculate(self.company, answer("jobs", part), TODAY)["rows"][0]["value"], 3)
        key = {"legs": [{"figure": "jobs", "period": ["2019-01-01", "2020-01-01"]}]}
        self.assertEqual(self.verdict(answer("jobs", part), key, [[[3]]]), "right")

    def test_comparison_direction_and_zero(self) -> None:
        legs = [{"figure": "jobs", "period": ["2018-01-01", "2019-01-01"]}, {"figure": "jobs", "period": ["2019-01-01", "2020-01-01"]}]
        key = {"legs": legs, "subject": 1}

        def compare(op, first, second):
            other = {"figure": "jobs", "e": E(), "parts": [period(f"{second}-01-01", f"{second + 1}-01-01")]}
            return answer("jobs", period(f"{first}-01-01", f"{first + 1}-01-01"),
                          {"t": "compare", "op": op, "other": other, "e": E()})

        rows = [[[3], [3]]]
        self.assertEqual(self.verdict(compare("values", 2018, 2019), key, rows), "right")
        self.assertEqual(self.verdict(compare("difference", 2019, 2018), key, rows), "right")
        self.assertEqual(self.verdict(compare("difference", 2018, 2019), key, rows), "wrong")

    def test_ranked_split_keeps_ties_and_needs_the_rank(self) -> None:
        key = {"legs": [{"figure": "jobs", "period": None, "split": ["town"], "rank": ["desc", 1]}]}
        rank = {"t": "rank", "direction": "desc", "n": 1, "ties": "all", "e": E()}
        rows = [[["Alderby", 4]]]
        best = R.calculate(self.company, answer("jobs", split("town"), rank), TODAY)
        self.assertEqual([r["group"] for r in best["rows"]], [["Alderby"]])
        self.assertEqual(S.score(self.scorer, answer("jobs", split("town"), rank), best, self.scorer.truth(key, rows)), "right")
        self.assertEqual(self.verdict(answer("jobs", only("town", "Alderby")), key, rows), "wrong")


class Turns(unittest.TestCase):
    QUESTIONS = [{"id": "q01", "question": "A?", "conversation": "q01"},
                 {"id": "q02", "question": "And B?", "conversation": "q01"},
                 {"id": "q03", "question": "C?", "conversation": "q03"}]

    def test_earlier_questions_stay_whatever_was_answered_to_them(self) -> None:
        self.assertEqual([t["text"] for t in R.turns_for(self.QUESTIONS, 2, "continuous")], ["A?", "And B?", "C?"])

    def test_a_marked_conversation_starts_anew(self) -> None:
        self.assertEqual([t["text"] for t in R.turns_for(self.QUESTIONS, 1, "marked")], ["A?", "And B?"])
        self.assertEqual([t["text"] for t in R.turns_for(self.QUESTIONS, 2, "marked")], ["C?"])


class Fake:
    """A server that answers what it is told to, and remembers what it was asked."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def post(self, path, body):
        self.asked.append((path, body))
        if path == "/apply-template":
            return {"prompt": "<|im_start|>assistant\n"}
        return self.replies.pop(0)


class Model(unittest.TestCase):
    def test_thinking_is_proven_by_the_reply_and_its_text_is_not_kept(self) -> None:
        fake = Fake({"content": "secret thought", "stop_type": "limit", "timings": {"predicted_n": 128}},
                    {"content": "{}", "stop_type": "eos", "timings": {"predicted_n": 2}})
        got = R.generate(fake, [{"role": "user", "content": "x"}], {"type": "object"}, 128, 800, 0)
        self.assertEqual(got["thinking"], {"on": True, "budget": 128, "tokens": 128, "closed_by_model": False})
        self.assertNotIn("secret", json.dumps(got))
        self.assertEqual(fake.asked[1][1]["n_predict"], 128)
        self.assertNotIn("json_schema", fake.asked[1][1])
        self.assertIn("json_schema", fake.asked[2][1])

    def test_without_thinking_there_is_one_call(self) -> None:
        fake = Fake({"content": "{}", "stop_type": "eos", "timings": {"predicted_n": 2}})
        got = R.generate(fake, [{"role": "user", "content": "x"}], None, 0, 800, 0)
        self.assertEqual(got["thinking"]["on"], False)
        self.assertEqual(len(fake.asked), 2)


if __name__ == "__main__":
    unittest.main()
