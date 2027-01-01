"""Target80 experiment: ready business figures, the check of a choice and the measurement's own calculation.

A figure (target80_data/<company>.json) = records, kind, columns, fixed exclusions, unit; its records say the date and the
allowed splits and filters. Nothing here reads a question. The SQL is written by this code from the figure and a checked
choice and runs read-only on an invented database file; no statement of a model is ever run here."""
from __future__ import annotations

import calendar
import contextlib
import datetime as dt
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Mapping, Sequence

DATA = Path(__file__).resolve().parent / "target80_data"
TIME_SPLITS = {"day": 10, "month": 7, "year": 4}
OPS = ("=", "!=", ">", ">=", "<", "<=")
PERIOD = r"\d{4}(-\d\d(-\d\d)?)?"


def read_data(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def settings() -> dict[str, Any]:
    return read_data("settings.json")


@contextlib.contextmanager
def read_only(path: Path):
    db = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)
    try:
        yield db
    finally:
        db.close()


class Company:
    """The figures of one company over its database file: data range and stored values come from the file."""

    def __init__(self, name: str, path: Path, figures: Sequence[Mapping[str, Any]] | None = None) -> None:
        raw = read_data(f"{name}.json")
        self.name, self.path = name, Path(path)
        self.sources: dict[str, dict[str, Any]] = raw["sources"]
        self.figures = {f["id"]: f for f in (figures or raw["figures"])}
        with read_only(self.path) as db:
            self.tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            for key, source in self.sources.items():
                if source.get("prefix"):
                    source["tables"] = [t for t in self.tables if t.startswith(source["prefix"])]
                source["values"] = {}
                skip = {c: v for f in self.figures.values() if f["source"] == key for c, v in f["exclude"].items()}
                for column in source["filters"]:
                    found = db.execute(f"SELECT DISTINCT {column} FROM {self.from_clause(key)} ORDER BY 1").fetchall()
                    source["values"][column] = [str(r[0]) for r in found if str(r[0]) != skip.get(column)]
                source["range"] = None
                if source["date"]:
                    source["range"] = list(db.execute(
                        f"SELECT MIN({source['date']}), MAX({source['date']}) FROM {self.from_clause(key)}").fetchone())

    def from_clause(self, key: str) -> str:
        source = self.sources[key]
        tables = source["tables"]
        base = tables[0] if len(tables) == 1 else \
            "(" + " UNION ALL ".join(f"SELECT * FROM {t}" for t in tables) + ") AS records"
        join = source["join"] or []
        return base + "".join(f" JOIN {join[i]} USING ({join[i + 1]})" for i in range(0, len(join), 2))

    def splits(self, key: str) -> list[str]:
        source = self.sources[key]
        return [*source["splits"], *(TIME_SPLITS if source["date"] else ())]


def period_range(text: str) -> tuple[dt.date, dt.date]:
    """First and last day of YYYY, YYYY-MM, YYYY-MM-DD or FIRST..LAST; ValueError for anything else."""
    ends = str(text).split("..")
    if len(ends) > 2 or not all(re.fullmatch(PERIOD, e) for e in ends):
        raise ValueError(f"period {text!r} is not written as YYYY, YYYY-MM, YYYY-MM-DD or FIRST..LAST")

    def day(part: str, last: bool) -> dt.date:
        bits = [int(b) for b in part.split("-")]
        month = bits[1] if len(bits) > 1 else (12 if last else 1)
        if len(bits) > 2:
            return dt.date(bits[0], month, bits[2])
        return dt.date(bits[0], month, calendar.monthrange(bits[0], month)[1] if last else 1)

    first, final = day(ends[0], False), day(ends[-1], True)
    if first > final:
        raise ValueError(f"period {text!r} ends before it starts")
    return first, final


def canonical(first: dt.date, last: dt.date) -> str:
    return f"{first.isoformat()}..{last.isoformat()}"


