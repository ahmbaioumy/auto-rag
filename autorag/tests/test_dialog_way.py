"""dialog31/33: the dialogue way's own checks, on the invented bike shop with a scripted form in place of the model (the
measurement with the real model is scripts/dialog31/measure.py)."""
from __future__ import annotations

import sys
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "dialog31"), str(ROOT / "scripts" / "catalog")]

import databases  # noqa: E402
import world as cat_world  # noqa: E402

from autorag.engine import metric_builder as mb  # noqa: E402
from autorag.engine import plan_list  # noqa: E402
from autorag.engine.config import get_message  # noqa: E402


class Scripted:
    """Gives the forms of the test in order, as the model would."""

    def __init__(self) -> None:
        self.forms: list = []
        self.asked: list = []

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
        form = self.forms.pop(0)
        return None if form is None else dict(form)


def plan(**more):
    return {"action": "plan", "operation": "rows", "column": "", "filters": [], "unresolved": [], **more}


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
        return self.engine.answer(text, cat_world.USER, conversation_id=self.conversation, ai=self.ai)

    def test_a_complete_code_reading_still_needs_a_card_and_click(self) -> None:
        self.ai.forms = [plan(column=self.id(".orders"))]
        out = self.say("How many orders are there?")
        self.assertTrue(out.choices, out.message)
        self.assertNotIn("120", out.text)
        self.assertIn("120", self.say(out.choices[0].value).text)
        self.assertFalse(self.ai.asked)

    def test_a_checked_code_card_wins_without_calling_the_model(self) -> None:
        # The fixture produces orders and order lines; the real planner must create each checked card.
        for question in ("How many orders are there?", "How many order lines are there?"):
            with self.subTest(question=question):
                self.ai.forms = [{"action": "ask_user", "words": "unread", "options": []}]
                out = self.say(question)
                self.assertTrue(out.choices, out.message)
                self.assertFalse(self.ai.asked)

    def test_unproved_direct_refusals_remain_code_owned(self) -> None:
        for message_id in ("PLAN-SAY-NO-BOTTOM", "PLAN-SAY-NO-EXCLUDE", "PLAN-SAY-NO-PRICE",
                           "MSG-SEM-115"):
            self.assertIn(message_id, self.engine._dialog_way._set("dialog_code_final"))  # noqa: SLF001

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

    def test_left_word_is_asked_and_the_reply_continues(self) -> None:
        form = plan(column=self.id(".customers"))
        self.ai.forms = [form, form]
        first = self.say("How many shoppers are there?")
        self.assertEqual(("DIALOG-SAY-WORD", ()), (first.message_id, first.choices), first.message)
        card = self.say("I mean customers")
        self.assertTrue(card.choices, card.message)
        self.assertNotIn("none", card.message.casefold())
        self.assertIn("How many shoppers are there?", self.ai.asked[-1])
        self.assertIn("I mean customers", self.ai.asked[-1])
        out = self.say(card.choices[0].value)
        self.assertIn("40", out.text, out.message)

    def test_a_complete_new_question_replaces_the_open_question(self) -> None:
        form = plan(column=self.id(".customers"))
        self.ai.forms = [form, form]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-WORD", first.message_id, first.message)
        out = self.say("How many customers are there?")
        self.assertIsNone(out.message_id, out.message)
        self.assertFalse(out.choices, out.message)
        self.assertIn("40", out.text)

    def test_a_complete_new_request_without_a_question_mark_starts_fresh(self) -> None:
        self.ai.forms = [plan(column=self.id(".customers"))]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-WORD", first.message_id, first.message)
        out = self.say("Count orders")
        self.assertIsNone(out.message_id, out.message)
        self.assertIn("120", out.text)
        self.assertEqual(1, len(self.ai.asked))

    def test_a_whole_sentence_answer_is_kept_as_the_answer_to_the_open_word(self) -> None:
        form = plan(column=self.id(".customers"))
        self.ai.forms = [form, form]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-WORD", first.message_id, first.message)
        card = self.say("By shoppers I mean customers; count those customers.")
        self.assertTrue(card.choices, card.message)
        self.assertIn("shoppers = customers", card.message.casefold())
        out = self.say(card.choices[0].value)
        self.assertIn("40", out.text, out.message)
        self.assertIn("PERSON ANSWERED: By shoppers I mean customers", self.ai.asked[-1])
        self.assertTrue(any(row["phrase"] == "shoppers" for row in self.engine._meanings.own(cat_world.USER)))  # noqa: SLF001

    def test_a_nonsense_reply_is_asked_again_then_refused_without_a_figure(self) -> None:
        form = plan(column=self.id(".customers"))
        self.ai.forms = [form, form, form, form]
        first = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-WORD", first.message_id, first.message)
        again = self.say("purple moon")
        self.assertEqual("DIALOG-SAY-WORD", again.message_id, again.message)
        refused = self.say("purple moon")
        self.assertFalse(refused.choices, refused.message)
        self.assertNotIn("40", refused.text + (refused.message or ""))

    def test_a_question_back_names_only_unread_words(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "how shoppers", "options": [self.id(".customers")]}]
        out = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", out.message_id, out.message)
        self.assertNotIn("how", out.message.casefold())
        self.assertIn("shoppers", out.message.casefold())
        self.assertTrue(out.choices, out.message)
        self.assertIn("customers", out.choices[0].label.casefold())

    def test_a_suggested_meaning_needs_its_click_then_a_calculation_card(self) -> None:
        self.ai.forms = [
            {"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]},
            plan(column=self.id(".customers")),
        ]
        question = self.say("How many shoppers are there?")
        self.assertTrue(question.choices, question.message)
        card = self.say(question.choices[0].value)
        self.assertTrue(card.choices, card.message)
        self.assertIn("shoppers = customers", card.message.casefold())
        self.assertNotIn("40", card.text + card.message)

    def test_an_unread_word_can_be_left_out_with_a_note_on_the_calculation_card(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]}]
        question = self.say("How many customers are there, shoppers?")
        button = next(choice for choice in question.choices if "calculate without" in choice.label.casefold())
        self.ai.asked.clear()
        card = self.say(button.value)
        self.assertTrue(card.choices, card.message)
        self.assertIn("shoppers", card.choices[0].label.casefold())
        answer = self.say(card.choices[0].value)
        self.assertTrue(any("shoppers" in note.casefold() and "not used" in note.casefold()
                            for note in answer.note_texts), answer.note_texts)
        self.assertFalse(self.ai.asked)

    def test_the_model_question_is_written_by_code(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]}]
        # "how many" in the question: the form offers no sum over a money column
        out = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", out.message_id, out.message)
        self.assertIn("shoppers", out.message)
        self.assertIn("customers", out.message.casefold())
        self.assertNotIn("(hidden field)", out.message.casefold())
        self.conversation = "closed-name-option"
        self.ai.forms = [plan(column=self.id("customers.email"))]
        closed = self.say("How many shoppers are there?")
        self.assertFalse(closed.choices, closed.message)
        self.assertNotIn("email", (closed.message or closed.text).casefold())
        self.assertNotIn("(hidden field)", (closed.message or closed.text).casefold())

    def test_a_malformed_dialog_state_returns_a_plain_logged_refusal(self) -> None:
        form = plan(column=self.id(".customers"))
        for failure in (AttributeError("missing list"), TypeError("boolean list")):
            self.conversation = f"bad-state-{type(failure).__name__}"
            self.ai.forms = [form]
            first = self.say("How many shoppers are there?")
            self.assertEqual("DIALOG-SAY-WORD", first.message_id, first.message)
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
            "no filters field": {k: v for k, v in good.items() if k != "filters"},
            "no unresolved field": {k: v for k, v in good.items() if k != "unresolved"},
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
            out = self.say("How many shoppers are there?" if name != "closed column" else "How many shoppers have we got?")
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
            self.assertFalse(out.choices, out.message)
            self.assertIn(word, out.message.casefold())
        # a reply does not make the word go: the same card is still not the thing asked
        self.ai.forms = [plan(operation="sum", column=amount)] * 2
        again = self.say("the total shipping")
        self.assertFalse(again.choices, again.message)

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
            if second.choices:
                passed.append(reply)
        self.assertEqual([], passed)

    def test_z_rights_changed_in_the_dialogue(self) -> None:
        form = plan(column=self.id(".orders"))
        self.ai.forms = [form, form]
        self.assertEqual("DIALOG-SAY-WORD", self.say("How many purchases are there?").message_id)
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
        cls.date_names = tuple(e["name"] for e in entries if e["role"] == "date")
        cls.engine._tls.catalogue = None  # noqa: SLF001
        cls.turn = 0

    def setUp(self) -> None:
        type(self).turn += 1
        self.conversation = f"date-{self.turn}"
        self.ai = Scripted()

    def say(self, text):
        return self.engine.answer(text, cat_world.USER, conversation_id=self.conversation, ai=self.ai)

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
        self.ai.forms = [{"action": "data"}]
        out = self.say("Who shops here?")
        self.assertEqual("DIALOG-SAY-UNCLEAR", out.message_id, out.message)
        self.assertIn("Which figure", out.message)
        self.assertEqual(1, len(self.ai.asked))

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

    def test_a_suggested_meaning_click_still_needs_the_calculation_click(self) -> None:
        self.ai.forms = [
            {"action": "ask_user", "words": "transactions", "options": [self.table]},
            plan(column=self.table),
        ]
        question = self.say("How many transactions are there?")
        self.assertTrue(question.choices, question.message)
        card = self.say(question.choices[0].value)
        self.assertTrue(card.choices, card.message)
        self.assertIn("transactions = payments", card.message.casefold())
        self.assertNotIn("24", card.text + card.message)

    def test_date_buttons_accept_a_typed_part_and_the_first_choice(self) -> None:
        self.assertEqual(2, len(self.date_names), self.date_names)
        form = plan(operation="sum", column=self.amount, year=2024)
        for answer, date_name in (("settled", self.date_names[1]),
                                  (self.date_names[1], self.date_names[1]),
                                  ("first one", self.date_names[0])):
            with self.subTest(answer=answer):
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
        examples = "How many payments are there?"
        fields = {
            "w2.chat.app_name": {}, "w2.chat.classifier": {},
            "w2.chat.prompt": {"app": "AutoRAG", "question": "Hi"},
            "w2.chat.mean_question": {"options": "payments", "words": "transactions"},
            "w2.chat.calculate_without": {"words": "transactions"},
            "w2.chat.meaning_reply": {"words": "transactions", "name": "payments"},
            "w2.chat.talk_fallback": {"examples": examples},
            "w2.chat.talk_guard": {"examples": examples},
            "w2.chat.capabilities": {"topics": "payments", "examples": examples},
            "w2.chat.examples": {"table": "payments"},
            "w2.chat.example_total": {"column": "amount"},
            "w2.chat.example_group": {"table": "payments", "column": "channel"},
            "w2.chat.date_time": {"date": "today", "time": "now"},
            "w2.chat.model": {"model": "stub-model"},
            "w2.chat.model_unknown": {}, "w2.chat.no_examples": {},
            "w2.chat.if_data": {"reason": "No matching rows.", "examples": examples},
        }
        for key, values in fields.items():
            with self.subTest(key=key):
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
        ai.forms = [reply]
        out = self.engine.answer(question, cat_world.USER, conversation_id=f"s{self.turn}", ai=ai)
        return out, ai.asked

    def test_seven_shapes_keep_code_card_without_model_call(self) -> None:
        questions = (
            "How many agents work in the Lyon office?",
            "How many cola labels are available in jars?",
            "How many cola labels contain honey and are available in tins?",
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


if __name__ == "__main__":
    unittest.main()
