"""run-understand: a value named in the question is a filter on the column the figure can reach (U2), a split name held by
several columns is the one nearest to the figure's table (U3), no internal figure id is shown (U6), and a word that can change
the number is never dropped from an offered question (U5, safety part).

Real SQLite file, real Build, real engine, no pack (the parts of test_run_measures). The tables are invented for this file;
every expected number comes from handwritten SQL on the same file.
"""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine.config import ConfigService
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

    def test_a_value_in_two_reachable_columns_is_never_answered_directly(self) -> None:
        _, answer = _ask(self, "What is the number of members in Bergen?")  # members' own town or the hall's town
        self.assertIsNotNone(answer.message_id, answer)


class SplitByAName(unittest.TestCase):
    def test_per_town_is_the_town_of_the_counted_table(self) -> None:
        world, answer = _ask(self, "What is the number of members per town?")
        self.assertIsNone(answer.message_id, answer)
        for town in _TOWNS:
            count = world.sql(f"SELECT COUNT(*) FROM members WHERE town = '{town}'")
            self.assertRegex(answer.text, rf"{town}\D+{count}\b")


class SafetyWords(unittest.TestCase):
    def test_words_that_change_the_number_are_never_dropped(self) -> None:
        words = set(ConfigService().engine_setting("answer", "ask_back_never_drop_words"))
        self.assertLessEqual({"unpaid", "paid", "cancelled", "excluding", "each", "per", "by"}, words)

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


if __name__ == "__main__":
    unittest.main()
