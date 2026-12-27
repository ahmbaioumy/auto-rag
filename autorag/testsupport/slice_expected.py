"""Independent expected figures for the slice, calculated apart from the engine.

Nothing here is imported from `autorag.engine` (and nothing from the data generator): the figures come from the SQLite file, with plain
SQL written here and `fractions.Fraction`, straight from SEMANTIC_CONTRACT section 5.1:

* figure of a group  M = sum_i w_i * r_i  with  w_i = D_i / D  and  r_i = N_i / D_i  (service level: N = 100 * answered in time,
  D = offered; NPS: N = 100 * (promoters - detractors), D = surveys);
* symmetric split  rate_i = (w0_i + w1_i)/2 * (r1_i - r0_i)  and  mix_i = (w1_i - w0_i) * (r0_i + r1_i)/2, so that
  sum_i (rate_i + mix_i) = M1 - M0 exactly;
* a member that has no rows in one period counts there as w = 0 and r = 0 (and is flagged).

`write_expected_json` writes a readable JSON file; every number carries its exact fraction and a float.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
from fractions import Fraction
from pathlib import Path
from typing import Any

SITE_NAME = "Dubai Site"
SURVEY_LABEL = "Dubai-Site"
WINDOW_START_HOUR, WINDOW_END_HOUR = 14, 16


def _num(value: Fraction) -> dict[str, Any]:
    return {"exact": f"{value.numerator}/{value.denominator}", "value": float(value)}


def _day_rows(conn: sqlite3.Connection, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    return conn.execute(sql, args).fetchall()


def _sl_by_queue(conn: sqlite3.Connection, site_name: str, day: dt.date) -> dict[str, tuple[int, int]]:
    """queue -> (answered in service-level time, offered) on one day at one site."""
    rows = _day_rows(
        conn,
        "SELECT q.queue, SUM(q.answered_in_sl), SUM(q.offered) FROM queue_intervals q JOIN sites s ON s.site_id = q.site_id "
        "WHERE s.site_name = ? AND substr(q.interval_start, 1, 10) = ? GROUP BY q.queue",
        site_name, day.isoformat(),
    )
    return {queue: (int(a), int(o)) for queue, a, o in rows}


def _nps_by_queue(conn: sqlite3.Connection, label: str, day: dt.date) -> dict[str, tuple[int, int, int]]:
    """queue -> (promoters, detractors, surveys) on one day at one site label."""
    rows = _day_rows(
        conn,
        "SELECT queue, SUM(CASE WHEN score >= 9 THEN 1 ELSE 0 END), SUM(CASE WHEN score <= 6 THEN 1 ELSE 0 END), COUNT(*) "
        "FROM surveys WHERE site_label = ? AND survey_date = ? GROUP BY queue",
        label, day.isoformat(),
    )
    return {queue: (int(p), int(d), int(n)) for queue, p, d, n in rows}


def split_ratio(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> dict[str, Any]:
    """`before` and `after` map member -> (numerator N, denominator D) already scaled (e.g. N = 100 * answered in time)."""
    total0 = sum(d for _n, d in before.values())
    total1 = sum(d for _n, d in after.values())
    figure0 = Fraction(sum(n for n, _d in before.values()), total0) if total0 else Fraction(0)
    figure1 = Fraction(sum(n for n, _d in after.values()), total1) if total1 else Fraction(0)
    parts: dict[str, Any] = {}
    sum_rate = sum_mix = Fraction(0)
    for member in sorted(set(before) | set(after)):
        n0, d0 = before.get(member, (0, 0))
        n1, d1 = after.get(member, (0, 0))
        w0 = Fraction(d0, total0) if total0 else Fraction(0)
        w1 = Fraction(d1, total1) if total1 else Fraction(0)
        r0 = Fraction(n0, d0) if d0 else Fraction(0)
        r1 = Fraction(n1, d1) if d1 else Fraction(0)
        rate = (w0 + w1) / 2 * (r1 - r0)
        mix = (w1 - w0) * (r0 + r1) / 2
        sum_rate += rate
        sum_mix += mix
        parts[member] = {
            "rate": rate, "mix": mix, "total": rate + mix,
            "rows_before": d0, "rows_after": d1, "only_in_one_period": (d0 == 0) != (d1 == 0),
        }
    change = figure1 - figure0
    if sum_rate + sum_mix != change:  # an arithmetic identity; a failure here is a bug of this file
        raise AssertionError("parts do not add up to the change")
    ranked = sorted(parts, key=lambda m: (-abs(parts[m]["total"]), m))
    return {
        "before": figure0, "after": figure1, "change": change, "rows_before": total0, "rows_after": total1,
        "sum_rate": sum_rate, "sum_mix": sum_mix, "ranked_members": ranked, "parts": parts,
    }


def _jsonable_split(split: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: (_num(v) if isinstance(v, Fraction) else v) for k, v in split.items() if k != "parts"}
    out["parts"] = {
        member: {k: (_num(v) if isinstance(v, Fraction) else v) for k, v in part.items()} for member, part in split["parts"].items()
    }
    return out


def compute_expected(db_path: Path | str, today: dt.date, site_name: str = SITE_NAME, survey_label: str = SURVEY_LABEL) -> dict[str, Any]:
    """Expected figures and splits (exact) for yesterday against the same weekday last week, at one site."""
    yesterday = today - dt.timedelta(days=1)
    baseline = yesterday - dt.timedelta(days=7)
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        sl0, sl1 = _sl_by_queue(conn, site_name, baseline), _sl_by_queue(conn, site_name, yesterday)
        nps0, nps1 = _nps_by_queue(conn, survey_label, baseline), _nps_by_queue(conn, survey_label, yesterday)
        window: dict[str, Any] = {}
        for label, day in (("baseline", baseline), ("yesterday", yesterday)):
            row = conn.execute(
                "SELECT SUM(q.offered), SUM(q.answered_in_sl) FROM queue_intervals q JOIN sites s ON s.site_id = q.site_id "
                "WHERE s.site_name = ? AND q.queue = 'Billing' AND substr(q.interval_start, 1, 10) = ? "
                "AND CAST(substr(q.interval_start, 12, 2) AS INTEGER) >= ? AND CAST(substr(q.interval_start, 12, 2) AS INTEGER) < ?",
                (site_name, day.isoformat(), WINDOW_START_HOUR, WINDOW_END_HOUR),
            ).fetchone()
            offered, in_time = int(row[0]), int(row[1])
            window[label] = {"offered": offered, "answered_in_sl": in_time, "service_level": _num(Fraction(100 * in_time, offered))}
    service = split_ratio({q: (100 * a, o) for q, (a, o) in sl0.items()}, {q: (100 * a, o) for q, (a, o) in sl1.items()})
    nps = split_ratio(
        {q: (100 * (p - d), n) for q, (p, d, n) in nps0.items()}, {q: (100 * (p - d), n) for q, (p, d, n) in nps1.items()},
    )
    return {
        "site": site_name,
        "survey_label": survey_label,
        "day": yesterday.isoformat(),
        "baseline_day": baseline.isoformat(),
        "service_level": service,
        "nps": nps,
        "billing_window_14_to_16": window,
    }


def write_expected_json(db_path: Path | str, today: dt.date, out_path: Path | str) -> dict[str, Any]:
    """Compute and write the readable JSON (fractions as exact strings plus floats); returns the exact (Fraction) result."""
    result = compute_expected(db_path, today)
    readable = dict(result)
    readable["service_level"] = _jsonable_split(result["service_level"])
    readable["nps"] = _jsonable_split(result["nps"])
    Path(out_path).write_text(json.dumps(readable, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return result
