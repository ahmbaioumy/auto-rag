"""dialog31/33: the dialogue way's own checks, on the invented bike shop with a scripted form in place of the model (the
measurement with the real model is scripts/dialog31/measure.py)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "dialog31"), str(ROOT / "scripts" / "catalog")]

import databases  # noqa: E402
import world as cat_world  # noqa: E402

from autorag.engine import metric_builder as mb  # noqa: E402
from autorag.engine import plan_list  # noqa: E402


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

    def test_a_complete_code_reading_needs_no_model(self) -> None:
        out = self.say("How many orders are there?")
        self.assertIsNone(out.message_id, out.message)
        self.assertIn("120", out.text)
        self.assertEqual([], self.ai.asked)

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

    def test_the_model_question_is_written_by_code(self) -> None:
        self.ai.forms = [{"action": "ask_user", "words": "shoppers", "options": [self.id(".customers")]}]
        # "how many" in the question: the form offers no sum over a money column
        out = self.say("How many shoppers are there?")
        self.assertEqual("DIALOG-SAY-OPTIONS", out.message_id, out.message)
        self.assertIn("shoppers", out.message)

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


if __name__ == "__main__":
    unittest.main()
