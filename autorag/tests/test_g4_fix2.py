"""G4 fix 2: the measure list belongs to the pack (audit 32), period words are known words, and deep-read items 23-30.

Expected values are written out; none is taken from the product. The non-CX pack below is a test fixture, not the kit.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

import pytest
import yaml

from autorag.engine import answer_engine as ae
from autorag.engine import answer_factory as af
from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import knowledge_model as km
from autorag.engine import language as lang
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard
from autorag.tests import test_g4_engine as te
from autorag.tests import test_g4_kpis as tk
from autorag.tests import test_g4_language as tl

_ROOT = Path(__file__).resolve().parents[2]
_PACK = _ROOT / "AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml"
_EIGHT = ("AHT", "UTILISATION", "CES", "QA_SCORE", "IVR_CONTAINMENT", "ABSENTEEISM", "ADHERENCE", "RPC_RATE")  # written out
_GUARD: Any = None
_CX: dict = {}


def setUpModule() -> None:
    global _GUARD, _CX
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()
    _CX = yaml.safe_load(_PACK.read_text(encoding="utf-8"))


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


def _tickets(**more: Any) -> dict:
    """A small pack that has nothing to do with contact centres: its own measures and its own list."""
    kpi = lambda metric_id, name, formula: {  # noqa: E731
        "id": metric_id, "name": name, "unit": "ratio" if "/" in formula else "count", "active_variant": "v",
        "formula_variants": {"v": {"formula": formula}}}
    pack = {"pack": {"id": "support_tickets", "version": "3"}, "answerable_metrics": ["CLOSE_RATE"],
            "kpis": [kpi("CLOSE_RATE", "Ticket close rate", "closed / opened"), kpi("OPENED_TOTAL", "Opened tickets", "SUM(opened)")],
            "glossary": [], "parameters": {}}
    pack.update(more)
    return pack


class _Setting(ConfigService):
    """The real settings service with only the metric setting changed (the factory also reads the privacy policy from it)."""

    def __init__(self, override: list[str]) -> None:
        super().__init__()
        self.override = override

    def load(self):
        doc = super().load().to_dict()
        doc["answer"]["metric_ids"] = self.override
        return self._validate_and_build(doc)

    @staticmethod
    def engine_setting(section: str, key: str) -> object:
        return ConfigService().engine_setting(section, key)


class ResolveTests(unittest.TestCase):
    def test_the_core_default_is_an_empty_list(self) -> None:
        self.assertEqual(ConfigService().load().get("answer.metric_ids"), [])

    def test_the_cx_pack_gives_exactly_the_eight(self) -> None:
        out = mb.resolve_metric_ids(_CX)  # untouched settings
        self.assertEqual((out.ids, out.notices), (_EIGHT, ()))
        self.assertEqual(mb.resolve_metric_ids(_CX, []).ids, _EIGHT)
        self.assertEqual(tuple(s.metric_id for s in mb.load_metrics(_CX, out.ids)), _EIGHT)

    def test_a_non_cx_pack_gives_its_own_list(self) -> None:
        self.assertEqual(mb.resolve_metric_ids(_tickets()).ids, ("CLOSE_RATE",))  # the second KPI stays unanswered

    def test_the_override_wins_and_keeps_its_order(self) -> None:
        out = mb.resolve_metric_ids(_CX, ("CES", "AHT"))
        self.assertEqual((out.ids, out.notices), (("CES", "AHT"), ()))
        self.assertEqual(mb.resolve_metric_ids(_tickets(), ("OPENED_TOTAL",)).ids, ("OPENED_TOTAL",))

    def test_a_pack_without_a_list_answers_no_number(self) -> None:
        pack = _tickets()
        del pack["answerable_metrics"]
        out = mb.resolve_metric_ids(pack)
        self.assertEqual(out.ids, ())  # never all the KPIs of the pack
        self.assertEqual(len(out.notices), 1)
        self.assertIn("support_tickets", out.notices[0])
        self.assertEqual(mb.resolve_metric_ids({**pack, "answerable_metrics": []}).ids, ())  # an empty list is no list
        self.assertEqual(mb.load_metrics(pack, out.ids), ())

    def test_an_id_the_pack_does_not_have_is_named_and_does_not_crash(self) -> None:
        out = mb.resolve_metric_ids(_CX, ("AHT", "GHOST_ID"))
        self.assertEqual(out.ids, ("AHT",))
        self.assertEqual(len(out.notices), 1)
        self.assertIn("GHOST_ID", out.notices[0])
        self.assertIn("answer.metric_ids", out.notices[0])
        listed = mb.resolve_metric_ids(_tickets(answerable_metrics=["CLOSE_RATE", "NOPE"]))  # a typo in the pack's own list
        self.assertEqual((listed.ids, len(listed.notices)), (("CLOSE_RATE",), 1))
        self.assertIn("NOPE", listed.notices[0])

    @pytest.mark.xfail(strict=True, reason="MSG-SEM-17 is only proposed (G4-PACK-LIST-PROPOSAL.md); the kit strings are not approved to change")
    def test_the_no_list_message_is_in_the_kit(self) -> None:
        text = ConfigService().get_message(mb.MSG_NO_PACK_LIST, pack_id="p", list_key="answerable_metrics")
        self.assertIn("p", text)


class FactoryPackTests(unittest.TestCase):
    """The factory with untouched settings and a pack that is not the kit's."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        db = root / "facts.sqlite"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE obs (row_id TEXT, day TEXT, closed INTEGER, opened INTEGER)")
        conn.executemany("INSERT INTO obs VALUES (?, ?, ?, ?)", [("T1", "2026-12-02", 3, 4), ("T2", "2026-12-03", 2, 6)])
        conn.commit()
        conn.close()
        self.service = ConfigService()
        config = self.service.load()
        self.audit = AuditStore(root / "audit.sqlite")
        self.egress = EgressGuard.from_config(config, config_service=self.service, audit_db_path=root / "egress.sqlite",
                                              last_block_path=root / "block.json")
        self.connector = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=("obs",), config_service=self.service,
                                                         audit_store=self.audit, egress_guard=self.egress)
        self.addCleanup(self.connector.close)
        self.connector.test_connection()
        self.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(self.service), store_folder=str(root / "store")))
        self.store.publish_items([te._doc("D-1", "zebra", "Zebra stripes are black and white.", "docs/zebra/D-1")])
        self.gate = af.make_gate(self.service, tk._Policy())
        self.model = mg.Model(
            tables=(mg.Table("obs", ("row_id",), time_column="day", time_unit="day", label="observation"),),
            measures=(mg.Measure("closed", "obs", "closed", column_type="int", additivity="additive"), mg.Measure("opened", "obs", "opened", column_type="int", additivity="additive")),
            dimensions=(), links=(), time_units=("day",))

    def engine(self, pack: dict) -> ae.AnswerEngine:
        return af.build_engine(config_service=self.service, pack=pack, model=self.model, source_id="src", store=self.store,
                               connector=self.connector, egress=self.egress, audit=self.audit, gate=self.gate,
                               entrypoint=tk._Entrypoint(self.gate, self.store), today=lambda: te._TODAY)

    def events(self) -> list[dict]:
        world = te.World.__new__(te.World)
        world.audit = self.audit
        return te.World.events(world)

    def test_a_non_cx_pack_answers_its_own_measure_with_untouched_settings(self) -> None:
        engine = self.engine(_tickets())
        self.assertEqual(tuple(m.metric_id for m in engine._catalogue.metrics), ("CLOSE_RATE",))
        out = engine.answer("What was the ticket close rate in December 2026?", "ann")  # (3 + 2) / (4 + 6) = 0.5
        self.assertEqual((out.message_id, out.text), (None, "Ticket close rate: 50.00%"))
        other = engine.answer("What was the opened tickets in December 2026?", "ann")  # on the pack, not on its list: no number
        self.assertEqual(other.text, "")

    def test_a_pack_without_a_list_answers_no_number_and_the_audit_row_says_why(self) -> None:
        pack = _tickets()
        del pack["answerable_metrics"]
        engine = self.engine(pack)
        self.assertEqual(engine._catalogue.metrics, ())
        out = engine.answer("What was the ticket close rate in December 2026?", "ann")
        self.assertEqual((out.text, out.message_id), ("", ae.MSG_NOTHING_FOUND))
        last = self.events()[-1]
        self.assertEqual(len(last["admin_notices"]), 1)
        self.assertIn("support_tickets", last["admin_notices"][0])

    def test_an_unknown_id_in_the_setting_is_named_in_the_audit_row_and_the_rest_still_answers(self) -> None:
        catalogue = af.build_catalogue(config_service=_Setting(["CLOSE_RATE", "GHOST_ID"]), pack=_tickets(), model=self.model,
                                       source_id="src", connector=self.connector, gate=self.gate)
        self.assertEqual(tuple(m.metric_id for m in catalogue.metrics), ("CLOSE_RATE",))
        self.assertEqual(len(catalogue.admin_notices), 1)
        self.assertIn("GHOST_ID", catalogue.admin_notices[0])

    def test_the_override_wins_in_the_factory(self) -> None:
        catalogue = af.build_catalogue(config_service=_Setting(["OPENED_TOTAL"]), pack=_tickets(), model=self.model, source_id="src",
                                       connector=self.connector, gate=self.gate)
        self.assertEqual(tuple(m.metric_id for m in catalogue.metrics), ("OPENED_TOTAL",))
        self.assertEqual(catalogue.admin_notices, ())

    def test_n11_k1_a_waiting_measure_carries_the_column_paths_it_depends_on(self) -> None:
        # Sol 8: allow obs, deny obs/payroll. Before n11 only the table path src/obs was checked, so "Payroll" was named as waiting
        payroll = {"id": "PAYROLL", "name": "Payroll", "unit": "count", "active_variant": "v",
                   "formula_variants": {"v": {"formula": "SUM(payroll)"}}}
        pack = _tickets(kpis=[*_tickets()["kpis"], payroll], answerable_metrics=["CLOSE_RATE", "PAYROLL"],
                        standard_fields={"closed": {}, "opened": {}, "payroll": {}})  # payroll is a field without a binding yet
        catalogue = af.build_catalogue(config_service=_Setting(["CLOSE_RATE", "PAYROLL"]), pack=pack, model=self.model,
                                       source_id="src", connector=self.connector, gate=self.gate,
                                       pending_fields={"payroll": "obs.payroll"})
        paths = {found for term, _, found in catalogue.pending_terms if term == "Payroll"}
        self.assertEqual(paths, {("src/obs", "src/obs/day", "src/obs/payroll")})

    def test_the_audit_row_of_an_answer_is_a_local_event(self) -> None:
        self.engine(_tickets()).answer("What was the ticket close rate in December 2026?", "ann")
        conn = sqlite3.connect(self.audit.db_path)
        try:
            self.assertEqual({p for (p,) in conn.execute("SELECT protocol FROM audit_events WHERE event_type LIKE 'answer_%'")}, {"SQLITE"})
        finally:
            conn.close()


