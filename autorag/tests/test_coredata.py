"""Development fixture proof for invented multi-month contact-centre calls."""
from __future__ import annotations

import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.coredata import cases, expected, make_data


class CoreDataFixtureTest(unittest.TestCase):
    def test_same_seed_builds_same_sqlite_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            left = make_data.build(Path(temporary) / "left", calls_per_month=8)
            right = make_data.build(Path(temporary) / "right", calls_per_month=8)
            for a, b in zip(left["outputs"], right["outputs"]):
                self.assertEqual(Path(a["sqlite"]).read_bytes(), Path(b["sqlite"]).read_bytes())
                self.assertEqual(Path(a["tsql"]).read_text(encoding="utf-8"), Path(b["tsql"]).read_text(encoding="utf-8"))

    def test_monthly_written_rows_equal_events_plus_delivery_records(self) -> None:
        events = make_data.make_events(calls_per_month=9)
        with tempfile.TemporaryDirectory() as temporary:
            result = make_data.build(Path(temporary) / "data", calls_per_month=9)
        counts = result["counts"]
        self.assertEqual(counts["monthly_written_rows"], len(events) + counts["duplicates"] + counts["corrections"])
        self.assertGreater(counts["duplicates"], 0)
        self.assertGreater(counts["corrections"], 0)

    def test_three_expected_results_match_hand_written_sql_with_explicit_mapping(self) -> None:
        truth = make_data.make_events(calls_per_month=11)
        answers = expected.build_expected(calls_per_month=11)
        with tempfile.TemporaryDirectory() as temporary:
            built = make_data.build(Path(temporary) / "data", calls_per_month=11)
            conns = {int(item["year"]): sqlite3.connect(item["sqlite"]) for item in built["outputs"]}
            try:
                day = truth[0]["call_date"].isoformat()
                actual_day = conns[truth[0]["call_date"].year].execute(
                    'SELECT COUNT(*) FROM "calls_2024_01" WHERE "call_date" = ?', (day,)
                ).fetchone()[0]
                self.assertEqual(actual_day, answers[0]["answer"])

                # Missing July is intentionally not silently represented by the source tables.
                self.assertIsNone(answers[12]["answer"])

                talk_total = 0
                talk_count = 0
                for year, con in conns.items():
                    for month in range(1, 13):
                        row = con.execute(
                            f'SELECT SUM(CAST("talk_seconds" AS REAL)), COUNT("talk_seconds") FROM "calls_{year}_{month:02d}"'
                        ).fetchone()
                        talk_total += row[0] or 0
                        talk_count += row[1]
                sql_average = talk_total / talk_count
                target = next(item for item in answers if item["question"] == "What is the average talk time in the first quarter of the first year?")
                q1 = conns[2024].execute(
                    'SELECT SUM("talk_seconds"), COUNT(*) FROM (SELECT "call_id", MIN(CAST("talk_seconds" AS REAL)) AS "talk_seconds" FROM '
                    '(SELECT "call_id", "talk_seconds" FROM "calls_2024_01" UNION ALL SELECT "call_id", "talk_seconds" FROM "calls_2024_02" UNION ALL SELECT "call_id", "talk_seconds" FROM "calls_2024_03") '
                    'GROUP BY "call_id")'
                ).fetchone()
                self.assertAlmostEqual(q1[0] / q1[1], target["answer"])
                caller_rows = []
                for year, con in conns.items():
                    for month in range(1, 13):
                        caller_rows.extend(row[0] for row in con.execute(
                            f'SELECT "caller_id" FROM "calls_{year}_{month:02d}"'
                        ))
                distinct_sql = len(set(caller_rows))
                target_callers = next(item for item in answers if item["question"] == "How many distinct callers called over the two years?")
                self.assertEqual(distinct_sql, target_callers["answer"])
                self.assertGreater(sql_average, 0)
            finally:
                for con in conns.values():
                    con.close()

    def test_every_case_has_a_corresponding_data_feature(self) -> None:
        events = make_data.make_events(calls_per_month=9)
        feature_ids = {
            "renamed_wait", "reordered_columns", "missing_column", "added_column", "wait_unit_change",
            "changed_code_meaning", "text_and_date_values", "text_and_numeric_values", "stored_null",
            "absent_vs_null", "duplicate_delivery", "equal_distinct_calls", "late_correction",
            "cumulative_snapshot", "similar_other_topic", "linked_queues", "linked_agents",
            "private_caller_number", "two_databases", "wide_table", "many_small_tables",
            "unequal_month_populations", "global_distinct_callers", "mixed_channel_codes", "missing_month_coverage",
        }
        self.assertEqual({case["id"] for case in cases.CASES}, feature_ids)
        self.assertLess(len({event["caller_id"] for event in events}), len(events))
        equality_fields = tuple(field for field in events[0] if field != "call_id")
        self.assertEqual(tuple(events[0][field] for field in equality_fields), tuple(events[1][field] for field in equality_fields))
        self.assertNotEqual(events[0]["call_id"], events[1]["call_id"])
        self.assertTrue(any(event["survey_score"] is None for event in events))
        counts = {month: sum(event["call_date"].month == month for event in events) for month in range(1, 13)}
        self.assertGreater(len(set(counts.values())), 1)
        self.assertEqual(len(expected.EXPECTED), 40)
        missing_month = next(item for item in expected.EXPECTED if "September of the second year" in item["question"])
        self.assertIsNone(missing_month["answer"])
        self.assertTrue(any("invented caller phone number" in item["question"] for item in expected.EXPECTED))
        self.assertTrue(any("overflow code" in item["question"] for item in expected.EXPECTED))
        self.assertTrue(all({"answer", "period", "unit", "population"} <= set(item) for item in expected.EXPECTED))
        with tempfile.TemporaryDirectory() as temporary:
            built = make_data.build(Path(temporary) / "data", calls_per_month=9)
            self.assertEqual(len(built["outputs"]), 2)
            for output in built["outputs"]:
                con = sqlite3.connect(output["sqlite"])
                try:
                    names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    self.assertIn(make_data.SNAPSHOT_TABLE, names)
                    self.assertIn(make_data.OTHER_TOPIC_TABLE, names)
                    self.assertIn(make_data.WIDE_TABLE, names)
                    self.assertEqual(con.execute(f'SELECT COUNT(*) FROM "{make_data.WIDE_TABLE}"').fetchone()[0], 11 * 12 + sum(m % 3 for m in range(1, 13)))
                    self.assertEqual(len(list(con.execute(f'PRAGMA table_info("{make_data.WIDE_TABLE}")'))), make_data.SETTINGS["wide_column_count"]["default"])
                    self.assertEqual(len([name for name in names if name.startswith(make_data.SMALL_TABLE_PREFIX)]), 30)
                    micro_names = [name for name in names if name.startswith(make_data.SMALL_TABLE_PREFIX)]
                    self.assertTrue(all(re.fullmatch(r"calls_micro_20\d\d_\d\d_\d\d", name) for name in micro_names))
                    self.assertTrue(all(con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] == 1 for name in micro_names))
                    month_tables = sorted(name for name in names if re.fullmatch(r"calls_20\d\d_\d\d", name))
                    self.assertEqual(len(month_tables), 12)
                    january_columns = [row[1] for row in con.execute(f'PRAGMA table_info("calls_{output["year"]}_01")')]
                    february_columns = [row[1] for row in con.execute(f'PRAGMA table_info("calls_{output["year"]}_02")')]
                    july = f'calls_{output["year"]}_07'
                    august = f'calls_{output["year"]}_08'
                    october = f'calls_{output["year"]}_10'
                    self.assertIn("wait_seconds", january_columns)
                    self.assertNotEqual(january_columns, february_columns)
                    self.assertIn("queue_delay_seconds", february_columns)
                    january_info = {row[1]: row[2] for row in con.execute(f'PRAGMA table_info("calls_{output["year"]}_01")')}
                    february_info = {row[1]: row[2] for row in con.execute(f'PRAGMA table_info("calls_{output["year"]}_02")')}
                    march_info = {row[1]: row[2] for row in con.execute(f'PRAGMA table_info("calls_{output["year"]}_03")')}
                    self.assertEqual(january_info["call_date"], "TEXT")
                    self.assertEqual(february_info["call_date"], "DATE")
                    self.assertEqual(january_info["talk_seconds"], "INTEGER")
                    self.assertEqual(march_info["talk_seconds"], "TEXT")
                    self.assertNotIn("wait_seconds", {row[1] for row in con.execute(f'PRAGMA table_info("{july}")')})
                    self.assertNotIn("survey_score", {row[1] for row in con.execute(f'PRAGMA table_info("{august}")')})
                    self.assertIn("wait_minutes", {row[1] for row in con.execute(f'PRAGMA table_info("{october}")')})
                    self.assertIn("post_call_work_seconds", {row[1] for row in con.execute(f'PRAGMA table_info("calls_{output["year"]}_04")')})
                    self.assertIn(make_data.PRIVATE_COLUMN, january_columns)
                    self.assertEqual(con.execute(f'SELECT COUNT(*) FROM "{make_data.QUEUE_TABLE}"').fetchone()[0], 6)
                    self.assertEqual(con.execute(f'SELECT COUNT(*) FROM "{make_data.AGENT_TABLE}"').fetchone()[0], 18)
                    partial = con.execute(f'SELECT "status" FROM "{make_data.COVERAGE_TABLE}" WHERE "month" = ?', (f'{output["year"]}-09',)).fetchone()
                    self.assertEqual(partial[0], "partial" if int(output["year"]) == 2025 else "complete")
                    changed = con.execute(f'SELECT "code", "meaning" FROM "{make_data.CODE_MAP_TABLE}" WHERE "period" = ? AND "code_system" = ?', (f'{output["year"]}-07', "priority")).fetchone()
                    self.assertEqual(changed, ("O", "overflow"))
                    channel_map = con.execute(f'SELECT "code", "meaning" FROM "{make_data.CODE_MAP_TABLE}" WHERE "period" = ? AND "code_system" = ?', (f'{output["year"]}-04', "channel")).fetchone()
                    self.assertEqual(channel_map, ("V/C/B", "voice/chat/callback in that order"))
                    self.assertGreater(con.execute(f'SELECT COUNT(*) FROM "calls_{output["year"]}_01" WHERE "survey_score" IS NULL').fetchone()[0], 0)
                    february = con.execute(f'SELECT COUNT(*), COUNT(DISTINCT "call_id") FROM "calls_{output["year"]}_02"').fetchone()
                    self.assertGreater(february[0], february[1])
                    may = con.execute(f'SELECT COUNT(*) FROM "calls_{output["year"]}_05" WHERE "delivery_version" = ?', ("corrected",)).fetchone()[0]
                    self.assertEqual(may, 1)
                    correction_column = make_data.WAIT_NAMES[(5 - 1) % len(make_data.WAIT_NAMES)]
                    correction = con.execute(f'SELECT "call_id", "{correction_column}" FROM "calls_{output["year"]}_05" WHERE "delivery_version" = ?', ("corrected",)).fetchone()
                    original = con.execute(f'SELECT "call_id", "{correction_column}" FROM "calls_{output["year"]}_05" WHERE "call_id" = ? AND "delivery_version" IS NULL', (correction[0],)).fetchone()
                    self.assertEqual(original[0], correction[0])
                    self.assertNotEqual(original[1], correction[1])
                    year_events = sum(event["call_date"].year == int(output["year"]) for event in events)
                    self.assertEqual(con.execute(f'SELECT COUNT(*) FROM "{make_data.SNAPSHOT_TABLE}"').fetchone()[0], year_events)
                finally:
                    con.close()
            sql_texts = [Path(item["tsql"]).read_text(encoding="utf-8") for item in built["outputs"]]
            self.assertTrue(any("call_lab_2024" in text for text in sql_texts))

    def test_tsql_string_literals_escape_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            built = make_data.build(Path(temporary) / "data", calls_per_month=5)
            text = Path(built["outputs"][0]["tsql"]).read_text(encoding="utf-8")
        self.assertIn("Queue''s", text)
        literals = re.findall(r"N'((?:''|[^'])*)'", text)
        self.assertTrue(literals)
        self.assertTrue(all("'" not in value.replace("''", "") for value in literals))


if __name__ == "__main__":
    unittest.main()
