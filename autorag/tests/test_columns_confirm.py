"""run-columns: "Confirm data" - use a column or keep it hidden; the admin's other words; a pack only for its own database.

RED FIRST (what fails on app-measures 797dfc1): a column decided "hidden" still is a group and a member list; a group answers
without any confirmation; a typed word "sales" does not name the total; a stored answer over a column hidden later is shown again;
the Confirm data page lists no column and has no route to choose; a pack named in the settings is used for every database.

Real SQLite file, real build, real rights, real engine. Every expected number comes from handwritten SQL on the same file.
"""

from __future__ import annotations

import sqlite3
import unittest
from typing import Any
from unittest.mock import patch

from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
from autorag.engine import app_sources
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm
from autorag.engine.config import ConfigService

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_PER_REGION = "What is the number of orders per region?"
_TOTAL = "What is the total amount in orders?"


def _engine(world: rm._World, auth: Any) -> Any:
    """The engine as the app builds it: a group answers only after the admin chose "use"."""
    real = af.build_engine

    def as_the_app(**kwargs: Any) -> Any:
        return real(**{**kwargs, "confirm_groups": True})

    with patch.object(af, "build_engine", as_the_app):
        return world.engine(auth)


def _choose(world: rm._World, subject: str, choice: str, **more: Any) -> None:
    gm.confirm_one(world.store, world.model(), subject, choice, by="admin", **more)


class KeepHidden(unittest.TestCase):
    def test_a_hidden_group_is_in_no_model_and_reads_like_nothing(self) -> None:
        world, auth = rm._ready(self)  # noqa: SLF001
        _choose(world, "customers.region", gm.USE)
        out = _engine(world, auth).answer(_PER_REGION, "ann")
        self.assertIsNone(out.message_id, out)
        _choose(world, "customers.region", gm.HIDDEN)
        build = world.model()
        self.assertNotIn(("customers", "region"), {(d.table, d.column) for d in build.model.dimensions})
        self.assertIn("customers.region", {p.subject for p in build.proposals})  # still on the admin's list
        engine = _engine(world, auth)
        for question in (_PER_REGION, "What is the number of orders for West?"):
            out = engine.answer(question, "ann")
            self.assertIsNotNone(out.message_id, out)
            self.assertNotIn("East", f"{out.text} {out.message}")
        listed = engine.answer("What can you tell me?", "ann")
        self.assertNotIn("region", f"{listed.text} {listed.message}".casefold())

    def test_a_hidden_figure_is_refused_like_an_unknown_word_and_survives_a_rebuild(self) -> None:
        world, auth = rm._ready(self)  # noqa: SLF001
        _choose(world, "orders.amount", gm.SUM)
        self.assertEqual(rm._number(self, _engine(world, auth).answer(_TOTAL, "ann")),  # noqa: SLF001
                         world.sql("SELECT SUM(amount) FROM orders"))
        _choose(world, "orders.amount", gm.HIDDEN)
        for _round in range(2):
            build = world.model()
            self.assertNotIn(("orders", "amount"), {(m.table, m.column) for m in build.model.measures})
            self.assertFalse([s for s in build.generated if (s.table, s.column) == ("orders", "amount")])
            out = _engine(world, auth).answer(_TOTAL, "ann")
            self.assertIsNotNone(out.message_id, out)
            # never a word about it (a "not confirmed" reply may speak of the amount of ANOTHER table, as if orders had none)
            self.assertNotIn(f"{rm.SRC}/orders/amount", out.resources, out)
            world.build()
        _choose(world, "orders.amount", gm.SUM)
        self.assertEqual(rm._number(self, _engine(world, auth).answer(_TOTAL, "ann")),  # noqa: SLF001
                         world.sql("SELECT SUM(amount) FROM orders"))


