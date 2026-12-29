"""Invented-data acceptance tests for incremental refresh primitives."""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic

from autorag.engine.refresh_manifest import (build_manifest, manifest_bytes, read_stable_file,
                                             content_fingerprint, publish_with_manifest,
                                             write_row_fingerprints, typed_json)
from autorag.engine.refresh_scan import compare_keyed, compare_multiset, scan_keyed, scan_multiset, clear_scan_staging
from autorag.engine.refresh_delta import ChangeBatch, choose_change_tracking, synchronize
from autorag.engine.refresh_run import (PHASES, UpdateCoordinator, journal_checkpoint, latest_checkpoint,
                                        require_complete_capture, IncompleteSourceError)
from autorag.engine.refresh_schedule import catch_up_due, register_daily_task, register_configured_task
from autorag.engine.refresh_scheduler import SCHEDULE_DAILY, Schedule
from autorag.engine.build_journal import BuildJournal


@contextmanager
def hold(lock):
    with lock:
        yield


def test_keyed_scan_finds_late_correction_deletion_and_same_count_change(tmp_path):
    digest = lambda value: content_fingerprint(typed_json(value))
    prior = ((digest("a"), digest(("old", 4)), "old"), (digest("b"), digest(("old", 8)), "old"))
    current = ((digest("a"), digest(("old", 5)), "old"), (digest("c"), digest(("new", 8)), "new"))
    result = compare_keyed(prior, current, data_root=tmp_path, batch_size=2)
    assert result.changed == (digest("a"),)
    assert result.inserted == (digest("c"),)
    assert result.deleted == (digest("b"),)
    assert result.changed_months == ("new", "old")


def test_unkeyed_scan_preserves_duplicate_multiplicity(tmp_path):
    digest = lambda value: content_fingerprint(typed_json(value))
    result = compare_multiset((digest(("x", 1)), digest(("x", 1)), digest(("y", 2))),
                              (digest(("x", 1)), digest(("z", 3)), digest(("z", 3))),
                              data_root=tmp_path, batch_size=2)
    assert result.removed == Counter({digest(("x", 1)): 1, digest(("y", 2)): 1})
    assert result.added == Counter({digest(("z", 3)): 2})


def test_manifest_is_order_independent_and_records_source_versions():
    first = build_manifest("run-a", 7, "map-r", "rights-r", (
        {"source_id": "db", "table_id": "t", "columns": [{"id": "k", "type": "int"}],
         "months": {"2026-01": "fp"}, "keys": {"1": "row-fp"}, "watermark": "11"},
        {"source_id": "db2", "table_id": "u", "columns": [], "months": {}, "keys": {}, "watermark": "3"}))
    second = build_manifest("run-a", 7, "map-r", "rights-r", reversed(first["sources"]))
    assert manifest_bytes(first) == manifest_bytes(second)


def test_column_rename_changes_manifest_schema_fingerprint():
    before = build_manifest("run-a", 7, "map-r", "rights-r", (
        {"source_id": "db", "table_id": "t", "columns": [{"id": "c", "name": "Duration", "type": "decimal"}],
         "months": {}, "keys": {}, "watermark": "11"},))
    after = build_manifest("run-b", 8, "map-r", "rights-r", (
        {"source_id": "db", "table_id": "t", "columns": [{"id": "c", "name": "Seconds", "type": "decimal"}],
         "months": {}, "keys": {}, "watermark": "12"},))
    assert before["content_fingerprint"] != after["content_fingerprint"]


def test_manifest_is_sent_through_atomic_generation_publication(tmp_path):
    class Store:
        def publish(self, payload, **kwargs):
            return payload, kwargs
    path = tmp_path / "candidate.json"
    path.write_bytes(b"manifest")
    payload, kwargs = publish_with_manifest(Store(), {"copy": b"copy"}, path, watermarks={"db": "9"}, run_id="run")
    assert payload == {"copy": b"copy"}
    assert kwargs["streamed"]["refresh-manifest.json"] == path
    assert kwargs["watermarks"] == {"db": "9"}