class PeriodWordTests(unittest.TestCase):
    """A period phrase the call did not apply is MSG-SEM-01; its words are never 'unknown words' (MSG-SEM-09)."""

    def test_relative_periods_are_refused_not_named_as_unknown(self) -> None:
        world = te.World(self)
        for question in ("What was AHT last month?", "What was AHT yesterday?", "What was AHT this week?", "What was AHT last year?",
                         "What was AHT next quarter?", "What was AHT on Monday?"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), question)
        # a quarter without a year is read like a month name without a year (the last such quarter), no longer refused
        quarter = world.ask("What was AHT in Q3?")
        self.assertEqual((quarter.message_id, quarter.period), (ae.MSG_NO_DATA, ("2026-07-01", "2026-10-01")))
        today = te._TODAY  # "today" is the calendar day (n4): no rows that day, so no figure, only the newest day with data is named
        out = world.ask("What was AHT today?")
        self.assertEqual((out.text, out.message_id, out.period),
                         ("", ae.MSG_NO_DATA, (today.isoformat(), (today + dt.timedelta(days=1)).isoformat())))
        self.assertEqual([(note.kind, dict(note.values)["latest_day"]) for note in out.answer_notes],
                         [("latest_available_day", "2026-12-03")])
        self.assertEqual(world.ask("What was AHT on 2026-12-03?").text, "Average handle time: 66.00 seconds")

    def test_a_word_nothing_accounts_for_is_still_named(self) -> None:
        world = te.World(self)
        out = world.ask("What was AHT for Billing?")
        self.assertEqual(out.message_id, "MSG-SEM-09")
        mixed = world.ask("What was AHT last month for Billing?")  # the period phrase is known; only Billing is not
        self.assertEqual((mixed.message_id, mixed.refused_words), ("MSG-SEM-09", ("Billing",)))

    def test_months_and_dates_the_call_applies_still_answer(self) -> None:
        world = te.World(self)
        self.assertEqual(world.ask("What was AHT in December 2026?").text, "Average handle time: 82.00 seconds")
        self.assertEqual(world.ask("What was AHT on 2026-12-02?").text, "Average handle time: 90.00 seconds")


