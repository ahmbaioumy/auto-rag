"""run-followup: a new sentence after a CONFIRMED plan (`followup.read`). Pure: plans over three practice databases, no
database, page or model. A question that is complete by itself never takes over anything."""

from __future__ import annotations

import datetime as dt
import unittest

from autorag.engine import followup as fu
from autorag.engine import question_plan as qp
from autorag.engine.config import ConfigService

_NOW = dt.datetime(2026, 12, 26, 9, 0)


def _table(identifier: str, name: str, date: str = "") -> dict:
    return {"id": identifier, "kind": "table", "table": identifier, "name": name, "meaning": "", "role": "table",
            "operations": ["rows", "share"], "waiting": [], "group": False, "date": date}


def _column(identifier: str, name: str, role: str, date: str = "") -> dict:
    group = role == "group"
    operations = ["different"] if group else ["sum", "average", "smallest", "largest"]
    return {"id": identifier, "kind": "column", "table": identifier.split(".")[0], "name": name, "meaning": "", "role": role,
            "operations": operations, "waiting": [], "group": group, "date": date}


CHINOOK = [_table("Invoice", "Invoice", "InvoiceDate"), _column("Invoice.Total", "Total", "amount", "InvoiceDate"),
           _column("Invoice.BillingCountry", "Billing Country", "group", "InvoiceDate"),
           _column("Invoice.BillingCity", "Billing City", "group", "InvoiceDate"),
           _table("Customer", "Customer"), _column("Customer.Country", "Country", "group"),
           _table("Track", "Track"), _column("Track.Milliseconds", "Milliseconds", "quantity"),
           _table("Genre", "Genre"), _column("Genre.Name", "Name", "group")]
NORTHWIND = [_table("Orders", "Orders", "OrderDate"), _column("Orders.Freight", "Freight", "amount", "OrderDate"),
             _column("Orders.ShipCountry", "Ship Country", "group", "OrderDate"),
             _table("Products", "Products"), _column("Products.UnitPrice", "Unit Price", "price_or_rate"),
             _table("Customers", "Customers"), _column("Customers.Country", "Country", "group"),
             _table("Categories", "Categories"), _column("Categories.CategoryName", "Category Name", "group")]
SAKILA = [_table("payment", "payment", "payment_date"), _column("payment.amount", "amount", "amount", "payment_date"),
          _table("rental", "rental", "rental_date"), _table("film", "film"), _column("film.rating", "rating", "group"),
          _column("film.rental_rate", "rental rate", "price_or_rate"), _table("customer", "customer"),
          _table("country", "country"), _column("country.country", "country", "group"),
          _table("category", "category"), _column("category.name", "name", "group")]
DATABASES = {"chinook": CHINOOK, "northwind": NORTHWIND, "sakila": SAKILA}
INVENTED = [_table("visits", "visits"), _column("visits.person_id", "person id", "quantity"),
            _table("people", "people"), _column("people.town", "town", "group"),
            _table("breweries", "breweries"), _column("breweries.town", "town", "group")]
DATABASES["invented"] = INVENTED
VALUES = {
    "chinook": [("Invoice.BillingCountry", "USA"), ("Customer.Country", "USA"), ("Invoice.BillingCountry", "Canada"),
                ("Customer.Country", "Canada"), ("Invoice.BillingCountry", "Brazil"), ("Invoice.BillingCity", "Paris"),
                ("Genre.Name", "Rock"), ("Genre.Name", "Jazz"), ("Invoice.BillingCity", "Boston")],
    "northwind": [("Orders.ShipCountry", "Germany"), ("Customers.Country", "Germany"), ("Orders.ShipCountry", "France"),
                  ("Categories.CategoryName", "Beverages")],
    "sakila": [("film.rating", "PG"), ("country.country", "Canada"), ("country.country", "India"),
               ("category.name", "Action")],
    "invented": [("people.town", "Sacramento"), ("people.town", "Boston"), ("breweries.town", "Boston")],
}


def plan(operation: str, column: str, filters: tuple = (), split: tuple = (), year: int = 0, month: int = 0,
         top: int = 0) -> dict:
    return {"operation": operation, "column": column, "filters": [{"column": c, "value": v} for c, v in filters],
            "split": list(split), "year": year, "month": month, "top": top, "words_not_understood": [], "sure": "no"}


