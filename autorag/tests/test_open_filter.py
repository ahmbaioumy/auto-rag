"""filter31: "filter by any open value": a text value of a linked table, a TRUE/FALSE column, a number column.

Two invented databases (drinks, library). Every expected number comes from handwritten SQL on the same file. A question is
answered at once or after one press on a button; a wrong number is the only failure that counts, a refusal is told apart."""

from __future__ import annotations

import re
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import catalogue as cg
from autorag.engine import open_filter
from autorag.engine.config import ConfigService
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_LINES = ("Sodas", "Juices", "Waters", "Teas")


def _drinks(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE categories (category_id INTEGER PRIMARY KEY, category_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO categories VALUES (?, ?)", list(enumerate(_LINES, 1)))
        conn.execute("CREATE TABLE brands (brand_id INTEGER PRIMARY KEY, brand_name TEXT NOT NULL, "
                     "category_id INTEGER NOT NULL REFERENCES categories(category_id), caffeinated BOOLEAN NOT NULL, bottled BOOLEAN NOT NULL, "
                     "stock_count INTEGER NOT NULL, honey TEXT NOT NULL, available_in_cans TEXT NOT NULL)")
        conn.executemany("INSERT INTO brands VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         [(i, f"Brand {i:02d}", i % 4 + 1, i % 3 == 0, i % 5 < 3, (i * 37) % 211, "TRUE" if i % 7 < 2 else "FALSE",
                           "TRUE" if i % 4 < 1 else "FALSE") for i in range(1, 61)])
        conn.execute("CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(brand_id), "
                     "quantity INTEGER NOT NULL, stars INTEGER NOT NULL)")
        conn.executemany("INSERT INTO sales VALUES (?, ?, ?, ?)",
                         [(i, (i * 7) % 60 + 1, i % 9 + 1, (i * 3) % 5 + 1) for i in range(1, 401)])
    return path


