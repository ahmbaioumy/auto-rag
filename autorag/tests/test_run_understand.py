"""run-understand: a value named in the question is a filter on the column the figure can reach (U2), a split name held by
several columns is the one nearest to the figure's table (U3), no internal figure id is shown (U6), and a question with a word
that can change the number is never answered directly (U5, safety part).

Real SQLite file, real Build, real engine, no pack (the parts of test_run_measures). The tables are invented for this file;
every expected number comes from handwritten SQL on the same file.
"""

from __future__ import annotations

import contextlib
import dataclasses
import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import answer_engine as ae
from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = trm.setUpModule  # noqa: N816
tearDownModule = trm.tearDownModule  # noqa: N816

_TOWNS = ("Oslo", "Bergen", "Tromso")


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE halls (id INTEGER PRIMARY KEY, town TEXT NOT NULL)")
        conn.executemany("INSERT INTO halls VALUES (?, ?)", [(i, _TOWNS[(i // 2) % 3]) for i in range(1, 13)])
        conn.execute("CREATE TABLE members (id INTEGER PRIMARY KEY, hall_id INTEGER NOT NULL REFERENCES halls(id), "
                     "town TEXT NOT NULL)")
        conn.executemany("INSERT INTO members VALUES (?, ?, ?)",
                         [(i, (i * 5) % 12 + 1, _TOWNS[i % 3]) for i in range(1, 61)])
        conn.execute("CREATE TABLE vendors (id INTEGER PRIMARY KEY, town TEXT NOT NULL)")  # no link to members
        conn.executemany("INSERT INTO vendors VALUES (?, ?)", [(i, _TOWNS[i % 3]) for i in range(1, 31)])
        conn.execute("CREATE TABLE drivers (id INTEGER PRIMARY KEY, home_town TEXT NOT NULL)")
        conn.execute("CREATE TABLE depots (id INTEGER PRIMARY KEY, town TEXT NOT NULL)")
        conn.execute("CREATE TABLE suppliers (id INTEGER PRIMARY KEY, town TEXT NOT NULL)")
        towns = [(i, "Lima" if i % 2 == 0 else "Quito") for i in range(1, 31)]
        conn.executemany("INSERT INTO drivers VALUES (?, ?)", towns)
        conn.executemany("INSERT INTO depots VALUES (?, ?)", towns)
        conn.executemany("INSERT INTO suppliers VALUES (?, ?)", towns)
        conn.execute("CREATE TABLE deliveries (id INTEGER PRIMARY KEY, driver_id INTEGER NOT NULL REFERENCES drivers(id), "
                     "depot_id INTEGER NOT NULL REFERENCES depots(id), supplier_id INTEGER NOT NULL REFERENCES suppliers(id), "
                     "town TEXT NOT NULL)")
        conn.executemany("INSERT INTO deliveries VALUES (?, ?, ?, ?, ?)",
                         [(i, i, i, i, "Lima" if i % 2 == 0 else "Quito") for i in range(1, 31)])
    return path


class _Halls(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        original = trm._db  # noqa: SLF001
        trm._db = lambda path: _db(path)  # noqa: SLF001 - the same world over this file's tables
        try:
            super().__init__(case)
        finally:
            trm._db = original  # noqa: SLF001
        self.hidden = ()


def _ask(case: unittest.TestCase, question: str) -> tuple[_Halls, Any]:
    world = _Halls(case)
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [trm.SRC])
    world.build()
    return world, world.engine(auth).answer(question, "ann")


class ValueIsAFilter(unittest.TestCase):
    def test_a_value_held_by_an_unreachable_column_too_filters_the_reachable_one(self) -> None:
        world, answer = _ask(self, "What is the number of vendors in Bergen?")
        self.assertEqual(trm._number(self, answer), world.sql("SELECT COUNT(*) FROM vendors WHERE town = 'Bergen'"))  # noqa: SLF001

    def test_a_value_the_counted_table_holds_itself_is_read_there_and_named(self) -> None:
        # members' own town or the hall's town: the counted table's own column (ruling of 26 Dec), said with the number
        world, answer = _ask(self, "What is the number of members in Bergen?")
        self.assertEqual(trm._number(self, answer), world.sql("SELECT COUNT(*) FROM members WHERE town = 'Bergen'"))  # noqa: SLF001
        self.assertIn("members_town = Bergen", answer.scope)

    def test_a_reachable_column_with_the_same_value_is_not_hidden_by_the_group_flag(self) -> None:
        # Both members.town and halls.town contain Bergen. The own-column ruling selects members.town.
        world, answer = _ask(self, "What is the number of members in Bergen?")
        self.assertEqual(trm._number(self, answer), world.sql("SELECT COUNT(*) FROM members WHERE town = 'Bergen'"))  # noqa: SLF001
        self.assertIn("members_town = Bergen", answer.scope)

    def test_every_matching_town_column_is_available_before_own_column_priority(self) -> None:
        world = _Halls(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        engine = world.engine(auth)
        model = engine._catalogue.model  # noqa: SLF001
        town_ids = {dimension.id for dimension in model.dimensions if dimension.column == "town"}
        self.assertTrue({"members.town", "halls.town"} <= town_ids)
        self.assertEqual(engine._value_places(town_ids, "members", "Bergen", "metric", ae._Call()),  # noqa: SLF001
                         {"members.town"})

    def test_four_exact_reachable_places_keep_the_counted_table_column_first(self) -> None:
        world = _Halls(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        engine = world.engine(auth)
        model = engine._catalogue.model  # noqa: SLF001
        found = {dimension.id for dimension in model.dimensions
                 if (dimension.table, dimension.column) in {
                     ("deliveries", "town"), ("drivers", "home_town"), ("depots", "town"), ("suppliers", "town")}}
        self.assertEqual(len(found), 4)
        self.assertEqual(engine._value_places(found, "deliveries", "Lima", "metric", ae._Call()),  # noqa: SLF001
                         {"deliveries.town"})

    def test_two_or_more_non_own_exact_matches_remain_a_question(self) -> None:
        world = _Halls(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        engine = world.engine(auth)
        found = {dimension.id for dimension in engine._catalogue.model.dimensions  # noqa: SLF001
                 if (dimension.table, dimension.column) in {
                     ("drivers", "home_town"), ("depots", "town"), ("suppliers", "town")}}
        self.assertEqual(len(found), 3)
        ordered = sorted(found)
        for count in (2, len(ordered)):
            with self.assertRaises(ae._Stop) as caught:  # noqa: SLF001
                engine._value_places(set(ordered[:count]), "deliveries", "Lima", "metric", ae._Call())  # noqa: SLF001
            self.assertEqual(set(caught.exception.answer.labels), set(ordered[:count]))

    def test_one_reachable_exact_match_is_the_only_non_own_filter(self) -> None:
        world = _Halls(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        engine = world.engine(auth)
        self.assertEqual(engine._value_places({"drivers.home_town"}, "deliveries", "Lima", "metric", ae._Call()),  # noqa: SLF001
                         {"drivers.home_town"})

    def test_follow_up_value_lookup_checks_every_matching_column(self) -> None:
        world = _Halls(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        engine = world.engine(auth)
        catalogue = engine.catalogue_now()
        entries = engine._plan_way._listing(catalogue, "ann")  # noqa: SLF001
        found = engine._plan_way._values(catalogue, entries, "and in Lima?", "ann")  # noqa: SLF001
        self.assertTrue({"deliveries.town", "drivers.home_town", "depots.town", "suppliers.town"} <=
                        {column for column, value in found if value == "Lima"})


class SplitByAName(unittest.TestCase):
    def test_per_town_is_the_town_of_the_counted_table(self) -> None:
        world, answer = _ask(self, "What is the number of members per town?")
        self.assertIsNone(answer.message_id, answer)
        for town in _TOWNS:
            count = world.sql(f"SELECT COUNT(*) FROM members WHERE town = '{town}'")
            self.assertRegex(answer.text, rf"{town}\D+{count}\b")


class SafetyWords(unittest.TestCase):
    def test_a_question_with_such_a_word_gives_no_number(self) -> None:
        _, answer = _ask(self, "What is the number of unpaid vendors?")
        self.assertIsNotNone(answer.message_id, answer)


class OneKeyDeclaredTwice(unittest.TestCase):
    def test_primary_key_that_is_also_unique_does_not_stop_the_build(self) -> None:
        def twice(path: Path) -> Path:
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE lockers (id INTEGER UNIQUE NOT NULL PRIMARY KEY, town TEXT NOT NULL)")
                conn.executemany("INSERT INTO lockers VALUES (?, ?)", [(i, _TOWNS[i % 3]) for i in range(1, 31)])
            return path

        original, trm._db = trm._db, twice  # noqa: SLF001
        try:
            world = trm._World(self)  # noqa: SLF001
        finally:
            trm._db = original  # noqa: SLF001
        world.hidden = ()
        self.assertIsNotNone(world.build().generation)


class NoInternalIdInARefusal(unittest.TestCase):
    def test_an_unconfirmed_link_refusal_names_the_figure_readably(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        with contextlib.closing(sqlite3.connect(world.db)) as conn:  # the link orders -> customers is not declared
            conn.executescript("ALTER TABLE orders RENAME TO declared; CREATE TABLE orders AS SELECT * FROM declared; "
                               "DROP TABLE declared; CREATE UNIQUE INDEX orders_key ON orders (id);")
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        out = world.engine(auth).answer("What is the total amount in orders for West?", "ann")
        self.assertEqual(out.message_id, mg.MSG_LINK_UNCONFIRMED, out)
        self.assertNotIn("gf_", out.message)
        self.assertIn("confirm", out.message.casefold())


class AStateWordIsNeverLeftOutOfAnOfferedQuestion(unittest.TestCase):
    def test_no_button_counts_all_rows_when_a_state_was_asked(self) -> None:
        _, answer = _ask(self, "How many vendors were closed late?")
        self.assertIsNotNone(answer.message_id, answer)
        self.assertEqual([c.value for c in answer.choices if "vendors" in c.value.casefold()], [], answer)


if __name__ == "__main__":
    unittest.main()
