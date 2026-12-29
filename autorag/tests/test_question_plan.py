"""run-form3: the sentence for the click is written by code from the checked plan (every wrong part must be readable in it), and
the core, not the model, says which words of the question are used."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from autorag.engine import question_plan as qp
from autorag.engine.plan_way import _tied, _told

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
    def test_typed_filter_shows_stored_value_and_type(self) -> None:
        form = {**RIGHT, "filters": [{"column": "Invoice.Country", "value": "Canada", "op": "=",
                                      "kind": "number", "raw": "12"}]}
        said = qp.plan_words(form, ENTRIES)
        self.assertIn("stored as 12", said)
        self.assertIn("type number", said)

    def test_date_column_is_a_checked_optional_plan_field(self) -> None:
        from autorag.engine import catalogue as cg, generated_measures as gm

        chosen = cg.read_plan({"operation": "rows", "column": "loans", "date": "loans.returned_on"})
        self.assertEqual(chosen.date_column, "loans.returned_on")
        self.assertEqual(cg.read_plan({"operation": "rows", "column": "loans"}).date_column, "")
        entries = [{"id": "loans", "name": "Loans", "table": "loans", "kind": gm.TABLE, "role": gm.R_UNKNOWN,
                    "date": "created_on", "operations": [gm.ROWS], "waiting": [], "parents": []},
                   {"id": "loans.created_on", "name": "Created on", "table": "loans", "kind": gm.COLUMN,
                    "role": gm.R_DATE, "date": "created_on", "operations": [gm.OP_LAST], "waiting": [], "parents": []},
                   {"id": "loans.returned_on", "name": "Returned on", "table": "loans", "kind": gm.COLUMN,
                    "role": gm.R_DATE, "date": "created_on", "operations": [gm.OP_LAST], "waiting": [], "parents": []}]
        dated = {"operation": gm.ROWS, "column": "loans", "filters": [], "split": [], "year": 2025,
                 "month": 0, "top": 0, "date": "loans.returned_on"}
        self.assertIn("Returned on", qp.plan_words(dated, entries))
        with self.assertRaises(cg.Refused):
            cg.read_plan({"operation": "rows", "column": "loans", "date": 4})

    def test_ten_wrong_plans_are_each_visible_as_wrong(self) -> None:
        right = qp.sentence(RIGHT, ENTRIES)
        for part in ("total", "Canada", "country", "March 2012"):
            self.assertIn(part, right)
        seen = {right}
        for name, change in WRONG.items():
            said = qp.sentence({**RIGHT, **change}, ENTRIES)
            self.assertNotIn(said, seen, name)
            seen.add(said)
        self.assertEqual(len(seen), len(WRONG) + 1)

    def test_every_button_of_a_card_reads_differently_and_loses_nothing(self) -> None:
        forms = {qp.plan_words({**RIGHT, **change}, ENTRIES): {**RIGHT, **change} for change in ({}, *WRONG.values())}
        labels, common = qp.buttons(forms, ENTRIES)
        self.assertEqual(len(set(labels)), len(forms))
        for label, form in zip(labels, forms.values()):
            said = f"{label} {common}"
            self.assertIn(str(form["year"] or "all dates"), said)
            for part in form["filters"]:
                self.assertIn(part["value"], said)

    def test_lines_are_a_whole_question_and_labelled_facts(self) -> None:
        entries = [{**ENTRIES[0], "name": "orders"}, {**ENTRIES[3], "name": "region"},
                   {**ENTRIES[1], "name": "amount"},
                   {"id": "Invoice.CustomerId", "kind": "column", "table": "Invoice", "name": "Customer ID", "role": "id",
                    "group": True, "operations": ["different"], "waiting": [], "meaning": "", "date": "InvoiceDate"},
                   {**ENTRIES[0], "id": "Customer", "table": "Customer", "name": "Customers", "date": ""}]
        base = {"operation": "rows", "column": "Invoice", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        ask = lambda **change: qp.lines({**base, **change}, entries)
        self.assertEqual(ask(), ("How many orders are there?",
                                 ("Period: all dates up to today (by invoice date)",)))
        self.assertEqual(ask(split=["Invoice.Country"])[0], "How many orders are there per region?")
        self.assertEqual(ask(split=["Invoice.Country"], top=5)[0], "Which 5 regions have the most orders?")
        self.assertEqual(ask(operation="sum", column="Invoice.Total", year=2012),
                         ("What is the total amount of all orders?", ("Period: 2012 (by invoice date)",)))
        self.assertEqual(ask(operation="average", column="Invoice.Total")[0], "What is the average amount of an order?")
        self.assertEqual(ask(operation="different", column="Invoice.CustomerId")[0],
                         "How many different customers are there in orders?")
        two = ask(filters=[{"column": "Invoice.Country", "value": v} for v in ("West", "North")])
        self.assertIn("Filter: region is West, region is North", two[1])
        told = qp.lines({**base, "split": ["Invoice.Country"]}, entries, told=True)[0]
        self.assertEqual(told, "I counted: orders per region.")
        self.assertNotIn("Right?", told)
        tie = qp.lines({**base, "split": ["Invoice.Country"], "top": 1}, entries, told=True, tied=4)[0]
        self.assertEqual(tie, "4 regions share the most orders.")
        out = SimpleNamespace(answer_notes=(SimpleNamespace(kind="tie", values=(("count", 4), ("top", 1))),))
        above = _told({**base, "split": ["Invoice.Country"], "top": 1}, entries, "", _tied(out))
        self.assertEqual(above.splitlines()[0], tie)
        priced = [*entries, {"id": "Invoice.Total*Quantity", "kind": "column", "table": "Invoice", "name": "x"}]
        self.assertIn("price of one piece (amount)", qp.lines({**base, "operation": "sum", "column": "Invoice.Total"},
                                                              priced, told=True)[0])

    def test_an_identifying_column_is_named_by_the_things_it_points_to(self) -> None:
        entries = [{**ENTRIES[0], "id": "Customer", "table": "Customer", "name": "Customers"},
                   {**ENTRIES[3], "id": "Invoice.CustomerId", "name": "Customer ID", "role": "id"},
                   {**ENTRIES[3], "id": "Invoice.City", "name": "Customer City"}]
        self.assertEqual(qp.said_name("Invoice.CustomerId", entries), "customers")
        self.assertEqual(qp.said_name("Invoice.City", entries), "Customer City")

    def test_a_button_without_a_sentence_keeps_its_old_text(self) -> None:
        split = {**RIGHT, "split": ["Invoice.City"], "top": 1}
        forms = {qp.plan_words(f, ENTRIES): f for f in ({**split, "operation": "largest"}, {**split, "operation": "smallest"})}
        labels, _ = qp.buttons(forms, ENTRIES)
        self.assertTrue(labels[0].startswith("Which city has the largest total of one invoice"), labels)
        self.assertEqual(labels[1], list(forms)[1] + "; Tied places are all shown")
        self.assertEqual(qp.took("Total", "total"), "")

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


class WholeSentenceContracts(unittest.TestCase):
    def test_filter_collision_requires_the_exact_value_as_a_whole_word(self) -> None:
        plan = {**RIGHT, "filters": [{"column": "Invoice.Country", "value": "Art"}]}
        self.assertIn("value", qp.checks("What was the total at the start?", plan, ENTRIES, WORDS))

    def test_reader_filter_must_match_authorised_column_and_value(self) -> None:
        from autorag.engine import plan_rules

        plan = {**RIGHT, "filters": [{"column": "Invoice.Country", "value": "Art"}]}
        self.assertIn("filter", plan_rules.validate_reading("What was the total at the start?", plan, ENTRIES,
                                                              [("Invoice.Country", "Art")], WORDS))
        self.assertIn("filter", plan_rules.validate_reading("What was the total in Canada?", RIGHT, ENTRIES,
                                                              [("Invoice.City", "Canada")], WORDS))

    def test_two_readers_inventing_the_same_filter_are_both_rejected(self) -> None:
        from autorag.engine import plan_rules

        wrong = {**RIGHT, "filters": [{"column": "Invoice.Country", "value": "all"}]}
        for _ in range(2):
            self.assertIn("filter", plan_rules.validate_reading("Show all invoice totals", wrong, ENTRIES,
                                                                  [], WORDS))

    def test_declared_unaccounted_phrase_prevents_a_card(self) -> None:
        from autorag.engine import plan_rules

        plan = {**RIGHT, "words_not_understood": ["rake in"]}
        self.assertIn("unused", plan_rules.validate_reading("How much did invoices rake in?", plan, ENTRIES,
                                                              [], WORDS))

    def test_shared_validation_allows_an_inherited_filter_only_from_the_confirmed_form(self) -> None:
        from autorag.engine import plan_rules

        inherited = {**RIGHT, "year": 2012}
        self.assertEqual(plan_rules.validate_reading("and in 2012", inherited, ENTRIES, [], WORDS,
                                                     context={"inherited_form": RIGHT}), ())
        self.assertIn("filter", plan_rules.validate_reading("and in 2012", inherited, ENTRIES, [], WORDS))

    def test_reader_comparison_keeps_same_named_groups_from_distinct_tables(self) -> None:
        from autorag.engine import plan_rules

        entries = [*ENTRIES, {**ENTRIES[3], "id": "Place.Country", "table": "Place"}]
        left = {**RIGHT, "split": ["Invoice.Country"]}
        right = {**RIGHT, "split": ["Place.Country"]}
        self.assertFalse(plan_rules.same_to_read(left, right, entries))


WORDS = qp.words_of_the_app()

if __name__ == "__main__":
    unittest.main()
