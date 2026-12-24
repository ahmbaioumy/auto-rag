"""WO-G4 M1 acceptance test (run-model-link-design-top/final.txt, "ACCEPTANCE TEST for Card 1"), SQLite.

Production path only: discovery.scan -> propose_joins -> import_knowledge -> KnowledgeStore.publish_items -> the published items ->
answer_model.build_answer_model -> answer_factory.build_engine(model=...) (until the wiring patch makes build_engine build it itself).
Neutral, never-seen names, with a reserved word ("group"), a space ("zone name") and non-ASCII ("région", key values "北2").
Every expected number comes from separate handwritten SQL on the same file, never from the planner.
Pack bindings come as admin confirmations: the rule check that would bind them automatically (rule 7c) is not built yet.
G4 refuses breakdowns (MSG-SEM-10), so "X by an attribute" is asked as "X for one attribute value" (a member filter).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import random
import re
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from autorag.engine import answer_engine as ae
from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
from autorag.engine import discovery_report as dr
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_import as ki
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.audit import AuditStore
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard
from autorag.tests.test_g2_discovery import _SVC, _attached_connector, _mini_world, _sqlite_scan

_GUARD = None
_TABLES = ("r", "group", "l", "u", "d", "m", "f", "s", "t")
_ZONES = ("West", "East", "North", "South", "Centre")
_CODES = ("Ä1", "北2", "Ω3", "é4", "ß5", "Z6")
_SQL = [
    'CREATE TABLE r (r_id INTEGER PRIMARY KEY, "zone name" NVARCHAR(40))',
    'CREATE TABLE "group" (h_id INTEGER PRIMARY KEY, r_id INTEGER REFERENCES r(r_id), h_amount INTEGER)',
    'CREATE TABLE l (l_id INTEGER PRIMARY KEY, h_id INTEGER REFERENCES "group"(h_id), product NVARCHAR(20), qty INTEGER)',
    "CREATE TABLE u (u_id INTEGER PRIMARY KEY, r_id INTEGER REFERENCES r(r_id), u_qty INTEGER)",
    "CREATE TABLE d (d_id INTEGER PRIMARY KEY, kind NVARCHAR(10), email NVARCHAR(80))",
    "CREATE TABLE m (m_id INTEGER PRIMARY KEY, d_id INTEGER REFERENCES d(d_id))",
    "CREATE TABLE f (f_id INTEGER PRIMARY KEY, x_id INTEGER REFERENCES d(d_id), m_id INTEGER REFERENCES m(m_id), f_qty INTEGER)",
    'CREATE TABLE s (s_code NVARCHAR(10) PRIMARY KEY, "région" NVARCHAR(20))',
    "CREATE TABLE t (t_id INTEGER PRIMARY KEY, s_code NVARCHAR(10) REFERENCES s(s_code), t_qty INTEGER)",
]
_ROWS: dict[str, list[tuple[Any, ...]]] = {
    "r": [(i + 1, z) for i, z in enumerate(_ZONES)],
    '"group"': [(i, (i - 1) % 5 + 1, 10 * i) for i in range(1, 11)],
    "l": [(i, (i - 1) % 10 + 1, ("P1", "P2", "P3")[i % 3], i) for i in range(1, 31)],
    "u": [(i, 99 if i == 33 else (i - 1) % 5 + 1, i) for i in range(1, 34)],  # 1 orphan in 33 rows (3 %)
    "d": [(i, ("K1", "K2")[(i - 1) % 2], f"user{i}@example.invalid") for i in range(1, 7)],
    "m": [(i, i) for i in range(1, 7)],
    "f": [(i, (i - 1) % 6 + 1, i % 6 + 1, i) for i in range(1, 13)],  # via x_id and via m the K1 sums differ (36 vs 42)
    "s": [(c, ("Nord", "Sud", "Nord", "Est", "Sud", "Nord")[i]) for i, c in enumerate(_CODES)],
    "t": [(i, _CODES[(i - 1) % 6], 1) for i in range(1, 19)],
}
_FIELDS = {"h_key": ("group", "h_id", "non_additive", "count"), "l_qty": ("l", "qty", "additive", "count"),
           "h_amount": ("group", "h_amount", "additive", "currency"), "u_qty": ("u", "u_qty", "additive", "count"),
           "f_qty": ("f", "f_qty", "additive", "count"), "t_key": ("t", "t_id", "non_additive", "count")}
_KPIS = {"H_COUNT": "COUNT(h_key)", "L_QTY": "SUM(l_qty)", "H_AMOUNT": "SUM(h_amount)", "U_QTY": "SUM(u_qty)", "F_QTY": "SUM(f_qty)",
         "T_COUNT": "COUNT(t_key)"}
# h_amount carries no additivity in the pack: only the admin's confirmation makes it additive (case 3)
_PACK = {
    "pack": {"id": "m1_accept", "version": "1"},
    "standard_fields": {k: {"type": "count" if unit == "count" else "amount", "unit": unit, **({} if k == "h_amount" else {"additivity": add})}
                        for k, (_, _, add, unit) in _FIELDS.items()},
    "kpis": [{"id": k, "name": k, "unit": "count", "formula": f} for k, f in _KPIS.items()],
    "answerable_metrics": list(_KPIS),
}
_BINDINGS = tuple(am.Confirmation(am.Q_BINDING, k, table=t, column=c, additivity=add) for k, (t, c, add, _) in _FIELDS.items())


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


class _Policy:
    def __init__(self) -> None:
        self.state = pg.PolicyState(1, {"ann": pg.Principal("ann", roles=("analyst",))}, (pg.Rule("analyst", "src", pg.Effect.ALLOW),), (), {})

    def snapshot(self) -> pg.PolicyState:
        return self.state


class _Entrypoint:
    """G5 SEAM test double (as in test_g4_engine)."""

    def __init__(self, gate: pg.PolicyGate, store: KnowledgeStore) -> None:
        self.gate, self.store = gate, store

    def prepare(self, question: str, principal_id: str) -> rc.AnswerHandoff:
        auth = self.gate.check(principal_id, ("src",))
        generation = self.store.active_generation()
        marks = (("src", "w1"),)
        identity = rc.CacheIdentity(question, principal_id, auth.effective_role_scope, generation, auth.acl_version, marks)
        fresh = (("src", rc.FreshnessResult(rc.FreshnessDecision.HISTORICAL, None, None, None)),)
        return rc.AnswerHandoff(question, principal_id, auth, rc.GenerationPin(generation, "t"), marks, identity, fresh)

    def recheck_before_release(self, handoff: rc.AnswerHandoff) -> rc.AuthorizationSnapshot:
        return self.gate.check(handoff.principal_id, ("src",))


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls._tmp.name)
        inserts = [f"INSERT INTO {t} VALUES ({', '.join('?' * len(rows[0]))})" for t, rows in _ROWS.items()]
        cls.g2 = _mini_world(cls._tmp.name, _SQL)
        conn = sqlite3.connect(cls.g2.main_path)
        for statement, rows in zip(inserts, _ROWS.values()):
            conn.executemany(statement, rows)
        conn.commit()
        conn.close()
        cfg = _SVC.load()
        cls.snapshot = _sqlite_scan(cls.g2, cfg)  # production structure scan
        cls.evidence = je.propose_joins(cls.snapshot, data_connector_factory=lambda allowed: _attached_connector(cls.g2, list(allowed), cfg),
                                        config_service=_SVC, config=cfg)
        imported = ki.import_knowledge(config=cfg, config_service=_SVC, snapshot=cls.snapshot, relationships=cls.evidence)
        cls.hidden = imported.hidden_names
        settings = dataclasses.replace(StoreSettings.from_config(_SVC), store_folder=str(root / "store"))
        cls.store = KnowledgeStore(settings)
        cls.store.publish_items(list(imported.items), hidden_names=cls.hidden)
        with cls.store.reader_for(cls.store.active_generation()) as reader:
            cls.items = reader.read_items()  # the published generation, as the engine reads it
        cls.audit = AuditStore(root / "audit.sqlite")
        cls.egress = EgressGuard.from_config(cfg, config_service=_SVC, audit_db_path=root / "egress.sqlite", last_block_path=root / "b.json")
        cls.gate = pg.PolicyGate(_Policy(), sensitive=build_policy(cfg, _SVC), mask_customer_data=bool(cfg.get("privacy.mask_customer_data")))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _build(self, *more: am.Confirmation) -> am.ModelBuild:
        return am.build_answer_model(self.items, self.snapshot, am.classes_from_column_info(self.snapshot), _PACK, (*_BINDINGS, *more),
                                     config_service=_SVC, hidden_names=self.hidden, evidence=self.evidence)

    def _engine(self, build: am.ModelBuild) -> ae.AnswerEngine:
        connector = ReadOnlySqlConnector.for_sqlite(self.g2.main_path, allowed_tables=_TABLES, config_service=_SVC, audit_store=self.audit,
                                                    egress_guard=self.egress)
        self.addCleanup(connector.close)
        return af.build_engine(config_service=_SVC, pack=_PACK, model=build.model, source_id="src", store=self.store, connector=connector,
                               egress=self.egress, audit=self.audit, gate=self.gate, entrypoint=_Entrypoint(self.gate, self.store),
                               hidden_names=tuple(self.hidden), today=lambda: dt.date(2026, 12, 23))

    def _sql(self, sql: str, *args: Any) -> Decimal:
        conn = sqlite3.connect(self.g2.main_path)
        try:
            return Decimal(str(conn.execute(sql, args).fetchone()[0]))
        finally:
            conn.close()

    def _number(self, answer: ae.Answer) -> Decimal:
        self.assertIsNone(answer.message_id, answer)
        found = re.search(r":\s*(-?\d[\d,]*(?:\.\d+)?)", answer.text)
        self.assertIsNotNone(found, answer.text)
        return Decimal(found.group(1).replace(",", ""))

    def _ask(self, build: am.ModelBuild, metric: str, dimension: str, value: str) -> ae.Answer:
        return self._engine(build).answer(f"What is {metric}?", "ann", filters=(mg.Filter(dimension, value),))

    def _relation(self, child: str, column: str) -> str:
        return next(i.item_id for i in self.items if i.kind == "relationship" and i.content.get("from") == f"main.{child}"
                    and list(i.content.get("from_cols") or ()) == [column])

    def test_case1_two_tables_count_over_a_declared_trusted_key(self) -> None:
        expected = self._sql('SELECT COUNT(*) FROM "group" g JOIN r ON g.r_id = r.r_id WHERE r."zone name" = ?', "West")
        self.assertEqual(self._number(self._ask(self._build(), "H_COUNT", "zone_name", "West")), expected)

    def test_case2_three_tables_along_a_chain_of_up_joins(self) -> None:
        expected = self._sql('SELECT SUM(l.qty) FROM l JOIN "group" g ON l.h_id = g.h_id JOIN r ON g.r_id = r.r_id WHERE r."zone name" = ?',
                             "West")
        self.assertEqual(self._number(self._ask(self._build(), "L_QTY", "zone_name", "West")), expected)

    def test_case3_fan_out_trap(self) -> None:
        expected = self._sql('SELECT SUM(g.h_amount) FROM "group" g JOIN r ON g.r_id = r.r_id WHERE r."zone name" = ?', "West")
        naive = self._sql('SELECT SUM(g.h_amount) FROM l JOIN "group" g ON l.h_id = g.h_id JOIN r ON g.r_id = r.r_id '
                          'WHERE r."zone name" = ?', "West")
        self.assertNotEqual(expected, naive)  # the trap is real: through the lines the header amount counts more than once
        build = self._build()
        self.assertEqual(self._number(self._ask(build, "H_AMOUNT", "zone_name", "West")), expected)
        self.assertEqual(self._ask(build, "H_AMOUNT", "product", "P1").message_id, mg.MSG_FAN_OUT)
        unconfirmed = [c for c in _BINDINGS if c.subject != "h_amount"]  # without the admin's "additive" the pack says nothing
        loose = am.build_answer_model(self.items, self.snapshot, am.classes_from_column_info(self.snapshot), _PACK,
                                      (*unconfirmed, am.Confirmation(am.Q_BINDING, "h_amount", table="group", column="h_amount")),
                                      config_service=_SVC, hidden_names=self.hidden, evidence=self.evidence)
        self.assertEqual(self._ask(loose, "H_AMOUNT", "zone_name", "West").message_id, mg.MSG_NON_ADDITIVE)

    def test_case4_unproven_link_is_refused_and_queued_with_evidence(self) -> None:
        build = self._build()
        rel = self._relation("u", "r_id")
        self.assertEqual(next(i for i in self.items if i.item_id == rel).trust_level, "inferred")
        entry = next(e for e in build.admin_queue if e.kind == am.Q_LINK and e.subject == rel)
        self.assertEqual(entry.reason, am.R_NOT_PROVEN)
        self.assertIn(("orphan_rows", "1"), entry.evidence)
        self.assertEqual(self._ask(build, "U_QTY", "zone_name", "West").message_id, mg.MSG_LINK_UNCONFIRMED)

    def test_case5_two_accepted_paths_ask_the_admin_then_answer(self) -> None:
        build = self._build()
        spec = next(s for s in mb.load_metrics(_PACK, ["F_QTY"]))
        refused = mb.build(spec, build.model, declared={}, overrides={}, period=None, filters=(mg.Filter("kind", "K1"),),
                           source_id="src", row_filter=lambda table: None).decision
        self.assertEqual((refused.allowed, refused.reason), (False, mg.REASON_AMBIGUOUS))
        self.assertIn("first_links", dict(refused.details))  # the admin entry: which links compete (names only)
        self.assertEqual(self._ask(build, "F_QTY", "kind", "K1").message_id, mg.MSG_PATH_AMBIGUOUS)
        chosen = self._build(am.Confirmation(am.Q_LINK, self._relation("f", "m_id"), am.REJECT))  # the admin keeps f.x_id -> d
        expected = self._sql("SELECT SUM(f.f_qty) FROM f JOIN d ON f.x_id = d.d_id WHERE d.kind = ?", "K1")
        other = self._sql("SELECT SUM(f.f_qty) FROM f JOIN m ON f.m_id = m.m_id JOIN d ON m.d_id = d.d_id WHERE d.kind = ?", "K1")
        self.assertNotEqual(expected, other)
        self.assertEqual(self._number(self._ask(chosen, "F_QTY", "kind", "K1")), expected)

    def test_case6_text_key_with_unicode_values(self) -> None:
        expected = self._sql('SELECT COUNT(*) FROM t JOIN s ON t.s_code = s.s_code WHERE s."région" = ?', "Nord")
        self.assertEqual(self._number(self._ask(self._build(), "T_COUNT", "région", "Nord")), expected)

    def test_case7_sensitive_column_is_nowhere(self) -> None:
        build = self._build()
        self.assertIn("email", self.hidden)
        shown = repr(dataclasses.asdict(build.model)) + repr(build.admin_queue)  # the model is the fingerprint input
        for leak in ("email", "@example.invalid"):
            self.assertNotIn(leak, shown)
        engine = self._engine(build)
        members = engine._catalogue.member_reader("ann")  # noqa: SLF001
        self.assertTrue(members)
        self.assertFalse(any("@" in value or dimension == "email" for dimension, value in members))
        unknown = engine.answer("What is F_QTY email?", "ann")
        self.assertEqual(unknown.message_id, ae.MSG_UNKNOWN_WORD)
        self.assertIsNotNone(engine.answer("What is F_QTY by email?", "ann").message_id)  # G4: any breakdown is refused (MSG-SEM-10)


class ConfirmationWorldsTests(unittest.TestCase):
    """The app never calculates through a link nobody confirmed, and confirming only the TRUE links gives the right totals.
    Invented worlds (seeded): jobs belong to an area through columns whose names the app may or may not recognise; a decoy column
    holds numbers that happen to be area numbers. Production path: scan, link search, import, model, planner; SQL on SQLite."""

    _PACK = {"standard_fields": {"amount": {"type": "amount", "unit": "currency", "additivity": "additive"}}}
    _BINDING = am.Confirmation(am.Q_BINDING, "amount", table="job", column="amount", additivity="additive")
    _REQUEST = mg.Request(metric="AMOUNT", formula="SUM(amount)", group_by=("label",), require_column_types=True)
    # true link columns of the job table per world shape
    _SHAPES = (("area_id",), ("area_ref",), ("pickup_area_id", "dropoff_area_id"), ("origin", "target"))

    def _world(self, shape: tuple[str, ...], seed: int, keyed: bool) -> Any:
        rng = random.Random(seed)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        areas = [1000 + 37 * i for i in range(rng.randint(24, 32))]
        jobs = [(i + 1, *(rng.choice(areas) for _ in shape), rng.choice(areas[:6]), rng.randint(1, 500)) for i in range(120)]
        columns = ", ".join(f"{name} INTEGER" for name in shape)
        g2 = _mini_world(tmp.name, [
            f"CREATE TABLE area (area_id INTEGER{' PRIMARY KEY' if keyed else ' NOT NULL'}, label TEXT)",
            f"CREATE TABLE job (job_id INTEGER PRIMARY KEY, {columns}, batch_no INTEGER, amount INTEGER)",
        ])
        conn = sqlite3.connect(g2.main_path)
        conn.executemany("INSERT INTO area VALUES (?, ?)", [(a, ("North", "South", "West")[i % 3]) for i, a in enumerate(areas)])
        conn.executemany(f"INSERT INTO job VALUES ({', '.join('?' * len(jobs[0]))})", jobs)
        conn.commit()
        conn.close()
        return g2

    def _totals(self, g2: Any, sql: str) -> dict[str, int]:
        conn = sqlite3.connect(g2.main_path)
        try:
            return {str(row[0]): row[1] for row in conn.execute(sql).fetchall()}
        finally:
            conn.close()

    def test_only_confirmed_links_are_calculated_and_the_true_ones_give_right_totals(self) -> None:
        cfg = _SVC.load()
        answered = refused = 0
        for world in range(8):  # worlds 4-7 declare no key on the area table: its uniqueness is only measured
            shape = self._SHAPES[world % len(self._SHAPES)]
            with self.subTest(world=world, shape=shape):
                g2 = self._world(shape, 20261224 + world, keyed=world < len(self._SHAPES))
                snapshot = _sqlite_scan(g2, cfg)
                evidence = je.propose_joins(snapshot, config_service=_SVC, config=cfg,
                                            data_connector_factory=lambda allowed: _attached_connector(g2, list(allowed), cfg))
                imported = ki.import_knowledge(config=cfg, config_service=_SVC, snapshot=snapshot, relationships=evidence)
                items = list(imported.items)
                ids = {item.content["from_cols"][0]: item.item_id for item in items
                       if item.kind == "relationship" and item.content.get("to") == "main.area"}
                live = {edge.from_cols[0] for edge in evidence.edges if edge.accepted}
                self.assertLessEqual(live, set(shape), "a wrong link went live")

                def plan(*confirmed: am.Confirmation) -> mg.Decision:
                    build = am.build_answer_model(items, snapshot, am.classes_from_column_info(snapshot), self._PACK,
                                                  (self._BINDING, *confirmed), config_service=_SVC,
                                                  hidden_names=imported.hidden_names, evidence=evidence)
                    return mg.plan_metric(build.model, self._REQUEST, dialect="sqlite")

                truth = {column: self._totals(g2, f"SELECT a.label, SUM(j.amount) FROM job j JOIN area a ON j.{column} = a.area_id "
                                                  "GROUP BY a.label") for column in shape}
                untouched = plan()
                if untouched.allowed:  # only through a live link, and only when no second route is open
                    self.assertEqual(len(shape), 1)
                    self.assertIn(shape[0], live)
                    self.assertEqual(self._totals(g2, untouched.sql("sqlite")), truth[shape[0]])
                for column in shape:  # the admin keeps this one role and rejects every other suggestion
                    self.assertIn(column, ids, "a true link never became a candidate")
                    choices = [am.Confirmation(am.Q_LINK, item, am.ACCEPT if name == column else am.REJECT) for name, item in ids.items()]
                    one = plan(*choices)
                    self.assertTrue(one.allowed, one.reason)
                    self.assertEqual(self._totals(g2, one.sql("sqlite")), truth[column])
                    answered += 1
                if len(shape) > 1:  # both roles confirmed: never chosen silently
                    choices = [am.Confirmation(am.Q_LINK, item, am.ACCEPT if name in shape else am.REJECT) for name, item in ids.items()]
                    both = plan(*choices)
                    self.assertEqual((both.allowed, both.reason), (False, mg.REASON_AMBIGUOUS))
                    refused += 1
        self.assertEqual((answered, refused), (12, 4))


class RowsWithoutPartnerTests(unittest.TestCase):
    """A few rows without a partner (admin tolerance): they stay in every total and are an own group of a breakdown; where the
    planner cannot keep them (a filter over the link), it refuses. Default tolerance 0: such a link is not live."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        areas = [1000 + 37 * i for i in range(30)]
        cls.g2 = _mini_world(cls._tmp.name, [
            "CREATE TABLE area (area_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE TABLE job (job_id INTEGER PRIMARY KEY, area_id INTEGER, amount INTEGER)",
        ])
        conn = sqlite3.connect(cls.g2.main_path)
        conn.executemany("INSERT INTO area VALUES (?, ?)", [(a, ("North", "South", "West", None)[i % 4]) for i, a in enumerate(areas)])
        jobs = [(i + 1, areas[i % 30], i + 1) for i in range(300)]
        jobs += [(301, 7, 1000), (302, 8, 2000), (303, None, 4000)]  # two rows without a partner, one without a value
        conn.executemany("INSERT INTO job VALUES (?, ?, ?)", jobs)
        conn.commit()
        conn.close()
        cls.cfg = _SVC.load()
        cls.snapshot = _sqlite_scan(cls.g2, cls.cfg)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _build(self, share: float) -> tuple[je.JoinEdge, am.ModelBuild]:
        real = je._Joiner.j

        def setting(joiner: Any, key: str) -> Any:
            return {"default": share} if key == "max_orphan_share" else real(joiner, key)

        with mock.patch.object(je._Joiner, "j", setting):
            evidence = je.propose_joins(self.snapshot, config_service=_SVC, config=self.cfg,
                                        data_connector_factory=lambda allowed: _attached_connector(self.g2, list(allowed), self.cfg))
        imported = ki.import_knowledge(config=self.cfg, config_service=_SVC, snapshot=self.snapshot, relationships=evidence)
        build = am.build_answer_model(list(imported.items), self.snapshot, am.classes_from_column_info(self.snapshot),
                                      ConfirmationWorldsTests._PACK, (ConfirmationWorldsTests._BINDING,), config_service=_SVC,
                                      hidden_names=imported.hidden_names, evidence=evidence)
        return next(e for e in evidence.edges if e.from_table == "job" and e.to_table == "area"), build

    def _rows(self, decision: mg.Decision) -> list[dict[str, Any]]:
        conn = sqlite3.connect(self.g2.main_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(decision.sql("sqlite")).fetchall()]
        finally:
            conn.close()

    def _plan(self, build: am.ModelBuild, **more: Any) -> mg.Decision:
        request = mg.Request(metric="AMOUNT", formula="SUM(amount)", require_column_types=True, **more)
        return mg.plan_metric(build.model, request, dialect="sqlite")

    def test_with_no_tolerance_the_link_is_not_live(self) -> None:
        edge, build = self._build(0)
        self.assertFalse(edge.accepted)
        self.assertFalse(self._plan(build, group_by=("label",)).allowed)

    def test_more_orphans_than_tolerated_stay_a_question(self) -> None:
        self.assertFalse(self._build(0.001)[0].accepted)

    def test_tolerated_orphans_stay_in_the_total_and_are_an_own_group_with_their_count(self) -> None:
        edge, build = self._build(0.01)
        self.assertTrue(edge.accepted)
        self.assertIn("orphans_tolerated", edge.corroboration_flags)
        total = sum(range(1, 301)) + 7000
        self.assertEqual([row["value"] for row in self._rows(self._plan(build))], [total])
        grouped = self._plan(build, group_by=("label",))
        self.assertTrue(grouped.allowed, grouped.reason)
        self.assertIn("rows_without_partner:job.area_id->area", grouped.notes)
        rows = self._rows(grouped)
        self.assertEqual(sum(row["value"] for row in rows), total)
        counted = {key: value for row in rows for key, value in row.items() if key.startswith(mg.WITHOUT_PARTNER_PREFIX) and value}
        own = [row for row in rows if any(row[key] for key in counted)]
        self.assertEqual([(row["label"], row["value"], list(counted.values())) for row in own], [(None, 3000, [2])])

    def test_a_filter_over_a_link_with_orphans_is_refused(self) -> None:
        _, build = self._build(0.01)
        refused = self._plan(build, filters=(mg.Filter("label", "North"),))
        self.assertEqual((refused.allowed, refused.reason), (False, mg.REASON_WITHOUT_PARTNER))


