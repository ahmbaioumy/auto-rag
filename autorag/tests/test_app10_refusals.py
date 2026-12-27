"""WO-join3-b3: four questions that must be refused, through the page, each with a next step (OWN-28)."""

from __future__ import annotations

import copy
import html
import sqlite3
import unittest

from autorag.tests import test_app6_integrated as base

_OR = "I can only combine these with 'and'. Please ask for one at a time."
_EACH = ("I can't tell which name belongs to which number. Please ask for one number at a time, "
         "or put the name after both numbers.")
_AVG = ("I can't average values that may already be averages, so I did not answer. Please ask for a total instead, "
        "or ask your administrator to set this number up as one total divided by another.")
_FILL = ("This number is set up to show a value even when there is no data, so I did not answer. Please ask for another number, "
         "or ask your administrator to remove the fill-in value from this measure.")


class RefusedQuestions(unittest.TestCase):
    def setUp(self) -> None:
        self.app = base._App(self)
        with sqlite3.connect(self.app.db) as conn:
            for column in ("channel TEXT", "segment TEXT", "units INTEGER", "daily_avg INTEGER"):
                conn.execute("ALTER TABLE sale ADD COLUMN " + column)
            conn.execute("UPDATE sale SET channel = CASE WHEN id % 2 = 0 THEN 'Online' ELSE 'Store' END, segment = CASE WHEN id % 3 = 0 THEN 'Retail' ELSE 'Bulk' END, "
                         "units = id % 7 + 1, daily_avg = id * 3")
        pack = copy.deepcopy(base._PACK)
        pack["standard_fields"]["units"] = {"type": "amount", "unit": "count", "additivity": "additive"}
        pack["standard_fields"]["daily_avg"] = {"type": "amount", "unit": "count", "additivity": "non_additive"}
        for ident, name, formula in (("TOTAL_UNITS", "total units", "SUM(units)"),
                                     ("AVG_AMOUNT", "average amount", "AVG(amount)"),
                                     ("AVG_DAILY", "average daily value", "AVG(daily_avg)"),
                                     ("FILLED_TOTAL", "filled total", "COALESCE(SUM(amount), 0)"),
                                     ("FILLED_SHARE", "filled share", "1 - COALESCE(SUM(units) / SUM(amount), 0)")):
            pack["kpis"].append({"id": ident, "name": name, "unit": "count", "formula": formula})
            pack["answerable_metrics"].append(ident)
        self.app.pack = pack
        self.app.build()
        self.app.confirm_review()
        _gate, _entry, answers = self.app.parts()
        self.client = self.app.web(answers)
        base._sign_in(self, self.client, "ann")

    def _value(self, sql: str) -> base.Decimal:
        with sqlite3.connect(self.app.db) as conn:
            return base.Decimal(str(conn.execute(sql).fetchone()[0]))

    def _last(self, question: str) -> str:
        return html.unescape(base._last_answer(base._ask(self, self.client, question)))

    def _refused(self, question: str, text: str) -> None:
        shown = self._last(question)
        self.assertIn(text, shown, question)
        self.assertNotIn('class="answer-text answer-number"', shown, question)
        self.assertNotIn('class="answer-table"', shown, question)

    def _answers(self, question: str, *values: base.Decimal) -> None:
        shown = self._last(question)
        for value in values:
            self.assertIn(value, base._numbers(shown), (question, shown))

    def test_or_between_members_is_not_read_as_and(self) -> None:
        for question in ("What is total amount Retail or Online?", "What is total amount for Retail or for Online?"):
            self._refused(question, _OR)
        self._answers("What is total amount Retail and Online?",
                      self._value("SELECT SUM(amount) FROM sale WHERE segment = 'Retail' AND channel = 'Online'"))

    def test_two_measures_with_their_own_member_are_refused(self) -> None:
        for question in ("What is total amount Retail and total units Online?", "What is total amount for Retail and total units?"):
            self._refused(question, _EACH)
        self._answers("What is total amount and total units for Retail?",
                      self._value("SELECT SUM(amount) FROM sale WHERE segment = 'Retail'"),
                      self._value("SELECT SUM(units) FROM sale WHERE segment = 'Retail'"))

    def test_an_average_of_stored_averages_is_refused(self) -> None:
        self._refused("What is average daily value?", _AVG)
        shown = self._last("What is average amount?")
        self.assertIn('class="answer-text answer-number"', shown)

    def test_a_filled_in_value_for_empty_data_is_refused(self) -> None:
        for question in ("What is filled total?", "What is filled share?"):
            self._refused(question, _FILL)
        self._answers("What is total amount?", self.app.total("sale", "amount"))


if __name__ == "__main__":
    unittest.main()