SALES = plan("sum", "Invoice.Total", year=2013)
SALES_USA = plan("sum", "Invoice.Total", (("Invoice.BillingCountry", "USA"),), year=2013, month=3)
BY_COUNTRY = plan("sum", "Invoice.Total", split=("Invoice.BillingCountry",), year=2013)
INVOICES = plan("rows", "Invoice", (("Invoice.BillingCountry", "USA"),), year=2012)
AVERAGE = plan("average", "Invoice.Total", year=2012)
FREIGHT = plan("sum", "Orders.Freight", (("Orders.ShipCountry", "Germany"),), year=1997)
PAYMENTS = plan("sum", "payment.amount", split=("country.country",), year=2005, top=5)
FILMS = plan("rows", "film", (("film.rating", "PG"),))


def read(database: str, last: dict | None, sentence: str, *, age: int = 1, principal: str = "ann", talk: str = "c1",
         mark: str = "m1", entries: list | None = None, whole: bool = False) -> fu.Follow:
    values = [(c, v) for c, v in VALUES[database] if v.casefold() in sentence.casefold()]
    confirmed = None if last is None else fu.Confirmed(last, "ann", "c1", "m1", _NOW - dt.timedelta(minutes=age))
    service = ConfigService()
    return fu.read(confirmed, sentence, principal_id=principal, conversation_id=talk, mark=mark, now=_NOW,
                   entries=DATABASES[database] if entries is None else entries, values=values,
                   words=qp.words_of_the_app(service), settings=service.engine_setting("answer", "followup"), whole=whole)


FOLLOW_UPS = [
    ("chinook", SALES, "and in 2012?", dict(SALES, year=2012)),
    ("chinook", SALES, "What about 2012?", dict(SALES, year=2012)),
    ("chinook", SALES_USA, "and in 2012?", dict(SALES_USA, year=2012)),
    ("chinook", SALES_USA, "and in April?", dict(SALES_USA, month=4)),
    ("chinook", SALES_USA, "and April 2011", dict(SALES_USA, year=2011, month=4)),
    ("chinook", SALES, "and the year before?", dict(SALES, year=2012)),
    ("chinook", SALES, "and the year after?", dict(SALES, year=2014)),
    ("chinook", SALES_USA, "and the month before?", dict(SALES_USA, month=2)),
    ("chinook", plan("sum", "Invoice.Total", year=2013, month=1), "and the previous month?",
     plan("sum", "Invoice.Total", year=2012, month=12)),
    ("chinook", SALES_USA, "and for all dates?", dict(SALES_USA, year=0, month=0)),
    ("chinook", SALES, "only USA", plan("sum", "Invoice.Total", (("Invoice.BillingCountry", "USA"),), year=2013)),
    ("chinook", SALES_USA, "and Canada?",
     plan("sum", "Invoice.Total", (("Invoice.BillingCountry", "Canada"),), year=2013, month=3)),
    ("chinook", SALES_USA, "only Paris", plan(
        "sum", "Invoice.Total", (("Invoice.BillingCountry", "USA"), ("Invoice.BillingCity", "Paris")), year=2013, month=3)),
    ("chinook", SALES_USA, "and in Boston?", plan(
        "sum", "Invoice.Total", (("Invoice.BillingCountry", "USA"), ("Invoice.BillingCity", "Boston")), year=2013, month=3)),
    ("invented", plan("rows", "visits", (("people.town", "Sacramento"),)), "and in Boston?",
     plan("rows", "visits", (("people.town", "Boston"),))),
    ("chinook", SALES, "per month", dict(SALES, split=["month"])),
    ("chinook", SALES, "and per month?", dict(SALES, split=["month"])),
    ("chinook", SALES, "by billing city", dict(SALES, split=["Invoice.BillingCity"])),
    ("chinook", BY_COUNTRY, "per month", dict(BY_COUNTRY, split=["month"])),
    ("chinook", BY_COUNTRY, "the five biggest", dict(BY_COUNTRY, top=5)),
    ("chinook", BY_COUNTRY, "only the top 3", dict(BY_COUNTRY, top=3)),
    ("chinook", SALES, "average instead", dict(SALES, operation="average")),
    ("chinook", SALES, "and the largest?", dict(SALES, operation="largest")),
    ("chinook", AVERAGE, "total?", dict(AVERAGE, operation="sum")),
    ("chinook", BY_COUNTRY, "total?", dict(BY_COUNTRY, split=[])),
    ("chinook", INVOICES, "what about customers?", plan("rows", "Customer", (("Invoice.BillingCountry", "USA"),), year=2012)),
    ("chinook", INVOICES, "the same for tracks", plan("rows", "Track", (("Invoice.BillingCountry", "USA"),), year=2012)),
    ("chinook", INVOICES, "and Canada?", plan("rows", "Invoice", (("Invoice.BillingCountry", "Canada"),), year=2012)),
    ("northwind", FREIGHT, "and France?", plan("sum", "Orders.Freight", (("Orders.ShipCountry", "France"),), year=1997)),
    ("northwind", FREIGHT, "what about 1998?", dict(FREIGHT, year=1998)),
    ("northwind", FREIGHT, "average instead", dict(FREIGHT, operation="average")),
    ("northwind", FREIGHT, "and per month?", dict(FREIGHT, split=["month"])),
    ("northwind", plan("rows", "Orders", (("Orders.ShipCountry", "Germany"),), year=1997), "what about products?",
     plan("rows", "Products", (("Orders.ShipCountry", "Germany"),), year=1997)),
    ("sakila", PAYMENTS, "and in 2006?", dict(PAYMENTS, year=2006)),
    ("sakila", PAYMENTS, "only the top 10", dict(PAYMENTS, top=10)),
    ("sakila", PAYMENTS, "per month", dict(PAYMENTS, split=["month"])),
    ("sakila", FILMS, "what about rentals?", plan("rows", "rental", (("film.rating", "PG"),))),
]

