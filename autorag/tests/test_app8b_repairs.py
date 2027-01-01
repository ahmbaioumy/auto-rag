"""WO-APP8b (B1-B8): the sequences of the v7 review (run-alt-night/v7rev) as fixed tests with real parts. Untested when written
(builder runs no tests).

Real parts: the integrated test app of test_app6_integrated (real build, store, AuthStore, gate, AnswerOrchestrator, factory,
Answers, web routes, RefreshCoordinator with knowledge_build.refresh_prover). The only wrapper is a counter around the gate's
`check` (B8 rights reads); it passes every call through unchanged.

Which repair makes each test green (RED before it):
  * RevokedRightHidesStoredWaitingReply ............ B1 (the reply carries its tables; Answers.ask stores it like an answer)
  * NamedRefusalWithoutDependencies ................ B1 (no known dependencies: shown once, then no longer available)
  * PendingMeasureWithDimensionOfAnotherTable ...... B2 (mb.dependencies also counts dimensions of the saved filter)
  * LiteralEqualToADimensionId ..................... B2 (the checked tree: a string literal is no reference)
  * DependencyFunction (path limit) ................ B2 (the planner's step limit; reached = None = refused)
  * NameHiddenAfterTheStart ........................ B3 with A5 (hidden names read per answer, one pass for every refusal)
  * PermutedDataRefreshRuleBroken .................. B4 (no digest: not measured = withdrawn and waiting for the admin)
  * ProductionRefreshKeepsValidBinding ............. B4 (the build/refresh measures again before it publishes)
  * ScheduledRefreshKeepsProof ..................... B4/C2 (the start/wake refresh measures again before it publishes)
  * OneProductionCoordinator ....................... C2 (one function builds the production coordinator)
  * CaptureCarriesItsOwnData ....................... C1 (hidden values, columns and watermark fields travel in the capture)
  * LastCheckTime .................................. B5 (the answer carries measured_on "at"; "How I got this" shows it)
  * TwoOverlappingCaptures ......................... B6 (structure and proof travel inside the capture)
  * CommonLimit .................................... B7 (one limit, oldest first, record and turn go together)
  * SameRightsReads ................................ B8 rule (one rights read whether a waiting word is asked or not)
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import sqlite3
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from autorag import app_main
from autorag.engine import plan_way
from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_refresh as kref
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import refresh_scheduler as rs
from autorag.engine import source_review as sr
from autorag.engine.config import ConfigService
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app6_integrated as six
from autorag.tests.test_app6_integrated import (SRC, _AMOUNT_Q, _App, _CROSS_Q, _GROSS_Q, _REFUND_Q, _ask, _conversation, _numbers,
                                                _last_answer, _reopen, _sign_in)
from autorag.testsupport.g5_proof_sources import proof_item
from autorag.ui.server import MemoryHistory, Turn
from autorag.ui.server import _text as ui_text

_WAITING = "MSG-KNW-04"
_DENIALS = ("MSG-ACC-01", "MSG-ACL-01")


def _hide(app: _App, name: str) -> None:
    generation = app.store.active_generation()
    names = sorted({*kb.read_hidden_names(app.store, generation), name})
    kb.republish(app.store, generation, add_files={kb.HIDDEN_NAMES_FILE: six.json.dumps(names).encode("utf-8")})


def _break_rule(app: _App) -> None:
    with sqlite3.connect(app.db) as conn:
        conn.execute("UPDATE invoice SET gross = gross + 5 WHERE id % 2 = 0")


def _scan_capture(app: _App, coordinator: kref.RefreshCoordinator) -> Any:
    """One structure capture of the source, as a refresh makes it (scan -> joins -> import -> capture)."""
    catalog = app.connect([])
    try:
        snapshot = discovery.scan(catalog, data_connector_factory=app.connect, config_service=app.svc, config=app.cfg,
                                  audit_store=app.audit, write_output=False)
    finally:
        catalog.close()
    evidence = je.propose_joins(snapshot, data_connector_factory=app.connect, config_service=app.svc, config=app.cfg,
                                audit_store=app.audit)
    imported = ki.import_knowledge(config=app.cfg, config_service=app.svc, snapshot=snapshot, snapshot_label=SRC,
                                   relationships=evidence)
    return coordinator.build_structure_capture(SRC, snapshot, imported.items,
                                               str(snapshot.content_sha256 or discovery.snapshot_content_sha256(snapshot)))


def _bound(app: _App) -> set[str]:
    proof = kb.read_proof(app.store, app.store.active_generation())
    return {e.subject for e in proof.bound} if proof is not None else set()


class RevokedRightHidesStoredWaitingReply(unittest.TestCase):
    """Review row 1: obtain MSG-KNW-04 with access, revoke access, reopen the history."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()  # NOT confirmed: the measures wait for the admin
        _gate, _entry, self.answers = self.app.parts()
        self.client = self.app.web(self.answers)

    def test_the_waiting_reply_carries_its_tables(self) -> None:
        out = self.answers.ask("ann", "c", _REFUND_Q)
        self.assertEqual(out.message_id, _WAITING)
        self.assertIn(f"{SRC}/refund", out.resources)

    def test_revoked_right_hides_the_stored_waiting_reply(self) -> None:
        _sign_in(self, self.client, "ann")
        first = _ask(self, self.client, _REFUND_Q)
        self.assertIn(_WAITING, _last_answer(first))
        conversation = _conversation(first)
        self.app.auth.revoke_resource("analyst", [SRC])
        self.app.auth.grant_resource("analyst", [f"{SRC}/sale"])
        page = _reopen(self.client, conversation)
        self.assertIn(ui_text(self.app.svc, "UI-ANSWER-NO-LONGER-AVAILABLE"), page)
        self.assertNotIn(_WAITING, page)
        self.assertNotIn("total refund", _last_answer(page).split("</p>", 1)[-1].lower())  # only the (cleaned) question may stand


