"""Behavioral tests for G5 refresh, completeness, durability, freshness, and failure classes."""

from __future__ import annotations

import ast
import json
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from autorag.engine import config as cfg_mod
from autorag.engine import egress_guard
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.tests.fixtures.g5.refresh_cases import (
    FRESHNESS_CASES,
    INVALID_SOURCE_REFRESH_OVERRIDES,
    NON_ENGLISH_QUESTIONS,
    REFRESH_CASES,
    SYNTHETIC_PRINCIPALS,
    SYNTHETIC_SOURCE_RECORDS,
    UNICODE_HIDDEN_NAMES,
    VALID_SOURCE_REFRESH_OVERRIDES,
)
from autorag.testsupport import child_signal
from autorag.testsupport.g5_oracle import (
    EXPECTED_DELETE,
    EXPECTED_INSERT,
    EXPECTED_UPDATE,
    expected_completeness,
    expected_freshness,
    expected_is_english,
    expected_mixed_freshness,
    expected_source_merge,
)


def _wm(store_root, raw: str) -> str:
    """A ready-made capture without a declared watermark origin is stored as a keyed hash (HMAC under the per-store secret)."""
    from autorag.engine import sensitive

    return sensitive.keyed_mark(_kr().MarkSecrets(store_root).get_or_create(), "wm-h-", raw)


def _neutral(item_ids: tuple[str, ...]) -> tuple[str, ...]:
    """Evidence ids are neutral: E1, E2, ... by position (an item id can be built from a hidden value)."""
    return tuple(f"E{n}" for n in range(1, len(item_ids) + 1))


def _kr():
    from autorag.engine import knowledge_refresh as kr

    return kr


def _store_settings(root: Path) -> ks.StoreSettings:
    return ks.StoreSettings(
        store_folder=str(root),
        commit_lock_wait_sec=2,
        rename_retry_count=2,
        rename_retry_wait_ms=10,
        process_time_tolerance_sec=5,
        versions_to_keep=3,
        max_build_hours=1,
    )


def _make_item(rec: dict[str, str], *, version: int = 1) -> km.KnowledgeItem:
    return km.KnowledgeItem(
        item_id=rec["id"],
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="synthetic queue",
        scope={"source_id": rec["source_id"], "column": "queue_name"},
        content={"text": rec["text"], "value": rec["text"]},
        source=km.ItemSource(kind="sql", locator=rec["source_id"]),
        provenance=km.Provenance(item_sha256="a" * 64),
        version=version,
    )


def test_synthetic_oracle_cases_are_nonempty_and_independent() -> None:
    assert REFRESH_CASES
    assert FRESHNESS_CASES
    oracle_path = Path(__file__).parents[1] / "testsupport" / "g5_oracle.py"
    tree = ast.parse(oracle_path.read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported.update(node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom))
    assert not any(name == "autorag" or name.startswith("autorag.") for name in imported)
    assert expected_freshness("historical", 4.0, 4.0) == "historical"
    assert expected_freshness("historical", 4.01, 4.0) == "refuse"
    assert expected_freshness("latest", 0.0, 4.0) == "refuse"
    assert expected_freshness("latest", 0.0, 4.0) == "refuse"


def test_contract_carries_complete_g4_handoff() -> None:
    assert rc.AnswerHandoff.__dataclass_fields__.keys() >= {
        "question", "principal_id", "authorization", "pin", "source_watermarks", "cache_identity", "freshness"
    }
    assert rc.CacheIdentity.__dataclass_fields__.keys() >= {
        "question", "principal_id", "effective_role_scope", "knowledge_generation", "acl_version", "source_watermarks"
    }


def test_source_operation_lock_serializes_two_store_instances(tmp_path: Path) -> None:
    kr = _kr()
    first = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    second = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    held, release, entered, finished = threading.Event(), threading.Event(), threading.Event(), threading.Event()

    def building() -> None:
        with kr.source_operation_lock(first):
            held.set()
            release.wait()

    def refreshing() -> None:
        entered.set()
        with kr.source_operation_lock(second):
            finished.set()

    build_thread = threading.Thread(target=building)
    refresh_thread = threading.Thread(target=refreshing)
    build_thread.start()
    assert held.wait()
    refresh_thread.start()
    assert entered.wait()
    assert not finished.is_set()
    release.set()
    build_thread.join()
    refresh_thread.join()
    assert finished.is_set()


def test_changed_answer_through_source_path(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    pub1 = coord.publish([cap1], "run-1")
    assert pub1.published
    ans1 = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert ans1.allowed and EXPECTED_INSERT.answer in ans1.answer
    assert ans1.evidence_ids == _neutral(EXPECTED_INSERT.evidence_ids)

    cap2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True)
    pub2 = coord.publish([cap2], "run-2")
    assert pub2.published and pub2.generation > pub1.generation
    ans2 = orch.answer(EXPECTED_UPDATE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert ans2.allowed and EXPECTED_UPDATE.answer in ans2.answer
    assert ans2.evidence_ids == _neutral(EXPECTED_UPDATE.evidence_ids)


def test_authorized_and_unauthorized_change(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap], "run-1")

    assert orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).allowed
    denied = orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert not denied.allowed
    assert denied.evidence_ids == ()


def test_delete_disappearance(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap1], "run-1")
    assert orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).evidence_ids == _neutral(EXPECTED_INSERT.evidence_ids)

    cap_empty = coord.build_capture("src_queues", [], "wm-del", "c2", complete=True)
    pub_del = coord.publish([cap_empty], "run-del")
    assert pub_del.published
    ans_after = orch.answer(EXPECTED_DELETE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert ans_after.evidence_ids == _neutral(EXPECTED_DELETE.evidence_ids)
    assert EXPECTED_INSERT.answer not in ans_after.answer


def test_grant_and_revoke(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap], "run-1")

    assert not orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).allowed
    acl.grant("bob", SYNTHETIC_PRINCIPALS["bob"], ("src_queues",))
    assert orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).allowed
    acl.revoke("bob", ("src_queues",))
    assert not orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).allowed


def test_freshness_boundary_and_restart(tmp_path: Path) -> None:
    kr = _kr()
    store_root = tmp_path / "store"
    store = ks.KnowledgeStore(_store_settings(store_root))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    snap_at = now - timedelta(hours=4.0)
    cap = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True, snapshot_at=snap_at)
    coord.publish([cap], "run-1")

    # Restart: fresh KnowledgeStore and AnswerOrchestrator reading persisted state
    restarted_store = ks.KnowledgeStore(_store_settings(store_root))
    restarted_acl = kr.AclStore(tmp_path / "acl.sqlite")
    orch = kr.AnswerOrchestrator(restarted_store, restarted_acl)

    for label, age, want in FRESHNESS_CASES:
        t_now = snap_at + timedelta(hours=age) if age is not None else now
        mode = rc.FreshnessMode.LATEST if label == "latest-snapshot" else rc.FreshnessMode.HISTORICAL
        if label == "unknown-age":
            res = orch.freshness_policy.evaluate(mode, None, t_now, max_age_hours=4.0)
            assert res.decision.value == expected_freshness("historical", None, 4.0)
        else:
            ans = orch.answer(
                EXPECTED_INSERT.question, "alice", source_ids=("src_queues",),
                mode=mode, now=t_now, max_age_hours=4.0,
            )
            assert want == expected_freshness("latest" if mode == rc.FreshnessMode.LATEST else "historical", age, 4.0)
            if want == "refuse":
                assert not ans.allowed
            else:
                assert ans.allowed and ans.historical_label


def test_warm_cache_freshness(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    snap_at = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    cap = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True, snapshot_at=snap_at)
    coord.publish([cap], "run-1")

    # Warm cache at age 3.5h (<= 4.0h)
    ans_warm = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL, now=snap_at + timedelta(hours=3.5), max_age_hours=4.0)
    assert ans_warm.allowed
    # Same question at age 4.5h (> 4.0h): must block even with warm cache!
    ans_expired = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL, now=snap_at + timedelta(hours=4.5), max_age_hours=4.0)
    assert not ans_expired.allowed


def test_mixed_source_freshness(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues", "src_policy"))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    cap_a = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-a", "ca", complete=True, snapshot_at=now - timedelta(hours=1.0))
    cap_b = coord.build_capture("src_policy", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_policy_v1"][0])], "wm-b", "cb", complete=True, snapshot_at=now - timedelta(hours=10.0))
    coord.publish([cap_a, cap_b], "run-mix")

    # If expired source is required -> whole answer blocked
    want_req, _ = expected_mixed_freshness({"src_queues": "historical", "src_policy": "refuse"}, ("src_queues", "src_policy"))
    ans_req = orch.answer(
        "mixed?", "alice", source_ids=("src_queues", "src_policy"), required_sources=("src_queues", "src_policy"),
        mode=rc.FreshnessMode.HISTORICAL, now=now, max_age_hours=4.0,
    )
    assert ans_req.allowed is want_req

    # If expired source is optional -> allowed without expired source's contribution
    want_opt, allowed_srcs = expected_mixed_freshness({"src_queues": "historical", "src_policy": "refuse"}, ("src_queues",))
    ans_opt = orch.answer(
        "mixed?", "alice", source_ids=("src_queues", "src_policy"), required_sources=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL, now=now, max_age_hours=4.0,
    )
    assert ans_opt.allowed is want_opt
    assert ans_opt.evidence_ids == ("E1",)  # only the required source contributes; the expired optional one adds none
    assert allowed_srcs == ("src_queues",)


def test_completeness_and_paging_failure(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)

    # Seed valid initial generation
    cap_init = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    pub_init = coord.publish([cap_init], "run-init")
    assert pub_init.published

    # Case 1: over-limit pages
    over_pages = [
        rc.CapturedPage("src_queues", (_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0]),), "p2", False),
        rc.CapturedPage("src_queues", (_make_item(SYNTHETIC_SOURCE_RECORDS["src_policy_v1"][0]),), None, True),
    ]
    cap_over = coord.capture_paginated("src_queues", lambda cursor: over_pages[0] if cursor is None else over_pages[1], max_pages=1, max_records=10)
    assert cap_over.completeness == rc.Completeness.INCOMPLETE
    assert not coord.publish([cap_over], "run-over").published

    # Case 2: mid-page failure (page 2 raises)
    def failing_fetch(cursor: str | None) -> rc.CapturedPage:
        if cursor is None:
            return rc.CapturedPage("src_queues", (_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0]),), "p2", False)
        raise RuntimeError("page-2-boom")

    cap_fail = coord.capture_paginated("src_queues", failing_fetch, max_pages=5, max_records=10)
    assert cap_fail.completeness == rc.Completeness.INCOMPLETE
    assert not coord.publish([cap_fail], "run-fail").published

    # Prior records and watermark must remain intact
    ok_exp, _ = expected_completeness(((("syn-cedar",), True),), max_pages=5, max_records=10)
    assert ok_exp
    assert store.active_generation() == pub_init.generation
    assert store.watermarks(pub_init.generation)["src_queues"] == _wm(store.root, "wm-1")


def test_complete_empty_source(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)

    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap1], "run-1")

    cap_empty = coord.capture_paginated("src_queues", lambda _c: rc.CapturedPage("src_queues", (), None, True), max_pages=5, max_records=10)
    assert cap_empty.completeness == rc.Completeness.COMPLETE
    pub2 = coord.publish([cap_empty], "run-2")
    assert pub2.published
    with store.reader() as r:
        assert r.read_items() == []
    merged = expected_source_merge({"src_queues": ("syn-cedar",)}, "src_queues", (), complete=True)
    assert merged == {}


def test_two_source_preservation(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)

    cap_a1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-a1", "ca1", complete=True)
    cap_b1 = coord.build_capture("src_policy", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_policy_v1"][0])], "wm-b1", "cb1", complete=True)
    coord.publish([cap_a1, cap_b1], "run-1")

    cap_a2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-a2", "ca2", complete=True)
    pub2 = coord.publish([cap_a2], "run-2")
    assert pub2.published

    with store.reader() as r:
        ids = {i.item_id for i in r.read_items()}
    want = expected_source_merge({"src_queues": ("syn-cedar",), "src_policy": ("syn-policy-1",)}, "src_queues", ("syn-maple",), complete=True)
    assert ids == {x for vals in want.values() for x in vals}
    marks = store.watermarks(pub2.generation)
    assert marks["src_queues"] == _wm(store.root, "wm-a2") and marks["src_policy"] == _wm(store.root, "wm-b1")


def test_cursor_publication_run_status_crash_replay(tmp_path: Path) -> None:
    kr = _kr()
    store_root = tmp_path / "store"
    store = ks.KnowledgeStore(_store_settings(store_root))
    coord = kr.RefreshCoordinator(store)
    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap1], "run-1")

    # Spawn real child process that pauses at step 4 (right before _commit_meta), kill it from outside, and recover
    repo_root = Path(__file__).resolve().parents[2]
    ready_file = tmp_path / "ready.txt"
    script = "\n".join([
        "from pathlib import Path",
        "import time",
        "from autorag.engine import knowledge_store as ks, knowledge_refresh as kr, knowledge_model as km",
        f"s = ks.KnowledgeStore(ks.StoreSettings({str(store_root)!r}, 2, 2, 10, 5, 3, 1))",
        "def hold(step):",
        "    if step == 4:",
        f"        Path({str(ready_file)!r}).write_text('ready')",
        "        time.sleep(30)",
        "s.kill_hook = hold",
        "c = kr.RefreshCoordinator(s)",
        "item = km.KnowledgeItem(item_id='syn-maple', kind='definition', authority='data_evidence', trust_level='verified', owner='system', subject='q', scope={'source_id':'src_queues'}, content={'text': 'Queue Maple'}, source=km.ItemSource(kind='sql', locator='src_queues'), provenance=km.Provenance(item_sha256='a'*64), version=1)",
        "cap = c.build_capture('src_queues', [item], 'wm-2', 'c2', complete=True)",
        "c.publish([cap], 'run-2')",
    ])
    proc = subprocess.Popen([sys.executable, "-B", "-c", script], cwd=repo_root)
    child_signal.wait_for_ready_file(ready_file, proc)
    proc.kill()
    proc.wait(timeout=child_signal.child_exit_limit())
    assert proc.returncode != 0

    fresh = ks.KnowledgeStore(_store_settings(store_root))
    fresh.recover()
    assert fresh.active_generation() == 1
    with closing(sqlite3.connect(store_root / ks.META_FILE_NAME)) as conn:
        cur_row = conn.execute("SELECT cursor, watermark, run_id FROM source_cursors WHERE source_id='src_queues'").fetchone()
        assert cur_row == ("c1", _wm(store_root, "wm-1"), "run-1")

    # Replay run-2 cleanly in fresh process
    coord2 = kr.RefreshCoordinator(fresh)
    cap2 = coord2.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True)
    pub2 = coord2.publish([cap2], "run-2")
    assert pub2.published and pub2.generation == 2
    with closing(sqlite3.connect(store_root / ks.META_FILE_NAME)) as conn:
        cur_row2 = conn.execute("SELECT cursor, watermark, run_id FROM source_cursors WHERE source_id='src_queues'").fetchone()
        run_row2 = conn.execute("SELECT state FROM refresh_runs WHERE run_id='run-2'").fetchone()
        assert cur_row2 == ("c2", _wm(store_root, "wm-2"), "run-2")
        assert run_row2 == ("succeeded",)


def test_warm_cache_knowledge_change(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-same", "c1", complete=True)
    coord.publish([cap1], "run-1")
    ans1 = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert EXPECTED_INSERT.answer in ans1.answer

    # Knowledge changes while watermark stays identical -> generation changes -> cache key misses!
    cap2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-same", "c2", complete=True)
    coord.publish([cap2], "run-2")
    ans2 = orch.answer(EXPECTED_UPDATE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert EXPECTED_UPDATE.answer in ans2.answer
    assert not ans2.from_cache


def test_revoke_warm_cache_rollback_recovery(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap1], "run-1")
    cap2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True)
    coord.publish([cap2], "run-2")

    assert orch.answer(EXPECTED_UPDATE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).allowed
    acl.revoke("alice", ("src_queues",))
    store.rollback()
    store.recover()
    denied = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert not denied.allowed and denied.evidence_ids == ()


def test_catch_up_invocation_and_coalescing(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)
    calls: list[str] = []

    def _run_fn(src_id: str) -> rc.SourceCapture:
        calls.append(src_id)
        return coord.build_capture(src_id, [_make_item({**SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0], "source_id": src_id})], "wm-1", "c1", complete=True)

    res = coord.catch_up_missed_runs(["src_queues", "src_queues"], _run_fn)
    assert len(calls) == 1
    assert res["src_queues"].published


def test_unavailable_credentials(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)
    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap1], "run-1")

    def _bad_creds(_src_id: str) -> rc.SourceCapture:
        raise PermissionError("unavailable-credentials")

    res = coord.catch_up_missed_runs(["src_queues"], _bad_creds)
    assert not res["src_queues"].published
    assert store.active_generation() == 1