def legs_of(choice: Mapping[str, Any]) -> list[tuple[str, str]]:
    """[(figure, period)]: every period of the first figure, then every compared one; period "" = no time said."""
    first = [(str(choice.get("figure", "")), str(p)) for p in choice.get("periods") or [""]]
    return first + [(str(c.get("figure", "")), str(c.get("period", ""))) for c in choice.get("compare") or []]


def check(company: Company, choice: Mapping[str, Any]) -> str:
    """"" when the choice may be calculated, else the reason in words (the one thing said back for the repair)."""
    action = choice.get("action")
    if action in ("ask", "missing"):
        return ""
    if action != "figure":
        return 'action must be "figure", "ask" or "missing"'
    split, rank = choice.get("split") or "", choice.get("rank") or ""
    if rank and rank not in ("highest", "lowest"):
        return 'rank must be "highest", "lowest" or ""'
    if rank and not split:
        return "rank needs a split"
    filters = choice.get("filters") or []
    for figure_id, period in legs_of(choice):
        figure = company.figures.get(figure_id)
        if figure is None:
            return f"figure {figure_id!r} is not in the list"
        source = company.sources[figure["source"]]
        if split and split not in company.splits(figure["source"]):
            return f"figure {figure_id} cannot be split by {split}"
        if period:
            if not source["date"]:
                return f"figure {figure_id} has no date: no period can be applied"
            try:
                first, last = period_range(period)
            except ValueError as error:
                return str(error)
            low, high = (dt.date.fromisoformat(str(d)[:10]) for d in source["range"])
            if last < low or first > high:
                return f"there is no data for {period}: the data of figure {figure_id} runs from {low} to {high}"
        for item in filters:
            column, op, value = str(item.get("column", "")), str(item.get("op", "=")), str(item.get("value", ""))
            if column in source["filters"]:
                if op not in ("=", "!="):
                    return f"filter {column} takes = or != only"
                if value not in source["values"][column]:
                    return f"{value!r} is not a value of {column}"
            elif column in source["numbers"]:
                if op not in OPS or not re.fullmatch(r"-?\d+(\.\d+)?", value):
                    return f"filter {column} needs a number and one of {' '.join(OPS)}"
            else:
                return f"figure {figure_id} has no filter {column!r}"
        said = {str(f.get("column", "")) for f in filters}
        if figure["kind"] == "share" and (not said & set(figure["part"]) or split in figure["part"]):
            return f"figure {figure_id} is a share: it needs a filter on {' or '.join(figure['part'])}"
    return ""


def total(columns: Sequence[str]) -> str:
    """SUM(a)-SUM(b) from ["a", "-b"]."""
    text = "".join(("-" if c.startswith("-") else "+") + f"SUM({c.lstrip('-')})" for c in columns)
    return text.lstrip("+")


def statement(company: Company, figure: Mapping[str, Any], period: str, split: str,
              filters: Sequence[Mapping[str, Any]]) -> tuple[str, list[Any]]:
    """(SQL, bound values) of one leg."""
    source = company.sources[figure["source"]]
    where, bound, part, part_bound = [], [], [], []
    for column, value in figure["exclude"].items():
        where.append(f"{column} <> ?")
        bound.append(value)
    for item in filters:
        column, op = str(item["column"]), str(item.get("op", "="))
        value = float(item["value"]) if column in source["numbers"] else str(item["value"])
        into, values = (part, part_bound) if figure["kind"] == "share" and column in figure["part"] else (where, bound)
        into.append(f"{column} {op} ?")
        values.append(value)
    kind, column = figure["kind"], figure["column"]
    if kind == "ratio":
        scale = "100.0" if figure["unit"] == "percent" else "1.0"
        value = f"{scale}*({total(figure['num'])})/NULLIF(({total(figure['den'])}),0)"
    elif kind == "share":
        value = f"100.0*SUM(CASE WHEN {' AND '.join(part)} THEN 1 ELSE 0 END)/NULLIF(COUNT(*),0)"
    else:
        value = {"sum": f"SUM({column})", "count": "COUNT(*)", "distinct": f"COUNT(DISTINCT {column})",
                 "average": f"AVG({column})", "min": f"MIN({column})", "max": f"MAX({column})",
                 "per": f"1.0*SUM({column})/NULLIF(COUNT(DISTINCT {figure['key']}),0)"}[kind]
    if period:
        first, last = period_range(period)
        where.append(f"substr({source['date']},1,10) BETWEEN ? AND ?")
        bound += [first.isoformat(), last.isoformat()]
    group = ""
    if split:
        group = f"substr({source['date']},1,{TIME_SPLITS[split]})" if split in TIME_SPLITS else split
    sql = f"SELECT {group + ', ' if group else ''}{value} FROM {company.from_clause(figure['source'])}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if group:
        sql += " GROUP BY 1 ORDER BY 1"
    return sql, part_bound + bound


