"""WO-G3-KNOW S3: versioned knowledge store (atomic publish, crash recovery, locks, pins, rollback, tamper, audit).

Vectors: KNW-ATOM-001, KNW-RB-001 (store level; the resolve()-level half comes in S4), KNW-ROLLFWD-001,
KNW-GC-001/002, KNW-PIN-002..005, KNW-LOCK-002, KNW-ORPH-001, KNW-WM-001, KNW-VER-001.
Temp folders only; sockets blocked (P1).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Callable
from unittest import mock

import psutil

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine.config import ConfigService, get_message
from autorag.testsupport import g3_netguard
from autorag.tests import test_core_purity, test_literal_scan

_REPO = Path(__file__).resolve().parent.parent.parent
_ENGINE = _REPO / "autorag" / "engine"
_GUARD: object | None = None
_HASH_A = "a" * 64
_HASH_B = "b" * 64
_HASH_C = "c" * 64


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


def _settings(root: Path, **over: object) -> ks.StoreSettings:
    base = ks.StoreSettings(
        store_folder=str(root),
        commit_lock_wait_sec=1,
        rename_retry_count=3,
        rename_retry_wait_ms=10,
        process_time_tolerance_sec=5,
        versions_to_keep=3,
        max_build_hours=6,
    )
    return replace(base, **over) if over else base


def _item(subject: str, marker: str, item_id: str | None = None) -> km.KnowledgeItem:
    return km.KnowledgeItem(
        item_id=item_id or f"{subject}-{marker}",
        kind="metric",
        subject=subject,
        scope={},
        effective_from=dt.date(2026, 1, 1),
        effective_to=None,
        authority="installed_pack",
        owner="system",
        trust_level="verified",
        source=km.ItemSource(kind="fixture", locator=f"fixture:{subject}#1", file="x.yaml"),
        provenance=km.Provenance(item_sha256=_HASH_A, inputs=[km.InputHash(name="x.yaml", sha256=_HASH_B)]),
        version=1,
        traceable=True,
        content={"marker": marker},
        content_sha256=_HASH_C,
    )


def _batch(marker: str, count: int = 4) -> list[km.KnowledgeItem]:
    return [_item(f"s{i}", marker) for i in range(count)]


def _publish_multi(store: ks.KnowledgeStore, marker: str, count: int = 4) -> ks.PublishResult:
    """Three payload files per generation, each carrying the generation marker."""
    return store.publish(
        {"a.bin": marker.encode(), "b.bin": marker.encode(), ks.ITEMS_FILE_NAME: _batch(marker, count)}
    )


def _generation_view(read: Callable[[str], bytes]) -> tuple[set[str], bool]:
    """Read the manifest and every file it lists through `read`; return (markers seen, all hashes match)."""
    manifest = json.loads(read(ks.MANIFEST_NAME))
    markers: set[str] = set()
    hashes_ok = True
    for name, digest in manifest["files"].items():
        data = read(name)
        hashes_ok = hashes_ok and hashlib.sha256(data).hexdigest() == digest
        if name == ks.ITEMS_FILE_NAME:
            markers |= {doc["content"]["marker"] for doc in json.loads(data)}
        else:
            markers.add(data.decode())
    return markers, hashes_ok


def _dead_marker() -> dict[str, float | int]:
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        created = psutil.Process(proc.pid).create_time()
    finally:
        proc.kill()
        proc.wait()
    return {"pid": proc.pid, "create_time": created, "boot_time": psutil.boot_time()}


class FakeProbe(ks.ProcessProbe):
    def __init__(self, boot: float, times: dict[int, float]) -> None:
        self._boot = boot
        self._times = dict(times)

    def boot_time(self) -> float:
        return self._boot

    def create_time(self, pid: int) -> float | None:
        return self._times.get(pid)


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="g3store_"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / "store"
        self.settings = _settings(self.root)
        self.store = ks.KnowledgeStore(self.settings)

    def use_product_lock_wait(self) -> None:
        """For tests where live readers compete for the meta file: the product's own wait, not the short base one."""
        wait_sec = int(ConfigService().load().get("knowledge.commit_lock_wait_sec"))
        self.settings = replace(self.settings, commit_lock_wait_sec=wait_sec)
        self.store = self.new_store()

    def new_store(self, settings: ks.StoreSettings | None = None, **kw: object) -> ks.KnowledgeStore:
        return ks.KnowledgeStore(settings or self.settings, **kw)  # type: ignore[arg-type]

    def kinds(self, store: ks.KnowledgeStore | None = None) -> list[str]:
        return [e["kind"] for e in (store or self.store).audit_events()]

    def meta(self) -> sqlite3.Connection:
        return sqlite3.connect(self.store.meta_path)

    def write_stale_lock(self, record: dict[str, float | int]) -> None:
        self.store.lock_path.write_text(json.dumps(record), encoding="utf-8")


