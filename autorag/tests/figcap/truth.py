from __future__ import annotations

import calendar
import json
import math
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from autorag.tests.figcap.data import build_database

CASE_FILE = Path(__file__).with_name("cases.json")


def _rows(db: Path, table: str) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(f'SELECT * FROM "{table}"')]


def _calendar_relative(today: str, unit: str, offset: int, count: int) -> tuple[str, str]:
    current = date.fromisoformat(today)
    if unit == "month":
        absolute_month = current.year * 12 + current.month - 1 + offset
        year, month0 = divmod(absolute_month, 12)
        start = date(year, month0 + 1, 1)
        end_month = absolute_month + count
        end_year, end_month0 = divmod(end_month, 12)
        end = date(end_year, end_month0 + 1, 1)
    elif unit == "year":
        start = date(current.year + offset, 1, 1)
        end = date(current.year + offset + count, 1, 1)
    else:
        from datetime import timedelta
        start = current + timedelta(days=offset)
        end = start + timedelta(days=count)
    return start.isoformat(), end.isoformat()


def _picked(rows: list[dict[str, Any]], choice: dict[str, Any], today: str) -> list[dict[str, Any]]:
    result = list(rows)
    for part in choice.get("parts", []):
        if part["t"] == "period":
            start, end = part["from"], part["until"]
            result = [row for row in result if start <= str(row.get("delivered_on", row.get("planned_on", row.get("read_on")))) < end]
        elif part["t"] == "relative":
            start, end = _calendar_relative(today, part["unit"], part["offset"], part["count"])
            result = [row for row in result if start <= str(row.get("delivered_on", row.get("planned_on", row.get("read_on")))) < end]
        elif part["t"] == "filter":
            dim, op, vals = part["dimension"], part["op"], part["values"]
            if op == "in":
                result = [row for row in result if row.get(dim) in vals]
            elif op == "not_in":
                result = [row for row in result if row.get(dim) not in vals]
            else:
                bound = vals[0]
                predicates = {"<": lambda x: x < bound, "<=": lambda x: x <= bound,
                              ">": lambda x: x > bound, ">=": lambda x: x >= bound}
                result = [row for row in result if predicates[op](row.get(dim))]
    return result


def _measure(rows: list[dict[str, Any]], figure: str) -> float:
    if figure == "delivery_count":
        return float(len(rows))
    if figure == "weight_total":
        return sum(float(row["weight_kg"]) for row in rows)
    if figure == "late_rate":
        return 100 * sum(int(row["late"]) for row in rows) / len(rows)
    if figure == "plan_total":
        return sum(float(row["planned_kg"]) for row in rows if row["depot"] != "TOTAL")
    if figure == "daily_reading_total":
        return sum(float(row["measured_kg"]) for row in rows if row["measured_kg"] is not None)
    raise AssertionError(f"unknown invented figure {figure}")


def _value(choice: dict[str, Any], delivery_rows: list[dict[str, Any]], plan_rows: list[dict[str, Any]],
           reading_rows: list[dict[str, Any]], today: str) -> Any:
    figure = choice["figure"]
    if figure == "plan_total":
        base = plan_rows
    elif figure == "daily_reading_total":
        base = reading_rows
    else:
        base = delivery_rows
    selected = _picked(base, choice, today)
    split = next((p for p in choice.get("parts", []) if p["t"] == "split"), None)
    if split:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in selected:
            keys = []
            for dim in split["dimensions"]:
                value = row.get(dim)
                if dim == "day":
                    value = row.get("delivered_on", row.get("planned_on", row.get("read_on")))
                elif dim == "month":
                    value = str(row.get("delivered_on", row.get("planned_on", row.get("read_on"))))[:7]
                keys.append(str(value))
            grouped.setdefault("|".join(keys), []).append(row)
        values = {key: _measure(group, figure) for key, group in grouped.items()}
        rank = next((p for p in choice.get("parts", []) if p["t"] == "rank"), None)
        if rank and values:
            ordered = sorted(values.values(), reverse=rank["direction"] == "desc")
            cutoff = ordered[min(rank["n"], len(ordered)) - 1]
            if rank["direction"] == "desc":
                values = {key: val for key, val in values.items() if val >= cutoff}
            else:
                values = {key: val for key, val in values.items() if val <= cutoff}
        return values
    primary = _measure(selected, figure)
    comparison = next((p for p in choice.get("parts", []) if p["t"] == "compare"), None)
    if comparison:
        leg = comparison["other"]
        if leg["figure"] == "plan_total":
            other_base = plan_rows
        elif leg["figure"] == "daily_reading_total":
            other_base = reading_rows
        else:
            other_base = delivery_rows
        other = _measure(_picked(other_base, leg, today), leg["figure"])
        if comparison["op"] == "difference":
            return primary - other
        if comparison["op"] == "percent_change":
            return 100 * (primary - other) / other
        return 100 * primary / other
    return primary


def calculate_cases(db: Path, cases: list[dict[str, Any]]) -> dict[str, Any]:
    deliveries, plans, readings = _rows(db, "deliveries"), _rows(db, "daily_plan"), _rows(db, "daily_readings")
    result = {}
    for case in cases:
        if case["kind"] == "refusal":
            continue
        today = case.get("today", "2024-04-15")
        result[case["id"]] = _value(case["choice"], deliveries, plans, readings, today)
    return result


def _assert_value(actual: Any, expected: Any, case_id: str) -> None:
    """Compare scalar or split results without relying on result row order."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict), case_id
        assert actual.keys() == expected.keys(), case_id
        for key in expected:
            _assert_value(actual[key], expected[key], f"{case_id}:{key}")
        return
    assert math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-9), case_id


def validate_case_truth() -> None:
    cases = json.loads(CASE_FILE.read_text(encoding="utf-8-sig"))
    db = CASE_FILE.with_name("truth-fixture.sqlite")
    try:
        build_database(db)
        actual = calculate_cases(db, cases)
        for case in cases:
            if case["kind"] != "refusal":
                _assert_value(actual[case["id"]], case["expected"]["value"], case["id"])
    finally:
        db.unlink(missing_ok=True)


if __name__ == "__main__":
    validate_case_truth()