def assemble(company: Company, choice: Mapping[str, Any], fetch: Any) -> dict[str, Any]:
    """Every leg through `fetch(figure, period) -> [(label or None, value)]`, then rank; typed rows and periods."""
    split, rank = choice.get("split") or "", choice.get("rank") or ""
    unique: dict[tuple[str, str], tuple[str, str]] = {}  # the same figure of the same days said twice is one number
    for figure_id, period in legs_of(choice):
        unique.setdefault((figure_id, canonical(*period_range(period)) if period else ""), (figure_id, period))
    legs = list(unique.values())
    fixed = {f["column"] for f in choice.get("filters") or [] if f.get("op", "=") == "="}
    many_figures, many_legs = len({f for f, _ in legs}) > 1, len(legs) > 1
    rows: list[dict[str, Any]] = []
    periods: set[str] = set()
    for figure_id, period in legs:
        figure = company.figures[figure_id]
        found = [(label, value) for label, value in fetch(figure, period) if value is not None]
        if rank and found:
            best = (max if rank == "highest" else min)(v for _, v in found)
            found = [(label, v) for label, v in found if v == best]
        if not found:
            return {"refusal": "no data for this choice"}
        for label, value in found:
            labels: dict[str, str] = {}
            of = canonical(*period_range(period)) if period else ""
            if split in TIME_SPLITS:
                of = labels["period"] = canonical(*period_range(str(label)))
            else:
                if split:
                    labels[split] = str(label)
                if many_legs and of:
                    labels["period"] = of
            if many_figures:
                labels["figure"] = figure_id
            restates = [labels[split]] if split in fixed and split in labels else []
            rows.append({"labels": labels, "value": value, "unit": figure["unit"], "restates": restates})
            periods.add(of)
    if len(periods) == 1:  # a label that only says the one period of the whole result says nothing of its own
        for row in rows:
            if "period" in row["labels"]:
                row["restates"].append(row["labels"]["period"])
    return {"rows": rows, "periods": sorted(periods)}


def calculate(company: Company, choice: Mapping[str, Any]) -> dict[str, Any]:
    """The measurement's own (plain) calculation of a checked choice."""
    split = choice.get("split") or ""
    with read_only(company.path) as db:
        def fetch(figure: Mapping[str, Any], period: str) -> list[tuple[Any, Any]]:
            sql, bound = statement(company, figure, period, split, choice.get("filters") or [])
            found = db.execute(sql, bound).fetchall()
            return [(r[0], r[1]) for r in found] if split else [(None, r[0]) for r in found]

        return assemble(company, choice, fetch)


# ---- what the model is told -------------------------------------------------------------------------------------------
def catalogue_text(company: Company) -> str:
    lines = ["FIGURES (id: name. meaning. unit. records)"]
    lines += [f"- {f['id']}: {f['name']}. {f['meaning']}. Unit: {f['unit']}. Records: {f['source']}."
              for f in company.figures.values()]
    used = {f["source"] for f in company.figures.values()}
    for key, source in company.sources.items():
        if key not in used:
            continue
        lines.append(f"RECORDS {key}: {source['record']}.")
        lines.append(f"  split by: {', '.join(company.splits(key)) or 'nothing'}")
        for column, values in source["values"].items():
            if len(values) <= settings()["listed_values"]:
                lines.append(f"  filter {column}: {' | '.join(values)}")
        if source["numbers"]:
            lines.append(f"  number filters (op {' '.join(OPS)}): {', '.join(source['numbers'])}")
        lines.append(f"  data: {source['range'][0]} to {source['range'][1]}" if source["range"] else "  no date")
    return "\n".join(lines)


