"""G4 S-B: the answer engine end to end, and one test per protection (each goes red when its protection is removed).

Real knowledge store, read-only SQL connector, audit store and egress guard on temporary files. The G5 answer entrypoint is a test
double because G4 has only the G5 types (G5 SEAM). Message ids are asserted; texts come from the kit catalogue.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from unittest import mock
from decimal import Decimal
from pathlib import Path

import yaml

from autorag.engine import answer_engine as ae
from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import knowledge_model as km
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, get_message
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard

_GUARD = None
_WORDS = ar.RouterSettings(("guide", "definition", "document", "quote", "policy", "evidence"), ("excluding", "except", "without", "not"))
_IGNORE = ("the", "what", "does", "say", "give", "and", "its", "from", "for", "is", "a", "of")
_PERIOD = (dt.date(2026, 12, 1), dt.date(2027, 1, 1))


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


def _doc(item_id: str, subject: str, text: str, resource: str, **more: object) -> km.KnowledgeItem:
    base: dict[str, object] = dict(
        item_id=item_id, kind="measure", subject=subject, authority="installed_pack", owner="system", trust_level="verified",
        source=km.ItemSource(kind="pack", locator="packs/p.yaml"), provenance=km.Provenance(item_sha256="0" * 64),
        content={"text": text, "resource": resource},
    )
    base.update(more)
    return km.KnowledgeItem(**base)  # type: ignore[arg-type]


class Policy:
    def __init__(self) -> None:
        rules = tuple(pg.Rule("analyst", r, pg.Effect.ALLOW) for r in ("src/obs", "docs"))
        self.state = pg.PolicyState(1, {"ann": pg.Principal("ann", roles=("analyst",)), "eve": pg.Principal("eve")}, rules, (), {})
        self.log: list[str] = []

    def snapshot(self) -> pg.PolicyState:
        self.log.append("authorize")
        return self.state

    def change(self, **more: object) -> None:
        self.state = dataclasses.replace(self.state, **more)


class Entrypoint:
    """G5 SEAM test double."""

    def __init__(self, gate: pg.PolicyGate, store: KnowledgeStore) -> None:
        self.gate, self.store = gate, store
        self.decision = rc.FreshnessDecision.HISTORICAL

    def prepare(self, question: str, principal_id: str) -> rc.AnswerHandoff:
        auth = self.gate.check(principal_id, ("src/obs",))
        generation = self.store.active_generation()
        marks = (("src", "w1"),)
        identity = rc.CacheIdentity(question, principal_id, auth.effective_role_scope, generation, auth.acl_version, marks)
        fresh = (("src", rc.FreshnessResult(self.decision, None, None, None)),)
        return rc.AnswerHandoff(question, principal_id, auth, rc.GenerationPin(generation, "t"), marks, identity, fresh)

    def recheck_before_release(self, handoff: rc.AnswerHandoff) -> rc.AuthorizationSnapshot:
        return self.gate.check(handoff.principal_id, ("src/obs",))


_TODAY = dt.date(2026, 12, 22)
_HIDDEN_LABEL = "MSG-KRP-HIDDEN-FIELD"


class World:
    def __init__(self, case: unittest.TestCase, *, completeness: str = "complete", kind: str = "int", items: list | None = None,
                 values: tuple[str, ...] = ("Tier1", "Tier2"), glossary: tuple[str, ...] = (), rows: tuple[tuple, ...] = (),
                 mask: object = None, hidden: tuple[str, ...] = (), extra_metrics: tuple = (), customer: bool = False,
                 day_form: str | None = None, last_value: bool = False, journal: str | None = None) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(folder.cleanup)
        root = Path(folder.name)
        service = ConfigService()
        config = service.load()
        db = self.db = root / "facts.sqlite"
        conn = sqlite3.connect(db)
        if journal:
            conn.execute(f"PRAGMA journal_mode={journal}")
        conn.execute("CREATE TABLE obs (row_id TEXT, day TEXT, team TEXT, answered INTEGER, talk INTEGER, points INTEGER, possible INTEGER)")
        conn.executemany("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [("R1", "2026-12-02", "Tier1", 10, 900, 80, 100), ("R2", "2026-12-03", "Tier2", 5, 330, 46, 50), *rows])
        if customer:  # BL-G5-14 gate test: a customer column next to the normal ones, tagged customer data below
            conn.execute("ALTER TABLE obs ADD COLUMN customer_name TEXT")
            conn.execute("UPDATE obs SET customer_name = 'Cora Nilsen'")
        conn.commit()
        conn.close()
        self.policy = Policy()
        if customer:
            self.policy.change(sensitivity={"src/obs/customer_name": "contact_data"})
        self.audit = AuditStore(root / "audit.sqlite")
        self.egress = EgressGuard.from_config(config, config_service=service, audit_db_path=root / "egress.sqlite",
                                              last_block_path=root / "block.json")
        self.connector = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=("obs",), config_service=service, audit_store=self.audit,
                                                         egress_guard=self.egress)
        case.addCleanup(self.connector.close)
        self.connector.test_connection()
        settings = dataclasses.replace(StoreSettings.from_config(service), store_folder=str(root / "store"))
        self.store = KnowledgeStore(settings)
        self.store.publish_items(items if items is not None else [
            _doc("D-17", "aht", "AHT is talk time per answered contact.", "docs/kpi/D-17"),
            _doc("D-18", "quality", "Quality score is points divided by possible points.", "docs/quality/D-18"),
        ])
        self.gate = pg.PolicyGate(self.policy, sensitive=build_policy(config, service),
                                  mask_customer_data=config.get("privacy.mask_customer_data") if mask is None else mask)
        self.entry = Entrypoint(self.gate, self.store)
        columns = ("answered", "talk", "points", "possible")
        model = mg.Model(
            tables=(mg.Table("obs", ("row_id", "day") if last_value else ("row_id",), time_column="day", time_unit="day",
                             time_text_form=day_form, label="observation", completeness=completeness),),
            measures=tuple(mg.Measure(n, "obs", n, column_type=kind, additivity="semi_additive:last" if last_value else "additive")
                           for n in columns),
            dimensions=(mg.Dimension("team", "obs", "team", column_type="nvarchar"),), links=(), time_units=("day",),
        )
        metrics = (mb.MetricSpec("AHT", "v", "talk / answered", None, ("AHT",), "seconds", "Average handle time"),
                   mb.MetricSpec("QA", "v", "points / possible", None, ("QA score",), "percent", "QA score"),
                   mb.MetricSpec("ANSWERED", "v", "SUM(answered)", None, ("answered contacts",), "contacts", "Answered contacts"),
                   *extra_metrics)
        catalogue = ae.Catalogue(metrics=metrics, model=model, parameters={"concurrency": 1}, pack_id="p", pack_version="1", source_id="src",
                                   dimension_values=values, glossary_terms=glossary, hidden_names=hidden,
                                   members=tuple(("team", v) for v in values))
        self.cache = pg.AnswerCache()
        self.engine = ae.AnswerEngine(
            gate=self.gate, cache=self.cache, entrypoint=self.entry, store=self.store, connector=self.connector, egress=self.egress,
            audit=self.audit, config=config, catalogue=catalogue, router=_WORDS, search_ignore_words=_IGNORE, today=lambda: _TODAY,
        )
        self.sql: list[str] = []
        real = self.connector.execute_query

        def spy(sql: str, *args: object) -> list:
            self.policy.log.append("query")
            self.sql.append(sql)
            return real(sql, *args)

        self.connector.execute_query = spy  # type: ignore[method-assign]
        # fix4 M1: every cache read and write (get, put, evict) is counted, so a refusal can prove it touched no cache at all
        self.cache_calls: list[str] = []
        for name in ("get", "put", "evict_stale"):
            def counted(*args: object, _real=getattr(self.cache, name), _name=name) -> object:
                self.cache_calls.append(_name)
                return _real(*args)

            setattr(self.cache, name, counted)

    def ask(self, question: str, **more: object) -> ae.Answer:
        return self.engine.answer(question, "ann", **more)

    def events(self) -> list[dict]:
        conn = sqlite3.connect(self.audit.db_path)
        try:
            return [{"kind": k, **json.loads(d)} for k, d in conn.execute("SELECT event_type, details_json FROM audit_events ORDER BY id")]
        finally:
            conn.close()


class EndToEndTests(unittest.TestCase):
    def test_metric_text_identifier_and_mixed_paths(self) -> None:
        world = World(self)
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")  # (900+330) / 15
        self.assertEqual(world.ask("What is QA score?").text, "QA score: 84.00%")  # 126 / 150
        text = world.ask("Quote the quality definition")
        self.assertEqual((text.kind, text.evidence), (ar.TEXT, ("D-18",)))
        self.assertIn("[D-18]", text.text)
        identifier = world.ask("Return the guide for D-17")
        self.assertEqual((identifier.kind, identifier.evidence), (ar.IDENTIFIER, ("D-17",)))
        mixed = world.ask("Give AHT and quote its definition")
        self.assertEqual(mixed.kind, ar.MIXED)
        self.assertTrue(mixed.text.startswith("Average handle time: 82.00 seconds"))
        self.assertIn("D-17", mixed.evidence)

    def test_authorize_comes_before_query_and_again_after(self) -> None:
        world = World(self)
        world.policy.log.clear()
        self.assertIsNone(world.ask("What is AHT?").message_id)
        log = world.policy.log
        self.assertLess(log.index("authorize"), log.index("query"))
        self.assertIn("authorize", log[log.index("query") + 1:])

    def test_denied_principal_runs_no_query_and_sees_no_passage(self) -> None:
        world = World(self)
        for question in ("What is AHT?", "Quote the quality definition"):
            out = world.engine.answer(question, "eve")
            self.assertEqual((out.text, out.message_id), ("", "MSG-ACC-01" if question == "What is AHT?" else "MSG-KNW-01"), question)
        self.assertEqual(world.sql, [])

    def test_permission_change_during_the_query_releases_nothing(self) -> None:
        world = World(self)
        real = world.connector.execute_query

        def revoke(sql: str, *args: object) -> list:
            rows = real(sql, *args)
            world.policy.change(acl_epoch=2)
            return rows

        world.connector.execute_query = revoke  # type: ignore[method-assign]
        out = world.ask("What is AHT?")
        self.assertEqual((out.text, out.message_id, len(world.cache)), ("", "MSG-ACC-02", 0))

    def test_the_entrypoint_recheck_can_withhold_the_answer(self) -> None:
        world = World(self)
        world.entry.recheck_before_release = lambda handoff: dataclasses.replace(  # type: ignore[method-assign]
            handoff.authorization, acl_version="changed")
        out = world.ask("What is AHT?")
        self.assertEqual((out.text, out.message_id, len(world.cache)), ("", "MSG-ACC-02", 0))

    def test_an_expired_definition_is_not_served_from_cache_the_next_day(self) -> None:
        world = World(self, items=[_doc("D-18", "quality", "Quality score is points over possible.", "docs/quality/D-18",
                                        effective_to=dt.date(2026, 12, 1))])
        world.engine._today = lambda: dt.date(2026, 11, 30)
        self.assertEqual(world.ask("Quote the quality definition").evidence, ("D-18",))
        world.engine._today = lambda: dt.date(2026, 12, 5)
        expired = world.ask("Quote the quality definition")
        self.assertEqual((expired.text, expired.evidence), ("", ()))
        self.assertIsNotNone(expired.message_id)

    def test_row_rule_limits_the_number(self) -> None:
        world = World(self)
        world.policy.change(row_rules=(pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ("Tier1",)),)),))
        out = world.ask("What is AHT?")
        self.assertEqual(out.text, "Average handle time: 90.00 seconds")
        # finding 13: the scope line says the number is limited to the rows this user may see, not "Filters used: none" alone
        self.assertTrue(out.row_limited)
        self.assertTrue(out.scope.endswith(get_message("MSG-SEM-16")), out.scope)
        world.policy.change(row_rules=())
        free = world.ask("What is QA score?")
        self.assertFalse(free.row_limited)
        self.assertNotIn(get_message("MSG-SEM-16"), free.scope)

    def test_wrong_model_draft_is_withheld(self) -> None:
        world = World(self)
        out = world.ask("What is AHT?", draft=lambda rendered, claims, passages: "AHT: 83")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"))

    def test_period_and_filter_are_applied_and_cached_apart(self) -> None:
        # a November row (Tier1, 5 answered, 1000 talk) lies outside December: it changes the all-dates number, not December's
        world = World(self, rows=(("R3", "2026-11-15", "Tier1", 5, 1000, 0, 10),))
        tier1 = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),))  # (900 + 1000) / (10 + 5)
        tier2 = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier2"),))  # 330 / 5
        december = world.ask("What is AHT?", period=_PERIOD)  # (900 + 330) / 15
        every = world.ask("What is AHT?")  # (900 + 330 + 1000) / 20
        self.assertEqual((tier1.text, tier2.text, december.text, every.text),
                         ("Average handle time: 126.67 seconds", "Average handle time: 66.00 seconds",
                          "Average handle time: 82.00 seconds", "Average handle time: 111.50 seconds"))
        self.assertEqual((len(world.sql), len(world.cache)), (4, 4))  # four different questions: four queries, four entries

    def test_a_qualifier_the_query_does_not_apply_is_refused(self) -> None:
        world = World(self)
        cases = (("What is AHT for Tier1?", {"filters": (mg.Filter("team", "Tier2"),)}), ("What was AHT last month?", {}),
                 ("What is AHT in November?", {"period": _PERIOD}), ("What is AHT on 2026-12-02?", {"period": _PERIOD}))
        for question, more in cases:  # the question states one filter or period, the call another: refused, never one of them
            out = world.ask(question, **more)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), question)
        self.assertEqual(world.sql, [])

    def test_a_period_or_filter_written_in_the_question_is_applied(self) -> None:
        """Finding 5: the real app passes only the question text, so the engine reads its period and filter itself."""
        world = World(self, rows=(("R3", "2026-11-15", "Tier1", 5, 1000, 0, 10),))
        cases = (
            ("What was AHT in December 2026?", "Average handle time: 82.00 seconds", ("2026-12-01", "2027-01-01"), ()),
            ("What was AHT in November 2026?", "Average handle time: 200.00 seconds", ("2026-11-01", "2026-12-01"), ()),
            ("What was AHT in December?", "Average handle time: 82.00 seconds", ("2026-12-01", "2027-01-01"), ()),  # today 2026-12-22
            ("What was AHT on 2026-12-02?", "Average handle time: 90.00 seconds", ("2026-12-02", "2026-12-03"), ()),
            ("What was AHT between 2026-12-01 and 2026-12-31?", "Average handle time: 82.00 seconds", ("2026-12-01", "2027-01-01"), ()),
            ("What was AHT in 2026?", "Average handle time: 111.50 seconds", ("2026-01-01", "2027-01-01"), ()),
            ("What is AHT for Tier1?", "Average handle time: 126.67 seconds", None, (("team", "Tier1"),)),
            ("What was AHT for Tier1 in December 2026?", "Average handle time: 90.00 seconds", ("2026-12-01", "2027-01-01"),
             (("team", "Tier1"),)),
        )
        for question, text, period, filters in cases:
            out = world.ask(question)
            self.assertEqual((out.message_id, out.text, out.period, out.filters), (None, text, period, filters), question)
        self.assertEqual(world.ask("What is AHT for Tier1 and Tier2?").message_id, ae.MSG_BREAKDOWN)
        self.assertEqual(world.ask("What was AHT in November and December?").message_id, "MSG-SEM-01")
        self.assertEqual(world.ask("What is AHT excluding Tier1?").message_id, "MSG-SEM-01")
        world.engine._today = lambda: dt.date(2027, 1, 5)  # "December" is the December that has passed most recently
        self.assertEqual(world.ask("What was AHT in December?").period, ("2026-12-01", "2027-01-01"))

    def test_every_unaccounted_number_is_refused_before_sql_and_cache(self) -> None:
        refused = ("What was AHT 01/12/2026?", "What was AHT 1.12.2026?", "What was AHT last 30 days?",
                   "What was AHT top 5?", "What was AHT 2026 and 2025?")
        for supplied in (False, True):
            for question in refused:
                world = World(self)
                out = world.ask(question, **({"period": _PERIOD} if supplied else {}))
                self.assertEqual((out.text, out.message_id, world.sql, world.cache_calls),
                                 ("", "MSG-SEM-01", [], []), (question, supplied))
        for question, expected, period in (("What was AHT 2026?", ("2026-01-01", "2027-01-01"), (dt.date(2026, 1, 1), dt.date(2027, 1, 1))),
                                          ("What was AHT 2026-12?", ("2026-12-01", "2027-01-01"), _PERIOD),
                                          ("What was AHT in 2026-12?", ("2026-12-01", "2027-01-01"), _PERIOD)):
            world = World(self)
            out = world.ask(question)
            self.assertEqual((out.message_id, out.period), (None, expected), question)
            world = World(self)
            out = world.ask(question, period=period)
            self.assertEqual((out.message_id, out.period), (None, expected), (question, "matching caller period"))
            world = World(self)
            out = world.ask(question, period=_PERIOD if period != _PERIOD else (dt.date(2026, 11, 1), dt.date(2026, 12, 1)))
            self.assertEqual((out.text, out.message_id, world.sql, world.cache_calls), ("", "MSG-SEM-01", [], []),
                             (question, "conflicting caller period"))

    def test_named_year_parameter_and_period_values_remain_usable(self) -> None:
        # fix4b input: a row for the listed member "Team 2026" (without one the filtered answer is honestly MSG-SEM-15, no data)
        world = World(self, values=("Team 2026",), rows=(("R3", "2026-12-04", "Team 2026", 4, 400, 0, 0),))
        named = world.ask("What was AHT for Team 2026?")
        self.assertIsNone(named.message_id)
        self.assertEqual(named.filters, (("team", "Team 2026"),))
        for supplied in (False, True):  # fix4b: the member's digits are consumed, a stray number next to it is not
            stray = World(self, values=("Team 2026",), rows=(("R3", "2026-12-04", "Team 2026", 4, 400, 0, 0),))
            out = stray.ask("What was AHT for Team 2026 90?", **({"period": _PERIOD} if supplied else {}))
            self.assertEqual((out.text, out.message_id, stray.sql, stray.cache_calls), ("", "MSG-SEM-01", [], []), supplied)
        parameter = world.ask("What was AHT with concurrency 1?")
        self.assertIsNone(parameter.message_id)
        year = world.ask("What was AHT 2026?", period=(dt.date(2026, 1, 1), dt.date(2027, 1, 1)))
        self.assertEqual((year.message_id, year.period), (None, ("2026-01-01", "2027-01-01")))

    def test_dimension_count_word_is_still_a_breakdown(self) -> None:
        world = World(self, glossary=("team", "queue"))
        world.engine._catalogue = dataclasses.replace(world.engine._catalogue, dimension_words=("team", "queue"))
        for question in ("AHT by team contacts", "AHT per queue call"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id, world.sql), ("", ae.MSG_BREAKDOWN, []), question)

    # ---- fix4: the rest rule, one class per case, each with and without a caller period ---------------------------------------
    # Every case asserts the text, the message id, zero measure queries and zero cache reads/writes (World.sql, World.cache_calls).

    _REST_CASES = {
        "number words": (("What was AHT twenty?", ae.MSG_UNKNOWN_WORD), ("What was AHT two weeks?", ae.MSG_UNKNOWN_WORD),
                         ("What was AHT in the last two weeks?", ae.MSG_UNKNOWN_WORD)),
        "percentages": (("What was QA score 90%?", "MSG-SEM-01"), ("What was QA score 2026%?", "MSG-SEM-01"),
                        ("What was QA score 90 percent?", "MSG-SEM-01"), ("What was QA score 2026\uff05?", "MSG-SEM-01")),
        "ranges": (("What was AHT 2025-2026?", "MSG-SEM-01"), ("What was AHT 2026-12-01 - 2026-12-31?", "MSG-SEM-01"),
                   ("What was AHT from 10 to 20?", "MSG-SEM-01")),
        "times": (("What was AHT at 9am?", ae.MSG_UNKNOWN_WORD), ("What was AHT at 9:00?", "MSG-SEM-01"),
                  ("What was AHT at 09:30 for Tier1?", "MSG-SEM-01")),
        "plural forms": (("What was AHT for Tier1s?", ae.MSG_UNKNOWN_WORD), ("What was AHT for the Tier1 teams?", ae.MSG_UNKNOWN_WORD),
                         ("What is AHT per answered contacts?", ae.MSG_BREAKDOWN)),
        "unicode variants": (("What was AHT\u200b for Tier1?", "MSG-SEM-01"), ("What was AHT for Tier1\u00a0\u2060?", "MSG-SEM-01")),
        "meaning words": (("What is AHT except for Tier1?", ae.MSG_UNKNOWN_WORD), ("What was AHT over Tier1?", ae.MSG_UNKNOWN_WORD),
                          ("What is AHT not for Tier1?", ae.MSG_UNKNOWN_WORD), ("What was AHT only for Tier1?", ae.MSG_UNKNOWN_WORD)),
        "numbers after the measure (M3, through the router)": (
            ("What was AHT 90?", "MSG-SEM-01"), ("What was AHT 90 seconds?", "MSG-SEM-01"), ("What was AHT 01/12/2026?", "MSG-SEM-01"),
            ("What was AHT 1.12.2026?", "MSG-SEM-01"), ("What was AHT 2026/12/01?", "MSG-SEM-01")),
        "a parameter stated twice": (("What was AHT with concurrency 1 and concurrency 2?", "MSG-SEM-01"),
                                     ("What was AHT with concurrency 1 and concurrency=1?", "MSG-SEM-01")),
    }

    def test_rest_rule_refuses_every_class_before_any_query_or_cache_use(self) -> None:
        for name, cases in self._REST_CASES.items():
            for question, expected in cases:
                for supplied in (False, True):
                    world = World(self)
                    out = world.ask(question, **({"period": _PERIOD} if supplied else {}))
                    self.assertEqual((out.text, out.message_id, world.sql, world.cache_calls), ("", expected, [], []),
                                     (name, question, supplied))

    def test_rest_rule_keeps_every_recognised_question_answerable(self) -> None:
        """The other side: names, periods, members, parameters and filler signs are consumed by position, so these still answer."""
        world = World(self)
        for question, text in (("What was AHT for team=Tier1?", "Average handle time: 90.00 seconds"),
                               ("What was AHT with concurrency 1?", "Average handle time: 82.00 seconds"),
                               ("Tell me AHT, please.", "Average handle time: 82.00 seconds"),
                               ("What was AHT between 2026-12-01 and 2026-12-31?", "Average handle time: 82.00 seconds")):
            out = world.ask(question)
            self.assertEqual((out.message_id, out.text), (None, text), question)
        self.assertTrue(world.cache_calls)  # the spy sees cache use when there is some

    def test_b1_a_pack_without_its_list_answers_no_number_and_notes_only_the_id(self) -> None:
        """fix4 B1: metric_builder imports again, and a pack without `answerable_metrics` gives no measure and one admin note that
        carries the id MSG-SEM-17 and its fields only (no text in code; the kit text is not approved yet)."""
        out = mb.resolve_metric_ids({"pack": {"id": "p"}, "kpis": [{"id": "AHT", "formula": "talk / answered"}]})
        self.assertEqual((out.ids, len(out.notices), mb.MSG_NO_PACK_LIST), ((), 1, "MSG-SEM-17"))
        self.assertTrue(out.notices[0].startswith("MSG-SEM-17"), out.notices[0])
        self.assertIn("pack_id=p", out.notices[0])

    def test_no_data_is_said_never_shown_as_a_blank_number(self) -> None:
        """Finding 12: an empty period gives a NULL total; the answer says there is no data and states its scope."""
        world = World(self)
        out = world.ask("What was AHT in November 2026?")
        self.assertEqual((out.text, out.message_id, out.message), ("", "MSG-SEM-15", get_message("MSG-SEM-15")))
        self.assertEqual(out.period, ("2026-11-01", "2026-12-01"))
        self.assertIn("2026-11-01 - 2026-11-30", out.scope)
        self.assertEqual(len(world.cache), 0)
        world.engine._today = lambda: dt.date(2026, 11, 30)  # "December" now means December 2025: no rows
        self.assertEqual(world.ask("What was AHT in December?").message_id, "MSG-SEM-15")
        self.assertEqual([e["kind"] for e in world.events()][-1], "answer_refused")

    def test_sample_total_is_refused_and_a_sample_rate_is_labelled(self) -> None:
        world = World(self, completeness="sample")
        out = world.ask("Give answered contacts")
        self.assertEqual((out.text, out.message_id, world.sql), ("", "MSG-SEM-03", []))
        self.assertTrue(out.message)
        self.assertEqual(out.admin_record, {})  # finding 1: no admin record without its own admin message id (was a KeyError)
        last = world.events()[-1]
        self.assertEqual((last["kind"], last["message_id"]), ("answer_refused", "MSG-SEM-03"))
        rate = world.ask("What is AHT?")
        self.assertEqual(rate.labels, ("sample",))

    def test_unknown_column_type_gives_an_admin_record_without_values(self) -> None:
        world = World(self, kind="vendor_scalar")
        out = world.ask("What is AHT?")
        self.assertEqual((out.message_id, world.sql), ("MSG-SEM-08", []))
        self.assertEqual(out.admin_record, {"message_id": "MSG-SEM-08-ADMIN", "table": "obs", "column": "answered", "column_type": "vendor_scalar"})
        self.assertEqual(world.events()[-1]["admin_record"], out.admin_record)
        self.assertIn("obs.answered", out.admin_message)
        self.assertNotIn("answered", out.message)
        self.assertTrue(out.message)

    def test_unknown_parameter_gives_an_admin_record_without_values(self) -> None:
        world = World(self)
        out = world.ask("Calculate AHT using special_concurrency=7731")
        self.assertEqual(out.message_id, "MSG-SEM-07")
        self.assertEqual(out.admin_record, {"message_id": "MSG-SEM-07-ADMIN", "parameter_name": "special_concurrency",
                                            "pack_id": "p", "pack_version": "1"})
        self.assertNotIn("7731", json.dumps(world.events()))
        self.assertIn("special_concurrency", out.admin_message)
        self.assertNotIn("7731", out.message + out.admin_message)
        self.assertTrue(out.message)

    def test_router_words_come_from_the_settings(self) -> None:
        config = ConfigService().load()
        words = ar.RouterSettings.from_config(config)
        self.assertEqual((words.text_cue_words, words.exclusion_words),
                         (tuple(config.get("answer.text_cue_words")), tuple(config.get("answer.exclusion_words"))))
        world = World(self)
        world.engine = ae.AnswerEngine(
            gate=world.gate, cache=world.cache, entrypoint=world.entry, store=world.store, connector=world.connector,
            egress=world.egress, audit=world.audit, config=config, catalogue=world.engine._catalogue,
        )
        self.assertEqual(world.ask("Quote the quality definition").evidence, ("D-18",))

    def test_latest_question_bypasses_the_cache(self) -> None:
        world = World(self)
        world.entry.decision = rc.FreshnessDecision.LIVE
        world.ask("What is the latest AHT?")
        world.ask("What is the latest AHT?")
        self.assertEqual((len(world.sql), len(world.cache)), (2, 0))

    def test_current_data_words_bypass_the_cache_without_a_live_flag(self) -> None:
        world = World(self)
        world.ask("What is the current AHT?")
        world.ask("What is the current AHT?")
        self.assertEqual(len(world.sql), 2)

    def test_repeat_question_is_served_from_cache_after_authorization(self) -> None:
        world = World(self)
        first, second = world.ask("What is AHT?"), world.ask("What is AHT?")
        self.assertEqual((first.text, len(world.sql)), (second.text, 1))

    def test_stale_source_releases_nothing(self) -> None:
        world = World(self)
        world.entry.decision = rc.FreshnessDecision.REFUSE
        stale = world.ask("What is AHT?")
        self.assertEqual((stale.text, stale.message_id), ("", "MSG-ACC-01"))  # a refused freshness with no own id is the plain denial
        self.assertEqual(world.sql, [])

    def test_halted_egress_guard_releases_nothing(self) -> None:
        world = World(self)
        world.egress.is_healthy = lambda: False  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            world.ask("What is AHT?")
        self.assertEqual(world.sql, [])

    def test_a_filter_on_an_unlisted_value_is_refused_not_dropped(self) -> None:
        world = World(self)
        out = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier9"),))
        self.assertEqual((out.text, out.message_id, world.sql), ("", "MSG-SEM-01", []))
        self.assertEqual(world.ask("What is AHT?", filters=(mg.Filter("team", "tier1"),)).message_id, "MSG-SEM-01")  # exact spelling only
        self.assertEqual(world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),)).text, "Average handle time: 90.00 seconds")

    def test_a_catalogue_without_values_refuses_every_filter(self) -> None:
        world = World(self, values=())
        out = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((out.text, out.message_id, world.sql), ("", "MSG-SEM-01", []))
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")  # no filter asked: answered

    def test_a_breakdown_question_is_refused_not_answered_as_a_total(self) -> None:
        world = World(self)
        for question in ("What is AHT by team?", "AHT per agent", "Give AHT for each team"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", ae.MSG_BREAKDOWN), question)
            self.assertEqual(out.message, get_message(ae.MSG_BREAKDOWN))
        self.assertEqual(world.sql, [])
        # "one group at a time" really works: the same question for one listed value (a filter) is answered
        one = world.ask("What is AHT for Tier1?", filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((one.message_id, one.text), (None, "Average handle time: 90.00 seconds"))
        self.assertNotEqual(world.ask("What is QA score per cent?").message_id, ae.MSG_BREAKDOWN)  # "per cent" is a percentage, not a breakdown

    def test_a_word_nothing_explains_is_refused_naming_it(self) -> None:
        for values in (("Tier1", "Tier2"), ()):  # filled and empty catalogue
            world = World(self, values=values)
            for question in ("What is AHT for billing?", "What is AHT for Billing?", "what is aht for BILLING", "AHT for the billing queue"):
                out = world.ask(question)
                self.assertEqual((out.text, out.message_id), ("", ae.MSG_UNKNOWN_WORD), question)
                self.assertIn("billing", out.message.casefold(), question)
            self.assertEqual(world.sql, [])

    def test_unknown_words_are_limited_masked_cut_and_escaped(self) -> None:
        world = World(self)
        out = world.ask("What is AHT for alpha beta gamma delta epsilon zeta?")
        self.assertEqual(out.message_id, ae.MSG_UNKNOWN_WORD)
        self.assertIn("alpha, beta, gamma, delta, epsilon...", out.message)  # at most 5 words, then the cut mark
        self.assertNotIn("zeta", out.message)
        long = world.ask("What is AHT for " + "x" * 80 + "?")
        self.assertIn("x" * 24 + "...", long.message)
        self.assertNotIn("x" * 25, long.message)
        escaped = world.ask("What is AHT for <script>?")
        self.assertIn("script", escaped.message)
        self.assertNotIn("<", escaped.message.replace(get_message(ae.MSG_UNKNOWN_WORD, words=""), ""))

    def test_unknown_words_are_masked_in_the_audit_record(self) -> None:
        world = World(self)
        world.engine._sensitive = type("Masker", (), {"mask_text": staticmethod(lambda text: text.replace("billing", "***"))})()
        out = world.ask("What is AHT for billing?")
        self.assertNotIn("billing", out.message)
        refused = [e for e in world.events() if e["kind"] == "answer_refused"][-1]
        self.assertEqual(refused["refused_words"], ["***"])
        self.assertNotIn("billing", json.dumps(world.events()))

    def test_a_broken_language_file_stops_the_engine_at_start(self) -> None:
        from unittest import mock
        from autorag.engine import language as lang
        from autorag.engine.config import ConfigError
        with mock.patch.object(lang, "load", side_effect=ConfigError("missing")):
            with self.assertRaises(ConfigError):
                World(self)

    def test_a_default_period_is_said_to_be_a_default(self) -> None:
        world = World(self)
        chosen = world.ask("What is AHT?", period=_PERIOD, default_period=True)
        self.assertTrue(chosen.period_default)
        period = "2026-12-01 - 2026-12-31"
        self.assertEqual(chosen.scope, get_message("MSG-SEM-11", filters=get_message("MSG-SEM-12"), period=get_message("MSG-SEM-14", period=period)))
        self.assertNotIn(get_message("MSG-SEM-13"), chosen.scope)
        asked = world.ask("What is AHT?", period=_PERIOD)  # the same period asked for: no "(default)", and not served from the default's cache
        self.assertEqual(asked.scope, get_message("MSG-SEM-11", filters=get_message("MSG-SEM-12"), period=period))
        self.assertFalse(asked.period_default)

    def test_clean_questions_are_still_answered(self) -> None:
        world = World(self)
        for question, text in (("What is AHT?", "Average handle time: 82.00 seconds"), ("Give answered contacts", "Answered contacts: 15 contacts"),
                               ("what is the aht", "Average handle time: 82.00 seconds"), ("Tell me AHT, please", "Average handle time: 82.00 seconds")):
            out = world.ask(question)
            self.assertEqual((out.message_id, out.text), (None, text), question)
        december = world.ask("What was AHT in December?", period=_PERIOD)  # a month the query applied is explained
        self.assertEqual((december.message_id, december.text), (None, "Average handle time: 82.00 seconds"))
        both = world.ask("Give AHT and QA score")
        self.assertIsNone(both.message_id)

    def test_a_glossary_word_is_explained_and_an_unlisted_one_is_not(self) -> None:
        asked = "What is AHT for the Tier1 queue?"
        without = World(self).ask(asked, filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((without.message_id, "queue" in without.message.casefold()), (ae.MSG_UNKNOWN_WORD, True))
        withterm = World(self, glossary=("queue",)).ask(asked, filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((withterm.message_id, withterm.text), (None, "Average handle time: 90.00 seconds"))

    def test_every_data_answer_states_its_filters_and_period(self) -> None:
        world = World(self)
        filtered = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),), period=_PERIOD)
        self.assertEqual(filtered.filters, (("team", "Tier1"),))
        self.assertEqual(filtered.scope, get_message("MSG-SEM-11", filters="team = Tier1", period="2026-12-01 - 2026-12-31"))
        plain = world.ask("What is AHT?")
        self.assertEqual(plain.scope, get_message("MSG-SEM-11", filters=get_message("MSG-SEM-12"), period=get_message("MSG-SEM-13")))
        cached = world.ask("What is AHT?")  # served from cache: still states its scope
        self.assertEqual(cached.scope, plain.scope)
        self.assertEqual(world.ask("What does the AHT guide say?").scope, "")  # a text answer has no filters or period

    def test_a_connector_error_is_audited_and_still_raised(self) -> None:
        world = World(self)

        def broken(sql: str, *args: object) -> list:
            raise RuntimeError("secret detail 12345")

        world.connector.execute_query = broken  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            world.ask("What is AHT?")
        failed = [e for e in world.events() if e["kind"] == "answer_failed"]
        self.assertEqual([(e["error_type"], e["released"], e["principal"]) for e in failed], [("RuntimeError", False, "ann")])
        self.assertNotIn("12345", json.dumps(failed))

    def test_an_egress_halt_is_audited_and_still_raised(self) -> None:
        world = World(self)
        world.egress.is_healthy = lambda: False  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            world.ask("What is AHT?")
        self.assertEqual([e["error_type"] for e in world.events() if e["kind"] == "answer_failed"], ["EgressBlockedError"])

    def test_every_outcome_is_audited(self) -> None:
        world = World(self)
        world.ask("What is AHT?")
        world.engine.answer("What is AHT?", "eve")
        kinds = [e["kind"] for e in world.events()]
        self.assertIn("answer_released", kinds)
        self.assertIn("answer_refused", kinds)

    def test_conflicting_sources_are_refused_by_the_resolver(self) -> None:
        world = World(self, items=[
            _doc("C-1", "retention", "Retention is thirty days.", "docs/p/C-1"),
            _doc("C-2", "retention", "Retention is ninety days.", "docs/p/C-2", content={"text": "Retention is ninety days.", "resource": "docs/p/C-2", "unit": "days"}),
        ])
        out = world.ask("What retention period applies?")
        self.assertEqual((out.message_id, out.evidence), ("MSG-KNW-05", ()))

    # ---- finding 2 / BL-G5-14: unusable items are left out, counted, never named --------------------------------------------

    def test_unusable_items_are_left_out_and_counted(self) -> None:
        world = World(self, items=[
            _doc("D-18", "quality", "Quality score is points divided by possible points.", "docs/quality/D-18"),
            _doc("U-1", "quality rules", "Quality score secret note.", "docs/quality/U-1", unusable_reason="MSG-PRV-01"),
            _doc("U-2", "quality notes", "Quality score hidden value.", "docs/quality/U-2", usable=False, unusable_reason="emptied_by_gate"),
            _doc("U-3", "quality extra", "", "docs/quality/U-3", usable=False, unusable_reason="emptied_by_gate"),
        ])
        out = world.ask("Quote the quality definition")
        self.assertEqual((out.message_id, out.evidence), (None, ("D-18",)))
        released = [e for e in world.events() if e["kind"] == "answer_released"][-1]
        self.assertEqual(released.get("left_out"), 3)
        for name in ("U-1", "U-2", "U-3", "secret note", "hidden value"):
            self.assertNotIn(name, json.dumps(world.events()) + out.text)

    def test_only_unusable_items_means_nothing_found(self) -> None:
        world = World(self, items=[
            _doc("U-1", "quality", "Quality score secret note.", "docs/quality/U-1", unusable_reason="MSG-PRV-01"),
        ])
        out = world.ask("Quote the quality definition")
        self.assertEqual((out.text, out.message_id, out.evidence), ("", "MSG-KNW-01", ()))
        self.assertEqual(world.events()[-1].get("left_out"), 1)

    def test_generated_no_unusable_item_is_ever_used(self) -> None:
        """Fixed seeds: random usable / unusable mixes; the answer cites exactly the usable ones and counts the rest."""
        import random

        for seed in range(12):
            rng = random.Random(seed)
            items, usable = [], []
            for n in range(6):
                kind = rng.choice(("ok", "ok", "reason", "flag"))
                more: dict[str, object] = {}
                if kind == "reason":
                    more = {"unusable_reason": rng.choice(("MSG-PRV-01", "emptied_by_gate"))}
                elif kind == "flag":
                    more = {"usable": False, "unusable_reason": "emptied_by_gate"}
                else:
                    usable.append(f"Q-{n}")
                items.append(_doc(f"Q-{n}", f"topic{n}", f"Queue rules item {n}.", f"docs/kpi/Q-{n}", **more))
            world = World(self, items=items)
            out = world.ask("Quote the queue rules")
            if usable:
                self.assertEqual((out.message_id, sorted(out.evidence)), (None, sorted(usable)), seed)
            else:
                self.assertEqual((out.message_id, out.evidence), ("MSG-KNW-01", ()), seed)
            self.assertEqual(world.events()[-1].get("left_out"), 6 - len(usable), seed)
            for item in items:
                if item.item_id not in usable:
                    self.assertNotIn(item.item_id, json.dumps(world.events()) + out.text, seed)

    # ---- finding 17: the mask setting is read per answer and is part of the cache key ----------------------------------------

    def test_mask_setting_is_read_per_answer_and_keys_the_cache(self) -> None:
        state = {"mask": True}
        world = World(self, mask=lambda: state["mask"])
        first = world.ask("What is AHT?")
        state["mask"] = False
        second = world.ask("What is AHT?")
        self.assertEqual((first.text, second.text), ("Average handle time: 82.00 seconds",) * 2)
        self.assertEqual((len(world.sql), len(world.cache)), (2, 2))  # not served from the entry made under the other setting
        self.assertFalse(world.gate.masking())
        state["mask"] = True
        self.assertTrue(world.gate.masking())

    # ---- finding 18: hidden names never reach a refusal text or the audit log ------------------------------------------------

    def test_hidden_names_are_not_echoed_or_audited(self) -> None:
        world = World(self, hidden=("Cora Nilsen",))
        label = get_message(_HIDDEN_LABEL)
        unknown = world.ask("what is aht for cora?")
        self.assertEqual(unknown.message_id, ae.MSG_UNKNOWN_WORD)
        self.assertIn(label, unknown.message)
        parameter = world.ask("Calculate AHT using cora_nilsen=5")
        self.assertEqual(parameter.message_id, "MSG-SEM-07")
        self.assertEqual(parameter.admin_record["parameter_name"], label)
        everything = json.dumps(world.events()) + unknown.message + parameter.message + parameter.admin_message
        for word in ("cora", "nilsen"):
            self.assertNotIn(word, everything.casefold())

    def test_generated_hidden_names_never_leak(self) -> None:
        import random

        syllables = ("ka", "lo", "mi", "ra", "ten", "vos", "zu", "bel", "dor", "fen")
        for seed in range(10):
            rng = random.Random(1000 + seed)
            first = "".join(rng.choice(syllables) for _ in range(2)).capitalize()
            last = "".join(rng.choice(syllables) for _ in range(3)).capitalize()
            world = World(self, hidden=(f"{first} {last}",))
            questions = (f"what is aht for {first.lower()}?", f"what is aht for {last.lower()} {first.lower()}?",
                         f"Calculate AHT using {first.lower()}_{last.lower()}=3", f"what is aht for {last.upper()}")
            texts = []
            for question in questions:
                out = world.ask(question)
                self.assertIsNotNone(out.message_id, question)
                texts += [out.message, out.admin_message, out.text, json.dumps(dict(out.admin_record))]
            texts.append(json.dumps(world.events()))
            joined = " ".join(texts).casefold()
            for word in (first.casefold(), last.casefold()):
                self.assertNotIn(word, joined, (seed, word))
    # ---- top PM ruling, major 4: zero or no data (every expected value worked out by hand from the World rows) -----------------
    # R1 2026-12-02 Tier1 answered 10 talk 900 points 80 possible 100; R2 2026-12-03 Tier2 answered 5 talk 330 points 46 possible 50

    _RECORDS = mb.MetricSpec("RECORDS", "v", "COUNT(talk)", None, ("record count",), "count", "Record count")

    def test_a_row_rule_that_lets_no_row_through_never_gives_a_number(self) -> None:
        """Rule 1: the row rule lets no row through (no ALLOW rule = 1=0, an empty value list, or an allowed value no row has): the
        access refusal, never a number and not 0, and the same answer whether the source has rows for the period or not."""
        world = World(self, extra_metrics=(self._RECORDS,))
        rules = {
            "no allow rule for ann": (pg.RowRule("manager", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ("Tier1",)),)),),
            "empty scope": (pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ()),)),),
            "allowed value no row has": (pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ("Tier9",)),)),),
        }
        for why, row_rules in rules.items():
            world.policy.change(row_rules=row_rules)
            for question in ("What was AHT in December 2026?", "What was record count in December 2026?",  # rows exist: R1, R2
                             "What was AHT in November 2026?", "What was record count in November 2026?"):  # no row at all
                out = world.ask(question)
                self.assertEqual((out.text, out.message_id, out.message), ("", "MSG-ACC-01", get_message("MSG-ACC-01")), (why, question))

    def test_no_row_at_all_for_the_period_is_no_data_never_zero(self) -> None:
        """Rule 2: the source has no row at all for the asked period (before the question's filters): SEM-15, never 0."""
        world = World(self, extra_metrics=(self._RECORDS,))
        for question in ("What was record count in November 2026?", "What was AHT in November 2026?",
                         "What was answered contacts in November 2026?"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-15"), question)
        self.assertEqual(world.ask("What was record count in December 2026?").text, "Record count: 2")  # R1 and R2

    def test_a_filter_that_matches_no_visible_row_is_zero_only_for_a_count(self) -> None:
        """Rule 3: rows are visible for the period and only the question's filter matches none: a COUNT is 0, a SUM / average /
        ratio is SEM-15. 'Visible' is after the row rule; with no visible row for the period it is never 0."""
        world = World(self, values=("Tier1", "Tier2", "Tier3"), extra_metrics=(self._RECORDS,))  # Tier3 is listed, no row has it
        out = world.ask("What was record count for Tier3 in December 2026?")
        self.assertEqual((out.message_id, out.text), (None, "Record count: 0"))
        for question in ("What was AHT for Tier3 in December 2026?", "What was answered contacts for Tier3 in December 2026?",
                         "What was QA score for Tier3 in December 2026?", "What was record count for Tier3 in November 2026?"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-15"), question)
        world.policy.change(row_rules=(pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ("Tier1",)),)),))
        visible = world.ask("What was record count for Tier2 in December 2026?")  # R1 is visible, R2 (Tier2) is not: 0 rows
        self.assertEqual((visible.message_id, visible.text, visible.row_limited), (None, "Record count: 0", True))
        hidden = world.ask("What was record count for Tier2 in November 2026?")  # nothing visible for the period
        self.assertEqual((hidden.text, hidden.message_id), ("", "MSG-ACC-01"))

    def test_a_zero_denominator_is_no_data_never_zero_or_a_crash(self) -> None:
        """Rule 4: a zero denominator is SEM-15, never 0 and never a crash; a real zero total over visible rows is shown."""
        world = World(self, rows=(("R3", "2026-11-15", "Tier1", 0, 50, 0, 0),))  # November: answered 0, possible 0
        for question in ("What was AHT in November 2026?", "What was QA score in November 2026?"):  # 50 / 0 and 0 / 0
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-15"), question)
        self.assertEqual(world.ask("What was answered contacts in November 2026?").text, "Answered contacts: 0 contacts")  # SUM = 0

    # ---- top PM ruling, major 2: hidden names go always, whatever the mask setting --------------------------------------------

    def test_hidden_names_are_removed_even_with_masking_off(self) -> None:
        world = World(self, mask=False, hidden=("Cora Nilsen",), items=[
            _doc("D-21", "escalation", "Escalation goes to cora_nilsen_report.pdf, CORA.NILSEN and Cora-Nilsen.", "docs/esc/D-21")])
        out = world.ask("Quote the escalation guide")
        self.assertEqual((out.message_id, out.evidence), (None, ("D-21",)))
        self.assertIn(get_message(_HIDDEN_LABEL), out.text)
        for word in ("cora", "nilsen"):
            self.assertNotIn(word, out.text.casefold())
        drafted = World(self, mask=False, hidden=("Cora Nilsen",)).ask(
            "What is AHT?", draft=lambda rendered, claims, passages: rendered + " (Cora.Nilsen)")
        self.assertEqual((drafted.text, drafted.message_id), ("", "MSG-SEM-01"))

    def test_generated_hidden_names_are_removed_in_every_joined_form(self) -> None:
        """Fixed seeds: random names, joined by _ . - or nothing, in random letter case, with masking off: never shown."""
        import random

        syllables = ("ka", "lo", "mi", "ra", "ten", "vos", "zu", "bel", "dor", "fen")
        gate = World(self, mask=False).gate
        for seed in range(30):
            rng = random.Random(2000 + seed)
            first = "".join(rng.choice(syllables) for _ in range(2)).capitalize()
            last = "".join(rng.choice(syllables) for _ in range(3)).capitalize()
            joined = rng.choice(("_", ".", "-", "", " ")).join((first, last))
            spelled = "".join(ch.upper() if rng.random() < 0.5 else ch.lower() for ch in joined)
            shown = gate.mask_output(f"See {spelled}_report.html for details", hidden_names=(f"{first} {last}",))
            self.assertNotIn(first.casefold(), shown.casefold(), (seed, spelled))
            self.assertNotIn(last.casefold(), shown.casefold(), (seed, spelled))

    # ---- BL-G5-14 as a named gate test (top PM: must, before the G4 merge) -----------------------------------------------------

    def test_bl_g5_14_a_customer_column_does_not_block_the_normal_column(self) -> None:
        """A real SQL source with a hidden customer column and normal columns answers from the normal columns; the knowledge item
        about the customer column is left out and only counted in the audit, without its name. (G4-side flags usable /
        unusable_reason; the real G5 gate_in wiring follows the G5 merge.)"""
        world = World(self, customer=True, items=[
            _doc("D-17", "aht", "AHT is talk time per answered contact.", "docs/kpi/D-17"),
            _doc("U-9", "customer name", "obs.customer_name holds the customer's name.", "src/obs/customer_name",
                 usable=False, unusable_reason="MSG-PRV-01"),
        ])
        out = world.ask("What is AHT?")
        self.assertEqual((out.message_id, out.text), (None, "Average handle time: 82.00 seconds"))  # (900 + 330) / (10 + 5)
        self.assertTrue(world.sql and all("customer_name" not in sql for sql in world.sql))
        released = [e for e in world.events() if e["kind"] == "answer_released"][-1]
        self.assertEqual(released.get("left_out"), 1)
        seen = json.dumps(world.events()) + out.text + out.scope
        for word in ("U-9", "customer_name", "Cora", "Nilsen"):
            self.assertNotIn(word, seen)
        self.assertFalse(world.gate.check("ann", ("src/obs/customer_name",)).allowed)  # the column itself stays unreadable

    # ---- minor 6: no hard-coded century --------------------------------------------------------------------------------------

    def test_a_year_is_read_without_a_fixed_century(self) -> None:
        world = World(self)
        out = world.ask("What was AHT in December 2100?")
        self.assertEqual((out.text, out.message_id, out.period), ("", "MSG-SEM-15", ("2100-12-01", "2101-01-01")))
        self.assertEqual(world.ask("What was AHT in 2100?").period, ("2100-01-01", "2101-01-01"))
        self.assertEqual(world.ask("What was AHT in 0000?").message_id, "MSG-SEM-01")  # outside the calendar: refused, no crash


