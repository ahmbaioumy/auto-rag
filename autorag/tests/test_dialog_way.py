"""dialog31/33: the dialogue way's own checks, on the invented bike shop with a scripted form in place of the model (the
measurement with the real model is scripts/dialog31/measure.py)."""
from __future__ import annotations

import ast
import string
import sys
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "dialog31"), str(ROOT / "scripts" / "catalog")]

import databases  # noqa: E402
import world as cat_world  # noqa: E402

from autorag.engine import metric_builder as mb  # noqa: E402
from autorag.engine import plan_list  # noqa: E402
from autorag.engine import plan_way  # noqa: E402
from autorag.engine import question_plan as qp  # noqa: E402
from autorag.engine.dialog_way import _Open, _Stop  # noqa: E402
from autorag.engine.egress_guard import EgressBlockedError  # noqa: E402
from autorag.engine.config import get_message  # noqa: E402


class Scripted:
    """Gives the forms of the test in order, as the model would."""

    def __init__(self) -> None:
        self.forms: list = []
        self.asked: list = []
        self.schemas: list = []
        self.system_prompts: list = []

    def enabled(self):
        return True

    def ready_adapter(self):
        return object()

    def count_tokens(self, text):
        return len(text) // 4

    def has_read(self, text):
        return True

    def model_state(self):
        return "ready", "stub-model"

    def plan_form(self, question, principal_id, **_more):
        self.asked.append(question)
        self.schemas.append(_more.get("schema"))
        self.system_prompts.append(_more.get("system_prompt", ""))
        form = self.forms.pop(0)
        if callable(form):
            form = form(_more.get("schema"))
        id_map = getattr(self, "id_map", {})
        if isinstance(form, dict) and id_map:
            def shorten(value):
                if isinstance(value, str):
                    return id_map.get(value, value)
                if isinstance(value, list):
                    return [shorten(item) for item in value]
                if isinstance(value, dict):
                    return {key: shorten(item) for key, item in value.items()}
                return value
            form = shorten(form)
        if isinstance(form, dict) and form.get("action") == "plan" and "read" not in form:
            plans = [item for item in (_more.get("schema") or {}).get("anyOf", ())
                     if item.get("properties", {}).get("action", {}).get("enum") == ["plan"]]
            branch = next((item for item in plans  # the branch of the form's own column, as the model's grammar would take
                           if form.get("column") in item["properties"]["column"].get("enum", ())),
                          plans[0] if plans else {})
            read_field = branch.get("properties", {}).get("read", {})
            unread = read_field.get("items", {}).get("properties", {}).get("word", {}).get("enum", ())
            used = [form.get("column"), form.get("operation"), form.get("per"), *form.get("split", ()),
                    *(value for item in form.get("filters", ()) for value in (item.get("column"), item.get("value")))]
            allowed = read_field.get("items", {}).get("properties", {}).get("as", {}).get("enum", ())
            target = next((identifier for identifier in used if identifier in allowed), "adds_nothing")
            if "read" in branch.get("properties", {}):
                form = {**form, "read": [{"word": word, "as": target} for word in unread]}
        return None if form is None else dict(form)


def plan(**more):
    return {"action": "plan", "operation": "rows", "column": "", "filters": [], "unresolved": [], **more}


def set_scripted_ids(ai, engine):
    entries = engine._plan_way._for_model(engine._plan_way._listing(  # noqa: SLF001
        engine.catalogue_now(), cat_world.USER))
    ai.id_map = {entry["id"]: str(index) for index, entry in enumerate(qp.listed(entries))}


