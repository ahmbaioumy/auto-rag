"""Scope scoring of the second target80 experiment: figure, population, period, splits, unit and value.

Every shown number is one cell (figure, counted part, days, population, value, unit). The cells of the candidate are
read from its raw Choice by this file's own code, never by the calculator's normaliser; the cells of the truth come
from the hand-written keys (target80_second_data/keys.json) and the key SQL's own rows. A label that only repeats the
choice changes no cell. Nothing here reads a question or a prompt."""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping, Sequence

OPEN_OPS = ("<", "<=", ">", ">=")
WIDTH = {"day": 10, "month": 7, "year": 4}
ONE = dt.timedelta(days=1)


def _date(text: Any) -> dt.date:
    return dt.date.fromisoformat(str(text)[:10])


def _month(year: int, month: int) -> dt.date:
    """The first day of a month counted on from `year`, `month` may run over."""
    return dt.date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def bucket(label: str, unit: str) -> tuple[dt.date, dt.date]:
    if unit == "day":
        return _date(label), _date(label) + ONE
    if unit == "month":
        year, month = int(label[:4]), int(label[5:7])
        return _month(year, month), _month(year, month + 1)
    return dt.date(int(label[:4]), 1, 1), dt.date(int(label[:4]) + 1, 1, 1)


class Scorer:
    def __init__(self, figures_path: Path, database: Path, today: str) -> None:
        raw = json.loads(Path(figures_path).read_text(encoding="utf-8"))
        self.today = _date(today)
        self.figures = {f["id"]: f for f in raw["figures"]}
        self.sources = raw["sources"]
        self.values: dict[tuple[str, str], frozenset] = {}
        self.ranges: dict[str, tuple[dt.date, dt.date] | None] = {}
        with closing(sqlite3.connect(f"file:{Path(database).resolve().as_posix()}?mode=ro", uri=True)) as db:
            names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            for key, source in self.sources.items():
                tables = source.get("tables") or [n for n in names if n.startswith(source["prefix"])]
                join = source.get("join") or []
                joined = "".join(f" JOIN {join[i]} USING ({join[i + 1]})" for i in range(0, len(join), 2))
                ends: list[str] = []
                for table in tables:
                    for column in source["filters"]:
                        found = db.execute(f"SELECT DISTINCT {column} FROM {table}{joined}").fetchall()
                        self.values[key, column] = self.values.get((key, column), frozenset()) | {str(r[0]) for r in found}
                    if source["date"]:
                        ends += [x for x in db.execute(
                            f"SELECT MIN({source['date']}), MAX({source['date']}) FROM {table}{joined}").fetchone() if x]
                self.ranges[key] = (_date(min(ends)), _date(max(ends)) + ONE) if ends else None

    # ---- the scope of one number --------------------------------------------------------------------------------------
    def span(self, source: str, period: tuple[dt.date, dt.date] | None, part: tuple[dt.date, dt.date] | None = None) -> str:
        data = self.ranges[source]
        if data is None:
            return "none" if period is None and part is None else "impossible"
        first, until = data
        for other in (period, part):
            if other:
                first, until = max(first, other[0]), min(until, other[1])
        if first >= until:
            return "empty"
        return "all" if (first, until) == data else f"{first}..{until}"

    def population(self, figure: str, filters: Sequence[tuple[str, str, Sequence[Any]]],
                   group: Mapping[str, str]) -> tuple[frozenset, frozenset]:
        """(counted part of a share, population): allowed stored values per text column, number bounds as written."""
        meta = self.figures[figure]
        source = meta["source"]
        texts: dict[str, frozenset] = {}
        bounds: list[tuple] = []
        for column, op, values in filters:
            if (source, column) in self.values:
                every = texts.get(column, self.values[source, column] - {meta["exclude"].get(column)})
                chosen = {str(v) for v in values}
                texts[column] = every - chosen if op == "not_in" else every & chosen
            elif op in OPEN_OPS:
                bounds += [(column, op, float(v)) for v in values]
            else:
                bounds.append((column, op, tuple(sorted(float(v) for v in values))))
        for column, label in group.items():
            texts[column] = frozenset({label}) & texts.get(column, frozenset({label}))
        share = frozenset((c, texts.pop(c)) for c in meta["part"] if c in texts) if meta["kind"] == "share" else frozenset()
        left = [(c, v) for c, v in texts.items() if v != self.values[source, c] - {meta["exclude"].get(c)}]
        return share, frozenset([*left, *bounds])

    def cell(self, figure: str, period: Any, filters: Sequence, group: Mapping[str, str], value: Any,
             times: Mapping[str, str] | None = None) -> tuple:
        source = self.figures[figure]["source"]
        parts = [bucket(label, unit) for unit, label in (times or {}).items()]
        days = self.span(source, period, (max(p[0] for p in parts), min(p[1] for p in parts)) if parts else None)
        share, who = self.population(figure, filters, group)
        return (figure, share, days, who, value, self.figures[figure]["unit"])

    # ---- the candidate, read from its raw Choice -----------------------------------------------------------------------
    def period(self, part: Mapping[str, Any]) -> tuple[dt.date, dt.date]:
        if part["t"] == "period":
            return _date(part["from"]), _date(part["until"])
        unit, offset, count, now = part["unit"], int(part["offset"]), int(part["count"]), self.today
        if unit == "day":
            return now + ONE * offset, now + ONE * (offset + count)
        if unit == "month":
            return _month(now.year, now.month + offset), _month(now.year, now.month + offset + count)
        return dt.date(now.year + offset, 1, 1), dt.date(now.year + offset + count, 1, 1)

    def candidate(self, choice: Mapping[str, Any], result: Mapping[str, Any]) -> list[list[tuple]]:
        parts = choice.get("parts") or []
        legs = [(choice["figure"], parts)]
        legs += [(p["other"]["figure"], p["other"].get("parts") or []) for p in parts if p["t"] == "compare"]
        out: list[list[tuple]] = []
        for number, (figure, own) in enumerate(legs):
            periods = [self.period(p) for p in own if p["t"] in ("period", "relative")]
            filters = [(p["dimension"], p["op"], p["values"]) for p in own if p["t"] == "filter"]
            dims = [d for p in own if p["t"] == "split" for d in p["dimensions"]]
            cells = []
            for row in result["rows"]:
                if row["leg"] != number:
                    continue
                labels = dict(zip(dims, (str(x) for x in row["group"])))
                times = {d: labels.pop(d) for d in list(labels) if d in WIDTH}
                cells.append(self.cell(figure, periods[0] if periods else None, filters, labels, row["value"], times))
            out.append(cells)
        return out

    # ---- the truth, from the key and the key SQL's rows ----------------------------------------------------------------
    def truth(self, key: Mapping[str, Any] | None, rows: Sequence[Sequence[Sequence[Any]]] = ()) -> dict[str, Any]:
        if key is None:
            return {"status": "no_number"}
        legs = key["legs"]
        if len(rows) == 1 and len(legs) == 2:  # one statement of two lines, one per leg
            rows = [[rows[0][0]], [rows[0][1]]]
        out = []
        for leg, found in zip(legs, rows):
            filters = []
            for column, wanted in {**(leg.get("where") or {}), **(leg.get("share") or {})}.items():
                if wanted and isinstance(wanted[0], list):
                    filters += [(column, op, [value]) for op, value in wanted]
                else:
                    filters.append((column, "in", wanted))
            period = tuple(_date(d) for d in leg["period"]) if leg.get("period") else None
            cells = []
            for row in found:
                labels = dict(zip(leg.get("split") or [], (str(x) for x in row[:-1])))
                times = {d: labels.pop(d) for d in list(labels) if d in WIDTH}
                cells.append(self.cell(leg["figure"], period, filters, labels, row[-1], times))
            out.append(cells)
        return {"status": "answer", "cells": out, "subject": key.get("subject", 0),
                "rank": next((leg["rank"] for leg in legs if leg.get("rank")), None)}


