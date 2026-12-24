"""G4: the eight carried KPIs, each with its active pack variant, against values computed BY HAND from the rows below (finding 7),
and the answer factory that builds the engine from config, pack, model and store (finding 6).

Expected values are written out as fractions of the fixture rows; none is taken from the product. The pack is the real kit WFM
pack; the physical model (one table `obs`) is test data.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import sqlite3
import tempfile
import unittest
from pathlib import Path

import yaml

from autorag.engine import answer_factory as af
from autorag.engine import knowledge_model as km
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard

_ROOT = Path(__file__).resolve().parents[2]
_PACK = _ROOT / "AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml"
_TODAY = dt.date(2026, 12, 22)
_DECEMBER = (dt.date(2026, 12, 1), dt.date(2027, 1, 1))
_GUARD = None
_DOC: dict = {}
_EIGHT = ("AHT", "UTILISATION", "CES", "QA_SCORE", "IVR_CONTAINMENT", "ABSENTEEISM", "ADHERENCE", "RPC_RATE")  # the eight, written out

_COLUMNS = ("talk_time", "hold_time", "acw_time", "answered", "agent_talk_time", "agent_hold_time", "agent_acw_time", "scheduled_time",
            "ces_score", "qa_points_earned", "qa_points_possible", "ivr_self_served", "ivr_entered", "absence_time_unplanned",
            "in_adherence_time", "right_party_contacts", "calls_connected")
# row_id, day, queue, then the columns above in that order
_ROWS = (
    ("R1", "2026-12-02", "North", 600, 120, 180, 10, 3000, 600, 900, 6000, 4, 80, 100, 30, 120, 300, 5400, 45, 60),
    ("R2", "2026-12-03", "South", 240, 30, 60, 5, 1500, 300, 600, 4000, 5, 46, 50, 20, 80, 500, 3400, 15, 40),
    ("R3", "2026-11-30", "North", 900, 0, 0, 1, 0, 0, 0, 1000, 1, 0, 50, 0, 100, 0, 0, 0, 0),  # outside December
)
# December (R1 + R2), by hand
_DEC = {
    "AHT": (600 + 120 + 180 + 240 + 30 + 60) / (10 + 5),  # 1230 / 15 = 82
    "UTILISATION": (3000 + 600 + 900 + 1500 + 300 + 600) / (6000 + 4000),  # 6900 / 10000 = 0.69
    "CES": (4 + 5) / 2,  # 4.5
    "QA_SCORE": (80 + 46) / (100 + 50),  # 126 / 150 = 0.84
    "IVR_CONTAINMENT": (30 + 20) / (120 + 80),  # 50 / 200 = 0.25
    "ABSENTEEISM": (300 + 500) / (6000 + 4000),  # 800 / 10000 = 0.08
    "ADHERENCE": (5400 + 3400) / (6000 + 4000),  # 8800 / 10000 = 0.88
    "RPC_RATE": (45 + 15) / (60 + 40),  # 60 / 100 = 0.6
}
_VARIANTS = {"AHT": "AHT_STD", "UTILISATION": "UTIL_HANDLE_OVER_PAID", "CES": "CES_AVG", "QA_SCORE": "QA_POINTS_WEIGHTED",
             "IVR_CONTAINMENT": "IVR_CONT_STRICT", "ABSENTEEISM": "ABS_TIME_UNPLANNED", "ADHERENCE": "ADH_STD", "RPC_RATE": "RPC_OF_CONNECTED"}
_SHOWN = {
    "AHT": "Average handle time: 82.00 seconds", "UTILISATION": "Utilisation: 69.00%", "CES": "Customer effort score: 4.50",
    "QA_SCORE": "Quality assurance score: 84.00%", "IVR_CONTAINMENT": "IVR containment: 25.00%", "ABSENTEEISM": "Absenteeism: 8.00%",
    "ADHERENCE": "Schedule adherence: 88.00%", "RPC_RATE": "Right-party contact rate: 60.00%",
}


def setUpModule() -> None:
    global _GUARD, _DOC
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()
    _DOC = yaml.safe_load(_PACK.read_text(encoding="utf-8"))


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


def _model() -> mg.Model:
    return mg.Model(
        tables=(mg.Table("obs", ("row_id",), time_column="day", time_unit="day", label="observation"),),
        measures=tuple(mg.Measure(c, "obs", c, column_type="int", additivity="additive") for c in _COLUMNS),
        dimensions=(mg.Dimension("queue", "obs", "queue", column_type="nvarchar"),), links=(), time_units=("day",),
    )


class _Policy:
    def __init__(self) -> None:
        rules = tuple(pg.Rule("analyst", r, pg.Effect.ALLOW) for r in ("src/obs", "docs"))
        self.state = pg.PolicyState(1, {"ann": pg.Principal("ann", roles=("analyst",))}, rules, (), {})

    def snapshot(self) -> pg.PolicyState:
        return self.state


class _Entrypoint:
    """G5 SEAM test double (the real entrypoint arrives with the G5 merge)."""

    def __init__(self, gate: pg.PolicyGate, store: KnowledgeStore) -> None:
        self.gate, self.store = gate, store

    def prepare(self, question: str, principal_id: str) -> rc.AnswerHandoff:
        auth = self.gate.check(principal_id, ("src/obs",))
        generation = self.store.active_generation()
        marks = (("src", "w1"),)
        identity = rc.CacheIdentity(question, principal_id, auth.effective_role_scope, generation, auth.acl_version, marks)
        fresh = (("src", rc.FreshnessResult(rc.FreshnessDecision.HISTORICAL, None, None, None)),)
        return rc.AnswerHandoff(question, principal_id, auth, rc.GenerationPin(generation, "t"), marks, identity, fresh)

    def recheck_before_release(self, handoff: rc.AnswerHandoff) -> rc.AuthorizationSnapshot:
        return self.gate.check(handoff.principal_id, ("src/obs",))


class KpiValueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute(f"CREATE TABLE obs (row_id TEXT, day TEXT, queue TEXT, {', '.join(c + ' INTEGER' for c in _COLUMNS)})")
        self.conn.executemany(f"INSERT INTO obs VALUES (?, ?, ?, {', '.join('?' * len(_COLUMNS))})", _ROWS)
        ids = mb.resolve_metric_ids(_DOC).ids  # the shared function, untouched settings
        self.assertEqual(ids, _EIGHT)
        self.specs = {s.metric_id: s for s in mb.load_metrics(_DOC, ids)}

    def test_each_kpi_uses_its_active_variant(self) -> None:
        self.assertEqual({k: s.variant for k, s in self.specs.items()}, _VARIANTS)

    def test_each_kpi_equals_the_hand_value_for_december(self) -> None:
        for metric_id, expected in _DEC.items():
            built = mb.build(self.specs[metric_id], _model(), period=_DECEMBER)
            self.assertTrue(built.decision.allowed, (metric_id, built.decision.reason))
            value = self.conn.execute(built.decision.sql("sqlite")).fetchone()[0]
            self.assertAlmostEqual(value, expected, places=12, msg=metric_id)

    def test_the_period_excludes_the_november_row(self) -> None:
        built = mb.build(self.specs["AHT"], _model())  # all dates: (1230 + 900) / 16
        self.assertAlmostEqual(self.conn.execute(built.decision.sql("sqlite")).fetchone()[0], 2130 / 16, places=12)
        north = mb.build(self.specs["UTILISATION"], _model(), period=_DECEMBER, filters=(mg.Filter("queue", "North"),))
        self.assertAlmostEqual(self.conn.execute(north.decision.sql("sqlite")).fetchone()[0], (3000 + 600 + 900) / 6000, places=12)


class FactoryTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        db = root / "facts.sqlite"
        conn = sqlite3.connect(db)
        conn.execute(f"CREATE TABLE obs (row_id TEXT, day TEXT, queue TEXT, {', '.join(c + ' INTEGER' for c in _COLUMNS)})")
        conn.executemany(f"INSERT INTO obs VALUES (?, ?, ?, {', '.join('?' * len(_COLUMNS))})", _ROWS)
        conn.commit()
        conn.close()
        service = ConfigService()
        config = service.load()
        audit = AuditStore(root / "audit.sqlite")
        egress = EgressGuard.from_config(config, config_service=service, audit_db_path=root / "egress.sqlite",
                                         last_block_path=root / "block.json")
        connector = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=("obs",), config_service=service, audit_store=audit, egress_guard=egress)
        self.addCleanup(connector.close)
        connector.test_connection()
        self.connector = connector  # fix4 M1: the live-member test counts the queries this connector runs
        store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(service), store_folder=str(root / "store")))
        store.publish_items([km.KnowledgeItem(
            item_id="D-17", kind="measure", subject="aht", authority="installed_pack", owner="system", trust_level="verified",
            source=km.ItemSource(kind="pack", locator="packs/p.yaml"), provenance=km.Provenance(item_sha256="0" * 64),
            content={"text": "AHT is talk, hold and after-call work per answered contact.", "resource": "docs/kpi/D-17"})])
        gate = af.make_gate(service, _Policy())
        self.engine = af.build_engine(
            config_service=service, pack=_DOC, model=_model(), source_id="src", store=store, connector=connector, egress=egress,
            audit=audit, gate=gate, entrypoint=_Entrypoint(gate, store), today=lambda: _TODAY,
        )

    def test_catalogue_comes_from_config_pack_and_data(self) -> None:
        cat = self.engine._catalogue
        self.assertEqual(tuple(m.metric_id for m in cat.metrics), tuple(_VARIANTS))
        self.assertEqual(cat.members, ())  # no fixed list shared by all users: read per principal (major 3)
        self.assertEqual(cat.member_reader("ann"), (("queue", "North"), ("queue", "South")))
        self.assertIn("handle time", cat.glossary_terms)
        self.assertNotIn("abandon rate", cat.glossary_terms)  # a KPI that is not answered stays an unknown word
        refused = self.engine.answer("What is AHT and abandon rate?", "ann")
        self.assertEqual((refused.text, refused.message_id), ("", "MSG-SEM-09"))
        self.assertEqual((cat.pack_id, cat.pack_version), ("contact_center_wfm", "2.0.1"))
        self.assertTrue(self.engine._gate.masking())  # privacy.mask_customer_data, read through the config service

    def test_each_kpi_is_answered_from_the_question_text_only(self) -> None:
        names = {m.metric_id: m.name for m in self.engine._catalogue.metrics}
        for metric_id, shown in _SHOWN.items():
            out = self.engine.answer(f"What was {names[metric_id]} in December 2026?", "ann")
            self.assertEqual((out.message_id, out.text), (None, shown), metric_id)
            self.assertEqual(out.period, ("2026-12-01", "2027-01-01"), metric_id)

    def test_a_member_named_in_the_question_is_a_filter(self) -> None:
        out = self.engine.answer("What was AHT for North in December 2026?", "ann")  # R1 only: 900 / 10
        self.assertEqual((out.message_id, out.text, out.filters), (None, "Average handle time: 90.00 seconds", (("queue", "North"),)))
        every = self.engine.answer("What is AHT?", "ann")  # 2130 / 16 = 133.125: half up
        self.assertEqual(every.text, "Average handle time: 133.13 seconds")

    def test_live_members_are_read_but_a_refused_question_runs_no_measure_query_and_no_cache(self) -> None:
        """fix4 M1 (top PM ruling): the PRODUCTION member reader of the factory runs first (with the asking user's rights; the guard
        bounds it by `sources.max_rows_per_query`), but a question the rest rule refuses runs no measure query and makes no cache read
        or write. Member queries are told apart by their column alias; every call is counted."""
        queries: list[str] = []
        cache_calls: list[str] = []
        readers: list[str] = []
        real_query = self.connector.execute_query

        def query(sql: str, *args: object) -> list:
            queries.append(sql)
            return real_query(sql, *args)

        self.connector.execute_query = query  # type: ignore[method-assign]
        cache = self.engine._cache
        for name in ("get", "put", "evict_stale"):
            def counted(*args: object, _real=getattr(cache, name), _name=name) -> object:
                cache_calls.append(_name)
                return _real(*args)

            setattr(cache, name, counted)
        live = self.engine._catalogue.member_reader
        self.assertIsNotNone(live)  # the factory's own reader, not a fixed member list

        def reader(principal_id: str) -> tuple:
            readers.append(principal_id)
            return live(principal_id)

        self.engine._catalogue = dataclasses.replace(self.engine._catalogue, member_reader=reader)
        cases = (("What was AHT for North 01/12/2026?", "MSG-SEM-01"), ("What was AHT for North last 30 days?", "MSG-SEM-01"),
                 ("What was AHT for North at 9:00?", "MSG-SEM-01"), ("What was AHT for North twenty?", "MSG-SEM-09"),
                 ("What is AHT except for North?", "MSG-SEM-09"), ("What was AHT for North 90?", "MSG-SEM-01"),
                 ("What was AHT for North with concurrency 1 and concurrency 2?", "MSG-SEM-01"))
        for question, expected in cases:
            for period in ((), (_DECEMBER,)):
                queries.clear()
                cache_calls.clear()
                readers.clear()
                out = self.engine.answer(question, "ann", **({"period": period[0]} if period else {}))
                measure = [sql for sql in queries if af._MEMBER_ALIAS not in sql and af._MEMBER_COUNT_ALIAS not in sql]
                self.assertEqual((out.text, out.message_id, measure, cache_calls), ("", expected, [], []), (question, period))
                self.assertEqual(readers, ["ann"], question)  # the live list was read once, for this user
                self.assertTrue(queries, question)  # ... and it really ran its member query
        out = self.engine.answer("What was AHT for North in December 2026?", "ann")  # a real number answer still runs its query
        self.assertEqual(out.text, "Average handle time: 90.00 seconds")
        self.assertTrue([sql for sql in queries if af._MEMBER_ALIAS not in sql and af._MEMBER_COUNT_ALIAS not in sql])
        self.assertEqual(cache_calls, [])



class _State:
    def __init__(self, state: pg.PolicyState) -> None:
        self.state = state

    def snapshot(self) -> pg.PolicyState:
        return self.state


class MemberTests(unittest.TestCase):
    """Top PM ruling, major 3: list_members never reads a hidden column, applies the user's row rule, quotes identifiers with the G3
    plan functions, never lists a hidden name, and member lists are per user."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        db = root / "members.sqlite"
        self.db_path = db
        conn = sqlite3.connect(db)
        conn.execute('CREATE TABLE obs (row_id TEXT, day TEXT, queue TEXT, "group" TEXT, customer TEXT, talk_time INTEGER)')
        conn.executemany("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?)", [
            ("R1", "2026-12-02", "North", "Gold", "Ivo Brandt", 1), ("R2", "2026-12-03", "South", "Silver", "Ivo Brandt", 2),
            ("R3", "2026-12-04", "North", "Cora Nilsen", "Ivo Brandt", 3),
            ("R4", "2026-12-05", "NORTH ", "Gold", "Ivo Brandt", 4),
            ("R5", "2026-12-06", "École", "Gold", "Ivo Brandt", 5), ("R6", "2026-12-07", "ÉCOLE", "Gold", "Ivo Brandt", 6),
            ("R7", "2026-12-08", "école ", "Gold", "Ivo Brandt", 7), ("R8", "2026-12-09", "مدينة", "Gold", "Ivo Brandt", 8),
            ("R9", "2026-12-10", "مدينة ", "Gold", "Ivo Brandt", 9), ("R10", "2026-12-11", "Straße", "Gold", "Ivo Brandt", 10),
            ("R11", "2026-12-12", "STRASSE", "Gold", "Ivo Brandt", 11), ("R12", "2026-12-13", "Üst", "Gold", "Ivo Brandt", 12),
            ("R13", "2026-12-14", "üst", "Gold", "Ivo Brandt", 13)])
        conn.commit()
        conn.close()
        service = ConfigService()
        config = service.load()
        audit = AuditStore(root / "audit.sqlite")
        egress = EgressGuard.from_config(config, config_service=service, audit_db_path=root / "egress.sqlite",
                                         last_block_path=root / "block.json")
        self.connector = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=("obs",), config_service=service, audit_store=audit,
                                                         egress_guard=egress)
        self.addCleanup(self.connector.close)
        self.connector.test_connection()
        self.sql: list[str] = []
        self.query_row_counts: list[tuple[str, int]] = []
        real = self.connector.execute_query

        def spy(sql: str, *args: object) -> list:
            self.sql.append(sql)
            rows = real(sql, *args)
            self.query_row_counts.append((sql, len(rows)))
            return rows

        self.connector.execute_query = spy  # type: ignore[method-assign]
        self.model = mg.Model(
            tables=(mg.Table("obs", ("row_id",), time_column="day", time_unit="day", label="observation"),),
            measures=(mg.Measure("talk_time", "obs", "talk_time", column_type="int", additivity="additive"),),
            dimensions=(mg.Dimension("queue", "obs", "queue", column_type="nvarchar"), mg.Dimension("tier", "obs", "group", column_type="nvarchar"),
                        mg.Dimension("customer", "obs", "customer", column_type="nvarchar")),
            links=(), time_units=("day",),
        )
        allow = pg.Effect.ALLOW
        principals = {"ann": pg.Principal("ann", roles=("analyst",)), "bob": pg.Principal("bob", roles=("north",)),
                      "eve": pg.Principal("eve", roles=("other",))}
        rules = (pg.Rule("analyst", "src/obs", allow), pg.Rule("north", "src/obs", allow), pg.Rule("other", "src/obs", allow))
        row_rules = (pg.RowRule("analyst", "src/obs", allow), pg.RowRule("north", "src/obs", allow, (pg.Condition("queue", ("North",)),)))
        self.service = service
        self.gate = af.make_gate(service, _State(pg.PolicyState(1, principals, rules, row_rules, {"src/obs/customer": "contact_data"})))

    def members(self, principal_id: str, hidden: tuple[str, ...] = ("Cora Nilsen",)) -> tuple[tuple[str, str], ...]:
        return af.list_members(self.connector, self.model, gate=self.gate, principal_id=principal_id, source_id="src", hidden_names=hidden)

    def test_a_hidden_column_is_never_read_and_a_hidden_name_never_listed(self) -> None:
        self.assertEqual(set(self.members("ann")), {
            ("queue", "North"), ("queue", "NORTH "), ("queue", "South"), ("queue", "École"), ("queue", "ÉCOLE"),
            ("queue", "école "), ("queue", "مدينة"), ("queue", "مدينة "), ("queue", "Straße"), ("queue", "STRASSE"),
            ("queue", "Üst"), ("queue", "üst"), ("tier", "Gold"), ("tier", "Silver"),
        })
        self.assertTrue(self.sql)
        self.assertTrue(all("customer" not in sql.casefold() for sql in self.sql), self.sql)  # the tagged column: no query at all
        self.assertIn(("tier", "Cora Nilsen"), self.members("ann", hidden=()))  # the same value is listed when it is no hidden name

    def test_the_row_rule_applies_and_lists_are_per_user(self) -> None:
        self.assertEqual(self.members("bob"), (("queue", "North"), ("tier", "Gold")))  # R1 and R3 only; Cora Nilsen hidden
        self.assertEqual(self.members("eve"), ())  # a table with row rules and none for eve's role: no row, so no member
        cat = af.build_catalogue(config_service=self.service, pack=_DOC, model=self.model, source_id="src", connector=self.connector,
                                 gate=self.gate, hidden_names=("Cora Nilsen",))
        self.assertEqual(cat.members, ())
        self.assertEqual((cat.member_reader("ann"), cat.member_reader("bob")), (self.members("ann"), self.members("bob")))

    def test_identifiers_are_quoted_by_the_g3_functions(self) -> None:
        self.members("ann")
        self.assertTrue(any('"group"' in sql for sql in self.sql), self.sql)  # a reserved word as a column name still runs

    def test_member_spellings_survive_and_filters_use_exact_values_in_both_dialects(self) -> None:
        self.members("ann")
        self.assertTrue(all("DISTINCT" in sql.upper() for sql in self.sql), self.sql)
        sqlserver_members = af._member_query("obs", "queue", "tsql").sql(dialect="tsql")
        self.assertIn("COLLATE", sqlserver_members.upper())
        self.assertIn("Latin1_General_100_BIN2", sqlserver_members)
        raw = {"North", "NORTH ", "École", "ÉCOLE", "école ", "مدينة", "مدينة ", "Straße", "STRASSE", "Üst", "üst"}
        self.assertTrue(raw.issubset({value for dimension, value in self.members("ann") if dimension == "queue"}))
        spec = mb.MetricSpec("M", "v", "SUM(talk_time)", None, ("amount",))
        groups = (("École", ("École", "ÉCOLE", "école ")), ("مدينة", ("مدينة", "مدينة ")),
                  ("Straße", ("Straße", "STRASSE")), ("Üst", ("Üst", "üst")), ("North", ("North", "NORTH ")))
        expected = {"École": 18, "مدينة": 17, "Straße": 21, "Üst": 25, "North": 8}
        for canonical, spellings in groups:
            built = mb.build(spec, self.model, filters=(mg.Filter("queue", canonical, raw_values=spellings),))
            self.assertTrue(built.decision.allowed, built.decision.message)
            for dialect in ("sqlite", "tsql"):
                sql = built.decision.sql(dialect)
                self.assertIn(" IN ", sql.upper(), (canonical, dialect, sql))
                for spelling in spellings:
                    self.assertIn(spelling, sql, (canonical, dialect, sql))
                if dialect == "sqlite":
                    result = self.connector.execute_query(sql)
                    self.assertEqual(result[0]["value"], expected[canonical], (canonical, sql))

    def test_member_read_deduplicates_two_hundred_thousand_rows_in_the_database(self) -> None:
        spellings = ("North", "NORTH", "North ", "north", "NORTH ")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM obs")
            conn.executemany("INSERT INTO obs VALUES (?, ?, ?, ?, ?, ?)",
                             ((f"B{i}", "2026-12-15", spellings[i % len(spellings)], "Gold", "Ivo Brandt", i)
                              for i in range(200_000)))
        self.query_row_counts.clear()
        members = self.members("ann")
        queue_reads = [(sql, count) for sql, count in self.query_row_counts
                       if "queue" in sql.casefold() and "SELECT DISTINCT" in sql.upper()]
        self.assertEqual(len(queue_reads), 1)
        self.assertIn("DISTINCT", queue_reads[0][0].upper())
        self.assertEqual(queue_reads[0][1], 5)
        self.assertTrue({("queue", value) for value in spellings}.issubset(set(members)))

    def test_member_read_refuses_instead_of_silently_cutting_above_its_row_limit(self) -> None:
        with self.assertRaises(mg.MemberListLimitExceeded):
            af.list_members(self.connector, self.model, gate=self.gate, principal_id="ann", source_id="src", max_members=3)


if __name__ == "__main__":
    unittest.main()
