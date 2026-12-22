"""Watermarks are keyed hashes (HMAC under a per-store secret); a missing or changed secret makes them INVALID (item 3)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from autorag.engine import knowledge_store as ks
from autorag.engine import sensitive
from autorag.tests.fixtures.g5.refresh_cases import SYNTHETIC_SOURCE_RECORDS
from autorag.tests.test_g5_refresh import _kr, _make_item, _store_settings

_SECRET_A = bytes.fromhex("aa" * 32)
_SECRET_B = bytes.fromhex("bb" * 32)


class _Secrets:
    """A fixed secret (or none) in place of the OS vault."""

    def __init__(self, secret: bytes | None) -> None:
        self._secret = secret

    def get_or_create(self) -> bytes | None:
        return self._secret


def _refresh(store, secret: bytes | None, run_id: str):
    coord = _kr().RefreshCoordinator(store, mark_secrets=_Secrets(secret))
    item = _make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])
    pub = coord.publish([coord.build_capture("src_queues", [item], "wm-1", "c1", complete=True)], run_id)
    assert pub.published
    return pub


def _invalid(store) -> list[str]:
    return [e["details"]["reason"] for e in store.audit_events() if e["kind"] == "watermark_invalid"]


def test_watermark_is_an_hmac_under_the_store_secret(tmp_path: Path) -> None:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    pub = _refresh(store, _SECRET_A, "run-1")
    mark = store.watermarks(pub.generation)["src_queues"]
    assert mark == sensitive.keyed_mark(_SECRET_A, "wm-h-", "wm-1")
    assert mark != "wm-h-" + hashlib.sha256(b"wm-1").hexdigest()  # no longer a plain hash of the raw value
    assert sensitive.mark_key_id(_SECRET_A) in mark and _SECRET_A.hex() not in mark


def test_same_secret_keeps_the_watermark_valid(tmp_path: Path) -> None:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    first = _refresh(store, _SECRET_A, "run-1")
    second = _refresh(store, _SECRET_A, "run-2")
    assert _invalid(store) == []
    assert store.watermarks(second.generation)["src_queues"] == store.watermarks(first.generation)["src_queues"]  # comparable


def test_changed_secret_invalidates_the_watermark_full_refresh_and_audit(tmp_path: Path) -> None:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    first = _refresh(store, _SECRET_A, "run-1")
    second = _refresh(store, _SECRET_B, "run-2")
    assert second.generation > first.generation  # a full refresh, never a silent "nothing new"
    assert store.watermarks(second.generation)["src_queues"] != store.watermarks(first.generation)["src_queues"]
    assert store.watermarks(second.generation)["src_queues"] == sensitive.keyed_mark(_SECRET_B, "wm-h-", "wm-1")
    assert _invalid(store) == ["secret_changed"]


def test_missing_secret_invalidates_the_watermark_full_refresh_and_audit(tmp_path: Path) -> None:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    first = _refresh(store, _SECRET_A, "run-1")
    second = _refresh(store, None, "run-2")
    assert second.generation > first.generation
    assert store.watermarks(second.generation)["src_queues"] != store.watermarks(first.generation)["src_queues"]
    assert store.watermarks(second.generation)["src_queues"].startswith("wm-h-nokey-")
    assert _invalid(store) == ["secret_missing"]
    third = _refresh(store, None, "run-3")
    assert third.generation > second.generation  # without a secret every refresh stays a full one


def test_a_coordinator_test_leaves_no_keyring_entries(tmp_path: Path) -> None:
    """The helper deletes what a coordinator made in the OS vault: entries with the test prefix are equal before and after."""
    from autorag.testsupport import mark_keyring

    before = mark_keyring.count()
    with mark_keyring.isolated() as service:
        store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
        coord = _kr().RefreshCoordinator(store)  # real vault secret, created on first use
        item = _make_item(SYNTHETIC_SOURCE_RECORDS["src_queues_v1"][0])
        assert coord.publish([coord.build_capture("src_queues", [item], "wm-1", "c1", complete=True)], "run-1").published
        assert mark_keyring.count(service) == 1  # it really was created
    assert mark_keyring.count() == before
