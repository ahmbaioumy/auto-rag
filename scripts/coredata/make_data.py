"""Build deterministic, invented contact-centre call data for core-layer development."""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import random
import sqlite3
from pathlib import Path
from typing import Iterable


SETTINGS = {
    "seed": {"name": "Invented event seed", "default": 731942, "recommended": 731942, "range": "Non-negative integer", "topic": "coredata_reproducibility"},
    "calls_per_month": {"name": "Calls per month", "default": 2000, "recommended": 2000, "range": "Positive integer through 200000", "topic": "coredata_size"},
    "large_calls_per_month": {"name": "Large calls per month", "default": 200000, "recommended": 200000, "range": "Positive integer through 200000", "topic": "coredata_size"},
    "first_year": {"name": "First data year", "default": 2024, "recommended": 2024, "range": "Four digit year supported by datetime", "topic": "coredata_period"},
    "month_count": {"name": "Monthly table count", "default": 24, "recommended": 24, "range": "Positive integer divisible by twelve", "topic": "coredata_period"},
    "wide_column_count": {"name": "Wide table columns", "default": 120, "recommended": 120, "range": "Integer at least six", "topic": "coredata_shape"},
    "small_table_count": {"name": "Small monthly table count", "default": 60, "recommended": 60, "range": "Positive integer", "topic": "coredata_shape"},
    "insert_batch_size": {"name": "SQL Server insert batch size", "default": 1000, "recommended": 1000, "range": "Integer from one through one thousand", "topic": "coredata_export"},
    "new_column_month": {"name": "Post-call work first month", "default": 4, "recommended": 4, "range": "Month number from one through twelve", "topic": "coredata_schema_change"},
    "changed_code_month": {"name": "Priority code meaning change month", "default": 7, "recommended": 7, "range": "Month number from one through twelve", "topic": "coredata_codes"},
    "missing_wait_month": {"name": "Month with absent wait field", "default": 7, "recommended": 7, "range": "Month number from one through twelve", "topic": "coredata_coverage"},
    "missing_survey_month": {"name": "Month with absent survey field", "default": 8, "recommended": 8, "range": "Month number from one through twelve", "topic": "coredata_coverage"},
    "minute_wait_month": {"name": "Month with minute wait unit", "default": 10, "recommended": 10, "range": "Month number from one through twelve", "topic": "coredata_units"},
    "partial_coverage_year_offset": {"name": "Partial source year offset", "default": 1, "recommended": 1, "range": "Year offset from first generated year", "topic": "coredata_coverage"},
    "partial_coverage_month": {"name": "Month with incomplete source coverage", "default": 9, "recommended": 9, "range": "Month number from one through twelve", "topic": "coredata_coverage"},
    "database_prefix": {"name": "Database name prefix", "default": "call_lab", "recommended": "call_lab", "range": "SQL identifier prefix", "topic": "coredata_identity"},
    "output_directory": {"name": "Output directory", "default": "coredata-output", "recommended": "coredata-output", "range": "Writable directory path", "topic": "coredata_export"},
}

MONTHS = tuple(range(1, 13))
WAIT_NAMES = ("wait_seconds", "queue_delay_seconds", "hold_before_answer_s")
WAIT_MINUTE_NAME = "wait_minutes"
MONTHS_WITHOUT_WAIT = frozenset((int(SETTINGS["missing_wait_month"]["default"]),))
NEW_COLUMN_MONTH = int(SETTINGS["new_column_month"]["default"])
CODE_CHANGE_MONTH = int(SETTINGS["changed_code_month"]["default"])
CODE_MEANINGS = {"N": "normal", "P": "priority"}
CODE_MEANINGS_AFTER_CHANGE = {"N": "normal", "O": "overflow"}
PRIVATE_COLUMN = "invented_caller_number"
SMALL_TABLE_PREFIX = "calls_micro_"
WIDE_TABLE = "calls_wide"
SNAPSHOT_TABLE = "calls_cumulative_snapshot"
OTHER_TOPIC_TABLE = "staff_pulse_monthly"
QUEUE_TABLE = "queue_events"
AGENT_TABLE = "agent_roster"
COVERAGE_TABLE = "source_month_coverage"
CODE_MAP_TABLE = "code_definitions"


