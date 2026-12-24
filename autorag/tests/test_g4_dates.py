"""Dates stored as text: one shape check for discovery and execution, and the numbers it gives (WO dates4)."""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

import sqlalchemy

from autorag.engine import discovery
from autorag.engine import metric_guards as mg
from autorag.engine import sql_connector as sc
from autorag.engine.config import ConfigService, get_engine_setting
from autorag.engine.sql_guard import validate_and_bound_sql

_SQLITE = "sqlite"
_GOOD = {"ymd_dash": "2026-01-31", "ymd_slash": "2026/01/31", "ymd_compact": "20260131", "dmy_slash": "31/01/2026",
         "dmy_dash": "31-01-2026", "dmy_dot": "31.01.2026", "mdy_slash": "01/31/2026", "mdy_dash": "01-31-2026", "mdy_dot": "01.31.2026"}
_TIMES = ("", " 12:00", " 23:59:59", "T00:00", "T23:59:59", " 23:59:59.999", "T00:00:00.1", " 12:00:00.1234567")
_BAD_TAILS = (" 24:00", " 12:60", " 12:00:61", "x", " ", " 12:00+01:00", " 12:00:00Z", " 1:00", "T", " 12", " 12:00:00 x",
              " 12:00:00.12345678", " 12:00:00.", " 12:00.5", " 12:00:00,5", "t12:00")
_YEARS = ("1900", "2100")


@functools.lru_cache(maxsize=None)
def _setting(key: str) -> object:
    return get_engine_setting("discovery_catalog", key)


@functools.lru_cache(maxsize=None)
def _scanner(dialect: str = _SQLITE) -> discovery._Scanner:
    scanner = object.__new__(discovery._Scanner)  # noqa: SLF001
    scanner.dialect = dialect
    scanner.cfg = ConfigService().load()
    scanner.cat = _setting
    return scanner


def _values(form: str) -> dict[object, bool]:
    """value -> is it a readable date of this form."""
    good = _GOOD[form]
    out: dict[object, bool] = {good + tail: True for tail in _TIMES}
    out.update({good + tail: False for tail in _BAD_TAILS})
    two_digit_year = good.replace("2026", "26")
    out.update({" " + good: False, two_digit_year: False, good[:-1]: False, "": False, None: False, "soon": False,
                good.replace("31", "32"): False, good.replace("31", "00"): False, good.replace("2026", "0000"): False})
    other_form = next(v for f, v in _GOOD.items() if f.split("_")[1] != form.split("_")[1])
    out[other_form] = False
    return out


class NoLockTests(unittest.TestCase):
    """Nothing of ours ever asks a company's database to hold locks; several statements share a state only by SNAPSHOT reading."""

    def test_no_statement_or_setting_asks_for_a_lock(self) -> None:
        root = Path(sc.__file__).parents[1]
        for path in [*(root / "engine").rglob("*.py"), *(root / "config").glob("*.yaml")]:
            text = path.read_text(encoding="utf-8").upper()
            for word in ("SERIALIZABLE", "HOLDLOCK", "TABLOCK", "UPDLOCK", "XLOCK", "PAGLOCK", "REPEATABLE READ", "REPEATABLEREAD"):
                with self.subTest(file=path.name, word=word):
                    self.assertNotIn(word, text)

    def _run(self, snapshot_state: int) -> list[str]:
        log: list[str] = []

        class Cursor:
            description = (("a",),)

            def execute(self, sql: str, *_: object) -> None:
                log.append(sql)

            def fetchall(self) -> list:
                return [(snapshot_state,)] if "snapshot_isolation_state" in log[-1] else [(1,)]

            def fetchone(self) -> tuple:
                return self.fetchall()[0]

            def close(self) -> None:
                pass

        class Connection:
            def cursor(self) -> Cursor:
                return Cursor()

        @contextlib.contextmanager
        def opened(timeout: float):
            yield Connection()

        service = ConfigService()
        executor = sc.TdsReadOnlyExecutor(host="h", port=1433, database="d", username="u", password=None, tls_cafile=None,
                                          expected_hostname="h", config=service.load(), egress_guard=mock.Mock(), config_service=service)
        executor._open_connection = opened  # type: ignore[method-assign]  # noqa: SLF001
        executor._verify_connection = lambda conn: (None, None)  # type: ignore[method-assign]  # noqa: SLF001
        with executor._snapshot():  # noqa: SLF001
            executor._execute("count", None, 1.0)  # noqa: SLF001
        return log

    def test_sql_server_reads_by_snapshot_when_the_database_allows_it(self) -> None:
        log = self._run(1)
        self.assertEqual(log[1:], ["SET TRANSACTION ISOLATION LEVEL SNAPSHOT", "BEGIN TRANSACTION", "count", "ROLLBACK TRANSACTION"])

    def test_sql_server_is_refused_and_left_unchanged_when_it_does_not(self) -> None:
        with self.assertRaises(sc.SnapshotUnavailable):
            self._run(0)


