"""WO-G2-DISC S3: join evidence (candidates, checks, labels) on the S1 fixture, mini worlds and the contract vectors."""

from __future__ import annotations

import json
import math
import random
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine.audit import AuditStore
from autorag.engine.config import EngineConfig
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_guard import validate_and_bound_sql
from autorag.tests.fixtures import g2_discovery as fx
from autorag.tests.fixtures.g2_discovery import build_g2_sqlite
from autorag.tests.test_g2_discovery import _SVC, _attached_connector, _cfg, _key, _key_cfg, _mini_world, _sqlite_scan

_KIT = Path(__file__).resolve().parents[2] / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
_LABELS = {je.VERIFIED, je.INFERRED, je.CORROBORATION, je.REJECTED, je.AMBIGUOUS}


def _inserts(table: str, rows: list[tuple[Any, ...]]) -> list[str]:
    """INSERT statements; None becomes NULL."""
    return [f"INSERT INTO {table} VALUES ({', '.join('NULL' if v is None else repr(v) for v in row)})" for row in rows]


def _propose(
    g2: Any, cfg: EngineConfig, snap: discovery.Snapshot | None = None, store: AuditStore | None = None, wrap: Any = None
) -> tuple[discovery.Snapshot, je.JoinEvidence]:
    snap = snap or _sqlite_scan(g2, cfg)

    def factory(allowed: Any) -> ReadOnlySqlConnector:
        conn = _attached_connector(g2, list(allowed), cfg, store)
        return wrap(conn) if wrap else conn

    ev = je.propose_joins(snap, data_connector_factory=factory, config_service=_SVC, config=cfg, audit_store=store)
    return snap, ev


def _edge_key(e: je.JoinEdge) -> tuple:
    return (e.from_table, tuple(e.from_cols), e.to_table, tuple(e.to_cols))


def _by_key(ev: je.JoinEvidence) -> dict[tuple, je.JoinEdge]:
    return {_edge_key(e): e for e in ev.edges}


def _pair_key(pair: dict) -> tuple:
    return (pair["from"]["table"], tuple(pair["from"]["columns"]), pair["to"]["table"], tuple(pair["to"]["columns"]))


def _with_min_rows(cfg: EngineConfig, rows: int) -> EngineConfig:
    return cfg.model_copy(update={"auto_build": cfg.auto_build.model_copy(update={"min_value_check_rows": rows})})


def _with_auto(cfg: EngineConfig, **upd: Any) -> EngineConfig:
    return cfg.model_copy(update={"auto_build": cfg.auto_build.model_copy(update=upd)})


# --------------------------------------------------------------------------------------------------
# Statements: every planned statement passes the SQL guard
# --------------------------------------------------------------------------------------------------
class PlannedStatementTests(unittest.TestCase):
    def test_candidate_priority_is_declared_then_same_name_then_rest(self) -> None:
        declared = je._Pair("main", "c", ("left",), "main", "p", ("right",), declared=[object()])
        similar = je._Pair("main", "c", ("Customer_ID",), "main", "p", ("customer_id",))
        other = je._Pair("main", "c", ("left",), "main", "p", ("right",))
        order = sorted([other, similar, declared], key=je._Joiner.pair_priority)
        self.assertEqual(order, [declared, similar, other])

    def test_orphan_batch_matches_not_exists_with_duplicate_and_null_parents(self) -> None:
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.executescript(
            "CREATE TABLE child (a, b, x, y);"
            "CREATE TABLE p1 (k); CREATE TABLE p2 (k); CREATE TABLE pc (x, y);"
            "INSERT INTO child VALUES (1, 5, 7, 8), (2, 6, 7, 9), (NULL, 5, NULL, 8), (3, NULL, 10, 11);"
            "INSERT INTO p1 VALUES (1), (1), (NULL);"
            "INSERT INTO p2 VALUES (5), (5), (NULL);"
            "INSERT INTO pc VALUES (7, 8), (7, 8), (NULL, 8), (10, NULL);"
        )
        items = [
            (["a"], ("main", "p1"), ["k"]),
            (["b"], ("main", "p2"), ["k"]),
            (["x", "y"], ("main", "pc"), ["x", "y"]),
        ]
        batch = db.execute(je.orphan_batch_sql("sqlite", ("main", "child"), items)).fetchone()
        reference = db.execute(
            "SELECT "
            "SUM(CASE WHEN a IS NOT NULL AND NOT EXISTS (SELECT 1 FROM p1 WHERE p1.k=child.a) THEN 1 ELSE 0 END), "
            "COUNT(DISTINCT CASE WHEN a IS NOT NULL AND NOT EXISTS (SELECT 1 FROM p1 WHERE p1.k=child.a) THEN a END), "
            "SUM(CASE WHEN b IS NOT NULL AND NOT EXISTS (SELECT 1 FROM p2 WHERE p2.k=child.b) THEN 1 ELSE 0 END), "
            "COUNT(DISTINCT CASE WHEN b IS NOT NULL AND NOT EXISTS (SELECT 1 FROM p2 WHERE p2.k=child.b) THEN b END), "
            "SUM(CASE WHEN x IS NOT NULL AND y IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM pc WHERE pc.x=child.x AND pc.y=child.y) THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN x IS NOT NULL AND y IS NOT NULL THEN 1 ELSE 0 END) FROM child"
        ).fetchone()
        self.assertEqual(tuple(batch), tuple(reference))

        tsql = je.orphan_batch_sql(
            "tsql", ("dbo", "child"), [(["x", "y"], ("dbo", "parent"), ["px", "py"])]
        )
        self.assertIn("SELECT DISTINCT", tsql.upper())
        self.assertIn("NOT [SRC0].[PX] IS NULL", tsql.upper())
        self.assertIn("NOT [SRC0].[PY] IS NULL", tsql.upper())

    def test_every_statement_builder_passes_the_guard_in_both_dialects(self) -> None:
        for dialect, allowed, a, b in (
            ("tsql", ["dbo.fact_events", "ext.partner"], ("dbo", "fact_events"), ("ext", "partner")),
            ("sqlite", ["fact_events", "ext.partner"], ("main", "fact_events"), ("ext", "partner")),
        ):
            cfg = _cfg(sql_server=True)
            ra = je._table_ref(dialect, *a)  # noqa: SLF001
            statements = {
                "profile": je.profile_sql(dialect, ra, [("event_id", True), ("note", False)]),
                "orphan_batch": je.orphan_batch_sql(
                    dialect, a, [(["partner_id"], b, ["partner_id"]), (["item_id"], ("main", "dim_item") if dialect == "sqlite" else ("dbo", "dim_item"), ["item_id"])]
                ),
                "orphan_composite": je.orphan_batch_sql(dialect, a, [(["x", "y"], b, ["x", "y"])]),
                "distinct": je.distinct_values_sql(dialect, ra, "note"),
            }
            allowed_all = allowed + (["dim_item"] if dialect == "sqlite" else ["dbo.dim_item"])
            for name, sql in statements.items():
                self.assertNotIn("N'", sql, (dialect, name))
                guarded = validate_and_bound_sql(sql, allowed_tables=allowed_all, config=cfg, dialect=dialect, config_service=_SVC)
                self.assertTrue(guarded.sql, (dialect, name))
            self.assertEqual(statements["orphan_batch"].count("LEFT JOIN"), 2)
            self.assertEqual(statements["orphan_composite"].count("LEFT JOIN"), 1)

    def test_a_name_with_a_quote_is_quoted_not_injected(self) -> None:
        sql = je.profile_sql("tsql", je._table_ref("tsql", "dbo", "a]b"), [("c]d", False)])  # noqa: SLF001
        self.assertIn("[a]]b]", sql)
        self.assertIn("[c]]d]", sql)
        sql = je.orphan_batch_sql("sqlite", ("main", "t"), [(['we"ird'], ("main", "u"), ["k"])])
        self.assertIn('"we""ird"', sql)
        sql = je.orphan_batch_sql("tsql", ("dbo", "t]x"), [(["a]b"], ("ext", "u"), ["k"])])
        self.assertIn("[t]]x]", sql)
        self.assertIn("[a]]b]", sql)


