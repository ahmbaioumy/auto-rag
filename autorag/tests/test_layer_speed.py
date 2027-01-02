"""Order layfast: the layer written at publish is the one the admin's next page reads, and it is never used after the
generation, a saved decision, a setting or a hidden name changed."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import layer_publish
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings

IDENT = "layer-speed"


@pytest.fixture()
def published(tmp_path):
    """A layer served the way the app serves one: its settings name the file of the generation in use."""
    path = tmp_path / "sales.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, order_day DATE, amount REAL, quantity INTEGER)")
        db.executemany("INSERT INTO orders VALUES(?,?,?,?)",
                       [(n, f"2024-0{1 + n % 9}-1{n % 9}", n * 1.5, n % 7) for n in range(1, 61)])
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=tmp_path / "egress.sqlite",
                                     last_block_path=tmp_path / "block.json")
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(tmp_path / "store")))
    building = layer_publish.LayerSettings(svc, IDENT, lambda: path)
    layer = replace(layer_publish.reading(IDENT, lambda: path, svc, None, egress), judged_at_source=True)
    kb.build_knowledge(layer, store=store, config_service=building, config=building.load(), audit_store=None, pack={})
    served = layer_publish.LayerSettings(svc, IDENT,
                                         lambda: store.gen_dir(store.active_generation()) / "topic.sqlite")
    hidden: list[str] = []
    kl.attach(store, IDENT, served, {}, hidden=lambda: tuple(hidden))
    kb.republish(store, store.active_generation())
    return store, served, svc, hidden


def _computed(monkeypatch):
    calls = []
    made = kl.compute

    def counted(*args, **kwargs):
        calls.append(1)
        return made(*args, **kwargs)

    monkeypatch.setattr(kl, "compute", counted)
    return calls


def _model(store, served, hidden=()):
    return gm.current_build(store, IDENT, config_service=served, pack={},
                            hidden_names=(*hidden, *kb.read_hidden_names(store, store.active_generation())))


def test_the_layer_written_at_publish_is_read_and_equals_a_fresh_calculation(published, monkeypatch):
    store, served, _svc, _hidden = published
    calls = _computed(monkeypatch)
    read = _model(store, served)
    assert not calls, "the page calculated the layer again although publish had just written it"
    generation = store.active_generation()
    fresh = kl.compute(store, generation, IDENT, config_service=served, pack={},
                       hidden=kb.read_hidden_names(store, generation), confirm_groups=kl.confirm_groups_setting(served))
    assert gm.list_proposals(fresh)
    assert kl.encode(read) == kl.encode(fresh)


def test_a_saved_decision_is_seen_at_once(published, monkeypatch):
    store, served, _svc, _hidden = published
    build = _model(store, served)
    one = next(p for p in gm.list_proposals(build) if not p.decision and gm.OP_SUM in p.allowed)
    generation = store.active_generation()
    gm.confirm_one(store, build, one.subject, gm.OP_SUM, by="admin", config_service=served)
    assert store.active_generation() != generation  # a new generation
    calls = _computed(monkeypatch)
    after = {p.subject: p.decision for p in gm.list_proposals(_model(store, served))}
    assert after[one.subject] == gm.OP_SUM and not calls


def test_a_changed_setting_is_seen_at_once(published, monkeypatch):
    store, served, svc, _hidden = published
    _model(store, served)
    rows = int(svc.load().get("auto_build.min_value_check_rows"))
    svc.save({"auto_build": {"min_value_check_rows": rows + 1}})
    calls = _computed(monkeypatch)
    _model(store, served)
    assert calls


def test_a_new_hidden_name_is_seen_at_once(published, monkeypatch):
    store, served, _svc, _hidden = published
    assert any(p.column == "amount" for p in gm.list_proposals(_model(store, served)))
    calls = _computed(monkeypatch)
    after = _model(store, served, hidden=("amount",))
    assert calls and not any(p.column == "amount" for p in gm.list_proposals(after))


# ---- the items file is parsed once for each content ---------------------------------------------------------------------

def _read(store):
    return ks.Reader(store, store.active_generation()).read_items()


def _file(store):
    return store.gen_dir(store.active_generation()) / ks.ITEMS_FILE_NAME


def _validated(monkeypatch):
    calls = []
    made = km.KnowledgeItem.model_validate.__func__

    def counted(cls, *args, **kwargs):
        calls.append(1)
        return made(cls, *args, **kwargs)

    monkeypatch.setattr(km.KnowledgeItem, "model_validate", classmethod(counted))
    return calls


def test_the_same_items_file_is_checked_once(published, monkeypatch):
    store = published[0]
    first = _read(store)
    calls = _validated(monkeypatch)
    assert _read(store) == first and first and not calls


def test_a_caller_cannot_change_the_kept_items(published):
    store = published[0]
    wanted = [item.model_dump() for item in _read(store)]
    for _ in range(2):  # the first reading fills the kept copy, the second comes from it
        found = _read(store)
        assert [item.model_dump() for item in found] == wanted
        for item in found:
            item.content.clear()
            item.scope["added"] = "x"
        found.clear()


def test_a_changed_items_file_of_the_same_size_and_time_is_noticed(published):
    store = published[0]
    path = _file(store)
    before, times = path.read_bytes(), path.stat()
    wanted = _read(store)[0].item_id
    changed = wanted[:-1] + ("0" if wanted[-1] != "0" else "1")
    path.write_bytes(before.replace(json.dumps(wanted).encode(), json.dumps(changed).encode()))
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert path.stat().st_size == times.st_size
    assert _read(store)[0].item_id == changed


@pytest.mark.parametrize("damage", [lambda raw: raw[:-5], lambda raw: b'[{"item_id": 1}]', lambda raw: b"\xff" + raw])
def test_a_damaged_items_file_is_refused_after_a_good_reading(published, damage):
    store = published[0]
    _read(store)
    _file(store).write_bytes(damage(_file(store).read_bytes()))
    for _ in range(2):  # a refused file is never kept
        with pytest.raises(StoreRefusedError):
            _read(store)


def test_a_removed_items_file_is_refused_after_a_good_reading(published):
    store = published[0]
    _read(store)
    _file(store).unlink()
    with pytest.raises(StoreRefusedError):
        _read(store)


def test_only_one_items_file_is_kept(published, monkeypatch):
    store = published[0]
    newest = store.active_generation()
    older = newest - 1
    ks.Reader(store, older).read_items()
    _read(store)
    calls = _validated(monkeypatch)
    ks.Reader(store, older).read_items()
    assert calls, "the older file was still held beside the newest one"


# ---- the same result as before -----------------------------------------------------------------------------------------

# Every field that may differ between two publishes of the same prepared data, one by one: the file, then the exact
# field. "[]" stands for the position in a list, "<source>" for a source's id. Nothing else is left out.
MAY_DIFFER = {
    "items.json[]/content/at": "when the admin gave a decision",
    "items.json[]/content_sha256": "only of an admin decision: a hash taken over that time",
    "items.json[]/provenance/item_sha256": "only of an admin decision: the same hash",
    "layer.json/<source>/entries[]/version": "a digest of the program that made the entry",
    "layer.json/<source>/layer[]/version": "a digest of the program that made the entry",
    "layer.json/<source>/proposals[]/decided_at": "when the admin gave a decision",
    "/page/tables[][][]/proposal/decided_at": "the same time, as the admin's page holds it",
    "binding_proof.json/measured_on/at": "when the proof was measured",
    "source_snapshots.json/<source>": "when that source was read",
    "source_classifications.json/<source>/hidden_values/salt": "a random key made at every publish",
    "member_values.json/ref": "the random name of the values file; the values in it are compared (member_values)",
}
_ONLY_OF_A_DECISION = ("items.json[]/content_sha256", "items.json[]/provenance/item_sha256")


def _named(place):
    """"/files/items.json[3]/content/at" -> "items.json[]/content/at"; the one source's id in layer.json -> "<source>"."""
    named = re.sub(r"\[\d+\]", "[]", place).removeprefix("/files/")
    return re.sub(r"^(layer|source_snapshots|source_classifications)\.json/[^/]+", r"\1.json/<source>", named)


