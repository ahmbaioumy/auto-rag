"""auditready f01: a word that only stands INSIDE a longer value ("books in our catalogue", a series "Exhibition Catalogue")
may be an ordinary word. The reading without it is offered first and says that the word is not used; a narrowed reading that
finds no record is no button; a real part of a value stays possible; a value said in full or in quotes stays as it was.
Three invented worlds, every released number checked against SQL written here."""
from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag.engine import metric_builder as mb
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_g9_auth_store as ta
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# table, group column, its long value, its other values, second column, its asked value, its other values
_WORLDS: dict[str, tuple[str, str, str, tuple[str, ...], str, str, tuple[str, ...]]] = {
    "library": ("books", "series", "Exhibition Catalogue", ("Poetry", "Travel", "Novels"),
                "language", "French", ("English", "German")),
    "clinic": ("visits", "ward", "Central Register Office", ("North Wing", "South Wing", "Annex"),
               "urgency", "urgent", ("routine", "planned")),
    "depot": ("parts", "family", "Garden Care Supplies", ("Plumbing", "Lighting", "Fasteners"),
              "state", "retired", ("active", "ordered")),
}


def _make(path: Path, spec: tuple[Any, ...], overlap: bool) -> Path:
    """`overlap` False: no row with the asked value stands under the long value."""
    table, group, long, others, column, asked, rest = spec
    rows = []
    for n in range(1, 121):
        first = long if n % 4 == 0 else others[n % 3]
        second = asked if n % 3 == 0 else rest[n % 2]
        if not overlap and first == long and second == asked:
            second = rest[0]
        rows.append((n, first, second))
    with sqlite3.connect(path) as db:
        db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {group} TEXT NOT NULL, {column} TEXT NOT NULL)")
        db.executemany(f"INSERT INTO {table} VALUES (?,?,?)", rows)
    return path


class InsideAValue(unittest.TestCase):
    def _world(self, name: str, overlap: bool) -> tuple[Any, Any]:
        with mock.patch.object(trm, "_db", lambda path: _make(path, _WORLDS[name], overlap)):
            world = trm._World(self)  # noqa: SLF001
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        shipped = world.svc.engine_setting  # a clicked reading is not saved: the same question is asked once per button
        world.svc.engine_setting = lambda section, key: ("off" if (section, key) == ("answer", "meanings")
                                                         else shipped(section, key))
        return world, auth

    def _offered(self, world: Any, auth: Any, question: str, user: str = "ann") -> list[tuple[str, int | None]]:
        """(label, figure after the click) of every button; no figure may stand before the click."""
        engine = world.engine(auth)
        first = engine.answer(question, user, conversation_id="c")
        self.assertTrue(first.choices, f"{question} | {first.message_id} {first.message} {first.text}")
        self.assertFalse(first.text, question)
        out = []
        for place in range(len(first.choices) - 1):
            card = engine.answer(question, user, conversation_id="c")
            answer = engine.answer(card.choices[place].value, user, conversation_id="c")
            figure = None if answer.message_id else int(trm._number(self, answer))  # noqa: SLF001
            out.append((card.choices[place].label, figure))
        print(question, out)
        return out

    def _count(self, world: Any, name: str, *filters: tuple[str, str]) -> int:
        where = " AND ".join(f"{column} = '{value}'" for column, value in filters)
        return int(world.sql(f"SELECT COUNT(*) FROM {_WORLDS[name][0]} WHERE {where}"))

    def _no_record(self, name: str, question: str, word: str) -> None:
        world, auth = self._world(name, overlap=False)
        _, _, long, _, column, asked, _ = _WORLDS[name]
        offered = self._offered(world, auth, question)
        self.assertIn(f"('{word}' is not used)", offered[0][0])
        self.assertEqual(offered[0][1], self._count(world, name, (column, asked)))
        self.assertFalse([label for label, _ in offered if long in label], offered)
        self.assertNotIn(0, [figure for _, figure in offered])

    def test_library_the_word_for_the_whole_collection(self) -> None:
        self._no_record("library", "How many French books are in our catalogue?", "catalogue")

    def test_clinic_the_word_for_the_whole_register(self) -> None:
        self._no_record("clinic", "How many urgent visits are in our register?", "register")

    def test_depot_the_word_said_beside_a_state(self) -> None:
        self._no_record("depot", "How many retired parts are in our care?", "care")

    def _with_records(self, name: str, question: str, word: str) -> None:
        world, auth = self._world(name, overlap=True)
        _, group, long, _, column, asked, _ = _WORLDS[name]
        offered = self._offered(world, auth, question)
        self.assertIn(f"('{word}' is not used)", offered[0][0])
        self.assertEqual(offered[0][1], self._count(world, name, (column, asked)))
        narrowed = [(label, figure) for label, figure in offered if long in label]
        self.assertTrue(narrowed, offered)
        self.assertNotIn("is not used", narrowed[0][0])
        self.assertEqual(narrowed[0][1], self._count(world, name, (column, asked), (group, long)))

    def test_library_a_real_part_of_a_value_stays_possible(self) -> None:
        self._with_records("library", "How many French books are in our catalogue?", "catalogue")

    def test_depot_a_real_part_of_a_value_stays_possible(self) -> None:
        self._with_records("depot", "How many retired parts are there for care?", "care")

    def test_depot_the_column_named_beside_the_part_still_has_both(self) -> None:
        """"the care family": nothing can be read without the word but the same count without that filter."""
        world, auth = self._world("depot", overlap=True)
        offered = self._offered(world, auth, "How many parts are in the care family?")
        self.assertEqual(offered[0][1], int(world.sql("SELECT COUNT(*) FROM parts")))
        self.assertIn("('care' is not used)", offered[0][0])
        self.assertIn(self._count(world, "depot", ("family", "Garden Care Supplies")),
                      [figure for label, figure in offered if "Garden Care Supplies" in label])

    def test_a_value_said_in_full_or_in_quotes_is_as_before(self) -> None:
        world, auth = self._world("library", overlap=True)
        for question in ("How many French books are in the Exhibition Catalogue?",
                         'How many French books are in our "catalogue"?'):
            engine = world.engine(auth)
            out = engine.answer(question, "ann", conversation_id="c")
            said = " ".join((out.text, out.message, *(c.label for c in out.choices)))
            print(question, said)
            self.assertNotIn("is not used", said)
            self.assertTrue("Exhibition Catalogue" in said or out.text, said)

    def test_a_closed_column_gives_no_value(self) -> None:
        world, auth = self._world("library", overlap=True)
        auth.ensure_role("limited")
        auth.create_user("carl", ta._PW, roles=("limited",), must_change=False)  # noqa: SLF001
        auth.grant_resource("limited", [trm.SRC])
        auth.grant_resource("limited", [f"{p}/series" for p in mb.table_paths(("books",), trm.SRC)], deny_rule=True)
        engine = world.engine(auth)
        for question in ("How many French books are in our catalogue?", "How many books are in exhibition?"):
            out = engine.answer(question, "carl", conversation_id="c")
            said = " ".join((out.text, out.message, *(c.label for c in out.choices)))
            print(question, said)
            self.assertNotIn("Exhibition", said)


if __name__ == "__main__":
    unittest.main()
