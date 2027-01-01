"""Core fault "SECOND BUILD FAILS" (26 Dec): on some databases the second Build, and so every daily update, stopped at publish
with MSG-PRV-01 although nothing changed. The first Build's items had never been judged against the hide list it stored.

The rule tested here: hidden is a pair (table, column), never the bare name across tables; what is hidden is left out of the
items and never stops a whole Build; the first Build is judged like the second. All data is invented.
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag.engine import item_gate, sensitive
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine.app_update import create_update_service
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine import value_store as vs
from autorag.engine.sql_connector import ReadOnlySqlConnector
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


def _same_name(path: Path, private: str = "lee{}@example.org") -> Path:
    """`badge` holds mail addresses in one table and a harmless code in two others, where it is the link."""
    return _fill(path,
                 ("CREATE TABLE visitors (id INTEGER PRIMARY KEY, badge TEXT)", []),
                 ("INSERT INTO visitors VALUES (?, ?)", [(i, private.format(i)) for i in range(1, 41)]),
                 ("CREATE TABLE doors (badge TEXT PRIMARY KEY, floor INTEGER)", []),
                 ("INSERT INTO doors VALUES (?, ?)", [(f"B{i}", i % 4) for i in range(1, 41)]),
                 ("CREATE TABLE passes (id INTEGER PRIMARY KEY, badge TEXT REFERENCES doors(badge), uses INTEGER)", []),
                 ("INSERT INTO passes VALUES (?, ?, ?)", [(i, f"B{1 + i % 40}", i % 9) for i in range(1, 201)]))


def _same_name_code(path: Path) -> Path:
    """`badge` of `visitors` is hidden only for looking like an identifier: that closes no declared key of the same name."""
    return _same_name(path, "QX{:04d}ZK9917")


def _later(path: Path) -> Path:
    """`handle` is a harmless code at the first Build."""
    return _fill(path,
                 ("CREATE TABLE riders (handle TEXT PRIMARY KEY, town TEXT)", []),
                 ("INSERT INTO riders VALUES (?, ?)", [(f"R{i}", ("north", "south")[i % 2]) for i in range(1, 41)]),
                 ("CREATE TABLE trips (id INTEGER PRIMARY KEY, handle TEXT REFERENCES riders(handle), km INTEGER)", []),
                 ("INSERT INTO trips VALUES (?, ?, ?)", [(i, f"R{1 + i % 40}", i % 30) for i in range(1, 201)]))


def _linked_years(path: Path) -> Path:
    """`terms` refers to `schools.id`; in `mailbox` a column of the same name holds mail addresses, so `id` is a hidden name."""
    return _fill(path,
                 ("CREATE TABLE mailbox (id TEXT, folder TEXT)", []),
                 ("INSERT INTO mailbox VALUES (?, ?)", [(f"pat{i}@example.org", ("in", "out")[i % 2]) for i in range(1, 41)]),
                 ("CREATE TABLE schools (id INTEGER PRIMARY KEY, town TEXT)", []),
                 ("INSERT INTO schools VALUES (?, ?)", [(i, ("north", "south")[i % 2]) for i in range(1, 41)]),
                 ("CREATE TABLE terms (school_id INTEGER REFERENCES schools(id), year INTEGER, pupils INTEGER)", []),
                 ("INSERT INTO terms VALUES (?, ?, ?)", [(1 + i % 40, 2000 + i % 5, i % 90) for i in range(1, 201)]))


def _state_link(path: Path) -> Path:
    """`depots.state` is almost empty at first, so it is hidden; `shops.state` is a link column of the same name."""
    states = [f"S{i:02d}" for i in range(1, 41)]
    return _fill(path,
                 ("CREATE TABLE depots (id INTEGER PRIMARY KEY, state TEXT, bays INTEGER)", []),
                 ("INSERT INTO depots VALUES (?, ?, ?)", [(i, "D1" if i < 3 else None, i % 9) for i in range(1, 41)]),
                 ("CREATE TABLE regions (state TEXT PRIMARY KEY, zone TEXT)", []),
                 ("INSERT INTO regions VALUES (?, ?)", [(v, ("north", "south")[i % 2]) for i, v in enumerate(states)]),
                 ("CREATE TABLE shops (id INTEGER PRIMARY KEY, state TEXT REFERENCES regions(state), takings INTEGER)", []),
                 ("INSERT INTO shops VALUES (?, ?, ?)", [(i, states[i % 40], i % 90) for i in range(1, 201)]))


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
        world, (items, _layer, hidden) = self.twice(_same_name_code)
        self.assertIn("badge", hidden)
        self.assertNotIn("ZK9917", json.dumps(items))
        links = world.model().model.links  # the link still works inside (`private`: it is not named), in both Builds
        self.assertTrue(any(k.child_table.endswith("passes") and k.accepted for k in links), links)

    def test_a_name_private_by_its_values_is_private_in_every_table(self) -> None:
        """Decision of 29 Dec (d5cf49bd): a column private in one table is private in all tables of that name, so the
        link over it is kept without any column name, is not used, and never stops a Build."""
        world, (items, _layer, hidden) = self.twice(_same_name)
        self.assertIn("badge", hidden)
        self.assertNotIn("example.org", json.dumps(items))
        snapshot = kb.read_structure(world.store, world.store.active_generation(), rm.SRC)
        badges = {t.name: (c.sensitive, c.sensitive_from) for t in snapshot.tables for c in t.columns if c.name == "badge"}
        self.assertEqual(badges, {"visitors": (True, ""), "doors": (True, "main.visitors.badge"),
                                  "passes": (True, "main.visitors.badge")})
        link = [(json.loads(content), usable) for _ident, content, usable in items if '"to": "main.doors"' in content]
        self.assertEqual([(sorted({"from_cols", "to_cols", "edge"} & set(c)), usable) for c, usable in link], [([], False)])
        self.assertFalse(world.model().model.links)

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


class ALinkOnAHiddenName(_Case):
    def test_is_left_out_and_never_stops_the_build(self) -> None:
        world = self.world(_state_link)
        self.build(world)
        self.assertIn("state", self.stored(world)[2])
        with sqlite3.connect(world.db) as conn:
            conn.execute("UPDATE depots SET state = 'D' || (id % 5)")
        self.build(world)  # no column called `state` is marked any more, the name is still on the stored hide list
        items = self.stored(world)[0]
        self.assertFalse([content for _ident, content, _usable in items if '"from_cols": ["state"]' in content])
        self.build(world)


class AColumnTooBigToCount(_Case):
    def test_is_looked_up_live_and_never_stops_the_build(self) -> None:
        world = self.world(_hidden_link)
        real = ReadOnlySqlConnector.execute_query

        def slow(connector: Any, sql: str, *args: Any, **more: Any) -> Any:
            if "member_count" in sql and "shift" in sql:
                raise sqlite3.OperationalError("interrupted")  # what the query time limit raises on a very large table
            return real(connector, sql, *args, **more)

        with patch.object(ReadOnlySqlConnector, "execute_query", slow):
            self.build(world)


class _ServerGaveUp(Exception):
    """Stub of what a SQL Server driver raises: the number says why, the text says nothing usable."""

    def __init__(self, number: int) -> None:
        super().__init__("die Anforderung wurde abgebrochen")
        self.msg_no = number


class TheValueStepHasAnEnd(_Case):
    def counted(self, world: Any, fail: Any) -> list[str]:
        real, asked = ReadOnlySqlConnector.execute_query, []

        def slow(connector: Any, sql: str, *args: Any, **more: Any) -> Any:
            if "member_count" in sql:
                asked.append(sql)
                fail()
            return real(connector, sql, *args, **more)

        with patch.object(ReadOnlySqlConnector, "execute_query", slow):
            self.build(world)
        return asked

    def test_a_server_timeout_or_cancel_is_passed_over(self) -> None:
        for error in (_ServerGaveUp(1222), _ServerGaveUp(-2), TimeoutError("timed out")):
            with self.subTest(error=repr(error)):
                def fail(error: Exception = error) -> None:
                    raise error

                self.assertTrue(self.counted(self.world(_state_link), fail))

    def test_another_server_error_still_stops_the_build(self) -> None:
        world = self.world(_state_link)
        with self.assertRaises(AssertionError):
            self.counted(world, lambda: (_ for _ in ()).throw(_ServerGaveUp(229)))  # 229: permission denied

    def test_after_the_time_of_the_whole_step_no_column_is_read_any_more(self) -> None:
        def fail() -> None:
            time.sleep(1.1)
            raise TimeoutError("timed out")

        real = vs.setting
        with patch.object(vs, "setting", lambda service, key: 1 if key == "max_prepare_seconds" else real(service, key)):
            self.assertEqual(len(self.counted(self.world(_state_link), fail)), 1)


class ATableNoLongerChosen(_Case):
    def test_its_links_are_left_out_and_the_build_is_ready(self) -> None:
        world = self.world(_linked_years)
        self.build(world)
        data = world.svc.load().to_dict()
        data["sources"]["selected_tables"] = ["mailbox", "schools"]
        world.cfg = world.svc._validate_and_build(data)  # noqa: SLF001 - what the table choice saves
        with patch.object(type(world.svc), "load", lambda _self, overrides=None: world.cfg):
            self.build(world)
            items = self.stored(world)[0]
        self.assertFalse([content for _ident, content, _usable in items if "main.terms" in content], "a link of the unchosen table")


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
    """Only exact, validated metadata paths can avoid row-shape detection; all other places keep the full gate."""

    def _link(self, world: Any) -> Any:
        result = world.build()
        with world.store.reader_for(result.generation) as reader:
            return next(i for i in reader.read_items() if i.kind == "relationship" and i.content.get("from") == "main.passes"
                        and i.content.get("to") == "main.doors")

    def test_only_checked_endpoint_and_label_paths_are_trusted(self) -> None:
        world = self.world(_same_name_code)
        link = self._link(world)
        paths = kref._relation_column_lists([link], world.build().snapshot, {"badge"})[link.item_id]  # noqa: SLF001
        self.assertEqual(set(paths), {"from_cols", "to_cols", "sources", "edge.from_cols", "edge.to_cols",
                                      "edge.sources", "edge.corroboration_flags"})
        leak = link.model_copy(update={"content": {**link.content, "from": "main.visitors", "from_cols": ["badge"]}})
        with self.assertRaises(item_gate.GateRefused):
            kref._relation_column_lists([leak], world.build().snapshot, {"badge"})  # noqa: SLF001

    def test_injected_names_in_untrusted_shapes_are_refused(self) -> None:
        world = self.world(_same_name_code)
        link = self._link(world)
        snapshot = world.build().snapshot
        paths = kref._relation_column_lists([link], snapshot, {"badge"})[link.item_id]  # noqa: SLF001
        cases = (
            {**link.content, "unknown": ["badge"], "payload": ["private-value"]},
            {**link.content, "rows": [["badge", "private-value"]]},
        )
        for content in cases:
            with self.subTest(content=content), self.assertRaises(item_gate.GateRefused):
                item_gate.gate_in([link.model_copy(update={"content": content})], source_id=rm.SRC,
                                  hidden_names={"badge"}, record=None, column_lists={link.item_id: paths})
        scoped = link.model_copy(update={"scope": {"fields": ["badge", "private-value"]}})
        cleaned = item_gate.gate_in([scoped], source_id=rm.SRC, hidden_names={"badge"}, record=None,
                                    column_lists={link.item_id: paths})[0]
        self.assertNotIn("badge", json.dumps(cleaned.scope))
        unknown_label = link.model_copy(update={"content": {**link.content, "sources": ["badge"]}})
        unknown_paths = kref._relation_column_lists([unknown_label], snapshot, {"badge"})[link.item_id]  # noqa: SLF001
        self.assertNotIn("sources", unknown_paths)  # a label the app does not write is not trusted: the gate refuses it
        with self.assertRaises(item_gate.GateRefused):
            item_gate.gate_in([unknown_label], source_id=rm.SRC, hidden_names={"badge"}, record=None,
                              column_lists={link.item_id: unknown_paths})

    def test_injected_hidden_values_are_cleaned_at_all_depths(self) -> None:
        world = self.world(_same_name)
        link = self._link(world)
        paths = kref._relation_column_lists([link], world.build().snapshot, {"badge"})  # noqa: SLF001 - as the publish does
        value = "lee7@example.org"
        record = sensitive.hidden_value_record([value], "salt", min_length=3)
        cases = (
            {**link.content, "parallel": [value]},
            {**link.content, "rows": [[value]]},
            {**link.content, "unknown": value},
            {**link.content, "sources": [value]},
        )
        for content in cases:
            item = link.model_copy(update={"content": content})
            try:
                clean = item_gate.gate_in([item], source_id=rm.SRC, hidden_names={"badge"}, record=record,
                                          column_lists=paths)[0]
            except item_gate.GateRefused:
                continue
            self.assertNotIn(value, json.dumps(clean.content))
        scoped = link.model_copy(update={"scope": {"note": value}})
        clean = item_gate.gate_in([scoped], source_id=rm.SRC, hidden_names={"badge"}, record=record, column_lists=paths)[0]
        self.assertNotIn(value, json.dumps(clean.scope))

    def test_structure_items_keep_the_full_name_and_value_gate(self) -> None:
        world = self.world(_same_name)
        result = world.build()
        with world.store.reader_for(result.generation) as reader:
            structure_item = next(i for i in reader.read_items()
                                  if i.source is not None and i.source.kind in km.STRUCTURE_SOURCE_KINDS)
        payload = {**structure_item.content, "unknown": ["badge"], "parallel": ["private-value"]}
        with self.assertRaises(item_gate.GateRefused):
            item_gate.gate_in([structure_item.model_copy(update={"content": payload})], source_id=rm.SRC,
                              hidden_names={"badge"}, record=None)
        value = "lee8@example.org"
        record = sensitive.hidden_value_record([value], "salt", min_length=3)
        cases = (
            {**structure_item.content, "parallel": [value]},
            {**structure_item.content, "rows": [[value]]},
            {**structure_item.content, "unknown": value},
            {**structure_item.content, "sources": [value]},
        )
        for content in cases:
            injected = structure_item.model_copy(update={"content": content})
            try:
                clean = item_gate.gate_in([injected], source_id=rm.SRC, hidden_names={"badge"}, record=record)[0]
            except item_gate.GateRefused:
                continue
            self.assertNotIn(value, json.dumps(clean.content))
        injected = structure_item.model_copy(update={"scope": {"note": value}})
        clean = item_gate.gate_in([injected], source_id=rm.SRC, hidden_names={"badge"}, record=record)[0]
        self.assertNotIn(value, json.dumps(clean.scope))


if __name__ == "__main__":
    unittest.main()
