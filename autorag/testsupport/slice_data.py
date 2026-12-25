"""Seeded dummy data for the thin end-to-end slice "Why did NPS and service level drop yesterday at the Dubai site?".

All data is invented. Three tables with different grain and no key between `surveys` and the others:

* `sites(site_id PK, site_name, site_code)`;
* `queue_intervals(interval_id PK, site_id FK, queue, interval_start (30 minutes), offered, answered_in_sl)`;
* `surveys(survey_id PK, site_label, queue, survey_date, score)`: one survey per row; `site_label` is spelled differently from
  `sites.site_name` ("Dubai-Site" against "Dubai Site") and has no key to the other tables.

Planted main driver (only on "yesterday"): at the Dubai site the Billing queue gets twice the contacts and a much lower service level
between 14:00 and 16:00, and the Billing surveys of that day carry more detractors. The same weekday one week earlier is normal.
"today" is a parameter; the generated days are `today - n_days` .. `today - 1` (today itself is never part of the data).

Writers: SQLite (any path), the dummy SQL Server (only through `sqlserver_slice_db`, a context manager with its own random database
name and guaranteed removal) and the two notes (`.xlsx` and `.pdf`, only with libraries that are already installed).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import random
import secrets
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Sequence

DEFAULT_SEED = 20261223
DEFAULT_TODAY = dt.date(2026, 12, 23)
DEFAULT_DAYS = 15

# (site_id, site_name, site_code, label as spelled in the survey system)
SITES: tuple[tuple[int, str, str, str], ...] = (
    (1, "Dubai Site", "DXB", "Dubai-Site"),
    (2, "Abu Dhabi Site", "AUH", "Abu-Dhabi-Site"),
    (3, "Sharjah Site", "SHJ", "Sharjah-Site"),
    (4, "Doha Site", "DOH", "Doha-Site"),
)
QUEUES: tuple[str, ...] = ("Billing", "Sales", "Support", "Technical")
_BASE_OFFERED = {"Billing": 12, "Sales": 9, "Support": 11, "Technical": 7}
_SITE_FACTOR = {1: 1.2, 2: 1.0, 3: 0.8, 4: 0.9}
_FIRST_HOUR, _INTERVALS_PER_DAY = 8, 24  # 08:00 .. 19:30, every 30 minutes
_SL_RATE = 0.82
_SURVEYS_PER_GROUP = 40

DRIVER_SITE_ID = 1
DRIVER_QUEUE = "Billing"
DRIVER_START_HOUR, DRIVER_END_HOUR = 14, 16  # 14:00 up to (not including) 16:00
DRIVER_OFFERED_FACTOR = 2
DRIVER_SL_RATE = 0.45
DRIVER_SURVEYS = 48
DRIVER_PROMOTERS, DRIVER_DETRACTORS = 8, 26

NOTE_TEXT = "Dubai-Site Billing: system slow 14:00-16:00"
NOTE_FILE_STEM = "dubai_billing_note"

SITES_DDL = "CREATE TABLE sites (site_id INTEGER PRIMARY KEY, site_name TEXT NOT NULL, site_code TEXT NOT NULL)"
INTERVALS_DDL = (
    "CREATE TABLE queue_intervals (interval_id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(site_id), "
    "queue TEXT NOT NULL, interval_start DATETIME NOT NULL, offered INTEGER NOT NULL, answered_in_sl INTEGER NOT NULL)"
)
SURVEYS_DDL = (
    "CREATE TABLE surveys (survey_id INTEGER PRIMARY KEY, site_label TEXT NOT NULL, queue TEXT NOT NULL, "
    "survey_date DATE NOT NULL, score INTEGER NOT NULL)"
)
_TSQL_DDL = (
    "CREATE TABLE sites (site_id INT NOT NULL PRIMARY KEY, site_name NVARCHAR(60) NOT NULL, site_code NVARCHAR(10) NOT NULL)",
    "CREATE TABLE queue_intervals (interval_id INT NOT NULL PRIMARY KEY, site_id INT NOT NULL REFERENCES sites(site_id), "
    "queue NVARCHAR(40) NOT NULL, interval_start DATETIME2(0) NOT NULL, offered INT NOT NULL, answered_in_sl INT NOT NULL)",
    "CREATE TABLE surveys (survey_id INT NOT NULL PRIMARY KEY, site_label NVARCHAR(60) NOT NULL, queue NVARCHAR(40) NOT NULL, "
    "survey_date DATE NOT NULL, score INT NOT NULL)",
)


@dataclass(frozen=True)
class SliceData:
    seed: int
    today: dt.date
    days: tuple[dt.date, ...]
    sites: tuple[tuple[int, str, str], ...]
    queue_intervals: tuple[tuple[int, int, str, str, int, int], ...]
    surveys: tuple[tuple[int, str, str, str, int], ...]

    @property
    def yesterday(self) -> dt.date:
        return self.today - dt.timedelta(days=1)

    @property
    def baseline_day(self) -> dt.date:
        """Same weekday last week."""
        return self.yesterday - dt.timedelta(days=7)


def build_slice_data(seed: int = DEFAULT_SEED, today: dt.date = DEFAULT_TODAY, n_days: int = DEFAULT_DAYS) -> SliceData:
    """Same seed, same `today`, same `n_days` = identical data. `n_days` must be at least 8 so that last week's weekday exists."""
    if n_days < 8:
        raise ValueError("n_days must be at least 8 (yesterday and the same weekday last week)")
    rng = random.Random(seed)
    yesterday = today - dt.timedelta(days=1)
    days = tuple(today - dt.timedelta(days=k) for k in range(n_days, 0, -1))
    intervals: list[tuple[int, int, str, str, int, int]] = []
    surveys: list[tuple[int, str, str, str, int]] = []
    interval_id = survey_id = 0
    for day in days:
        for site_id, _name, _code, label in SITES:
            for queue in QUEUES:
                planted_group = day == yesterday and site_id == DRIVER_SITE_ID and queue == DRIVER_QUEUE
                for slot in range(_INTERVALS_PER_DAY):
                    hour, minute = _FIRST_HOUR + slot // 2, 30 * (slot % 2)
                    base = _BASE_OFFERED[queue] * _SITE_FACTOR[site_id]
                    offered = max(1, round(base) + rng.randint(-2, 2))
                    rate = _SL_RATE + rng.uniform(-0.03, 0.03)
                    if planted_group and DRIVER_START_HOUR <= hour < DRIVER_END_HOUR:
                        offered *= DRIVER_OFFERED_FACTOR
                        rate = DRIVER_SL_RATE + rng.uniform(-0.02, 0.02)
                    answered = sum(1 for _ in range(offered) if rng.random() < rate)
                    interval_id += 1
                    start = dt.datetime(day.year, day.month, day.day, hour, minute).strftime("%Y-%m-%d %H:%M:%S")
                    intervals.append((interval_id, site_id, queue, start, offered, answered))
                if planted_group:
                    count, promoters, detractors = DRIVER_SURVEYS, DRIVER_PROMOTERS, DRIVER_DETRACTORS
                else:
                    count = _SURVEYS_PER_GROUP
                    promoters, detractors = 20 + rng.randint(-2, 2), 8 + rng.randint(-2, 2)
                scores = (
                    [rng.choice((9, 10)) for _ in range(promoters)]
                    + [rng.randint(0, 6) for _ in range(detractors)]
                    + [rng.choice((7, 8)) for _ in range(count - promoters - detractors)]
                )
                rng.shuffle(scores)
                for score in scores:
                    survey_id += 1
                    surveys.append((survey_id, label, queue, day.isoformat(), score))
    return SliceData(
        seed=seed, today=today, days=days, sites=tuple((s[0], s[1], s[2]) for s in SITES),
        queue_intervals=tuple(intervals), surveys=tuple(surveys),
    )