def _claim(value: object = 4, unit: str = "count", **more: object) -> av.ClaimRecord:
    return av.ClaimRecord("c", "m", value, unit, **more)


def _verify(draft: str, claim: av.ClaimRecord, **more: object) -> bool:
    service = ConfigService()
    config = service.load()
    return av.verify(draft, [claim], settings=av.VerifierSettings.from_config(config), sensitive=build_policy(config, service), **more).ok


def _day_row(row_id: str, day: str, team: str = "Tier1", answered: int = 1) -> tuple:
    return (row_id, day, team, answered, 10, 1, 2)


_GOOD_DAYS = tuple(_day_row(f"G{i}", "2026-12-04") for i in range(18))  # with R1 (10) and R2 (5): 20 readable rows, 33 answered
_DECEMBER = "What were the answered contacts in December 2026?"


def _with_date_texts(case: unittest.TestCase):
    """MSG-SEM-19 / 20 are a proposal the kit does not hold yet: the test runs as if it did. Returns the started patch."""
    proposed = yaml.safe_load((Path(ae.__file__).parents[1] / "config" / "date_messages.proposal.yaml").read_text(encoding="utf-8"))
    real = ae.get_message

    def with_proposal(message_id: str, **fields: object) -> str:
        if message_id in ("MSG-SEM-19", "MSG-SEM-20"):
            return proposed[message_id].format(**fields)
        return real(message_id, **fields)

    patch = mock.patch.object(ae, "get_message", with_proposal)
    patch.start()
    case.addCleanup(patch.stop)
    return patch


