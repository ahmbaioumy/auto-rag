"""ai-wire W6: the AI loop connected to the app, driven by the scripted model of test_loop_control (control flow only, S8).
UNTESTED when written (25 Dec 2026): run on GitHub.

Every point of W1-W4: no model, switch off, AI leads through the engine's own exits and one record, a right taken away during
thinking, a hidden name in a thought, the model dies in the middle, an update during a question, two users at once, the thinking
settings read fresh, "Answer without AI", leaving the page, the loop's own question back with the ask-back buttons.
"""

from __future__ import annotations

import dataclasses
from html import escape
import datetime
import sqlite3
import threading
import time
import unittest
from pathlib import Path
from typing import Any

import yaml

from autorag.app_main import Answers
from autorag.engine import ai_path
from autorag.engine import ai_reasons
from autorag.engine import answer_engine as ae
from autorag.engine import answer_loop as al
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import ConfigService, get_message
from autorag.engine.stop_errors import ModelAdapterError
from autorag.tests import test_g4_engine as g4
from autorag.tests.test_loop_control import _THOUGHT_MARK, _TODAY, Scripted, World, step
from autorag.tests.test_loop_control import setUpModule, tearDownModule  # noqa: F401 - the same socket guard

_QUESTION = "How many answered contacts on 2026-12-01?"
_WAIT = float(ai_path.setting(ConfigService(), "wait_seconds"))


def _answering() -> list[Any]:
    return [step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}")]


class Models:
    """The model service seen by the runner: a tested adapter or none."""

    def __init__(self, ready: bool = True) -> None:
        self.adapter: Any = object() if ready else None

    def answering_adapter(self) -> Any:
        return self.adapter

    def get_adapter(self) -> Any:
        return self.adapter


class Service:
    """The real settings, plus a settings file path so that the admin's options file is read (as on the settings page)."""

    def __init__(self, folder: Path, **options: Any) -> None:
        self._real = ConfigService()
        self.user_config_path = folder / "settings.yaml"
        self.write(**options)

    def write(self, **options: Any) -> None:
        options = {"answers_questions": True, **options}
        side = self.user_config_path.with_name(self.user_config_path.name + str(ai_path.setting(self._real, "options_file_suffix")))
        side.write_text(yaml.safe_dump({f"ai.{k}": v for k, v in options.items()}), encoding="utf-8")

    def engine_setting(self, section: str, key: str) -> Any:
        return self._real.engine_setting(section, key)

    def settings_file(self) -> Path:
        return self.user_config_path


class Wire:
    def __init__(self, case: unittest.TestCase, *steps: Any, ready: bool = True, hidden: tuple[str, ...] = (),
                 **options: Any) -> None:
        import tempfile

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(folder.cleanup)
        self.world = World(case, hidden=hidden)
        self.models = Models(ready)
        self.service = Service(Path(folder.name), **{"answers_questions": True, **options})  # O5: Off by default
        self.scripts: list[Scripted] = []
        self.reasonings: list[str | None] = []
        self.engines: list[Any] = []
        self.tokens: list[Any] = []
        self.steps = list(steps)

        def model(proxy: Any, reasoning: str | None) -> Scripted:
            self.reasonings.append(reasoning)
            self.tokens.append(proxy._token)  # noqa: SLF001
            script = Scripted(*self.steps)
            self.scripts.append(script)
            return script

        def loop(engine: Any, script: Any, **more: Any) -> al.AnswerLoop:
            self.engines.append(engine)
            return al.AnswerLoop(engine, script, **more)

        self.runner = ai_path.AiRunner(self.models, self.service, loop_model_factory=model, loop_factory=loop)

    def ask(self, question: str = _QUESTION, principal: str = "ann", conversation: str = "c1", **more: Any) -> Any:
        return self.world.engine.answer(question, principal, conversation_id=conversation, ai=self.runner, **more)

    def kinds(self) -> list[str]:
        return [e["kind"] for e in self.world.events()]


def _note(why: str) -> str:
    return get_message(why)


class Switch(unittest.TestCase):
    """W1: the switch and the ready model decide; the calculated path never depends on the model."""

    def test_no_model_the_calculated_path_answers_and_says_why(self) -> None:
        wire = Wire(self, *_answering(), ready=False)
        out = wire.ask()
        self.assertEqual(wire.scripts, [])
        self.assertEqual(out.ai_steps, 0)
        self.assertIn(_note(ai_reasons.WHY_NO_MODEL), out.note_texts)

    def test_switch_off_no_model_call_and_no_line(self) -> None:
        wire = Wire(self, *_answering(), answers_questions=False)
        out = wire.ask()
        self.assertEqual(wire.scripts, [])
        self.assertFalse(any("AI" in note for note in out.note_texts))

    def test_ai_leads_through_the_engine_exits_with_one_record(self) -> None:
        wire = Wire(self, *_answering())
        out = wire.ask()
        self.assertIsNone(out.message_id)
        self.assertGreater(out.ai_steps, 0)
        self.assertIn("Answered contacts", out.text)
        self.assertIsNotNone(out.handoff)  # the release record of the app compares this identity
        self.assertIn(_THOUGHT_MARK, out.thoughts)
        self.assertEqual(wire.kinds().count("answer_released"), 1)
        events = [e for e in wire.world.events() if e["kind"] == "answer_released"]
        self.assertTrue(events[-1].get("ai_led"))
        self.assertNotIn(_THOUGHT_MARK, wire.world.raw_audit())
        self.assertEqual(wire.world.cache_puts, [])

    def test_a_loop_without_a_safe_answer_falls_back(self) -> None:
        wire = Wire(self, step("finish", text="The number is 999."), step("finish", text="Still 999."))
        out = wire.ask()
        self.assertEqual(out.ai_steps, 0)
        self.assertNotIn("999", out.text)
        self.assertIn(_note(ai_reasons.WHY_NO_SAFE), out.note_texts)


