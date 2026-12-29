"""run-ask-plan: the plans code writes for a question. A condition nothing expresses gives no reading; a column the person may
not see is not in the list and so can never be offered."""

from __future__ import annotations

import datetime as _dt
import unittest
from types import SimpleNamespace
from unittest import mock

from autorag.engine import answer_router as ar
from autorag.engine import generated_measures as gm
from autorag.engine import plan_way
from autorag.engine import question_plan as qp
from autorag.engine.answer_engine import Answer, AnswerEngine, Calculation
from autorag.tests.test_question_plan import ENTRIES

WORDS = qp.words_of_the_app()


def _listed(identifier: str) -> SimpleNamespace:
    """One entry of the whole catalogue as the engine holds it."""
    return SimpleNamespace(id=identifier, name=identifier, role="amount", names=())


def _plans(question: str, entries=ENTRIES, values=()):
    return [form for form, _ in plan_way.candidates(question, entries, list(values), WORDS)]


class PlansByWords(unittest.TestCase):
    def test_a_verb_is_never_dropped(self) -> None:
        from autorag.engine import plan_rules

        def form(column: str, **more):
            return {"operation": "rows", "column": column, "filters": [], "split": [], "year": 0, "month": 0, "top": 0, **more}

        # members who borrowed: the loans must be used, whatever the period; a second event is judged on its own
        self.assertEqual(plan_rules.unexplained_verbs("members borrowed in 2025", form("members", year=2025), LIBRARY),
                         ["borrowed"])
        self.assertEqual(plan_rules.unexplained_verbs("loans borrowed", form("loans"), LIBRARY), [])
        self.assertEqual(plan_rules.unexplained_verbs("loans borrowed and returned", form("loans"), LIBRARY), ["returned"])
        self.assertTrue(qp.unused("loans never borrowed", form("loans"), LIBRARY, WORDS))
        # a family with no table, date or value in the layer: the word is refused
        self.assertEqual(plan_rules.unexplained_verbs("members rented", form("members"), LIBRARY), ["rented"])
        self.assertEqual(plan_rules.undefined("members paid", LIBRARY, []), ["paid"])
        # two unrelated tables fit the family: ask
        two = [*LIBRARY, _entry("orders", "unknown", ["rows"], kind="table", date=""),
               _entry("sales", "unknown", ["rows"], kind="table", date="")]
        self.assertEqual(plan_rules.unexplained_verbs("orders bought", form("orders"), two), ["bought"])

    def test_no_split_that_nobody_asked_for(self) -> None:
        form = {"operation": "rows", "column": "loans", "filters": [], "split": ["members.card_type"], "year": 0,
                "month": 0, "top": 0}
        self.assertIn("split", qp.checks("How many gold loans did we have?", form, LIBRARY, WORDS))
        for asked in ("loans by card type", "loans for each card type", "which card type has the most loans"):
            self.assertNotIn("split", qp.checks(asked, form, LIBRARY, WORDS), asked)

    def test_counting_members_with_an_event_counts_the_event_keys(self) -> None:
        for question in ("How many members borrowed in 2025?", "How many members borrowed?"):
            found = plan_way.candidates(question, LIBRARY, [], WORDS)
            self.assertEqual([(f["operation"], f["column"]) for f, _ in found], [("different", "loans.member_id")], question)
        self.assertEqual(plan_way.candidates("How many members never borrowed?", LIBRARY, [], WORDS), [])

    def test_a_pure_verb_needs_both_linked_tables_when_both_are_named(self) -> None:
        from autorag.engine import plan_rules

        one = {"column": "loans", "filters": [], "split": []}
        self.assertEqual(plan_rules.unexplained_verbs("members have loans", one, LIBRARY), ["have"])
        both = {**one, "filters": [{"column": "members.card_type", "value": "Basic"}]}
        self.assertEqual(plan_rules.unexplained_verbs("members have loans", both, LIBRARY), [])
        self.assertIn("have", plan_rules.explained_verbs("members have loans", both, LIBRARY))

    def test_a_date_word_chooses_the_date_and_needs_a_period(self) -> None:
        from autorag.engine import plan_rules

        self.assertEqual(plan_rules.date_choice("loans returned in 2025", LIBRARY, "loans"), ("loans.returned_on", False))
        self.assertEqual(plan_rules.date_choice("loans in 2025", LIBRARY, "loans"), ("", False))
        self.assertEqual(plan_rules.date_choice("members borrowed", LIBRARY, "members"), ("", False))
        dated = {"operation": "rows", "column": "loans", "filters": [], "split": [], "year": 2025, "month": 0,
                 "date": "loans.returned_on"}
        self.assertFalse(plan_rules.date_problem("loans returned in 2025", dated, LIBRARY))
        self.assertEqual(plan_rules.unexplained_verbs("loans returned in 2025", dated, LIBRARY), [])
        self.assertTrue(plan_rules.date_problem("loans returned", {**dated, "year": 0}, LIBRARY))
        self.assertTrue(plan_rules.date_problem("loans returned in 2025", {**dated, "date": ""}, LIBRARY))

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

    def test_same_town_in_other_tables_produces_distinct_named_readings(self) -> None:
        entries = [
            _entry("visits", "unknown", ["rows"], kind="table"),
            _entry("people", "unknown", ["rows"], kind="table"),
            _entry("breweries", "unknown", ["rows"], kind="table"),
            _entry("people.town", "group", ["different"], group=True),
            _entry("breweries.town", "group", ["different"], group=True),
        ]
        readings = [form for form, _ in plan_way.candidates(
            "How many visits were in Boston?", entries,
            [("people.town", "Boston"), ("breweries.town", "Boston")], WORDS)]

        named = {qp.sentence(form, entries) for form in readings if form["column"] == "visits"}
        self.assertTrue(any("person town" in sentence.casefold() for sentence in named), named)
        self.assertTrue(any("brewery town" in sentence.casefold() for sentence in named), named)

    def test_every_filter_is_named_in_the_reading_sentence(self) -> None:
        form = {"operation": "rows", "column": "visits", "filters": [
            {"column": "people.town", "value": "Boston"},
            {"column": "breweries.town", "value": "Boston"}],
            "split": [], "year": 0, "month": 0, "top": 0}
        entries = [_entry("visits", "unknown", ["rows"], kind="table"),
                   _entry("people.town", "group", ["different"], group=True),
                   _entry("breweries.town", "group", ["different"], group=True)]

        sentence = qp.sentence(form, entries).casefold()
        self.assertIn("people", sentence)
        self.assertIn("breweries", sentence)
        self.assertEqual(sentence.count("boston"), 2)

    def test_a_column_cut_by_rights_is_never_offered(self) -> None:
        seen = [e for e in ENTRIES if e["id"] != "Invoice.Total"]
        self.assertNotIn("Invoice.Total", [f["column"] for f in _plans("What is the total invoice sales amount?", seen)])

    def test_fit_coverage_checks_every_required_entry(self) -> None:
        from autorag.engine import plan_list

        self.assertTrue(plan_list.covered(["Invoice.Total", "Invoice.Country"], ENTRIES))
        self.assertFalse(plan_list.covered(["Invoice.Total", "Missing.Column"], ENTRIES))

    def test_fit_reserves_value_columns_and_explicit_dependencies(self) -> None:
        from autorag.engine import plan_list

        fitted = plan_list.fit("total in Canada", ENTRIES, len, 5000,
                               values=[("Invoice.Country", "Canada")], required=["Invoice.Freight"])
        self.assertIsNotNone(fitted)
        self.assertTrue(plan_list.covered(["Invoice.Country", "Invoice.Freight", "Invoice"], fitted[1]))

    def test_fit_asks_back_when_an_unanchored_list_cannot_fit(self) -> None:
        from autorag.engine import plan_list

        self.assertIsNone(plan_list.fit("please", ENTRIES, len, 1))

    def test_legacy_fit_ignores_prompt_and_examples_when_list_fits(self) -> None:
        from autorag.engine import plan_list

        counted = []
        fitted = plan_list.fit("please", ENTRIES, lambda text: counted.append(text) or len(text), 5000)
        self.assertIsNotNone(fitted)
        self.assertEqual(counted[-1], fitted[0])
        self.assertNotIn("Examples from the selected list:", counted[-1])

    def test_legacy_fit_shortens_just_the_list_without_prompt(self) -> None:
        from autorag.engine import plan_list

        full = plan_list.fit("please", ENTRIES, len, 5000)
        listed = plan_list.fit("please", ENTRIES, len, len(full[0]) - 1)
        self.assertIsNotNone(listed)
        self.assertLess(len(listed[0]), len(full[0]))
        self.assertNotIn("Examples from the selected list:", listed[0])

    def test_examples_use_selected_entries_and_only_accepted_links(self) -> None:
        from autorag.engine import plan_list

        examples = plan_list.examples([
            _entry("sales", "unknown", ["rows"], kind="table", date=""),
            dict(_entry("sales.fee", "amount", ["sum"], date=""), parents=("regions",)),
            _entry("regions", "unknown", ["rows"], kind="table", date=""),
            _group("regions.name"),
        ])
        self.assertIn('"column":"sales.fee"', examples)
        self.assertIn('"split":["regions.name"]', examples)
        self.assertEqual(examples.count("QUESTION:"), 2)


