"""End-to-end refresh wire acceptance using the existing real source/layer fixtures."""

from __future__ import annotations

import csv
import sqlite3
from contextlib import closing

from autorag.engine.knowledge_store import ITEMS_FILE_NAME
from autorag.tests.test_run_layer_update import _Case
from autorag.engine.refresh_manifest import publish_with_manifest
from autorag.engine.refresh_wire import update_layer


class RefreshWireRealLayer(_Case):
    def test_sql_change_updates_the_real_published_answer(self):
        before = self.number()
        self.change("UPDATE orders SET amount = amount + 10 WHERE id = 1")
        report = update_layer(self.service(), trigger="by_hand", cancelled=lambda: False)
        self.assertEqual(report.result, "ok", report)
        self.assertIn("orders", report.tables_changed)
        self.assertEqual(self.number(), before + 10)

    def test_unchanged_sql_is_not_rebuilt(self):
        report = update_layer(self.service(), trigger="by_hand", cancelled=lambda: False)
        self.assertEqual(report.result, "ok", report)
        self.assertEqual(report.tables_changed, ())

    def test_update_snapshot_exposes_data_read_and_successful_publish_times(self):
        service = self.service()
        report = update_layer(service, trigger="by_hand", cancelled=lambda: False)
        self.assertEqual(report.result, "ok", report)
        snapshot = service.snapshot()
        self.assertEqual(snapshot["published_at"], report.ended_at)
        self.assertIsNotNone(snapshot["active_data"]["read_at"])
        self.assertIsNotNone(snapshot["next_run"])
        self.assertIsNone(snapshot["failed"])

    def test_manifest_and_row_fingerprints_commit_in_the_same_store_generation(self):
        store = self.world.store
        generation = store.active_generation()
        with store.reader_for(generation) as reader:
            items = reader.read_items()
        manifest = self.world.root / "refresh-manifest.json"
        fingerprints = self.world.root / "row-fingerprints.sqlite"
        manifest.write_bytes(b"candidate manifest")
        fingerprints.write_bytes(b"candidate row fingerprints")
        published = publish_with_manifest(
            store, {ITEMS_FILE_NAME: items}, manifest, watermarks={}, run_id="manifest-integration",
            other_streamed={"row-fingerprints.sqlite": fingerprints})
        active = store.active_generation()
        self.assertNotEqual(active, generation)
        self.assertEqual(published.gen_id, active)
        with store.reader_for(active) as reader:
            self.assertEqual(reader.read_file("refresh-manifest.json"), b"candidate manifest")
            self.assertEqual(reader.read_file("row-fingerprints.sqlite"), b"candidate row fingerprints")

    def test_source_failure_and_stop_keep_the_old_layer_answering(self):
        before = self.number()
        failed = update_layer(self.service(), trigger="by_hand", cancelled=lambda: True)
        self.assertNotEqual(failed.result, "ok")
        self.assertEqual(self.number(), before)

    def test_file_content_change_is_hashed_after_stable_read(self):
        path = self.world.root / "topic.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("month", "amount"))
            writer.writerow(("2026-01", 7))
        with closing(sqlite3.connect(self.world.db)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS unrelated (id INTEGER PRIMARY KEY, value INTEGER)")
            db.commit()
        report = update_layer(self.service(), trigger="by_hand", cancelled=lambda: False, files=(path,))
        self.assertEqual(report.result, "ok", report)
        self.assertTrue(report.file_fingerprints)