class TestSettingsAndLayout(StoreCase):
    def test_publish_refuses_duplicate_item_ids_before_creating_a_generation(self) -> None:
        duplicate = _item("same", "two", item_id="duplicate")
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store.publish_items([_item("same", "one", item_id="duplicate"), duplicate])
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-50")
        self.assertEqual(self.store.generation_ids(), [])
        self.assertIsNone(self.store.active_generation())

    def test_a_refused_publish_never_shows_a_hidden_item_id(self) -> None:
        shown = get_message("MSG-KRP-HIDDEN-FIELD")
        for hidden_names, expect in ((("store_costs",), f"Edit-{shown}"), ((), "Edit-store_costs"), (None, shown)):
            with self.assertRaises(ks.StoreRefusedError) as ctx:
                self.store.publish_items([_item("a", "1", item_id="Edit-store_costs"), _item("b", "2", item_id="Edit-store_costs")], hidden_names=hidden_names)
            self.assertEqual(ctx.exception.message_id, "MSG-KNW-50")
            self.assertEqual(str(ctx.exception), get_message("MSG-KNW-50", item_id=expect))
            self.assertEqual(("store_costs" in str(ctx.exception)), hidden_names == ())

    def test_settings_come_from_the_config_schema_not_from_code(self) -> None:
        cfg = ConfigService().load()
        got = ks.StoreSettings.from_config()
        self.assertEqual(got.commit_lock_wait_sec, cfg.get("knowledge.commit_lock_wait_sec"))
        self.assertEqual(got.rename_retry_count, cfg.get("knowledge.rename_retry_count"))
        self.assertEqual(got.rename_retry_wait_ms, cfg.get("knowledge.rename_retry_wait_ms"))
        self.assertEqual(got.process_time_tolerance_sec, cfg.get("knowledge.process_time_tolerance_sec"))
        self.assertEqual(got.versions_to_keep, cfg.get("knowledge.versions_to_keep"))
        self.assertEqual(got.max_build_hours, cfg.get("auto_build.max_build_hours"))
        self.assertEqual(got.store_folder, cfg.get("knowledge.store_folder"))

    def test_relative_store_folder_resolves_under_the_repo_base_and_absolute_is_kept(self) -> None:
        rel = ks.resolve_store_root(replace(self.settings, store_folder="knowledge_store"))
        self.assertTrue(rel.is_absolute())
        self.assertEqual(rel.name, "knowledge_store")
        self.assertEqual(ks.resolve_store_root(self.settings), self.root)

    def test_first_publish_makes_v001_with_manifest_written_last(self) -> None:
        order: list[str] = []
        real = os.replace

        def spy(src: object, dst: object) -> None:
            order.append(Path(str(dst)).name)
            real(src, dst)  # type: ignore[arg-type]

        store = self.new_store(replace_fn=spy)
        result = store.publish_items(_batch("one"))
        self.assertEqual(result.gen_id, 1)
        self.assertEqual(store.active_generation(), 1)
        file_moves = [n for n in order if n != "v001"]
        self.assertEqual(file_moves[-1], ks.MANIFEST_NAME)
        self.assertEqual(order[-1], "v001")
        self.assertTrue(store.verify_generation(1).ok)
        self.assertFalse((self.root / ks.STAGING_DIR_NAME / "anything").exists())
        manifest = json.loads((store.gen_dir(1) / ks.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertIn(ks.ITEMS_FILE_NAME, manifest["files"])
        self.assertEqual(manifest["schema_version"], 1)

    def test_second_publish_is_v002_and_both_stay_on_disk(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        self.assertEqual(self.store.active_generation(), 2)
        self.assertEqual(self.store.generation_ids(), [1, 2])
        with closing(self.meta()) as conn:
            row = conn.execute("SELECT manifest_sha256, committed_at FROM generations WHERE gen_id=2").fetchone()
        self.assertEqual(len(row[0]), 64)
        self.assertTrue(row[1])

    def test_publish_stamps_the_generation_number_on_every_item(self) -> None:
        self.store.publish_items(_batch("one"))
        with self.store.reader() as rd:
            self.assertEqual({i.version for i in rd.read_items()}, {1})

    def test_directory_fsync_outcome_is_recorded_in_the_audit_event(self) -> None:
        self.store.publish_items(_batch("one"))
        pub = [e for e in self.store.audit_events() if e["kind"] == "knowledge_publish"][0]
        self.assertIn(pub["details"]["dir_fsync"], ("ok", "unsupported"))

    def test_rename_retries_on_a_sharing_error_then_succeeds(self) -> None:
        real = os.replace
        fails = {"left": 2}

        def flaky(src: object, dst: object) -> None:
            if Path(str(dst)).name == "v001" and fails["left"] > 0:
                fails["left"] -= 1
                raise PermissionError("held")
            real(src, dst)  # type: ignore[arg-type]

        store = self.new_store(replace_fn=flaky)
        self.assertEqual(store.publish_items(_batch("one")).gen_id, 1)
        self.assertEqual(fails["left"], 0)

    def test_rename_that_keeps_failing_leaves_the_previous_generation_live(self) -> None:
        self.store.publish_items(_batch("one"))
        real = os.replace

        def always(src: object, dst: object) -> None:
            if Path(str(dst)).name == "v002":
                raise PermissionError("held")
            real(src, dst)  # type: ignore[arg-type]

        store = self.new_store(replace_fn=always)
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            store.publish_items(_batch("two"))
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-44")
        self.assertEqual(self.store.active_generation(), 1)
        self.assertIsNone(self.store.lock_holder())
        self.assertFalse(self.store.gen_dir(2).exists())
        self.assertEqual(self.store.staging_dirs(), [])


class TestKillPointsKNWATOM001(StoreCase):
    """One injected kill after each of the six numbered commit steps (6 kills for 6 steps)."""

    def _kill_at(self, step: int) -> None:
        def hook(n: int) -> None:
            if n == step:
                raise ks.SimulatedKill(step)

        self.store.kill_hook = hook
        with self.assertRaises(ks.SimulatedKill):
            _publish_multi(self.store, "two")
        self.store.kill_hook = None

    def _reader_loop(
        self, stop: threading.Event, seen: list[set[str]], errors: list[str],
        mid_publish: threading.Event | None = None, read_done: threading.Event | None = None,
        during: list[set[str]] | None = None,
    ) -> None:
        reader_store = self.new_store()
        while not stop.is_set():
            # True only while the publisher is held inside publish(), and it stays held until this read is over.
            held = mid_publish is not None and mid_publish.is_set()
            try:
                with reader_store.reader() as rd:
                    markers, hashes_ok = _generation_view(rd.read_file)
                    seen.append(markers)
                    if len(markers) != 1 or not hashes_ok:
                        errors.append(f"mixed {markers} hashes_ok={hashes_ok}")
                if held:
                    during.append(markers)
                    mid_publish.clear()  # one read per hold
                    read_done.set()  # releases the publisher
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))
            time.sleep(0.001)

    def _run(self, step: int, readers: int = 1) -> ks.KnowledgeStore:
        self.use_product_lock_wait()
        _publish_multi(self.store, "one")
        stop = threading.Event()
        seen: list[set[str]] = []
        errors: list[str] = []
        threads = [threading.Thread(target=self._reader_loop, args=(stop, seen, errors)) for _ in range(readers)]
        for thread in threads:
            thread.start()
        try:
            self._kill_at(step)
            if step < 6:
                self.write_stale_lock(_dead_marker())
            fresh = self.new_store()
            started = time.monotonic()
            report = fresh.recover()
            self.recover_sec = time.monotonic() - started
            self.report = report
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        for markers in seen:
            self.assertIn(markers, ({"one"}, {"two"}))
        return fresh

    def test_kill_1_after_lock_before_any_staging_folder_exists(self) -> None:
        # M1: kill 1 happens before step 2 creates anything, so there is no staging folder and nothing to delete.
        self.store.publish_items(_batch("one"))
        self._kill_at(1)
        self.assertFalse((self.root / ks.STAGING_DIR_NAME).exists())
        self.assertIsNotNone(self.store.lock_holder())
        self.write_stale_lock(_dead_marker())
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(report.staging_deleted, 0)
        self.assertEqual(report.orphans_deleted, [])
        self.assertEqual(report.lock_takeovers, 1)
        self.assertNotIn("knowledge_staging_deleted", self.kinds(fresh))
        self.assertEqual(fresh.active_generation(), 1)
        self.assertTrue(fresh.verify_generation(1).ok)
        self.assertTrue(fresh.verify_audit_chain())

    def test_kill_2_after_files_written_into_staging(self) -> None:
        fresh = self._run(2)
        self.assertEqual(self.report.staging_deleted, 1)
        self.assertEqual(fresh.staging_dirs(), [])
        self.assertEqual(self.report.lock_takeovers, 1)
        self._assert_previous_live(fresh)
        self.assertIn("knowledge_staging_deleted", self.kinds(fresh))

    def test_kill_3_after_manifest_written_inside_staging(self) -> None:
        fresh = self._run(3)
        self.assertEqual(self.report.staging_deleted, 1)
        self.assertEqual(fresh.staging_dirs(), [])
        self._assert_previous_live(fresh)

    def test_kill_4_after_rename_to_version_folder_before_the_meta_commit(self) -> None:
        self.store.publish_items(_batch("one"))
        self._kill_at(4)
        self.assertTrue(self.store.gen_dir(2).is_dir())
        self.write_stale_lock(_dead_marker())
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(report.orphans_deleted, [2])
        self.assertFalse(fresh.gen_dir(2).exists())
        self._assert_previous_live(fresh)
        self.assertIn("knowledge_orphan_deleted", self.kinds(fresh))

    def test_kill_4_with_a_reader_running(self) -> None:
        fresh = self._run(4)
        self.assertEqual(self.report.orphans_deleted, [2])
        self._assert_previous_live(fresh)

    def test_kill_5_after_the_meta_transaction_new_generation_is_active(self) -> None:
        fresh = self._run(5)
        self.assertEqual(self.report.lock_takeovers, 1)
        self.assertEqual(fresh.active_generation(), 2)
        self.assertTrue(fresh.verify_generation(2).ok)
        self.assertEqual(self.report.orphans_deleted, [])
        self.assertTrue(fresh.verify_audit_chain())
        published = [e["details"]["gen_id"] for e in fresh.audit_events() if e["kind"] == "knowledge_publish"]
        self.assertEqual(published, [1, 2])

    def test_kill_5_recovery_succeeds_with_8_readers_at_the_product_lock_wait(self) -> None:
        fresh = self._run(5, readers=8)
        print(f"8 readers: recover() took {self.recover_sec:.2f} s, commit_lock_wait_sec={self.settings.commit_lock_wait_sec}", flush=True)
        self.assertEqual(self.report.lock_takeovers, 1)
        self.assertEqual(fresh.active_generation(), 2)
        self.assertTrue(fresh.verify_audit_chain())

    def test_kill_6_after_release_no_lock_remains(self) -> None:
        fresh = self._run(6)
        self.assertIsNone(fresh.lock_holder())
        self.assertEqual(self.report.lock_takeovers, 0)
        self.assertEqual(fresh.active_generation(), 2)
        self.assertTrue(fresh.verify_generation(2).ok)

    def test_atom_001_the_generation_view_check_can_fail_a_reader_that_resolves_files_through_the_active_pointer(self) -> None:
        _publish_multi(self.store, "first")
        good_first: bytes | None = None
        with self.store.reader() as rd:
            good_first = rd.read_file("a.bin")
            _publish_multi(self.store, "second")
            good_second = rd.read_file("b.bin")
        self.assertEqual((good_first, good_second), (b"first", b"first"))
        calls: list[str] = []

        def through_the_active_pointer(name: str) -> bytes:
            calls.append(name)
            data = (self.store.gen_dir(self.store.active_generation()) / name).read_bytes()  # type: ignore[arg-type]
            if len(calls) == 2:
                _publish_multi(self.store, "third")
            return data

        markers, hashes_ok = _generation_view(through_the_active_pointer)
        self.assertTrue(len(markers) != 1 or not hashes_ok)

    def test_atom_001_a_pinned_reader_sees_one_generation_across_all_its_files_and_the_manifest(self) -> None:
        _publish_multi(self.store, "first")
        with self.store.reader() as rd:
            seen: list[tuple[set[str], bool]] = [_generation_view(rd.read_file)]
            _publish_multi(self.store, "second")
            seen.append(_generation_view(rd.read_file))
        self.assertEqual([m for m, _ in seen], [{"first"}, {"first"}])
        self.assertTrue(all(ok for _, ok in seen))
        with self.store.reader() as rd:
            self.assertEqual(_generation_view(rd.read_file), ({"second"}, True))

    def test_a_reader_never_sees_a_mixed_generation_during_clean_publishes(self) -> None:
        self.use_product_lock_wait()
        _publish_multi(self.store, "m0", 20)
        stop = threading.Event()
        seen: list[set[str]] = []
        errors: list[str] = []
        mid_publish, read_done = threading.Event(), threading.Event()
        during: list[set[str]] = []
        overlapped: list[bool] = []

        def hold_until_a_read_completes(step: int) -> None:
            if step == 4:  # new version folder in place, meta not yet committed
                read_done.clear()
                mid_publish.set()
                overlapped.append(read_done.wait(self.settings.commit_lock_wait_sec))

        self.store.kill_hook = hold_until_a_read_completes  # the kill tests' hook point; None in the product
        thread = threading.Thread(target=self._reader_loop, args=(stop, seen, errors, mid_publish, read_done, during))
        thread.start()
        try:
            for n in range(1, 4):
                _publish_multi(self.store, f"m{n}", 20)
        finally:
            stop.set()
            thread.join()
            self.store.kill_hook = None
        self.assertEqual(errors, [])
        self.assertTrue(all(len(m) == 1 for m in seen))
        self.assertGreater(len(seen), 0)
        self.assertEqual(overlapped, [True, True, True], "no read started and finished while a publish was held mid-way")
        self.assertEqual(during, [{"m0"}, {"m1"}, {"m2"}])  # each such read still saw the generation before that publish

    def _assert_previous_live(self, store: ks.KnowledgeStore) -> None:
        self.assertEqual(store.active_generation(), 1)
        self.assertTrue(store.verify_generation(1).ok)
        with store.reader() as rd:
            self.assertEqual({i.content["marker"] for i in rd.read_items()}, {"one"})
        self.assertTrue(store.verify_audit_chain())

    def test_there_are_exactly_six_kill_points(self) -> None:
        points: list[int] = []
        self.store.kill_hook = points.append
        self.store.publish_items(_batch("one"))
        self.assertEqual(points, [1, 2, 3, 4, 5, 6])


class TestNumbering(StoreCase):
    def test_rollfwd_001_rollback_then_build_is_v003_and_v002_stays_a_valid_target(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        self.assertEqual(self.store.rollback().to_gen, 1)
        self.assertEqual(self.store.publish_items(_batch("three")).gen_id, 3)
        self.assertTrue(self.store.verify_generation(2).ok)
        self.assertEqual(self.store.activate(2).to_gen, 2)
        self.assertEqual(self.store.active_generation(), 2)

    def test_a_recorded_number_is_never_reused_even_when_its_row_is_marked_deleted(self) -> None:
        self.store.publish_items(_batch("one"))
        with closing(self.meta()) as conn:
            conn.execute("INSERT INTO generations(gen_id, manifest_sha256, committed_at, state) VALUES (5, ?, 't', 'deleted')", (_HASH_A,))
            conn.commit()
        self.assertEqual(self.store.publish_items(_batch("two")).gen_id, 6)

    def test_number_is_above_the_highest_folder_on_disk(self) -> None:
        self.store.publish_items(_batch("one"))
        (self.root / "v007").mkdir()
        self.assertEqual(self.store.publish_items(_batch("two")).gen_id, 8)

    def test_c6_a_deleted_orphan_number_above_every_recorded_one_may_be_reallocated(self) -> None:
        self.store.publish_items(_batch("one"))
        (self.root / "v002").mkdir()
        (self.root / "v002" / "stray.bin").write_bytes(b"x")
        report = self.new_store().recover()
        self.assertEqual(report.orphans_deleted, [2])
        self.assertEqual(self.store.publish_items(_batch("two")).gen_id, 2)


class TestOrphansKNWORPH001(StoreCase):
    def test_orphan_folder_is_deleted_at_startup_and_recorded_with_number_and_file_count(self) -> None:
        self.store.publish_items(_batch("one"))
        orphan = self.root / "v009"
        orphan.mkdir()
        (orphan / "a.bin").write_bytes(b"1")
        (orphan / "b.bin").write_bytes(b"2")
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(report.orphans_deleted, [9])
        self.assertFalse(orphan.exists())
        events = [e for e in fresh.audit_events() if e["kind"] == "knowledge_orphan_deleted"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["details"]["gen_id"], 9)
        self.assertEqual(events[0]["details"]["file_count"], 2)
        self.assertTrue(fresh.verify_audit_chain())
        self.assertEqual(fresh.active_generation(), 1)

    def test_recorded_generations_are_never_treated_as_orphans(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        report = self.new_store().recover()
        self.assertEqual(report.orphans_deleted, [])
        self.assertEqual(self.store.generation_ids(), [1, 2])


class TestStaleMarkers(StoreCase):
    """KNW-PIN-002..005 for both the commit lock and a reader pin; KNW-LOCK-002 with real processes."""

    def _lock_outcome(self, record: dict[str, float | int], probe: ks.ProcessProbe | None) -> bool:
        store = self.new_store(probe=probe)
        store.lock_path.write_text(json.dumps(record), encoding="utf-8")
        try:
            report = store.recover()
        except ks.StoreRefusedError:
            return False
        return report.lock_takeovers == 1

    def _pin_outcome(self, record: dict[str, float | int], probe: ks.ProcessProbe | None) -> bool:
        store = self.new_store(probe=probe)
        store.publish_items(_batch("one"))
        with closing(sqlite3.connect(store.meta_path)) as conn:
            conn.execute(
                "INSERT INTO reader_pins(gen_id, session_id, pid, create_time, boot_time, pinned_at) VALUES (1, 'sx', ?, ?, ?, 't')",
                (record["pid"], record["create_time"], record["boot_time"]),
            )
            conn.commit()
        report = store.recover()
        with closing(sqlite3.connect(store.meta_path)) as conn:
            left = conn.execute("SELECT COUNT(*) FROM reader_pins WHERE session_id='sx'").fetchone()[0]
        self.assertEqual(report.pins_cleared, 1 - left)
        return left == 0

    def _both(self, record: dict[str, float | int], probe: ks.ProcessProbe | None) -> tuple[bool, bool]:
        lock = self._lock_outcome(record, probe)
        if self.store.lock_path.exists():
            self.store.lock_path.unlink()
        return lock, self._pin_outcome(record, probe)

    def test_pin_002_dead_process_is_stale_for_lock_and_pin(self) -> None:
        self.assertEqual(self._both(_dead_marker(), None), (True, True))
        self.assertIn("knowledge_lock_takeover", self.kinds())
        self.assertIn("knowledge_pin_cleared", self.kinds())

    def test_pin_003_reused_process_id_is_stale_for_lock_and_pin(self) -> None:
        tol = self.settings.process_time_tolerance_sec
        probe = FakeProbe(1000.0, {4242: 5000.0})
        record = {"pid": 4242, "create_time": 5000.0 - tol - 1, "boot_time": 1000.0}
        self.assertEqual(self._both(record, probe), (True, True))

    def test_pin_004_boot_time_mismatch_is_stale_for_lock_and_pin(self) -> None:
        tol = self.settings.process_time_tolerance_sec
        probe = FakeProbe(1000.0, {4242: 5000.0})
        record = {"pid": 4242, "create_time": 5000.0, "boot_time": 1000.0 - tol - 1}
        self.assertEqual(self._both(record, probe), (True, True))

    def test_pin_005_jitter_inside_the_tolerance_is_not_stale(self) -> None:
        tol = self.settings.process_time_tolerance_sec
        probe = FakeProbe(1000.0, {4242: 5000.0})
        record = {"pid": 4242, "create_time": 5000.0 + tol - 1, "boot_time": 1000.0 + tol - 1}
        self.assertEqual(self._both(record, probe), (False, False))

    def test_a_live_lock_makes_the_second_starter_wait_then_refuse_with_the_message(self) -> None:
        store = self.new_store()
        started = time.monotonic()
        with self.store.commit_lock():
            with self.assertRaises(ks.StoreRefusedError) as ctx:
                with store.commit_lock():
                    self.fail("must not hold a live lock")
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-39")
        self.assertEqual(str(ctx.exception), get_message("MSG-KNW-39"))
        self.assertEqual(str(ctx.exception), "The knowledge store is busy right now. Please try again in a moment.")
        self.assertGreaterEqual(time.monotonic() - started, 0.95 * self.settings.commit_lock_wait_sec)

    def test_lock_002_two_real_starters_on_one_stale_lock_exactly_one_holds_it(self) -> None:
        self.store.lock_path.write_text(json.dumps(_dead_marker()), encoding="utf-8")
        barrier = self.base / "barrier"
        release = self.base / "release"
        code = (
            "import sys, time\nfrom dataclasses import replace\nfrom pathlib import Path\nfrom autorag.engine import knowledge_store as ks\n"
            "from autorag.engine.config import ConfigService\nfrom autorag.testsupport import g3_netguard\n"
            "root, barrier, release = sys.argv[1:4]\n"
            "s = ks.StoreSettings(store_folder=root, commit_lock_wait_sec=1, rename_retry_count=3, rename_retry_wait_ms=50,"
            " process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=6)\n"
            "with g3_netguard.sockets_blocked():\n"
            # Both starters open the store at once and must succeed (product wait); only the lock race uses 1 s.
            "    wait = int(ConfigService().load().get('knowledge.commit_lock_wait_sec'))\n"
            "    store = ks.KnowledgeStore(replace(s, commit_lock_wait_sec=wait))\n"
            "    store.settings = s\n"
            "    while not Path(barrier).exists():\n        time.sleep(0.005)\n"
            "    try:\n"
            "        with store.commit_lock():\n"
            "            print('HELD', flush=True)\n"
            "            t = time.time()\n"
            "            while not Path(release).exists() and time.time() - t < 60:\n                time.sleep(0.05)\n"
            "    except ks.StoreRefusedError:\n        print('BUSY', flush=True)\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(self.root), str(barrier), str(release)],
                stdout=subprocess.PIPE, text=True, cwd=str(_REPO),
            )
            for _ in range(2)
        ]
        try:
            time.sleep(4)
            barrier.write_text("go")
            lines = [p.stdout.readline().strip() for p in procs]  # type: ignore[union-attr]
        finally:
            release.write_text("done")
            for p in procs:
                p.wait(timeout=60)
        self.assertEqual(sorted(lines), ["BUSY", "HELD"])

    def test_lock_file_stores_pid_create_time_and_boot_time(self) -> None:
        with self.store.commit_lock():
            rec = json.loads(self.store.lock_path.read_text(encoding="utf-8"))
        self.assertEqual(rec["pid"], os.getpid())
        self.assertAlmostEqual(rec["create_time"], psutil.Process().create_time(), delta=1)
        self.assertAlmostEqual(rec["boot_time"], psutil.boot_time(), delta=1)
        self.assertIsNone(self.store.lock_holder())

    def test_takeover_leaves_a_unique_stale_file_name_that_is_removed(self) -> None:
        self.write_stale_lock(_dead_marker())
        with self.store.commit_lock():
            pass
        self.assertEqual(list(self.root.glob(ks.LOCK_FILE_NAME + ".stale-*")), [])
        self.assertIn("knowledge_lock_takeover", self.kinds())


class TestPinsAndGC(StoreCase):
    def test_pin_is_taken_in_one_transaction_that_reads_active_and_released_on_close(self) -> None:
        self.store.publish_items(_batch("one"))
        with self.store.reader() as rd:
            self.assertEqual(rd.gen_id, 1)
            with closing(self.meta()) as conn:
                row = conn.execute("SELECT gen_id, pid FROM reader_pins").fetchall()
            self.assertEqual(row, [(1, os.getpid())])
        with closing(self.meta()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM reader_pins").fetchone()[0], 0)

    def test_pin_is_released_even_if_the_reader_body_raises(self) -> None:
        self.store.publish_items(_batch("one"))
        with self.assertRaises(RuntimeError):
            with self.store.reader():
                raise RuntimeError("boom")
        with closing(self.meta()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM reader_pins").fetchone()[0], 0)

    def test_gc_001_keeps_active_rollback_target_and_pinned_and_deletes_only_older_unpinned(self) -> None:
        self.use_product_lock_wait()
        for n in range(1, 6):
            self.store.publish_items(_batch(f"g{n}"))
        store2 = self.new_store(settings=replace(self.settings, versions_to_keep=2))
        pinned_on_1 = threading.Event()
        release = threading.Event()

        released: list[bool] = []

        def hold() -> None:
            with store2.reader_for(1) as rd:
                self.assertEqual(rd.gen_id, 1)
                pinned_on_1.set()
                released.append(release.wait(30))

        t = threading.Thread(target=hold)
        t.start()
        try:
            self.assertTrue(pinned_on_1.wait(30), "the reader thread never pinned generation 1")
            deleted = store2.gc()
            self.assertEqual(sorted(deleted), [2, 3])
            self.assertEqual(store2.generation_ids(), [1, 4, 5])
            self.assertEqual(store2.active_generation(), 5)
            self.assertTrue(store2.gen_dir(4).is_dir())
            self.assertTrue(store2.gen_dir(1).is_dir())
        finally:
            release.set()
            t.join()
        self.assertEqual(released, [True], "the pin was dropped before gc finished")
        self.assertIn("knowledge_gc_deleted", self.kinds(store2))

    def test_gc_never_deletes_the_active_generation_even_when_keep_is_tiny(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        self.store.rollback()
        store = self.new_store(settings=replace(self.settings, versions_to_keep=1))
        store.gc()
        self.assertIn(1, store.generation_ids())
        self.assertEqual(store.active_generation(), 1)

    def test_gc_002_pinned_old_generation_survives_rollback_and_gc_until_released(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        store = self.new_store(settings=replace(self.settings, versions_to_keep=1))
        with store.reader() as pinned:
            self.assertEqual(pinned.gen_id, 2)
            store.rollback()
            store.gc()
            self.assertTrue(store.gen_dir(2).is_dir())
            self.assertEqual({i.content["marker"] for i in pinned.read_items()}, {"two"})
            with store.reader() as nxt:
                self.assertEqual(nxt.gen_id, 1)
                self.assertEqual({i.content["marker"] for i in nxt.read_items()}, {"one"})
        store.gc()
        self.assertEqual(store.active_generation(), 1)

    def test_gc_clears_stale_pins_of_dead_processes_with_the_c3_test_before_deleting(self) -> None:
        for n in range(1, 4):
            self.store.publish_items(_batch(f"g{n}"))
        dead = _dead_marker()
        with closing(self.meta()) as conn:
            conn.execute(
                "INSERT INTO reader_pins(gen_id, session_id, pid, create_time, boot_time, pinned_at) VALUES (1, 'dead', ?, ?, ?, 't')",
                (dead["pid"], dead["create_time"], dead["boot_time"]),
            )
            conn.commit()
        store = self.new_store(settings=replace(self.settings, versions_to_keep=2))
        store.gc()
        self.assertNotIn(1, store.generation_ids())
        self.assertIn("knowledge_pin_cleared", self.kinds(store))


class TestRollbackKNWRB001(StoreCase):
    def test_rb_001_one_call_back_to_v001_and_content_is_byte_equal(self) -> None:
        """Store level only: byte-equal item content. The resolve()-level answers part is covered in S4."""
        self.store.publish_items(_batch("one"))
        with self.store.reader() as rd:
            before_bytes = rd.read_file(ks.ITEMS_FILE_NAME)
            before_items = rd.read_items()
        self.store.publish_items(_batch("two"))
        result = self.store.rollback()
        self.assertEqual((result.from_gen, result.to_gen), (2, 1))
        self.assertEqual(self.store.active_generation(), 1)
        with self.store.reader() as rd:
            self.assertEqual(rd.read_file(ks.ITEMS_FILE_NAME), before_bytes)
            self.assertEqual(rd.read_items(), before_items)

    def test_rollback_is_one_transaction_and_is_audited(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        self.store.rollback()
        ev = [e for e in self.store.audit_events() if e["kind"] == "knowledge_rollback"]
        self.assertEqual(len(ev), 1)
        self.assertEqual((ev[0]["details"]["from_gen"], ev[0]["details"]["to_gen"]), (2, 1))
        self.assertTrue(self.store.verify_audit_chain())

    def test_rollback_skips_a_corrupt_generation_and_lists_it(self) -> None:
        for n in range(1, 4):
            self.store.publish_items(_batch(f"g{n}"))
        (self.store.gen_dir(2) / ks.ITEMS_FILE_NAME).write_bytes(b"tampered")
        result = self.store.rollback()
        self.assertEqual(result.to_gen, 1)
        self.assertEqual(result.skipped, [2])

    def test_rollback_refused_when_nothing_verifies_and_active_is_unchanged(self) -> None:
        self.store.publish_items(_batch("one"))
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store.rollback()
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-06")
        self.assertEqual(self.store.active_generation(), 1)
        self.store.publish_items(_batch("two"))
        (self.store.gen_dir(1) / ks.ITEMS_FILE_NAME).write_bytes(b"tampered")
        with self.assertRaises(ks.StoreRefusedError):
            self.store.rollback()
        self.assertEqual(self.store.active_generation(), 2)


class TestWatermarksKNWWM001(StoreCase):
    def test_wm_001_unrefreshed_source_watermark_is_carried_forward_unchanged(self) -> None:
        self.store.publish_items(_batch("one"), watermarks={"src_a": "2026-01-01T00:00:00", "src_b": "w1"})
        self.store.publish_items(_batch("two"), watermarks={"src_b": "w2"})
        self.assertEqual(self.store.watermarks(1), {"src_a": "2026-01-01T00:00:00", "src_b": "w1"})
        self.assertEqual(self.store.watermarks(2), {"src_a": "2026-01-01T00:00:00", "src_b": "w2"})
        self.store.publish_items(_batch("three"))
        self.assertEqual(self.store.watermarks(3), self.store.watermarks(2))


class TestVersionKNWVER001(StoreCase):
    def test_ver_001_schema_version_is_stamped_and_current_opens(self) -> None:
        with closing(self.meta()) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
            row = conn.execute("SELECT value FROM store_info WHERE key='schema_version'").fetchone()
        self.assertEqual(row[0], "1")
        self.new_store()

    def test_ver_001_newer_version_is_refused_with_msg_knw_07_and_nothing_changes(self) -> None:
        self.store.publish_items(_batch("one"))
        with closing(self.meta()) as conn:
            conn.execute("UPDATE store_info SET value='2' WHERE key='schema_version'")
            conn.execute("PRAGMA user_version=2")
            conn.commit()
        before = self.store.meta_path.read_bytes()
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.new_store()
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-07")
        self.assertEqual(str(ctx.exception), get_message("MSG-KNW-07", store_version="2"))
        self.assertEqual(self.store.meta_path.read_bytes(), before)

    def test_ver_001_unknown_stamp_is_refused_too(self) -> None:
        with closing(self.meta()) as conn:
            conn.execute("UPDATE store_info SET value='zzz' WHERE key='schema_version'")
            conn.commit()
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.new_store()
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-07")


class TestTamper(StoreCase):
    def _two(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))

    def test_one_changed_byte_fails_verification(self) -> None:
        self._two()
        path = self.store.gen_dir(2) / ks.ITEMS_FILE_NAME
        data = bytearray(path.read_bytes())
        data[0] ^= 1
        path.write_bytes(bytes(data))
        res = self.store.verify_generation(2)
        self.assertFalse(res.ok)
        self.assertIn(ks.ITEMS_FILE_NAME, res.problems[0])

    def test_missing_file_fails_verification(self) -> None:
        self._two()
        (self.store.gen_dir(2) / ks.ITEMS_FILE_NAME).unlink()
        self.assertFalse(self.store.verify_generation(2).ok)

    def test_extra_file_fails_verification(self) -> None:
        self._two()
        (self.store.gen_dir(2) / "extra.bin").write_bytes(b"x")
        self.assertFalse(self.store.verify_generation(2).ok)

    def test_edited_manifest_fails_against_the_recorded_manifest_hash(self) -> None:
        self._two()
        mpath = self.store.gen_dir(2) / ks.MANIFEST_NAME
        doc = json.loads(mpath.read_text(encoding="utf-8"))
        doc["files"][ks.ITEMS_FILE_NAME] = _HASH_A
        mpath.write_text(json.dumps(doc), encoding="utf-8")
        self.assertFalse(self.store.verify_generation(2).ok)

    def test_activating_a_tampered_generation_is_refused_and_active_is_unchanged(self) -> None:
        self._two()
        self.store.rollback()
        (self.store.gen_dir(2) / ks.ITEMS_FILE_NAME).write_bytes(b"tampered")
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store.activate(2)
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-40")
        self.assertEqual(self.store.active_generation(), 1)
        self.assertIn("knowledge_generation_refused", self.kinds())

    def test_startup_refuses_a_tampered_active_generation_and_the_previous_one_becomes_active(self) -> None:
        self._two()
        (self.store.gen_dir(2) / ks.ITEMS_FILE_NAME).write_bytes(b"tampered")
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(report.refused, [2])
        self.assertEqual(report.fell_back_to, 1)
        self.assertEqual(fresh.active_generation(), 1)
        self.assertIn("knowledge_generation_refused", self.kinds(fresh))
        self.assertTrue(fresh.verify_audit_chain())

    def test_startup_with_no_verifying_generation_refuses_and_leaves_nothing_active_silently(self) -> None:
        self.store.publish_items(_batch("one"))
        (self.store.gen_dir(1) / ks.ITEMS_FILE_NAME).write_bytes(b"tampered")
        fresh = self.new_store()
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            fresh.recover()
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-46")
        self.assertNotIn("unchanged", str(ctx.exception))


class TestBuildTimeout(StoreCase):
    def test_a_build_past_max_build_hours_leaves_the_previous_generation_live(self) -> None:
        self.store.publish_items(_batch("one"))
        ticks = iter([0.0, 7 * 3600.0, 7 * 3600.0, 7 * 3600.0, 7 * 3600.0, 7 * 3600.0])
        store = self.new_store(clock=lambda: next(ticks))
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            store.publish_items(_batch("two"), build_started_at=0.0)
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-43")
        self.assertEqual(self.store.active_generation(), 1)
        self.assertIsNone(self.store.lock_holder())
        self.assertEqual(self.store.staging_dirs(), [])
        self.assertFalse(self.store.gen_dir(2).exists())
        self.assertIn("knowledge_build_timeout", self.kinds())

    def test_a_build_inside_the_limit_publishes(self) -> None:
        store = self.new_store(clock=lambda: 3600.0)
        self.assertEqual(store.publish_items(_batch("one"), build_started_at=0.0).gen_id, 1)


class TestAuditChain(StoreCase):
    def test_publish_rollback_orphan_takeover_all_land_in_one_verifying_chain(self) -> None:
        self.store.publish_items(_batch("one"))
        self.store.publish_items(_batch("two"))
        self.store.rollback()
        (self.root / "v030").mkdir()
        self.write_stale_lock(_dead_marker())
        fresh = self.new_store()
        fresh.recover()
        kinds = self.kinds(fresh)
        for wanted in ("knowledge_publish", "knowledge_rollback", "knowledge_orphan_deleted", "knowledge_lock_takeover"):
            self.assertIn(wanted, kinds)
        self.assertTrue(fresh.verify_audit_chain())

    def test_the_audit_chain_is_the_existing_audit_store_not_a_second_one(self) -> None:
        from autorag.engine.audit import AuditStore

        self.assertIsInstance(self.store.audit_store, AuditStore)
        source = (_ENGINE / "knowledge_store.py").read_text(encoding="utf-8")
        self.assertNotIn("_compute_event_hash", source)
        self.assertNotIn("prev_event_hash", source)

    def test_tampering_with_the_audit_chain_is_detected(self) -> None:
        self.store.publish_items(_batch("one"))
        self.assertTrue(self.store.verify_audit_chain())
        with closing(sqlite3.connect(self.store.audit_store.db_path)) as conn:
            conn.execute("DROP TRIGGER trg_audit_no_update")
            conn.execute("UPDATE audit_events SET details_json='{}' WHERE id=1")
            conn.commit()
        self.assertFalse(self.store.verify_audit_chain())


class _FlakyFirstProbe(ks.ProcessProbe):
    """Judges the first process lookup as 'gone' (a transient misread), every later lookup truthfully."""

    def __init__(self) -> None:
        self.lookups = 0

    def create_time(self, pid: int) -> float | None:
        self.lookups += 1
        return None if self.lookups == 1 else super().create_time(pid)


class TestLockTakeoverRaceF1(StoreCase):
    def test_a_failed_publish_never_deletes_a_version_folder_it_did_not_create(self) -> None:
        _publish_multi(self.store, "one")
        foreign = self.store.gen_dir(2)
        real = os.replace

        def make_foreign(step: int) -> None:
            if step == 3:
                foreign.mkdir()
                (foreign / "theirs.bin").write_bytes(b"x")

        def refuse(src: object, dst: object) -> None:
            if Path(str(dst)).name == "v002":
                raise PermissionError("held")
            real(src, dst)  # type: ignore[arg-type]

        store = self.new_store(replace_fn=refuse)
        store.kill_hook = make_foreign
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            _publish_multi(store, "two")
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-44")
        self.assertTrue((foreign / "theirs.bin").is_file())

    def test_commit_meta_checks_the_lock_inside_its_own_transaction(self) -> None:
        _publish_multi(self.store, "one")
        stranger = ks._HeldLock(self.store._own_record(), None)
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store._commit_meta(2, _HASH_A, {}, stranger)
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-47")
        self.assertEqual(self.store.generation_ids(), [1])
        self.assertEqual(self.store.active_generation(), 1)


class TestGcRaceF2F10(StoreCase):
    def _five(self) -> ks.KnowledgeStore:
        for n in range(1, 6):
            _publish_multi(self.store, f"g{n}")
        return self.new_store(settings=replace(self.settings, versions_to_keep=2))

    def _state(self, gen_id: int) -> str:
        with closing(self.meta()) as conn:
            return str(conn.execute("SELECT state FROM generations WHERE gen_id = ?", (gen_id,)).fetchone()[0])

    def test_a_pin_taken_after_the_keep_set_is_computed_is_never_deleted(self) -> None:
        store = self._five()
        pins: list[tuple[str, int]] = []

        def hook(gen_id: int) -> None:
            if gen_id == 2:
                pins.append(store._pin(2))

        store.gc_hook = hook
        deleted = store.gc()
        self.assertEqual(sorted(deleted), [1, 3])
        self.assertTrue(store.verify_generation(2).ok)
        session, gen_id = pins[0]
        self.assertEqual(_generation_view(ks.Reader(store, gen_id).read_file), ({"g2"}, True))
        store._unpin(session)

    def test_a_pin_after_the_row_is_marked_is_refused_and_never_gets_missing_files(self) -> None:
        store = self._five()
        seen: list[tuple[int, str, str]] = []
        real = store._remove_tree

        def spy(path: Path) -> None:
            gen_id = int(path.name[1:])
            try:
                store._pin(gen_id)
                outcome = "pinned"
            except ks.StoreRefusedError as exc:
                outcome = exc.message_id
            seen.append((gen_id, self._state(gen_id), outcome))
            real(path)

        store._remove_tree = spy  # type: ignore[method-assign]
        store.gc()
        self.assertEqual(seen, [(1, "deleted", "MSG-KNW-06"), (2, "deleted", "MSG-KNW-06"), (3, "deleted", "MSG-KNW-06")])

    def test_a_failed_folder_delete_is_audited_the_row_is_already_marked_and_the_next_gc_retries(self) -> None:
        store = self._five()
        fail = {"on": True}
        real = store._remove_tree

        def flaky(path: Path) -> None:
            if fail["on"] and path.name == "v002":
                raise OSError("held")
            real(path)

        store._remove_tree = flaky  # type: ignore[method-assign]
        deleted = store.gc()
        self.assertIn(2, deleted)
        self.assertEqual(self._state(2), "deleted")
        self.assertTrue(store.gen_dir(2).is_dir())
        self.assertIn("knowledge_gc_delete_failed", self.kinds(store))
        fail["on"] = False
        store.gc()
        self.assertFalse(store.gen_dir(2).exists())
        self.assertIn("knowledge_gc_retried", self.kinds(store))
        self.assertTrue(store.verify_audit_chain())

    def test_startup_retries_a_folder_whose_delete_failed_and_does_not_call_it_an_orphan(self) -> None:
        store = self._five()
        real = store._remove_tree

        def flaky(path: Path) -> None:
            if path.name == "v002":
                raise OSError("held")
            real(path)

        store._remove_tree = flaky  # type: ignore[method-assign]
        store.gc()
        fresh = self.new_store()
        report = fresh.recover()
        self.assertFalse(fresh.gen_dir(2).exists())
        self.assertNotIn(2, report.orphans_deleted)
        self.assertIn("knowledge_gc_retried", self.kinds(fresh))


class TestSqliteBusyRefusal(StoreCase):
    def test_busy_publish_releases_the_os_lock_for_immediate_reacquisition(self) -> None:
        store = self.new_store(replace(self.settings, commit_lock_wait_sec=0.1))
        _publish_multi(store, "seed")
        holder = sqlite3.connect(store.meta_path, timeout=0.1, isolation_level=None)
        try:
            holder.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ks.StoreRefusedError) as ctx:
                _publish_multi(store, "contended")
            self.assertEqual(ctx.exception.message_id, "MSG-KNW-39")
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        with store.commit_lock():
            pass
        result = _publish_multi(store, "after-busy")
        self.assertEqual(store.active_generation(), result.gen_id)

    def test_pin_gc_and_publish_refuse_sqlite_contention_until_configured_timeout(self) -> None:
        store = self.new_store(
            replace(self.settings, commit_lock_wait_sec=1, versions_to_keep=2)
        )
        for marker in ("seed1", "seed2", "seed3", "seed4", "seed5"):
            _publish_multi(store, marker)
        for action in ("pin", "gc", "publish"):
            holder = sqlite3.connect(store.meta_path, timeout=0.1, isolation_level=None)
            try:
                holder.execute("BEGIN IMMEDIATE")
                started = time.monotonic()
                with self.assertRaises(ks.StoreRefusedError) as ctx:
                    if action == "pin":
                        store._pin(None)
                    elif action == "gc":
                        store.gc()
                    else:
                        _publish_multi(store, "contended")
                elapsed = time.monotonic() - started
                self.assertEqual(ctx.exception.message_id, "MSG-KNW-39")
                self.assertEqual(str(ctx.exception), get_message("MSG-KNW-39"))
                self.assertGreaterEqual(elapsed, 0.95 * store.settings.commit_lock_wait_sec)
                self.assertLess(elapsed, 5)
            finally:
                holder.execute("ROLLBACK")
                holder.close()
            if action == "pin":
                session, _ = store._pin(None)
                store._unpin(session)
            elif action == "gc":
                store.gc()
            else:
                _publish_multi(store, "after-contention")

    def _hold_exclusive(self, store: ks.KnowledgeStore) -> sqlite3.Connection:
        holder = sqlite3.connect(store.meta_path, timeout=0.1, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        return holder

    def test_plain_reads_and_helpers_refuse_with_the_busy_message_instead_of_a_raw_error(self) -> None:
        store = self.new_store(replace(self.settings, commit_lock_wait_sec=1))
        _publish_multi(store, "one")
        calls = {
            "active_generation": store.active_generation,
            "generation_ids": store.generation_ids,
            "watermarks": lambda: store.watermarks(1),
            "next_gen_id": store._next_gen_id,
            "pinned_generations": store._pinned_generations,
            "retry_marked_folders": store._retry_marked_folders,
            "finish_orphans": lambda: store._finish_orphans(ks.RecoveryReport(), None),  # type: ignore[arg-type]
            "drop_intent": lambda: store._drop_intent(1),
            "audit_events": store.audit_events,
            "reopen_store": lambda: ks.KnowledgeStore(store.settings),
        }
        for name, call in calls.items():
            holder = self._hold_exclusive(store)
            try:
                started = time.monotonic()
                with self.assertRaises(ks.StoreRefusedError, msg=name) as ctx:
                    call()
                self.assertEqual(ctx.exception.message_id, "MSG-KNW-39", name)
                self.assertGreaterEqual(time.monotonic() - started, 0.95 * store.settings.commit_lock_wait_sec, name)
            finally:
                holder.execute("ROLLBACK")
                holder.close()

    def test_a_refused_unpin_never_hides_the_error_that_ended_the_reader_body(self) -> None:
        store = self.new_store()
        store.publish_items(_batch("one"))
        with mock.patch.object(store, "_unpin", side_effect=ks.StoreRefusedError("MSG-KNW-39")):
            with self.assertRaises(RuntimeError):
                with store.reader():
                    raise RuntimeError("original")
            with self.assertRaises(RuntimeError):
                with store.reader_for(1):
                    raise RuntimeError("original")
        with closing(self.meta()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM reader_pins").fetchone()[0], 2)

    def test_a_refused_unpin_on_an_errored_reader_is_written_to_the_audit_log_without_text(self) -> None:
        store = self.new_store()
        store.publish_items(_batch("one"))
        before = len([e for e in store.audit_events() if e["rule_id"] == "KNW-PIN-02"])
        with mock.patch.object(store, "_unpin", side_effect=ks.StoreRefusedError("MSG-KNW-39")):
            with self.assertRaises(RuntimeError) as ctx:
                with store.reader():
                    raise RuntimeError("original")
        self.assertEqual(str(ctx.exception), "original")
        events = [e for e in store.audit_events() if e["rule_id"] == "KNW-PIN-02"]
        self.assertEqual(len(events), before + 1)
        self.assertEqual(events[-1]["kind"], "knowledge_pin_release_refused")
        self.assertEqual(events[-1]["details"], {"unpin_refused": 1})

    def test_a_refused_unpin_after_a_clean_body_is_still_reported(self) -> None:
        store = self.new_store()
        store.publish_items(_batch("one"))
        with mock.patch.object(store, "_unpin", side_effect=ks.StoreRefusedError("MSG-KNW-39")):
            with self.assertRaises(ks.StoreRefusedError):
                with store.reader():
                    pass


class TestAuditSameTransactionF3(StoreCase):
    @staticmethod
    def _boom() -> None:
        raise RuntimeError("inside the transaction")

    def test_the_audit_chain_is_hosted_in_meta_sqlite(self) -> None:
        self.assertEqual(self.store.audit_store.db_path, self.store.meta_path)
        _publish_multi(self.store, "one")
        self.assertEqual(sorted(p.name for p in self.root.glob("*.sqlite")), ["meta.sqlite"])
        self.assertTrue(self.store.verify_audit_chain())

    def test_a_kill_inside_the_meta_transaction_leaves_neither_the_generation_nor_its_event(self) -> None:
        _publish_multi(self.store, "one")

        def kill() -> None:
            raise ks.SimulatedKill(5)

        self.store.txn_hook = kill
        with self.assertRaises(ks.SimulatedKill):
            _publish_multi(self.store, "two")
        self.store.txn_hook = None
        self.write_stale_lock(_dead_marker())
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(fresh.generation_ids(), [1])
        self.assertEqual(fresh.active_generation(), 1)
        self.assertEqual(report.orphans_deleted, [2])
        published = [e["details"]["gen_id"] for e in fresh.audit_events() if e["kind"] == "knowledge_publish"]
        self.assertEqual(published, [1])
        self.assertTrue(fresh.verify_audit_chain())

    def test_a_failure_inside_the_publish_transaction_records_neither_row_nor_event(self) -> None:
        _publish_multi(self.store, "one")
        self.store.txn_hook = self._boom
        with self.assertRaises(ks.StoreRefusedError) as refused:
            _publish_multi(self.store, "two")
        self.assertIsInstance(refused.exception.__cause__, RuntimeError)
        self.store.txn_hook = None
        self.assertEqual(self.store.generation_ids(), [1])
        self.assertEqual([e["details"]["gen_id"] for e in self.store.audit_events() if e["kind"] == "knowledge_publish"], [1])
        self.assertFalse(self.store.gen_dir(2).exists())

    def test_rollback_and_activate_append_their_event_in_the_same_transaction(self) -> None:
        _publish_multi(self.store, "one")
        _publish_multi(self.store, "two")
        self.store.txn_hook = self._boom
        with self.assertRaises(ks.StoreRefusedError) as refused:
            self.store.rollback()
        self.assertIsInstance(refused.exception.__cause__, RuntimeError)
        self.assertEqual(self.store.active_generation(), 2)
        self.assertNotIn("knowledge_rollback", self.kinds())
        self.store.txn_hook = None
        self.store.rollback()
        self.store.txn_hook = self._boom
        with self.assertRaises(ks.StoreRefusedError) as refused:
            self.store.activate(2)
        self.assertIsInstance(refused.exception.__cause__, RuntimeError)
        self.assertEqual(self.store.active_generation(), 1)
        self.assertNotIn("knowledge_activate", self.kinds())
        self.store.txn_hook = None
        self.assertTrue(self.store.verify_audit_chain())

    def test_gc_marks_the_row_and_appends_its_event_in_one_transaction(self) -> None:
        for n in range(1, 4):
            _publish_multi(self.store, f"g{n}")
        store = self.new_store(settings=replace(self.settings, versions_to_keep=2))
        store.txn_hook = self._boom
        with self.assertRaises(ks.StoreRefusedError) as refused:
            store.gc()
        self.assertIsInstance(refused.exception.__cause__, RuntimeError)
        store.txn_hook = None
        self.assertEqual(store.generation_ids(), [1, 2, 3])
        self.assertNotIn("knowledge_gc_deleted", self.kinds(store))
        self.assertTrue(store.gen_dir(1).is_dir())

    def test_an_orphan_delete_is_recorded_once_with_its_intent_and_finished_by_the_next_recovery(self) -> None:
        _publish_multi(self.store, "one")
        orphan = self.root / "v009"
        orphan.mkdir()
        (orphan / "a.bin").write_bytes(b"1")
        store = self.new_store()
        real = store._remove_tree

        def killed(path: Path) -> None:
            if path.name == "v009":
                raise ks.SimulatedKill(0)
            real(path)

        store._remove_tree = killed  # type: ignore[method-assign]
        with self.assertRaises(ks.SimulatedKill):
            store.recover()
        self.assertEqual(self.kinds(store).count("knowledge_orphan_deleted"), 1)
        self.assertTrue(orphan.is_dir())
        fresh = self.new_store()
        fresh.recover()
        events = [e for e in fresh.audit_events() if e["kind"] == "knowledge_orphan_deleted"]
        self.assertEqual(len(events), 1)
        self.assertFalse(orphan.exists())
        self.assertTrue(fresh.verify_audit_chain())

    def test_append_inside_a_caller_connection_commits_and_rolls_back_with_the_caller(self) -> None:
        from autorag.engine.audit import AuditStore

        audit = AuditStore(self.base / "own_audit.sqlite")
        fields = dict(kind="probe_event", rule_id="PROBE-01", pid=os.getpid(), protocol="SQLITE", remote_ip="127.0.0.1", remote_port=0)
        with closing(sqlite3.connect(audit.db_path, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            audit.append_event(conn, details={"n": 1}, **fields)  # type: ignore[arg-type]
            conn.execute("ROLLBACK")
        with closing(sqlite3.connect(audit.db_path, isolation_level=None)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0], 0)
            conn.execute("BEGIN IMMEDIATE")
            audit.append_event(conn, details={"n": 2}, **fields)  # type: ignore[arg-type]
            audit.append_event(conn, details={"n": 3}, **fields)  # type: ignore[arg-type]
            conn.execute("COMMIT")
        self.assertTrue(audit.verify_chain())
        audit.record_event(details={"n": 4}, **fields)  # type: ignore[arg-type]
        self.assertTrue(audit.verify_chain())


class TestPayloadNamesAndTreeF7(StoreCase):
    def test_nested_payload_files_are_stored_listed_and_verified(self) -> None:
        self.store.publish({"index/part1.bin": b"p1", "index/deep/part2.bin": b"p2", ks.ITEMS_FILE_NAME: _batch("one")})
        self.assertTrue(self.store.verify_generation(1).ok)
        manifest = json.loads((self.store.gen_dir(1) / ks.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertIn("index/deep/part2.bin", manifest["files"])
        with self.store.reader() as rd:
            self.assertEqual(rd.read_file("index/part1.bin"), b"p1")

    def test_a_changed_or_extra_or_missing_nested_file_fails_verification(self) -> None:
        self.store.publish({"index/part1.bin": b"p1", ks.ITEMS_FILE_NAME: _batch("one")})
        nested = self.store.gen_dir(1) / "index" / "part1.bin"
        extra = self.store.gen_dir(1) / "index" / "extra.bin"
        extra.write_bytes(b"x")
        res = self.store.verify_generation(1)
        self.assertFalse(res.ok)
        self.assertIn("index/extra.bin", res.problems)
        extra.unlink()
        nested.write_bytes(b"changed")
        self.assertFalse(self.store.verify_generation(1).ok)
        nested.unlink()
        self.assertFalse(self.store.verify_generation(1).ok)

    def test_unsafe_or_reserved_payload_names_are_refused_before_anything_is_written(self) -> None:
        bad = ["../x.bin", "a/../../x.bin", "/abs.bin", "C:/abs.bin", "C:\\abs.bin", "\\\\host\\share\\x.bin", ks.MANIFEST_NAME,
               ks.MANIFEST_NAME.upper(), "sub/../manifest.json", "", "a//b.bin", "./x.bin"]
        for name in bad:
            with self.subTest(name=name):
                with self.assertRaises(ks.StoreRefusedError) as ctx:
                    self.store.publish({name: b"x", ks.ITEMS_FILE_NAME: _batch("one")})
                self.assertEqual(ctx.exception.message_id, "MSG-KNW-48")
                self.assertEqual(self.store.generation_ids(), [])
                self.assertEqual(self.store.staging_dirs(), [])
                self.assertFalse(self.store.lock_path.exists())
        self.assertFalse((self.root.parent / "x.bin").exists())

    def test_payloads_under_private_temp_folder_are_refused_case_insensitively(self) -> None:
        for name in (".tmp/file.bin", ".TMP/file.bin"):
            with self.subTest(name=name), self.assertRaises(ks.StoreRefusedError):
                self.store.publish({name: b"x", ks.ITEMS_FILE_NAME: _batch("one")})


class TestProbeAndRetryF8F9(StoreCase):
    def test_access_denied_is_cannot_inspect_and_zombie_is_confirmed_dead(self) -> None:
        record = {"pid": 4242, "create_time": 1.0, "boot_time": ks.ProcessProbe().boot_time()}
        with mock.patch.object(psutil, "Process", side_effect=psutil.AccessDenied(pid=4242)):
            with self.assertRaises(ks.ProcessUnreadable):
                ks.ProcessProbe().create_time(4242)
            self.assertFalse(self.new_store()._is_stale(record))
        with mock.patch.object(psutil, "Process", side_effect=psutil.ZombieProcess(pid=4242)):
            self.assertIsNone(ks.ProcessProbe().create_time(4242))
            self.assertTrue(self.new_store()._is_stale(record))

    def _rename_blocked(self, blocked_times: int) -> tuple[ks.KnowledgeStore, dict[str, int]]:
        real = os.replace
        calls = {"v001": 0}

        def flaky(src: object, dst: object) -> None:
            if Path(str(dst)).name == "v001":
                calls["v001"] += 1
                if calls["v001"] <= blocked_times:
                    raise PermissionError("held")
            real(src, dst)  # type: ignore[arg-type]

        return self.new_store(replace_fn=flaky), calls

    def test_a_rename_blocked_exactly_the_retry_count_times_still_succeeds_on_the_extra_attempt(self) -> None:
        count = self.settings.rename_retry_count
        store, calls = self._rename_blocked(count)
        self.assertEqual(store.publish_items(_batch("one")).gen_id, 1)
        self.assertEqual(calls["v001"], count + 1)

    def test_a_rename_blocked_one_time_more_is_refused_after_count_plus_one_attempts(self) -> None:
        count = self.settings.rename_retry_count
        store, calls = self._rename_blocked(count + 1)
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            store.publish_items(_batch("one"))
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-44")
        self.assertEqual(calls["v001"], count + 1)


class TestMessagesAndHelpF6F12(StoreCase):
    def test_the_startup_and_lock_lost_messages_are_plain_and_say_the_right_thing(self) -> None:
        none_usable = get_message("MSG-KNW-46")
        lock_lost = get_message("MSG-KNW-47")
        self.assertNotIn("unchanged", none_usable)
        self.assertNotEqual(lock_lost, get_message("MSG-KNW-39"))
        self.assertNotIn("not started", lock_lost)
        self.assertTrue(get_message("MSG-KNW-48"))

    def test_the_two_borrowed_settings_say_so_in_their_help_text(self) -> None:
        schema = ConfigService()._schema["knowledge"]
        wait_help = str(schema["rename_retry_wait_ms"]["help"]).lower()
        tolerance_help = str(schema["process_time_tolerance_sec"]["help"]).lower()
        self.assertIn("lock", wait_help)
        self.assertIn("unreadable", tolerance_help)
        self.assertEqual(schema["rename_retry_wait_ms"]["help"], schema["rename_retry_wait_ms"]["description"])
        self.assertEqual(schema["process_time_tolerance_sec"]["help"], schema["process_time_tolerance_sec"]["description"])


class TestStoreSettingsInvalidSaveConfigFirst(unittest.TestCase):
    _BAD = (
        ("knowledge", "commit_lock_wait_sec", 0),
        ("knowledge", "commit_lock_wait_sec", 601),
        ("knowledge", "rename_retry_count", 0),
        ("knowledge", "rename_retry_count", 21),
        ("knowledge", "rename_retry_wait_ms", 49),
        ("knowledge", "rename_retry_wait_ms", 5001),
        ("knowledge", "process_time_tolerance_sec", 0),
        ("knowledge", "process_time_tolerance_sec", 61),
        ("knowledge", "rename_retry_count", "many"),
        ("knowledge", "process_time_tolerance_sec", True),
    )

    def test_out_of_range_and_wrong_type_saves_of_the_store_settings_are_refused_naming_the_field(self) -> None:
        from autorag.engine.config import ConfigError

        service = ConfigService()
        for section, key, value in self._BAD:
            with self.subTest(key=key, value=value):
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / "cfg.yaml"
                    with self.assertRaises(ConfigError) as ctx:
                        service.save({section: {key: value}}, target_path=target)
                    self.assertIn(key, str(ctx.exception))
                    self.assertFalse(target.exists())


_HOLDER_CODE = (
    "import sys, time\nfrom pathlib import Path\nfrom autorag.engine import knowledge_store as ks\n"
    "from autorag.testsupport import g3_netguard\n"
    "root, release = sys.argv[1:3]\n"
    "s = ks.StoreSettings(store_folder=root, commit_lock_wait_sec=1, rename_retry_count=3, rename_retry_wait_ms=50,"
    " process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=6)\n"
    "with g3_netguard.sockets_blocked():\n"
    "    store = ks.KnowledgeStore(s)\n"
    "    with store.commit_lock():\n"
    "        print('HELD', flush=True)\n"
    "        t = time.time()\n"
    "        while not Path(release).exists() and time.time() - t < 120:\n            time.sleep(0.05)\n"
)

_REACQUIRE_CODE = (
    "import sys\nfrom autorag.engine import knowledge_store as ks\n"
    "root = sys.argv[1]\n"
    "s = ks.StoreSettings(store_folder=root, commit_lock_wait_sec=1, rename_retry_count=3, rename_retry_wait_ms=10,"
    " process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=6)\n"
    "with ks.KnowledgeStore(s).commit_lock(): print('ACQUIRED', flush=True)\n"
)


class TestKernelLockR1(StoreCase):
    """R-S3-1: the OS file lock is the only authority for who holds the commit lock."""

    def _spawn_holder(self) -> subprocess.Popen:
        release = self.base / "release"
        proc = subprocess.Popen(
            [sys.executable, "-c", _HOLDER_CODE, str(self.root), str(release)],
            stdout=subprocess.PIPE, text=True, cwd=str(_REPO),
        )
        self.addCleanup(proc.stdout.close)  # type: ignore[union-attr]
        self.addCleanup(self._stop, proc, release)
        self.assertEqual(proc.stdout.readline().strip(), "HELD")  # type: ignore[union-attr]
        return proc

    @staticmethod
    def _stop(proc: subprocess.Popen, release: Path) -> None:
        release.write_text("done")
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def test_a_live_holder_whose_record_looks_dead_is_never_taken_over(self) -> None:
        self._spawn_holder()
        blind = self.new_store(probe=FakeProbe(psutil.boot_time(), {}))
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            with blind.commit_lock():
                self.fail("two holders")
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-39")
        self.assertNotIn("knowledge_lock_takeover", self.kinds())

    def test_a_holder_killed_while_holding_never_blocks_the_next_starter(self) -> None:
        self.use_product_lock_wait()
        proc = self._spawn_holder()
        proc.kill()
        proc.wait()
        started = time.monotonic()
        with self.store.commit_lock():
            pass
        self.assertLess(time.monotonic() - started, self.settings.commit_lock_wait_sec)
        self.assertIn("knowledge_lock_takeover", self.kinds())
        self.assertIsNone(self.store.lock_holder())

    def test_release_while_another_starter_waits_leaves_no_lock_and_no_parked_file(self) -> None:
        waiter = self.new_store(probe=_FlakyFirstProbe())
        with self.store.commit_lock():
            self.assertIsNone(waiter._try_lock())
        self.assertIsNone(self.store.lock_holder())
        self.assertEqual(list(self.root.glob(ks.LOCK_FILE_NAME + ".*")), [])
        with self.new_store().commit_lock():
            pass

    def test_many_threads_never_hold_the_lock_together(self) -> None:
        guard = threading.Lock()
        state = {"now": 0, "max": 0, "entries": 0}
        errors: list[str] = []
        settings = replace(self.settings, commit_lock_wait_sec=60, rename_retry_wait_ms=20)

        def work() -> None:
            store = ks.KnowledgeStore(settings)
            for _ in range(5):
                try:
                    with store.commit_lock():
                        with guard:
                            state["now"] += 1
                            state["entries"] += 1
                            state["max"] = max(state["max"], state["now"])
                        time.sleep(0.01)
                        with guard:
                            state["now"] -= 1
                except Exception as exc:  # noqa: BLE001
                    errors.append(repr(exc))

        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual((state["max"], state["entries"]), (1, 20))

    def test_the_holder_record_is_visible_while_held_and_gone_after_release(self) -> None:
        with self.store.commit_lock():
            rec = self.store.lock_holder()
            assert rec is not None
            self.assertEqual(rec["pid"], os.getpid())
        self.assertIsNone(self.store.lock_holder())

    def _assert_lock_reacquirable_after_failed_takeover(self, previous: dict[str, object], *, audit_fails: bool) -> None:
        self.store.lock_path.write_text(json.dumps(previous), encoding="utf-8")
        if audit_fails:
            with mock.patch.object(self.store, "_audit", side_effect=OSError("audit unavailable")):
                with self.assertRaisesRegex(OSError, "audit unavailable"):
                    self.store._try_lock()
        else:
            with self.assertRaises(ValueError):
                self.store._try_lock()

        other = self.new_store()
        held = other._try_lock()
        self.assertIsNotNone(held, "failed acquisition must release its OS lock")
        assert held is not None
        other._release_lock(held)

        child = subprocess.run(
            [sys.executable, "-c", _REACQUIRE_CODE, str(self.root)],
            cwd=str(_REPO), capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertIn("ACQUIRED", child.stdout)

    def test_a_takeover_audit_failure_releases_lock_for_other_store_and_process(self) -> None:
        self._assert_lock_reacquirable_after_failed_takeover(
            {"pid": 999999999, "create_time": 1.0, "boot_time": 1.0}, audit_fails=True,
        )

    def test_a_malformed_holder_pid_releases_lock_for_other_store_and_process(self) -> None:
        self._assert_lock_reacquirable_after_failed_takeover({"pid": "bad"}, audit_fails=False)


class TestPinLivenessR2(StoreCase):
    class _Unreadable(ks.ProcessProbe):
        def create_time(self, pid: int) -> float | None:
            raise ks.ProcessUnreadable(pid)

    def test_the_probe_tells_dead_from_cannot_inspect(self) -> None:
        with mock.patch.object(psutil, "Process", side_effect=psutil.AccessDenied(pid=4242)):
            with self.assertRaises(ks.ProcessUnreadable):
                ks.ProcessProbe().create_time(4242)
        for error in (psutil.NoSuchProcess(pid=4242), psutil.ZombieProcess(pid=4242)):
            with mock.patch.object(psutil, "Process", side_effect=error):
                self.assertIsNone(ks.ProcessProbe().create_time(4242))

    def test_cannot_inspect_is_not_stale(self) -> None:
        store = self.new_store(probe=self._Unreadable())
        record = {"pid": 4242, "create_time": 1.0, "boot_time": ks.ProcessProbe().boot_time()}
        self.assertFalse(store._is_stale(record))
        self.assertEqual(store._liveness(record), "unknown")

    def test_a_pin_of_a_process_that_cannot_be_inspected_survives_gc_and_recover(self) -> None:
        for n in range(1, 5):
            _publish_multi(self.store, f"g{n}")
        own = self.store._own_record()
        with closing(self.meta()) as conn:
            conn.execute(
                "INSERT INTO reader_pins(gen_id, session_id, pid, create_time, boot_time, pinned_at) VALUES (1, 'blind', ?, ?, ?, 't')",
                (own["pid"], own["create_time"], own["boot_time"]),
            )
            conn.commit()
        store = self.new_store(settings=replace(self.settings, versions_to_keep=2), probe=self._Unreadable())
        self.assertEqual(store.gc(), [2])
        self.assertTrue(store.gen_dir(1).is_dir())
        self.assertEqual(store.recover().pins_cleared, 0)
        with closing(self.meta()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM reader_pins WHERE session_id='blind'").fetchone()[0], 1)
        self.assertNotIn("knowledge_pin_cleared", self.kinds(store))


class TestOrphanIntentR3(StoreCase):
    def _orphan(self) -> Path:
        _publish_multi(self.store, "one")
        orphan = self.root / "v009"
        orphan.mkdir()
        (orphan / "a.bin").write_bytes(b"1")
        (orphan / "b.bin").write_bytes(b"2")
        return orphan

    def _events(self, store: ks.KnowledgeStore) -> list[dict]:
        return [e for e in store.audit_events() if e["kind"] == "knowledge_orphan_deleted"]

    def _intents(self) -> int:
        with closing(self.meta()) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM orphan_intents").fetchone()[0])

    def test_a_kill_before_the_delete_leaves_the_event_and_the_next_recovery_finishes_it(self) -> None:
        orphan = self._orphan()
        store = self.new_store()

        def killed(path: Path) -> None:
            raise ks.SimulatedKill(0)

        store._remove_tree = killed  # type: ignore[method-assign]
        with self.assertRaises(ks.SimulatedKill):
            store.recover()
        self.assertTrue(orphan.is_dir())
        self.assertEqual(len(self._events(store)), 1)
        self.assertEqual(self._intents(), 1)
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(report.orphans_deleted, [9])
        self.assertFalse(orphan.exists())
        self.assertEqual(len(self._events(fresh)), 1)
        self.assertEqual(self._intents(), 0)
        self.assertTrue(fresh.verify_audit_chain())

    def test_a_kill_right_after_the_delete_still_leaves_exactly_one_event(self) -> None:
        orphan = self._orphan()
        store = self.new_store()
        real = store._remove_tree

        def killed_after(path: Path) -> None:
            real(path)
            raise ks.SimulatedKill(0)

        store._remove_tree = killed_after  # type: ignore[method-assign]
        with self.assertRaises(ks.SimulatedKill):
            store.recover()
        self.assertFalse(orphan.exists())
        self.assertEqual(len(self._events(store)), 1)
        fresh = self.new_store()
        report = fresh.recover()
        self.assertEqual(report.orphans_deleted, [])
        self.assertEqual(len(self._events(fresh)), 1)
        self.assertEqual(self._intents(), 0)
        self.assertEqual(_publish_multi(fresh, "two").gen_id, 2)
        self.assertTrue(fresh.verify_audit_chain())


class TestTempNamesR4(StoreCase):
    def test_a_payload_named_like_the_manifest_temp_file_publishes_and_verifies(self) -> None:
        self.store.publish({"manifest.json.tmp": b"x", ks.ITEMS_FILE_NAME: _batch("one")})
        self.assertTrue(self.store.verify_generation(1).ok)
        with self.store.reader() as rd:
            self.assertEqual(rd.read_file("manifest.json.tmp"), b"x")

    def test_a_payload_and_the_same_name_plus_tmp_both_survive_in_either_order(self) -> None:
        self.store.publish({"part.tmp": b"A", "part": b"B"})
        self.store.publish({"part": b"B", "part.tmp": b"A"})
        for gen_id in (1, 2):
            self.assertTrue(self.store.verify_generation(gen_id).ok)
            with self.store.reader_for(gen_id) as rd:
                self.assertEqual((rd.read_file("part"), rd.read_file("part.tmp")), (b"B", b"A"))

    def test_temp_writes_live_outside_the_generation_and_are_cleaned_by_recovery(self) -> None:
        _publish_multi(self.store, "one")

        def hook(step: int) -> None:
            if step == 2:
                temp = self.store.staging_root / ".tmp"
                temp.mkdir(parents=True, exist_ok=True)
                (temp / "left.bin").write_bytes(b"x")
                raise ks.SimulatedKill(2)

        self.store.kill_hook = hook
        with self.assertRaises(ks.SimulatedKill):
            _publish_multi(self.store, "two")
        self.store.kill_hook = None
        self.assertEqual(len(self.store.staging_dirs()), 1)
        report = self.new_store().recover()
        self.assertEqual(report.staging_deleted, 1)
        self.assertFalse(self.store.staging_root.exists())


class TestVerifyBeforeActivationAndMessages(StoreCase):
    def test_publish_verifies_the_renamed_folder_before_the_meta_commit(self) -> None:
        _publish_multi(self.store, "one")

        def corrupting(src: object, dst: object) -> None:
            os.replace(src, dst)  # type: ignore[arg-type]
            if Path(str(dst)).name == "v002":
                (Path(str(dst)) / "a.bin").write_bytes(b"corrupt")

        store = self.new_store(replace_fn=corrupting)
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            _publish_multi(store, "two")
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-40")
        self.assertEqual(store.generation_ids(), [1])
        self.assertEqual(store.active_generation(), 1)
        self.assertFalse(store.gen_dir(2).exists())

    def test_the_none_usable_message_does_not_promise_that_nothing_was_deleted(self) -> None:
        text = get_message("MSG-KNW-46").lower()
        self.assertNotIn("nothing was changed", text)
        self.assertNotIn("deleted", text)

    def test_invalid_saves_of_versions_to_keep_and_max_build_hours_are_refused(self) -> None:
        from autorag.engine.config import ConfigError

        service = ConfigService()
        for section, key, value in (
            ("knowledge", "versions_to_keep", 1),
            ("knowledge", "versions_to_keep", 61),
            ("knowledge", "versions_to_keep", "ten"),
            ("auto_build", "max_build_hours", 0),
            ("auto_build", "max_build_hours", 73),
            ("auto_build", "max_build_hours", True),
        ):
            with self.subTest(key=key, value=value):
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / "cfg.yaml"
                    with self.assertRaises(ConfigError) as ctx:
                        service.save({section: {key: value}}, target_path=target)
                    self.assertIn(key, str(ctx.exception))
                    self.assertFalse(target.exists())


class TestLayoutConstantsBlock(unittest.TestCase):
    _MARK = "internal layout constants (PUBLICATION_CONTRACT §1–2 format; not admin settings, OWN-10 n/a)"
    _NAMES = ('"staging"', '"manifest.json"', '"meta.sqlite"', '"meta.commit.lock"', '"items.json"', '".tmp"', '"v{:03d}"')

    def test_the_on_disk_names_appear_only_in_one_marked_block(self) -> None:
        lines = (_ENGINE / "knowledge_store.py").read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines) if self._MARK in line)
        end = next(i for i in range(start, len(lines)) if not lines[i].strip())
        inside = "\n".join(lines[start:end])
        outside = "\n".join(lines[:start] + lines[end:])
        for name in self._NAMES:
            with self.subTest(name=name):
                self.assertEqual(inside.count(name), 1)
                self.assertNotIn(name, outside)
        self.assertNotIn("audit.sqlite", outside + inside)


class TestOwnerBoundaryStoreR9(StoreCase):
    """Round 4e fix 2: no owner-reachable store entry lets a raw error text out; the original is chained for logs only."""

    HIDDEN = "store_costs"

    def _stored_doc(self, **over: object) -> dict[str, object]:
        doc: dict[str, object] = dict(
            item_id="bad", kind="metric", subject=self.HIDDEN, authority="installed_pack", owner="system", traceable=False,
            effective_from="2026-06-01", effective_to="2026-01-01",
        )
        doc.update(over)
        return doc

    def _assert_safe(self, ctx: object, cause: type[BaseException] | None = None) -> None:
        exc = ctx.exception  # type: ignore[attr-defined]
        self.assertIsInstance(exc, ks.StoreRefusedError)
        self.assertNotIn(self.HIDDEN, str(exc).lower())
        if cause is not None:
            self.assertIsInstance(exc.__cause__, cause)

    def test_rr1_a_stored_item_that_fails_validation_is_a_fixed_refusal_with_no_subject(self) -> None:
        reader = ks.Reader(None, 1)  # type: ignore[arg-type]
        store = object.__new__(ks.KnowledgeStore)

        def active_read(*args: object, **kwargs: object) -> object:
            return reader.read_items()

        with mock.patch.object(reader, "read_file", return_value=json.dumps([self._stored_doc()]).encode()), mock.patch.object(
            store, "publish", side_effect=active_read
        ):
            with self.assertRaises(Exception) as ctx:
                store.publish_items([], hidden_names={self.HIDDEN})
        self._assert_safe(ctx)
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-51")  # type: ignore[attr-defined]
        self.assertEqual(str(ctx.exception), get_message("MSG-KNW-51"))

    def test_a_stored_file_that_is_not_readable_json_or_not_text_is_the_same_fixed_refusal(self) -> None:
        reader = ks.Reader(None, 1)  # type: ignore[arg-type]
        for blob in (b"{not json " + self.HIDDEN.encode(), b"\xff\xfe" + self.HIDDEN.encode(), b'[{"item_id": 1, "subject": "store_costs"}]'):
            with self.subTest(blob=blob):
                with mock.patch.object(reader, "read_file", return_value=blob):
                    with self.assertRaises(ks.StoreRefusedError) as ctx:
                        reader.read_items()
                self.assertEqual(str(ctx.exception), get_message("MSG-KNW-51"))
                self.assertIsNotNone(ctx.exception.__cause__)

    def test_an_unreadable_stored_file_is_a_fixed_refusal_too(self) -> None:
        reader = ks.Reader(None, 1)  # type: ignore[arg-type]
        with mock.patch.object(reader, "read_file", side_effect=PermissionError(13, "denied", f"{self.HIDDEN}/items.json")):
            with self.assertRaises(ks.StoreRefusedError) as ctx:
                reader.read_items()
        self._assert_safe(ctx, PermissionError)

    def test_a_real_publish_over_a_damaged_stored_item_refuses_without_the_subject(self) -> None:
        self.store.publish_items(_batch("one"))
        path = self.store.gen_dir(1) / ks.ITEMS_FILE_NAME
        docs = json.loads(path.read_text(encoding="utf-8"))
        docs[0]["subject"] = self.HIDDEN
        docs[0]["effective_from"] = "2026-06-01"
        docs[0]["effective_to"] = "2026-01-01"
        path.write_text(json.dumps(docs), encoding="utf-8")
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store.publish_items(_batch("two"), hidden_names={self.HIDDEN})
        self._assert_safe(ctx)
        self.assertEqual(self.store.generation_ids(), [1])

    def test_every_store_entry_turns_an_unexpected_error_into_a_fixed_refusal(self) -> None:
        for marker in ("one", "two", "three", "four"):
            self.store.publish_items(_batch(marker))
        boom = RuntimeError(f"{self.HIDDEN} exploded at C:/{self.HIDDEN}/meta.sqlite")
        small = self.new_store(settings=replace(self.settings, versions_to_keep=1))
        entries: dict[str, tuple[ks.KnowledgeStore, str, Callable[[ks.KnowledgeStore], object]]] = {
            "publish_items": (self.store, "_next_gen_id", lambda s: s.publish_items(_batch("x"), hidden_names={self.HIDDEN})),
            "publish": (self.store, "_next_gen_id", lambda s: s.publish({"a.bin": b"x"})),
            "rollback": (self.store, "generation_ids", lambda s: s.rollback()),
            "activate": (self.store, "generation_ids", lambda s: s.activate(1)),
            "gc": (small, "_clear_stale_pins", lambda s: s.gc()),
            "recover": (self.store, "_clear_stale_pins", lambda s: s.recover()),
            "reader": (self.store, "_pin", lambda s: s.reader().__enter__()),
            "reader_for": (self.store, "_pin", lambda s: s.reader_for(1).__enter__()),
        }
        for name, (store, target, call) in entries.items():
            with self.subTest(entry=name):
                with mock.patch.object(store, target, side_effect=boom):
                    with self.assertRaises(ks.StoreRefusedError) as ctx:
                        call(store)
                self._assert_safe(ctx, RuntimeError)
                self.assertEqual(str(ctx.exception), get_message("MSG-KNW-52"))

    def test_a_refusal_the_store_already_made_passes_through_unchanged(self) -> None:
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store.rollback()
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-06")

    def test_an_error_raised_by_the_caller_inside_the_reader_body_is_not_rewritten(self) -> None:
        self.store.publish_items(_batch("one"))
        with self.assertRaises(RuntimeError):
            with self.store.reader():
                raise RuntimeError(self.HIDDEN)

    def test_a_clash_found_while_carrying_items_is_still_the_id_refusal_with_the_id_hidden(self) -> None:
        admin = _item("a", "x", item_id="Edit-store_costs")
        admin = admin.model_copy(update={"owner": "admin"})
        self.store.publish_items([admin])
        with self.assertRaises(ks.StoreRefusedError) as ctx:
            self.store.publish_items([_item("a", "y", item_id="Edit-store_costs")], hidden_names={self.HIDDEN})
        self.assertEqual(ctx.exception.message_id, "MSG-KNW-49")
        self.assertNotIn(self.HIDDEN, str(ctx.exception))


class TestGuardsAndScans(unittest.TestCase):
    def test_socket_guard_blocks_connections_in_these_tests(self) -> None:
        import socket

        with self.assertRaises(g3_netguard.NetworkBlockedError):
            socket.create_connection(("127.0.0.1", 9))

    def test_the_store_module_passes_the_literal_scan_and_the_core_purity_scan(self) -> None:
        from autorag.engine.pack_validator import validate_pack

        terms = set(test_core_purity.FIXED_WFM_TERMS)
        wfm = validate_pack(test_core_purity.PACKS_DIR / "contact_center_wfm")
        forbidden = {t.lower() for t in terms | set(wfm.declared_terms)} - set(test_core_purity.LAYER_1_CORE_VOCAB)
        path = _ENGINE / "knowledge_store.py"
        self.assertTrue(path.is_file())
        self.assertEqual(test_literal_scan.scan_python_file(path), [])
        self.assertEqual(test_core_purity.scan_python_file_for_purity(path, forbidden), [])

    def test_the_store_module_opens_no_network_and_adds_no_dependency(self) -> None:
        source = (_ENGINE / "knowledge_store.py").read_text(encoding="utf-8")
        for banned in ("import socket", "urllib", "requests", "http.client"):
            self.assertNotIn(banned, source)

    def test_every_new_message_id_exists_in_the_strings_file(self) -> None:
        for n in (6, 7, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 50, 55):
            self.assertTrue(get_message(f"MSG-KNW-{n:02d}", **{"reason": "r", "store_version": "v", "generation": "1", "item_id": "item"}))


class TestS5aStoreBoundaryRegressions(unittest.TestCase):
    def test_constructor_and_reader_entries_hide_raw_errors(self) -> None:
        failure = PermissionError(13, "denied", "store_costs/knowledge_store")
        with mock.patch.object(ks, "resolve_store_root", return_value=Path("store_costs")), \
                mock.patch.object(Path, "mkdir", side_effect=failure):
            with self.assertRaises(ks.StoreRefusedError) as caught:
                ks.KnowledgeStore(_settings(Path("store_costs")))
        self.assertNotIn("store_costs", str(caught.exception).lower())
        self.assertIs(caught.exception.__cause__, failure)

        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))
            metadata_failure = RuntimeError("store_costs metadata failed")
            with mock.patch.object(store, "_conn", side_effect=metadata_failure):
                with self.assertRaises(ks.StoreRefusedError) as caught:
                    store.active_generation()
            self.assertNotIn("store_costs", str(caught.exception).lower())
            self.assertIs(caught.exception.__cause__, metadata_failure)

        reader = ks.Reader(type("S", (), {"gen_dir": lambda _self, _gen: Path("store_costs")})(), 1)
        with mock.patch.object(Path, "read_bytes", side_effect=failure):
            with self.assertRaises(ks.StoreRefusedError) as caught:
                reader.read_file(ks.ITEMS_FILE_NAME)
        self.assertNotIn("store_costs", str(caught.exception).lower())
        self.assertIs(caught.exception.__cause__, failure)

    def test_cleanup_audit_failure_preserves_original_body_error_and_reader_refusal(self) -> None:
        store = object.__new__(ks.KnowledgeStore)
        original = RuntimeError("original caller failure")
        audit_failure = RuntimeError("store_costs audit database failed")
        with mock.patch.object(store, "_pin", return_value=("session", 1)), \
                mock.patch.object(store, "_unpin", side_effect=ks.StoreRefusedError("MSG-KNW-39")), \
                mock.patch.object(store, "_audit", side_effect=audit_failure):
            with self.assertRaises(RuntimeError) as caught:
                with store.reader():
                    raise original
        self.assertIs(caught.exception, original)

        reader = ks.Reader(None, 1)
        original_refusal = ks.StoreRefusedError("MSG-KNW-39")
        with mock.patch.object(reader, "read_file", side_effect=original_refusal):
            with self.assertRaises(ks.StoreRefusedError) as caught:
                reader.read_items()
        self.assertIs(caught.exception, original_refusal)

    def test_each_metadata_reader_converts_injected_failures_to_fixed_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))
            for name in ("audit_events", "verify_audit_chain", "active_generation", "generation_ids", "watermarks",
                         "verify_generation", "staging_dirs", "lock_holder"):
                with self.subTest(reader=name):
                    dependency_failure = RuntimeError("store_costs injected failure")
                    if name in {"active_generation", "generation_ids", "watermarks", "verify_generation"}:
                        injected = mock.patch.object(store, "_conn", side_effect=dependency_failure)
                    elif name == "audit_events":
                        injected = mock.patch.object(ks.sqlite3, "connect", side_effect=dependency_failure)
                    elif name == "verify_audit_chain":
                        injected = mock.patch.object(store.audit_store, "verify_chain", side_effect=dependency_failure)
                    elif name == "staging_dirs":
                        with mock.patch.object(Path, "is_dir", return_value=True), mock.patch.object(Path, "iterdir", side_effect=dependency_failure):
                            with self.assertRaises(ks.StoreRefusedError) as caught:
                                store.staging_dirs()
                        self.assertNotIn("store_costs", str(caught.exception).lower())
                        self.assertIs(caught.exception.__cause__, dependency_failure)
                        continue
                    else:
                        injected = mock.patch.object(store, "_read_record", side_effect=dependency_failure)
                    with injected:
                        with self.assertRaises(ks.StoreRefusedError) as caught:
                            getattr(store, name)(1) if name in {"watermarks", "verify_generation"} else getattr(store, name)()
                    self.assertNotIn("store_costs", str(caught.exception).lower())
                    self.assertIs(caught.exception.__cause__, dependency_failure)

    def test_retry_after_committed_lock_cleanup_failure_does_not_duplicate_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))
            item = _item("subject", "retry", item_id="retry-id")
            release = store._release_lock
            calls = {"n": 0}

            def fail_once(held: ks._HeldLock) -> None:
                calls["n"] += 1
                if calls["n"] == 1:
                    release(held)
                    raise RuntimeError("lock cleanup failed")
                release(held)

            with mock.patch.object(store, "_release_lock", side_effect=fail_once):
                with self.assertRaises(ks.StoreRefusedError) as caught:
                    store.publish_items([item])
                self.assertEqual(caught.exception.message_id, "MSG-KNW-55")
                self.assertEqual(store.active_generation(), 1)
                self.assertEqual(store.publish_items([item]).gen_id, 1)
                self.assertEqual(store.generation_ids(), [1])

    def test_precommit_lock_cleanup_failure_preserves_owner_refusal_and_audits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))
            release = store._release_lock

            def fail_after_release(held: ks._HeldLock) -> None:
                release(held)
                raise RuntimeError("cleanup detail must not replace refusal")

            item = _item("subject", "duplicate", item_id="dup")
            with mock.patch.object(store, "_release_lock", side_effect=fail_after_release):
                with self.assertRaises(ks.StoreRefusedError) as caught:
                    store.publish_items([item, item])
            self.assertEqual(caught.exception.message_id, "MSG-KNW-50")
            event = [e for e in store.audit_events() if e["kind"] == "knowledge_lock_cleanup_failed"][-1]
            self.assertEqual(event["rule_id"], "KNW-LOCK-CLEANUP-01")
            self.assertEqual(event["details"]["committed"], False)
            self.assertEqual(event["details"]["error_type"], "RuntimeError")

    def test_postcommit_body_error_with_successful_cleanup_reports_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))

            def fail_after_commit(step: int) -> None:
                if step == ks._STEP_META:
                    raise RuntimeError("post-commit hook error")

            store.kill_hook = fail_after_commit
            with self.assertRaises(ks.StoreRefusedError) as caught:
                store.publish_items([_item("subject", "after", item_id="after")])
            store.kill_hook = None
            self.assertEqual(caught.exception.message_id, "MSG-KNW-55")
            self.assertEqual(store.active_generation(), 1)

    def test_rollback_and_activate_cleanup_failures_report_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))
            store.publish_items([_item("subject", "one", item_id="same")])
            store.publish_items([_item("subject", "two", item_id="same")])
            release = store._release_lock

            def fail_after_release(held: ks._HeldLock) -> None:
                release(held)
                raise RuntimeError("cleanup")

            for action, expected_active in ((store.rollback, 1), (lambda: store.activate(2), 2)):
                with mock.patch.object(store, "_release_lock", side_effect=fail_after_release):
                    with self.assertRaises(ks.StoreRefusedError) as caught:
                        action()
                self.assertEqual(caught.exception.message_id, "MSG-KNW-55")
                self.assertEqual(store.active_generation(), expected_active)

    def test_identical_republish_returns_existing_generation_and_writes_no_change_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(_settings(Path(tmp)))
            item = _item("subject", "same", item_id="same")
            first = store.publish_items([item])
            before = len([e for e in store.audit_events() if e["kind"] == "knowledge_publish_no_change"])
            second = store.publish_items([item])
            events = [e for e in store.audit_events() if e["kind"] == "knowledge_publish_no_change"]
            self.assertEqual(second.gen_id, first.gen_id)
            self.assertEqual(store.generation_ids(), [first.gen_id])
            self.assertEqual(len(events), before + 1)
            self.assertEqual(events[-1]["details"]["gen_id"], first.gen_id)


if __name__ == "__main__":
    unittest.main()