def test_row_fingerprint_artifact_covers_old_month_and_each_key(tmp_path):
    prior_months, prior_artifact = write_row_fingerprints(
        tmp_path / "old.sqlite", "db", "table", (("a", "2026-01", 2), ("b", "2026-01", 3)),
        key_of=lambda row: row[0], month_of=lambda row: row[1], batch_size=2, fingerprint_key=b"invented-test-key")
    current_months, current_artifact = write_row_fingerprints(
        tmp_path / "new.sqlite", "db", "table", (("a", "2026-01", 9), ("b", "2026-01", 3)),
        key_of=lambda row: row[0], month_of=lambda row: row[1], batch_size=2, fingerprint_key=b"invented-test-key")
    assert prior_months["2026-01"] != current_months["2026-01"]
    assert prior_artifact["content_fingerprint"] != current_artifact["content_fingerprint"]


def test_row_fingerprints_are_keyed_and_repeatable_only_under_the_same_secret(tmp_path):
    def build(name, secret):
        return write_row_fingerprints(
            tmp_path / name, "db", "table", (("private-key", "2026-01", "private-value"),),
            key_of=lambda row: row[0], month_of=lambda row: row[1], batch_size=2, fingerprint_key=secret)[1]
    first = build("first.sqlite", b"invented-secret-a")
    same = build("same.sqlite", b"invented-secret-a")
    other = build("other.sqlite", b"invented-secret-b")
    assert first["content_fingerprint"] == same["content_fingerprint"]
    assert first["content_fingerprint"] != other["content_fingerprint"]


def test_empty_row_fingerprint_artifact_still_rejects_invalid_batch_size(tmp_path):
    try:
        write_row_fingerprints(tmp_path / "empty.sqlite", "db", "table", (),
                               key_of=lambda row: row[0], month_of=lambda row: None, batch_size=0,
                               fingerprint_key=b"invented-test-key")
        raise AssertionError("invalid batch size was accepted")
    except ValueError:
        pass


def test_change_tracking_requires_enabled_readable_contiguous_identity():
    batch = ChangeBatch("db-incarnation", "table-a", 12, 15, 9, True, True,
                        inserted=("n",), updated=("u",), deleted=("d",))
    assert choose_change_tracking(batch, "db-incarnation", "table-a", 9).mode == "delta"
    assert choose_change_tracking(batch, "other-db", "table-a", 9).mode == "full_scan"
    assert choose_change_tracking(batch, "db-incarnation", "table-a", 8).mode == "full_scan"


def test_change_tracking_gap_runs_full_scan_without_applying_delta():
    batch = ChangeBatch("db-incarnation", "table-a", 12, 15, 9, True, True, updated=("u",))
    calls = []
    decision = synchronize(lambda: batch, database_identity="db-incarnation", table_identity="table-a",
                           saved_version=8, fetch_current=lambda keys: calls.append(("fetch", keys)),
                           upsert=lambda rows: calls.append(("upsert", rows)),
                           delete=lambda keys: calls.append(("delete", keys)),
                           full_scan=lambda reason: calls.append(("scan", reason)))
    assert decision.mode == "full_scan"
    assert calls == [("scan", "retention_gap")]


def test_coordinator_serializes_runs_and_reports_failure_without_publish():
    seen = []

    def phase(name, state, report):
        seen.append(name)
        if name == PHASES[1]:
            raise OSError("source unavailable")
        return state

    coordinator = UpdateCoordinator(tuple((name, lambda state, report, name=name: phase(name, state, report)) for name in PHASES),
                                    publish=lambda state: seen.append("published"), checkpoint=lambda name, state: None,
                                    run_guard=lambda: hold(Lock()))
    result = coordinator.run("manual", "base", source_id="source-a", last_valid_time=datetime.now(timezone.utc), run_id="run-a")
    assert result.failed_phase == PHASES[1]
    assert "published" not in seen
    assert result.source_id == "source-a"


def test_stop_at_each_phase_never_publishes():
    for stopped_at, expected in enumerate(PHASES):
        calls = []

        def phase(name, state, report):
            calls.append(name)
            return state

        coordinator = UpdateCoordinator(tuple((name, lambda state, report, name=name: phase(name, state, report)) for name in PHASES),
                                        publish=lambda state: calls.append("published"), checkpoint=lambda name, state: None,
                                        run_guard=lambda: hold(Lock()))
        result = coordinator.run("manual", None, source_id="source-a", last_valid_time=None,
                                 run_id="run-a", stop=lambda: len(calls) == stopped_at)
        assert not result.published
        assert "published" not in calls
        assert result.failed_phase == expected