def _entry(i, role, ops=(), group=False, kind="column", date="OrderDate"):
    table = i.split(".")[0]
    return {"id": i, "kind": kind, "table": table, "name": i.split(".")[-1], "role": role, "group": group,
            "operations": list(ops), "waiting": [], "meaning": "", "date": date}


SHOP = [
    _entry("orders", "unknown", ["rows"], kind="table"),
    _entry("orders.OrderDate", "date", ["last"]),
    _entry("orders.ShippedDate", "date", ["last"]),
    _entry("orders.ShipCountry", "group", ["different"], group=True),
    _entry("lines", "unknown", ["rows"], kind="table", date=""),
    dict(_entry("lines.Price", "amount", ["sum", "average", "largest"], date=""), parents=("orders",)),
]


class TheReviewRulings(unittest.TestCase):
    """PM ruling on review r8s, a to f."""

    def test_a_the_sentence_names_the_date_and_today(self) -> None:
        form = {"operation": "rows", "column": "orders", "filters": [], "split": [], "year": 2017, "month": 0, "top": 0}
        self.assertIn("by orderdate", qp.sentence(form, SHOP))
        self.assertIn("up to today", qp.sentence({**form, "year": 0}, SHOP))

    def test_a_date_verb_selects_that_column_in_the_plan(self) -> None:
        why: list = []
        found = plan_way.candidates("How many orders were shipped in 2017?", SHOP, [], WORDS, why)
        self.assertTrue(found)
        self.assertEqual(found[0][0]["date"], "orders.ShippedDate")
        self.assertIn("by shippeddate", qp.sentence(found[0][0], SHOP))

    def test_b_a_line_amount_says_so_and_is_never_offered_as_the_order(self) -> None:
        form = {"operation": "average", "column": "lines.Price", "filters": [], "split": [], "year": 0, "month": 0,
                "top": 0}
        self.assertIn("price of a line", qp.sentence(form, SHOP))
        first = _plans("What is the average order value?", SHOP)[0]  # never the line figure: the two steps
        self.assertEqual((first["column"], first["per"]), ("lines.Price", "orders"))