class NamedRefusalWithoutDependencies(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        _gate, _entry, self.answers = self.app.parts()

    def test_shown_once_then_no_longer_available(self) -> None:
        # the list of figures (a reply that names things) is tested; the plan way's own refusal names nothing
        with mock.patch.object(plan_way.PlanWay, "applies", return_value=False):
            out = self.answers.ask("ann", "c", "What is total quorble?")  # no table is known
        self.assertIsNotNone(out.message_id)
        self.assertEqual(out.resources, ())
        shown = {"text": out.message or out.message_id, "release_id": out.release_id}
        self.assertTrue(self.answers.can_release("ann", shown))
        self.assertFalse(self.answers.can_release("ann", shown))


class PendingMeasureWithDimensionOfAnotherTable(unittest.TestCase):
    """Review row 2: a waiting measure reads A's field and B's dimension in its saved filter; the user has rights on A only."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()  # amount waits; CROSS_SALES = SUM(amount) WHERE refund_zone = 'West'
        _gate, _entry, self.answers = self.app.parts()

    def test_rights_on_one_table_get_the_unknown_word_reply(self) -> None:
        out = self.answers.ask("cid", "c", _CROSS_Q)
        unknown = self.answers.ask("cid", "c", "What is quorble sales?")
        self.assertNotEqual(out.message_id, _WAITING, out)
        self.assertEqual(out.message_id, unknown.message_id)
        # The reply repeats the asked words; apart from them it is exactly the reply to a word nobody knows.
        self.assertEqual(out.message, unknown.message.replace("quorble", "cross"))
        self.assertEqual(out.text, unknown.text)


class LiteralEqualToADimensionId(unittest.TestCase):
    """Review row 7: a permitted saved filter holds a string equal to another table's dimension id."""

    def setUp(self) -> None:
        self.app = _App(self)
        pack = six.json.loads(six.json.dumps(six._PACK))  # noqa: SLF001 - a copy of the integrated pack
        pack["kpis"].append({"id": "LITERAL_SALES", "name": "literal sales", "unit": "count", "formula": "SUM(amount)",
                             "where": "sale_zone = 'refund_zone'"})
        pack["answerable_metrics"].append("LITERAL_SALES")
        self.app.pack = pack
        self.app.build()
        self.app.confirm_review()
        _gate, _entry, self.answers = self.app.parts()

    def test_the_literal_is_no_dependency(self) -> None:
        out = self.answers.ask("cid", "c", "What is literal sales?")  # cid: sale table only
        self.assertNotIn(out.message_id, _DENIALS, out)  # no rows match the text: no data, never the denial
        self.assertNotIn(f"{SRC}/refund", out.resources)


class DependencyFunction(unittest.TestCase):
    """B2 on a small model: dimensions, filters and paths from the checked tree; the planner's step limit."""

    MODEL = mg.Model(
        tables=(mg.Table("a", ("id",)), mg.Table("b", ("id",)), mg.Table("c", ("id",))),
        measures=(mg.Measure("m_a", "a", "m", "additive", column_type="integer"),),
        dimensions=(mg.Dimension("d_a", "a", "d", "text"), mg.Dimension("d_c", "c", "d", "text")),
        links=(mg.Link("a", "b_id", "b", "id", True), mg.Link("b", "c_id", "c", "id", True)),
    )

    def spec(self, where: str | None) -> mb.MetricSpec:
        return mb.MetricSpec("X", "", "SUM(m_a)", where, ("x",))

    def test_dimension_of_another_table_and_the_path_between(self) -> None:
        found = mb.dependencies(self.spec("d_c = 'v'"), self.MODEL)
        self.assertEqual(found.tables, ("a", "b", "c"))

    def test_a_literal_is_no_reference(self) -> None:
        found = mb.dependencies(self.spec("d_a = 'd_c'"), self.MODEL)
        self.assertEqual(found.tables, ("a",))

    def test_question_filter_counts(self) -> None:
        found = mb.dependencies(self.spec(None), self.MODEL, filters=(mg.Filter("d_c", "v"),))
        self.assertEqual(found.tables, ("a", "b", "c"))

    def test_limit_reached_is_unknown(self) -> None:
        self.assertIsNone(mb.dependencies(self.spec("d_c = 'v'"), self.MODEL, step_limit=1))

    def test_unchecked_formula_is_unknown(self) -> None:
        self.assertIsNone(mb.dependencies(mb.MetricSpec("X", "", "SUM(nothing)", None, ("x",)), self.MODEL))


class NameHiddenAfterTheStart(unittest.TestCase):
    """Review row 3: start the app, hide a waiting measure's name, ask through an alias."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        _gate, _entry, self.answers = self.app.parts()  # built ONCE, like the running app

    def test_new_refusals_use_the_names_hidden_now(self) -> None:
        self.assertIn("refund", self.answers.ask("ann", "c", _REFUND_Q).message.lower())  # control: shown before
        _hide(self.app, "refund")
        out = self.answers.ask("ann", "c", _REFUND_Q)
        self.assertNotIn("refund", out.message.lower(), out)
        unknown = self.answers.ask("ann", "c", "What is total refund quorble?")
        self.assertNotIn("refund", unknown.message.lower(), unknown)


class PermutedDataRefreshRuleBroken(unittest.TestCase):
    """Review row 4: gross values permuted (counts, distinct counts and extremes kept), rule broken, refresh without measuring."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        self.assertIn("gross", _bound(self.app))

    def _permute(self) -> None:
        with sqlite3.connect(self.app.db) as conn:
            values = [row[0] for row in conn.execute("SELECT gross FROM invoice ORDER BY id")]
            conn.executemany("UPDATE invoice SET gross = ? WHERE id = ?", [(v, i + 1) for i, v in enumerate(reversed(values))])

    def test_not_measured_is_withdrawn_and_waits_for_the_admin(self) -> None:
        self._permute()
        self.app.refresh()  # no prover: measuring not possible
        self.assertNotIn("gross", _bound(self.app))
        review = sr.read_reviews(self.app.store, self.app.store.active_generation())[SRC]
        self.assertIn("gross", review["bindings"])  # shown to the admin (Confirm data) as waiting
        _gate, _entry, answers = self.app.parts()
        out = answers.ask("ann", "c", _GROSS_Q)
        self.assertEqual(out.message_id, _WAITING, out)
        self.assertNotIn(self.app.total("invoice", "gross"), _numbers(out.text))

    def test_measured_again_the_broken_rule_binds_nothing(self) -> None:
        self._permute()
        self.app.refresh(prove=True)
        self.assertNotIn("gross", _bound(self.app))


class CaptureCarriesItsOwnData(unittest.TestCase):
    """C1: capture B of the same source (published never, failed, or dropped) changes nothing about the publication of A."""

    WITHHELD_A, WITHHELD_B = "Zebrasecret77", "Otterword55"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.svc = ConfigService()
        self.db = self.root / "facts.sqlite"
        with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, label TEXT, secret TEXT)")
            conn.execute("INSERT INTO facts VALUES (1, ?, ?)", (f"note about {self.WITHHELD_A}", self.WITHHELD_A))
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.hidden: list[str] = []
        self.coordinator = kref.RefreshCoordinator(self.store, config_service=self.svc,
                                                   hidden_names_loader=lambda cfg, reader: tuple(self.hidden))

    def _capture(self, columns: tuple[str, ...] = ("id", "label", "secret")) -> Any:
        conn = ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=("facts",), config_service=self.svc)
        self.addCleanup(conn.close)
        self.assertTrue(conn.test_connection().ok)
        return self.coordinator.capture_sql_keyset(
            "src_h", conn, table="facts", columns=columns, key_column="id",
            row_to_item=lambda r: proof_item(item_id=f"sql-{r['id']}", source_id="src_h", text=str(r["label"]), row=r),
            watermark_fn=lambda rows: "wm-1")

    def _second(self, fails: bool, columns: tuple[str, ...] = ("id", "label", "secret")) -> None:
        with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE facts SET label = 'plain', secret = ?", (self.WITHHELD_B,))
        second = self._capture(("id", "label", "no_such_column") if fails else columns)
        self.assertEqual(second.completeness.name, "INCOMPLETE" if fails else "COMPLETE")

    def _stored(self, generation: int) -> str:
        with self.store.reader_for(generation) as reader:
            items = reader.read_items()
        return "".join(i.model_dump_json() for i in items) + six.json.dumps(self.store.watermarks(generation))

    def _hidden_values(self, fails: bool) -> None:
        self.hidden.append("secret")
        first = self._capture()
        self._second(fails)
        published = self.coordinator.publish([first], "c1-values")
        self.assertTrue(published.published, published)
        self.assertNotIn(self.WITHHELD_A, self._stored(published.generation))

    def test_hidden_values_stay_with_their_capture(self) -> None:
        self._hidden_values(fails=False)

    def test_hidden_values_stay_when_the_second_capture_fails(self) -> None:
        self._hidden_values(fails=True)

    def _columns(self, fails: bool) -> None:
        first = self._capture()  # "secret" not hidden yet: its values are inside the items
        self._second(fails, columns=("id", "label"))
        self.hidden.append("secret")
        published = self.coordinator.publish([first], "c1-columns")
        self.assertFalse(published.published, published)
        self.assertEqual(published.message_id, "MSG-PRV-01")

    def test_captured_columns_stay_with_their_capture(self) -> None:
        self._columns(fails=False)

    def test_captured_columns_stay_when_the_second_capture_fails(self) -> None:
        self._columns(fails=True)

    def test_watermark_fields_stay_with_their_capture(self) -> None:
        item = proof_item(item_id="ev-1", source_id="src_w", text="a fact", row={"fact": "a fact"})
        first = self.coordinator.build_capture("src_w", [item], "RAWMARK-7731", None, watermark_fields=("secret",))
        self.coordinator.build_capture("src_w", [item], "RAWMARK-other", None, watermark_fields=("updated_at",))  # dropped
        self.hidden.append("secret")
        published = self.coordinator.publish([first], "c1-mark")
        self.assertTrue(published.published, published)
        self.assertNotIn("7731", six.json.dumps(self.store.watermarks(published.generation)))


