"""TEST: a materialized topic prepared in a staging store, published as one layer and asked through the app's own engine."""
from __future__ import annotations

import dataclasses
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from autorag.engine import generated_measures as gm
from autorag.engine import package_publish, topic_answers
from autorag.engine.build_cards import make_cards
from autorag.engine.execution_map import read_readiness
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm


class Topic(trm._World):  # noqa: SLF001
    """The staging store: the app's own Build on the one table alone."""

    def __init__(self, case, copy: Path, approved) -> None:
        super().__init__(case)
        self.topic, self.facts = topic_answers.write_files(copy, self.root, approved.table_name)
        self.db, self.approved, self.hidden = self.topic, approved, ()
        self.svc = trm._service(self.topic)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.auth = tr._auth(case)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])

    def prepare(self) -> None:
        self.build()
        gm.confirm_all_clear(self.store, self.model(), by="admin")
        for proposal in gm.list_proposals(self.model()):  # the admin's remaining choices: a number may be added up
            if not proposal.decision and gm.OP_SUM in proposal.allowed:
                gm.confirm_one(self.store, self.model(), proposal.subject, gm.OP_SUM, by="admin")

    def publish(self, real: KnowledgeStore):
        with closing(sqlite3.connect(self.facts)) as db:
            ready = read_readiness(db)
        cards = json.dumps(make_cards(self.approved, ready), ensure_ascii=False).encode("utf-8")
        return package_publish.publish(self.store, real, topic_file=self.topic, facts_file=self.facts, cards=cards)


def real_store(folder: Path, service) -> KnowledgeStore:
    return KnowledgeStore(dataclasses.replace(StoreSettings.from_config(service), store_folder=str(folder / "published")))


def engine(world: Topic, real: KnowledgeStore):
    """The app's engine on the published layer: the connector reads the topic file of the active generation."""
    file = real.gen_dir(real.active_generation()) / topic_answers.FILE_NAME
    before = world.store, world.db
    world.store, world.db = real, file
    try:
        return world.engine(world.auth)
    finally:
        world.store, world.db = before


def ask(answering, plan: dict) -> list:
    """The rows of one plan as (labels, value); a refusal is raised with its message."""
    result = answering.calculate({"filters": [], "split": [], "top": 0, "year": 0, "month": 0, **plan}, "ann")
    if result.answer.message_id is not None:
        raise LookupError(f"{result.answer.message_id}: {result.answer.message}")
    return list(result.rows)