LIBRARY = [_entry("members", "unknown", ["rows"], kind="table", date=""),
           {**_entry("loans", "unknown", ["rows"], kind="table", date="loaned_on"),
            "parents": ("members",), "many": {"members": "loans.member_id"}},
           {**_entry("loans.member_id", "id", ["different"], date="loaned_on"), "parents": ("members",)},
           _entry("loans.loaned_on", "date", ["last"], date="loaned_on"),
           _entry("loans.returned_on", "date", ["last"], date="loaned_on"),
           _entry("members.card_type", "group", ["different"], group=True, date="")]


def _group(i):
    return dict(_entry(i, "group", ["different"], group=True, date=""))


def _child(i, role="amount", kind="column", parents=("orders",)):
    return dict(_entry(i, role, ["sum", "average", "smallest", "largest"], kind=kind, date=""), parents=parents,
                name=i.split(".")[-1].replace("*", " times "))


ORDERS = [
    _entry("orders", "unknown", ["rows"], kind="table", date=""),
    _entry("lines", "unknown", ["rows"], kind="table", date=""),
    _child("lines.price*quantity", kind="product"),
    _child("lines.price", "price_or_rate"),
    _entry("regions", "unknown", ["rows"], kind="table", date=""),
    _group("regions.name"),
]


class FaultsFromOutside(unittest.TestCase):
    def test_a_dropped_negated_restriction_is_not_accepted(self) -> None:
        form = {"operation": "sum", "column": "Invoice.Total", "filters": [], "split": [],
                "year": 0, "month": 0, "top": 0, "per": "none", "bindings": []}
        self.assertIsNone(plan_way.accepted("What is the total for invoices not in Canada?", form, ENTRIES, WORDS))

    def test_r9s_an_average_of_the_parent_thing_is_over_its_totals(self) -> None:
        for question in ("What is the average order value?", "What is the average value of an order?",
                         "What was the highest order total?", "What is the average amount per order?"):
            forms = _plans(question, ORDERS)
            self.assertTrue(forms, question)
            self.assertEqual({(f["column"], f.get("per")) for f in forms}, {("lines.price*quantity", "orders")}, question)
            self.assertIn("first added up for each orders", qp.sentence(forms[0], ORDERS))

    def test_r9s_the_models_line_average_gets_the_two_steps_or_is_rejected(self) -> None:
        line = {"operation": "average", "column": "lines.price*quantity", "filters": [], "split": [], "year": 0,
                "month": 0, "top": 0}
        form = dict(line)
        self.assertIsNotNone(plan_way.accepted("What is the average order value?", form, ORDERS, WORDS))
        self.assertEqual(form["per"], "orders")
        self.assertIsNone(plan_way.accepted("What is the average order value?", {**line, "column": "lines.price"},
                                            ORDERS, WORDS))

    def test_b1_which_group_had_the_highest_total_in_three_wordings(self) -> None:
        for question in ("Which region had the highest price quantity?", "Which region had the most price quantity?",
                         "Which region has the biggest price quantity?", "What region had the top price quantity?"):
            forms = _plans(question, ORDERS)
            self.assertTrue(forms, question)
            self.assertEqual((forms[0]["operation"], forms[0]["split"], forms[0]["top"]), ("sum", ["regions.name"], 1),
                             question)

    def test_b2_total_with_two_amounts_is_asked_back(self) -> None:
        entries = [_entry("bills", "unknown", ["rows"], kind="table", date=""),
                   _child("bills.net", parents=()), _child("bills.gross", parents=())]
        self.assertEqual({f["column"] for f in _plans("What is the total?", entries)}, {"bills.net", "bills.gross"})