def setting(name: str, override: object | None = None) -> object:
    spec = SETTINGS[name]
    value = spec["default"] if override is None else override
    if name in {"calls_per_month", "large_calls_per_month", "month_count", "wide_column_count", "small_table_count", "insert_batch_size"}:
        if not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    if name == "calls_per_month" and value > SETTINGS["large_calls_per_month"]["default"]:
        raise ValueError("calls_per_month is above its supported range")
    return value


def month_keys(start_year: int, count: int) -> list[tuple[int, int]]:
    return [(start_year + (offset // len(MONTHS)), (offset % len(MONTHS)) + 1) for offset in range(count)]


def _value_for(rng: random.Random, seq: int, year: int, month: int) -> dict[str, object]:
    day = (seq % calendar.monthrange(year, month)[1]) + 1
    channel = rng.choice(("voice", "chat", "callback"))
    code = "P" if rng.randrange(5) == 0 else "N"
    return {
        "call_id": f"C{year}{month:02d}{seq:06d}",
        "caller_id": f"caller-{rng.randrange(431):04d}",
        "call_date": dt.date(year, month, day),
        "wait_seconds": 15 + rng.randrange(286),
        "talk_seconds": 40 + rng.randrange(1200),
        "resolved": 1 if rng.randrange(7) else 0,
        "channel": channel,
        "priority_code": code,
        "queue_id": f"Q{rng.randrange(6):02d}",
        "agent_id": f"A{rng.randrange(18):03d}",
        "invented_caller_number": f"invented-line-{rng.randrange(100):02d}-{rng.randrange(10000):04d}",
        "survey_score": None if rng.randrange(4) else 1 + rng.randrange(5),
        "hold_seconds": rng.randrange(90),
    }


def make_events(calls_per_month: int | None = None, seed: int | None = None) -> list[dict[str, object]]:
    """Return authoritative call events before delivery duplicates/corrections."""
    count = int(setting("calls_per_month", calls_per_month))
    rng = random.Random(int(setting("seed", seed)))
    events: list[dict[str, object]] = []
    for year, month in month_keys(int(SETTINGS["first_year"]["default"]), int(SETTINGS["month_count"]["default"])):
        # Month populations deliberately differ, exposing averages-of-averages errors.
        for seq in range(count + month % 3):
            row = _value_for(rng, seq, year, month)
            row["priority_code"] = row["priority_code"]
            events.append(row)
    # These two distinct calls intentionally have equal analytical values.
    if count >= 2:
        a, b = events[0], events[1]
        for field in a:
            if field != "call_id":
                b[field] = a[field]
        b["call_id"] = str(a["call_id"]) + "-different"
    return events


def _month_records(events: list[dict[str, object]], year: int, month: int) -> tuple[list[dict[str, object]], int, int]:
    rows = [dict(row) for row in events if row["call_date"].year == year and row["call_date"].month == month]
    duplicate_count = correction_count = 0
    if month == 2 and rows:
        rows.append(dict(rows[0]))
        duplicate_count += 1
    if month == 5 and rows:
        corrected = dict(rows[-1])
        corrected["wait_seconds"] = int(corrected["wait_seconds"]) + 60
        corrected["delivery_version"] = "corrected"
        rows.append(corrected)
        correction_count += 1
    return rows, duplicate_count, correction_count


def _table_name(year: int, month: int) -> str:
    return f"calls_{year}_{month:02d}"


def _typed_row(row: dict[str, object], month: int, position: int) -> dict[str, object]:
    result = dict(row)
    if month % 2:
        result["call_date"] = result["call_date"].isoformat()
    if month % 3 == 0:
        result["talk_seconds"] = str(result["talk_seconds"])
    if month % 4 == 0:
        result["channel"] = {"voice": "V", "chat": "C", "callback": "B"}[str(result["channel"])]
    if month == 1:
        result["wait_seconds"] = result.pop("wait_seconds")
    elif month in MONTHS_WITHOUT_WAIT:
        result.pop("wait_seconds", None)
    elif month == int(SETTINGS["minute_wait_month"]["default"]):
        result[WAIT_MINUTE_NAME] = round(int(result.pop("wait_seconds")) / 60, 3)
    else:
        old = result.pop("wait_seconds")
        result[WAIT_NAMES[(month - 1) % len(WAIT_NAMES)]] = old
    result["priority_code"] = result["priority_code"]
    if month >= NEW_COLUMN_MONTH:
        result["post_call_work_seconds"] = (position * 13 + month) % 180
    if month >= CODE_CHANGE_MONTH:
        result["priority_code"] = "O" if result["priority_code"] == "P" else result["priority_code"]
    if month == int(SETTINGS["missing_survey_month"]["default"]):
        result.pop("survey_score", None)
    if month % 2 == 0:
        result[PRIVATE_COLUMN] = result.pop(PRIVATE_COLUMN)
    return result


def _sqlite_value(value: object) -> object:
    return value.isoformat() if isinstance(value, dt.date) else value


def _sql_type(values: Iterable[object]) -> str:
    observed = [value for value in values if value is not None]
    if not observed:
        return "NVARCHAR(255)"
    if all(isinstance(value, int) for value in observed):
        return "BIGINT"
    if all(isinstance(value, (int, float)) for value in observed):
        return "DECIMAL(18,3)"
    if all(isinstance(value, dt.date) for value in observed):
        return "DATE"
    return "NVARCHAR(255)"


def _quote_identifier(name: str) -> str:
    return "[" + name.replace("]", "]]" ) + "]"


def _sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dt.date):
        value = value.isoformat()
    return "N'" + str(value).replace("'", "''") + "'"


def _write_sqlite(path: Path, tables: list[tuple[str, list[dict[str, object]], bool]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        for table, rows, has_key in tables:
            columns: list[str] = []
            for row in rows:
                for key in row:
                    if key not in columns:
                        columns.append(key)
            if not columns:
                continue
            sqlite_types = {"BIGINT": "INTEGER", "DECIMAL(18,3)": "REAL", "DATE": "DATE", "NVARCHAR(255)": "TEXT"}
            declarations = [f'"{column}" {sqlite_types[_sql_type(row.get(column) for row in rows)]}' for column in columns]
            key_column = "delivery_id" if "delivery_id" in columns else "call_id"
            if has_key and key_column in columns:
                declarations[columns.index(key_column)] += " PRIMARY KEY"
            connection.execute(f'CREATE TABLE "{table}" ({", ".join(declarations)})')
            marks = ",".join("?" for _ in columns)
            connection.executemany(
                f'INSERT INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in columns)}) VALUES ({marks})',
                [tuple(_sqlite_value(row.get(column)) for column in columns) for row in rows],
            )


def _write_tsql(path: Path, database_name: str, tables: list[tuple[str, list[dict[str, object]], bool]], batch_size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as out:
        out.write(f"IF DB_ID(N'{database_name}') IS NULL EXEC(N'CREATE DATABASE {_quote_identifier(database_name)}');\n")
        out.write(f"USE {_quote_identifier(database_name)};\nSET NOCOUNT ON;\n")
        out.write("IF SCHEMA_ID(N'calls') IS NULL EXEC(N'CREATE SCHEMA calls');\n")
        for table, rows, has_key in tables:
            columns: list[str] = []
            for row in rows:
                for key in row:
                    if key not in columns:
                        columns.append(key)
            if not columns:
                continue
            types = {column: _sql_type(row.get(column) for row in rows) for column in columns}
            defs = [f"{_quote_identifier(c)} {types[c]}" + (" NOT NULL" if c == "call_id" else " NULL") for c in columns]
            key_column = "delivery_id" if "delivery_id" in columns else "call_id"
            if has_key and key_column in columns:
                defs.append(f"CONSTRAINT {_quote_identifier('PK_' + table)} PRIMARY KEY ({_quote_identifier(key_column)})")
            out.write(f"CREATE TABLE calls.{_quote_identifier(table)} ({', '.join(defs)});\n")
            for start in range(0, len(rows), batch_size):
                block = rows[start:start + batch_size]
                names = ", ".join(_quote_identifier(c) for c in columns)
                values = ",\n".join("(" + ", ".join(_sql_literal(row.get(c)) for c in columns) + ")" for row in block)
                out.write(f"INSERT INTO calls.{_quote_identifier(table)} ({names}) VALUES\n{values};\n")


def build(output_directory: str | Path | None = None, calls_per_month: int | None = None, seed: int | None = None) -> dict[str, object]:
    root = Path(str(setting("output_directory", output_directory)))
    events = make_events(calls_per_month, seed)
    per_year: dict[int, list[tuple[str, list[dict[str, object]], bool]]] = {}
    stats: dict[str, int] = {"authoritative_events": len(events), "duplicates": 0, "corrections": 0}
    for year, month in month_keys(int(SETTINGS["first_year"]["default"]), int(SETTINGS["month_count"]["default"])):
        delivered, duplicates, corrections = _month_records(events, year, month)
        stats["duplicates"] += duplicates
        stats["corrections"] += corrections
        mapped = [_typed_row(row, month, index) | {"delivery_id": f"D{year}{month:02d}{index:06d}"} for index, row in enumerate(delivered)]
        if month == 1 and mapped:
            mapped = [dict(reversed(list(row.items()))) for row in mapped]
        per_year.setdefault(year, []).append((_table_name(year, month), mapped, True))
        if month == 12:
            snapshot = [dict(row) for row in events if row["call_date"].year == year]
            per_year[year].append((SNAPSHOT_TABLE, snapshot, True))
            per_year[year].append((OTHER_TOPIC_TABLE, [{"staff_id": "S001", "pulse_score": year % 5}], True))
            per_year[year].append((QUEUE_TABLE, [{"queue_id": f"Q{i:02d}", "queue_name": f"Queue's {i:02d}"} for i in range(6)], True))
            per_year[year].append((AGENT_TABLE, [{"agent_id": f"A{i:03d}", "queue_id": f"Q{i % 6:02d}"} for i in range(18)], True))
            coverage = [
                {"month": f"{year}-{covered_month:02d}", "status": "partial" if year == int(SETTINGS["first_year"]["default"]) + int(SETTINGS["partial_coverage_year_offset"]["default"]) and covered_month == int(SETTINGS["partial_coverage_month"]["default"]) else "complete"}
                for covered_month in MONTHS
            ]
            per_year[year].append((COVERAGE_TABLE, coverage, True))
            code_maps = []
            for covered_month in MONTHS:
                changed = covered_month >= CODE_CHANGE_MONTH
                code_maps.extend([
                    {"period": f"{year}-{covered_month:02d}", "code_system": "priority", "code": "O" if changed else "P", "meaning": CODE_MEANINGS_AFTER_CHANGE["O"] if changed else CODE_MEANINGS["P"]},
                    {"period": f"{year}-{covered_month:02d}", "code_system": "channel", "code": "V/C/B" if covered_month % 4 == 0 else "voice/chat/callback", "meaning": "voice/chat/callback in that order"},
                ])
            per_year[year].append((CODE_MAP_TABLE, code_maps, False))
            wide_rows = []
            for index, event in enumerate(snapshot):
                wide = dict(event)
                for extra in range(1, int(SETTINGS["wide_column_count"]["default"]) - len(wide) + 1):
                    wide[f"feature_{extra:03d}"] = (index + extra) % 97
                wide_rows.append(wide)
            per_year[year].append((WIDE_TABLE, wide_rows, True))
    # A separate collection makes table-count discovery noisy while each row stays tiny.
    for index in range(int(SETTINGS["small_table_count"]["default"])):
        year = int(SETTINGS["first_year"]["default"]) + index % 2
        month = (index // 2) % len(MONTHS) + 1
        table = f"{SMALL_TABLE_PREFIX}{year}_{month:02d}_{index + 1:02d}"
        row = {"call_id": f"micro-{index + 1:02d}", "call_date": dt.date(year, month, 1), "wait_seconds": index % 7}
        per_year.setdefault(year, []).append((table, [row], True))
    prefix = str(SETTINGS["database_prefix"]["default"])
    outputs = []
    for year, tables in sorted(per_year.items()):
        sqlite_path = root / f"{prefix}_{year}.sqlite"
        sql_path = root / f"{prefix}_{year}.sql"
        _write_sqlite(sqlite_path, tables)
        _write_tsql(sql_path, f"{prefix}_{year}", tables, int(SETTINGS["insert_batch_size"]["default"]))
        outputs.append({"year": year, "sqlite": str(sqlite_path), "tsql": str(sql_path), "table_count": len(tables)})
    stats["written_rows"] = sum(len(rows) for tables in per_year.values() for _, rows, _ in tables)
    stats["monthly_written_rows"] = sum(len(rows) for tables in per_year.values() for name, rows, _ in tables if name.startswith("calls_20") and name not in {SNAPSHOT_TABLE, WIDE_TABLE})
    return {"outputs": outputs, "counts": stats, "settings": SETTINGS}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", default=None)
    parser.add_argument("--calls-per-month", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--large", action="store_true", help="Use the configured large monthly size")
    args = parser.parse_args()
    calls = SETTINGS["large_calls_per_month"]["default"] if args.large else args.calls_per_month
    print(json.dumps(build(args.output_directory, calls, args.seed), indent=2, default=str))


if __name__ == "__main__":
    main()