class Safety(unittest.TestCase):
    """W2/W3: rights, hidden names, model failure, update."""

    def test_right_taken_away_during_thinking_releases_no_ai_answer(self) -> None:
        wire = Wire(self)

        def revoke(_transcript: Any) -> dict[str, str]:
            wire.world.policy.change(rules=tuple(r for r in wire.world.policy.state.rules if r.role != "analyst"))
            return step("query", measure="ANSWERED", period="2026-12-01")

        wire.steps = [revoke, step("finish", text="{r1.1}")]
        out = wire.ask()
        self.assertEqual(out.ai_steps, 0)
        self.assertEqual(out.thoughts, "")
        self.assertNotIn("Answered contacts were", out.text)
        self.assertIsNotNone(out.message_id)  # the calculated path refuses as well: the right is gone

    def test_a_hidden_name_in_a_thought_drops_the_thoughts_with_one_sentence(self) -> None:
        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01", thought="look at Zebra"),
                    step("finish", text="{r1.1}", thought="done"), hidden=("Zebra",))
        out = wire.ask()
        self.assertGreater(out.ai_steps, 0)
        self.assertEqual(out.thoughts, "")
        self.assertEqual(out.thoughts_note, _note(ai_reasons.THOUGHTS_LEFT_OUT))
        self.assertNotIn("Zebra", wire.world.raw_audit())

    def test_the_model_dies_in_the_middle(self) -> None:
        wire = Wire(self)

        def die(_transcript: Any) -> dict[str, str]:
            wire.models.adapter = None
            raise ModelAdapterError("crashed")

        wire.steps = [step("query", measure="ANSWERED", period="2026-12-01"), die]
        out = wire.ask()
        self.assertEqual(out.ai_steps, 0)
        self.assertIn(_note(ai_reasons.WHY_FAILED), out.note_texts)
        self.assertEqual(wire.kinds().count("answer_released") + wire.kinds().count("answer_refused"), 1)

    def test_an_update_during_a_question_never_runs_a_loop_on_the_old_engine_later(self) -> None:
        wire = Wire(self, *_answering())
        answers = Answers(wire.world.engine, None, wire.world.gate, entrypoint=wire.world.entry, max_records=5)
        answers.attach_ai(wire.runner)
        second = World(self)

        def swap(_transcript: Any) -> dict[str, str]:
            answers.replace_engine(second.engine, second.entry)
            return step("query", measure="ANSWERED", period="2026-12-01")

        wire.steps = [swap, step("finish", text="{r1.1}")]
        answers.ask("ann", "c1", _QUESTION)
        wire.steps = _answering()
        answers.ask("ann", "c1", _QUESTION)
        self.assertIs(wire.engines[0], wire.world.engine)
        self.assertIs(wire.engines[-1], second.engine)

    def test_a_stored_ai_answer_is_dropped_when_the_rights_change(self) -> None:
        wire = Wire(self, *_answering())

        class Entry:  # the loop world's G5 double lacks what the app's release record reads (unknown = never equal = always
            # dropped, even before a change); here computed fresh from the double, as the real entrypoint does
            def __init__(self, inner: Any) -> None:
                self.inner, self.store = inner, inner.store

            def __getattr__(self, name: str) -> Any:
                return getattr(self.inner, name)

            def current_hidden_names(self) -> tuple[str, ...]:
                return ()

            def hidden_names_key(self, names: Any) -> str:
                return "|".join(sorted(names))

            def release_identity(self, handoff: Any) -> Any:
                return self.inner.prepare(handoff.question, handoff.principal_id).cache_identity

        answers = Answers(wire.world.engine, None, wire.world.gate, entrypoint=Entry(wire.world.entry), max_records=5)
        answers.attach_ai(wire.runner)
        out = answers.ask("ann", "c1", _QUESTION)
        self.assertGreater(out.ai_steps, 0)
        self.assertTrue(answers.can_release("ann", out))
        denied = pg.Rule("analyst", "src/obs/answered", pg.Effect.DENY)
        wire.world.policy.change(rules=(*wire.world.policy.state.rules, denied), acl_epoch=wire.world.policy.state.acl_epoch + 1)
        self.assertFalse(answers.can_release("ann", out))
        self.assertFalse(answers.can_release("eve", out))  # never another user's page