class ReadingsThatGaveAnotherNumber(unittest.TestCase):
    def test_the_largest_payment_is_no_group_of_payments(self) -> None:
        entries = [dict(_entry("payment", "unknown", ["rows"], kind="table", date=""), group=True),
                   _entry("payment.amount", "amount", ["sum", "average", "smallest", "largest"], date="")]
        first = _plans("What was the largest single payment?", entries)[0]
        self.assertEqual((first["operation"], first["column"], first["split"]), ("largest", "payment.amount", []))

    def test_the_highest_total_is_the_largest_value(self) -> None:
        entries = [_entry("Invoice", "unknown", ["rows"], kind="table", date=""),
                   _entry("Invoice.Total", "amount", ["sum", "average", "smallest", "largest"], date="")]
        entries[0]["group"] = True  # a thing without a name is named by its number
        first = _plans("What was the highest invoice total?", entries)[0]
        self.assertEqual((first["operation"], first["column"], first["split"], first["top"]), ("largest", "Invoice.Total", [], 0))

    def test_a_price_in_each_group_is_no_total_of_lines(self) -> None:
        entries = [_entry("track", "unknown", ["rows"], kind="table"), _entry("track.UnitPrice", "amount", ("avg", "max")),
                   _child("line.UnitPrice*Quantity", kind="product", parents=("track",))]
        entries[1]["parents"] = entries[0]["parents"] = ()
        self.assertEqual(plan_way._per("What is the average track price in each genre?", entries, WORDS), "")

    def test_the_payments_per_customer_are_no_totals_per_customer(self) -> None:
        entries = [_entry("customer", "unknown", ["rows"], kind="table"), _entry("payment", "unknown", ["rows"], kind="table"), _child("payment.amount", parents=("customer",))]
        entries[0]["parents"], entries[1]["parents"] = (), ("customer",)
        self.assertEqual(plan_way._per("What is the average payment per customer?", entries, WORDS), "")
        self.assertEqual(plan_way._per("What is the average amount per customer?", entries, WORDS), "customer")


