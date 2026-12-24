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


def _rand_tree(rng, depth: int, *, lists_of_lists: bool = True, in_list: bool = False):
    """Random content. `lists_of_lists=False`: no list ever holds a list (K1: a shape that must NOT be refused cannot be refused by
    accident through the table rule). The random draws are the same as before, so the default trees are unchanged."""
    if depth == 0 or rng.random() < 0.3:
        return rng.choice([f"w{rng.randint(0, 99999)}x", rng.randint(0, 999), True, None])
    if rng.random() < 0.5 or (in_list and not lists_of_lists):
        return {f"k{rng.randint(0, 5)}": _rand_tree(rng, depth - 1, lists_of_lists=lists_of_lists) for _ in range(rng.randint(1, 3))}
    return [_rand_tree(rng, depth - 1, lists_of_lists=lists_of_lists, in_list=True) for _ in range(rng.randint(1, 3))]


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


def _through_the_gates(content: dict, scope: dict, plant: str | None, *, source_kind: str = "sql", **item_fields):
    kr = _kr()
    item = _plain_item().model_copy(update={
        "subject": f"About {plant}" if plant else "About queues",
        "content": content,
        "scope": scope,
        "source": km.ItemSource(kind=source_kind, locator="src_r"),
        **item_fields,  # fix19e: e.g. item_id / additivity for shape 30 (defaults unchanged)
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


# ---- fix19c: one named test per attack finding (each fails on 0855095 at the assert named in its docstring) ----

_MARKER_TEXT = cfg_mod.ConfigService().get_message("MSG-PRV-05")  # the neutral gap marker


def _through_many(items: list[km.KnowledgeItem]) -> list[km.KnowledgeItem]:
    """Several items of ONE source through the same two steps publish uses (split, then gate_in with the source's record)."""
    kr = _kr()
    split, _, withheld = kr._split_ready_items(items, frozenset(_HIDDEN))
    record = sensitive.hidden_value_record([v for _, v in withheld], "gen-salt", min_length=4)
    return item_gate.gate_in(split, source_id="src_r", hidden_names=frozenset(_HIDDEN), record=record)


def _shown(out: km.KnowledgeItem) -> str:
    return json.dumps(out.model_dump(mode="json"), default=str).casefold()


def test_values_map_keys_of_an_item_about_a_hidden_field_are_values() -> None:
    """Finding 1 (must-fix). On 0855095 `_source_fields` (knowledge_refresh.py:144) read the `values` map as a row, so 'CedarTop77'
    became a KNOWN field name and `_collect` did not record it: fails at `assert "cedartop77" not in _shown(pack_out)`."""
    scope = {"source_id": "src_r", "field": "customer_id"}
    content = {"text": "Most frequent: CedarTop77", "values": {"CedarTop77": 12}}
    pack = _plain_item().model_copy(update={"scope": scope, "content": content, "source": km.ItemSource(kind="pack", locator="src_r")})
    [pack_out] = _through_many([pack])
    assert "cedartop77" not in _shown(pack_out)
    assert pack_out.usable and pack_out.content == {"text": f"Most frequent: {_MARKER_TEXT}"}
    # sql: the item about the hidden field is emptied, and the same value in a second item of that source is cut too.
    sql_about = pack.model_copy(update={"item_id": "ev-a", "source": km.ItemSource(kind="sql", locator="src_r")})
    other = _plain_item().model_copy(update={"item_id": "ev-b", "content": {"text": "Top account: CedarTop77", "row": {"fact": "open"}}})
    outs = _through_many([sql_about, other])
    assert all("cedartop77" not in _shown(o) for o in outs)
    assert outs[1].content["text"] == f"Top account: {_MARKER_TEXT}"


def test_values_map_keys_of_a_plain_item_stay_field_names() -> None:
    """Finding 1 twin: in an item NOT about a hidden field a row's keys stay field names ('status' is no value, answer allowed)."""
    content = {"text": "Queue status open", "row": {"status": "ok", "fact": "x"}, "customer_id": {"row": {"status": "open"}}}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, "open")
    assert out.content["text"].startswith("Queue status") and out.usable


def test_pack_item_about_a_hidden_field_keeps_only_text() -> None:
    """Finding 2 (must-fix, Rule 2a + fix19b-1 top-level branch). On 0855095 keep mode kept every listed word (unit dict, row,
    meaning, type ...): fails at `assert out.content == {"text": "Queue open"}`."""
    content = {
        "name": "customer_id", "text": "Queue open", "unit": {"top": "CedarU1"}, "row": {"CedarR2": "z9"},
        "meaning": "CedarM3 is the main one", "type": "CedarT4", "where": "region = 'CedarW5'",
    }
    item = _plain_item().model_copy(update={"subject": "About CedarU1", "content": content, "source": km.ItemSource(kind="pack", locator="src_r")})
    [out] = _through_many([item])
    assert out.content == {"text": "Queue open"}
    assert out.usable
    shown = _shown(out)
    assert not any(v in shown for v in ("cedaru1", "cedarr2", "cedarm3", "cedart4", "cedarw5", "customer_id"))


def test_pack_item_about_a_hidden_field_keeps_a_single_fixed_word_and_its_answer_word() -> None:
    """Finding 2 twin: a single scalar under unit stays, and the answer word 'day' stays allowed."""
    content = {"name": "customer_id", "text": "Per day", "unit": "day"}
    item = _plain_item().model_copy(update={"content": content, "source": km.ItemSource(kind="pack", locator="src_r")})
    [out] = _through_many([item])
    assert out.content == {"text": "Per day", "unit": "day"} and out.usable


def test_scope_siblings_of_a_hidden_name_entry_are_values() -> None:
    """Finding 3. On 0855095 the scope was walked with `describing_top=False`, so 'example' beside the hidden column stayed and was
    not recorded: fails at `assert "cedarscope5" not in _shown(out)` (scope and text keep it)."""
    scope = {"source_id": "src_r", "column": "customer_id", "example": "CedarScope5"}
    _, out = _through_the_gates({"text": "Top: CedarScope5"}, scope, "CedarScope5", source_kind="pack")
    assert "cedarscope5" not in _shown(out) and "customer_id" not in _shown(out)
    assert out.scope == {"source_id": "src_r"}


def test_scope_siblings_of_a_visible_column_stay() -> None:
    """Finding 3 twin: a scope about a VISIBLE column keeps its other keys."""
    scope = {"source_id": "src_r", "column": "fact", "example": "w1"}
    item, out = _through_the_gates({"text": "Queue open"}, scope, None)
    assert out.scope == item.scope and out.content == item.content and out.usable


@pytest.mark.parametrize("spelled", ["customer_id\u200b", "[customer_id]"])
def test_a_hidden_name_in_another_spelling_still_names_the_field(spelled: str) -> None:
    """Finding 4. On 0855095 the walk compared names exactly while the display redaction matched any spelling, so the entry was
    not seen as hidden and 'CedarZw6' stayed beside a masked name: fails at `assert "cedarzw6" not in _shown(out)`."""
    content = {"text": "Call CedarZw6", "ent": {"name": spelled, "value": "CedarZw6"}}
    _, out = _through_the_gates(content, {"source_id": "src_r"}, "CedarZw6")
    assert "cedarzw6" not in _shown(out)


def test_a_visible_name_in_brackets_stays() -> None:
    """Finding 4 twin: a visible field name in another spelling is not a hidden name; the entry stays."""
    content = {"text": "Queue open", "ent": {"name": "[fact]", "value": "open"}}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_an_entry_naming_the_hidden_field_under_another_key_is_its_value() -> None:
    """Finding 5. On 0855095 only name/column/field/measure/dimension made an entry about a field, so 'value' stayed: fails at
    `assert "cedarkey7" not in _shown(out)`."""
    content = {"text": "Call CedarKey7", "filters": [{"key": "customer_id", "value": "CedarKey7"}]}
    _, out = _through_the_gates(content, {"source_id": "src_r"}, "CedarKey7")
    assert "cedarkey7" not in _shown(out) and "customer_id" not in _shown(out)


def test_an_entry_naming_a_visible_field_under_another_key_stays() -> None:
    """Finding 5 twin."""
    content = {"text": "Queue open", "filters": [{"key": "fact", "value": "open"}]}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_table_form_with_rows_mixed_with_other_elements_is_refused() -> None:
    """Finding 6. On 0855095 a list counted as rows only when ALL its elements were lists: `pytest.raises` fails (no refusal)."""
    content = {"columns": ["customer_id", "fact"], "rows": [["CedarMix8", "open"], ["Oak1", "x"], "end"]}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_with_mixed_rows_and_visible_names_stays() -> None:
    """Finding 6 twin."""
    content = {"columns": ["status", "fact"], "rows": [["ok", "open"], ["no", "x"], "end"]}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_parallel_flat_list_at_another_level_is_refused() -> None:
    """Finding 7. On 0855095 the parallel list was looked for only in the SAME object: `pytest.raises` fails (no refusal)."""
    content = {"text": "Queue open", "cols": {"columns": ["customer_id", "fact"]}, "data": {"values": ["CedarFar9", "open"]}}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_parallel_flat_list_at_another_level_with_visible_names_stays() -> None:
    """Finding 7 twin."""
    content = {"text": "Queue open", "cols": {"columns": ["status", "fact"]}, "data": {"values": ["ok", "open"]}}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_schema_technical_key_holding_a_dict_is_collected() -> None:
    """Finding 9. On 0855095 `technical_here` skipped the whole content under `type`, so 'CedarTech10' was not recorded and stayed
    in the answer text: fails at `assert "cedartech10" not in _shown(out)`."""
    content = {"text": "Call CedarTech10", "schema": {"customer_id": {"type": {"top": "CedarTech10"}}, "fact": {"type": "text"}}}
    _, out = _through_the_gates(content, {"source_id": "src_r"}, "CedarTech10")
    assert "cedartech10" not in _shown(out) and "customer_id" not in _shown(out)


def test_data_item_about_a_hidden_field_keeps_no_subject_or_id_text() -> None:
    """Finding 10 (Rule 2b). On 0855095 only `content` was collected; subject and id kept 'CedarSubj11':
    fails at `assert "cedarsubj11" not in _shown(out)`."""
    item = _plain_item().model_copy(update={
        "item_id": "ev-CedarSubj11", "subject": "Top customer_id: CedarSubj11",
        "scope": {"source_id": "src_r", "column": "customer_id"}, "content": {"text": "Most frequent value"},
    })
    [out] = _through_many([item])
    assert "cedarsubj11" not in _shown(out)
    assert out.subject == "" and out.item_id == "src_r-h1" and not out.usable and out.unusable_reason == "MSG-PRV-01"


def test_pack_item_about_a_hidden_field_keeps_its_subject() -> None:
    """Finding 10 twin: a pack item (Rule 2a) keeps its subject and id."""
    item = _plain_item().model_copy(update={
        "subject": "Queue owner", "scope": {"source_id": "src_r", "column": "customer_id"}, "content": {"text": "Queue owner"},
        "source": km.ItemSource(kind="pack", locator="src_r"),
    })
    [out] = _through_many([item])
    assert out.subject == "Queue owner" and out.item_id == item.item_id and out.usable


def test_table_form_flat_values_with_names_as_entries_is_refused() -> None:
    """K2. On 0855095 the flat rule took only lists of plain strings as names: `pytest.raises` fails (no refusal)."""
    content = {"columns": [{"name": "customer_id"}, {"name": "fact"}], "values": ["CedarEnt12", "open"]}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates(content, {"source_id": "src_r"}, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_flat_values_with_visible_names_as_entries_stays() -> None:
    """K2 twin."""
    content = {"columns": [{"name": "status"}, {"name": "fact"}], "values": ["ok", "open"]}
    item, out = _through_the_gates(content, {"source_id": "src_r"}, None)
    assert out.content == item.content and out.usable


def test_table_form_flat_values_with_names_in_the_scope_is_refused() -> None:
    """K2. On 0855095 names in the scope were never compared with a flat list: `pytest.raises` fails (no refusal)."""
    scope = {"source_id": "src_r", "c1": "customer_id", "c2": "fact"}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates({"text": "Queue open", "values": ["CedarSc13", "open"]}, scope, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_flat_values_with_visible_names_in_the_scope_stays() -> None:
    """K2 twin (`fact` is the item's grain key, `queue_name` a scope note; no hidden name)."""
    scope = {"source_id": "src_r", "c1": "fact", "c2": "queue_name"}
    item, out = _through_the_gates({"text": "Queue open", "values": ["ok", "open"]}, scope, None)
    assert out.scope == item.scope and out.content == item.content and out.usable


# ---- fix19e (Neon final read on 78e9c07): B1 Rule 2b by the content's own name entry, B2 scope name entries ----

_NEON_B1 = "CedarSubj11"


def _neon_b1_item(source_kind: str = "sql", additivity: str = f"by {_NEON_B1}") -> km.KnowledgeItem:
    """Neon's exact payload: a data item about a hidden field through its CONTENT's own name entry; the value only in subject,
    additivity and item_id."""
    return _plain_item().model_copy(update={
        "item_id": f"ev-{_NEON_B1}", "subject": f"Top: {_NEON_B1}", "additivity": additivity,
        "scope": {"source_id": "src_r"}, "content": {"name": "customer_id", "text": "Most frequent value"},
        "source": km.ItemSource(kind=source_kind, locator="src_r"),
    })


def test_data_item_about_a_hidden_field_by_its_content_name_keeps_no_subject_id_or_additivity() -> None:
    """B1. On 78e9c07 the split step stripped the name entry and marked the item, so `_gate_one` no longer saw `about` and skipped
    the Rule 2b emptying: fails at `assert "cedarsubj11" not in _shown(out)` (subject, additivity and item_id kept it)."""
    [out] = _through_many([_neon_b1_item()])
    assert "cedarsubj11" not in _shown(out)
    assert out.subject == "" and out.additivity is None and out.item_id == "src_r-h1"
    assert not out.usable and out.unusable_reason == "MSG-PRV-01" and out.content == {}


def test_pack_item_about_a_hidden_field_by_its_content_name_keeps_its_subject() -> None:
    """B1 twin: the same item from a pack (Rule 2a) stays usable and keeps subject and id."""
    item = _neon_b1_item("pack").model_copy(update={"subject": "Top queue", "item_id": "ev-1", "additivity": None})
    [out] = _through_many([item])
    assert out.subject == "Top queue" and out.item_id == "ev-1" and out.usable and out.content == {"text": "Most frequent value"}


def test_data_item_about_a_hidden_field_by_its_content_name_leaks_nowhere_after_publish(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """B1 through publish and answer: the planted value is in no stored item, classification file, log, audit row or answer.
    On 78e9c07 it fails at the last assert (the stored item keeps item_id / subject / additivity with 'CedarSubj11')."""
    from datetime import datetime as _datetime
    from datetime import timezone as _tz

    kr = _kr()
    store = ks.KnowledgeStore(_store_settings(tmp_path / "store"))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
    loader = lambda cfg, reader: _HIDDEN  # noqa: E731
    coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
    orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
    item = _neon_b1_item(additivity=f"non_additive:by {_NEON_B1}")  # a valid additivity form (the model checks it on build)
    with caplog.at_level("DEBUG"):
        pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], "fix19e-b1")
        assert pub.published
        res = _privacy_answer(orch, ("src_r",), _datetime.now(_tz.utc))
    classification = (store.gen_dir(pub.generation) / "source_classifications.json").read_text(encoding="utf-8")
    everything = " ".join([
        json.dumps(_stored_parsed(store, pub.generation)), classification, json.dumps(store.audit_events(), default=str),
        caplog.text, res.answer or "", res.historical_label or "", *res.evidence_ids, repr(res), repr(pub),
        repr(list(orch._cache)),  # noqa: SLF001
    ])
    assert _NEON_B1.casefold() not in everything.casefold()


def test_table_form_flat_values_with_name_entries_in_the_scope_is_refused() -> None:
    """B2. On 78e9c07 `_scope_names` kept the raw name-entry dicts, so the hidden name was never seen: `pytest.raises` fails."""
    scope = {"source_id": "src_r", "c1": {"name": "customer_id"}, "c2": {"name": "fact"}}
    with pytest.raises(item_gate.GateRefused) as refused:
        _through_the_gates({"text": "Queue open", "values": ["CedarSc14", "open"]}, scope, None)
    assert refused.value.message_id == "MSG-PRV-01"


def test_table_form_flat_values_with_visible_name_entries_in_the_scope_stays() -> None:
    """B2 twin: visible name entries in the scope + a flat list stay unchanged."""
    scope = {"source_id": "src_r", "c1": {"name": "fact"}, "c2": {"name": "status"}}
    item, out = _through_the_gates({"text": "Queue open", "values": ["ok", "open"]}, scope, None)
    assert out.scope == item.scope and out.content == item.content and out.usable


_GEN_SHAPES = 31
_GEN_SEEDS = range(_GEN_SHAPES * 15)  # 15 seeds per shape (fix19b had 300 seeds for 21 shapes)
_REFUSED_SHAPES = frozenset({16, 18, 19, 20, 25, 26, 28, 29})  # table forms: MSG-PRV-01 is the only right outcome


def test_generated_contents_never_keep_a_planted_hidden_value() -> None:
    """Fix18b/18c/19/19b/19c/19e generated test: seeds `_GEN_SEEDS` (plain `random.Random(seed)`), depth up to 4, 31 shapes of a hidden
    field. Fix19c (K1): the random trees hold no list of lists, so a refusal of a non-table shape is a FAILURE (it can only come
    from the planted shape); table shapes must be refused with MSG-PRV-01. Every shape must reach its check with ALL its seeds.
    New shapes: 21 finding 1, 22 finding 2, 23 finding 3, 24 finding 5, 25 finding 6, 26 finding 7, 27 finding 9, 28/29 K2; fix19e: 30 (B1, name entry in content, value only in subject/additivity/item_id)."""
    import random
    from collections import Counter

    failures = []
    reached: Counter[int] = Counter()
    for seed in _GEN_SEEDS:
        rng = random.Random(seed)
        plant = f"Zq{seed}Planted"
        root = {
            "text": f"Call {plant}",
            "extra": _rand_tree(rng, 4, lists_of_lists=False),
            "other": _rand_tree(rng, 3, lists_of_lists=False),
        }
        scope = {"source_id": "src_r"}
        node = rng.choice(_dict_nodes(root))
        shape = seed % _GEN_SHAPES
        source_kind = "sql"
        top_key = None
        item_fields: dict = {}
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
        elif shape == 13:  # a hidden-field entry inside a list (4 entries: longer than any random list, so no parallel list)
            node["entries"] = [
                {"name": "fact", "v": "open"}, {"name": "fact", "v": "x"}, {"name": "fact", "v": "y"},
                {"column": "customer_id", rng.choice(["text", "where", "meaning", "example"]): plant},
            ]
        elif shape == 14:  # value ONLY in top-level text/row/meaning, source sql -> collected, removed, unusable MSG-PRV-01
            top_key = rng.choice(["text", "row", "meaning"])
            root = {"name": "customer_id", top_key: plant}
        elif shape == 15:  # value ONLY in top-level text, source pack -> kept, only name cleaned (Rule 2a keeps only `text`)
            source_kind = "pack"
            top_key = "text"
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
        elif shape == 20:  # fix19b Rule 3: flat parallel list -> refused with MSG-PRV-01
            node["tbl"] = {"columns": ["customer_id", "fact"], "values": [plant, "open"]}
        elif shape == 21:  # finding 1: keys of a values map in an item about a hidden field (scope) are its values
            source_kind = "pack"
            scope["field"] = "customer_id"
            root["text"] = f"Most frequent: {plant}"
            root["values"] = {plant: rng.randint(1, 99)}
        elif shape == 22:  # finding 2: a pack item about a hidden field keeps only `text`
            source_kind = "pack"
            key, value = rng.choice([
                ("row", {plant: "z9"}), ("meaning", plant), ("where", plant), ("unit", [plant]),
                ("unit", {"top": plant}), ("type", plant), ("columns", [plant]),
            ])
            root = {"name": "customer_id", "text": "Queue open", key: value}
        elif shape == 23:  # finding 3: a scope sibling of the hidden column is its value
            source_kind = rng.choice(["sql", "pack"])
            scope["column"] = "customer_id"
            scope[rng.choice(["example", "value", "note"])] = plant
        elif shape == 24:  # finding 5: an entry naming the hidden field under another key
            node["filters"] = [{rng.choice(["key", "attribute", "col"]): "customer_id", "value": plant}]
        elif shape == 25:  # finding 6: rows mixed with other elements -> refused
            node["tbl"] = {"columns": ["customer_id", "fact"], "rows": [[plant, "open"], ["Oak1", "x"], "end"]}
        elif shape == 26:  # finding 7: the parallel list at another level -> refused
            node["tbl"] = {"columns": ["customer_id", "fact"]}
            root["far"] = {"values": [plant, "open"]}
        elif shape == 27:  # finding 9: a dict or list under a technical key of the top-level schema block is collected
            root["schema"] = {"customer_id": {"type": rng.choice([{"top": plant}, [plant]])}, "fact": {"type": "text"}}
        elif shape == 28:  # K2: flat values beside names as entries -> refused
            node["tbl"] = {"columns": [{"name": "customer_id"}, {"name": "fact"}], "values": [plant, "open"]}
        elif shape == 29:  # K2: names in the scope + flat values in the content -> refused
            scope["c1"], scope["c2"] = "customer_id", "fact"
            node["values"] = [plant, "open"]
        else:  # shape == 30: fix19e B1: sql item about a hidden field by its CONTENT's name entry; value only in subject/id/additivity
            root = {"name": "customer_id", "text": "Most frequent value"}
            item_fields = {"item_id": f"ev-{plant}", "additivity": f"by {plant}"}
        if shape in _REFUSED_SHAPES:
            try:
                _through_the_gates(root, scope, plant, source_kind=source_kind)
            except item_gate.GateRefused as refused:
                if refused.message_id == "MSG-PRV-01":
                    reached[shape] += 1
                else:
                    failures.append((seed, shape, "wrong message"))
            else:
                failures.append((seed, shape, "not refused"))
            continue
        try:
            _, out = _through_the_gates(root, scope, None if shape == 15 else plant, source_kind=source_kind, **item_fields)
        except item_gate.GateRefused:
            failures.append((seed, shape, "refused"))  # K1: a refusal of a non-table shape is a failure, never a pass
            continue
        reached[shape] += 1
        shown = json.dumps(out.model_dump(mode="json"), default=str).casefold()
        if shape == 15:
            kept_val = str(out.content.get(top_key or "", ""))
            if "customer_id" in shown or not out.usable or "(hidden field)" not in kept_val or plant.casefold() not in kept_val.casefold():
                failures.append((seed, shape, "pack text"))
        elif shape in (14, 30):
            if plant.casefold() in shown or "customer_id" in shown or out.usable or out.unusable_reason != "MSG-PRV-01":
                failures.append((seed, shape, "leak"))
        elif shape == 22:
            if plant.casefold() in shown or "customer_id" in shown or out.content != {"text": "Queue open"} or not out.usable:
                failures.append((seed, shape, "leak"))
        elif plant.casefold() in shown or "customer_id" in shown:
            failures.append((seed, shape, "leak"))
    assert not failures, f"seeds (seed, shape, why) that failed: {failures}"
    expected = Counter(seed % _GEN_SHAPES for seed in _GEN_SEEDS)
    assert reached == expected, f"shapes that did not reach their check with all seeds: {expected - reached}"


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
            "text": "Per day read the text carefully", "extra": _rand_tree(rng, 3, lists_of_lists=False),
            "ent": {"name": "customer_id", "unit": "day", "grain": "day", "example": plant},
            "schema": {"customer_id": {"type": "text", "sample": plant}, "fact": {"type": "text"}},
        }
        _, out = _through_the_gates(root, {"source_id": "src_r"}, None)
        shown = json.dumps(out.model_dump(mode="json"), default=str).casefold()
        if out.content.get("text") != "Per day read the text carefully" or plant.casefold() in shown or "customer_id" in shown:
            bad.append(seed)
    assert not bad, f"seeds that blocked 'day'/'text' or leaked: {bad}"


# ---- fix19f (Dr.RAG audit 33, same cause as Neon B1): allow-list emptying of every non-kept field on refused items ----

_FREE_TEXT_KINDS = frozenset({"text", "list", "map", "date", "id"})
_SKIPPED_FREE_TEXT = frozenset({("ITEM_RULES", "content"), ("SOURCE_RULES", "kind")})


def _free_text_fields() -> list[tuple[str, str]]:
    """Every free-text/data field across ITEM_RULES, SOURCE_RULES, INPUT_RULES and GRAIN_RULES (content is tested separately;
    SOURCE_RULES.kind is explicitly allow-listed as the app source kind)."""
    out: list[tuple[str, str]] = []
    for table_name in ("ITEM_RULES", "SOURCE_RULES", "INPUT_RULES", "GRAIN_RULES"):
        rules = getattr(item_gate, table_name)
        for field, rule in rules.items():
            if rule.kind in _FREE_TEXT_KINDS and (table_name, field) not in _SKIPPED_FREE_TEXT:
                out.append((table_name, field))
    return out


def _plant_in_field(
    table_name: str, field: str, plant: str, *, source_kind: str = "sql", hidden_via: str = "content"
) -> tuple[km.KnowledgeItem, str]:
    """Build a valid KnowledgeItem with a unique value planted ONLY in `(table_name, field)`."""
    scope: dict[str, str] = {"source_id": "src_r"}
    content: dict = {"text": "Most frequent value"}
    if hidden_via == "content":
        content = {"name": "customer_id", "text": "Most frequent value"}
    else:
        scope["column"] = "customer_id"

    item_updates: dict = {
        "item_id": "ev-clean",
        "kind": "definition",
        "subject": "Queue summary",
        "scope": scope,
        "effective_from": None,
        "effective_to": None,
        "grain": km.Grain(keys=["fact"], time_grain=None),
        "additivity": None,
        "source": km.ItemSource(kind=source_kind, locator="src_r"),
        "provenance": km.Provenance(item_sha256="a" * 64, inputs=[km.InputHash(name="export_ok", sha256="b" * 64)]),
        "content": content,
        "unusable_reason": None,
    }
    needle = plant
    if table_name == "ITEM_RULES":
        if field == "item_id":
            item_updates["item_id"] = f"ev-{plant}"
        elif field == "kind":
            item_updates["kind"] = f"k-{plant}"
        elif field == "subject":
            item_updates["subject"] = f"Top: {plant}"
        elif field == "scope":
            item_updates["scope"] = {**scope, "segment": plant}
        elif field == "effective_from":
            d = date(1999, 7, 13)
            item_updates["effective_from"] = d
            needle = d.isoformat()
        elif field == "effective_to":
            d = date(2099, 8, 14)
            item_updates["effective_to"] = d
            needle = d.isoformat()
        elif field == "additivity":
            item_updates["additivity"] = f"non_additive:by {plant}"
        elif field == "unusable_reason":
            item_updates["unusable_reason"] = f"note-{plant}"
        else:
            raise AssertionError(f"Unhandled ITEM_RULES field: {field}")
    elif table_name == "SOURCE_RULES":
        src_updates: dict = {}
        if field == "hidden_refs":
            src_updates[field] = [f"ref-{plant}"]
        else:
            src_updates[field] = f"top/{plant}" if field == "locator" else f"{plant}"
        item_updates["source"] = item_updates["source"].model_copy(update=src_updates)
    elif table_name == "INPUT_RULES":
        if field == "name":
            item_updates["provenance"] = km.Provenance(
                item_sha256="a" * 64, inputs=[km.InputHash(name=f"in-{plant}", sha256="b" * 64)]
            )
        else:
            raise AssertionError(f"Unhandled INPUT_RULES field: {field}")
    elif table_name == "GRAIN_RULES":
        if field == "keys":
            item_updates["grain"] = km.Grain(keys=[f"k_{plant}"], time_grain=None)
        elif field == "time_grain":
            item_updates["grain"] = km.Grain(keys=["fact"], time_grain=f"tg-{plant}")
        else:
            raise AssertionError(f"Unhandled GRAIN_RULES field: {field}")
    else:
        raise AssertionError(f"Unhandled rule table: {table_name}")

    return _plain_item().model_copy(update=item_updates), needle


@pytest.mark.parametrize("hidden_via", ["content", "scope"])
def test_refused_item_allow_list_leaks_no_free_text_field_after_publish(tmp_path: Path, hidden_via: str) -> None:
    """Fix19f (Dr.RAG audit 33): generated loop over EVERY free-text field of ITEM_RULES, SOURCE_RULES, INPUT_RULES and
    GRAIN_RULES (fixed seeds). On 1ea61b2 every non-B1 field (ITEM_RULES.scope/kind/effective_from/effective_to, SOURCE_RULES.*,
    INPUT_RULES.name, GRAIN_RULES.*) stays in items.jsonl and fails at `assert needle.casefold() not in everything.casefold()`."""
    import random

    kr = _kr()
    fields = _free_text_fields()
    assert fields, "expected free-text fields from rule tables"
    rng = random.Random(190006)
    failures: list[tuple[str, str, str]] = []
    for idx, (table_name, field) in enumerate(fields):
        plant = f"CedarFix19f_{idx}_{rng.randint(1000, 9999)}"
        case_root = tmp_path / f"{hidden_via}_{table_name}_{field}"
        store = ks.KnowledgeStore(_store_settings(case_root / "store"))
        acl = kr.AclStore(case_root / "acl.sqlite")
        acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_r",))
        loader = lambda cfg, reader: _HIDDEN  # noqa: E731
        coord = kr.RefreshCoordinator(store, hidden_names_loader=loader)
        orch = kr.AnswerOrchestrator(store, acl, hidden_names_loader=loader)
        item, needle = _plant_in_field(table_name, field, plant, source_kind="sql", hidden_via=hidden_via)
        pub = coord.publish([coord.build_capture("src_r", [item], "wm-1", "c1", complete=True)], f"fix19f-{idx}")
        if not pub.published:
            failures.append((table_name, field, f"not published: {pub.message_id}"))
            continue
        res = _privacy_answer(orch, ("src_r",), datetime.now(timezone.utc))
        stored_files: list[str] = []
        for path in sorted(store.root.rglob("*")):
            if path.is_file():
                stored_files.append(path.read_bytes().decode("utf-8", errors="ignore"))
        everything = "\n".join([
            *stored_files,
            json.dumps(store.audit_events(), default=str),
            res.answer or "", res.historical_label or "", *res.evidence_ids, repr(res), repr(pub),
        ])
        if needle.casefold() in everything.casefold():
            failures.append((table_name, field, f"leak:{needle}"))
            continue
        [stored] = _stored_parsed(store, pub.generation)
        if (
            stored["usable"]
            or stored["unusable_reason"] != "MSG-PRV-01"
            or stored["item_id"] != "src_r-h1"
            or stored["scope"] != {"source_id": "src_r"}
            or stored["source"]["kind"] != "sql"
            or stored["version"] != item.version
            or stored["content"] != {}
        ):
            failures.append((table_name, field, f"allow-list mismatch:{stored}"))
    assert not failures, f"fix19f leaks/mismatches ({hidden_via}): {failures}"


@pytest.mark.parametrize("hidden_via", ["content", "scope"])
def test_pack_item_keeps_its_fields_across_all_free_text_rules(hidden_via: str) -> None:
    """Fix19f twin: a pack / company-definition item (Rule 2a) keeps its non-hidden fields unchanged.
    Fix19g: under `hidden_via='scope'`, fix19c Finding 3 collects scope siblings of a hidden name as values, so the planted
    ITEM_RULES.scope sibling is expected GONE in [scope] and STAYS in [content]."""
    import random

    rng = random.Random(190007)
    for idx, (table_name, field) in enumerate(_free_text_fields()):
        if table_name == "ITEM_RULES" and field == "unusable_reason":
            continue
        plant = f"PackKeep_{idx}_{rng.randint(1000, 9999)}"
        item, needle = _plant_in_field(table_name, field, plant, source_kind="pack", hidden_via=hidden_via)
        [out] = _through_many([item])
        assert out.usable, (table_name, field, out.unusable_reason)
        dumped = json.dumps(out.model_dump(mode="json"), default=str)
        if hidden_via == "scope" and table_name == "ITEM_RULES" and field == "scope":
            assert needle not in dumped, (table_name, field, dumped)
        else:
            assert needle in dumped, (table_name, field)


def test_empty_value_covers_every_gate_rule_kind() -> None:
    """Fix19f/19g: `_empty_value` produces values that BUILD and validate every stored model (KnowledgeItem and its nested
    models), uses each optional field's own default, and refuses non-empty defaults."""
    def _build(model, rules, keep):
        values = {
            field: keep[field] if field in keep else item_gate._empty_value(model, field, rule)  # noqa: SLF001
            for field, rule in rules.items()
        }
        return model.model_validate(values)

    grain = _build(km.Grain, item_gate.GRAIN_RULES, {})
    source = _build(km.ItemSource, item_gate.SOURCE_RULES, {"kind": "sql"})
    inp = _build(km.InputHash, item_gate.INPUT_RULES, {"sha256": "b" * 64})
    prov = _build(km.Provenance, item_gate.PROVENANCE_RULES, {})
    item = _build(
        km.KnowledgeItem,
        item_gate.ITEM_RULES,
        {
            "item_id": "src_r-h1", "scope": {"source_id": "src_r"}, "usable": False, "unusable_reason": "MSG-PRV-01",
            "source": source, "provenance": prov, "version": 1, "authority": "data_evidence", "owner": "system",
            "traceable": True,
        },
    )
    assert grain == km.Grain()
    assert source.kind == "sql" and source.locator == "" and source.hidden_refs == []
    assert inp.name == "" and inp.sha256 == "b" * 64
    assert prov.item_sha256 == "" and prov.inputs == []
    assert item.content_sha256 == "" and item.content == {} and not item.usable
    assert km.KnowledgeItem.model_validate(item.model_dump(mode="json")) == item
    for non_empty_default_field in ("version", "traceable", "usable"):
        with pytest.raises(item_gate.GateRefused) as refused:
            item_gate._empty_value(km.KnowledgeItem, non_empty_default_field, item_gate.ITEM_RULES[non_empty_default_field])  # noqa: SLF001
        assert refused.value.message_id == "MSG-PRV-01"