def test_known_failure_classes_s1(tmp_path: Path) -> None:
    kr = _kr()
    # 1. OWN-10 nested list[source_refresh] override validation + privacy.mask_customer_data default ON
    service = cfg_mod.ConfigService()
    base_cfg = service.load()
    assert base_cfg.get("privacy.mask_customer_data") is True
    assert service._validate_and_build({**base_cfg.to_dict(), "refresh": {**base_cfg.to_dict()["refresh"], "per_source_overrides": list(VALID_SOURCE_REFRESH_OVERRIDES)}})
    for bad in INVALID_SOURCE_REFRESH_OVERRIDES:
        with pytest.raises(cfg_mod.ConfigError):
            service._validate_and_build({**base_cfg.to_dict(), "refresh": {**base_cfg.to_dict()["refresh"], "per_source_overrides": [bad]}})

    # 2. MSG-SEM-05 English-only refusal
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    orch = kr.AnswerOrchestrator(store, acl)
    for q in NON_ENGLISH_QUESTIONS:
        assert not expected_is_english(q)
        res = orch.answer(q, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
        assert not res.allowed and res.message_id == "MSG-SEM-05"

    # 3. Unicode/names-as-data redaction
    redacted = kr.redact_answer_text(f"Result for {UNICODE_HIDDEN_NAMES[0]}", UNICODE_HIDDEN_NAMES)
    assert UNICODE_HIDDEN_NAMES[0] not in redacted

    # 4. Offline loopback check
    assert cfg_mod.is_loopback_server("127.0.0.1")
    assert not cfg_mod.is_loopback_server("example.com")


def test_all_g5_message_ids_resolve_in_strings_en() -> None:
    import re

    svc = cfg_mod.ConfigService()
    engine_dir = Path(__file__).parents[1] / "engine"
    found_ids: set[str] = set()
    for fname in ("knowledge_refresh.py", "refresh_scheduler.py"):
        src = (engine_dir / fname).read_text(encoding="utf-8")
        found_ids.update(re.findall(r'"(MSG-[A-Z0-9-]+)"', src))
    assert {"MSG-SEM-05", "MSG-REF-01", "MSG-REF-02", "MSG-REF-03", "MSG-REF-04", "MSG-ACL-01", "MSG-ACL-02"} <= found_ids
    for msg_id in sorted(found_ids):
        text = svc.get_message(msg_id)
        assert isinstance(text, str) and text.strip(), msg_id


def test_scheduler_startup_wake_coalescing_and_restart(tmp_path: Path) -> None:
    import json
    import os
    from autorag.engine import refresh_scheduler as rs

    repo_root = Path(__file__).parents[2]
    store_root = tmp_path / "store"
    store = ks.KnowledgeStore(_store_settings(store_root))
    coord = _kr().RefreshCoordinator(store)
    sched = rs.RefreshScheduler(store, coord)

    # Persist 3 missed runs for the same source before process restart.
    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    sched.register_schedule("src_sql", next_due_at=t0 - timedelta(hours=4))
    for i in range(3):
        sched.record_missed_run("src_sql", missed_at=t0 - timedelta(hours=3 - i))
    assert sched.get_state("src_sql").missed_count == 3

    env = {**os.environ, "PYTHONPATH": str(repo_root)}

    # Process 1: startup/wake with unavailable credentials -> blocked, no publication.
    out1 = tmp_path / "wake1.json"
    p1 = subprocess.run(
        [sys.executable, "-B", "-m", "autorag.proofs.g5_scheduler_cli",
         "--store-root", str(store_root), "--source-id", "src_sql",
         "--mode", "missing_credentials", "--out", str(out1)],
        cwd=repo_root, env=env, capture_output=True, text=True, check=True,
    )
    assert p1.returncode == 0
    r1 = json.loads(out1.read_text(encoding="utf-8"))
    assert r1["host_mode"] == "catch_up_on_wake"
    assert r1["deployment_mode"] == "single_pc"
    assert r1["coalesced_sources"] == ["src_sql"]
    assert r1["active_generation"] is None
    assert r1["states"]["src_sql"]["status"] == "blocked"
    assert r1["states"]["src_sql"]["last_error_id"] == "MSG-ACC-04"

    # Process 2: fresh process startup/wake with valid run -> single coalesced catch-up, status ok, gen=1.
    out2 = tmp_path / "wake2.json"
    p2 = subprocess.run(
        [sys.executable, "-B", "-m", "autorag.proofs.g5_scheduler_cli",
         "--store-root", str(store_root), "--source-id", "src_sql",
         "--mode", "ok", "--out", str(out2)],
        cwd=repo_root, env=env, capture_output=True, text=True, check=True,
    )
    assert p2.returncode == 0
    r2 = json.loads(out2.read_text(encoding="utf-8"))
    assert r2["coalesced_sources"] == ["src_sql"]
    assert r2["active_generation"] == 1
    assert r2["states"]["src_sql"]["status"] == "ok"
    assert r2["states"]["src_sql"]["missed_count"] == 0
    assert r2["states"]["src_sql"]["last_error_id"] is None

    # Process 3: subsequent restart -> state persisted as ok, no duplicate catch-up.
    out3 = tmp_path / "wake3.json"
    p3 = subprocess.run(
        [sys.executable, "-B", "-m", "autorag.proofs.g5_scheduler_cli",
         "--store-root", str(store_root), "--source-id", "src_sql",
         "--mode", "ok", "--out", str(out3)],
        cwd=repo_root, env=env, capture_output=True, text=True, check=True,
    )
    assert p3.returncode == 0
    r3 = json.loads(out3.read_text(encoding="utf-8"))
    assert r3["coalesced_sources"] == []
    assert r3["active_generation"] == 1
    assert r3["states"]["src_sql"]["status"] == "ok"


def test_all_optional_blocked_contributes_nothing(tmp_path: Path) -> None:
    """F1: All-optional-blocked contributes nothing (allowed=False, no retrieval)."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues", "src_policy"))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    cap_a = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True, snapshot_at=t0 - timedelta(hours=10))
    cap_b = coord.build_capture("src_policy", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_policy_v1"][0])], "wm-p1", "cp1", complete=True, snapshot_at=t0 - timedelta(hours=10))
    coord.publish([cap_a, cap_b], "run-1")

    trace: list[str] = []
    ans = orch.answer(
        "Q?", "alice",
        source_ids=("src_queues", "src_policy"),
        required_sources=(),
        mode=rc.FreshnessMode.HISTORICAL,
        now=t0,
        max_age_hours=4.0,
        trace=trace,
    )
    exp_ok, exp_srcs = expected_mixed_freshness({"src_queues": "refuse", "src_policy": "refuse"}, ())
    assert ans.allowed is exp_ok and exp_srcs == ()
    assert ans.evidence_ids == ()
    assert ans.answer == ""
    assert "retrieval" not in trace


def test_warm_mixed_cache_expiry_and_mode_isolation(tmp_path: Path) -> None:
    """F2 & F3: Warm mixed cache re-validates freshness on hit; mode change never reuses cache; LATEST always refused."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues", "src_policy"))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    cap_a = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True, snapshot_at=t0)
    cap_b = coord.build_capture("src_policy", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_policy_v1"][0])], "wm-p1", "cp1", complete=True, snapshot_at=t0 - timedelta(hours=3))
    coord.publish([cap_a, cap_b], "run-1")

    # Warm at t0 + 0.5h (both A and B within 4h)
    warm = orch.answer(
        "Mixed?", "alice",
        source_ids=("src_queues", "src_policy"),
        required_sources=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL,
        now=t0 + timedelta(minutes=30),
        max_age_hours=4.0,
    )
    assert warm.allowed and not warm.from_cache
    assert set(warm.evidence_ids) == {"E1", "E2"}

    # At t0 + 2h, B is 5h old (>4h) while A is 2h old -> B must NOT be served from cache!
    later = orch.answer(
        "Mixed?", "alice",
        source_ids=("src_queues", "src_policy"),
        required_sources=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL,
        now=t0 + timedelta(hours=2),
        max_age_hours=4.0,
    )
    assert later.allowed
    assert later.evidence_ids == ("E1",)
    assert "Policy Alpha" not in later.answer

    # F3: LATEST is ALWAYS refused with MSG-REF-01, even on warm cache
    refused_latest = orch.answer(
        "Mixed?", "alice",
        source_ids=("src_queues",),
        mode=rc.FreshnessMode.LATEST,
        now=t0,
        max_age_hours=4.0,
    )
    assert not refused_latest.allowed
    assert refused_latest.message_id == "MSG-REF-01"
    assert expected_freshness("latest", 0.0, 4.0) == "refuse"


def test_masking_all_outputs_and_cache_policy_isolation(tmp_path: Path) -> None:
    """F5: Masking applies to answer, evidence_ids, historical_label, and cache-hit paths; caller cannot disable masking by omission."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    hidden = UNICODE_HIDDEN_NAMES[0]
    src_id = f"src_{hidden}"
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], (src_id,))

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["auto_build"]["excluded_tables"] = [hidden]
    built = base_svc._validate_and_build(
        base_cfg, unlocked_proof_keys=frozenset({"sources.sql_server_enabled"})
    )

    class _MaskSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    coord = kr.RefreshCoordinator(store, config_service=_MaskSvc())
    orch = kr.AnswerOrchestrator(store, acl, config_service=_MaskSvc())

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    item = km.KnowledgeItem(
        item_id=f"ev-{hidden}",
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="mask test",
        scope={"source_id": src_id, "column": "queue_name"},
        content={"text": f"Customer {hidden} owns queue", "value": "Queue"},
        source=km.ItemSource(kind="sql", locator=src_id),
        provenance=km.Provenance(item_sha256="a" * 64),
        version=1,
    )
    coord.publish([coord.build_capture(src_id, [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-1")

    # Calling with empty hidden_names=() while privacy.mask_customer_data=true MUST still mask configured hidden names
    r_weak = orch.answer("Q?", "alice", source_ids=(src_id,), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0, hidden_names=())
    assert r_weak.allowed and hidden not in r_weak.answer
    assert all(hidden not in eid for eid in r_weak.evidence_ids)
    assert r_weak.historical_label and hidden not in r_weak.historical_label

    # Request with broader hidden_names -> must NOT hit narrower cache; must mask all names across answer, evidence_ids, historical_label
    r_strict = orch.answer("Q?", "alice", source_ids=(src_id,), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0, hidden_names=UNICODE_HIDDEN_NAMES)
    assert r_strict.allowed and not r_strict.from_cache
    assert hidden not in r_strict.answer
    assert all(hidden not in eid for eid in r_strict.evidence_ids)
    assert r_strict.historical_label and hidden not in r_strict.historical_label

    # Cache hit under same strict policy still masks all fields
    r_hit = orch.answer("Q?", "alice", source_ids=(src_id,), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0, hidden_names=UNICODE_HIDDEN_NAMES)
    assert r_hit.allowed and r_hit.from_cache
    assert hidden not in r_hit.answer
    assert all(hidden not in eid for eid in r_hit.evidence_ids)
    assert r_hit.historical_label and hidden not in r_hit.historical_label


def test_masking_load_failure_fails_closed(tmp_path: Path) -> None:
    """F5 / OWN-17: When privacy.mask_customer_data=true and hide-list load fails, answer is REFUSED with MSG-PRV-01, never unmasked."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    hidden = UNICODE_HIDDEN_NAMES[0]
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    item = km.KnowledgeItem(
        item_id="ev-1",
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="mask fail-closed test",
        scope={"source_id": "src_queues"},
        content={"text": f"Secret {hidden} data"},
        source=km.ItemSource(kind="sql", locator="src_queues"),
        provenance=km.Provenance(item_sha256="b" * 64),
        version=1,
    )
    pub = coord.publish([coord.build_capture("src_queues", [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-1")
    assert pub.published

    # 1. Corrupt hidden_names.json in the published generation pack -> fail closed
    (store.gen_dir(pub.generation) / "hidden_names.json").write_text("{not-valid-json", encoding="utf-8")
    orch_corrupt = kr.AnswerOrchestrator(store, acl)
    res_corrupt = orch_corrupt.answer("Q?", "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res_corrupt.allowed
    assert res_corrupt.message_id == "MSG-PRV-01"
    assert res_corrupt.answer == ""
    assert res_corrupt.evidence_ids == ()
    assert hidden not in res_corrupt.answer

    # 2. ConfigService.load() failure -> fail closed
    class _BrokenCfgSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            raise RuntimeError("config load boom")

    orch_broken_cfg = kr.AnswerOrchestrator(store, acl, config_service=_BrokenCfgSvc())
    res_cfg = orch_broken_cfg.answer("Q?", "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res_cfg.allowed
    assert res_cfg.message_id == "MSG-PRV-01"
    assert res_cfg.answer == ""
    assert res_cfg.evidence_ids == ()


def test_sql_keyset_pagination_above_cap_incomplete(tmp_path: Path) -> None:
    """F6: Real SQLite dataset above max_records cap returns INCOMPLETE, preserves prior content & watermark."""
    from autorag.engine.sql_connector import ReadOnlySqlConnector

    db_path = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, label TEXT NOT NULL, watermark TEXT NOT NULL)")
        for idx in range(1, 4):
            conn.execute("INSERT INTO facts(id, label, watermark) VALUES (?, ?, ?)", (idx, f"Fact {idx}", f"wm-{idx}"))
        conn.commit()

    svc = cfg_mod.ConfigService()
    guard = egress_guard.EgressGuard.from_config(svc.load(), config_service=svc)
    conn = ReadOnlySqlConnector.for_sqlite(
        db_path=db_path, allowed_tables=("facts",), config_service=svc, egress_guard=guard
    )
    assert conn.test_connection().ok

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)

    # Initial valid capture (3 rows, cap=10)
    cap1 = coord.capture_sql_keyset(
        "src_sql", conn, table="facts", columns=("id", "label", "watermark"),
        key_column="id", page_size=2, max_pages=5, max_records=10,
        row_to_item=lambda r: _make_item({"id": f"sql-{r['id']}", "source_id": "src_sql", "text": str(r["label"])}),
        watermark_fn=lambda rows: str(rows[-1]["watermark"]) if rows else "wm-empty",
    )
    assert cap1.completeness == rc.Completeness.COMPLETE
    pub1 = coord.publish([cap1], "run-1")
    assert pub1.published and store.watermarks(pub1.generation)["src_sql"] == "wm-3"

    # Insert 5 more rows -> total 8 rows > max_records=5
    with closing(sqlite3.connect(db_path)) as sconn:
        for idx in range(4, 9):
            sconn.execute("INSERT INTO facts(id, label, watermark) VALUES (?, ?, ?)", (idx, f"Fact {idx}", f"wm-{idx}"))
        sconn.commit()

    cap_over = coord.capture_sql_keyset(
        "src_sql", conn, table="facts", columns=("id", "label", "watermark"),
        key_column="id", page_size=2, max_pages=10, max_records=5,
        row_to_item=lambda r: _make_item({"id": f"sql-{r['id']}", "source_id": "src_sql", "text": str(r["label"])}),
        watermark_fn=lambda rows: str(rows[-1]["watermark"]) if rows else "wm-empty",
    )
    assert cap_over.completeness == rc.Completeness.INCOMPLETE
    pub2 = coord.publish([cap_over], "run-2")
    assert not pub2.published
    assert store.active_generation() == pub1.generation
    assert store.watermarks(pub1.generation)["src_sql"] == "wm-3"
    with store.reader() as reader:
        assert [i.item_id for i in reader.read_items()] == ["sql-1", "sql-2", "sql-3"]
    conn.close()


def test_capture_validation_rejects_invalid_captures(tmp_path: Path) -> None:
    """F7: Whole-capture validation rejects empty pages, mismatched source_id, bad records, and contradictory markers."""
    from autorag.testsupport.g5_oracle import expected_capture_valid

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)
    valid_item = _make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])
    coord.publish([coord.build_capture("src_queues", [valid_item], "wm-1", "c1", complete=True)], "run-init")

    # 1. Empty pages tuple
    c_empty_pages = rc.SourceCapture("src_queues", (), rc.SourceCursor("src_queues", "c", "wm"), rc.Completeness.COMPLETE)
    assert not expected_capture_valid((), source_id="src_queues", max_pages=10, max_records=10)
    assert not coord.publish([c_empty_pages], "run-bad-1").published

    # 2. Mismatched record source_id
    other_item = _make_item(SYNTHETIC_SOURCE_RECORDS["src_policy_v1"][0])
    c_mismatch = rc.SourceCapture(
        "src_queues",
        (rc.CapturedPage("src_queues", (other_item,), None, True),),
        rc.SourceCursor("src_queues", "c", "wm"),
        rc.Completeness.COMPLETE,
    )
    assert not coord.publish([c_mismatch], "run-bad-2").published

    # 3. Contradictory terminal marker (next_cursor is not None on complete=True)
    c_contra = rc.SourceCapture(
        "src_queues",
        (rc.CapturedPage("src_queues", (valid_item,), "still-more", True),),
        rc.SourceCursor("src_queues", "c", "wm"),
        rc.Completeness.COMPLETE,
    )
    assert not coord.publish([c_contra], "run-bad-3").published
    assert store.active_generation() == 1


def test_concurrent_source_refreshes_preserve_both_updates(tmp_path: Path) -> None:
    """F8: Two real concurrent processes refreshing different sources preserve both updates."""
    import os

    repo_root = Path(__file__).parents[2]
    store_root = tmp_path / "conc_store"
    store = ks.KnowledgeStore(_store_settings(store_root))
    coord = _kr().RefreshCoordinator(store)
    coord.publish([coord.build_capture("src_init", [_make_item({"id": "init-1", "source_id": "src_init", "text": "Init"})], "wm-0", "c0", complete=True)], "run-0")

    def _spawn(src_id: str, item_id: str, text: str, wm: str, run_id: str) -> subprocess.Popen[str]:
        code = (
            "from autorag.engine import knowledge_model as km, knowledge_refresh as kr, knowledge_store as ks; "
            f"s = ks.KnowledgeStore(ks.StoreSettings(store_folder=r'{store_root}', commit_lock_wait_sec=10, rename_retry_count=5, rename_retry_wait_ms=20, process_time_tolerance_sec=5, versions_to_keep=5, max_build_hours=1)); "
            "c = kr.RefreshCoordinator(s); "
            f"it = km.KnowledgeItem(item_id='{item_id}', kind='definition', authority='data_evidence', trust_level='verified', owner='system', subject='s', scope={{'source_id': '{src_id}'}}, content={{'text': '{text}'}}, source=km.ItemSource(kind='sql', locator='{src_id}'), provenance=km.Provenance(item_sha256='a'*64), version=1); "
            f"cap = c.build_capture('{src_id}', [it], '{wm}', 'cur-{wm}', complete=True); "
            f"pub = c.publish([cap], '{run_id}'); "
            "assert pub.published"
        )
        env = {**os.environ, "PYTHONPATH": str(repo_root)}
        return subprocess.Popen([sys.executable, "-B", "-c", code], cwd=repo_root, env=env)

    p1 = _spawn("src_a", "a-1", "Alpha", "wm-a", "run-a")
    p2 = _spawn("src_b", "b-1", "Beta", "wm-b", "run-b")
    assert p1.wait(timeout=child_signal.child_exit_limit()) == 0
    assert p2.wait(timeout=child_signal.child_exit_limit()) == 0

    fresh = ks.KnowledgeStore(_store_settings(store_root))
    marks = fresh.watermarks(fresh.active_generation())
    assert marks.get("src_a") == _wm(fresh.root, "wm-a")
    assert marks.get("src_b") == _wm(fresh.root, "wm-b")
    with fresh.reader() as reader:
        ids = {i.item_id for i in reader.read_items()}
    assert {"init-1", "a-1", "b-1"} <= ids


def test_capture_snapshot_at_immutable_and_unknown_stays_unknown(tmp_path: Path) -> None:
    """F9: Capture timestamp lives on SourceCapture; unknown snapshot_at stays unknown and is blocked."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord1 = kr.RefreshCoordinator(store)
    coord2 = kr.RefreshCoordinator(store)

    cap_unknown = coord1.build_capture(
        "src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])],
        "wm-1", "c1", complete=True, snapshot_at=None,
    )
    assert cap_unknown.snapshot_at is None
    # Publishing via a different coordinator must NOT fabricate datetime.now()
    pub = coord2.publish([cap_unknown], "run-unknown")
    assert pub.published

    orch = kr.AnswerOrchestrator(store, acl)
    ans = orch.answer("Q?", "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert not ans.allowed
    assert ans.message_id == "MSG-REF-02"


def test_single_generation_pin_consistent_across_concurrent_publish(tmp_path: Path) -> None:
    """F10: One real generation pin held for the whole request reads consistent content, timestamps, and watermarks."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    t_old = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    cap1 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True, snapshot_at=t_old)
    coord.publish([cap1], "run-1")

    def _publish_newer() -> None:
        cap2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True, snapshot_at=t_old + timedelta(hours=2))
        coord.publish([cap2], "run-2")

    # Publish gen 2 during the request after pin is acquired
    ans = orch.answer(
        "Q?", "alice", source_ids=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL,
        now=t_old + timedelta(hours=1),
        max_age_hours=4.0,
        on_before_release=_publish_newer,
    )
    assert ans.allowed
    assert ans.handoff is not None
    assert ans.handoff.pin.generation == 1
    assert ans.handoff.source_watermarks == (("src_queues", _wm(store.root, "wm-1")),)
    assert ans.evidence_ids == ("E1",)
    assert t_old.isoformat() in (ans.historical_label or "")


def test_replay_idempotent_kills_before_around_after_meta_commit(tmp_path: Path) -> None:
    """F11: Real kills BEFORE (step 3), AROUND (step 4), and AFTER (step 5) meta commit; replay is idempotent."""
    import os

    repo_root = Path(__file__).parents[2]
    env = {**os.environ, "PYTHONPATH": str(repo_root)}

    for kill_step, expect_gen_before_replay in ((3, 1), (4, 1), (5, 2)):
        sub_root = tmp_path / f"kill_step_{kill_step}"
        s = ks.KnowledgeStore(_store_settings(sub_root))
        c = _kr().RefreshCoordinator(s)
        c.publish([c.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)], "run-1")

        ready = tmp_path / f"ready_{kill_step}.flag"
        child_code = (
            "import time; from pathlib import Path; "
            "from autorag.engine import knowledge_model as km, knowledge_refresh as kr, knowledge_store as ks; "
            f"s = ks.KnowledgeStore(ks.StoreSettings(store_folder=r'{sub_root}', commit_lock_wait_sec=2, rename_retry_count=2, rename_retry_wait_ms=10, process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=1)); "
            "c = kr.RefreshCoordinator(s); "
            "it = km.KnowledgeItem(item_id='syn-maple', kind='definition', authority='data_evidence', trust_level='verified', owner='system', subject='s', scope={'source_id': 'src_queues'}, content={'text': 'Queue Maple'}, source=km.ItemSource(kind='sql', locator='src_queues'), provenance=km.Provenance(item_sha256='a'*64), version=1); "
            "cap = c.build_capture('src_queues', [it], 'wm-2', 'c2', complete=True); "
            f"s.kill_hook = lambda step: (Path(r'{ready}').write_text('1'), time.sleep(60)) if step == {kill_step} else None; "
            "c.publish([cap], 'run-2')"
        )
        proc = subprocess.Popen([sys.executable, "-B", "-c", child_code], cwd=repo_root, env=env)
        child_signal.wait_for_ready_file(ready, proc)
        proc.kill()
        proc.wait(timeout=child_signal.child_exit_limit())

        fresh = ks.KnowledgeStore(_store_settings(sub_root))
        fresh.recover()
        assert fresh.active_generation() == expect_gen_before_replay

        # Replay run-2 twice -> both must converge to generation 2, never creating gen 3!
        fc = _kr().RefreshCoordinator(fresh)
        cap2 = fc.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True)
        r_a = fc.publish([cap2], "run-2")
        r_b = fc.publish([cap2], "run-2")
        assert r_a.published and r_a.generation == 2
        assert r_b.published and r_b.generation == 2
        assert fresh.active_generation() == 2
        assert fresh.source_cursors()["src_queues"] == ("c2", _wm(fresh.root, "wm-2"), "run-2")
        with fresh.reader() as reader:
            assert [i.item_id for i in reader.read_items()] == ["syn-maple"]