class ScheduledRefreshKeepsProof(unittest.TestCase):
    """C2: the REAL start/wake entry (run_startup_or_wake -> scheduler -> coordinator) measures the proof again."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()

    def _wake(self) -> None:
        coordinator = kref.RefreshCoordinator(self.app.store, config_service=self.app.svc)
        scheduler = rs.RefreshScheduler(self.app.store, coordinator, config_service=self.app.svc)
        scheduler.register_schedule(SRC, next_due_at=datetime.now(timezone.utc) - timedelta(hours=1))
        result = rs.run_startup_or_wake(
            self.app.store.root, config_service=self.app.svc, source=self.app.source, pack=self.app.pack,
            runner_factory=lambda coord, _svc: (lambda _sid: _scan_capture(self.app, coord)))
        self.assertTrue(result.publications[SRC].published, result)

    def test_valid_binding_stays(self) -> None:
        before = self.app.store.active_generation()
        self._wake()
        self.assertGreater(self.app.store.active_generation(), before)
        self.assertIn("gross", _bound(self.app))
        _gate, _entry, answers = self.app.parts()
        self.assertIn(self.app.total("invoice", "gross"), _numbers(answers.ask("ann", "c", _GROSS_Q).text))

    def test_broken_rule_is_withdrawn(self) -> None:
        _break_rule(self.app)
        self._wake()
        self.assertNotIn("gross", _bound(self.app))


class OneProductionCoordinator(unittest.TestCase):
    def test_only_one_place_builds_it(self) -> None:
        root = Path(app_main.__file__).parent
        found = [path.name for path in (root / "app_main.py", *sorted((root / "engine").glob("*.py")))
                 for _ in range(path.read_text(encoding="utf-8").count("RefreshCoordinator("))]
        self.assertEqual(found, ["knowledge_build.py"])


class ScheduledRefreshKeepsProof(unittest.TestCase):
    """C2: the REAL start/wake entry (run_startup_or_wake -> scheduler -> coordinator) measures the proof again."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()

    def _wake(self) -> None:
        coordinator = kref.RefreshCoordinator(self.app.store, config_service=self.app.svc)
        scheduler = rs.RefreshScheduler(self.app.store, coordinator, config_service=self.app.svc)
        scheduler.register_schedule(SRC, next_due_at=datetime.now(timezone.utc) - timedelta(hours=1))
        result = rs.run_startup_or_wake(
            self.app.store.root, config_service=self.app.svc, source=self.app.source, pack=self.app.pack,
            runner_factory=lambda coord, _svc: (lambda _sid: _scan_capture(self.app, coord)))
        self.assertTrue(result.publications[SRC].published, result)

    def test_valid_binding_stays(self) -> None:
        before = self.app.store.active_generation()
        self._wake()
        self.assertGreater(self.app.store.active_generation(), before)
        self.assertIn("gross", _bound(self.app))
        _gate, _entry, answers = self.app.parts()
        self.assertIn(self.app.total("invoice", "gross"), _numbers(answers.ask("ann", "c", _GROSS_Q).text))

    def test_broken_rule_is_withdrawn(self) -> None:
        _break_rule(self.app)
        self._wake()
        self.assertNotIn("gross", _bound(self.app))


