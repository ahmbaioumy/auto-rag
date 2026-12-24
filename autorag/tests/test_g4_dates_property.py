"""200 invented tables (WO dates4): random date shapes, broken values, filters and groups. The number and the count of left-out rows
equal a plain Python calculation. SQLite always; SQL Server when AUTORAG_SQLCMD_SERVER names a server `sqlcmd -E` can reach."""

from __future__ import annotations

import datetime as dt
import os
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from autorag.engine import metric_guards as mg

_PARTS = tuple(range(first, first + 50) for first in range(0, 200, 50))  # so each test stays short on a slow PC
_YEARS = (1900, 2100)
_FORMS = ("ymd_dash", "ymd_slash", "ymd_compact", "dmy_slash", "dmy_dash", "dmy_dot", "mdy_slash", "mdy_dash", "mdy_dot")
_SEPARATORS = {"dash": "-", "slash": "/", "dot": ".", "compact": ""}
_TEAMS = ("north", "south", "east")
_NOISE = "0123456789-/. :Ttx"
_TIME = r"(?:[ T]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{1,7}))?)?)?"


def _written(form: str, day: dt.date, rng: random.Random) -> str:
    order, name = form.split("_")
    parts = {"y": f"{day.year:04d}", "m": f"{day.month:02d}", "d": f"{day.day:02d}"}
    text = _SEPARATORS[name].join(parts[part] for part in order)
    if rng.random() < 0.4:
        text += rng.choice(" T") + f"{rng.choice((0, 12, 23)):02d}:{rng.choice((0, 59)):02d}"
        if rng.random() < 0.6:
            text += f":{rng.choice((0, 59)):02d}"
            if rng.random() < 0.5:
                text += "." + str(rng.choice((1, 100, 900, 999, 9999999)))
    return text


def _stored(form: str, rng: random.Random) -> str | None:
    """Mostly a date of the form in a narrow window (so periods and ties happen), else something broken."""
    day = dt.date(2024, 1, 29) + dt.timedelta(days=rng.randrange(6))
    text = _written(form, day, rng)
    if rng.random() < 0.75:
        return text
    at = rng.randrange(len(text))
    return rng.choice((
        None, "", "   ", "soon", text[:at] + text[at + 1:], text[:at] + rng.choice(_NOISE) + text[at + 1:], text + rng.choice(_NOISE),
        " " + text, text.replace("2024", "24"), text.replace("2024", "0000"), _written(rng.choice(_FORMS), day, rng),
        _written(form, day, rng).replace("01", "13"), text + " 24:00", text + ".12345678",
    ))


def _moment(form: str, value: str | None) -> tuple | None:
    """Plain Python's reading of one stored value: (day, hour, minute, second, fraction) or None."""
    if value is None:
        return None
    order, name = form.split("_")
    separator = re.escape(_SEPARATORS[name])
    pattern = separator.join("([0-9]{4})" if part == "y" else "([0-9]{2})" for part in order) + _TIME
    found = re.fullmatch(pattern, value)
    if found is None:
        return None
    parts = dict(zip(order, (int(found.group(n)) for n in (1, 2, 3))))
    if name == "compact" and not _YEARS[0] <= parts["y"] <= _YEARS[1]:
        return None
    try:
        day = dt.date(parts["y"], parts["m"], parts["d"])
    except ValueError:
        return None
    hour, minute, second = (int(found.group(n) or 0) for n in (4, 5, 6))
    if hour > 23 or minute > 59 or second > 59:
        return None
    return day, hour, minute, second, (found.group(7) or "").ljust(7, "0")