def test_scheduler_persists_stale_before_invoking_runner(tmp_path: Path) -> None:
    """F13: Scheduler persists stale status BEFORE invoking due runner, and keeps it until success."""
    from autorag.engine import refresh_scheduler as rs

    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = _kr().RefreshCoordinator(store)
    sched = rs.RefreshScheduler(store, coord)
    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    sched.register_schedule("src_sql", next_due_at=t0 - timedelta(hours=1), status="ok")

    observed_during_run: list[str] = []

    def _runner(src_id: str) -> rc.SourceCapture:
        st = sched.get_state(src_id)
        assert st is not None
        observed_during_run.append(st.status)
        return coord.build_capture(src_id, [_make_item({**SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0], "source_id": src_id})], "wm-1", "c1", complete=True)

    res = sched.on_startup_or_wake(_runner, now=t0)
    assert observed_during_run == ["stale"]
    assert res.states["src_sql"].status == "ok"


def test_per_source_max_age_and_historical_label_includes_age(tmp_path: Path) -> None:
    """F14: Per-source max_age_hours overrides apply at runtime; historical label includes snapshot time AND age."""
    from autorag.testsupport.g5_oracle import expected_max_age_for_source

    kr = _kr()
    svc = cfg_mod.ConfigService()
    base = svc.load().to_dict()
    base["refresh"]["per_source_overrides"] = [{"source_id": "src_queues", "max_age_hours": 1}]
    cfg = svc._validate_and_build(base)

    # Use a temporary ConfigService subclass/wrapper returning our in-memory EngineConfig
    class _CfgSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):  # type: ignore[override]
            return cfg

    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl, config_service=_CfgSvc())

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    coord.publish([coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-1")

    exp_limit = expected_max_age_for_source("src_queues", base["refresh"]["per_source_overrides"], 24, 24)
    assert exp_limit == 1.0

    # At 0.5h -> allowed, label has both snapshot time and age
    r_ok = orch.answer("Q?", "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(minutes=30))
    assert r_ok.allowed and r_ok.historical_label is not None
    assert t0.isoformat() in r_ok.historical_label
    assert "0.5" in r_ok.historical_label or "0.50h" in r_ok.historical_label

    # At 2h (>1h override, even though <24h sql_max_age_hours) -> blocked!
    r_exp = orch.answer("Q?", "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=2))
    assert not r_exp.allowed and r_exp.message_id == "MSG-REF-03"


def test_capture_limits_own10_schema_metadata() -> None:
    """F17 / OWN-10: Capture limits have OWN-10 schema metadata (default, recommended, help, range) in config.schema.yaml."""
    svc = cfg_mod.ConfigService()
    schema = svc._schema
    rc_schema = schema.get("refresh_capture", {})
    for key in ("default_max_pages", "default_max_records", "default_sql_page_size", "lookahead_rows"):
        assert key in rc_schema, f"Missing {key} in config.schema.yaml refresh_capture"
        entry = rc_schema[key]
        for field in ("default", "recommended", "help", "range"):
            assert field in entry and entry[field] is not None, f"Missing {field} on refresh_capture.{key}"


def test_capture_limits_no_g1_config_duplicate() -> None:
    """OWN-10: Capture limits must exist only in kit settings (config.schema.yaml/default.yaml), never duplicated in g1_config.yaml."""
    import yaml

    repo_root = Path(__file__).resolve().parents[2]
    g1_path = repo_root / "autorag" / "config" / "g1_config.yaml"
    g1_data = yaml.safe_load(g1_path.read_text(encoding="utf-8")) or {}
    rc_g1 = g1_data.get("refresh_capture") or {}
    forbidden = ("default_max_pages", "default_max_records", "default_sql_page_size", "lookahead_rows")
    found = [k for k in forbidden if k in rc_g1]
    assert not found, f"Duplicate capture limit keys found in g1_config.yaml: {found}"


def test_capture_limits_admin_setting_controls_runtime(tmp_path: Path) -> None:
    """OWN-10: Changing admin refresh_capture.* settings changes RefreshCoordinator runtime capture limits."""
    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["refresh_capture"]["default_max_pages"] = 2
    base_cfg["refresh_capture"]["default_max_records"] = 3
    base_cfg["refresh_capture"]["default_sql_page_size"] = 2
    base_cfg["refresh_capture"]["lookahead_rows"] = 1
    built = base_svc._validate_and_build(
        base_cfg, unlocked_proof_keys=frozenset({"sources.sql_server_enabled"})
    )

    class _OverrideSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    db_path = tmp_path / "own10.sqlite"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, label TEXT NOT NULL, watermark TEXT NOT NULL)")
        for idx in range(1, 5):
            conn.execute("INSERT INTO facts(id, label, watermark) VALUES (?, ?, ?)", (idx, f"Fact {idx}", f"wm-{idx}"))
        conn.commit()

    svc = _OverrideSvc()
    guard = egress_guard.EgressGuard.from_config(svc.load(), config_service=svc)
    from autorag.engine.sql_connector import ReadOnlySqlConnector

    conn = ReadOnlySqlConnector.for_sqlite(
        db_path=db_path, allowed_tables=("facts",), config_service=svc, egress_guard=guard
    )
    assert conn.test_connection().ok
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, config_service=svc)

    # 4 rows > default_max_records=3 -> must fail closed as INCOMPLETE using admin setting
    cap = coord.capture_sql_keyset(
        "src_sql", conn, table="facts", columns=("id", "label", "watermark"),
        key_column="id",
        row_to_item=lambda r: _make_item({"id": f"sql-{r['id']}", "source_id": "src_sql", "text": str(r["label"])}),
        watermark_fn=lambda rows: str(rows[-1]["watermark"]) if rows else "wm-empty",
    )
    assert cap.completeness == rc.Completeness.INCOMPLETE
    conn.close()


def test_sql_keyset_pagination_connector_cap_unruled_truncation_incomplete(tmp_path: Path) -> None:
    """F6: When lookahead cannot fit under sources.max_rows_per_query, read fails closed as INCOMPLETE (no publish/prune/watermark change)."""
    from autorag.engine.sql_connector import ReadOnlySqlConnector

    db_path = tmp_path / "cap.sqlite"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, label TEXT NOT NULL, watermark TEXT NOT NULL)")
        for idx in range(1, 6):
            conn.execute("INSERT INTO facts(id, label, watermark) VALUES (?, ?, ?)", (idx, f"Fact {idx}", f"wm-{idx}"))
        conn.commit()

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["max_rows_per_query"] = 100
    base_cfg["refresh_capture"]["lookahead_rows"] = 100
    built = base_svc._validate_and_build(
        base_cfg, unlocked_proof_keys=frozenset({"sources.sql_server_enabled"})
    )

    class _CapSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _CapSvc()
    guard = egress_guard.EgressGuard.from_config(svc.load(), config_service=svc)
    conn = ReadOnlySqlConnector.for_sqlite(
        db_path=db_path, allowed_tables=("facts",), config_service=svc, egress_guard=guard
    )
    assert conn.test_connection().ok
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, config_service=svc)
    cap = coord.capture_sql_keyset(
        "src_sql", conn, table="facts", columns=("id", "label", "watermark"),
        key_column="id", page_size=100,
        row_to_item=lambda r: _make_item({"id": f"sql-{r['id']}", "source_id": "src_sql", "text": str(r["label"])}),
        watermark_fn=lambda rows: str(rows[-1]["watermark"]) if rows else "wm-empty",
    )
    assert cap.completeness == rc.Completeness.INCOMPLETE
    pub = coord.publish([cap], "run-cap-fail")
    assert not pub.published
    assert store.active_generation() is None
    conn.close()


def test_sql_keyset_pagination_clamps_to_connector_cap_sqlexpress(tmp_path: Path) -> None:
    """F6: Real SQLEXPRESS dummy DB with sources.max_rows_per_query=100, default page_size=100, and 125 rows -> COMPLETE with all 125 rows via paging."""
    import keyring
    from autorag.engine import egress_guard as eg
    from autorag.engine.sql_connector import ReadOnlySqlConnector
    from autorag.proofs import prove_g5_refresh as pgr
    live = pgr.live

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["sql_server_enabled"] = True
    base_cfg["sources"]["python_tds_enabled"] = True
    base_cfg["sources"]["sql_driver"] = "python-tds"
    base_cfg["sources"]["max_rows_per_query"] = 100
    base_cfg["refresh_capture"]["default_sql_page_size"] = 100
    base_cfg["refresh_capture"]["lookahead_rows"] = 1
    base_cfg["network"]["allowed_hosts"] = ["127.0.0.1"]
    built = base_svc._validate_and_build(
        base_cfg,
        unlocked_proof_keys=frozenset(
            {"sources.sql_server_enabled", "sources.python_tds_enabled", "sources.sql_driver"}
        ),
    )

    class _SqlCapSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _SqlCapSvc()
    settings = live._load_proof_settings(svc)
    ro_user = str(settings["username"])
    ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
    if not ro_pw:
        pytest.skip("Missing keyring credential for SQLEXPRESS dummy DB")

    cafile = pgr._resolve_cafile(str(settings["tls_cafile"]))
    host, port = str(settings["host"]), int(settings["port"])
    db_name = "autorag_g5_f6_cap_test"
    tbl_name = "dbo.f6_cap_facts"

    pgr._sqlcmd_exec(
        f"IF DB_ID(N'{db_name}') IS NOT NULL "
        f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{db_name}]; END; "
        f"CREATE DATABASE [{db_name}];"
    )
    try:
        inserts = " ".join(
            f"INSERT INTO {tbl_name}(id, label, watermark) VALUES ({i}, N'Row {i}', N'wm-{i}');"
            for i in range(1, 126)
        )
        pgr._sqlcmd_exec(
            f"CREATE TABLE {tbl_name} (id INT NOT NULL PRIMARY KEY, label NVARCHAR(200) NOT NULL, watermark NVARCHAR(64) NOT NULL); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; "
            f"ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {tbl_name} TO [{ro_user}]; "
            + inserts,
            database=db_name,
        )
        guard = eg.EgressGuard.from_config(svc.load(), config_service=svc)
        guard.allow_loopback_port(port)
        with eg.LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host,
                port=fwd.listen_port,
                database=db_name,
                username=ro_user,
                password=ro_pw,
                allowed_tables=(tbl_name, "f6_cap_facts"),
                tls_cafile=cafile,
                expected_hostname=str(settings["expected_hostname"]),
                config_service=svc,
                egress_guard=guard,
            )
            try:
                assert conn.test_connection().ok
                kr = _kr()
                store = ks.KnowledgeStore(_store_settings(tmp_path / "sql_f6_store"))
                coord = kr.RefreshCoordinator(store, config_service=svc)
                cap = coord.capture_sql_keyset(
                    "src_f6_sql",
                    conn,
                    table=tbl_name,
                    columns=("id", "label", "watermark"),
                    key_column="id",
                    row_to_item=lambda r: _make_item({"id": f"sql-{r['id']}", "source_id": "src_f6_sql", "text": str(r["label"])}),
                    watermark_fn=lambda rows: str(rows[-1]["watermark"]) if rows else "wm-empty",
                )
                assert cap.completeness == rc.Completeness.COMPLETE
                assert len(cap.pages) == 2
                total_captured = sum(len(p.records) for p in cap.pages)
                assert total_captured == 125, f"Expected all 125 rows via paging, got {total_captured}"
                pub = coord.publish([cap], "run-f6-125")
                assert pub.published
                assert store.watermarks(pub.generation)["src_f6_sql"] == "wm-125"
                with store.reader() as reader:
                    assert len(reader.read_items()) == 125
            finally:
                conn.close()
    finally:
        pgr._sqlcmd_exec(
            f"IF DB_ID(N'{db_name}') IS NOT NULL "
            f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{db_name}]; END;"
        )


