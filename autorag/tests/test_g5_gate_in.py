"""Gate IN (autorag/engine/item_gate.py): one checkpoint every item passes before it is stored (Astra findings 2-6, top-PM design)."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from autorag.engine import config as cfg_mod
from autorag.engine import item_gate
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import sensitive
from autorag.tests.fixtures.g5.refresh_cases import SYNTHETIC_PRINCIPALS
from autorag.tests.test_g5_refresh import _assert_hidden_absent, _kr, _privacy_answer, _store_settings, _stored_parsed

_HIDDEN = ("customer_id", "birth")


def _rich_item() -> km.KnowledgeItem:
    """Every level an item has carries a hidden NAME or VALUE: scope, grain, dates, source, provenance, content."""
    return km.KnowledgeItem(
        item_id="ev-Cedar Desk", kind="definition", authority="data_evidence", trust_level="verified", owner="system",
        subject="Queue of Cedar Desk", scope={"source_id": "src_r", "column": "fact", "region": "Cedar Desk", "customer_id": "x"},
        grain=km.Grain(keys=["customer_id", "fact"], time_grain="day"),
        effective_from=date(1990, 5, 17), effective_to=date(2030, 1, 1),
        source=km.ItemSource(kind="sql", locator="src_r", file="customer_id Cedar Desk.csv", hidden_refs=["customer_id", "ref-1"]),
        provenance=km.Provenance(item_sha256="a" * 64, inputs=[km.InputHash(name="customer_id export", sha256="b" * 64)]),
        content={"text": "Queue Elm", "row": {"customer_id": "Cedar Desk", "birth": "1990-05-17", "fact": "open"}},
    )


def _record(*values: str) -> dict:
    return sensitive.hidden_value_record(values, "test-salt", min_length=4)


def test_gate_rules_name_every_model_field() -> None:
    assert set(item_gate.ITEM_RULES) == set(km.KnowledgeItem.model_fields)
    assert set(item_gate.SOURCE_RULES) == set(km.ItemSource.model_fields)
    assert set(item_gate.PROVENANCE_RULES) == set(km.Provenance.model_fields)
    assert set(item_gate.INPUT_RULES) == set(km.InputHash.model_fields)
    assert set(item_gate.GRAIN_RULES) == set(km.Grain.model_fields)


@pytest.mark.parametrize("table", ["ITEM_RULES", "SOURCE_RULES", "PROVENANCE_RULES", "INPUT_RULES", "GRAIN_RULES"])
def test_gate_in_refuses_a_model_field_without_a_rule(monkeypatch: pytest.MonkeyPatch, table: str) -> None:
    rules = getattr(item_gate, table)
    monkeypatch.delitem(rules, next(iter(rules)))
    with pytest.raises(item_gate.GateRefused) as refused:
        item_gate.gate_in([_rich_item()], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=_record("Cedar Desk"))
    assert refused.value.message_id == "MSG-PRV-01"


def test_gate_in_cleans_every_level_name_and_value() -> None:
    [out] = item_gate.gate_in([_rich_item()], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=_record("Cedar Desk", "1990-05-17"))
    parsed = out.model_dump(mode="json")
    _assert_hidden_absent([parsed], names=("customer_id", "birth"), values=("Cedar Desk", "1990-05-17"))
    assert out.effective_from is None  # a date that came from a data column and matches a hidden value is a data value
    assert out.effective_to == date(2030, 1, 1)  # another date stays
    assert out.scope["source_id"] == "src_r" and out.scope["column"] == "fact"  # the join key and clean scope stay
    assert out.item_id == "src_r-h1" and out.kind == "definition" and out.version == 1  # app-assigned fields stay
    assert out.grain.keys == ["fact"] and out.grain.time_grain == "day"
    assert out.source is not None and out.source.hidden_refs == ["ref-1"] and out.source.kind == "sql"
    assert out.content["row"] == {"fact": "open"}


def test_gate_in_recomputes_hashes_after_cleaning() -> None:
    item = _rich_item()
    [out] = item_gate.gate_in([item], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=_record("Cedar Desk", "1990-05-17"))
    expected = km.item_sha256({
        "kind": out.kind, "subject": out.subject, "scope": out.scope, "grain": out.grain.model_dump(mode="json"),
        "additivity": out.additivity, "authority": out.authority, "owner": out.owner, "trust_level": out.trust_level,
        "content": out.content,
    })
    assert out.content_sha256 == expected and out.content_sha256 != item.content_sha256
    assert out.provenance is not None and out.provenance.item_sha256 != "a" * 64  # a hash over the old raw data is not kept
    assert [h.sha256 for h in out.provenance.inputs] == ["b" * 64]  # an input hash the app computed itself is kept


def test_gate_in_leaves_a_clean_item_untouched() -> None:
    item = _rich_item().model_copy(update={
        "item_id": "ev-1", "subject": "queue", "effective_from": None, "grain": km.Grain(keys=["fact"]),
        "scope": {"source_id": "src_r"}, "source": km.ItemSource(kind="sql", locator="src_r"),
        "provenance": km.Provenance(item_sha256="a" * 64),
        "content": {"text": "Queue Elm", "row": {"fact": "open"}},
    })
    item = item.model_copy(update={"content_sha256": item_gate._content_hash(item)})
    item = item.model_copy(update={"provenance": item_gate._provenance(item)})
    [out] = item_gate.gate_in([item], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=_record("Cedar Desk"))
    assert out == item
    assert out.content_sha256 == item.content_sha256
    assert out.provenance is not None and item.provenance is not None
    assert out.provenance.item_sha256 == item.provenance.item_sha256


@pytest.mark.parametrize("field,bad", [
    ("content_sha256", "Cedar Desk"),
    ("content_sha256", "A" * 64),
    ("content_sha256", "abcd"),
    ("item_sha256", "Cedar Desk"),
    ("item_sha256", "A" * 64),
    ("item_sha256", ""),
])
def test_gate_in_refuses_forged_content_or_item_sha256(field: str, bad: str) -> None:
    """F1: forged text or bad hex in content_sha256 or provenance.item_sha256 must be refused with MSG-PRV-01."""
    item = _plain_item()
    if field == "content_sha256":
        item = item.model_copy(update={"content_sha256": bad})
    else:
        item = item.model_copy(update={"provenance": item.provenance.model_copy(update={"item_sha256": bad})})
    with pytest.raises(item_gate.GateRefused) as refused:
        item_gate.gate_in([item], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=_record("Cedar Desk"))
    assert refused.value.message_id == "MSG-PRV-01"


def test_item_cleaned_before_gate_recomputes_hashes_to_match_stored_content(tmp_path: Path) -> None:
    """F1: an item stripped before gate_in (_split_ready_items) must NOT keep its old hash over the raw hidden value."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    raw = _plain_item().model_copy(update={
        "content": {"text": "Queue open", "row": {"customer_id": "Cedar Desk", "fact": "open"}},
    })
    raw = raw.model_copy(update={"content_sha256": item_gate._content_hash(raw)})
    raw = raw.model_copy(update={"provenance": item_gate._provenance(raw)})
    pub = coord.publish([coord.build_capture("src_r", [raw], "wm-1", "c1", complete=True)], "f1-hash-1")
    assert pub.published
    with store.reader_for(pub.generation) as reader:
        [stored] = reader.read_items()
    expected_content_hash = item_gate._content_hash(stored)
    expected_prov = item_gate._provenance(stored)
    assert stored.content_sha256 == expected_content_hash
    assert stored.content_sha256 != raw.content_sha256
    assert stored.provenance is not None and expected_prov is not None and raw.provenance is not None
    assert stored.provenance.item_sha256 == expected_prov.item_sha256
    assert stored.provenance.item_sha256 != raw.provenance.item_sha256


