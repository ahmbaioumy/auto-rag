"""stop07: the two findings of the independent review of c956a13e, with the reviewer's data.

A: a combination of calculations (a share, a split by year) matched its parts by the shown name "Maria Lopez (no. 1)", which is
numbered anew in each calculation. B: names shown before their approval was taken back (or "keep hidden") stayed readable."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816
_CARD = "customers.*names"
_NAMES = ["customers.first_name", "customers.last_name"]


def _marias(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id TEXT PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL)")
        others = [(f"K{chr(65 + i)}", "Cy", f"Hill{chr(65 + i)}") for i in range(12)]
        conn.executemany("INSERT INTO customers VALUES (?,?,?)", [(k, "Maria", "Lopez") for k in "ABC"] + others)
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), "
                     "ship_country TEXT NOT NULL, order_date DATE NOT NULL, total INTEGER NOT NULL)")
        rows = [("A", "Germany", "2024-03-01", 100), ("B", "France", "2024-04-01", 10), ("B", "Germany", "2025-04-01", 10),
                ("C", "France", "2025-05-01", 10), ("C", "Germany", "2025-06-01", 30)]
        rows += [(k, "Germany", f"202{4 + i % 2}-07-01", i + 1) for i, (k, _, _) in enumerate(others)]
        conn.executemany("INSERT INTO orders (customer_id, ship_country, order_date, total) VALUES (?,?,?,?)", rows)
    return path


class _Opened(unittest.TestCase):
    def setUp(self) -> None:
        with mock.patch.object(trm, "_db", _marias):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)
        gm.confirm_all_clear(self.world.store, self.world.model(), by="admin")
        self.assertEqual(up.open_names(self.admin, "admin", _CARD), "saved")

    def calculate(self, operation: str, **plan: Any) -> Any:
        result = self.world.engine(self.auth).calculate(trc._plan(operation, "orders.total", **plan), "ann")  # noqa: SLF001
        self.assertIsNone(result.answer.message_id, result.answer.message)
        return result


class OneThingByItsKey(_Opened):
    def test_the_share_of_each_of_three_equal_names(self) -> None:
        result = self.calculate("share", split=_NAMES, filters=[{"column": "orders.ship_country", "value": "France"}])
        self.assertEqual(sorted(round(float(value), 2) for _, value in result.rows), [25.0, 50.0], result.answer.text)
        by_label = {" ".join(labels): float(value) for labels, value in result.rows}
        self.assertEqual(by_label, {"Maria Lopez (no. 1)": 50.0, "Maria Lopez (no. 2)": 25.0}, result.answer.text)

    def test_a_split_by_year_names_the_same_thing_the_same_way(self) -> None:
        result = self.calculate("sum", split=[*_NAMES, "year"])
        marias = sorted((" ".join(labels), int(value)) for labels, value in result.rows if "Maria" in labels)
        self.assertEqual(marias, [("Maria Lopez 2024 (no. 1)", 100), ("Maria Lopez 2024 (no. 2)", 10),
                                  ("Maria Lopez 2025 (no. 2)", 10), ("Maria Lopez 2025 (no. 3)", 40)], result.answer.text)


class ClosedNamesLeaveOldAnswers(_Opened):
    def answers(self) -> Any:
        engine = self.world.engine(self.auth)
        return app_main.Answers(engine, None, engine._gate, entrypoint=engine._entry, config_service=self.world.svc,  # noqa: SLF001
                                max_records=50)

    def names_shown(self) -> tuple[Any, Any]:
        answers = self.answers()
        card = answers.ask("ann", "c", "Who are our 5 best customers by total amount?")
        self.assertTrue(card.choices, f"{card.message_id} {card.message} {card.text}")
        shown = answers.ask("ann", "c", card.choices[0].value)
        self.assertIn("Lopez", shown.text, shown.message)
        self.assertTrue(answers.can_release("ann", shown))
        return answers, shown

    def take_back(self) -> None:
        data = up.collect(self.admin, "admin")
        self.assertEqual(up.take_back(self.admin, "admin", "measure", _CARD, str(data["generation"])), "saved")

    def keep_hidden(self) -> None:
        self.assertEqual(self.admin.choose(_CARD, gm.HIDDEN, by="admin", name="", words=(), time_column=""), "saved")

    def check(self, close: Any) -> None:
        answers, shown = self.names_shown()
        close()
        self.assertFalse(answers.can_release("ann", shown), "old answer with names still shown")
        self.assertEqual(up.open_names(self.admin, "admin", _CARD), "saved")
        self.assertFalse(answers.can_release("ann", shown), "shown again after the names were opened again")
        answers2, again = self.names_shown()  # a new answer may show them
        close()  # a second closing closes the newer answer too
        self.assertFalse(answers2.can_release("ann", again))

    def test_approval_taken_back(self) -> None:
        self.check(self.take_back)

    def test_hidden_again(self) -> None:
        self.check(self.keep_hidden)


if __name__ == "__main__":
    unittest.main()