class NothingBeforeTheAdmin(unittest.TestCase):
    def test_a_group_waits_and_the_recommended_choices_leave_personal_ones(self) -> None:
        world, auth = rm._ready(self)  # noqa: SLF001
        out = _engine(world, auth).answer(_PER_REGION, "ann")
        self.assertIsNotNone(out.message_id, out)
        count = _engine(world, auth).answer("What is the number of orders?", "ann")
        self.assertEqual(rm._number(self, count), world.sql("SELECT COUNT(*) FROM orders"))  # noqa: SLF001
        done = gm.confirm_all_clear(world.store, world.model(), by="admin")
        self.assertIn("customers.region", done)
        self.assertIsNone(_engine(world, auth).answer(_PER_REGION, "ann").message_id)

    def test_after_the_build_a_group_is_usable_at_once_and_a_personal_one_says_it_is_not_confirmed(self) -> None:
        rows = [(i, ("North", "East", "West")[i % 3], ("light", "heavy")[i % 2], (i * 7) % 61 + 1) for i in range(1, 101)]
        world, auth = rm._shaped(self, [("CREATE TABLE parcels (id INTEGER PRIMARY KEY, zone TEXT NOT NULL, "  # noqa: SLF001
                                         "weight TEXT NOT NULL, amount INTEGER NOT NULL)", "parcels", rows)])
        _choose(world, "parcels.amount", gm.SUM)
        engine = world.engine(auth)  # as the app builds it: the default of the setting
        by_zone = engine.answer("What is the total amount in parcels by zone?", "ann")
        self.assertIsNone(by_zone.message_id, by_zone)
        by_weight = engine.answer("What is the total amount in parcels by weight?", "ann")
        self.assertEqual(by_weight.message_id, "CAT-REFUSE-PROTECTED", by_weight)  # it may be a person's: protected, not asked
        _choose(world, "parcels.weight", gm.USE)
        out = world.engine(auth).answer("What is the total amount in parcels by weight?", "ann")
        self.assertIsNone(out.message_id, out)

    def test_a_personal_column_is_never_part_of_the_one_click(self) -> None:
        rows = [(i, f"c{i % 7}", (i * 7) % 61 + 1) for i in range(1, 61)]
        world, _auth = rm._shaped(self, [("CREATE TABLE person (id INTEGER PRIMARY KEY, birth_place TEXT NOT NULL, "  # noqa: SLF001
                                          "salary INTEGER NOT NULL)", "person", rows)])
        done = gm.confirm_all_clear(world.store, world.model(), by="admin")
        self.assertFalse({"person.birth_place", "person.salary"} & set(done))


class OtherWords(unittest.TestCase):
    def test_the_typed_word_names_the_total_and_a_shared_word_asks_back(self) -> None:
        world, auth = rm._ready(self)  # noqa: SLF001
        _choose(world, "orders.amount", gm.SUM, words=("sales",))
        out = _engine(world, auth).answer("What is the total sales?", "ann")
        self.assertEqual(rm._number(self, out), world.sql("SELECT SUM(amount) FROM orders"))  # noqa: SLF001
        _choose(world, "payments.amount", gm.SUM, words=("sales",))
        out = _engine(world, auth).answer("What is the total sales?", "ann")
        self.assertIsNotNone(out.message_id, out)

    def test_a_word_for_a_group(self) -> None:
        world, auth = rm._ready(self)  # noqa: SLF001
        _choose(world, "customers.region", gm.USE, words=("area",))
        out = _engine(world, auth).answer("What is the number of orders per area?", "ann")
        self.assertIsNone(out.message_id, out)
        self.assertIn("West", out.text)


class PackOnlyForItsDatabase(unittest.TestCase):
    def _cfg(self, name: str, assigned: str) -> Any:
        entry = {"id": "x", "dialect": "sqlite", "server": "local", "database": "x.sqlite"}
        if assigned:
            entry["domain_pack"] = assigned
        values = {"knowledge.active_domain_pack": name, "sources.sql_connections": [entry]}
        return type("Cfg", (), {"get": staticmethod(values.get)})()

    def test_a_pack_counts_only_where_it_is_assigned(self) -> None:
        svc = ConfigService()
        pack = {"pack": {"id": "p"}}
        self.assertEqual(app_sources.assigned_pack(self._cfg("p", ""), svc, pack), {})
        self.assertEqual(app_sources.assigned_pack(self._cfg("p", "other"), svc, pack), {})
        self.assertEqual(app_sources.assigned_pack(self._cfg("p", "p"), svc, pack), pack)

    def test_a_pack_that_does_not_fit_is_dropped_and_a_look_alike_column_is_doubtful(self) -> None:
        from autorag.engine import discovery

        def column(name: str, ordinal: int) -> discovery.ColumnInfo:
            return discovery.ColumnInfo(name=name, type_name="INTEGER", nullable=False, ordinal=ordinal, checked=True,
                                        distinct_count=50)

        table = discovery.TableInfo(schema_name="main", name="t",
                                    columns=[column("charge_amount", 1), column("units", 2)])
        snapshot = discovery.Snapshot(dialect="sqlite", tables=[table])
        foreign = {"standard_fields": {"pay_amount": {}, "staff_id": {}, "shift_minutes": {}}}
        self.assertFalse(am.pack_fits(foreign, snapshot, 0.5))
        pack = {"standard_fields": {"pay_amount": {}, "units": {}}}
        self.assertTrue(am.pack_fits(pack, snapshot, 0.5))
        self.assertEqual(am.doubtful_bindings(pack, snapshot, {"pay_amount": "t.charge_amount", "units": "t.units"}),
                         {"pay_amount"})


if __name__ == "__main__":
    unittest.main()