# ------------------------------------------------------------------------------------------------ SQLite

def write_sqlite(path: Path | str, data: SliceData) -> Path:
    """Write the three tables to a new SQLite file (an existing file is replaced)."""
    target = Path(path)
    if target.exists():
        target.unlink()
    with contextlib.closing(sqlite3.connect(str(target))) as conn:
        for ddl in (SITES_DDL, INTERVALS_DDL, SURVEYS_DDL):
            conn.execute(ddl)
        conn.executemany("INSERT INTO sites VALUES (?, ?, ?)", data.sites)
        conn.executemany("INSERT INTO queue_intervals VALUES (?, ?, ?, ?, ?, ?)", data.queue_intervals)
        conn.executemany("INSERT INTO surveys VALUES (?, ?, ?, ?, ?)", data.surveys)
        conn.commit()
    return target


# ------------------------------------------------------------------------------------------------ SQL Server (dummy, local)

SQLSERVER_INSTANCE = r"lpc:.\SQLEXPRESS"
_BATCH = 500


class SqlServerUnavailable(RuntimeError):
    """The dummy SQL Server cannot be reached or the run is not possible here."""


def _sqlcmd(args: Sequence[str], timeout: int = 180) -> str:
    from autorag.testsupport.native_tools import sqlcmd_path

    try:
        exe = sqlcmd_path()
    except FileNotFoundError as exc:
        raise SqlServerUnavailable(str(exc)) from exc
    proc = subprocess.run([exe, "-E", "-S", SQLSERVER_INSTANCE, "-b", "-l", "10", *args], text=True, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise SqlServerUnavailable((proc.stdout + proc.stderr).strip()[:400])
    return proc.stdout


def _lit(value: Any) -> str:
    if isinstance(value, int):
        return str(value)
    return "N'" + str(value).replace("'", "''") + "'"


def _insert_script(table: str, rows: Sequence[tuple[Any, ...]]) -> Iterator[str]:
    for start in range(0, len(rows), _BATCH):
        chunk = rows[start:start + _BATCH]
        yield f"INSERT INTO {table} VALUES " + ", ".join("(" + ", ".join(_lit(v) for v in row) + ")" for row in chunk) + ";"


@contextlib.contextmanager
def sqlserver_slice_db(data: SliceData) -> Iterator[str]:
    """Create a database with its own random name on the dummy SQL Server, fill it, yield the name and ALWAYS drop it again."""
    name = "AutoRAG_Slice_" + secrets.token_hex(6)
    try:
        _sqlcmd(["-Q", f"CREATE DATABASE [{name}]"])
        try:
            lines = [f"USE [{name}];", "GO"]
            lines += [ddl + ";" for ddl in _TSQL_DDL] + ["GO"]
            for table, rows in (("sites", data.sites), ("queue_intervals", data.queue_intervals), ("surveys", data.surveys)):
                lines += list(_insert_script(table, rows))
                lines.append("GO")
            with tempfile.TemporaryDirectory() as tmp:
                script = Path(tmp) / "load.sql"
                script.write_text("\n".join(lines) + "\n", encoding="utf-8")
                _sqlcmd(["-i", str(script)], timeout=600)
            yield name
        finally:
            _drop_database(name)
    except SqlServerUnavailable:
        _drop_database(name)
        raise


def _drop_database(name: str) -> None:
    try:
        _sqlcmd(["-Q", f"IF DB_ID(N'{name}') IS NOT NULL BEGIN ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{name}]; END"])
    except SqlServerUnavailable:
        pass


def sqlserver_database_exists(name: str) -> bool:
    out = _sqlcmd(["-h", "-1", "-W", "-Q", f"SET NOCOUNT ON; SELECT COUNT(*) FROM sys.databases WHERE name = N'{name}'"])
    return out.strip().splitlines()[-1].strip() == "1"


def sqlserver_query(database: str, sql: str) -> list[list[str]]:
    """Run one read query on the slice database; returns rows of text cells (no header)."""
    out = _sqlcmd(["-d", database, "-h", "-1", "-W", "-s", "|", "-Q", "SET NOCOUNT ON; " + sql])
    return [[c.strip() for c in line.split("|")] for line in out.splitlines() if line.strip()]


# ------------------------------------------------------------------------------------------------ the note (.xlsx, .pdf)

class NoteLibraryMissing(RuntimeError):
    """No library for this file type is installed in the running interpreter (nothing is written by hand)."""


def write_note_xlsx(path: Path | str) -> Path:
    try:
        import openpyxl
    except ImportError as exc:
        raise NoteLibraryMissing("openpyxl is not installed in this interpreter") from exc
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Notes"
    sheet["A1"] = "Note"
    sheet["A2"] = NOTE_TEXT
    book.save(str(path))
    return Path(path)


def write_note_pdf(path: Path | str) -> Path:
    try:
        from reportlab.pdfgen import canvas  # type: ignore[import-not-found]
    except ImportError:
        canvas = None
    if canvas is not None:
        pdf = canvas.Canvas(str(path))
        pdf.drawString(72, 760, NOTE_TEXT)
        pdf.save()
        return Path(path)
    try:
        from fpdf import FPDF  # type: ignore[import-not-found]
    except ImportError as exc:
        raise NoteLibraryMissing("no PDF writer (reportlab, fpdf) is installed in this interpreter") from exc
    doc = FPDF()
    doc.add_page()
    doc.set_font("Helvetica", size=12)
    doc.cell(0, 10, NOTE_TEXT)
    doc.output(str(path))
    return Path(path)
