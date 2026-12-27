"""The one place that turns the query's half-open period into the days a person is told."""
from __future__ import annotations

import datetime as _dt


def included_days(start: str, end: str) -> tuple[str, str]:
    """`end` is the first day that is NOT in the period: the result is the first and the LAST INCLUDED day (ISO dates)."""
    first, after = _dt.date.fromisoformat(start), _dt.date.fromisoformat(end)
    return first.isoformat(), (after - _dt.timedelta(days=1)).isoformat()
