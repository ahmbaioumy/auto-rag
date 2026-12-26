"""L2f item 1: a column that holds the total so far of each member (every row already contains the rows before it) is never
added up. Measured at Build on a bounded number of rows; only the answer is kept, never a value."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine import discovery

YES, MAYBE = "yes", "maybe"  # MAYBE: every member only grows, but too few members to say so: the admin is asked
_SECTION = "generated_measures"


def mark(tables: Sequence[Any], links: Sequence[tuple[Any, Any]], service: ConfigService,
         read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]]) -> None:
    """Writes `ColumnInfo.total_so_far`. A member is a link or key column, or a text that repeats; the order is the table's
    date column, else its key. Cost: one read of at most `running_total_rows` rows per table that has a candidate."""
    settings = gm.Settings.read(service)
    top, members_min, steps = (int(service.engine_setting(_SECTION, f"running_total_{k}")) for k in ("rows", "members", "steps"))
    sides = {side for link in links for side in link}
    for t in tables:
        place = (t.schema_name, t.name)
        rows = (t.row_count if t.row_count is not None else t.rows_seen) or 0
        linked = {c.name for c in t.columns if (*place, c.name) in sides} | set(t.primary_key if len(t.primary_key) > 1 else ())
        dates = [c.name for c in t.columns if c.date_form or gm.base_type(c.type_name) in settings.time_types]
        members = [c.name for c in t.columns if c.name not in dates and not c.person and c.distinct_count
                   and rows >= c.distinct_count * steps
                   and (c.name in linked or (not gm._is_number(c) and not c.type_inferred))]  # noqa: SLF001
        numbers = [c.name for c in t.columns if gm._is_number(c) and c.name not in linked and c.name not in t.primary_key  # noqa: SLF001
                   and c.name not in dates and not c.person and (c.distinct_count or 0) >= steps
                   and not gm.is_coded(c.name, settings)]
        if not members or not numbers:
            continue
        wanted = list(dict.fromkeys((*members, *numbers, *dates[:1], *t.primary_key)))
        try:
            found = [dict(r) for r in read(t, wanted, top)]
        except (EgressBlockedError, discovery._BudgetExhausted):  # noqa: SLF001
            raise
        except Exception:  # noqa: BLE001 - not measured: nobody can say, so the admin is asked
            for c in t.columns:
                if c.name in numbers:
                    c.total_so_far = MAYBE
            continue
        order = dates[:1] or list(t.primary_key)
        try:
            found.sort(key=lambda r: tuple((r[n] is None, r[n]) for n in order))
        except TypeError:  # mixed kinds of values in the order column
            found.sort(key=lambda r: tuple(str(r[n]) for n in order))
        for c in t.columns:
            if c.name in numbers:
                c.total_so_far = _grows(found, c.name, members, members_min, steps)


def _grows(rows: Sequence[Mapping[str, Any]], column: str, members: Sequence[str], members_min: int, steps: int) -> str:
    """YES when, for one member column, every member with enough rows only ever grows, and there are enough such members."""
    answer = ""
    for member in members:
        series: dict[Any, list[float]] = {}
        for row in rows:
            value = gm._as_number(row.get(column))  # noqa: SLF001
            if value is not None and row.get(member) is not None:
                series.setdefault(row[member], []).append(value)
        long = [v for v in series.values() if len(v) >= steps]
        if long and all(v[-1] > v[0] and all(a <= b for a, b in zip(v, v[1:])) for v in long):
            if len(long) >= members_min:
                return YES
            answer = MAYBE
    return answer
