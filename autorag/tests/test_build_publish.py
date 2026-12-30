"""PROOF (order 23) on the 24 month tables: the app's Build, the admin's answers through the journal, Publish, the 40
questions through the engine the app builds for the chat. The model is scripted; nothing is written by hand."""
from __future__ import annotations

import os
import json
import shutil
import sqlite3
from pathlib import Path
import time
import unittest
from contextlib import closing
from dataclasses import replace as dataclasses_replace
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer
from autorag.engine import build_run
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import finished_layer
from autorag.engine import layer_publish
from autorag.engine.audit import AuditStore
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_prompts import Instructions, settings
from autorag.engine.build_read import Work
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.build_runner import ModelFailure, Stats, build_chain
from autorag.engine.metadata_contract import MetadataDecision, MetadataRowDecision
from autorag.engine.metadata_exchange import ExchangeLimits, read_file
from autorag.engine.metadata_inventory import build_inventory
from autorag.engine.metadata_review import MetadataReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.model_adapter import CancelToken
from autorag.engine.rights import AuthPolicySource
from autorag.engine.sql_package_adapter import package_snapshot
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_topic_publish as published
from autorag.tests import topic_calls as tc
from autorag.tests.test_build_layer import Scripted
from scripts.coredata import expected, sqlserver_check
from scripts.coredata import step2_scripted as scripted

SIZE = int(os.environ.get("CORE_MAP_SIZE", "100"))
setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class Renamed:
    """The questions are written with the names of the hand-made map; the app's map has its own."""

    def __init__(self, engine, table: str, names: dict[str, str]) -> None:
        self.engine, self.table, self.names = engine, table, names

    def _new(self, text: str) -> str:
        if text == "calls":
            return self.table
        if not text.startswith("calls."):
            return text
        return f"{self.table}.{self.names.get(text[6:], text[6:])}"

    def calculate(self, plan: dict, who: str):
        plan = {**plan, "column": self._new(plan["column"]), "split": [self._new(s) for s in plan["split"]],
                "filters": [{**f, "column": self._new(f["column"])} for f in plan["filters"]]}
        return self.engine.calculate(plan, who)


OPENED = ("call_id", "caller_id")  # record numbers the privacy check closes; here the admin opens them knowingly


def opening(snapshot, **given):
    return package_snapshot(snapshot, opened_columns=frozenset(
        (t.schema_name, t.name, c.name) for t in snapshot.tables for c in t.columns if c.name in OPENED), **given)


def build(sources, *, svc, data):
    """The app's own Build (connect, complete copy, read, connect, ask) with the scripted model."""
    data.mkdir(exist_ok=True)
    adapter = Scripted()
    with pytest.MonkeyPatch.context() as patched:  # the app has no page yet on which a new Build's columns are opened
        patched.setattr(build_layer, "package_snapshot", opening)
        made = build_layer.build_layer(sources, svc=svc, config=svc.load(), data_root=data, adapter=adapter,
                                       token=CancelToken())
    packages = build_run.load_packages(data, svc)
    facts = CopyFacts(build_run.file_of(data, svc, "copy_file"), build_run.private_columns(packages))
    return SimpleNamespace(outcome=made.outcome, calls=adapter.seen, packages=packages, facts=facts)


def carried(data):
    """A copy of the run directory: the second Build knows the first one's answers and leaves what is published alone."""
    return Path(shutil.copytree(data, data.parent / "again_with_answers"))