class DialogWay(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.world, cls.auth = cat_world.start(databases.make("bikeshop", Path(folder.name)))
        cls.addClassCleanup(cls.world.close)
        cat_world.confirm(cls.world, everything=True)
        original = cls.world.svc.engine_setting
        cls.world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "dialog_way")
                                                             else "off" if (section, key) ==
                                                             ("answer", "dialog_friendly_replies")
                                                             else original(section, key))
        cls.engine = cls.world.engine(cls.auth)
        entries = cls.engine._plan_way._everything(cls.engine.catalogue_now())  # noqa: SLF001
        cls.engine._tls.catalogue = None  # noqa: SLF001
        cls.ids = {e["id"].casefold().split(".", 1)[-1]: e["id"] for e in entries}
        cls.every = [e["id"] for e in entries]
        cls.turn = 0

    def setUp(self) -> None:
        self.ai = Scripted()
        type(self).turn += 1
        self.conversation = f"c{self.turn}"

    def id(self, end=None):
        if end is None:
            return super().id()
        return next((i for i in self.every if i.casefold() in (end.lstrip("."), "main." + end.lstrip("."))), None) or self.fail(self.every)

    def say(self, text):
        set_scripted_ids(self.ai, self.engine)
        return self.engine.answer(text, cat_world.USER, conversation_id=self.conversation, ai=self.ai)

    def test_a_complete_code_reading_answers_without_a_card_or_model_call(self) -> None:
        out = self.say("How many orders are there?")
        with sqlite3.connect(self.world.db) as connection:
            expected = connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        self.assertIsNone(out.message_id, out.message)
        self.assertFalse(out.choices, out.message)
        self.assertIn(str(expected), out.text)
        self.assertFalse(self.ai.asked)

    def test_a_checked_code_card_wins_without_calling_the_model(self) -> None:
        for table in ("orders", "order_lines"):
            with self.subTest(table=table):
                out = self.say(f"How many {table.replace('_', ' ')} are there?")
                with sqlite3.connect(self.world.db) as connection:
                    expected = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self.assertIsNone(out.message_id, out.message)
                self.assertFalse(out.choices, out.message)
                self.assertIn(str(expected), out.text)
                self.assertFalse(self.ai.asked)

    def test_unproved_direct_refusals_remain_code_owned(self) -> None:
        for message_id in ("PLAN-SAY-NO-BOTTOM", "PLAN-SAY-NO-EXCLUDE", "PLAN-SAY-NO-PRICE",
                           "MSG-SEM-115"):
            self.assertIn(message_id, self.engine._dialog_way._set("dialog_code_final"))  # noqa: SLF001

    def test_raw_stop_text_is_never_formatted_again(self) -> None:
        dialog = self.engine._dialog_way  # noqa: SLF001
        stop = _Stop("PLAN-SAY-NOT-CONFIRMED", text="{word} is not confirmed yet.", word="Unlisted")
        events = []
        self.engine._tls.bench_trace = events  # noqa: SLF001
        try:
            with mock.patch.object(dialog, "_turn", side_effect=stop):  # noqa: SLF001
                out = dialog._turn_of(None, "How many shoppers are there?", cat_world.USER, self.conversation,
                                      self.ai, {"reads_first": "code"}, None, 0)  # noqa: SLF001
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertEqual("{word} is not confirmed yet.", out.message)
        self.assertEqual([{"stage": "post_check", "check": "PLAN-SAY-NOT-CONFIRMED"}], events)

    def test_slow_ai_keeps_a_certain_code_answer(self) -> None:
        profile = {"reads_first": "model", "turn_seconds": 30, "model_seconds": 25,
                   "out_tokens": 128, "calls": 1}
        self.ai.forms = [None]
        with mock.patch.object(self.engine._dialog_way, "profile", return_value=profile):  # noqa: SLF001
            out = self.say("How many orders are there?")
        self.assertIsNone(out.message_id, out.message)
        self.assertIn("120", out.text)

    def test_not_english_refusal_remains_code_owned(self) -> None:
        self.assertIn("MSG-SEM-05", self.engine._dialog_way._set("dialog_code_final"))  # noqa: SLF001

    def test_left_word_is_read_on_a_card_and_click_finishes_the_calculation(self) -> None:
        self.ai.forms = [plan(column=self.id(".customers"))]
        card = self.say("How many flarnets are there?")
        self.assertTrue(card.choices, card.message)
        self.assertIn("i read flarnets as customers", card.message.casefold())
        self.assertNotIn("none", card.message.casefold())
        self.assertNotIn("40", card.text + card.message)
        out = self.say(card.choices[0].value)
        self.assertIn("40", out.text, out.message)
        self.assertEqual(1, len(self.ai.asked))

    def test_a_complete_new_question_replaces_the_open_question(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]}]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", first.message_id, first.message)
        out = self.say("How many customers are there?")
        self.assertIsNone(out.message_id, out.message)
        self.assertFalse(out.choices, out.message)
        self.assertIn("40", out.text)

    def test_a_complete_new_request_without_a_question_mark_starts_fresh(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]}]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", first.message_id, first.message)
        out = self.say("Count orders")
        self.assertEqual("PLAN-SAY-WHICH", out.message_id, out.message)
        self.assertNotIn("120", out.text + out.message)
        self.assertIn("120", self.say(out.choices[0].value).text)
        self.assertEqual(1, len(self.ai.asked))

    def test_a_whole_sentence_question_gets_one_reading_card(self) -> None:
        self.ai.forms = [plan(column=self.id(".customers"))]
        card = self.say("How many glimlets are there?")
        self.assertTrue(card.choices, card.message)
        self.assertIn("i read glimlets as customers", card.message.casefold())
        self.assertNotIn("40", card.text + card.message)
        out = self.say(card.choices[0].value)
        self.assertIn("40", out.text, out.message)
        self.assertEqual(1, len(self.ai.asked))
        self.assertTrue(any(row["phrase"] == "glimlets" for row in self.engine._meanings.own(cat_world.USER)))  # noqa: SLF001

    def test_a_nonsense_reply_is_asked_again_then_refused_without_a_figure(self) -> None:
        form = plan(column=self.id(".customers"))
        self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]},
                         form, form, form]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", first.message_id, first.message)
        again = self.say("purple moon")
        self.assertEqual("DIALOG-SAY-OPTIONS", again.message_id, again.message)
        refused = self.say("purple moon")
        self.assertFalse(refused.choices, refused.message)
        self.assertNotIn("40", refused.text + (refused.message or ""))

    def test_a_question_back_names_only_unread_words(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "flimmies", "options": [self.id(".customers")]}]
        out = self.say("How many flimmies are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", out.message_id, out.message)
        self.assertNotIn("how", out.message.casefold())
        self.assertIn("flimmies", out.message.casefold())
        self.assertTrue(out.choices, out.message)
        self.assertIn("customers", out.choices[0].label.casefold())

    def test_a_suggested_meaning_card_click_calculates_without_a_second_model_call(self) -> None:
        self.ai.forms = [plan(column=self.id(".customers"))]
        card = self.say("How many shoppers are there?")
        self.assertTrue(card.choices, card.message)
        self.assertIn("i read shoppers as customers", card.message.casefold())
        self.assertNotIn("40", card.text + card.message)
        answer = self.say(card.choices[0].value)
        self.assertIn("40", answer.text, answer.message)
        self.assertFalse(answer.choices, answer.message)
        self.assertEqual(1, len(self.ai.asked))

    def test_an_unread_word_can_be_left_out_with_a_note_on_the_calculation_card(self) -> None:
        def omit(schema):
            words = schema["anyOf"][0]["properties"]["read"]["items"]["properties"]["word"]["enum"]
            return plan(column=self.id(".customers"), read=[{"word": word, "as": "adds_nothing"} for word in words])

        self.ai.forms = [omit]
        card = self.say("How many customers are there, zorpins?")
        self.assertTrue(card.choices, card.message)
        self.assertIn("zorpins", card.message.casefold())
        self.assertIn("not used", card.message.casefold())
        self.assertNotIn("40", card.text + card.message)
        answer = self.say(card.choices[0].value)
        self.assertIn("40", answer.text)
        self.assertEqual(1, len(self.ai.asked))

    def test_the_model_question_is_written_by_code(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "wompers", "options": [self.id(".customers")]}]
        # "how many" in the question: the form offers no sum over a money column
        out = self.say("How many wompers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", out.message_id, out.message)
        self.assertIn("wompers", out.message)
        self.assertIn("customers", out.message.casefold())
        self.assertNotIn("(hidden field)", out.message.casefold())
        self.conversation = "closed-name-option"
        self.ai.forms = [plan(column="customers.email")]
        closed = self.say("How many wompers are there?")
        self.assertFalse(closed.choices, closed.message)
        self.assertNotIn("email", (closed.message or closed.text).casefold())
        self.assertNotIn("(hidden field)", (closed.message or closed.text).casefold())

    def test_a_malformed_dialog_state_returns_a_plain_logged_refusal(self) -> None:
        form = plan(column=self.id(".customers"))
        for failure in (AttributeError("missing list"), TypeError("boolean list")):
            self.conversation = f"bad-state-{type(failure).__name__}"
            self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]}, form]
            first = self.say("How many shoppers are there?")
            self.assertEqual("DIALOG-SAY-OPTIONS", first.message_id, first.message)
            with self.assertLogs("autorag.dialog_way", level="WARNING"):
                with mock.patch.object(self.engine._dialog_way, "_turn", side_effect=failure):  # noqa: SLF001
                    refused = self.say("I mean customers")
            self.assertEqual("DIALOG-SAY-UNCLEAR", refused.message_id, refused.message)
            self.assertFalse(refused.choices, refused.message)
        self.conversation = "bool-open-turns"
        self.engine._dialog_way._open[(cat_world.USER, self.conversation)] = SimpleNamespace(turns=True)  # noqa: SLF001
        refused = self.engine._dialog_way.answer("continue", cat_world.USER, self.conversation, self.ai,  # noqa: SLF001
                                                  lambda: None)
        self.assertEqual("DIALOG-SAY-UNCLEAR", refused[0].message_id, refused[0].message)

    def test_faulty_outputs_are_all_stopped(self) -> None:
        orders, city = self.id(".customers"), self.id("customers.city")
        good = plan(column=orders)
        faults = {
            "cut off or late": None,
            "filters left out though a stored value is named": {k: v for k, v in good.items() if k != "filters"},
            "a field nobody offered": {**good, "sql": "select 1"},
            "wrong type": {**good, "year": "2024"},
            "unknown column": plan(column="nothing.here"),
            "closed column": plan(operation="count_different", column=orders + ".email"),
            "operation not allowed": plan(operation="sum", column=self.id("products.product_name")),
            "filter nobody said": plan(column=orders, filters=[{"column": city, "value": "Porto"}]),
            "year nobody said": plan(column=orders, year=2024),
            "month nobody said": plan(column=orders, month=3),
            "question back with a word nobody said": {"action": "ask_user", "words": "secret", "options": []},
            "a sum where records are counted": plan(operation="sum", column=self.id("order_lines.amount")),
            "no action": {"operation": "rows", "column": orders, "filters": [], "unresolved": []},
        }
        passed = []
        for name, form in faults.items():
            self.conversation = f"fault-{name}"
            self.ai.forms = [form]
            out = self.say("How many brellers have we got?" if name == "closed column" else
                           "How many brellers are there from Porto?" if name.startswith("filters left out") else
                           "How many brellers are there?")
            if out.choices or not out.message_id:
                passed.append(name)
        self.assertEqual([], passed)

    def test_full_cover_another_figure_or_level_is_no_card(self) -> None:
        amount = self.id("order_lines.amount")
        for question, operation, word in (("What did the average order bring in?", "average", "order"),
                                          ("What is the total shipping of all order lines?", "sum", "shipping")):
            self.conversation = question
            self.ai.forms = [plan(operation=operation, column=amount)] * 2
            out = self.say(question)
            self.assertNotIn(out.message_id, (None, "PLAN-SAY-WHICH"), out.message)
            self.assertTrue(any(said in out.message.casefold() for said in (word, "bring")), out.message)
        # a reply does not make the word go: the same card is still not the thing asked
        self.ai.forms = [plan(operation="sum", column=amount)] * 2
        again = self.say("the total shipping")
        if again.message_id == "PLAN-SAY-WHICH":  # a card may stand only where it says how the word was read, no number
            self.assertIn("i read shipping as", again.message.casefold())
            self.assertFalse(again.text, again.text)
        else:
            self.assertIsNotNone(again.message_id, again.text)

    def test_a_table_named_is_no_answer_to_a_word(self) -> None:
        amount, city = self.id("order_lines.amount"), self.id("customers.city")
        sentences = (("Total sales weight per city", "weight", "the sales weight of the order lines"),
                     ("Total revenue discount per city", "discount", "the revenue discount of all orders for each city"),
                     ("Total money minutes per city", "minutes", "money minutes of the order lines"),
                     ("Total payments in parcels per city", "parcels", "payments in parcels of the orders, for each city"))
        passed = []
        for question, word, reply in sentences:
            self.conversation = question
            self.ai.forms = [plan(operation="sum", column=amount, split=[city])] * 4
            first = self.say(question)
            self.assertIn(word, first.message.casefold())
            second = self.say(reply)
            if second.message_id in (None, "PLAN-SAY-WHICH"):  # buttons of a question back are no card
                passed.append(reply)
        self.assertEqual([], passed)

    def test_z_rights_changed_in_the_dialogue(self) -> None:
        form = plan(column=self.id(".orders"))
        self.ai.forms = [{"action": "ask_user", "words": "purchases", "options": [self.id(".orders")]}, form, form]
        self.assertEqual("DIALOG-SAY-OPTIONS", self.say("How many purchases are there?").message_id)
        card = self.say("orders")
        self.assertTrue(card.choices, card.message)
        self.auth.grant_resource("analyst", list(mb.table_paths((self.id(".orders"),), cat_world.trm.SRC)),
                                 deny_rule=True)
        self.ai.forms = [form]
        out = self.say(card.choices[0].value)
        self.assertNotIn("120", f"{out.text} {out.message}")


class AmbiguousDateDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.db = databases.make("payments", Path(folder.name))
        cls.world, cls.auth = cat_world.start(cls.db)
        cls.addClassCleanup(cls.world.close)
        cat_world.confirm(cls.world, everything=True)
        original = cls.world.svc.engine_setting
        cls.world.svc.engine_setting = lambda section, key: ("on" if section == "answer" and key in
                                                             {"dialog_way", "dialog_friendly_replies"}
                                                             else original(section, key))
        cls.engine = cls.world.engine(cls.auth)
        entries = cls.engine._plan_way._everything(cls.engine.catalogue_now())  # noqa: SLF001
        cls.amount = next(e["id"] for e in entries if e["role"] == "amount")
        cls.channel = next(e["id"] for e in entries if "channel" in e["id"].casefold())
        cls.table = next(e["id"] for e in entries if e["kind"] == "table")
        cls.every = [e["id"] for e in entries]
        cls.date_names = tuple(e["name"] for e in entries if e["role"] == "date")
        cls.engine._tls.catalogue = None  # noqa: SLF001
        cls.turn = 0
        cls.dialog_db = databases.make("bikeshop", Path(folder.name))
        cls.dialog_world, cls.dialog_auth = cat_world.start(cls.dialog_db)
        cls.addClassCleanup(cls.dialog_world.close)
        cat_world.confirm(cls.dialog_world, everything=True)
        original = cls.dialog_world.svc.engine_setting
        cls.dialog_world.svc.engine_setting = lambda section, key: ("on" if (section, key) in
                                                                    (("answer", "dialog_way"),
                                                                     ("answer", "dialog_friendly_replies"))
                                                                    else original(section, key))
        cls.dialog_engine = cls.dialog_world.engine(cls.dialog_auth)
        cls.dialog_entries = cls.dialog_engine._plan_way._everything(cls.dialog_engine.catalogue_now())  # noqa: SLF001
        cls.dialog_every = [entry["id"] for entry in cls.dialog_entries]

    def setUp(self) -> None:
        type(self).turn += 1
        self.conversation = f"date-{self.turn}"
        self.ai = Scripted()
        if self._testMethodName in {
                "test_a_second_word_for_a_named_table_is_never_read_as_that_table",
                "test_app_supplies_the_date_and_model_name", "test_braced_unread_word_returns_card_without_crash_trace",
                "test_capabilities_uses_three_questions_proved_by_the_visible_layer",
                "test_closed_person_fields_cannot_be_shown_grouped_or_filtered",
                "test_narrow_turn_failure_returns_plain_reply_and_trace",
                "test_near_name_value_is_corrected_before_model_and_named_on_card",
                "test_layer_prefix_does_not_change_with_question_shortlist",
                "test_model_form_uses_short_ids_and_omits_empty_lists",
                "test_question_back_reply_reads_one_unread_word_in_one_call",
                "test_stopped_model_call_propagates_without_crash_marker",
                "test_talk_can_show_a_shorter_proven_example_list",
                "test_unclassified_data_question_cannot_plan_a_closed_column",
                "test_unclassified_data_question_uses_one_model_call",
                "test_unread_mapping_must_cover_each_word_and_use_a_form_id",
                "test_unread_mapping_rejects_layer_id_outside_form_without_crashing",
                "test_unread_number_negation_and_comparison_cannot_be_dropped",
                "test_unread_word_is_read_in_the_same_call_and_click_uses_held_form"}:
            self.world, self.engine, self.every = type(self).dialog_world, type(self).dialog_engine, type(self).dialog_every
            self.auth = type(self).dialog_auth

    def say(self, text):
        set_scripted_ids(self.ai, self.engine)
        return self.engine.answer(text, cat_world.USER, conversation_id=self.conversation, ai=self.ai)

    def id(self, end=None):
        if end is None:
            return super().id()
        suffix = end.lstrip(".").casefold()
        return next((identifier for identifier in self.every
                     if identifier.casefold() in (suffix, "main." + suffix)), None) or self.fail(self.every)

    def test_talk_answer_uses_only_safe_text_and_has_no_sources(self) -> None:
        self.ai.forms = [{"action": "talk", "text": "Hello. I can help with a question."}]
        out = self.say("Hi")
        self.assertEqual("W2-CHAT-TALK", out.message_id)
        self.assertIn("Hello.", out.message)
        self.assertFalse(out.choices)
        self.assertFalse(out.source_lines)
        self.assertNotIn("payments", self.ai.asked[0].casefold())
        self.assertIn("Hi", self.ai.asked[0])

    def test_unsafe_talk_is_replaced_with_friendly_text(self) -> None:
        self.ai.forms = [{"action": "talk", "text": "There are 24 payments."}]
        out = self.say("Hi")
        self.assertEqual("W2-CHAT-TALK", out.message_id)
        self.assertNotIn("24", out.message + out.text)
        self.assertIn("I can help", out.message)

    def test_data_question_never_uses_the_talk_action(self) -> None:
        self.ai.forms = [plan(operation="sum", column=self.amount)]
        out = self.say("What is the total payment amount?")
        self.assertTrue(out.choices, out.message)
        self.assertNotIn("Hello", out.message or "")
        self.assertFalse(self.ai.asked)

    def test_unclassified_data_question_uses_one_model_call(self) -> None:
        self.ai.forms = [plan(column=self.id(".customers"))]
        with self.assertLogs("autorag.dialog_way", level="WARNING") as logged:
            out = self.say("Who shops here?")
        self.assertTrue(out.choices, out.message)
        self.assertNotIn("40", out.text + out.message)
        self.assertEqual(1, len(self.ai.asked))
        self.assertFalse(any("DIALOG unexpected" in item.getMessage() for item in logged.records))

    def test_uncovered_words_accepts_a_missing_plan(self) -> None:
        entries = self.engine._plan_way._everything(self.engine.catalogue_now())  # noqa: SLF001
        self.engine._tls.catalogue = None  # noqa: SLF001
        words = qp.words_of_the_app(self.engine._service)  # noqa: SLF001
        found = plan_way.uncovered_words("How many riders are there?", {}, entries, words)
        self.assertIn("riders", found)

    def test_question_back_reply_reads_one_unread_word_in_one_call(self) -> None:
        customer = self.id(".customers")
        self.ai.forms = [
            {"action": "ask_user", "words": "flimmies", "options": [customer]},
            lambda schema: plan(column=customer, read=[
                {"word": word, "as": customer}
                for word in next(item for item in schema["anyOf"]
                                 if item["properties"]["action"]["enum"] == ["plan"])
                ["properties"]["read"]["items"]["properties"]["word"]["enum"]]),
        ]
        with self.assertLogs("autorag.dialog_way", level="WARNING") as first_log:
            question = self.say("How many flimmies are there?")
        self.assertEqual(1, len(self.ai.asked))
        self.assertTrue(question.choices, question.message)
        self.assertFalse(any("DIALOG unexpected" in item.getMessage() for item in first_log.records))
        with self.assertLogs("autorag.dialog_way", level="WARNING") as second_log:
            card = self.say(question.choices[0].value)
        self.assertEqual(2, len(self.ai.asked))
        self.assertTrue(card.choices, card.message)
        self.assertNotIn("40", card.text + card.message)
        self.assertFalse(any("DIALOG unexpected" in item.getMessage() for item in second_log.records))

    def test_unexpected_dialog_failure_is_written_to_bench_trace(self) -> None:
        dialog = self.engine._dialog_way  # noqa: SLF001
        trace = []
        self.engine._tls.bench_trace = trace  # noqa: SLF001

        def broken_code():
            raise RuntimeError("broken code")

        try:
            with mock.patch.object(dialog, "_turn_of") as turn:
                with self.assertRaisesRegex(RuntimeError, "broken code"):
                    dialog.answer("Count customers", cat_world.USER, self.conversation, self.ai, broken_code)
                turn.assert_not_called()
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertEqual([{"stage": "crash", "error": "RuntimeError"}], trace)

    def test_unexpected_turn_failure_is_written_to_bench_trace(self) -> None:
        dialog = self.engine._dialog_way  # noqa: SLF001
        catalogue = self.engine.catalogue_now()
        self.engine._tls.catalogue = None  # noqa: SLF001
        state = _Open("How many customers are there?", self.engine._ask_back._access(cat_world.USER),
                      plan_way._mark(catalogue))  # noqa: SLF001
        trace = []
        self.engine._tls.bench_trace = trace  # noqa: SLF001
        try:
            with mock.patch.object(dialog, "_turn", side_effect=RuntimeError("broken turn")):
                with self.assertRaisesRegex(RuntimeError, "broken turn"):
                    dialog._turn_of(state, state.question, cat_world.USER, self.conversation, self.ai,
                                    dialog.profile(), None, 0.0)  # noqa: SLF001
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertEqual([{"stage": "crash", "error": "RuntimeError"}], trace)

    def test_narrow_turn_failure_returns_plain_reply_and_trace(self) -> None:
        dialog = self.engine._dialog_way  # noqa: SLF001
        trace = []
        self.engine._tls.bench_trace = trace  # noqa: SLF001
        try:
            with mock.patch.object(dialog, "_turn_of", side_effect=KeyError("form")), \
                    mock.patch.object(dialog, "profile", return_value={"reads_first": "model"}):
                out, _ = dialog.answer("Question words", cat_world.USER, self.conversation, self.ai,
                                       lambda: SimpleNamespace(message_id="DIALOG-SAY-UNCLEAR", choices=()))
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertEqual("DIALOG-SAY-UNCLEAR", out.message_id)
        self.assertEqual([{"stage": "crash", "error": "KeyError"}], trace)

    def test_stopped_model_call_propagates_without_crash_marker(self) -> None:
        from autorag.engine.ai_path import AiStopped
        self.ai.plan_form = mock.Mock(side_effect=AiStopped())
        trace = []
        self.engine._tls.bench_trace = trace  # noqa: SLF001
        try:
            with self.assertRaises(AiStopped):
                self.say("Who shops here?")
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertFalse(any(item.get("stage") == "crash" for item in trace))

    def test_egress_block_from_model_propagates(self) -> None:
        self.ai.plan_form = mock.Mock(side_effect=EgressBlockedError("blocked"))
        with self.assertRaises(EgressBlockedError):
            self.say("Who shops here?")

    def test_database_failure_from_code_reaches_caller(self) -> None:
        dialog = self.engine._dialog_way  # noqa: SLF001
        with self.assertRaises(sqlite3.OperationalError):
            dialog.answer("Count customers", cat_world.USER, self.conversation, self.ai,
                          mock.Mock(side_effect=sqlite3.OperationalError("database unavailable")))

    def test_braced_unread_word_returns_card_without_crash_trace(self) -> None:
        target = self.id(".customers")
        self.ai.forms = [lambda schema: plan(column=target, read=[
            {"word": word, "as": target} for word in schema["anyOf"][0]["properties"]["read"]["items"]
            ["properties"]["word"]["enum"]])]
        trace = []
        self.engine._tls.bench_trace = trace  # noqa: SLF001
        try:
            card = self.say("How many {abc} customers are there?")
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertTrue(card.choices, card.message)
        self.assertFalse(any(item.get("stage") == "crash" for item in trace))

    def test_unread_word_is_read_in_the_same_call_and_click_uses_held_form(self) -> None:
        target = self.id(".customers")
        self.ai.forms = [lambda schema: plan(column=target, read=[
            {"word": word, "as": target} for word in schema["anyOf"][0]["properties"]["read"]["items"]
            ["properties"]["word"]["enum"]])]
        with self.assertLogs("autorag.dialog_way", level="WARNING") as logged:
            card = self.say("How many riders are there?")
        self.assertEqual(1, len(self.ai.asked))
        self.assertFalse(any("DIALOG unexpected" in item.getMessage() for item in logged.records))
        self.assertTrue(card.choices, card.message)
        self.assertNotIn("40", card.text + card.message)
        self.assertIn("riders", card.message.casefold())
        self.assertIn("customers", card.message.casefold())
        self.assertIn("riders", self.ai.schemas[0]["anyOf"][0]["properties"]["read"]["items"]
                      ["properties"]["word"]["enum"])
        self.assertIn("adds_nothing", self.world.svc.load_prompt("dialog_way_prompt"))
        answer = self.say(card.choices[0].value)
        self.assertIn("40", answer.text + (answer.message or ""))
        self.assertEqual(1, len(self.ai.asked))
        self.assertTrue(any(row["phrase"] == "riders" for row in self.engine._meanings.own(cat_world.USER)))  # noqa: SLF001

    def test_a_second_word_for_a_named_table_is_never_read_as_that_table(self) -> None:
        target = self.id(".customers")

        def laid_on(identifier):
            return lambda schema: plan(column=target, read=[
                {"word": word, "as": identifier} for word in schema["anyOf"][0]["properties"]["read"]["items"]
                ["properties"]["word"]["enum"]])

        for number, identifier in enumerate((target, "rows")):
            with self.subTest(identifier=identifier):
                self.conversation = f"twice-{number}"
                self.ai.forms = [laid_on(identifier)]
                out = self.say("How many zorvan customers are there?")
                self.assertNotEqual("", out.message)
                self.assertTrue(any("calculate without" in choice.value.casefold()
                                    for choice in out.choices), out.choices)
                self.assertNotIn("I read zorvan", out.message)
                self.assertNotIn("40", out.text + out.message)
                self.assertTrue(out.choices, out.message)
                self.assertTrue(out.message_id, out.message)
                without = next(c.value for c in out.choices if "calculate without" in c.value.casefold())
                left_out = self.say(without)  # the button itself: it must work and still show no number before a click
                self.assertNotIn("40", left_out.text + (left_out.message or ""))
        with self.subTest("no other word names the table"):
            self.conversation = "once"
            self.ai.forms = [laid_on(target)]
            card = self.say("How many zorvans are there?")
            self.assertIn("zorvans", card.message.casefold())
            self.assertIn("40", self.say(card.choices[0].value).text)

    def test_silent_read_form_shows_no_number(self) -> None:
        self.ai.forms = [None]
        out = self.say("How many riders are there?")
        self.assertFalse(out.choices)
        self.assertNotIn("40", out.text + (out.message or ""))
        self.assertEqual(1, len(self.ai.asked))

    def test_near_name_value_is_corrected_before_model_and_named_on_card(self) -> None:
        orders, city = self.id(".orders"), self.id("customers.city")
        self.ai.forms = [lambda schema: plan(column=orders,
                                              filters=[{"column": city, "value": "Porto"}],
                                              read=[{"word": word, "as": city}
                                                    for word in schema["anyOf"][0]["properties"]["read"]["items"]
                                                    ["properties"]["word"]["enum"]])]
        card = self.say("How many orders are there from Portu?")
        self.assertTrue(card.choices, card.message)
        self.assertNotIn("120", card.text + card.message)
        self.assertIn("Portu", card.message)
        self.assertIn("Porto", card.message)
        answer = self.say(card.choices[0].value)
        self.assertTrue(answer.text or answer.message)
        self.assertFalse(self.ai.asked)  # the code itself reads the near name and says so on its card

    def test_unread_number_negation_and_comparison_cannot_be_dropped(self) -> None:
        target = self.id(".customers")
        for index, (word, question) in enumerate((("seven", "How many seven riders are there?"),
                                                   ("never", "How many riders never came?"),
                                                   ("above", "How many riders are above target?"),
                                                   ("Ravel", "How many Ravel customers are there?"),
                                                   ("zorvan", "How many zorvan customers are there?"))):
            with self.subTest(word=word):
                self.conversation = f"unread-protected-{index}"
                calls = len(self.ai.asked)

                def form_for(schema, word=word):
                    unread = schema["anyOf"][0]["properties"]["read"]["items"]["properties"]["word"]["enum"]
                    self.assertIn(word, unread)
                    return plan(column=target, read=[{"word": item,
                                                      "as": "adds_nothing" if item == word else target}
                                                     for item in unread])

                self.ai.forms = [form_for]
                out = self.say(question)
                self.assertFalse(out.choices)
                self.assertNotIn("40", out.text + (out.message or ""))
                self.assertEqual(calls + 1, len(self.ai.asked))

    def test_unread_mapping_must_cover_each_word_and_use_a_form_id(self) -> None:
        target = self.id(".customers")
        self.ai.forms = [plan(column=target, read=[])]
        calls = len(self.ai.asked)
        missing = self.say("How many riders are there?")
        self.assertEqual("DIALOG-SAY-EXTRA", missing.message_id, missing.message)  # asked: nobody said "customers"
        self.assertNotIn("40", missing.text + (missing.message or ""))
        self.assertEqual(calls + 1, len(self.ai.asked))
        self.conversation = "unread-unused-id"
        def unused_id(schema):
            props = schema["anyOf"][0]["properties"]
            ids = props["read"]["items"]["properties"]["as"]["enum"]
            other = next(identifier for identifier in ids if identifier not in
                         (self.ai.id_map.get(target), "rows", "adds_nothing"))
            return plan(column=target, read=[{"word": word, "as": other}
                                             for word in props["read"]["items"]["properties"]["word"]["enum"]])

        calls = len(self.ai.asked)
        self.ai.forms = [unused_id]
        out = self.say("How many riders are there?")
        self.assertTrue(out.choices, out.message)
        self.assertNotIn("40", out.text + (out.message or ""))
        self.assertEqual(calls + 1, len(self.ai.asked))

    def test_unread_mapping_rejects_layer_id_outside_form_without_crashing(self) -> None:
        def unused_layer_id(schema):
            branch = next(item for item in schema["anyOf"]
                          if item["properties"]["action"]["enum"] == ["plan"])
            properties = branch["properties"]
            column_id = properties["column"]["enum"][0]
            target = next(full for full, short in self.ai.id_map.items() if short == column_id)
            form_ids = {value for field in ("column", "operation", "per")
                        for value in properties.get(field, {}).get("enum", ())}
            form_ids.update(properties["split"]["items"].get("enum", ()))
            allowed = properties["read"]["items"]["properties"]["as"]["enum"]
            unused = next(identifier for identifier in allowed if identifier not in form_ids and
                           identifier != "adds_nothing")
            return plan(column=target, read=[{"word": word, "as": unused}
                                             for word in properties["read"]["items"]["properties"]["word"]["enum"]])

        self.ai.forms = [unused_layer_id]
        trace = []
        self.engine._tls.bench_trace = trace  # noqa: SLF001
        try:
            out = self.say("How many riders are there?")
        finally:
            del self.engine._tls.bench_trace  # noqa: SLF001
        self.assertTrue(out.choices, out.message)
        self.assertFalse(any(event.get("stage") == "crash" for event in trace))

    def test_layer_prefix_does_not_change_with_question_shortlist(self) -> None:
        target = self.id(".customers")
        self.ai.forms = [plan(column=target), plan(column=target)]
        self.conversation = "fixed-prefix-a"
        self.say("How many zorbans are there?")
        self.conversation = "fixed-prefix-b"
        self.say("How many flimmies are there?")
        self.assertEqual(self.ai.system_prompts[0], self.ai.system_prompts[1])

    def test_data_sign_removes_talk_and_capability_classifier_branches(self) -> None:
        dialog = self.engine._dialog_way  # noqa: SLF001
        catalogue = self.engine.catalogue_now()
        entries = self.engine._plan_way._listing(catalogue, cat_world.USER)  # noqa: SLF001
        words = qp.words_of_the_app(self.engine._service)  # noqa: SLF001
        self.assertTrue(dialog._has_data_sign("What is the total payment amount?", entries, (), words))
        self.assertFalse(dialog._has_data_sign("Hi there", entries, (), words))
        self.ai.forms = [plan(operation="sum", column=self.amount)]
        set_scripted_ids(self.ai, self.engine)
        dialog._talk("What is the total payment amount?", cat_world.USER, self.conversation, self.ai,
                     dialog.profile(), time.monotonic(), catalogue, entries)
        actions = {item["properties"]["action"]["enum"][0] for item in self.ai.schemas[0]["anyOf"]}
        self.assertEqual({"plan", "ask_user"}, actions)

    def test_model_form_uses_short_ids_and_omits_empty_lists(self) -> None:
        target = self.id(".customers")
        self.ai.forms = [plan(column=target)]
        self.say("How many riders are there?")
        schema = self.ai.schemas[0]
        branch = next(item for item in schema["anyOf"]
                      if item["properties"]["action"]["enum"] == ["plan"])
        properties = branch["properties"]
        self.assertTrue(all(value.isdecimal() for value in properties["column"]["enum"]))
        self.assertNotIn("filters", properties)
        self.assertNotIn("unresolved", branch["required"])
        words = properties["read"]["items"]["properties"]["word"]["enum"]
        self.assertIn("riders", words)
        self.assertNotIn("customers", words)

    def test_unclassified_data_question_cannot_plan_a_closed_column(self) -> None:
        self.ai.forms = [plan(column="customers.email")]
        out = self.say("Who shops here?")
        self.assertFalse(out.choices, out.message)
        self.assertNotIn("@example.invalid", out.text + out.message)
        self.assertNotIn("email", out.text.casefold() + out.message.casefold())
        self.assertEqual(1, len(self.ai.asked))

    def test_closed_person_fields_cannot_be_shown_grouped_or_filtered(self) -> None:
        orders, email = self.id(".orders"), "customers.email"
        for form in (plan(column=email), plan(column=orders, split=[email]),
                     plan(column=orders, filters=[{"column": email, "value": "Ada@example.invalid"}])):
            with self.subTest(form=form):
                self.conversation = f"closed-field-{len(self.ai.asked)}"
                self.ai.forms = [form]
                out = self.say("How many orders are there?")
                shown = out.text + (out.message or "")
                self.assertFalse(out.choices, shown)
                self.assertNotIn("email", shown.casefold())
                self.assertNotIn("@example.invalid", shown)

    def test_unread_books_word_reaches_the_layer_list_and_gets_a_choice(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        world, auth = cat_world.start(databases.make("library", Path(folder.name)))
        self.addCleanup(world.close)
        cat_world.confirm(world, everything=True)
        original = world.svc.engine_setting
        world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "dialog_way")
                                                         else "off" if (section, key) ==
                                                         ("answer", "dialog_friendly_replies")
                                                         else original(section, key))
        engine = world.engine(auth)
        entries = engine._plan_way._everything(engine.catalogue_now())  # noqa: SLF001
        book = next(row["id"] for row in entries if row["id"].casefold().endswith("books")
                    and row["kind"] == "table")
        ai = Scripted()
        set_scripted_ids(ai, engine)
        ai.forms = [{"action": "ask_user", "words": "volumes", "options": [book]}, plan(column=book)]
        question = engine.answer("How many volumes are listed?", cat_world.USER,
                                 conversation_id="book-layer", ai=ai)
        self.assertEqual("DIALOG-SAY-OPTIONS", question.message_id, question.message)
        self.assertEqual(1, len(ai.asked))
        self.assertNotIn("10", question.text + question.message)
        self.assertTrue(question.choices, question.message)

    def test_thirty_contact_centre_wordings_are_held_for_a_visible_meaning(self) -> None:
        from collections import Counter

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        world, auth = cat_world.start(databases.make("contact_centre", Path(folder.name)))
        self.addCleanup(world.close)
        cat_world.confirm(world, everything=True)
        original = world.svc.engine_setting
        world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "dialog_way")
                                                         else "off" if (section, key) ==
                                                         ("answer", "dialog_friendly_replies")
                                                         else original(section, key))
        engine = world.engine(auth)
        entries = engine._plan_way._everything(engine.catalogue_now())  # noqa: SLF001
        table = next(row["id"] for row in entries if row["id"].casefold().endswith("interactions")
                     and row["kind"] == "table")
        wordings = ("service interactions", "support tickets", "help requests",
                    "chat conversations", "call records", "customer queries", "issues reported",
                    "follow-up contacts", "agent handoffs", "escalated matters", "answered calls",
                    "open cases", "closed cases", "queue arrivals", "callback requests", "complaints",
                    "technical problems", "assistance needs", "voice sessions", "web chats",
                    "incoming contacts", "resolved requests", "service cases", "customer incidents",
                    "repeat callers", "waiting callers", "reopened tickets", "transfer events",
                    "customer questions")
        causes: Counter[str] = Counter()
        for index, wording in enumerate(wordings):
            ai = Scripted()
            set_scripted_ids(ai, engine)
            ai.forms = [{"action": "ask_user", "words": wording, "options": [table]}]
            out = engine.answer(f"How many {wording} came in?", cat_world.USER,
                                conversation_id=f"contact-centre-{index}", ai=ai)
            causes[out.message_id or "released"] += 1
            self.assertTrue(out.choices, (wording, out.message_id, out.message))
            self.assertNotIn("30", out.text + out.message)
            self.assertEqual(1, len(ai.asked), wording)
        self.assertEqual({"DIALOG-SAY-OPTIONS": len(wordings)}, dict(causes))

    def test_mistaken_talk_on_a_question_keeps_the_data_reason_and_examples(self) -> None:
        self.ai.forms = [{"action": "talk", "text": "Hello. I can help."}]
        out = self.say("Who shops here?")
        self.assertIn("If you meant your data:", out.message)
        self.assertIn("How many", out.message)

    def test_access_is_rechecked_after_the_model_before_capabilities(self) -> None:
        original = self.engine._ask_back._access  # noqa: SLF001
        revoked = [False]

        def current_access(principal_id):
            return "changed" if revoked[0] else original(principal_id)

        class Revoking(Scripted):
            def plan_form(inner_self, question, principal_id, **more):
                inner_self.asked.append(question)
                revoked[0] = True
                return {"action": "capabilities"}

        self.ai = Revoking()
        with mock.patch.object(self.engine._ask_back, "_access", side_effect=current_access):  # noqa: SLF001
            out = self.say("What can you do?")
        self.assertEqual("PLAN-SAY-CHANGED", out.message_id, out.message)
        self.assertNotIn("payments", out.message.casefold())

    def test_a_broken_talk_model_returns_the_friendly_fallback(self) -> None:
        self.ai.forms = [None]
        out = self.say("Hi")
        self.assertEqual("W2-CHAT-TALK", out.message_id)
        self.assertTrue(out.message)
        self.assertFalse(out.choices)

    def test_talk_can_show_a_shorter_proven_example_list(self) -> None:
        original = self.world.svc.engine_setting
        self.world.svc.engine_setting = lambda section, key: (2 if (section, key) == ("answer", "w2_chat_examples")
                                                             else original(section, key))
        try:
            self.ai.forms = [None]
            out = self.say("Hi")
            self.assertIn("How many", out.message)
            self.assertEqual(2, out.message.count("How many"))
        finally:
            self.world.svc.engine_setting = original

    def test_data_refusal_is_kept_above_the_proven_examples(self) -> None:
        catalogue = self.engine.catalogue_now()
        entries = self.engine._dialog_way.way._listing(catalogue, cat_world.USER)  # noqa: SLF001
        out = self.engine._dialog_way._talk_fallback(cat_world.USER, catalogue, entries,  # noqa: SLF001
                                                      reason="No rows match that filter.")
        self.assertIn("No rows match that filter.", out.message)
        self.assertIn("How many", out.message)

    def test_capabilities_uses_three_questions_proved_by_the_visible_layer(self) -> None:
        self.ai.forms = [{"action": "capabilities"}]
        out = self.say("What can you do?")
        self.assertEqual("W2-CHAT-TALK", out.message_id)
        self.assertIn("You can ask about", out.message)
        self.assertGreaterEqual(out.message.count("How many"), 3)

    def test_app_supplies_the_date_and_model_name(self) -> None:
        self.ai.forms = [{"action": "date_time"}, {"action": "model"}]
        date = self.say("What is today's date?")
        self.assertEqual("W2-CHAT-TALK", date.message_id)
        self.assertTrue(date.message)
        self.conversation = "model-name"
        model = self.say("Which AI are you?")
        self.assertIn("stub-model", model.message)

    def test_a_suggested_meaning_click_calculates_without_a_second_model_call(self) -> None:
        self.ai.forms = [plan(column=self.table)]
        card = self.say("How many transactions are there?")
        self.assertTrue(card.choices, card.message)
        self.assertIn("i read transactions as payments", card.message.casefold())
        self.assertNotIn("24", card.text + card.message)
        answer = self.say(card.choices[0].value)
        self.assertIn("24", answer.text, answer.message)
        self.assertFalse(answer.choices, answer.message)
        self.assertEqual(1, len(self.ai.asked))

    def test_date_buttons_accept_a_typed_part_and_the_first_choice(self) -> None:
        self.assertEqual(2, len(self.date_names), self.date_names)
        form = plan(operation="sum", column=self.amount, year=2024)
        for answer, date_name in (("settled", self.date_names[1]),
                                  (self.date_names[1], self.date_names[1]),
                                  ("first one", self.date_names[0])):
            with self.subTest(answer=answer):
                self.conversation = f"date-answer-{answer}"
                for row in self.engine._meanings.own(cat_world.USER):  # noqa: SLF001 - the choice of the turn before
                    self.engine._meanings.forget(cat_world.USER, row["id"])  # noqa: SLF001
                self.ai.forms = [form, form]
                asked = self.say("What is the total payment amount in 2024?")
                self.assertEqual("PLAN-SAY-WHICH-DATE", asked.message_id, asked.message)
                self.assertEqual(list(self.date_names), [choice.label for choice in asked.choices])
                card = self.say(answer)
                self.assertTrue(card.choices, card.message)
                self.assertIn(date_name.casefold(), card.message.casefold())
                out = self.say(card.choices[0].value)
                self.assertIsNone(out.message_id, out.message)
                self.assertFalse(out.choices, out.message)
                with sqlite3.connect(self.db) as connection:
                    column = "settled_date" if date_name == self.date_names[1] else "opened_date"
                    expected = connection.execute(
                        f"SELECT SUM(amount) FROM payments WHERE {column} >= ? AND {column} < ?",
                        ("2024-01-01", "2025-01-01")).fetchone()[0]
                self.assertIn(f"{expected:.2f}", out.text)

    def test_every_w2_chat_text_formats_with_its_fields(self) -> None:
        keys = set()
        for name in ("dialog_way.py", "plan_way.py"):
            source = (ROOT / "autorag" / "engine" / name).read_text(encoding="utf-8")
            tree = ast.parse(source)
            constants = {target.id: node.value.value for node in ast.walk(tree)
                         if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                         and isinstance(node.value.value, str)
                         for target in node.targets if isinstance(target, ast.Name)}
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not call.args:
                    continue
                message_key = call.args[0]
                if isinstance(call.func, ast.Name) and call.func.id == "get_message":
                    if isinstance(message_key, ast.Constant) and isinstance(message_key.value, str):
                        keys.add(message_key.value)
                    elif isinstance(message_key, ast.Name) and message_key.id in constants:
                        keys.add(constants[message_key.id])
                elif isinstance(call.func, ast.Name) and call.func.id == "_Stop" \
                        and ((isinstance(message_key, ast.Constant) and isinstance(message_key.value, str))
                             or (isinstance(message_key, ast.Name) and message_key.id in constants)) \
                        and not any(item.arg == "text" for item in call.keywords):
                    key = message_key.value if isinstance(message_key, ast.Constant) else constants[message_key.id]
                    if key not in {"DIALOG-SAY-AGREED", "DIALOG-SAY-OPTIONS", "PLAN-SAY-WHICH-DATE"}:
                        keys.add(key)
        proposals = yaml.safe_load((ROOT / "autorag" / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8"))
        for key in sorted(keys):
            with self.subTest(key=key):
                template = proposals.get(key)
                self.assertIsInstance(template, str, key)
                values = {field: "sample" for _, field, _, _ in string.Formatter().parse(template) if field}
                self.assertTrue(get_message(key, **values))

    def test_a_near_stored_value_is_shown_on_a_card_before_it_is_used(self) -> None:
        form = plan(operation="sum", column=self.amount,
                    filters=[{"column": self.channel, "value": "Wire Transfer"}])
        with sqlite3.connect(self.db) as connection:
            expected = connection.execute("SELECT SUM(amount) FROM payments WHERE channel = ?",
                                          ("Wire Transfer",)).fetchone()[0]
        for typed in ("wire transfers", "Wire Transferr"):
            with self.subTest(typed=typed):
                self.conversation = typed
                self.ai.forms = [form, form]
                card = self.say(f"What is the total payment amount for {typed}?")
                self.assertTrue(card.choices, card.message)
                self.assertIn("Wire Transfer", card.message)
                self.assertNotIn(f"{expected:.2f}", card.text)
                out = self.say(card.choices[0].value)
                self.assertIsNone(out.message_id, out.message)
                self.assertFalse(out.choices, out.message)
                self.assertIn(f"{expected:.2f}", out.text)


class FriendlyWithoutTheAiChat(unittest.TestCase):
    """join15: greeting, "what can you do", date and AI name are the app's own replies while the AI chat is off."""

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.world, cls.auth = cat_world.start(databases.make("bikeshop", Path(folder.name)))
        cls.addClassCleanup(cls.world.close)
        cat_world.confirm(cls.world, everything=True)
        cls.engine = cls.world.engine(cls.auth)

    def say(self, text, ai=None):
        return self.engine.answer(text, cat_world.USER, conversation_id="friendly", ai=ai)

    def test_greeting_and_capabilities_name_questions_the_app_answers(self) -> None:
        for text in ("Hello, what can you do?", "Hi", "What can you do?"):
            with self.subTest(text=text):
                ai = Scripted()
                out = self.say(text, ai)
                self.assertEqual("W2-CHAT-TALK", out.message_id, out.message)
                self.assertIn("For example: ", out.message)
                self.assertFalse(ai.asked)
                for example in out.message.split("For example: ", 1)[1].split("; "):
                    answer = self.say(example)
                    self.assertTrue(answer.message_id is None or answer.choices, f"{example}: {answer.message}")

    def test_date_and_name_of_the_ai(self) -> None:
        self.assertIn("local date", self.say("What is today's date?").message)
        self.assertIn("stub-model", self.say("Which AI are you?", Scripted()).message)

    def test_a_sentence_with_anything_else_goes_the_usual_way(self) -> None:
        for text in ("Hello, how many orders are there?", "What can you do about payments?", "Hi Bob", "?"):
            with self.subTest(text=text):
                self.assertNotEqual("W2-CHAT-TALK", self.say(text).message_id)


class BigList(unittest.TestCase):
    """PM verdict 6: a list over the limit gives chosen entries with what they depend on, never a cut text."""

    def test_three_hundred_tables(self) -> None:
        entries = []
        for n in range(300):
            table = f"main.t{n}"
            entries.append({"id": table, "kind": "table", "table": table, "name": f"thing{n}", "meaning": "a thing",
                            "role": "table", "operations": ["rows"], "waiting": [], "group": False, "parents": (),
                            "row": f"thing{n}", "names": []})
            entries.append({"id": f"{table}.amount", "kind": "column", "table": table, "name": f"amount{n}",
                            "meaning": "money", "role": "amount", "operations": ["sum"], "waiting": [], "group": False,
                            "parents": (), "names": []})
        fitted = plan_list.fit("total amount217", entries, lambda text: len(text) // 4, 5000, prompt="p")
        self.assertIsNotNone(fitted)
        listed, shown = fitted
        ids = {e["id"] for e in shown}
        self.assertTrue({"main.t217", "main.t217.amount"} <= ids)
        self.assertLess(len(ids), len(entries))
        self.assertLessEqual(len(listed) // 4, 5000)
        self.assertTrue(all(any(line.startswith(i + " |") for line in listed.splitlines()) for i in ids))


class SevenLostShapes(unittest.TestCase):
    """w2chat1d: invented equivalents of the seven lost question shapes keep their checked code card with no model call."""

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        db = Path(folder.name) / "invented.db"
        with sqlite3.connect(db) as con:
            con.executescript(
                """
                CREATE TABLE agents (id INTEGER PRIMARY KEY, office TEXT NOT NULL, role TEXT NOT NULL);
                CREATE TABLE labels (id INTEGER PRIMARY KEY, style TEXT NOT NULL, pack TEXT NOT NULL,
                                     sweetener TEXT NOT NULL, sparkling TEXT NOT NULL);
                CREATE TABLE dispatches (id INTEGER PRIMARY KEY, dispatch_date DATE NOT NULL, status TEXT NOT NULL);
                CREATE TABLE dispatch_lines (id INTEGER PRIMARY KEY, dispatch_id INTEGER NOT NULL,
                                             kind TEXT NOT NULL, line_date DATE NOT NULL);
                CREATE TABLE deals (id INTEGER PRIMARY KEY, city TEXT NOT NULL, deal_date DATE NOT NULL);
                """
            )
            con.executemany("INSERT INTO agents VALUES (?,?,?)", [
                (i, "Lyon" if i <= 4 else "Bremen", "clerk") for i in range(1, 13)])
            con.executemany("INSERT INTO labels VALUES (?,?,?,?,?)", [
                (i, "cola" if i % 2 == 0 else "ginger",
                 "jars" if i % 3 == 0 else "tins",
                 "honey" if i % 4 == 0 else "cane",
                 "yes" if i % 5 == 0 else "no") for i in range(1, 25)])
            con.executemany("INSERT INTO dispatches VALUES (?,?,?)", [
                (i, f"{2022 if i <= 8 else 2023}-05-10", "sent") for i in range(1, 17)])
            con.executemany("INSERT INTO dispatch_lines VALUES (?,?,?,?)", [
                (i, (i % 16) + 1, "Gliders" if i % 2 == 0 else "Kites",
                 f"{2023 if i <= 12 else 2022}-06-01") for i in range(1, 25)])
            con.executemany("INSERT INTO deals VALUES (?,?,?)", [
                (i, "Toledo" if i <= 5 else "Porto", "2023-03-01") for i in range(1, 13)])
        cls.world, cls.auth = cat_world.start(db)
        cls.addClassCleanup(cls.world.close)
        cat_world.confirm(cls.world, everything=True)
        original = cls.world.svc.engine_setting
        cls.world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "dialog_way")
                                                             else "off" if (section, key) ==
                                                             ("answer", "dialog_friendly_replies")
                                                             else original(section, key))
        cls.engine = cls.world.engine(cls.auth)
        cls.turn = 0

    def _ask(self, question: str, reply: Any):
        type(self).turn += 1
        ai = Scripted()
        set_scripted_ids(ai, self.engine)
        ai.forms = [reply]
        out = self.engine.answer(question, cat_world.USER, conversation_id=f"s{self.turn}", ai=ai)
        return out, ai.asked

    def test_seven_shapes_keep_code_card_without_model_call(self) -> None:
        questions = (
            "How many agents work in the Lyon office?",
            "How many cola labels are in jars?",
            "How many cola labels contain honey and are in tins?",
            "How many dispatch lines were for Gliders in 2023?",
            "How many deals were made in Toledo?",
            "Sparkling labels?",
            "Dispatches placed in 2022?",
        )
        replies = (
            {"action": "ask_user", "words": "unread", "options": []},
            {"action": "refuse"},
            None,
        )
        for question in questions:
            for reply in replies:
                with self.subTest(question=question, reply=reply):
                    out, asked = self._ask(question, reply)
                    self.assertTrue(out.choices or (out.text and not out.message_id),
                                    f"{question} | {out.message_id} {out.message} {out.text}")
                    self.assertFalse(asked, question)

    def test_a_word_the_code_does_not_know_is_read_once_and_named_on_the_card(self) -> None:
        for question, filters in (("How many cola labels are available in jars?", (("style", "cola"), ("pack", "jars"))),
                                  ("How many cola labels contain honey and are available in tins?",
                                   (("style", "cola"), ("pack", "tins"), ("sweetener", "honey")))):
            with self.subTest(question=question):
                ids = {entry["id"].split(".")[-1]: entry["id"] for entry in self.engine._plan_way._everything(  # noqa: SLF001
                    self.engine.catalogue_now())}
                self.engine._tls.catalogue = None  # noqa: SLF001
                card, asked = self._ask(question, plan(column=ids["labels"], filters=[
                    {"column": ids[column], "value": value} for column, value in filters], read=[
                    {"word": "available", "as": "adds_nothing"}]))
                self.assertEqual(1, len(asked), card.message)
                self.assertTrue(card.choices, card.message)
                self.assertIn("available", card.message.casefold())
                self.assertFalse(card.text, card.text)
                for _, value in filters:
                    self.assertIn(value, card.message)


if __name__ == "__main__":
    unittest.main()
