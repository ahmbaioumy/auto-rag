"""The admin's answer to the question of a scanned page, applied to the copy before the one table is made.

A confirmed or corrected value is written into its cell. A cell nobody confirmed stays without a value, and the column is
closed for the months it belongs to, with that reason: a number is never added up over such a gap."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine.copy_writer import CopyColumn, CopyWriteError, _converter
from autorag.engine.execution_map import ALL, ApprovedMap, Block, Readiness, text
from autorag.engine.source_rows import DATE_ORDERS, NUMBER_FORMATS, parse_moment, parse_number


def typed(written: str, kind: str, scale: int | None) -> Any:
    """What the admin confirmed, in the column's type; None when it is no such value."""
    written = written.strip()
    if not written:
        return None
    if kind in ("int", "scaled_integer", "decimal_text", "float64"):
        number = parse_number(written, NUMBER_FORMATS[0])
        if number is None or kind == "int" and number != number.to_integral_value():
            return None
        return int(number) if kind == "int" else float(number) if kind == "float64" else number
    if kind == "date":
        found = {m for m in (parse_moment(written, order) for order in DATE_ORDERS) if m}
        only = found.pop() if len(found) == 1 else None  # a day that could be read two ways is not taken
        return only[0] if only and only[1] is None else None
    return written


def cell_key(n: int) -> str:
    return "cell:{}".format(n)


def values_of(question: Any, answer: Mapping[str, Any] | None) -> list[tuple[str, str, int, str | None]]:
    """(table, column, row, confirmed text or None) for every cell the question holds."""
    other = next(c for c in question.choices if c.id == "other")
    cells = [v.value for v in other.effect.values]
    choice = (answer or {}).get("choice_id")
    own: Mapping[str, Any] = {}
    if choice == "other":
        own = json.loads(answer["verbatim"]).get("scan", {})
    return [(table_id, column_id, int(row),
             read if choice == "right" else own.get(cell_key(n)) if choice == "other" else None)
            for n, (table_id, column_id, row, read, _name) in enumerate(cells)]


def apply(ready: Path, cells: Sequence[Mapping[str, Any]], questions: Sequence[Any],
          answers: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Writes the confirmed values; returns (table, column) of every cell that stays without one."""
    if not cells:
        return []
    unread: list[tuple[str, str]] = []
    with closing(sqlite3.connect(ready)) as db:
        for question in questions:
            if question.kind != "scan":
                continue
            for table_id, column_id, row, written in values_of(question, answers.get(question.id)):
                physical, short, kind, scale = db.execute(
                    "SELECT physical_table,physical_column,storage_kind,scale FROM copy_layout "
                    "WHERE table_id=? AND column_id=?", (table_id, column_id)).fetchone()
                value = None if written is None else typed(written, kind, scale)
                if value is not None:
                    try:
                        value = _converter(CopyColumn(column_id, column_id, "decimal" if kind in ("scaled_integer",
                                           "decimal_text") else kind, precision=18 if kind == "scaled_integer" else None,
                                           scale=scale))(value)
                    except CopyWriteError:
                        value = None
                if value is None:
                    unread.append((table_id, column_id))
                else:
                    db.execute(f"UPDATE {physical} SET {short}=? WHERE row_ordinal=?", (value, row))
        db.commit()
    return unread


def block(ready: Path, approved: ApprovedMap, unread: Sequence[tuple[str, str]], readiness: Readiness,
          service: Any) -> None:
    """Every column of the one table that an unread cell belongs to is closed for the month of its table."""
    group = approved.map.group
    rows = []
    for (table_id, column_id), count in _counted(unread).items():
        member = next((m for m in group.members if m.table_id == table_id), None)
        for mapping in group.mappings:
            if mapping.table_id != table_id or mapping.source_column_id != column_id or member is None:
                continue
            canonical = next(c for c in group.columns if c.id == mapping.canonical_column_id)
            dated = member.period_start is not None  # a table without a period: closed for every day, never added over
            start, after = ((member.period_start.date(), member.period_end.date()) if dated
                            else (dt.date.min, dt.date.max))
            keys = approved.map.group.identity.canonical_key_ids
            everything = canonical.id == approved.map.period_binding.canonical_date_column_id or canonical.id in keys
            reason = text(service, "scan_number_not_read" if dated else "scan_number_not_read_undated", count=count,
                          column=canonical.name, **({"start": start} if dated else {}))
            rows.append(Block(ALL if everything else canonical.id, start, after, "scan_number_not_read", reason))
    readiness.blocks += rows
    with closing(sqlite3.connect(ready)) as db:
        db.executemany("INSERT INTO topic_blocks VALUES(?,?,?,?,?,?)",
                       [(b.column_id, b.start.isoformat(), b.end.isoformat(), b.code, b.reason, group.id) for b in rows])
        db.commit()


def _counted(unread: Sequence[tuple[str, str]]) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for key in unread:
        found[key] = found.get(key, 0) + 1
    return found
