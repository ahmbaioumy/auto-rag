"""PROOF (order 23) on the 24 month tables: the app's Build, the admin's answers through the journal, Publish, the 40
questions through the engine the app builds for the chat. The model is scripted; nothing is written by hand."""
from __future__ import annotations

import os
import unittest
from dataclasses import replace as dataclasses_replace
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer as layer
from autorag.engine.audit import AuditStore
from autorag.engine.build_decide import decide
from autorag.engine.build_journal import BuildJournal
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.model_adapter import CancelToken
from autorag.engine.rights import AuthPolicySource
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
    sources = [layer._reading(name, lambda path=path: path, svc, None, egress)  # noqa: SLF001 - a file as a source
               for name, path in databases.items()]
    made = layer.build_layer(sources, svc=svc, config=config, data_root=data, adapter=Scripted(), token=CancelToken())

    columns = {c.resource.id: (p.resource_id, c.resource.name) for p in made.packages for c in p.payload.columns}
    admin = scripted.ScriptedAdmin(SimpleNamespace(column_name=columns))
    journal = BuildJournal(data / "build_journal.sqlite")
    for question in made.outcome.questions:
        choice = admin.answer(question)
        journal.submit_answer(question.id, question.proposal_hash, "admin", choice, choice)
    answers = layer.saved_answers(data / "build_journal.sqlite")

    store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    source = layer.publish_layer(made, answers, svc=svc, config=config, data_root=data, store=store, egress=egress,
                                 actor="admin")
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    gate = af.make_gate(svc, AuthPolicySource(auth))
    engine, _entry, _admin = app_main.build_source_components(
        source, store=store, config=config, config_service=svc, pack={}, egress=egress,
        audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)

    approved = decide(made.outcome, answers, made.packages, made.facts, actor="admin",
                      at=next(iter(answers.values())).time)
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
        try:
            got, refusal = published._answer(built["engine"], name), ""  # noqa: SLF001 - the same questions
        except LookupError as exc:
            got, refusal = None, str(exc)
        if record["expect"] == "calculate":
            good = not refusal and sqlserver_check.same(got, record["answer"])
        else:
            good = bool(refusal)
        lines.append(f"{name}  {record['expect']}  {'ok' if good else 'NOT'}  {refusal[:160] or str(got)[:80]}")
        if not good:
            wrong.append(f"{name}: {refusal or got} wanted {record['answer']}")
    print("\n".join(lines))
    print(built["names"])
    assert not wrong, (len(wrong), wrong)
    assert len(lines) == 40
