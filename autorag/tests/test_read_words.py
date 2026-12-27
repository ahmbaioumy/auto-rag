"""The word step: unknown words of a question, on invented tables and sentences of our own."""
from __future__ import annotations

import datetime as _dt
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

from autorag.engine import plan_way
from autorag.engine import plan_list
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
        if "Word: " not in user:
            return None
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
    def test_bindings_can_join_unfamiliar_phrases_to_used_entries_and_tables(self) -> None:
        form = {"column": "workout.fee", "filters": [], "split": ["trainer.name"], "per": "none",
                "bindings": [{"words": "coach", "entry": "trainer"},
                             {"words": "rake in", "entry": "workout.fee"}]}
        bound = plan_list.bound("How much did each coach rake in?", form, _studio(), whole=True)
        self.assertIn(("coach", "trainer"), bound.ask)
        self.assertIn(("rake in", "workout.fee"), bound.ask)

    def test_rewrite_keeps_numbers_conditions_and_stored_values(self) -> None:
        original = "show fees not in Canada in 2017"
        self.assertIsNone(read_words.rewritten(original, "show total in Canada in 2017", ("not", "Canada")))
        self.assertIsNone(read_words.rewritten(original, "show total not in Canada in 2018", ("not", "Canada")))
        self.assertEqual(read_words.rewritten(original, "show total not in Canada in 2017", ("not", "Canada")),
                         "show total not in Canada in 2017")

    def test_rewrite_does_not_collapse_repeated_restrictions(self) -> None:
        self.assertFalse(read_words.kept("Canada or Canada", "Canada", ("Canada",)))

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


class OfferHarness(unittest.TestCase):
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
            _click_refuses=lambda button, pid: False, _ask_back=SimpleNamespace(_access=lambda pid: 1, _members=lambda pid: ()),
            _gate=SimpleNamespace(check=lambda pid, paths: SimpleNamespace(allowed=True)),
            _hidden=lambda: (), _hidden_now_pass=lambda out: out, _worded=lambda out: out,
            _record=lambda *a, **k: None, _clean=lambda w: w,
            calculate=lambda form, pid: self.fail("a number was asked for"))
        self.way = plan_way.PlanWay(engine)
        self.patches: dict = {}
        for target, name, value in ((self.way, "_listing", lambda c, p: self.entries),
                                    (self.way, "_computes", lambda f, p: None),
                                    (self.way, "_everything", lambda c: self.entries),
                                    (plan_way.cg, "prepare", lambda *a, **k: SimpleNamespace(columns=()))):
            patcher = mock.patch.object(target, name, value)
            self.patches[name] = patcher
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ask(self, question, replies):
        self.planner = self.way.engine._tls.planner = _planner(replies)
        return self.way.offer(question, "ann", "c", "MSG-SEM-31")


