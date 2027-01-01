"""WO-G2-DISC S5: the captured live SQL Server catalog rows, fed through the catalog parser, match the answer key.

The golden file holds object metadata only (no values; users, excluded and sensitive-column rows removed). Runs in CI
without a database. The comparison helpers are the same ones the live proof uses.
"""

from __future__ import annotations

import json
import re
import unittest
from typing import Any

from autorag.engine import discovery
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.proofs.prove_g2_discovery import (
    GOLDEN_PATH,
    comment_sensitive_parts,
    evaluate_coverage,
    evaluate_no_mutation,
    evaluate_pairs,
    evaluate_samples,
    filter_golden,
    leak_scan,
    load_key,
    sensitive_values,
    topic_of,
)
from autorag.testsupport.g2_fixture_driver import compare_g2_all_snapshots
from autorag.tests.fixtures.g2_discovery import sqlserver_rows_payload
from autorag.tests.test_g2_discovery import FakeTsql, _cfg

_SVC = ConfigService()


def _l(x: Any) -> str:
    return str(x).lower()


class _GoldenExecutor(FakeTsql):
    def __init__(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        super().__init__(objects=[], defs={}, columns={}, data={})
        self.rows = rows

    def _execute(self, sql: str, params: Any, timeout: float, *, max_rows: int | None = None) -> list[dict[str, Any]]:
        self.statements.append(sql)
        if re.search(r"FROM sys\.(tables|synonyms|computed_columns)\b", sql):
            return []  # the golden database has no external table, synonym or computed column
        topic = topic_of(sql)
        assert topic is not None, "only catalog statements are expected"
        return self._page(sorted(self.rows.get(topic, []), key=lambda r: r["oid"]), sql, "oid")


def _parse(golden: dict[str, Any], page_rows: int | None = None) -> discovery._RawCatalog:
    key = load_key("base")
    cfg = _cfg(auto={"excluded_tables": key["excluded_tables"]}, auth={"users_table": key["users_table"]}, sql_server=True)
    guard = EgressGuard.from_config(cfg, config_service=_SVC)
    tables = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]
    fake = _GoldenExecutor(golden["rows"])

    def make(allowed: Any) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector(
            dialect="tsql", allowed_tables=list(allowed), config=cfg, egress_guard=guard, config_service=_SVC, executor=fake
        )

    catalog = make(tables)
    catalog.test_connection()
    scanner = discovery._Scanner(catalog, make, _SVC, cfg, None, page_rows)
    return scanner.read_sqlserver()


class GoldenCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.key = load_key("base")
        cls.golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        cls.raw = _parse(cls.golden)
        cls.mask = build_policy(_cfg(auto={"excluded_tables": cls.key["excluded_tables"]}, auth={"users_table": cls.key["users_table"]}), _SVC).mask_text
        cls.sm = cls.key["schemas"]["sqlserver"]
        cls.hidden = {_l(t) for t in (*cls.key["excluded_tables"], cls.key["users_table"])}
        cls.sens = {(_l(s["table"]), _l(s["column"])) for s in cls.key["sensitive_set"]}

    def test_no_hidden_name_and_no_value_in_the_golden_text(self) -> None:
        text = GOLDEN_PATH.read_text(encoding="utf-8")
        names = self.key["names_must_be_absent_from_outputs"]
        for name in (*names["tables"], *names["columns"]):
            self.assertIsNone(re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", text), name)
        self.assertEqual(self.golden, filter_golden(self.golden["rows"], self.key, self.mask))

    def test_objects_match_the_key(self) -> None:
        got = {(o.schema.lower(), o.name.lower(), o.kind) for o in self.raw.objects}
        want = {(_l(self.sm[t["schema"]]), _l(t["name"]), "table") for t in self.key["tables"] if _l(t["name"]) not in self.hidden}
        want |= {(_l(self.sm[v["schema"]]), _l(v["name"]), "view") for v in self.key["views"]}
        want |= {(_l(self.sm[p["schema"]]), _l(p["name"]), "procedure") for p in self.key["procedures_sqlserver"]}
        self.assertEqual(got, want)

    def test_columns_primary_keys_and_row_counts_match_the_key(self) -> None:
        objs = {(o.schema.lower(), o.name.lower()): o for o in self.raw.objects}
        for t in self.key["tables"]:
            if _l(t["name"]) in self.hidden:
                continue
            sk = (_l(self.sm[t["schema"]]), _l(t["name"]))
            cols = {c.name.lower() for c in next(v for k, v in self.raw.columns.items() if (k[0].lower(), k[1].lower()) == sk)}
            want = {_l(c["name"]) for c in t["columns"] if (_l(t["name"]), _l(c["name"])) not in self.sens}
            self.assertEqual(cols, want, t["name"])
            pk = next((v for k, v in self.raw.primary.items() if (k[0].lower(), k[1].lower()) == sk), ())
            self.assertEqual(tuple(_l(c) for c in pk), tuple(_l(c) for c in (t["primary_key"] or ())), t["name"])
            self.assertEqual(objs[sk].row_count, t["row_count"], t["name"])

    def test_foreign_keys_match_the_key_with_their_server_state(self) -> None:
        got = {
            (_l(f.schema_name), _l(f.table), tuple(map(_l, f.columns)), _l(f.ref_schema), _l(f.ref_table), tuple(map(_l, f.ref_columns))): (
                f.disabled,
                f.not_trusted,
            )
            for f in self.raw.fks
        }
        want = {}
        for f in self.key["foreign_keys"]:
            sig = (_l(self.sm[f["schema"]]), _l(f["table"]), tuple(map(_l, f["columns"])), _l(self.sm[f["ref_schema"]]), _l(f["ref_table"]), tuple(map(_l, f["ref_columns"])))
            state = f.get("sqlserver_state", "trusted")
            want[sig] = {"trusted": (False, False), "not_trusted": (False, True), "disabled": (True, True)}[state]
        self.assertEqual({k: v[1] for k, v in got.items()}, {k: v[1] for k, v in want.items()})
        self.assertEqual({k for k, v in got.items() if v[0]}, {k for k, v in want.items() if v[0]})

    def test_comments_and_definitions_match_the_key(self) -> None:
        objs = {(o.schema.lower(), o.name.lower()): o for o in self.raw.objects}
        for c in self.key["comments_sqlserver"]:
            if _l(c["table"]) in self.hidden or (_l(c["table"]), _l(c["column"] or "")) in self.sens:
                continue
            sk = (_l(self.sm[c["schema"]]), _l(c["table"]))
            if c["column"] is None:
                self.assertEqual((objs[sk].comment or "").strip(), self.mask(c["text"]).strip(), c["table"])
            else:
                got = next(v for k, v in self.raw.column_comments.items() if (k[0].lower(), k[1].lower(), k[2].lower()) == (*sk, _l(c["column"])))
                self.assertEqual(got.strip(), self.mask(c["text"]).strip())
        for v in self.key["views"]:
            o = objs[(_l(self.sm[v["schema"]]), _l(v["name"]))]
            self.assertEqual(o.definition is not None, bool(v["definition_readable_sqlserver"]), v["name"])
        for p in self.key["procedures_sqlserver"]:
            o = objs[(_l(self.sm[p["schema"]]), _l(p["name"]))]
            self.assertEqual(o.definition is not None, bool(p["definition_readable_sqlserver"]), p["name"])

    def test_small_pages_give_the_same_parse(self) -> None:
        small = _parse(self.golden, page_rows=7)
        self.assertEqual([(o.schema, o.name, o.row_count) for o in small.objects], [(o.schema, o.name, o.row_count) for o in self.raw.objects])
        self.assertEqual(len(small.fks), len(self.raw.fks))


_EVIDENCE_DOC = "PROJECT_HQ/WORK_ORDERS/g2_evidence/g2_live_discovery_snapshot.json"


def _live_doc() -> dict[str, Any]:
    import copy
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent.parent
    return copy.deepcopy(json.loads((root / _EVIDENCE_DOC).read_text(encoding="utf-8")))


def _store(name: str, checksum: int = 7, readable: bool = True, reason: Any = None) -> dict[str, Any]:
    tables = [{"schema": "dbo", "name": "t", "object_id": 1, "rows": 3, "checksum": checksum, "readable": True, "reason": None}] if readable else []
    return {"name": name, "state": "ONLINE", "readable": readable, "reason": reason, "tables": tables}


def _all_snap(*stores: dict[str, Any]) -> dict[str, Any]:
    return {"databases": [s["name"] for s in stores] + ["tempdb"], "stores": list(stores)}


_OK_WRITES = {"connector_write_refused": True, "server_write_refused": True}


class ProofHelperMutationTests(unittest.TestCase):
    """S5 fix1: the proof helpers fail when the engine output is wrong (checked in memory, nothing written)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.key = load_key("base")
        # The recorded live run is older than the fixture column audit_note.shelf_tag: it is judged against the fixture it saw
        table = next(t for t in cls.key["tables"] if t["name"] == "audit_note")
        table["columns"] = [c for c in table["columns"] if c["name"] != "shelf_tag"]
        cls.cfg = _cfg(auto={"excluded_tables": cls.key["excluded_tables"]}, auth={"users_table": cls.key["users_table"]})
        cls.mask = build_policy(cls.cfg, _SVC).mask_text

    def test_baseline_passes(self) -> None:
        doc = _live_doc()
        self.assertTrue(evaluate_coverage(doc, self.key, "sqlserver", self.mask)["passed"])
        self.assertTrue(evaluate_pairs(doc, self.key, "sqlserver")["passed"])

    def test_missing_table_fails_coverage(self) -> None:
        doc = _live_doc()
        del doc["structure"]["tables"][0]
        self.assertFalse(evaluate_coverage(doc, self.key, "sqlserver", self.mask)["passed"])

    def test_non_designed_edge_verified_fails_pairs(self) -> None:
        doc = _live_doc()
        self.assertEqual(evaluate_pairs(doc, self.key, "sqlserver")["other_verified_proof"], 0)
        for e in doc["relationships"]["edges"]:
            old = (e["trust_level"], e["accepted"])
            e["trust_level"], e["accepted"] = "verified-proof", True
            res = evaluate_pairs(doc, self.key, "sqlserver")
            if res["other_verified_proof"] == 1:  # a non-designed edge, not one of the designed pairs
                self.assertFalse(res["passed"])
                return
            e["trust_level"], e["accepted"] = old
        self.fail("no non-designed edge found")

    def test_raw_comment_is_not_accepted_when_masking_changes_it(self) -> None:
        doc = _live_doc()
        raw_text = next(c["text"] for c in self.key["comments_sqlserver"] if c["table"] == "dim_item")
        self.assertNotEqual(self.mask(raw_text), raw_text)
        for t in doc["structure"]["tables"]:
            if t["name"] == "dim_item":
                t["comment"] = raw_text
        res = evaluate_coverage(doc, self.key, "sqlserver", self.mask)
        self.assertFalse(res["passed"])
        self.assertIn("dim_item", res["missing"].get("comments", []))

    def test_comment_sensitive_part_is_leak_scanned(self) -> None:
        parts = comment_sensitive_parts(self.key, self.mask)
        self.assertTrue(any("@" in p for p in parts), parts)
        values, _skipped = sensitive_values(self.key, sqlserver_rows_payload(), 8)
        res = leak_scan({"report_html": "Item catalogue. Owner contact: " + next(iter(parts))}, values | parts, self.key)
        self.assertGreaterEqual(res["total"], 1)

    def test_leak_scan_finds_a_planted_value(self) -> None:
        values, _skipped = sensitive_values(self.key, sqlserver_rows_payload(), 8)
        self.assertGreaterEqual(leak_scan({"x": "text " + sorted(values)[0] + " text"}, values, self.key)["total"], 1)

    def test_samples_hide_every_key_sensitive_column(self) -> None:
        doc = _live_doc()
        for t in doc["structure"]["tables"]:
            if t["name"] == "contact":
                for c in t["columns"]:
                    c["sensitive"] = False  # engine flag lost
                t["samples"] = [{"contact_id": 1, "email": "x"}]
        self.assertEqual(evaluate_samples(doc, self.cfg, _SVC)["hidden_columns_in_samples"], 0)
        with_key = evaluate_samples(doc, self.cfg, _SVC, self.key)
        self.assertGreaterEqual(with_key["hidden_columns_in_samples"], 1)
        self.assertFalse(with_key["passed"])


class AllDatabaseSnapshotTests(unittest.TestCase):
    def test_identical_snapshots_pass(self) -> None:
        a = _all_snap(_store("A"), _store("B"), _store("C", readable=False, reason="state OFFLINE"))
        self.assertTrue(compare_g2_all_snapshots(a, a)["unchanged"])
        self.assertTrue(evaluate_no_mutation(a, a, _OK_WRITES, required=("A",))["passed"])

    def test_changed_checksum_in_a_non_fixture_database_fails(self) -> None:
        before = _all_snap(_store("A"), _store("B"))
        after = _all_snap(_store("A"), _store("B", checksum=8))
        res = evaluate_no_mutation(before, after, _OK_WRITES, required=("A",))
        self.assertFalse(res["passed"])
        self.assertEqual(res["all_databases_comparison"]["diffs"][0]["database"], "B")

    def test_database_list_difference_fails(self) -> None:
        before = _all_snap(_store("A"))
        after = _all_snap(_store("A"), _store("N"))
        self.assertFalse(evaluate_no_mutation(before, after, _OK_WRITES)["passed"])

    def test_unreadable_store_is_listed_and_required_one_must_be_readable(self) -> None:
        snap = _all_snap(_store("A"), _store("B", readable=False, reason="denied"))
        res = evaluate_no_mutation(snap, snap, _OK_WRITES, required=("A",))
        self.assertEqual(res["all_databases_comparison"]["unreadable"], [{"database": "B", "scope": "database", "reason": "denied"}])
        self.assertFalse(evaluate_no_mutation(snap, snap, _OK_WRITES, required=("B",))["passed"])

    def test_refused_writes_are_required(self) -> None:
        snap = _all_snap(_store("A"))
        self.assertFalse(evaluate_no_mutation(snap, snap, {"connector_write_refused": False, "server_write_refused": True})["passed"])


if __name__ == "__main__":
    unittest.main()
