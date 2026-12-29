"""Unit tests for the link candidate loss counter (JoinEvidence.candidate_counts)."""

from __future__ import annotations

import json
import tempfile
import unittest

from autorag.engine import discovery_report as dr
from autorag.engine import join_evidence as je
from autorag.tests.test_g2_discovery import _cfg, _mini_world, _sqlite_scan
from autorag.tests.test_g2_join_evidence import _inserts, _propose, _with_min_rows


class LinkCounterTests(unittest.TestCase):
    def test_counter_records_places_without_names_and_in_build_report(self) -> None:
        ddl = [
            "CREATE TABLE region (region_id INTEGER PRIMARY KEY, label TEXT, note_blob BLOB, empty_col INTEGER)",
            "CREATE TABLE customer (customer_id INTEGER PRIMARY KEY, region_id INTEGER, secret_code TEXT, score INTEGER, "
            "FOREIGN KEY (region_id) REFERENCES region(region_id))",
            "CREATE TABLE order_row (order_id INTEGER PRIMARY KEY, customer_ref TEXT, orphan_flag INTEGER)",
        ]
        rows = (
            _inserts("region", [(i, f"R{i}", None, None) for i in range(1, 26)])
            + _inserts("customer", [(i, ((i - 1) % 25) + 1, f"SC-{i:04d}", i * 10) for i in range(1, 31)])
            + _inserts("order_row", [(i, str(((i - 1) % 30) + 1), i % 3) for i in range(1, 31)])
        )
        cfg = _with_min_rows(_cfg(), 5)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            world = _mini_world(tmp, ddl + rows)
            snap = _sqlite_scan(world, cfg)
            snap, ev = _propose(world, cfg, snap=snap)

        counts = ev.candidate_counts
        self.assertIsInstance(counts, dict)
        self.assertIn("build_columns", counts)
        self.assertIn("build_pairs", counts)
        self.assertIn("build_edge_threshold", counts)
        self.assertIn("resolve_columns", counts)
        self.assertGreaterEqual(counts["build_columns"].get("unsupported_type", 0), 1)
        self.assertGreaterEqual(counts["build_columns"].get("empty_column", 0), 1)
        self.assertGreaterEqual(counts["build_pairs"].get("type_mismatch", 0), 1)

        # No table or column names may appear anywhere in candidate_counts keys or values.
        table_and_col_names = {t.name for t in snap.tables} | {c.name for t in snap.tables for c in t.columns}
        for place, reasons in counts.items():
            self.assertIsInstance(place, str)
            self.assertNotIn(place, table_and_col_names)
            for reason, value in reasons.items():
                self.assertIsInstance(reason, str)
                self.assertIsInstance(value, int)
                self.assertGreater(value, 0)
                self.assertNotIn(reason, table_and_col_names)

        # Serialized into the Build discovery report JSON document.
        doc = json.loads(dr.build_document(snap, ev, version=1))
        self.assertEqual(doc["relationships"]["candidate_counts"], counts)


if __name__ == "__main__":
    unittest.main()
