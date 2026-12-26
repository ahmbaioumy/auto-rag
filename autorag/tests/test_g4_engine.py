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
from decimal import Decimal
from unittest import mock
from pathlib import Path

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


class MemberValueScope(unittest.TestCase):
    """Member spellings in a count question must stay attached to their source column."""

    def test_fast_answer_path_does_not_apply_a_value_from_another_table(self) -> None:
        world = World(self, extra_sql=("CREATE TABLE brewery (city TEXT)",), extra_tables=("brewery",))
        catalogue = world.engine._catalogue  # noqa: SLF001
        model = dataclasses.replace(catalogue.model, tables=(*catalogue.model.tables, mg.Table("brewery", ("city",))),
                                    dimensions=(*catalogue.model.dimensions,
                                                mg.Dimension("brewery.city", "brewery", "city", "text")))
        world.engine._catalogue = dataclasses.replace(catalogue, model=model,
                                                       members=(*catalogue.members, ("brewery.city", "Sacramento")))

        out = world.ask("What was AHT in Sacramento?")

        self.assertEqual(out.message_id, "PLAN-SAY-VALUE-AMBIGUOUS")
        self.assertEqual(world.sql, [])

    def test_answer_scope_names_the_filter_it_used(self) -> None:
        out = World(self).ask("What was AHT for Tier1?")

        self.assertIn("Tier1", out.scope)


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
                 teams: bool = False,
                 dimension_aliases: dict[str, tuple[str, ...]] | None = None, extra_sql: tuple[str, ...] = (),
                 extra_tables: tuple[str, ...] = ()) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.db = root / "facts.sqlite"
        service = ConfigService()
        config = service.load()
        db = self.db
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE obs (row_id TEXT, day TEXT, team TEXT, answered INTEGER, talk INTEGER, points INTEGER, possible INTEGER)")
        conn.executemany("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [("R1", "2026-12-02", "Tier1", 10, 900, 80, 100), ("R2", "2026-12-03", "Tier2", 5, 330, 46, 50), *rows])
        if customer:  # BL-G5-14 gate test: a customer column next to the normal ones, tagged customer data below
            conn.execute("ALTER TABLE obs ADD COLUMN customer_name TEXT")
            conn.execute("UPDATE obs SET customer_name = 'Cora Nilsen'")
        if teams:  # a parent table for the team column, so a filter goes over a link whose rows are counted with each query
            conn.execute("CREATE TABLE team_ref (team TEXT)")
            conn.executemany("INSERT INTO team_ref VALUES (?)", [("Tier1",), ("Tier2",)])
        for statement in extra_sql:  # n9: a second fact table of a test (its name also goes in extra_tables)
            conn.execute(statement)
        conn.commit()
        conn.close()
        self.policy = Policy()
        self.policy.change(rules=(*self.policy.state.rules,
                                  *(pg.Rule("analyst", f"src/{table}", pg.Effect.ALLOW) for table in extra_tables)))
        if teams:
            self.policy.change(rules=(*self.policy.state.rules, pg.Rule("analyst", "src/team_ref", pg.Effect.ALLOW)))
        if customer:
            self.policy.change(sensitivity={"src/obs/customer_name": "contact_data"})
        self.audit = AuditStore(root / "audit.sqlite")
        self.egress = EgressGuard.from_config(config, config_service=service, audit_db_path=root / "egress.sqlite",
                                              last_block_path=root / "block.json")
        self.connector = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=("obs", *(("team_ref",) if teams else ()), *extra_tables), config_service=service, audit_store=self.audit,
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
                                  mask_enabled=config.get("privacy.mask_customer_data") if mask is None else mask)
        self.entry = Entrypoint(self.gate, self.store)
        columns = ("answered", "talk", "points", "possible")
        model = mg.Model(
            tables=(mg.Table("obs", ("row_id",), time_column="day", time_unit="day", label="observation", completeness=completeness),),
            measures=tuple(mg.Measure(n, "obs", n, column_type=kind, additivity="additive") for n in columns),
            dimensions=(mg.Dimension("team", "obs", "team", column_type="nvarchar"),), links=(), time_units=("day",),
        )
        if teams:
            model = dataclasses.replace(
                model, tables=(*model.tables, mg.Table("team_ref", ("team",))),
                dimensions=(mg.Dimension("team", "team_ref", "team", column_type="nvarchar"),),
                links=(mg.Link("obs", "team", "team_ref", "team", accepted=True, coverage=True),))
        metrics = (mb.MetricSpec("AHT", "v", "talk / answered", None, ("AHT",), "seconds", "Average handle time"),
                   mb.MetricSpec("QA", "v", "points / possible", None, ("QA score",), "percent", "QA score"),
                   mb.MetricSpec("ANSWERED", "v", "SUM(answered)", None, ("answered contacts",), "contacts", "Answered contacts"),
                   *extra_metrics)
        catalogue = ae.Catalogue(metrics=metrics, model=model, parameters={"concurrency": 1}, pack_id="p", pack_version="1", source_id="src",
                                   dimension_values=values, glossary_terms=glossary, dimension_aliases=dimension_aliases or {}, hidden_names=hidden,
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


_GOALS_SQL = ("CREATE TABLE goals (goal_id TEXT, day TEXT, target INTEGER)",)


def _with_goals(world: World) -> None:
    """n9: a second fact table (goals) and a ratio over both tables: answered contacts per target."""
    catalogue = world.engine._catalogue
    model = dataclasses.replace(
        catalogue.model,
        tables=(*catalogue.model.tables, mg.Table("goals", ("goal_id",), time_column="day", time_unit="day", label="goal")),
        measures=(*catalogue.model.measures, mg.Measure("target", "goals", "target", column_type="int", additivity="additive")))
    metric = mb.MetricSpec("ATTAIN", "v", "SUM(answered) / SUM(target)", None, ("attainment",), "percent", "Attainment")
    world.engine._catalogue = dataclasses.replace(catalogue, model=model, metrics=(*catalogue.metrics, metric))


def _with_balances(world: World) -> None:
    """n9: a stock measure (balance per account, the last value of the period) in its own table."""
    catalogue = world.engine._catalogue
    table = mg.Table("bal", ("account_id", "day"), time_column="day", time_unit="day", label="balance", entity_columns=("account_id",))
    model = dataclasses.replace(
        catalogue.model, tables=(*catalogue.model.tables, table),
        measures=(*catalogue.model.measures, mg.Measure("balance", "bal", "balance", column_type="real", additivity="semi_additive:last")))
    metric = mb.MetricSpec("BAL", "v", "SUM(balance)", None, ("balance",), "", "Balance")
    world.engine._catalogue = dataclasses.replace(catalogue, model=model, metrics=(*catalogue.metrics, metric))


_BAL_SQL = ("CREATE TABLE bal (account_id TEXT, day TEXT, balance REAL)",)


class EndToEndTests(unittest.TestCase):
    def test_breakdown_collapses_raw_spellings_and_uses_weighted_ratio_parts(self) -> None:
        world = World(self, values=("Tier1", "TIER1", "Tier1 ", "Tier2"),
                      rows=(("R3", "2026-12-04", "TIER1", 10, 100, 0, 0),
                            ("R4", "2026-12-05", "Tier1 ", 20, 10, 0, 0)))
        out = world.ask("Show AHT by team")
        self.assertEqual((out.message_id, out.text), (None, "Tier1: 25.25 seconds\nTier2: 66.00 seconds"))

    def test_n10_e_two_measures_in_one_breakdown_name_measure_and_group(self) -> None:
        # before n10 each line carried only the group ("Tier1: ..." twice), so a number could not be told to its measure
        world = World(self)
        out = world.ask("Show AHT and QA score by team")
        self.assertIsNone(out.message_id, out.answer_notes)
        self.assertEqual(sorted(out.text.splitlines()),
                         ["Average handle time - Tier1: 90.00 seconds", "Average handle time - Tier2: 66.00 seconds",
                          "QA score - Tier1: 80.00%", "QA score - Tier2: 92.00%"])
        self.assertEqual(len(set(out.evidence)), 2)  # one certificate per measure

    def test_a_company_column_named_value_is_shown_as_the_group_not_as_the_figure(self) -> None:
        # the query's figure is also called "value": the whole answer path has to take the group name from the plan
        world = World(self)
        conn = sqlite3.connect(world.db)
        conn.execute("ALTER TABLE obs ADD COLUMN value TEXT")
        conn.execute("UPDATE obs SET value = CASE row_id WHEN 'R1' THEN 'North' ELSE 'South' END")
        conn.commit()
        conn.close()
        catalogue = world.engine._catalogue
        model = dataclasses.replace(catalogue.model, dimensions=(mg.Dimension("value", "obs", "value", column_type="nvarchar"),))
        world.engine._catalogue = dataclasses.replace(catalogue, model=model, dimension_values=("North", "South"),
                                                      members=(("value", "North"), ("value", "South")))
        out = world.ask("Show AHT by value")
        self.assertEqual((out.message_id, out.text), (None, "North: 90.00 seconds\nSouth: 66.00 seconds"))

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
            self.assertEqual((out.text, out.message_id), ("", ae.MSG_NOTHING_FOUND), question)
            self.assertNotIn("AHT", out.message)
        self.assertEqual(world.sql, [])

    def test_a_column_without_rights_is_refused_before_any_query(self) -> None:
        world = World(self)  # ann may read the table, but not one column the measure needs
        world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))
        out = world.ask("What is AHT?")
        self.assertEqual((out.text, out.message_id), ("", ae.MSG_NOTHING_FOUND))  # T7: a forbidden measure looks like an unknown one
        self.assertEqual(world.sql, [])  # refused before reading, not only withheld afterwards

    def test_n9_8_rights_come_before_every_extra_query_and_an_empty_forbidden_table_answers_the_same(self) -> None:
        # a user without rights on the measure's table: no member read, no latest-day query, and the same answer whether the
        # table holds rows or none (before n9: the latest-day query ran first; an empty table gave MSG-SEM-01, a filled one ACC-01)
        answers = []
        for empty in (False, True):
            world = World(self)
            if empty:
                conn = sqlite3.connect(world.db)
                conn.execute("DELETE FROM obs")
                conn.commit()
                conn.close()
            readers: list[str] = []
            members = world.engine._catalogue.members
            world.engine._catalogue = dataclasses.replace(
                world.engine._catalogue, member_reader=lambda principal: (readers.append(principal), members)[1])
            out = world.engine.answer("What is the latest AHT?", "eve")
            answers.append((out.text, out.message_id))
            self.assertEqual((world.sql, readers), ([], []), empty)
        self.assertEqual(answers, [("", ae.MSG_NOTHING_FOUND), ("", ae.MSG_NOTHING_FOUND)])

    def test_a_long_list_of_names_in_a_note_is_cut(self) -> None:
        names = tuple(f"Team{i:02d}" for i in range(30))
        rows = tuple((f"G{i}", "2026-12-02", name, 1, 10, 1, 1) for i, name in enumerate(names))
        world = World(self, rows=rows, values=("Tier1", "Tier2", *names))
        out = world.ask("answered contacts by team", period=(dt.date(2026, 12, 2), dt.date(2026, 12, 4)))
        note = next(note for note in out.answer_notes if note.kind == "partial_groups")
        limit = world.engine._service.engine_setting("answer", "note_name_limit")  # noqa: SLF001
        shown = dict(note.values)["groups"]
        self.assertEqual(shown.count("Team") + shown.count("Tier"), limit)
        self.assertTrue(shown.endswith(f"and {32 - limit} more"), shown)

    def test_n10_g_rights_come_before_any_planner_message(self) -> None:
        # the measure's column has a type the planner refuses: before n10 a user without rights got that planner message
        # (MSG-SEM-08), so a forbidden measure could be told apart from one that does not exist
        world = World(self, kind="moneyish")
        denied = world.engine.answer("What is AHT?", "eve")
        self.assertEqual((denied.text, denied.message_id, world.sql), ("", ae.MSG_NOTHING_FOUND, []))
        self.assertEqual(world.ask("What is AHT?").message_id, "MSG-SEM-08")  # a user with rights still gets the planner's reason

    def test_n10_h_a_waiting_measure_is_named_only_to_a_user_with_rights_on_its_tables(self) -> None:
        # before n10 everybody asking "payroll" was told it waits for confirmation, while an unknown word got another reply
        world = World(self)
        world.engine._catalogue = dataclasses.replace(world.engine._catalogue,
                                                      pending_terms=(("payroll", "Payroll", ("src/secret",)),))
        hidden, unknown = world.ask("What is payroll?"), world.ask("What is zorble?")
        # the list is ordered by likeness to the typed word: the SAME word without the waiting term must give the same reply
        plain = World(self).ask("What is payroll?")
        self.assertEqual((hidden.message_id, hidden.message), (plain.message_id, plain.message))
        self.assertEqual(hidden.message_id, unknown.message_id)
        self.assertNotIn("Payroll", hidden.message)
        world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/secret", pg.Effect.ALLOW)))
        self.assertEqual(world.ask("What is payroll?").message_id, "MSG-KNW-04")

    def test_n11_k1_rights_on_filters_grouping_and_unknown_dependencies_come_before_the_planner(self) -> None:
        # Sol 16: team is denied. Before n11 the plans of "AHT by team" and "AHT for Tier1" were built first, so a planner message
        # (a type it refuses) could answer before the rights did
        world = World(self)
        world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/team", pg.Effect.DENY)))
        planned: list[object] = []
        real = world.engine._plans
        world.engine._plans = lambda *args, **more: planned.append(args) or real(*args, **more)  # type: ignore[method-assign]
        for question in ("Show AHT by team", "What is AHT for Tier1?"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", ae.MSG_NOTHING_FOUND), question)
        self.assertEqual((planned, world.sql), ([], []))
        # Sol 7: no dependencies (the path search reached its limit) never lets the planner answer, not even a user with rights:
        # the reply is the one for an unknown measure (before n11 the planned resources were used and MSG-SEM-08 came out)
        moneyish = World(self, kind="moneyish")
        with mock.patch.object(mb, "dependencies", return_value=None):
            out = moneyish.ask("What is AHT?")
        self.assertEqual((out.text, out.message_id, moneyish.sql), ("", ae.MSG_NOTHING_FOUND, []))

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

    def test_period_and_filter_are_applied_and_each_number_is_live(self) -> None:
        # a November row (Tier1, 5 answered, 1000 talk) lies outside December: it changes the all-dates number, not December's
        world = World(self, rows=(("R3", "2026-11-15", "Tier1", 5, 1000, 0, 10),))
        tier1 = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),))  # (900 + 1000) / (10 + 5)
        tier2 = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier2"),))  # 330 / 5
        december = world.ask("What is AHT?", period=_PERIOD)  # (900 + 330) / 15
        every = world.ask("What is AHT?")  # (900 + 330 + 1000) / 20
        self.assertEqual((tier1.text, tier2.text, december.text, every.text),
                         ("Average handle time: 126.67 seconds", "Average handle time: 66.00 seconds",
                          "Average handle time: 82.00 seconds", "Average handle time: 111.50 seconds"))
        measure_queries = [sql for sql in world.sql if " AS VALUE" in sql.upper()]
        self.assertEqual((len(measure_queries), len(world.cache)), (4, 0))  # four metric queries; ratio-row diagnostics also run live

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
        self.assertEqual(world.ask("What was AHT in November and December?").message_id, "MSG-SEM-27")  # n8: named reason
        self.assertEqual(world.ask("What is AHT excluding Tier1?").message_id, "MSG-SEM-01")
        world.engine._today = lambda: dt.date(2027, 1, 5)  # "December" is the December that has passed most recently
        self.assertEqual(world.ask("What was AHT in December?").period, ("2026-12-01", "2027-01-01"))

    def test_every_unaccounted_number_is_refused_before_sql_and_cache(self) -> None:
        refused = {"What was AHT 01/12/2026?": "MSG-SEM-01", "What was AHT 1.12.2026?": "MSG-SEM-01",
                   "What was AHT last 30 days?": "MSG-SEM-01", "What was AHT top 5?": "MSG-SEM-01",
                   "What was AHT 2026 and 2025?": "MSG-SEM-27"}  # n8: two periods have their own text
        for supplied in (False, True):
            for question, expected in refused.items():
                world = World(self)
                out = world.ask(question, **({"period": _PERIOD} if supplied else {}))
                self.assertEqual((out.text, out.message_id, world.sql, world.cache_calls),
                                 ("", expected, [], []), (question, supplied))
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

    def _assert_rest_rule_cases(self, names: tuple[str, ...]) -> None:
        for name in names:
            cases = self._REST_CASES[name]
            for question, expected in cases:
                for supplied in (False, True):
                    world = World(self)
                    out = world.ask(question, **({"period": _PERIOD} if supplied else {}))
                    self.assertEqual((out.text, out.message_id, world.sql, world.cache_calls), ("", expected, [], []),
                                     (name, question, supplied))

    def test_rest_rule_refuses_number_percent_and_range_inputs(self) -> None:
        self._assert_rest_rule_cases(("number words", "percentages", "ranges"))

    def test_rest_rule_refuses_time_plural_and_unicode_inputs(self) -> None:
        self._assert_rest_rule_cases(("times", "plural forms", "unicode variants"))

    def test_rest_rule_refuses_meaning_and_unaccounted_number_inputs(self) -> None:
        self._assert_rest_rule_cases(("meaning words", "numbers after the measure (M3, through the router)"))

    def test_rest_rule_refuses_repeated_parameter_inputs(self) -> None:
        self._assert_rest_rule_cases(("a parameter stated twice",))

    def test_rest_rule_keeps_every_recognised_question_answerable(self) -> None:
        """The other side: names, periods, members, parameters and filler signs are consumed by position, so these still answer."""
        world = World(self)
        for question, text in (("What was AHT for team=Tier1?", "Average handle time: 90.00 seconds"),
                               ("What was AHT with concurrency 1?", "Average handle time: 82.00 seconds"),
                               ("Tell me AHT, please.", "Average handle time: 82.00 seconds"),
                               ("What was AHT between 2026-12-01 and 2026-12-31?", "Average handle time: 82.00 seconds")):
            out = world.ask(question)
            self.assertEqual((out.message_id, out.text), (None, text), question)
        self.assertEqual(world.cache_calls, [])  # SQL-backed answers never read or write the answer cache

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
        measure_queries = [sql for sql in world.sql if " AS VALUE" in sql.upper()]
        self.assertEqual((len(measure_queries), len(world.cache)), (2, 0))

    def test_current_data_words_bypass_the_cache_without_a_live_flag(self) -> None:
        world = World(self)
        world.ask("What is the current AHT?")
        world.ask("What is the current AHT?")
        self.assertEqual(sum(" AS VALUE" in sql.upper() for sql in world.sql), 2)

    def test_a_checked_answer_is_never_stored_with_or_without_a_source_watermark(self) -> None:
        for marks in (None, ()):
            with self.subTest(marks=marks):
                world = World(self, teams=True)
                if marks is not None:
                    real = world.entry.prepare

                    def prepare(q: str, p: str, _real=real, _marks=marks) -> rc.AnswerHandoff:
                        got = _real(q, p)
                        identity = dataclasses.replace(got.cache_identity, source_watermarks=_marks)
                        return dataclasses.replace(got, source_watermarks=_marks, cache_identity=identity)

                    world.entry.prepare = prepare  # type: ignore[method-assign]
                filters = (mg.Filter("team", "Tier1"),)
                first, second = world.ask("What is AHT?", filters=filters), world.ask("What is AHT?", filters=filters)
                self.assertEqual((first.text, second.text), ("Average handle time: 90.00 seconds",) * 2)
                self.assertEqual((sum(" AS VALUE" in sql.upper() for sql in world.sql), len(world.cache)), (2, 0))

    def test_latest_measure_uses_the_newest_day_with_data(self) -> None:
        for word, question in (("latest", "What is latest AHT?"), ("current", "What is the current AHT?"),
                               ("now", "What is AHT now?")):
            world = World(self, rows=(("R3", "2026-12-04", "Tier1", 5, 100, 10, 20),))
            out = world.ask(question)
            self.assertEqual((out.text, out.period, out.scope),
                             ("Average handle time: 20.00 seconds", ("2026-12-04", "2026-12-05"),
                              "Filters used: none. Period used: 2026-12-04 - 2026-12-04."), word)

    def test_n9_2_latest_day_is_the_newest_day_with_a_row_for_this_measure(self) -> None:
        # the metric's own filter (answered > 6) holds only on 12-02 (talk 900); 12-03 has a row of another kind. Before n9 the
        # newest day of the whole table (12-03) was used and the answer was "no data" for the measure
        big = mb.MetricSpec("BIG_TALK", "v", "SUM(talk)", "answered > 6", ("big talk",), "seconds", "Big talk")
        out = World(self, extra_metrics=(big,)).ask("What is the latest big talk?")
        self.assertEqual((out.message_id, out.period), (None, ("2026-12-02", "2026-12-03")), out.answer_notes)
        self.assertIn("900", out.text)
        # talk is empty on the newest row (12-04): the newest day on which both parts of AHT have a value is 12-03 (330 / 5)
        empty = World(self, rows=(("R3", "2026-12-04", "Tier1", 5, None, 10, 20),)).ask("What is the latest AHT?")
        self.assertEqual((empty.message_id, empty.period, empty.text),
                         (None, ("2026-12-03", "2026-12-04"), "Average handle time: 66.00 seconds"))

    def test_n9_4_latest_day_is_never_after_today_and_later_rows_are_noted(self) -> None:
        # a row dated 2027-01-05 (after today, 2026-12-22): before n9 it was "the latest" (100 / 5 = 20.00)
        world = World(self, rows=(("R3", "2027-01-05", "Tier1", 5, 100, 10, 20),))
        out = world.ask("What is the latest AHT?")
        self.assertEqual((out.message_id, out.period, out.text),
                         (None, ("2026-12-03", "2026-12-04"), "Average handle time: 66.00 seconds"))
        self.assertTrue(any(note.kind == "rows_after_today" and note.message_id == "MSG-SEM-32" for note in out.answer_notes),
                        out.answer_notes)
        only_later = World(self)
        conn = sqlite3.connect(only_later.db)
        conn.execute("UPDATE obs SET day = '2027-01-05'")
        conn.commit()
        conn.close()
        none = only_later.ask("What is the latest AHT?")  # only rows after today: no data up to today, and the later rows noted
        self.assertEqual((none.text, none.message_id), ("", "MSG-SEM-15"))
        self.assertTrue(any(note.kind == "rows_after_today" for note in none.answer_notes), none.answer_notes)

    def test_n10_d_common_day_is_the_newest_day_with_a_value_for_every_part(self) -> None:
        # Sol: answered 10 / talk 200 on 12-10, answered 11 / talk empty on 12-11, answered empty / talk 220 on 12-12. The newest
        # day of answered is 12-11, of talk 12-12; before n10 only their minimum (12-11) was tried and the answer was "no common
        # day" (MSG-SEM-34), though both parts have a value on 12-10 (200 / 10 = 20.00)
        world = World(self, rows=(("R3", "2026-12-10", "Tier1", 10, 200, 1, 1), ("R4", "2026-12-11", "Tier1", 11, None, 1, 1),
                                  ("R5", "2026-12-12", "Tier1", None, 220, 1, 1)))
        out = world.ask("What is the latest AHT?")
        self.assertEqual((out.message_id, out.period, out.text),
                         (None, ("2026-12-10", "2026-12-11"), "Average handle time: 20.00 seconds"), out.answer_notes)

    def test_n10_f_every_stock_answer_compares_with_all_accounts_of_the_days_before(self) -> None:
        # A=100 on 12-20, B=50 on 12-21, B=55 on 12-22. Before n10 latest compared only with 12-21 (B alone: nothing missing, 55),
        # a named day was not checked at all (55) and December gave 155 from two different days, all without a note
        world = World(self, extra_sql=(*_BAL_SQL, "INSERT INTO bal VALUES ('A', '2026-12-20', 100), ('B', '2026-12-21', 50), "
                                                  "('B', '2026-12-22', 55)"), extra_tables=("bal",))
        _with_balances(world)
        for label, more in (("latest", {}), ("day", {"period": (dt.date(2026, 12, 22), dt.date(2026, 12, 23))}),
                            ("month", {"period": _PERIOD})):
            question = "What is the latest balance?" if label == "latest" else "What is balance?"
            out = world.ask(question, **more)
            # n12 F4 (changed expectation, n11 K4 gave 55 with the note): 1 of 2 missing is above the stock limit (20%): refused,
            # the reason names how many entries are missing and on which day, and the day before is offered
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), (label, out.answer_notes))
            notes = {note.kind: dict(note.values) for note in out.answer_notes}
            self.assertEqual(notes["stock_entities_missing"], {"missing": 1, "entities": 2, "day": "2026-12-22"}, label)
            self.assertEqual(notes["ask_previous_day"], {"day": "2026-12-21"}, label)
        # all accounts present on the day shown: the month answer names the day its balances belong to
        full = World(self, extra_sql=(*_BAL_SQL, "INSERT INTO bal VALUES ('A', '2026-12-20', 100), ('A', '2026-12-22', 90), "
                                                 "('B', '2026-12-22', 55)"), extra_tables=("bal",))
        _with_balances(full)
        month = full.ask("What is balance?", period=_PERIOD)
        self.assertIsNone(month.message_id, month.answer_notes)
        self.assertIn(("stock_day", "MSG-SEM-53", {"day": "2026-12-22"}),
                      [(note.kind, note.message_id, dict(note.values)) for note in month.answer_notes])

    def _two_balances(self, x_rows: str, y_rows: str) -> World:
        """n11/n12: two stock sources: balance (table bal) and balance2 (table bal2), summed as "total balance"."""
        sql = (*_BAL_SQL, f"INSERT INTO bal VALUES {x_rows}", "CREATE TABLE bal2 (account_id TEXT, day TEXT, balance2 REAL)",
               f"INSERT INTO bal2 VALUES {y_rows}")
        world = World(self, extra_sql=sql, extra_tables=("bal", "bal2"))
        _with_balances(world)
        catalogue = world.engine._catalogue
        table = mg.Table("bal2", ("account_id", "day"), time_column="day", time_unit="day", label="balance", entity_columns=("account_id",))
        model = dataclasses.replace(catalogue.model, tables=(*catalogue.model.tables, table), measures=(
            *catalogue.model.measures, mg.Measure("balance2", "bal2", "balance2", column_type="real", additivity="semi_additive:last")))
        metric = mb.MetricSpec("TOTAL_BAL", "v", "SUM(balance) + SUM(balance2)", None, ("total balance",), "", "Total balance")
        world.engine._catalogue = dataclasses.replace(catalogue, model=model, metrics=(*catalogue.metrics, metric))
        return world

    def test_n12_f2_stock_sources_with_different_own_days_are_refused_naming_both_days(self) -> None:
        # Sol join 2: X (A,21,100),(B,21,50),(B,22,55); Y (C,21,10). The shared 21-22 window kept X/A=100: 165 instead of 65,
        # while the note said A was not included. n11 K4 (Sol 11: X on 12-22, Y on 12-21) gave 150 the same way: now refused
        # with a reason naming both days (changed expectation of the n11 K4 test, ruling F2)
        for x_rows, y_rows in (("('A', '2026-12-21', 100), ('B', '2026-12-21', 50), ('B', '2026-12-22', 55)", "('C', '2026-12-21', 10)"),
                               ("('A', '2026-12-22', 100)", "('C', '2026-12-21', 50)")):
            out = self._two_balances(x_rows, y_rows).ask("What is total balance?", period=_PERIOD)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), out.answer_notes)
            note = next(note for note in out.answer_notes if note.kind == "stock_days_differ")
            self.assertEqual((note.message_id, dict(note.values)), ("MSG-SEM-45", {"first": "2026-12-21", "last": "2026-12-22"}))
        # the same own day in both sources: the number as before (A 100 + C 50)
        same = self._two_balances("('A', '2026-12-21', 100)", "('C', '2026-12-21', 50)").ask("What is total balance?", period=_PERIOD)
        self.assertIsNone(same.message_id, same.answer_notes)
        self.assertIn("150", same.text)

    def test_n12_f3_a_stock_by_a_date_column_is_refused_and_first_stock_has_no_missing_note(self) -> None:
        # Sol join 3: snapshot is a date dimension; rows (A,21,10),(A,22,20). The last row per account was chosen over the whole
        # period before grouping by date: only 22 December = 20 survived, 21 December = 10 disappeared. Now refused, also for a
        # first or average stock (no test proves their steps)
        for additivity in ("semi_additive:last", "semi_additive:first", "semi_additive:avg"):
            world = World(self, extra_sql=(*_BAL_SQL, "INSERT INTO bal VALUES ('A', '2026-12-21', 10), ('A', '2026-12-22', 20)"),
                          extra_tables=("bal",))
            _with_balances(world)
            catalogue = world.engine._catalogue
            model = dataclasses.replace(
                catalogue.model, dimensions=(*catalogue.model.dimensions, mg.Dimension("snapshot", "bal", "day", column_type="date")),
                measures=tuple(dataclasses.replace(m, additivity=additivity) if m.id == "balance" else m for m in catalogue.model.measures))
            world.engine._catalogue = dataclasses.replace(catalogue, model=model)
            out = world.ask("Show balance by snapshot", period=_PERIOD)
            if additivity == "semi_additive:avg":  # no average stock is planned at all, by a date or not: that refusal is first
                self.assertEqual((out.text, out.message_id), ("", "MSG-GRD-07"), out.answer_notes)
                plain = world.ask("What is balance?", period=_PERIOD)
                self.assertEqual((plain.text, plain.message_id), ("", "MSG-GRD-07"), plain.answer_notes)
            else:
                self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-46"), (additivity, out.answer_notes))
        # a first stock over a period: the missing-items note (about the last day) is not attached
        first = World(self, extra_sql=(*_BAL_SQL, "INSERT INTO bal VALUES ('A', '2026-12-20', 100), ('B', '2026-12-20', 50), "
                                                  "('A', '2026-12-21', 120)"), extra_tables=("bal",))
        _with_balances(first)
        catalogue = first.engine._catalogue
        first.engine._catalogue = dataclasses.replace(catalogue, model=dataclasses.replace(catalogue.model, measures=tuple(
            dataclasses.replace(m, additivity="semi_additive:first") if m.id == "balance" else m for m in catalogue.model.measures)))
        out = first.ask("What is balance?", period=_PERIOD)
        self.assertFalse(any(note.kind == "stock_entities_missing" for note in out.answer_notes), out.answer_notes)

    def test_n12_normal_stock_questions_still_answer(self) -> None:
        # one source, one day; the latest; a stock by group (branch): every one still gives its number
        sql = ("CREATE TABLE bal (account_id TEXT, day TEXT, branch TEXT, balance REAL)",
               "INSERT INTO bal VALUES ('A', '2026-12-21', 'North', 100), ('B', '2026-12-21', 'South', 50), "
               "('A', '2026-12-22', 'North', 120), ('B', '2026-12-22', 'South', 60)")
        world = World(self, extra_sql=sql, extra_tables=("bal",))
        _with_balances(world)
        catalogue = world.engine._catalogue
        model = dataclasses.replace(catalogue.model, dimensions=(
            *catalogue.model.dimensions, mg.Dimension("branch", "bal", "branch", column_type="nvarchar")))
        world.engine._catalogue = dataclasses.replace(catalogue, model=model, members=(
            *catalogue.members, ("branch", "North"), ("branch", "South")),
            dimension_values=(*catalogue.dimension_values, "North", "South"))
        day = world.ask("What is balance?", period=(dt.date(2026, 12, 21), dt.date(2026, 12, 22)))
        self.assertEqual(day.message_id, None, day.answer_notes)
        self.assertIn("150", day.text)
        latest = world.ask("What is the latest balance?")
        self.assertEqual(latest.message_id, None, latest.answer_notes)
        self.assertIn("180", latest.text)
        grouped = world.ask("Show balance by branch", period=(dt.date(2026, 12, 22), dt.date(2026, 12, 23)))
        self.assertEqual(grouped.message_id, None, grouped.answer_notes)
        self.assertIn("120", grouped.text)
        self.assertIn("60", grouped.text)

    def test_n12_f4_the_stock_limit_is_one_fifth_of_the_items(self) -> None:
        # a half-loaded day looks like a collapse of the stock: answer.stock_missing_refuse_share is 0.2. 1 of 10 missing and 1 of
        # 5 (exactly at the limit) give the number with the note; 1 of 2 is refused (test_n10_f, test_join3_pages)
        for count, total in ((1, 10), (1, 5)):
            rows = ", ".join([f"('A{n}', '2026-12-21', 10)" for n in range(total)] +
                             [f"('A{n}', '2026-12-22', 10)" for n in range(total - count)])
            world = World(self, extra_sql=(*_BAL_SQL, f"INSERT INTO bal VALUES {rows}"), extra_tables=("bal",))
            _with_balances(world)
            out = world.ask("What is the latest balance?")
            self.assertIsNone(out.message_id, (total, out.answer_notes))
            self.assertIn(str(10 * (total - count)), out.text)
            note = next(note for note in out.answer_notes if note.kind == "stock_entities_missing")
            self.assertEqual(dict(note.values), {"missing": count, "entities": total, "day": "2026-12-22"})

    def test_n9_3_latest_stock_notes_accounts_without_a_row_on_the_newest_day(self) -> None:
        # A=100, B=50 and C=10 on 12-21; the 12-22 load so far has only B=55. Before n9 "latest balance" was 55 for 2026-12-22
        # without a note. n11 K4 (changed): 2 of 3 accounts missing is above the stock limit (50%, before n11 1 of 2 above 5%):
        # no number, the day and the counts are named and the day before is offered
        world = World(self, extra_sql=(*_BAL_SQL, "INSERT INTO bal VALUES ('A', '2026-12-21', 100), ('B', '2026-12-21', 50), "
                                                  "('C', '2026-12-21', 10), ('B', '2026-12-22', 55)"), extra_tables=("bal",))
        _with_balances(world)
        out = world.ask("What is the latest balance?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), out.answer_notes)
        notes = {note.kind: (note.message_id, dict(note.values)) for note in out.answer_notes}
        self.assertEqual(notes["stock_entities_missing"], ("MSG-SEM-35", {"missing": 2, "entities": 3, "day": "2026-12-22"}))
        self.assertEqual(notes["ask_previous_day"], ("MSG-SEM-36", {"day": "2026-12-21"}))
        self.assertNotIn("A", [value for _, values in notes.values() for value in values.values()])  # counts only, no names
        # 1 of 21 accounts missing (under the limit): the number is shown with the note
        rows = ", ".join([f"('A{n}', '2026-12-21', 10)" for n in range(21)] + [f"('A{n}', '2026-12-22', 10)" for n in range(20)])
        small = World(self, extra_sql=(*_BAL_SQL, f"INSERT INTO bal VALUES {rows}"), extra_tables=("bal",))
        _with_balances(small)
        shown = small.ask("What is the latest balance?")
        self.assertEqual((shown.message_id, shown.period), (None, ("2026-12-22", "2026-12-23")))
        note = next(note for note in shown.answer_notes if note.kind == "stock_entities_missing")
        self.assertEqual(dict(note.values), {"missing": 1, "entities": 21, "day": "2026-12-22"})

    def test_today_is_calendar_day_and_names_latest_data_day_when_empty(self) -> None:
        world = World(self)
        out = world.ask("What is AHT today?")
        self.assertEqual((out.message_id, out.period), ("MSG-SEM-15", ("2026-12-22", "2026-12-23")))
        note = next(note for note in out.answer_notes if note.kind == "latest_available_day")
        self.assertEqual((note.message_id, dict(note.values)),
                         ("MSG-SEM-26", {"requested_day": "2026-12-22", "latest_day": "2026-12-03"}))
        today = World(self, rows=(("R3", "2026-12-22", "Tier1", 5, 100, 10, 20),))
        out = today.ask("What is AHT today?")
        self.assertEqual((out.text, out.period), ("Average handle time: 20.00 seconds", ("2026-12-22", "2026-12-23")))

    def test_n9_6_today_over_two_fact_tables_with_rows_today_is_answered_not_no_data(self) -> None:
        # before n9 the today check could not read two fact tables and said "no data" (MSG-SEM-15) although both have rows today
        world = World(self, rows=(("R3", "2026-12-22", "Tier1", 5, 100, 10, 20),),
                      extra_sql=(*_GOALS_SQL, "INSERT INTO goals VALUES ('G1', '2026-12-03', 40), ('G2', '2026-12-22', 10)"),
                      extra_tables=("goals",))
        _with_goals(world)
        out = world.ask("What is attainment today?")
        self.assertEqual((out.message_id, out.period, out.text), (None, ("2026-12-22", "2026-12-23"), "Attainment: 50.00%"),
                         world.sql)
        empty = World(self, extra_sql=(*_GOALS_SQL, "INSERT INTO goals VALUES ('G1', '2026-12-03', 40)"), extra_tables=("goals",))
        _with_goals(empty)
        none = empty.ask("What is attainment today?")  # no row today in either table: no data, and the latest day is named
        self.assertEqual((none.message_id, none.period), ("MSG-SEM-15", ("2026-12-22", "2026-12-23")))
        note = next(note for note in none.answer_notes if note.kind == "latest_available_day")
        self.assertEqual(dict(note.values), {"requested_day": "2026-12-22", "latest_day": "2026-12-03"})

    def test_partial_period_names_visible_data_range_without_claiming_completeness(self) -> None:
        world = World(self)
        out = world.ask("What is AHT in December 2026?")
        self.assertEqual(out.period, ("2026-12-01", "2027-01-01"))
        note = next(note for note in out.answer_notes if note.kind == "partial_data_range")
        self.assertEqual((note.message_id, dict(note.values)), ("MSG-SEM-19", {"start": "2026-12-02", "end": "2026-12-03"}))
        self.assertEqual(sum(note.kind == "completeness_unconfirmed" for note in out.answer_notes), 1)

    def test_n10_b_empty_inputs_of_any_formula_are_counted(self) -> None:
        # answered is empty in 1 of 3 rows (33%, above the 5% setting): before n10 "15 contacts" was shown without a word
        # n11 K5 (changed expectation): a SUM gives the number with the count of empty entries (before n11: refused above 5%)
        out = World(self, rows=(("R3", "2026-12-04", "Tier1", None, 100, 10, 20),)).ask("Give answered contacts")
        self.assertEqual((out.text, out.message_id), ("Answered contacts: 15 contacts", None))
        note = next(note for note in out.answer_notes if note.kind == "input_empty_rows")
        self.assertEqual((note.message_id, dict(note.values)), ("MSG-SEM-52", {"empty": 1, "total": 3}))
        # 1 of 33 rows empty (3%, under the setting): the number with the note
        rows = (*((f"R{n}", "2026-12-04", "Tier1", 1, 100, 10, 20) for n in range(3, 33)), ("R99", "2026-12-04", "Tier1", None, 1, 1, 1))
        shown = World(self, rows=rows).ask("Give answered contacts")
        self.assertEqual((shown.message_id, shown.text), (None, "Answered contacts: 45 contacts"))
        self.assertEqual(dict(next(n for n in shown.answer_notes if n.kind == "input_empty_rows").values), {"empty": 1, "total": 33})
        # n11 K5 (changed expectation): COUNT has no empty-entry rule, so COUNT over empty entries is 0 (n10 said no data)
        counted = mb.MetricSpec("ANSWER_ROWS", "v", "COUNT(answered)", None, ("answer rows",), "rows", "Answer rows")
        world = World(self, rows=(("R3", "2026-11-10", "Tier1", None, 1, 1, 1), ("R4", "2026-11-11", "Tier1", None, 1, 1, 1)),
                      extra_metrics=(counted,))
        empty = world.ask("What was answer rows in November 2026?")
        self.assertIsNone(empty.message_id, empty.answer_notes)
        self.assertIn("0", empty.text)

    def test_n12_f1_a_refusal_with_data_notes_keeps_its_column_paths(self) -> None:
        # Sol join 1: AHT is refused with the count of one empty talk entry. Before n12 the refusal kept only the table path, so
        # after talk was denied (table still allowed) the saved refusal and its count were still shown
        from autorag import app_main

        world = World(self, rows=(("R3", "2026-12-04", "Tier1", 5, None, 1, 1),))
        answers = app_main.Answers(world.engine, None, world.gate)
        out = answers.ask("ann", "c1", "What is AHT?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), out.answer_notes)
        self.assertTrue(out.answer_notes)
        self.assertTrue({"src/obs/talk", "src/obs/answered"} <= set(out.resources), out.resources)
        shown = {"release_id": out.release_id, "text": out.message, "note_texts": out.note_texts}
        self.assertTrue(answers.can_release("ann", shown))
        world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))
        self.assertFalse(answers.can_release("ann", shown))

    def test_n11_k5_empty_entries_count_avg_and_all_empty(self) -> None:
        # Sol 14: talk is empty on 1 of 3 rows. Before n11 COUNT(talk) and AVG(talk) were refused (1 of 3 above the 5% limit);
        # COUNT has no empty-entry rule at all (2 is right), AVG gives the number with the count, only all empty is no data
        extra = (mb.MetricSpec("TALK_AVG", "v", "AVG(talk)", None, ("average talk",), "seconds", "Average talk"),
                 mb.MetricSpec("TALK_COUNT", "v", "COUNT(talk)", None, ("talk count",), "contacts", "Talk count"))
        world = World(self, rows=(("R3", "2026-12-04", "Tier1", 5, None, 1, 1),), extra_metrics=extra)
        counted = world.ask("What is talk count?")
        self.assertIsNone(counted.message_id, counted.answer_notes)
        self.assertIn("2", counted.text)
        self.assertFalse(any(note.kind == "input_empty_rows" for note in counted.answer_notes), counted.answer_notes)
        average = world.ask("What is average talk?")
        self.assertIsNone(average.message_id, average.answer_notes)
        self.assertIn("615", average.text)
        note = next(note for note in average.answer_notes if note.kind == "input_empty_rows")
        self.assertEqual(dict(note.values), {"empty": 1, "total": 3})
        empty = World(self, extra_metrics=extra)
        conn = sqlite3.connect(empty.db)
        conn.execute("UPDATE obs SET talk = NULL")
        conn.commit()
        conn.close()
        self.assertEqual(empty.ask("What is average talk?").message_id, "MSG-SEM-15")

    def test_n10_a_only_rows_up_to_today_count_for_every_period(self) -> None:
        # today is 2026-12-22. A row dated 2026-12-30 (answered 7) was counted in "December 2026" before n10: 22 instead of 15
        world = World(self, rows=(("R3", "2026-12-30", "Tier1", 7, 700, 1, 1), ("R4", "2027-01-05", "Tier1", 3, 300, 1, 1)))
        out = world.ask("What is answered contacts in December 2026?")
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 15 contacts"), out.answer_notes)
        note = next(note for note in out.answer_notes if note.kind == "period_not_over")
        self.assertEqual((note.message_id, dict(note.values)),
                         ("MSG-SEM-50", {"start": "2026-12-01", "end": "2026-12-31", "last_day": "2026-12-03"}))
        # a period that has not started yet: refused with that reason, never the 3 dated 2027-01-05
        future = world.ask("What is answered contacts in January 2027?")
        self.assertEqual((future.text, future.message_id), ("", "MSG-SEM-01"))
        self.assertEqual([note.kind for note in future.answer_notes], ["period_in_future"])
        self.assertEqual(future.answer_notes[0].message_id, "MSG-SEM-51")
        # all dates: the later rows are not counted either, and they are noted
        every = world.ask("Give answered contacts")
        self.assertEqual(every.text, "Answered contacts: 15 contacts")
        self.assertTrue(any(note.kind == "rows_after_today" for note in every.answer_notes), every.answer_notes)

    def test_n11_k2_an_undated_part_never_lets_rows_after_today_into_the_number(self) -> None:
        # Sol 10: answered 90 dated 2026-12-23 (after today) next to an undated target. Before n11 the undated part made the
        # all-dates answer skip today's boundary, so 15 + 90 = 105 answered contacts were counted against the target
        def undated(world: World) -> None:
            catalogue = world.engine._catalogue
            model = dataclasses.replace(
                catalogue.model, tables=(*catalogue.model.tables, mg.Table("goals", ("goal_id",), label="goal")),
                measures=(*catalogue.model.measures, mg.Measure("target", "goals", "target", column_type="int", additivity="additive")))
            metric = mb.MetricSpec("ATTAIN", "v", "SUM(answered) / SUM(target)", None, ("attainment",), "percent", "Attainment")
            world.engine._catalogue = dataclasses.replace(catalogue, model=model, metrics=(*catalogue.metrics, metric))

        goals = ("CREATE TABLE goals (goal_id TEXT, target INTEGER)", "INSERT INTO goals VALUES ('G1', 30)")
        later = World(self, rows=(("R3", "2026-12-23", "Tier1", 90, 100, 1, 1),), extra_sql=goals, extra_tables=("goals",))
        undated(later)
        out = later.ask("What is attainment?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), out.answer_notes)
        self.assertEqual({note.kind for note in out.answer_notes}, {"rows_after_today", "undated_part"})
        # no rows after today: the number, and the undated part is named as counted in full
        clean = World(self, extra_sql=goals, extra_tables=("goals",))
        undated(clean)
        out = clean.ask("What is attainment?")
        self.assertIsNone(out.message_id, out.answer_notes)
        note = next(note for note in out.answer_notes if note.kind == "undated_part")
        self.assertEqual(note.message_id, "MSG-SEM-58")
        self.assertIn("target", dict(note.values)["part"].casefold())

    def test_n10_c_range_notes_describe_each_part_and_each_shown_group(self) -> None:
        # obs has rows on 12-02 and 12-03, goals on 12-20 and 12-21. Before n10 the note intersected both: "12-20 to 12-03"
        world = World(self, extra_sql=(*_GOALS_SQL, "INSERT INTO goals VALUES ('G1', '2026-12-20', 40), ('G2', '2026-12-21', 10)"),
                      extra_tables=("goals",))
        _with_goals(world)
        out = world.ask("What is attainment?", period=(dt.date(2026, 12, 1), dt.date(2026, 12, 22)))
        self.assertFalse(any(note.kind == "partial_data_range" for note in out.answer_notes), out.answer_notes)
        parts = sorted(dict(note.values)["start"] + ".." + dict(note.values)["end"]
                       for note in out.answer_notes if note.kind == "partial_data_range_part")
        self.assertEqual(parts, ["2026-12-02..2026-12-03", "2026-12-20..2026-12-21"])
        # a breakdown: Tier1 has rows only on 12-02, Tier2 from 12-01 to 12-21: only Tier1 is named
        grouped = World(self, rows=(("R3", "2026-12-01", "Tier2", 5, 100, 10, 20), ("R4", "2026-12-21", "Tier2", 5, 100, 10, 20)))
        by_team = grouped.ask("Show AHT by team", period=(dt.date(2026, 12, 1), dt.date(2026, 12, 22)))
        self.assertIsNone(by_team.message_id, by_team.answer_notes)
        note = next(note for note in by_team.answer_notes if note.kind == "partial_groups")
        self.assertEqual((note.message_id, dict(note.values)), ("MSG-SEM-56", {"groups": "Tier1"}))

    def test_n11_k3_the_group_range_probe_reads_only_the_shown_groups(self) -> None:
        # Sol 3/17: before n11 the range of every group of the table was read (a full grouped scan; under the row cap another
        # group than the shown one could come back). Now the shown groups' own keys filter the probe
        world = World(self, rows=(("R3", "2026-12-01", "Tier2", 5, 100, 10, 20), ("R4", "2026-12-21", "Tier2", 5, 100, 10, 20)))
        out = world.ask("Show AHT by team", period=(dt.date(2026, 12, 1), dt.date(2026, 12, 22)))
        self.assertIsNone(out.message_id, out.answer_notes)
        probe = [sql for sql in world.sql if "MIN(" in sql.upper() and "GROUP BY" in sql.upper()]
        self.assertEqual(len(probe), 1, world.sql)
        self.assertIn(" IN (", probe[0].upper())
        self.assertTrue("'Tier1'" in probe[0] and "'Tier2'" in probe[0], probe[0])
        note = next(note for note in out.answer_notes if note.kind == "partial_groups")
        self.assertEqual(dict(note.values), {"groups": "Tier1"})

    def test_n9_5_partial_period_uses_the_filters_of_the_number(self) -> None:
        # Tier2 has rows from 12-01 to 12-31, Tier1 only on 12-02: the Tier1 December figure covers one day. Before n9 the range
        # was read over the whole table (12-01 to 12-31) and no partial-period note was given
        world = World(self, rows=(("R3", "2026-12-01", "Tier2", 5, 100, 10, 20), ("R4", "2026-12-31", "Tier2", 5, 100, 10, 20)))
        out = world.ask("What is AHT in December 2026?", filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((out.message_id, out.text), (None, "Average handle time: 90.00 seconds"))
        note = next((note for note in out.answer_notes if note.kind == "partial_data_range"), None)
        self.assertIsNotNone(note, out.answer_notes)
        self.assertEqual(dict(note.values), {"start": "2026-12-02", "end": "2026-12-02"})

    def test_ratio_over_threshold_refuses_with_structured_empty_row_counts(self) -> None:
        world = World(self, rows=(("R3", "2026-12-04", "Tier1", 10, None, 10, 20),))
        out = world.ask("What is AHT?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), world.sql)
        self.assertEqual((out.answer_notes[0].message_id, dict(out.answer_notes[0].values)),
                         ("MSG-SEM-20", {"numerator": 1, "denominator": 0}))

    def test_repeat_number_question_runs_live_after_authorization(self) -> None:
        world = World(self)
        first, second = world.ask("What is AHT?"), world.ask("What is AHT?")
        self.assertEqual((first.text, sum(" AS VALUE" in sql.upper() for sql in world.sql)), (second.text, 2))
        self.assertEqual((len(world.cache), world.cache_calls), (0, []))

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

    def test_lowercase_us_is_filler_but_catalogued_uppercase_us_is_a_filter(self) -> None:
        world = World(self, values=("US", "Tier1"), rows=(("R3", "2026-12-04", "US", 5, 100, 10, 20),))
        filler = world.ask("show us the AHT")
        self.assertEqual((filler.text, filler.filters), ("Average handle time: 66.50 seconds", ()),
                         (filler.message_id, filler.refused_words, filler.message, world.sql))
        named = world.ask("What is AHT for US?")
        self.assertEqual((named.text, named.filters), ("Average handle time: 20.00 seconds", (("team", "US"),)))

    def test_a_member_shared_by_two_dimensions_is_not_assigned_to_one(self) -> None:
        world = World(self, values=("US",))
        model = world.engine._catalogue.model
        dimensions = (mg.Dimension("country", "obs", "team", column_type="nvarchar"),
                      mg.Dimension("team", "obs", "team", column_type="nvarchar"))
        world.engine._catalogue = dataclasses.replace(
            world.engine._catalogue, model=dataclasses.replace(model, dimensions=dimensions),
            members=(("country", "US"), ("team", "US")))
        out = world.ask("What is AHT for US?")
        self.assertEqual((out.text, out.message_id, out.labels, world.sql), ("", ae.MSG_BREAKDOWN, ("country", "team"), []))

    def test_case_and_outer_space_member_spellings_filter_as_one_member(self) -> None:
        rows = (("R3", "2026-12-04", "TIER1", 5, 100, 10, 20),
                ("R4", "2026-12-05", "Tier1 ", 10, 200, 10, 20))
        world = World(self, values=("Tier1", "TIER1", "Tier1 ", "Tier2"), rows=rows)
        out = world.ask("What is AHT for Tier1?")
        self.assertEqual((out.text, out.filters), ("Average handle time: 48.00 seconds", (("team", "Tier1"),)),
                         (out.message_id, out.message, world.sql))

    def test_a_catalogue_without_values_refuses_every_filter(self) -> None:
        world = World(self, values=())
        out = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((out.text, out.message_id, world.sql), ("", "MSG-SEM-01", []))
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")  # no filter asked: answered

    def test_a_breakdown_question_is_refused_not_answered_as_a_total(self) -> None:
        world = World(self)
        grouped = world.ask("What is AHT by team?")
        self.assertEqual((grouped.message_id, grouped.text),
                         (None, "Tier1: 90.00 seconds\nTier2: 66.00 seconds"))
        each_group = world.ask("Give AHT for each team")
        self.assertEqual((each_group.message_id, each_group.text),
                         (None, "Tier1: 90.00 seconds\nTier2: 66.00 seconds"))
        before = len(world.sql)
        out = world.ask("AHT per agent")
        self.assertEqual((out.text, out.message_id), ("", ae.MSG_BREAKDOWN))
        self.assertEqual(out.message, get_message(ae.MSG_BREAKDOWN))
        self.assertEqual(len(world.sql), before)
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
        self.assertEqual(escaped.message_id, "MSG-SEM-01")  # fix5: angle brackets remain disallowed signs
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
        withterm = World(self, glossary=("queue",))
        refused = withterm.ask(asked, filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual((refused.message_id, refused.refused_words, withterm.sql, withterm.cache_calls),
                         (ae.MSG_UNKNOWN_WORD, ("queue",), [], []))

    def test_every_data_answer_states_its_filters_and_period(self) -> None:
        world = World(self)
        filtered = world.ask("What is AHT?", filters=(mg.Filter("team", "Tier1"),), period=_PERIOD)
        self.assertEqual(filtered.filters, (("team", "Tier1"),))
        self.assertEqual(filtered.scope, get_message("MSG-SEM-11", filters="team = Tier1", period="2026-12-01 - 2026-12-31"))
        plain = world.ask("What is AHT?")
        self.assertEqual(plain.scope, get_message("MSG-SEM-11", filters=get_message("MSG-SEM-12"), period=get_message("MSG-SEM-13")))
        repeated = world.ask("What is AHT?")  # number answers run live on every ask
        self.assertEqual((repeated.scope, sum(" AS VALUE" in sql.upper() for sql in world.sql), world.cache_calls),
                         (plain.scope, 3, []))
        self.assertEqual(world.ask("What does the AHT guide say?").scope, "")  # a text answer has no filters or period

    def test_metric_answer_reads_updated_data_without_cache_access(self) -> None:
        world = World(self)
        first = world.ask("What is AHT?")
        self.assertEqual(first.text, "Average handle time: 82.00 seconds")
        self.assertEqual(world.cache_calls, [])
        with sqlite3.connect(world.db) as writer:
            writer.execute("UPDATE obs SET talk = 1800 WHERE row_id = 'R1'")
        world.cache_calls.clear()
        second = world.ask("What is AHT?")
        self.assertEqual((second.text, sum(" AS VALUE" in sql.upper() for sql in world.sql), world.cache_calls),
                         ("Average handle time: 142.00 seconds", 2, []))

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
        self.assertEqual((out.text, out.message_id, out.evidence), ("", ae.MSG_NOTHING_FOUND, ()))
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
                self.assertEqual((out.message_id, out.evidence), (ae.MSG_NOTHING_FOUND, ()), seed)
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
        self.assertEqual((sum(" AS VALUE" in sql.upper() for sql in world.sql), len(world.cache)), (2, 0))
        self.assertFalse(world.gate.masking())
        state["mask"] = True
        self.assertTrue(world.gate.masking())

    # ---- finding 18: hidden names never reach a refusal text or the audit log ------------------------------------------------

    def test_hidden_names_are_not_echoed_or_audited(self) -> None:
        world = World(self, hidden=("Cora Nilsen",))
        label = get_message(_HIDDEN_LABEL)
        unknown = world.ask("what is aht for cora?")
        self.assertEqual(unknown.message_id, ae.MSG_UNKNOWN_WORD)
        # the word the person typed comes back as typed: a label in its place would confirm the guess (run-speed part 3)
        self.assertNotIn(label, unknown.message)
        self.assertIn("cora", unknown.message)
        self.assertNotIn("nilsen", unknown.message.casefold())  # not typed: never shown
        parameter = world.ask("Calculate AHT using cora_nilsen=5")
        self.assertEqual(parameter.message_id, "MSG-SEM-07")
        self.assertEqual(parameter.admin_record["parameter_name"], label)
        everything = json.dumps(world.events()) + json.dumps(dict(parameter.admin_record))  # audit and admin record stay masked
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
                texts += [out.text, json.dumps(dict(out.admin_record))]
                for word in (first.casefold(), last.casefold()):
                    if word not in question.casefold():  # a word the person did not type is never shown
                        self.assertNotIn(word, f"{out.message} {out.admin_message}".casefold(), (seed, word, question))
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

    def test_n9_1_every_division_in_the_formula_gets_the_empty_row_check(self) -> None:
        # points is empty in 1 of 3 rows (33%, above the 5% setting). The division sits under a minus, a multiplication or ABS:
        # before n9 only a division at the very top was checked, so these figures were shown without any note
        extra = (mb.MetricSpec("QA_GAP", "v", "1 - SUM(points) / SUM(possible)", None, ("QA gap",), "", "QA gap"),
                 mb.MetricSpec("QA_PCT", "v", "SUM(points) / SUM(possible) * 100", None, ("QA points",), "", "QA points"),
                 mb.MetricSpec("QA_ABS", "v", "ABS(SUM(points) / SUM(possible))", None, ("QA size",), "", "QA size"))
        world = World(self, rows=(("R3", "2026-12-04", "Tier1", 4, 100, None, 50),), extra_metrics=extra)
        for question in ("What is QA gap?", "What is QA points?", "What is QA size?"):
            out = world.ask(question)
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), question)
            note = next((note for note in out.answer_notes if note.kind == "ratio_empty_rows"), None)
            self.assertIsNotNone(note, question)
            self.assertEqual((note.message_id, dict(note.values)), ("MSG-SEM-20", {"numerator": 1, "denominator": 0}), question)

    def test_ratio_with_a_small_measurable_empty_share_is_answered_with_structured_counts(self) -> None:
        rows = tuple((f"R{i}", "2026-12-04", "Tier1", 4, 100, None if i == 0 else 25, 50) for i in range(30))
        world = World(self, rows=rows)
        out = world.ask("What is QA score?")
        self.assertIsNone(out.message_id)
        self.assertTrue(out.answer_notes, world.sql)
        self.assertEqual(out.answer_notes[0].kind, "ratio_empty_rows")
        self.assertEqual(dict(out.answer_notes[0].values), {"numerator": 1, "denominator": 0})

    def test_overall_ratio_with_a_small_empty_share_is_refused(self) -> None:
        rows = tuple((f"R{i}", "2026-12-04", "Tier1", 4, 100, None if i == 0 else 25, 50) for i in range(30))
        out = World(self, rows=rows).ask("What is overall QA score?")
        self.assertEqual(out.message_id, "MSG-SEM-01")
        self.assertEqual(dict(out.answer_notes[0].values), {"numerator": 1, "denominator": 0})

    def test_ratio_over_two_tables_reports_counts_as_not_measured(self) -> None:
        world = World(self)
        spec = next(metric for metric in world.engine._catalogue.metrics if metric.metric_id == "QA")
        built = mb.Built(mg.Decision(True), {"home_facts": ("obs", "quality_lookup")})
        notes, share = world.engine._empty_ratio_notes(((spec, built),))
        self.assertIsNone(share)
        self.assertEqual((notes[0].kind, notes[0].message_id, dict(notes[0].values)),
                         ("ratio_empty_rows_not_measured", "MSG-SEM-21", {"metric": "QA"}))

    def test_ratio_with_no_empty_rows_has_no_empty_row_note(self) -> None:
        out = World(self).ask("What is QA score?")
        self.assertIsNone(out.message_id)
        self.assertFalse(any(note.kind.startswith("ratio_empty_rows") for note in out.answer_notes), out.answer_notes)

    def test_latest_filtered_breakdown_uses_filtered_latest_day(self) -> None:
        world = World(self)
        out = world.ask("What is the latest AHT by team?", filters=(mg.Filter("team", "Tier1"),))
        self.assertEqual(out.period, ("2026-12-02", "2026-12-03"))
        self.assertIn("2026-12-02", out.scope)

    def test_grouping_combines_empty_labels_and_unknown_members(self) -> None:
        world = World(self, rows=(("R3", "2026-12-04", None, 1, 10, 1, 1),
                                  ("R4", "2026-12-05", "", 1, 20, 1, 1),
                                  ("R5", "2026-12-06", "   ", 1, 30, 1, 1),
                                  ("R6", "2026-12-07", "NewSinceBuild", 1, 40, 1, 1)))
        column = mg.exp.column("team")
        grouped = mg.group_member_expression(column, "team", (("team", "Tier1", ("Tier1",)),
                                                                ("team", "Tier2", ("Tier2",))))
        query = mg.exp.select(mg.exp.alias_(grouped.copy(), "team"), mg.exp.Count(this=mg.exp.Star()).as_("n"))
        query = query.from_(mg._table_node("obs")).group_by(grouped.copy())
        rows = world.connector.execute_query(query.sql(dialect="sqlite"))
        self.assertEqual(sum(int(row["n"]) for row in rows), 6)
        self.assertEqual(next(int(row["n"]) for row in rows if row["team"] == "MSG-SEM-23"), 3)
        self.assertEqual(next(int(row["n"]) for row in rows if row["team"] == "MSG-SEM-24"), 1)

    def test_group_row_cap_has_a_structured_answer_note(self) -> None:
        note = ae.AnswerEngine._group_row_limit_note(11, 10)
        self.assertEqual((note.kind, note.message_id, dict(note.values)),
                         ("group_rows_limited", "MSG-SEM-25", {"limit": 10, "group_count": 11}))
        self.assertIsNone(ae.AnswerEngine._group_row_limit_note(10, 10))

    def test_unknown_group_member_is_reported_in_the_answer(self) -> None:
        world = World(self, rows=(("R3", "2026-12-04", "NewSinceBuild", 1, 10, 1, 1),))
        out = world.ask("What is AHT by team?")
        self.assertTrue(any(note.kind == "group_member_unknown" and note.message_id == "MSG-SEM-24"
                            for note in out.answer_notes), out.answer_notes)

    def test_grouping_requires_read_access_to_the_dimension_label(self) -> None:
        world = World(self)
        world.policy.change(rules=(*world.policy.state.rules,
                                   pg.Rule("analyst", "src/obs/team", pg.Effect.DENY)))
        out = world.ask("What is AHT by team?")
        self.assertEqual((out.text, out.message_id, world.sql), ("", ae.MSG_NOTHING_FOUND, []))

    def test_grouping_never_releases_a_hidden_member_label(self) -> None:
        world = World(self, hidden=("Tier1",), mask=False)
        out = world.ask("What is AHT by team?")
        self.assertNotIn("Tier1", out.text)
        self.assertNotIn("Tier1", out.message)

    def test_two_groupings_are_refused_with_grouping_message(self) -> None:
        world = World(self, values=("US",))
        model = world.engine._catalogue.model
        dimensions = (mg.Dimension("country", "obs", "team", column_type="nvarchar"),
                      mg.Dimension("team", "obs", "team", column_type="nvarchar"))
        aliases = {"country": ("country",), "team": ("team",)}
        world.engine._catalogue = dataclasses.replace(world.engine._catalogue,
                                                      model=dataclasses.replace(model, dimensions=dimensions),
                                                      dimension_aliases=aliases)
        out = world.ask("What is AHT by country and team?")
        self.assertEqual((out.text, out.message_id), ("", ae.MSG_BREAKDOWN))
        self.assertEqual(world.sql, [])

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
        for question, start in (("What was AHT in December 2100?", "2100-12-01"), ("What was AHT in 2100?", "2100-01-01")):
            out = world.ask(question)  # n10 point A: a period that has not started is refused with that reason
            self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), question)
            self.assertEqual([(note.kind, dict(note.values)["start"]) for note in out.answer_notes], [("period_in_future", start)])
        self.assertEqual(world.ask("What was AHT in 0000?").message_id, "MSG-SEM-01")  # outside the calendar: refused, no crash


def _claim(value: object = 4, unit: str = "count", **more: object) -> av.ClaimRecord:
    return av.ClaimRecord("c", "m", value, unit, **more)


def _verify(draft: str, claim: av.ClaimRecord, **more: object) -> bool:
    service = ConfigService()
    config = service.load()
    return av.verify(draft, [claim], settings=av.VerifierSettings.from_config(config), sensitive=build_policy(config, service), **more).ok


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
