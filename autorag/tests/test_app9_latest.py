"""WO-join3-b2/c: a latest/current/now question releases the newest day's value with that day named, or no number (through the
page); "so far" and "up to date" ask for everything until now and get no number without a period."""

from __future__ import annotations

import copy
import sqlite3
import unittest

from autorag.tests import test_app6_integrated as base

_TEXT = "I can&#x27;t work out the latest value yet. Please ask for a date or a month."
_WORDINGS = ("What is the latest total amount?", "What is the current total amount?", "What is total amount currently?",
             "What is total amount now?", "What is the newest total amount?", "What is the most recent total amount?",
             "What is total amount up to date?", "What is total amount at the moment?", "What is total amount so far?",
             "What is total amount live?", "total amount latest")
_RUNNING = ("What is total amount up to date?", "What is total amount so far?")
_LAST_DAY = "7 Apr 2026"


class LatestWithoutAPeriod(unittest.TestCase):
    def setUp(self) -> None:
        self.app = base._App(self)
        with sqlite3.connect(self.app.db) as conn:
            conn.execute("ALTER TABLE sale ADD COLUMN sale_date DATE")
            conn.execute("UPDATE sale SET sale_date = CASE WHEN id <= 12 THEN '2026-03-05' ELSE '2026-04-07' END")
            self.march = base.Decimal(conn.execute("SELECT SUM(amount) FROM sale WHERE sale_date < '2026-04-01'").fetchone()[0])
            self.april = base.Decimal(conn.execute("SELECT SUM(amount) FROM sale WHERE sale_date = '2026-04-07'").fetchone()[0])
        pack = copy.deepcopy(base._PACK)
        pack["kpis"].append({"id": "CURRENT_BALANCE", "name": "current balance", "unit": "count", "formula": "SUM(amount)"})
        pack["answerable_metrics"].append("CURRENT_BALANCE")
        self.app.pack = pack
        self.app.build()
        self.app.confirm_review()
        _gate, _entry, answers = self.app.parts()
        self.client = self.app.web(answers)
        self.all = self.app.total("sale", "amount")
        base._sign_in(self, self.client, "ann")

    def _last(self, question: str, conversation: str = "") -> str:
        return base._last_answer(base._ask(self, self.client, question, conversation))

    def _refused(self, question: str, shown: str) -> None:
        answer = shown[shown.find('class="turn-answer'):]
        self.assertNotIn(self.all, base._numbers(answer), (question, answer))
        self.assertNotIn(self.march, base._numbers(answer), (question, answer))
        self.assertIn('class="message-id"', answer, question)

    def _newest(self, question: str, shown: str) -> None:
        answer = shown[shown.find('class="turn-answer'):]
        self.assertNotIn(self.all, base._numbers(answer), (question, answer))
        self.assertNotIn(self.march, base._numbers(answer), (question, answer))
        self.assertIn(self.april, base._numbers(answer), (question, answer))
        self.assertIn(_LAST_DAY, answer, question)

    def test_every_wording_names_the_newest_day_or_releases_no_number(self) -> None:
        for question in _WORDINGS:
            with self.subTest(question=question):
                shown = self._last(question)
                if question in _RUNNING:
                    self._refused(question, shown)
                    self.assertNotIn(self.april, base._numbers(shown[shown.find('class="turn-answer'):]), question)
                    self.assertIn(_TEXT, shown)
                else:
                    self._newest(question, shown)
        self._refused("today", self._last("What is total amount today?"))

    def test_asked_again_and_reopened_it_keeps_the_day(self) -> None:
        first = base._ask(self, self.client, _WORDINGS[0])
        ident = base._conversation(first)
        self._newest(_WORDINGS[0], self._last(_WORDINGS[0], ident))
        page = base._reopen(self.client, ident)
        history = page[page.find('id="answer"'):]
        self.assertNotIn(self.all, base._numbers(history))
        self.assertIn(_LAST_DAY, history)

    def test_a_month_still_answers_also_beside_a_latest_word(self) -> None:
        for question in ("What is total amount in March 2026?", "What is the latest total amount in March 2026?",
                         "What is current balance in March 2026?"):
            with self.subTest(question=question):
                shown = self._last(question)
                self.assertIn(self.march, base._numbers(shown), shown)
        self.assertIn(self.all, base._numbers(self._last(base._AMOUNT_Q)))

    def test_a_measure_named_with_such_a_word_shows_the_newest_day(self) -> None:
        self._newest("current balance", self._last("What is current balance?"))


if __name__ == "__main__":
    unittest.main()
