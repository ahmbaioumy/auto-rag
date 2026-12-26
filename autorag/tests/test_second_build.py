"""Core fault "SECOND BUILD FAILS" (26 Dec): on some databases the second Build, and so every daily update, stopped at publish
with MSG-PRV-01 although nothing changed. The first Build's items had never been judged against the hide list it stored.

The rule tested here: hidden is a pair (table, column), never the bare name across tables; what is hidden is left out of the
items and never stops a whole Build; the first Build is judged like the second. All data is invented.
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag.engine import item_gate, sensitive
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_refresh as kref
from autorag.engine.app_update import create_update_service
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm

setUpModule = tr.setUpModule  # noqa: N816 - the socket guard
tearDownModule = tr.tearDownModule  # noqa: N816


def _fill(path: Path, *statements: tuple[str, list[tuple[Any, ...]]]) -> Path:
    with sqlite3.connect(path) as conn:
        for sql, rows in statements:
            conn.executemany(sql, rows) if rows else conn.execute(sql)
    return path


def _hidden_link(path: Path) -> Path:
    """A link column that looks personal (a mail address) joins two tables."""
    mails = [f"kim{i}@example.org" for i in range(1, 41)]
    return _fill(path,
                 ("CREATE TABLE crew (crew_mail TEXT PRIMARY KEY, shift TEXT)", []),
                 ("INSERT INTO crew VALUES (?, ?)", [(m, ("early", "late")[i % 2]) for i, m in enumerate(mails)]),
                 ("CREATE TABLE jobs (id INTEGER PRIMARY KEY, crew_mail TEXT REFERENCES crew(crew_mail), minutes INTEGER)", []),
                 ("INSERT INTO jobs VALUES (?, ?, ?)", [(i, mails[i % 40], 5 + i % 50) for i in range(1, 201)]))


def _same_name(path: Path) -> Path:
    """`badge` holds mail addresses in one table and a harmless code in two others, where it is the link."""
    return _fill(path,
                 ("CREATE TABLE visitors (id INTEGER PRIMARY KEY, badge TEXT)", []),
                 ("INSERT INTO visitors VALUES (?, ?)", [(i, f"lee{i}@example.org") for i in range(1, 41)]),
                 ("CREATE TABLE doors (badge TEXT PRIMARY KEY, floor INTEGER)", []),
                 ("INSERT INTO doors VALUES (?, ?)", [(f"B{i}", i % 4) for i in range(1, 41)]),
                 ("CREATE TABLE passes (id INTEGER PRIMARY KEY, badge TEXT REFERENCES doors(badge), uses INTEGER)", []),
                 ("INSERT INTO passes VALUES (?, ?, ?)", [(i, f"B{1 + i % 40}", i % 9) for i in range(1, 201)]))


def _later(path: Path) -> Path:
    """`handle` is a harmless code at the first Build."""
    return _fill(path,
                 ("CREATE TABLE riders (handle TEXT PRIMARY KEY, town TEXT)", []),
                 ("INSERT INTO riders VALUES (?, ?)", [(f"R{i}", ("north", "south")[i % 2]) for i in range(1, 41)]),
                 ("CREATE TABLE trips (id INTEGER PRIMARY KEY, handle TEXT REFERENCES riders(handle), km INTEGER)", []),
                 ("INSERT INTO trips VALUES (?, ?, ?)", [(i, f"R{1 + i % 40}", i % 30) for i in range(1, 201)]))


def _become_personal(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("UPDATE riders SET handle = 'ash' || substr(handle, 2) || '@example.org'")
        conn.execute("UPDATE trips SET handle = 'ash' || substr(handle, 2) || '@example.org'")


class _Case(unittest.TestCase):
    def world(self, database: Any) -> Any:
        with patch.object(rm, "_db", database):
            world = rm._World(self)  # noqa: SLF001
        world.hidden = ()
        return world

    def stored(self, world: Any) -> tuple[Any, ...]:
        generation = world.store.active_generation()
        with world.store.reader_for(generation) as reader:
            items = sorted((i.item_id, json.dumps(i.content, sort_keys=True), i.usable) for i in reader.read_items())
        layer = json.loads((world.store.gen_dir(generation) / "layer.json").read_text(encoding="utf-8"))
        for source in layer["sources"].values():
            source.pop("key", None)  # reading time and generation number
        return tuple(items), layer, tuple(kb.read_hidden_names(world.store, generation))

    def build(self, world: Any) -> None:
        try:
            world.build()
        except kb.BuildFailed as exc:
            self.fail(f"the Build stopped: {exc}")


class SecondBuildIsReady(_Case):
    def twice(self, database: Any) -> tuple[Any, Any]:
        world = self.world(database)
        self.build(world)
        first = self.stored(world)
        self.build(world)
        second = self.stored(world)
        self.assertEqual(second, first)
        return world, second

    def test_a_link_column_that_the_first_build_hid(self) -> None:
        _world, (items, _layer, hidden) = self.twice(_hidden_link)
        self.assertIn("crew_mail", hidden)
        self.assertNotIn("example.org", json.dumps(items))

    def test_the_same_column_name_harmless_in_another_table(self) -> None:
        world, (items, _layer, hidden) = self.twice(_same_name)
        self.assertIn("badge", hidden)
        self.assertNotIn("example.org", json.dumps(items))
        links = world.model().model.links  # the link still works inside (`private`: it is not named), in both Builds
        self.assertTrue(any(k.child_table.endswith("passes") and k.accepted for k in links), links)

    def test_a_column_that_becomes_personal_at_the_second_build(self) -> None:
        world = self.world(_later)
        self.build(world)
        _become_personal(world.db)
        self.build(world)
        second = self.stored(world)
        self.assertIn("handle", second[2])
        self.assertNotIn("example.org", json.dumps(second[:2]))
        self.build(world)
        self.assertEqual(self.stored(world), second)


class UpdateAndReopenAreReady(_Case):
    def test_the_daily_update_and_an_app_opened_again_keep_the_same(self) -> None:
        world = self.world(_same_name)
        self.build(world)
        first = self.stored(world)
        for _ in range(2):
            service = create_update_service(store=world.store, source=world.source, pack={}, config_service=world.svc,
                                            audit=world.audit)
            self.addCleanup(service.stop)
            self.assertTrue(service.supervisor.run_now("by_hand"), service.scheduler.list_runs()[:1])
            self.assertEqual(self.stored(world), first)
            world.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(world.svc),
                                                             store_folder=str(world.root / "store")))
            kl.attach(world.store, rm.SRC, world.svc, {})
            world.store.recover()  # what the app does when it starts
        self.build(world)
        self.assertEqual(self.stored(world), first)


class TheGateStaysClosed(_Case):
    """Counter-test: the pair rule frees only a name that is harmless in the item's own tables; a real leak is still refused."""

    def test_a_name_hidden_in_its_own_table_and_a_name_declared_are_still_refused(self) -> None:
        world = self.world(_same_name)
        result = world.build()
        structure = result.snapshot
        with world.store.reader_for(result.generation) as reader:
            link = next(i for i in reader.read_items() if i.kind == "relationship" and i.content.get("to") == "main.doors")
        hidden = {"badge"}
        free = kref._names_for_items([link], structure, hidden, ())  # noqa: SLF001
        self.assertEqual(free[link.item_id], frozenset())  # harmless in passes and doors
        leak = link.model_copy(update={"content": {**link.content, "from": "main.visitors", "from_cols": ["badge"]}})
        names = kref._names_for_items([leak], structure, hidden, ())[leak.item_id]  # noqa: SLF001
        self.assertEqual(names, frozenset(hidden))  # visitors.badge is the hidden pair
        with self.assertRaises(item_gate.GateRefused):
            kref._relation_column_lists([leak], structure, names)  # noqa: SLF001
        self.assertEqual(kref._names_for_items([link], structure, hidden, ("badge",))[link.item_id],  # noqa: SLF001
                         frozenset(hidden))  # a name hidden by declaration stays hidden everywhere
        public, _ = kref._structure_columns(structure, hidden, world.svc)  # noqa: SLF001
        self.assertNotEqual(public["main.visitors/badge"]["tag"], kref.TAG_PUBLIC)
        self.assertEqual(public["main.doors/badge"]["tag"], kref.TAG_PUBLIC)
        kept, _ = kref._structure_columns(structure, hidden, world.svc, declared=("badge",))  # noqa: SLF001
        self.assertEqual(kept["main.doors/badge"]["why"], "hidden")

    def test_a_withheld_value_is_cut_from_an_item_however_its_names_are_judged(self) -> None:
        world = self.world(_same_name)
        result = world.build()
        with world.store.reader_for(result.generation) as reader:
            link = next(i for i in reader.read_items() if i.kind == "relationship" and i.content.get("to") == "main.doors")
        leak = link.model_copy(update={"content": {**link.content, "note": "ask lee7@example.org"}})
        record = sensitive.hidden_value_record(["lee7@example.org"], "salt", min_length=3)
        cleaned = item_gate.gate_in([leak], source_id=rm.SRC, hidden_names={"badge"}, record=record,
                                    item_names={leak.item_id: frozenset()})
        self.assertNotIn("lee7@example.org", json.dumps(cleaned[0].content))


if __name__ == "__main__":
    unittest.main()