class UnreadableDateTests(unittest.TestCase):
    """Text dates: missing and unreadable ones are left out and said; above the setting, or for a balance, no number is given."""

    def setUp(self) -> None:
        self.texts = _with_date_texts(self)

    def _world(self, *rows: tuple, **more: object) -> World:
        return World(self, day_form="ymd_dash", rows=rows, **more)  # type: ignore[arg-type]

    def test_empty_and_blank_text_are_missing_dates_not_unreadable_ones(self) -> None:
        out = self._world(_day_row("M1", "", answered=100), _day_row("M2", "   ", answered=100), _day_row("M3", None, answered=100)).ask(_DECEMBER)
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 15 contacts"))
        self.assertEqual(out.labels, ("missing_dates:obs:3",))

    def test_unreadable_dates_within_the_share_are_left_out_and_said_also_from_the_cache(self) -> None:
        world = self._world(*_GOOD_DAYS, _day_row("B1", "2026-02-30", answered=100), _day_row("M1", "", answered=100))  # 1 of 21
        first, again = world.ask(_DECEMBER), world.ask(_DECEMBER)
        for out in (first, again):
            self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 33 contacts"))
            self.assertEqual(out.labels, ("missing_dates:obs:1", "unreadable_dates:obs:1"))

    def test_left_out_rows_are_said_in_a_sentence_from_the_catalogue(self) -> None:
        out = self._world(*_GOOD_DAYS, _day_row("B1", "soon"), _day_row("M1", ""), _day_row("M2", "")).ask(_DECEMBER)
        said = "2 rows in obs have no date and are not included. 1 rows in obs have no readable date and are not included."
        self.assertTrue(out.scope.endswith(said), out.scope)
        self.assertNotIn("have no date", self._world().ask(_DECEMBER).scope)

    def test_without_the_texts_in_the_catalogue_no_number_leaves_rows_out(self) -> None:
        self.texts.stop()
        self.addCleanup(self.texts.start)
        for rows in ((_day_row("M1", ""),), (*_GOOD_DAYS, _day_row("B1", "soon"))):
            with self.subTest(rows=len(rows)):
                out = self._world(*rows).ask(_DECEMBER)
                self.assertEqual((out.message_id, out.text), (mg.MSG_CANNOT_PLAN, ""))
                self.assertIn("(obs.day: 1)", out.message)
                self.assertNotIn("MSG-SEM", out.message + str(out.scope) + str(out.labels))
        self.assertEqual(self._world().ask(_DECEMBER).text, "Answered contacts: 15 contacts")  # nothing left out: answered

    def test_a_stored_number_is_not_released_once_its_sentence_is_gone(self) -> None:
        world = self._world(*_GOOD_DAYS, _day_row("B1", "soon"))
        first = world.ask(_DECEMBER)
        self.assertEqual(first.text, "Answered contacts: 33 contacts")
        runs = len(world.sql)
        self.assertEqual(world.ask(_DECEMBER).text, first.text)
        self.assertEqual(len(world.sql), runs)  # the stored answer, while the sentence is there
        self.texts.stop()
        self.addCleanup(self.texts.start)
        out = world.ask(_DECEMBER)
        self.assertEqual((out.message_id, out.text), (mg.MSG_CANNOT_PLAN, ""))
        self.assertIn("(obs.day: 1)", out.message)

    def test_above_the_share_the_refusal_names_the_column_and_the_count(self) -> None:
        out = self._world(_day_row("B1", "soon")).ask(_DECEMBER)  # 1 of 3
        self.assertEqual((out.message_id, out.text), (mg.MSG_CANNOT_PLAN, ""))
        self.assertIn("(obs.day: 1)", out.message)
        self.assertEqual(out.admin_record["unreadable_rows"], "1")

    def test_only_rows_the_user_may_see_are_counted(self) -> None:
        world = self._world(_day_row("B1", "soon", team="Tier2"), _day_row("M1", "", team="Tier2"))
        world.policy.change(row_rules=(pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ("Tier1",)),)),))
        out = world.ask(_DECEMBER)
        self.assertEqual((out.message_id, out.text, out.labels), (None, "Answered contacts: 10 contacts", ()))

    def test_no_data_still_says_what_was_left_out(self) -> None:
        out = self._world(_day_row("M1", "")).ask("What were the answered contacts in January 2026?")
        self.assertEqual((out.message_id, out.labels), ("MSG-SEM-15", ("missing_dates:obs:1",)))

    def test_a_last_value_measure_refuses_on_any_unreadable_date(self) -> None:
        world = self._world(*_GOOD_DAYS, _day_row("B1", "soon"), last_value=True, journal="wal")  # 1 of 21: within the share
        out = world.ask(_DECEMBER)
        self.assertEqual(out.message_id, mg.MSG_CANNOT_PLAN)
        self.assertIn(get_message("MSG-GRD-WHY-semi"), out.message)
        self.assertIn("(obs.day: 1)", out.message)


