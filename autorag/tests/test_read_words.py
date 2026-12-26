"""The word step: unknown words of a question, on invented tables and sentences of our own."""
from __future__ import annotations

import datetime as _dt
import unittest
from types import SimpleNamespace
from unittest import mock

from autorag.engine import plan_way
from autorag.engine import question_plan as qp
from autorag.engine import read_words
from autorag.engine.config import get_engine_setting

WORDS = qp.words_of_the_app()
NEVER = (*get_engine_setting("answer", "ask_back_never_correct_words"), *get_engine_setting("answer", "condition_words"))


def _entry(identifier, role, ops=(), *, kind="column", group=False, parents=(), name=""):
    table = identifier.split(".")[0]
    return {"id": identifier, "kind": kind, "table": table, "name": name or identifier.split(".")[-1].replace("_", " "),
            "role": role, "group": group, "operations": list(ops), "waiting": [], "meaning": "", "date": "",
            "parents": parents, "names": [], "ready": list(ops), "click": [], "needs_yes": [], "row": "",
            "usual_date": "", "many": {}}


def _studio():
    return [
        _entry("trainer", "table", ["rows"], kind="table"),
        _entry("trainer.name", "group", ["different"], group=True),
        _entry("workout", "table", ["rows"], kind="table", parents=("trainer",)),
        _entry("workout.trainer_id", "id", ["different"], parents=("trainer",)),
        _entry("workout.fee", "amount", ["sum", "average", "largest", "smallest"], parents=("trainer",)),
        _entry("workout.locker", "personal", ["different"]),
    ]


def _planner(*replies):
    """A model that answers with the entry whose line holds the text given for the word; "" none, "?" condition."""
    asked = []

    def plan_form(user, principal_id, *, system_prompt, schema, **_more):
        asked.append(user)
        word = user.rsplit(" ", 1)[1]
        lines = system_prompt.splitlines()[1:]
        wanted = replies[0][word]
        if isinstance(wanted, list):
            wanted = wanted.pop(0)
        last = schema["properties"]["number"]["enum"][-1]
        if wanted in ("", "?"):
            return {"number": last if wanted == "" else last - 1}
        return {"number": next(n for n, line in enumerate(lines, 1) if line.split(". ", 1)[1] == wanted)}

    return SimpleNamespace(plan_form=plan_form, count_tokens=len, asked=asked)


class WhatIsUnknown(unittest.TestCase):
    def test_every_word_that_names_nothing_is_found(self) -> None:
        self.assertEqual(read_words.unknown("How much did each coach rake in from workouts?", _studio(), (), WORDS),
                         ["coach", "rake"])

    def test_typing_mistakes_and_short_forms_are_repaired_all_of_them(self) -> None:
        left = ["wrokout", "trianer", "amt", "gizmo"]
        found = read_words.spelled("what wrokout of trianer amt gizmo", left, _studio(), WORDS, NEVER, 0.75, 4)
        self.assertEqual((found["wrokout"], found["trianer"]), ("workout", "trainer"))
        self.assertNotIn("gizmo", found)

    def test_a_condition_a_number_and_a_name_with_a_capital_are_never_guessed(self) -> None:
        self.assertTrue(read_words.guarded("late", "which late workouts", NEVER))
        self.assertTrue(read_words.guarded("Harbour", "fees at Harbour", NEVER))
        self.assertTrue(read_words.guarded("7th", "the 7th workout", NEVER))
        self.assertFalse(read_words.guarded("coach", "Coach fees?", NEVER))

    def test_personal_columns_and_keys_are_not_in_the_list(self) -> None:
        ids = [e["id"] for e in read_words.choosable(_studio())]
        self.assertNotIn("workout.locker", ids)
        self.assertNotIn("workout.trainer_id", ids)


class TheAnswers(unittest.TestCase):
    def test_two_answers_are_two_readings_and_never_more(self) -> None:
        found, condition, nothing = read_words.readings([{"a": "x", "b": "y"}, {"a": "z", "b": "w"}])
        self.assertEqual((found, condition, nothing), ([{"a": "x", "b": "y"}, {"a": "z", "b": "w"}], [], []))

    def test_a_condition_once_is_a_condition(self) -> None:
        self.assertEqual(read_words.readings([{"a": "x"}, {"a": read_words.CONDITION}]), ([], ["a"], []))

    def test_a_bound_entry_has_to_take_part(self) -> None:
        form = {"column": "workout.fee", "split": ["trainer.name"], "filters": []}
        self.assertTrue(read_words.uses(form, {"coach": "trainer", "rake": "workout.fee"}))
        self.assertFalse(read_words.uses({**form, "split": []}, {"coach": "trainer"}))