def choice_schema(company: Company, version: str = "v1") -> dict[str, Any]:
    """v1: "action" first. v2: first one sentence of what is asked, "action" last. v3: also whether it is a follow-up
    and the words of the time, and every period as one stretch {from, to}, so that a range cannot be two periods."""
    ids = list(company.figures)
    splits = list(dict.fromkeys(s for f in company.figures.values() for s in company.splits(f["source"])))
    columns = list(dict.fromkeys(c for s in company.sources.values() for c in (*s["filters"], *s["numbers"])))
    period = {"type": "string", "maxLength": 24}

    def one(values: Sequence[str]) -> dict[str, Any]:
        return {"type": "string", "enum": list(values)}

    def several(item: Mapping[str, Any], most: int) -> dict[str, Any]:
        return {"type": "array", "maxItems": most, "items": item}

    def record(properties: Mapping[str, Any]) -> dict[str, Any]:
        return {"type": "object", "additionalProperties": False, "properties": dict(properties),
                "required": list(properties)}

    action = one(("figure", "ask", "missing"))
    form = record({"action": action, "figure": one((*ids, "")),
                   "periods": several(period, 4), "split": one(("", *splits)),
                   "filters": several(record({"column": one(columns), "op": one(OPS),
                                              "value": {"type": "string", "maxLength": 60}}), 4),
                   "rank": one(("", "highest", "lowest")),
                   "compare": several(record({"figure": one(ids), "period": period}), 3)})
    if version == "v1":
        return form
    rest = {k: v for k, v in form["properties"].items() if k != "action"}
    first: dict[str, Any] = {"asks": {"type": "string", "maxLength": 200}}
    if version != "v2":
        first.update(follow_up={"type": "boolean"}, time_words={"type": "string", "maxLength": 100})
        rest["periods"] = several(record({"from": period, "to": period}), 4)
        rest["compare"] = several(record({"figure": one(ids), "from": period, "to": period}), 3)
    return record({**first, **rest, "action": action})


def stretch(item: Mapping[str, Any]) -> str:
    """{from, to} as the period text; "" when no time is in it."""
    first, last = str(item.get("from", "")), str(item.get("to", ""))
    return f"{first}..{last}" if first and last and first != last else first or last


def plain_choice(choice: Any) -> Any:
    """The v3 form's stretches written as periods; any other choice stays as it is."""
    if not isinstance(choice, Mapping):
        return choice
    out = dict(choice)
    if any(isinstance(p, Mapping) for p in out.get("periods") or []):
        out["periods"] = [t for t in (stretch(p) for p in out["periods"]) if t]
    if out.get("compare"):
        out["compare"] = [c if "period" in c else {"figure": c.get("figure", ""), "period": stretch(c)}
                          for c in out["compare"]]
    return out


# ---- L1: the figures the model proposes, without any question ----------------------------------------------------------
KINDS = ("sum", "count", "distinct", "average", "min", "max", "per", "ratio", "share")

PROPOSE = """Propose the business figures this company needs, from the SCHEMA and the MEANINGS only. Do not invent columns.
kind: sum, average, min, max, distinct (different values) of "column"; count (records); per = sum of "column" divided by the
different values of "key"; ratio = summed "num" columns divided by summed "den" columns (a column to subtract starts with
"-"); share = percent of records that meet a condition on a column of "part". exclude: stored rows that must never be
counted. Unused fields are "" or []."""


