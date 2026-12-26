"""run-update2 U2/U3: what an admin confirmed survives an update and a rebuild; what no longer fits is named, never used and
never lost silently; a structure change does not stop the schedule."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine.app_update import create_update_service, lost_decisions
from autorag.tests import test_app3_rights as tr
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _App, _numbers
from autorag.tests.test_run_measures import SRC, _NO_PACK, _World

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


def _change(world: _World, *statements: str) -> None:
    with closing(sqlite3.connect(world.db)) as conn, conn:
        for statement in statements:
            conn.execute(statement)


def _decisions(world: _World) -> dict:
    with world.store.reader_for(world.store.active_generation()) as reader:
        return {(c.kind, c.subject): c for c in kb.confirmations_from_items(reader.read_items())}


def _lost(world: _World) -> set:
    return {(item.place, item.why) for item in lost_decisions(world.store, SRC, _NO_PACK, world.svc)}


def _used(world: _World) -> set:
    return {f"{m.table}.{m.column}" for m in world.model().model.measures}


class Survival(unittest.TestCase):
    def _confirmed(self) -> tuple[_World, str]:
        world = _World(self)
        world.build()
        for subject, choice, time in (("orders.amount", "sum", "order_date"), ("payments.amount", "sum", ""),
                                      ("stock.stock_level", "last", "")):
            gm.confirm_one(world.store, world.model(), subject, choice, by="ada", words=("money " + subject.split(".")[0],),
                           time_column=time, config_service=world.svc)
        gm.confirm_one(world.store, world.model(), "orders.discount_rate", gm.HIDDEN, by="ada", config_service=world.svc)
        link = next(s for s in world.model().link_states if (s.child, s.parent) == ("orders", "customers"))
        kb.save_confirmations(world.store, [am.Confirmation(am.Q_LINK, link.subject, am.ACCEPT)])
        self.assertEqual(_lost(world), set())
        return world, link.subject

    def _update(self, world: _World):
        service = create_update_service(store=world.store, source=world.source, pack=_NO_PACK, config_service=world.svc,
                                        audit=world.audit)
        self.addCleanup(service.stop)
        self.assertTrue(service.supervisor.run_now("by_hand"), service.scheduler.list_runs()[0])
        return service

    def test_new_table_and_new_column_keep_everything_and_block_nothing(self) -> None:
        world, _link = self._confirmed()
        before = _decisions(world)
        _change(world, "CREATE TABLE returns (id INTEGER PRIMARY KEY, amount INTEGER NOT NULL)",
                "INSERT INTO returns SELECT id, amount FROM payments", "ALTER TABLE orders ADD COLUMN fee INTEGER",
                "UPDATE orders SET fee = id % 9 + 1")
        service = self._update(world)
        self.assertEqual(_lost(world), set())
        self.assertEqual({k: v.choice for k, v in _decisions(world).items()}, {k: v.choice for k, v in before.items()})
        self.assertFalse(any(key[1] in ("orders.fee", "returns.amount") for key in _decisions(world)))  # nothing confirms itself
        self.assertFalse(service.supervisor._auto_blocked)
        world.build()  # a rebuild keeps them as well
        self.assertEqual({k: v.choice for k, v in _decisions(world).items()}, {k: v.choice for k, v in before.items()})
        self.assertEqual(_lost(world), set())

    def test_renamed_retyped_removed_and_broken_link_are_named_and_not_used(self) -> None:
        world, _link = self._confirmed()
        count = len(_decisions(world))
        _change(world, "ALTER TABLE payments RENAME COLUMN amount TO paid",
                "ALTER TABLE orders RENAME COLUMN amount TO old_amount", "ALTER TABLE orders ADD COLUMN amount TEXT",
                "UPDATE orders SET amount = 'n' || old_amount", "DROP TABLE stock",
                "ALTER TABLE orders RENAME COLUMN customer_id TO buyer")
        service = self._update(world)
        expected = {("payments.amount", "gone"), ("orders.amount", "changed"), ("stock.stock_level", "gone"),
                    ("orders > customers", "gone")}
        self.assertEqual(_lost(world), expected)
        self.assertFalse({"payments.paid", "payments.amount", "orders.amount", "stock.stock_level"} & _used(world))
        self.assertEqual(len(_decisions(world)), count)  # nothing confirmed is deleted
        self.assertFalse(service.supervisor._auto_blocked)
        world.build()
        self.assertEqual(_lost(world), expected)
        self.assertEqual(len(_decisions(world)), count)
    def test_the_admin_sees_what_changed_once_and_rows_per_table(self) -> None:
        world, _link = self._confirmed()
        _change(world, "INSERT INTO payments VALUES (500, 1, 7), (501, 2, 8), (502, 3, 9)",
                "UPDATE payments SET amount = amount + 1 WHERE id = 1", "DELETE FROM payments WHERE id = 2")
        service = self._update(world)
        rows = {table: (before, now) for table, before, now in service.scheduler.list_runs()[0].table_rows}
        self.assertEqual(rows["main.payments"], (120, 122))
        self.assertEqual(rows["main.customers"], (40, 40))
        self.assertEqual(service.scheduler.list_runs()[0].tables_changed, ())  # the structure; data is read live
        self.assertEqual(service.changes(), ())
        _change(world, "DROP TABLE stock")
        service = self._update(world)
        self.assertEqual({(c.place, c.why) for c in service.snapshot()["changes"]}, {("stock.stock_level", "gone")})
        service.changes_seen()
        self.assertEqual(service.changes(), ())
        self.assertEqual(_lost(world), {("stock.stock_level", "gone")})  # seen, not deleted


class ChosenTableGone(unittest.TestCase):
    """U3: without this the next version answered nothing at all."""

    def test_the_old_version_stays_answerable_and_the_admin_is_led_to_the_tables(self) -> None:
        app = _App(self)
        app.svc.save({"sources": {"selected_tables": ["main.sale", "main.refund", "main.invoice"]}})
        app.cfg = app.svc.load()
        app.build()
        app.confirm_review()
        _gate, _entry, answers = app.parts()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack, config_service=app.svc,
                                        audit=app.audit)
        self.addCleanup(service.stop)
        with closing(sqlite3.connect(app.db)) as conn, conn:
            conn.execute("DROP TABLE refund")
        generation = app.store.active_generation()
        self.assertFalse(service.supervisor.run_now("by_hand"))
        self.assertEqual(app.store.active_generation(), generation)
        failed = service.snapshot()["failed"]
        self.assertEqual(failed.failure_kind, "structure_changed")
        self.assertIn("main.refund", failed.changed_items)
        self.assertIn(app.total("sale", "amount"), _numbers(answers.ask("ann", "gone", _AMOUNT_Q).text))
        app.svc.save({"sources": {"selected_tables": ["main.sale", "main.invoice"]}})
        app.cfg = app.svc.load()
        self.assertTrue(service.supervisor.run_now("by_hand"))  # nothing else to do: the schedule goes on


if __name__ == "__main__":
    unittest.main()