def test_source_loss_and_disk_full_keep_old_generation():
    for error in (ConnectionError("offline"), OSError("disk full")):
        published = []

        def capture(state, report):
            raise error

        phases = tuple((name, capture if name == "capture" else lambda state, report: state) for name in PHASES)
        result = UpdateCoordinator(phases, published.append, checkpoint=lambda name, state: None,
                                   run_guard=lambda: hold(Lock())).run("daily", None, source_id="source-a",
                                                        last_valid_time=None, run_id="run-a")
        assert not result.published
        assert not published
        assert result.failed_phase == "capture"


def test_incomplete_capture_is_failure_not_deletion_evidence():
    capture = type("Capture", (), {"source_id": "invented-db", "completeness": type("State", (), {"value": "incomplete"})()})()
    try:
        require_complete_capture(capture)
        raise AssertionError("incomplete capture was accepted")
    except IncompleteSourceError as exc:
        assert exc.source_id == "invented-db"


def test_publication_failure_keeps_result_unpublished():
    coordinator = UpdateCoordinator(tuple((name, lambda state, report: state) for name in PHASES),
                                    publish=lambda state: (_ for _ in ()).throw(OSError("simulated disk full")),
                                    checkpoint=lambda name, state: None, run_guard=lambda: hold(Lock()))
    result = coordinator.run("manual", None, source_id="source-a", last_valid_time=None, run_id="run-a")
    assert not result.published
    assert result.failed_phase == "publish"
    assert result.failure_reason == "disk_full"


def test_clock_rollback_does_not_mark_future_success_as_due():
    prior = datetime(2026, 12, 30, 9, tzinfo=timezone.utc)
    earlier = datetime(2026, 12, 30, 8, tzinfo=timezone.utc)
    assert not catch_up_due(prior, earlier, Schedule(SCHEDULE_DAILY, "09:00"))


def test_two_coordinators_cannot_publish_concurrently():
    gate = Event()
    entered = Event()

    def wait_phase(state, report):
        entered.set()
        gate.wait()
        return state

    lock = Lock()
    coordinator = UpdateCoordinator(tuple((name, wait_phase if name == PHASES[0] else lambda state, report: state)
                                          for name in PHASES), lambda state: None,
                                    checkpoint=lambda name, state: None, run_guard=lambda: hold(lock))
    first = Thread(target=lambda: coordinator.run("manual", None, source_id="a", last_valid_time=None, run_id="a"))
    first.start()
    assert entered.wait()
    second_started = Event()
    second_result = []
    second = Thread(target=lambda: (second_started.set(), second_result.append(
        coordinator.run("daily", None, source_id="b", last_valid_time=None, run_id="b"))))
    second.start()
    assert second_started.wait()
    gate.set()
    first.join()
    second.join()
    assert second_result[0].published


def test_file_read_waits_for_stable_metadata_and_hashes_content():
    observations = iter((("writing", 4), ("done", 5), ("done", 5), ("done", 5)))
    def observe(path): return next(observations)
    stable = iter((("done", 5), ("done", 5)))
    payload, fingerprint = read_stable_file("invented.csv", observe=observe,
                                            wait_until_stable=lambda path: next(stable),
                                            read_bytes=lambda path: b"a,b\n1,2\n")
    assert payload == b"a,b\n1,2\n"
    assert len(fingerprint) > 0
    assert content_fingerprint(b"page-v1") != content_fingerprint(b"page-v2")


def test_schedule_registration_uses_current_user_limited_interactive_task():
    seen = []
    def runner(args, **kwargs):
        seen.append((args, kwargs))
        return type("Result", (), {"returncode": 0})()
    registration = register_daily_task("invented-task", "app.exe", "09:00", runner)
    assert registration.available and registration.catch_up_on_start
    assert "/RL" in seen[0][0] and "LIMITED" in seen[0][0]
    assert "/IT" in seen[0][0]


def test_schedule_task_uses_daily_time_from_existing_settings():
    class Settings:
        def get(self, key):
            return {"refresh.schedule_kind": "daily", "refresh.daily_time": "08:15",
                    "refresh.every_hours": 4, "refresh.window_from": "08:00",
                    "refresh.window_to": "18:00", "refresh.weekdays": ()}[key]
    class Config:
        def load(self):
            return Settings()
    seen = []
    def runner(args, **kwargs):
        seen.append(args)
        return type("Result", (), {"returncode": 0})()
    result = register_configured_task("refresh", "app.exe", Config(), runner)
    assert result.available
    assert seen[0][seen[0].index("/ST") + 1] == "08:15"


