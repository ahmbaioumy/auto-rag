"""The unit the admin confirmed in the description list, written beside a figure. Never a guessed unit: without a confirmed
one the answer stays as it is. Only what is SHOWN changes; the figure, its rounding and the answer text stay."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine import language

_FIGURE = r"-?\d[\d,]*(?:\.\d+)?"
_LINE = re.compile(rf"(.*: )?({_FIGURE})")  # a percentage, a date or a text is no line of a figure
_SECOND, _MINUTE, _HOUR = timedelta(seconds=1), timedelta(minutes=1), timedelta(hours=1)


def confirmed(group: Any, mappings: Any, listed: Mapping[str, str]) -> dict[str, str]:
    """column name -> unit of one published table. `listed`: source column id -> the unit the admin confirmed for it. The
    unit of a column is the one its unconverted source columns were given; two different ones, or a converted source column
    given the same one, leave the column without a unit."""
    found = {}
    for column in group.columns:
        mine = [(m.scale, listed[m.source_column_id].strip()) for m in mappings
                if m.canonical_column_id == column.id and listed.get(m.source_column_id, "").strip()]
        kept = {unit.casefold(): unit for scale, unit in mine if Decimal(str(scale)) == 1}
        if len(kept) == 1 and not any(Decimal(str(scale)) != 1 and unit.casefold() in kept for scale, unit in mine):
            found[str(column.name)] = next(iter(kept.values()))
    return found


def of_plan(catalogue: Any, prepared: Any) -> str:
    """The unit of the figures of one calculation: that of its column; a count of rows or things has none."""
    plan, counts = prepared.plan, (gm.ROWS, gm.DIFFERENT)
    if plan.things or prepared.edge or prepared.operation in counts or plan.second in counts:
        return ""
    entry = next((e for e in catalogue.entries if e.id == plan.column), None)
    if entry is None or entry.kind != gm.COLUMN:
        return ""
    return getattr(catalogue.topic, "units", {}).get((entry.table, entry.column), "")


def same(units: Any) -> str:
    """The one unit all of these figures have, else none."""
    found = set(units)
    return found.pop() if len(found) == 1 else ""


def _clock(figure: str) -> str:
    seconds = Decimal(figure.replace(",", ""))
    whole = int(abs(seconds).to_integral_value(rounding=ROUND_HALF_UP))
    if abs(seconds) < _MINUTE // _SECOND:
        return ""
    hours, rest = divmod(timedelta(seconds=whole), _HOUR)
    minutes, left = divmod(rest, _MINUTE)
    return f" ({'-' if seconds < 0 else ''}{hours}:{minutes:02}:{left // _SECOND:02})"


def beside(figure: str, unit: str) -> str:
    """"3725 seconds (1:02:05)". `figure` is written as it is."""
    if not unit:
        return figure
    spoken = language.load().time_units.get("seconds", ())
    return f"{figure} {unit}{_clock(figure) if unit.casefold() in spoken else ''}"


def lines(text: str, unit: str) -> str:
    """The text of an answer with the unit beside every figure that ends a line."""
    if not unit:
        return text
    found = ((line, _LINE.fullmatch(line)) for line in text.split("\n"))
    return "\n".join(f"{m[1] or ''}{beside(m[2], unit)}" if m else line for line, m in found)