def _differences(before, after, place="", item=None):
    if isinstance(before, dict) and isinstance(after, dict):
        if "kind" in before and "content" in before:
            item = before
        for name in sorted({*before, *after}):
            if name not in before or name not in after:
                yield f"{place}/{name}: only {'before' if name in before else 'after'}"
            else:
                yield from _differences(before[name], after[name], f"{place}/{name}", item)
    elif isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for number, (one, other) in enumerate(zip(before, after)):
            yield from _differences(one, other, f"{place}[{number}]", item)
    elif before != after:
        named = _named(place)
        stamped = item is not None and item["kind"] == "admin_confirmation" and "at" in item["content"]
        if named not in MAY_DIFFER or (named in _ONLY_OF_A_DECISION and not stamped):
            yield f"{place}: {str(before)[:80]} -> {str(after)[:80]}"


def test_the_comparison_leaves_out_only_the_named_fields():
    def dump(at, version, name, kind="admin_confirmation"):
        return {"files": {"items.json": [{"kind": kind, "content": {"at": at, "name": name}, "content_sha256": at}],
                          "layer.json": {"layer-1": {"entries": [{"version": version, "name": name}]}},
                          "topic.sqlite": {"t": {"rows": [{"at": at}]}}}}

    same_but_named = dump("1", "p1", "a"), dump("1", "p2", "a")
    assert not list(_differences(*same_but_named))
    assert len(list(_differences(dump("1", "p1", "a"), dump("1", "p1", "b")))) == 2  # a name, in both places
    assert len(list(_differences(dump("1", "p1", "a"), dump("2", "p1", "a")))) == 1  # the same word in another place
    assert len(list(_differences(dump("1", "p1", "a", "grain"), dump("2", "p1", "a", "grain")))) == 2


@pytest.mark.skipif(not os.environ.get("LAYFAST_BEFORE"), reason="needs the two dumps of the workflow layfast")
def test_the_published_layer_is_the_same_as_before():
    """Written by scripts/layer/layfast_same.py from the same prepared data, once by each tree."""
    before, after = (json.loads(open(os.environ[name], encoding="utf-8").read())
                     for name in ("LAYFAST_BEFORE", "LAYFAST_AFTER"))
    assert before["files"]["items.json"] and before["page"]["tables"] and before["files"]["layer.json"]
    found = list(_differences(before, after))
    print(f"compared: {len(before['files'])} files, {len(before['page']['tables'])} tables on the page")
    assert not found, (len(found), sorted({_named(line.split(":")[0]) for line in found}), found[:20])
