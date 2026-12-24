"""WO-G2-DISC S1: static/structure tests for the G2 discovery fixture (SQLite + SQL Server script).

All tests here are model-free and offline. Live SQL Server checks run only when AUTORAG_LIVE_SQL=1.
The answer keys are read ONLY by this test module (never by engine code; see test_engine_never_reads_answer_key).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from autorag.tests.fixtures import g2_discovery as g2
from autorag.engine.join_evidence import table_name_score
from autorag.testsupport.g2_fixture_driver import compare_g2_snapshots

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_SQL = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_g2_fixture.sql"
_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_g2_fixture_db.ps1"
_KEY_DIR = _REPO_ROOT / "autorag" / "tests" / "fixtures"
_LABELS = {"verified-proof", "inferred", "corroboration_needed", "rejected", "ambiguous"}

_EMAIL_RE = re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+")
_PHONE_RE = re.compile(r"\+\d-\d{3}-\d{4}")
_HEX64_RE = re.compile(r"\b[0-9a-f]{64}\b")
_BCRYPT_RE = re.compile(r"\$2[aby]\$\d\d\$")
_CUSTREF_RE = re.compile(r"\bC\d{6}\b")
_NAME_TOKENS = ("password", "pwd", "hash", "salt", "secret", "token", "ssn", "iban", "card", "email", "phone", "mobile")
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _has_identifier(text: str, name: str) -> bool:
    """Whole-identifier match (case-sensitive): `role` does not match inside `role_playing`."""
    return re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", text) is not None


class _StructureTests:
    """Shared tests; concrete classes set `variant`."""

    variant = "base"

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.paths = g2.build_g2_sqlite(Path(cls._tmp.name) / f"g2_{cls.variant}.sqlite", variant=cls.variant)
        cls.key = json.loads((_KEY_DIR / g2.ANSWER_KEY_FILES[cls.variant]).read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    # ---- helpers -------------------------------------------------------------------------------
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.paths.main_path.as_posix()}?mode=ro", uri=True)
        conn.execute(f"ATTACH DATABASE 'file:{self.paths.ext_path.as_posix()}?mode=ro' AS {_q(self.paths.ext_alias)}")
        return conn

    def _sch(self) -> dict[str, str]:
        return self.key["schemas"]["sqlite"]

    def _tbl(self, sid: str, name: str) -> str:
        return f"{_q(self._sch()[sid])}.{_q(name)}"

    def _side(self, conn: sqlite3.Connection, side: dict) -> list[tuple]:
        cols = ", ".join(_q(c) for c in side["columns"])
        return conn.execute(f"SELECT {cols} FROM {self._tbl(side['schema'], side['table'])}").fetchall()

    def _metrics(self, conn: sqlite3.Connection, pair: dict) -> tuple[float, int]:
        child = [r for r in self._side(conn, pair["from"]) if all(v is not None for v in r)]
        parent = set(self._side(conn, pair["to"]))
        inclusion = sum(1 for r in child if r in parent) / len(child)
        return inclusion, len(parent)

    # ---- structure vs answer key -----------------------------------------------------------------
    def test_answer_key_file_matches_generator(self) -> None:
        self.assertEqual(self.key, g2.build_answer_key(self.variant))

    def test_two_schemas_attached(self) -> None:
        with closing(self._conn()) as conn:
            names = [r[1] for r in conn.execute("PRAGMA database_list")]
        self.assertEqual(sorted(names), sorted(self._sch().values()))
        self.assertEqual(len(names), 2)

    def test_tables_views_columns_pk_row_counts_match_key(self) -> None:
        with closing(self._conn()) as conn:
            for sid, sname in self._sch().items():
                found_tables = {r[0] for r in conn.execute(f"SELECT name FROM {_q(sname)}.sqlite_master WHERE type='table'")}
                self.assertEqual(found_tables, {t["name"] for t in self.key["tables"] if t["schema"] == sid}, sname)
                found_views = {r[0] for r in conn.execute(f"SELECT name FROM {_q(sname)}.sqlite_master WHERE type='view'")}
                self.assertEqual(found_views, {v["name"] for v in self.key["views"] if v["schema"] == sid}, sname)
            for t in self.key["tables"]:
                sname = self._sch()[t["schema"]]
                info = conn.execute(f"PRAGMA {_q(sname)}.table_info({_q(t['name'])})").fetchall()
                self.assertEqual([r[1] for r in info], [c["name"] for c in t["columns"]], t["name"])
                pk = [r[1] for r in sorted((r for r in info if r[5] > 0), key=lambda r: r[5])]
                self.assertEqual(pk, t["primary_key"], t["name"])
                self.assertEqual(bool(pk), t["has_primary_key"], t["name"])
                for r, c in zip(info, t["columns"]):
                    if c["name"] not in pk:
                        self.assertEqual(not r[3], c["nullable"], f"{t['name']}.{c['name']} nullable")
                n = conn.execute(f"SELECT COUNT(*) FROM {self._tbl(t['schema'], t['name'])}").fetchone()[0]
                self.assertEqual(n, t["row_count"], f"row count {t['name']}")
            for v in self.key["views"]:
                rows = conn.execute(f"SELECT * FROM {self._tbl(v['schema'], v['name'])}").fetchall()
                self.assertGreater(len(rows), 0, v["name"])

    def test_declared_foreign_keys_match_key(self) -> None:
        declared = []
        with closing(self._conn()) as conn:
            for t in self.key["tables"]:
                sname = self._sch()[t["schema"]]
                groups: dict[int, list] = {}
                for r in conn.execute(f"PRAGMA {_q(sname)}.foreign_key_list({_q(t['name'])})"):
                    groups.setdefault(r[0], []).append(r)
                for rows in groups.values():
                    rows.sort(key=lambda r: r[1])
                    declared.append(
                        (t["schema"], t["name"], tuple(r[3] for r in rows), t["schema"], rows[0][2], tuple(r[4] for r in rows))
                    )
            for sname in self._sch().values():
                self.assertEqual(conn.execute(f"PRAGMA {_q(sname)}.foreign_key_check").fetchall(), [], sname)
        expected = [
            (f["schema"], f["table"], tuple(f["columns"]), f["ref_schema"], f["ref_table"], tuple(f["ref_columns"]))
            for f in self.key["foreign_keys"]
        ]
        self.assertEqual(sorted(declared), sorted(expected))

    def test_minimum_object_inventory(self) -> None:
        key = self.key
        self.assertGreaterEqual(len(key["schemas"]["sqlite"]), 2)
        self.assertGreaterEqual(len(key["views"]), 2)
        self.assertTrue(any(len(v["joined_tables"]) == 2 for v in key["views"]), "a view joining two tables")
        self.assertTrue(any(len(f["columns"]) > 1 for f in key["foreign_keys"]), "composite declared FK")
        self.assertTrue(any(not t["has_primary_key"] for t in key["tables"]), "table without PK")
        self.assertEqual([t["name"] for t in key["tables"] if t["role"] == "excluded"], key["excluded_tables"])
        self.assertEqual([t["name"] for t in key["tables"] if t["role"] == "users_table"], [key["users_table"]])
        self.assertEqual(key["sqlite_comments"], "none")
        self.assertTrue(key["comments_sqlserver"], "SQL Server comments listed")

    def test_one_label_per_pair_and_all_labels_exercised(self) -> None:
        ids = [p["id"] for p in self.key["pairs"]]
        self.assertEqual(len(ids), len(set(ids)))
        used: set[str] = set()
        for p in self.key["pairs"]:
            self.assertIn(p["expected_label"], _LABELS, p["id"])
            used.add(p["expected_label"])
            if "expected_label_sqlserver" in p:
                self.assertIn(p["expected_label_sqlserver"], _LABELS, p["id"])
                used.add(p["expected_label_sqlserver"])
        self.assertEqual(_LABELS - used, set())
        oc = self.key["other_candidates"]
        self.assertEqual(oc["must_not_be"], ["verified-proof", "accepted"])
        self.assertEqual(oc["allowed_labels"], ["rejected", "corroboration_needed", "inferred"])
        self.assertTrue(oc["never_accepted"])
        self.assertEqual(oc["decoys_at_most"], "corroboration_needed")
        self.assertNotIn("candidate_pairs", self.key)
        self.assertNotIn("unlisted_pairs", self.key)
        decoys = set(oc["decoy_pair_ids"])
        self.assertEqual(decoys, {"chance_overlap_decoy", "small_domain_decoy", "name_identical_unrelated"})
        for p in self.key["pairs"]:
            if p["id"] in decoys:
                self.assertIn(p["expected_label"], ("corroboration_needed", "rejected"), p["id"])

    def test_candidate_rules_block(self) -> None:
        r = self.key["candidate_rules"]
        self.assertIn("declared PK/unique", r["parent_side"])
        self.assertIn("data-inferred", r["parent_side"])
        self.assertIn("view columns are not candidate sources", r["sources"])
        self.assertIn("evidence only", r["sources"])
        self.assertEqual(r["label_limits_combine"], "minimum")
        self.assertEqual(r["label_order_low_to_high"], ["rejected", "corroboration_needed", "inferred", "verified-proof"])
        self.assertEqual(self.key["expected_blind_spots"]["list_is"], "minimum_required")
        self.assertIn("standing_visibility_limit", self.key["expected_blind_spots"]["sqlite"])
        self.assertIn("too_few_values", self.key["expected_blind_spots"]["sqlserver"])
        self.assertIn("limit_reached", self.key["expected_blind_spots"]["conditional"])
        txt = json.dumps(r)
        for needle in (
            "same-table pairs are not generated",
            "never parents",
            "type-incompatible pairs are not generated",
            "overrides plan A8",
            "child distinct > parent distinct",
            "declared FKs only",
            "alphabet",
            "10^9",
            "L > 16",
            "never parents",
        ):
            self.assertIn(needle, txt, needle)
        cfg = self.key["config_for_tests"]
        self.assertEqual(cfg["auto_build.max_candidate_pairs"], 2000)
        self.assertEqual(cfg["auto_build.max_discovery_queries"], 5000)
        self.assertTrue(self.key["designed_pair_checks_assume_no_cut"])
        self.assertNotIn("candidate_pairs", self.key)
        note = self.key["sqlite_attach"]["note"]
        self.assertIn("tests only", note)
        self.assertIn("PRAGMA database_list", note)

    # ---- hand-computed checks of the designed pairs (arithmetic written here, no generator helpers) -----------
    @staticmethod
    def _hyper_p(n: int, k: int, big_n: int, overlap: int) -> float:
        """P(X >= overlap) for X ~ Hypergeometric(N=big_n, K=k, n); written out term by term. n > K gives p = 1 (R9)."""
        if n > k:
            return 1.0
        return sum(math.comb(k, x) * math.comb(big_n - k, n - x) for x in range(overlap, min(n, k) + 1)) / math.comb(big_n, n)

    def _pair(self, pid: str) -> dict:
        return next(p for p in self.key["pairs"] if p["id"] == pid)

    def _sets(self, conn: sqlite3.Connection, pair: dict) -> tuple[list, set]:
        kids = [r for r in self._side(conn, pair["from"]) if all(v is not None for v in r)]
        return kids, set(self._side(conn, pair["to"]))

    def _int_span(self, parent: set) -> int:
        vals = [r[0] for r in parent]
        return max(max(vals) - min(vals) + 1, len(vals))

    def test_hand_declared_fk_pair(self) -> None:
        p = self._pair("declared_fk_clean")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
            orphans = sum(1 for r in kids if r not in parent)
            # the database itself agrees: no orphans
            self.assertEqual(conn.execute(f'PRAGMA {_q(self._sch()["A"])}.foreign_key_check').fetchall(), [])
        self.assertEqual((orphans, len(parent), len(kids)), (0, 40, 200))
        self.assertEqual(p["expected_label"], "verified-proof")

    def test_hand_view_pair(self) -> None:
        p = self._pair("view_join")
        with closing(self._conn()) as conn:
            sql = " ".join(conn.execute(f"SELECT sql FROM {_q(self._sch()['A'])}.sqlite_master WHERE type='view' AND sql LIKE '%JOIN%'").fetchone())
            kids, parent = self._sets(conn, p)
        for ident in (p["from"]["table"], p["to"]["table"], p["from"]["columns"][0], p["to"]["columns"][0]):
            self.assertIn(_q(ident), sql)
        n_distinct = len({r[0] for r in kids})
        k = len(parent)
        big_n = self._int_span(parent)
        overlap = len({r[0] for r in kids} & {r[0] for r in parent})
        self.assertEqual((n_distinct, k, overlap, len(kids)), (60, 200, 60, 60))
        self.assertEqual(big_n, 598)  # 70000..70597
        self.assertLessEqual(self._hyper_p(n_distinct, k, big_n, overlap), 0.001)
        self.assertEqual(p["expected_label"], "verified-proof")
        self.assertEqual(p["source"], "view")

    def test_hand_competing_path(self) -> None:
        with closing(self._conn()) as conn:
            edges = []
            for t in self.key["tables"]:
                groups: dict[int, list] = {}
                for r in conn.execute(f"PRAGMA {_q(self._sch()[t['schema']])}.foreign_key_list({_q(t['name'])})"):
                    groups.setdefault(r[0], []).append(r)
                for rows in groups.values():
                    edges.append((t["name"], tuple(r[3] for r in sorted(rows, key=lambda r: r[1])), rows[0][2]))
        src = self._pair("competing_path_direct")["from"]
        routes = [e for e in edges if e[0] == src["table"] and e[1] == tuple(src["columns"])]
        self.assertEqual(len(routes), 2, "two declared routes leave the same source column set")
        direct = self._pair("competing_path_direct")
        via = self._pair("competing_path_via_map")
        hop2 = self._pair("competing_path_map_to_hub")
        # the second route really is route_fact -> hub_map -> dim_hub
        self.assertIn((hop2["from"]["table"], tuple(hop2["from"]["columns"]), hop2["to"]["table"]), edges)
        self.assertEqual(hop2["from"]["table"], via["to"]["table"])
        self.assertEqual(hop2["to"]["table"], direct["to"]["table"])
        # ambiguous only on the edges that start from the shared source column set (R7)
        self.assertEqual((direct["expected_label"], via["expected_label"]), ("ambiguous", "ambiguous"))
        self.assertEqual(hop2["expected_label"], "verified-proof")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, hop2)
        self.assertEqual(sum(1 for r in kids if r not in parent), 0)

    def test_hand_orphan_pair(self) -> None:
        p = self._pair("orphan_pair")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
        orphans = sum(1 for r in kids if r not in parent)
        self.assertEqual((orphans, len(kids)), (30, 200))
        self.assertAlmostEqual(1 - orphans / len(kids), 0.85)
        n, k = len({r[0] for r in kids}), len(parent)
        overlap = len({r[0] for r in kids} & {r[0] for r in parent})
        self.assertEqual((k, overlap), (40, 34))  # 34 of 40 promo ids are used by valid rows
        big_n = self._int_span(parent)
        self.assertLessEqual(self._hyper_p(n, k, big_n, overlap), 0.001)
        # inclusion 0.85 >= reject max (0.05), domain 40 >= 20, p <= alpha, share < 0.99 -> capped at inferred
        self.assertEqual(p["expected_label"], "inferred")

    def test_hand_text_zone_hub_pair(self) -> None:
        p = self._pair("text_overlap_pair")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
        a = {r[0] for r in kids}
        b = {r[0] for r in parent}
        overlap = len(a & b)
        self.assertEqual((len(a), len(b), overlap), (24, 25, 7))
        self.assertAlmostEqual(sum(1 for r in kids if (r[0],) in parent) / len(kids), 7 / 24, places=4)
        alphabet = set("".join(a | b))
        longest = max(len(v) for v in a | b)
        big_n = max(min(len(alphabet) ** longest, 10**9), len(b))  # SEMANTIC_CONTRACT.md:176
        self.assertEqual(big_n, 10**9)
        pval = self._hyper_p(len(a), len(b), big_n, overlap)
        self.assertLess(pval, 1e-9)
        # inclusion 0.29 >= 0.05, domain 25 >= 20, p <= alpha, inclusion < 0.99 -> inferred (capped)
        self.assertEqual(p["expected_label"], "inferred")

    def test_hand_n_greater_than_K_pair(self) -> None:
        p = self._pair("n_gt_N_pair")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
        a = {r[0] for r in kids}
        b = {r[0] for r in parent}
        big_n = self._int_span(parent)
        self.assertEqual((len(a), len(b), big_n), (90, 50, 50))
        self.assertGreater(len(a), len(b))  # n > K: p = 1 by rulings R6 and R9, inclusion computed as usual
        self.assertEqual(self._hyper_p(len(a), len(b), big_n, len(a & b)), 1.0)
        inclusion = sum(1 for r in kids if (r[0],) in parent) / len(kids)
        self.assertTrue(0.05 <= inclusion < 0.99, inclusion)
        self.assertEqual(p["expected_label"], "corroboration_needed")

    def test_rule_n_greater_than_K_gives_corroboration_needed_for_undesigned_pairs(self) -> None:
        """R9 (X1): the written rule and the code agree. Undesigned pairs whose child has more distinct values than the parent."""
        names = g2._Names(self.variant)  # noqa: SLF001
        cases = (
            ("dim_hub", "hub_name", "dim_zone", "zone_name"),  # n = 25 > K = 24
            ("fact_events", "event_id", "audit_note", "event_id"),  # n = 200 > K = 60 (reverse of the view pair)
            ("dim_hub", "hub_id", "hub_map", "hub_id"),  # n = 25 > K = 22 (reverse of the second hop)
        )
        by_key = {c["key"]: c for c in g2._candidate_pairs()}  # noqa: SLF001
        with closing(self._conn()) as conn:
            for ct, cc, pt, pc in cases:
                child = {r[0] for r in self._side(conn, {"schema": g2._table(ct).schema, "table": names.table(ct), "columns": [names.col(ct, cc)]})} - {None}  # noqa: SLF001
                parent = {r[0] for r in self._side(conn, {"schema": g2._table(pt).schema, "table": names.table(pt), "columns": [names.col(pt, pc)]})}  # noqa: SLF001
                self.assertGreater(len(child), len(parent), (ct, cc))
                cand = by_key[(ct, (cc,), pt, (pc,))]
                self.assertIsNone(cand["id"])
                self.assertEqual(cand["label"], "corroboration_needed", (ct, cc, pt, pc))

    # ---- X3: hand-computed p for the designed pairs whose label depends on p or on the domain -------------
    def test_hand_undeclared_real_join_p(self) -> None:
        p = self._pair("undeclared_real_join")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
        a = {r[0] for r in kids}
        b = {r[0] for r in parent}
        self.assertEqual((len(a), len(b), len(a & b)), (25, 25, 25))
        self.assertEqual((min(b), max(b)), (6000, 6000 + 17 * 24))  # partner ids step by 17
        big_n = max(max(b) - min(b) + 1, len(b))
        self.assertEqual(big_n, 409)
        # all 25 drawn values are inside the 25-value key set: p = C(25,25) * C(384,0) / C(409,25) = 1 / C(409,25)
        pval = self._hyper_p(len(a), len(b), big_n, len(a & b))
        self.assertEqual(pval, 1 / math.comb(409, 25))
        self.assertLessEqual(pval, 0.001)
        self.assertGreaterEqual(len(b), 20)
        self.assertEqual(p["inclusion"], 1.0)
        self.assertIn(table_name_score(p["from"]["columns"][0], p["to"]["table"]), {2, 3, 4})

    def test_hand_chance_overlap_decoy_p(self) -> None:
        p = self._pair("chance_overlap_decoy")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
        a = {r[0] for r in kids}
        b = {r[0] for r in parent}
        self.assertEqual((a, b), (set(range(1, 51)), set(range(1, 51))))
        big_n = max(max(b) - min(b) + 1, len(b))
        self.assertEqual(big_n, 50)
        # N = K = n = 50: the draw is the whole population, so overlap 50 has probability C(50,50) * C(0,0) / C(50,50) = 1
        self.assertEqual(self._hyper_p(len(a), len(b), big_n, len(a & b)), 1.0)
        self.assertGreater(1.0, 0.001)
        self.assertGreaterEqual(len(b), 20)  # the domain is large enough, so only p keeps it at corroboration_needed
        self.assertEqual(p["expected_label"], "corroboration_needed")

    def test_hand_name_identical_unrelated_p(self) -> None:
        p = self._pair("name_identical_unrelated")
        with closing(self._conn()) as conn:
            kids, parent = self._sets(conn, p)
        a = {r[0] for r in kids}
        b = {r[0] for r in parent}
        self.assertEqual((a, b), (set(range(1, 6)), set(range(1, 6))))
        big_n = max(max(b) - min(b) + 1, len(b))
        self.assertEqual(big_n, 5)
        self.assertEqual(self._hyper_p(len(a), len(b), big_n, len(a & b)), 1.0)  # N = K = n = 5
        self.assertLess(len(b), 20)  # K = 5 < 20 as well: two independent reasons for corroboration_needed
        self.assertEqual(p["expected_label"], "corroboration_needed")

    # ---- X4: the decimal measure column -------------------------------------------------------------
    def test_decimal_measure_column_exists_and_is_never_a_candidate(self) -> None:
        t = next(t for t in self.key["tables"] if t["schema"] == "A" and any(c["type"] == "decimal" for c in t["columns"]))
        col = next(c for c in t["columns"] if c["type"] == "decimal")
        self.assertEqual(t["role"], "regular")
        self.assertFalse(col["sensitive"])
        with closing(self._conn()) as conn:
            sname = self._sch()[t["schema"]]
            info = {r[1]: r[2] for r in conn.execute(f"PRAGMA {_q(sname)}.table_info({_q(t['name'])})")}
            values = [r[0] for r in conn.execute(f"SELECT {_q(col['name'])} FROM {self._tbl(t['schema'], t['name'])}")]
        self.assertEqual(info[col["name"]], "REAL")
        self.assertEqual(len(values), len(set(values)))  # unique: it WOULD be a parent if measures were allowed
        self.assertTrue(all(isinstance(v, float) for v in values))
        self.assertEqual(sum(1 for p in self.key["pairs"] if col["name"] in p["from"]["columns"] + p["to"]["columns"]), 0)
        names = g2._Names(self.variant)  # noqa: SLF001
        base_table, base_col = next((tb.name, c[0]) for tb in g2._TABLES for c in tb.cols if c[1] == "decimal")  # noqa: SLF001
        self.assertEqual((names.table(base_table), names.col(base_table, base_col)), (t["name"], col["name"]))
        for c in g2._candidate_pairs():  # noqa: SLF001
            ct, ccols, pt, pcols = c["key"]
            self.assertFalse(ct == base_table and base_col in ccols, c["key"])
            self.assertFalse(pt == base_table and base_col in pcols, c["key"])

    def test_competing_paths_found_in_fk_graph(self) -> None:
        """Two valid FK routes over the same column set between the same two tables = ambiguous (kit contract)."""
        edges = [(f["table"], tuple(f["columns"]), f["ref_table"]) for f in self.key["foreign_keys"]]
        found = set()
        for a, cols, b in edges:
            for a2, cols2, x in edges:
                if a2 == a and cols2 == cols and x != b:
                    for x2, _c, b2 in edges:
                        if x2 == x and b2 == b:
                            found |= {(a, cols, b), (a2, cols2, x), (x2, _c, b2)}
        self.assertEqual(len(found), 3)  # the route has three edges; only two start from the shared source
        amb = {p["id"] for p in self.key["pairs"] if p["expected_label"] == "ambiguous"}
        self.assertEqual(amb, {"competing_path_direct", "competing_path_via_map"})
        # role-playing FKs on DISTINCT column sets are not competing paths
        rp = [p for p in self.key["pairs"] if p.get("role_playing")]
        self.assertEqual(len(rp), 2)
        for p in rp:
            self.assertEqual(p["expected_label"], "verified-proof")

    def test_deterministic_content(self) -> None:
        def digest(paths: g2.G2Sqlite) -> str:
            h = hashlib.sha256()
            for p in (paths.main_path, paths.ext_path):
                with closing(sqlite3.connect(p)) as conn:
                    for line in conn.iterdump():
                        h.update(line.encode("utf-8"))
            return h.hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            again = g2.build_g2_sqlite(Path(tmp) / "again.sqlite", variant=self.variant)
            self.assertEqual(digest(self.paths), digest(again))

    # ---- designed join cases ---------------------------------------------------------------------
    def test_pair_metrics_match_data(self) -> None:
        with closing(self._conn()) as conn:
            for p in self.key["pairs"]:
                inclusion, domain = self._metrics(conn, p)
                self.assertAlmostEqual(inclusion, p["inclusion"], delta=0.005, msg=p["id"])
                self.assertEqual(domain, p["key_domain"], p["id"])

    def test_designed_cases_present(self) -> None:
        by_id = {p["id"]: p for p in self.key["pairs"]}
        self.assertEqual(by_id["declared_fk_clean"]["inclusion"], 1.0)
        self.assertEqual(by_id["declared_fk_clean"]["expected_label"], "verified-proof")
        undeclared = by_id["undeclared_real_join"]
        self.assertGreaterEqual(undeclared["key_domain"], 20)
        self.assertEqual(undeclared["inclusion"], 1.0)
        self.assertFalse(undeclared["declared"])
        self.assertAlmostEqual(by_id["orphan_pair"]["inclusion"], 0.85, delta=0.005)
        self.assertEqual(by_id["orphan_pair"]["orphan_rows"], 30)
        self.assertLess(by_id["small_domain_decoy"]["key_domain"], 20)
        self.assertEqual(by_id["small_domain_decoy"]["expected_label"], "corroboration_needed")
        self.assertEqual(by_id["chance_overlap_decoy"]["expected_label"], "corroboration_needed")
        self.assertEqual(by_id["role_playing_opened"]["expected_label"], "verified-proof")
        self.assertEqual(by_id["role_playing_closed"]["expected_label"], "verified-proof")
        self.assertTrue(by_id["role_playing_opened"]["role_playing"] and by_id["role_playing_closed"]["role_playing"])
        for pid in ("competing_path_direct", "competing_path_via_map"):
            self.assertEqual(by_id[pid]["expected_label"], "ambiguous", pid)
            self.assertTrue(by_id[pid]["declared"])
        self.assertEqual(by_id["competing_path_map_to_hub"]["expected_label"], "verified-proof")
        self.assertEqual(by_id["text_overlap_pair"]["expected_label"], "inferred")
        self.assertEqual(by_id["n_gt_N_pair"]["expected_label"], "corroboration_needed")
        self.assertEqual(by_id["role_playing_opened"]["to"], by_id["role_playing_closed"]["to"])
        self.assertNotEqual(by_id["role_playing_opened"]["from"]["columns"], by_id["role_playing_closed"]["from"]["columns"])
        self.assertEqual(by_id["composite_fk"]["expected_label"], "verified-proof")
        self.assertGreater(len(by_id["composite_fk"]["from"]["columns"]), 1)
        self.assertEqual(by_id["view_join"]["expected_label"], "verified-proof")
        self.assertEqual(by_id["view_join"]["source"], "view")
        # name-identical but unrelated: same column name on both sides, label stays corroboration_needed (A11)
        ni = by_id["name_identical_unrelated"]
        self.assertEqual(ni["expected_label"], "corroboration_needed")
        self.assertEqual(by_id["rejected_pair"]["expected_label"], "rejected")
        self.assertEqual(by_id["not_trusted_fk"]["expected_label"], "verified-proof")
        self.assertEqual(by_id["not_trusted_fk"]["expected_label_sqlserver"], "inferred")
        self.assertEqual(by_id["disabled_fk"]["expected_label_sqlserver"], "inferred")
        for pid in ("competing_path_direct", "competing_path_via_map"):
            self.assertEqual(by_id[pid]["competing_group"], "hub_route")

    # ---- sensitive data --------------------------------------------------------------------------
    def _sensitive_cols(self) -> dict[tuple[str, str], dict]:
        out = {}
        for t in self.key["tables"]:
            for c in t["columns"]:
                if c["sensitive"]:
                    out[(t["name"], c["name"])] = c
        return out

    def test_sensitive_set_matches_key(self) -> None:
        listed = {(s["table"], s["column"]) for s in self.key["sensitive_set"]}
        self.assertEqual(listed, set(self._sensitive_cols()))
        classes = {s["class"] for s in self.key["sensitive_set"]}
        self.assertTrue(
            {"password_hash", "salt", "email", "phone", "phone_number", "secret_value_only", "secret_bcrypt_value_only", "opaque_customer_ref", "sparse_sensitive", "excluded_table_content"}
            <= classes,
            classes,
        )

    def test_sensitive_values_only_in_sensitive_columns(self) -> None:
        sens = self._sensitive_cols()
        values: set[str] = set()
        with closing(self._conn()) as conn:
            for t in self.key["tables"]:
                for c in t["columns"]:
                    if (t["name"], c["name"]) in sens:
                        for (v,) in conn.execute(f"SELECT {_q(c['name'])} FROM {self._tbl(t['schema'], t['name'])} WHERE {_q(c['name'])} IS NOT NULL"):
                            values.add(str(v))
            self.assertGreater(len(values), 100)
            for t in self.key["tables"]:
                for c in t["columns"]:
                    if (t["name"], c["name"]) in sens:
                        continue
                    for (v,) in conn.execute(f"SELECT {_q(c['name'])} FROM {self._tbl(t['schema'], t['name'])} WHERE {_q(c['name'])} IS NOT NULL"):
                        s = str(v)
                        where = f"{t['name']}.{c['name']}"
                        self.assertNotIn(s, values, where)
                        for rx in (_EMAIL_RE, _PHONE_RE, _HEX64_RE, _BCRYPT_RE, _CUSTREF_RE):
                            self.assertIsNone(rx.search(s), f"{where} holds a sensitive-looking value {rx.pattern}")

    def test_sensitive_value_shapes(self) -> None:
        by_class = {s["class"]: s for s in self.key["sensitive_set"]}
        shapes = {
            "password_hash": _BCRYPT_RE,
            "salt": re.compile(r"^[0-9a-f]{32}$"),
            "email": _EMAIL_RE,
            "phone": _PHONE_RE,
            "secret_value_only": _HEX64_RE,
            "secret_bcrypt_value_only": _BCRYPT_RE,
            "opaque_customer_ref": _CUSTREF_RE,
        }
        with closing(self._conn()) as conn:
            for cls, rx in shapes.items():
                s = by_class[cls]
                t = next(t for t in self.key["tables"] if t["name"] == s["table"])
                vals = [str(r[0]) for r in conn.execute(f"SELECT {_q(s['column'])} FROM {self._tbl(t['schema'], t['name'])} WHERE {_q(s['column'])} IS NOT NULL")]
                self.assertTrue(vals and all(rx.search(v) for v in vals), f"{cls} shape")
            ref = by_class["opaque_customer_ref"]
            t = next(t for t in self.key["tables"] if t["name"] == ref["table"])
            vals = [r[0] for r in conn.execute(f"SELECT {_q(ref['column'])} FROM {self._tbl(t['schema'], t['name'])}")]
            self.assertGreaterEqual(len(set(vals)) / len(vals), 0.95, "opaque customer ref must be high-cardinality")
            sp = by_class["sparse_sensitive"]
            t = next(t for t in self.key["tables"] if t["name"] == sp["table"])
            nn = conn.execute(f"SELECT COUNT({_q(sp['column'])}) FROM {self._tbl(t['schema'], t['name'])}").fetchone()[0]
            self.assertEqual(nn, 2)
            self.assertEqual(t["row_count"], 60)
            num = by_class["phone_number"]
            t = next(t for t in self.key["tables"] if t["name"] == num["table"])
            lo, hi = conn.execute(f"SELECT MIN({_q(num['column'])}), MAX({_q(num['column'])}) FROM {self._tbl(t['schema'], t['name'])}").fetchone()
            self.assertGreater(lo, 10**9)

    def test_value_only_secret_and_opaque_ref_have_opaque_names(self) -> None:
        for s in self.key["sensitive_set"]:
            if s["class"] in ("secret_value_only", "secret_bcrypt_value_only", "opaque_customer_ref"):
                low = s["column"].lower()
                self.assertFalse(any(tok in low for tok in _NAME_TOKENS), s)
                self.assertEqual(s["detect_by"], ["value"])

    def test_non_sensitive_text_has_no_id_like_values(self) -> None:
        sens = self._sensitive_cols()
        with closing(self._conn()) as conn:
            for t in self.key["tables"]:
                for c in t["columns"]:
                    if c["type"] != "text" or (t["name"], c["name"]) in sens:
                        continue
                    for (v,) in conn.execute(f"SELECT {_q(c['name'])} FROM {self._tbl(t['schema'], t['name'])} WHERE {_q(c['name'])} IS NOT NULL"):
                        s = str(v)
                        self.assertFalse(re.search(r"[^\W\d_]", s) and re.search(r"\d", s), f"{t['name']}.{c['name']}={s!r} looks id-like")

    def test_emails_use_reserved_invalid_domain(self) -> None:
        with closing(self._conn()) as conn:
            emails = [r[0] for r in conn.execute(f"SELECT {_q(next(s['column'] for s in self.key['sensitive_set'] if s['class']=='email'))} FROM {self._tbl('A', next(s['table'] for s in self.key['sensitive_set'] if s['class']=='email'))}")]
        self.assertTrue(all(e.endswith("@example.invalid") for e in emails))

    def test_arabic_indic_digit_phone_value_present(self) -> None:
        ph = next(s for s in self.key["sensitive_set"] if s["class"] == "phone")
        with closing(self._conn()) as conn:
            vals = [r[0] for r in conn.execute(f"SELECT {_q(ph['column'])} FROM {self._tbl('A', ph['table'])}")]
        self.assertEqual(sum(1 for v in vals if re.search(r"[\u0660-\u0669]", v)), 1)
        self.assertTrue(all(_PHONE_RE.search(v) for v in vals))

    def test_users_and_excluded_tables_not_scanned_in_key(self) -> None:
        by = {(s["table"], s["column"]): s for s in self.key["sensitive_set"]}
        users, excl = self.key["users_table"], self.key["excluded_tables"]
        seen_u = seen_e = 0
        for (t, c), s in by.items():
            if t == users:
                self.assertEqual(s["detect_by"], ["not_scanned_users_table"], (t, c))
                seen_u += 1
            elif t in excl:
                self.assertEqual(s["detect_by"], ["not_scanned_excluded_table"], (t, c))
                seen_e += 1
            else:
                self.assertNotIn("not_scanned", " ".join(s["detect_by"]))
        self.assertGreaterEqual(seen_u, 2)
        self.assertGreaterEqual(seen_e, 1)
        absent = self.key["names_must_be_absent_from_outputs"]
        self.assertEqual(absent["match"], "whole_identifier")
        self.assertTrue(_has_identifier("report field role_playing and role", "role"))
        self.assertFalse(_has_identifier("report field role_playing", "role"))
        self.assertFalse(_has_identifier("Roles", "role"))
        self.assertEqual(sorted(absent["tables"]), sorted([users] + excl))
        cols = {c["name"] for t in self.key["tables"] if t["name"] in absent["tables"] for c in t["columns"]}
        self.assertEqual(set(absent["columns"]), cols)

    def test_per_variant_detect_by_and_too_few_values(self) -> None:
        by = {(s["table"], s["column"]): s for s in self.key["sensitive_set"]}
        sparse = next(s for s in self.key["sensitive_set"] if s["class"] == "sparse_sensitive")
        self.assertEqual(sparse["reason_id"], "too_few_values")
        self.assertNotIn("value", sparse["detect_by"])
        if self.variant == "renamed":
            self.assertEqual(sparse["detect_by"], [])
            for s in by.values():
                if s["class"] in ("email", "phone", "phone_number", "password_hash", "salt") and not s["detect_by"][0].startswith("not_scanned"):
                    self.assertEqual(s["detect_by"], ["value"], s)


class TestG2BaseVariant(_StructureTests, unittest.TestCase):
    variant = "base"

    def test_names_are_generic_english(self) -> None:
        for t in self.key["tables"]:
            self.assertFalse(_ARABIC_RE.search(t["name"]), t["name"])


class TestG2RenamedVariant(_StructureTests, unittest.TestCase):
    variant = "renamed"

    def test_renamed_has_arabic_and_transliterated_names(self) -> None:
        names = [t["name"] for t in self.key["tables"]] + [c["name"] for t in self.key["tables"] for c in t["columns"]]
        self.assertTrue(any(_ARABIC_RE.search(n) for n in names), "Arabic names")
        self.assertTrue(any(n.isascii() and re.search(r"(?i)^(al|mu|ra|ism|rmz|hat|jaw|bay)", n) for n in names), "transliterated names")

    def test_same_structure_different_names_same_labels(self) -> None:
        base = g2.build_answer_key("base")
        ren = self.key
        self.assertEqual([p["id"] for p in base["pairs"]], [p["id"] for p in ren["pairs"]])
        for pb, pr in zip(base["pairs"], ren["pairs"]):
            self.assertEqual(pb["expected_label"], pr["expected_label"], pb["id"])
            self.assertEqual(pb.get("expected_label_sqlserver"), pr.get("expected_label_sqlserver"), pb["id"])
            self.assertEqual((pb["inclusion"], pb["key_domain"]), (pr["inclusion"], pr["key_domain"]), pb["id"])
        self.assertEqual(len(base["tables"]), len(ren["tables"]))
        for tb, tr in zip(base["tables"], ren["tables"]):
            self.assertNotEqual(tb["name"], tr["name"])
            self.assertEqual(tb["row_count"], tr["row_count"])
            self.assertEqual(len(tb["columns"]), len(tr["columns"]))
            self.assertEqual([c["sensitive"] for c in tb["columns"]], [c["sensitive"] for c in tr["columns"]])
            for cb, cr in zip(tb["columns"], tr["columns"]):
                self.assertNotEqual(cb["name"], cr["name"], f"{tb['name']}.{cb['name']}")
        self.assertEqual(len(base["views"]), len(ren["views"]))
        self.assertEqual(len(base["foreign_keys"]), len(ren["foreign_keys"]))
        self.assertEqual(self.key["schemas"]["sqlite"]["A"], "main")
        self.assertNotEqual(self.key["schemas"]["sqlite"]["B"], base["schemas"]["sqlite"]["B"])

    def test_name_identical_decoy_is_renamed_apart(self) -> None:
        p = next(p for p in self.key["pairs"] if p["id"] == "name_identical_unrelated")
        self.assertNotEqual(p["from"]["columns"], p["to"]["columns"])

    def test_row_values_identical_to_base(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_paths = g2.build_g2_sqlite(Path(tmp) / "b.sqlite", variant="base")
            base_key = g2.build_answer_key("base")

            def dump(paths: g2.G2Sqlite, key: dict) -> list:
                out = []
                with closing(sqlite3.connect(paths.main_path)) as conn:
                    conn.execute(f"ATTACH DATABASE '{paths.ext_path.as_posix()}' AS {_q(paths.ext_alias)}")
                    for t in key["tables"]:
                        sname = key["schemas"]["sqlite"][t["schema"]]
                        out.append(conn.execute(f"SELECT * FROM {_q(sname)}.{_q(t['name'])} ORDER BY 1, 2").fetchall())
                return out

            self.assertEqual(dump(base_paths, base_key), dump(self.paths, self.key))


class TestG2SqlServerScripts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sql = _SQL.read_text(encoding="utf-8")
        cls.ps1 = _PS1.read_text(encoding="utf-8")
        cls.key = g2.build_answer_key("base")

    def test_sql_file_is_generated_from_fixture_spec(self) -> None:
        self.assertEqual(self.sql, g2.render_sqlserver_sql())

    def test_sql_objects_match_answer_key(self) -> None:
        tables = re.findall(r"CREATE TABLE \[(\w+)\]\.\[(\w+)\]", self.sql)
        sch = self.key["schemas"]["sqlserver"]
        expected = [(sch[t["schema"]], t["name"]) for t in self.key["tables"]]
        self.assertEqual(sorted(tables), sorted(expected))
        views = re.findall(r"CREATE VIEW \[(\w+)\]\.\[(\w+)\]", self.sql)
        self.assertEqual(sorted(views), sorted((sch[v["schema"]], v["name"]) for v in self.key["views"]))
        procs = re.findall(r"CREATE PROCEDURE \[(\w+)\]\.\[(\w+)\]", self.sql)
        self.assertGreaterEqual(len(procs), 1)
        self.assertEqual(len(procs), len(self.key["procedures_sqlserver"]))
        fks = re.findall(r"ADD CONSTRAINT \[(\w+)\] FOREIGN KEY", self.sql)
        self.assertEqual(len(fks), len(self.key["foreign_keys"]))
        self.assertEqual(len(re.findall(r"WITH NOCHECK ADD CONSTRAINT", self.sql)), 1)
        self.assertEqual(len(re.findall(r"NOCHECK CONSTRAINT \[", self.sql)), 1)
        props = re.findall(r"sp_addextendedproperty", self.sql)
        self.assertEqual(len(props), len(self.key["comments_sqlserver"]))
        self.assertTrue(any("@example.invalid" in c["text"] for c in self.key["comments_sqlserver"]))
        self.assertEqual(len(re.findall(r"DENY SELECT \(", self.sql)), 1)

    def test_sql_permissions_shape(self) -> None:
        self.assertIn("CREATE USER [autorag_ro] FOR LOGIN [autorag_ro]", self.sql)
        self.assertIn("ALTER ROLE [db_datareader] ADD MEMBER [autorag_ro]", self.sql)
        self.assertRegex(self.sql, r"DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE ON DATABASE::\[AutoRAG_G2_Discovery\] TO \[autorag_ro\]")
        self.assertIn("GRANT VIEW DEFINITION ON SCHEMA::[dbo] TO [autorag_ro]", self.sql)
        self.assertNotIn("GRANT VIEW DEFINITION ON SCHEMA::[ext]", self.sql)
        # An explicit DENY VIEW DEFINITION would hide the ext objects entirely (found live in S1); the
        # blind-spot case needs them visible with an unreadable definition, so ext simply gets no grant.
        self.assertNotRegex(self.sql, r"DENY\s+VIEW\s+DEFINITION")
        self.assertNotRegex(self.sql, r"(?i)GRANT\s+(INSERT|UPDATE|DELETE|ALTER|CONTROL|EXECUTE)")
        self.assertNotRegex(self.sql, r"(?i)GRANT\s+VIEW\s+(SERVER|ANY)")

    def test_no_other_database_name_in_scripts(self) -> None:
        pat = re.compile(r"(?:\bUSE\s+|\bDATABASE\s+|DATABASE::|DB_ID\(N?)\[?'?([A-Za-z0-9_]+)")
        seen = 0
        for label, text in (("sql", self.sql), ("ps1", self.ps1)):
            for m in pat.finditer(text):
                seen += 1
                self.assertEqual(m.group(1), "AutoRAG_G2_Discovery", f"{label}: unexpected database reference {m.group(0)!r}")
        self.assertGreaterEqual(seen, 4, "the grep must actually find the fixture references")
        for banned in ("AutoRAG_G1_Test", "WFM_DB", "master", "msdb", "tempdb", "model"):
            self.assertNotRegex(self.sql, rf"(?i)\[{banned}\]|N'{banned}'|\b{banned}\.", f"sql names {banned}")
            self.assertNotIn(banned, self.ps1.replace("sys.databases", ""), f"ps1 names {banned}")

    def test_no_server_config_or_password_literals(self) -> None:
        forbidden = (
            r"sp_configure", r"\bxp_", r"ALTER\s+SERVER", r"ALTER\s+LOGIN", r"CREATE\s+LOGIN", r"DROP\s+LOGIN",
            r"RECONFIGURE", r"sp_addsrvrolemember", r"ADD\s+MEMBER\s+\[?sysadmin", r"(?i:\bpassword\b)\s*=", r"(?i:\bpwd\b)\s*=",
            r"WITH\s+PASSWORD", r"Invoke-Expression", r"\biex\b", r"Start-Process", r"RunAs",
        )
        for label, text in (("sql", self.sql), ("ps1", self.ps1)):
            for pat in forbidden:
                self.assertIsNone(re.search(pat, text, re.I), f"{label} contains forbidden {pat}")
        self.assertNotRegex(self.ps1, r"(?i)param\([^)]*password")
        self.assertNotRegex(self.ps1, r"\$req\.password")

    def test_ps1_drop_target_is_the_fixture_constant(self) -> None:
        self.assertIn("$p.Value = $FixtureDb", self.ps1)
        self.assertIn("QUOTENAME(@db)", self.ps1)
        self.assertEqual(len(re.findall(r"DROP DATABASE", self.ps1)), 1)

    def test_sql_string_escape(self) -> None:
        self.assertEqual(g2._sql_str("it's"), "it''s")
        self.assertEqual(g2._sql_str("plain"), "plain")
        self.assertNotIn("'", re.sub(r"N'[^']*(?:''[^']*)*'", "", "N'it''s'"))

    def test_sql_comments_are_escaped_in_script(self) -> None:
        for c in self.key["comments_sqlserver"]:
            self.assertIn("N'" + g2._sql_str(c["text"]) + "'", self.sql)

    def test_index_marks_notes_folder_references(self) -> None:
        idx = (_REPO_ROOT / "PROJECT_HQ" / "WORK_ORDERS" / "INDEX.md").read_text(encoding="utf-8")
        row = next(line for line in idx.splitlines() if "WO-G2-DISC (automatic data discovery)" in line)
        self.assertIn("(notes folder)", row)
        self.assertIn("G2-probe.md", row)

    def test_fk_names_unique(self) -> None:
        names = re.findall(r"ADD CONSTRAINT \[(\w+)\] FOREIGN KEY", self.sql)
        self.assertEqual(len(names), len(set(names)))

    def test_ps1_ops_and_fixture_db_constant(self) -> None:
        self.assertEqual(len(re.findall(r"AutoRAG_G2_Discovery", self.ps1)), 1, "DB name appears once, as a constant")
        for op in ("setup", "teardown", "snapshot"):
            self.assertIn(f"'{op}'", self.ps1)
        self.assertIn("lpc:.\\SQLEXPRESS", self.ps1)
        self.assertIn("Integrated Security=SSPI", self.ps1)
        self.assertIn("QUOTENAME", self.ps1)

    def test_ps1_parses_cleanly(self) -> None:
        from autorag.tests.test_sql_fixture_static import _parse_ps1_ast

        ast = _parse_ps1_ast(_PS1)
        self.assertEqual(ast["error_count"], 0)
        self.assertEqual(ast["params"], [])

    def test_engine_never_reads_answer_key(self) -> None:
        engine = _REPO_ROOT / "autorag" / "engine"
        for py in engine.rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            for token in ("g2_answer_key", "g2_discovery", "answer_key", "tests.fixtures"):
                self.assertNotIn(token, text, f"{py} references {token}")

    def test_rows_payload_matches_spec(self) -> None:
        payload = g2.sqlserver_rows_payload()
        self.assertEqual([t["table"] for t in payload], [t["name"] for t in self.key["tables"]])
        for t, key_t in zip(payload, self.key["tables"]):
            self.assertEqual(len(t["rows"]), key_t["row_count"])
            self.assertEqual(t["columns"], [c["name"] for c in key_t["columns"]])
        json.dumps(payload, ensure_ascii=True)


class TestG2OtherCandidateProperties(unittest.TestCase):
    """R4: only designed pairs have an exact label; every other generated candidate satisfies a property."""

    def test_non_designed_candidates_never_verified_or_accepted(self) -> None:
        cands = g2._candidate_pairs()
        self.assertGreater(len(cands), 100)
        key = g2.build_answer_key("base")
        designed = {p["id"] for p in key["pairs"]}
        seen = {c["id"] for c in cands if c["id"]}
        self.assertEqual(seen, designed, "every designed pair is also generated by the rules")
        for c in cands:
            if c["id"] is None:
                self.assertIn(c["label"], ("rejected", "corroboration_needed", "inferred"), c["key"])
                self.assertEqual(c["basis"], "statistics", c["key"])
            else:
                want = next(p for p in key["pairs"] if p["id"] == c["id"])
                self.assertEqual(c["label"], want["expected_label"], c["id"])
                self.assertEqual(c["label_sqlserver"], want.get("expected_label_sqlserver"), c["id"])
        self.assertLessEqual(len(cands), key["config_for_tests"]["auto_build.max_candidate_pairs"])

    def test_generator_obeys_rules_r6(self) -> None:
        cands = g2._candidate_pairs()
        for c in cands:
            ct, _cc, pt, _pc = c["key"]
            self.assertNotEqual(ct, pt, "same-table pairs are not generated")
        for tname in ("ops_scratch", "app_users"):
            self.assertFalse([c for c in cands if tname in (c["key"][0], c["key"][2])])
        self.assertFalse([c for c in cands if c["key"][0] in ("v_note_event",)])


class TestG2SnapshotCompare(unittest.TestCase):
    def _snap(self, rows: int = 5, checksum: int = 7, dbs: tuple[str, ...] = ("A", "B")) -> dict:
        return {
            "db": "A",
            "databases": list(dbs),
            "tables": [{"schema": "dbo", "name": "t", "rows": rows, "checksum": checksum}],
        }

    def test_identical(self) -> None:
        r = compare_g2_snapshots(self._snap(), self._snap())
        self.assertTrue(r["tables_unchanged"])
        self.assertEqual(r["new_databases"], [])

    def test_changed_rows_or_checksum_detected(self) -> None:
        self.assertFalse(compare_g2_snapshots(self._snap(), self._snap(rows=6))["tables_unchanged"])
        self.assertFalse(compare_g2_snapshots(self._snap(), self._snap(checksum=8))["tables_unchanged"])

    def test_new_database_detected(self) -> None:
        r = compare_g2_snapshots(self._snap(), self._snap(dbs=("A", "B", "C")))
        self.assertEqual(r["new_databases"], ["C"])


@unittest.skipUnless(os.environ.get("AUTORAG_LIVE_SQL") == "1", "live SQL Server checks need AUTORAG_LIVE_SQL=1")
class TestG2LiveReadOnly(unittest.TestCase):
    def test_autorag_ro_is_read_only_on_g2_db(self) -> None:
        from autorag.testsupport.g2_fixture_driver import verify_ro_readonly

        r = verify_ro_readonly()
        self.assertTrue(r["select_count_ok"], r)
        self.assertTrue(r["insert_refused"], r)
        self.assertIn(":229", r["insert_detail"])
        self.assertIn(":229", r["update_detail"])
        self.assertIn(":230", r["deny_detail"])
        self.assertTrue(r["deny_column_refused"], r)
        self.assertTrue(r["view_definition_hidden_in_ext"], r)
        self.assertTrue(r["procedure_definition_visible_in_dbo"], r)
        self.assertTrue(r["view_definition_visible_in_dbo"], r)


if __name__ == "__main__":
    unittest.main()
