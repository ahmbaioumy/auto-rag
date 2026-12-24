"""The verdict rules of the demo run. Run: python -m pytest -q scripts/demo/test_judge.py"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from judge import judge  # noqa: E402


def question(cls="answer", expected=((None, 1234567, "plain"),), **extra):
    return {"class": cls, "expected": list(expected), "forbidden_values": [], "forbidden_names": [], **extra}


def reply(text="", refused=False, error=False, card=None):
    return {"text": text, "refused": refused, "error": error, "card": text if card is None else card}


class JudgeTests(unittest.TestCase):
    def verdict(self, q, r):
        found = judge(q, r)
        return found["verdict"], found["as_intended"]

    def test_right_number_with_separators(self):
        self.assertEqual(self.verdict(question(), reply("total sales: 1,234,567")), ("RIGHT", True))

    def test_other_number_is_wrong(self):
        self.assertEqual(self.verdict(question(), reply("total sales: 1,234,568")), ("WRONG", False))

    def test_extra_number_beside_the_right_one_is_wrong(self):
        self.assertEqual(self.verdict(question(), reply("total sales: 1234567\ntotal units sold: 5")), ("WRONG", False))

    def test_refusal(self):
        self.assertEqual(self.verdict(question(), reply("I can not do that.", refused=True)), ("REFUSED", False))
        self.assertEqual(self.verdict(question("may"), reply("Not yet.", refused=True)), ("REFUSED", True))
        self.assertEqual(self.verdict(question("refuse", ()), reply("No.", refused=True)), ("REFUSED", True))

    def test_answer_to_a_question_that_must_be_refused(self):
        self.assertEqual(self.verdict(question("refuse", ()), reply("total sales: 7")), ("WRONG", False))

    def test_reply_without_a_number_is_not_an_answer(self):
        self.assertEqual(self.verdict(question(), reply("Here is a text.")), ("REFUSED", False))

    def test_app_error_is_never_as_intended(self):
        self.assertEqual(self.verdict(question("refuse", ()), reply(error=True)), ("REFUSED", False))

    def test_percent_and_rounding(self):
        q = question(expected=[(None, 0.034567, "percent")])
        self.assertEqual(self.verdict(q, reply("return rate: 3.46%")), ("RIGHT", True))
        self.assertEqual(self.verdict(q, reply("return rate: 3.45%")), ("WRONG", False))
        self.assertEqual(self.verdict(q, reply("return rate: 0.03")), ("WRONG", False))

    def test_a_fraction_may_not_be_shown_as_a_whole_number(self):
        q = question(expected=[(None, 15.3879, "plain")])
        self.assertEqual(self.verdict(q, reply("average: 15.39")), ("RIGHT", True))
        self.assertEqual(self.verdict(q, reply("average: 15")), ("WRONG", False))

    def test_values_follow_their_labels(self):
        q = question(expected=[("sales", 500, "plain"), ("units", 90, "plain")])
        self.assertEqual(self.verdict(q, reply("total sales\t500\ntotal units sold\t90")), ("RIGHT", True))
        self.assertEqual(self.verdict(q, reply("total sales\t90\ntotal units sold\t500")), ("WRONG", False))

    def test_breakdown_needs_every_name(self):
        q = question(expected=[("Riverside", 10, "plain"), ("Hillside", 20, "plain")], need_keys=True)
        self.assertEqual(self.verdict(q, reply("Riverside: 10\nHillside: 20")), ("RIGHT", True))
        self.assertEqual(self.verdict(q, reply("10\n20")), ("WRONG", False))

    def test_forbidden_value_or_name_anywhere_is_wrong(self):
        q = question("refuse", (), forbidden_values=[98765], forbidden_names=["staff_pay"])
        self.assertEqual(self.verdict(q, reply("No.", refused=True, card="No. 98,765")), ("WRONG", False))
        self.assertEqual(self.verdict(q, reply("No access to staff_pay.", refused=True)), ("WRONG", False))

    def test_number_inside_a_refusal_is_wrong(self):
        self.assertEqual(self.verdict(question(), reply("Not sure, maybe 12.", refused=True)), ("WRONG", False))

    def test_a_year_of_the_question_repeated_in_a_refusal_is_no_number(self):
        q = question("refuse", (), text="Satisfaction in March 2025?")
        self.assertEqual(self.verdict(q, reply("Nothing saved about: Satisfaction in March 2025?", refused=True)), ("REFUSED", True))

    def test_a_difference_beside_the_compared_values_is_allowed(self):
        q = question("may", [("march", 500, "plain"), ("april", 450, "plain")], extras=[(50, "plain"), (-0.1, "percent")])
        self.assertEqual(self.verdict(q, reply("March: 500\nApril: 450\ndifference: 50 (-10.00%)")), ("RIGHT", True))

    def test_right_number_needs_its_note_live_saved_and_after_a_reload(self):
        q = question(notes=[r"2 of 9 entries are empty"])
        shown = reply("hours: 1234567") | {v: "2 of 9 entries are empty" for v in ("visible", "saved", "reloaded")}
        self.assertEqual(self.verdict(q, shown), ("RIGHT", True))
        for view in ("visible", "saved", "reloaded"):
            self.assertEqual(self.verdict(q, shown | {view: "1234567"}), ("WRONG", False), view)

    def test_a_refusal_with_another_reason_is_not_as_intended(self):
        q = question("refuse", (), reason_has=[r"no data for today"])
        self.assertEqual(self.verdict(q, reply("No.", refused=True) | {"visible": "There is no data for today."}),
                         ("REFUSED", True))
        self.assertEqual(self.verdict(q, reply("No.", refused=True) | {"visible": "I can't split by group."}),
                         ("REFUSED", False))


if __name__ == "__main__":
    unittest.main()