class FollowUpRulings(unittest.TestCase):
    def test_confirmed_context_survives_reading_until_a_new_confirmation(self) -> None:
        from autorag.engine import followup

        engine = SimpleNamespace(_service=SimpleNamespace(engine_setting=lambda section, key: "on"))
        way = plan_way.PlanWay(engine)
        confirmed = followup.Confirmed({}, "ann", "c", "m", _dt.datetime(2026, 1, 15))
        way._confirmed[("ann", "c")] = confirmed
        self.assertIs(way.take_confirmed("ann", "c"), confirmed)
        self.assertIs(way.take_confirmed("ann", "c"), confirmed)

    def test_a_period_from_today_is_read_as_real_dates(self) -> None:
        today = _dt.date(2026, 1, 15)
        self.assertEqual(plan_way.dated("total sales last year", today, first=True), "total sales in 2025")
        self.assertEqual(plan_way.dated("and for last month?", today, first=False), "and in December 2025?")
        self.assertEqual(plan_way.dated("and the month before?", today, first=False), "and the month before?")

    def test_what_no_reading_expresses_has_its_own_reason(self) -> None:
        self.assertEqual(plan_way._cannot("total sales without Canada", WORDS), "PLAN-SAY-NO-EXCLUDE")
        self.assertEqual(plan_way._cannot("the five smallest countries", WORDS), "PLAN-SAY-NO-BOTTOM")
        self.assertEqual(plan_way._cannot("the lowest total", WORDS), "")

    def test_only_one_thing_said_letter_for_letter_needs_no_click(self) -> None:
        entries = [{"id": "Invoice.Country", "name": "Country"}]
        last = {"operation": "sum", "column": "Invoice.Total", "filters": [{"column": "Invoice.Country", "value": "USA"}],
                "split": [], "year": 2013, "month": 3, "top": 0}
        year = {**last, "year": 2012}
        self.assertTrue(plan_way._letter_for_letter("and in 2012?", last, year, entries))
        self.assertFalse(plan_way._letter_for_letter("and the year before?", last, year, entries))
        other = {**last, "filters": [{"column": "Invoice.Country", "value": "Canada"}]}
        self.assertTrue(plan_way._letter_for_letter("what about Canada?", last, other, entries))
        self.assertFalse(plan_way._letter_for_letter("Canada in 2012", last, {**other, "year": 2012}, entries))
        self.assertTrue(plan_way._letter_for_letter("by country", last, {**last, "split": ["Invoice.Country"]}, entries))


class WordsAlone(unittest.TestCase):
    def test_units_on_order_are_not_units_sold(self) -> None:
        entries = [_entry("products", "unknown", ["rows"], kind="table", date=""),
                   dict(_entry("products.UnitsOnOrder", "quantity", ["sum"], date=""), name="units on order")]
        self.assertEqual(plan_way.candidates("How many units were sold?", entries, [], WORDS), [])


def _linked(*columns):
    """Customers and their invoices; parents and "many" as the product makes them from the layer's links."""
    entries = [_entry("customer", "unknown", ["rows"], kind="table", date=""),
               _entry("invoice", "unknown", ["rows"], kind="table", date=""),
               _group("customer.country")]
    entries += [_entry(f"invoice.{c}", "id", ["different"], date="") for c in columns]
    links = [SimpleNamespace(kind=gm.LINK, table="invoice", column=c, to="customer.id", count="many-to-one", state="sure",
                             accepted=True, private=False, child_table="invoice", parent_table="customer") for c in columns]
    catalogue = SimpleNamespace(layer=links, model=SimpleNamespace(links=links))
    return plan_way.PlanWay._with_many(catalogue, plan_way.PlanWay._with_parents(catalogue, entries))