def work_of(journal_file, adapter, stopped=lambda: False):
    return Work(run_id="layer-test", journal=BuildJournal(journal_file),
                model=build_layer.AppBuildModel(adapter, CancelToken()), instructions=Instructions(), settings=settings(),
                tokenizer=lambda text: range(len(text) // 3), stats=Stats(), stopped=stopped)


def answer_on_the_pages(service, made):
    """A decisive admin, through the same calls the question pages make."""
    columns = {c.resource.id: (p.resource_id, c.resource.name) for p in made.packages for c in p.payload.columns}
    admin = scripted.ScriptedAdmin(SimpleNamespace(column_name=columns))
    for question in made.outcome.questions:
        if service._load()[2][question.id] == "not_needed":  # noqa: SLF001 - the pages never show it
            continue
        choice = admin.answer(question)
        entries = service._entries(question)  # noqa: SLF001 - a list the admin ticks
        if entries:
            kept = [e["key"] for e in entries] if choice == "yes" else []
            result = service.confirm_list("admin", question.id, question.proposal_hash, kept)
        else:
            result, _shown = service.answer("admin", question.id, question.proposal_hash, choice, {}, False)
            if result == "confirm":
                result, _shown = service.answer("admin", question.id, question.proposal_hash, choice, {}, True)
        assert result == "saved", (question.kind, question.wording, choice, result)


def confirm_figures(store, ident, shown):
    """The admin's own yes to the figures, on the page the app already has; publishing gives none."""
    def model():
        hidden = kb.read_hidden_names(store, store.active_generation())
        return gm.current_build(store, ident, config_service=shown, pack={}, hidden_names=hidden)

    assert not [p for p in gm.list_proposals(model()) if p.decision], "publishing must not confirm a figure"
    gm.confirm_all_clear(store, model(), by="admin")
    for proposal in gm.list_proposals(model()):
        if not proposal.decision and gm.OP_SUM in proposal.allowed:
            gm.confirm_one(store, model(), proposal.subject, gm.OP_SUM, by="admin")
    return {p.subject: p.decision for p in gm.list_proposals(model()) if p.decision}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("layer")
    data = folder / "data"
    databases = tc.sources(folder / "sources", SIZE)
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    config = svc.load()
    egress = EgressGuard.from_config(config, config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    sources = [layer_publish.reading(name, lambda path=path: path, svc, None, egress)  # noqa: SLF001 - a file as a source
               for name, path in databases.items()]
    made = build(sources, svc=svc, data=data)

    store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    service = BuildReviewService(data, svc=svc)
    served = {}

    def publisher(actor):
        served["layer"] = layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor)

    service.publisher = publisher
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    assert service.publish("admin") == "stale"  # nothing is prepared yet
    answer_on_the_pages(service, made)
    assert service.finish("admin") == "saved"
    assert service.overview()["screen"] == "ready" and not service.overview()["published"]
    assert service.publish("admin") == "saved"
    assert service.overview()["published"]
    source, shown = served["layer"]
    decisions = confirm_figures(store, source.source_id, shown)
    _outcome, _packages, approved = build_run.approve(data, svc)
    columns = {c.resource.id: (p.resource_id, c.resource.name) for p in made.packages for c in p.payload.columns}
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    gate = af.make_gate(shown, AuthPolicySource(auth))
    engine, _entry, _admin = app_main.build_source_components(
        source, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
        audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)

    group = approved.map.group
    names = {}
    wanted = {"wait_seconds": "wait_seconds", "service_class": "priority_code"}
    plain = ("call_date", "caller_id", "talk_seconds", "resolved", "survey_score", "post_call_work_seconds", "channel")
    for column in group.columns:
        behind = {columns[m.source_column_id][1] for m in group.mappings if m.canonical_column_id == column.id}
        for hand in ("wait_seconds", "service_class", *plain):
            if wanted.get(hand, hand) in behind:
                names[hand] = column.name
    for rule in approved.lookups:
        for place, column in enumerate(rule.columns):
            behind = {columns[t.value_column_ids[place]][1] for t in rule.targets}
            for hand in ("queue_name", "team_name"):
                if hand in behind:
                    names[hand] = column.name
    yield {"engine": Renamed(engine, approved.table_name, names), "made": made, "store": store, "source": source,
           "auth": auth, "databases": databases, "svc": svc, "data": data, "service": service, "decisions": decisions,
           "egress": egress,
           "names": names, "wanted": {r["id"]: r for r in expected.build_expected(calls_per_month=SIZE)}}
    case.doCleanups()


def test_the_forty_questions_after_the_admins_answers(built):
    lines, wrong = [], []
    for name, record in built["wanted"].items():
        began = time.monotonic()
        try:
            got, refusal = published._answer(built["engine"], name), ""  # noqa: SLF001 - the same questions
        except LookupError as exc:
            got, refusal = None, str(exc)
        if record["expect"] == "calculate":
            good = not refusal and sqlserver_check.same(got, record["answer"])
        else:
            good = bool(refusal)
        lines.append(f"{name}  {record['expect']}  {'ok' if good else 'NOT'}  {time.monotonic() - began:.1f} s  "
                     f"{refusal[:160] or str(got)[:80]}")
        print(lines[-1], flush=True)
        if not good:
            wrong.append(f"{name}: {refusal or got} wanted {record['answer']}")
    print(built["names"])
    assert not wrong, (len(wrong), wrong)
    assert len(lines) == 40


def test_a_right_taken_away_takes_effect_at_once(built):
    ident = built["source"].source_id
    assert published._answer(built["engine"], "calls_2024")  # noqa: SLF001
    built["auth"].revoke_resource("analyst", [ident])
    try:
        with pytest.raises(LookupError):
            published._answer(built["engine"], "calls_2024")  # noqa: SLF001
    finally:
        built["auth"].grant_resource("analyst", [ident])


def test_stop_after_every_model_call_goes_on_where_it_was(built, tmp_path):
    made, adapter, stops = built["made"], Scripted(), 0
    every = max(1, made.calls // 6)  # spread over reading, connecting and asking; each restart replays the journal
    began = time.monotonic()
    while True:
        allowed = adapter.seen + every
        work = work_of(tmp_path / "journal.sqlite", adapter, stopped=lambda: adapter.seen >= allowed)
        try:
            outcome = build_chain(work, made.packages, made.facts)
            break
        except ModelFailure as exc:
            assert str(exc) == "cancelled"
            stops += 1
            assert stops <= 2 * made.calls // every, "a stop loses what was already read"
    print(f"{made.calls} calls, {stops} stops, {time.monotonic() - began:.0f} s")
    assert stops and adapter.seen <= made.calls + stops  # at most the interrupted call is made again
    assert {(q.id, q.proposal_hash) for q in outcome.questions} == {(q.id, q.proposal_hash) for q in made.outcome.questions}


def test_a_build_over_a_new_month_leaves_the_published_layer_answering(built, tmp_path):
    before = published._answer(built["engine"], "calls_complete")  # noqa: SLF001
    changed = {name: shutil.copyfile(path, tmp_path / f"{name}.sqlite") for name, path in built["databases"].items()}
    with closing(sqlite3.connect(changed["call_lab_2025"])) as db:
        made_as = db.execute("SELECT sql FROM sqlite_master WHERE name='calls_2025_11'").fetchone()[0]
        db.execute(made_as.replace("calls_2025_11", "calls_2026_01"))
        names = [r[1] for r in db.execute("PRAGMA table_info(calls_2025_11)")]
        values = ",".join("date(call_date,'+2 months')" if n == "call_date" else "'N' || call_id" if n == "call_id"
                          else f'"{n}"' for n in names)
        db.execute(f"INSERT INTO calls_2026_01 SELECT {values} FROM calls_2025_11")
        db.execute("ALTER TABLE calls_2026_01 RENAME COLUMN wait_minutes TO queue_wait_min")
        db.commit()
    sources = [layer_publish.reading(name, lambda path=path: path, built["svc"], None, None)
               for name, path in changed.items()]
    again = build(sources, svc=built["svc"], data=built["data"].parent / "again")
    assert any("queue_wait_min" in q.wording for q in again.outcome.questions)
    assert published._answer(built["engine"], "calls_complete") == before  # noqa: SLF001 - nothing was published


def test_a_unit_changed_in_an_old_month_is_asked_again_and_the_layer_goes_on(built, tmp_path):
    before = published._answer(built["engine"], "wait_2025")  # noqa: SLF001
    changed = {name: shutil.copyfile(path, tmp_path / f"{name}.sqlite") for name, path in built["databases"].items()}
    with closing(sqlite3.connect(changed["call_lab_2025"])) as db:
        db.execute("UPDATE calls_2025_09 SET wait_minutes = wait_minutes / 60.0")
        db.commit()
    sources = [layer_publish.reading(name, lambda path=path: path, built["svc"], None, None)
               for name, path in changed.items()]
    again = build(sources, svc=built["svc"], data=carried(built["data"]))
    old = {(q.id, q.proposal_hash) for q in built["made"].outcome.questions}
    asked = [q for q in again.outcome.questions if (q.id, q.proposal_hash) not in old]
    assert asked and {q.kind for q in asked} <= {"unit", "mapping"}, [  # mapping: the clear list without it
        (q.kind, q.wording) for q in asked]
    assert any("September 2025" in q.wording for q in asked)
    assert published._answer(built["engine"], "wait_2025") == before  # noqa: SLF001 - nothing was published


def test_metadata_choice_keeps_the_old_published_answer_running(built):
    before = published._answer(built["engine"], "calls_complete")  # noqa: SLF001
    current = build_inventory(built["made"].packages)
    entry = next(item for item in current if not item.private)
    rows = read_file(("item,description,example,item_id\n" +
                      f"{entry.item.value},admin reviewed description,,{entry.item_id}\n").encode(),
                     ".csv", ExchangeLimits(100000, 100000, 10, 1000), delimiter=",", encoding="utf-8")
    review = MetadataReviewService(built["data"] / built["svc"].engine_setting(
        "metadata_exchange", "review_database_filename"),
        busy_timeout_seconds=built["svc"].engine_setting("web", "db_busy_timeout_sec"))
    review.stage_upload(rows, current, actor_id="admin-a")
    row = review.pending_rows(current)[0]
    decision = MetadataRowDecision(item_id=entry.item_id, comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin reviewed description"),))
    assert review.submit_decisions((decision,), current, actor_id="admin-b") == 1
    new_data = carried(built["data"])
    sources = [layer_publish.reading(name, lambda path=path: path, built["svc"], None, None)
               for name, path in built["databases"].items()]
    build(sources, svc=built["svc"], data=new_data)
    run_file = build_run.file_of(new_data, built["svc"], "run_file")
    saved_entries = json.loads(run_file.read_text(encoding="utf-8"))["metadata_entries"]
    assert any(item["description"]["value"] == "admin reviewed description" for item in saved_entries)
    assert published._answer(built["engine"], "calls_complete") == before  # noqa: SLF001 - Publish was not replaced


def test_publishing_again_keeps_what_the_admin_confirmed_and_one_answer_reads_one_publication(built):
    before = published._answer(built["engine"], "calls_complete")  # noqa: SLF001
    first = built["store"].active_generation()
    assert built["service"].publish("admin") == "saved"  # the same prepared figures once more
    second = built["store"].active_generation()
    assert second != first
    pinned = built["source"].connect([built["engine"].table])
    pinned.pin(first)
    old = pinned._connector()  # noqa: SLF001
    pinned.pin(second)
    assert pinned._connector() is not old  # noqa: SLF001
    record = layer_publish.published(built["store"], built["svc"], None, built["egress"])
    model = gm.current_build(built["store"], record[0].source_id, config_service=record[1], pack={},
                             hidden_names=kb.read_hidden_names(built["store"], second))
    assert {p.subject: p.decision for p in gm.list_proposals(model) if p.decision} == built["decisions"]
    assert published._answer(built["engine"], "calls_complete") == before  # noqa: SLF001


def test_the_data_page_is_fed_from_the_published_map(built):
    found = finished_layer.load(built["svc"].settings_file())
    assert found is not None and found["period"], found
    by_name = {c["name"]: c for c in found["columns"]}
    assert all(len(c["months"]) == 24 for c in found["columns"]), {n: len(c["months"]) for n, c in by_name.items()}
    said = [m for c in found["columns"] for m in c["months"] if m["there"]]
    real = {c.resource.name for p in built["made"].packages for c in p.payload.columns}
    assert said and {m["source"] for m in said} <= real
    assert any(m["by"] == "admin" for m in said) and any(m["factor"] != "1" for m in said)
    assert not set(found["private"]) & set(by_name)