def close(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return False
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)


def same_cells(got: Sequence[tuple], want: Sequence[tuple]) -> bool:
    """Every cell of one side has its own cell on the other; the same cell shown twice is one."""
    def unique(cells: Sequence[tuple]) -> list[tuple]:
        kept: list[tuple] = []
        for c in cells:
            if c not in kept:
                kept.append(c)
        return kept

    left = unique(got)
    wanted = unique(want)
    if len(left) != len(wanted):
        return False
    for w in wanted:
        at = next((i for i, c in enumerate(left) if c[:4] == w[:4] and c[5] == w[5] and close(c[4], w[4])), None)
        if at is None:
            return False
        left.pop(at)
    return True


def score(scorer: Scorer, choice: Mapping[str, Any] | None, result: Mapping[str, Any] | None,
          truth: Mapping[str, Any]) -> str:
    """right | wrong | no_number."""
    if not (result or {}).get("rows"):
        return "no_number"
    if truth["status"] != "answer":
        return "wrong"
    parts = choice.get("parts") or []
    if truth.get("rank"):  # a ranked question: a guessed filter that happens to name the winner is no ranking
        if not any(p["t"] == "rank" and p["direction"] == truth["rank"][0] and p["n"] == truth["rank"][1] for p in parts):
            return "wrong"
    legs = scorer.candidate(choice, result)
    compare = next((p for p in parts if p["t"] == "compare"), None)
    if compare and compare["op"] != "values":  # a derived figure: both legs asked, and the subject on the first side
        if len(truth["cells"]) != 2 or not same_cells(legs[0], truth["cells"][truth["subject"]]):
            return "wrong"
    return "right" if same_cells([c for leg in legs for c in leg], [c for leg in truth["cells"] for c in leg]) else "wrong"
