"""verbs31: the learner learns VERBS ("sold" a table, "paid" an amount, "joined" a date) and they only ever lead to a card.

RED FIRST: without the change no verb is learned, "joined" and "paid" are refused, "shipped in 2005" also filters the state.
Two invented databases, real SQLite files, real build and publish; the model is a stand-in that writes what each case needs.
"""

from __future__ import annotations

import json
import sqlite3
import types
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import layer_learn as ll
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


def _cargo(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, order_date DATE NOT NULL, shipped_date DATE, "
                     "status TEXT NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", [
            (i, f"{2004 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}",
             None if i % 9 == 0 else f"{2004 + (i // 3) % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}",
             ("Shipped", "Shipped", "Disputed", "Shipped", "Open")[i % 5]) for i in range(1, 121)])
        conn.execute("CREATE TABLE remittances (id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), "
                     "remit_date DATE NOT NULL, amount DECIMAL(9,2) NOT NULL)")
        conn.executemany("INSERT INTO remittances VALUES (?, ?, ?, ?)", [
            (i, i % 120 + 1, f"{2004 + i % 3 % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}", (i * 13) % 97 + 0.5)
            for i in range(1, 201)])


def _people(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE staff (id INTEGER PRIMARY KEY, certified_on DATE NOT NULL, hired_on DATE NOT NULL)")
        conn.executemany("INSERT INTO staff VALUES (?, ?, ?)", [
            (i, f"{1980 + i % 3}-{i % 12 + 1:02d}-{i % 27 + 1:02d}", f"{2005 + i % 4}-{i % 12 + 1:02d}-{i % 27 + 1:02d}")
            for i in range(1, 91)])


VERBS = {
    "orders": [{"column": "", "words": ["sold", "bought", "only", "order"]},
               {"column": "order_date", "words": ["shipped"]}],  # "shipped" is named by shipped_date: moved there
    "remittances": [{"column": "amount", "words": ["paid"]}],
    "staff": [{"column": "certified_on", "words": ["passed"]}, {"column": "hired_on", "words": ["joined"]}],
}


class _Model:
    def ready_adapter(self) -> Any:
        return self

    def idle(self) -> bool:
        return True

    def learn_form(self, text: str, *, schema: Any, **_: Any) -> Any:
        properties = schema["properties"]
        if "numbers" in properties:
            return {"numbers": []}
        sent = json.loads(text)
        if "one" in properties:
            return {"one": [], "many": [], "figures": [], "events": VERBS.get(sent["thing"], [])}
        return {"table_is": "What is kept here.", "one_row_is": "one row", "table_names": [],
                "columns": [{"column": c["name"], "meaning": "A value.", "everyday_names": [], "asked_as": []}
                            for c in sent["columns"]]}


class _World(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase, make: Any) -> None:
        super().__init__(case)
        self.db = self.root / "verbs.sqlite"
        make(self.db)
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class _Case(unittest.TestCase):
    make: Any = None

    def setUp(self) -> None:
        self.world = _World(self, type(self).make)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        knowledge = types.SimpleNamespace(store=self.world.store, source_id=trm.SRC, _pack={})
        self.learner = ll.Learner(lambda: knowledge, _Model(), self.world.svc)

    def card(self, question: str, query: str) -> str:
        """The question only offers readings (never a number at once); the first one gives the number of `query`."""
        engine = self.world.engine(self.auth)
        asked = engine.answer(question, "ann", conversation_id=question)
        self.assertTrue(asked.choices, f"{question}: {asked.message or asked.text}")
        out = engine.answer(asked.choices[0].value, "ann", conversation_id=question)
        self.assertIsNone(out.message_id, out.message)
        self.assertEqual(trm._number(self, out), self.world.sql(query), f"{question}: {asked.message}")  # noqa: SLF001
        return str(asked.message)

    def verbs(self, subject: str) -> tuple[str, ...]:
        found = self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001
        return next(e for e in found.entries if e.id == subject).verbs


class CargoTest(_Case):
    make = staticmethod(_cargo)

    def test_the_verbs_are_kept_where_they_mean_something(self) -> None:
        self.learner.step()
        self.assertEqual(self.verbs("orders"), ("sold", "bought"))
        self.assertEqual(self.verbs("orders.shipped_date"), ("shipped",))
        self.assertEqual(self.verbs("orders.order_date"), ())
        self.assertEqual(self.verbs("remittances.amount"), ("paid",))

    def test_shipped_in_a_year_is_the_shipping_date_and_no_state(self) -> None:
        self.learner.step()
        said = self.card("How many orders were shipped in 2005?",
                         "SELECT COUNT(*) FROM orders WHERE strftime('%Y', shipped_date) = '2005'")
        self.assertIn("shipped date", said.casefold())

    def test_paid_is_the_amount_of_the_payments(self) -> None:
        self.learner.step()
        self.card("How much was paid in 2004?",
                  "SELECT SUM(amount) FROM remittances WHERE strftime('%Y', remit_date) = '2004'")

    def test_sold_is_the_orders_and_their_date(self) -> None:
        self.learner.step()
        self.card("How many orders did we sell in 2005?",
                  "SELECT COUNT(*) FROM orders WHERE strftime('%Y', order_date) = '2005'")
        self.card("How many were sold in 2004?", "SELECT COUNT(*) FROM orders WHERE strftime('%Y', order_date) = '2004'")

    def test_a_verb_of_another_thing_gives_no_number(self) -> None:
        self.learner.step()
        engine = self.world.engine(self.auth)
        for question in ("How many orders were paid in 2004?", "How much was sold in 2004?"):
            out = engine.answer(question, "ann", conversation_id=question)
            self.assertFalse(out.choices, f"{question}: {out.message}")
            self.assertIsNotNone(out.message_id, out.text)


class PeopleTest(_Case):
    make = staticmethod(_people)

    def test_passed_and_joined_choose_their_date(self) -> None:
        self.learner.step()
        said = self.card("How many staff passed in 1981?",
                         "SELECT COUNT(*) FROM staff WHERE strftime('%Y', certified_on) = '1981'")
        self.assertIn("certified on", said.casefold())
        self.card("How many staff joined in 2006?", "SELECT COUNT(*) FROM staff WHERE strftime('%Y', hired_on) = '2006'")

    def test_a_learnt_verb_is_no_spelling_mistake_of_the_name(self) -> None:
        VERBS["staff"].append({"column": "hired_on", "words": ["hired"]})
        self.addCleanup(VERBS["staff"].pop)
        self.learner.step()
        self.card("How many staff were hired in 2006?", "SELECT COUNT(*) FROM staff WHERE strftime('%Y', hired_on) = '2006'")

    def test_before_the_learning_the_word_stops_the_question(self) -> None:
        out = self.world.engine(self.auth).answer("How many staff passed in 1981?", "ann", conversation_id="c")
        self.assertFalse(out.choices, out.message)


if __name__ == "__main__":
    unittest.main()
