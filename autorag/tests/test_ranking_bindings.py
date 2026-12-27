"""run-top31: ranking questions over six invented databases, every figure against own SQL.

RED FIRST (on c956a13e): "least" and "worst" offered the LARGEST group as a card; "best" offered one figure only; "the best X in
each Y" ended in a list of figures; "brings the most money" was "nothing has the name you asked for".
"""

from __future__ import annotations

import collections
import re
import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# thing table, its name column, a group column of it, the records table, their link, the amount and the quantity column
_WORLDS = {
    "shop": ("products", "product_name", "category", "order_lines", "product_id", "amount", "quantity"),
    "library": ("books", "title", "genre", "loans", "book_id", "fee_amount", "quantity"),
    "garage": ("vehicles", "vehicle_name", "brand", "repairs", "vehicle_id", "cost_amount", "units"),
    "farm": ("fields", "field_name", "district", "harvests", "field_id", "revenue", "qty"),
    "hotel": ("rooms", "room_name", "floor_zone", "stays", "room_id", "bill_amount", "night_count"),
    "school": ("courses", "course_name", "subject", "enrolments", "course_id", "tuition_amount", "seat_quantity"),
}


def _make(path: Path, spec: tuple[str, ...], seed: int) -> Path:
    thing, name, group, records, link, amount, qty = spec
    with sqlite3.connect(path) as conn:
        conn.execute(f"CREATE TABLE {thing} (id INTEGER PRIMARY KEY, {name} TEXT NOT NULL, {group} TEXT NOT NULL)")
        conn.executemany(f"INSERT INTO {thing} VALUES (?,?,?)",  # rows 9 and 10 carry one name: two things, never one
                         [(i, f"Kind{chr(64 + (i if i < 10 else 9))}", ["Red", "Blue", "Gold"][(i + seed) % 3])
                          for i in range(1, 13)])
        conn.execute(f"CREATE TABLE {records} (id INTEGER PRIMARY KEY, {link} INTEGER NOT NULL REFERENCES {thing}(id), "
                     f"{qty} INTEGER NOT NULL, {amount} INTEGER NOT NULL)")
        conn.executemany(f"INSERT INTO {records} VALUES (?,?,?,?)",
                         [(i, (i * i + seed * i) % 12 + 1, (i * (5 + seed)) % 9 + 1, (i * (13 + seed)) % 97 + 1)
                          for i in range(1, 241)])
    return path


class Rankings(unittest.TestCase):
    def _world(self, name: str) -> tuple[Any, Any]:
        spec, seed = _WORLDS[name], list(_WORLDS).index(name)
        with mock.patch.object(trm, "_db", lambda path: _make(path, spec, seed)):
            world = trm._World(self)  # noqa: SLF001
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        up.open_names(admin, "admin", f"{spec[0]}.*names")
        return world, auth

    def _top(self, world: Any, spec: tuple[str, ...], figure: str, by: str, top: int) -> list[tuple[str, int]]:
        thing, name, group, records, link, _, _ = spec
        label, key = (f"t.{name}", "t.id") if by == "thing" else (f"t.{group}", f"t.{group}")
        source = f"{thing} t" if figure == "things" else f"{records} r JOIN {thing} t ON t.id=r.{link}"
        value = "COUNT(*)" if figure in ("count", "things") else f"SUM(r.{figure})"
        with sqlite3.connect(world.db) as conn:
            rows = conn.execute(f"SELECT {label}, {value} FROM {source} GROUP BY {key} ORDER BY 2 DESC").fetchall()
        last = rows[min(top, len(rows)) - 1][1]
        return sorted((str(n), int(v)) for n, v in rows if v >= last)

    def _shown(self, answer: Any) -> list[tuple[str, int]]:
        self.assertIsNone(answer.message_id, f"{answer.message_id} {answer.message}")
        out = []
        for line in answer.text.splitlines():
            label, _, value = line.rpartition(": ")
            out.append((re.sub(r" \(no\. \d+\)$", "", label), int(value.replace(",", ""))))
        return sorted(out)

    def test_six_databases_against_own_sql(self) -> None:
        checked = collections.Counter()
        for db, spec in _WORLDS.items():
            thing, _, group, records, _, amount, qty = spec
            world, auth = self._world(db)
            group_word, amount_word = group.replace("_", " "), amount.replace("_", " ")

            def ask(question: str) -> tuple[Any, Any]:
                engine = world.engine(auth)
                return engine, engine.answer(question, "ann", conversation_id="c")

            def click(question: str, button: int = 0) -> Any:
                engine, card = ask(question)
                self.assertTrue(card.choices, f"{db}: {question}: {card.message_id} {card.message} {card.text}")
                return engine.answer(card.choices[button].value, "ann", conversation_id="c")

            for question, figure, by, top in (
                    (f"top 3 {thing} by {qty}", qty, "thing", 3),
                    (f"Which {thing[:-1]} has the most {amount_word}?", amount, "thing", 1),
                    (f"Which {group_word} has the most {qty}?", qty, "group", 1),
                    (f"top 2 {thing} by {amount_word}", amount, "thing", 2),
                    (f"Which {group_word} has the most {thing}?", "things", "group", 1),
                    (f"Which {thing[:-1]} brings in the most money?", amount, "thing", 1)):
                with self.subTest(db=db, question=question):
                    self.assertEqual(self._shown(click(question)), self._top(world, spec, figure, by, top))
                    checked["figure"] += 1
            question = f"Which {thing[:-1]} is the best?"
            with self.subTest(db=db, question=question):
                _, card = ask(question)
                figures = {}
                for place, choice in enumerate(card.choices[:-1]):
                    said = choice.value
                    figures[qty if f"of {qty.replace('_', ' ')} of" in said else amount if "sum of" in said else "count"] = place
                self.assertEqual(sorted(figures), sorted([qty, amount, "count"]), [c.value for c in card.choices])
                for figure, place in figures.items():
                    self.assertEqual(self._shown(click(question, place)), self._top(world, spec, figure, "thing", 1))
                    checked["open"] += 1
            for question, message_id in ((f"Which {thing[:-1]} has the least {amount_word}?", "PLAN-SAY-NO-BOTTOM"),
                                         (f"Which {thing[:-1]} is the worst?", "PLAN-SAY-NO-BOTTOM"),
                                         (f"What is the best {thing[:-1]} in each {group_word}?", "PLAN-SAY-NO-PER-GROUP")):
                with self.subTest(db=db, question=question):
                    _, answer = ask(question)
                    self.assertEqual((answer.message_id, list(answer.choices)), (message_id, []), answer.message)
                    checked["refused"] += 1
        print("checked", dict(checked))


if __name__ == "__main__":
    unittest.main()