def test_production_startup_wake_entrypoint_fresh_process(tmp_path: Path) -> None:
    """F12: the real run_startup_or_wake in a fresh process (runner supplied by testsupport via runner_factory): a SQL Server
    source without a stored password -> blocked, nothing published; the same source set to a local SQLite file (server `local`,
    no user name: today's rule) -> ok."""
    import json
    import os
    from autorag.engine import refresh_scheduler as rs

    repo_root = Path(__file__).parents[2]
    store_root = tmp_path / "prod_wake_store"
    db_path = tmp_path / "dummy_wake.sqlite"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, label TEXT NOT NULL, watermark TEXT NOT NULL)")
        conn.execute("INSERT INTO facts(id, label, watermark) VALUES (1, 'Wake Fact 1', 'wm-w1')")
        conn.commit()

    store = ks.KnowledgeStore(_store_settings(store_root))
    coord = _kr().RefreshCoordinator(store)
    sched = rs.RefreshScheduler(store, coord)
    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    sched.register_schedule("src_wake", next_due_at=t0 - timedelta(hours=2))
    sched.record_missed_run("src_wake", missed_at=t0 - timedelta(hours=1))

    env = {**os.environ, "PYTHONPATH": str(repo_root)}

    def wake(connection: dict) -> dict:
        child_script = "\n".join([
            "import json",
            "from autorag.engine import config as cfg_mod, egress_guard as eg, refresh_scheduler as rs",
            "from autorag.testsupport import g5_proof_sources as gps",
            "base_svc = cfg_mod.ConfigService()",
            "base_cfg = base_svc.load().to_dict()",
            f"base_cfg['sources']['sql_connections'] = [{connection!r}]",
            "built = base_svc._validate_and_build(base_cfg)",
            "class Svc(cfg_mod.ConfigService):",
            "    def load(self, overrides=None): return built",
            "svc = Svc()",
            "g = eg.EgressGuard.from_config(svc.load(), config_service=svc)",
            "with g.socket_guard.intercept_sockets():",
            f"    res = rs.run_startup_or_wake(r'{store_root}', source=None, pack=None, runner_factory=gps.facts_runner_factory(sqlite_table='facts', sql_server_table='dbo.facts', key_column='id', text_column='label', watermark_column='watermark'), config_service=svc)",
            f"    gen = rs.ks.KnowledgeStore(rs.ks.StoreSettings(r'{store_root}', 2, 2, 10, 5, 3, 1)).active_generation()",
            "    print(json.dumps({'status': res.states['src_wake'].status, 'err': res.states['src_wake'].last_error_id, 'gen': gen}))",
        ])
        done = subprocess.run([sys.executable, "-B", "-c", child_script], cwd=repo_root, env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout.strip().splitlines()[-1])

    # 1. SQL Server on this computer, no password in the OS vault -> blocked with MSG-ACC-04, nothing published
    blocked = wake({"id": "src_wake", "dialect": "sql_server", "server": "127.0.0.1", "database": "no_such_wake_db",
                    "username": "wake_user_without_password"})
    assert blocked["status"] == "blocked" and blocked["err"] == "MSG-ACC-04" and blocked["gen"] is None

    # 2. the source set to the local file -> the blocked run is caught up in a fresh process
    done = wake({"id": "src_wake", "dialect": "sqlite", "server": "local", "database": str(db_path)})
    assert done["status"] == "ok" and done["err"] is None and done["gen"] == 1


@pytest.mark.parametrize("change", [{"server": "127.0.0.1"}, {"server": "db-server"}, {"username": "someone"},
                                    {"database": "//server/share/facts.sqlite"}],
                         ids=["loopback-address", "other-server", "user-name", "network-share"])
def test_sqlite_source_other_than_the_local_file_is_refused(tmp_path: Path, change: dict) -> None:
    svc = cfg_mod.ConfigService()
    local = {"id": "src", "dialect": "sqlite", "server": "local", "database": str(tmp_path / "facts.sqlite")}
    cfg = svc.load().to_dict()
    cfg["sources"]["sql_connections"] = [local]
    svc._validate_and_build(cfg)  # control: the local file is accepted
    cfg["sources"]["sql_connections"] = [{**local, **change}]
    with pytest.raises(cfg_mod.ConfigError) as refused:
        svc._validate_and_build(cfg)
    assert str(refused.value) == svc.get_message("MSG-SQL-33", server=change.get("server", "local"))  # the SQLite wording


def test_run_startup_or_wake_rejects_runner_and_factory_together(tmp_path: Path) -> None:
    from autorag.engine import refresh_scheduler as rs

    with pytest.raises(ValueError):
        rs.run_startup_or_wake(tmp_path / "s", source=None, pack=None, source_runner=lambda s: None, runner_factory=lambda c, v: (lambda s: None))


def test_run_startup_or_wake_without_runner_fails_closed(tmp_path: Path) -> None:
    """No injected source_runner: a DUE source is not refreshed, becomes stale with MSG-REF-04, no generation, never 'ok'."""
    from autorag.engine import refresh_scheduler as rs

    store_root = tmp_path / "no_runner_store"
    store = ks.KnowledgeStore(_store_settings(store_root))
    coord = _kr().RefreshCoordinator(store)
    sched = rs.RefreshScheduler(store, coord)
    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    sched.register_schedule("src_x", next_due_at=t0 - timedelta(hours=2))
    res = rs.run_startup_or_wake(store_root, source=None, pack=None, now=t0)
    st = res.states["src_x"]
    assert st.status == "stale" and st.last_error_id == "MSG-REF-04" and st.missed_count >= 1
    assert not res.publications["src_x"].published
    assert ks.KnowledgeStore(_store_settings(store_root)).active_generation() is None


def _fixture_snapshot_file() -> Path:
    from autorag.proofs import g3_proof_common

    return g3_proof_common.FIXTURE_SNAPSHOT


def _pack_store(tmp_path: Path, pack_name: str):
    """Store whose first generation carries a pack-only hidden name (not in config)."""
    import json as _json

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_q",))
    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    item = km.KnowledgeItem(
        item_id="ev-1", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="pack", scope={"source_id": "src_q", "column": "queue_name"}, content={"text": f"Customer {pack_name} owns queue", "value": "Queue"},
        source=km.ItemSource(kind="sql", locator="src_q"), provenance=km.Provenance(item_sha256="c" * 64), version=1,
    )
    store.publish({
        ks.ITEMS_FILE_NAME: [item],
        "hidden_names.json": _json.dumps([pack_name]).encode("utf-8"),
        "snapshot.json": _fixture_snapshot_file().read_bytes(),
    })
    return kr, store, acl, item, t0


