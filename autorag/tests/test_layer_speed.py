"""Order layfast: the layer written at publish is the one the admin's next page reads, and it is never used after the
generation, a saved decision, a setting or a hidden name changed."""
from __future__ import annotations

import gc
import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.app_main import AdminKnowledge
from autorag.engine import answer_model as am
from autorag.engine import build_run
from autorag.engine import app_update
from autorag.engine.app_update import AppUpdateService
from autorag.engine import formula_ast as fa
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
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


# ---- one saved decision does each piece of work once -------------------------------------------------------------------

def test_one_saved_decision_reads_the_items_file_three_times(published, monkeypatch):
    """By the save before it publishes, by the publish under its lock, and by the layer calculation of the new generation."""
    store, served, _svc, _hidden = published
    build = _model(store, served)
    one = next(p for p in gm.list_proposals(build) if not p.decision and gm.OP_SUM in p.allowed)
    reads = []
    made = ks.Reader.read_items

    def counted(self):
        reads.append(self.gen_id)
        return made(self)

    monkeypatch.setattr(ks.Reader, "read_items", counted)
    gm.confirm_one(store, build, one.subject, gm.OP_SUM, by="admin", config_service=served)
    assert len(reads) == 3, reads


def test_the_formula_files_are_read_once_for_all_formulas_of_a_model(published, monkeypatch):
    store, served, _svc, _hidden = published
    for proposal in gm.list_proposals(_model(store, served)):  # only a figure the admin said yes to has a formula to check
        if not proposal.decision and gm.OP_SUM in proposal.allowed:
            gm.confirm_one(store, _model(store, served), proposal.subject, gm.OP_SUM, by="admin", config_service=served)
    generation = store.active_generation()
    reads = []
    made = fa.shared_proof_config

    def counted(path):
        reads.append(path)
        return made(path)

    def model():
        return kl.compute(store, generation, IDENT, config_service=served, pack={},
                          hidden=kb.read_hidden_names(store, generation), confirm_groups=False)

    formulas = sum(spec.state == gm.READY for spec in model().generated)
    monkeypatch.setattr(fa, "shared_proof_config", counted)
    model()
    assert formulas > 1 and len(reads) <= 3, (formulas, len(reads))


def test_the_collector_rests_during_a_save_and_a_page_and_works_again_after(published, monkeypatch):
    """The cycle collector runs again and again over the many new objects of one layer and frees none of them."""
    store, served, _svc, _hidden = published
    build = _model(store, served)
    one = next(p for p in gm.list_proposals(build) if not p.decision and gm.OP_SUM in p.allowed)
    seen = []
    made, reading = kl.compute, kl.read

    monkeypatch.setattr(kl, "compute", lambda *a, **k: seen.append(gc.isenabled()) or made(*a, **k))
    monkeypatch.setattr(kl, "read", lambda *a, **k: seen.append(gc.isenabled()) or reading(*a, **k))
    assert gc.isenabled()
    gm.confirm_one(store, build, one.subject, gm.OP_SUM, by="admin", config_service=served)
    _model(store, served)
    assert seen and not any(seen), seen
    assert gc.isenabled()


def test_the_collector_works_again_after_a_refused_save(published, monkeypatch):
    store = published[0]

    def refused(*args, **kwargs):
        raise StoreRefusedError("MSG-SEC-13")

    monkeypatch.setattr(kb, "republish", refused)
    with pytest.raises(StoreRefusedError):
        kb.save_confirmations(store, [gm.decision("a.b", gm.OP_SUM, by="admin")])
    assert gc.isenabled()


# ---- the layer read once is kept, and one click publishes once ---------------------------------------------------------

def _decoded(monkeypatch):
    calls = []
    made = kl.decode

    def counted(value):
        if isinstance(value, dict) and value.get("c") == "ModelBuild":
            calls.append(1)
        return made(value)

    monkeypatch.setattr(kl, "decode", counted)
    return calls


def test_the_layer_in_use_is_read_from_its_file_once(published, monkeypatch):
    store, served, _svc, _hidden = published
    first = _model(store, served)
    calls = _decoded(monkeypatch)
    again = _model(store, served)
    assert not calls and kl.encode(again) == kl.encode(first)


