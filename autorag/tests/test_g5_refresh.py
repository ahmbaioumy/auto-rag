"""Behavioral tests for G5 refresh, completeness, durability, freshness, and failure classes."""

from __future__ import annotations

import ast
import sqlite3
import subprocess
import sys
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
        scope={"source_id": rec["source_id"]},
        content={"text": rec["text"]},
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
    assert expected_freshness("latest", 0.0, 4.0, live_confirmed=True) == "live"


def test_contract_carries_complete_g4_handoff() -> None:
    assert rc.AnswerHandoff.__dataclass_fields__.keys() >= {
        "question", "principal_id", "authorization", "pin", "source_watermarks", "cache_identity", "freshness"
    }
    assert rc.CacheIdentity.__dataclass_fields__.keys() >= {
        "question", "principal_id", "effective_role_scope", "knowledge_generation", "acl_version", "source_watermarks"
    }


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
    ans1 = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
    assert ans1.allowed and EXPECTED_INSERT.answer in ans1.answer
    assert set(ans1.evidence_ids) == set(EXPECTED_INSERT.evidence_ids)

    cap2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True)
    pub2 = coord.publish([cap2], "run-2")
    assert pub2.published and pub2.generation > pub1.generation
    ans2 = orch.answer(EXPECTED_UPDATE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
    assert ans2.allowed and EXPECTED_UPDATE.answer in ans2.answer
    assert set(ans2.evidence_ids) == set(EXPECTED_UPDATE.evidence_ids)


def test_authorized_and_unauthorized_change(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap], "run-1")

    assert orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True).allowed
    denied = orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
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
    assert orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True).evidence_ids == EXPECTED_INSERT.evidence_ids

    cap_empty = coord.build_capture("src_queues", [], "wm-del", "c2", complete=True)
    pub_del = coord.publish([cap_empty], "run-del")
    assert pub_del.published
    ans_after = orch.answer(EXPECTED_DELETE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
    assert ans_after.evidence_ids == EXPECTED_DELETE.evidence_ids
    assert EXPECTED_INSERT.answer not in ans_after.answer


def test_grant_and_revoke(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    cap = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)
    coord.publish([cap], "run-1")

    assert not orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True).allowed
    acl.grant("bob", SYNTHETIC_PRINCIPALS["bob"], ("src_queues",))
    assert orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True).allowed
    acl.revoke("bob", ("src_queues",))
    assert not orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True).allowed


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
                mode=mode, now=t_now, max_age_hours=4.0, live_confirmed=False,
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
    assert "syn-cedar" in ans_opt.evidence_ids and "syn-policy-1" not in ans_opt.evidence_ids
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
    assert store.watermarks(pub_init.generation)["src_queues"] == "wm-1"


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
    assert marks["src_queues"] == "wm-a2" and marks["src_policy"] == "wm-b1"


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
    import time as _time
    deadline = _time.monotonic() + 10.0
    while not ready_file.exists() and _time.monotonic() < deadline:
        _time.sleep(0.05)
    assert ready_file.exists()
    proc.kill()
    proc.wait(timeout=10)
    assert proc.returncode != 0

    fresh = ks.KnowledgeStore(_store_settings(store_root))
    fresh.recover()
    assert fresh.active_generation() == 1
    with closing(sqlite3.connect(store_root / ks.META_FILE_NAME)) as conn:
        cur_row = conn.execute("SELECT cursor, watermark, run_id FROM source_cursors WHERE source_id='src_queues'").fetchone()
        assert cur_row == ("c1", "wm-1", "run-1")

    # Replay run-2 cleanly in fresh process
    coord2 = kr.RefreshCoordinator(fresh)
    cap2 = coord2.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-2", "c2", complete=True)
    pub2 = coord2.publish([cap2], "run-2")
    assert pub2.published and pub2.generation == 2
    with closing(sqlite3.connect(store_root / ks.META_FILE_NAME)) as conn:
        cur_row2 = conn.execute("SELECT cursor, watermark, run_id FROM source_cursors WHERE source_id='src_queues'").fetchone()
        run_row2 = conn.execute("SELECT state FROM refresh_runs WHERE run_id='run-2'").fetchone()
        assert cur_row2 == ("c2", "wm-2", "run-2")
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
    ans1 = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
    assert EXPECTED_INSERT.answer in ans1.answer

    # Knowledge changes while watermark stays identical -> generation changes -> cache key misses!
    cap2 = coord.build_capture("src_queues", [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v2"][0])], "wm-same", "c2", complete=True)
    coord.publish([cap2], "run-2")
    ans2 = orch.answer(EXPECTED_UPDATE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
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

    assert orch.answer(EXPECTED_UPDATE.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True).allowed
    acl.revoke("alice", ("src_queues",))
    store.rollback()
    store.recover()
    denied = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
    assert not denied.allowed and denied.evidence_ids == ()


def test_catch_up_invocation_and_coalescing(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store)
    calls: list[str] = []

    def _run_fn(src_id: str) -> rc.SourceCapture:
        calls.append(src_id)
        return coord.build_capture(src_id, [_make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])], "wm-1", "c1", complete=True)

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
        res = orch.answer(q, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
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
