"""WO-G3-KNOW S1a: checks for the neutral synthetic fixture, neutral pack and committed snapshot. No expected answers here."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from autorag.engine.pack_validator import validate_pack
from autorag.testsupport import g3_fixture as g3

_REPO = Path(__file__).resolve().parents[2]
_G3_DIR = Path(__file__).resolve().parent / "fixtures" / "g3"
_PACK = _G3_DIR / "neutral_pack"
_SNAPSHOT = _G3_DIR / "fixture_snapshot.json"
_SPEC = _G3_DIR / "FIXTURE_SPEC.md"
_SC = (
    _REPO / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
    / "docs" / "contracts" / "SEMANTIC_CONTRACT.md"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sc_section(text: str, start: str, end: str | None) -> str:
    i = text.index(start)
    j = text.index(end, i) if end else len(text)
    return text[i:j]


def _sc_data_ids() -> set[str]:
    """IDs of SC 10.7-10.8 that need fixture data: vectors whose fixture column starts with 'Neutral' or 'Compiled text', and every G3 case."""
    text = _SC.read_text(encoding="utf-8")
    ids: set[str] = set()
    s107 = _sc_section(text, "### 10.7", "### 10.8")
    for line in s107.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not re.fullmatch(r"`KNW-[A-Z]+-\d+`", cells[0]):
            continue
        if cells[3].startswith(("Neutral", "Compiled text")):
            ids.add(cells[0].strip("`"))
    s108 = _sc_section(text, "### 10.8", None)
    ids.update(re.findall(r"`(CORE-METRIC-02-G3-\d+)`", s108))
    return ids


def _sc_all_vector_ids() -> set[str]:
    text = _SC.read_text(encoding="utf-8")
    s = _sc_section(text, "### 10.7", None)
    return set(re.findall(r"`(KNW-[A-Z]+-\d+|CORE-METRIC-02-G3-\d+)`", s))


def _spec_ids(section_title: str) -> set[str]:
    text = _SPEC.read_text(encoding="utf-8")
    body = _sc_section(text, "## " + section_title, "\n## " if "\n## " in text.split("## " + section_title, 1)[1] else None)
    return set(re.findall(r"^\| `((?:KNW-[A-Z]+-\d+)|(?:CORE-METRIC-02-G3-\d+))` \|", body, flags=re.M))


class G3FixtureBuildTest(unittest.TestCase):
    def test_two_builds_have_identical_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            a = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            b = g3.build_g3_sqlite(Path(d) / "b.sqlite")
            self.assertEqual(_sha256(a), _sha256(b))

    def test_row_counts_per_table(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            expected = g3.expected_row_counts()
            with closing(sqlite3.connect(str(p))) as con:
                for table, n in expected.items():
                    got = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    self.assertEqual(got, n, table)
            self.assertEqual(set(expected), set(expected) | set(g3.G3_HIDDEN_TABLES))


class G3NeutralPackTest(unittest.TestCase):
    def test_neutral_pack_validates(self) -> None:
        r = validate_pack(_PACK)
        self.assertTrue(r.valid, r.errors)
        self.assertEqual(r.errors, [])

    def test_c1_kpi_coverage_present(self) -> None:
        text = (_PACK / "definitions.yaml").read_text(encoding="utf-8")
        for kpi in ("SALES_SUM", "NET_SALES", "BUYER_COUNT", "TOTAL_BALANCE", "FULFIL_RATE", "AVG_ROW_FULFIL", "SHIPPING_TOTAL", "LINES_TOTAL"):
            self.assertIn(kpi, text)

    def test_dated_definitions_and_extra_formulas_parse(self) -> None:
        import yaml

        dated = yaml.safe_load((_PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))
        self.assertTrue(dated["items"])
        self.assertTrue(dated["rebuild_items"])
        extra = yaml.safe_load((_PACK / "extra_formulas.yaml").read_text(encoding="utf-8"))
        self.assertTrue(extra["formulas"])


class G3SnapshotTest(unittest.TestCase):
    def test_snapshot_hash_recomputes_with_plain_json_and_hashlib(self) -> None:
        data = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
        claimed = data["content_sha256"]
        body = {k: v for k, v in data.items() if k not in ("content_sha256", "hash_source")}
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(hashlib.sha256(raw).hexdigest(), claimed)

    def test_spec_records_the_snapshot_hash(self) -> None:
        claimed = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))["content_sha256"]
        self.assertIn(claimed, _SPEC.read_text(encoding="utf-8"))

    def test_hidden_table_names_absent_from_snapshot(self) -> None:
        text = _SNAPSHOT.read_text(encoding="utf-8")
        for name in g3.G3_HIDDEN_TABLES:
            self.assertNotIn(name, text)
        data = json.loads(text)
        table_names = {t["name"] for t in data["tables"]}
        self.assertFalse(table_names & set(g3.G3_HIDDEN_TABLES))
        # R11: only the NAMES of views built on hidden tables may appear.
        view_names = {v["name"] for v in data["views"]}
        self.assertIn("v_cost_rollup", view_names)
        self.assertIn("v_cost_rollup_top", view_names)

    def test_committed_snapshot_equals_fresh_scan(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            fresh = g3.snapshot_json_text(g3.scan_g3_fixture(p))
        self.assertEqual(_SNAPSHOT.read_text(encoding="utf-8").strip(), fresh.strip())


class G3SpecCoverageTest(unittest.TestCase):
    def test_every_data_vector_is_in_the_spec(self) -> None:
        self.assertTrue(_SC.is_file(), _SC)
        needed = _sc_data_ids()
        self.assertGreaterEqual(len(needed), 24)
        self.assertEqual(needed, _spec_ids("Data cases"))

    def test_every_other_vector_is_listed_as_no_data(self) -> None:
        all_ids = _sc_all_vector_ids()
        self.assertEqual(all_ids - _sc_data_ids(), _spec_ids("Cases that need no fixture data"))

    def test_spec_states_no_expected_answer_column(self) -> None:
        text = _SPEC.read_text(encoding="utf-8")
        self.assertNotIn("| Expected", text)


if __name__ == "__main__":
    unittest.main()