def _run_answer(decision: mg.Decision, path: Path) -> tuple[bool, list[dict[str, Any]], tuple[str, ...]]:
    """(released, rows, notes): run the plan on SQLite and apply the plan's own result checks, as the answer engine does."""
    if not decision.allowed:
        return False, [], ()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in conn.execute(decision.sql("sqlite")).fetchall()]
    finally:
        conn.close()
    checker = getattr(mg, "check_result", None)
    if checker is None:  # the engine before b9: only the duplicate columns that came back
        hit = any(v for row in rows for k, v in row.items() if k.startswith(mg.MEASURED_KEY_DUPLICATE_PREFIX))
        return not hit, rows, decision.notes
    failed, notes = checker(decision, rows)
    return failed is None, rows, notes


class _ReviewWorld:
    """An invented database taken down the production path: scan, link search, import, model, planner, SQLite."""

    def __init__(self, test: unittest.TestCase, ddl: list[str], rows: dict[str, list[tuple[Any, ...]]]) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        test.addCleanup(tmp.cleanup)
        self.g2 = _mini_world(tmp.name, ddl)
        for table, data in rows.items():
            self.execute(f"INSERT INTO {table} VALUES ({', '.join('?' * len(data[0]))})", data)
        self.cfg = _SVC.load()
        self.snapshot = _sqlite_scan(self.g2, self.cfg)

    def execute(self, sql: str, data: list[tuple[Any, ...]]) -> None:
        conn = sqlite3.connect(self.g2.main_path)
        conn.executemany(sql, data)
        conn.commit()
        conn.close()

    def link(self) -> je.JoinEvidence:
        self.evidence = je.propose_joins(self.snapshot, config_service=_SVC, config=self.cfg,
                                         data_connector_factory=lambda allowed: _attached_connector(self.g2, list(allowed), self.cfg))
        self.imported = ki.import_knowledge(config=self.cfg, config_service=_SVC, snapshot=self.snapshot, relationships=self.evidence)
        return self.evidence

    def edge(self, child: str, parent: str) -> je.JoinEdge | None:
        found = [e for e in self.evidence.edges if (e.from_table, e.to_table) == (child, parent)]
        return max(found, key=lambda e: (not e.dropped, e.accepted, e.trust_level != je.REJECTED), default=None)

    def model(self, measures: dict[str, tuple[str, str]], accept: tuple[tuple[str, str], ...] = ()) -> mg.Model:
        pack = {"standard_fields": {f: {"type": "amount", "unit": "currency", "additivity": "additive"} for f in measures}}
        chosen = [am.Confirmation(am.Q_BINDING, f, table=t, column=c, additivity="additive") for f, (t, c) in measures.items()]
        for child, parent in accept:
            chosen.append(am.Confirmation(am.Q_LINK, next(
                i.item_id for i in self.imported.items
                if i.kind == "relationship" and (i.content.get("from"), i.content.get("to")) == (f"main.{child}", f"main.{parent}")
            ), am.ACCEPT))
        return am.build_answer_model(list(self.imported.items), self.snapshot, am.classes_from_column_info(self.snapshot), pack,
                                     tuple(chosen), config_service=_SVC, hidden_names=self.imported.hidden_names,
                                     evidence=self.evidence).model

    def ask(self, model: mg.Model, formula: str, **more: Any) -> tuple[mg.Decision, bool, list[dict[str, Any]], tuple[str, ...]]:
        decision = mg.plan_metric(model, mg.Request(metric="M", formula=formula, require_column_types=True, **more), dialect="sqlite")
        return (decision, *_run_answer(decision, self.g2.main_path))