def test_the_kept_layer_is_left_for_a_new_generation_setting_and_hidden_name(published, monkeypatch):
    store, served, svc, _hidden = published
    build = _model(store, served)
    one = next(p for p in gm.list_proposals(build) if not p.decision and gm.OP_SUM in p.allowed)
    gm.confirm_one(store, build, one.subject, gm.OP_SUM, by="admin", config_service=served)  # a saved decision
    calls = _decoded(monkeypatch)
    assert {p.subject: p.decision for p in gm.list_proposals(_model(store, served))}[one.subject] == gm.OP_SUM and calls
    computed = _computed(monkeypatch)
    rows = int(svc.load().get("auto_build.min_value_check_rows"))
    svc.save({"auto_build": {"min_value_check_rows": rows + 1}})
    _model(store, served)
    assert len(computed) == 1
    svc.save({"auto_build": {"min_value_check_rows": rows}})
    assert not any(p.column == "amount" for p in gm.list_proposals(_model(store, served, hidden=("amount",))))
    assert len(computed) == 2


def test_a_damaged_layer_file_is_not_answered_from_the_kept_one(published, monkeypatch):
    store, served, _svc, _hidden = published
    _model(store, served)
    (store.gen_dir(store.active_generation()) / kl.FILE).write_text("{}", encoding="utf-8")
    computed = _computed(monkeypatch)
    _model(store, served)
    assert computed


def test_figures_and_links_of_one_click_are_published_together(published, monkeypatch):
    store, served, _svc, _hidden = published
    build = _model(store, served)
    one = next(p for p in gm.list_proposals(build) if not p.decision and gm.OP_SUM in p.allowed)
    record = gm.decision(one.subject, gm.OP_SUM, by="admin", table=one.table, column=one.column, column_type=one.column_type)
    saves = []
    made = kb.save_confirmations
    monkeypatch.setattr(kb, "save_confirmations", lambda s, records: saves.append(len(records)) or made(s, records))
    assert am.accept_recommended(store, lambda: _model(store, served), by="admin", also=[record]) == 0  # no link here
    assert saves == [1]
    assert {p.subject: p.decision for p in gm.list_proposals(_model(store, served))}[one.subject] == gm.OP_SUM


# ---- the draft: a Yes or a choice waits for "Publish changes", a closing does not --------------------------------------

def _page_entry(admin, subject):
    return next(e for _t, entries in admin.columns("admin")["tables"] for e in entries if e["proposal"].subject == subject)


def _a_column(store, served):
    return next(p for p in gm.list_proposals(_model(store, served)) if not p.decision and gm.OP_SUM in p.allowed
                and p.kind not in (gm.P_PERSONAL, gm.P_NAMES, gm.P_FEW_VALUES)).subject


def _answers_hold(store, served, subject):
    return {p.subject: p.decision for p in gm.list_proposals(_model(store, served))}[subject]


def _say(admin, subject, choice):
    return admin.choose(subject, choice, by="admin", name="", words=(), time_column="")


def test_a_yes_waits_until_publish_and_the_page_shows_it(published):
    store, served, _svc, _hidden = published
    admin, subject = AdminKnowledge(store, IDENT, served), _a_column(store, served)
    generation = store.active_generation()
    with admin.drafting():
        assert _say(admin, subject, gm.OP_SUM) == "saved"
    assert store.active_generation() == generation and admin.waiting() == 1
    entry = _page_entry(admin, subject)
    assert entry["choice"] == gm.OP_SUM and entry.get("waiting")
    assert subject not in [c for c, *_rest in admin.recommendation()["columns"]]
    assert _answers_hold(store, served, subject) == ""  # the answers do not use it yet
    assert admin.publish_changes() == "saved"
    assert admin.waiting() == 0 and store.active_generation() == generation + 1
    assert _answers_hold(store, served, subject) == gm.OP_SUM and not _page_entry(admin, subject).get("waiting")