class Thinking(unittest.TestCase):
    """W3: read fresh at every question; a user's own level only when allowed, never above the highest."""

    def test_settings_are_read_fresh_for_each_question(self) -> None:
        wire = Wire(self, *_answering(), thinking="fast")
        wire.ask()
        wire.service.write(thinking="deep")
        wire.steps = _answering()
        wire.ask()
        self.assertEqual(wire.reasonings, [al.REASONING_LOW, al.REASONING_HIGH])

    def test_a_user_choice_counts_only_when_allowed_and_never_above_the_highest(self) -> None:
        wire = Wire(self, *_answering(), thinking="automatic")
        wire.ask(thinking="deep")
        wire.service.write(thinking="automatic", users_may_change=True, highest_level="automatic")
        wire.steps = _answering()
        wire.ask(thinking="deep")
        wire.service.write(thinking="automatic", users_may_change=True, highest_level="deep")
        wire.steps = _answering()
        wire.ask(thinking="fast")
        self.assertEqual(wire.reasonings, [None, None, al.REASONING_LOW])

    def test_no_level_and_no_offered_value_switches_thinking_off(self) -> None:
        spec = ai_path._proposal()["ai"]
        for level in al.LEVELS:
            entry = spec[f"effort_{level}"]
            for value in entry["range"]:
                sent = None if value == "model_default" else value
                self.assertNotEqual(sent, al.REASONING_OFF, (level, value))
                self.assertNotIn(False, (al._TEMPLATE_ARGS.get(sent or "") or {}).values(), (level, value))
            self.assertIn(entry["default"], entry["range"])
        for level in al.LEVELS:
            wire = Wire(self, *_answering(), thinking=level)
            wire.ask()
            self.assertNotIn(al.REASONING_OFF, wire.reasonings, level)

    def test_thoughts_hidden_by_the_admin(self) -> None:
        wire = Wire(self, *_answering(), show_thoughts=False)
        out = wire.ask()
        self.assertEqual(out.thoughts, "")
        self.assertEqual(out.thoughts_note, "")


class Waiting(unittest.TestCase):
    """W4: one question at a time, in order, with a limit; stop by "Answer without AI", leaving the page, sign-out."""

    def _blocking(self, wire: Wire, started: threading.Event, go: threading.Event) -> None:
        def hold(_transcript: Any) -> dict[str, str]:
            started.set()
            go.wait(_WAIT)
            return step("query", measure="ANSWERED", period="2026-12-01")

        wire.steps = [hold, step("finish", text="{r1.1}")]

    def test_two_users_at_once_the_second_waits_its_turn(self) -> None:
        wire = Wire(self)
        started, go = threading.Event(), threading.Event()
        self._blocking(wire, started, go)
        results: dict[str, Any] = {}
        first = threading.Thread(target=lambda: results.__setitem__("ann", wire.ask()))
        first.start()
        self.assertTrue(started.wait(_WAIT))
        wire.steps = _answering()
        second = threading.Thread(target=lambda: results.__setitem__("eve", wire.ask(principal="eve", conversation="c2")))
        second.start()
        time.sleep(_WAIT / 100)
        self.assertEqual(len(wire.scripts), 1)  # the second question has not reached the model yet
        go.set()
        first.join(_WAIT)
        second.join(_WAIT)
        self.assertGreater(results["ann"].ai_steps, 0)
        self.assertEqual(len(wire.scripts), 2)
        self.assertNotIn(_THOUGHT_MARK, results["eve"].thoughts if results["eve"].ai_steps == 0 else "")

    def test_more_waiting_than_the_limit_is_answered_without_ai(self) -> None:
        wire = Wire(self, waiting_limit=0)
        started, go = threading.Event(), threading.Event()
        self._blocking(wire, started, go)
        first = threading.Thread(target=wire.ask)
        first.start()
        self.assertTrue(started.wait(_WAIT))
        out = wire.ask(principal="eve", conversation="c2")
        go.set()
        first.join(_WAIT)
        self.assertEqual(out.ai_steps, 0)
        self.assertIn(_note(ai_reasons.WHY_BUSY), out.note_texts)

    def test_answer_without_ai_gives_the_calculated_answer_to_the_same_question(self) -> None:
        wire = Wire(self)
        started, go = threading.Event(), threading.Event()
        self._blocking(wire, started, go)
        results: list[Any] = []
        worker = threading.Thread(target=lambda: results.append(wire.ask()))
        worker.start()
        self.assertTrue(started.wait(_WAIT))
        self.assertEqual(wire.runner.cancel("ann", ai_reasons.WHY_WITHOUT), 1)
        go.set()
        worker.join(_WAIT)
        self.assertEqual(results[0].ai_steps, 0)
        self.assertIn(_note(ai_reasons.WHY_WITHOUT), results[0].note_texts)
        self.assertTrue(wire.tokens[0].is_cancelled())

    def test_leaving_the_page_shows_and_keeps_nothing(self) -> None:
        wire = Wire(self)
        started, go = threading.Event(), threading.Event()
        self._blocking(wire, started, go)
        errors: list[BaseException] = []

        def run() -> None:
            try:
                wire.ask()
            except BaseException as error:  # noqa: BLE001 - recorded for the assertion
                errors.append(error)

        worker = threading.Thread(target=run)
        worker.start()
        self.assertTrue(started.wait(_WAIT))
        wire.runner.cancel("ann")
        go.set()
        worker.join(_WAIT)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ai_path.AiStopped)
        self.assertNotIn("answer_released", wire.kinds())

    def test_another_users_cancel_does_not_stop_mine(self) -> None:
        wire = Wire(self, *_answering())
        self.assertEqual(wire.runner.cancel("eve"), 0)
        self.assertGreater(wire.ask().ai_steps, 0)


