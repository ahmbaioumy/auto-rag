"""safe27 (emergency branch, only if the number repairs are not in; never merged with them): refusals through the page."""

from __future__ import annotations

import copy
import datetime as dt
import html
import sqlite3
import unittest

from autorag.tests import test_app6_integrated as base

_OPEN = "That period is not over yet, so I did not answer."
_FUTURE = "That period is in the future, so I did not answer."
_COVER = "I can't be sure the data covers that whole period, so I did not answer."
_EMPTY = "Some entries behind this number are empty"
_STOCK = "This is a stock figure, so it can only be shown for one day."


class SafeRefusals(unittest.TestCase):
    def setUp(self) -> None:
        self.app = base._App(self)
        today = dt.date.today()
        self.today = today
        with sqlite3.connect(self.app.db) as conn:
            conn.execute("CREATE TABLE visit (id INTEGER PRIMARY KEY, visit_date DATE, region TEXT, visits INTEGER, minutes INTEGER)")
            day, rows = dt.date(2026, 2, 1), []
            while day <= dt.date(2026, 5, 10):
                rows.append((len(rows) + 1, day.isoformat(), "Coast", 2, None if day == dt.date(2026, 4, 7) else 5))
                if day <= dt.date(2026, 3, 15):  # the Hills import stops in the middle of March
                    rows.append((len(rows) + 1, day.isoformat(), "Hills", 3, 4))
                day += dt.timedelta(days=1)
            rows.append((len(rows) + 1, (today + dt.timedelta(days=3)).isoformat(), "Booked", 7, 7))  # a row dated ahead
            conn.executemany("INSERT INTO visit VALUES (?, ?, ?, ?, ?)", rows)
            conn.execute("CREATE TABLE shelf (product INTEGER, day DATE, level INTEGER, PRIMARY KEY (product, day))")
            conn.executemany("INSERT INTO shelf VALUES (?, ?, ?)",
                             [(p, (dt.date(2026, 3, 1) + dt.timedelta(days=n)).isoformat(), 10 * p + n)
                              for p in (1, 2) for n in range(61)])
        pack = copy.deepcopy(base._PACK)
        for field in ("visits", "minutes"):
            pack["standard_fields"][field] = {"type": "amount", "unit": "count", "additivity": "additive"}
        pack["standard_fields"]["level"] = {"type": "amount", "unit": "count", "additivity": "semi_additive:last"}
        for ident, name, formula in (("VISITS", "total visits", "SUM(visits)"), ("MINUTES", "total minutes", "SUM(minutes)"),
                                     ("STOCK", "stock on hand", "SUM(level)")):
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

    def _answers(self, question: str, sql: str) -> None:
        shown = self._last(question)
        self.assertIn(self._value(sql), base._numbers(shown), (question, shown))

    def test_a_period_that_is_not_over_or_lies_ahead_is_refused(self) -> None:
        self._refused(f"What is total visits in {self.today.year}?", _OPEN)
        with sqlite3.connect(self.app.db) as conn:  # a row of today, only for this question (numbers are read live)
            conn.execute("INSERT INTO visit VALUES (9999, ?, 'Booked', 1, 1)", (self.today.isoformat(),))
        self._refused(f"What is total visits on {self.today.isoformat()}?", _OPEN)
        self._refused(f"What is total visits on {(self.today + dt.timedelta(days=3)).isoformat()}?", _FUTURE)

    def test_coverage_is_proven_with_the_filters_of_the_question(self) -> None:
        march = "visit_date >= '2026-03-01' AND visit_date < '2026-04-01'"
        self._answers("What is total visits in March 2026?", f"SELECT SUM(visits) FROM visit WHERE {march}")
        self._answers("What is total visits for Coast in March 2026?",
                      f"SELECT SUM(visits) FROM visit WHERE region = 'Coast' AND {march}")
        self._refused("What is total visits for Hills in March 2026?", _COVER)
        self._refused("What is total visits in May 2026?", _COVER)  # rows stop on 10 May
        self._refused("What is total visits in February 2025?", "MSG-SEM-15")  # no row at all: the old message

    def test_an_empty_input_value_in_the_rows_of_the_number_is_refused(self) -> None:
        self._refused("What is total minutes in April 2026?", _EMPTY)
        self._answers("What is total minutes in March 2026?",
                      "SELECT SUM(minutes) FROM visit WHERE visit_date >= '2026-03-01' AND visit_date < '2026-04-01'")
        self._answers("What is total visits in April 2026?",
                      "SELECT SUM(visits) FROM visit WHERE visit_date >= '2026-04-01' AND visit_date < '2026-05-01'")

    def test_a_stock_figure_needs_one_single_day(self) -> None:
        self._refused("What is stock on hand in March 2026?", _STOCK)
        self._refused("What is stock on hand?", _STOCK)
        self._answers("What is stock on hand on 2026-03-31?", "SELECT SUM(level) FROM shelf WHERE day = '2026-03-31'")


if __name__ == "__main__":
    unittest.main()
