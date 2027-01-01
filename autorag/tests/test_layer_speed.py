"""Order layfast: the layer written at publish is the one the admin's next page reads, and it is never used after the
generation, a saved decision, a setting or a hidden name changed."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import layer_publish
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings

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