class AskBack(unittest.TestCase):
    """W2: the loop's own question back uses the ask-back buttons; ask back never asks as well."""

    def test_the_loop_asks_with_buttons_and_the_choice_continues_the_question(self) -> None:
        wire = Wire(self, step("ask", about="measure"))
        asked = wire.ask("How did we do?")
        self.assertGreater(asked.ai_steps, 0)
        values = [choice.value for choice in asked.choices]
        self.assertIn("Answered contacts", values)
        self.assertEqual(len(asked.choices), len(set(values)))
        wire.steps = [step("query", measure="ANSWERED", period="yesterday"), step("finish", text="{r1.1}")]
        answered = wire.ask("Answered contacts")
        self.assertEqual(wire.scripts[-1].transcripts[0][0]["question"], "How did we do?")
        self.assertTrue(any("clarification" in item for item in wire.scripts[-1].transcripts[0]))
        self.assertGreater(answered.ai_steps, 0)


class WithoutModelNothingChanges(unittest.TestCase):
    """onecore O4/O5: without a model (or with the switch Off, the default) every reply is the calculated path's own: same text,
    same buttons of ask back, same corrections. The "AI not used" line comes only AFTER ask back has decided (red before: the note
    was added inside the run, so ask back saw a note and gave no buttons and no typing correction)."""

    _QUESTIONS = ("How many answerd contacts on 2026-12-01?", "How many answered contacts on 2026-12-01?", "How did we do?",
                  "How many contacts?", "QA score for East on 2026-12-02")

    def test_the_switch_is_off_by_default(self) -> None:
        self.assertFalse(ai_path.AiRunner(Models(), ConfigService()).enabled())

    def test_no_model_gives_the_same_replies_as_no_ai_at_all(self) -> None:
        for number, question in enumerate(self._QUESTIONS):
            with self.subTest(question=question):
                plain = World(self)
                wire = Wire(self, ready=False)
                before = plain.engine.answer(question, "ann", conversation_id=f"p{number}")
                after = wire.ask(question, conversation=f"w{number}")
                ai_line = _note(ai_reasons.WHY_NO_MODEL)
                self.assertEqual((after.message_id, after.text, after.message, after.choices),
                                 (before.message_id, before.text, before.message, before.choices))
                self.assertEqual(tuple(n for n in after.note_texts if n != ai_line), before.note_texts)
                if after.choices:
                    self.assertNotIn(ai_line, after.note_texts)  # a question back is not a calculated answer

    def test_switch_off_gives_exactly_the_calculated_reply(self) -> None:
        for number, question in enumerate(self._QUESTIONS):
            with self.subTest(question=question):
                plain = World(self)
                wire = Wire(self, *_answering(), answers_questions=False)
                before = plain.engine.answer(question, "ann", conversation_id=f"p{number}")
                after = wire.ask(question, conversation=f"w{number}")
                self.assertEqual((after.message_id, after.text, after.choices, after.note_texts),
                                 (before.message_id, before.text, before.choices, before.note_texts))
                self.assertEqual(wire.scripts, [])


class Page(unittest.TestCase):
    """W3 on the page: steps, then the raw thoughts in a CLOSED fold-out marked "not checked", or the one sentence."""

    def test_thoughts_are_folded_closed_and_marked_not_checked(self) -> None:
        from autorag.ui import server

        svc = ConfigService()
        kept = server._released_answer({"text": "x", "thoughts": "<b>raw</b>", "ai_steps": 2}, svc)  # noqa: SLF001
        self.assertEqual(kept["thoughts"], "<b>raw</b>")
        html = server._thoughts_html(kept, svc)  # noqa: SLF001
        self.assertIn('<details class="ai-thoughts"><summary>', html)
        self.assertNotIn("<details open", html)
        self.assertIn(escape(get_message(ai_reasons.THOUGHTS_NOT_CHECKED)), html)  # the apostrophe is escaped on the page
        self.assertIn("&lt;b&gt;raw&lt;/b&gt;", html)
        left = server._thoughts_html({"thoughts": "", "thoughts_note": "left out", "ai_steps": 1}, svc)  # noqa: SLF001
        self.assertIn("left out", left)
        self.assertNotIn("<details", left)
        self.assertEqual(server._thoughts_html({"text": "calculated"}, svc), "")  # noqa: SLF001


