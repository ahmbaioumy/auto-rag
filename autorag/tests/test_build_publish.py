"""PROOF (order 23) on the 24 month tables: the app's Build, the admin's answers through the journal, Publish, the 40
questions through the engine the app builds for the chat. The model is scripted; nothing is written by hand."""
from __future__ import annotations

import datetime as dt
import os
import shutil
import time
import unittest
from dataclasses import replace as dataclasses_replace
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer
from autorag.engine import layer_publish
from autorag.engine.audit import AuditStore
from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import decide, verify
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_prompts import Instructions, settings
from autorag.engine.build_read import Work
from autorag.engine.build_runner import Stats, build_chain
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import CopyBuilder, copy_from_connector
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import materialize
from autorag.engine.model_adapter import CancelToken
from autorag.engine.rights import AuthPolicySource
from autorag.engine.source_registry import SourceRegistry
from autorag.engine.sql_package_adapter import copy_columns, copy_template, package_snapshot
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


def build(sources, *, svc, config, data):
    """Connect and Build as build_layer does, with the complete copy the questions are computed from.
    To be replaced by the app's own Build once the pages branch (which wires the copy) is joined."""
    registry = SourceRegistry(data / "build_ids.sqlite")
    with pytest.MonkeyPatch.context() as patched:  # build_layer has no way yet to hand on what the admin opened
        patched.setattr(build_layer, "package_snapshot", opening)
        looked = [(source, build_layer.source_packages(source, svc=svc, config=config, registry=registry))
                  for source in sources]
    packages = [p for _source, mine in looked for p in mine]
    copy = data / "build_copy.sqlite"

    def setting(key):
        return svc.engine_setting("copy_writer", key)

    closed = set()
    with CopyBuilder(copy, batch_size=int(setting("batch_size")), largest_copy_bytes=int(setting("largest_copy_bytes")),
                     max_sqlite_columns=int(setting("max_sqlite_columns"))) as builder:
        for source, mine in looked:
            reader = source.connect([p.payload.table.name for p in mine])
            assert mine and reader.test_connection().ok
            for package in mine:
                columns = copy_columns(package, unsupported_types=frozenset(setting("unsupported_types")))
                closed |= {c.id for c in columns if c.private or c.reason}
                template = copy_template(package, columns, data_time_id=package.resource_id).model_copy(
                    update={"table_id": package.resource_id})
                copy_from_connector(builder, connector=reader, schema="main", table=package.payload.table.name,
                                    table_id=package.resource_id, columns=columns, timeout_sec=60.0,
                                    change_retries=int(setting("change_retries")), copy_table_template=template,
                                    name=package.resource_id)
            getattr(reader, "close", lambda: None)()
        builder.finish()
    facts = CopyFacts(copy, frozenset(closed))
    work = Work(run_id="layer-test", journal=BuildJournal(data / "build_journal.sqlite"),
                model=build_layer.AppBuildModel(Scripted(), CancelToken()), instructions=Instructions(),
                settings=settings(), tokenizer=lambda text: range(len(text) // 3), stats=Stats(), stopped=lambda: False)
    return SimpleNamespace(outcome=build_chain(work, tuple(packages), facts), packages=tuple(packages), copy=copy,
                           facts=facts, source_ids=tuple(sorted(s.source_id for s in sources)))


def answered(journal_file):
    """The admin's answers as the journal holds them."""
    journal = BuildJournal(journal_file)
    with journal._connect() as db:  # noqa: SLF001
        rows = db.execute("SELECT answer_id,question_id,proposal_hash,actor_id,verbatim,choice_id,answered_at FROM answers "
                          "WHERE suspended=0 ORDER BY rowid").fetchall()
    return {question: Answer(id=answer_id, question_id=question, proposal_hash=proposal, actor_id=actor,
                             time=dt.datetime.fromisoformat(at), choice_id=choice, verbatim=words,
                             confirmed_patch_hash=sha256_hex(words), decision_ids=())
            for answer_id, question, proposal, actor, words, choice, at in rows}


def publish(made, answers, *, svc, data, store, egress):
    approved = decide(made.outcome, answers, made.packages, made.facts, actor="admin", at=dt.datetime.now(dt.timezone.utc))
    verify(approved, made.packages)
    ready = data / "build_ready.sqlite"
    shutil.copyfile(made.copy, ready)
    materialize(ready, approved, service=svc)
    report = reconcile(ready, approved, service=svc)
    assert report.ok, report.failures[:5]
    return approved, layer_publish.publish_layer(
        approved, ready, statements=made.outcome.statements, source_ids=made.source_ids, svc=svc,
        data_root=data, store=store, egress=egress, actor="admin")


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
    data.mkdir()
    made = build(sources, svc=svc, config=config, data=data)

    columns = {c.resource.id: (p.resource_id, c.resource.name) for p in made.packages for c in p.payload.columns}
    admin = scripted.ScriptedAdmin(SimpleNamespace(column_name=columns))
    journal = BuildJournal(data / "build_journal.sqlite")
    for question in made.outcome.questions:
        choice = admin.answer(question)
        journal.submit_answer(question.id, question.proposal_hash, "admin", choice, choice)
    answers = answered(data / "build_journal.sqlite")

    store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    approved, (source, shown) = publish(made, answers, svc=svc, data=data, store=store, egress=egress)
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
    if os.environ.get("CORE_DEBUG"):
        print("DBG-C", {p.payload.table.name: [(c.resource.name, c.privacy, c.comment) for c in p.payload.columns if c.privacy != "public"] for p in made.packages if p.payload.table.name.endswith("2024_05")})
        model = engine._catalogue_for(store.active_generation())  # noqa: SLF001
        print("DBG", approved.table_name, names, [c.name for c in group.columns], source.source_id)
        print("DBG", [(e.id, e.role) for e in model.model.entries if e.kind != "link"], model.hidden_names, model.topic is not None)
    yield {"engine": Renamed(engine, approved.table_name, names), "made": made, "store": store, "source": source,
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