def test_pack_only_hidden_name_stays_masked_after_refresh(tmp_path: Path) -> None:
    """F5 fix3: refresh carries hidden_names.json + snapshot.json forward; pack-only name stays masked."""
    pack_name = "ZzPackOnlySecretName"
    kr, store, acl, item, t0 = _pack_store(tmp_path, pack_name)
    coord = kr.RefreshCoordinator(store)
    new_item = item.model_copy(update={"item_id": "ev-2"})
    pub = coord.publish([coord.build_capture("src_q", [new_item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-x")
    assert pub.published
    gdir = store.gen_dir(pub.generation)
    assert (gdir / "hidden_names.json").is_file()
    assert (gdir / "snapshot.json").is_file()
    orch = kr.AnswerOrchestrator(store, acl)
    r = orch.answer("Q?", "alice", source_ids=("src_q",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert r.allowed and pack_name not in r.answer
    assert all(pack_name not in e for e in r.evidence_ids)


def test_missing_hidden_names_file_refuses_incl_cache_hit(tmp_path: Path) -> None:
    """F5 fix3: pack lists hidden_names.json but file is gone -> MSG-PRV-01 refusal, also on cache-hit path."""
    pack_name = "ZzPackOnlySecretName"
    kr, store, acl, item, t0 = _pack_store(tmp_path, pack_name)
    coord = kr.RefreshCoordinator(store)
    pub = coord.publish([coord.build_capture("src_q", [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-y")
    orch = kr.AnswerOrchestrator(store, acl)
    ok = orch.answer("Q?", "alice", source_ids=("src_q",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert ok.allowed
    hit = orch.answer("Q?", "alice", source_ids=("src_q",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert hit.allowed and hit.from_cache
    (store.gen_dir(pub.generation) / "hidden_names.json").unlink()
    for _ in range(2):  # second call exercises the cache-hit path
        res = orch.answer("Q?", "alice", source_ids=("src_q",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
        assert not res.allowed and res.message_id == "MSG-PRV-01"
        assert res.answer == "" and res.evidence_ids == ()
    orch2 = kr.AnswerOrchestrator(store, acl)
    res2 = orch2.answer("Q?", "alice", source_ids=("src_q",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res2.allowed and res2.message_id == "MSG-PRV-01"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'a :x b' AS c",
        "SELECT 1 -- note :x here\n",
        "SELECT 1 /* note :x */ AS c",
        "SELECT 1 /* outer /* inner :x */ still :x */",
        "SELECT [col :x] FROM t",
        'SELECT "col :x" FROM t',
        "SELECT 'it''s :x' AS c",
        "SELECT [a]]:x] FROM t",
    ],
)
def test_bind_named_params_leaves_literals_comments_brackets_unchanged(sql: str) -> None:
    from autorag.engine.sql_connector import bind_named_params

    assert bind_named_params(sql, {"x"}) == sql


def test_bind_named_params_binds_code_text_only() -> None:
    from autorag.engine.sql_connector import bind_named_params

    out = bind_named_params("SELECT id FROM t WHERE a = :x AND b = ':x' -- :x\nAND c > :y AND d = :unknown", {"x", "y"})
    assert out == "SELECT id FROM t WHERE a = %(x)s AND b = ':x' -- :x\nAND c > %(y)s AND d = :unknown"


def test_sql_injection_value_returns_no_extra_rows_sqlexpress() -> None:
    """Security: injection value " OR 1=1--" is data only; a ':v' inside a literal is not bound (live dummy DB)."""
    import keyring
    from autorag.engine import egress_guard as eg
    from autorag.engine.sql_connector import ReadOnlySqlConnector
    from autorag.proofs import prove_g5_refresh as pgr
    live = pgr.live

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["sql_server_enabled"] = True
    base_cfg["sources"]["python_tds_enabled"] = True
    base_cfg["sources"]["sql_driver"] = "python-tds"
    base_cfg["network"]["allowed_hosts"] = ["127.0.0.1"]
    built = base_svc._validate_and_build(
        base_cfg,
        unlocked_proof_keys=frozenset({"sources.sql_server_enabled", "sources.python_tds_enabled", "sources.sql_driver"}),
    )

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _Svc()
    settings = live._load_proof_settings(svc)
    ro_user = str(settings["username"])
    ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
    if not ro_pw:
        pytest.skip("Missing keyring credential for SQLEXPRESS dummy DB")
    cafile = pgr._resolve_cafile(str(settings["tls_cafile"]))
    host, port = str(settings["host"]), int(settings["port"])
    db_name = "autorag_g5_bind_test"
    tbl = "dbo.bind_facts"
    drop = (
        f"IF DB_ID(N'{db_name}') IS NOT NULL "
        f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{db_name}]; END;"
    )
    pgr._sqlcmd_exec(drop + f" CREATE DATABASE [{db_name}];")
    try:
        pgr._sqlcmd_exec(
            f"CREATE TABLE {tbl} (id INT NOT NULL PRIMARY KEY, label NVARCHAR(200) NOT NULL); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {tbl} TO [{ro_user}]; "
            f"INSERT INTO {tbl}(id, label) VALUES (1, N'alpha'); INSERT INTO {tbl}(id, label) VALUES (2, N'beta'); "
            f"INSERT INTO {tbl}(id, label) VALUES (3, N'x :v');",
            database=db_name,
        )
        guard = eg.EgressGuard.from_config(svc.load(), config_service=svc)
        guard.allow_loopback_port(port)
        with eg.LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host, port=fwd.listen_port, database=db_name, username=ro_user, password=ro_pw,
                allowed_tables=(tbl, "bind_facts"), tls_cafile=cafile,
                expected_hostname=str(settings["expected_hostname"]), config_service=svc, egress_guard=guard,
            )
            try:
                assert conn.test_connection().ok
                evil = "' OR 1=1--"
                assert conn.execute_query(f"SELECT id FROM {tbl} WHERE label = :v", {"v": evil}) == []
                assert conn.execute_query(f"SELECT id FROM {tbl} WHERE label = :v", {"v": " OR 1=1--"}) == []
                # ':v' inside the literal stays literal text: matches only the row whose label is exactly 'x :v'
                rows = conn.execute_query(f"SELECT id FROM {tbl} WHERE label = 'x :v' AND id > :v", {"v": 0})
                assert [r["id"] for r in rows] == [3]
                rows = conn.execute_query(f"SELECT id FROM {tbl} WHERE label = 'x :v'", {"v": evil})
                assert [r["id"] for r in rows] == [3]
            finally:
                conn.close()
    finally:
        pgr._sqlcmd_exec(drop)


def _real_privacy_snapshot(tmp_path: Path, columns: tuple[str, ...] = ("order_id", "total")):
    """Run the product discovery scanner against a real synthetic SQLite source."""
    from autorag.tests.test_g2_discovery import _cfg, _mini_world, _sqlite_scan

    tmp_path.mkdir(parents=True, exist_ok=True)
    declarations = ", ".join(f'"{name}" TEXT' for name in columns)
    world = _mini_world(tmp_path, [f"CREATE TABLE orders ({declarations})"])
    return _sqlite_scan(world, _cfg())


def _privacy_world(
    tmp_path: Path,
    source_items: dict[str, tuple[str, ...]],
    *,
    snapshot=None,
    hidden_names: tuple[str, ...] = (),
    loader_names: tuple[str, ...] | None = None,
    source_kind: str = "pack",  # Rule 2a: a pack item about a hidden field keeps its cleaned text; "sql" -> Rule 2b (unusable)
):
    import json

    tmp_path.mkdir(parents=True, exist_ok=True)
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    sources = tuple(source_items)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], sources)
    now = datetime(2026, 12, 21, 8, tzinfo=timezone.utc)
    at_publish = tuple(sorted(set(hidden_names) | set(loader_names or ())))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: at_publish)
    captures = []
    index = 0
    for source_id, columns in source_items.items():
        items = []
        for column in columns:
            index += 1
            items.append(km.KnowledgeItem(
                item_id=f"ev-{index}", kind="definition", authority="data_evidence", trust_level="verified",
                owner="system", subject="synthetic field", scope={"source_id": source_id, "column": column},
                content={"text": f"Value for {column}", "value": "open"}, source=km.ItemSource(kind=source_kind, locator=source_id),
                provenance=km.Provenance(item_sha256=f"{index:x}" * 64), version=1,
            ))
        captures.append(coord.build_capture(source_id, items, f"wm-{source_id}", f"c-{source_id}", complete=True, snapshot_at=now))
    published = coord.publish(captures, "privacy-run")
    assert published.published
    gen_dir = store.gen_dir(published.generation)
    if snapshot is not None:
        (gen_dir / "snapshot.json").write_text(snapshot.model_dump_json(), encoding="utf-8")
    (gen_dir / "hidden_names.json").write_text(json.dumps(list(hidden_names)), encoding="utf-8")
    loader_values = list(loader_names) if loader_names is not None else None
    loader = (lambda cfg, reader: tuple(loader_values)) if loader_values is not None else None
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    return kr, store, orch, now, loader_values


def _privacy_answer(orch, source_ids: tuple[str, ...], now: datetime, **kwargs):
    return orch.answer("Q?", "alice", source_ids=source_ids, mode=rc.FreshnessMode.HISTORICAL,
                       now=now, max_age_hours=4.0, **kwargs)


def _real_sql_capture(coord, source_id: str, tmp_path: Path, *, add_customer: bool = False, total: int = 3):
    from autorag.tests.test_g2_discovery import _attached_connector, _cfg, _mini_world

    tmp_path.mkdir(parents=True, exist_ok=True)
    customer_col = ", customer_email TEXT" if add_customer else ""
    insert_cols = "order_id, total, customer_email" if add_customer else "order_id, total"
    statements = [f"CREATE TABLE orders (order_id INTEGER PRIMARY KEY, total INTEGER{customer_col})"]
    for row_id in range(1, 31):
        if add_customer:
            statements.append(
                f"INSERT INTO orders({insert_cols}) VALUES ({row_id}, {total + row_id}, 'user{row_id}@example.invalid')"
            )
        else:
            statements.append(f"INSERT INTO orders({insert_cols}) VALUES ({row_id}, {total + row_id})")
    world = _mini_world(tmp_path, statements)
    config_service = cfg_mod.ConfigService()
    config_data = config_service.load().to_dict()
    config_data["sources"]["max_rows_per_query"] = 100
    config = config_service._validate_and_build(
        config_data, unlocked_proof_keys=frozenset({"sources.sql_server_enabled"})
    )
    connector = _attached_connector(world, ["orders"], config)
    try:
        assert connector.test_connection().ok
        return coord.capture_sql_keyset(
            source_id, connector, table="orders",
            columns=("order_id", "total", "customer_email") if add_customer else ("order_id", "total"),
            key_column="order_id",
            row_to_item=lambda row: km.KnowledgeItem(
                item_id=f"{source_id}-{row['order_id']}", kind="definition", authority="data_evidence",
                trust_level="verified", owner="system", subject="orders",
                scope={"source_id": source_id}, content={"text": f"Total {row['total']}"},
                source=km.ItemSource(kind="sql", locator=source_id),
                provenance=km.Provenance(item_sha256="b" * 64), version=1,
            ),
            watermark_fn=lambda rows: "|".join(str(row["total"]) for row in rows),
        )
    finally:
        connector.close()


def test_g5_real_clean_refreshes_and_new_customer_column_is_source_local(tmp_path: Path) -> None:
    import json

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_a", "src_b"))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    first = [
        _real_sql_capture(coord, "src_a", tmp_path / "a1", total=3),
        _real_sql_capture(coord, "src_b", tmp_path / "b1", total=5),
    ]
    assert coord.publish(first, "classification-run-1").published
    proof = json.loads((store.gen_dir(store.active_generation()) / "source_classifications.json").read_text(encoding="utf-8"))
    assert proof["src_a"]["state"] == "clean"
    assert proof["src_a"]["sampling"]["method"] == "discovery.scan"
    assert proof["src_a"]["sampling"]["sampled_rows"] <= proof["src_a"]["sampling"]["population_rows"]
    for source_id in ("src_a", "src_b"):
        answer = _privacy_answer(orch, (source_id,), datetime.now(timezone.utc))
        assert answer.allowed

    second = [
        _real_sql_capture(coord, "src_a", tmp_path / "a2", total=7),
        _real_sql_capture(coord, "src_b", tmp_path / "b2", total=9),
    ]
    assert coord.publish(second, "classification-run-2").published
    for source_id in ("src_a", "src_b"):
        answer = _privacy_answer(orch, (source_id,), datetime.now(timezone.utc))
        assert answer.allowed

    third = [
        _real_sql_capture(coord, "src_a", tmp_path / "a3", add_customer=True, total=11),
        _real_sql_capture(coord, "src_b", tmp_path / "b3", total=13),
    ]
    assert coord.publish(third, "classification-run-3").published
    refused = _privacy_answer(orch, ("src_a",), datetime.now(timezone.utc))
    released = _privacy_answer(orch, ("src_b",), datetime.now(timezone.utc))
    assert not refused.allowed and refused.message_id == "MSG-PRV-01" and not refused.answer and not refused.evidence_ids
    assert released.allowed


def test_g5_failed_classification_is_source_local_and_preserves_other_source_proof(tmp_path: Path, monkeypatch) -> None:
    from autorag.engine import sensitive

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_a", "src_b"))
    coord = kr.RefreshCoordinator(store)
    a = coord.build_capture("src_a", [
        km.KnowledgeItem(item_id="a-1", kind="definition", authority="data_evidence", trust_level="verified",
                         owner="system", subject="a", scope={"source_id": "src_a", "column": "queue_name"},
                         content={"text": "Queue A", "value": "Queue A"}, source=km.ItemSource(kind="sql", locator="src_a"),
                         provenance=km.Provenance(item_sha256="a" * 64), version=1)
    ], "a1", "a1", complete=True)
    b = coord.build_capture("src_b", [
        km.KnowledgeItem(item_id="b-1", kind="definition", authority="data_evidence", trust_level="verified",
                         owner="system", subject="b", scope={"source_id": "src_b", "column": "queue_name"},
                         content={"text": "Queue B", "value": "Queue B"}, source=km.ItemSource(kind="sql", locator="src_b"),
                         provenance=km.Provenance(item_sha256="b" * 64), version=1)
    ], "b1", "b1", complete=True)
    assert coord.publish([a, b], "classification-seed").published

    original = sensitive.SensitivePolicy.classify_column
    def fail_b(self, name, values):
        if name == "queue_name" and list(values) == ["Queue B2"]:
            raise RuntimeError("synthetic classification failure")
        return original(self, name, values)
    monkeypatch.setattr(sensitive.SensitivePolicy, "classify_column", fail_b)
    b2 = coord.build_capture("src_b", [
        km.KnowledgeItem(item_id="b-2", kind="definition", authority="data_evidence", trust_level="verified",
                         owner="system", subject="b", scope={"source_id": "src_b", "column": "queue_name"},
                         content={"text": "Queue B2", "value": "Queue B2"}, source=km.ItemSource(kind="sql", locator="src_b"),
                         provenance=km.Provenance(item_sha256="c" * 64), version=1)
    ], "b2", "b2", complete=True)
    assert coord.publish([b2], "classification-failure").published
    orch = kr.AnswerOrchestrator(store, acl)
    prior = _privacy_answer(orch, ("src_a",), datetime.now(timezone.utc))
    unknown = _privacy_answer(orch, ("src_b",), datetime.now(timezone.utc))
    assert prior.allowed
    assert not unknown.allowed and unknown.message_id == "MSG-PRV-01" and not unknown.answer and not unknown.evidence_ids


def test_g5_astra_unclassified_free_text_refuses_empty_output(tmp_path: Path) -> None:
    """Astra regression: an unclassified free-text source never releases its values."""
    kr, store, orch, now, _ = _privacy_world(tmp_path, {"src_cust": ()})
    item = km.KnowledgeItem(
        item_id="astra-customer", kind="definition", authority="data_evidence", trust_level="verified",
        owner="system", subject="customer contact", scope={"source_id": "src_cust"},
        content={"text": "Customer ZetaPackOnlyCust email is alice@example.com"},
        source=km.ItemSource(kind="sql", locator="src_cust"),
        provenance=km.Provenance(item_sha256="d" * 64), version=1,
    )
    coord = kr.RefreshCoordinator(store)
    cap = coord.build_capture("src_cust", [item], "wm-c", "c-c", complete=True, snapshot_at=now)
    assert coord.publish([cap], "astra-run").published
    res = _privacy_answer(orch, ("src_cust",), now)
    assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == "" and res.evidence_ids == ()


@pytest.mark.parametrize("snapshot_state", ["absent", "unchecked", "unreadable", "partial"])
def test_g5_unknown_discovery_states_refuse(tmp_path: Path, snapshot_state: str) -> None:
    snapshot = _real_privacy_snapshot(tmp_path / "scan") if snapshot_state != "absent" else None
    if snapshot_state == "unchecked":
        snapshot.tables[0].columns[0].checked = False
    elif snapshot_state == "unreadable":
        snapshot.tables[0].columns[0].unreadable = True
    elif snapshot_state == "partial":
        _, _, orch, now, _ = _privacy_world(tmp_path / "world", {"src_a": (), "src_b": ()}, snapshot=snapshot)
        res = _privacy_answer(orch, ("src_a", "src_b"), now)
        assert not res.allowed and res.message_id == "MSG-PRV-01" and not res.answer and not res.evidence_ids
        return
    _, _, orch, now, _ = _privacy_world(tmp_path / "world", {"src_b": ()}, snapshot=snapshot)
    res = _privacy_answer(orch, ("src_b",), now)
    assert not res.allowed and res.message_id == "MSG-PRV-01" and not res.answer and not res.evidence_ids


def _classification_row(store, source_id: str) -> dict:
    """The recorded privacy classification of one source in the active generation."""
    import json

    raw = (store.gen_dir(store.active_generation()) / "source_classifications.json").read_text(encoding="utf-8")
    return json.loads(raw)[source_id]


def _all_stored_items_usable(store) -> bool:
    """fix19d condition 2: with every item usable, a refusal can only come from the classification (not from Rule 2b)."""
    parsed = _stored_parsed(store, store.active_generation())
    return bool(parsed) and all(item["usable"] for item in parsed)


def _sensitive_fields(row: dict) -> set[str]:
    return {str(f["name"]) for f in row.get("fields", []) if f.get("sensitive")}


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_empty_loader_or_file_hide_list_refuses_customer_source(tmp_path: Path, path: str) -> None:
    _, store, orch, now, _ = _privacy_world(
        tmp_path, {"src_cust": ("customer_email",)}, loader_names=() if path == "loader" else None
    )
    res = _privacy_answer(orch, ("src_cust",), now)
    assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == "" and res.evidence_ids == ()
    row = _classification_row(store, "src_cust")  # fix19d condition 2: the refusal comes from the classification
    assert _all_stored_items_usable(store) and row["state"] == "has" and "customer_email" in _sensitive_fields(row)


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_customer_fields_require_complete_hide_list(tmp_path: Path, path: str) -> None:
    _, store, orch, now, _ = _privacy_world(
        tmp_path, {"src_cust": ("customer_email", "email_address")}, hidden_names=("customer_email",),
        loader_names=("customer_email",) if path == "loader" else None,
    )
    res = _privacy_answer(orch, ("src_cust",), now)
    assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == "" and res.evidence_ids == ()
    row = _classification_row(store, "src_cust")  # fix19d condition 2: email_address is sensitive and not on the hide list
    assert _all_stored_items_usable(store) and row["state"] == "has" and "email_address" in _sensitive_fields(row)


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_source_coverage_is_per_source(tmp_path: Path, path: str) -> None:
    _, store, orch, now, _ = _privacy_world(
        tmp_path, {"src_a": ("customer_email",), "src_b": ()}, hidden_names=("customer_email",),
        loader_names=("customer_email",) if path == "loader" else None,
    )
    for sources in (("src_b",), ("src_a", "src_b")):
        res = _privacy_answer(orch, sources, now)
        assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == "" and res.evidence_ids == ()
    row_b = _classification_row(store, "src_b")  # fix19d condition 2: src_b has no classification proof; src_a's item is usable
    assert _all_stored_items_usable(store) and row_b["state"] == "unknown" and row_b["reason"] == "not_classified"


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_fully_covered_customer_source_still_answers(tmp_path: Path, path: str) -> None:
    _, _, orch, now, _ = _privacy_world(
        tmp_path, {"src_cust": ("customer_email",)}, hidden_names=("customer_email",),
        loader_names=("customer_email",) if path == "loader" else None,
    )
    res = _privacy_answer(orch, ("src_cust",), now)
    assert res.allowed and res.answer == "Value for (hidden field)"


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_fully_covered_sql_source_item_about_the_hidden_field_refuses(tmp_path: Path, path: str) -> None:
    """fix19d condition 1 (Rule 2b stays covered on this path): the same world with source kind sql -> the item about the hidden
    field is unusable, the answer is MSG-PRV-01, empty, without evidence ids, and 'customer_email' is nowhere in the result."""
    _, store, orch, now, _ = _privacy_world(
        tmp_path, {"src_cust": ("customer_email",)}, hidden_names=("customer_email",),
        loader_names=("customer_email",) if path == "loader" else None, source_kind="sql",
    )
    res = _privacy_answer(orch, ("src_cust",), now)
    assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == "" and res.evidence_ids == ()
    assert "customer_email" not in repr(res).casefold()
    parsed = _stored_parsed(store, store.active_generation())
    assert len(parsed) == 1 and not parsed[0]["usable"] and parsed[0]["unusable_reason"] == "MSG-PRV-01"
    _assert_hidden_absent(parsed, names=("customer_email",), values=("open",))


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_real_discovery_clean_source_answers(tmp_path: Path, path: str) -> None:
    """Normal SQL source setup and refresh classification supply the clean proof."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_clean",))
    coord = kr.RefreshCoordinator(store)
    capture = _real_sql_capture(coord, "src_clean", tmp_path / "sql", total=17)
    assert coord.publish([capture], "real-clean-source").published
    now = datetime.now(timezone.utc)
    loader = (lambda cfg, reader: ()) if path == "loader" else None
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    res = _privacy_answer(orch, ("src_clean",), now)
    assert res.allowed and "Total" in res.answer


def test_g5_production_sql_loader_refuses_when_catalog_scan_fails(tmp_path: Path, monkeypatch) -> None:
    """D2: no fallback - if the catalog scan fails, every SQL source is unknown and refuses (was: clean source answered)."""
    import json
    from autorag.engine import discovery

    clean_db = tmp_path / "clean.sqlite"
    customer_db = tmp_path / "customer.sqlite"
    for path, include_customer in ((clean_db, False), (customer_db, True)):
        with closing(sqlite3.connect(path)) as conn:
            customer_decl = ", customer_email TEXT" if include_customer else ""
            conn.execute(f"CREATE TABLE facts(id INTEGER PRIMARY KEY, label TEXT NOT NULL, watermark TEXT NOT NULL{customer_decl})")
            for row_id in range(1, 31):
                values = (row_id, f"Queue {row_id}", f"wm-{row_id}")
                if include_customer:
                    conn.execute(
                        "INSERT INTO facts(id, label, watermark, customer_email) VALUES (?, ?, ?, ?)",
                        (*values, f"person{row_id}@example.invalid"),
                    )
                else:
                    conn.execute("INSERT INTO facts(id, label, watermark) VALUES (?, ?, ?)", values)
            conn.commit()

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["sql_connections"] = [
        {"id": "src_sql_clean", "dialect": "sqlite", "server": "local", "database": str(clean_db)},
        {"id": "src_sql_customer", "dialect": "sqlite", "server": "local", "database": str(customer_db)},
    ]
    built = base_svc._validate_and_build(base_cfg)

    class _SqlLoaderSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _SqlLoaderSvc()
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, config_service=svc)
    def catalog_unavailable(*args, **kwargs):
        raise RuntimeError("catalog listing unavailable")
    monkeypatch.setattr(discovery, "scan", catalog_unavailable)

    from autorag.testsupport import g5_proof_sources as gps

    runner = gps.make_facts_source_runner(
        coord, svc, sqlite_table="facts", sql_server_table="dbo.facts",
        key_column="id", text_column="label", watermark_column="watermark",
    )
    captures = [runner("src_sql_clean"), runner("src_sql_customer")]
    published = coord.publish(captures, "sql-loader-schema-regression")
    assert published.published
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_sql_clean", "src_sql_customer"))
    orch = kr.AnswerOrchestrator(store, acl, config_service=svc)
    now = datetime.now(timezone.utc)
    clean = _privacy_answer(orch, ("src_sql_clean",), now)
    customer = _privacy_answer(orch, ("src_sql_customer",), now)
    assert not clean.allowed and clean.message_id == "MSG-PRV-01" and not clean.answer and not clean.evidence_ids
    record = json.loads((store.gen_dir(published.generation) / "source_classifications.json").read_text(encoding="utf-8"))
    assert record["src_sql_clean"]["state"] == "unknown" and record["src_sql_clean"]["reason"] == "scan_failed:RuntimeError"
    assert not customer.allowed and customer.message_id == "MSG-PRV-01" and not customer.answer and not customer.evidence_ids


@pytest.mark.parametrize("path", ["file", "loader"])
def test_g5_classification_is_rechecked_on_warm_cache(tmp_path: Path, path: str) -> None:
    import json

    _, store, orch, now, loader_values = _privacy_world(
        tmp_path, {"src_cust": ("customer_email", "email_address")},
        hidden_names=("customer_email", "email_address"),
        loader_names=("customer_email", "email_address") if path == "loader" else None,
    )
    first = _privacy_answer(orch, ("src_cust",), now)
    assert first.allowed and not first.from_cache
    if path == "loader":
        assert loader_values is not None
        loader_values.remove("email_address")
    else:
        (store.gen_dir(first.handoff.pin.generation) / "hidden_names.json").write_text(
            json.dumps(["customer_email"]), encoding="utf-8"
        )
    second = _privacy_answer(orch, ("src_cust",), now)
    assert not second.allowed and second.message_id == "MSG-PRV-01" and second.answer == "" and second.evidence_ids == ()
    assert _all_stored_items_usable(store)  # fix19d condition 2: the refusal comes from the classification, not an unusable item
    assert "email_address" in _sensitive_fields(_classification_row(store, "src_cust"))


def test_g5_old_global_snapshot_does_not_prove_source(tmp_path: Path) -> None:
    """A clean global discovery snapshot without per-source classification is not proof."""
    snapshot = _real_privacy_snapshot(tmp_path / "unrelated-scan")
    _, store, orch, now, _ = _privacy_world(tmp_path / "world", {"src_unclassified": ()}, snapshot=snapshot)
    gen_dir = store.gen_dir(store.active_generation())
    assert (gen_dir / "snapshot.json").exists()
    assert not _privacy_answer(orch, ("src_unclassified",), now).allowed


def test_g5_empty_source_set_is_unknown_and_refuses(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    orch = kr.AnswerOrchestrator(store, acl)
    res = _privacy_answer(orch, (), datetime(2026, 12, 21, 8, tzinfo=timezone.utc))
    # Reversed (was MSG-PRV-01): authorization is checked before privacy; an unauthorized caller gets MSG-ACL-01.
    assert not res.allowed and res.message_id == "MSG-ACL-01" and not res.answer and not res.evidence_ids


def test_g5_authorized_user_with_privacy_failure_still_gets_prv01(tmp_path: Path) -> None:
    """Privacy stays fail-closed for an AUTHORIZED user on a published generation."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_w",))
    coord = kr.RefreshCoordinator(store)
    item = km.KnowledgeItem(
        item_id="ev-p", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="queues", scope={"source_id": "src_w", "column": "fact"}, content={"text": "Queue Elm"},
        source=km.ItemSource(kind="sql", locator="src_w"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
    )
    assert coord.publish([coord.build_capture("src_w", [item], "wm", "c1", complete=True)], "p-run").published
    # content has no values: the source is unknown to classification, so privacy refuses.
    orch = kr.AnswerOrchestrator(store, acl)
    allowed_user = _privacy_answer(orch, ("src_w",), datetime.now(timezone.utc))
    assert not allowed_user.allowed and allowed_user.message_id == "MSG-PRV-01" and not allowed_user.answer
    denied_user = orch.answer("Q?", "bob", source_ids=("src_w",), mode=rc.FreshnessMode.HISTORICAL,
                              now=datetime.now(timezone.utc), max_age_hours=4.0)
    assert denied_user.message_id == "MSG-ACL-01"


def test_new_source_with_customer_field_no_hidelist_refused_incl_cache_hit(tmp_path: Path) -> None:
    """A(1): New source with a customer/personal field and missing (or empty) hide-list refuses MSG-PRV-01, even with a warm cache."""
    import json as _json

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_cust",))
    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    pack_only_name = "ZetaPackOnlyCust"
    item = km.KnowledgeItem(
        item_id="ev-cust-1",
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="customer contact",
        scope={"source_id": "src_cust", "column": "customer_email"},
        content={
            "text": f"Customer {pack_only_name} email is alice@example.com",
            "columns": ["customer_email", "order_id"],
            "row": {"order_id": 1001},
        },
        source=km.ItemSource(kind="pack", locator="src_cust"),
        provenance=km.Provenance(item_sha256="d" * 64),
        version=1,
    )
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: ("customer_email",))
    pub = coord.publish([coord.build_capture("src_cust", [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-cust-1")
    assert pub.published

    hide_path = store.gen_dir(pub.generation) / "hidden_names.json"
    # (1) Valid hide-list first so the orchestrator cache is genuinely warm.
    hide_path.write_text(_json.dumps([pack_only_name, "customer_email"]), encoding="utf-8")
    orch = kr.AnswerOrchestrator(store, acl)
    warm = orch.answer("Q?", "alice", source_ids=("src_cust",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert warm.allowed and not warm.from_cache
    assert pack_only_name not in warm.answer
    assert len(orch._cache) == 1

    # (2) Remove hide-list for that generation via production path (no mocks).
    hide_path.unlink()
    assert not hide_path.exists()

    # (3) Same question on the warm orchestrator MUST refuse MSG-PRV-01 before cache lookup.
    res = orch.answer("Q?", "alice", source_ids=("src_cust",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res.allowed and res.message_id == "MSG-PRV-01"
    assert not res.from_cache
    assert res.answer == "" and res.evidence_ids == ()
    assert pack_only_name not in res.answer and "alice@example.com" not in res.answer

    # Empty hide-list [] on the same warm orchestrator also refuses MSG-PRV-01.
    hide_path.write_text(_json.dumps([]), encoding="utf-8")
    res_empty = orch.answer("Q?", "alice", source_ids=("src_cust",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res_empty.allowed and res_empty.message_id == "MSG-PRV-01"
    assert not res_empty.from_cache
    assert res_empty.answer == "" and res_empty.evidence_ids == ()
    assert pack_only_name not in res_empty.answer and "alice@example.com" not in res_empty.answer
    # fix19d condition 2: the item is usable, so both refusals come from the classification (customer_email not covered).
    row = _classification_row(store, "src_cust")
    assert _all_stored_items_usable(store) and row["state"] == "has" and "customer_email" in _sensitive_fields(row)


def test_source_with_zero_customer_fields_no_hidelist_answers(tmp_path: Path) -> None:
    """A(2): Source with zero customer/personal fields and no hide-list is permitted to answer."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_clean",))
    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    item = km.KnowledgeItem(
        item_id="ev-clean-1",
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="order count",
        scope={"source_id": "src_clean", "column": "order_id"},
        content={"text": "Total orders 42", "columns": ["order_id", "amount"], "row": {"order_id": 7, "amount": 42}},
        source=km.ItemSource(kind="sql", locator="src_clean"),
        provenance=km.Provenance(item_sha256="e" * 64),
        version=1,
    )
    coord = kr.RefreshCoordinator(store)
    pub = coord.publish([coord.build_capture("src_clean", [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-clean-1")
    assert pub.published
    orch = kr.AnswerOrchestrator(store, acl)
    res = orch.answer("Q?", "alice", source_ids=("src_clean",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert res.allowed and "42" in res.answer


def test_classification_unreadable_refused(tmp_path: Path) -> None:
    """A(3): When field classification itself cannot be loaded, answer refuses MSG-PRV-01."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_clean",))
    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    item = km.KnowledgeItem(
        item_id="ev-clean-2",
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="order count",
        scope={"source_id": "src_clean", "column": "order_id"},
        content={"text": "Total orders 7"},
        source=km.ItemSource(kind="sql", locator="src_clean"),
        provenance=km.Provenance(item_sha256="f" * 64),
        version=1,
    )
    coord = kr.RefreshCoordinator(store)
    from autorag.engine import sensitive
    original = sensitive.SensitivePolicy.classify_column
    def broken_policy(self, name, values):
        raise RuntimeError("classification floor unreadable")
    sensitive.SensitivePolicy.classify_column = broken_policy
    try:
        coord.publish([coord.build_capture("src_clean", [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-clean-2")
    finally:
        sensitive.SensitivePolicy.classify_column = original

    orch = kr.AnswerOrchestrator(store, acl)
    res = orch.answer("Q?", "alice", source_ids=("src_clean",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res.allowed and res.message_id == "MSG-PRV-01"
    assert res.answer == "" and res.evidence_ids == ()


def test_publish_fails_closed_when_privacy_file_missing_from_active_gen(tmp_path: Path) -> None:
    """B: Deleting hidden_names.json from gen 1 -> publish fails closed (no gen 2, run failed with message_id, answers refuse)."""
    pack_name = "ZzPackOnlySecretName"
    kr, store, acl, item, t0 = _pack_store(tmp_path, pack_name)
    assert store.active_generation() == 1
    (store.gen_dir(1) / "hidden_names.json").unlink()

    coord = kr.RefreshCoordinator(store)
    new_item = item.model_copy(update={"item_id": "ev-2"})
    pub = coord.publish([coord.build_capture("src_q", [new_item], "wm-2", "c2", complete=True, snapshot_at=t0)], "run-drop-1")
    assert not pub.published
    assert pub.generation == 1
    assert pub.message_id == "MSG-PRV-01"
    assert store.active_generation() == 1
    assert not store.gen_dir(2).exists()
    with store._conn() as conn:  # noqa: SLF001
        row = conn.execute("SELECT state FROM refresh_runs WHERE run_id = ?", ("run-drop-1",)).fetchone()
        assert row is not None and row[0] == "failed"

    orch = kr.AnswerOrchestrator(store, acl)
    res = orch.answer("Q?", "alice", source_ids=("src_q",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not res.allowed and res.message_id == "MSG-PRV-01"
    assert pack_name not in res.answer


def test_bind_named_params_escapes_percent_in_code_and_literals() -> None:
    """C: bind_named_params escapes literal % as %% so pytds dict formatting preserves LIKE '%a%', modulo, and '%(v)s'."""
    from autorag.engine.sql_connector import bind_named_params

    sql = "SELECT id FROM t WHERE label LIKE '%a%' AND (id % 2) = :m AND note = '%(v)s' AND id > :v"
    bound = bind_named_params(sql, {"m", "v"})
    assert bound == "SELECT id FROM t WHERE label LIKE '%%a%%' AND (id %% 2) = %(m)s AND note = '%%(v)s' AND id > %(v)s"
    formatted = bound % {"m": "@P1", "v": "@P2"}
    assert formatted == "SELECT id FROM t WHERE label LIKE '%a%' AND (id % 2) = @P1 AND note = '%(v)s' AND id > @P2"


def test_bind_named_params_like_and_literal_percent_sqlexpress() -> None:
    """C: LIKE '%a%' with a bound param returns the right rows and literal '%(v)s' stays unchanged on live SQLEXPRESS."""
    import keyring
    from autorag.engine import egress_guard as eg
    from autorag.engine.sql_connector import ReadOnlySqlConnector
    from autorag.proofs import prove_g5_refresh as pgr
    live = pgr.live

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["sql_server_enabled"] = True
    base_cfg["sources"]["python_tds_enabled"] = True
    base_cfg["sources"]["sql_driver"] = "python-tds"
    base_cfg["network"]["allowed_hosts"] = ["127.0.0.1"]
    built = base_svc._validate_and_build(
        base_cfg,
        unlocked_proof_keys=frozenset({"sources.sql_server_enabled", "sources.python_tds_enabled", "sources.sql_driver"}),
    )

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _Svc()
    settings = live._load_proof_settings(svc)
    ro_user = str(settings["username"])
    ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
    if not ro_pw:
        pytest.skip("Missing keyring credential for SQLEXPRESS dummy DB")
    cafile = pgr._resolve_cafile(str(settings["tls_cafile"]))
    host, port = str(settings["host"]), int(settings["port"])
    db_name = "autorag_g5_pct_test"
    tbl = "dbo.pct_facts"
    drop = (
        f"IF DB_ID(N'{db_name}') IS NOT NULL "
        f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{db_name}]; END;"
    )
    pgr._sqlcmd_exec(drop + f" CREATE DATABASE [{db_name}];")
    try:
        pgr._sqlcmd_exec(
            f"CREATE TABLE {tbl} (id INT NOT NULL PRIMARY KEY, label NVARCHAR(200) NOT NULL); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {tbl} TO [{ro_user}]; "
            f"INSERT INTO {tbl}(id, label) VALUES (1, N'alpha'); INSERT INTO {tbl}(id, label) VALUES (2, N'beta'); "
            f"INSERT INTO {tbl}(id, label) VALUES (3, N'%(v)s');",
            database=db_name,
        )
        guard = eg.EgressGuard.from_config(svc.load(), config_service=svc)
        guard.allow_loopback_port(port)
        with eg.LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host, port=fwd.listen_port, database=db_name, username=ro_user, password=ro_pw,
                allowed_tables=(tbl, "pct_facts"), tls_cafile=cafile,
                expected_hostname=str(settings["expected_hostname"]), config_service=svc, egress_guard=guard,
            )
            try:
                assert conn.test_connection().ok
                rows_like = conn.execute_query(f"SELECT id FROM {tbl} WHERE label LIKE '%a%' AND id > :v ORDER BY id", {"v": 0})
                assert [r["id"] for r in rows_like] == [1, 2]
                rows_lit = conn.execute_query(f"SELECT id, label FROM {tbl} WHERE label = '%(v)s' AND id > :v", {"v": 0})
                assert [(r["id"], r["label"]) for r in rows_lit] == [(3, "%(v)s")]
            finally:
                conn.close()
    finally:
        pgr._sqlcmd_exec(drop)


def test_bind_named_params_bound_value_never_in_sql_text() -> None:
    """C: bind_named_params emits %(lab)s placeholder only; bound values with % or %% never enter SQL text."""
    from autorag.engine.sql_connector import bind_named_params

    sql = "SELECT id FROM t WHERE label = :lab"
    bound = bind_named_params(sql, {"lab"})
    assert "%(lab)s" in bound
    assert bound == "SELECT id FROM t WHERE label = %(lab)s"
    for val in ("50%", "%%", "%(v)s", "%s", "a%b"):
        assert val not in bound


def test_bind_named_params_bound_percent_values_sqlexpress() -> None:
    """C: bound values containing % or %% bind as data (never as format strings) on live SQLEXPRESS."""
    import keyring
    from autorag.engine import egress_guard as eg
    from autorag.engine.sql_connector import ReadOnlySqlConnector
    from autorag.proofs import prove_g5_refresh as pgr
    live = pgr.live

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["sql_server_enabled"] = True
    base_cfg["sources"]["python_tds_enabled"] = True
    base_cfg["sources"]["sql_driver"] = "python-tds"
    base_cfg["network"]["allowed_hosts"] = ["127.0.0.1"]
    built = base_svc._validate_and_build(
        base_cfg,
        unlocked_proof_keys=frozenset({"sources.sql_server_enabled", "sources.python_tds_enabled", "sources.sql_driver"}),
    )

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _Svc()
    settings = live._load_proof_settings(svc)
    ro_user = str(settings["username"])
    ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
    if not ro_pw:
        pytest.skip("Missing keyring credential for SQLEXPRESS dummy DB")
    cafile = pgr._resolve_cafile(str(settings["tls_cafile"]))
    host, port = str(settings["host"]), int(settings["port"])
    db_name = "autorag_g5_bound_pct_test"
    tbl = "dbo.bound_pct_facts"
    labels = ["50%", "%%", "%(v)s", "%s", "a%b"]
    drop = (
        f"IF DB_ID(N'{db_name}') IS NOT NULL "
        f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{db_name}]; END;"
    )
    pgr._sqlcmd_exec(drop + f" CREATE DATABASE [{db_name}];")
    try:
        inserts = " ".join(
            f"INSERT INTO {tbl}(id, label) VALUES ({idx}, N'{lab}');"
            for idx, lab in enumerate(labels, start=1)
        )
        pgr._sqlcmd_exec(
            f"CREATE TABLE {tbl} (id INT NOT NULL PRIMARY KEY, label NVARCHAR(200) NOT NULL); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {tbl} TO [{ro_user}]; "
            + inserts,
            database=db_name,
        )
        guard = eg.EgressGuard.from_config(svc.load(), config_service=svc)
        guard.allow_loopback_port(port)
        with eg.LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host, port=fwd.listen_port, database=db_name, username=ro_user, password=ro_pw,
                allowed_tables=(tbl, "bound_pct_facts"), tls_cafile=cafile,
                expected_hostname=str(settings["expected_hostname"]), config_service=svc, egress_guard=guard,
            )
            try:
                assert conn.test_connection().ok
                for idx, lab in enumerate(labels, start=1):
                    rows = conn.execute_query(f"SELECT id FROM {tbl} WHERE label = :lab", {"lab": lab})
                    assert [r["id"] for r in rows] == [idx]
                rows_50 = conn.execute_query(f"SELECT id FROM {tbl} WHERE label LIKE :pat ORDER BY id", {"pat": "50%"})
                assert [r["id"] for r in rows_50] == [1]
                rows_all = conn.execute_query(f"SELECT id FROM {tbl} WHERE label LIKE :pat ORDER BY id", {"pat": "%"})
                assert [r["id"] for r in rows_all] == [1, 2, 3, 4, 5]
            finally:
                conn.close()
    finally:
        pgr._sqlcmd_exec(drop)


@pytest.mark.parametrize("customer_column", [False, True])
def test_g5_live_tds_source_columns_reach_classification_sqlexpress(tmp_path: Path, customer_column: bool) -> None:
    """Real TDS path: a coordinator on default settings must get the source's columns from the SQL Server catalog."""
    import json
    import keyring
    from autorag.engine import egress_guard as eg
    from autorag.engine.sql_connector import ReadOnlySqlConnector
    from autorag.proofs import prove_g5_refresh as pgr

    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["sources"]["sql_server_enabled"] = True
    base_cfg["sources"]["python_tds_enabled"] = True
    base_cfg["sources"]["sql_driver"] = "python-tds"
    base_cfg["network"]["allowed_hosts"] = ["127.0.0.1"]
    built = base_svc._validate_and_build(
        base_cfg,
        unlocked_proof_keys=frozenset({"sources.sql_server_enabled", "sources.python_tds_enabled", "sources.sql_driver"}),
    )

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    svc = _Svc()
    try:
        settings = pgr.live._load_proof_settings(svc)
        ro_user = str(settings["username"])
        ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
        cafile = pgr._resolve_cafile(str(settings["tls_cafile"]))
        pgr._sqlcmd_exec("SELECT 1")
    except Exception as exc:
        pytest.skip(f"NO-SQL-SERVER: {type(exc).__name__}")
    if not ro_pw:
        pytest.skip("NO-SQL-SERVER: missing keyring credential for SQLEXPRESS dummy DB")
    host, port = str(settings["host"]), int(settings["port"])
    db_name = "autorag_g5_columns_test"
    tbl = "dbo.column_facts"
    drop = (
        f"IF DB_ID(N'{db_name}') IS NOT NULL "
        f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{db_name}]; END;"
    )
    extra_decl = ", customer_email NVARCHAR(200) NOT NULL" if customer_column else ""
    inserts = " ".join(
        f"INSERT INTO {tbl} VALUES ({i}, N'Queue {i}', N'{i}'"
        + (f", N'person{i}@example.invalid'" if customer_column else "")
        + ");"
        for i in range(1, 31)
    )
    pgr._sqlcmd_exec(drop + f" CREATE DATABASE [{db_name}];")
    try:
        pgr._sqlcmd_exec(
            f"CREATE TABLE {tbl} (id INT NOT NULL PRIMARY KEY, label NVARCHAR(200) NOT NULL, watermark NVARCHAR(64) NOT NULL{extra_decl}); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {tbl} TO [{ro_user}]; " + inserts,
            database=db_name,
        )
        kr = _kr()
        store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
        acl = kr.AclStore(tmp_path / "acl.sqlite")
        acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_tds",))
        coord = kr.RefreshCoordinator(store)  # default settings, as the G5 proof builds it
        guard = eg.EgressGuard.from_config(svc.load(), config_service=svc)
        guard.allow_loopback_port(port)
        with eg.LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host, port=fwd.listen_port, database=db_name, username=ro_user, password=ro_pw,
                allowed_tables=(tbl, "column_facts"), tls_cafile=cafile,
                expected_hostname=str(settings["expected_hostname"]), config_service=svc, egress_guard=guard,
            )
            try:
                assert conn.test_connection().ok
                cap = coord.capture_sql_keyset(
                    "src_tds", conn, table=tbl, columns=("id", "label", "watermark"), key_column="id",
                    row_to_item=lambda r: pgr._make_item(f"sql-{r['id']}", "src_tds", str(r["label"])),
                    watermark_fn=lambda rows: str(rows[-1]["watermark"]),
                )
                pub = coord.publish([cap], "run-tds-columns")
                assert pub.published
            finally:
                conn.close()
        row = json.loads((store.gen_dir(pub.generation) / "source_classifications.json").read_text(encoding="utf-8"))["src_tds"]
        names = [field["name"] for field in row["fields"]]
        assert names == ["id", "label", "watermark"] + (["customer_email"] if customer_column else []), row
        assert row["sampling"]["population_rows"] == 30
        assert row["state"] == ("has" if customer_column else "clean"), row
        orch = kr.AnswerOrchestrator(store, acl)
        answer = _privacy_answer(orch, ("src_tds",), datetime.now(timezone.utc))
        if customer_column:
            assert not answer.allowed and answer.message_id == "MSG-PRV-01" and not answer.answer
            # The column the capture did not select is refused by name, and hiding it is enough to release.
            hidden = _privacy_answer(orch, ("src_tds",), datetime.now(timezone.utc), hidden_names=("customer_email",))
            assert hidden.allowed and "Queue 1" in hidden.answer and "@example.invalid" not in hidden.answer
        else:
            assert answer.allowed and "Queue 1" in answer.answer
    finally:
        pgr._sqlcmd_exec(drop)


# ---- D1: "hidden" covers the VALUES, not only the field name ------------------------------------


def _hidden_capture(coord, tmp_path: Path, *, owner_column: bool = False, with_row: bool = False):
    """Real SQL capture of a 30-row table; the item builder reads only id and label."""
    from autorag.tests.test_g2_discovery import _attached_connector, _mini_world

    tmp_path.mkdir(parents=True, exist_ok=True)
    extra_decl = ", owner TEXT" if owner_column else ""
    statements = [f"CREATE TABLE facts (id INTEGER PRIMARY KEY, label TEXT, watermark TEXT{extra_decl})"]
    for i in range(1, 31):
        label = "Queue for Cedar Desk" if owner_column else f"Queue Cedar {i}"
        extra_value = ", 'Cedar Desk'" if owner_column else ""
        statements.append(f"INSERT INTO facts VALUES ({i}, '{label}', '{9000 + i}'{extra_value})")
    world = _mini_world(tmp_path, statements)
    config_service = cfg_mod.ConfigService()
    config_data = config_service.load().to_dict()
    config_data["sources"]["max_rows_per_query"] = 100
    config = config_service._validate_and_build(config_data, unlocked_proof_keys=frozenset({"sources.sql_server_enabled"}))
    connector = _attached_connector(world, ["facts"], config)
    try:
        assert connector.test_connection().ok
        return coord.capture_sql_keyset(
            "src_h", connector, table="facts",
            columns=("id", "label", "watermark") + (("owner",) if owner_column else ()),
            key_column="id",
            row_to_item=lambda r: km.KnowledgeItem(
                item_id=f"sql-{r['id']}", kind="definition", authority="data_evidence", trust_level="verified",
                owner="system", subject="facts", scope={"source_id": "src_h"},
                content={"text": str(r["label"]), "row": dict(r)} if with_row else {"text": str(r["label"])},
                source=km.ItemSource(kind="sql", locator="src_h"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
            ),
            watermark_fn=lambda rows: "|".join(str(r["watermark"]) for r in rows),
        )
    finally:
        connector.close()


def _walk_strings(obj, path=()):
    """Every dict KEY and every string VALUE of a parsed item, with its path."""
    if isinstance(obj, dict):
        for key, inner in obj.items():
            yield path, str(key), "key"
            yield from _walk_strings(inner, (*path, str(key)))
    elif isinstance(obj, (list, tuple)):
        for n, inner in enumerate(obj):
            yield from _walk_strings(inner, (*path, str(n)))
    elif obj is not None:
        yield path, str(obj), "value"


def _assert_hidden_absent(items: list[dict], *, names: tuple[str, ...], values: tuple[str, ...], free_text_only: tuple[str, ...] = ()) -> None:
    """In EVERY parsed item at EVERY level the hidden field's NAME and VALUE are missing (keys, values, ids, scope).

    A value listed in free_text_only (a short value, the named limit) may appear only inside content.text.
    """
    import re as _re

    for item in items:
        for path, text, kind in _walk_strings(item):
            for name in names:
                assert not _re.search(rf"\b{_re.escape(name)}\b", text, _re.IGNORECASE), (item["item_id"], path, kind, name)
            for value in values:
                if _re.search(rf"\b{_re.escape(value)}\b", text) and not (value in free_text_only and path == ("content", "text")):
                    raise AssertionError((item["item_id"], path, kind, value))


def _hidden_setup(tmp_path: Path, hidden: list[str], *, owner_column: bool = False):
    """One published source; `hidden` is the live admin hide list, read at publish and at every answer."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_h",))
    loader = lambda cfg, reader: tuple(hidden)  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    pub = coord.publish([_hidden_capture(coord, tmp_path / "sql1", owner_column=owner_column)], "hidden-1")
    assert pub.published
    return store, coord, orch, pub


def _stored_items(store, generation: int) -> str:
    with store.reader_for(generation) as reader:
        return "\n".join(f"{i.item_id} {i.content.get('text')} {i.subject}" for i in reader.read_items())


def test_g5_hidden_label_value_queue_cedar_never_leaves(tmp_path: Path) -> None:
    store, _, orch, pub = _hidden_setup(tmp_path, ["label"])
    res = _privacy_answer(orch, ("src_h",), datetime.now(timezone.utc))
    assert res.allowed and "Cedar" not in res.answer
    assert "Cedar" not in _stored_items(store, pub.generation)


def test_g5_hidden_label_id_and_watermark_values_are_nowhere(tmp_path: Path) -> None:
    store, _, orch, pub = _hidden_setup(tmp_path, ["label", "id", "watermark"])
    res = _privacy_answer(orch, ("src_h",), datetime.now(timezone.utc))
    assert res.allowed and res.answer == ""
    assert res.evidence_ids == tuple(f"E{n}" for n in range(1, 31))
    assert "Cedar" not in _stored_items(store, pub.generation)
    assert "|" not in store.watermarks(pub.generation)["src_h"]  # raw values are joined with "|"; hidden ones are hashed


def test_g5_field_hidden_after_publish_refuses_until_refresh_including_cache(tmp_path: Path) -> None:
    hidden: list[str] = []
    store, coord, orch, _ = _hidden_setup(tmp_path, hidden)
    now = datetime.now(timezone.utc)
    assert "Cedar" in _privacy_answer(orch, ("src_h",), now).answer
    assert _privacy_answer(orch, ("src_h",), now).from_cache
    hidden.append("label")
    refused = _privacy_answer(orch, ("src_h",), now)
    assert not refused.allowed and refused.message_id == "MSG-PRV-01" and not refused.from_cache
    assert refused.answer == "" and refused.evidence_ids == ()
    assert coord.publish([_hidden_capture(coord, tmp_path / "sql2")], "hidden-2").published
    rebuilt = _privacy_answer(orch, ("src_h",), datetime.now(timezone.utc))
    assert rebuilt.allowed and "Cedar" not in rebuilt.answer


def test_g5_historical_answer_obeys_hidden_values(tmp_path: Path) -> None:
    hidden = ["label"]
    _, _, orch, _ = _hidden_setup(tmp_path, hidden)
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    res = _privacy_answer(orch, ("src_h",), later)
    assert res.allowed and res.historical_label and "Cedar" not in res.answer and "Cedar" not in res.historical_label
    hidden.append("watermark")
    refused = _privacy_answer(orch, ("src_h",), later)
    assert not refused.allowed and refused.message_id == "MSG-PRV-01" and refused.answer == ""


def test_g5_hidden_value_that_is_the_whole_text_is_refused_before_release(tmp_path: Path) -> None:
    """Nothing is left of the item after cleaning: refuse with MSG-PRV-01, never "allowed but empty" (old assertion restored)."""
    content = {"text": "Cedar Desk", "row": {"owner": "Cedar Desk", "fact": "open"}}
    store, orch, pub = _ready_world(tmp_path, content, column="fact", hidden=("owner",))
    assert "cedar" not in _stored_items(store, pub.generation).casefold()
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == "" and res.evidence_ids == ()


def test_g5_hidden_value_cut_out_of_a_longer_text_shows_the_neutral_marker(tmp_path: Path) -> None:
    """The rest of the text stays; the gap shows the marker from strings.en.yaml, which names no field."""
    marker = cfg_mod.ConfigService().get_message("MSG-PRV-05")
    store, _, orch, pub = _hidden_setup(tmp_path, ["owner"], owner_column=True)
    res = _privacy_answer(orch, ("src_h",), datetime.now(timezone.utc))
    assert res.allowed and res.answer == "; ".join([f"Queue for {marker}"] * 30)
    assert "cedar desk" not in _stored_items(store, pub.generation).casefold() and "owner" not in marker.casefold()


# ---- D1 exit items: ready-made items, no-values fields, short values, capture errors ------------


def _ready_world(tmp_path: Path, content: dict, *, column: str, hidden: tuple[str, ...], source_kind: str = "sql"):
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    loader = lambda cfg, reader: hidden  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    item = km.KnowledgeItem(
        item_id="ev-cedar-desk", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="Cedar Desk", scope={"source_id": "src_r", "column": column}, content=content,
        source=km.ItemSource(kind=source_kind, locator="src_r"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
    )
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "ready-1")
    assert pub.published
    return store, kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader), pub


def test_g5_ready_made_items_lose_hidden_values_too(tmp_path: Path) -> None:
    content = {"text": "Queue for Cedar Desk", "row": {"owner": "Cedar Desk", "fact": "open"}}
    store, orch, pub = _ready_world(tmp_path, content, column="fact", hidden=("owner",))
    with store.reader_for(pub.generation) as reader:
        assert "cedar" not in json.dumps([i.model_dump(mode="json") for i in reader.read_items()]).casefold()
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    marker = cfg_mod.ConfigService().get_message("MSG-PRV-05")
    assert res.allowed and res.answer == f"Queue for {marker}" and "cedar" not in " ".join(res.evidence_ids).casefold()


def test_g5_ready_made_field_without_values_is_unknown_and_refuses(tmp_path: Path) -> None:
    store, orch, pub = _ready_world(tmp_path, {"text": "Queue Cedar"}, column="queue_name", hidden=())
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    assert not res.allowed and res.message_id == "MSG-PRV-01" and res.answer == ""
    row = json.loads((store.gen_dir(pub.generation) / "source_classifications.json").read_text(encoding="utf-8"))["src_r"]
    assert row["state"] == "unknown" and row["reason"] == "no_values"


def test_g5_over_refusal_on_ordinary_clean_questions_is_zero(tmp_path: Path) -> None:
    """Short or short-numeric hidden values (ids 1..30, a Y flag, a 2-letter code) must not block ordinary answers."""
    from autorag.tests.test_g2_discovery import _attached_connector, _mini_world

    (tmp_path / "sql").mkdir(parents=True)
    statements = ["CREATE TABLE facts (id INTEGER PRIMARY KEY, label TEXT, watermark TEXT, flag TEXT, code TEXT)"]
    for i in range(1, 31):
        statements.append(f"INSERT INTO facts VALUES ({i}, 'Queue Cedar {i} is open, team Y or A1', '{9000 + i}', 'Y', 'A1')")
    world = _mini_world(tmp_path / "sql", statements)
    service = cfg_mod.ConfigService()
    data = service.load().to_dict()
    data["sources"]["max_rows_per_query"] = 100
    config = service._validate_and_build(data, unlocked_proof_keys=frozenset({"sources.sql_server_enabled"}))
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_h",))
    loader = lambda cfg, reader: ("id", "flag", "code")  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    connector = _attached_connector(world, ["facts"], config)
    try:
        assert connector.test_connection().ok
        capture = coord.capture_sql_keyset(
            "src_h", connector, table="facts", columns=("id", "label", "watermark", "flag", "code"), key_column="id",
            row_to_item=lambda r: km.KnowledgeItem(
                item_id=f"sql-{r['id']}", kind="definition", authority="data_evidence", trust_level="verified",
                owner="system", subject="facts", scope={"source_id": "src_h"}, content={"text": str(r["label"])},
                source=km.ItemSource(kind="sql", locator="src_h"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
            ),
            watermark_fn=lambda rows: "|".join(str(r["watermark"]) for r in rows),
        )
    finally:
        connector.close()
    pub = coord.publish([capture], "over-refusal-1")
    assert pub.published
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    questions = ("Which queues are open?", "What is the synthetic queue?", "List the queues.", "Is Queue Cedar open?", "Show queue status.")
    refused = [
        q for q in questions
        if not orch.answer(q, "alice", source_ids=("src_h",), mode=rc.FreshnessMode.HISTORICAL,
                           now=datetime.now(timezone.utc), max_age_hours=4.0).allowed
    ]
    assert refused == []
    events = [e for e in store.audit_events() if e["kind"] == "privacy_release_check_skipped"]
    assert events and events[-1]["details"]["message_id"] == "MSG-PRV-03"  # was: the text itself; the text now lives in strings.en.yaml
    assert set(events[-1]["details"]["field_names"]) == {"id", "flag", "code"}


def test_g5_capture_error_type_reaches_the_admin_record(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))

    def _broken(cursor):
        raise ValueError("synthetic page failure with a secret value")

    cap = kr.RefreshCoordinator(store).capture_paginated("src_x", _broken)
    assert cap.completeness == rc.Completeness.INCOMPLETE
    event = [e for e in store.audit_events() if e["kind"] == "source_capture_failed"][-1]
    assert event["details"]["source_id"] == "src_x" and event["details"]["error_type"] == "ValueError"
    assert "secret value" not in json.dumps(event["details"])


# ---- fix10: release-check length is capped at 4, and a ready-made watermark never carries a hidden value ----


def test_g5_hidden_four_digit_value_is_caught_at_default_length(tmp_path: Path) -> None:
    content = {"text": "Order ref 4821 is open", "row": {"customer_id": "4821", "fact": "open"}}
    store, orch, pub = _ready_world(tmp_path, content, column="fact", hidden=("customer_id",))
    with store.reader_for(pub.generation) as reader:
        assert "4821" not in json.dumps([i.model_dump(mode="json") for i in reader.read_items()])
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    assert "4821" not in res.answer


def test_g5_hidden_three_digit_value_is_skipped_and_recorded(tmp_path: Path) -> None:
    """Named limit: a value shorter than the setting is protected only by removing the hidden field."""
    content = {"text": "Order ref 482 is open", "row": {"customer_id": "482", "fact": "open"}}
    store, _, pub = _ready_world(tmp_path, content, column="fact", hidden=("customer_id",))
    with store.reader_for(pub.generation) as reader:
        stored = [i.model_dump(mode="json") for i in reader.read_items()]
    assert "customer_id" not in json.dumps(stored)  # restored: the hidden NAME is not stored either
    _assert_hidden_absent(stored, names=("customer_id",), values=("482",), free_text_only=("482",))
    skipped = [e for e in store.audit_events() if e["kind"] == "privacy_release_check_skipped"]
    assert skipped and skipped[-1]["details"]["field_names"] == ["customer_id"]


def _watermark_world(tmp_path: Path, watermark: str, **kwargs):
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_w",))
    loader = lambda cfg, reader: ("customer_ref",)  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    item = km.KnowledgeItem(
        item_id="ev-w", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="queues", scope={"source_id": "src_w", "column": "fact"},
        content={"text": "Queue Elm", "row": {"fact": "Queue Elm"}},
        source=km.ItemSource(kind="sql", locator="src_w"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
    )
    pub = coord.publish([coord.build_capture("src_w", [item], watermark, "c1", complete=True, **kwargs)], "wm-run")
    assert pub.published
    return store, kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader), pub


@pytest.mark.parametrize("kwargs", [{"watermark_fields": ("customer_ref",)}, {}], ids=["hidden-origin", "unknown-origin"])
def test_g5_ready_made_watermark_from_hidden_or_unknown_field_never_leaves(tmp_path: Path, kwargs) -> None:
    store, orch, pub = _watermark_world(tmp_path, "CUST-7731-AB", **kwargs)
    assert "7731" not in store.watermarks(pub.generation)["src_w"]
    res = _privacy_answer(orch, ("src_w",), datetime.now(timezone.utc))
    shown = " ".join([res.answer or "", res.historical_label or "", *res.evidence_ids, repr(res.handoff)])
    assert res.allowed and "7731" not in shown


def test_g5_ready_made_watermark_from_declared_clean_field_is_kept(tmp_path: Path) -> None:
    store, _, pub = _watermark_world(tmp_path, "wm-clean-1", watermark_fields=("updated_at",))
    assert store.watermarks(pub.generation)["src_w"] == "wm-clean-1"


# ---- fix10d: the hide list in force at PUBLISH applies to the whole capture, watermark included ----


def test_g5_field_hidden_between_capture_and_publish_ready_made(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_w",))
    hidden: list[str] = []
    loader = lambda cfg, reader: tuple(hidden)  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    item = km.KnowledgeItem(
        item_id="ev-CUST-7731", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="Queue for CUST-7731", scope={"source_id": "src_w", "column": "fact"},
        content={"text": "Queue for CUST-7731", "row": {"customer_ref": "CUST-7731", "fact": "Queue Elm"}},
        source=km.ItemSource(kind="sql", locator="src_w"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
    )
    # The watermark is declared to come from customer_ref, which is NOT hidden yet.
    cap = coord.build_capture("src_w", [item], "WM-7731", "c-7731", complete=True, watermark_fields=("customer_ref",))
    assert cap.cursor.watermark == "WM-7731"
    hidden.append("customer_ref")  # the admin hides it before publication
    pub = coord.publish([cap], "late-hide")
    assert pub.published
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    res = _privacy_answer(orch, ("src_w",), datetime.now(timezone.utc))
    shown = " ".join([res.answer or "", res.historical_label or "", *res.evidence_ids, repr(res.handoff)])
    stored = _stored_items(store, pub.generation) + json.dumps(store.watermarks(pub.generation)) + json.dumps(store.source_cursors())
    assert res.allowed
    for text in (shown, stored):
        assert "7731" not in text
    row = json.loads((store.gen_dir(pub.generation) / "source_classifications.json").read_text(encoding="utf-8"))["src_w"]
    assert "customer_ref" in row["hide_list"]  # the generation records the hide list it was built with


def test_g5_sql_capture_with_field_hidden_before_publish_is_refused(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    hidden: list[str] = []
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: tuple(hidden))
    cap = _hidden_capture(coord, tmp_path / "sql1")
    hidden.append("label")  # items were built with label values: they cannot be re-split, so nothing is published
    pub = coord.publish([cap], "late-hide-sql")
    assert not pub.published and pub.message_id == "MSG-PRV-01"
    assert store.active_generation() is None


# ---- A5: one automatic re-refresh after "captured column hidden after capture" ----


def test_g5_late_hide_refreshes_once_by_itself(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    hidden: list[str] = []
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: tuple(hidden))
    calls: list[int] = []

    def runner(src_id: str):
        calls.append(1)
        cap = _hidden_capture(coord, tmp_path / f"sql{len(calls)}")
        if len(calls) == 1:
            hidden.append("label")  # hidden after the first capture
        return cap

    res = coord.catch_up_missed_runs(["src_h"], runner)
    assert len(calls) == 2 and res["src_h"].published
    assert "Cedar" not in _stored_items(store, res["src_h"].generation)


def test_g5_late_hide_twice_stops_and_tells_the_admin_to_refresh_again(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    hidden: list[str] = []
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: tuple(hidden))
    calls: list[int] = []

    def runner(src_id: str):
        calls.append(1)
        cap = _hidden_capture(coord, tmp_path / f"sql{len(calls)}")
        hidden.append(f"label{len(calls)}x")  # unrelated names first
        if len(calls) >= 1:
            hidden.append("label" if len(calls) == 1 else "watermark")
        return cap

    res = coord.catch_up_missed_runs(["src_h"], runner)
    assert len(calls) == 2 and not res["src_h"].published and store.active_generation() is None
    event = [e for e in store.audit_events() if e["kind"] == "privacy_publish_refused_late_hide"][-1]
    assert event["details"]["message_id"] == "MSG-PRV-02" and event["details"]["source_id"] == "src_h"
    assert "refresh again" in cfg_mod.ConfigService().get_message("MSG-PRV-02")  # was: the text inside the audit event


# ---- fix11 A: the access check comes first everywhere; a denial reveals nothing about the data state ----


def test_g5_unauthorized_user_with_privacy_failure_gets_plain_acl_denial(tmp_path: Path) -> None:
    import dataclasses

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    sources = ("src_bad", "src_ok", "src_late", "src_never")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], sources)  # bob has no grant at all
    hidden: list[str] = []
    loader = lambda cfg, reader: tuple(hidden)  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)

    def _item(source_id: str, content: dict) -> km.KnowledgeItem:
        return km.KnowledgeItem(
            item_id=f"ev-{source_id}", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
            subject="queues", scope={"source_id": source_id, "column": "fact"}, content=content,
            source=km.ItemSource(kind="sql", locator=source_id), provenance=km.Provenance(item_sha256="a" * 64), version=1,
        )

    captures = [
        coord.build_capture("src_bad", [_item("src_bad", {"text": "Queue Elm"})], "wm", "c1", complete=True),  # no values: privacy refuses
        coord.build_capture("src_ok", [_item("src_ok", {"text": "Queue Fir", "row": {"fact": "Queue Fir"}})], "wm", "c2", complete=True),
        coord.build_capture("src_late", [_item("src_late", {"text": "Queue Oak", "row": {"queue_name": "Queue Oak"}})], "wm", "c3", complete=True),
    ]
    assert coord.publish(captures, "acl-first").published
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    now = datetime.now(timezone.utc)
    hidden.append("queue_name")  # src_late: hidden AFTER publish
    # Authorized: each privacy state really is refused (so the denial below hides something real).
    assert _privacy_answer(orch, ("src_bad",), now).message_id == "MSG-PRV-01"
    assert _privacy_answer(orch, ("src_late",), now).message_id == "MSG-PRV-01"
    assert _privacy_answer(orch, ("src_ok",), now).allowed

    def denied(source_id: str):
        return orch.answer("Q?", "bob", source_ids=(source_id,), mode=rc.FreshnessMode.HISTORICAL, now=now, max_age_hours=4.0)

    # clean, privacy-failing, hidden-after-publish, never captured, and an id nobody knows: the WHOLE object is identical
    # (every field: ids, times, handoff, number of sources) and carries no data state.
    states = {"clean": "src_ok", "privacy": "src_bad", "hidden_after_publish": "src_late", "never_captured": "src_never", "unknown_id": "src_unknown"}
    responses = {name: dataclasses.asdict(denied(source)) for name, source in states.items()}
    reference = responses["clean"]
    assert all(r == reference for r in responses.values()), responses
    assert reference["message_id"] == "MSG-ACL-01" and reference["handoff"] is None
    serialized = json.dumps(reference, default=str)
    for leaked in ("wm", "generation", "watermark", "freshness", "snapshot", "token", "src_bad", "src_ok", "src_late"):
        assert leaked not in serialized
    # The admin record keeps the real reasons: every denial, and the real privacy refusal behind the denied privacy states.
    events = store.audit_events()
    asked = [e["details"]["source_ids"] for e in events if e["kind"] == "answer_denied" and e["details"]["message_id"] == "MSG-ACL-01"]
    assert sorted(map(tuple, asked)) == sorted((s,) for s in states.values())
    refused = {(e["details"]["source_id"], e["details"]["reason"]) for e in events if e["kind"] == "privacy_answer_refused"}
    assert {s for s, _ in refused} >= {"src_bad", "src_late"}
    # prepare() for a denied caller hands out no handoff either.
    with pytest.raises(RuntimeError) as denial:
        orch.prepare("Q?", "bob", source_ids=("src_bad",), mode=rc.FreshnessMode.HISTORICAL, now=now, max_age_hours=4.0)
    assert str(denial.value) == cfg_mod.ConfigService().get_message("MSG-ACL-01")

    # MSG-ACL-02: access revoked between prepare and release. Same object shape as MSG-ACL-01 apart from the message id.
    hidden.clear()
    in_flight = orch.answer("Q in flight?", "alice", source_ids=("src_ok",), mode=rc.FreshnessMode.HISTORICAL, now=now, max_age_hours=4.0,
                            on_before_release=lambda: acl.revoke("alice", ("src_ok",)))
    revoked = dataclasses.asdict(in_flight)
    assert revoked["message_id"] == "MSG-ACL-02" and revoked["handoff"] is None
    assert {**revoked, "message_id": "MSG-ACL-01"} == reference
    assert any(e["kind"] == "answer_denied" and e["details"]["message_id"] == "MSG-ACL-02" for e in store.audit_events())


# ---- fix11 D/D+: a stored item has neither the VALUE nor the NAME of a hidden field, at every level ----


def _stored_parsed(store, generation: int) -> list[dict]:
    with store.reader_for(generation) as reader:
        return [i.model_dump(mode="json") for i in reader.read_items()]


def test_g5_hidden_field_name_and_value_are_in_no_stored_item_at_any_level(tmp_path: Path) -> None:
    content = {
        "text": "Queue Elm is open",
        "row": {"customer_id": "CUST-77", "fact": "open", "nested": {"customer_id": "CUST-77", "ok": "yes"}},
        "fields": [{"name": "customer_id", "values": ["CUST-77"]}, {"name": "fact", "values": ["open"]}],
        "schema": {"customer_id": {"type": "text", "sample": "CUST-77"}, "fact": {"type": "text"}},
    }
    store, orch, pub = _ready_world(tmp_path, content, column="fact", hidden=("customer_id",))
    parsed = _stored_parsed(store, pub.generation)
    assert parsed
    _assert_hidden_absent(parsed, names=("customer_id",), values=("CUST-77", "CUST77"))
    row = parsed[0]["content"]["row"]
    assert row["fact"] == "open" and row["nested"] == {"ok": "yes"}
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    shown = " ".join([res.answer or "", res.historical_label or "", *res.evidence_ids, repr(res.handoff), repr(list(orch._cache))])  # noqa: SLF001
    assert res.allowed and "customer_id" not in shown.casefold() and "cust-77" not in shown.casefold()


def test_g5_really_empty_field_is_kept_as_empty(tmp_path: Path) -> None:
    """Counter-check: a field that is REALLY empty (not hidden) stays in the item as an empty value."""
    content = {"text": "Queue Elm", "row": {"customer_id": "CUST-77", "fact": "open", "notes": ""}}
    store, _, pub = _ready_world(tmp_path, content, column="fact", hidden=("customer_id",))
    row = _stored_parsed(store, pub.generation)[0]["content"]["row"]
    assert row == {"fact": "open", "notes": ""}


def test_g5_item_scoped_to_a_hidden_field_loses_the_name_but_stays(tmp_path: Path) -> None:
    """Rule 2b (top PM 2026-12-22, Dr.RAG audit 29): a data (sql) item scoped to a hidden field is unusable with MSG-PRV-01;
    text and every scalar except unit/grain/variant/direction are collected and removed; name and value are nowhere stored."""
    store, orch, pub = _ready_world(
        tmp_path,
        {"text": "Most frequent: CedarDesk99", "row": {"fact": "CedarDesk99"}},
        column="customer_id",
        hidden=("customer_id",),
    )
    parsed = _stored_parsed(store, pub.generation)
    assert len(parsed) == 1 and parsed[0]["scope"] == {"source_id": "src_r"}
    assert not parsed[0]["usable"] and parsed[0]["unusable_reason"] == "MSG-PRV-01"
    assert parsed[0]["content"] == {}
    _assert_hidden_absent(parsed, names=("customer_id",), values=("CedarDesk99",))
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    assert not res.allowed and res.message_id == "MSG-PRV-01"


def test_g5_pack_item_scoped_to_a_hidden_field_stays_and_answers_placeholder(tmp_path: Path) -> None:
    """Rule 2a twin: a pack item scoped to a hidden field keeps its cleaned text, stays usable, and answers 'Value for (hidden field)'."""
    store, orch, pub = _ready_world(
        tmp_path,
        {"text": "Value for customer_id", "row": {"fact": "x"}},
        column="customer_id",
        hidden=("customer_id",),
        source_kind="pack",
    )
    parsed = _stored_parsed(store, pub.generation)
    assert len(parsed) == 1 and parsed[0]["scope"] == {"source_id": "src_r"}
    assert parsed[0]["usable"] and parsed[0]["content"]["text"] == "Value for (hidden field)"
    _assert_hidden_absent(parsed, names=("customer_id",), values=())
    res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    assert res.allowed and res.answer == "Value for (hidden field)"


def test_g5_sql_row_content_has_no_hidden_name_or_value(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    hidden = ["label", "id", "watermark"]
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: tuple(hidden))
    pub = coord.publish([_hidden_capture(coord, tmp_path / "sql1", with_row=True)], "row-1")
    assert pub.published
    parsed = _stored_parsed(store, pub.generation)
    assert len(parsed) == 30
    _assert_hidden_absent(parsed, names=("label", "id", "watermark"), values=("Cedar", "9001", "9030"))
    assert all(i["item_id"].startswith("sql-h") for i in parsed)  # the hidden key column stays h<n>, without its name


def test_ready_made_hidden_field_recorded_in_classification_and_no_value_leaks(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """F2: classification records state 'has', field customer_id, excluded_fields ['customer_id']; planted value leaks nowhere."""
    import logging

    planted = "CedarPlanted9941"
    with caplog.at_level(logging.DEBUG):
        store, _, pub = _ready_world(
            tmp_path,
            {"text": "Queue open", "row": {"customer_id": planted, "fact": "open"}},
            column="fact",
            hidden=("customer_id",),
        )
    raw_file = (store.gen_dir(pub.generation) / "source_classifications.json").read_text(encoding="utf-8")
    row = json.loads(raw_file)["src_r"]
    assert row["state"] == "has"
    assert "customer_id" in [field["name"] for field in row["fields"]]
    assert row["excluded_fields"] == ["customer_id"]
    assert planted.casefold() not in raw_file.casefold()
    assert planted.casefold() not in caplog.text.casefold()
    assert planted.casefold() not in repr(pub).casefold()
    assert planted.casefold() not in json.dumps(store.audit_events()).casefold()


def test_ready_made_unhiding_a_hidden_field_refuses_until_next_refresh(tmp_path: Path) -> None:
    """F2: hidden -> refresh -> taken off hide list -> answers REFUSED (MSG-PRV-01) until the next refresh."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    hidden: list[str] = ["customer_id"]
    loader = lambda cfg, reader: tuple(hidden)  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    item = km.KnowledgeItem(
        item_id="ev-f2-1", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="Queue open", scope={"source_id": "src_r", "column": "fact"},
        content={"text": "Queue open", "row": {"customer_id": "Cedar Desk", "fact": "open"}},
        source=km.ItemSource(kind="sql", locator="src_r"), provenance=km.Provenance(item_sha256="a" * 64), version=1,
    )
    pub1 = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "f2-unhide-1")
    assert pub1.published
    now = datetime.now(timezone.utc)
    allowed = _privacy_answer(orch, ("src_r",), now)
    assert allowed.allowed
    hidden.clear()
    refused = _privacy_answer(orch, ("src_r",), now)
    assert not refused.allowed and refused.message_id == "MSG-PRV-01"
    pub2 = coord.publish([coord.build_capture("src_r", [item], "wm-2", "c2", complete=True)], "f2-unhide-2")
    assert pub2.published
    after = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
    assert after.allowed


# ---- fix3a: hidden names are ALWAYS removed; the mask setting controls only contact/customer values ----
def test_fix3a_mask_off_still_removes_hidden_names() -> None:
    kr = _kr()
    name = "SecretQueueAlpha"
    ans, ev, hist = kr.AnswerOrchestrator._mask_outputs(
        f"Owner is {name}.", (f"E-{name}",), f"src@{name} (age=1h)", mask_enabled=False, hidden_names=frozenset({name})
    )
    assert name.casefold() not in ans.casefold()
    assert all(name.casefold() not in e.casefold() for e in ev)
    assert hist is not None and name.casefold() not in hist.casefold()


def test_fix3a_mask_off_cache_identity_differs_per_hidden_names() -> None:
    kr = _kr()
    a = kr._hidden_names_digest(frozenset({"NameA"}))
    b = kr._hidden_names_digest(frozenset({"NameB"}))
    assert a and b and a != b
    assert kr._hidden_names_digest(frozenset()) == ""


def test_hidden_names_digest_is_unambiguous() -> None:
    """Names that contain the old separator must not collide with a split list (was: "\\n".join)."""
    kr = _kr()
    assert kr._hidden_names_digest(frozenset({"A\nB"})) != kr._hidden_names_digest(frozenset({"A", "B"}))
    assert kr._hidden_names_digest(frozenset({"A", "B"})) == kr._hidden_names_digest(frozenset({"B", "A"}))
    assert kr._hidden_names_digest(frozenset({"A\nB", "C"})) != kr._hidden_names_digest(frozenset({"A", "B\nC"}))
    assert kr._hidden_names_digest(frozenset({"A\u0000B"})) != kr._hidden_names_digest(frozenset({"A", "B"}))


def test_mask_setting_off_still_hides_hidden_names_fresh_cached_and_historical(tmp_path: Path) -> None:
    """privacy.mask_customer_data=False only frees contact values; hidden NAMES stay out of fresh, cached and historical answers."""
    kr = _kr()
    hidden = "ZzSecretName"
    src_id = f"src_{hidden}"
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], (src_id,))
    base_svc = cfg_mod.ConfigService()
    base_cfg = base_svc.load().to_dict()
    base_cfg["privacy"]["mask_customer_data"] = False
    built = base_svc._validate_and_build(base_cfg)
    assert built.get("privacy.mask_customer_data") is False

    class _OffSvc(cfg_mod.ConfigService):
        def load(self, overrides=None):
            return built

    coord = kr.RefreshCoordinator(store, config_service=_OffSvc())
    orch = kr.AnswerOrchestrator(store, acl, config_service=_OffSvc())
    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    item = km.KnowledgeItem(
        item_id=f"ev-{hidden}", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="mask off", scope={"source_id": src_id, "column": "queue_name"},
        content={"text": f"Customer {hidden} owns queue", "value": "Queue"},
        source=km.ItemSource(kind="sql", locator=src_id), provenance=km.Provenance(item_sha256="a" * 64), version=1,
    )
    assert coord.publish([coord.build_capture(src_id, [item], "wm-1", "c1", complete=True, snapshot_at=t0)], "run-off").published
    later = t0 + timedelta(hours=1)  # snapshot is one hour old: a historical answer with a label
    outs = []
    for expect_cache in (False, True):
        r = orch.answer("Q?", "alice", source_ids=(src_id,), mode=rc.FreshnessMode.HISTORICAL, now=later, max_age_hours=4.0, hidden_names=(hidden,))
        assert r.allowed and r.from_cache is expect_cache
        outs.append(r)
    for r in outs:
        assert hidden.casefold() not in r.answer.casefold()
        assert all(hidden.casefold() not in e.casefold() for e in r.evidence_ids)
        assert r.historical_label and "age=" in r.historical_label and hidden.casefold() not in r.historical_label.casefold()


def test_fix3a_mask_on_unchanged() -> None:
    kr = _kr()
    ans, ev, hist = kr.AnswerOrchestrator._mask_outputs(
        "x NameA y", ("E-NameA",), "lbl NameA", mask_enabled=True, hidden_names=frozenset({"NameA"})
    )
    assert "namea" not in ans.casefold() and "namea" not in ev[0].casefold() and "namea" not in (hist or "").casefold()
    assert kr._hidden_names_digest(frozenset({"NameA"}))  # identity depends on the hidden names only
