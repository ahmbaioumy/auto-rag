"""WO-APP3 point D / WO-APP5 point 2: build_knowledge = scan -> propose_joins -> import_knowledge -> G5 structure publish
(per-source classification, read times, structure snapshot) -> binding proof + hidden names + source review.
A failed build keeps the old generation; progress is reported per step. The source is a configured SQL source (G5 owner rule)."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import config as cfg_mod
from autorag.engine import item_gate
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard

_SQL = [
    "CREATE TABLE zone (zone_id INTEGER PRIMARY KEY, zone_label NVARCHAR(20))",
    "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, zone_id INTEGER REFERENCES zone(zone_id), amount INTEGER)",
    "CREATE TABLE bill (bill_id INTEGER PRIMARY KEY, gross INTEGER, net INTEGER, tax INTEGER)",
]
_PACK = {"standard_fields": {f: {"type": "count", "additivity": "additive"} for f in ("gross", "net", "tax")},
         "validation_rules": [{"id": "V1", "rule": "gross = net + tax, within 1%"}]}


def _service(db: Path) -> cfg_mod.ConfigService:
    base = cfg_mod.ConfigService()
    data = base.load().to_dict()
    data["sources"]["sql_connections"] = [{"id": "src", "dialect": "sqlite", "server": "local", "database": str(db)}]
    built = base._validate_and_build(data)  # noqa: SLF001 - the settings an admin would save

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

    return _Svc()


class BuildKnowledge(unittest.TestCase):
    def setUp(self) -> None:
        self._net = g3_netguard.sockets_blocked()
        self._net.__enter__()
        self.addCleanup(self._net.__exit__, None, None, None)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        db = self.root / "shop.sqlite"
        conn = sqlite3.connect(db)
        for statement in _SQL:
            conn.execute(statement)
        conn.executemany("INSERT INTO zone VALUES (?, ?)", [(1, "West"), (2, "East")])
        conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, i % 2 + 1, i * 10) for i in range(1, 9)])
        conn.executemany("INSERT INTO bill VALUES (?, ?, ?, ?)",
                         [(i, (i * 7) % 23 + 1 + (i * 3) % 5, (i * 7) % 23 + 1, (i * 3) % 5) for i in range(1, 61)])
        conn.commit()
        conn.close()
        self.svc = _service(db)
        self.cfg = self.svc.load()
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.source = kb.KnowledgeSource(
            "src", lambda allowed: ReadOnlySqlConnector.for_sqlite(db, allowed_tables=list(allowed), config_service=self.svc))

    def test_build_publishes_items_structure_classification_and_hidden_names(self) -> None:
        steps: list[tuple[str, int, int]] = []
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg,
                                    progress=lambda *a: steps.append(a))
        self.assertEqual(result.generation, self.store.active_generation())
        self.assertEqual([s for s, _, _ in steps], [*kb.STEPS, "done"])
        self.assertTrue(all(total == len(kb.STEPS) for _, _, total in steps))
        with self.store.reader_for(result.generation) as reader:
            self.assertEqual(len(reader.read_items()), result.items)
            self.assertEqual(set(json.loads(reader.read_file(kb.STRUCTURE_FILE))), {"src"})
            self.assertEqual(set(json.loads(reader.read_file(kb.kref._SOURCE_CLASSIFICATIONS_NAME))), {"src"})  # noqa: SLF001
        stored = kb.read_structure(self.store, result.generation, "src")
        self.assertEqual({t.name for t in stored.tables}, {t.name for t in result.snapshot.tables})
        self.assertEqual(set(kb.read_hidden_names(self.store, result.generation)), set(result.hidden_names))
        with self.store.reader_for(result.generation) as reader:
            self.assertEqual(set(json.loads(reader.read_file(kb.READ_TIMES_FILE))), {"src"})  # the G5 freshness check reads this

    def test_failed_build_keeps_old_generation(self) -> None:
        first = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)

        def broken(_allowed: object) -> None:
            raise OSError("down")

        with self.assertRaises(kb.BuildFailed) as caught:
            kb.build_knowledge(kb.KnowledgeSource("src", broken), store=self.store, config_service=self.svc, config=self.cfg)
        self.assertEqual((caught.exception.step, caught.exception.error_type), ("scan", "OSError"))
        self.assertEqual(self.store.active_generation(), first.generation)

    def test_failing_progress_before_publish_keeps_old_generation(self) -> None:
        first = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)

        def stop(step: str, _done: int, _total: int) -> None:
            if step == "publish":
                raise RuntimeError("cancelled")

        with self.assertRaises(kb.BuildFailed):
            kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, progress=stop)
        self.assertEqual(self.store.active_generation(), first.generation)

    def test_binding_proof_is_stored_with_the_generation(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=_PACK)
        self.assertIsNotNone(result.proof)
        self.assertEqual(result.proof.readable, ("V1",))
        self.assertEqual(kb.read_proof(self.store, result.generation), result.proof)
        without = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        carried = kb.read_proof(self.store, without.generation)  # no pack: nothing measured, so no automatic binding;
        self.assertEqual(carried.bound, ())  # the earlier bindings are withdrawn and wait for the admin (B4)
        self.assertEqual({(d.subject, d.reason) for d in carried.doubts}, {(f, "proof_outdated") for f in ("gross", "net", "tax")})

    def test_a_rebuild_keeps_the_column_lists_of_relationships(self) -> None:
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        rebuilt = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        with self.store.reader_for(rebuilt.generation) as reader:
            links = [i for i in reader.read_items() if i.kind == "relationship" and i.content.get("from") == "main.sale"]
        # zone.zone_id is hidden (too few values); sale.zone_id only shares its name and stays a field name
        self.assertIn(["zone_id"], [i.content.get("from_cols") for i in links])

    def test_a_really_hidden_column_in_a_relationship_is_refused(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        with self.store.reader_for(result.generation) as reader:
            link = next(i for i in reader.read_items() if i.kind == "relationship" and i.content.get("from") == "main.sale")

        def judged(table: str, column: str, hidden: set[str]) -> object:
            item = link.model_copy(update={"content": {**link.content, "from": table, "from_cols": [column]}})
            return kref._relation_column_lists([item], result.snapshot, hidden)

        self.assertTrue(judged("main.sale", "zone_id", {"zone_id"}))  # the name of another table's hidden column
        for table, column, hidden in (("main.zone", "zone_id", {"zone_id"}),  # hidden in its own table
                                      ("main.sale", "amount", {"amount"})):  # hidden by name, not by any column
            with self.assertRaises(item_gate.GateRefused, msg=f"{table}.{column}"):
                judged(table, column, hidden)

    def test_allowed_tables_come_from_the_snapshot(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        self.assertEqual(set(kb.allowed_tables(result.snapshot)), {"zone", "sale", "bill"})

    def test_admin_confirmations_are_admin_items_kept_by_a_rebuild(self) -> None:
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        choice = am.Confirmation(am.Q_BINDING, "gross", table="bill", column="gross", additivity="additive")
        saved = kb.save_confirmations(self.store, [choice])
        self.assertIn(kb.STRUCTURE_FILE, saved.files)
        with self.store.reader_for(saved.gen_id) as reader:
            self.assertEqual(kb.confirmations_from_items(reader.read_items()), (choice,))
        rebuilt = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        with self.store.reader_for(rebuilt.generation) as reader:
            items = reader.read_items()
        self.assertEqual(kb.confirmations_from_items(items), (choice,))
        self.assertTrue(all(i.owner == "admin" for i in items if i.kind == "admin_confirmation"))

    def test_extra_file_cannot_replace_items(self) -> None:
        with self.assertRaises(StoreRefusedError):
            self.store.publish_items([], files={"items.json": b"[]"})
        self.assertIsNone(self.store.active_generation())


if __name__ == "__main__":
    unittest.main()