def test_published_ready_made_item_passes_the_gate_at_every_level(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    pub = coord.publish([coord.build_capture("src_r", [_rich_item()], "wm-1", "c1", complete=True)], "gate-1")
    assert pub.published
    parsed = _stored_parsed(store, pub.generation)
    _assert_hidden_absent(parsed, names=("customer_id", "birth"), values=("Cedar Desk", "1990-05-17"))


def test_cursor_is_cleaned_even_when_the_watermark_is_already_hashed(tmp_path: Path) -> None:
    """Astra finding 4: a hashed watermark used to end the clean-up early, so the cursor kept the raw hidden value."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    cap = coord.build_capture("src_r", [_rich_item()], "wm-1", "page after Cedar Desk", complete=True)  # origin unknown: hashed
    assert cap.cursor.watermark.startswith("wm-h-")
    assert coord.publish([cap], "gate-2").published
    cursor, mark, _ = store.source_cursors()["src_r"]
    assert "cedar" not in (cursor or "").casefold() and "cedar" not in (mark or "").casefold()


def test_unauthorized_caller_is_denied_when_an_item_has_no_source(tmp_path: Path) -> None:
    """Astra finding 5: the denial path used to read items and dereference item.source.kind (None) before refusing."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: ())
    loose = km.KnowledgeItem(
        item_id="ev-loose", kind="definition", authority="data_evidence", trust_level="verified", owner="system", subject="loose",
        scope={"source_id": "src_r"}, content={"text": "Queue Elm", "row": {"fact": "open"}}, traceable=False,
    )
    assert coord.publish([coord.build_capture("src_r", [loose], "wm-1", "c1", complete=True)], "gate-3").published
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=lambda cfg, reader: ())
    from autorag.engine import refresh_contract as rc

    ask = lambda caller: orch.answer(  # noqa: E731
        "Q?", caller, source_ids=("src_r",), mode=rc.FreshnessMode.HISTORICAL, now=datetime.now(timezone.utc), max_age_hours=4.0
    )
    denied = ask("bob")  # no permission: the plain denial, whatever the items look like
    assert not denied.allowed and denied.message_id == "MSG-ACL-01" and denied.handoff is None
    ask("alice")  # an allowed caller does not crash on an item without a source either