def schema_text(company: Company) -> str:
    """Tables, columns and a few stored values; tables with one common prefix are shown once."""
    many = int(settings()["sample_values"])
    lines = []
    with read_only(company.path) as db:
        for key, source in company.sources.items():
            table = source["tables"][0]
            more = f" ({len(source['tables'])} tables with the same columns)" if len(source["tables"]) > 1 else ""
            parts = []
            for row in db.execute(f"PRAGMA table_info({table})").fetchall():
                values = db.execute(f"SELECT DISTINCT {row[1]} FROM {table} LIMIT {many}").fetchall()
                parts.append(f"{row[1]} {row[2]} (e.g. {', '.join(str(v[0]) for v in values)})")
            lines.append(f"RECORDS {key}{more}: " + "; ".join(parts))
    return "\n".join(lines)


def proposal_schema(company: Company) -> dict[str, Any]:
    text = {"type": "string", "maxLength": 80}
    with read_only(company.path) as db:
        columns = list(dict.fromkeys(row[1] for source in company.sources.values()
                                     for row in db.execute(f"PRAGMA table_info({source['tables'][0]})")))
    names = {"type": "array", "maxItems": 6, "items": {"type": "string", "enum": [*columns, *("-" + c for c in columns)]}}
    figure = {"id": text, "name": text, "meaning": {"type": "string", "maxLength": 200},
              "source": {"type": "string", "enum": list(company.sources)}, "kind": {"type": "string", "enum": list(KINDS)},
              "column": {"type": "string", "enum": [*columns, ""]}, "num": names, "den": names,
              "key": {"type": "string", "enum": [*columns, ""]}, "part": names, "unit": text,
              "exclude": {"type": "array", "maxItems": 3, "items": {
                  "type": "object", "additionalProperties": False, "required": ["column", "value"],
                  "properties": {"column": text, "value": text}}}}
    return {"type": "object", "additionalProperties": False, "required": ["figures"], "properties": {"figures": {
        "type": "array", "maxItems": 16, "items": {"type": "object", "additionalProperties": False,
                                                   "required": list(figure), "properties": figure}}}}


def _what(figure: Mapping[str, Any]) -> tuple:
    """What a figure calculates, apart from its words."""
    kind, column = figure.get("kind"), str(figure.get("column") or "")
    num, den = [str(x) for x in figure.get("num") or []], [str(x) for x in figure.get("den") or []]
    if kind in ("sum", "average", "min", "max", "distinct") and not column and len(num) == 1:
        column = num[0]
    if kind != "ratio":
        num, den = [], []
    if kind in ("count", "ratio", "share"):
        column = ""
    exclude = figure.get("exclude") or {}
    if isinstance(exclude, list):
        exclude = {x.get("column"): x.get("value") for x in exclude}
    return (figure.get("source"), kind, column, tuple(sorted(num)), tuple(sorted(den)),
            str(figure.get("key") or "") if kind == "per" else "", tuple(sorted(exclude.items())))


def _columns(figure: Mapping[str, Any]) -> set[str]:
    what = _what(figure)
    return {c.lstrip("-") for c in (what[2], *what[3])} - {""}


def compare_proposals(proposed: Sequence[Mapping[str, Any]], reference: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """right: the same calculation; corrected: a proposal about the same columns that calculates it otherwise; missed."""
    left = list(proposed)
    right, corrected, missed, open_ = [], [], [], []
    for wanted in reference:
        found = next((p for p in left if _what(p) == _what(wanted)), None)
        if found is None:
            open_.append(wanted)
            continue
        left.remove(found)
        right.append(wanted["id"])
    for wanted in open_:
        near = [p for p in left if p.get("source") == wanted["source"]
                and (_columns(p) & _columns(wanted) or (not _columns(wanted) and p.get("kind") == wanted["kind"]))]
        if not near:
            missed.append(wanted["id"])
            continue
        best = max(near, key=lambda p: (len(_columns(p) & _columns(wanted)), p.get("kind") == wanted["kind"]))
        left.remove(best)
        corrected.append({"id": wanted["id"], "proposed": list(_what(best)), "reference": list(_what(wanted))})
    return {"proposed_right": right, "corrected": corrected, "missed": missed,
            "extra": [str(p.get("id", "")) for p in left]}
