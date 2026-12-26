"""Slice data: seeded generator, planted driver, exact parts, spelling difference, and the NPS formula through plan_metric
(RUN REQUEST 1 of the model-link design) against our own SQL, on SQLite and (when possible) on the dummy SQL Server."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any

import yaml

from autorag.engine import metric_guards as mg
from autorag.engine.pack_validator import validate_pack
from autorag.testsupport import slice_data as sd
from autorag.testsupport import slice_expected as se

_PACK = Path(__file__).resolve().parent / "fixtures" / "slice" / "pack"
_TODAY = sd.DEFAULT_TODAY
_YESTERDAY = _TODAY - dt.timedelta(days=1)
_BASELINE = _YESTERDAY - dt.timedelta(days=7)
_NPS = yaml.safe_load((_PACK / "extra_formulas.yaml").read_text(encoding="utf-8"))["formulas"][0]["formula"]
_SL = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))["kpis"][0]["formula"]

_DATA = sd.build_slice_data()
_TMP = tempfile.TemporaryDirectory()
_DB = sd.write_sqlite(Path(_TMP.name) / "slice.db", _DATA)
_EXPECTED = se.compute_expected(_DB, _TODAY)


def tearDownModule() -> None:
    _TMP.cleanup()


def _model() -> mg.Model:
    return mg.Model(
        tables=(
            mg.Table("sites", ("site_id",), label="site"),
            mg.Table("queue_intervals", ("interval_id",), time_column="interval_start", time_unit="day", label="queue interval"),
            mg.Table("surveys", ("survey_id",), time_column="survey_date", time_unit="day", label="survey"),
        ),
        measures=(
            mg.Measure("offered", "queue_intervals", "offered", additivity="additive", column_type="integer"),
            mg.Measure("answered_in_sl", "queue_intervals", "answered_in_sl", additivity="additive", column_type="integer"),
            mg.Measure("score", "surveys", "score", additivity="non_additive", column_type="integer"),
        ),
        dimensions=(
            mg.Dimension("site", "sites", "site_name", column_type="text"),
            mg.Dimension("queue", "queue_intervals", "queue", column_type="text"),
            mg.Dimension("survey_site", "surveys", "site_label", column_type="text"),
            mg.Dimension("survey_queue", "surveys", "queue", column_type="text"),
        ),
        links=(mg.Link("queue_intervals", "site_id", "sites", "site_id", accepted=True),),
        time_units=("day",),
    )


def _plan(formula: str, day: dt.date, *, filters: tuple[mg.Filter, ...] = (), group_by: tuple[str, ...] = ()) -> mg.Decision:
    decision = mg.plan_metric(
        _model(),
        mg.Request(
            metric="m", formula=formula, period=(day, day + dt.timedelta(days=1)), filters=filters, group_by=group_by,
            require_column_types=True,
        ),
    )
    assert decision.allowed, decision.message
    return decision


def _run_sqlite(decision: mg.Decision) -> list[tuple[Any, ...]]:
    with contextlib.closing(sqlite3.connect(str(_DB))) as conn:
        return conn.execute(decision.sql("sqlite")).fetchall()


def _fraction_figures(rows: list[tuple[Any, ...]], day: dt.date, table: str) -> dict[str, Fraction]:
    """Own recomputation from the generated tuples (no SQL at all), per queue."""
    day_text = day.isoformat()
    out: dict[str, Fraction] = {}
    if table == "surveys":
        for queue in sd.QUEUES:
            scores = [r[4] for r in rows if r[1] == "Dubai-Site" and r[2] == queue and r[3] == day_text]
            out[queue] = Fraction(100 * (sum(s >= 9 for s in scores) - sum(s <= 6 for s in scores)), len(scores))
    else:
        for queue in sd.QUEUES:
            part = [r for r in rows if r[1] == 1 and r[2] == queue and r[3][:10] == day_text]
            out[queue] = Fraction(100 * sum(r[5] for r in part), sum(r[4] for r in part))
    return out


class GeneratorTests(unittest.TestCase):
    def test_same_seed_same_data_other_seed_other_data(self) -> None:
        again = sd.build_slice_data(sd.DEFAULT_SEED, _TODAY)
        self.assertEqual(_DATA, again)
        self.assertNotEqual(_DATA.surveys, sd.build_slice_data(sd.DEFAULT_SEED + 1, _TODAY).surveys)

    def test_same_sqlite_bytes_content_twice(self) -> None:
        other = sd.write_sqlite(Path(_TMP.name) / "again.db", sd.build_slice_data())
        dumps = []
        for path in (_DB, other):
            with contextlib.closing(sqlite3.connect(str(path))) as conn:
                dumps.append(list(conn.iterdump()))
        self.assertEqual(dumps[0], dumps[1])

    def test_size_and_shape(self) -> None:
        self.assertGreaterEqual(len(_DATA.sites), 4)
        self.assertGreaterEqual(len(sd.QUEUES), 4)
        self.assertGreaterEqual(len(_DATA.days), 15)
        self.assertIn(_BASELINE, _DATA.days)
        self.assertNotIn(_TODAY, _DATA.days)
        self.assertEqual(len(_DATA.queue_intervals), len(_DATA.days) * len(_DATA.sites) * len(sd.QUEUES) * 24)
        self.assertEqual(len({r[0] for r in _DATA.queue_intervals}), len(_DATA.queue_intervals))
        self.assertEqual(len({r[0] for r in _DATA.surveys}), len(_DATA.surveys))
        self.assertTrue(all(0 <= r[4] <= 10 for r in _DATA.surveys))
        self.assertTrue(all(0 <= r[5] <= r[4] for r in _DATA.queue_intervals))

    def test_today_is_a_parameter(self) -> None:
        other = sd.build_slice_data(today=dt.date(2027, 3, 10))
        self.assertEqual(other.days[-1], dt.date(2027, 3, 9))
        self.assertEqual(other.baseline_day, dt.date(2027, 3, 2))
        self.assertTrue(any(r[3] == "2027-03-09" for r in other.surveys))
        with self.assertRaises(ValueError):
            sd.build_slice_data(n_days=5)

    def test_site_is_spelled_differently_in_surveys(self) -> None:
        names = {s[1] for s in _DATA.sites}
        labels = {r[1] for r in _DATA.surveys}
        self.assertEqual(len(labels), len(names))
        self.assertFalse(names & labels, "a survey label equals a site name exactly")
        self.assertIn("Dubai Site", names)
        self.assertIn("Dubai-Site", labels)
        self.assertEqual({n.lower() for n in names}, {label.lower().replace("-", " ") for label in labels})
        with contextlib.closing(sqlite3.connect(str(_DB))) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(surveys)")}
            self.assertEqual(conn.execute("PRAGMA foreign_key_list(surveys)").fetchall(), [])
        self.assertNotIn("site_id", columns)


class ExpectedValueTests(unittest.TestCase):
    def test_planted_driver_is_the_largest_part(self) -> None:
        for key in ("service_level", "nps"):
            split = _EXPECTED[key]
            self.assertLess(split["change"], 0, key)
            ranked = split["ranked_members"]
            self.assertEqual(ranked[0], "Billing", key)
            first, second = (abs(split["parts"][m]["total"]) for m in ranked[:2])
            self.assertGreater(first, Fraction(3, 2) * second, key)
            self.assertLess(split["parts"]["Billing"]["rate"], 0, key)
            self.assertEqual(max(split["parts"], key=lambda m: abs(split["parts"][m]["rate"])), "Billing", key)

    def test_planted_window_has_more_contacts_and_lower_service_level(self) -> None:
        window = _EXPECTED["billing_window_14_to_16"]
        self.assertGreaterEqual(window["yesterday"]["offered"], Fraction(3, 2) * window["baseline"]["offered"])
        self.assertLess(window["yesterday"]["service_level"]["value"], window["baseline"]["service_level"]["value"] - 30)

    def test_parts_add_up_exactly(self) -> None:
        for key in ("service_level", "nps"):
            split = _EXPECTED[key]
            self.assertEqual(sum(p["total"] for p in split["parts"].values()), split["change"], key)
            self.assertEqual(split["sum_rate"] + split["sum_mix"], split["change"], key)
            self.assertEqual(split["after"] - split["before"], split["change"], key)

    def test_figures_equal_a_recount_from_the_raw_tuples(self) -> None:
        for day, key in ((_YESTERDAY, "after"), (_BASELINE, "before")):
            sl = _fraction_figures(_DATA.queue_intervals, day, "intervals")
            parts = [(q, sum(r[4] for r in _DATA.queue_intervals if r[1] == 1 and r[2] == q and r[3][:10] == day.isoformat())) for q in sd.QUEUES]
            total = sum(w for _q, w in parts)
            self.assertEqual(sum(Fraction(w, total) * sl[q] for q, w in parts), _EXPECTED["service_level"][key])
            nps = _fraction_figures(_DATA.surveys, day, "surveys")
            counts = {q: sum(1 for r in _DATA.surveys if r[1] == "Dubai-Site" and r[2] == q and r[3] == day.isoformat()) for q in sd.QUEUES}
            self.assertEqual(sum(Fraction(counts[q], sum(counts.values())) * nps[q] for q in sd.QUEUES), _EXPECTED["nps"][key])

    def test_json_is_written_and_readable(self) -> None:
        out = Path(_TMP.name) / "expected.json"
        se.write_expected_json(_DB, _TODAY, out)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc["day"], _YESTERDAY.isoformat())
        self.assertEqual(doc["baseline_day"], _BASELINE.isoformat())
        self.assertEqual(doc["nps"]["ranked_members"][0], "Billing")
        self.assertAlmostEqual(doc["nps"]["change"]["value"], float(_EXPECTED["nps"]["change"]), places=9)
        self.assertRegex(doc["service_level"]["change"]["exact"], r"^-?\d+/\d+$")


class PlanMetricTests(unittest.TestCase):
    """RUN REQUEST 1: the NPS formula (COUNT(CASE ...) form) and the service level through plan_metric equal our own SQL."""

    def test_nps_filtered_to_dubai_equals_own_expected_both_days(self) -> None:
        for day, key in ((_YESTERDAY, "after"), (_BASELINE, "before")):
            rows = _run_sqlite(_plan(_NPS, day, filters=(mg.Filter("survey_site", "Dubai-Site"),)))
            self.assertEqual(len(rows), 1)
            self.assertAlmostEqual(rows[0][0], float(_EXPECTED["nps"][key]), places=9)

    def test_service_level_filtered_to_dubai_equals_own_expected_both_days(self) -> None:
        for day, key in ((_YESTERDAY, "after"), (_BASELINE, "before")):
            rows = _run_sqlite(_plan(_SL, day, filters=(mg.Filter("site", "Dubai Site"),)))
            self.assertEqual(len(rows), 1)
            self.assertAlmostEqual(rows[0][0], float(_EXPECTED["service_level"][key]), places=9)

    def test_grouped_by_queue_equals_own_expected(self) -> None:
        rows = _run_sqlite(_plan(_NPS, _YESTERDAY, filters=(mg.Filter("survey_site", "Dubai-Site"),), group_by=("survey_queue",)))
        self.assertEqual({r[0] for r in rows}, set(sd.QUEUES))
        expected = _fraction_figures(_DATA.surveys, _YESTERDAY, "surveys")
        for queue, value in rows:
            self.assertAlmostEqual(value, float(expected[queue]), places=9, msg=queue)
        rows = _run_sqlite(_plan(_SL, _YESTERDAY, filters=(mg.Filter("site", "Dubai Site"),), group_by=("queue",)))
        expected = _fraction_figures(_DATA.queue_intervals, _YESTERDAY, "intervals")
        for queue, value in rows:
            self.assertAlmostEqual(value, float(expected[queue]), places=9, msg=queue)

    def test_nps_matches_a_plain_sql_count_form_for_all_sites(self) -> None:
        with contextlib.closing(sqlite3.connect(str(_DB))) as conn:
            own = conn.execute(
                "SELECT (COUNT(CASE WHEN score >= 9 THEN score END) - COUNT(CASE WHEN score <= 6 THEN score END)) * 100.0 / COUNT(score) "
                "FROM surveys WHERE survey_date >= ? AND survey_date < ?", (_YESTERDAY.isoformat(), _TODAY.isoformat()),
            ).fetchone()[0]
        self.assertAlmostEqual(_run_sqlite(_plan(_NPS, _YESTERDAY))[0][0], own, places=9)

    def test_the_sum_case_form_on_a_non_additive_score_is_refused(self) -> None:
        refused = mg.plan_metric(
            _model(),
            mg.Request(metric="m", formula="(SUM(CASE WHEN score >= 9 THEN 1 ELSE 0 END) - SUM(CASE WHEN score <= 6 THEN 1 ELSE 0 END)) * 100 / COUNT(score)"),
        )
        self.assertFalse(refused.allowed)

    def test_two_figures_from_two_tables_need_no_key_between_surveys_and_sites(self) -> None:
        for formula, filters in ((_NPS, (mg.Filter("survey_site", "Dubai-Site"),)), (_SL, (mg.Filter("site", "Dubai Site"),))):
            self.assertTrue(_plan(formula, _YESTERDAY, filters=filters).allowed)
        refused = mg.plan_metric(_model(), mg.Request(metric="m", formula=_NPS, filters=(mg.Filter("site", "Dubai Site"),)))
        self.assertFalse(refused.allowed, "a survey figure must not be filtered by a site that has no accepted link")

    def test_pack_validates_and_holds_service_level(self) -> None:
        result = validate_pack(_PACK)
        self.assertTrue(result.valid, result.errors)
        self.assertNotIn("SERVICE_LEVEL", result.disabled_kpis)


class SqlServerTests(unittest.TestCase):
    def test_same_figures_on_the_dummy_sql_server_and_the_database_is_removed(self) -> None:
        name = None
        try:
            with sd.sqlserver_slice_db(_DATA) as name:
                self.assertTrue(name.startswith("AutoRAG_Slice_"))
                for formula, filters, key in (
                    (_NPS, (mg.Filter("survey_site", "Dubai-Site"),), "nps"), (_SL, (mg.Filter("site", "Dubai Site"),), "service_level"),
                ):
                    decision = _plan(formula, _YESTERDAY, filters=filters)
                    rows = sd.sqlserver_query(name, decision.sql("tsql"))
                    self.assertEqual(len(rows), 1, rows)
                    self.assertAlmostEqual(float(rows[0][0]), float(_EXPECTED[key]["after"]), places=6)
        except sd.SqlServerUnavailable as exc:
            if name is not None:
                raise
            self.skipTest(f"dummy SQL Server not reachable here: {str(exc)[:120]}")
        self.assertFalse(sd.sqlserver_database_exists(name))


class NoteTests(unittest.TestCase):
    def test_note_xlsx_when_a_library_is_installed(self) -> None:
        try:
            path = sd.write_note_xlsx(Path(_TMP.name) / "note.xlsx")
        except sd.NoteLibraryMissing as exc:
            self.skipTest(str(exc))
        import openpyxl

        self.assertEqual(openpyxl.load_workbook(str(path))["Notes"]["A2"].value, sd.NOTE_TEXT)

    def test_note_pdf_when_a_library_is_installed(self) -> None:
        try:
            path = sd.write_note_pdf(Path(_TMP.name) / "note.pdf")
        except sd.NoteLibraryMissing as exc:
            self.skipTest(str(exc))
        self.assertTrue(path.read_bytes().startswith(b"%PDF"))

    def test_note_text_is_the_design_text(self) -> None:
        self.assertEqual(sd.NOTE_TEXT, "Dubai-Site Billing: system slow 14:00-16:00")


if __name__ == "__main__":
    unittest.main()