class CalculatedGuards(unittest.TestCase):
    """A guard of the calculated path holds for the AI path too: where the calculated path keeps a number back or counts fewer
    rows, the AI must not show what the calculated path would not."""

    def _wire(self, *steps: Any, rows: tuple[tuple[Any, ...], ...] = (), formula: str = "") -> Wire:
        wire = Wire(self, *steps)
        if rows:
            path = wire.world.store_root_db
            conn = sqlite3.connect(path)
            conn.executemany("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?)", rows)
            conn.commit()
            conn.close()
        if formula:
            catalogue = wire.world.engine._catalogue  # noqa: SLF001
            first = dataclasses.replace(catalogue.metrics[0], formula=formula)
            wire.world.engine._catalogue = dataclasses.replace(catalogue, metrics=(first, *catalogue.metrics[1:]))  # noqa: SLF001
        return wire

    def test_rows_after_today_are_never_counted_by_the_ai(self) -> None:
        later = _TODAY + datetime.timedelta(days=2)
        self.assertEqual(later.month, _TODAY.month, "the later row must lie in today's month")
        month = _TODAY.isoformat()[:7]
        wire = self._wire(step("query", measure="ANSWERED", period=month), step("finish", text="{r1.1}"),
                          rows=(("R7", _TODAY.replace(day=1).isoformat(), "East", 5, 0, 0),
                                ("R8", later.isoformat(), "East", 1000, 0, 0)))
        question = f"How many answered contacts in {month}?"
        calculated = wire.ask(question, without_ai=True)
        led = wire.ask(question)
        self.assertIn("36 contacts", calculated.text)
        self.assertIn("36 contacts", led.text, (calculated.answer_notes, led.scope, led.message_id, led.ai_steps))
        self.assertIn("December 2026", led.text)
        self.assertNotIn("1005", led.text.replace(",", ""), (calculated.text, led.text))
        self.assertNotIn("1000", led.text.replace(",", ""), (calculated.text, led.text))

    def test_an_average_of_stored_averages_is_never_shown_by_the_ai(self) -> None:
        wire = self._wire(step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"),
                          formula="AVG(answered)")
        catalogue = wire.world.engine._catalogue  # noqa: SLF001
        model = dataclasses.replace(catalogue.model, measures=tuple(
            dataclasses.replace(m, additivity="non_additive") if m.id == "answered" else m for m in catalogue.model.measures))
        wire.world.engine._catalogue = dataclasses.replace(catalogue, model=model)  # noqa: SLF001
        question = "How many answered contacts on 2026-12-01?"
        calculated = wire.ask(question, without_ai=True)
        led = wire.ask(question)
        self.assertIsNotNone(calculated.message_id, calculated.text)
        self.assertNotIn("7", led.text.replace("2026", ""), (calculated.message_id, led.text, led.message_id))

    def test_a_filled_in_value_for_empty_data_is_never_shown_by_the_ai(self) -> None:
        wire = self._wire(step("query", measure="ANSWERED", period="2026-11-01"), step("finish", text="{r1.1}"),
                          formula="COALESCE(SUM(answered), 0)")
        question = "How many answered contacts on 2026-11-01?"
        calculated = wire.ask(question, without_ai=True)
        led = wire.ask(question)
        self.assertIsNotNone(calculated.message_id, calculated.text)
        self.assertNotIn(": 0 ", led.text, (calculated.message_id, led.text))


