"""run-ask-plan: the plans code writes for a question. A condition nothing expresses gives no reading; a column the person may
not see is not in the list and so can never be offered."""

from __future__ import annotations

import unittest

from autorag.engine import plan_way
from autorag.engine import question_plan as qp
from autorag.tests.test_question_plan import ENTRIES

WORDS = qp.words_of_the_app()


def _plans(question: str, entries=ENTRIES, values=()):
    return [form for form, _ in plan_way.candidates(question, entries, list(values), WORDS)]


class PlansByWords(unittest.TestCase):
    def test_a_question_said_another_way_is_read(self) -> None:
        first = _plans("What is the total invoice sales amount?")[0]
        self.assertEqual((first["operation"], first["column"]), ("sum", "Invoice.Total"))

    def test_a_condition_the_plan_cannot_express_gives_no_reading(self) -> None:
        for question in ("What is the total of unpaid invoices?", "How many invoices are late?",
                         "What is the total of invoices not in Canada?"):
            self.assertEqual(_plans(question, values=[("Invoice.Country", "Canada")]), [], question)

    def test_a_said_value_is_a_filter_and_a_split_without_a_column_gives_nothing(self) -> None:
        first = _plans("What is the total of invoices in Canada?", values=[("Invoice.Country", "Canada")])[0]
        self.assertEqual(first["filters"], [{"column": "Invoice.Country", "value": "Canada"}])
        self.assertEqual(_plans("What is the total of invoices for each planet?"), [])

    def test_a_column_cut_by_rights_is_never_offered(self) -> None:
        seen = [e for e in ENTRIES if e["id"] != "Invoice.Total"]
        self.assertNotIn("Invoice.Total", [f["column"] for f in _plans("What is the total invoice sales amount?", seen)])


if __name__ == "__main__":
    unittest.main()