class _FlipConfig(cfg_mod.ConfigService):
    """The first load is the stock config; every later load has the table `cedar_table` hidden (the admin just did it)."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def load(self):  # type: ignore[override]
        self.calls += 1
        config = super().load()
        if self.calls == 1:
            return config
        data = config.to_dict()
        data["auto_build"]["excluded_tables"] = ["cedar_table"]
        return self._validate_and_build(data, unlocked_proof_keys=frozenset())


def test_publish_reads_the_hide_list_fresh_inside_the_commit_lock(tmp_path: Path) -> None:
    """Astra finding 6 / A5: publish loaded the config once at its top, so a hide made during the commit wait was missed."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    service = _FlipConfig()
    coord = kr.RefreshCoordinator(store, config_service=service)
    item = _rich_item().model_copy(update={
        "item_id": "ev-1", "subject": "queue", "effective_from": None, "grain": km.Grain(keys=["fact"]),
        "scope": {"source_id": "src_r"}, "source": km.ItemSource(kind="sql", locator="src_r"),
        "provenance": km.Provenance(item_sha256="a" * 64),
        "content": {"text": "Queue in cedar_table", "row": {"fact": "open"}},
    })
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "gate-4")
    assert pub.published and service.calls >= 2
    assert "cedar_table" not in json.dumps(_stored_parsed(store, pub.generation))


def test_gate_in_marks_the_gap_where_a_value_was_cut_out_and_flags_an_emptied_answer_text() -> None:
    marker = cfg_mod.ConfigService().get_message("MSG-PRV-05")
    record = _record("Cedar Desk")
    base = _rich_item().model_copy(update={"item_id": "ev-1", "effective_from": None, "scope": {"source_id": "src_r"}})
    partly = base.model_copy(update={"subject": "Queue of Cedar Desk", "content": {"text": "Queue for Cedar Desk", "row": {"fact": "open"}}})
    [out] = item_gate.gate_in([partly], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=record)
    assert out.subject == f"Queue of {marker}" and out.content["text"] == f"Queue for {marker}" and out.usable
    whole = base.model_copy(update={"content": {"text": "Cedar Desk", "row": {"fact": "open"}}})
    [empty] = item_gate.gate_in([whole], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=record)
    assert "text" not in empty.content and not empty.usable and empty.unusable_reason == item_gate.EMPTIED
    assert "cedar" not in json.dumps(empty.model_dump(mode="json")).casefold()


def _plain_item() -> km.KnowledgeItem:
    return _rich_item().model_copy(update={
        "item_id": "ev-1", "subject": "queue", "effective_from": None, "grain": km.Grain(keys=["fact"]),
        "scope": {"source_id": "src_r"}, "source": km.ItemSource(kind="sql", locator="src_r"),
        "provenance": km.Provenance(item_sha256="a" * 64), "content": {"text": "Queue open", "row": {"fact": "open"}},
    })


def test_publish_with_a_declared_field_without_a_rule_says_the_privacy_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """N1: the gate refusal used to come out of publish() as the generic MSG-KNW-52 (fails there: message_id == 'MSG-KNW-52')."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    cap = coord.build_capture("src_r", [_plain_item()], "wm-1", "c1", complete=True)
    monkeypatch.delitem(item_gate.ITEM_RULES, next(iter(item_gate.ITEM_RULES)))
    pub = coord.publish([cap], "n1-1")
    assert not pub.published and pub.message_id == "MSG-PRV-01"


def test_publish_with_an_unreadable_hide_list_inside_the_commit_says_the_privacy_message(tmp_path: Path) -> None:
    """N1 (same cause): any unexpected error inside the commit step is a privacy refusal (fails on the old code: 'MSG-KNW-52')."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    state = {"calls": 0, "fail_on": 0}

    def loader(cfg, reader):
        state["calls"] += 1
        if state["fail_on"] and state["calls"] >= state["fail_on"]:
            raise ValueError("hide list unreadable")
        return _HIDDEN

    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    cap = coord.build_capture("src_r", [_plain_item()], "wm-1", "c1", complete=True)
    state["calls"], state["fail_on"] = 0, 2  # 1st read: publish start (fine); 2nd read: inside the commit lock (fails)
    pub = coord.publish([cap], "n1-2")
    assert not pub.published and pub.message_id == "MSG-PRV-01"


def test_publish_refuses_an_item_whose_scope_source_differs_or_is_missing(tmp_path: Path) -> None:
    """N2: already refused since fix1 (_validate_capture); this pins it through publish()."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    for scope in ({"source_id": "src_other"}, {}):
        item = _plain_item().model_copy(update={"scope": scope})
        pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "n2-1")
        assert not pub.published


def test_publish_cleans_an_unknown_key_three_levels_deep(tmp_path: Path) -> None:
    """Ruling: nested keys are CLEANED (name and value), not refused."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    deep = {"text": "Queue open", "row": {"fact": "open"}, "a": {"b": {"c": {"customer_id": "Cedar Desk", "note": "Call Cedar Desk"}}}}
    item = _plain_item().model_copy(update={"content": deep})
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "nest-1")
    assert pub.published
    _assert_hidden_absent(_stored_parsed(store, pub.generation), names=("customer_id", "birth"), values=("Cedar Desk",))


