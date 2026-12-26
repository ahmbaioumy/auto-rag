"""Words that name the data store as a whole change no number, as a whole phrase only (PM ruling 26 Dec).

The app as `app_main.run` wires it (test_app6_integrated), with a connection the admin named "rental"."""

from __future__ import annotations

import unittest

from autorag.tests import test_app6_integrated as t6

_NAME = "rental"
_HARMLESS = ("What is total amount in the database?", "What is total amount of the data?",
             "What is total amount from the system?", "What is total amount in the rental database?",
             "What is total amount from the Rental system?")
# (question, the word that must be named back)
_NAMED = (("What is total amount in the late rental database?", "late"),
          ("What is total amount for rental?", "rental"),
          ("What is total amount in the payroll database?", "payroll"),
          ("What is total amount in the database return?", "return"),
          ("What is total amount report?", "report"),
          ("Return total amount", "Return"))


class StoreWords(unittest.TestCase):
    def setUp(self) -> None:
        self.app = t6._App(self)  # noqa: SLF001
        self.app.svc.save({"sources": {"sql_connections": [
            {"id": t6.SRC, "name": _NAME, "dialect": "sqlite", "server": "local", "database": str(self.app.db)}]}})
        self.app.cfg = self.app.svc.load()
        self.app.build()
        self.app.confirm_review()
        self.engine = self.app.parts()[2]._engine  # noqa: SLF001

    def test_the_whole_store_named_in_a_phrase_changes_no_number(self) -> None:
        right = self.app.total("sale", "amount")
        for question in _HARMLESS:
            out = self.engine.answer(question, "ann")
            self.assertIsNone(out.message_id, (question, out.message))
            self.assertIn(right, t6._numbers(out.text), (question, out.text))  # noqa: SLF001

    def test_any_other_word_beside_it_is_named_and_gets_no_number(self) -> None:
        for question, word in _NAMED:
            out = self.engine.answer(question, "ann", conversation_id=question)
            self.assertIsNotNone(out.message_id, (question, out.text))
            self.assertIn(word, out.message, question)
            self.assertEqual([c.value for c in out.choices if "total amount" in c.value], [], question)


if __name__ == "__main__":
    unittest.main()
