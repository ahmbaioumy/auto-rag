"""A value said in a question: which column it filters. Real SQLite file, real Build, real engine, no model, no pack.

The tables are invented for this file (breweries, people, visits), every one that holds a town has its own; every expected
number comes from handwritten SQL on the same file. Never a number filtered by a column far away."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine.config import get_message
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = trm.setUpModule  # noqa: N816
tearDownModule = trm.tearDownModule  # noqa: N816


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE breweries (id INTEGER PRIMARY KEY, town TEXT NOT NULL)")
        conn.executemany("INSERT INTO breweries VALUES (?, ?)", [(i, ("Boston", "Hopton", "Boston", "Malby")[i % 4])
                                                                 for i in range(1, 13)])
        conn.execute("CREATE TABLE people (id INTEGER PRIMARY KEY, town TEXT NOT NULL, kind TEXT NOT NULL, joined DATE NOT NULL)")
        conn.executemany("INSERT INTO people VALUES (?, ?, ?, ?)",
                         [(i, ("Sacramento", "Boston", "Harbor")[i % 3], ("member", "guest")[i % 2],
                           f"202{3 + i % 2}-0{1 + i % 9}-1{i % 10}") for i in range(1, 61)])
        conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES people(id), "
                     "brewery_id INTEGER NOT NULL REFERENCES breweries(id), visit_date DATE NOT NULL)")
        conn.executemany("INSERT INTO visits VALUES (?, ?, ?, ?)",
                         [(i, (i * 7) % 60 + 1, (i * 5) % 12 + 1, f"202{3 + i % 2}-0{1 + i % 9}-1{i % 10}")
                          for i in range(1, 241)])
    return path


class _Town(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        original = trm._db  # noqa: SLF001
        trm._db = lambda path: _db(path)  # noqa: SLF001 - the same world over this file's tables
        try:
            super().__init__(case)
        finally:
            trm._db = original  # noqa: SLF001
        self.hidden = ()


_PEOPLE = "SELECT COUNT(*) FROM visits v JOIN people p ON p.id = v.person_id WHERE p.town = "


class ValuePlaces(unittest.TestCase):
    def _engine(self, deny: tuple[str, ...] = ()) -> Any:
        self.world = _Town(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        if deny:
            auth.grant_resource("analyst", [f"{trm.SRC}/{name}" for name in deny], deny_rule=True)
        self.world.build()
        return self.world.engine(auth)

    def _number(self, answer: Any, sql: str) -> None:
        self.assertIsNone(answer.message_id, answer)
        self.assertEqual(trm._number(self, answer), self.world.sql(sql))  # noqa: SLF001

    def _card(self, engine: Any, question: str, *named: str) -> list[str]:
        """No number at once; buttons, each a sentence that names the column and the table of its filter."""
        answer = engine.answer(question, "ann", conversation_id="c")
        self.assertIsNotNone(answer.message_id, answer)
        buttons = [c.value for c in answer.choices if c.value != get_message("PLAN-SAY-NONE")]
        self.assertTrue(1 <= len(buttons) <= 3, answer)
        for table in named:
            self.assertTrue(any(f"town of {table}" in b.casefold() for b in buttons), (table, buttons))
        return buttons

    def test_the_counted_tables_own_column_wins_and_live_in_is_no_latest_data(self) -> None:
        engine = self._engine()
        for town in ("Sacramento", "Boston"):
            self._number(engine.answer(f"How many people live in {town}?", "ann"),
                         f"SELECT COUNT(*) FROM people WHERE town = '{town}'")

    def test_the_own_column_of_an_answer_given_at_once_is_named_beside_the_figure(self) -> None:
        engine = self._engine()
        answer = engine.answer("How many people live in Boston?", "ann")  # breweries have a town too
        self._number(answer, "SELECT COUNT(*) FROM people WHERE town = 'Boston'")
        said = " ".join(answer.note_texts).casefold()
        self.assertIn("only where town of people is boston", said, answer)
        self.assertEqual(said.count("only where town"), 1, answer)

    def test_a_value_only_in_one_parent_table_is_answered_and_named(self) -> None:
        engine = self._engine()
        answer = engine.answer("How many visits were in Harbor?", "ann")
        self._number(answer, _PEOPLE + "'Harbor'")
        said = " ".join(note.message_id for note in answer.answer_notes)
        self.assertIn("PLAN-SAY-FILTER-ELSEWHERE", said, answer)

    def test_year_plus_place(self) -> None:
        engine = self._engine()
        self._number(engine.answer("How many visits were in Harbor in 2024?", "ann"),
                     _PEOPLE + "'Harbor' AND v.visit_date LIKE '2024%'")

    def test_grouping_plus_place(self) -> None:
        engine = self._engine()
        answer = engine.answer("How many visits per kind were in Harbor?", "ann")
        self.assertIsNone(answer.message_id, answer)
        for kind in ("member", "guest"):
            count = self.world.sql(f"{_PEOPLE}'Harbor' AND p.kind = '{kind}'")
            if count:
                self.assertRegex(answer.text, rf"{kind}\D+{count}\b")

    def test_two_tables_far_from_the_count_are_asked_and_the_click_calculates(self) -> None:
        engine = self._engine()
        buttons = self._card(engine, "How many visits were in Boston?", "people", "breweries")
        brewery = next(b for b in buttons if "town of breweries" in b.casefold())
        self._number(engine.answer(brewery, "ann", conversation_id="c"),
                     "SELECT COUNT(*) FROM visits v JOIN breweries b ON b.id = v.brewery_id WHERE b.town = 'Boston'")

    def test_a_column_reached_by_a_detour_is_never_answered_at_once(self) -> None:
        engine = self._engine()
        answer = engine.answer("How many people live in Hopton?", "ann", conversation_id="c")
        self.assertIsNotNone(answer.message_id, answer)

    def test_a_protected_own_column_of_the_same_name_is_said_and_never_replaced_silently(self) -> None:
        engine = self._engine(deny=("people/town",))
        answer = engine.answer("How many people live in Boston?", "ann", conversation_id="c")
        self.assertIsNotNone(answer.message_id, answer)
        for choice in answer.choices:
            if choice.value != get_message("PLAN-SAY-NONE"):
                self.assertIn("town of breweries", choice.value.casefold(), answer)
                self.assertIn("I did not look in town of", answer.message, answer)


if __name__ == "__main__":
    unittest.main()
