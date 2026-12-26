"""run-layer L6: the daily update keeps the layer true.

RED FIRST (what fails on L3): an update that changes a type, a description or a key leaves a confirmed product, link or name of a
date column in use; a column of a new table answers at once; new columns are offered only by a second publish; there is no
sentence about what changed.

Real SQLite file, real build, real update service, real rights and engine, invented database, one change per case.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sqlite3
import unittest
from contextlib import closing
from decimal import Decimal
from typing import Any
from unittest import mock

from autorag.engine import answer_model as am
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_refresh as kref
from autorag.engine import knowledge_store as ks
from autorag.engine import layer_changes as lc
from autorag.engine import source_review as sr
from autorag.engine.app_update import create_update_service
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class _Killed(ks.SimulatedKill):
    """The process is gone: nothing that handles an error or releases a lock sees this."""

    def __init__(self, step: int = 0) -> None:
        super().__init__(step)


def _rebuilt(table: str, create: str, select: str) -> tuple[str, ...]:
    return (create.replace(f"TABLE {table}", "TABLE fresh"), f"INSERT INTO fresh {select}", f"DROP TABLE {table}",
            f"ALTER TABLE fresh RENAME TO {table}")


_ORDERS = ("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), status TEXT "
           "NOT NULL, amount {amount} NOT NULL, discount_rate REAL NOT NULL, order_date DATE NOT NULL, ship_date DATE NOT NULL, "
           "secret_cost INTEGER NOT NULL)")


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trm._World(self)  # noqa: SLF001
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        gm.confirm_one(self.world.store, self.world.model(), "orders.amount", "sum", by="ada", time_column="order_date",
                       config_service=self.world.svc)
        self.add(kl.suggestion_item("orders.amount", names=["takings"], meaning="What the customer pays."))

    def add(self, *items: Any) -> None:
        kb.republish(self.world.store, self.world.store.active_generation(), add_items=list(items))

    def change(self, *statements: str) -> None:
        with closing(sqlite3.connect(self.world.db)) as conn, conn:
            for statement in statements:
                conn.execute(statement)

    def service(self) -> Any:
        service = create_update_service(store=self.world.store, source=self.world.source, pack={},
                                        config_service=self.world.svc, audit=self.world.audit)
        self.addCleanup(service.stop)
        return service

    def update(self) -> Any:
        service = self.service()
        self.assertTrue(service.supervisor.run_now("by_hand"), service.scheduler.list_runs()[:1])
        return service

    def items(self) -> list[Any]:
        with self.world.store.reader_for(self.world.store.active_generation()) as reader:
            return sorted(reader.read_items(), key=lambda i: i.item_id)

    def entries(self) -> dict[str, Any]:
        found = self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001
        return {e.id: e for e in (*found.entries, *found.layer)}

    def ask(self, operation: str, column: str, **more: Any) -> Any:
        return self.world.engine(self.auth).calculate(trc._plan(operation, column, **more), "ann")  # noqa: SLF001

    def number(self, column: str = "orders.amount") -> Decimal:
        result = self.ask("sum", column)
        self.assertIsNone(result.answer.message_id, result.answer.message)
        return Decimal(str(result.rows[0][-1]))

    def refused(self, column: str = "orders.amount") -> str:
        result = self.ask("sum", column)
        self.assertTrue(result.answer.message_id, result.rows)
        return str(result.answer.message)


class UnchangedTest(_Case):
    def test_an_update_without_a_change_takes_everything_over_and_writes_nothing_new(self) -> None:
        self.update()
        before, items = self.entries(), self.items()
        service = self.update()
        self.assertEqual(self.entries(), before)
        self.assertEqual([(i.item_id, i.content) for i in self.items()], [(i.item_id, i.content) for i in items])
        self.assertEqual(service.summary(self.world.store.active_generation()), {"tables": 0, "new": 0, "waiting": 0})
        self.assertIn(("takings", kl.AI, kl.DOUBTFUL), self.entries()["orders.amount"].names)

    def layer_file(self) -> dict[str, Any]:
        folder = self.world.store.gen_dir(self.world.store.active_generation())
        return json.loads((folder / kl.FILE).read_text(encoding="utf-8"))

    def test_two_updates_of_an_unchanged_source_write_the_same_layer(self) -> None:
        self.update()
        first = self.layer_file()
        self.update()
        second = self.layer_file()
        for held in (first, second):
            for source in held["sources"].values():
                source.pop("key")  # covers the files of its generation, which hold the reading time and the generation number
        self.assertEqual(json.dumps(second, sort_keys=True), json.dumps(first, sort_keys=True))


class ChangeTest(_Case):
    def waits(self, service: Any, why: str) -> None:
        entry = self.entries()["orders.amount"]
        self.assertEqual((entry.state, bool(entry.changed)), (kl.DOUBTFUL, True), entry)
        self.assertEqual(lc.of(self.items())["orders.amount"]["why"], why)
        self.assertIn(f"changed on {entry.changed}", self.refused())
        self.assertTrue(service.summary(self.world.store.active_generation())["waiting"])

    def yes_again(self) -> None:
        gm.confirm_one(self.world.store, self.world.model(), "orders.amount", "sum", by="ada", time_column="order_date",
                       config_service=self.world.svc)
        self.assertEqual(self.entries()["orders.amount"].changed, "")
        self.assertEqual(self.number(), self.world.sql("SELECT SUM(amount) FROM orders"))

    def test_another_type_stops_the_confirmed_sum_until_the_admin_says_yes_again(self) -> None:
        decided = [(i.item_id, i.content) for i in self.items() if i.owner == "admin"]
        self.change(*_rebuilt("orders", _ORDERS.format(amount="REAL"), "SELECT * FROM orders"))
        service = self.update()
        self.waits(service, lc.TYPE)
        self.assertEqual([(i.item_id, i.content) for i in self.items() if i.owner == "admin"], decided)  # kept in the history
        self.update()  # still waiting after the next update
        self.assertTrue(self.entries()["orders.amount"].changed)
        self.yes_again()

    def test_the_usual_date_gone_stops_the_sum(self) -> None:
        self.change("ALTER TABLE orders RENAME COLUMN order_date TO booked_on")
        self.waits(self.update(), lc.DATE)

    def test_money_that_is_now_text_gives_no_number(self) -> None:
        self.change(*_rebuilt("orders", _ORDERS.format(amount="TEXT"), "SELECT * FROM orders"))
        service = self.update()
        self.assertTrue(self.refused())
        self.assertEqual(lc.of(self.items())["orders.amount"]["why"], lc.TYPE)
        self.assertEqual(service.summary(self.world.store.active_generation())["waiting"], 1)

    def test_a_renamed_column_is_gone_and_the_new_name_waits(self) -> None:
        self.change("ALTER TABLE orders RENAME COLUMN amount TO value_paid")
        service = self.update()
        changes = lc.of(self.items())
        self.assertEqual((changes["orders.amount"]["why"], changes["orders.value_paid"]["why"]), (lc.GONE, lc.NEW))
        self.assertTrue(self.refused("orders.value_paid"))
        self.assertEqual(service.summary(self.world.store.active_generation())["new"], 1)

    def test_a_new_column_and_a_new_table_answer_nothing_by_themselves_and_are_offered_in_the_same_publish(self) -> None:
        self.change("ALTER TABLE orders ADD COLUMN fee INTEGER", "UPDATE orders SET fee = id % 9 + 1",
                    "CREATE TABLE returns (id INTEGER PRIMARY KEY, amount INTEGER NOT NULL)",
                    "INSERT INTO returns SELECT id, amount FROM payments")
        before = self.world.store.active_generation()
        service = self.update()
        generation = self.world.store.active_generation()
        self.assertEqual(generation, before + 1)
        review = sr.read_reviews(self.world.store, generation)[trm.SRC]
        self.assertLessEqual({"main.orders/fee", "main.returns/amount"}, set(review[sr.NEW_KEY]))
        self.assertIn("main.orders/fee", review["columns"])
        for column in ("orders.fee", "returns.amount"):
            self.assertTrue(self.ask("sum", column).answer.message_id, column)
        self.assertEqual(service.summary(generation)["new"], 3)
        self.assertEqual(self.number(), self.world.sql("SELECT SUM(amount) FROM orders"))  # the rest stays

    def test_a_lost_table_leaves_the_rest(self) -> None:
        self.change("DROP TABLE stock")
        service = self.update()
        self.assertNotIn("stock.stock_level", self.entries())
        self.assertEqual(service.summary(self.world.store.active_generation())["tables"], 1)
        self.assertEqual(self.number(), self.world.sql("SELECT SUM(amount) FROM orders"))

    def test_a_lost_link_is_not_joined_over(self) -> None:
        link = next(s for s in self.world.model().link_states if (s.child, s.parent) == ("orders", "customers"))
        kb.save_confirmations(self.world.store, [am.Confirmation(am.Q_LINK, link.subject, am.ACCEPT)])
        self.change("ALTER TABLE orders RENAME COLUMN customer_id TO buyer")
        self.update()
        self.assertNotIn("link:orders.customer_id>customers.id", self.entries())
        self.assertTrue(self.ask("sum", "orders.amount", split=["customers.region"]).answer.message_id)

    def test_a_key_that_repeats_now_never_multiplies_a_sum(self) -> None:
        link = next(s for s in self.world.model().link_states if (s.child, s.parent) == ("orders", "customers"))
        kb.save_confirmations(self.world.store, [am.Confirmation(am.Q_LINK, link.subject, am.ACCEPT)])
        self.change(*_rebuilt("customers", "CREATE TABLE customers (id INTEGER, region TEXT NOT NULL)", "SELECT * FROM customers"),
                    "INSERT INTO customers SELECT * FROM customers WHERE id <= 5")
        self.update()
        self.assertEqual(lc.of(self.items())["customers.id"]["why"], lc.UNIQUE)
        result = self.ask("sum", "orders.amount", split=["customers.region"])
        self.assertTrue(result.answer.message_id, result.rows)


class TakeBackTest(_Case):
    def test_a_decision_taken_back_after_a_change_leaves_the_column_waiting(self) -> None:
        self.change(*_rebuilt("orders", _ORDERS.format(amount="REAL"), "SELECT * FROM orders"))
        self.update()
        gm.confirm_one(self.world.store, self.world.model(), "orders.amount", "sum", by="ada", time_column="order_date",
                       config_service=self.world.svc)
        gm.take_back(self.world.store, "orders.amount", by="ada", config_service=self.world.svc)
        self.assertIn("changed on", self.refused())
        self.assertFalse(set(self.entries()["orders.amount"].ready) & {gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX})
        self.update()
        self.assertTrue(self.refused())

    def test_without_a_change_taking_back_is_the_state_before_the_decision(self) -> None:
        gm.take_back(self.world.store, "orders.amount", by="ada", config_service=self.world.svc)
        taken = self.entries()["orders.amount"]
        fresh = trm._World(self)  # noqa: SLF001 - the same data, nobody ever decided
        fresh.build()
        before = next(e for e in fresh.model().entries if e.id == "orders.amount")
        self.assertEqual((taken.operations, taken.automatic), (before.operations, before.automatic))

    def test_new_since_lists_what_came_with_its_day_and_reason(self) -> None:
        self.change("ALTER TABLE orders ADD COLUMN fee INTEGER", "UPDATE orders SET fee = 1")
        self.update()
        listed = lc.new_since(self.items())
        self.assertEqual([(e["id"], e["why"]) for e in listed], [("orders.fee", lc.NEW)])
        self.assertTrue(listed[0]["on"])
        kept = lc.new_since(self.items(), hidden=("fee",))  # protected: a count per table, no name
        self.assertEqual([(e["id"], e["why"], e["table"], e["count"]) for e in kept], [("", lc.PROTECTED, "orders", 1)])
        self.assertNotIn("fee", repr(kept))


class ProductTest(unittest.TestCase):
    def test_a_product_on_a_changed_column_is_not_used_by_itself(self) -> None:
        world = trc._Haulage(self)  # noqa: SLF001
        world.build()
        product = next(e for e in world.model().entries if e.kind == gm.PRODUCT)
        gm.confirm_one(world.store, world.model(), product.id, gm.SUM, by="admin", config_service=world.svc)
        self.assertTrue(next(e for e in world.model().entries if e.id == product.id).ready)
        column = product.parts[0][0]
        with closing(sqlite3.connect(world.db)) as conn, conn:
            (create,) = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (product.table,)).fetchone()
            fresh = create.replace(f"TABLE {product.table}", "TABLE fresh", 1)
            fresh = re.sub(rf"\b{column} \w+(\([\d,]+\))?", f"{column} NUMERIC", fresh)
            conn.execute(fresh)
            conn.execute(f"INSERT INTO fresh SELECT * FROM {product.table}")
            conn.execute(f"DROP TABLE {product.table}")
            conn.execute(f"ALTER TABLE fresh RENAME TO {product.table}")
        service = create_update_service(store=world.store, source=world.source, pack={}, config_service=world.svc,
                                        audit=world.audit)
        self.addCleanup(service.stop)
        self.assertTrue(service.supervisor.run_now("by_hand"), service.scheduler.list_runs()[:1])
        after = next(e for e in world.model().entries if e.id == product.id)
        self.assertEqual((after.ready, after.automatic, bool(after.changed)), ((), (), True))


class SafeTest(_Case):
    def state(self) -> tuple[Any, ...]:
        return self.world.store.active_generation(), [(i.item_id, i.content) for i in self.items()], self.entries()

    def restart(self) -> None:
        """The app is started again: a new store on the same folder, with its recovery."""
        self.world.store.kill_hook = None
        self.world.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(self.world.svc),
                                                              store_folder=str(self.world.root / "store")))
        kl.attach(self.world.store, trm.SRC, self.world.svc, {})
        self.service().recover_store()  # what the app does when it starts

    def test_killed_after_each_step_the_old_version_stays_whole_and_the_next_update_works(self) -> None:
        self.change("ALTER TABLE orders ADD COLUMN fee INTEGER", "UPDATE orders SET fee = 1")
        total = self.world.sql("SELECT SUM(amount) FROM orders")
        real_scan, real_capture = kb.scan_and_import, kref.RefreshCoordinator.build_structure_capture
        real_apply, real_mark = lc.apply, sr.mark_new_columns
        real_values, real_derived = kref.RefreshCoordinator._prepare_values, type(self.world.store)._derived  # noqa: SLF001

        def after(real: Any) -> Any:
            def dies(*a: Any, **k: Any) -> Any:
                real(*a, **k)
                raise _Killed

            return dies

        steps = [(kb, "scan_and_import", after(real_scan)), (kref.RefreshCoordinator, "build_structure_capture", after(real_capture)),
                 (lc, "apply", after(real_apply)), (sr, "mark_new_columns", after(real_mark)),
                 (kref.RefreshCoordinator, "_prepare_values", after(real_values)),
                 (type(self.world.store), "_derived", after(real_derived))]
        before = self.state()
        for place, name, dies in steps:
            with self.subTest(step=name), mock.patch.object(place, name, dies):
                with self.assertRaises(_Killed):
                    self.service().supervisor.run_now("by_hand")
            self.restart()
            self.assertEqual(self.state(), before, name)
            self.assertEqual(self.number(), total)
        for step in range(1, 6):  # the store's own steps: up to the fourth nothing is committed, the fifth is after it

            def kill(reached: int, at: int = step) -> None:
                if reached == at:
                    raise _Killed

            self.world.store.kill_hook = kill
            with self.subTest(store_step=step):
                with self.assertRaises(_Killed):
                    self.service().supervisor.run_now("by_hand")
                self.restart()
                if step < 5:
                    self.assertEqual(self.state(), before, step)
                self.assertEqual(self.number(), total)
        self.update()
        self.assertEqual(lc.of(self.items())["orders.fee"]["why"], lc.NEW)
        self.assertIn("takings", [n[0] for n in self.entries()["orders.amount"].names])
        self.assertEqual(self.number(), total)

    def test_a_source_that_is_gone_keeps_the_old_layer(self) -> None:
        before = self.state()
        service = self.service()
        with mock.patch.object(kb, "scan_and_import", side_effect=OSError("gone")):
            self.assertFalse(service.supervisor.run_now("by_hand"))
        self.assertEqual(self.state(), before)
        self.assertEqual(service.scheduler.list_runs()[0].result, "failed")


if __name__ == "__main__":
    unittest.main()
