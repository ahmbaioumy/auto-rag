"""Development fixture proof for invented multi-month contact-centre calls."""
from __future__ import annotations

import math
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.coredata import cases, expected, handsql, make_data

SIZE = 60


def same(left, right) -> bool:
    if isinstance(left, float) or isinstance(right, float):
        return math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-9)
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(map(same, left, right))
    return left == right


class CoreDataFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.built = make_data.build(cls.root / "data", calls_per_month=SIZE)
        cls.events = make_data.make_events(calls_per_month=SIZE)
        cls.records = expected.build_expected(calls_per_month=SIZE)
        cls.answers = {record["id"]: record for record in cls.records}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def open(self, year: int):
        item = next(o for o in self.built["outputs"] if o["year"] == year)
        return closing(sqlite3.connect(item["sqlite"]))

    def columns(self, year: int, table: str) -> dict[str, str]:
        with self.open(year) as con:
            return {row[1]: row[2] for row in con.execute(f'PRAGMA table_info("{table}")')}

    def test_same_seed_builds_same_content(self) -> None:
        other = make_data.build(self.root / "again", calls_per_month=SIZE)
        for a, b in zip(self.built["outputs"], other["outputs"]):
            self.assertEqual(Path(a["sqlite"]).read_bytes(), Path(b["sqlite"]).read_bytes())
            self.assertEqual(Path(a["tsql"]).read_bytes(), Path(b["tsql"]).read_bytes())

    def test_written_rows_are_events_plus_repeats_and_corrections(self) -> None:
        counts = self.built["counts"]
        self.assertEqual(counts["monthly_written_rows"], len(self.events) + counts["duplicates"] + counts["corrections"])
        self.assertGreater(counts["duplicates"], 0)
        self.assertGreater(counts["corrections"], 0)

    def test_second_calculation_by_hand_written_sql_is_equal(self) -> None:
        with closing(sqlite3.connect(":memory:")) as con:
            for item in self.built["outputs"]:
                con.execute(f"ATTACH DATABASE ? AS y{item['year']}", (item["sqlite"],))
            wrong = {}
            for name, (select, shape) in handsql.QUERIES.items():
                got = shape(con.execute(handsql.statement("sqlite", select)).fetchall())
                if not same(got, self.answers[name]["answer"]):
                    wrong[name] = (got, self.answers[name]["answer"])
        self.assertGreaterEqual(len(handsql.QUERIES), 15)
        self.assertEqual(wrong, {})

    def test_forty_questions_each_once_with_expectation(self) -> None:
        self.assertEqual(len(self.records), 40)
        self.assertEqual(len({r["id"] for r in self.records}), 40)
        self.assertEqual(len({r["question"] for r in self.records}), 40)
        for record in self.records:
            self.assertIn(record["expect"], ("calculate", "ask", "refuse"))
            if record["expect"] == "calculate":
                self.assertIsNotNone(record["answer"], record["id"])
            else:
                self.assertIsNone(record["answer"], record["id"])
                self.assertTrue(record["reason"], record["id"])
        self.assertGreaterEqual(sum(bool(r["needs"]) for r in self.records), 8)

    def test_months_differ_and_the_wrong_way_shows(self) -> None:
        months: dict[str, list[dict]] = {}
        for event in self.events:
            key = event["call_date"].isoformat()[:7]
            if key <= "2025-11":
                months.setdefault(key, []).append(event)
        sizes = [len(rows) for rows in months.values()]
        self.assertEqual(len(set(sizes)), len(sizes))
        self.assertGreaterEqual(max(sizes) / min(sizes), 2)
        for name, column in (("talk_avg_all", "talk_seconds"), ("resolved_share", "resolved")):
            naive = sum(sum(e[column] for e in rows) / len(rows) for rows in months.values()) / len(months)
            right = self.answers[name]["answer"]
            self.assertGreater(abs(naive - right) / right, 0.01, name)

    def test_the_corrected_value_is_the_truth_and_the_first_row_is_old(self) -> None:
        truth = {e["call_id"]: e["wait_seconds"] for e in self.events}
        with self.open(2024) as con:
            rows = con.execute('SELECT call_id, wait_seconds, delivery_version FROM "calls_2024_05"').fetchall()
        corrected = {call: wait for call, wait, version in rows if version == "corrected"}
        self.assertTrue(corrected)
        for call, wait, version in rows:
            if version == "corrected":
                self.assertEqual(wait, truth[call])
            elif call in corrected:
                self.assertEqual(wait, truth[call] + 300)

    def test_minutes_lose_nothing(self) -> None:
        with self.open(2025) as con:
            got = dict(con.execute('SELECT call_id, CAST(ROUND(wait_minutes * 60, 0) AS INTEGER) FROM "calls_2025_06"'))
        truth = {e["call_id"]: e["wait_seconds"] for e in self.events if e["call_date"].isoformat()[:7] == "2025-06"}
        self.assertEqual(got, truth)

    def test_every_change_happens_once_and_lasts(self) -> None:
        names = [make_data.wait_column(make_data.ym(y, m)) for y, m in make_data.month_keys()]
        runs = [name for index, name in enumerate(names) if name and name != next(
            (earlier for earlier in reversed(names[:index]) if earlier), None)]
        self.assertEqual(runs, [*make_data.WAIT_NAMES, make_data.WAIT_MINUTE_NAME])
        for year, month in make_data.month_keys():
            columns = self.columns(year, make_data.month_table_name(year, month))
            key = make_data.ym(year, month)
            self.assertEqual("post_call_work_seconds" in columns, key >= "2024-04", key)
            self.assertEqual("survey_score" in columns, key != "2024-08", key)
            self.assertEqual(columns["call_date"], "DATE" if key >= "2024-09" else "TEXT", key)
            self.assertEqual(columns["talk_seconds"], "TEXT" if key in ("2024-03", "2025-02") else "INTEGER", key)

    def test_every_case_has_its_data(self) -> None:
        self.assertEqual(len({c["id"] for c in cases.CASES}), len(cases.CASES))
        for case in cases.CASES:
            self.assertIn(case["must"], ("calculate", "ask", "refuse"))
            self.assertIn(case["stage"], ("build", "question"))
        first = dict(self.events[0])
        second = dict(self.events[1])
        self.assertNotEqual(first.pop("call_id"), second.pop("call_id"))
        self.assertEqual(first, second)
        self.assertNotEqual(list(self.columns(2024, "calls_2024_01")), list(self.columns(2024, "calls_2024_02")))
        with self.open(2024) as con:
            names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in (make_data.SNAPSHOT_TABLE, make_data.OTHER_TOPIC_TABLE, make_data.WIDE_TABLE,
                          make_data.QUEUE_TABLE, make_data.AGENT_TABLE):
                self.assertIn(table, names)
            self.assertEqual(len([n for n in names if n.startswith(make_data.SMALL_TABLE_PREFIX)]), 30)
            self.assertEqual(len([n for n in names if re.fullmatch(r"calls_20\d\d_\d\d", n)]), 12)
            self.assertEqual(len(list(con.execute(f'PRAGMA table_info("{make_data.WIDE_TABLE}")'))), 120)
            count, identities = con.execute('SELECT COUNT(*), COUNT(DISTINCT call_id) FROM "calls_2024_02"').fetchone()
            self.assertGreater(count, identities)
            self.assertGreater(con.execute('SELECT COUNT(*) FROM "calls_2024_01" WHERE survey_score IS NULL').fetchone()[0], 0)
            codes = dict(con.execute("SELECT code, meaning FROM code_definitions WHERE period='2024-07' AND code_system='priority'"))
            self.assertEqual(codes, {"N": "normal", "H": "priority", "P": "overflow"})
        with self.open(2025) as con:
            status = con.execute("SELECT status FROM source_month_coverage WHERE month='2025-12'").fetchone()[0]
            self.assertEqual(status, "partial")

    def test_tsql_string_literals_escape_quotes(self) -> None:
        text = Path(self.built["outputs"][0]["tsql"]).read_text(encoding="utf-8")
        self.assertIn("N'Customer''s Returns'", text)
        stripped = re.sub(r"N?'(?:''|[^'])*'", "", text)
        self.assertNotIn("'", stripped)


if __name__ == "__main__":
    unittest.main()
