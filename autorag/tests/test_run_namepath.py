"""namepath: "who is our best customer?" after the one Yes of the names card, with first AND last name as two columns.

RED FIRST (on 629c2f06): the calculation with both name columns is refused MSG-SEM-01 (claim labels are the first column only, so
two customers called Ann are one label), and "This is what I understood" offers no Yes for a table's names at all.
"""

from __future__ import annotations

import sqlite3
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import catalogue
from autorag.engine import generated_measures as gm
from autorag.engine import plan_way
from autorag.engine import question_plan
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.ui import server as web
from autorag.ui import understood_pages as up
from autorag.ui import understood_view as uv

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816
_CARD = "customers.*names"


def _two_names(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?)",
                         [(i, ("Ann", "Ben", "Cy")[i % 3], f"Stone{chr(65 + i // 3)}") for i in range(30)])
        conn.execute("CREATE TABLE order_lines (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "amount INTEGER NOT NULL)")
        conn.executemany("INSERT INTO order_lines VALUES (?, ?, ?)", [(i, i % 30, (i * i * 13 + i) % 97 + 1) for i in range(200)])
    return path


class NamesOfTwoColumns(unittest.TestCase):
    def setUp(self) -> None:
        with mock.patch.object(trm, "_db", _two_names):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)

    def calculate(self, user: str = "ann") -> Any:
        plan = trc._plan("sum", "order_lines.amount", split=["customers.first_name", "customers.last_name"])  # noqa: SLF001
        return self.world.engine(self.auth).calculate(plan, user)

    def page(self) -> str:
        data = up.collect(self.admin, "admin")
        data["types"] = (frozenset({"date"}), frozenset({"text"}))
        return uv.page(data, lambda key, **values: web._text(self.world.svc, key, **values), "")  # noqa: SLF001

    def test_closed_then_one_yes_on_the_layer_page_then_taken_back(self) -> None:
        self.assertEqual(self.calculate().answer.message_id, "CAT-REFUSE-PROTECTED")
        self.assertIn("/admin/understood/names", self.page())
        self.assertNotEqual(up.open_names(self.admin, "admin", "customers.first_name"), "saved")  # only a name card
        self.assertEqual(up.open_names(self.admin, "admin", _CARD), "saved")
        self.assertNotIn("/admin/understood/names", self.page())
        result = self.calculate()
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(self.world.db) as conn:
            want = {f"{f} {l}": int(v) for f, l, v in conn.execute(
                "SELECT c.first_name, c.last_name, SUM(o.amount) FROM order_lines o JOIN customers c ON c.id=o.customer_id "
                "GROUP BY 1, 2")}
        self.assertEqual({" ".join(labels): int(value) for labels, value in result.rows}, want)
        for name, value in want.items():
            self.assertIn(f"{name}: {value}", result.answer.text)
        self.assertNotEqual(self.calculate("bob").answer.message_id, None)  # no right: still refused
        data = up.collect(self.admin, "admin")
        self.assertEqual(up.take_back(self.admin, "admin", "measure", _CARD, str(data["generation"])), "saved")
        self.assertEqual(self.calculate().answer.message_id, "CAT-REFUSE-PROTECTED")
        self.assertIn("/admin/understood/names", self.page())

    def test_a_ranking_of_a_table_with_closed_names_is_refused_as_protected_only_to_who_sees_the_table(self) -> None:
        everything = [types.SimpleNamespace(id=f"Customer.{c}", table="Customer", role=gm.R_PERSONAL, state="doubtful")
                      for c in ("FirstName", "LastName")]
        seen = [{"id": "Customer", "table": "Customer"}, {"id": "Invoice.Total", "table": "Invoice"}]
        words = {"rank": ["most", "best", "top"], "counted_after": ["most"]}
        for question in ("Which customer has the most orders?", "Who are our 5 best customers by total amount?"):
            self.assertTrue(plan_way.asks_closed_names(question, seen, everything, words), question)
            self.assertFalse(plan_way.asks_closed_names(question, seen[1:], everything, words), "no right: unknown word")
            opened = [*seen, {"id": "Customer.FirstName", "table": "Customer"},
                      {"id": "Customer.LastName", "table": "Customer"}]
            self.assertFalse(plan_way.asks_closed_names(question, opened, everything, words))
        self.assertFalse(plan_way.asks_closed_names("How many customers are there?", seen, everything, words))
        ship = [types.SimpleNamespace(id="Orders.ShipName", table="Orders", role=gm.R_PERSONAL, state="doubtful")]
        orders = [*seen, {"id": "Orders", "table": "Orders"}]
        # without the right on the customers, "orders" is what is counted, never the thing ranked
        self.assertFalse(plan_way.asks_closed_names("Which customer has the most orders?", orders[1:], ship, words))
        self.assertFalse(plan_way.asks_closed_names("Which customer has the most orders?", orders, ship, words))
        for entry in everything:  # opened: never "protected" again, also when a reading's list leaves the name column out
            entry.state = "confirmed"
        self.assertFalse(plan_way.asks_closed_names("Which customer has the most orders?", seen, everything, words))

    def test_only_the_administrator_reads_where_it_is_opened(self) -> None:
        answer = self.calculate().answer
        for is_admin in (True, False):
            shown = web._answer_html("q", answer, self.world.svc, is_admin=is_admin)  # noqa: SLF001
            self.assertEqual('href="/admin/understood"' in shown, is_admin)