def _library(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE categories (category_id INTEGER PRIMARY KEY, category_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO categories VALUES (?, ?)", [(1, "Poetry"), (2, "Travel"), (3, "Cooking"), (4, "History")])
        conn.execute("CREATE TABLE books (book_id INTEGER PRIMARY KEY, title TEXT NOT NULL, "
                     "category_id INTEGER NOT NULL REFERENCES categories(category_id), illustrated BOOLEAN NOT NULL, pages INTEGER NOT NULL)")
        conn.executemany("INSERT INTO books VALUES (?, ?, ?, ?, ?)",
                         [(i, f"Title {i:03d}", i % 4 + 1, i % 2, 40 + (i * 53) % 600) for i in range(1, 91)])
        conn.execute("CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES books(book_id), "
                     "days INTEGER NOT NULL)")
        conn.executemany("INSERT INTO loans VALUES (?, ?, ?)", [(i, (i * 11) % 90 + 1, i % 21 + 1) for i in range(1, 301)])
    return path


class AYearIsThePeriod(unittest.TestCase):
    def test_a_year_after_a_period_word_is_no_column_value(self) -> None:
        words = ConfigService().engine_setting("answer", "question_plan_words")
        def said(question: str) -> list[str]:
            return [n for n, _ in open_filter._said_number(question, open_filter._tokens(question), {"sold", "order"}, words)]  # noqa: SLF001
        self.assertEqual(said("how many sales were sold in 2026"), [])
        self.assertEqual(said("how many were ordered in march 2015, orders in 2015"), [])
        self.assertEqual(said("how much was sold 7"), ["7"])


class _Base(unittest.TestCase):
    make: Any = None

    def setUp(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        world.db = self.make(world.root / "open.sqlite")
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg = world.svc.load()
        world.hidden = ()
        self.world = world
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        world.build()
        self.engine = world.engine(self.auth)

    def number(self, question: str, sql: str) -> None:
        """The answer, or the one after the first button that carries the number; never another number."""
        want = self.world.sql(sql)
        out = self.engine.answer(question, "ann", conversation_id="c", without_ai=True)
        seen = [(out.message_id, out.message, out.text, [c.value for c in out.choices])]
        if not out.choices and _figures(out):
            self.assertEqual(_figures(out), [want], seen)
            return
        got = []
        for choice in out.choices:
            self.engine.answer(question, "ann", conversation_id="c", without_ai=True)
            pressed = self.engine.answer(choice.value, "ann", conversation_id="c", without_ai=True)
            got.append((choice.value, _figures(pressed), pressed.message))
        self.assertIn([want], [figures for _, figures, _ in got], (seen, got))

    def refused(self, question: str) -> None:
        """A comparison is not read yet: no number, neither at once nor behind a button."""
        out = self.engine.answer(question, "ann", conversation_id="c", without_ai=True)
        self.assertEqual(_figures(out), [], out.text)
        for choice in out.choices:
            self.engine.answer(question, "ann", conversation_id="c", without_ai=True)
            pressed = self.engine.answer(choice.value, "ann", conversation_id="c", without_ai=True)
            self.assertEqual(_figures(pressed), [], (choice.value, pressed.text))


_NO = object()


def _form(column: str, *filters: tuple[str, str, str], operation: str = "rows", **extra: Any) -> dict[str, Any]:
    return {"operation": operation, "column": column, "filters": [{"column": c, "op": o, "value": v} for c, o, v in filters], **extra}


def _figures(out: Any) -> list[Decimal]:
    """The figure of a released number answer: the number behind the last colon of its first line."""
    if out.message_id or not out.text:
        return []
    found = re.findall(r":\s*([\d,]+(?:\.\d+)?)", out.text.splitlines()[0])
    return [Decimal(found[-1].replace(",", ""))] if found else []


class _Calls(_Base):
    """The calculation the AI calls as a tool: a filter is column + comparison + value."""

    def calc(self, form: dict[str, Any], sql: str, *said: str) -> None:
        out = self.engine.calculate(form, "ann").answer
        self.assertEqual(_figures(out), [self.world.sql(sql)], (out.message_id, out.message, out.text))
        for words in said:
            self.assertIn(words, str(out.filters))

    def no(self, form: dict[str, Any]) -> None:
        try:
            out = self.engine.calculate(form, "ann").answer
        except cg.Refused:
            return
        self.assertEqual(_figures(out), [], out.text)


class CalculationTest(_Calls):
    make = staticmethod(_drinks)

    def test_every_comparison_on_a_number(self) -> None:
        for op, sign in (("=", "="), ("!=", "<>"), ("<", "<"), ("<=", "<="), (">", ">"), (">=", ">=")):
            self.calc(_form("brands", ("brands.stock_count", op, "74")), f"SELECT COUNT(*) FROM brands WHERE stock_count{sign}74")

    def test_the_comparison_is_said(self) -> None:
        self.calc(_form("brands", ("brands.stock_count", ">", "100")), "SELECT COUNT(*) FROM brands WHERE stock_count>100", "> 100")

    def test_linked_number_and_linked_text_over_two_links(self) -> None:
        self.calc(_form("sales.quantity", ("brands.stock_count", ">=", "100"), ("categories.category_name", "!=", "juices"),
                        operation="sum"),
                  "SELECT SUM(s.quantity) FROM sales s JOIN brands b USING(brand_id) JOIN categories l USING(category_id) "
                  "WHERE b.stock_count>=100 AND l.category_name<>'Juices'")

    def test_true_false_and_stored_text(self) -> None:
        self.calc(_form("brands", ("brands.caffeinated", "=", "true"), ("brands.honey", "=", "false")),
                  "SELECT COUNT(*) FROM brands WHERE caffeinated=1 AND honey='FALSE'")
        self.calc(_form("brands", ("brands.caffeinated", "!=", "yes")), "SELECT COUNT(*) FROM brands WHERE caffeinated<>1")

    def test_the_same_value_with_another_comparison_is_another_figure(self) -> None:
        for op in ("=", ">", "=", "<"):
            self.calc(_form("sales", ("sales.stars", op, "3")), f"SELECT COUNT(*) FROM sales WHERE stars{op}3")

    def test_a_filter_is_never_dropped(self) -> None:
        good = {"column": "brands.stock_count", "value": "74"}
        for bad in ({"operator": ">"}, {"op": "like"}, {"op": None}, {"op": ["<"]}):
            self.no({**_form("brands"), "filters": [{**good, **bad}]})
        self.no({**_form("brands"), "where": "stock_count > 74"})
        for column, op, value in (("brands.stock_count", ">", "many"), ("brands.brand_name", ">", "Brand 01"),
                                  ("categories.category_name", ">", "Juices"), ("categories.category_name", "!=", "Wine"),
                                  ("brands.caffeinated", ">", "true"), ("brands.unknown", "=", "1"),
                                  ("sales.quantity", ">", "3")):  # a record below the counted one would repeat rows
            self.no(_form("brands", (column, op, value)))

    def test_a_column_this_person_may_not_see(self) -> None:
        self.world.hidden = ("stock_count",)
        self.world.build()
        self.engine = self.world.engine(self.auth)
        self.no(_form("brands", ("brands.stock_count", ">", "74")))


class DrinksTest(_Base):
    make = staticmethod(_drinks)

    def test_text_of_a_linked_table_two_links(self) -> None:
        self.number("sum of quantity for Juices",
                    "SELECT SUM(s.quantity) FROM sales s JOIN brands b USING(brand_id) JOIN categories l USING(category_id) "
                    "WHERE l.category_name='Juices'")

    def test_yes_no_column_of_the_counted_table(self) -> None:
        self.number("how many caffeinated brands", "SELECT COUNT(*) FROM brands WHERE caffeinated=1")

    def test_yes_no_column_of_a_linked_table(self) -> None:
        self.number("how many sales of bottled brands",
                    "SELECT COUNT(*) FROM sales s JOIN brands b USING(brand_id) WHERE b.bottled=1")

    def test_text_true_false_column_with_a_joining_word(self) -> None:
        self.number("how many brands contain honey", "SELECT COUNT(*) FROM brands WHERE honey='TRUE'")

    def test_yes_no_column_of_several_words(self) -> None:
        self.number("how many brands are available in cans", "SELECT COUNT(*) FROM brands WHERE available_in_cans='TRUE'")

    def test_two_conditions_are_both_applied(self) -> None:
        self.number("how many caffeinated brands contain honey",
                    "SELECT COUNT(*) FROM brands WHERE caffeinated=1 AND honey='TRUE'")

    def test_negation_is_never_dropped(self) -> None:
        for question in ("how many brands are not caffeinated", "how many brands without honey",
                         "how many non caffeinated brands", "how many caffeinated-free brands",
                         "how many brands are available only in cans", "how many brands have no honey"):
            self.refused(question)

    def test_one_or_the_other_is_not_both(self) -> None:
        self.refused("how many caffeinated or bottled brands")

    def test_a_filter_of_the_records_below_never_doubles(self) -> None:
        """Brands narrowed by their sales: refused, or each brand once."""
        want = self.world.sql("SELECT COUNT(DISTINCT brand_id) FROM sales WHERE stars=5")
        question = "how many brands with 5 stars"
        out = self.engine.answer(question, "ann", conversation_id="c", without_ai=True)
        self.assertIn(_figures(out), ([], [want]), out.text)
        for choice in out.choices:
            self.engine.answer(question, "ann", conversation_id="c", without_ai=True)
            pressed = self.engine.answer(choice.value, "ann", conversation_id="c", without_ai=True)
            self.assertIn(_figures(pressed), ([], [want]), (choice.value, pressed.text))

    def test_part_of_a_column_name_is_not_enough(self) -> None:
        self.refused("how many sales with 3 count")

    def test_a_follow_up_never_keeps_the_old_number(self) -> None:
        question = "how many sales with 5 stars"
        out = self.engine.answer(question, "ann", conversation_id="f", without_ai=True)
        self.engine.answer(out.choices[0].value, "ann", conversation_id="f", without_ai=True)
        want = self.world.sql("SELECT COUNT(*) FROM sales WHERE stars=3")
        for said in ("and with 3 stars?", "and 3 stars?"):
            after = self.engine.answer(said, "ann", conversation_id="f", without_ai=True)
            self.assertIn(_figures(after), ([], [want]), (said, after.text))

    def test_number_equals(self) -> None:
        self.number("how many sales with 5 stars", "SELECT COUNT(*) FROM sales WHERE stars=5")

    def test_comparison_refused_number_more_than(self) -> None:
        self.refused("how many brands with more than 100 in stock count")


class LibraryTest(_Base):
    make = staticmethod(_library)

    def test_text_of_a_linked_table_two_links(self) -> None:
        self.number("how many loans for Poetry",
                    "SELECT COUNT(*) FROM loans l JOIN books b USING(book_id) JOIN categories g USING(category_id) "
                    "WHERE g.category_name='Poetry'")

    def test_yes_no(self) -> None:
        self.number("how many illustrated books", "SELECT COUNT(*) FROM books WHERE illustrated=1")

    def test_comparison_refused_number_less_than(self) -> None:
        self.refused("how many books with less than 200 pages")

    def test_comparison_refused_number_at_least(self) -> None:
        self.refused("sum of days with at least 15 days")


if __name__ == "__main__":
    unittest.main()