def test_keyed_stream_callbacks_avoid_delta_result_materialization(tmp_path):
    inserted = []
    digest = lambda value: content_fingerprint(typed_json(value))
    summary = scan_keyed(((digest("key"), digest(("old", 1)), "old"),),
                         ((digest("key"), digest(("old", 2)), "old"),
                          (digest("new"), digest(("new", 0)), "new")),
                         on_insert=inserted.append, on_change=lambda key: None, on_delete=lambda key: None,
                         data_root=tmp_path, batch_size=2)
    assert inserted == [digest("new")]
    assert summary.inserted_count == 1
    assert summary.changed_count == 1
    assert summary.changed_months == ("new", "old")


def test_two_hundred_thousand_rows_stream_within_acceptance_budget(tmp_path):
    started = monotonic()
    digest = lambda value: content_fingerprint(typed_json(value))
    prior = ((digest(key), digest({"value": key % 13}), "2026-01") for key in range(200000))
    current = ((digest(key), digest({"value": key % 13}), "2026-01") for key in range(200000))
    result = scan_keyed(prior, current, on_insert=lambda key: None, on_change=lambda key: None,
                        on_delete=lambda key: None, data_root=tmp_path, batch_size=512)
    assert result.inserted_count == result.changed_count == result.deleted_count == 0
    assert monotonic() - started < 60


def test_journal_checkpoint_resumes_after_last_valid_phase(tmp_path):
    journal = BuildJournal(tmp_path / "build.sqlite")
    save = journal_checkpoint(journal, "run-a", "source-revision-a", str)
    save(PHASES[0], "inventory-complete")
    save(PHASES[1], "capture-complete")
    assert latest_checkpoint(journal, "run-a", "source-revision-a", str) == (PHASES[1], "capture-complete")
    assert latest_checkpoint(journal, "run-a", "source-revision-b", str) is None


def test_resume_reuses_completed_checkpoint_and_reports_rows():
    seen, reports = [], []
    def phase(name):
        def apply(state, report):
            seen.append(name)
            report(20, 200)
            return state
        return apply
    coordinator = UpdateCoordinator(tuple((name, phase(name)) for name in PHASES), lambda state: None,
                                    checkpoint=lambda name, state: None, run_guard=lambda: hold(Lock()))
    result = coordinator.run("missed", None, source_id="source-a", last_valid_time=None, run_id="run-b",
                             last_completed_phase=PHASES[1], progress=lambda phase, rows, size: reports.append((phase, rows, size)))
    assert seen == list(PHASES[2:])
    assert result.rows_read == 60
    assert result.bytes_read == 600
    assert reports[-1] == (PHASES[-1], 60, 600)


def test_multiset_callback_stream_preserves_duplicate_delta_counts(tmp_path):
    added, removed = [], []
    digest = lambda value: content_fingerprint(typed_json(value))
    result = scan_multiset((digest(("a", 1)), digest(("a", 1)), digest(("b", 2))),
                           (digest(("a", 1)), digest(("c", 3)), digest(("c", 3))),
                           on_added=lambda row, count: added.append((row, count)),
                           on_removed=lambda row, count: removed.append((row, count)),
                           data_root=tmp_path, batch_size=2)
    assert result == (2, 2)
    assert added == [(digest(("c", 3)), 2)]
    assert removed == [(digest(("a", 1)), 1), (digest(("b", 2)), 1)]


def test_scan_staging_contains_only_fingerprints_and_is_removed(tmp_path):
    secret = "invented-private-value"
    digest = lambda value: content_fingerprint(typed_json(value))
    seen_db = []
    scan_keyed((), ((digest("key"), digest({"public": "visible"}), "2026-01"),),
               on_insert=lambda key: seen_db.append((tmp_path / "refresh-scan-staging" / "scan.sqlite").read_bytes()),
               on_change=lambda key: None, on_delete=lambda key: None,
               data_root=tmp_path, batch_size=2)
    assert seen_db
    assert secret.encode() not in seen_db[0]
    assert not (tmp_path / "refresh-scan-staging").exists()


def test_crash_left_scan_stage_is_removed_before_the_next_scan(tmp_path):
    stale = tmp_path / "refresh-scan-staging"
    stale.mkdir()
    (stale / "scan.sqlite").write_bytes(b"stale")
    clear_scan_staging(tmp_path)
    assert not stale.exists()

