"""Behavioral tests for G5 authorization ordering, cache identity, and in-flight re-check."""

from __future__ import annotations

import threading
from pathlib import Path

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.tests.fixtures.g5.refresh_cases import SYNTHETIC_PRINCIPALS, SYNTHETIC_SOURCE_RECORDS
from autorag.testsupport import child_signal
from autorag.testsupport.g5_oracle import EXPECTED_INSERT, expected_acl_allowed, expected_cache_key


def _kr():
    from autorag.engine import knowledge_refresh as kr

    return kr


def _setup(tmp_path: Path):
    kr = _kr()
    store = ks.KnowledgeStore(
        ks.StoreSettings(str(tmp_path / "store"), 2, 2, 10, 5, 3, 1)
    )
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    coord = kr.RefreshCoordinator(store)
    item = km.KnowledgeItem(
        item_id=SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0]["id"],
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="synthetic queue",
        scope={"source_id": "src_queues"},
        content={"text": SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0]["text"], "row": {"queue_name": SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0]["text"]}},
        source=km.ItemSource(kind="sql", locator="src_queues"),
        provenance=km.Provenance(item_sha256="a" * 64),
        version=1,
    )
    cap = coord.build_capture("src_queues", [item], "wm-1", "c1", complete=True)
    coord.publish([cap], "run-1")
    orch = kr.AnswerOrchestrator(store, acl)
    return kr, store, acl, coord, orch


def test_authorization_before_retrieval(tmp_path: Path) -> None:
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    trace: list[str] = []
    ans = orch.answer(
        EXPECTED_INSERT.question, "bob", source_ids=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL, trace=trace,
    )
    assert not ans.allowed
    assert trace == ["acl_check"]


def test_authorization_before_cache_read(tmp_path: Path) -> None:
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    warm = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert warm.allowed

    trace: list[str] = []
    denied = orch.answer(
        EXPECTED_INSERT.question, "bob", source_ids=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL, trace=trace,
    )
    assert not denied.allowed
    assert trace == ["acl_check"]


def test_acl_version_in_cache_key(tmp_path: Path) -> None:
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    h1 = orch.prepare(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    v1 = h1.authorization.acl_version
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_policy",))
    h2 = orch.prepare(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert h2.authorization.acl_version != v1
    assert expected_cache_key(
        h1.cache_identity.question, h1.cache_identity.principal_id,
        h1.cache_identity.effective_role_scope, h1.cache_identity.knowledge_generation,
        h1.cache_identity.acl_version, h1.cache_identity.source_watermarks,
    ) != expected_cache_key(
        h2.cache_identity.question, h2.cache_identity.principal_id,
        h2.cache_identity.effective_role_scope, h2.cache_identity.knowledge_generation,
        h2.cache_identity.acl_version, h2.cache_identity.source_watermarks,
    )


def test_revoke_with_warm_cache_denied(tmp_path: Path) -> None:
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    assert orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL).allowed
    acl.revoke("alice", ("src_queues",))
    assert not expected_acl_allowed({}, {"alice": ("src_queues",)}, "alice", "src_queues")
    denied = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert not denied.allowed and denied.evidence_ids == ()


def test_answer_assembly_recheck(tmp_path: Path) -> None:
    _kr_mod, _store, acl, coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    entered = threading.Event()
    proceed = threading.Event()

    def _on_before_release() -> None:
        entered.set()
        proceed.wait(timeout=child_signal.signal_limit())

    result_box: list[object] = []

    def _worker() -> None:
        result_box.append(
            orch.answer(
                EXPECTED_INSERT.question, "alice", source_ids=("src_queues",),
                mode=rc.FreshnessMode.HISTORICAL,
                on_before_release=_on_before_release,
            )
        )

    t = threading.Thread(target=_worker)
    t.start()
    assert entered.wait(timeout=child_signal.signal_limit())
    # Real concurrent revoke + delete while request is in-flight!
    acl.revoke("alice", ("src_queues",))
    cap_del = coord.build_capture("src_queues", [], "wm-del", "c2", complete=True)
    coord.publish([cap_del], "run-del")
    proceed.set()
    t.join(timeout=child_signal.signal_limit())

    ans = result_box[0]
    assert not ans.allowed
    assert ans.evidence_ids == ()
    assert EXPECTED_INSERT.answer not in ans.answer
    assert len(orch._cache) == 0


def test_changed_acl_prevents_cache_write(tmp_path: Path) -> None:
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    ans = orch.answer(
        EXPECTED_INSERT.question, "alice", source_ids=("src_queues",),
        mode=rc.FreshnessMode.HISTORICAL,
        on_before_release=lambda: acl.revoke("alice", ("src_queues",)),
    )
    assert not ans.allowed
    assert len(orch._cache) == 0


def test_empty_source_selection_contributes_nothing(tmp_path: Path) -> None:
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    ans = orch.answer(EXPECTED_INSERT.question, "alice", source_ids=(), mode=rc.FreshnessMode.HISTORICAL)
    assert not ans.allowed
    assert ans.message_id == "MSG-ACL-01"
    assert ans.answer == ""
    assert ans.evidence_ids == ()


def test_post_check_revoke_race_window(tmp_path: Path) -> None:
    """F4: Revoke occurring AFTER initial recheck_before_release is caught by release lock/compare-and-commit."""
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_queues",))
    entered = threading.Event()
    proceed = threading.Event()

    def _on_after_final_check() -> None:
        entered.set()
        proceed.wait(timeout=child_signal.signal_limit())

    box: list[object] = []

    def _worker() -> None:
        box.append(
            orch.answer(
                EXPECTED_INSERT.question, "alice", source_ids=("src_queues",),
                mode=rc.FreshnessMode.HISTORICAL,
                on_after_final_check=_on_after_final_check,
            )
        )

    t = threading.Thread(target=_worker)
    t.start()
    assert entered.wait(timeout=child_signal.signal_limit())
    acl.revoke("alice", ("src_queues",))
    proceed.set()
    t.join(timeout=child_signal.signal_limit())

    ans = box[0]
    assert not ans.allowed
    assert ans.message_id == "MSG-ACL-02"
    assert ans.evidence_ids == ()
    assert len(orch._cache) == 0


def test_acl_sync_from_records_revokes_warm_cache(tmp_path: Path) -> None:
    """F16: Production ACL sync from source records updates AclStore and blocks warm cache."""
    _kr_mod, _store, acl, _coord, orch = _setup(tmp_path)
    acl.sync_from_records(
        [
            {"principal_id": "bob", "role_name": "role_guest", "resource_id": "src_queues", "allowed": True},
        ]
    )
    warm1 = orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert warm1.allowed and not warm1.from_cache
    warm2 = orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert warm2.allowed and warm2.from_cache

    acl.sync_from_records(
        [
            {"principal_id": "bob", "role_name": "role_guest", "resource_id": "src_queues", "allowed": False},
        ]
    )
    denied = orch.answer(EXPECTED_INSERT.question, "bob", source_ids=("src_queues",), mode=rc.FreshnessMode.HISTORICAL)
    assert not denied.allowed and denied.message_id == "MSG-ACL-01" and denied.evidence_ids == ()