_IDS = [1000 + 37 * i for i in range(30)]
_LABELS = [(k, ("North", "South", "West")[i % 3]) for i, k in enumerate(_IDS)]
_NORTH = mg.Filter("label", "North")


class ReviewFindingTests(unittest.TestCase):
    """The findings of the b8 review, each through the production path on an invented database."""

    def test_an_open_longer_route_blocks_only_the_questions_that_need_it(self) -> None:
        rng = random.Random(5)
        agents = [500000 + 53 * i for i in range(25)]
        world = _ReviewWorld(self, [
            "CREATE TABLE customer (customer_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE TABLE agent (agent_id INTEGER PRIMARY KEY, customer_id INTEGER)",
            "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, customer_id INTEGER, agent_id INTEGER, amount INTEGER)",
        ], {
            "customer": _LABELS,
            "agent": [(a, 7 if i == 0 else rng.choice(_IDS)) for i, a in enumerate(agents)],  # one row without a customer
            "sale": [(i + 1, rng.choice(_IDS), rng.choice(agents), rng.randint(1, 90)) for i in range(150)],
        })
        world.link()
        self.assertTrue(world.edge("sale", "customer").accepted)
        self.assertTrue(world.edge("sale", "agent").accepted)
        self.assertFalse(world.edge("agent", "customer").accepted)
        model = world.model({"amount": ("sale", "amount")})
        self.assertTrue(world.ask(model, "SUM(amount)")[1])
        decision, released, _, _ = world.ask(model, "SUM(amount)", filters=(_NORTH,))
        self.assertEqual((released, decision.reason), (False, mg.REASON_LINK))

    def test_a_measured_key_that_got_a_duplicate_refuses_a_two_fact_answer(self) -> None:
        rng = random.Random(6)
        world = _ReviewWorld(self, [
            "CREATE TABLE customer (customer_id INTEGER NOT NULL, label TEXT)",
            "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, customer_id INTEGER, amount INTEGER)",
            "CREATE TABLE cost (cost_id INTEGER PRIMARY KEY, customer_id INTEGER, cost_value INTEGER)",
        ], {
            "customer": _LABELS,
            # sparse row numbers and large amounts: no column happens to look like another table's key
            "sale": [(70001 + 11 * i, rng.choice(_IDS), 900001 + 7 * i) for i in range(150)],
            "cost": [(40001 + 13 * i, rng.choice(_IDS), 500003 + 3 * i) for i in range(150)],
        })
        world.link()
        model = world.model({"amount": ("sale", "amount"), "cost_value": ("cost", "cost_value")},
                            accept=(("sale", "customer"), ("cost", "customer")))
        formulas = ("SUM(amount) + SUM(cost_value)", "SUM(amount) / SUM(cost_value)", "SUM(amount)")
        for formula in formulas:
            self.assertTrue(world.ask(model, formula, filters=(_NORTH,))[1], formula)
        world.execute("INSERT INTO customer VALUES (?, ?)", [_LABELS[0]])
        for formula in formulas:
            self.assertFalse(world.ask(model, formula, filters=(_NORTH,))[1], formula)
        self.assertTrue(world.ask(model, "SUM(amount)")[1])

    def test_every_answer_path_keeps_the_duplicate_guard(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "w.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            "CREATE TABLE customer (customer_id INTEGER, label TEXT);"
            "INSERT INTO customer VALUES (1, 'North'), (1, 'North'), (2, 'South');"
            "CREATE TABLE balance (entity INTEGER, day TEXT, customer_id INTEGER, amount INTEGER);"
            "INSERT INTO balance VALUES (1, '2026-01-01', 1, 10), (1, '2026-01-02', 1, 30), (2, '2026-01-01', 2, 7);"
        )
        conn.commit()
        conn.close()
        tables = (mg.Table("customer", ("customer_id",)), mg.Table("balance", ("entity", "day"), time_column="day", time_unit="day"))
        link = mg.Link("balance", "customer_id", "customer", "customer_id", True, parent_key_origin="measured", rel_id="rel_1")
        for additivity in ("additive", "semi_additive_over_time:last", "semi_additive_over_time:first", "semi_additive_over_time:avg"):
            model = mg.Model(tables, (mg.Measure("amount", "balance", "amount", additivity, column_type="INTEGER"),),
                             (mg.Dimension("label", "customer", "label", "TEXT"),), (link,), ("day",))
            for more in ({"filters": (_NORTH,)}, {"group_by": ("label",)}):
                with self.subTest(additivity=additivity, **more):
                    decision = mg.plan_metric(model, mg.Request(metric="M", formula="SUM(amount)", **more), dialect="sqlite")
                    self.assertTrue(decision.allowed, decision.reason)
                    self.assertFalse(_run_answer(decision, path)[0])

    def test_rows_without_partner_are_named_with_their_number(self) -> None:
        rng = random.Random(7)
        jobs = [(i + 1, rng.choice(_IDS), 1) for i in range(200)]
        world = _ReviewWorld(self, [
            "CREATE TABLE area (area_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE TABLE job (job_id INTEGER PRIMARY KEY, area_id INTEGER, amount INTEGER)",
        ], {"area": _LABELS, "job": jobs})
        world.link()
        model = world.model({"amount": ("job", "amount")})
        self.assertEqual(world.ask(model, "SUM(amount)", filters=(_NORTH,))[3], ())
        world.execute("INSERT INTO job VALUES (?, ?, ?)", [(901, 7, 90), (902, 8, 90)])  # new since the check
        _, released, _, notes = world.ask(model, "SUM(amount)", filters=(_NORTH,))
        self.assertEqual((released, notes), (True, ("rows_without_partner:job.area_id->area:2",)))
        world.link()  # the next check sees them; the admin accepts the link anyway
        model = world.model({"amount": ("job", "amount")}, accept=(("job", "area"),))
        _, released, _, notes = world.ask(model, "SUM(amount)", filters=(_NORTH,))
        self.assertEqual((released, notes), (True, ("rows_without_partner:job.area_id->area:2",)))

    def _skaters(self, declared: str) -> _ReviewWorld:
        world = _ReviewWorld(self, [
            "CREATE TABLE skater (skater_id INTEGER PRIMARY KEY, label TEXT)",
            f"CREATE TABLE skater_card (skater_id INTEGER PRIMARY KEY{declared}, fee INTEGER)",
        ], {"skater": _LABELS, "skater_card": [(k, 1) for k in _IDS]})
        world.link()
        return world

    def test_two_tables_with_the_same_keys_need_an_answer(self) -> None:
        world = self._skaters("")
        both = [world.edge("skater", "skater_card"), world.edge("skater_card", "skater")]
        self.assertEqual([e.accepted for e in both if e is not None and e.accepted], [])
        asked = [g for g in world.evidence.question_groups if any("skater" in link["from_table"] for link in g["links"])]
        self.assertEqual(len(asked), 1)

    def test_a_declared_key_makes_only_its_own_direction_live(self) -> None:
        world = self._skaters(" REFERENCES skater(skater_id)")
        self.assertTrue(world.edge("skater_card", "skater").accepted)
        back = world.edge("skater", "skater_card")
        self.assertTrue(back is None or (back.dropped and not back.accepted))

    def test_a_pair_stopped_by_time_is_an_open_alternative(self) -> None:
        rng = random.Random(8)
        world = _ReviewWorld(self, [
            "CREATE TABLE customer (customer_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE TABLE legacy_customer (customer_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, customer_id INTEGER, amount INTEGER)",
        ], {"customer": _LABELS, "legacy_customer": [*_LABELS, (9, "North")],
            "sale": [(i + 1, rng.choice(_IDS), 1) for i in range(150)]})
        real = je._Joiner.measure

        def slow(joiner: Any, child: Any, pairs: list[Any]) -> Any:
            if any((p.child_table, p.parent_table) == ("sale", "legacy_customer") for p in pairs):
                raise je._PairOverTime
            return real(joiner, child, pairs)

        with mock.patch.object(je._Joiner, "measure", slow):
            world.link()
        self.assertFalse(world.edge("sale", "customer").accepted)
        model = world.model({"amount": ("sale", "amount")})
        self.assertTrue(world.ask(model, "SUM(amount)")[1])
        self.assertFalse(world.ask(model, "SUM(amount)", filters=(_NORTH,))[1])

    def test_nothing_of_a_hidden_column_leaves_the_link_search(self) -> None:
        rng = random.Random(9)
        codes = [str(410000000000 + 977 * i) for i in range(37)]
        world = _ReviewWorld(self, [
            "CREATE TABLE parcel (zzmark_code TEXT PRIMARY KEY, label TEXT)",
            "CREATE TABLE scanrow (scanrow_id INTEGER PRIMARY KEY, zzmark_code TEXT REFERENCES parcel(zzmark_code), zzmark_ref TEXT)",
        ], {"parcel": [(c, "A") for c in codes],
            "scanrow": [(i + 1, codes[i % 37] if i < 71 else None, rng.choice(codes) if i < 71 else None) for i in range(83)]})
        evidence = world.link()
        self.assertTrue(all(c.sensitive for t in world.snapshot.tables for c in t.columns if c.name.startswith("zzmark")))
        outputs = {
            "json": json.dumps(json.loads(dr.build_document(world.snapshot, evidence, version=1))["relationships"]),
            "dump": repr(evidence.model_dump()),
            "questions": repr(evidence.question_groups),
            "items": repr([i.model_dump_json() for i in world.imported.items if i.kind == "relationship"]),
        }
        for name, text in outputs.items():
            with self.subTest(output=name):
                self.assertNotIn("zzmark", text)
                for number in ("37", "71"):
                    self.assertIsNone(re.search(rf"(?<![0-9a-f_]){number}(?![0-9a-f_])", text), number)
        page = dr.render_html(world.snapshot, evidence, version=1, config_service=_SVC, config=world.cfg)
        bare = dr.render_html(world.snapshot, je.JoinEvidence(blind_spots=evidence.blind_spots), version=1,
                              config_service=_SVC, config=world.cfg)
        self.assertEqual(page.count("zzmark"), bare.count("zzmark"))  # the structure list names them; no link does


if __name__ == "__main__":
    unittest.main()