class DateCountScopeTests(unittest.TestCase):
    """The counted rows are the rows the number is made of (without the period), in the same state of the data."""

    def _world(self, *rows: tuple, **more: object) -> World:
        return World(self, day_form="ymd_dash", rows=rows, **more)  # type: ignore[arg-type]

    def test_the_questions_own_filter_decides_the_share(self) -> None:
        others = tuple(_day_row(f"T{i}", "2026-12-04", team="Tier2") for i in range(98))  # with R2: 99 readable Tier2 rows
        world = self._world(*others, _day_row("B1", "soon", answered=90))  # Tier1: R1 (10) readable, B1 (90) not
        out = world.ask(_DECEMBER, filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((out.message_id, out.text), (mg.MSG_CANNOT_PLAN, ""))
        self.assertEqual(out.admin_record["unreadable_rows"], "1")
        self.assertIn("(obs.day: 1)", out.message)

    def test_each_group_has_its_own_share(self) -> None:
        others = tuple(_day_row(f"T{i}", "2026-12-04", team="Tier2") for i in range(98))
        world = self._world(*others, _day_row("B1", "soon", answered=90))  # 1 of 101 overall, 1 of 2 in Tier1
        spec = world.engine._catalogue.metrics[2]
        request = mg.Request(metric=spec.metric_id, formula=spec.formula, period=(dt.date(2026, 12, 1), dt.date(2027, 1, 1)),
                             group_by=("team",))
        decision = mg.plan_metric(world.engine._catalogue.model, request, dialect="sqlite")
        counted = world.connector.execute_query(decision.sql("sqlite"))
        self.assertEqual([(r["g3_rows"], r["g3_invalid_dates"]) for r in counted], [(2, 1), (99, 0)])  # worst share first
        with self.assertRaises(ae._Stop) as stop:  # noqa: SLF001
            world.engine._judge_dates(spec, decision.time_validation_sources[0], counted, mock.Mock(date_notes=[]))  # noqa: SLF001
        self.assertEqual(stop.exception.answer.admin_record["unreadable_rows"], "1")

    def test_a_group_beyond_the_row_limit_is_still_judged(self) -> None:
        cap = 100  # the smallest row limit the settings allow; 101 teams, the bad one comes last in any natural order
        rows = tuple(_day_row(f"T{i}", "2026-12-04", team=f"team{i:03d}") for i in range(98))
        world = self._world(*rows, _day_row("Z1", "2026-12-04", team="zz"), _day_row("Z2", "soon", team="zz"))
        for part in (world.connector, world.engine):
            sources = part._config.sources.model_copy(update={"max_rows_per_query": cap})
            part._config = part._config.model_copy(update={"sources": sources})
        spec = world.engine._catalogue.metrics[2]
        request = mg.Request(metric=spec.metric_id, formula=spec.formula, period=(dt.date(2026, 12, 1), dt.date(2027, 1, 1)),
                             group_by=("team",))
        decision = mg.plan_metric(world.engine._catalogue.model, request, dialect="sqlite")
        counted = world.connector.execute_query(decision.sql("sqlite"))
        self.assertEqual(len(counted), cap)  # the list is cut
        with self.assertRaises(ae._Stop) as stop:  # noqa: SLF001
            world.engine._judge_dates(spec, decision.time_validation_sources[0], counted, mock.Mock(date_notes=[]))  # noqa: SLF001
        self.assertEqual(stop.exception.answer.admin_record["unreadable_rows"], "1")
        # nothing wrong in what is left of the list, but it is cut: what was left out cannot be said in full, so no number
        with self.assertRaises(ae._Stop):  # noqa: SLF001
            world.engine._judge_dates(spec, decision.time_validation_sources[0], counted[1:] + counted[1:2],  # noqa: SLF001
                                      mock.Mock(date_notes=[]))

    def test_count_share_and_number_come_from_one_statement(self) -> None:
        world = self._world()
        real, seen = world.connector.execute_query, []

        def writing(sql: str, *args: object) -> list:
            found = real(sql, *args)
            if not seen:  # someone changes a date right after: nothing is read a second time, and nobody was made to wait
                writer = sqlite3.connect(world.db, timeout=0)
                writer.execute("UPDATE obs SET day = 'soon' WHERE row_id = 'R1'")
                writer.commit()
                writer.close()
            seen.append(sql)
            return found

        world.connector.execute_query = writing  # type: ignore[method-assign]
        out = world.ask(_DECEMBER)
        self.assertEqual((out.message_id, out.text, out.labels), (None, "Answered contacts: 15 contacts", ()))
        self.assertEqual(len(seen), 1, seen)

    def test_a_last_value_needs_a_snapshot_of_the_source(self) -> None:
        world = self._world(last_value=True)
        out = world.ask(_DECEMBER)  # a rollback-journal file has no snapshot reading: refused, its setting is not touched
        self.assertEqual((out.message_id, out.text), (mg.MSG_CANNOT_PLAN, ""))
        self.assertIn("obs.day", out.message)
        self.assertEqual(sqlite3.connect(world.db).execute("PRAGMA journal_mode").fetchone()[0], "delete")
        world = self._world(last_value=True, journal="wal")
        real, seen = world.connector.execute_query, []

        def writing(sql: str, *args: object) -> list:
            found = real(sql, *args)
            if not seen:  # WAL: the writer goes ahead, the reader keeps the state it started with
                writer = sqlite3.connect(world.db, timeout=0)
                writer.execute("UPDATE obs SET day = 'soon' WHERE row_id = 'R1'")
                writer.commit()
                writer.close()
                seen.append("written")
            return found

        world.connector.execute_query = writing  # type: ignore[method-assign]
        out = world.ask(_DECEMBER)
        self.assertEqual((seen, out.message_id, out.text), (["written"], None, "Answered contacts: 15 contacts"))


class FirstLastTieTests(unittest.TestCase):
    """Two observations of one object at the same moment are never added up as its "last value"."""

    def test_the_same_moment_written_two_ways_is_refused(self) -> None:
        rows = (_day_row("A", "2026-12-05 12:00:00.1", answered=10), _day_row("A", "2026-12-05 12:00:00.1000000", answered=20))
        out = World(self, day_form="ymd_dash", rows=rows, last_value=True, journal="wal").ask(_DECEMBER)
        self.assertEqual((out.message_id, out.text), (mg.MSG_CANNOT_PLAN, ""))
        self.assertIn(get_message("MSG-GRD-WHY-semi"), out.message)
        self.assertIn("(obs.day: 1)", out.message)

    def test_two_moments_a_tenth_apart_are_answered(self) -> None:
        rows = (_day_row("A", "2026-12-05 12:00:00.1", answered=10), _day_row("A", "2026-12-05 12:00:00.2", answered=20))
        out = World(self, day_form="ymd_dash", rows=rows, last_value=True, journal="wal").ask(_DECEMBER)
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 35 contacts"))  # R1 10, R2 5, A 20


class CacheSettingTests(unittest.TestCase):
    """A stored answer is served only under the settings and the answer model it was made with."""

    @staticmethod
    def _set(world: World, section: str, key: str, value: object) -> None:
        config = world.engine._config
        changed = getattr(config, section).model_copy(update={key: value})
        world.engine._config = config.model_copy(update={section: changed})

    def test_a_stricter_date_share_drops_the_cached_number(self) -> None:
        _with_date_texts(self)
        world = World(self, day_form="ymd_dash", rows=(*_GOOD_DAYS, _day_row("B1", "soon")))
        self.assertEqual(world.ask(_DECEMBER).text, "Answered contacts: 33 contacts")
        self._set(world, "answer", "max_unreadable_date_share", 0.0)
        self.assertEqual(world.ask(_DECEMBER).message_id, mg.MSG_CANNOT_PLAN)

    def test_every_setting_is_part_of_the_cache_identity(self) -> None:
        world = World(self)
        config = world.engine._config
        covered = {f"{section}.{key}" for section, values in config.to_dict().items() for key in values}
        self.assertEqual(covered, ConfigService().schema_keys)  # the identity hashes all of to_dict(): nothing is left out
        world.ask("What is AHT?")
        runs = len(world.sql)
        world.ask("What is AHT?")
        self.assertEqual(len(world.sql), runs)  # unchanged settings: the stored answer
        for section, key, value in (("answer", "max_unreadable_date_share", 0.5), ("verifier", "display_decimals", 3),
                                    ("auto_build", "date_text_min_year", 1950)):
            with self.subTest(setting=f"{section}.{key}"):
                before = len(world.sql)
                self._set(world, section, key, value)
                world.ask("What is AHT?")
                self.assertGreater(len(world.sql), before)

    def test_a_changed_answer_model_drops_the_cached_number(self) -> None:
        world = World(self)
        world.ask("What is AHT?")
        runs = len(world.sql)
        catalogue = world.engine._catalogue
        tables = tuple(dataclasses.replace(t, label="other") for t in catalogue.model.tables)  # as after an admin's new choice
        world.engine._catalogue = dataclasses.replace(catalogue, model=dataclasses.replace(catalogue.model, tables=tables))
        world.ask("What is AHT?")
        self.assertGreater(len(world.sql), runs)


class AssertionTests(unittest.TestCase):
    def test_unit_per_assertion(self) -> None:
        seconds = _claim(Decimal("82"), "seconds")
        self.assertTrue(_verify("82 seconds", seconds))
        for draft in ("82 minutes", "82 hours", "82k seconds", "82 thousand", "$82"):
            self.assertFalse(_verify(draft, seconds), draft)
        self.assertFalse(_verify("4 calls", _claim(4, "tickets")))
        self.assertTrue(_verify("4 tickets", _claim(4, "tickets")))

    def test_period_per_assertion(self) -> None:
        claim = _claim(period=("2026-12-01", "2027-01-01"))
        self.assertTrue(_verify("4 in December", claim))
        self.assertTrue(_verify("4 from 2026-12-01 to 2026-12-31", claim))
        for draft in ("4 in November", "4 last month", "4 today", "4 on 2026-11-30", "4 in Q3"):
            self.assertFalse(_verify(draft, claim), draft)
        self.assertFalse(_verify("4 in December", _claim()))

    def test_filter_per_assertion(self) -> None:
        claim = _claim(filters=(("team", "Tier1"),))
        self.assertTrue(_verify("4 tickets for Tier1", claim, known_values=("Tier1", "Tier2")))
        for draft in ("4 tickets for Tier2", "4 tickets for Tier9", "4 tickets, team=Tier2"):
            self.assertFalse(_verify(draft, claim, known_values=("Tier1", "Tier2")), draft)

    def test_numbers_written_as_words(self) -> None:
        claim = _claim()
        for draft in ("4, or five", "4 and twenty-one more", "4 of a dozen", "4, half of all", "4 (\u00bd)", "4 hundred", "none of the 4"):
            self.assertFalse(_verify(draft, claim), draft)
        self.assertFalse(_verify("4, or about a couple", claim))
        service = ConfigService()
        config = service.load()
        out = av.verify("There are five.", [], settings=av.VerifierSettings.from_config(config), sensitive=build_policy(config, service))
        self.assertFalse(out.ok)


class NumberWordTests(unittest.TestCase):
    """Plain cardinals that bind exactly to the claim are accepted; every other spelling is refused."""

    def test_exact_cardinals_are_accepted(self) -> None:
        self.assertTrue(_verify("There are four.", _claim(4)))
        self.assertTrue(_verify("4 (four) contacts", _claim(4, "contacts")))
        self.assertTrue(_verify("Twenty-one", _claim(21)))
        self.assertTrue(_verify("One hundred and five tickets", _claim(105, "tickets")))
        self.assertTrue(_verify("Two thousand five hundred", _claim(2500)))
        self.assertTrue(_verify("Eighty-two seconds", _claim(Decimal("82"), "seconds")))
        self.assertTrue(_verify("Ninety percent", _claim(Decimal("0.9"), "percent")))

    def test_wrong_or_unitless_cardinals_are_refused(self) -> None:
        self.assertFalse(_verify("There are five.", _claim(4)))
        self.assertFalse(_verify("Eighty-two minutes", _claim(Decimal("82"), "seconds")))
        self.assertFalse(_verify("Ninety percent", _claim(90, "count")))
        self.assertFalse(_verify("Four hundred", _claim(4)))

    def test_ambiguous_or_malformed_words_are_refused(self) -> None:
        for draft in ("4 or one", "about a dozen", "hundreds of contacts", "4 and a half", "twenty thirty", "one one",
                      "four and five", "twenty and one", "a couple of 4", "thousand thousand", "single 4"):
            self.assertFalse(_verify(draft, _claim(4)), draft)
            self.assertFalse(_verify(draft, _claim(21)), draft)


# Own evaluation set (written by the builder, so the measured rates are optimistic).
_ENGLISH = (
    "What is AHT?", "Total sales?", "Give AHT and QA score", "Show calls for the La Liga queue", "What is the CSAT for Jose Garcia?",
    "How many tickets did the Des Moines team close?", "What does the Et Cetera policy say?", "AHT per agent for WhatsApp",
    "List the top drivers of repeat contact", "Is the service level on target?", "What is absenteeism?", "Average wait time by channel",
    "Quote the definition of adherence", "Which queue has the most abandons?", "Compare occupancy and utilisation",
    "What is the SLA for Sans Souci hotel?", "Count open cases for Van Der Berg", "Show me the retention policy", "Calls offered yesterday",
    "What is first contact resolution?",
)
_FOREIGN = (
    "Quelle est la dur\u00e9e moyenne de traitement ?", "Combien d'appels avons-nous re\u00e7us ?", "Donnez-moi le score de qualit\u00e9",
    "Quel est le taux d'abandon par canal ?", "Montrez les appels de la semaine", "\u00bfCu\u00e1l es el tiempo medio de atenci\u00f3n?",
    "\u00bfCu\u00e1ntas llamadas hubo ayer?", "Muestra las ventas por equipo", "Dame el promedio de AHT", "Cu\u00e1l es la tasa de abandono",
    "Wie hoch ist die durchschnittliche Bearbeitungszeit?", "Wie viele Anrufe gab es gestern?", "Qual \u00e9 o tempo m\u00e9dio de atendimento?",
    "Quante chiamate abbiamo ricevuto?", "Hoeveel gesprekken waren er gisteren?", "Ventas totales", "AHT moyen", "Nombre d'appels",
    "Liste des tickets ouverts", "Mostrar el nivel de servicio",
)


class LanguageTests(unittest.TestCase):
    def test_measured_error_rates_on_the_own_word_list(self) -> None:
        refused_english = [q for q in _ENGLISH if not ar.is_english(q)]
        accepted_foreign = [q for q in _FOREIGN if ar.is_english(q)]
        print(f"\nLANG english_refused={len(refused_english)}/{len(_ENGLISH)} {refused_english}")
        print(f"LANG foreign_accepted={len(accepted_foreign)}/{len(_FOREIGN)} {accepted_foreign}".encode("ascii", "replace").decode())
        self.assertEqual(refused_english, [])
        self.assertEqual(accepted_foreign, [])  # 100% refusal (gate bar); content-word-only phrases: BACKLOG BL-G4-02

    def test_every_foreign_question_is_refused_by_the_engine(self) -> None:
        world = World(self)
        for question in _FOREIGN:
            out = world.ask(question)
            self.assertEqual(out.text, "", question.encode("ascii", "replace"))
            self.assertIsNotNone(out.message_id, question.encode("ascii", "replace"))


if __name__ == "__main__":
    unittest.main()