class DifferentThings(unittest.TestCase):
    def test_different_things_are_the_records_of_their_table(self) -> None:
        forms = _plans("How many different customers?", _linked("CustomerId"))
        self.assertEqual({(f["operation"], f["column"]) for f in forms}, {("rows", "customer")})
        forms = _plans("How many different countries?", _linked("CustomerId"))
        self.assertEqual({(f["operation"], f["column"]) for f in forms}, {("different", "customer.country")})

    def test_different_things_that_have_records_are_counted_over_the_link(self) -> None:
        for question in ("How many different customers have an invoice?", "How many different customers placed invoices?"):
            forms = _plans(question, _linked("CustomerId"))
            self.assertEqual({(f["operation"], f["column"]) for f in forms}, {("different", "invoice.CustomerId")}, question)
        model = {"operation": "rows", "column": "customer", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        self.assertIsNone(plan_way.accepted("How many different customers have an invoice?", model, _linked("CustomerId"),
                                            WORDS))

    def test_never_all_things_and_never_one_of_two_links(self) -> None:
        for question in ("How many different customers have no invoice?", "How many different customers have one invoice?",
                         "How many different customers have not placed an invoice?"):
            self.assertEqual(_plans(question, _linked("CustomerId")), [], question)
        self.assertEqual(_plans("How many different customers have an invoice?", _linked("BuyerId", "PayerId")), [])


class _Offer(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = [dict(e) for e in ENTRIES]
        self.catalogue = SimpleNamespace(entries=(_listed("v1"),), source_id="s", model_fingerprint="m1",
                                         model=SimpleNamespace(tables=(), measures=(), dimensions=()))
        self.access = ("role", 1)
        self.hidden: tuple = ()
        engine = SimpleNamespace(
            _tls=SimpleNamespace(), catalogue_now=lambda: self.catalogue, _wall=lambda: _dt.datetime(2026, 1, 15),
            _service=SimpleNamespace(engine_setting=lambda section, key: {
                "question_plan_choices": 3, "release_records_max": 10,
                "missing_right_reason": False}.get(key, WORDS)),
            _click_refuses=lambda button, pid: False, _ask_back=SimpleNamespace(_access=lambda pid: self.access, _members=lambda pid: ()),
            _gate=SimpleNamespace(check=lambda pid, paths: SimpleNamespace(allowed=True)),
            _hidden=lambda: self.hidden, _hidden_now_pass=lambda out: out, _worded=lambda out: out,
            _record=lambda *a, **k: None, _clean=lambda w: w,
            calculate=lambda form, pid: self.fail("a number was asked for"))
        self.way = plan_way.PlanWay(engine)
        for target, name, value in ((self.way, "_listing", lambda c, p: self.entries),
                                    (self.way, "_computes", lambda f, p: None),
                                    (self.way, "_everything", lambda c: self.entries),
                                    (plan_way.cg, "prepare", lambda *a, **k: SimpleNamespace(columns=()))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def offer(self):
        return self.way.offer("What is the total invoice sales amount?", "ann", "c")


class TheOfferStaysTrue(_Offer):
    def test_blocked_figure_does_not_fall_back_to_counting_its_table(self) -> None:
        rule = SimpleNamespace(why="waits", word="sales", operation="sum", target={"name": "Sales"},
                               figures=frozenset({"Invoice.Total"}), allowed=frozenset())
        with mock.patch.object(plan_way.plan_rules, "no_substitute", return_value=rule):
            out = self.offer()
        self.assertFalse(out.choices if out else ())

    def test_c_a_changed_catalogue_offers_again_and_gives_no_number(self) -> None:
        button = self.offer().choices[0].value
        self.catalogue.entries = (_listed("v2"),)
        again = self.way.clicked(button, "ann", "c")
        self.assertEqual(again.message_id, plan_way.ASK)

    def test_a_figure_without_the_right_is_not_replaced_by_another(self) -> None:
        everything = list(self.entries)
        self.way._everything = lambda catalogue: everything
        self.entries = [e for e in everything if e["id"] != "Invoice.Total"]
        out = self.offer()
        self.assertFalse(out.choices if out else ())

    def test_d_a_hidden_name_is_on_no_button(self) -> None:
        self.hidden = ("Total",)
        out = self.offer()
        self.assertNotIn("Total", " ".join(c.value for c in (out.choices if out else ())))


class TheModelReads(_Offer):
    def setUp(self) -> None:
        super().setUp()
        settings = {"question_plan_choices": 3, "release_records_max": 10, "question_plan_thinking": "automatic",
                    "question_plan_ai_seconds": 1, "question_plan_think_seconds": 1, "question_plan_ai_tokens": 1, "question_plan_think_tokens": 1,
                    "question_plan_limits": {"year_first": 2000, "year_last": 2030, "most_filters": 1, "most_splits": 1,
                                             "most_unknown": 1, "value_length": 9, "top_most": 9,
                                             "most_bindings": 1}, "question_plan_list_tokens": 5000}
        self.way.engine._service = SimpleNamespace(engine_setting=lambda s, k: settings.get(k, WORDS),
                                                   load_prompt=lambda key: "whole sentence prompt" if key == "read_whole_prompt" else "read")
        self.thought: list = []
        self.systems: list[str] = []
        good = {"operation": "sum", "column": "Invoice.Freight", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        forms = {False: good, True: good}

        def plan_form(question, principal_id, **more):
            self.thought.append(more["think"])
            self.systems.append(more["system_prompt"])
            return forms[more["think"]]

        self.way.engine._tls.planner = SimpleNamespace(plan_form=plan_form, count_tokens=len)

    def _ai_reading(self, question: str):
        """The step that asks the AI; `offer` takes it only where the code way offers nothing."""
        return self.way._offer(question, "ann", "c", "", again=False, without=())

    def test_the_first_plan_is_never_thought_about_and_the_model_stands_first(self) -> None:
        out = self._ai_reading("What is the total freight?")
        self.assertEqual(self.thought, [False])
        self.assertIn("Freight", out.choices[0].value)

    def test_disabled_whole_sentence_keeps_the_old_prompt_and_no_examples(self) -> None:
        self._ai_reading("What is the total freight?")
        self.assertTrue(self.systems[0].startswith("read\n"))
        self.assertNotIn("Examples from the selected list:", self.systems[0])

    def test_a_late_model_leaves_the_readings_written_by_code(self) -> None:
        self.way.engine._tls.planner = SimpleNamespace(plan_form=lambda *a, **k: None, count_tokens=len)
        self.assertIn("Total", self.offer().choices[0].value)

    def _whole_sentence(self, rewrite, one_reader="ask"):
        settings = {"read_whole_sentence": "on", "one_reader": one_reader, "second_reading": "always",
                    "whole_sentence_call_seconds": 12, "whole_sentence_deadline_seconds": 30,
                    "whole_sentence_rewrite_tokens": 128, "whole_sentence_rewrite_chars": 300,
                    "whole_sentence_direct_tokens": 256, "question_plan_choices": 3,
                    "release_records_max": 10, "question_plan_thinking": "automatic",
                    "question_plan_ai_seconds": 12, "question_plan_think_seconds": 12,
                    "question_plan_ai_tokens": 256, "question_plan_think_tokens": 1,
                    "question_plan_limits": {"year_first": 2000, "year_last": 2030, "most_filters": 1,
                                             "most_splits": 1, "most_unknown": 1, "value_length": 60,
                                             "top_most": 9, "most_bindings": 6},
                    "question_plan_list_tokens": 1800, "whole_sentence_list_tokens": 3500}
        self.way.engine._service = SimpleNamespace(engine_setting=lambda s, k: settings.get(k, WORDS),
                                                   load_prompt=lambda key: "whole sentence prompt" if key == "read_whole_prompt" else "read")
        direct = {"operation": "sum", "column": "Invoice.Freight", "filters": [], "split": [],
                  "year": 0, "month": 0, "top": 0, "bindings": [], "words_not_understood": []}
        calls = []
        systems = []

        def plan_form(question, principal_id, **more):
            calls.append(more["schema"])
            systems.append(more["system_prompt"])
            if "anyOf" in more["schema"]:
                return direct
            return None if rewrite is None else {"question": rewrite}

        self.way.engine._tls.planner = SimpleNamespace(plan_form=plan_form, count_tokens=len)
        typed, real = "What is the total freight?", plan_way.candidates
        # the two readers are asked when code alone does not read the question exactly: code reads nothing of the typed one
        with mock.patch.object(plan_way, "candidates", side_effect=lambda q, *a, **k: [] if q == typed else real(q, *a, **k)):
            out = self.way.offer(typed, "ann", "c")
        return out, calls, systems

    def test_whole_sentence_requires_and_runs_both_readers(self) -> None:
        out, calls, systems = self._whole_sentence("What is the total of freight?")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(out.choices), 2)  # one reading and "None of these"
        self.assertTrue(systems[0].startswith("whole sentence prompt\n"))
        self.assertIn("Examples from the selected list:", systems[0])

    def test_whole_sentence_does_not_accept_a_surviving_reader_silently(self) -> None:
        out, calls, _ = self._whole_sentence(None)
        self.assertEqual(len(calls), 2)
        self.assertFalse(out.choices)

    def test_whole_sentence_card_fallback_still_requires_a_click(self) -> None:
        out, calls, _ = self._whole_sentence(None, one_reader="card")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(out.choices), 2)  # one reading and "None of these"

    def test_whole_sentence_different_valid_readings_make_choice_card(self) -> None:
        out, _, _ = self._whole_sentence("What is the total of freight?")
        self.assertEqual(len(out.choices), 2)  # one reading and "None of these"
        self.assertFalse(any("preferred" in choice.value.casefold() for choice in out.choices))

    def test_disabled_whole_sentence_uses_old_prompt_and_token_limit(self) -> None:
        from pathlib import Path
        prompt = Path("autorag/config/prompts/question_plan.md").read_text(encoding="utf-8")
        config = Path("autorag/config/g1_config.yaml").read_text(encoding="utf-8")
        self.assertIn("You turn one question about a company database into a query plan.", prompt)
        self.assertIn("question_plan_list_tokens: 5000", config)
        self.assertIn("whole_sentence_list_tokens: 3500", config)

    def test_code_readings_are_preserved_when_whole_sentence_is_enabled(self) -> None:
        settings = {"read_whole_sentence": "on", "question_plan_choices": 3, "release_records_max": 10}
        self.way.engine._service = SimpleNamespace(engine_setting=lambda section, key: settings.get(key, WORDS))
        self.way.engine._tls.planner = None
        with mock.patch.object(plan_way, "candidates", return_value=[({"operation": "sum", "column": "Invoice.Freight",
                "filters": [], "split": [], "year": 0, "month": 0, "top": 0}, ())]) as generated:
            out = self.way.offer("What is the total freight?", "ann", "c")
        self.assertTrue(generated.called)
        self.assertTrue(out.choices)

    def test_model_unavailable_falls_back_to_code_plans(self) -> None:
        settings = {"read_whole_sentence": "on", "question_plan_choices": 3, "release_records_max": 10}
        self.way.engine._service = SimpleNamespace(engine_setting=lambda section, key: settings.get(key, WORDS))
        self.way.engine._tls.planner = None
        out = self.way.offer("What is the total freight?", "ann", "c")
        self.assertTrue(out.choices)

    def test_words_not_understood_ignores_fillers_but_reports_other_words(self) -> None:
        from autorag.engine import plan_rules
        form = {"operation": "sum", "column": "Invoice.Freight", "filters": [], "split": [],
                "year": 0, "month": 0, "top": 0, "words_not_understood": ["please"]}
        self.assertEqual(plan_rules.validate_reading("Please total freight", form, ENTRIES, [], WORDS), ())
        form["words_not_understood"] = ["often"]
        self.assertIn("often", plan_rules.unaccounted_words("How often freight", form, ENTRIES, WORDS))

    def test_known_reader_reason_survives_failed_second_reading(self) -> None:
        rule = SimpleNamespace(why="waits", word="freight", operation="sum", target={"name": "Freight"},
                               figures=frozenset({"Invoice.Freight"}), allowed=frozenset())
        with mock.patch.object(plan_way.plan_rules, "no_substitute", return_value=rule):
            out = self.offer()
        self.assertEqual(out.message_id, "PLAN-SAY-NOT-CONFIRMED")

    def test_allowed_is_checked_for_plain_and_grouped_table_counts(self) -> None:
        from autorag.engine import plan_rules
        self.assertIsNone(plan_rules.no_substitute("How many customers?", ENTRIES, ENTRIES, WORDS))
        self.assertIsNone(plan_rules.no_substitute("How many customers by country?", ENTRIES, ENTRIES, WORDS))


class OneReleaseForAllParts(unittest.TestCase):
    def test_f_rights_that_changed_between_the_parts_give_no_number(self) -> None:
        answer = Answer(ar.METRIC, text="1")
        engine = SimpleNamespace(_ask_back=SimpleNamespace(_access=lambda pid: 2), _record=lambda *a, **k: None,
                                 _gate=SimpleNamespace(check=lambda p, r: SimpleNamespace(allowed=True)))
        out = AnswerEngine._one_release(engine, Calculation(answer, ((("a",), 1),), ""), 1, "ann", ())
        self.assertEqual(out.answer.message_id, "PLAN-SAY-CHANGED")
        self.assertEqual(out.rows, ())


if __name__ == "__main__":
    unittest.main()
