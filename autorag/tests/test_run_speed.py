"""run-speed: the word-search values are prepared once per generation and searched at question time; no right gets weaker.

RED on 797dfc1: there is no `value_store` module (ImportError for every test here), every question reads every text column, and
"average amount per order" does not exist.

Real SQLite file, real build, real rights, real engine, no pack. Numbers come from handwritten SQL on the same file.
"""

from __future__ import annotations

import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag.engine import answer_factory as af
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import policy_gate as pg
from autorag.engine import value_store as vs
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

SRC = rm.SRC
_REGIONS = ("West", "East", "North", "South")
_EMAIL = "pat.example@example.org"
_SECRET_NOTE = "Zebrasecret"


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, region TEXT NOT NULL, email TEXT NOT NULL, "
                     "secret_note TEXT NOT NULL)")
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?)",
                         [(i, _REGIONS[i % 4], _EMAIL.replace("pat", f"pat{i}"), f"{_SECRET_NOTE}{i % 3}") for i in range(1, 41)])
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "amount INTEGER NOT NULL, discount_rate REAL NOT NULL, avg_price REAL NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
                         [(i, (i * 7) % 40 + 1, (i * 13) % 97 + 1, (i % 20) / 100.0, (i % 9) + 1.5) for i in range(1, 201)])
    return path


class _World(rm._World):  # noqa: SLF001 - the same real parts, another database
    def __init__(self, case: unittest.TestCase) -> None:
        with patch.object(rm, "_db", _db):
            super().__init__(case)
        self.hidden = ("secret_note",)
        self.row_rules: tuple[pg.RowRule, ...] = ()
        self.seen: list[str] = []

    def engine(self, auth: Any, extra_hidden: tuple[str, ...] = ()) -> Any:
        generation = self.store.active_generation()
        hidden = (*kb.read_hidden_names(self.store, generation), *self.hidden, *extra_hidden)
        snapshot = kb.read_structure(self.store, generation, SRC)
        egress = EgressGuard.from_config(self.cfg, config_service=self.svc, audit_db_path=self.root / "egress.sqlite",
                                         last_block_path=self.root / "block.json")
        connector = ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(kb.allowed_tables(snapshot, hidden)),
                                                    config_service=self.svc, audit_store=self.audit, egress_guard=egress)
        self.case.addCleanup(connector.close)
        real = connector.execute_query

        def seen(sql: str, *args: Any, **kwargs: Any) -> Any:
            self.seen.append(sql)
            return real(sql, *args, **kwargs)

        connector.execute_query = seen  # type: ignore[method-assign]
        gate = af.make_gate(self.svc, AuthPolicySource(auth, row_rules=self.row_rules))
        entrypoint = kref.AnswerOrchestrator(self.store, AuthAcl(auth, gate), config_service=self.svc)
        return af.build_engine(config_service=self.svc, pack={}, source_id=SRC, store=self.store, connector=connector,
                               egress=egress, audit=self.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)

    def members(self, engine: Any, user: str) -> set[str]:
        catalogue = engine._catalogue_for(self.store.active_generation())  # noqa: SLF001
        self.seen.clear()
        return {value for _, value in catalogue.member_reader(user)}

    def full_reads(self) -> list[str]:
        """The queries that read a whole column (the read this repair removes)."""
        return [sql for sql in self.seen if "DISTINCT" in sql.upper() and "IN (:" not in sql.upper()]

    def stored(self) -> bytes:
        return (self.store.gen_dir(self.store.active_generation()) / vs.VALUES_FILE).read_bytes()


def _ready(case: unittest.TestCase) -> tuple[_World, Any]:
    world = _World(case)
    auth = tr._auth(case)  # noqa: SLF001 - ann (analyst), bob (viewer)
    auth.grant_resource("analyst", [SRC])
    world.build()
    return world, auth


