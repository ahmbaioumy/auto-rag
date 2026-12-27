"""links1: links that must be found on a database with nothing declared, and the look-alikes that must stay a proposal."""

from __future__ import annotations

import tempfile
import unittest

from autorag.tests.test_g2_discovery import _cfg, _mini_world
from autorag.tests.test_g2_join_evidence import _inserts, _propose, _with_min_rows


def _used(ddl: list[str], rows: list[str]) -> set[tuple[str, str, str]]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        _, ev = _propose(_mini_world(tmp, ddl + rows), _with_min_rows(_cfg(), 5))
    return {(e.from_table, e.from_cols[0], e.to_table) for e in ev.edges if e.accepted and not e.dropped}


class LinkRuleTests(unittest.TestCase):
    def test_prefixed_parent_table_with_its_own_key_name_is_used(self) -> None:
        ddl = [
            "CREATE TABLE tbl_gadget_master (gadget_id INTEGER, weight INTEGER)",
            "CREATE TABLE movement (stamp INTEGER, gadget_id INTEGER)",
        ]
        rows = _inserts("tbl_gadget_master", [(i * 7, i % 4) for i in range(1, 41)])
        rows += _inserts("movement", [(i % 3, ((i % 35) + 1) * 7) for i in range(1, 121)])
        self.assertIn(("movement", "gadget_id", "tbl_gadget_master"), _used(ddl, rows))
        # a second table holding the same key values once each: unsure, nothing is used
        ddl2 = ddl + ["CREATE TABLE gadget_archive (gadget_id INTEGER, note INTEGER)"]
        rows2 = rows + _inserts("gadget_archive", [(i * 7, i % 2) for i in range(1, 41)])
        self.assertFalse([u for u in _used(ddl2, rows2) if u[0] == "movement"])
        # one row without partner: stays a proposal
        rows3 = rows + _inserts("movement", [(1, 100003)])
        self.assertFalse([u for u in _used(ddl, rows3) if u[0] == "movement"])

    def test_hidden_unique_text_code_with_sparse_child_is_offered_never_used(self) -> None:
        ddl = [
            "CREATE TABLE parcel (code TEXT, size INTEGER)",
            "CREATE TABLE movement (stamp INTEGER, parcel_code TEXT)",
        ]
        rows = _inserts("parcel", [(f"QX{i * 7919:06d}ZK", i % 3) for i in range(1, 61)])
        rows += _inserts("movement", [(i % 4, f"QX{((i % 12) + 1) * 7919:06d}ZK" if i % 3 else None) for i in range(1, 91)])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            snap, ev = _propose(_mini_world(tmp, ddl + rows), _with_min_rows(_cfg(), 5))
        self.assertTrue(next(c for t in snap.tables if t.name == "parcel" for c in t.columns if c.name == "code").sensitive)
        links = [e for e in ev.edges if e.from_table == "movement" and e.to_table == "parcel" and not e.dropped]
        self.assertEqual([(e.from_cols[0], e.accepted) for e in links], [("parcel_code", False)])

    def test_one_to_one_points_at_the_table_the_key_names(self) -> None:
        ddl = [
            "CREATE TABLE gadget (gadget_id INTEGER, weight INTEGER)",
            "CREATE TABLE warranty (gadget_id INTEGER, years INTEGER)",
        ]
        rows = _inserts("gadget", [(i * 7, i % 4) for i in range(1, 41)])
        rows += _inserts("warranty", [(i * 7, i % 3) for i in range(1, 31)])
        used = _used(ddl, rows)
        self.assertIn(("warranty", "gadget_id", "gadget"), used)
        self.assertNotIn(("gadget", "gadget_id", "warranty"), used)


if __name__ == "__main__":
    unittest.main()
