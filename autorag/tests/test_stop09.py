"""stop09: the four ranking and follow-up faults of the hunt, on two invented databases, every figure against own SQL.

RED FIRST (on a0af8591): the largest single record stood for the total of a group; "most expensive" offered quantity or
revenue; "of those" dropped the year; "least" offered the largest.
"""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_AREAS = ("West", "East", "North")
# one sheet of sales and a price list
def _sheet(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE Sales (sale_id INTEGER PRIMARY KEY, region TEXT NOT NULL, product TEXT NOT NULL, "
                     "quantity INTEGER NOT NULL, revenue INTEGER NOT NULL)")
        conn.executemany("INSERT INTO Sales VALUES (?,?,?,?,?)",
                         [(i, _AREAS[i % 3], f"Item{chr(65 + i % 5)}", i % 7 + 1,
                           900 if i == 3 else (i * 17) % 61 + 1 + 40 * (i % 3 == 1)) for i in range(1, 121)])
        conn.execute("CREATE TABLE Products (product_id INTEGER PRIMARY KEY, product TEXT NOT NULL, unit_price INTEGER NOT NULL)")
        conn.executemany("INSERT INTO Products VALUES (?,?,?)", [(i + 1, f"Item{chr(65 + i)}", (3, 9, 4, 2, 5)[i]) for i in range(5)])
    return path


# trips with dates, no price anywhere
def _trips(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE drivers (id INTEGER PRIMARY KEY, driver_name TEXT NOT NULL, depot TEXT NOT NULL)")
        conn.executemany("INSERT INTO drivers VALUES (?,?,?)", [(i, f"Van{chr(64 + i)}", _AREAS[i % 3]) for i in range(1, 9)])
        conn.execute("CREATE TABLE trips (id INTEGER PRIMARY KEY, driver_id INTEGER NOT NULL REFERENCES drivers(id), "
                     "trip_date DATE NOT NULL, fare_amount INTEGER NOT NULL)")
        conn.executemany("INSERT INTO trips VALUES (?,?,?,?)",
                         [(i, i % 8 + 1, f"{2022 + i % 3}-{i % 12 + 1:02d}-{i % 27 + 1:02d}", (i * 29) % 83 + 1)
                          for i in range(1, 181)])
    return path


class Stop09(unittest.TestCase):
    def _world(self, make: Any) -> None:
        with mock.patch.object(trm, "_db", make):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)
        gm.confirm_all_clear(self.world.store, self.world.model(), by="admin")
        up.open_names(admin, "admin", "drivers.*names")
        self.engine = self.world.engine(self.auth)

    def ask(self, question: str) -> Any:
        return self.engine.answer(question, "ann", conversation_id="c")

    def click(self, question: str, button: int = 0) -> Any:
        card = self.ask(question)
        self.assertTrue(card.choices, f"{question}: {card.message_id} {card.message} {card.text}")
        out = self.engine.answer(card.choices[button].value, "ann", conversation_id="c")
        self.assertIsNone(out.message_id, f"{question}: {out.message}")
        return card, out

    def shown(self, question: str) -> Any:
        """The number of a question, at once or after the one click."""
        out = self.ask(question)
        out = self.engine.answer(out.choices[0].value, "ann", conversation_id="c") if out.choices else out
        self.assertIsNone(out.message_id, f"{question}: {out.message}")
        return out

    def sql(self, query: str) -> list[Any]:
        with sqlite3.connect(self.world.db) as conn:
            return list(conn.execute(query).fetchone())

    def figure(self, answer: Any) -> list[Any]:
        label, _, value = answer.text.splitlines()[0].rpartition(": ")
        return [label, int(float(value.replace(",", "")))]

    def refused(self, question: str, message_id: str) -> None:
        answer = self.ask(question)
        self.assertEqual((answer.message_id, list(answer.choices)), (message_id, []), f"{question}: {answer.message} {answer.text}")

    def test_total_per_group_price_and_smallest(self) -> None:
        self._world(_sheet)
        total = self.sql("SELECT region, SUM(revenue) FROM Sales GROUP BY 1 ORDER BY 2 DESC")
        for question in ("Which region has the highest revenue?", "Which region has the most revenue?"):
            card, out = self.click(question)
            self.assertEqual(len(card.choices), 2, [c.value for c in card.choices])
            self.assertEqual(self.figure(out), total, question)
        _, out = self.click("Which region has the largest single revenue?")
        self.assertEqual(self.figure(out), self.sql("SELECT region, MAX(revenue) FROM Sales GROUP BY 1 ORDER BY 2 DESC"))
        card, out = self.click("What is our most expensive product?")
        self.assertEqual(len(card.choices), 2, [c.value for c in card.choices])
        self.assertEqual(self.figure(out), self.sql("SELECT product, unit_price FROM Products ORDER BY unit_price DESC"))
        for question in ("Which region has the least revenue?", "Which product is the worst?", "Which region has the fewest sales?"):
            self.refused(question, "PLAN-SAY-NO-BOTTOM")

    def test_those_keeps_the_year_or_refuses(self) -> None:
        self._world(_trips)
        self.refused("What is the total amount of those?", "FOLLOW-SAY-NOT-THOSE")  # nothing before: never all dates
        self.shown("How many trips in 2022?")
        self.shown("And in 2023?")
        out = self.shown("What is the total amount of those?")
        self.assertEqual(int(float(out.text.rpartition(" ")[2].replace(",", ""))),
                         self.sql("SELECT SUM(fare_amount) FROM trips WHERE substr(trip_date,1,4)='2023'")[0], out.text)
        self.shown("top 3 drivers by fare amount")
        self.refused("What is the total amount of those?", "FOLLOW-SAY-NOT-THOSE")
        answer = self.ask("Which driver has the most expensive trips?")
        self.assertEqual(list(answer.choices), [], [c.value for c in answer.choices])


if __name__ == "__main__":
    unittest.main()
