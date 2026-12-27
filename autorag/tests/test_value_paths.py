"""A value of the question that stands in several columns is asked, on every way from a value to a filter. Invented data:
drops have no town of their own; their depot, driver and supplier each have one (all links declared). Real Build and engine,
only the AI call is a stand-in."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from autorag.engine import answer_factory as af
from autorag.engine.config import get_message
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

QUESTION = "How many drops were in Lima?"


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        for table, column in (("depots", "town"), ("drivers", "home_town"), ("suppliers", "town")):
            conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {column} TEXT NOT NULL)")
            step = {"depots": 2, "drivers": 3, "suppliers": 5}[table]
            conn.executemany(f"INSERT INTO {table} VALUES (?, ?)",
                             [(i, "Lima" if i % step == 0 else "Quito") for i in range(1, 31)])
        conn.execute("INSERT INTO depots VALUES (31, 'Oslo')")
        conn.execute("CREATE TABLE drops (id INTEGER PRIMARY KEY, depot_id INTEGER NOT NULL REFERENCES depots(id), "
                     "driver_id INTEGER NOT NULL REFERENCES drivers(id), "
                     "supplier_id INTEGER NOT NULL REFERENCES suppliers(id))")
        conn.executemany("INSERT INTO drops VALUES (?, ?, ?, ?)", [(i, i % 31 + 1, i % 30 + 1, i % 30 + 1)
                                                                  for i in range(1, 91)])
    return path


class _Drops(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        original = trm._db  # noqa: SLF001
        trm._db = _db  # noqa: SLF001 - the same world over this file's tables
        try:
            super().__init__(case)
        finally:
            trm._db = original  # noqa: SLF001
        self.hidden = ()


def _start(case: unittest.TestCase, *, settings: dict[str, Any] | None = None, deny: str = ""):
    world = _Drops(case)
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [trm.SRC])
    if deny:
        auth.grant_resource("analyst", [f"{trm.SRC}/{deny}"], deny_rule=True)
    world.build()
    shipped = world.svc.engine_setting
    world.svc.engine_setting = lambda section, key: (settings or {}).get(key, shipped(section, key)) \
        if section == "answer" else shipped(section, key)
    return world, world.engine(auth)


def _ai(column: str, calls: list[str] | None = None) -> SimpleNamespace:
    form = {"operation": "rows", "column": "drops", "filters": [{"column": column, "value": "Lima"}], "split": [],
            "year": 0, "month": 0, "top": 0, "bindings": [], "words_not_understood": []}

    def plan_form(question: str, principal_id: str, **more: Any) -> dict[str, Any]:
        if "question" in more["schema"].get("properties", {}):
            return {"question": QUESTION}
        if calls is not None:
            calls.append("plan")
        return dict(form)

    return SimpleNamespace(plan_form=plan_form, count_tokens=lambda text: len(text) // 4, enabled=lambda: True,
                           ready_adapter=lambda: object())


class EveryWayAsksWhichPlace(unittest.TestCase):
    def _sql(self, world: _Drops, table: str, column: str, value: str = "Lima") -> Any:
        link = {"depots": "depot_id", "drivers": "driver_id", "suppliers": "supplier_id"}[table]
        return world.sql(f"SELECT COUNT(*) FROM drops JOIN {table} t ON t.id = drops.{link} WHERE t.{column} = '{value}'")

    def _asked(self, out: Any) -> list[str]:
        self.assertTrue(out.choices, f"{out.message_id} {out.message} {out.text}")
        buttons = [c.value for c in out.choices if c.value != get_message("PLAN-SAY-NONE")]
        self.assertEqual(len(buttons), 3, buttons)
        for name, button in zip(("depot", "driver", "supplier"), buttons):  # as far each, so by name: a complete reading
            self.assertIn(name, button.casefold())
        self.assertIn(get_message("PLAN-SAY-WHICH-PLACE", value="Lima"), out.message)
        return buttons

    def test_words_without_ai(self) -> None:
        world, engine = _start(self)
        buttons = self._asked(engine.answer(QUESTION, "ann", conversation_id="c"))
        out = engine.answer(buttons[1], "ann", conversation_id="c")
        self.assertEqual(trm._number(self, out), self._sql(world, "drivers", "home_town"))  # noqa: SLF001

    def test_ai_way_one(self) -> None:
        _world, engine = _start(self, settings={"read_words": "off"})
        self._asked(engine.answer(QUESTION, "ann", conversation_id="c", ai=_ai("suppliers.town")))

    def test_ai_way_two(self) -> None:
        _world, engine = _start(self, settings={"read_whole_sentence": "on"})
        self._asked(engine.answer(QUESTION, "ann", conversation_id="c", ai=_ai("suppliers.town")))

    def test_second_card_gives_no_place_away(self) -> None:
        _world, engine = _start(self, settings={"read_words": "off"})
        ai = _ai("depots.town")
        self._asked(engine.answer(QUESTION, "ann", conversation_id="c", ai=ai))
        out = engine.answer(get_message("PLAN-SAY-NONE"), "ann", conversation_id="c", ai=ai)
        self.assertFalse([c for c in out.choices if c.value != get_message("PLAN-SAY-NONE")], out.message)
        self.assertIsNotNone(out.message_id)

    def test_follow_up(self) -> None:
        world, engine = _start(self)
        form = {"operation": "rows", "column": "drops", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        self.assertIsNone(engine._plan_way._confirm(form, "ann", "c").message_id)  # noqa: SLF001
        buttons = self._asked(engine.answer("and in Lima?", "ann", conversation_id="c"))
        out = engine.answer(buttons[0], "ann", conversation_id="c")
        self.assertEqual(trm._number(self, out), self._sql(world, "depots", "town"))  # noqa: SLF001
        # the place the person chose is kept by the next sentence, and named
        then = engine.answer("and in Quito?", "ann", conversation_id="c")
        if then.choices:
            then = engine.answer(then.choices[0].value, "ann", conversation_id="c")
        self.assertEqual(trm._number(self, then), self._sql(world, "depots", "town", "Quito"))  # noqa: SLF001

    def test_answered_at_once_only_with_one_place_and_named(self) -> None:
        world, engine = _start(self)
        out = engine.answer("How many drops were in Oslo?", "ann", conversation_id="c")
        self.assertEqual(trm._number(self, out), self._sql(world, "depots", "town", "Oslo"))  # noqa: SLF001
        self.assertIn("town", " ".join(out.note_texts).casefold())

    def test_a_column_the_person_may_not_read_is_never_searched_or_named(self) -> None:
        _world, engine = _start(self, deny="suppliers/town")
        out = engine.answer(QUESTION, "ann", conversation_id="c")
        self.assertEqual(len([c for c in out.choices if c.value != get_message("PLAN-SAY-NONE")]), 2, out.message)
        self.assertNotIn("supplier", f"{out.message} {' '.join(c.value for c in out.choices)}".casefold())

    def test_more_places_than_buttons_is_said(self) -> None:
        _world, engine = _start(self, settings={"question_plan_choices": 2})
        out = engine.answer(QUESTION, "ann", conversation_id="c")
        self.assertEqual(len([c for c in out.choices if c.value != get_message("PLAN-SAY-NONE")]), 2, out.message)
        self.assertIn(get_message("PLAN-SAY-MORE-PLACES"), out.message)

    def test_over_the_list_limit_every_place_is_still_looked_up(self) -> None:
        world, engine = _start(self)
        catalogue = engine._catalogue_for(world.store.active_generation())  # noqa: SLF001
        found = af.list_members(engine._connector, catalogue.model, gate=engine._gate, principal_id="ann",  # noqa: SLF001
                                source_id=trm.SRC, max_members=1, question=QUESTION, service=world.svc)
        self.assertEqual(len([v for _, v in found if v == "Lima"]), 3, found)


if __name__ == "__main__":
    unittest.main()
