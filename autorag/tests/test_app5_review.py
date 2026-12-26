"""WO-APP5 points 2, 3, 4 and the end-to-end test (point 6). Untested when written (builder runs no tests).

RED FIRST (what failed before this step):
  * point 2 / e2e: the build published no per-source classification, so the G5 gate refused every data question after Build;
    there was no admin review and no confirming call.
  * point 3: `save_confirmations` read the active generation and published without checking it again, so a build or another
    confirmation in between was overwritten (a stale republish succeeded).
  * point 4: a question that names no data source reached the coordinator with an empty source list and got the access refusal.

Real SQLite file, real build (scan -> joins -> import -> G5 structure publish -> review), real AuthStore rights, real G5
AnswerOrchestrator, real engine. Every expected number comes from handwritten SQL on the same file.
"""

from __future__ import annotations

import dataclasses
import re
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import answer_engine as ae
from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
from autorag.engine import config as cfg_mod
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import source_review as sr
from autorag.engine.audit import AuditStore
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app3_rights as tr

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

SRC = "app5_src"
_QUESTION = "What is total amount?"
_PACK: dict[str, Any] = {  # no validation rule: the build cannot prove the binding, so it becomes the review's proposal
    "pack": {"id": "app5_review", "version": "1"},
    "standard_fields": {"amount": {"type": "amount", "unit": "count", "additivity": "additive"}},
    "kpis": [{"id": "TOTAL_AMOUNT", "name": "total amount", "unit": "count", "formula": "SUM(amount)"}],
    "answerable_metrics": ["TOTAL_AMOUNT"],
}


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE sale (id INTEGER PRIMARY KEY, zone TEXT, amount INTEGER)")
        conn.executemany("INSERT INTO sale VALUES (?, ?, ?)",
                         [(i, ("West", "East", "North")[i % 3], (i * 7) % 50 + 1) for i in range(1, 31)])
    return path


def _service(db: Path) -> cfg_mod.ConfigService:
    base = cfg_mod.ConfigService()
    data = base.load().to_dict()
    data["sources"]["sql_connections"] = [{"id": SRC, "dialect": "sqlite", "server": "local", "database": str(db)}]
    built = base._validate_and_build(data)  # noqa: SLF001 - the settings an admin would save

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

    return _Svc()


class _World:
    def __init__(self, case: unittest.TestCase) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = _db(self.root / "shop.sqlite")
        self.svc = _service(self.db)
        self.cfg = self.svc.load()
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.source = kb.KnowledgeSource(SRC, self.connect)
        self.case = case

    def connect(self, allowed: Any) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(allowed), config_service=self.svc)

    def build(self) -> kb.BuildResult:
        return kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, audit_store=self.audit,
                                  pack=_PACK)

    def engine(self, auth: Any) -> ae.AnswerEngine:
        generation = self.store.active_generation()
        hidden = kb.read_hidden_names(self.store, generation)
        snapshot = kb.read_structure(self.store, generation, SRC)
        egress = EgressGuard.from_config(self.cfg, config_service=self.svc, audit_db_path=self.root / "egress.sqlite",
                                         last_block_path=self.root / "block.json")
        connector = ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(kb.allowed_tables(snapshot, hidden)),
                                                    config_service=self.svc, audit_store=self.audit, egress_guard=egress)
        self.case.addCleanup(connector.close)
        gate = af.make_gate(self.svc, AuthPolicySource(auth))
        entrypoint = kref.AnswerOrchestrator(self.store, AuthAcl(auth, gate), config_service=self.svc)
        return af.build_engine(config_service=self.svc, pack=_PACK, source_id=SRC, store=self.store, connector=connector, egress=egress,
                               audit=self.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)  # type: ignore[arg-type]

    def total(self) -> Decimal:
        with sqlite3.connect(self.db) as conn:
            return Decimal(str(conn.execute("SELECT SUM(amount) FROM sale").fetchone()[0]))


def _number(case: unittest.TestCase, answer: ae.Answer) -> Decimal:
    case.assertIsNone(answer.message_id, answer)
    found = re.search(r":\s*(-?\d[\d,]*(?:\.\d+)?)", answer.text)
    case.assertIsNotNone(found, answer.text)
    return Decimal(found.group(1).replace(",", ""))


