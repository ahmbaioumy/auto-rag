"""Lines of totals among ordinary lines: they are never added up with them.

A line whose text says "total" (the admin's own words, `sources_admin.excel_total_words`) is a line of totals only when
its numbers say so too: in at least one number column it is the sum of the lines it closes (those since the line of
totals before it, or all lines of the same day). Such lines are taken out of the prepared copy, so no figure adds them;
the admin is told how many. A line the numbers do not bear out stays."""
from __future__ import annotations

import sqlite3
from collections.abc import Collection, Sequence
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import private_codes

_NUMBERS = ("int", "decimal", "float64")
_NEAR = Decimal("0.000001")  # technical: a float column adds up to within this


def _rows(db: sqlite3.Connection, columns: Sequence[tuple[str, str, str, int | None]]) -> dict[int, list[Any]]:
    """row ordinal -> the values of these (physical table, short name, storage, decimals) columns, as written."""
    found: dict[int, list[Any]] = {}
    for place, (physical, short, storage, scale) in enumerate(columns):
        for ordinal, value in db.execute(f"SELECT row_ordinal, {short} FROM {physical}"):
            if value is not None and storage == "scaled_integer" and scale:
                value = Decimal(int(value)).scaleb(-int(scale))
            found.setdefault(ordinal, [None] * len(columns))[place] = value
    return found


def _proven(marked: list[int], rows: list[int], values: dict, numbers: Sequence[int], days: Sequence[int]) -> set[int]:
    """The lines of totals among `marked` whose numbers are the sum of the lines they close."""
    day = lambda at: tuple(values[at][p] for p in days)
    by_day: dict[tuple, list[int]] = {}
    for at in rows:
        by_day.setdefault(day(at), []).append(at)
    total, found = set(marked), set()
    for held in by_day.values():
        ordinary = [at for at in held if at not in total]
        since: list[int] = []
        for at in held:
            if at not in total:
                since.append(at)
                continue
            for part in (since, ordinary):
                if len(part) < 2:
                    continue
                for number in numbers:
                    said = values[at][number]
                    if said is None or not Decimal(str(said)):
                        continue
                    added = sum(Decimal(str(values[i][number])) for i in part if values[i][number] is not None)
                    if abs(added - Decimal(str(said))) <= _NEAR:
                        found.add(at)
                        break
                if at in found:
                    break
            since = []
    return found


def remove(ready: Path, packages: Sequence[Any], words: Collection[str]) -> dict[str, int]:
    """Takes the proven lines of totals out of the prepared copy; {table name: how many}."""
    words = {str(w).strip().casefold() for w in words}
    taken: dict[str, int] = {}
    with closing(sqlite3.connect(ready)) as db:
        layout: dict[str, dict[str, tuple[str, str, str, int | None]]] = {}
        for table_id, physical, column_id, short, storage, scale in db.execute(
                "SELECT table_id,physical_table,column_id,physical_column,storage_kind,scale FROM copy_layout"):
            layout.setdefault(table_id, {})[column_id] = (physical, short, storage, scale)
        for package in packages:
            if package.payload_kind != "TABLE" or package.resource_id not in layout:
                continue
            held = layout[package.resource_id]
            keyed = {c for key in package.payload.keys for c in key.columns}
            open_ = [c for c in package.payload.columns if c.resource.id in held and c.privacy == "public"
                     and held[c.resource.id][2] != private_codes.STORAGE]
            texts = [c for c in open_ if c.type.kind == "text"]
            numbers = [c for c in open_ if c.type.kind in _NUMBERS and c.resource.id not in keyed]
            days = [c for c in open_ if c.type.kind in ("date", "datetime")]
            if not texts or not numbers:
                continue
            chosen = [*texts, *numbers, *days]
            values = _rows(db, [held[c.resource.id] for c in chosen])
            marked = sorted(at for at, row in values.items()
                            if any(str(v).strip().casefold() in words for v in row[:len(texts)] if v is not None))
            if not marked:
                continue
            found = _proven(marked, sorted(values), values,
                            range(len(texts), len(texts) + len(numbers)),
                            range(len(texts) + len(numbers), len(chosen)))
            if not found:
                continue
            for physical in {held[c][0] for c in held}:
                db.executemany(f"DELETE FROM {physical} WHERE row_ordinal=?", [(at,) for at in found])
            db.execute("UPDATE copy_tables SET rows=rows-? WHERE table_id=?", (len(found), package.resource_id))
            taken[package.payload.table.name] = len(found)
        db.commit()
    return taken
