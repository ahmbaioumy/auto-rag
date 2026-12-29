"""Build deterministic, invented contact-centre call data for core-layer development.

`make_events` is the truth: one record per call that really happened, holding the values a correct system must end up with
(a corrected call holds the corrected value). `month_tables` writes that truth as the source delivers it: renamed columns,
other units and codes, repeats and late corrections.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import random
import sqlite3
from pathlib import Path


def _setting(default: object, range_text: str, topic: str, name: str) -> dict[str, object]:
    return {"name": name, "default": default, "recommended": default, "range": range_text, "topic": topic}


SETTINGS = {
    "seed": _setting(731942, "Non-negative integer", "coredata_reproducibility", "Invented event seed"),
    "calls_per_month": _setting(2000, "20 through 200000 (middle month)", "coredata_size", "Calls per month"),
    "large_calls_per_month": _setting(200000, "20 through 200000", "coredata_size", "Large calls per month"),
    "first_year": _setting(2024, "Four digit year", "coredata_period", "First data year"),
    "month_count": _setting(24, "24", "coredata_period", "Monthly table count"),
    "wide_column_count": _setting(120, "At least 15", "coredata_shape", "Wide table columns"),
    "wide_row_count": _setting(500, "At least 1", "coredata_shape", "Wide table rows per year"),
    "small_table_count": _setting(60, "Positive integer", "coredata_shape", "Small monthly table count"),
    "insert_batch_size": _setting(1000, "1 through 1000", "coredata_export", "SQL Server insert batch size"),
    # every change below happens once, in the named month, and lasts
    "second_wait_name_from": _setting("2024-06", "YYYY-MM", "coredata_schema_change", "Second waiting-time name from"),
    "third_wait_name_from": _setting("2025-01", "YYYY-MM", "coredata_schema_change", "Third waiting-time name from"),
    "minute_wait_from": _setting("2025-04", "YYYY-MM", "coredata_units", "Waiting time in minutes from"),
    "post_call_work_from": _setting("2024-04", "YYYY-MM", "coredata_schema_change", "Post-call work recorded from"),
    "priority_code_change_from": _setting("2024-07", "YYYY-MM", "coredata_codes", "New meaning of the priority codes from"),
    "channel_letters_from": _setting("2024-10", "YYYY-MM", "coredata_codes", "Channel written as letters from"),
    "typed_date_from": _setting("2024-09", "YYYY-MM", "coredata_types", "Call date stored as a date from"),
    # single months that differ
    "missing_wait_month": _setting("2024-07", "YYYY-MM", "coredata_coverage", "Month without a waiting-time column"),
    "missing_survey_month": _setting("2024-08", "YYYY-MM", "coredata_coverage", "Month without a survey column"),
    "text_talk_months": _setting(("2024-03", "2025-02"), "YYYY-MM list", "coredata_types", "Months with talk time as text"),
    "partial_month": _setting("2025-12", "YYYY-MM", "coredata_coverage", "Month recorded only in part"),
    "partial_last_day": _setting(20, "1 through 28", "coredata_coverage", "Last recorded day of the partial month"),
    "duplicate_every": _setting(50, "At least 1", "coredata_delivery", "February: every n-th call delivered twice"),
    "correction_every": _setting(20, "At least 1", "coredata_delivery", "May: every n-th call corrected later"),
    "database_prefix": _setting("call_lab", "SQL identifier prefix", "coredata_identity", "Database name prefix"),
    "output_directory": _setting("coredata-output", "Writable directory path", "coredata_export", "Output directory"),
}


def value_of(name: str):
    return SETTINGS[name]["default"]


WAIT_NAMES = ("wait_seconds", "queue_delay_seconds", "hold_before_answer_s")
WAIT_MINUTE_NAME = "wait_minutes"
PRIVATE_COLUMN = "invented_caller_number"
SCHEMA = "calls"
SMALL_TABLE_PREFIX = "calls_micro_"
WIDE_TABLE = "calls_wide"
SNAPSHOT_TABLE = "calls_cumulative_snapshot"
OTHER_TOPIC_TABLE = "staff_pulse_monthly"
QUEUE_TABLE = "queue_directory"
AGENT_TABLE = "agent_roster"
COVERAGE_TABLE = "source_month_coverage"
CODE_MAP_TABLE = "code_definitions"
QUEUES = {"Q00": "Billing", "Q01": "Orders", "Q02": "Customer's Returns", "Q03": "Technical Help",
          "Q04": "New Accounts", "Q05": "General"}
TEAM_NAMES = ("Team Amber", "Team Birch", "Team Cedar")
AGENT_TEAMS = {f"A{index:03d}": TEAM_NAMES[index % len(TEAM_NAMES)] for index in range(18)}
CHANNEL_LETTERS = {"voice": "V", "chat": "C", "callback": "B"}

SQLITE_TYPES = {"BIGINT": "INTEGER", "DECIMAL": "REAL", "DATE": "DATE", "NVARCHAR": "TEXT"}
# canonical columns of the snapshot and wide tables, with their SQL Server types
EVENT_COLUMNS = (
    ("call_id", "NVARCHAR(40)"), ("caller_id", "NVARCHAR(40)"), ("call_date", "DATE"), ("wait_seconds", "BIGINT"),
    ("talk_seconds", "BIGINT"), ("resolved", "BIGINT"), ("channel", "NVARCHAR(10)"), ("service_class", "NVARCHAR(10)"),
    ("queue_id", "NVARCHAR(3)"), ("agent_id", "NVARCHAR(4)"), (PRIVATE_COLUMN, "NVARCHAR(40)"),
    ("survey_score", "BIGINT"), ("hold_seconds", "BIGINT"), ("post_call_work_seconds", "BIGINT"),
)


class Table:
    """One source table: typed columns, keys and the delivered rows."""

    def __init__(self, name: str, columns, rows: list[dict], primary_key=(), foreign_keys=()) -> None:
        self.name = name
        self.columns = tuple(columns)  # (name, SQL Server type)
        self.rows = rows
        self.primary_key = tuple(primary_key)
        self.foreign_keys = tuple(foreign_keys)  # (column, referenced table, referenced column)


def ym(year: int, month: int) -> str:
    return f"{year}-{month:02d}"


def month_keys() -> list[tuple[int, int]]:
    first = int(value_of("first_year"))
    return [(first + offset // 12, offset % 12 + 1) for offset in range(int(value_of("month_count")))]


def month_table_name(year: int, month: int) -> str:
    return f"calls_{year}_{month:02d}"


def calls_in_month(index: int, mean: int) -> int:
    """Months differ clearly (factor 3.3) and no two are equal: the weights are a fixed order of 10/20 .. 33/20."""
    return (mean * (10 + (7 * index + 3) % 24) + 10) // 20


def _check_size(calls_per_month: int | None) -> int:
    mean = value_of("calls_per_month") if calls_per_month is None else calls_per_month
    if not isinstance(mean, int) or not 20 <= mean <= value_of("large_calls_per_month"):
        raise ValueError("calls_per_month must be a whole number from 20 through the large size")
    return mean


def make_events(calls_per_month: int | None = None, seed: int | None = None) -> list[dict]:
    """The true calls, with the values that are valid after all corrections."""
    mean = _check_size(calls_per_month)
    rng = random.Random(value_of("seed") if seed is None else seed)
    callers = max(10, mean * 3)
    events: list[dict] = []
    for index, (year, month) in enumerate(month_keys()):
        key = ym(year, month)
        size = calls_in_month(index, mean)
        weight = size / mean
        days = calendar.monthrange(year, month)[1]
        if key == value_of("partial_month"):
            days, size = value_of("partial_last_day"), size * value_of("partial_last_day") // days
        for seq in range(size):
            agent = f"A{rng.randrange(len(AGENT_TEAMS)):03d}"
            draw = rng.random()
            if draw < 0.2:
                service = "priority"
            elif draw < 0.3 and key >= value_of("priority_code_change_from"):
                service = "overflow"
            else:
                service = "normal"
            resolved_chance = 0.97 - 0.25 * weight + (0.1 if AGENT_TEAMS[agent] == TEAM_NAMES[0] else 0.0)
            events.append({
                "call_id": f"C{year}{month:02d}{seq:06d}",
                "caller_id": f"caller-{rng.randrange(callers):06d}",
                "call_date": dt.date(year, month, seq % days + 1),
                # busy months wait longer and talk longer: an average of monthly averages is visibly wrong.
                # Waits are whole multiples of 3 seconds, so minutes with 2 decimals hold them exactly.
                "wait_seconds": 3 * (rng.randrange(5, 45) + round(60 * weight)),
                "talk_seconds": 40 + rng.randrange(600) + int(500 * weight),
                "resolved": 1 if rng.random() < resolved_chance else 0,
                "channel": rng.choices(("voice", "chat", "callback"), weights=(5, 3, 2))[0],
                "service_class": service,
                "queue_id": rng.choices(tuple(QUEUES), weights=(6, 5, 4, 3, 2, 1))[0],
                "agent_id": agent,
                PRIVATE_COLUMN: f"invented-line-{rng.randrange(100):02d}-{rng.randrange(10000):04d}",
                "survey_score": None if rng.randrange(4) else 1 + rng.randrange(5),
                "hold_seconds": rng.randrange(90),
                "post_call_work_seconds": rng.randrange(180) if key >= value_of("post_call_work_from") else None,
            })
    # two different calls with equal values
    first, second = events[0], events[1]
    events[1] = {**first, "call_id": second["call_id"] + "-different"}
    return events


def wait_column(key: str) -> str | None:
    """Name of the waiting-time column in the month table `key` (YYYY-MM); None = the month has none."""
    if key == value_of("missing_wait_month"):
        return None
    if key >= value_of("minute_wait_from"):
        return WAIT_MINUTE_NAME
    if key >= value_of("third_wait_name_from"):
        return WAIT_NAMES[2]
    return WAIT_NAMES[1] if key >= value_of("second_wait_name_from") else WAIT_NAMES[0]


def _service_code(service: str, key: str) -> str:
    if key < value_of("priority_code_change_from"):
        return {"normal": "N", "priority": "P"}[service]
    return {"normal": "N", "priority": "H", "overflow": "P"}[service]  # "P" now means something else


def _month_columns(year: int, month: int) -> list[tuple[str, str]]:
    key = ym(year, month)
    wait = wait_column(key)
    columns = [("call_id", "NVARCHAR(40)"), ("caller_id", "NVARCHAR(40)"),
               ("call_date", "DATE" if key >= value_of("typed_date_from") else "NVARCHAR(10)")]
    if wait:
        columns.append((wait, "DECIMAL(9,2)" if wait == WAIT_MINUTE_NAME else "BIGINT"))
    columns += [("talk_seconds", "NVARCHAR(12)" if key in value_of("text_talk_months") else "BIGINT"),
                ("resolved", "BIGINT"), ("channel", "NVARCHAR(10)"), ("priority_code", "NVARCHAR(1)"),
                ("queue_id", "NVARCHAR(3)"), ("agent_id", "NVARCHAR(4)"), (PRIVATE_COLUMN, "NVARCHAR(40)")]
    if key != value_of("missing_survey_month"):
        columns.append(("survey_score", "BIGINT"))
    columns.append(("hold_seconds", "BIGINT"))
    if key >= value_of("post_call_work_from"):
        columns.append(("post_call_work_seconds", "BIGINT"))
    columns.append(("delivery_id", "NVARCHAR(20)"))
    if month == 5:
        columns.append(("delivery_version", "NVARCHAR(12)"))
    if key == ym(int(value_of("first_year")), 1):
        columns.reverse()
    elif year > int(value_of("first_year")):  # the private column moved to the front half
        private = next(c for c in columns if c[0] == PRIVATE_COLUMN)
        columns.remove(private)
        columns.insert(2, private)
    return columns


def _delivered(event: dict, key: str, wait: int) -> dict:
    """One row as the source writes it in the month `key`, with the waiting time `wait` (seconds)."""
    row = {name: event[name] for name in ("call_id", "caller_id", "resolved", "queue_id", "agent_id", PRIVATE_COLUMN,
                                          "survey_score", "hold_seconds", "post_call_work_seconds")}
    row["call_date"] = event["call_date"].isoformat()
    name = wait_column(key)
    if name:
        row[name] = wait / 60 if name == WAIT_MINUTE_NAME else wait
    talk = event["talk_seconds"]
    row["talk_seconds"] = str(talk) if key in value_of("text_talk_months") else talk
    row["channel"] = CHANNEL_LETTERS[event["channel"]] if key >= value_of("channel_letters_from") else event["channel"]
    row["priority_code"] = _service_code(event["service_class"], key)
    return row


def _month_table(year: int, month: int, events: list[dict], stats: dict[str, int]) -> Table:
    key = ym(year, month)
    rows: list[dict] = []
    repeats: list[dict] = []
    corrections: list[dict] = []
    for position, event in enumerate(events):
        wait = event["wait_seconds"]
        if month == 5 and position % value_of("correction_every") == 0:
            rows.append(_delivered(event, key, wait + 300))  # the first delivery had a wrong value
            corrections.append({**_delivered(event, key, wait), "delivery_version": "corrected"})
            continue
        rows.append(_delivered(event, key, wait))
        if month == 2 and position % value_of("duplicate_every") == 0:
            repeats.append(dict(rows[-1]))
    stats["duplicates"] += len(repeats)
    stats["corrections"] += len(corrections)
    rows += repeats + corrections
    for position, row in enumerate(rows):
        row["delivery_id"] = f"D{year}{month:02d}{position:06d}"
    return Table(month_table_name(year, month), _month_columns(year, month), rows, ("delivery_id",),
                 (("queue_id", QUEUE_TABLE, "queue_id"), ("agent_id", AGENT_TABLE, "agent_id")))


def _code_rows(year: int) -> list[dict]:
    rows = []
    for month in range(1, 13):
        key = ym(year, month)
        codes = [("priority", "N", "normal")]
        if key < value_of("priority_code_change_from"):
            codes.append(("priority", "P", "priority"))
        else:
            codes += [("priority", "H", "priority"), ("priority", "P", "overflow")]
        for channel, letter in CHANNEL_LETTERS.items():
            codes.append(("channel", letter if key >= value_of("channel_letters_from") else channel, channel))
        rows += [{"period": key, "code_system": system, "code": code, "meaning": meaning} for system, code, meaning in codes]
    return rows


def database_tables(calls_per_month: int | None = None, seed: int | None = None) -> tuple[dict[str, list[Table]], dict[str, int]]:
    """Every table of every database, lookups first (foreign keys), and the delivery counts."""
    events = make_events(calls_per_month, seed)
    by_month: dict[str, list[dict]] = {}
    for event in events:
        by_month.setdefault(event["call_date"].isoformat()[:7], []).append(event)
    stats = {"authoritative_events": len(events), "duplicates": 0, "corrections": 0}
    databases: dict[str, list[Table]] = {}
    for year in sorted({year for year, _ in month_keys()}):
        year_events = [event for event in events if event["call_date"].year == year]
        coverage = [{"month": ym(year, month),
                     "status": "partial" if ym(year, month) == value_of("partial_month") else "complete",
                     "recorded_through": ym(year, month) + f"-{value_of('partial_last_day'):02d}"
                     if ym(year, month) == value_of("partial_month") else None} for month in range(1, 13)]
        tables = [
            Table(QUEUE_TABLE, (("queue_id", "NVARCHAR(3)"), ("queue_name", "NVARCHAR(60)")),
                  [{"queue_id": key, "queue_name": name} for key, name in QUEUES.items()], ("queue_id",)),
            Table(AGENT_TABLE, (("agent_id", "NVARCHAR(4)"), ("team_name", "NVARCHAR(40)")),
                  [{"agent_id": key, "team_name": team} for key, team in AGENT_TEAMS.items()], ("agent_id",)),
        ]
        tables += [_month_table(y, m, by_month.get(ym(y, m), []), stats) for y, m in month_keys() if y == year]
        tables.append(Table(SNAPSHOT_TABLE, EVENT_COLUMNS, [dict(event) for event in year_events], ("call_id",)))
        tables.append(Table(OTHER_TOPIC_TABLE,
                            (("staff_id", "NVARCHAR(10)"), ("pulse_date", "DATE"), ("pulse_score", "BIGINT")),
                            [{"staff_id": f"S{n:03d}", "pulse_date": dt.date(year, month, 1), "pulse_score": (n + month) % 5 + 1}
                             for month in range(1, 13) for n in range(10)], ("staff_id", "pulse_date")))
        tables.append(Table(COVERAGE_TABLE,
                            (("month", "NVARCHAR(7)"), ("status", "NVARCHAR(10)"), ("recorded_through", "NVARCHAR(10)")),
                            coverage, ("month",)))
        tables.append(Table(CODE_MAP_TABLE,
                            (("period", "NVARCHAR(7)"), ("code_system", "NVARCHAR(10)"), ("code", "NVARCHAR(10)"),
                             ("meaning", "NVARCHAR(40)")), _code_rows(year), ("period", "code_system", "code")))
        extra = value_of("wide_column_count") - len(EVENT_COLUMNS)
        features = tuple((f"feature_{n:03d}", "BIGINT") for n in range(1, extra + 1))
        wide = [{**event, **{name: (index + n) % 97 for n, (name, _) in enumerate(features, 1)}}
                for index, event in enumerate(year_events[:value_of("wide_row_count")])]
        tables.append(Table(WIDE_TABLE, EVENT_COLUMNS + features, wide, ("call_id",)))
        databases[f"{value_of('database_prefix')}_{year}"] = tables
    names = list(databases)
    for index in range(value_of("small_table_count")):  # many tiny tables: the catalogue must be complete
        year = int(value_of("first_year")) + index % 2
        month = index // 2 % 12 + 1
        row = {"call_id": f"micro-{index + 1:02d}", "call_date": dt.date(year, month, 1), "wait_seconds": index % 7}
        databases[names[index % 2]].append(Table(f"{SMALL_TABLE_PREFIX}{year}_{month:02d}_{index + 1:02d}",
                                                 (("call_id", "NVARCHAR(40)"), ("call_date", "DATE"),
                                                  ("wait_seconds", "BIGINT")), [row], ("call_id",)))
    return databases, stats


def _sqlite_value(value: object) -> object:
    return value.isoformat() if isinstance(value, dt.date) else value


def _quote(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


def _sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return str(int(value)) if isinstance(value, bool) else repr(value)
    if isinstance(value, dt.date):
        value = value.isoformat()
    return "N'" + str(value).replace("'", "''") + "'"


def _write_sqlite(path: Path, tables: list[Table]) -> None:
    path.unlink(missing_ok=True)
    connection = sqlite3.connect(path)
    try:
        for table in tables:
            names = [name for name, _ in table.columns]
            parts = [f'"{name}" {SQLITE_TYPES[kind.split("(")[0]]}' for name, kind in table.columns]
            parts.append("PRIMARY KEY ({})".format(", ".join(f'"{name}"' for name in table.primary_key)))
            parts += [f'FOREIGN KEY ("{column}") REFERENCES "{target}" ("{there}")' for column, target, there in table.foreign_keys]
            connection.execute(f'CREATE TABLE "{table.name}" ({", ".join(parts)})')
            quoted = ", ".join(f'"{name}"' for name in names)
            connection.executemany(f'INSERT INTO "{table.name}" ({quoted}) VALUES ({",".join("?" for _ in names)})',
                                   ([_sqlite_value(row.get(name)) for name in names] for row in table.rows))
        connection.commit()
    finally:
        connection.close()


def _write_tsql(path: Path, database: str, tables: list[Table], batch_size: int) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as out:
        out.write(f"IF DB_ID(N'{database}') IS NULL CREATE DATABASE {_quote(database)};\nGO\n")
        out.write(f"USE {_quote(database)};\nGO\nSET NOCOUNT ON;\nGO\n")
        out.write(f"IF SCHEMA_ID(N'{SCHEMA}') IS NULL EXEC(N'CREATE SCHEMA {SCHEMA}');\nGO\n")
        for table in tables:
            defs = [f"{_quote(name)} {kind}{' NOT NULL' if name in table.primary_key else ' NULL'}" for name, kind in table.columns]
            defs.append(f"CONSTRAINT {_quote('PK_' + table.name)} PRIMARY KEY ({', '.join(map(_quote, table.primary_key))})")
            defs += [f"CONSTRAINT {_quote('FK_' + table.name + '_' + column)} FOREIGN KEY ({_quote(column)}) "
                     f"REFERENCES {SCHEMA}.{_quote(target)} ({_quote(there)})" for column, target, there in table.foreign_keys]
            out.write(f"CREATE TABLE {SCHEMA}.{_quote(table.name)} ({', '.join(defs)});\nGO\n")
            names = [name for name, _ in table.columns]
            head = f"INSERT INTO {SCHEMA}.{_quote(table.name)} ({', '.join(map(_quote, names))}) VALUES\n"
            for start in range(0, len(table.rows), batch_size):
                values = ",\n".join("(" + ", ".join(_sql_literal(row.get(name)) for name in names) + ")"
                                    for row in table.rows[start:start + batch_size])
                out.write(f"{head}{values};\nGO\n")


def build(output_directory: str | Path | None = None, calls_per_month: int | None = None, seed: int | None = None) -> dict:
    root = Path(str(output_directory if output_directory is not None else value_of("output_directory")))
    root.mkdir(parents=True, exist_ok=True)
    databases, stats = database_tables(calls_per_month, seed)
    outputs = []
    for database, tables in databases.items():
        sqlite_path, sql_path = root / f"{database}.sqlite", root / f"{database}.sql"
        _write_sqlite(sqlite_path, tables)
        _write_tsql(sql_path, database, tables, value_of("insert_batch_size"))
        outputs.append({
            "database": database, "year": int(database.rsplit("_", 1)[1]), "sqlite": str(sqlite_path), "tsql": str(sql_path),
            "tables": [{"name": t.name, "rows": len(t.rows), "columns": [list(c) for c in t.columns],
                        "primary_key": list(t.primary_key), "foreign_keys": [list(f) for f in t.foreign_keys]} for t in tables]})
    month_names = {month_table_name(y, m) for y, m in month_keys()}
    stats["written_rows"] = sum(t["rows"] for o in outputs for t in o["tables"])
    stats["monthly_written_rows"] = sum(t["rows"] for o in outputs for t in o["tables"] if t["name"] in month_names)
    return {"outputs": outputs, "counts": stats}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", default=None)
    parser.add_argument("--calls-per-month", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--large", action="store_true", help="Use the configured large monthly size")
    args = parser.parse_args()
    calls = value_of("large_calls_per_month") if args.large else args.calls_per_month
    print(json.dumps(build(args.output_directory, calls, args.seed)["counts"], indent=2))


if __name__ == "__main__":
    main()
