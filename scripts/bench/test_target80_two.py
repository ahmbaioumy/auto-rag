"""target80r, no model: two choices compared part by part, the click, the app's sides and sentence, the shared claim,
the second readings and the closing call through a scripted model. The station of test_target80c (invented).

  python -m unittest scripts.bench.test_target80_two
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_menu as M  # noqa: E402
import target80_two as W  # noqa: E402
from test_target80c import Base, Fake, TODAY  # noqa: E402
from test_target80_menu import FIX, answer, only  # noqa: E402

JAN, FEB = {"period": "2026-01"}, {"period": "2026-02"}


def versus(period, other, op="difference", figure="pots"):
    return answer(figure, period=period, compare={"op": op, "other": {"figure": figure, "period": other}})


class Two(Base):
    def read(self, menu, c=None):
        c = c or self.company(*FIX)
        choice = M.wire(c, menu, TODAY)
        self.assertEqual(M.faults(c, choice, TODAY), [])
        return {"menu": menu, "choice": choice, "result": M.calculate(c, choice, TODAY, FIX), "seconds": 1}

    def differ(self, a, b):
        c = self.company(*FIX)
        return W.compare(c, self.read(a, c)["choice"], self.read(b, c)["choice"])["different"]


class Compare(Two):
    def test_same_thing_said_twice(self):
        self.assertEqual(self.differ(answer("pots"), answer("pots", period="2026")), [])  # every day there is
        self.assertEqual(self.differ(answer("pots"), answer("pots", filters=[only("kiln", "B", "A")])), [])
        self.assertEqual(self.differ(answer("pots", filters=[only("kiln", "A")]),
                                     answer("pots", filters=[only("kiln", "B", op="not_in")])), [])
        self.assertEqual(self.differ(answer("pots", **FEB),
                                     answer("pots", period={"from": "2026-02-01", "to": "2026-02-28"})), [])

    def test_the_part_is_named(self):
        self.assertEqual(self.differ(answer("pots", **FEB), answer("pots", **JAN)), ["period"])
        self.assertEqual(self.differ(answer("pots"), answer("firings")), ["figure"])
        self.assertEqual(self.differ(answer("pots"), answer("pots", split=["kiln"])), ["split"])
        self.assertEqual(self.differ(answer("pots", split=["kiln"], rank={"order": "desc", "n": 1}),
                                     answer("pots", split=["kiln"])), ["rank"])

    def test_numbers_alone_never_decide(self):
        self.assertEqual(self.differ(answer("pots", **FEB), answer("pots", period="2026-03", filters=[only("kiln", "A")])),
                         ["period", "filters"])

    def test_comparison_sides(self):
        self.assertEqual(self.differ(versus("2026-01", "2026-02"), versus("2026-02", "2026-01")), [])
        self.assertEqual(self.differ(versus("2026-01", "2026-02", "values"), versus("2026-02", "2026-01")), [])
        self.assertTrue(self.differ(versus("2026-01", "2026-02", "percent_change"),
                                    versus("2026-02", "2026-01", "percent_change")))

    def test_claims(self):
        left, right = {"figure": "pots", **FEB}, {"figure": "pots", **JAN}
        more = answer("pots", **FEB, claims=[{"left": left, "relation": "gt", "right": right}])
        turned = answer("pots", **FEB, claims=[{"left": right, "relation": "lt", "right": left}])
        self.assertEqual(self.differ(more, turned), [])
        self.assertEqual(self.differ(more, answer("pots", **FEB)), ["claims"])


class Decide(Two):
    def test_outcomes(self):
        c = self.company(*FIX)
        a, b = self.read(answer("pots", **FEB), c), self.read(answer("pots", **JAN), c)
        ask = {"choice": {"action": "ask", "concept": "which_figure"}, "result": {"refusal": "the model said ask"}}
        none = {"choice": {}, "result": {"refusal": "check failed: x"}}
        self.assertEqual(W.decide(c, a, a)["outcome"], "answer")
        self.assertEqual((W.decide(c, a, b)["outcome"], len(W.decide(c, a, b)["options"])), ("click", 2))
        self.assertEqual(W.decide(c, a, ask)["outcome"], "click")
        self.assertEqual((W.decide(c, a, none)["outcome"], len(W.decide(c, a, none)["options"])), ("click", 1))
        for pair in ((ask, ask), (ask, none), (none, none), (a, {**a, "error": "timeout"})):
            self.assertEqual(W.decide(c, *pair)["outcome"], "none")

    def test_only_a_shared_claim_speaks(self):
        c = self.company(*FIX)
        left, right = {"figure": "pots", **FEB}, {"figure": "pots", **JAN}
        claimed = self.read(answer("pots", **FEB, claims=[{"left": left, "relation": "gt", "right": right}]), c)
        bare = self.read(answer("pots", **FEB), c)
        self.assertTrue(claimed["result"]["notes"])
        self.assertTrue(W.decide(c, claimed, claimed)["options"][0]["result"]["notes"])
        for option in W.decide(c, claimed, bare)["options"]:
            self.assertFalse(option["result"].get("notes"))
            self.assertFalse(option["result"].get("claims"))

    def test_buttons_say_every_difference(self):
        c = self.company(*FIX)
        menus = [answer("pots"), answer("pots", **FEB), answer("pots", filters=[only("kiln", "A")]),
                 answer("pots", split=["kiln"]), versus("2026-01", "2026-02"), versus("2026-01", "2026-03"),
                 answer("pots", claims=[{"left": {"figure": "pots"}, "relation": "gt", "right": {"number": 3}}])]
        said = [W.plain(c, self.read(m, c)["choice"]) for m in menus]
        self.assertEqual(len(set(said)), len(menus))
        self.assertIn("February 2026", said[1])


class Sentence(Two):
    def test_the_app_orders_the_sides(self):
        c = self.company(*FIX)
        one, two = self.read(versus("2026-01", "2026-02"), c), self.read(versus("2026-02", "2026-01"), c)
        told = [W.sentence(c, x["choice"], x["result"]) for x in (one, two)]
        self.assertEqual(told[0]["text"], told[1]["text"])
        self.assertEqual(told[0]["text"], "February 2026: 18. January 2026: 24. January 2026 is 6 higher than February 2026.")
        self.assertTrue(W.sentence_holds(one["result"], told[0]))
        self.assertFalse(W.sentence_holds(one["result"], {"text": told[0]["text"], "checks": [
            {"group": [], "high": 0, "low": 1, "amount": 6}]}) and one["result"]["rows"][0]["value"] < 18)

    def test_the_sign_is_not_judged(self):
        c = self.company(*FIX)
        got = self.read(versus("2026-01", "2026-02"), c)

        class Scorer:
            pass

        with mock.patch.object(M, "verdict", side_effect=lambda s, r, t, d: ("right", r["choice"]["parts"][-1]["op"])):
            self.assertEqual(W.judged(c, Scorer(), got, {}, "number"), ("right", "values"))
        self.assertEqual(got["choice"]["parts"][-1]["op"], "difference")


class Readings(Two):
    def test_marks_are_asked_and_taken_out_before_the_form(self):
        c = self.company(*FIX)
        server = Fake(answer("pots", **FEB, from_before=["period"]))
        turns = [{"id": "u1", "text": "x"}, {"id": "u2", "text": "y"}]
        got = W.second_reading(server, "R1", c, turns, FIX)
        self.assertEqual((got["marks"], got["result"]["rows"][0]["value"]), (["period"], 18))
        self.assertIn("from_before", server.asked[0])
        self.assertEqual(W.chips(c, got["choice"], got["marks"])["line"], "Still: February 2026.")

    def test_one_turn_has_no_mark(self):
        c = self.company(*FIX)
        server = Fake(answer("pots"))
        got = W.second_reading(server, "R1", c, [{"id": "u1", "text": "x"}], FIX)
        self.assertEqual(got["marks"], [])
        self.assertNotIn("from_before", server.asked[0])

    def test_other_order(self):
        c = self.company(*FIX)
        server = Fake(answer("pots"))
        W.second_reading(server, "R2", c, [{"id": "u1", "text": "x"}], FIX)
        at = [server.asked[0].index(f'\\"id\\":\\"{i}\\"') for i in ("pots", "firings")]
        self.assertGreater(at[0], at[1])

    def test_newest_alone_goes_back_only_when_it_says_so(self):
        c = self.company(*FIX)
        turns = [{"id": "u1", "text": "earlier words"}, {"id": "u2", "text": "newest words"}]
        server = Fake(answer("pots"))
        got = W.second_reading(server, "R3", c, turns, FIX)
        self.assertEqual(len(server.asked), 1)
        self.assertNotIn("earlier words", server.asked[0])
        self.assertNotIn("went_back", got)
        server = Fake({"action": "ask", "reason": W.REFERS}, answer("pots", **JAN, from_before=["figure"]))
        got = W.second_reading(server, "R3", c, turns, FIX)
        self.assertEqual((got["went_back"], got["marks"], got["result"]["rows"][0]["value"]), (True, ["figure"], 24))
        self.assertIn("earlier words", server.asked[1])

    def test_slot_and_form(self):
        seen = []

        class Server:
            def post(self, path, body):
                seen.append(body)
                return {"content": "{}"}

        W.Reading(Server(), 2, refers=True).post("/completion", {"json_schema": {"anyOf": [
            {"properties": {}}, {"properties": {"reason": {"enum": ["other"]}}}]}})
        self.assertEqual(seen[0]["id_slot"], 2)
        self.assertEqual(seen[0]["json_schema"]["anyOf"][1]["properties"]["reason"]["enum"], ["other", W.REFERS])

    def test_closing(self):
        c = self.company(*FIX)
        got = W.closing(Fake({"contradicted": "yes", "fact": "f1"}), c, [{"id": "u1", "text": "x"}],
                        self.read(answer("pots", **FEB), c), 1)
        self.assertEqual(got["text"], "Not quite: Pots fired, February 2026: 18 units.")
        got = W.closing(Fake({"contradicted": "no", "fact": "none"}), c, [{"id": "u1", "text": "x"}],
                        self.read(answer("pots", **FEB), c), 1)
        self.assertEqual(got["text"], "")


class Gpt(unittest.TestCase):
    def test_optional_parts_become_nullable_and_go_again(self):
        form = {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a"]}
        got = W.all_required(form)
        self.assertEqual(got["required"], ["a", "b"])
        self.assertEqual(got["properties"]["b"]["anyOf"][1], {"type": "null"})
        self.assertEqual(W.without_null({"a": 1, "b": None, "c": [{"d": None}]}), {"a": 1, "c": [{}]})

    def test_parts_cover_every_question_once(self):
        rows = list(range(76))
        self.assertEqual([x for p in range(1, 5) for x in W.part_of(rows, p, 4)], rows)


if __name__ == "__main__":
    unittest.main()