class CoreParity(unittest.TestCase):
    """onecore O1: for each guard of the calculated path, the same data through a loop tool gives the same result as the calculated
    path (scripted model chooses the plan; the figures come from the one core). Red before: the loop read and calculated itself."""

    def _both(self, question: str, *steps: Any, **world: Any) -> tuple[Any, Any, Wire]:
        wire = Wire(self, *steps, **world)
        calculated = wire.ask(question, conversation="calc", without_ai=True)
        led = wire.ask(question, conversation="ai")
        return calculated, led, wire

    def test_empty_versus_zero_a_day_without_rows_is_no_data_never_zero(self) -> None:
        calculated, led, _ = self._both("How many answered contacts on 2026-11-01?",
                                        step("query", measure="ANSWERED", period="2026-11-01"), step("finish", text="{r1.1}"))
        self.assertIsNotNone(calculated.message_id)
        self.assertNotIn(" 0", " " + led.text.replace("2026", ""))

    def test_the_latest_rule_reads_the_original_question_and_its_day_notice_stands_at_the_ai_number(self) -> None:
        question = "What is the latest answered contacts?"
        calculated, led, _ = self._both(question, step("query", measure="ANSWERED", period="2026-12-01"),
                                        lambda transcript: step("finish", blocks=[{"type": "figure", "ref": "r1.1"}]))
        if calculated.message_id is None:
            self.assertEqual(led.day_notice, calculated.day_notice)  # MSG-SEM-62: the data end before today
            self.assertTrue(led.day_notice)
        else:
            self.assertEqual(led.ai_steps, 0)  # the core refused the same way: no AI number

    def test_or_in_the_original_question_is_refused_even_when_the_model_leaves_it_out(self) -> None:
        question = "How many answered contacts for East or West on 2026-12-01?"
        calculated, led, wire = self._both(question,
                                           step("query", measure="ANSWERED", period="2026-12-01",
                                                filters=[{"dimension": "site", "member": "East"}]),
                                           step("finish", text="{r1.1}"))
        self.assertIsNotNone(calculated.message_id)
        self.assertEqual(led.ai_steps, 0)
        self.assertNotIn("10", led.text.replace("2026", ""))

    def test_a_named_member_left_out_of_the_plan_is_corrected_never_answered_for_all(self) -> None:
        question = "How many answered contacts for East on 2026-12-01?"
        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01"),
                    step("query", measure="ANSWERED", period="2026-12-01", filters=[{"dimension": "site", "member": "East"}]),
                    lambda transcript: step("finish", blocks=[{"type": "figure", "ref": "r2.1"}]))
        led = wire.ask(question)
        errors = [item.get("error", "") for item in wire.scripts[0].transcripts[1]]
        self.assertTrue(any(get_message("MSG-SEM-96", member="East") in error for error in errors), errors)
        self.assertGreater(led.ai_steps, 0)
        self.assertIn("10", led.text)
        self.assertNotIn("14", led.text)  # East and West together

    def test_several_members_of_one_group_are_refused_with_the_reason_never_added_outside_the_core(self) -> None:
        """O2: not added up yet - the core refuses with its reason (MSG-SEM-97); the loop has no own sum to fall back on."""
        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01",
                               filters=[{"dimension": "site", "member": "East"}, {"dimension": "site", "member": "West"}]),
                    step("finish", text="{r1.1}"))
        led = wire.ask("How many answered contacts for East and West on 2026-12-01?")
        errors = [item.get("error", "") for item in wire.scripts[0].transcripts[1]]
        self.assertTrue(any("MSG-SEM-97" in error or get_message("MSG-SEM-97") in error for error in errors), errors)
        self.assertNotIn("14", led.text)

    def test_partial_data_notes_of_the_core_stand_at_the_ai_answer(self) -> None:
        month = _TODAY.isoformat()[:7]
        calculated, led, _ = self._both(f"How many answered contacts in {month}?",
                                        step("query", measure="ANSWERED", period=month), step("finish", text="{r1.1}"))
        if led.ai_steps:  # every note of the figure itself (not the line "answered without AI" of the comparison)
            own = {note.message_id for note in calculated.answer_notes if note.kind != "ai_without"}
            self.assertLessEqual(own, {note.message_id for note in led.answer_notes}, led.note_texts)
        if calculated.message_id is None and led.ai_steps:
            self.assertEqual(led.text.count(calculated.text.split(":")[-1].strip()), 1)

    def test_a_row_rule_that_lets_no_row_through_gives_no_ai_number(self) -> None:
        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"))
        wire.world.policy.change(row_rules=(pg.RowRule("analyst", "src/obs", pg.Effect.DENY),))
        question = "How many answered contacts on 2026-12-01?"
        calculated = wire.ask(question, conversation="calc", without_ai=True)
        led = wire.ask(question, conversation="ai")
        self.assertIsNotNone(calculated.message_id)
        self.assertNotIn("14", led.text)

    def test_a_stale_source_gives_no_ai_number(self) -> None:
        from autorag.engine import refresh_contract as rc

        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"))
        wire.world.entry.decision = rc.FreshnessDecision.REFUSE
        question = "How many answered contacts on 2026-12-01?"
        calculated = wire.ask(question, conversation="calc", without_ai=True)
        led = wire.ask(question, conversation="ai")
        self.assertIsNotNone(calculated.message_id)
        self.assertEqual(led.ai_steps, 0)
        self.assertNotIn("14", led.text)

    def test_the_same_figure_on_both_paths(self) -> None:
        calculated, led, _ = self._both("How many answered contacts on 2026-12-01?",
                                        step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"))
        self.assertIsNone(calculated.message_id)
        self.assertGreater(led.ai_steps, 0)
        self.assertIn("14", calculated.text)
        self.assertIn("14", led.text)


class CoreParityMore(unittest.TestCase):
    """onecore-ci: exclusion words and a period of two parts in the ORIGINAL question, "this month" with a later row, and the stock
    guards, each through a loop tool. The scripted model does what a model would do: it leaves the word out, and when it is told
    that a named member is missing it adds it as a filter."""

    def _same(self, wire: Wire, question: str) -> None:
        calculated = wire.ask(question, conversation="calc", without_ai=True)
        led = wire.ask(question, conversation="ai")
        self.assertIsNotNone(calculated.message_id, calculated.text)
        self.assertEqual((led.text, led.ai_steps), (calculated.text, 0), (calculated.message_id, led.message_id, led.scope))

    def _left_out(self, question: str) -> None:
        self._same(Wire(self, step("query", measure="ANSWERED", period="2026-12-01"),
                        step("query", measure="ANSWERED", period="2026-12-01", filters=[{"dimension": "site", "member": "East"}]),
                        lambda transcript: step("finish", blocks=[{"type": "figure", "ref": "r2.1"}]),
                        lambda transcript: step("finish", blocks=[{"type": "figure", "ref": "r1.1"}])), question)

    def test_excluding_a_member_is_never_answered_with_or_without_that_member(self) -> None:
        self._left_out("How many answered contacts excluding East on 2026-12-01?")

    def test_without_a_member_is_never_answered_with_or_without_that_member(self) -> None:
        self._left_out("How many answered contacts without East on 2026-12-01?")

    def test_excluding_a_word_no_name_carries_is_never_answered_for_all(self) -> None:
        self._same(Wire(self, step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"),
                        step("finish", text="{r1.1}")), "How many answered contacts excluding damaged on 2026-12-01?")

    def test_every_other_wording_that_leaves_something_out_gives_no_ai_number(self) -> None:
        wire = Wire(self, *(step("query", measure="ANSWERED", period="2026-12-01", filters=[{"dimension": "site", "member": "East"}]),
                            step("finish", text="{r1.1}"), step("finish", text="{r1.1}")) * 20)
        for number, wording in enumerate(("except East", "but not East", "other than East", "apart from East", "not in East",
                                          "all but East", "but not in East", "for non-East", "Except East",
                                          "exclude East", "outside East", "besides East", "rather than East", "instead of East",
                                          "leaving out East", "ignoring East")):
            with self.subTest(wording=wording):
                led = wire.ask(f"How many answered contacts {wording} on 2026-12-01?", conversation=f"c{number}")
                self.assertEqual(led.ai_steps, 0, (led.text, led.message_id, led.scope))
                self.assertNotIn("10", led.text.replace("2026", ""), (led.text, led.message_id))

    def test_a_name_that_carries_such_a_word_stays_allowed(self) -> None:
        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"))
        catalogue = wire.world.engine._catalogue  # noqa: SLF001
        wire.world.engine._catalogue = dataclasses.replace(  # noqa: SLF001
            catalogue, members=(*catalogue.members, ("site", "Not Assigned")),
            metrics=tuple(dataclasses.replace(m, aliases=(*m.aliases, "contacts answered without callback"))
                          if m.metric_id == "ANSWERED" else m for m in catalogue.metrics))
        call = ae._Call(loop=True)  # noqa: SLF001
        call.members = tuple(wire.world.engine._catalogue.members)  # noqa: SLF001
        refuse = wire.world.engine._refuse_left_out_wording  # noqa: SLF001
        refuse("metric", "contacts answered without callback for Not Assigned", call)
        with self.assertRaises(ae._Stop):  # noqa: SLF001
            refuse("metric", "contacts answered without callback excluding Not Assigned", call)

    def test_a_period_of_two_parts_is_never_answered_with_one_part_alone(self) -> None:
        wire = Wire(self, step("query", measure="ANSWERED", period="2026-12-01"), step("finish", text="{r1.1}"),
                    step("finish", text="{r1.1}"))
        question = "How many answered contacts on 2026-12-01 and on 2026-12-02?"
        calculated = wire.ask(question, conversation="calc", without_ai=True)
        led = wire.ask(question, conversation="ai")
        if led.ai_steps:  # released by the AI path: the part that is not answered is named
            self.assertIn("2 December 2026", led.text, (calculated.text, led.text, led.scope))
        else:
            self.assertEqual(led.text, calculated.text)

    def test_too_many_rows_with_an_empty_input_give_no_ai_ratio(self) -> None:
        wire = Wire(self, step("query", measure="QA", period="2026-12-01"), step("finish", text="{r1.1}"),
                    step("finish", text="{r1.1}"))
        conn = sqlite3.connect(wire.world.store_root_db)
        conn.execute("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?)", ("R9", "2026-12-01", "East", 1, None, 40))
        conn.commit()
        conn.close()
        question = "What is the QA score on 2026-12-01?"
        calculated = wire.ask(question, conversation="calc", without_ai=True)
        led = wire.ask(question, conversation="ai")
        self.assertIsNotNone(calculated.message_id, calculated.text)
        self.assertNotIn("%", led.text, (calculated.message_id, led.text, led.message_id))

    def test_this_month_never_counts_a_date_after_today(self) -> None:
        later = _TODAY + datetime.timedelta(days=2)
        wire = Wire(self, step("query", measure="ANSWERED", period="this month"), step("finish", text="{r1.1}"))
        conn = sqlite3.connect(wire.world.store_root_db)
        conn.execute("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?)", ("R8", later.isoformat(), "East", 1000, 0, 0))
        conn.commit()
        conn.close()
        led = wire.ask("How many answered contacts this month?")
        self.assertNotIn("10", led.text.replace(",", "").replace("2026", ""), (led.text, led.scope, led.message_id))
        self.assertIn("31", led.text, (led.text, led.scope, led.message_id))


class SaidWhichPath(unittest.TestCase):
    """PM 25 Dec: "How I got this" says with which model or without AI; the status page says the true state of the model."""

    def test_how_i_got_this_names_the_model_or_says_without_ai(self) -> None:
        from autorag.ui import server

        config = ConfigService()
        stored = lambda answer: server._released_answer(answer, config)  # noqa: E731, SLF001 - what a reload renders
        led = stored({"text": "1", "ai_steps": 2, "ai_model": "small-model"})
        for answer, sentence in ((led, "Answered with AI: small-model"), (stored({"text": "1"}), "Answered without AI")):
            self.assertIn(sentence, server._answer_html("q", answer, config))  # noqa: SLF001

    def test_the_status_page_says_the_true_model_state(self) -> None:
        from autorag import app_main
        from autorag.ui import server

        config = ConfigService()
        text = lambda key, **values: server._text(config, key, **values)  # noqa: E731, SLF001
        for state, switched_on, words in (("", True, "No AI model chosen"), ("not_chosen", True, "No AI model chosen"),
                                          ("starting", True, "starting"), ("failed", True, "failed"),
                                          ("ready", True, "ready: small-model"), ("ready", False, "switched off")):
            shown = app_main.AppStatus(None, None, text, lambda: (state, "small-model", switched_on))._model_text()  # noqa: SLF001
            self.assertIn(words, shown, (state, switched_on))


class CoreStockParity(unittest.TestCase):
    """onecore-ci: stock coverage and stock by date through a loop tool, on the data of the calculated path's own tests."""

    def _ask(self, balances: str, question: str, *steps: Any, by_date: bool = False) -> tuple[Any, Any]:
        import tempfile

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        world = g4.World(self, extra_sql=(*g4._BAL_SQL, f"INSERT INTO bal VALUES {balances}"), extra_tables=("bal",))
        g4._with_balances(world)
        if by_date:
            catalogue = world.engine._catalogue  # noqa: SLF001
            model = dataclasses.replace(catalogue.model, dimensions=(
                *catalogue.model.dimensions, mg.Dimension("snapshot", "bal", "day", column_type="date")))
            world.engine._catalogue = dataclasses.replace(catalogue, model=model)  # noqa: SLF001
        runner = ai_path.AiRunner(Models(), Service(Path(folder.name)), loop_model_factory=lambda adapter, level: Scripted(*steps))
        ask = lambda conversation, **more: world.engine.answer(  # noqa: E731
            question, "ann", conversation_id=conversation, ai=runner, **more)
        return ask("calc", without_ai=True), ask("ai")

    _MISSING = "('A', '2026-12-20', 100), ('B', '2026-12-21', 50), ('B', '2026-12-22', 55)"
    _FULL = "('A', '2026-12-20', 100), ('A', '2026-12-22', 90), ('B', '2026-12-22', 55)"

    def _steps(self) -> tuple[Any, ...]:
        return step("query", measure="BAL", period="2026-12"), step("finish", text="{r1.1}"), step("finish", text="{r1.1}")

    def test_a_stock_with_accounts_missing_gives_no_ai_number(self) -> None:
        calculated, led = self._ask(self._MISSING, "What is balance in December 2026?", *self._steps())
        self.assertIsNotNone(calculated.message_id, calculated.text)
        for number in ("55", "145", "155", "100"):
            self.assertNotIn(number, led.text, (calculated.message_id, led.message_id))

    def test_a_complete_stock_is_answered_by_the_ai_with_the_same_figure_and_day(self) -> None:
        calculated, led = self._ask(self._FULL, "What is balance in December 2026?", *self._steps())
        self.assertIsNone(calculated.message_id, calculated.answer_notes)
        self.assertGreater(led.ai_steps, 0, (led.text, led.message_id))
        self.assertIn("145", calculated.text)
        self.assertIn("145", led.text)
        own = {note.message_id for note in calculated.answer_notes if note.kind != "ai_without"}
        self.assertLessEqual(own, {note.message_id for note in led.answer_notes}, led.note_texts)

    def test_a_refused_split_by_a_date_column_is_said_in_the_answer(self) -> None:
        _calculated, led = self._ask(
            self._FULL, "Show balance by snapshot in December 2026",
            step("breakdown", measure="BAL", dimension="snapshot", period="2026-12"),
            step("query", measure="BAL", period="2026-12"), step("finish", text="{r2.1}"), by_date=True)
        self.assertGreater(led.ai_steps, 0, (led.text, led.message_id))
        self.assertIn(get_message("MSG-SEM-46"), led.note_texts, (led.text, led.note_texts))

    def test_a_stock_by_a_date_column_gives_no_figure_per_date(self) -> None:
        calculated, led = self._ask(
            "('A', '2026-12-21', 10), ('A', '2026-12-22', 20)", "Show balance by snapshot in December 2026",
            step("breakdown", measure="BAL", dimension="snapshot", period="2026-12"), step("finish", text="{r1.1}"),
            step("finish", text="{r1.1}"), by_date=True)
        self.assertIsNotNone(calculated.message_id, calculated.text)
        self.assertNotIn("10", led.text.replace("2026", ""), (led.text, led.message_id))  # 21 December's balance: never shown


if __name__ == "__main__":
    unittest.main()
