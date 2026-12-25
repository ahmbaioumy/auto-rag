"""join3 e-final2 S9: a "latest / now / current" number whose newest day is older than today carries one fixed sentence right at the
number, on every path that shows it: sum, breakdown, stock, the reopened conversation and "how I got this". The clock is fixed; the
demo company's data ends on 30 June 2026."""

from __future__ import annotations

import datetime as dt
import re
import unittest

from autorag.tests import test_app6_integrated as ti
from autorag.tests.test_server_statements import DemoCompany
from autorag.ui.server import create_app
from fastapi.testclient import TestClient

_SENTENCE = "Newest day in the data: 30 June 2026. This is not today&#x27;s figure."
_OLD_DAY = (
    "What is total sales on the latest day?",  # sum
    "What is total sales by shop on the latest day?",  # breakdown
    "What is the latest stock on hand?",  # stock
    "What is the current total sales?",
    "What is total sales now?",
)
_NO_WARNING = "What is total sales in March 2025?"
# the sentence stands directly after the number (one value) or after the table (several values)
_AT_THE_NUMBER = re.compile(r'class="(?:number-value">[^<]*</span></p>|answer-table">.*?</table></div>)'
                            r'<p class="notice day-notice">' + re.escape(_SENTENCE) + "</p>", re.S)


class OldDayNotice(unittest.TestCase):
    def test_a_number_of_an_old_newest_day_says_so_at_the_number(self) -> None:
        company = DemoCompany(self)
        hidden, connector = company.build()
        for today, warned in ((dt.date(2026, 12, 25), True), (dt.date(2026, 6, 30), False)):
            answers = company.answers(connector, hidden, today=lambda day=today: day)
            app = create_app(company.svc, company.auth, company.auth.codec, answers)
            app.state.bound_port = 8000
            client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
            ti._sign_in(self, client, "ann")  # noqa: SLF001
            questions = _OLD_DAY if warned else _OLD_DAY[:3]
            for question in (*questions, _NO_WARNING):
                with self.subTest(today=today.isoformat(), question=question):
                    page = ti._ask(self, client, question)  # noqa: SLF001
                    turn = ti._last_answer(page)  # noqa: SLF001
                    self.assertIn('class="turn-answer card result"', turn)
                    again = ti._last_answer(ti._reopen(client, ti._conversation(page)))  # noqa: SLF001
                    for shown in (turn, again):
                        if warned and question != _NO_WARNING:
                            self.assertRegex(shown, _AT_THE_NUMBER)
                            self.assertEqual(shown.count(_SENTENCE), 2, "at the number and in how I got this")
                            self.assertIn(_SENTENCE, shown.split("<summary>")[-1])
                        else:
                            self.assertNotIn("day-notice", shown)


if __name__ == "__main__":
    unittest.main()