# --------------------------------------------------------------------------------------------------
# Hypergeometric maths (stdlib)
# --------------------------------------------------------------------------------------------------
class HypergeometricTests(unittest.TestCase):
    KW = {"exact_max_population": 5000}

    def test_hand_values(self) -> None:
        # N=10, K=4, n=3, overlap>=2: (C(4,2)*C(6,1) + C(4,3)*C(6,0)) / C(10,3) = (36 + 4) / 120 = 1/3
        self.assertAlmostEqual(je.hypergeometric_right_tail(2, 4, 3, 10, **self.KW), 1 / 3, places=12)
        # SEM-CHANCE-013: N = K = n = 50, overlap 50 -> every draw is the whole population: p = 1
        self.assertEqual(je.hypergeometric_right_tail(50, 50, 50, 50, **self.KW), 1.0)
        # N=100, K=10, n=10, overlap 10: 1 / C(100,10) = 1 / 17310309456440
        self.assertAlmostEqual(je.hypergeometric_right_tail(10, 10, 10, 100, **self.KW) * 17310309456440, 1.0, places=9)
        # overlap 0 is always certain
        self.assertEqual(je.hypergeometric_right_tail(0, 10, 5, 100, **self.KW), 1.0)

    def test_child_larger_than_parent_gives_p_one(self) -> None:
        self.assertEqual(je.hypergeometric_right_tail(5, 5, 6, 10**9, **self.KW), 1.0)
        self.assertEqual(je.hypergeometric_right_tail(3, 20, 21, 600, **self.KW), 1.0)

    def test_overlap_larger_than_possible_is_zero(self) -> None:
        self.assertEqual(je.hypergeometric_right_tail(6, 5, 5, 100, **self.KW), 0.0)

    def test_oracle_exact_integer_arithmetic_against_the_log_space_path(self) -> None:
        rng = random.Random(20261216)
        checked = 0
        for _ in range(60):
            population = rng.randint(30, 4000)
            k = rng.randint(2, min(population, 120))
            n = rng.randint(1, k)
            overlap = rng.randint(1, n)
            exact = je._p_exact(overlap, k, n, population)  # noqa: SLF001
            approx = je._p_log(overlap, k, n, population)  # noqa: SLF001
            if exact == 0.0:
                self.assertEqual(approx, 0.0)
                continue
            checked += 1
            self.assertAlmostEqual(approx / exact, 1.0, places=6, msg=(population, k, n, overlap))
        self.assertGreater(checked, 40)

    def test_log_space_path_agrees_with_integer_arithmetic_on_the_audit_cases(self) -> None:
        # audit r1 MAJOR-2: overlap below what chance forces (p = 1) and a first term that underflows
        for case in ((3000, 6000, 5000, 6000), (10, 90, 50, 100), (1000, 5000, 5000, 10000), (3000, 6000, 5000, 8000)):
            exact = je._p_exact(*case)  # noqa: SLF001
            self.assertAlmostEqual(je._p_log(*case) / exact, 1.0, places=6, msg=case)  # noqa: SLF001
        self.assertEqual(je.hypergeometric_right_tail(3000, 6000, 5000, 6000, exact_max_population=5000), 1.0)
        self.assertEqual(je.hypergeometric_right_tail(3000, 6000, 5000, 6000, exact_max_population=10**6), 1.0)

    def test_oracle_dense_domains_where_the_overlap_is_forced_or_far_below_the_mean(self) -> None:
        rng = random.Random(20261217)
        for _ in range(80):
            population = rng.randint(200, 3000)
            k = rng.randint(population // 2, population - 1)
            n = rng.randint(k // 2, k)
            low = max(0, n - (population - k))  # chance forces at least this overlap
            overlap = rng.choice([low, max(1, low - 3), rng.randint(1, n), max(1, (n * k) // population - rng.randint(0, 30))])
            exact = je._p_exact(overlap, k, n, population)  # noqa: SLF001
            got = je._p_log(overlap, k, n, population)  # noqa: SLF001
            self.assertAlmostEqual(got, exact, delta=max(1e-9 * exact, 1e-300), msg=(population, k, n, overlap))

    def test_dense_unrelated_ranges_in_a_large_population_are_pure_chance(self) -> None:
        # parent 1..6000, child 3001..8000: N = 8000 (the range), overlap 3000 is forced by pigeonhole -> p = 1
        self.assertEqual(je.hypergeometric_right_tail(3000, 6000, 5000, 8000, exact_max_population=5000), 1.0)

    def test_large_population_uses_log_space_and_matches_integer_arithmetic(self) -> None:
        # K=40, n=30, overlap 30, N=10^9: C(40,30) / C(N,30), computed with integers here
        want = math.comb(40, 30) / math.comb(10**9, 30)
        got = je.hypergeometric_right_tail(30, 40, 30, 10**9, **self.KW)
        self.assertAlmostEqual(got / want, 1.0, places=6)


# --------------------------------------------------------------------------------------------------
# The S1 fixture: exact labels for every designed pair (base, renamed, SQL Server flags)
# --------------------------------------------------------------------------------------------------
class FixtureEvidenceTests(unittest.TestCase):
    variant = "base"

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.key = _key(cls.variant)
        cls.cfg = _key_cfg(cls.key)
        cls.g2 = build_g2_sqlite(Path(cls._tmp.name) / "g2.db", cls.variant)
        cls.snap, cls.ev = _propose(cls.g2, cls.cfg)
        cls.edges = _by_key(cls.ev)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_elapsed_budget_labels_unfinished_candidates_not_checked(self) -> None:
        cfg = _with_auto(self.cfg, max_join_discovery_seconds=1)
        _, ev = _propose(self.g2, cfg, snap=self.snap)
        self.assertTrue(any(b.reason_id == "limit_reached" and b.label == "not checked" for b in ev.blind_spots))
        self.assertGreater(ev.candidates_total, ev.candidates_checked)
        self.assertTrue(any(b.count == ev.candidates_total - ev.candidates_checked for b in ev.blind_spots if b.label == "not checked"))

    def test_every_designed_pair_has_its_exact_label(self) -> None:
        table = []
        for pair in self.key["pairs"]:
            edge = self.edges.get(_pair_key(pair))
            self.assertIsNotNone(edge, pair["id"])
            table.append((pair["id"], pair["expected_label"], edge.trust_level))
            self.assertEqual(edge.trust_level, pair["expected_label"], pair["id"])
            self.assertEqual(edge.role_playing, bool(pair.get("role_playing")), pair["id"])
            if pair.get("competing_group"):
                self.assertTrue(edge.competing_group, pair["id"])
            else:
                self.assertIsNone(edge.competing_group, pair["id"])
        self.assertEqual(len(table), len(self.key["pairs"]))

    def test_sql_server_trust_flags_change_exactly_the_flagged_labels(self) -> None:
        state = {(f["table"], tuple(f["columns"])): f["sqlserver_state"] for f in self.key["foreign_keys"]}
        flagged = []
        for fk in self.snap.foreign_keys:
            st = state.get((fk.table, tuple(fk.columns)))
            flagged.append(fk.model_copy(update={"not_trusted": st == "not_trusted", "disabled": st == "disabled"}))
        snap = self.snap.model_copy(update={"foreign_keys": flagged})
        # declared FKs are ranked first, so a cap equal to their number checks exactly the declared pairs
        _, ev = _propose(self.g2, _with_auto(self.cfg, max_candidate_pairs=len(flagged)), snap=snap)
        edges = _by_key(ev)
        declared = [p for p in self.key["pairs"] if p["declared"]]
        self.assertEqual(len(declared), len(flagged))
        for pair in declared:
            want = pair.get("expected_label_sqlserver", pair["expected_label"])
            self.assertEqual(edges[_pair_key(pair)].trust_level, want, pair["id"])
        self.assertIn("not_trusted", edges[_pair_key(next(p for p in self.key["pairs"] if p["id"] == "not_trusted_fk"))].corroboration_flags)
        self.assertIn("disabled", edges[_pair_key(next(p for p in self.key["pairs"] if p["id"] == "disabled_fk"))].corroboration_flags)

    def test_candidate_set_is_exactly_what_the_rules_generate(self) -> None:
        names = fx._Names(self.variant)  # noqa: SLF001
        want = set()
        for c in fx._candidate_pairs():  # noqa: SLF001
            ct, ccols, pt, pcols = c["key"]
            want.add((names.table(ct), tuple(names.col(ct, x) for x in ccols), names.table(pt), tuple(names.col(pt, x) for x in pcols)))
        self.assertEqual(set(self.edges), want)
        self.assertEqual(self.ev.candidates_total, len(want))
        self.assertEqual(self.ev.candidates_checked, len(want))
        self.assertEqual(len(self.ev.edges), len(want))

    def test_every_other_candidate_satisfies_the_property_not_an_exact_label(self) -> None:
        oc = self.key["other_candidates"]
        designed = {_pair_key(p) for p in self.key["pairs"]}
        others = [e for k, e in self.edges.items() if k not in designed]
        self.assertGreater(len(others), 5)
        for e in others:
            self.assertNotIn(e.trust_level, oc["must_not_be"], _edge_key(e))
            self.assertIn(e.trust_level, oc["allowed_labels"], _edge_key(e))
            self.assertFalse(e.accepted)
        decoys = {p["id"] for p in self.key["pairs"]} & set(oc["decoy_pair_ids"])
        for pair in self.key["pairs"]:
            if pair["id"] in decoys:
                self.assertIn(self.edges[_pair_key(pair)].trust_level, ("corroboration_needed", "rejected"), pair["id"])

    def test_never_accept_property(self) -> None:
        for e in self.ev.edges:
            self.assertIn(e.trust_level, _LABELS)
            self.assertEqual(e.accepted, e.trust_level == je.VERIFIED, _edge_key(e))
            if e.trust_level == je.VERIFIED:
                self.assertTrue({"declared_fk", "view_sql"} & set(e.sources), _edge_key(e))
            if not ({"declared_fk", "view_sql"} & set(e.sources)):
                self.assertIn(e.trust_level, (je.INFERRED, je.CORROBORATION, je.REJECTED), _edge_key(e))
            self.assertTrue(e.status_text)
            self.assertNotIn("accepted by you", e.status_text.lower())
        proven = [e for e in self.ev.edges if e.trust_level == je.VERIFIED]
        self.assertTrue(proven)
        for e in proven:
            self.assertIn("proven", e.status_text.lower())

    def test_edge_schema_and_evidence(self) -> None:
        for e in self.ev.edges:
            for field in ("rel_id", "from_table", "from_cols", "to_table", "to_cols", "alias", "cardinality", "bridge_allocation_rule", "trust_level", "corroboration_flags"):
                self.assertTrue(hasattr(e, field), field)
            self.assertIn(e.cardinality, ("one_to_one", "many_to_one"))
            self.assertTrue(e.evidence, _edge_key(e))
            self.assertIn("inclusion", {x.kind for x in e.evidence})
        ids = [e.rel_id for e in self.ev.edges]
        self.assertEqual(len(ids), len(set(ids)))
        orphan = self.edges[_pair_key(next(p for p in self.key["pairs"] if p["id"] == "orphan_pair"))]
        note = next(x for x in orphan.evidence if x.kind == "orphan_share")
        self.assertAlmostEqual(note.value, 0.15)
        self.assertEqual(note.count, 30)
        self.assertAlmostEqual(orphan.inclusion, 0.85)

    def test_relationship_label_questions_are_one_blind_spot_per_label_with_a_count(self) -> None:
        spots = [b for b in self.ev.blind_spots if b.reason_id == "relationship_label_items"]
        labels = [b.label for b in spots]
        self.assertEqual(len(labels), len(set(labels)), "one blind spot per label")
        for label in self.key["expected_blind_spots"]["relationship_label_items"]:
            self.assertIn(label, labels, label)
        self.assertNotIn(je.VERIFIED, labels)
        for b in spots:
            self.assertEqual(b.count, sum(1 for e in self.ev.edges if e.trust_level == b.label), b.label)
            self.assertTrue(b.message)
            self.assertIsNone(b.rel_id)

    def test_no_sensitive_unchecked_or_measure_column_is_ever_joined(self) -> None:
        sens = {(s["table"], s["column"]) for s in self.key["sensitive_set"]}
        measure = {(t["name"], c["name"]) for t in self.key["tables"] for c in t["columns"] if c["type"] == "decimal"}
        self.assertTrue(measure)
        for e in self.ev.edges:
            for side in ((e.from_table, e.from_cols), (e.to_table, e.to_cols)):
                for col in side[1]:
                    self.assertNotIn((side[0], col), sens, _edge_key(e))
                    self.assertNotIn((side[0], col), measure, _edge_key(e))
        hidden = {(t.name, c.name) for t in self.snap.tables for c in t.columns if c.sensitive or c.unreadable or not c.checked}
        for e in self.ev.edges:
            for col in e.from_cols:
                self.assertNotIn((e.from_table, col), hidden)
            for col in e.to_cols:
                self.assertNotIn((e.to_table, col), hidden)

    def test_output_holds_no_data_value(self) -> None:
        blob = self.ev.model_dump_json()
        for needle in ("example.invalid", "$2b$", "+1-555", "person001", "C000123"):
            self.assertNotIn(needle, blob, needle)
        hidden_tables = set(self.key["names_must_be_absent_from_outputs"]["tables"])
        for e in self.ev.edges:
            self.assertNotIn(e.from_table, hidden_tables)
            self.assertNotIn(e.to_table, hidden_tables)

    def test_no_statement_was_refused_by_the_guard(self) -> None:
        self.assertNotIn("join_check_failed", {b.reason_id for b in self.ev.blind_spots})
        self.assertGreater(self.ev.queries_used, self.snap.queries_used)

    def test_competing_paths_only_from_the_shared_source_columns(self) -> None:
        ambiguous = {k for k, e in self.edges.items() if e.trust_level == je.AMBIGUOUS}
        want = {_pair_key(p) for p in self.key["pairs"] if p["expected_label"] == "ambiguous"}
        self.assertEqual(ambiguous, want)
        self.assertEqual(len(want), 2)
        self.assertEqual({k[0] for k in want}, {self.key["pairs"][[p["id"] for p in self.key["pairs"]].index("competing_path_direct")]["from"]["table"]})

    def test_role_playing_edges_are_kept_and_flagged(self) -> None:
        opened = next(p for p in self.key["pairs"] if p["id"] == "role_playing_opened")
        closed = next(p for p in self.key["pairs"] if p["id"] == "role_playing_closed")
        for p in (opened, closed):
            e = self.edges[_pair_key(p)]
            self.assertTrue(e.role_playing)
            self.assertEqual(e.trust_level, je.VERIFIED)
            self.assertIsNone(e.competing_group)
        self.assertNotEqual(self.edges[_pair_key(opened)].alias, self.edges[_pair_key(closed)].alias)


class RenamedFixtureEvidenceTests(FixtureEvidenceTests):
    """Name-blind check (A11): the same labels for Arabic and transliterated names."""

    variant = "renamed"

    def test_labels_equal_the_base_variant_pair_by_pair(self) -> None:
        base = _key("base")
        got = {p["id"]: self.edges[_pair_key(p)].trust_level for p in self.key["pairs"]}
        want = {p["id"]: p["expected_label"] for p in base["pairs"]}
        self.assertEqual(got, want)


# --------------------------------------------------------------------------------------------------
# Mini worlds: contract vectors
# --------------------------------------------------------------------------------------------------
class VectorTests(unittest.TestCase):
    def _run(self, main_sql: list[str], cfg: EngineConfig | None = None) -> tuple[discovery.Snapshot, je.JoinEvidence]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        g2 = _mini_world(tmp.name, main_sql)
        return _propose(g2, cfg or _cfg())

    def test_sem_join_003_dense_surrogate_with_declared_fk_and_role_playing_dates(self) -> None:
        sql = [
            "CREATE TABLE dim_priority (priority_id INTEGER PRIMARY KEY, label TEXT NOT NULL)",
            "CREATE TABLE dim_date (date_id INTEGER PRIMARY KEY, day_text TEXT NOT NULL)",
            "CREATE TABLE fact_tickets (ticket_id INTEGER PRIMARY KEY, priority_id INTEGER NOT NULL, opened_date_id INTEGER NOT NULL,"
            " closed_date_id INTEGER, team TEXT NOT NULL,"
            " FOREIGN KEY (priority_id) REFERENCES dim_priority (priority_id),"
            " FOREIGN KEY (opened_date_id) REFERENCES dim_date (date_id),"
            " FOREIGN KEY (closed_date_id) REFERENCES dim_date (date_id))",
            *_inserts("dim_priority", [(1, "low"), (2, "mid"), (3, "high")]),
            *_inserts("dim_date", [(20261200 + d, f"day {d}") for d in range(1, 11)]),
            *_inserts(
                "fact_tickets",
                [(100 + i, 1 + i % 3, 20261201 + i % 10, None if i % 3 == 0 else 20261201 + (i + 2) % 10, ["Tier one", "Tier two"][i % 2]) for i in range(12)],
            ),
        ]
        _, ev = self._run(sql)  # DEFAULT settings (ruling R13): the 3-row declared key is counted, never read
        edges = _by_key(ev)
        priority = edges[("fact_tickets", ("priority_id",), "dim_priority", ("priority_id",))]
        self.assertEqual(priority.trust_level, je.VERIFIED)
        self.assertEqual(priority.key_domain, 3)  # K = 3 < 20: the dense key stays verified-proof through the declared FK
        self.assertEqual(priority.orphan_rows, 0)
        opened = edges[("fact_tickets", ("opened_date_id",), "dim_date", ("date_id",))]
        closed = edges[("fact_tickets", ("closed_date_id",), "dim_date", ("date_id",))]
        for e in (opened, closed):
            self.assertEqual(e.trust_level, je.VERIFIED)
            self.assertTrue(e.role_playing)
            self.assertIsNone(e.competing_group)

    def test_sem_inf_015_fifteen_percent_orphans_cap_at_inferred(self) -> None:
        promos = [1000 + 13 * i for i in range(40)]
        valid = [(i + 1, promos[(i * 7) % 34]) for i in range(85)]
        orphans = [(86 + j, 9001 + j % 5) for j in range(15)]
        sql = [
            "CREATE TABLE dim_promo (promo_id INTEGER PRIMARY KEY, promo_text TEXT NOT NULL)",
            "CREATE TABLE fact_orders (order_id INTEGER PRIMARY KEY, promo_code_id INTEGER NOT NULL)",
            *_inserts("dim_promo", [(p, f"promo {i}") for i, p in enumerate(promos)]),
            *_inserts("fact_orders", valid + orphans),
        ]
        _, ev = self._run(sql)
        e = _by_key(ev)[("fact_orders", ("promo_code_id",), "dim_promo", ("promo_id",))]
        self.assertEqual(e.trust_level, je.INFERRED)
        self.assertAlmostEqual(e.inclusion, 0.85)
        self.assertLess(e.inclusion, float(_cfg().get("auto_build.inclusion_min_share")))
        self.assertFalse(e.accepted)
        self.assertIn("orphans", e.corroboration_flags)
        self.assertAlmostEqual(next(x for x in e.evidence if x.kind == "orphan_share").value, 0.15)

    def test_sem_chance_013_dense_equal_ranges_are_corroboration_needed(self) -> None:
        sql = [
            "CREATE TABLE t_ticket_seq (seq_no INTEGER PRIMARY KEY, note TEXT NOT NULL)",
            "CREATE TABLE t_asset_batch (batch_no INTEGER PRIMARY KEY, note TEXT NOT NULL)",
            *_inserts("t_ticket_seq", [(i, f"ticket {i}") for i in range(1, 51)]),
            *_inserts("t_asset_batch", [(i, f"asset {i}") for i in range(1, 51)]),
        ]
        _, ev = self._run(sql)
        edges = _by_key(ev)
        for key in (("t_ticket_seq", ("seq_no",), "t_asset_batch", ("batch_no",)), ("t_asset_batch", ("batch_no",), "t_ticket_seq", ("seq_no",))):
            e = edges[key]
            self.assertEqual(e.trust_level, je.CORROBORATION, key)
            self.assertEqual(e.chance_p, 1.0)  # N = 50, K = 50, n = 50
            self.assertEqual((e.key_domain, e.child_distinct, e.overlap), (50, 50, 50))
            self.assertFalse(e.accepted)
            self.assertNotEqual(e.trust_level, je.VERIFIED)

    def test_sem_graph_020_subset_distinct_fk_aliases_kept_competing_two_hop_flagged(self) -> None:
        sql = [
            "CREATE TABLE dim_store (store_id INTEGER PRIMARY KEY, store_name TEXT NOT NULL)",
            "CREATE TABLE store_map (store_id INTEGER PRIMARY KEY, map_text TEXT NOT NULL, FOREIGN KEY (store_id) REFERENCES dim_store (store_id))",
            "CREATE TABLE fact_sales (sale_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL, backup_store_id INTEGER NOT NULL,"
            " FOREIGN KEY (store_id) REFERENCES dim_store (store_id), FOREIGN KEY (store_id) REFERENCES store_map (store_id),"
            " FOREIGN KEY (backup_store_id) REFERENCES dim_store (store_id))",
            *_inserts("dim_store", [(100 + 3 * i, f"store {i}") for i in range(12)]),
            *_inserts("store_map", [(100 + 3 * i, f"map {i}") for i in range(12)]),
            *_inserts("fact_sales", [(i + 1, 100 + 3 * (i % 12), 100 + 3 * ((i + 5) % 12)) for i in range(30)]),
        ]
        _, ev = self._run(sql, _with_min_rows(_cfg(), 5))
        edges = _by_key(ev)
        e1 = edges[("fact_sales", ("store_id",), "dim_store", ("store_id",))]
        e4 = edges[("fact_sales", ("store_id",), "store_map", ("store_id",))]
        e2 = edges[("fact_sales", ("backup_store_id",), "dim_store", ("store_id",))]
        hop2 = edges[("store_map", ("store_id",), "dim_store", ("store_id",))]
        self.assertEqual((e1.trust_level, e4.trust_level), (je.AMBIGUOUS, je.AMBIGUOUS))
        self.assertEqual(e1.competing_group, e4.competing_group)
        self.assertEqual(e2.trust_level, je.VERIFIED)  # the distinct-FK alias is independent: ambiguity count 0
        self.assertIsNone(e2.competing_group)
        self.assertTrue(e2.role_playing and e1.role_playing)
        self.assertEqual(hop2.trust_level, je.VERIFIED)
        self.assertFalse(e1.accepted)

    def test_undeclared_pair_with_perfect_inclusion_and_tiny_p_is_inferred_never_verified(self) -> None:
        sql = [
            "CREATE TABLE dim_zone (zone_id INTEGER PRIMARY KEY, zone_text TEXT NOT NULL)",
            "CREATE TABLE fact_visit (visit_id INTEGER PRIMARY KEY, zone_ref INTEGER NOT NULL)",
            *_inserts("dim_zone", [(5000 + 17 * i, f"zone {i}") for i in range(30)]),
            *_inserts("fact_visit", [(i + 1, 5000 + 17 * (i % 30)) for i in range(90)]),
        ]
        _, ev = self._run(sql)
        e = _by_key(ev)[("fact_visit", ("zone_ref",), "dim_zone", ("zone_id",))]
        self.assertEqual(e.trust_level, je.INFERRED)
        self.assertEqual(e.inclusion, 1.0)
        self.assertLess(e.chance_p, 0.001)
        self.assertEqual(e.sources, ["inference"])
        self.assertFalse(e.accepted)

    def test_reject_when_nothing_matches_and_declared_fk_with_orphans_is_inferred_not_rejected(self) -> None:
        sql = [
            "CREATE TABLE dim_a (a_id INTEGER PRIMARY KEY, a_text TEXT NOT NULL)",
            "CREATE TABLE dim_b (b_id INTEGER PRIMARY KEY, b_text TEXT NOT NULL)",
            "CREATE TABLE fact_c (c_id INTEGER PRIMARY KEY, a_ref INTEGER NOT NULL, b_ref INTEGER NOT NULL, FOREIGN KEY (a_ref) REFERENCES dim_a (a_id))",
            *_inserts("dim_a", [(100 + i, f"a {i}") for i in range(30)]),
            *_inserts("dim_b", [(5000 + i, f"b {i}") for i in range(30)]),
            *_inserts("fact_c", [(i + 1, 100 + (i % 30) if i % 4 else 900 + i, 100 + (i % 30)) for i in range(40)]),
        ]
        _, ev = self._run(sql)
        edges = _by_key(ev)
        declared = edges[("fact_c", ("a_ref",), "dim_a", ("a_id",))]
        self.assertEqual(declared.trust_level, je.INFERRED)
        self.assertGreater(declared.orphan_rows, 0)
        rejected = edges[("fact_c", ("b_ref",), "dim_b", ("b_id",))]
        self.assertEqual(rejected.trust_level, je.REJECTED)
        self.assertEqual(rejected.inclusion, 0.0)
        self.assertIn(je.REJECTED, {b.label for b in ev.blind_spots})


# --------------------------------------------------------------------------------------------------
# Text keys (R5, X2) and view text
# --------------------------------------------------------------------------------------------------
class TextKeyTests(unittest.TestCase):
    def _text_world(self, keys: list[str], used: list[str]) -> tuple[discovery.Snapshot, je.JoinEvidence]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sql = [
            "CREATE TABLE dim_code (code_text TEXT PRIMARY KEY, label_text TEXT NOT NULL)",
            "CREATE TABLE fact_use (use_id INTEGER PRIMARY KEY, code_ref TEXT NOT NULL)",
            *_inserts("dim_code", [(k, f"label {i}") for i, k in enumerate(keys)]),
            *_inserts("fact_use", [(i + 1, u) for i, u in enumerate(used)]),
        ]
        return _propose(_mini_world(tmp.name, sql), _cfg())

    def test_short_keys_use_alphabet_to_the_power_of_the_length(self) -> None:
        alphabet = "abcde"
        keys = [a + b + c for a in alphabet for b in alphabet for c in alphabet][:40]
        used = keys[:30] * 2
        _, ev = self._text_world(keys, used)
        e = _by_key(ev)[("fact_use", ("code_ref",), "dim_code", ("code_text",))]
        # alphabet 5, L = 3 -> N = 125 (>= K = 40); K = 40, n = 30, overlap 30
        want = math.comb(40, 30) / math.comb(125, 30)
        self.assertAlmostEqual(e.chance_p / want, 1.0, places=9)
        self.assertEqual((e.key_domain, e.child_distinct, e.overlap), (40, 30, 30))

    def test_keys_longer_than_the_length_bound_use_the_domain_ceiling_floored_at_k(self) -> None:
        alphabet = "abcde"
        keys = [("ab" * 10) + a + b + c for a in alphabet for b in alphabet for c in alphabet][:40]  # length 23 > 16
        used = keys[:30] * 2
        _, ev = self._text_world(keys, used)
        e = _by_key(ev)[("fact_use", ("code_ref",), "dim_code", ("code_text",))]
        want = math.comb(40, 30) / math.comb(10**9, 30)  # N = 10^9 (X2), not 5^23
        self.assertAlmostEqual(e.chance_p / want, 1.0, places=6)
        self.assertEqual(e.trust_level, je.INFERRED)

    def test_child_with_more_distinct_values_than_the_parent_gets_p_one(self) -> None:
        alphabet = "abcde"
        keys = [a + b + c for a in alphabet for b in alphabet for c in alphabet][:25]
        used = [a + b + c for a in alphabet for b in alphabet for c in alphabet][:40]
        _, ev = self._text_world(keys, used)
        e = _by_key(ev)[("fact_use", ("code_ref",), "dim_code", ("code_text",))]
        self.assertEqual(e.chance_p, 1.0)
        self.assertIn("child_larger_than_parent", e.corroboration_flags)
        self.assertIn(e.trust_level, (je.CORROBORATION, je.REJECTED))


class ViewEvidenceTests(unittest.TestCase):
    def _world(self, view_sql: str, cfg: EngineConfig | None = None) -> je.JoinEvidence:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sql = [
            "CREATE TABLE dim_a (a_id INTEGER PRIMARY KEY, a_text TEXT NOT NULL)",
            "CREATE TABLE fact_b (b_id INTEGER PRIMARY KEY, a_ref INTEGER NOT NULL)",
            *_inserts("dim_a", [(2000 + 11 * i, f"a {i}") for i in range(30)]),
            *_inserts("fact_b", [(i + 1, 2000 + 11 * (i % 30)) for i in range(60)]),
            view_sql,
        ]
        return _propose(_mini_world(tmp.name, sql), cfg or _cfg())[1]

    def test_view_join_lifts_a_passing_pair_to_verified_proof_with_view_as_source(self) -> None:
        ev = self._world('CREATE VIEW v_join AS SELECT b.b_id, a.a_text FROM fact_b AS b INNER JOIN dim_a AS a ON b.a_ref = a.a_id')
        e = _by_key(ev)[("fact_b", ("a_ref",), "dim_a", ("a_id",))]
        self.assertEqual(e.trust_level, je.VERIFIED)
        self.assertEqual(e.sources, ["inference", "view_sql"])
        self.assertTrue(e.accepted)  # proven, shown as "proven", never as "accepted by you"
        self.assertIn("proven", e.status_text.lower())

    def test_without_the_view_the_same_pair_is_only_inferred(self) -> None:
        ev = self._world("CREATE VIEW v_plain AS SELECT b_id FROM fact_b")
        e = _by_key(ev)[("fact_b", ("a_ref",), "dim_a", ("a_id",))]
        self.assertEqual(e.trust_level, je.INFERRED)
        self.assertFalse(e.accepted)

    def test_view_join_that_fails_the_checks_is_not_lifted(self) -> None:
        cfg = _with_auto(_cfg(), chance_overlap_alpha=0.0)
        ev = self._world("CREATE VIEW v_join AS SELECT b.b_id FROM fact_b AS b JOIN dim_a AS a ON b.a_ref = a.a_id", cfg)
        e = _by_key(ev)[("fact_b", ("a_ref",), "dim_a", ("a_id",))]
        self.assertEqual(e.trust_level, je.CORROBORATION)
        self.assertIn("view_sql", e.sources)

    def test_view_join_with_unqualified_columns_and_bracket_style_is_resolved(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        g2 = _mini_world(
            tmp.name,
            [
                "CREATE TABLE dim_a (a_id INTEGER PRIMARY KEY, a_text TEXT NOT NULL)",
                "CREATE TABLE fact_b (b_id INTEGER PRIMARY KEY, a_ref INTEGER NOT NULL)",
                *_inserts("dim_a", [(2000 + 11 * i, f"a {i}") for i in range(30)]),
                *_inserts("fact_b", [(i + 1, 2000 + 11 * (i % 30)) for i in range(60)]),
                'CREATE VIEW v_join AS SELECT b_id FROM fact_b JOIN dim_a ON a_ref = a_id',
            ],
        )
        _, ev = _propose(g2, _cfg())
        self.assertEqual(_by_key(ev)[("fact_b", ("a_ref",), "dim_a", ("a_id",))].trust_level, je.VERIFIED)

    def test_joins_that_match_no_candidate_are_counted_not_used(self) -> None:
        ev = self._world("CREATE VIEW v_odd AS SELECT b.b_id FROM fact_b AS b JOIN dim_a AS a ON b.b_id = a.a_text")
        self.assertIn("view_join_unmatched", {b.reason_id for b in ev.blind_spots})
        e = _by_key(ev)[("fact_b", ("a_ref",), "dim_a", ("a_id",))]
        self.assertNotIn("view_sql", e.sources)

    def test_sql_server_style_view_text_is_parsed(self) -> None:
        joiner = je._Joiner.__new__(je._Joiner)  # noqa: SLF001
        joiner.dialect = "tsql"
        joiner.tables = {}
        self.assertEqual(joiner.view_joins("dbo", "CREATE VIEW [dbo].[v] AS SELECT 1 FROM [dbo].[a] AS x JOIN [dbo].[b] AS y ON x.k = y.k"), [])
        self.assertIsNone(joiner.view_joins("dbo", "CREATE VIEW ((( broken"))


# --------------------------------------------------------------------------------------------------
# Caps, budget, failures, hidden columns
# --------------------------------------------------------------------------------------------------
class CapAndBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.key = _key("base")
        cls.cfg = _key_cfg(cls.key)
        cls.g2 = build_g2_sqlite(Path(cls._tmp.name) / "g2.db", "base")
        cls.snap = _sqlite_scan(cls.g2, cls.cfg)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_candidates_are_ranked_declared_then_view_then_others_and_cut_at_the_cap(self) -> None:
        declared = len(self.snap.foreign_keys)
        cfg = _with_auto(self.cfg, max_candidate_pairs=declared + 1)
        _, ev = _propose(self.g2, cfg, snap=self.snap)
        self.assertEqual(len(ev.edges), declared + 1)
        self.assertEqual(ev.candidates_checked, declared + 1)
        self.assertGreater(ev.candidates_total, declared + 1)
        fks = {(f.table, tuple(f.columns), f.ref_table, tuple(f.ref_columns)) for f in self.snap.foreign_keys}
        got = {_edge_key(e) for e in ev.edges}
        self.assertTrue(fks <= got)
        extra = next(e for e in ev.edges if _edge_key(e) not in fks)
        self.assertIn("view_sql", extra.sources)  # the first non-declared candidate is the view-evidenced one
        spots = [b for b in ev.blind_spots if b.reason_id == "limit_reached"]
        self.assertEqual(len(spots), 1)
        self.assertEqual(spots[0].count, ev.candidates_total - (declared + 1))
        self.assertTrue(spots[0].message)

    def test_cap_zero_checks_nothing(self) -> None:
        _, ev = _propose(self.g2, _with_auto(self.cfg, max_candidate_pairs=0), snap=self.snap)
        self.assertEqual(ev.edges, [])
        self.assertIn("limit_reached", {b.reason_id for b in ev.blind_spots})

    def test_query_budget_counts_every_statement_and_stops_cleanly(self) -> None:
        seen: list[int] = []
        for extra in (0, 1, 5, 20, 40, 60):
            cfg = _with_auto(self.cfg, max_discovery_queries=self.snap.queries_used + extra)
            count = {"n": 0}

            def wrap(conn: ReadOnlySqlConnector, count: dict = count) -> ReadOnlySqlConnector:
                real = conn.execute_query

                def counted(sql: str, params: Any = None) -> Any:
                    count["n"] += 1
                    return real(sql, params)

                conn.execute_query = counted  # type: ignore[method-assign]
                return conn

            _, ev = _propose(self.g2, cfg, snap=self.snap, wrap=wrap)
            self.assertLessEqual(ev.queries_used, self.snap.queries_used + extra, extra)
            self.assertEqual(ev.queries_used - self.snap.queries_used, count["n"], extra)
            self.assertIn("limit_reached", {b.reason_id for b in ev.blind_spots}, extra)
            seen.append(len(ev.edges))
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[0], 0)
        self.assertGreater(seen[-1], 0)

    def test_a_failing_statement_leaves_the_pair_out_and_records_the_error_type_only(self) -> None:
        def wrap(conn: ReadOnlySqlConnector) -> ReadOnlySqlConnector:
            real = conn.execute_query

            def flaky(sql: str, params: Any = None) -> Any:
                if "LEFT JOIN" in sql:
                    raise RuntimeError("driver failure with value person001@example.invalid")
                return real(sql, params)

            conn.execute_query = flaky  # type: ignore[method-assign]
            return conn

        _, ev = _propose(self.g2, self.cfg, snap=self.snap, wrap=wrap)
        self.assertEqual(ev.edges, [])
        spots = [b for b in ev.blind_spots if b.reason_id == "join_check_failed"]
        self.assertTrue(spots and all(b.error_type == "RuntimeError" for b in spots))
        self.assertNotIn("person001", ev.model_dump_json())
        self.assertNotIn("driver failure", ev.model_dump_json())

    def test_audit_event_carries_counts_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AuditStore(Path(tmp) / "audit.db")
            _, ev = _propose(self.g2, _with_auto(self.cfg, max_candidate_pairs=len(self.snap.foreign_keys)), snap=self.snap, store=store)
            blob = (Path(tmp) / "audit.db").read_bytes().decode("latin-1")
        self.assertIn("join_evidence_done", blob)
        for needle in ("person001", "example.invalid", "$2b$"):
            self.assertNotIn(needle, blob, needle)
        self.assertTrue(ev.edges)


class HiddenColumnTests(unittest.TestCase):
    def _world(self, sql: list[str]) -> Any:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return _mini_world(tmp.name, sql)

    def test_a_sensitive_column_is_never_a_join_side(self) -> None:
        rows = [(i + 1, f"user{i}@example.invalid") for i in range(30)]
        g2 = self._world(
            [
                "CREATE TABLE person (person_id INTEGER PRIMARY KEY, contact_email TEXT NOT NULL UNIQUE)",
                "CREATE TABLE log_line (line_id INTEGER PRIMARY KEY, contact_email TEXT NOT NULL, FOREIGN KEY (contact_email) REFERENCES person (contact_email))",
                *_inserts("person", rows),
                *_inserts("log_line", [(i + 1, rows[i % 30][1]) for i in range(60)]),
            ]
        )
        snap, ev = _propose(g2, _cfg())
        self.assertTrue(all(c.sensitive for t in snap.tables for c in t.columns if c.name == "contact_email"))
        self.assertEqual([e for e in ev.edges if "contact_email" in e.from_cols + e.to_cols], [])
        self.assertIn("join_column_hidden", {b.reason_id for b in ev.blind_spots})
        self.assertNotIn("example.invalid", ev.model_dump_json())

    def test_unchecked_columns_are_never_used(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        g2 = _mini_world(
            tmp.name,
            [
                "CREATE TABLE dim_a (a_id INTEGER PRIMARY KEY, a_text TEXT NOT NULL)",
                "CREATE TABLE fact_b (b_id INTEGER PRIMARY KEY, a_ref INTEGER NOT NULL)",
                *_inserts("dim_a", [(2000 + 11 * i, f"a {i}") for i in range(30)]),
                *_inserts("fact_b", [(i + 1, 2000 + 11 * (i % 30)) for i in range(60)]),
            ],
        )
        cfg = _cfg()
        snap = _sqlite_scan(g2, cfg)
        _, full = _propose(g2, cfg, snap=snap)
        self.assertIn(("fact_b", ("a_ref",), "dim_a", ("a_id",)), _by_key(full))
        edited = snap.model_copy(deep=True)
        for t in edited.tables:
            for c in t.columns:
                if c.name == "a_ref":
                    c.checked = False
        _, ev = _propose(g2, cfg, snap=edited)
        self.assertTrue(all("a_ref" not in e.from_cols + e.to_cols for e in ev.edges))
        # the same through a real budget stop of the structure scan: hidden as not_checked, so no join candidate
        for budget in range(1, 40):
            small = _with_auto(cfg, max_discovery_queries=budget)
            stopped = _sqlite_scan(g2, small)
            hidden = {(t.name, c.name) for t in stopped.tables for c in t.columns if c.sensitive_reason == "not_checked"}
            _, ev = _propose(g2, cfg, snap=stopped)
            for e in ev.edges:
                for col in e.from_cols:
                    self.assertNotIn((e.from_table, col), hidden, budget)
                for col in e.to_cols:
                    self.assertNotIn((e.to_table, col), hidden, budget)

    def test_a_decimal_measure_is_never_a_parent_or_a_child(self) -> None:
        g2 = self._world(
            [
                "CREATE TABLE price_list (price_no INTEGER PRIMARY KEY, price_amount REAL NOT NULL)",
                "CREATE TABLE fact_line (line_id INTEGER PRIMARY KEY, price_ref REAL NOT NULL, qty INTEGER NOT NULL)",
                *_inserts("price_list", [(i + 1, 10.25 + i * 0.25) for i in range(30)]),
                *_inserts("fact_line", [(i + 1, 10.25 + (i % 30) * 0.25, 1 + i % 3) for i in range(60)]),
            ]
        )
        _, ev = _propose(g2, _cfg())
        for e in ev.edges:
            self.assertNotIn("price_amount", e.from_cols + e.to_cols)
            self.assertNotIn("price_ref", e.from_cols + e.to_cols)


class PropertyTests(unittest.TestCase):
    """Seeded random worlds (hypothesis is not installed): invariants that must hold for every world."""

    def test_random_worlds_obey_the_label_rules(self) -> None:
        rng = random.Random(20261216)
        cfg = _cfg()
        share = float(cfg.get("auto_build.inclusion_min_share"))
        domain_min = int(cfg.get("auto_build.min_key_domain_size"))
        alpha = float(cfg.get("auto_build.chance_overlap_alpha"))
        reject = float(cfg.get("auto_build.reject_inclusion_max"))
        edges_seen = 0
        for world in range(12):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            n_parent = rng.randint(6, 45)
            step = rng.choice([1, 3, 17, 101])
            parents = [1000 + step * i for i in range(n_parent)]
            span = rng.randint(4, n_parent)
            bad = rng.choice([0, 0, 1, 3, 40])
            kids = [(i + 1, parents[(i * 5) % span]) for i in range(60 - bad)] + [(61 - j, 900000 + j) for j in range(bad)]
            declared = rng.random() < 0.4
            fk = ", FOREIGN KEY (p_ref) REFERENCES dim_p (p_id)" if declared else ""
            g2 = _mini_world(
                tmp.name,
                [
                    "CREATE TABLE dim_p (p_id INTEGER PRIMARY KEY, p_text TEXT NOT NULL)",
                    f"CREATE TABLE fact_k (k_id INTEGER PRIMARY KEY, p_ref INTEGER NOT NULL{fk})",
                    *_inserts("dim_p", [(p, f"p {p}") for p in parents]),
                    *_inserts("fact_k", sorted(set(kids))),
                ],
            )
            _, ev = _propose(g2, _with_min_rows(cfg, 3))
            for e in ev.edges:
                edges_seen += 1
                self.assertEqual(e.accepted, e.trust_level == je.VERIFIED)
                if not ({"declared_fk", "view_sql"} & set(e.sources)):
                    self.assertNotEqual(e.trust_level, je.VERIFIED, (world, _edge_key(e)))
                    if e.inclusion <= reject:
                        self.assertEqual(e.trust_level, je.REJECTED, (world, _edge_key(e)))
                    else:
                        if e.key_domain < domain_min or e.chance_p is None or e.chance_p > alpha:
                            self.assertEqual(e.trust_level, je.CORROBORATION, (world, _edge_key(e)))
                        else:
                            self.assertEqual(e.trust_level, je.INFERRED, (world, _edge_key(e)))
                            if e.inclusion < share:  # below the minimum share: a cap with the orphan note, not a rejection
                                self.assertIn("orphans", e.corroboration_flags, (world, _edge_key(e)))
                else:
                    self.assertEqual(e.trust_level, je.VERIFIED if e.orphan_rows == 0 else je.INFERRED, (world, _edge_key(e)))
                self.assertGreaterEqual(e.inclusion, 0.0)
                self.assertLessEqual(e.inclusion, 1.0)
                if e.chance_p is not None:
                    self.assertTrue(0.0 <= e.chance_p <= 1.0)
        self.assertGreater(edges_seen, 12)


# --------------------------------------------------------------------------------------------------
# Audit r1 fixes (MAJOR-1, MAJOR-2, R13 key columns with few values, minors)
# --------------------------------------------------------------------------------------------------
class AuditRound1Tests(unittest.TestCase):
    def _run(self, sql: list[str], cfg: EngineConfig | None = None, store: AuditStore | None = None) -> tuple[discovery.Snapshot, je.JoinEvidence]:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        return _propose(_mini_world(tmp.name, sql), cfg or _cfg(), store=store)

    def test_downstream_role_playing_dimension_does_not_make_the_fact_fk_ambiguous(self) -> None:
        # MAJOR-1: dim_product reaches dim_date twice (made / sold); fact_sales has ONE declared FK, to dim_product
        sql = [
            "CREATE TABLE dim_date (date_id INTEGER PRIMARY KEY, day_text TEXT NOT NULL)",
            "CREATE TABLE dim_product (product_id INTEGER PRIMARY KEY, made_date_id INTEGER NOT NULL, sold_date_id INTEGER NOT NULL,"
            " FOREIGN KEY (made_date_id) REFERENCES dim_date (date_id), FOREIGN KEY (sold_date_id) REFERENCES dim_date (date_id))",
            "CREATE TABLE fact_sales (sale_id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, FOREIGN KEY (product_id) REFERENCES dim_product (product_id))",
            *_inserts("dim_date", [(1000 + 7 * d, f"day {d}") for d in range(30)]),
            *_inserts("dim_product", [(500 + 3 * p, 1000 + 7 * (p % 30), 1000 + 7 * ((p + 4) % 30)) for p in range(25)]),
            *_inserts("fact_sales", [(i + 1, 500 + 3 * (i % 25)) for i in range(60)]),
        ]
        _, ev = self._run(sql)
        edges = _by_key(ev)
        sale = edges[("fact_sales", ("product_id",), "dim_product", ("product_id",))]
        self.assertEqual(sale.trust_level, je.VERIFIED)
        self.assertIsNone(sale.competing_group)
        for col in ("made_date_id", "sold_date_id"):  # the role-playing pair itself is still verified-proof with the flag (R1)
            e = edges[("dim_product", (col,), "dim_date", ("date_id",))]
            self.assertEqual(e.trust_level, je.VERIFIED)
            self.assertTrue(e.role_playing)

    def test_dense_unrelated_integer_ranges_over_the_exact_limit_are_corroboration_needed(self) -> None:
        # MAJOR-2 end to end: parent 1..6000, child 3001..8000 (inclusion 0.6, K = 6000, N = 8000 > exact_p_max_population)
        sql = [
            "CREATE TABLE dim_big (big_id INTEGER PRIMARY KEY, big_text TEXT NOT NULL)",
            "CREATE TABLE fact_other (other_id INTEGER PRIMARY KEY, ref_value INTEGER NOT NULL)",
            "WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM s WHERE n < 6000) INSERT INTO dim_big SELECT n, 'big' FROM s",
            "WITH RECURSIVE s(n) AS (SELECT 3001 UNION ALL SELECT n + 1 FROM s WHERE n < 8000) INSERT INTO fact_other SELECT n + 100000, n FROM s",
        ]
        _, ev = self._run(sql)
        e = _by_key(ev)[("fact_other", ("ref_value",), "dim_big", ("big_id",))]
        self.assertEqual(e.trust_level, je.CORROBORATION)
        self.assertEqual(e.chance_p, 1.0)
        self.assertAlmostEqual(e.inclusion, 0.6, places=6)

    # ---- R13: a declared key with too few values is counted, never read -------------------------------------------
    def _tiny_key_world(self, label: str = "priority_id", base: int = 6173) -> list[str]:
        return [
            f"CREATE TABLE dim_priority ({label} INTEGER PRIMARY KEY, label TEXT NOT NULL)",
            f"CREATE TABLE fact_tickets (ticket_id INTEGER PRIMARY KEY, {label} INTEGER NOT NULL, FOREIGN KEY ({label}) REFERENCES dim_priority ({label}))",
            *_inserts("dim_priority", [(base, "low"), (base + 1, "mid"), (base + 2, "high")]),
            *_inserts("fact_tickets", [(100 + i, base + i % 3) for i in range(12)]),
        ]

    def test_r13_masked_key_of_a_three_row_table_gives_its_declared_link_with_counts_only(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = AuditStore(Path(tmp) / "audit.db")
            snap, ev = self._run(self._tiny_key_world(), store=store)
            blob = (Path(tmp) / "audit.db").read_bytes().decode("latin-1")
        col = next(c for t in snap.tables if t.name == "dim_priority" for c in t.columns if c.name == "priority_id")
        self.assertTrue(col.sensitive)  # stays hidden in the snapshot
        self.assertEqual(col.sensitive_reason, "too_few_values")
        self.assertTrue(col.key_few_values)
        e = _by_key(ev)[("fact_tickets", ("priority_id",), "dim_priority", ("priority_id",))]
        self.assertEqual(e.trust_level, je.VERIFIED)
        self.assertEqual((e.key_domain, e.orphan_rows, e.checked_rows), (3, 0, 12))
        self.assertIsNone(e.chance_p)  # no N, no p: that needs a value range
        # 0 values of the hidden key anywhere: its table in the snapshot, the join evidence, the blind spots, the audit file
        # (the visible child column keeps the min/max S2 always showed for visible columns)
        parent_table = next(t for t in snap.tables if t.name == "dim_priority")
        everything = parent_table.model_dump_json() + ev.model_dump_json() + json.dumps([b.model_dump() for b in ev.blind_spots]) + blob
        self.assertNotRegex(everything, r"\b617[345]\b")
        self.assertTrue(all(c.min_value is None and c.max_value is None for c in parent_table.columns if c.name == "priority_id"))

    def test_r13_no_value_range_or_value_fetch_is_ever_asked_for_a_key_few_column(self) -> None:
        asked: list[str] = []

        def wrap(conn: ReadOnlySqlConnector) -> ReadOnlySqlConnector:
            real = conn.execute_query

            def spy(sql: str, params: Any = None) -> Any:
                asked.append(sql)
                return real(sql, params)

            conn.execute_query = spy  # type: ignore[method-assign]
            return conn

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        snap = _sqlite_scan(_mini_world(tmp.name, self._tiny_key_world()), _cfg())
        asked.clear()
        _propose(_mini_world(tempfile.mkdtemp(dir=tmp.name), self._tiny_key_world()), _cfg(), snap=snap, wrap=wrap)
        self.assertTrue(asked)
        for sql in asked:
            if "DIM_PRIORITY" in sql.upper() and "EXISTS" not in sql.upper():  # statements that scan the 3-row key table itself
                self.assertNotIn("MIN(", sql.upper(), sql)
                self.assertNotIn("MAX(", sql.upper(), sql)
                self.assertFalse(sql.upper().startswith("SELECT DISTINCT"), sql)

    def test_r13_phone_like_column_name_keeps_the_key_fully_hidden(self) -> None:
        snap, ev = self._run(self._tiny_key_world("phone_number"))
        col = next(c for t in snap.tables if t.name == "dim_priority" for c in t.columns if c.name == "phone_number")
        self.assertTrue(col.sensitive)
        self.assertFalse(col.key_few_values)  # the name pattern wins
        self.assertEqual([e for e in ev.edges if "phone_number" in e.from_cols + e.to_cols], [])
        self.assertIn("join_column_hidden", {b.reason_id for b in ev.blind_spots})
        self.assertNotRegex(next(t for t in snap.tables if t.name == "dim_priority").model_dump_json() + ev.model_dump_json(), r"\b617[345]\b")

    def test_r13_phone_like_values_in_a_declared_integer_key_leak_no_value_min_max_or_p(self) -> None:
        # the 3-row key holds phone-like numbers; the child side is hidden by the value pattern, so no edge may appear with a
        # range or a p, and no number may appear in any output
        snap, ev = self._run(self._tiny_key_world("line_no", base=5551230001))
        text = snap.model_dump_json() + ev.model_dump_json()
        self.assertNotIn("555123", text)
        self.assertTrue(all(e.chance_p is None for e in ev.edges if "line_no" in e.from_cols + e.to_cols))
        self.assertTrue(all(x.kind != "chance_overlap" for e in ev.edges if "line_no" in e.from_cols + e.to_cols for x in e.evidence))

    def test_r13_a_text_key_with_few_values_stays_hidden(self) -> None:
        sql = [
            "CREATE TABLE dim_tag (tag_id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE)",
            "CREATE TABLE fact_t (t_id INTEGER PRIMARY KEY, code TEXT NOT NULL, FOREIGN KEY (code) REFERENCES dim_tag (code))",
            *_inserts("dim_tag", [(1, "aa"), (2, "bb"), (3, "cc")]),
            *_inserts("fact_t", [(i + 1, ["aa", "bb", "cc"][i % 3]) for i in range(12)]),
        ]
        snap, ev = self._run(sql)
        code = next(c for t in snap.tables if t.name == "dim_tag" for c in t.columns if c.name == "code")
        self.assertTrue(code.sensitive)
        self.assertEqual([e for e in ev.edges if "code" in e.from_cols + e.to_cols], [])

    # ---- minors ---------------------------------------------------------------------------------------------
    def test_m1_view_join_with_orphans_is_not_lifted_to_verified_proof(self) -> None:
        sql = [
            "CREATE TABLE dim_a (a_id INTEGER PRIMARY KEY, a_text TEXT NOT NULL)",
            "CREATE TABLE fact_b (b_id INTEGER PRIMARY KEY, a_ref INTEGER NOT NULL)",
            *_inserts("dim_a", [(2000 + 11 * i, f"a {i}") for i in range(40)]),
            *_inserts("fact_b", [(i + 1, 2000 + 11 * (i % 30) if i < 98 else 99999) for i in range(100)]),  # 2 % orphans, 31 distinct <= K = 40
            "CREATE VIEW v_join AS SELECT b.b_id FROM fact_b AS b JOIN dim_a AS a ON b.a_ref = a.a_id",
        ]
        _, ev = self._run(sql, _with_auto(_cfg(), inclusion_min_share=0.9))
        e = _by_key(ev)[("fact_b", ("a_ref",), "dim_a", ("a_id",))]
        self.assertGreater(e.orphan_rows, 0)
        self.assertNotEqual(e.trust_level, je.VERIFIED)
        self.assertFalse(e.accepted)

    def test_m2_r14_a_view_join_with_a_small_key_domain_is_not_lifted(self) -> None:
        # R14: plan A8 "checks pass" wins: the domain-size and chance checks also apply to a view-SQL lift
        sql = [
            "CREATE TABLE dim_s (s_id INTEGER PRIMARY KEY, s_text TEXT NOT NULL)",
            "CREATE TABLE fact_s (f_id INTEGER PRIMARY KEY, s_ref INTEGER NOT NULL)",
            *_inserts("dim_s", [(700 + 13 * i, f"s {i}") for i in range(8)]),
            *_inserts("fact_s", [(i + 1, 700 + 13 * (i % 8)) for i in range(40)]),
            "CREATE VIEW v_s AS SELECT f.f_id FROM fact_s AS f JOIN dim_s AS s ON f.s_ref = s.s_id",
        ]
        _, ev = self._run(sql)
        e = _by_key(ev)[("fact_s", ("s_ref",), "dim_s", ("s_id",))]
        self.assertIn("view_sql", e.sources)
        self.assertEqual(e.trust_level, je.CORROBORATION)
        self.assertEqual(e.key_domain, 8)

    def test_m3_budget_spent_while_profiling_reports_what_was_not_checked(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        g2 = build_g2_sqlite(Path(tmp.name) / "g2.db", "base")
        snap = _sqlite_scan(g2, _key_cfg(_key("base")))
        cfg = _with_auto(_key_cfg(_key("base")), max_discovery_queries=snap.queries_used)
        _, ev = _propose(g2, cfg, snap=snap)
        spots = [b for b in ev.blind_spots if b.reason_id == "limit_reached"]
        self.assertEqual(len(spots), 1)
        self.assertEqual(spots[0].count, len(snap.foreign_keys))
        self.assertGreater(spots[0].count, 0)


# --------------------------------------------------------------------------------------------------
# Boundary checks
# --------------------------------------------------------------------------------------------------
class EngineBoundaryTests(unittest.TestCase):
    def test_module_never_reads_the_answer_key_or_fixtures(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "engine" / "join_evidence.py").read_text(encoding="utf-8")
        for needle in ("g2_answer_key", "fixtures", "testsupport", "autorag.tests"):
            self.assertNotIn(needle, text, needle)

    def test_every_join_message_is_defined_and_used(self) -> None:
        strings = yaml.safe_load((_KIT / "config" / "strings.en.yaml").read_text(encoding="utf-8"))
        messages = strings["messages"] if "messages" in strings else strings
        text = (Path(__file__).resolve().parents[1] / "engine" / "join_evidence.py").read_text(encoding="utf-8")
        for mid in messages:
            if str(mid).startswith("MSG-JOIN-BS-"):
                self.assertIn(f'"{str(mid)[len("MSG-JOIN-BS-"):]}"', text, mid)
        for label in (je.VERIFIED, je.INFERRED, je.CORROBORATION, je.REJECTED, je.AMBIGUOUS):
            self.assertIn(f"MSG-JOIN-STATUS-{label}", messages)
            self.assertTrue(_SVC.get_message(f"MSG-JOIN-STATUS-{label}"))

    def test_new_settings_come_from_config_not_code(self) -> None:
        for key in ("text_length_bound", "text_domain_base", "text_domain_exponent", "exact_p_max_population", "id_length", "audit_rule_id", "type_families"):
            self.assertIsNotNone(_SVC.engine_setting("join_evidence", key), key)


if __name__ == "__main__":
    unittest.main()
