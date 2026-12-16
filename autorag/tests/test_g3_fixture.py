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
        hard_coded = {
            "store_costs": 6, "account_users": 3, "stores": 6, "store_segments": 8, "products": 6, "calendar": 120,
            "orders": 12, "order_lines": 21, "accounts": 6, "account_balances": 22, "store_month_targets": 16,
            "daily_sales": 24, "daily_fulfilment": 12, "core_metric_sales": 50000,
        }
        with tempfile.TemporaryDirectory() as d:
            p = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            with closing(sqlite3.connect(str(p))) as con:
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertEqual(tables, set(hard_coded))
                for table, n in hard_coded.items():
                    self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], n, table)
        self.assertEqual(g3.expected_row_counts(), hard_coded)


class G3DesignChecksTest(unittest.TestCase):
    """Properties the designed cases rely on; none of these states an expected answer."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db = g3.build_g3_sqlite(Path(cls._tmp.name) / "a.sqlite")
        cls.con = sqlite3.connect(str(cls.db))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.con.close()
        cls._tmp.cleanup()

    def q(self, sql: str) -> list:
        return self.con.execute(sql).fetchall()

    def test_one_of_three_group_exists(self) -> None:
        rows = self.q("SELECT SUM(fulfilled), SUM(requested) FROM daily_fulfilment GROUP BY store_id, substr(fulfil_date,1,7)")
        self.assertIn((1, 3), rows)

    def test_zero_of_zero_group_exists(self) -> None:
        rows = self.q("SELECT SUM(fulfilled), SUM(requested) FROM daily_fulfilment GROUP BY store_id, substr(fulfil_date,1,7)")
        self.assertIn((0, 0), rows)

    def test_order_with_more_than_one_line_exists(self) -> None:
        self.assertGreaterEqual(len(self.q("SELECT order_id FROM order_lines GROUP BY order_id HAVING COUNT(*) > 1")), 1)

    def test_account_two_february_ids_not_in_date_order(self) -> None:
        rows = self.q("SELECT balance_id, snapshot_date FROM account_balances WHERE account_id = 2 AND period_key = '2026-02' ORDER BY balance_id")
        dates = [r[1] for r in rows]
        self.assertGreater(len(dates), 1)
        self.assertNotEqual(dates, sorted(dates))

    def test_valid_to_filled_in_two_of_eight_rows(self) -> None:
        self.assertEqual(self.q("SELECT COUNT(valid_to), COUNT(*) FROM store_segments"), [(2, 8)])

    def test_distinct_buyers_differ_from_sum_of_per_store_distinct(self) -> None:
        total = self.q("SELECT COUNT(DISTINCT buyer_code) FROM orders")[0][0]
        per_store = self.q("SELECT SUM(n) FROM (SELECT COUNT(DISTINCT buyer_code) AS n FROM orders GROUP BY store_id)")[0][0]
        self.assertNotEqual(total, per_store)

    def test_account_four_has_no_january_balance(self) -> None:
        self.assertEqual(self.q("SELECT COUNT(*) FROM account_balances WHERE account_id = 4 AND period_key = '2026-01'"), [(0,)])

    def test_generator_rule_rows_match_harness_copy(self) -> None:
        rows = g3.core_metric_sales_rows()
        self.assertEqual(len(rows), 50000)
        self.assertEqual(rows[0], (1, 2, "west", 101, "booked"))
        self.assertEqual(rows[12], (13, 14, "west", 100 + 13 % 23, "cancelled"))
        self.assertEqual(self.q("SELECT COUNT(*) FROM core_metric_sales"), [(50000,)])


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


def _formula_names(formula: str) -> set[str]:
    stripped = re.sub(r"'[^']*'", " ", formula)
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", stripped))


_KEYWORDS = {
    "SUM", "AVG", "MAX", "MIN", "ABS", "COUNT", "DISTINCT", "CASE", "WHEN", "THEN", "ELSE", "END", "AND", "OR", "NOT",
    "CAST", "AS", "NULLIF", "DOUBLE", "SELECT", "FROM",
}


class G3FieldMapTest(unittest.TestCase):
    def test_every_formula_name_is_declared_in_field_map(self) -> None:
        import yaml

        fm = yaml.safe_load((_G3_DIR / "field_map.yaml").read_text(encoding="utf-8"))
        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        kpi_ids = {k["id"] for k in defs["kpis"]}
        declared = set(fm["fields"]) | set(fm["dimensions"]) | set(fm["tables"]) | kpi_ids
        formulas: list[tuple[str, str]] = []
        for k in defs["kpis"]:
            if "formula" in k:
                formulas.append((k["id"], k["formula"]))
            for vid, v in (k.get("formula_variants") or {}).items():
                formulas.append((f"{k['id']}.{vid}", v["formula"]))
            if k.get("where"):
                formulas.append((k["id"] + ".where", k["where"]))
        extra = yaml.safe_load((_PACK / "extra_formulas.yaml").read_text(encoding="utf-8"))
        formulas += [(f["id"], f["formula"]) for f in extra["formulas"]]
        dated = yaml.safe_load((_PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))
        for it in dated["items"] + dated["rebuild_items"]:
            if "hidden_ref" not in it:
                formulas.append((it["item_id"], it["formula"]))
        self.assertGreater(len(formulas), 30)
        for fid, f in formulas:
            unknown = {n for n in _formula_names(f) if n not in _KEYWORDS and n not in declared}
            self.assertEqual(unknown, set(), fid)

    def test_field_map_columns_exist_in_database(self) -> None:
        import yaml

        fm = yaml.safe_load((_G3_DIR / "field_map.yaml").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as d:
            p = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            with closing(sqlite3.connect(str(p))) as con:
                for name, m in {**fm["fields"], **fm["dimensions"]}.items():
                    cols = {r[1] for r in con.execute(f"PRAGMA table_info({m['table']})")}
                    self.assertIn(m["column"], cols, name)
                for t in fm["tables"]:
                    self.assertTrue(con.execute(f"PRAGMA table_info({t})").fetchall(), t)
        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        self.assertEqual(set(defs["standard_fields"]), set(fm["fields"]))

    def test_spec_references_field_map(self) -> None:
        self.assertIn("field_map.yaml", _SPEC.read_text(encoding="utf-8"))


class G3DatedItemsTest(unittest.TestCase):
    def _dated(self) -> dict:
        import yaml

        return yaml.safe_load((_PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))

    def test_two_hidden_references_in_file_order_opposite_to_alphabetical(self) -> None:
        refs = [it["hidden_ref"] for it in self._dated()["items"] if "hidden_ref" in it]
        self.assertEqual(len(refs), 2)
        self.assertEqual(set(refs), set(g3.G3_HIDDEN_TABLES))
        self.assertNotEqual(refs, sorted(refs))
        self.assertEqual(refs, sorted(refs, reverse=True))

    def test_spec_states_the_import_order_rule(self) -> None:
        text = " ".join(_SPEC.read_text(encoding="utf-8").split())
        self.assertIn("hidden ids are assigned in order of first reference while reading items in file order, pack files in manifest order, then `dated_definitions.yaml`", text)

    def test_prov_item_subject_matches_its_formula_and_has_an_ask(self) -> None:
        d = self._dated()
        item = next(i for i in d["items"] if i["item_id"] == "iprov_a")
        self.assertEqual(item["subject"], "NET_SALES")
        self.assertTrue(item["formula"].startswith("NET_SALES ="))
        self.assertIn("NET_SALES", d["asks"])

    def test_every_subject_has_an_ask_except_the_unknown_one(self) -> None:
        d = self._dated()
        subjects = {i["subject"] for i in d["items"] + d["rebuild_items"]}
        self.assertEqual(subjects - set(d["asks"]), set())
        self.assertIn("s1", subjects)

    def test_item_sources_are_fixture_or_pack(self) -> None:
        for it in self._dated()["items"] + self._dated()["rebuild_items"]:
            src = it["source"]
            if src is None:
                self.assertFalse(it["traceable"], it["item_id"])
            elif src["kind"] == "fixture":
                self.assertEqual(src["locator"], f"fixture:dated_definitions.yaml#{it['item_id']}")
            elif src["kind"] == "pack":
                self.assertEqual(src["file"], "definitions.yaml")
                self.assertTrue((_PACK / src["file"]).is_file())

    def test_comments_state_no_outcome_words(self) -> None:
        for name in ("dated_definitions.yaml", "extra_formulas.yaml", "definitions.yaml"):
            for line in (_PACK / name).read_text(encoding="utf-8").splitlines():
                if line.lstrip().startswith("#"):
                    self.assertNotRegex(line, r"(?i)\b(must be refused|must|wins|beats|over)\b", line)


class G3FixRound2Test(unittest.TestCase):
    def test_time_columns_exist_for_every_fact_table(self) -> None:
        import yaml

        fm = yaml.safe_load((_G3_DIR / "field_map.yaml").read_text(encoding="utf-8"))
        tc = fm["time_columns"]
        self.assertEqual(
            set(tc),
            {"orders", "order_lines", "account_balances", "store_month_targets", "daily_sales", "daily_fulfilment", "core_metric_sales"},
        )
        self.assertEqual(tc["orders"]["column"], "placed_at")
        self.assertEqual(tc["account_balances"]["column"], "snapshot_date")
        with tempfile.TemporaryDirectory() as d:
            p = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            with closing(sqlite3.connect(str(p))) as con:
                for name, m in tc.items():
                    cols = {r[1] for r in con.execute(f"PRAGMA table_info({m['table']})")}
                    self.assertIn(m["column"], cols, name)

    def test_hidden_ref_formulas_name_real_columns_of_the_hidden_table(self) -> None:
        import yaml

        dated = yaml.safe_load((_PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as d:
            p = g3.build_g3_sqlite(Path(d) / "a.sqlite")
            with closing(sqlite3.connect(str(p))) as con:
                for it in dated["items"]:
                    if "hidden_ref" not in it:
                        continue
                    cols = {r[1] for r in con.execute(f"PRAGMA table_info({it['hidden_ref']})")}
                    used = {n for n in _formula_names(it["formula"]) if n not in _KEYWORDS}
                    self.assertTrue(used, it["item_id"])
                    self.assertTrue(used <= cols, (it["item_id"], used - cols))

    def test_spec_defines_a_hidden_reference(self) -> None:
        text = " ".join(_SPEC.read_text(encoding="utf-8").split())
        self.assertIn("a reference is the `hidden_ref` field and any hidden column named in the formula", text)
        self.assertIn("the import stores each hidden object only as `hidden-<n>`", text)

    def test_generated_table_has_a_declared_entity(self) -> None:
        import yaml

        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        self.assertEqual(defs["entities"]["CoreMetricRow"]["primitive"], "fact")


class G3LineEndingTest(unittest.TestCase):
    def test_gitattributes_rule_present(self) -> None:
        text = (_REPO / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("autorag/tests/fixtures/g3/** text eol=lf", text)

    def test_committed_snapshot_has_lf_only(self) -> None:
        self.assertNotIn(b"\r\n", _SNAPSHOT.read_bytes())



if __name__ == "__main__":
    unittest.main()