class _Case:
    def __init__(self, seed: int) -> None:
        rng = random.Random(seed)
        self.form = rng.choice(_FORMS)
        self.semi = rng.random() < 0.35
        self.rows = [(f"a{rng.randrange(5)}" if self.semi else f"r{n}", rng.choice(_TEAMS), _stored(self.form, rng), rng.randrange(1, 100))
                     for n in range(rng.randrange(1, 14))]
        start = dt.date(2024, 1, 29) + dt.timedelta(days=rng.randrange(5))
        self.period = (start, start + dt.timedelta(days=rng.randrange(1, 5))) if rng.random() < 0.8 or not self.semi else None
        self.only = rng.choice(_TEAMS) if rng.random() < 0.4 else None
        self.grouped = rng.random() < 0.4
        self.model = mg.Model(
            tables=(mg.Table("t", ("account", "day") if self.semi else ("account",), time_column="day", time_unit="day",
                             time_text_form=self.form, time_years=_YEARS if self.form == "ymd_compact" else None),),
            measures=(mg.Measure("amount", "t", "amount", additivity="semi_additive:last" if self.semi else "additive",
                                 column_type="integer"),),
            dimensions=(mg.Dimension("team", "t", "team", column_type="nvarchar"),), links=(), time_units=("day",),
        )
        self.request = mg.Request(metric="amount", formula="SUM(amount)", period=self.period,
                                  filters=(mg.Filter("team", self.only),) if self.only else (),
                                  group_by=("team",) if self.grouped else ())

    def plan(self, dialect: str) -> mg.Decision:
        return mg.plan_metric(self.model, self.request, dialect=dialect)

    def expected(self) -> tuple[list, list]:
        """(number per group, (rows, without a date, unreadable) per group) by plain Python."""
        rows = [row for row in self.rows if self.only is None or row[1] == self.only]
        key = (lambda row: row[1]) if self.grouped else (lambda row: "")
        counts: dict[str, list[int]] = {} if self.grouped else {"": [0, 0, 0]}
        inside = []
        for row in rows:
            moment = _moment(self.form, row[2])
            blank = row[2] is None or not row[2].strip(" ")
            tally = counts.setdefault(key(row), [0, 0, 0])
            tally[0] += 1
            tally[1] += blank
            tally[2] += not blank and moment is None
            if self.period is None or (moment is not None and self.period[0] <= moment[0] < self.period[1]):
                inside.append((row, moment))
        if self.semi:  # the last moment of each account among the rows asked for, then added up
            last: dict[str, tuple] = {}
            for row, moment in inside:
                if moment is not None and (row[0] not in last or moment > last[row[0]]):
                    last[row[0]] = moment
            inside = [(row, moment) for row, moment in inside if moment is not None and moment == last[row[0]]]
        numbers: dict[str, int] = {}
        for row, _ in inside:
            numbers[key(row)] = numbers.get(key(row), 0) + row[3]
        if not self.grouped:
            numbers.setdefault("", None)  # type: ignore[arg-type]
        return sorted(numbers.items()), sorted((group, *tally) for group, tally in counts.items())

    def statements(self, dialect: str) -> list[tuple[str, int]]:
        """(SQL, columns) the engine would run: one statement that also counts, or the number and a separate count."""
        decision = self.plan(dialect)
        group = int(self.grouped)
        if decision.counted:
            out = [(decision.sql(dialect), group + 4 + 2 * group)]  # [team,] value, rows, missing, unreadable [, inside, share]
        else:
            out = [(decision.sql(dialect), group + 1)]
            if decision.time_validation_plans:
                count = mg.Decision(True, plan=decision.time_validation_plans[0], columns=()).sql(dialect)
                out.append((count, group + 3 + group))  # [team,] rows, missing, unreadable [, share]
        return out

    def shaped(self, results: list[list]) -> tuple[list, list]:
        """Result rows (tuples of text / None) in the shape `expected` has."""
        first = int(self.grouped)
        if len(results) == 1:  # counted: number and counts in the same rows
            rows = results[0]
            number = sorted((row[0] if self.grouped else "", _int(row[first])) for row in rows if not self.grouped or _int(row[first + 4]))
            count = sorted((row[0] if self.grouped else "", *(_int(v) or 0 for v in row[first + 1:first + 4])) for row in rows)
        else:
            number = sorted((row[0] if self.grouped else "", _int(row[first])) for row in results[0])
            count = sorted((row[0] if self.grouped else "", *(_int(v) or 0 for v in row[first:first + 3])) for row in results[1])
        return number, count


def _int(value: object) -> int | None:
    return None if value is None or value == "NULL" else int(value)  # type: ignore[call-overload]


class SqlitePropertyTests(unittest.TestCase):
    def test_tables_0_to_49(self) -> None:
        self._check(_PARTS[0])

    def test_tables_50_to_99(self) -> None:
        self._check(_PARTS[1])

    def test_tables_100_to_149(self) -> None:
        self._check(_PARTS[2])

    def test_tables_150_to_199(self) -> None:
        self._check(_PARTS[3])

    def _check(self, seeds: range) -> None:
        for seed in seeds:
            case = _Case(seed)
            database = sqlite3.connect(":memory:")
            database.execute("CREATE TABLE t (account TEXT, team TEXT, day TEXT, amount INTEGER)")
            database.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", case.rows)
            found = [database.execute(sql).fetchall() for sql, _ in case.statements("sqlite")]
            database.close()
            with self.subTest(seed=seed, form=case.form, semi=case.semi):
                self.assertEqual(case.shaped(found), case.expected())


def _literal(value: object) -> str:
    if value is None:
        return "CAST(NULL AS nvarchar(40))"
    return str(value) if isinstance(value, int) else "N'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(os.environ.get("AUTORAG_SQLCMD_SERVER") and shutil.which("sqlcmd"), "no SQL Server: set AUTORAG_SQLCMD_SERVER")