# each is a question of its own: nothing of the last plan may come with it
COMPLETE = [
    ("chinook", "How many customers are there?"), ("chinook", "What is the total of invoices?"),
    ("chinook", "What is the average invoice total?"), ("chinook", "total sales in 2012"),
    ("chinook", "sales per month"), ("chinook", "the five biggest customers"), ("chinook", "Show me the tracks"),
    ("chinook", "and how many customers are there?"), ("chinook", "Which genre has the most tracks?"),
    ("chinook", "invoices in USA"), ("chinook", "List the genres"), ("chinook", "number of invoices per billing country"),
    ("chinook", "What was the revenue in March 2013?"), ("chinook", "customers in Canada"),
    ("northwind", "How much freight was there in 1997?"), ("northwind", "freight by ship country"),
    ("northwind", "What are the products?"), ("northwind", "top 5 categories by freight"),
    ("sakila", "How many films are there?"), ("sakila", "payments per country"),
    ("sakila", "What is the average rental rate?"), ("sakila", "films rated PG"),
    ("chinook", "invoices"), ("chinook", "hello"), ("northwind", "What did Germany buy in 1998?"),
    ("chinook", "How did we do in 2012?"), ("chinook", "Is Rock bigger than Jazz?"),
]

# (database, last plan, sentence, words that must be named)
UNCLEAR = [
    ("chinook", SALES, "without Brazil", "without"), ("chinook", SALES, "and except USA", "except"),
    ("chinook", SALES, "excluding Canada", "excluding"), ("chinook", SALES, "not USA", "not"),
    ("chinook", SALES, "and only paid", "paid"), ("chinook", SALES, "and for Germany?", "Germany"),
    ("chinook", SALES, "what about suppliers?", "suppliers"), ("chinook", SALES, "and last year?", "last year"),
    ("chinook", SALES, "and this month?", "this month"), ("chinook", SALES, "and between 2011 and 2012", "2011"),
    ("chinook", SALES, "and USA or Canada", "Canada"), ("chinook", SALES, "and April 2011 and May", "May"),
    ("chinook", plan("sum", "Invoice.Total"), "and the year before?", "year before"),
    ("chinook", plan("sum", "Invoice.Total"), "and in March?", "March"),
    ("chinook", SALES, "the five biggest", "five biggest"), ("chinook", BY_COUNTRY, "only the five smallest", "smallest"),
    ("chinook", SALES, "and in 2013?", "2013"), ("chinook", SALES, "total?", "total"),
    ("chinook", INVOICES, "average instead", "average"), ("chinook", SALES, "and 42", "42"),
    ("chinook", SALES, "and in USD", "USD"), ("sakila", PAYMENTS, "only my country", "my"),
    ("sakila", FILMS, "per month", "month"),
    ("northwind", FREIGHT, "what about orders?", "orders"),  # a sum, and a table has no sum: which figure?
]


