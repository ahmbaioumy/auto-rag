"""auditready f01: a word that only stands INSIDE a longer value ("books in our catalogue", a series "Exhibition Catalogue")
may be an ordinary word. The reading without it is offered first and says that the word is not used; a narrowed reading that
finds no record is no button; a real part of a value stays possible; a value said in full or in quotes stays as it was.
Three invented worlds, every released number checked against SQL written here."""
from __future__ import annotations

import sqlite3
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from unittest import mock

from autorag.engine import metric_builder as mb
from autorag.engine import plan_way
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_g9_auth_store as ta
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# table, group column, its long value, its other values, second column, its asked value, its other values
_WORLDS: dict[str, tuple[str, str, str, tuple[str, ...], str, str, tuple[str, ...]]] = {
    "library": ("books", "series", "1985 Exhibition Catalogue", ("Poetry", "Travel", "Novels"),
                "language", "French", ("English", "German")),
    "registry": ("records", "office", "Central Register Office", ("North Wing", "South Wing", "Annex"),
                 "priority", "urgent", ("routine", "planned")),
    "depot": ("parts", "family", "Garden Care Supplies", ("Plumbing", "Lighting", "Fasteners"),
              "state", "retired", ("active", "ordered")),
    "fiction": ("stories", "genre", "Sci Fi Genre", ("Drama", "Poetry", "Travel"),
                "language", "French", ("English", "German")),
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
        rows.append((n, first, second, f"{1985 + n % 2}-06-15"))
    with sqlite3.connect(path) as db:
        db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {group} TEXT NOT NULL, {column} TEXT NOT NULL, "
                   "published_date DATE NOT NULL)")
        db.executemany(f"INSERT INTO {table} VALUES (?,?,?,?)", rows)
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

    def test_registry_the_word_for_the_whole_register(self) -> None:
        self._no_record("registry", "How many urgent records are in our register?", "register")

    def test_depot_the_word_said_beside_a_state(self) -> None:
        self._no_record("depot", "How many retired parts are in our care?", "care")

    def test_sci_fi_genre_keeps_a_checked_reading_with_the_filter_marked_unused(self) -> None:
        world, auth = self._world("fiction", overlap=True)
        offered = self._offered(world, auth, "How many French stories are in the sci fi genre?", "ann")
        # the value is said in full, so it is read as the filter it is; a figure without it would be a wrong one
        narrowed = self._count(world, "fiction", ("language", "French"), ("genre", "Sci Fi Genre"))
        self.assertEqual([narrowed], [figure for label, figure in offered if "is not used" not in label], offered)
        self.assertEqual(narrowed, offered[0][1], offered)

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

    def test_date_from_the_expanded_value_is_removed_with_its_filter(self) -> None:
        world, auth = self._world("library", overlap=True)
        offered = self._offered(world, auth, "How many French books are in our catalogue?")
        all_french = self._count(world, "library", ("language", "French"))
        self.assertEqual(all_french, offered[0][1])
        self.assertNotIn("1985", offered[0][0])

    def test_relative_and_short_periods_survive_removing_a_value_word(self) -> None:
        today = date.today()
        cases = (("last year", today.year - 1, 0), ("this month", today.year, today.month), ("March 24", 0, 3))
        for phrase, year, month in cases:
            with self.subTest(phrase=phrase):
                form = {"year": year, "month": month, "date": "published_date",
                        "filters": [{"column": "main.books.series", "value": "1985 Exhibition Catalogue"}]}
                out = plan_way.period_without_removed_value(form, f"in our catalogue {phrase}", today)
                self.assertEqual((year, month), (out["year"], out["month"]))
                self.assertEqual(form["date"], out["date"])

    def test_clicking_the_not_used_reading_does_not_save_its_part_as_a_meaning(self) -> None:
        world, auth = self._world("library", overlap=True)
        original = world.svc.engine_setting
        world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "meanings")
                                                         else original(section, key))
        engine = world.engine(auth)
        card = engine.answer("How many French books are in our catalogue?", "ann", conversation_id="c")
        self.assertTrue(card.choices, card.message)
        self.assertIn("is not used", card.choices[0].label)
        answer = engine.answer(card.choices[0].value, "ann", conversation_id="c")
        self.assertTrue(any("is not used" in text for text in answer.note_texts), answer.note_texts)
        self.assertFalse([row for row in engine._meanings.own("ann") if row["phrase"] == "catalogue"])  # noqa: SLF001

    def test_depot_a_real_part_of_a_value_stays_possible(self) -> None:
        self._with_records("depot", "How many retired parts are there for care?", "care")

    def test_a_value_said_in_full_or_in_quotes_is_as_before(self) -> None:
        world, auth = self._world("library", overlap=True)
        for question in ("How many French books are in the 1985 Exhibition Catalogue?",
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