class DeepReadTests(unittest.TestCase):
    def test_23_nothing_found_uses_generic_text_and_visible_measure_names(self) -> None:
        world = te.World(self)
        out = world.ask("What is the zorp policy?")
        self.assertEqual(out.message_id, ae.MSG_NOTHING_FOUND)
        self.assertIn("I don't know a figure for this.", out.message)
        self.assertNotIn("zorp", out.message)
        self.assertNotIn("{", out.message)

    def test_23_an_id_that_needs_no_field_gets_its_text(self) -> None:
        self.assertEqual(ae._fieldless_text("MSG-ACC-02"), ConfigService().get_message("MSG-ACC-02"))
        self.assertEqual(ae._fieldless_text("MSG-KNW-01"), "")  # needs {subject}: no half-filled text
        self.assertEqual(ae._fieldless_text("MSG-NOT-IN-THE-KIT"), "")

    def test_24_a_number_word_list_with_a_word_missing_is_refused(self) -> None:
        for key, word in (("units", "seven"), ("tens", "fifty")):
            raw = copy.deepcopy(tl._RAW)
            raw["number_words"][key].remove(word)
            with self.assertRaises(ConfigError, msg=word):
                lang.parse(raw)
        lang.parse(copy.deepcopy(tl._RAW))  # the complete lists still build

    def test_25_a_compact_date_is_a_date_in_any_century(self) -> None:
        self.assertEqual(av._days("sold 19991231 and 2026-12-02"), ["19991231", "2026-12-02"])
        self.assertEqual(av._days("order 20261399 and 12345678"), [])  # not calendar days: plain numbers
        self.assertFalse(av.qualifiers_ok("sales on 19991231", period=None, filters=()))
        self.assertTrue(av.qualifiers_ok("sales on 19991231", period=("1999-12-31", "2000-01-01"), filters=()))

    def test_25_the_cache_can_be_limited(self) -> None:
        cache = pg.AnswerCache(max_entries=2)
        identities = [rc.CacheIdentity(q, "ann", ("analyst",), 1, "1", ()) for q in ("a", "b", "c")]
        for number, identity in enumerate(identities):
            cache.put(identity, number)
        self.assertEqual((len(cache), cache.get(identities[0], "1"), cache.get(identities[2], "1")), (2, None, 2))
        self.assertEqual(len(pg.AnswerCache()), 0)  # no limit unless the app passes one

    def test_26_a_restricted_name_is_found_as_a_whole_word_only(self) -> None:
        # fix4: the verifier's own pattern (`av._name_pattern`) is gone; the one shared finder `km.find_restricted` is asserted instead
        self.assertEqual(km.find_restricted("Alpha and Alan", ("Al",)), [])
        self.assertTrue(km.find_restricted("sent to Al today", ("Al",)))
        for written in ("Cora Nilsen", "cora_nilsen", "CoraNilsen", "Cora-Nilsen."):
            self.assertTrue(km.find_restricted(written, ("Cora Nilsen",)), written)

    def test_26_an_alias_followed_by_a_year_still_asks_for_the_measure(self) -> None:
        metrics = (mb.MetricSpec("AHT", "v", "SUM(x)", None, ("AHT",)),)
        words = ar.RouterSettings(("guide",), ("excluding",))

        def asked(question: str) -> tuple[str, ...]:
            return ar.route(question, metrics=metrics, parameters={}, identifiers=(), settings=words).metrics

        for question in ("What was AHT 2026?", "AHT 2026-12", "AHT 2026-12-02 please"):
            self.assertEqual(asked(question), ("AHT",), question)
        # fix4 M3 (old: () = the measure was taken away): a number after the measure keeps the measure; the engine's rest rule refuses
        # the number (test_g4_engine RestRuleTests), so no text answer is given around it
        for question in ("AHT 90 seconds", "AHT 1500 seconds", "AHT 90", "AHT 01/12/2026", "AHT 1.12.2026"):
            self.assertEqual(asked(question), ("AHT",), question)

    def test_26_per_answered_contact_is_no_breakdown(self) -> None:
        built = lang.load()
        self.assertFalse(built.asks_for_breakdown("What is the cost per answered contact?"))
        self.assertTrue(built.asks_for_breakdown("What is AHT by agent?"))
        self.assertTrue(built.asks_for_breakdown("What is AHT per queue?"))

    def test_26_a_dimension_assignment_is_no_unknown_setting(self) -> None:
        metrics = (mb.MetricSpec("AHT", "v", "SUM(x)", None, ("AHT",)),)
        words = ar.RouterSettings(("guide",), ("excluding",))
        kept = ar.route("What is AHT team=Tier1", metrics=metrics, parameters={"concurrency": 1}, identifiers=(), settings=words,
                        dimensions=["team"])
        self.assertEqual((kept.kind, kept.metrics), (ar.METRIC, ("AHT",)))
        unknown = ar.route("What is AHT team=Tier1", metrics=metrics, parameters={"concurrency": 1}, identifiers=(), settings=words)
        self.assertEqual((unknown.kind, unknown.message_id), (ar.REFUSAL, "MSG-SEM-07"))  # not a dimension: still refused
        declared = ar.route("What is AHT concurrency=x", metrics=metrics, parameters={"concurrency": 1}, identifiers=(), settings=words,
                            dimensions=["concurrency"])
        self.assertEqual(declared.message_id, "MSG-SEM-07")  # a declared parameter keeps its rules

    def test_26_a_filter_written_as_an_assignment_is_applied(self) -> None:
        world = te.World(self)
        out = world.ask("What was AHT for team=Tier1?")  # R1 only: 900 / 10
        self.assertEqual((out.message_id, out.text, out.filters), (None, "Average handle time: 90.00 seconds", (("team", "Tier1"),)))

    def test_28_the_completeness_message_names_measures_not_tables(self) -> None:
        world = te.World(self, completeness="sample")
        out = world.ask("Give answered contacts")
        self.assertEqual(out.message_id, "MSG-SEM-03")
        self.assertIn("Answered contacts", out.message)
        self.assertNotIn("obs", out.message)

    def test_30_a_non_ascii_row_rule_value_is_a_plain_string(self) -> None:
        literal = pg._literal("Zo\u00eb")
        self.assertEqual(literal.sql(dialect="sqlite"), "'Zo\u00eb'")