def test_without_the_draft_mode_a_choice_is_used_at_once(published):
    store, served, _svc, _hidden = published
    admin, subject = AdminKnowledge(store, IDENT, served), _a_column(store, served)
    assert _say(admin, subject, gm.OP_SUM) == "saved"
    assert admin.waiting() == 0 and _answers_hold(store, served, subject) == gm.OP_SUM


def test_hiding_is_used_at_once_and_ends_the_waiting_yes(published):
    store, served, _svc, _hidden = published
    admin, subject = AdminKnowledge(store, IDENT, served), _a_column(store, served)
    with admin.drafting():
        _say(admin, subject, gm.OP_SUM)
        assert _say(admin, subject, gm.HIDDEN) == "saved"
    assert admin.waiting() == 0
    admin.publish_changes()
    assert _answers_hold(store, served, subject) == gm.HIDDEN


def test_a_published_draft_gives_the_same_layer_as_the_same_choices_at_once(tmp_path):
    seen = {}
    for way in ("at once", "drafted"):
        folder = tmp_path / way.replace(" ", "_")
        folder.mkdir()
        store, served, _svc, _hidden = published.__wrapped__(folder)
        admin, subject = AdminKnowledge(store, IDENT, served), _a_column(store, served)
        if way == "drafted":
            with admin.drafting():
                _say(admin, subject, gm.OP_SUM)
            assert admin.publish_changes() == "saved"
        else:
            _say(admin, subject, gm.OP_SUM)
        generation = store.active_generation()
        with store.reader_for(generation) as reader:
            items = [i.model_dump(mode="json") for i in reader.read_items()]
        layer = json.loads((store.gen_dir(generation) / kl.FILE).read_text(encoding="utf-8"))["sources"][IDENT]["build"]
        seen[way] = {"files": {"items.json": items, "layer.json": {IDENT: kl.encode(kl.decode(layer))}}}
    found = [line for line in _differences(seen["at once"], seen["drafted"]) if "decided_at" not in line]
    assert not found, found[:10]


def test_a_waiting_link_is_shown_as_confirmed_and_not_offered_again(published):
    store, served, _svc, _hidden = published
    admin = AdminKnowledge(store, IDENT, served)
    state = am.LinkState("rel-1", "a", "b_id", "b", "id", am.L_WAITING, am.W_DECLARED, 1.0, True, True)
    kb.add_draft(store, [am.Confirmation(am.Q_LINK, "rel-1", am.ACCEPT, by="admin")])
    shown = admin._with_draft(replace(_model(store, served), link_states=(state,))).link_states[0]  # noqa: SLF001
    assert shown.state == am.L_CONFIRMED and not am.recommended_links((shown,))


def test_one_page_view_calculates_the_model_once(published, monkeypatch):
    store, served, _svc, _hidden = published
    admin = AdminKnowledge(store, IDENT, served)
    calls = []
    made = gm.current_build
    monkeypatch.setattr(gm, "current_build", lambda *a, **k: calls.append(1) or made(*a, **k))
    with admin.one_view():
        for _ in range(3):
            admin.columns("admin")
            admin.links()
            admin.recommendation()
            admin.completeness()
    assert len(calls) == 1, calls
    admin.columns("admin")
    assert len(calls) == 2  # outside the view nothing is kept


def test_one_page_view_reads_the_items_file_once_for_the_page(published, monkeypatch):
    store, served, _svc, _hidden = published
    admin = AdminKnowledge(store, IDENT, served)
    _model(store, served)
    reads = []
    made = ks.Reader.read_items
    monkeypatch.setattr(ks.Reader, "read_items", lambda self: reads.append(1) or made(self))
    with admin.one_view():
        admin.review("admin")
        for _ in range(3):
            admin.columns("admin")
            admin.links()
            admin.recommendation()
            admin.completeness_asked()
    assert len(reads) == 1, len(reads)


# ---- nothing that waits may undo a newer closing, get lost silently or stay unpublished unnoticed --------------------

def _draft_a_yes(store, served):
    admin, subject = AdminKnowledge(store, IDENT, served), _a_column(store, served)
    with admin.drafting():
        assert _say(admin, subject, gm.OP_SUM) == "saved"
    return admin, subject