class OneProductionCoordinator(unittest.TestCase):
    def test_only_one_place_builds_it(self) -> None:
        root = Path(app_main.__file__).parent
        found = [path.name for path in (root / "app_main.py", *sorted((root / "engine").glob("*.py")))
                 for _ in range(path.read_text(encoding="utf-8").count("RefreshCoordinator("))]
        self.assertEqual(found, ["knowledge_build.py"])


class LastCheckTime(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()

    def test_the_answer_states_when_the_proof_was_measured(self) -> None:
        at = kb.read_proof(self.app.store, self.app.store.active_generation()).measured_on["at"]
        _gate, _entry, answers = self.app.parts()
        out = answers.ask("ann", "c", _GROSS_Q)
        self.assertEqual(out.checked_at, at)
        client = self.app.web(answers)
        _sign_in(self, client, "ann")
        page = _last_answer(_ask(self, client, _GROSS_Q))
        self.assertIn(at, page)  # under "How I got this"


class TwoOverlappingCaptures(unittest.TestCase):
    """Review row 6: capture A (rule holds), capture B (rule broken), publish A, then B; fixed order."""

    def test_each_publication_uses_its_own_capture(self) -> None:
        app = _App(self)
        app.build()
        app.confirm_review()
        coordinator = kref.RefreshCoordinator(app.store, config_service=app.svc,
                                              binding_prover=kb.refresh_prover(app.source, app.pack, app.store, app.svc))
        first = _scan_capture(app, coordinator)
        _break_rule(app)
        second = _scan_capture(app, coordinator)
        self.assertTrue(coordinator.publish([first], "overlap-a").published)
        self.assertIn("gross", _bound(app))  # A's proof, not B's
        self.assertTrue(coordinator.publish([second], "overlap-b").published)
        self.assertNotIn("gross", _bound(app))  # B's proof


class OlderStoredSnapshot(unittest.TestCase):
    """WO-APP10 G1: a snapshot stored before the model gained fields is still read; a changed one is still refused."""

    FIXTURE = Path(__file__).parent / "fixtures" / "g3" / "fixture_snapshot.json"
    ADDED = ("declared_type_name", "type_inferred", "type_inference_mixed", "type_inference_shares")
    OLDER_HASH = "eecd09c31665d33a8a49b80c1f5b68e6c7bf378f3fbc8adc0aef89bc0844613d"  # the file as stored before those fields

    def _older(self) -> dict:
        """Today's fixture in the form it was stored in before the type-inference fields (the old hash proves it is that file)."""
        stored = six.json.loads(self.FIXTURE.read_text(encoding="utf-8"))
        for table in stored["tables"]:
            for column in table["columns"]:
                if column["type_inferred"]:  # a text column read as dates today: stored then as declared, without a range
                    column.update(type_name=column["declared_type_name"], min_value=None, max_value=None)
                for name in self.ADDED:
                    del column[name]
        for table in stored["tables"]:  # table judgement (4634f2ac) records these per table; the older file had neither
            table.pop("table_facts", None)
            table.pop("table_judgment", None)
            for column in table["columns"]:
                for name in ("unclear", "share_of_one", "running", "cleared", "looks", "date_form", "cumulative", "person", "few_only"):
                    column.pop(name, None)
        stored["queries_used"] = 128  # the scan of today asks two queries more
        stored["content_sha256"] = self.OLDER_HASH
        body = {k: v for k, v in stored.items() if k not in ("content_sha256", "hash_source")}
        raw = six.json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(hashlib.sha256(raw).hexdigest(), self.OLDER_HASH)  # control: really the older file
        return stored

    def test_the_file_as_stored_is_what_the_hash_covers(self) -> None:
        read = discovery.read_snapshot(six.json.dumps(self._older()).encode("utf-8"))
        self.assertEqual(read.content_sha256, discovery.snapshot_content_sha256(read))
        self.assertEqual(discovery.read_snapshot(read).content_sha256, read.content_sha256)  # reading it again works

    def test_a_changed_file_is_still_refused(self) -> None:
        for change in ({"sensitive": True}, {"name": "other"}, {"type_inferred": True}):
            stored = self._older()
            stored["tables"][0]["columns"][0].update(change)
            with self.assertRaises(discovery.SnapshotHashMismatchError, msg=change):
                discovery.read_snapshot(stored)


class CommonLimit(unittest.TestCase):
    def _turn(self, answers: app_main.Answers, history: MemoryHistory, conversation: str) -> str:
        out = answers.ask("ann", conversation, "q")
        history.append("ann", conversation, Turn("q", {"text": out.message_id, "release_id": out.release_id}))
        return out.release_id

    def test_records_dropped_first_take_their_turns(self) -> None:
        answers = app_main.Answers(None, "MSG-REP-CLI-need-source", None, max_records=2)
        history = MemoryHistory(10, on_drop=answers.forget)
        answers.on_drop(history.drop_release)
        conversation = history.create("ann")
        first = self._turn(answers, history, conversation)
        for _ in range(2):
            self._turn(answers, history, conversation)
        turns = history.owned("ann", conversation).turns
        self.assertEqual(len(turns), 2)
        self.assertNotIn(first, {t.answer["release_id"] for t in turns})
        self.assertFalse(answers.can_release("ann", {"text": "MSG-REP-CLI-need-source", "release_id": first}))

    def test_turns_dropped_first_take_their_records(self) -> None:
        answers = app_main.Answers(None, "MSG-REP-CLI-need-source", None, max_records=10)
        history = MemoryHistory(1, on_drop=answers.forget)
        answers.on_drop(history.drop_release)
        conversation = history.create("ann")
        first = self._turn(answers, history, conversation)
        second = self._turn(answers, history, history.create("ann"))
        self.assertIsNone(history.owned("ann", conversation))  # its only turn went, so did the conversation
        self.assertFalse(answers.can_release("ann", {"text": "MSG-REP-CLI-need-source", "release_id": first}))
        self.assertTrue(answers.can_release("ann", {"text": "MSG-REP-CLI-need-source", "release_id": second}))

    def test_the_stored_chats_have_the_limit_the_admin_set(self) -> None:
        """Stored chats outlive the release registry (a dropped record is restored from the chat row), so their limit is the
        setting of the chat history, not the registry's."""
        app = _App(self)
        client = app.web(app_main.Answers(None, "MSG-REP-CLI-need-source", None, max_records=3))
        self.assertEqual(client.app.state.history._max(), app.svc.engine_setting("chat_history", "max_turns"))  # noqa: SLF001


class SameRightsReads(unittest.TestCase):
    """Review P2: a waiting word the user may not be told about and an unknown word cost the same number of rights reads."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.gate, _entry, self.answers = self.app.parts()
        self.calls = 0
        check = self.gate.check

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return check(*args, **kwargs)

        self.gate.check = counted  # type: ignore[method-assign]

    def _reads(self, question: str) -> int:
        self.calls = 0
        self.asked = getattr(self, "asked", 0) + 1
        # a conversation of its own: after a refusal the next sentence is also checked as its continuation
        self.answers.ask("cid", f"c{self.asked}", question)
        return self.calls

    def test_waiting_word_and_unknown_word(self) -> None:
        # a waiting word without the right costs what a word found nowhere costs
        unknown = self._reads("What is total quorble?")
        self.assertEqual(self._reads(_REFUND_Q), unknown)
        self.assertNotEqual(self.answers.ask("cid", "c", _REFUND_Q).message_id, _WAITING)
        self.assertEqual(self.answers.ask("cid", "c", _AMOUNT_Q).message_id, _WAITING)  # control: cid's own table


if __name__ == "__main__":
    unittest.main()
