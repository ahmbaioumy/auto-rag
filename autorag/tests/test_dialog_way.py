"""dialog31: the dialogue way's own checks, on the invented bike shop with a scripted form in place of the model (the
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
        return dict(self.forms.pop(0))


def query(**more):
    return {"action": "checked_query", "operation": "rows", "column": "", "split": [], "filters": [], "per": "none",
            "year": 0, "month": 0, "top": 0, "unresolved": [], **more}


class DialogWay(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        path = databases.make("bikeshop", Path(folder.name))
        self.world, self.auth = cat_world.start(path)
        self.addCleanup(self.world.close)
        cat_world.confirm(self.world, everything=True)
        original = self.world.svc.engine_setting
        self.world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "dialog_way")
                                                              else original(section, key))
        self.engine = self.world.engine(self.auth)
        entries = self.engine._plan_way._everything(self.engine.catalogue_now())  # noqa: SLF001
        self.engine._tls.catalogue = None  # noqa: SLF001
        self.ids = {e["id"].casefold().split(".", 1)[-1]: e["id"] for e in entries}
        self.ai = Scripted()

    def say(self, text):
        return self.engine.answer(text, cat_world.USER, conversation_id="c", ai=self.ai)

    def test_card_then_number(self) -> None:
        self.ai.forms = [query(column=self.ids["orders"])]
        card = self.say("How many orders are there?")
        self.assertTrue(card.choices, card.message)
        self.assertIn("Do you mean", card.message)
        out = self.say(card.choices[0].value)
        self.assertIsNone(out.message_id, out.message)
        self.assertIn("120", out.text)

    def test_left_word_is_asked_and_the_reply_continues(self) -> None:
        self.ai.forms = [query(column=self.ids["customers"]), query(column=self.ids["customers"])]
        first = self.say("How many shoppers are there?")
        self.assertEqual(("DIALOG-SAY-WORD", ()), (first.message_id, first.choices))
        card = self.say("I mean customers")
        self.assertTrue(card.choices, card.message)
        self.assertIn("How many shoppers are there?", self.ai.asked[-1])
        self.assertIn("I mean customers", self.ai.asked[-1])

    def test_invented_filter_is_asked(self) -> None:
        city = next((v for k, v in self.ids.items() if k.endswith("city")), None) or self.fail(sorted(self.ids))
        self.ai.forms = [query(column=self.ids["customers"], filters=[{"column": city, "value": "Porto"}])]
        out = self.say("How many customers are there?")
        self.assertEqual("DIALOG-SAY-FILTER", out.message_id)

    def test_rights_changed_in_the_dialogue(self) -> None:
        self.ai.forms = [query(column=self.ids["orders"])]
        card = self.say("How many orders are there?")
        self.auth.grant_resource("analyst", list(mb.table_paths((self.ids["orders"],), cat_world.trm.SRC)), deny_rule=True)
        out = self.say(card.choices[0].value)
        self.assertNotIn("120", f"{out.text} {out.message}")


if __name__ == "__main__":
    unittest.main()
