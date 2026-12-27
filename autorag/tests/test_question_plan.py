"""run-form3: the sentence for the click is written by code from the checked plan (every wrong part must be readable in it), and
the core, not the model, says which words of the question are used."""

from __future__ import annotations

import unittest

from autorag.engine import question_plan as qp

ENTRIES = [
    {"id": "Invoice", "kind": "table", "table": "Invoice", "name": "Invoice", "role": "unknown", "group": False,
     "operations": ["rows"], "waiting": [], "meaning": "", "date": "InvoiceDate"},
    {"id": "Invoice.Total", "kind": "column", "table": "Invoice", "name": "Total", "role": "amount", "group": False,
     "operations": ["sum", "average"], "waiting": [], "meaning": "", "date": "InvoiceDate"},
    {"id": "Invoice.Freight", "kind": "column", "table": "Invoice", "name": "Freight", "role": "amount", "group": False,
     "operations": ["sum"], "waiting": [], "meaning": "", "date": "InvoiceDate"},
    {"id": "Invoice.Country", "kind": "column", "table": "Invoice", "name": "Country", "role": "group", "group": True,
     "operations": ["different"], "waiting": [], "meaning": "", "date": "InvoiceDate"},
    {"id": "Invoice.City", "kind": "column", "table": "Invoice", "name": "City", "role": "group", "group": True,
     "operations": ["different"], "waiting": [], "meaning": "", "date": "InvoiceDate"},
]
RIGHT = {"operation": "sum", "column": "Invoice.Total", "filters": [{"column": "Invoice.Country", "value": "Canada"}],
         "split": [], "year": 2012, "month": 3, "top": 0, "words_not_understood": [], "sure": "yes"}
WRONG = {
    "operation": {"operation": "average"},
    "column": {"column": "Invoice.Freight"},
    "value": {"filters": [{"column": "Invoice.Country", "value": "Brazil"}]},
    "filter column": {"filters": [{"column": "Invoice.City", "value": "Canada"}]},
    "missing filter": {"filters": []},
    "wrong year": {"year": 2013},
    "wrong month": {"month": 4},
    "no period": {"year": 0, "month": 0},
    "extra split": {"split": ["Invoice.City"]},
    "top": {"split": ["Invoice.City"], "top": 5},
}


class TheSentenceShowsEveryPartOfThePlan(unittest.TestCase):
    def test_ten_wrong_plans_are_each_visible_as_wrong(self) -> None:
        right = qp.sentence(RIGHT, ENTRIES)
        for part in ("Total", "Canada", "Country", "March 2012"):
            self.assertIn(part, right)
        seen = {right}
        for name, change in WRONG.items():
            said = qp.sentence({**RIGHT, **change}, ENTRIES)
            self.assertNotIn(said, seen, name)
            seen.add(said)
        self.assertEqual(len(seen), len(WRONG) + 1)

    def test_words_not_used_are_named(self) -> None:
        self.assertIn("unpaid", qp.sentence(RIGHT, ENTRIES, unused=("unpaid",)))


class TheCoreSaysWhichWordsAreUsed(unittest.TestCase):
    def test_where_the_data_is_kept_is_no_condition(self) -> None:
        words = {**WORDS, "containers": ["database"]}
        table = ENTRIES[0]["table"]
        plain = "Total invoices in March 2012"
        before = qp.unused(plain, RIGHT, ENTRIES, words)
        self.assertEqual(qp.unused(plain + f" in our {table} database", RIGHT, ENTRIES, words), before)
        self.assertEqual(qp.unused(plain + " in the database", RIGHT, ENTRIES, words), before)
        self.assertIn("london", " ".join(qp.unused(plain + " in the London database", RIGHT, ENTRIES, words)).casefold())

    def test_a_word_no_part_of_the_plan_accounts_for_is_left_over(self) -> None:
        question = "What was the total of unpaid invoices in Canada in March 2012?"
        self.assertEqual(qp.unused(question, RIGHT, ENTRIES, WORDS), ("unpaid",))
        self.assertEqual(qp.unused(question.replace("unpaid ", ""), RIGHT, ENTRIES, WORDS), ())

    def test_the_model_cannot_claim_a_word_and_a_dropped_filter_is_seen(self) -> None:
        plan = {**RIGHT, "filters": []}
        self.assertIn("Canada", qp.unused("Total invoices in Canada in March 2012", plan, ENTRIES, WORDS))

    def test_checks_fire_on_a_wrong_operation_period_and_an_invented_value(self) -> None:
        question = "What was the average invoice total in Canada in March 2012?"
        self.assertIn("operation", qp.checks(question, RIGHT, ENTRIES, WORDS))
        self.assertIn("period", qp.checks(question, {**RIGHT, "operation": "average", "year": 2011}, ENTRIES, WORDS))
        invented = {**RIGHT, "filters": [{"column": "Invoice.Country", "value": "Brazil"}]}
        self.assertIn("value", qp.checks(question, invented, ENTRIES, WORDS))
        self.assertEqual(qp.checks(question, {**RIGHT, "operation": "average"}, ENTRIES, WORDS), [])

    def test_words_that_only_say_the_data_holds_something(self) -> None:
        form = {**RIGHT, "operation": "rows", "column": "Invoice", "filters": [], "year": 0, "month": 0}
        for question in ("How many invoices are recorded?", "How many invoices are stored in the system?",
                         "How many invoices happened?", "How many invoices do we have in our catalog?"):
            self.assertEqual(qp.unused(question, form, ENTRIES, WORDS), (), question)
        self.assertEqual(qp.unused("How many invoices are not recorded?", form, ENTRIES, WORDS), ("not",))
        self.assertIn("Berlin", qp.unused("How many invoices are stored in Berlin?", form, ENTRIES, WORDS))
        self.assertIn("yesterday", qp.unused("How many invoices happened yesterday?", form, ENTRIES, WORDS))

    def test_a_name_of_the_data_or_a_stored_value_comes_first(self) -> None:
        form = {**RIGHT, "operation": "rows", "column": "Invoice", "filters": [], "year": 0, "month": 0}
        column = dict(ENTRIES[3], id="Invoice.Recorded", name="Recorded")
        self.assertIn("recorded", qp.unused("How many invoices are recorded?", form, [*ENTRIES, column], WORDS))
        status = dict(ENTRIES[3], said_values=("Listed",))
        self.assertIn("listed", qp.unused("How many invoices are listed?", form, [*ENTRIES[:3], status], WORDS))

    def test_row_words_after_the_name_of_the_table(self) -> None:
        form = {**RIGHT, "operation": "rows", "column": "Invoice", "filters": [], "year": 0, "month": 0}
        for question in ("How many invoice rows?", "How many invoice lines?"):
            self.assertEqual(qp.unused(question, form, ENTRIES, WORDS), (), question)
        self.assertIn("lines", qp.unused("How many lines?", form, ENTRIES, WORDS))
        lines = dict(ENTRIES[0], id="InvoiceLine", table="InvoiceLine", name="invoice line", many={"Invoice": "x"})
        self.assertIn("lines", qp.unused("How many invoice lines?", form, [*ENTRIES, lines], WORDS))
        below = dict(lines, id="payment", table="payment", name="payment")  # records below invoices: "items" may mean them
        self.assertIn("items", qp.unused("How many invoice items?", form, [*ENTRIES, below], WORDS))


WORDS = qp.words_of_the_app()

if __name__ == "__main__":
    unittest.main()