class TheOffer(OfferHarness):
    def test_whole_sentence_multiple_phrases_are_correlated_before_a_single_click_card(self) -> None:
        self.settings.update({"read_whole_sentence": "on", "one_reader": "ask", "second_reading": "always",
                              "whole_sentence_call_seconds": 12, "whole_sentence_deadline_seconds": 30,
                              "whole_sentence_rewrite_tokens": 128, "whole_sentence_direct_tokens": 256,
                              "whole_sentence_rewrite_chars": 300, "question_plan_list_tokens": 1800,
                              "question_plan_ai_tokens": 256, "question_plan_thinking": "automatic",
                              "question_plan_limits": get_engine_setting("answer", "question_plan_limits")})
        direct = {"operation": "sum", "column": "workout.fee", "filters": [], "split": ["trainer.name"],
                  "year": 0, "month": 0, "top": 0, "per": "none",
                  "bindings": [{"words": "coach", "entry": "trainer"},
                               {"words": "rake in", "entry": "workout.fee"}],
                  "words_not_understood": []}
        calls = []

        def plan_form(question, principal_id, **more):
            calls.append(more["schema"])
            return direct if "anyOf" in more["schema"] else {"question": "total fee by trainer name"}

        self.way.engine._tls.planner = SimpleNamespace(plan_form=plan_form, count_tokens=len)
        out = self.way.offer("How much did each coach rake in?", "ann", "c")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(out.choices), 2)  # one reading and "None of these"
        pending = self.way._pending[("ann", "c")].shown[out.choices[0].value]
        self.assertEqual((pending[0]["column"], pending[0]["split"]), ("workout.fee", ["trainer.name"]))
        self.assertIn("coach", pending[1])
        self.assertIn("rake in", pending[1])

    def test_a_table_without_the_right_is_in_no_prompt_and_in_no_log(self) -> None:
        whole = [*_studio(), _entry("bonus", "table", ["rows"], kind="table", name="hush bonus"),
                 _entry("bonus.sweetener", "amount", ["sum"], name="sweetener")]
        self.way.engine._gate = SimpleNamespace(
            check=lambda pid, paths: SimpleNamespace(allowed=not any("bonus" in p for p in paths)))

        def listing(catalogue, allowed):
            return [dict(e) for e in whole if allowed(e["table"], "" if e["kind"] == "table" else e["id"].split(".")[1])]

        sent = []
        planner = _planner({"coach": "trainer", "rake": "fee of workout"})
        ask = planner.plan_form
        planner.plan_form = lambda user, pid, **more: (sent.append(more["system_prompt"] + user), ask(user, pid, **more))[1]
        self.way.engine._tls.planner = planner
        self.patches["_listing"].stop()
        with mock.patch.object(plan_way.cg, "listing", listing), mock.patch.object(self.way, "_everything", lambda c: whole), \
                self.assertLogs("autorag.engine.plan_way", "WARNING") as logged:
            self.way.offer("How much did each coach rake?", "ann", "c", "MSG-SEM-31")
        self.assertTrue(sent)
        for text in (*sent, *logged.output):
            self.assertNotIn("sweetener", text)
            self.assertNotIn("hush", text)

    def test_a_condition_of_the_question_is_never_read_away(self) -> None:
        out = self._ask("How many late gurus are there?", {"gurus": "trainer", "late": "trainer"})
        self.assertFalse(out and out.choices)
        self.assertEqual([u for u in self.planner.asked if "Word:" in u], [])

    def test_a_negation_of_the_question_stays(self) -> None:
        out = self._ask("How many workouts are not by a guru?", {"guru": "trainer"})
        self.assertFalse(out and out.choices)

    def test_the_date_of_the_question_stays_in_the_plan(self) -> None:
        self.entries[4]["date"] = "workout.day"
        out = self._ask("How much did each coach rake in March 2025?",
                        {"coach": "trainer", "rake": "fee of workout"})
        self.assertTrue(out.choices, out.message_id)
        form = self.way._pending["ann", "c"].shown[out.choices[0].value][0]
        self.assertEqual((form["month"], form["year"]), (3, 2025))

    def test_a_word_bound_to_a_figure_that_waits_gets_no_other_figure(self) -> None:
        self.entries.append(_entry("workout.tip", "amount", [], parents=("trainer",)))
        self.entries[-1]["waiting"] = ["sum"]

        def prepare(catalogue, plan, **more):
            if "tip" in str(plan):
                raise plan_way.cg.Refused("CAT-REFUSE-OPERATION", reason=plan_way.cg.CONFIRM, operation="sum", name="tip")
            return SimpleNamespace(columns=())

        with mock.patch.object(plan_way.cg, "prepare", prepare):
            out = self._ask("How much gratuity did each coach get?", {"gratuity": "tip of workout", "coach": "trainer",
                                                                     "get": "tip of workout"})
        self.assertFalse(out and out.choices)

    def test_a_blocked_figure_said_by_name_is_not_read_by_the_model(self) -> None:
        self.entries.append(_entry("workout.tip", "amount", [], parents=("trainer",)))
        self.entries[-1]["waiting"] = ["sum"]
        out = self._ask("What is the total tip of each guru?", {"guru": "trainer"})
        self.assertEqual([u for u in self.planner.asked if "Word:" in u], [])
        self.assertFalse(out and out.choices)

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
        self.assertFalse(out and out.choices)

    def test_a_word_that_stands_for_nothing_gives_no_button(self) -> None:
        out = self._ask("What is the humidity of each trainer?", {"humidity": ""})
        self.assertFalse(out and out.choices)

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


class TheSettingsOfTheAnswersTopic(unittest.TestCase):
    def test_every_setting_of_the_word_step_is_in_the_settings_file_under_answers(self) -> None:
        path = Path(read_words.__file__).resolve().parent.parent / "ui" / "settings.proposal.yaml"
        shown = yaml.safe_load(path.read_text(encoding="utf-8"))["answer"]
        for key in ("read_words", "read_words_asks", "read_words_most", "read_words_seconds", "read_words_tokens",
                    "read_words_spelling_letters"):
            self.assertEqual(shown[key]["topic"], "Answers", key)
            self.assertEqual(shown[key]["default"], get_engine_setting("answer", key), key)
            self.assertTrue(shown[key]["name"])


if __name__ == "__main__":
    unittest.main()