class TheOffer(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = _studio()
        catalogue = SimpleNamespace(entries=(SimpleNamespace(id="v", name="v", role="amount", names=()),), source_id="s",
                                    model_fingerprint="m", model=SimpleNamespace(tables=(), measures=(), dimensions=()))
        self.settings = {"release_records_max": 10, "missing_right_reason": False, "question_plan_reason_after": [],
                         "question_plan_no_split_after": [], "question_plan_nothing_after": []}

        def setting(section, key):
            return self.settings[key] if key in self.settings else get_engine_setting(section, key)

        engine = SimpleNamespace(
            _tls=SimpleNamespace(planner=None), catalogue_now=lambda: catalogue, _wall=lambda: _dt.datetime(2026, 1, 15),
            _service=SimpleNamespace(engine_setting=setting, load_prompt=lambda key: "Answer with a number."),
            _ask_back=SimpleNamespace(_access=lambda pid: 1, _members=lambda pid: ()),
            _gate=SimpleNamespace(check=lambda pid, paths: SimpleNamespace(allowed=True)),
            _hidden=lambda: (), _hidden_now_pass=lambda out: out, _worded=lambda out: out,
            _record=lambda *a, **k: None, _clean=lambda w: w,
            calculate=lambda form, pid: self.fail("a number was asked for"))
        self.way = plan_way.PlanWay(engine)
        for target, name, value in ((self.way, "_listing", lambda c, p: self.entries),
                                    (self.way, "_computes", lambda f, p: None),
                                    (self.way, "_everything", lambda c: self.entries),
                                    (plan_way.cg, "prepare", lambda *a, **k: SimpleNamespace(columns=()))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ask(self, question, replies):
        self.planner = self.way.engine._tls.planner = _planner(replies)
        return self.way.offer(question, "ann", "c", "MSG-SEM-31")

    def test_two_unknown_words_are_bound_and_said_before_the_click(self) -> None:
        out = self._ask("How much did each coach rake?", {"coach": "trainer", "rake": "fee of workout"})
        self.assertTrue(out.choices, out.message_id)
        sentence = self.way._pending["ann", "c"].shown[out.choices[0].value]
        self.assertEqual((sentence[0]["column"], sentence[0]["split"], sentence[0]["operation"]),
                         ("workout.fee", ["trainer.name"], "sum"))
        self.assertIn('"coach"', sentence[1])
        self.assertIn('"rake"', sentence[1])

    def test_a_condition_word_of_the_model_is_refused_with_the_word(self) -> None:
        out = self._ask("How many workouts were rowdy?", {"rowdy": "?"})
        self.assertEqual(out.message_id, "PLAN-SAY-NO-DEFINITION")
        self.assertIn("rowdy", out.message)
        self.assertFalse(out.choices)

    def test_a_word_that_stands_for_nothing_gives_no_button(self) -> None:
        out = self._ask("What is the humidity of each trainer?", {"humidity": ""})
        self.assertFalse(out.choices)

    def test_two_different_answers_are_two_buttons(self) -> None:
        out = self._ask("How many gurus are there?", {"gurus": ["trainer", "workout"]})
        self.assertEqual(len(out.choices), 3, out.choices)  # two readings and "None of these"

    def test_switched_off_the_model_is_not_asked_about_words(self) -> None:
        self.settings.update({"read_words": "off", "question_plan_thinking": "off"})
        planner = self.way.engine._tls.planner = SimpleNamespace(plan_form=lambda u, *a, **k: self.assertNotIn("Word:", u),
                                                                count_tokens=len)
        self.way.offer("How many gurus are there?", "ann", "c", "MSG-SEM-31")
        self.assertIsNotNone(planner)

    def test_a_typing_mistake_is_repaired_without_a_model_and_still_asked(self) -> None:
        out = self.way.offer("How many wrokouts are there?", "ann", "c", "MSG-SEM-31")
        self.assertTrue(out.choices, out.message_id)
        self.assertIn('"wrokouts"', self.way._pending["ann", "c"].shown[out.choices[0].value][1])


if __name__ == "__main__":
    unittest.main()