class FollowUpTests(unittest.TestCase):
    def test_year_only_patch_preserves_the_confirmed_figure_filters_and_grouping(self) -> None:
        last = plan("sum", "Invoice.Total", (("Invoice.BillingCountry", "USA"),),
                    split=("Invoice.BillingCity",), year=2013)
        out = read("chinook", last, "and in 2012?")
        self.assertEqual(out.kind, fu.PLAN)
        self.assertEqual(out.form["year"], 2012)
        self.assertEqual(out.form["column"], "Invoice.Total")
        self.assertEqual(out.form["filters"], last["filters"])
        self.assertEqual(out.form["split"], last["split"])

    def test_follow_up_cannot_drop_count_semantics_when_the_counted_thing_changes(self) -> None:
        last = {**plan("rows", "Invoice", year=2012), "counts": "things", "of": "Invoice"}
        out = read("chinook", last, "and tracks?", whole=True)
        self.assertEqual(out.kind, fu.UNCLEAR)
        self.assertIsNone(out.form)

    def test_a_follow_up_changes_what_it_says_and_keeps_the_rest(self) -> None:
        for database, last, sentence, expected in FOLLOW_UPS:
            with self.subTest(sentence=sentence, database=database):
                out = read(database, last, sentence)
                self.assertEqual((out.kind, out.form), (fu.PLAN, expected), out)

    def test_a_complete_question_takes_over_nothing(self) -> None:
        last = {"chinook": SALES_USA, "northwind": FREIGHT, "sakila": PAYMENTS}
        for database, sentence in COMPLETE:
            with self.subTest(sentence=sentence):
                out = read(database, last[database], sentence)
                self.assertEqual((out.kind, out.form, out.kept), (fu.NEW, None, ()), out)

    def test_what_cannot_be_applied_is_named_and_no_plan_is_made(self) -> None:
        for database, last, sentence, word in UNCLEAR:
            with self.subTest(sentence=sentence):
                out = read(database, last, sentence)
                self.assertEqual((out.kind, out.form), (fu.UNCLEAR, None), out)
                self.assertIn(word.casefold(), " ".join(out.words).casefold(), out)
                self.assertIn(word.casefold(), out.said.casefold(), out)

    def test_nothing_is_taken_over_without_its_context(self) -> None:
        cases = {"no last plan": read("chinook", None, "and in 2012?"),
                 "another user": read("chinook", SALES, "and in 2012?", principal="bob"),
                 "another conversation": read("chinook", SALES, "and in 2012?", talk="c2"),
                 "after a new Build": read("chinook", SALES, "and in 2012?", mark="m2"),
                 "too long ago": read("chinook", SALES, "and in 2012?", age=31),
                 "a right was taken away": read("chinook", SALES_USA, "and in 2012?",
                                                entries=[e for e in CHINOOK if e["id"] != "Invoice.BillingCountry"])}
        for name, out in cases.items():
            with self.subTest(name):
                self.assertEqual((out.kind, out.form), (fu.NEW, None), out)
        # whole sentence reading on: the same person in the same conversation is asked back instead
        stale = {"after a new Build": read("chinook", SALES, "and in 2012?", mark="m2", whole=True),
                 "too long ago": read("chinook", SALES, "and in 2012?", age=31, whole=True),
                 "a right was taken away": read("chinook", SALES_USA, "and in 2012?", whole=True,
                                                entries=[e for e in CHINOOK if e["id"] != "Invoice.BillingCountry"])}
        for name, out in stale.items():
            with self.subTest(name):
                self.assertEqual((out.kind, out.form), (fu.UNCLEAR, None), out)
        self.assertEqual(read("chinook", SALES, "and in 2012?", age=29).kind, fu.PLAN)

    def test_the_sentence_is_whole_and_names_what_was_kept(self) -> None:
        out = read("chinook", SALES_USA, "and in 2012?")
        self.assertEqual(out.kept, ("the sum of Total of Invoice", "USA", "March"))
        self.assertEqual(out.said, qp.sentence(out.form, CHINOOK)
                         + " Kept from before: the sum of Total of Invoice, USA, March.")
        out = read("chinook", SALES, "only USA")
        self.assertEqual(out.kept, ("the sum of Total of Invoice", "2013"))
        out = read("chinook", BY_COUNTRY, "the five biggest")
        self.assertEqual(out.kept, ("the sum of Total of Invoice", "2013", "for each Billing Country of Invoice"))


if __name__ == "__main__":
    unittest.main()
