"""filter31: "filter by any open value": a text value of a linked table, a TRUE/FALSE column, a number column.

Two invented databases (drinks, library). Every expected number comes from handwritten SQL on the same file. A question is
answered at once or after one press on a button; a wrong number is the only failure that counts, a refusal is told apart."""

from __future__ import annotations

import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_LINES = ("Sodas", "Juices", "Waters", "Teas")


def _drinks(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE lines (line_id INTEGER PRIMARY KEY, line_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO lines VALUES (?, ?)", list(enumerate(_LINES, 1)))
        conn.execute("CREATE TABLE brands (brand_id INTEGER PRIMARY KEY, brand_name TEXT NOT NULL, "
                     "line_id INTEGER NOT NULL REFERENCES lines(line_id), caffeinated BOOLEAN NOT NULL, bottled BOOLEAN NOT NULL, "
                     "stock_count INTEGER NOT NULL)")
        conn.executemany("INSERT INTO brands VALUES (?, ?, ?, ?, ?, ?)",
                         [(i, f"Brand {i:02d}", i % 4 + 1, i % 3 == 0, i % 5 < 3, (i * 37) % 211) for i in range(1, 61)])
        conn.execute("CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(brand_id), "
                     "quantity INTEGER NOT NULL, stars INTEGER NOT NULL)")
        conn.executemany("INSERT INTO sales VALUES (?, ?, ?, ?)",
                         [(i, (i * 7) % 60 + 1, i % 9 + 1, (i * 3) % 5 + 1) for i in range(1, 401)])
    return path


def _library(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE genres (genre_id INTEGER PRIMARY KEY, genre_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO genres VALUES (?, ?)", [(1, "Poetry"), (2, "Travel"), (3, "Cooking"), (4, "History")])
        conn.execute("CREATE TABLE books (book_id INTEGER PRIMARY KEY, title TEXT NOT NULL, "
                     "genre_id INTEGER NOT NULL REFERENCES genres(genre_id), illustrated BOOLEAN NOT NULL, pages INTEGER NOT NULL)")
        conn.executemany("INSERT INTO books VALUES (?, ?, ?, ?, ?)",
                         [(i, f"Title {i:03d}", i % 4 + 1, i % 2, 40 + (i * 53) % 600) for i in range(1, 91)])
        conn.execute("CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES books(book_id), "
                     "days INTEGER NOT NULL)")
        conn.executemany("INSERT INTO loans VALUES (?, ?, ?)", [(i, (i * 11) % 90 + 1, i % 21 + 1) for i in range(1, 301)])
    return path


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


def _figures(out: Any) -> list[Decimal]:
    return [Decimal(str(line.raw_value)) for line in out.source_lines] if out.source_lines else []


class DrinksTest(_Base):
    make = staticmethod(_drinks)

    def test_text_of_a_linked_table_two_links(self) -> None:
        self.number("total quantity of sales for Juices",
                    "SELECT SUM(s.quantity) FROM sales s JOIN brands b USING(brand_id) JOIN lines l USING(line_id) "
                    "WHERE l.line_name='Juices'")

    def test_yes_no_column_of_the_counted_table(self) -> None:
        self.number("how many caffeinated brands", "SELECT COUNT(*) FROM brands WHERE caffeinated=1")

    def test_yes_no_column_of_a_linked_table(self) -> None:
        self.number("how many sales of bottled brands",
                    "SELECT COUNT(*) FROM sales s JOIN brands b USING(brand_id) WHERE b.bottled=1")

    def test_number_equals(self) -> None:
        self.number("how many sales with 5 stars", "SELECT COUNT(*) FROM sales WHERE stars=5")

    def test_number_more_than(self) -> None:
        self.number("how many brands with more than 100 in stock count",
                    "SELECT COUNT(*) FROM brands WHERE stock_count>100")


class LibraryTest(_Base):
    make = staticmethod(_library)

    def test_text_of_a_linked_table_two_links(self) -> None:
        self.number("how many loans for Poetry",
                    "SELECT COUNT(*) FROM loans l JOIN books b USING(book_id) JOIN genres g USING(genre_id) "
                    "WHERE g.genre_name='Poetry'")

    def test_yes_no(self) -> None:
        self.number("how many illustrated books", "SELECT COUNT(*) FROM books WHERE illustrated=1")

    def test_number_less_than(self) -> None:
        self.number("how many books with less than 200 pages", "SELECT COUNT(*) FROM books WHERE pages<200")

    def test_number_at_least(self) -> None:
        self.number("total days of loans with at least 15 days", "SELECT SUM(days) FROM loans WHERE days>=15")


if __name__ == "__main__":
    unittest.main()
