"""WO-APP3 point D: build_knowledge = scan -> propose_joins -> import_knowledge -> publish (items + snapshot.json + hidden names).
A failed build keeps the old generation; progress is reported per step."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
from autorag.engine import discovery
from autorag.engine import knowledge_build as kb
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings
from autorag.testsupport import g3_netguard
from autorag.tests.test_g2_discovery import _SVC, _attached_connector, _mini_world

_SQL = [
    "CREATE TABLE zone (zone_id INTEGER PRIMARY KEY, zone_label NVARCHAR(20))",
    "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, zone_id INTEGER REFERENCES zone(zone_id), amount INTEGER)",
    "CREATE TABLE bill (bill_id INTEGER PRIMARY KEY, gross INTEGER, net INTEGER, tax INTEGER)",
]
_PACK = {"standard_fields": {f: {"type": "count", "additivity": "additive"} for f in ("gross", "net", "tax")},
         "validation_rules": [{"id": "V1", "rule": "gross = net + tax, within 1%"}]}


class BuildKnowledge(unittest.TestCase):
    def setUp(self) -> None:
        self._net = g3_netguard.sockets_blocked()
        self._net.__enter__()
        self.addCleanup(self._net.__exit__, None, None, None)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.g2 = _mini_world(tmp.name, _SQL)
        conn = sqlite3.connect(self.g2.main_path)
        conn.executemany("INSERT INTO zone VALUES (?, ?)", [(1, "West"), (2, "East")])
        conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, i % 2 + 1, i * 10) for i in range(1, 9)])
        conn.executemany("INSERT INTO bill VALUES (?, ?, ?, ?)",
                         [(i, (i * 7) % 23 + 1 + (i * 3) % 5, (i * 7) % 23 + 1, (i * 3) % 5) for i in range(1, 61)])
        conn.commit()
        conn.close()
        self.cfg = _SVC.load()
        settings = dataclasses.replace(StoreSettings.from_config(_SVC), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.source = kb.KnowledgeSource("src", lambda allowed: _attached_connector(self.g2, list(allowed), self.cfg))

    def test_build_publishes_items_snapshot_and_hidden_names(self) -> None:
        steps: list[tuple[str, int, int]] = []
        result = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg,
                                    progress=lambda *a: steps.append(a))
        self.assertEqual(result.generation, self.store.active_generation())
        self.assertEqual([s for s, _, _ in steps], [*kb.STEPS, "done"])
        self.assertTrue(all(total == len(kb.STEPS) for _, _, total in steps))
        with self.store.reader_for(result.generation) as reader:
            self.assertEqual(len(reader.read_items()), result.items)
            stored = discovery.read_snapshot(reader.read_file(kb.SNAPSHOT_FILE))
        self.assertEqual({t.name for t in stored.tables}, {t.name for t in result.snapshot.tables})
        self.assertEqual(kb.SNAPSHOT_FILE, af.kref._DISCOVERY_SNAPSHOT_NAME)  # noqa: SLF001 - the name the answer factory reads
        self.assertEqual(set(kb.read_hidden_names(self.store, result.generation)), set(result.hidden_names))
        with self.store.reader_for(result.generation) as reader:
            self.assertEqual(set(json.loads(reader.read_file(kb.READ_TIMES_FILE))), {"src"})  # the G5 freshness check reads this

    def test_failed_build_keeps_old_generation(self) -> None:
        first = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg)

        def broken(_allowed: object) -> None:
            raise OSError("down")

        with self.assertRaises(kb.BuildFailed) as caught:
            kb.build_knowledge(kb.KnowledgeSource("src", broken), store=self.store, config_service=_SVC, config=self.cfg)
        self.assertEqual((caught.exception.step, caught.exception.error_type), ("scan", "OSError"))
        self.assertEqual(self.store.active_generation(), first.generation)

    def test_failing_progress_before_publish_keeps_old_generation(self) -> None:
        first = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg)

        def stop(step: str, _done: int, _total: int) -> None:
            if step == "publish":
                raise RuntimeError("cancelled")

        with self.assertRaises(kb.BuildFailed):
            kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg, progress=stop)
        self.assertEqual(self.store.active_generation(), first.generation)

    def test_binding_proof_is_stored_with_the_generation(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg, pack=_PACK)
        self.assertIsNotNone(result.proof)
        self.assertEqual(result.proof.readable, ("V1",))
        self.assertEqual(kb.read_proof(self.store, result.generation), result.proof)
        without = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg)
        self.assertIsNone(kb.read_proof(self.store, without.generation))  # no pack: no proof, no automatic binding

    def test_allowed_tables_come_from_the_snapshot(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg)
        self.assertEqual(set(kb.allowed_tables(result.snapshot)), {"zone", "sale", "bill"})

    def test_admin_confirmations_are_admin_items_kept_by_a_rebuild(self) -> None:
        kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg)
        choice = am.Confirmation(am.Q_BINDING, "gross", table="bill", column="gross", additivity="additive")
        saved = kb.save_confirmations(self.store, [choice])
        self.assertIn(kb.SNAPSHOT_FILE, saved.files)
        with self.store.reader_for(saved.gen_id) as reader:
            self.assertEqual(kb.confirmations_from_items(reader.read_items()), (choice,))
        rebuilt = kb.build_knowledge(self.source, store=self.store, config_service=_SVC, config=self.cfg)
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