class PreparedStore(unittest.TestCase):
    def test_values_are_prepared_and_no_column_is_read_at_a_question(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        self.assertLessEqual(set(_REGIONS), world.members(engine, "ann"))
        self.assertEqual(world.full_reads(), [])

    def test_hidden_and_personal_columns_are_never_stored(self) -> None:
        world, _auth = _ready(self)
        raw = world.stored()
        self.assertIn(b"West", raw)
        self.assertNotIn(_SECRET_NOTE.encode(), raw)
        self.assertNotIn(b"example.org", raw)

    def test_two_users_with_different_rights(self) -> None:
        world, auth = _ready(self)
        auth.grant_resource("viewer", [SRC])
        auth.grant_resource("viewer", [f"{SRC}/customers/region"], deny_rule=True)
        engine = world.engine(auth)
        self.assertIn("West", world.members(engine, "ann"))
        self.assertNotIn("West", world.members(engine, "bob"))
        self.assertIn("West", world.members(engine, "ann"))

    def test_a_right_taken_away_after_the_build(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        self.assertIn("West", world.members(engine, "ann"))
        auth.grant_resource("analyst", [f"{SRC}/customers"], deny_rule=True)
        self.assertNotIn("West", world.members(engine, "ann"))

    def test_a_table_with_a_row_rule_is_read_live_with_the_rule(self) -> None:
        world, auth = _ready(self)
        world.row_rules = (pg.RowRule("analyst", f"{SRC}/customers", pg.Effect.ALLOW,
                                      (pg.Condition("region", ("West",)),)),)
        found = world.members(world.engine(auth), "ann")
        self.assertIn("West", found)
        self.assertFalse(found & {"East", "North", "South"}, found)
        self.assertTrue(any("customers" in sql for sql in world.full_reads()), world.seen)

    def test_a_name_hidden_after_the_build(self) -> None:
        world, auth = _ready(self)
        found = world.members(world.engine(auth, extra_hidden=("North",)), "ann")
        self.assertIn("West", found)
        self.assertNotIn("North", found)

    def test_a_changed_privacy_policy_makes_the_store_unusable(self) -> None:
        world, _auth = _ready(self)
        stored = vs.decode(world.stored())[SRC]
        self.assertIsNotNone(vs.usable_columns(stored, service=world.svc, hidden_names=world.hidden))
        self.assertIsNone(vs.usable_columns(stored, service=world.svc, hidden_names=(*world.hidden, "another_name")))
        self.assertIsNone(vs.usable_columns({**stored, "policy": "older"}, service=world.svc, hidden_names=world.hidden))

    def test_a_failed_preparation_leaves_the_old_generation_active(self) -> None:
        world, _auth = _ready(self)
        before = world.store.active_generation()
        with patch.object(af, "prepare_values", side_effect=RuntimeError("no")), self.assertRaises(kb.BuildFailed):
            world.build()
        self.assertEqual(world.store.active_generation(), before)


class Freshness(unittest.TestCase):
    def _total(self, world: _World, auth: Any, region: str) -> None:
        out = world.engine(auth).answer(f"What is the total amount in orders for {region}?", "ann")
        expected = world.sql("SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.id = o.customer_id "
                             f"WHERE c.region = '{region}'")
        self.assertEqual(rm._number(self, out), expected)  # noqa: SLF001

    def _confirmed(self) -> tuple[_World, Any]:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        return world, auth

    def test_a_member_added_after_the_build_is_found(self) -> None:
        world, auth = self._confirmed()
        with sqlite3.connect(world.db) as conn:
            conn.execute("UPDATE customers SET region = 'Midwest' WHERE id <= 5")
        self.assertNotIn(b"Midwest", world.stored())
        self._total(world, auth, "Midwest")

    def test_a_column_over_the_limit_is_looked_up_live(self) -> None:
        real = vs.setting
        with patch.object(vs, "setting", lambda service, key: 1 if key == "max_values_per_column" else real(service, key)):
            world, auth = self._confirmed()
        self.assertNotIn(b"West", world.stored())
        self._total(world, auth, "West")


class AverageOfAConfirmedAmount(unittest.TestCase):
    def test_a_confirmed_amount_answers_its_average_per_row(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        out = world.engine(auth).answer("What is the average amount?", "ann")
        self.assertIsNone(out.message_id, out)
        self.assertIn("average amount per order", out.text)
        self.assertAlmostEqual(rm._number(self, out), Decimal(str(world.sql("SELECT AVG(amount) FROM orders"))),  # noqa: SLF001
                               delta=Decimal("0.01"))

    def test_no_average_for_rates_or_stored_averages(self) -> None:
        world, _auth = _ready(self)
        for subject in ("orders.discount_rate", "orders.avg_price"):
            self.assertFalse(any(" per " in s.name for s in world.model().generated if s.column == subject.split(".")[1]))
        with self.assertRaises(ValueError):
            gm.confirm_one(world.store, world.model(), "orders.avg_price", gm.SUM, by="admin")


if __name__ == "__main__":
    unittest.main()