class BuildWritesTheClassification(unittest.TestCase):
    """Point 2: the build publishes the G5 per-source classification and ONE review per source."""

    def test_build_publishes_classification_structure_and_one_review(self) -> None:
        world = _World(self)
        result = world.build()
        generation = world.store.active_generation()
        self.assertEqual(result.generation, generation)
        rows = sr.column_rows(world.store, generation, SRC)
        self.assertTrue(rows)  # the per-column result the G5 gate reads (no loosened gate: the coordinator wrote it)
        self.assertIsNotNone(kb.read_structure(world.store, generation, SRC))
        reviews = sr.read_reviews(world.store, generation)
        self.assertEqual(set(reviews), {SRC})  # ONE review per source
        self.assertEqual(reviews[SRC]["bindings"], {"amount": "sale.amount"})  # the proposed answer for the unproven binding
        self.assertTrue(reviews[SRC]["fingerprint"])

    def test_only_number_or_date_columns_are_proposed(self) -> None:
        world = _World(self)
        world.build()
        snapshot = kb.read_structure(world.store, world.store.active_generation(), SRC)
        rows = {sr.path_of(t, c): {"tag": kref.TAG_UNCHECKED, "why": "too_few_values"} for t in snapshot.tables for c in t.columns}
        proposed = sr.proposed_columns(rows, snapshot, world.svc)
        self.assertTrue(any(k.endswith(f"sale{kref.COLUMN_PATH_SEPARATOR}amount") for k in proposed), proposed)
        self.assertFalse(any(k.endswith(f"{kref.COLUMN_PATH_SEPARATOR}zone") for k in proposed))  # text is never proposed
        self.assertTrue(all(v == kref.TAG_PUBLIC for v in proposed.values()))

    def test_accepted_tag_never_replaces_a_proven_tag(self) -> None:
        world = _World(self)
        world.build()
        generation = world.store.active_generation()
        snapshot = kb.read_structure(world.store, generation, SRC)
        proven = kref.read_column_tags(world.store, generation, SRC)
        forced = {path: kref.TAG_PUBLIC for path in proven}
        for (schema, table, column), tag in sr.classes(world.store, generation, SRC, snapshot, forced).items():
            path = f"{schema}.{table}{kref.COLUMN_PATH_SEPARATOR}{column}"
            if proven.get(path) not in (None, kref.TAG_UNCHECKED):
                self.assertEqual(tag, proven[path])

    def test_confirm_without_a_review_is_refused(self) -> None:
        world = _World(self)
        world.build()
        with self.assertRaises(sr.ReviewMissing):
            sr.confirm(world.store, "other_source")
        with self.assertRaises(sr.ReviewMissing):
            sr.confirm(world.store, SRC, expected_fingerprint="not-what-the-admin-saw")


class EndToEnd(unittest.TestCase):
    """Point 6: build on a small SQLite source -> refused before the confirmation -> the right number after it -> refused for a user
    without rights. Confirming needs no new build and survives a rebuild."""

    def test_refused_before_confirmation_answered_after_and_refused_without_rights(self) -> None:
        world = _World(self)
        auth = tr._auth(self)  # noqa: SLF001 - ann (analyst), bob (viewer)
        auth.grant_resource("analyst", [SRC])
        world.build()
        before = world.engine(auth).answer(_QUESTION, "ann")
        self.assertEqual(before.message_id, sr.MSG_UNCONFIRMED, before)  # never a made-up number while unconfirmed
        self.assertNotIn(str(world.total()), before.text)
        built = world.store.active_generation()
        review = sr.read_reviews(world.store, built)[SRC]
        sr.confirm(world.store, SRC, expected_fingerprint=review["fingerprint"])  # THE admin call; no new build
        self.assertGreater(world.store.active_generation(), built)
        engine = world.engine(auth)
        self.assertEqual(_number(self, engine.answer(_QUESTION, "ann")), world.total())
        denied = engine.answer(_QUESTION, "bob")
        self.assertEqual(denied.message_id, "MSG-SEM-31", denied)  # T7: forbidden reads like a figure that does not exist
        self.assertNotIn(str(world.total()), f"{denied.text} {denied.message}")

    def test_confirmation_survives_a_rebuild(self) -> None:
        world = _World(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [SRC])
        world.build()
        sr.confirm(world.store, SRC)
        world.build()  # a rebuild publishes a fresh review; the admin item is carried
        with world.store.reader_for(world.store.active_generation()) as reader:
            accepted = sr.accepted(reader.read_items(), SRC)
        self.assertEqual(accepted.get("bindings"), {"amount": "sale.amount"})
        self.assertEqual(_number(self, world.engine(auth).answer(_QUESTION, "ann")), world.total())


class GenerationChangedMeanwhile(unittest.TestCase):
    """Point 3 (seam 7): a republish of a generation that is no longer active is refused with MSG-SEC-13; nothing is lost."""

    def test_stale_confirmation_is_refused_and_the_newer_generation_kept(self) -> None:
        world = _World(self)
        world.build()
        read = world.store.active_generation()
        sr.confirm(world.store, SRC)  # another change becomes active after the admin's read
        newer = world.store.active_generation()
        with world.store.reader_for(newer) as reader:
            kept = sorted(i.item_id for i in reader.read_items())
        choice = am.Confirmation(am.Q_BINDING, "amount", table="sale", column="amount", additivity="additive")
        with self.assertRaises(StoreRefusedError) as caught:
            kb.republish(world.store, read, add_items=[kb.confirmation_item(choice)])
        self.assertEqual(caught.exception.message_id, "MSG-SEC-13")
        self.assertEqual(world.store.active_generation(), newer)
        with world.store.reader_for(newer) as reader:
            self.assertEqual(sorted(i.item_id for i in reader.read_items()), kept)  # nothing lost
        saved = kb.save_confirmations(world.store, [choice])  # read again and repeat: accepted
        with world.store.reader_for(saved.gen_id) as reader:
            items = reader.read_items()
        self.assertIn(choice, kb.confirmations_from_items(items))
        self.assertTrue(sr.accepted(items, SRC))  # the earlier confirmation is still there


class NoSourceNamed(unittest.TestCase):
    """Point 4 (seam 2): a question that names no data source gets the honest "no saved fact" answer, not the access refusal."""

    def test_question_without_a_source_is_not_an_access_refusal(self) -> None:
        world = _World(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [SRC])
        world.build()
        sr.confirm(world.store, SRC)
        out = world.engine(auth).answer("What is the colour of the moon?", "ann")
        self.assertNotEqual(out.message_id, kref._MSG_ACL_DENIED, out)  # noqa: SLF001
        self.assertNotEqual(out.message_id, "MSG-ACC-01", out)
        self.assertIn(out.message_id, (ae.MSG_NOTHING_FOUND, ae.MSG_UNKNOWN_WORD, "PLAN-SAY-NOT-FOUND"), out)


if __name__ == "__main__":
    unittest.main()
