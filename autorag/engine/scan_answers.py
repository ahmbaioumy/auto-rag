"""The admin's answer to the question of a scanned page, applied to the copy before the one table is made.

A confirmed or corrected value is written into its cell. A cell nobody confirmed stays without a value, and the column is
closed for the months it belongs to, with that reason: a number is never added up over such a gap."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine.copy_writer import CopyColumn, CopyWriteError, _converter
from autorag.engine.ocr_reader import same_reading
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


# something beside or inside the number speaks against it, even where all readings agree
_LOOK = {"ink_beside", "split_number", "number_form", "letters_among_digits", "total_does_not_fit"}


def readings(cell: Mapping[str, Any]) -> list[str]:
    found = cell.get("readings")
    if found is None:  # a file of cells written before the readings were kept one by one
        found = [cell.get("read", ""), cell.get("second_read", "")]
    return list(dict.fromkeys(text for text in found if text))


def agrees(cell: Mapping[str, Any]) -> bool:
    """Only then the field of this cell is filled in advance."""
    read, second = cell.get("read", ""), cell.get("second_read", "")
    return bool(cell.get("agree", bool(read) and (not second or same_reading(read, second))))


def needs_look(cell: Mapping[str, Any]) -> bool:
    """The tick in the head of the list leaves such a value alone."""
    return not (agrees(cell) or cell.get("proposal")) or cell.get("why", "") in _LOOK


def _shape(cell: Mapping[str, Any]) -> tuple:
    return (cell.get("page"), cell["table_id"], cell["column_id"], str(cell["row"]), cell["read"],
            tuple(readings(cell)), tuple(cell.get("crops", ())))


def carry(old_cells: Sequence[Mapping[str, Any]], old_questions: Sequence[Any],
          answers: Mapping[str, Mapping[str, Any]], new_cells: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The cells of a document read again. A value the admin decided before is kept ("held") where the place shows
    the same picture and the same readings; only changed and new numbers are asked again. A document in which nothing
    changed keeps its questions as they were."""
    old = [c for c in old_cells if not c.get("mixed")]
    decided = {_shape(c): c["held"] for c in old if "held" in c}
    places = {(c["table_id"], c["column_id"], str(c["row"])): c for c in old if "held" not in c}
    for question in old_questions:
        answer = answers.get(question.id)
        if question.kind != "scan" or not answer or answer.get("choice_id") not in ("right", "other"):
            continue
        for table_id, column_id, row, value in values_of(question, answer):
            cell = places.get((table_id, column_id, str(row)))
            if cell is not None and cell.get("crops"):  # without a picture nothing shows that the place is unchanged
                decided[_shape(cell)] = value
    files = {c["file"] for c in new_cells if not c.get("mixed")}
    same = {name for name in files if Counter(_shape(c) for c in old if c["file"] == name)
            == Counter(_shape(c) for c in new_cells if not c.get("mixed") and c["file"] == name)}
    before = {(c["file"], _shape(c)): c for c in old}
    result = []
    for cell in new_cells:
        if cell.get("mixed"):
            result.append(cell)
        elif cell["file"] in same:
            was = before[cell["file"], _shape(cell)]
            result.append({**cell, "held": was["held"]} if "held" in was else cell)
        else:
            shape = _shape(cell)
            result.append({**cell, "held": decided[shape]} if cell.get("crops") and shape in decided else cell)
    return result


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
    written_values = [value for question in questions if question.kind == "scan"
                      for value in values_of(question, answers.get(question.id))]
    written_values += [(c["table_id"], c["column_id"], int(c["row"]), c["held"]) for c in cells if "held" in c]
    with closing(sqlite3.connect(ready)) as db:
        for table_id, column_id, row, written in written_values:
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
