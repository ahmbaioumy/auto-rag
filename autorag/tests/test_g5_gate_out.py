"""Gate OUT: one check right before an answer is handed over - fresh, cached and historical answers alike (top-PM design)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from autorag.engine import item_gate
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine import sensitive
from autorag.tests.test_g5_refresh import _hidden_setup, _privacy_answer

_KINDS = ("fresh", "cached", "historical")


def _world(tmp_path: Path):
    hidden: list[str] = []
    store, coord, orch, pub = _hidden_setup(tmp_path, hidden)
    return hidden, store, orch


def _hide_in_flight(orch, hidden: list[str], name: str = "label"):
    """What an admin does while an answer is on its way: the hide goes through the one entry that shares the release lock."""
    return lambda: orch.apply_hide_change(lambda: hidden.append(name))


def _ask(orch, kind: str, **kwargs):
    now = datetime.now(timezone.utc) + (timedelta(hours=2) if kind == "historical" else timedelta(0))
    return _privacy_answer(orch, ("src_h",), now, **kwargs), now


@pytest.mark.parametrize("kind", _KINDS)
def test_field_hidden_between_prepare_and_release_refuses_every_answer_kind(tmp_path: Path, kind: str) -> None:
    hidden, _, orch = _world(tmp_path)
    if kind == "cached":
        warm, _ = _ask(orch, kind)
        assert warm.allowed and not warm.from_cache
    elif kind == "historical":
        first, _ = _ask(orch, kind)
        assert first.allowed and first.historical_label
        orch._cache.clear()  # noqa: SLF001  (so the hooked call below is a fresh historical answer)
    cached_before = len(orch._cache)  # noqa: SLF001
    res, _ = _ask(orch, kind, on_before_release=_hide_in_flight(orch, hidden))
    assert hidden == ["label"]
    assert not res.allowed and res.answer == "" and res.evidence_ids == () and not res.from_cache
    assert res.message_id == item_gate.MSG_HIDE_CHANGED and res.handoff is None
    assert len(orch._cache) == cached_before  # noqa: SLF001  (nothing was cached by the refused call)


def test_hide_call_returns_then_no_answer_kind_is_released_any_more(tmp_path: Path) -> None:
    """The sentence: hide -> the call returns -> every answer kind released after it refuses."""
    hidden, _, orch = _world(tmp_path)
    assert _ask(orch, "fresh")[0].allowed
    assert _ask(orch, "cached")[0].from_cache
    assert _ask(orch, "historical")[0].historical_label
    orch.apply_hide_change(lambda: hidden.append("label"))
    for kind in _KINDS:
        res, _ = _ask(orch, kind)
        assert not res.allowed and res.answer == "" and res.evidence_ids == (), kind
    # An answer that was already past the check when the hide was called is handed over only inside the same lock:
    # the hide call waits for it, so it cannot return in the middle of a hand-over.
    assert orch.acl.coordination_lock() is orch.acl.coordination_lock()


def test_release_check_runs_inside_the_lock_that_hide_calls_use(tmp_path: Path) -> None:
    hidden: list[str] = []
    store, coord, orch, _ = _hidden_setup(tmp_path, hidden)
    owned: list[bool] = []

    def loader(cfg, reader):
        owned.append(orch.acl.coordination_lock()._is_owned())  # noqa: SLF001
        return tuple(hidden)

    orch._hidden_names_loader = loader  # noqa: SLF001
    assert _ask(orch, "fresh")[0].allowed
    assert owned[0] is False and owned[-1] is True  # first read at prepare (no lock); the release check holds the lock


def test_evidence_ids_are_neutral(tmp_path: Path) -> None:
    """Astra finding 2: evidence ids carry no item id (an item id can be built from a hidden value)."""
    hidden, _, orch = _world(tmp_path)
    res, _ = _ask(orch, "fresh")
    assert res.allowed and res.evidence_ids == tuple(f"E{n}" for n in range(1, 31))
    again, _ = _ask(orch, "cached")
    assert again.from_cache and again.evidence_ids == res.evidence_ids


def test_gate_out_refuses_a_hidden_value_in_any_part_of_the_object() -> None:
    record = sensitive.hidden_value_record(["Cedar Desk"], "salt", min_length=4)
    item_gate.gate_out("Queue Elm", ("E1",), None, records=[record])
    for text, ids, label in (("Queue for Cedar Desk", (), None), ("ok", ("ev-Cedar Desk",), None), ("ok", (), "snapshot of cedar desk")):
        with pytest.raises(item_gate.GateRefused) as refused:
            item_gate.gate_out(text, ids, label, records=[record])
        assert refused.value.message_id == "MSG-PRV-01"


def test_denied_caller_is_decided_before_any_item_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Astra finding 5: the ACL decision comes first and reads no items; reading for the admin record cannot change the reply."""
    hidden, _, orch = _world(tmp_path)

    def broken(self):  # noqa: ANN001
        raise OSError("items unreadable")

    monkeypatch.setattr(ks.Reader, "read_items", broken)
    res = orch.answer("Q?", "bob", source_ids=("src_h",), mode=rc.FreshnessMode.HISTORICAL,
                      now=datetime.now(timezone.utc), max_age_hours=4.0)
    assert not res.allowed and res.message_id == "MSG-ACL-01" and res.handoff is None