def test_an_interrupted_cleanup_never_lets_an_older_yes_undo_a_hide(published, monkeypatch):
    """The reviewer's case (layfast-2 finding 1): removing the waiting record fails while the hide is saved."""
    store, served, _svc, _hidden = published
    admin, subject = _draft_a_yes(store, served)

    def interrupted(*_args):
        raise OSError("cleanup interrupted")

    with monkeypatch.context() as patched:
        patched.setattr(kb, "drop_draft", interrupted)
        try:
            _say(admin, subject, gm.HIDDEN)
        except OSError:
            pass
    assert _answers_hold(store, served, subject) == gm.HIDDEN
    admin.publish_changes()
    assert _answers_hold(store, served, subject) == gm.HIDDEN, "older draft undid newer hide"


def test_a_yes_paused_while_the_column_is_hidden_is_not_queued(published, monkeypatch):
    """The reviewer's case (layfast-3 finding 1): checked before the hide, added to the draft after it."""
    store, served, _svc, _hidden = published
    admin, subject = AdminKnowledge(store, IDENT, served), _a_column(store, served)
    original = kb.add_draft

    def delayed_approval(store_arg, records):
        assert _say(admin, subject, gm.HIDDEN) == "saved"
        assert _answers_hold(store, served, subject) == gm.HIDDEN
        return original(store_arg, records)

    with admin.drafting(), monkeypatch.context() as patched:
        patched.setattr(kb, "add_draft", delayed_approval)
        assert _say(admin, subject, gm.OP_SUM) == "UI-DRAFT-REPLACED"
    assert admin.waiting() == 0
    admin.publish_changes()
    assert _answers_hold(store, served, subject) == gm.HIDDEN, "stale approval undid newer hide"


def test_a_waiting_yes_older_than_a_saved_closing_is_not_published_and_the_admin_is_told(published, monkeypatch):
    """The process stopped between the closing's publish and the removal of the waiting record."""
    store, served, _svc, _hidden = published
    admin, subject = _draft_a_yes(store, served)

    with monkeypatch.context() as patched:
        patched.setattr(kb, "supersede_draft", lambda *_args: None)
        assert _say(admin, subject, gm.HIDDEN) == "saved"
    assert admin.waiting() == 1
    assert admin.publish_changes() == "saved"
    assert admin.waiting() == 0 and admin.replaced()
    assert _answers_hold(store, served, subject) == gm.HIDDEN


@pytest.mark.parametrize("failure", [StoreRefusedError("MSG-SEC-13"), KeyboardInterrupt()])
def test_a_closing_that_is_not_saved_leaves_the_waiting_yes_and_says_so(published, monkeypatch, failure):
    """The reviewer's case (layfast-3 finding 2): refused, or the process stops, before the generation is written."""
    store, served, _svc, _hidden = published
    admin, subject = _draft_a_yes(store, served)
    generation = store.active_generation()

    def failing(*_args, **_kwargs):
        raise failure

    with monkeypatch.context() as patched:
        patched.setattr(kb, "republish", failing)
        try:
            assert _say(admin, subject, gm.HIDDEN) == "MSG-SEC-13"
        except KeyboardInterrupt:
            pass
    assert store.active_generation() == generation and admin.waiting() == 1
    assert isinstance(failure, KeyboardInterrupt) or admin.kept()
    assert admin.publish_changes() == "saved" and _answers_hold(store, served, subject) == gm.OP_SUM


def test_a_repeated_no_is_a_newer_closing_too(published):
    store, served, _svc, _hidden = published
    admin = AdminKnowledge(store, IDENT, served)
    assert admin.set_completeness(False, by="admin") == "saved"
    with kb.validating(store):  # a Yes checked now ...
        assert admin.set_completeness(False, by="admin") == "saved"  # ... and the same No said again
        assert kb.add_draft(store, [am.Confirmation(am.Q_COMPLETENESS, "source", "complete_all", by="admin")])
    assert admin.waiting() == 0