class StockGuardTests(unittest.TestCase):
    def test_stock_member_filter_applies_after_last_day_per_entity(self) -> None:
        model = mg.Model(
            tables=(mg.Table("snapshots", ("queue", "day"), time_column="day", time_unit="day", entity_columns=("queue",)),),
            measures=(mg.Measure("backlog", "snapshots", "level", "semi_additive:last", column_type="int"),),
            dimensions=(mg.Dimension("status", "snapshots", "status", column_type="nvarchar"),),
            links=(), time_units=("day",),
        )
        request = mg.Request(metric="BACKLOG", formula="SUM(backlog)",
                             period=(dt.date(2026, 11, 1), dt.date(2026, 12, 1)),
                             filters=(mg.Filter("status", "Escalated"),))
        decision = mg.plan_metric(model, request, dialect="sqlite")
        self.assertTrue(decision.allowed, decision.message)
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE snapshots (queue TEXT, day TEXT, status TEXT, level INTEGER)")
            conn.executemany("INSERT INTO snapshots VALUES (?, ?, ?, ?)", (
                ("A", "2026-11-01", "Escalated", 50), ("A", "2026-11-30", "Normal", 0),
                ("B", "2026-11-01", "Escalated", 3), ("B", "2026-11-30", "Escalated", 2),
            ))
            value = conn.execute(decision.sql("sqlite")).fetchone()[0]
        self.assertEqual(value, 2)
        unproven = dataclasses.replace(
            model, tables=(mg.Table("snapshots", ("snapshot_id", "day"), time_column="day", time_unit="day"),))
        refused = mg.plan_metric(unproven, request, dialect="sqlite")
        self.assertFalse(refused.allowed)


class CompletenessEvidenceTests(unittest.TestCase):
    def test_unknown_completeness_is_labelled(self) -> None:
        model = mg.Model(
            tables=(mg.Table("facts", ("row_id",), completeness="unknown"),),
            measures=(mg.Measure("amount", "facts", "amount", "additive", column_type="int"),),
            dimensions=(), links=(),
        )
        decision = mg.plan_metric(model, mg.Request(metric="TOTAL", formula="SUM(amount)"), dialect="sqlite")
        self.assertTrue(decision.allowed, decision.message)
        self.assertIn("unknown_completeness", decision.notes)


if __name__ == "__main__":
    unittest.main()