class SqlServerPropertyTests(unittest.TestCase):
    """The same 200 tables as CTEs of literals (nothing is created or written on the server)."""

    def test_tables_0_to_49(self) -> None:
        self._check(_PARTS[0])

    def test_tables_50_to_99(self) -> None:
        self._check(_PARTS[1])

    def test_tables_100_to_149(self) -> None:
        self._check(_PARTS[2])

    def test_tables_150_to_199(self) -> None:
        self._check(_PARTS[3])

    def _check(self, seeds: range) -> None:
        cases = [_Case(seed) for seed in seeds]
        script = ["set nocount on; set language french; set dateformat ydm;", "GO"]
        for seed, case in zip(seeds, cases):
            values = ", ".join("(" + ", ".join(_literal(v) for v in row) + ")" for row in case.rows)
            for kind, (sql, width) in enumerate(case.statements("tsql")):
                if "ORDER BY" in sql:  # the guard's row cap does this for the engine; a derived table needs it too
                    sql = sql.replace("SELECT ", "SELECT TOP 100000 ", 1)
                names = [f"c{n}" for n in range(width)]
                cells = ", ".join(f"coalesce(cast({name} as nvarchar(40)), N'NULL')" for name in names)
                script += [f"with t(account, team, day, amount) as (select * from (values {values}) v(account, team, day, amount)),",
                           f"q({', '.join(names)}) as (select * from ({sql}) x)",
                           f"select concat_ws('|', '{seed}', '{kind}', {cells}, 'end') from q;", "GO"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "property.sql"
            path.write_text("\n".join(script), encoding="utf-8")
            done = subprocess.run(["sqlcmd", "-S", os.environ["AUTORAG_SQLCMD_SERVER"], "-E", "-C", "-b", "-h", "-1", "-W", "-i",
                                   str(path)], capture_output=True, text=True, timeout=600, check=False)
        self.assertEqual(done.returncode, 0, done.stdout[-800:])
        found: dict[tuple[int, int], list] = {}
        for line in done.stdout.splitlines():
            parts = line.split("|")
            if len(parts) > 3 and parts[0].isdigit() and parts[-1] == "end":
                found.setdefault((int(parts[0]), int(parts[1])), []).append(parts[2:-1])
        for seed, case in zip(seeds, cases):
            with self.subTest(seed=seed, form=case.form, semi=case.semi):
                results = [found.get((seed, kind), []) for kind in range(len(case.statements("tsql")))]
                self.assertEqual(case.shaped(results), case.expected())


_COLLATIONS = ("Latin1_General_CI_AI", "Latin1_General_CI_AS", "SQL_Latin1_General_CP1_CI_AS", "Latin1_General_CS_AS",
               "Latin1_General_BIN2", "French_CI_AI", "Turkish_CI_AI", "Japanese_CI_AS", "Latin1_General_100_CI_AI_SC")
# look-alikes a tolerant collation takes for the real character: none is the shape
_ALIKE = ("2024-04-01\u016412:00", "2024-04-01\u016512:00", "2024-04-01t12:00", "2024-04-01\uff3412:00", "2024\uff0d04-01",
          "2024-04\u201001", "\uff12\uff10\uff12\uff14-04-01", "2024-0\uff14-01", "2024-04-01 1\u00b2:00",
          "2024-04-01\u00a012:00", "2024-04-01 12\uff1a00", "2024-04-01 12:00:00\uff0e5", "2024-04-01 12:00:00.\uff15",
          "2024-04-01T12:00", "2024-04-01 12:00:00.5", "2024-04-01")


@unittest.skipUnless(os.environ.get("AUTORAG_SQLCMD_SERVER") and shutil.which("sqlcmd"), "no SQL Server: set AUTORAG_SQLCMD_SERVER")
class SqlServerCollationTests(unittest.TestCase):
    """Whatever collation a column has, SQL Server reads exactly what SQLite reads (literals only, nothing is created)."""

    def test_every_collation_reads_what_sqlite_reads(self) -> None:
        read = mg._time_expression(mg.exp.column("d"), "ymd_dash", "sqlite").sql(dialect="sqlite")  # noqa: SLF001
        database = sqlite3.connect(":memory:")
        expected = [database.execute(f"SELECT ({read}) IS NOT NULL FROM (SELECT ? AS d)", (value,)).fetchone()[0] for value in _ALIKE]
        self.assertEqual(sum(expected), 3)  # only the last three are dates
        sql = mg._time_expression(mg.exp.column("d"), "ymd_dash", "tsql").sql(dialect="tsql")  # noqa: SLF001
        script = ["set nocount on;"]
        for collation in _COLLATIONS:
            for number, value in enumerate(_ALIKE):
                text = "+".join(f"NCHAR({ord(c)})" for c in value)
                script.append(f"select concat_ws('|', '{collation}', '{number}', case when ({sql}) is null then 0 else 1 end, 'end') "
                              f"from (select cast({text} as nvarchar(40)) collate {collation} as d) t;")
            script.append("GO")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "collations.sql"
            path.write_text("\n".join(script), encoding="utf-8")
            done = subprocess.run(["sqlcmd", "-S", os.environ["AUTORAG_SQLCMD_SERVER"], "-E", "-C", "-b", "-h", "-1", "-W", "-i",
                                   str(path)], capture_output=True, text=True, timeout=200, check=False)
        self.assertEqual(done.returncode, 0, done.stdout[-800:])
        found = {(p[0], int(p[1])): int(p[2]) for p in (line.split("|") for line in done.stdout.splitlines()) if p[-1] == "end"}
        for collation in _COLLATIONS:
            with self.subTest(collation=collation):
                wrong = [ascii(v) for n, v in enumerate(_ALIKE) if found.get((collation, n)) != expected[n]]
                self.assertEqual(wrong, [])


if __name__ == "__main__":
    unittest.main()
