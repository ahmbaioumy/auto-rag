"""Several sources at once (PM decision 26 Dec, reviews/sources1 point 3).

The five tests of the review. 1 is stage S1 and is green; 2 to 5 are red and marked for the stage that makes them green.
Made-up databases with the SAME table name, added through the sources controller as the admin does, real builds and rights.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

import pytest

from autorag import app_main
from autorag.engine import knowledge_build as kb
from autorag.engine import source_review as sr
from autorag.engine.app_sources import NO_TABLES_SELECTED, knowledge_source
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.source_stores import HOME_FILE, SourceStores
from autorag.tests import test_app3_rights as tr
from autorag.ui.sources_pages import SourceOperationError, SourcesController

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_QUESTION = "What is the number of orders?"


def _database(path: Path, rows: int, *, personal: bool = False) -> Path:
    with contextlib.closing(sqlite3.connect(path)) as db:
        extra = ", email TEXT" if personal else ""
        db.execute(f"CREATE TABLE orders (order_id INTEGER PRIMARY KEY, amount REAL{extra})")
        for n in range(1, rows + 1):
            values = (n, n * 1.5, *([f"person{n}@example.test"] if personal else []))
            db.execute("INSERT INTO orders VALUES ({})".format(",".join("?" * len(values))), values)
        db.commit()
    return path


class _World:
    def __init__(self, case: unittest.TestCase) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(tmp.cleanup)
        self.case, self.root = case, Path(tmp.name)
        (self.root / "settings.yaml").write_text("{}\n", encoding="utf-8")
        self.svc = ConfigService(user_config_path=self.root / "settings.yaml")
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.egress = EgressGuard.from_config(self.svc.load(), config_service=self.svc, audit_db_path=self.root / "e.sqlite",
                                              last_block_path=self.root / "block.json")
        self.auth = tr._auth(case)  # noqa: SLF001 - ann (analyst), bob (viewer)
        self.a = _database(self.root / "north.sqlite", 30)
        self.b = _database(self.root / "south.sqlite", 70, personal=True)
        self.restart()

    def restart(self) -> None:
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "appdata" / "store"))
        self.home = KnowledgeStore(settings)
        self.stores = SourceStores(self.home)
        ids = [str(e.get("id")) for e in self.svc.load().get("sources.sql_connections") or []]
        self.stores.recover(ids)
        self.sources = SourcesController(self.svc, store=self.home, stores=self.stores, audit=self.audit, egress=self.egress,
                                         data_root=self.root / "appdata")

    def add(self, name: str, database: Path) -> str:
        return str(self.sources.test_and_save({"id": "", "name": name, "dialect": "sqlite", "database": str(database)})["id"])

    def tick(self, ident: str) -> None:
        names = [str(row["name"]) for row in self.sources.list_tables(ident)]
        self.sources.save_visible_choice(ident, names, names)

    def build(self) -> None:
        self.sources.start_build("admin")
        deadline = time.monotonic() + 300
        while self.sources.state().get("state") == "running" and time.monotonic() < deadline:
            time.sleep(0.2)
        self.case.assertEqual(self.sources.state().get("state"), "ready", self.sources.state())

    def number(self, ident: str) -> str:
        entry = next(e for e in self.svc.load().get("sources.sql_connections") if e["id"] == ident)
        source = knowledge_source(self.svc.load(), self.svc, audit=self.audit, egress=self.egress, entry=entry,
                                  data_root=self.root / "appdata")
        engine, _entry, _admin = app_main.build_source_components(
            source, store=self.stores.for_source(ident), config=self.svc.load(), config_service=self.svc, pack={},
            egress=self.egress, audit=self.audit, gate=tr._gate(self.auth), auth=self.auth)  # noqa: SLF001
        self.case.addCleanup(engine._connector.close)  # noqa: SLF001
        answer = engine.answer(_QUESTION, "ann")
        return answer.text or f"{answer.message_id} {answer.message}"

    def files(self, ident: str) -> dict[str, Any]:
        store = self.stores.for_source(ident)
        generation = store.active_generation()
        with store.reader_for(generation) as reader:
            items = reader.read_items()
        return {"generation": generation, "review": sorted(sr.read_reviews(store, generation)),
                "accepted": sr.accepted(items, ident).get("fingerprint"),
                "hidden": kb.read_hidden_names(store, generation),
                "tables": sorted(t.name for t in kb.read_structure(store, generation, ident).tables)}


def _two(case: unittest.TestCase) -> tuple[_World, str, str]:
    world = _World(case)
    a, b = world.add("north", world.a), world.add("south", world.b)
    world.auth.grant_resource("analyst", [a, b])
    world.tick(a)
    world.tick(b)
    world.build()
    return world, a, b


class TwoStoresTest(unittest.TestCase):
    """1: build, rebuild, restart with identical table names: nothing of one source reaches the other."""

    def test_hidden_names_review_ticks_and_numbers_stay_with_their_source(self) -> None:
        world, a, b = _two(self)
        self.assertNotEqual(world.stores.for_source(a).root, world.stores.for_source(b).root)
        review = sr.read_reviews(world.stores.for_source(a), world.stores.for_source(a).active_generation())[a]
        self.assertEqual(app_main.confirm_source_review(world.svc, store=world.stores.for_source(a), source_id=a,
                                                        expected_fingerprint=review["fingerprint"]), "confirmed")
        for turn in ("built", "rebuilt", "restarted"):
            if turn == "rebuilt":
                world.build()
            if turn == "restarted":
                world.restart()
            with self.subTest(turn=turn):
                north, south = world.files(a), world.files(b)
                self.assertEqual((north["review"], south["review"]), ([a], [b]))
                self.assertEqual(north["accepted"], review["fingerprint"])
                self.assertIsNone(south["accepted"])
                self.assertIn("email", str(south["hidden"]))
                self.assertNotIn("email", str(north["hidden"]))
                self.assertRegex(world.number(a), r"\b30\b")
                self.assertRegex(world.number(b), r"\b70\b")
        world.sources.save_tables([], b)
        self.assertEqual(world.sources.selected_for(b), [])
        self.assertEqual(kb.selected_tables(world.svc.load(), b), [NO_TABLES_SELECTED])
        self.assertEqual(kb.selected_tables(world.svc.load(), a), ["orders"])

    def test_today_s_one_store_is_taken_over_where_it_is(self) -> None:
        world = _World(self)
        a = world.add("north", world.a)
        world.tick(a)
        world.sources.stores = None  # as before this change: one store, no owner written
        (world.home.root / HOME_FILE).unlink(missing_ok=True)
        world.build()
        review = sr.read_reviews(world.home, world.home.active_generation())[a]
        app_main.confirm_source_review(world.svc, store=world.home, source_id=a, expected_fingerprint=review["fingerprint"])
        generation = world.home.active_generation()
        (world.home.root / (HOME_FILE + "left.tmp")).write_text("{", encoding="utf-8")  # stopped in the middle of writing
        settings = json.loads(json.dumps(world.svc.load().to_dict()["sources"]))
        for turn in ("first start", "second start"):
            with self.subTest(turn=turn):
                world.restart()
                self.assertEqual(world.stores.for_source(a).root, world.home.root)
                self.assertEqual(world.home.active_generation(), generation)  # no new Build
                self.assertEqual(world.files(a)["accepted"], review["fingerprint"])
                self.assertEqual(world.svc.load().to_dict()["sources"], settings)
        # the owner is what the store holds, not "the first connection": another source never inherits it
        b = world.add("south", world.b)
        world.sources.remove_connection(a)
        (world.home.root / HOME_FILE).unlink()
        world.restart()
        self.assertNotEqual(world.stores.for_source(b).root, world.home.root)
        self.assertIsNone(world.stores.for_source(b).active_generation())

    def test_the_limit_is_a_setting(self) -> None:
        world = _World(self)
        for number in range(int(world.svc.engine_setting("sources_admin", "connection_limit"))):
            world.add(f"copy {number}", world.a)
        with self.assertRaisesRegex(SourceOperationError, "UI-SOURCE-LIMIT"):
            world.add("one too many", world.b)


class _Server:
    def __init__(self, parts: app_main.AppParts) -> None:
        self.parts = parts

    def serve(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


def _started(case: unittest.TestCase) -> tuple[_World, str, str, app_main.AppParts]:
    """The app as it starts over the two built sources."""
    from autorag.engine.auth_store import InMemoryVault

    world, a, b = _two(case)
    started: list[_Server] = []
    store_folder = str(world.root / "appdata" / "store")
    world.svc.save({"knowledge": {"store_folder": store_folder}})
    app_main.run(lambda parts: started.append(_Server(parts)) or started[0], config_service=world.svc,
                 data_dir=world.root / "appdata", vault=InMemoryVault(), pack_loader=lambda _cfg: ({}, None), watchdog=False)
    parts = started[0].parts
    for name, roles in (("cat", "analyst"), ("dan", "viewer")):
        parts.auth.ensure_role(roles)
        parts.auth.create_user(name, tr.ta._PW, roles=(roles,), must_change=False)  # noqa: SLF001
    return world, a, b, parts


class LaterStagesTest(unittest.TestCase):
    @pytest.mark.xfail(strict=True, reason="S2: one engine per source, routed by the person's rights")
    def test_2_a_person_with_one_source_learns_nothing_of_the_other(self) -> None:
        _world, _a, b, parts = _started(self)
        parts.auth.grant_resource("viewer", [b])
        self.assertIn("70", parts.answers.ask("dan", "one", _QUESTION).text or "")

    @pytest.mark.xfail(strict=True, reason="S2: two matching sources ask which one")
    def test_3_two_matching_sources_require_a_choice(self) -> None:
        _world, a, b, parts = _started(self)
        parts.auth.grant_resource("analyst", [a, b])
        self.assertTrue(parts.answers.ask("cat", "one", _QUESTION).choices)

    @pytest.mark.xfail(strict=True, reason="S2: admin pages carry the source id")
    def test_4_admin_work_reaches_only_the_submitted_source(self) -> None:
        _world, _a, b, parts = _started(self)
        self.assertEqual(parts.admin_for(b).source_id, b)  # no shared "current source" switch

    @pytest.mark.xfail(strict=True, reason="S3: update one source after the other, one failing does not stop the next")
    def test_5_a_failing_source_does_not_stop_the_next_update(self) -> None:
        world, _a, b, parts = _started(self)
        before = world.stores.for_source(b).active_generation()
        world.a.unlink()
        parts.update_service.supervisor.run_now("manual")
        self.assertGreater(world.stores.for_source(b).active_generation(), before)


if __name__ == "__main__":
    unittest.main()