def test_a_cursor_that_only_starts_like_a_hash_is_still_cleaned(tmp_path: Path) -> None:
    """A4: 'cur-h-Cedar Desk' / 'wm-h-Cedar Desk' passed the gate unchanged (prefix check). Fails on the old code at the
    assertion that the stored cursor holds no 'cedar'."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    cap = coord.build_capture("src_r", [_rich_item()], "wm-h-Cedar Desk", "cur-h-Cedar Desk", complete=True)
    pub = coord.publish([cap], "a4-1")
    assert pub.published
    cursor, mark, _ = store.source_cursors()["src_r"]
    assert "cedar" not in (cursor or "").casefold() and "cedar" not in (mark or "").casefold()
    assert "cedar" not in repr(pub).casefold()


@pytest.mark.parametrize("prov", [
    {"dialect": "Cedar Desk"},
    {"formula_hash": "Cedar Desk"},
    {"formula_hash": "A" * 64},
    {"sqlglot_version": "Cedar Desk"},
    {"hash_source": "Cedar Desk"},
    {"inputs": [km.InputHash(name="f", sha256="Cedar Desk")]},
    {"inputs": [km.InputHash(name="f", sha256="b" * 64, hash_source="Cedar Desk")]},
])
def test_publish_refuses_app_fields_that_do_not_have_the_app_format(tmp_path: Path, prov: dict) -> None:
    """A3: these were copied unchecked. Fails on the old code at `assert not pub.published` (the item was stored)."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    item = _plain_item()
    item = item.model_copy(update={"provenance": item.provenance.model_copy(update=prov)})
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "a3-1")
    assert not pub.published and pub.message_id == "MSG-PRV-01"


def test_publish_accepts_app_fields_in_the_app_format(tmp_path: Path) -> None:
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    item = _plain_item()
    good = {"dialect": "tsql", "formula_hash": "e" * 64, "sqlglot_version": "27.0.0", "hash_source": "scan",
            "inputs": [km.InputHash(name="f", sha256="b" * 64, hash_source="computed")]}
    item = item.model_copy(update={"provenance": item.provenance.model_copy(update=good)})
    assert coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "a3-2").published