def test_a_hide_saved_between_the_check_and_the_publish_of_the_draft_is_not_undone(published, monkeypatch):
    store, served, _svc, _hidden = published
    admin, subject = _draft_a_yes(store, served)
    original = kb._revisions

    def then_hidden(*args):
        out = original(*args)
        monkeypatch.setattr(kb, "_revisions", original)
        assert _say(admin, subject, gm.HIDDEN) == "saved"
        return out

    monkeypatch.setattr(kb, "_revisions", then_hidden)
    admin.publish_changes()
    assert _answers_hold(store, served, subject) == gm.HIDDEN


def test_the_draft_is_written_through_to_the_disk(published, monkeypatch):
    synced = []
    made = os.fsync
    monkeypatch.setattr(os, "fsync", lambda handle: synced.append(handle) or made(handle))
    store = published[0]
    kb.add_draft(store, [am.Confirmation(am.Q_LINK, "rel-1", am.ACCEPT, by="admin")])
    assert synced


def test_a_damaged_draft_is_kept_announced_and_stops_publishing_until_the_admin_chooses(published):
    store, served, _svc, _hidden = published
    admin, _subject = _draft_a_yes(store, served)
    (store.root / kb.DRAFT_FILE).write_text("{broken", encoding="utf-8")
    generation = store.active_generation()
    assert admin.publish_changes() == "UI-DRAFT-DAMAGED" and admin.unreadable()
    assert store.active_generation() == generation
    assert [p.read_text(encoding="utf-8") for p in store.root.glob(kb.DRAFT_DAMAGED + "*")] == ["{broken"]
    admin.discard_unreadable()
    assert not admin.unreadable() and admin.publish_changes() == "saved"
    assert any(p.read_text(encoding="utf-8") == "{broken" for p in store.root.iterdir() if p.is_file() and "set-aside" in p.name)


def test_a_refused_publish_is_remembered_and_stops_the_build(published, monkeypatch):
    store, served, _svc, _hidden = published
    admin, _subject = _draft_a_yes(store, served)

    def refused(*_args, **_kwargs):
        raise StoreRefusedError("MSG-SEC-13")

    with monkeypatch.context() as patched:
        patched.setattr(kb, "republish", refused)
        with pytest.raises(build_run.RunError):
            app_main.publish_waiting_first(admin)
        assert admin.waiting() == 1 and admin.refused()
        said = []
        patched.setattr(app_update._LOG, "error", lambda text, *args: said.append(text % args))  # noqa: SLF001
        AppUpdateService._publish_waiting(SimpleNamespace(before_run=admin.publish_changes))  # noqa: SLF001
    assert said == ["draft_not_published id=MSG-SEC-13"], said
    assert admin.publish_changes() == "saved" and not admin.refused()


# ---- the same result as before -----------------------------------------------------------------------------------------

# Every field that may differ between two publishes of the same prepared data, one by one: the file, then the exact
# field. "[]" stands for the position in a list, "<source>" for a source's id. Nothing else is left out.
MAY_DIFFER = {
    "layer_envelope//version": "a digest of the program that wrote the layer file",
    "layer_envelope/layer/key": "a digest over that program and over the digests of the files of this publish",
    "manifest.json/files/items.json": "the file's digest: it holds the decision times (compared field by field above)",
    "manifest.json/files/layer.json": "the file's digest: program digests and decision times (the model is compared)",
    "manifest.json/files/binding_proof.json": "the file's digest: it holds the proof time (compared field by field)",
    "manifest.json/files/member_values.json": "the file's digest: it holds the random file name (the values are compared)",
    "manifest.json/files/source_classifications.json": "the file's digest: it holds the random key of this publish",
    "manifest.json/files/source_snapshots.json": "the file's digest: it holds the time the source was read",
    "manifest.json/gen_id": "the number of the publish: one publish less per click",
    "items.json[]/version": "the number of the publish that wrote the items: one click publishes once where it did twice",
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
    print("FIELDS THAT DIFFER", *sorted({_named(line.split(":")[0]) for line in found}), sep="\n")
    print(f"compared: {len(before['files'])} files, {len(before['page']['tables'])} tables on the page")
    assert not found, (len(found), sorted({_named(line.split(":")[0]) for line in found}), found[:20])