def _twins(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL)")
        people = [("Maria", "Lopez"), ("Maria", "Lopez"), ("Ben", "Stone"), ("Ann", "Stone")]
        conn.executemany("INSERT INTO customers VALUES (?,?,?)",
                         [(i + 1, *p) for i, p in enumerate(people + [("Cy", f"Hill{chr(65 + i)}") for i in range(12)])])
        conn.execute("CREATE TABLE staff (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO staff VALUES (?,?,?)", [(i, f"Sam{chr(65 + i)}", "Reed") for i in range(1, 13)])
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "staff_id INTEGER NOT NULL REFERENCES staff(id), total INTEGER NOT NULL)")
        rows = [(1, 500), (2, 400), (3, 50), (3, 60), (3, 70), (4, 10), (4, 11), (4, 12), *((i, i) for i in range(5, 17))]
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?)", [(n, c, 1 + n % 12, t) for n, (c, t) in enumerate(rows, 1)])
    return path


class TheDiscountOnTheButton(unittest.TestCase):
    def test_a_figure_that_takes_a_discount_off_says_so_in_its_reading(self) -> None:
        figure = {"id": "Lines.Price*Qty", "kind": gm.PRODUCT, "table": "Lines", "name": "price times quantity",
                  "role": gm.R_AMOUNT, "less": "discount"}
        form = {"operation": gm.OP_SUM, "column": figure["id"], "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        self.assertIn("price times quantity of Lines (less discount)", question_plan.plan_words(form, [figure]))
        self.assertNotIn("(less", question_plan.plan_words(form, [{**figure, "less": ""}]))


class AskedWithAiOff(unittest.TestCase):
    """RED FIRST (629c2f06): the opened names are in no list of the code way, so "customers" is an unknown word and no card
    comes; two "Maria Lopez" are one line with 900."""

    def setUp(self) -> None:
        with mock.patch.object(trm, "_db", _twins):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)
        gm.confirm_all_clear(self.world.store, self.world.model(), by="admin")

    def click(self, question: str) -> Any:
        engine = self.world.engine(self.auth)
        card = engine.answer(question, "ann", conversation_id="c")
        self.assertTrue(card.choices, f"{card.message_id} {card.message} {card.text}")  # a card, never a number at once
        return engine.answer(card.choices[0].value, "ann", conversation_id="c")

    def test_closed_open_asked_closed(self) -> None:
        question = "Who are our 5 best customers by total amount?"
        engine = self.world.engine(self.auth)
        self.assertFalse(engine.answer(question, "ann").choices)
        self.assertEqual(up.open_names(self.admin, "admin", _CARD), "saved")
        answer = self.click(question)
        self.assertEqual(answer.text.splitlines(), ["Maria Lopez (no. 1): 500", "Maria Lopez (no. 2): 400", "Ben Stone: 180",
                                                    "Ann Stone: 33", "Cy HillL: 16"])
        most = self.click("Which customer has the most orders?")
        self.assertEqual(sorted(most.text.splitlines()), ["Ann Stone: 3", "Ben Stone: 3"])  # a tie, said as one
        self.assertEqual([dict(n.values) for n in most.answer_notes if n.kind == "tie"], [{"count": 2, "top": 1}])
        data = up.collect(self.admin, "admin")
        self.assertEqual(up.take_back(self.admin, "admin", "measure", _CARD, str(data["generation"])), "saved")
        refused = self.world.engine(self.auth).answer(question, "ann")
        self.assertFalse(refused.choices)
        self.assertNotIn("Lopez", f"{refused.text} {refused.message}")

    def test_a_name_that_is_not_the_name_of_a_row_is_a_value(self) -> None:
        self.assertTrue(catalogue._names_a_row("Customers", ["CompanyName"]))  # noqa: SLF001
        self.assertTrue(catalogue._names_a_row("products", ["ProductName"]))  # noqa: SLF001
        self.assertFalse(catalogue._names_a_row("Orders", ["ShipName"]))  # noqa: SLF001
        self.assertFalse(catalogue._names_a_row("customers", ["first_name"]))  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
