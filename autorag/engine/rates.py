"""A rate the administrator defines: a figure divided by a figure, put together by choosing, never typed as a formula.

One general shape: TOP divided by BOTTOM. Each side is a list of signed parts; a part is the number of rows, or the sum of a
number column, of those rows that fulfil its conditions (column, comparison, value). This covers the share of rows with a
condition, a sum divided by a count or by a sum, a condition with a limit, and one share minus another. Every group and period
is calculated from TOP and BOTTOM again (never an average of percentages); an empty BOTTOM gives "no data", never 0.

The definition is kept with the other decisions of the admin (`answer_model.Confirmation`, kind "rate"); the formula written
from it is the formula language of the figures, so the planner, the rights checks and the guards are those of every figure.
Idea known from semantic layers (ratio metrics of MetricFlow / Cube: numerator, denominator, filters); idea only, no code.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.engine.config import get_message

Q_RATE = "rate"  # Confirmation.kind
SET, WITHDRAWN = "set", "withdrawn"
PREFIX = "rate:"  # Confirmation.subject and entry id
ROWS = ""  # a part that counts rows
EMPTY, FILLED = "empty", "filled"  # conditions without a value: a row that has none / has one in this column
COMPARISONS = ("=", "!=", "<", "<=", ">", ">=", EMPTY, FILLED)
_ORDERED = ("<", "<=", ">", ">=")
_NUMBER = re.compile(r"-?\d+(\.\d+)?")
_TRUTHS = {"true": "1", "yes": "1", "1": "1", "false": "0", "no": "0", "0": "0"}
_BOOL = ("bool", "boolean", "bit")
POINTS = "points"  # unit of one share minus another; the word said is the text RATE-UNIT-POINTS


@dataclass(frozen=True)
class Part:
    sign: int = 1  # 1 added, -1 taken away
    column: str = ROWS  # "" = the number of rows; else the column that is added up
    where: tuple[tuple[str, str, str], ...] = ()  # (column, comparison, value); all must hold


@dataclass(frozen=True)
class Definition:
    name: str
    table: str  # the plan name of the table
    top: tuple[Part, ...]
    bottom: tuple[Part, ...]
    words: tuple[str, ...] = ()
    percent: bool = True

    @property
    def subject(self) -> str:
        return PREFIX + hashlib.sha256(" ".join(self.name.casefold().split()).encode()).hexdigest()

    @property
    def unit(self) -> str:
        """A share minus a share (every number on top counts rows with a condition, one is taken away) is no percentage of
        anything: it is said in points."""
        if not self.percent:
            return ""
        difference = any(p.sign < 0 for p in self.top) and all(p.where and not p.column for p in self.top)
        return POINTS if difference else "percent"

    @property
    def columns(self) -> tuple[str, ...]:
        found = [p.column for p in (*self.top, *self.bottom) if p.column]
        found += [c for p in (*self.top, *self.bottom) for c, _, _ in p.where]
        return tuple(dict.fromkeys(found))


def dumps(definition: Definition, rows: str = "", types: Mapping[str, str] | None = None) -> str:
    return json.dumps({**asdict(definition), "rows": rows, "types": dict(types or {})}, ensure_ascii=False, sort_keys=True)


def loads(text: str) -> tuple[Definition, str, dict[str, str]]:
    """(definition, the column that counts rows, column -> declared type)."""
    raw = json.loads(text)

    def part(p: Mapping[str, Any]) -> Part:
        return Part(-1 if int(p["sign"]) < 0 else 1, str(p["column"]), tuple((str(c), str(o), str(v)) for c, o, v in p["where"]))

    definition = Definition(str(raw["name"]), str(raw["table"]), tuple(map(part, raw["top"])), tuple(map(part, raw["bottom"])),
                            tuple(map(str, raw.get("words", ()))), bool(raw.get("percent", True)))
    return definition, str(raw.get("rows", "")), {str(k): str(v) for k, v in (raw.get("types") or {}).items()}


def _base(declared: str) -> str:
    return str(declared).split("(")[0].strip().lower()


def _numeric(declared: str) -> bool:
    return mg.is_numeric_type(declared)


def check(definition: Definition, types: Mapping[str, str]) -> str:
    """"" when the definition can be calculated over these columns (name -> declared type), else the id of the reason."""
    if not definition.name.strip():
        return "RATE-BAD-NAME"
    if not definition.top or not definition.bottom:
        return "RATE-BAD-EMPTY"
    for part in (*definition.top, *definition.bottom):
        if part.column and (part.column not in types or not _numeric(types[part.column])):
            return "RATE-BAD-SUM"
        for column, op, value in part.where:
            if column not in types or op not in COMPARISONS:
                return "RATE-BAD-CONDITION"
            if op in (EMPTY, FILLED):
                continue
            base = _base(types[column])
            if base in _BOOL:
                if value.strip().casefold() not in _TRUTHS or op not in ("=", "!="):
                    return "RATE-BAD-VALUE"
            elif _numeric(types[column]):
                if not _NUMBER.fullmatch(value.strip()):
                    return "RATE-BAD-VALUE"
            elif op in _ORDERED or not value.strip():
                return "RATE-BAD-VALUE"
    return ""


def measure_id(table: str, column: str, rows: bool = False) -> str:
    return "rq" + hashlib.sha256(f"{table}\x00{column}\x00{rows}".encode()).hexdigest()


@dataclass(frozen=True)
class Compiled:
    formula: str
    top: str
    bottom: str
    empty: tuple[tuple[str, str, str], ...]  # (column added up, formula: rows of its part without a value, formula: all rows)
    measures: tuple[mg.Measure, ...]
    every: str  # all rows in scope: none at all is "no data", some but an empty BOTTOM is "nothing to divide by"
    once: tuple[tuple[str, str], ...] = ()  # (column added up, formula: rows without a value in any of its parts, each once)


def compile_rate(definition: Definition, rows: str, types: Mapping[str, str]) -> Compiled:
    """The formulas of a checked definition. `rows`: the column a row count reads."""
    measures: dict[str, mg.Measure] = {}

    def ref(column: str, count: bool = False) -> str:
        ident = measure_id(definition.table, column, count)
        if ident not in measures:
            measures[ident] = mg.Measure(ident, definition.table, column, additivity="additive", column_type=types.get(column, ""),
                                         generated=True)
        return ident

    def literal(column: str, value: str) -> str:
        value = value.strip()
        if _base(types[column]) in _BOOL:
            return _TRUTHS[value.casefold()]
        if _numeric(types[column]):
            return value
        return "'" + value.replace("'", "''") + "'"

    def condition(column: str, op: str, value: str) -> str:
        name = ref(column)
        if op not in (EMPTY, FILLED):
            return f"{name} {'<>' if op == '!=' else op} {literal(column, value)}"
        text = not _numeric(types[column]) and _base(types[column]) not in _BOOL
        if op == EMPTY:  # a text column: nothing written is empty too
            return f"({name} IS NULL OR {name} = '')" if text else f"{name} IS NULL"
        return f"(NOT {name} IS NULL AND {name} <> '')" if text else f"NOT {name} IS NULL"

    def together(where: Sequence[tuple[str, str, str]]) -> str:
        return " AND ".join(condition(*w) for w in where)

    def only(conditions: str, value: str) -> str:
        return f"CASE WHEN {conditions} THEN {value} END" if conditions else value

    def picked(where: Sequence[tuple[str, str, str]], value: str) -> str:
        return only(together(where), value)

    def part(p: Part) -> str:
        if not p.column:
            return f"COUNT({picked(p.where, ref(rows, True))})"
        # ELSE 0: rows in scope of which none fulfils the condition add up to 0; no row in scope at all stays "no data"
        value = ref(p.column)
        if p.where:
            value = f"{picked(p.where, value)[:-len(' END')]} ELSE 0 END"
        return f"SUM({value})"

    def side(parts: Sequence[Part]) -> str:
        text = ""
        for p in parts:
            sign = "- " if p.sign < 0 else ("+ " if text else "")
            text += f" {sign}{part(p)}" if text else f"{sign}{part(p)}"
        return text

    top, bottom = side(definition.top), side(definition.bottom)
    empty = []
    for p in (*definition.top, *definition.bottom):
        if p.column:
            every = f"COUNT({picked(p.where, ref(rows, True))})"
            empty.append((p.column, f"{every} - COUNT({picked(p.where, ref(p.column))})", every))
    once = []
    for column in dict.fromkeys(column for column, _, _ in empty):
        wheres = dict.fromkeys(tuple(p.where) for p in (*definition.top, *definition.bottom) if p.column == column)
        either = "" if () in wheres else " OR ".join(f"({together(where)})" for where in wheres)
        rows_of, values = (only(either, name) for name in (ref(rows, True), ref(column)))
        once.append((column, f"COUNT({rows_of}) - COUNT({values})"))
    formula = f"({top}) / ({bottom})"
    if definition.unit == POINTS:
        formula = f"100 * ({formula})"
    every = f"COUNT({ref(rows, True)})"
    return Compiled(formula, top, bottom, tuple(empty), tuple(measures.values()), every, tuple(once))


def entry(definition: Definition, entries: Sequence[Any]) -> tuple[Any, str, dict[str, str]]:
    """(catalogue entry, "", types) of a definition over the columns of `entries`; (None, reason id, {}) when it can not be
    calculated: a table or column that is not listed, personal, or of another kind."""
    table = next((e for e in entries if e.kind == gm.TABLE and e.table == definition.table and e.parts), None)
    plain = {e.column: e.column_type for e in entries
             if e.kind == gm.COLUMN and e.table == definition.table and e.role != gm.R_PERSONAL}
    if table is None or any(c not in plain for c in definition.columns):
        return None, "RATE-BAD-CONDITION", {}
    rows = table.parts[0][0]
    types = {c: plain[c] for c in definition.columns}
    reason = check(definition, types)
    if reason:
        return None, reason, {}
    types[rows] = table.parts[0][1]
    said = sentence(definition, get_message, {c: gm.spoken(c) for c in definition.columns},
                    gm.spoken(definition.table.split(".")[-1]))
    words = (definition.name, *definition.words)
    made = gm.Entry(definition.subject, gm.RATE, definition.table, "", definition.name, said, gm.RATE, ((gm.RATE, True),),
                    parts=tuple((c, types[c]) for c in dict.fromkeys((rows, *definition.columns))),
                    names=tuple((w, "admin", "confirmed") for w in words), rule=dumps(definition, rows, types))
    return made, "", types


def parts_of(compiled: Compiled) -> tuple[tuple[str, str], ...]:
    """(what, formula) of every number a rate answer reads beside the rate itself."""
    return (("top", compiled.top), ("bottom", compiled.bottom), ("all", compiled.every),
            *((f"once:{column}", formula) for column, formula in compiled.once),
            *(entry for place, (column, missing, every) in enumerate(compiled.empty)
              for entry in ((f"missing:{place}:{column}", missing), (f"rows:{place}:{column}", every))))


def sentence(definition: Definition, text: Any, names: Mapping[str, str], table: str) -> str:
    """The definition as one sentence. `text(key, **values)`: the strings; `names`: column -> readable name."""
    def condition(column: str, op: str, value: str) -> str:
        return text("RATE-SAY-" + {"=": "IS", "!=": "NOT", "<": "UNDER", "<=": "MOST", ">": "OVER", ">=": "LEAST",
                                    EMPTY: "EMPTY", FILLED: "FILLED"}[op],
                    column=names.get(column, column), value=value.strip())

    def part(p: Part) -> str:
        said = text("RATE-SAY-SUM", column=names.get(p.column, p.column), table=table) if p.column else \
            text("RATE-SAY-ROWS", table=table)
        if p.where:
            said = text("RATE-SAY-WHERE", part=said, conditions=text("RATE-SAY-AND").join(condition(*w) for w in p.where))
        return said

    def side(parts: Sequence[Part]) -> str:
        out = part(parts[0])
        for p in parts[1:]:
            out += text("RATE-SAY-PLUS" if p.sign > 0 else "RATE-SAY-MINUS") + part(p)
        return out

    return text("RATE-SAY", name=definition.name, top=side(definition.top), bottom=side(definition.bottom))