def test_publish_with_an_oserror_reading_an_active_generation_file_is_not_a_privacy_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """N1 narrow mapping: a damaged file or full disk stays the store's general refusal and nothing new is published."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    first = coord.publish([coord.build_capture("src_r", [_plain_item()], "wm-1", "c1", complete=True)], "n1-4")
    assert first.published
    active = store.gen_dir(store.active_generation())
    hit: list[str] = []
    real = Path.read_bytes

    def failing(self: Path) -> bytes:
        if self.parent == active and self.name == kr._SNAPSHOTS_FILE_NAME:
            hit.append(self.name)
            raise OSError("disk error")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", failing)
    cap = coord.build_capture("src_r", [_plain_item()], "wm-2", "c2", complete=True)
    pub = coord.publish([cap], "n1-5")
    assert hit
    assert not pub.published and pub.message_id != "MSG-PRV-01"
    assert store.active_generation() == first.generation


def _walk_world(tmp_path: Path, *, content: dict, scope: dict | None = None):
    from datetime import datetime as _datetime

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    loader = lambda cfg, reader: _HIDDEN  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    item = _plain_item().model_copy(update={"subject": "Call Cedar Desk", "content": content, **({"scope": scope} if scope else {})})
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "walk-1")
    assert pub.published
    return store, orch, pub, _datetime


@pytest.mark.parametrize("where", ["nested", "top_level", "scope"])
def test_a_hidden_value_is_collected_wherever_its_field_sits_and_leaves_subject_and_notes(tmp_path: Path, where: str) -> None:
    """Fix16 B. On 582696a the value was only collected from known places, so 'Cedar Desk' stayed in subject and note:
    `_assert_hidden_absent` fails at the (item, ('subject',), value, 'Cedar Desk') check (scope variant: same)."""
    from datetime import timezone as _tz

    base = {"text": "Call Cedar Desk", "row": {"fact": "open"}, "note": "Call Cedar Desk"}
    scope = None
    if where == "nested":
        content = {**base, "a": {"b": {"c": {"customer_id": "Cedar Desk", "note": "Call Cedar Desk"}}}}
    elif where == "top_level":
        content = {**base, "customer_id": "Cedar Desk"}
    else:
        content, scope = base, {"source_id": "src_r", "customer_id": "Cedar Desk"}
    store, orch, pub, dt = _walk_world(tmp_path, content=content, scope=scope)
    _assert_hidden_absent(_stored_parsed(store, pub.generation), names=("customer_id", "birth"), values=("Cedar Desk",))
    res = _privacy_answer(orch, ("src_r",), dt.now(_tz.utc))
    marker = cfg_mod.ConfigService().get_message("MSG-PRV-05")
    assert "cedar" not in res.answer.casefold() and "cedar" not in " ".join(res.evidence_ids).casefold()  # answer(): refused or marked
    assert (not res.allowed and res.message_id == "MSG-PRV-01") or marker in res.answer


def _schema_world(tmp_path: Path, text: str, *, schema: dict | None = None, extra: dict | None = None):
    from datetime import datetime as _datetime
    from datetime import timezone as _tz

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    loader = lambda cfg, reader: _HIDDEN  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    content = {"text": text, "row": {"fact": "open"}, **({"schema": schema} if schema is not None else {}), **(extra or {})}
    item = _plain_item().model_copy(update={"content": content})
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "sch-1")
    assert pub.published
    return store, pub, _privacy_answer(orch, ("src_r",), _datetime.now(_tz.utc))


def test_schema_technical_keys_of_a_hidden_field_are_no_values_but_its_sample_is(tmp_path: Path) -> None:
    """Fix16b (2): type 'text' is harmless (answer with 'text' allowed), sample 'Cedar Desk' is a value (cut). Entry fully removed."""
    schema = {"customer_id": {"type": "text", "sample": "Cedar Desk"}, "fact": {"type": "text"}}
    store, pub, ok = _schema_world(tmp_path / "ok", "Read the text carefully", schema=schema)
    assert ok.allowed and ok.answer == "Read the text carefully"
    stored = json.dumps(_stored_parsed(store, pub.generation))
    assert "customer_id" not in stored and "Cedar" not in stored
    _, _, bad = _schema_world(tmp_path / "bad", "Call Cedar Desk now", schema=schema)
    assert "cedar" not in bad.answer.casefold() and ((not bad.allowed and bad.message_id == "MSG-PRV-01") or "[hidden]" in bad.answer)


def test_schema_unknown_key_of_a_hidden_field_counts_as_a_value(tmp_path: Path) -> None:
    """Fix16b (3): a key not on the harmless list is a value, so its text is cut out of the answer text."""
    schema = {"customer_id": {"type": "text", "owner_hint": "Cedar Desk"}, "fact": {"type": "text"}}
    _, _, res = _schema_world(tmp_path, "Call Cedar Desk now", schema=schema)
    assert "cedar" not in res.answer.casefold() and ((not res.allowed and res.message_id == "MSG-PRV-01") or "[hidden]" in res.answer)


def test_a_nested_schema_block_elsewhere_is_collected_in_full(tmp_path: Path) -> None:
    """Fix16b (4): only the TOP-LEVEL schema block has harmless keys; 'text' under a nested 'schema' is a hidden value."""
    _, _, res = _schema_world(tmp_path, "Read the text carefully", extra={"a": {"schema": {"customer_id": {"type": "text"}}}})
    assert "text" not in res.answer.replace("[hidden]", "") and ((not res.allowed and res.message_id == "MSG-PRV-01") or "[hidden]" in res.answer)
    assert not (res.allowed and res.answer == "Read the text carefully")


@pytest.mark.parametrize("case,version,hidden_value", [
    ("no_dot", "27", None),
    ("equals_hidden_value", "27.0.0", "27.0.0"),
])
def test_publish_refuses_sqlglot_version_without_dot_or_equal_to_hidden_value(
    tmp_path: Path, case: str, version: str, hidden_value: str | None
) -> None:
    """Minor: version_pattern must contain a dot, and sqlglot_version equal to a hidden value of this source is refused."""
    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    coord = kr.RefreshCoordinator(store, hidden_names_loader=lambda cfg, reader: _HIDDEN)
    row = {"fact": "open"} if hidden_value is None else {"customer_id": hidden_value, "fact": "open"}
    item = _plain_item().model_copy(update={
        "content": {"text": "Queue open", "row": row},
        "provenance": _plain_item().provenance.model_copy(update={"sqlglot_version": version}),
    })
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], f"ver-{case}")
    assert not pub.published and pub.message_id == "MSG-PRV-01"


_PLANTED = "CedarPlanted9941"


@pytest.mark.parametrize("extra", [
    {"name": "customer_id", "customer_id": _PLANTED},                                              # (a) the Astra example
    {"name": "customer_id", "a": {"b": {"customer_id": _PLANTED}}},                                # (b) hidden key two levels deeper
    {"name": "customer_id", "more": {"column": "customer_id", "value": _PLANTED}},                 # (c) a second described entry inside
    {"name": "customer_id", "more": {"x": {"field": "customer_id", "sample": [_PLANTED]}}},        # (c') ... nested deeper
], ids=["a_example", "b_two_levels_deeper", "c_second_described_entry", "c_second_entry_deeper"])
def test_a_value_inside_a_dropped_nested_entry_is_still_collected(tmp_path: Path, extra: dict, caplog: pytest.LogCaptureFixture) -> None:
    """Fix18 (Astra blocker). On b19393a the dropped `extra` object was never walked: the planted value was not collected, so
    "Call CedarPlanted9941" stayed in content.text -> `_assert_hidden_absent` fails at (item, ('content','text'), value, planted)."""
    from datetime import datetime as _datetime
    from datetime import timezone as _tz

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    loader = lambda cfg, reader: _HIDDEN  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    content = {"text": f"Call {_PLANTED}", "row": {"fact": "open"}, "extra": extra}
    item = _plain_item().model_copy(update={"subject": f"About {_PLANTED}", "content": content})
    with caplog.at_level("DEBUG"):
        pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "fix18-1")
        assert pub.published
        res = _privacy_answer(orch, ("src_r",), _datetime.now(_tz.utc))
    _assert_hidden_absent(_stored_parsed(store, pub.generation), names=("customer_id",), values=(_PLANTED,))
    classification = (store.gen_dir(pub.generation) / "source_classifications.json").read_text(encoding="utf-8")
    everything = " ".join([
        res.answer or "", res.historical_label or "", *res.evidence_ids, repr(res), repr(pub), classification,
        json.dumps(store.audit_events(), default=str), caplog.text, repr(list(orch._cache)),  # noqa: SLF001
    ])
    assert _PLANTED.casefold() not in everything.casefold()


def _publish_planted(tmp_path: Path, content: dict, scope: dict | None = None):
    from datetime import datetime as _datetime
    from datetime import timezone as _tz

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    loader = lambda cfg, reader: _HIDDEN  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    item = _plain_item().model_copy(update={"subject": f"About {_PLANTED}", "content": content, **({"scope": scope} if scope else {})})
    pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "fix18b-1")
    assert pub.published
    res = _privacy_answer(orch, ("src_r",), _datetime.now(_tz.utc))
    return store, pub, res


@pytest.mark.parametrize("case", ["example_key", "value_as_key", "top_level_describes", "scope_is_about"])
def test_everything_that_belongs_to_a_hidden_field_is_its_value(tmp_path: Path, case: str) -> None:
    """Fix18b: unknown = value. On b62bd8e each case leaves 'Call CedarPlanted9941' in content.text and the subject:
    `_assert_hidden_absent` fails at (item, ('content','text'), value, planted)."""
    text = {"text": f"Call {_PLANTED}"}
    scope = None
    if case == "example_key":      # the dropped entry holds a key that is neither a hidden key nor a value key
        content = {**text, "row": {"fact": "open"}, "extra": {"name": "customer_id", "example": _PLANTED}}
    elif case == "value_as_key":   # the value is a mapping KEY under the hidden key
        content = {**text, "row": {"fact": "open"}, "customer_id": {_PLANTED: 12}}
    elif case == "top_level_describes":
        content = {**text, "name": "customer_id", "example": _PLANTED}
    else:
        content, scope = {**text, "example": _PLANTED}, {"source_id": "src_r", "column": "customer_id"}
    store, pub, res = _publish_planted(tmp_path, content, scope)
    _assert_hidden_absent(_stored_parsed(store, pub.generation), names=("customer_id",), values=(_PLANTED,))
    assert _PLANTED.casefold() not in " ".join([res.answer or "", *res.evidence_ids, repr(res)]).casefold()


_SEEDS = range(300)


def _rand_tree(rng, depth: int):
    if depth == 0 or rng.random() < 0.3:
        return rng.choice([f"w{rng.randint(0, 99999)}x", rng.randint(0, 999), True, None])
    if rng.random() < 0.5:
        return {f"k{rng.randint(0, 5)}": _rand_tree(rng, depth - 1) for _ in range(rng.randint(1, 3))}
    return [_rand_tree(rng, depth - 1) for _ in range(rng.randint(1, 3))]


def _dict_nodes(tree) -> list[dict]:
    found: list[dict] = []
    if isinstance(tree, dict):
        found.append(tree)
        for inner in tree.values():
            found.extend(_dict_nodes(inner))
    elif isinstance(tree, list):
        for inner in tree:
            found.extend(_dict_nodes(inner))
    return found


def _through_the_gates(content: dict, scope: dict, plant: str | None, *, source_kind: str = "sql"):
    kr = _kr()
    item = _plain_item().model_copy(update={
        "subject": f"About {plant}" if plant else "About queues",
        "content": content,
        "scope": scope,
        "source": km.ItemSource(kind=source_kind, locator="src_r"),
    })
    [split], _, withheld = kr._split_ready_items([item], frozenset(_HIDDEN))
    record = sensitive.hidden_value_record([v for _, v in withheld], "gen-salt", min_length=4)
    [out] = item_gate.gate_in([split], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=record)
    return item, out


def test_fixed_word_dict_or_list_content_is_collected_but_scalar_is_skipped() -> None:
    """Fix19b Rule 1: under unit/grain/variant/direction, only a single scalar is skipped; dicts and lists are collected."""
    for nested in ({"top": "Cedar99"}, ["Cedar99"]):
        _, out = _through_the_gates(
            {"text": "Queue open", "customer_id": {"unit": nested}}, {"source_id": "src_r"}, "Cedar99"
        )
        shown = json.dumps(out.model_dump(mode="json"), default=str).casefold()
        assert "cedar99" not in shown and "customer_id" not in shown
    _, out_scalar = _through_the_gates(
        {"text": "Per day", "customer_id": {"unit": "day"}}, {"source_id": "src_r"}, None
    )
    assert out_scalar.content.get("text") == "Per day"


def test_known_field_name_as_key_in_collect_is_not_a_value() -> None:
    """Fix19b Rule 4: key text that is a known field name (words.known) is no value; 'status' stays allowed, 'open' is recorded."""
    content = {"text": "Queue status open", "row": {"status": "ok", "fact": "x"}, "customer_id": {"row": {"status": "open"}}}
    _, out = _through_the_gates(content, {"source_id": "src_r"}, "open")
    text = str(out.content.get("text", ""))
    assert "status" in text and "open" not in text.casefold()
    assert "customer_id" not in json.dumps(out.model_dump(mode="json"), default=str).casefold()


def test_table_form_with_hidden_name_is_refused_with_msg_prv_01() -> None:
    """Rule 2/3: if a hidden field is named anywhere and a list of lists holds a non-field element, refuse with MSG-PRV-01."""
    content = {"text": "Queue open", "columns": ["fact", "customer_id"], "rows": [["open", "CedarDesk99"]]}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_with_only_visible_names_stays_unchanged() -> None:
    """Rule 2/3 opposite: table form with only visible names passes unchanged."""
    content = {"text": "Queue open", "columns": ["fact", "status"], "rows": [["open", "ok"]]}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_table_form_names_as_entries_with_hidden_name_is_refused() -> None:
    """Fix19b Rule 2/3: names as entries (dicts) with a hidden name + list of lists with non-field values -> MSG-PRV-01."""
    content = {"columns": [{"name": "customer_id"}, {"name": "fact"}], "rows": [["Cedar", "open"]]}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_names_as_entries_with_only_visible_names_stays_unchanged() -> None:
    """Fix19b Rule 2/3 visible twin: names as entries with only visible names stay unchanged."""
    content = {"columns": [{"name": "status"}, {"name": "fact"}], "rows": [["ok", "open"]]}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_table_form_names_in_scope_with_rows_in_content_is_refused() -> None:
    """Fix19b Rule 2/3: hidden name in scope + list of lists with non-field values in content -> MSG-PRV-01."""
    content = {"text": "Queue open", "rows": [["Cedar", "open"]]}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r", "column": "customer_id"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_names_in_scope_with_only_visible_names_stays_unchanged() -> None:
    """Fix19b Rule 2/3 visible twin: visible column in scope + list of lists in content stay unchanged."""
    content = {"text": "Queue open", "rows": [["ok", "open"]]}
    item, out = _through_the_gates(content, {"source_id": "src_r", "column": "fact"}, None)
    assert out.content == item.content and out.usable


def test_table_form_flat_parallel_list_with_hidden_name_is_refused() -> None:
    """Fix19b Rule 3: list of names containing a hidden name + same-length flat list with non-field value -> MSG-PRV-01."""
    content = {"columns": ["customer_id", "fact"], "values": ["Cedar", "open"]}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_flat_parallel_list_with_only_visible_names_stays_unchanged() -> None:
    """Fix19b Rule 3 visible twin: flat parallel lists with only visible names stay unchanged."""
    content = {"columns": ["status", "fact"], "values": ["ok", "open"]}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_discovery_key_list_of_known_field_names_still_passes() -> None:
    """Fix19b Rule 2 exception: pure known-field key lists (as written by discovery at knowledge_import.py:329) still pass."""
    kr = _kr()
    item = _plain_item().model_copy(update={
        "grain": km.Grain(keys=["order_id", "line_id"]),
        "scope": {"source_id": "src_r", "note": "customer_id"},
        "content": {"keys": [["order_id", "line_id"]]},
    })
    [split], _, withheld = kr._split_ready_items([item], frozenset(_HIDDEN))
    record = sensitive.hidden_value_record([v for _, v in withheld], "gen-salt", min_length=4)
    [out] = item_gate.gate_in([split], source_id="src_r", hidden_names=frozenset(_HIDDEN), record=record)
    assert out.content == {"keys": [["order_id", "line_id"]]} and out.usable


def test_generated_contents_never_keep_a_planted_hidden_value() -> None:
    """Fix18b/18c/19/19b generated test: seeds 0..299 (plain `random.Random(seed)`), depth up to 4, 21 shapes of a hidden field
    (0..16 from fix18b/18c/19, plus 17: dict/list under words.fixed, 18: table form with names as entries, 19: hidden name in scope
    with rows in content, 20: flat parallel list)."""
    import random

    failures = []
    for seed in _SEEDS:
        rng = random.Random(seed)
        plant = f"Zq{seed}Planted"
        root = {"text": f"Call {plant}", "extra": _rand_tree(rng, 4), "other": _rand_tree(rng, 3)}
        scope = {"source_id": "src_r"}
        node = rng.choice(_dict_nodes(root))
        shape = seed % 21
        source_kind = "sql"
        top_key = None
        if shape == 0:
            node["customer_id"] = rng.choice([plant, {"k": plant}, [plant], {plant: 12}])
        elif shape == 1:
            node["ent"] = {rng.choice(["name", "column", "field"]): "customer_id", rng.choice(["example", "note", "foo"]): plant}
        elif shape == 2:
            node["ent"] = {"column": "customer_id", "a": {"b": [{"x": plant}]}}
        elif shape == 3:
            root["schema"] = {"customer_id": {"type": "text", rng.choice(["example", "tag"]): plant}, "fact": {"type": "text"}}
        elif shape == 4:
            scope["customer_id"] = plant
        elif shape == 5:
            root["name"], root["example"] = "customer_id", plant
        elif shape == 6:
            scope["column"], root["example"] = "customer_id", plant
        elif shape == 7:
            node["customer_id"] = {plant: {"deeper": [plant]}}
        elif shape == 8:  # listed words as KEYS below a hidden field: what stands under them is still its value
            node["customer_id"] = {rng.choice(["text", "row", "where", "meaning", "measure_ref"]): plant}
        elif shape == 9:
            node["ent"] = {"name": "customer_id", rng.choice(["text", "where", "meaning"]): plant}
        elif shape == 10:  # a customer's NAME is a value (name is only skipped when it is a field name we know)
            node["customer_id"] = {"name": plant}
        elif shape == 11:
            node["customer_id"] = {"row": {"k": [plant]}, "text": [plant]}
        elif shape == 12:  # technical keys in a nested entry are collected as values (only top-level schema block skips them)
            node["ent"] = {"name": "customer_id", rng.choice(["type", "nullable", "length", "precision", "scale"]): plant}
        elif shape == 13:  # a hidden-field entry inside a list
            node["entries"] = [{"name": "fact", "v": "open"}, {"column": "customer_id", rng.choice(["text", "where", "meaning", "example"]): plant}]
        elif shape == 14:  # value ONLY in top-level text/row/meaning, source sql -> collected, removed, unusable MSG-PRV-01
            top_key = rng.choice(["text", "row", "meaning"])
            root = {"name": "customer_id", top_key: plant}
        elif shape == 15:  # value ONLY in top-level text/row/meaning, source pack -> kept, only name cleaned
            source_kind = "pack"
            top_key = rng.choice(["text", "row", "meaning"])
            root = {"name": "customer_id", top_key: f"customer_id {plant}"}
        elif shape == 16:  # table form -> refused with MSG-PRV-01
            node["tbl"] = {"columns": ["fact", "customer_id"], "rows": [["open", plant]]}
        elif shape == 17:  # fix19b Rule 1: dict or list under words.fixed is collected
            node["customer_id"] = {"unit": rng.choice([{"top": plant}, [plant]])}
        elif shape == 18:  # fix19b Rule 2/3: table form with names as entries -> refused with MSG-PRV-01
            node["tbl"] = {"columns": [{"name": "customer_id"}, {"name": "fact"}], "rows": [[plant, "open"]]}
        elif shape == 19:  # fix19b Rule 2/3: hidden name in scope + rows in content -> refused with MSG-PRV-01
            scope["column"] = "customer_id"
            node["rows"] = [[plant, "open"]]
        else:  # shape == 20: fix19b Rule 3: flat parallel list -> refused with MSG-PRV-01
            node["tbl"] = {"columns": ["customer_id", "fact"], "values": [plant, "open"]}
        if shape in (16, 18, 19, 20):
            try:
                _through_the_gates(root, scope, plant, source_kind=source_kind)
            except item_gate.GateRefused as refused:
                if refused.message_id != "MSG-PRV-01":
                    failures.append((seed, shape))
            else:
                failures.append((seed, shape))
            continue
        try:
            _, out = _through_the_gates(root, scope, None if shape == 15 else plant, source_kind=source_kind)
        except item_gate.GateRefused as refused:
            if shape == 15 or refused.message_id != "MSG-PRV-01":
                failures.append((seed, shape))
            continue
        shown = json.dumps(out.model_dump(mode="json"), default=str).casefold()
        if shape == 15:
            kept_val = str(out.content.get(top_key or "", ""))
            if "customer_id" in shown or not out.usable or "(hidden field)" not in kept_val or plant.casefold() not in kept_val.casefold():
                failures.append((seed, shape))
        elif shape == 14:
            if plant.casefold() in shown or "customer_id" in shown or out.usable or out.unusable_reason != "MSG-PRV-01":
                failures.append((seed, shape))
        elif plant.casefold() in shown or "customer_id" in shown:
            failures.append((seed, shape))
    assert not failures, f"seeds (seed, shape) that leaked: {failures}"


def test_generated_contents_without_a_hidden_field_stay_unchanged() -> None:
    """Fix18b opposite: the same random contents (structure words included) with NO hidden field are not changed by the gates."""
    import random

    changed = []
    for seed in _SEEDS:
        rng = random.Random(seed)
        root = {"text": f"Call w{seed}x", "extra": _rand_tree(rng, 4), "other": _rand_tree(rng, 3), "unit": "kg", "row": {"fact": "open"}}
        if seed % 2:
            root["schema"] = {"fact": {"type": "text", "tag": f"w{seed}"}}
            root["ent"] = {"name": "fact", "example": f"w{seed}y"}
        scope = {"source_id": "src_r", "column": "fact"} if seed % 3 == 0 else {"source_id": "src_r"}
        item, out = _through_the_gates(json.loads(json.dumps(root)), scope, None)
        if out.content != item.content or out.scope != item.scope or out.subject != item.subject:
            changed.append(seed)
    assert not changed, f"seeds whose content changed: {changed}"


def test_generated_short_fixed_words_and_schema_type_never_block_an_answer_word() -> None:
    """Fix18c opposite: unit/grain content ('day') at their allowed place and `type` ('text') in the top-level schema entry of a
    hidden field are not values: the answer text 'Per day read the text carefully' keeps both words. The planted value goes."""
    import random

    bad = []
    for seed in _SEEDS:
        rng = random.Random(seed)
        plant = f"Zq{seed}Planted"
        root = {
            "text": "Per day read the text carefully", "extra": _rand_tree(rng, 3),
            "ent": {"name": "customer_id", "unit": "day", "grain": "day", "example": plant},
            "schema": {"customer_id": {"type": "text", "sample": plant}, "fact": {"type": "text"}},
        }
        _, out = _through_the_gates(root, {"source_id": "src_r"}, None)
        shown = json.dumps(out.model_dump(mode="json"), default=str).casefold()
        if out.content.get("text") != "Per day read the text carefully" or plant.casefold() in shown or "customer_id" in shown:
            bad.append(seed)
    assert not bad, f"seeds that blocked 'day'/'text' or leaked: {bad}"