def test_admin_audit_keeps_the_mapping_from_neutral_ids_to_real_item_ids(tmp_path: Path) -> None:
    hidden, store, orch = _world(tmp_path)
    res, _ = _ask(orch, "fresh")
    events = [e for e in store.audit_events() if e["kind"] == "answer_evidence_map"]
    assert len(events) == 1
    mapping = events[0]["details"]["evidence"]
    assert list(mapping) == list(res.evidence_ids) and all(v.startswith("sql-") for v in mapping.values())
    assert len(set(mapping.values())) == 30  # every neutral id stands for one real item


# ---- the hide path is structural: ConfigService.save shares the release lock (every entry point ends in save) ----


def _settings_world(tmp_path: Path):
    from autorag.engine import config as cfg_mod
    from autorag.tests.fixtures.g5.refresh_cases import SYNTHETIC_PRINCIPALS
    from autorag.tests.test_g5_refresh import _hidden_capture, _kr, _store_settings

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_h",))
    service = cfg_mod.ConfigService(user_config_path=tmp_path / "user.yaml")
    coord = kr.RefreshCoordinator(store, config_service=service)
    orch = kr.AnswerOrchestrator(store, acl, config_service=service)
    assert coord.publish([_hidden_capture(coord, tmp_path / "sql1")], "settings-1").published
    return service, store, orch


@pytest.mark.parametrize("kind", _KINDS)
def test_real_settings_save_between_prepare_and_release_refuses_every_answer_kind(tmp_path: Path, kind: str) -> None:
    """Through the REAL save call (not apply_hide_change): hiding the field `label` in the settings page."""
    service, _, orch = _settings_world(tmp_path)
    if kind != "fresh":
        assert _ask(orch, kind)[0].allowed
        if kind == "historical":
            orch._cache.clear()  # noqa: SLF001
    res, _ = _ask(orch, kind, on_before_release=lambda: service.save({"auto_build": {"excluded_tables": ["label"]}}))
    assert not res.allowed and res.answer == "" and res.message_id == item_gate.MSG_HIDE_CHANGED


def test_direct_write_to_the_settings_file_is_caught_by_the_fresh_read(tmp_path: Path) -> None:
    """A write that does not go through ConfigService.save (another program) is still seen by the release step."""
    _, _, orch = _settings_world(tmp_path)

    def write_file() -> None:
        (tmp_path / "user.yaml").write_text("auto_build:\n  excluded_tables:\n  - label\n", encoding="utf-8")

    res, _ = _ask(orch, "fresh", on_before_release=write_file)
    assert not res.allowed and res.message_id == item_gate.MSG_HIDE_CHANGED


def test_settings_save_waits_for_the_release_lock(tmp_path: Path) -> None:
    """Save (settings page, import, restore, reset all end in save) takes the same lock as the release step."""
    import threading

    service, _, orch = _settings_world(tmp_path)
    done = threading.Event()
    worker = threading.Thread(target=lambda: (service.save({}), done.set()))
    with orch.acl.coordination_lock():
        worker.start()
        assert not done.wait(0.5)  # blocked while a release could be in progress
    assert done.wait(30)
    worker.join(30)