class PrecisionTests(unittest.TestCase):
    """A fraction of a second never moves a value to another day or month and never makes two moments equal."""

    def _run(self, rows: list, formula: str, semi: bool = False, period: tuple | None = None) -> object:
        database = sqlite3.connect(":memory:")
        self.addCleanup(database.close)
        database.execute("CREATE TABLE b (account_id TEXT, happened TEXT, amount INTEGER)")
        database.executemany("INSERT INTO b VALUES (?, ?, ?)", rows)
        model = mg.Model(
            tables=(mg.Table("b", ("account_id", "happened"), time_column="happened", time_unit="day", time_text_form="ymd_dash"),),
            measures=(mg.Measure("amount", "b", "amount", additivity="semi_additive:last" if semi else "additive", column_type="integer"),),
            dimensions=(), links=(), time_units=("day",),
        )
        decision = mg.plan_metric(model, mg.Request(metric="amount", formula=formula, period=period), dialect=_SQLITE)
        self.assertTrue(decision.allowed, decision.message)
        return database.execute(decision.sql(_SQLITE)).fetchone()[0]

    def test_the_last_value_is_one_observation_even_a_tenth_of_a_second_apart(self) -> None:
        rows = [("A", "2024-04-01 12:00:00.100", 10), ("A", "2024-04-01 12:00:00.900", 20)]
        self.assertEqual(self._run(rows, "SUM(amount)", semi=True), 20)
        rows = [("A", "2024-04-01 12:00:00.1234561", 10), ("A", "2024-04-01 12:00:00.1234567", 20)]
        self.assertEqual(self._run(rows, "SUM(amount)", semi=True), 20)

    def test_the_same_moment_written_with_more_zeros_is_the_same_moment(self) -> None:
        rows = [("A", "2024-04-01 12:00:00.1", 10), ("B", "2024-04-01 12:00:00.100", 20), ("B", "2024-04-01 12:00", 40)]
        self.assertEqual(self._run(rows, "SUM(amount)", semi=True), 30)

    def test_the_last_millisecond_of_january_stays_in_january(self) -> None:
        rows = [("A", "2024-01-31 23:59:59.999", 100), ("B", "2024-02-01 00:00:00", 7)]
        january = (dt.date(2024, 1, 1), dt.date(2024, 2, 1))
        self.assertEqual(self._run(rows, "SUM(amount)", period=january), 100)


class OneShapeCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)

    def _read(self, form: str, value: object) -> object:
        """What execution makes of one stored value."""
        expression = mg._time_expression(mg.exp.column("d"), form, _SQLITE, _YEARS)  # noqa: SLF001
        query = mg.exp.select(expression).from_("(SELECT ? AS d) AS t").sql(dialect=_SQLITE)
        return self.database.execute(query, (value,)).fetchone()[0]

    def _seen(self, form: str, value: object) -> bool:
        """What discovery makes of the same value."""
        predicate = _scanner()._date_text_predicate("d", form)  # noqa: SLF001
        return bool(self.database.execute(f"SELECT CASE WHEN {predicate} THEN 1 ELSE 0 END FROM (SELECT ? AS d)", (value,)).fetchone()[0])

    def test_discovery_and_execution_read_exactly_the_same_values(self) -> None:
        for form in _GOOD:
            for value, readable in _values(form).items():
                with self.subTest(form=form, value=value):
                    self.assertEqual((self._seen(form, value), self._read(form, value) is not None), (readable, readable))

    def test_compact_dates_outside_the_year_range_are_unreadable_for_both(self) -> None:
        for value in ("30260131", "18991231"):
            self.assertEqual((self._seen("ymd_compact", value), self._read("ymd_compact", value)), (False, None))

    def test_every_date_query_passes_the_read_only_guard(self) -> None:
        service = ConfigService()
        for dialect in (_SQLITE, "tsql"):
            for form in _GOOD:
                read = mg._time_expression(mg.exp.column("d"), form, dialect, _YEARS)  # noqa: SLF001
                queries = [mg.exp.select(read).from_("t").sql(dialect=dialect),
                           f"SELECT COUNT(*) FROM t WHERE {_scanner(dialect)._date_text_predicate('d', form)}"]  # noqa: SLF001
                for sql in queries:
                    with self.subTest(dialect=dialect, form=form):
                        validate_and_bound_sql(sql, allowed_tables=("t",), config=service.load(), dialect=dialect, config_service=service)
                        self.assertEqual(list(sqlalchemy.text(sql).compile().params), [])  # nothing reads as a bind parameter

    def test_sql_server_reads_through_one_fixed_iso_text(self) -> None:
        for form in _GOOD:
            sql = mg._time_expression(mg.exp.column("d"), form, "tsql", _YEARS).sql(dialect="tsql").upper()  # noqa: SLF001
            with self.subTest(form=form):
                self.assertIn("TRY_CONVERT(DATETIME2(", sql)
                self.assertIn(", 126)", sql)
                for style in (", 101)", ", 103)", ", 104)", ", 105)", ", 110)", ", 111)", ", 120)", "DATETIME,"):
                    self.assertNotIn(style, sql)


if __name__ == "__main__":
    unittest.main()
