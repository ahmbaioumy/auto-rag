"""Lines of totals among ordinary lines: they are never added up with them.

A line whose text says "total" (the admin's own words, `sources_admin.excel_total_words`) is a line of totals only when
its numbers say so too: in at least one number column it is the sum of the lines it closes (those since the line of
totals before it, or all lines of the same day). Such lines are taken out of the prepared copy, so no figure adds them;
the admin is told how many and can see them. A line the numbers do not bear out stays. A line that one number column bears
out while a plain amount column (not a rate, share or average) says otherwise is the admin's to decide: it stays, and the
table's figures are closed until the answer."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import private_codes

_NUMBERS = ("int", "decimal", "float64")
_NEAR = Decimal("0.000001")  # technical: a float column adds up to within this
FOUND = "total_rows.json"  # in the data folder: the admin's answers and what the last preparation found
TOTAL, RECORD = "total", "record"  # the admin's two answers


def read(root: Path) -> dict[str, Any]:
    path = Path(root) / FOUND
    held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"answers": {}, "doubt": [], "left": {}, **held}


def save(root: Path, held: Mapping[str, Any]) -> None:
    partial = Path(root) / (FOUND + ".part")
    partial.write_text(json.dumps(held, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, Path(root) / FOUND)


def open_rows(root: Path) -> list[dict[str, Any]]:
    held = read(root)
    return [row for row in held["doubt"] if row["key"] not in held["answers"]]


def answer(root: Path, key: str, choice: str) -> bool:
    held = read(root)
    if choice not in (TOTAL, RECORD) or key not in {row["key"] for row in held["doubt"]}:
        return False
    held["answers"][key] = choice
    save(root, held)
    return True


def _rows(db: sqlite3.Connection, columns: Sequence[tuple[str, str, str, int | None]]) -> dict[int, list[Any]]:
    """row ordinal -> the values of these (physical table, short name, storage, decimals) columns, as written."""
    found: dict[int, list[Any]] = {}
    for place, (physical, short, storage, scale) in enumerate(columns):
        for ordinal, value in db.execute(f"SELECT row_ordinal, {short} FROM {physical}"):
            if value is not None and storage == "scaled_integer" and scale:
                value = Decimal(int(value)).scaleb(-int(scale))
            found.setdefault(ordinal, [None] * len(columns))[place] = value
    return found


def _proven(marked: list[int], rows: list[int], values: dict, numbers: Sequence[int], days: Sequence[int],
            plain: Collection[int]) -> dict[int, list[int]]:
    """The lines among `marked` that a number column bears out as the sum of the lines they close, each with the plain
    amount columns that say otherwise (none: a line of totals)."""
    day = lambda at: tuple(values[at][p] for p in days)
    by_day: dict[tuple, list[int]] = {}
    for at in rows:
        by_day.setdefault(day(at), []).append(at)
    total, found = set(marked), {}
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
                fits, against = False, []
                for number in numbers:
                    said = values[at][number]
                    if said is None:
                        continue
                    added = sum(Decimal(str(values[i][number])) for i in part if values[i][number] is not None)
                    if abs(added - Decimal(str(said))) <= _NEAR:
                        fits = fits or bool(Decimal(str(said)))
                    elif number in plain:
                        against.append(number)
                if fits and (at not in found or not against):
                    found[at] = against
                if fits and not against:
                    break
            since = []
    return found


def _is_plain(name: str, not_added: Collection[str]) -> bool:
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|%", name)
    return not any(w == "%" or w.casefold() in not_added for w in words)


def remove(ready: Path, packages: Sequence[Any], words: Collection[str], not_added: Collection[str] = (),
           answers: Mapping[str, str] | None = None) -> tuple[dict[str, int], dict[str, Any], list[dict[str, Any]]]:
    """Takes the lines of totals out of the prepared copy. Returns ({table name: how many}, {table name: the lines left
    out, to be seen}, the lines the admin has to decide). `not_added`: words of a column name whose values do not add up."""
    words = {str(w).strip().casefold() for w in words}
    not_added = {str(w).casefold() for w in not_added}
    answers = answers or {}
    taken: dict[str, int] = {}
    left: dict[str, Any] = {}
    doubt: list[dict[str, Any]] = []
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
            place = range(len(texts), len(texts) + len(numbers))
            proven = _proven(marked, sorted(values), values, place, range(len(texts) + len(numbers), len(chosen)),
                             {p for p in place if _is_plain(chosen[p].resource.name, not_added)})
            name = package.payload.table.name
            shown = lambda at: ["" if v is None else str(v) for v in values[at]]  # noqa: E731
            found = []
            for at, against in sorted(proven.items()):
                if against:
                    bad = [chosen[p].resource.name for p in against]
                    # the same line on a later reading: its words, its day and the columns that differ
                    key = hashlib.sha256(json.dumps([package.resource_id, shown(at)[:len(texts)],
                                                     shown(at)[len(texts) + len(numbers):], bad]).encode("utf-8")).hexdigest()
                    said = answers.get(key)
                    if said != TOTAL:
                        if said != RECORD:
                            doubt.append({"key": key, "table": name, "table_id": package.resource_id,
                                          "columns": [c.resource.name for c in chosen], "row": shown(at), "bad": bad})
                        continue
                found.append(at)
            if not found:
                continue
            left[name] = {"columns": [c.resource.name for c in chosen], "rows": [shown(at) for at in found]}
            for physical in {held[c][0] for c in held}:
                db.executemany(f"DELETE FROM {physical} WHERE row_ordinal=?", [(at,) for at in found])
            db.execute("UPDATE copy_tables SET rows=rows-? WHERE table_id=?", (len(found), package.resource_id))
            taken[name] = len(found)
        db.commit()
    return taken, left, doubt
