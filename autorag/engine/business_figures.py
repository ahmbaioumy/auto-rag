"""Ready business figures: one list the admin confirms, instead of formulas the AI invents at question time.

A figure is one total, average, count of different values, count of lines that are themselves the thing counted, or one total
divided by another over the SAME lines (both added up first, then divided). The chosen AI only proposes, in a checked form
(`reply_schema`); every part is then checked here against the published layer. What can not be checked stays in the list with
its reason. There is no word of any field of work in this file: names, meanings and company definitions come from the layer,
the admin's description list and the uploaded documents.

The approved map of `compile_figures` is the answer model of the published Build (`generated_measures.current_build`): the
monthly lists of one shape are one table there, the meanings are the approved ones, hidden columns are not in it.
`figures_for` is the one place the chat reads the confirmed figures from.
"""

from __future__ import annotations

import ast
import calendar
import contextlib
import dataclasses
import datetime as dt
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg

APPROVED, WAITING, CLOSED = "approved", "waiting", "closed"
Q_FIGURE = "business_figure"  # Confirmation.kind of one admin decision about a figure; `words` holds its checked form
TOTAL, AVERAGE, DIFFERENT, ROWS, RATIO = "total", "average", "different", "rows", "ratio"
KINDS = (TOTAL, RATIO, AVERAGE, DIFFERENT, ROWS)
NUMBER, PERCENT = "number", "percent"
UNITS = (NUMBER, PERCENT, "money", "seconds", "minutes", "hours", "days", "score")
SECTION = "business_figures"
PROPOSED_FILE = "business_figures_proposed.json"  # beside the store: what is proposed and not decided yet
APP = "app"  # `source` of a figure the app proposed itself
AI = "ai"
ADMIN = "admin"
_DOCUMENT = "document:"


@dataclass(frozen=True)
class Spec:
    """The checked JSON form of one figure. `add` / `subtract`: columns of `table` added up (or the one column averaged or
    counted); `over_add` / `over_subtract`: the lower side of a ratio. `leave_out`: fixed (column, value) pairs."""

    name: str
    meaning: str
    kind: str
    table: str
    add: tuple[str, ...] = ()
    subtract: tuple[str, ...] = ()
    over_add: tuple[str, ...] = ()
    over_subtract: tuple[str, ...] = ()
    unit: str = NUMBER
    date: str = ""
    leave_out: tuple[tuple[str, str], ...] = ()
    quoted: str = ""  # the words of a company definition the figure is taken from
    source: str = AI
    said_as: tuple[str, ...] = ()  # words that mean this figure when just said; confirmed by the same tick, filled later
    seldom: bool = False  # a total no written company definition uses: listed apart

    @property
    def columns(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.add, *self.subtract, *self.over_add, *self.over_subtract)))

    @property
    def ident(self) -> str:
        """The same calculation = the same figure, whatever it is called."""
        parts = [self.table, self.kind, sorted(self.add), sorted(self.subtract), sorted(self.over_add),
                 sorted(self.over_subtract), sorted(self.leave_out)]
        return "bf_" + uuid.uuid5(uuid.NAMESPACE_OID, json.dumps(parts)).hex

    def record(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def read(cls, data: Mapping[str, Any]) -> "Spec":
        many = ("add", "subtract", "over_add", "over_subtract", "said_as")
        values = {f.name: data[f.name] for f in dataclasses.fields(cls) if f.name in data}
        for name in many:
            values[name] = tuple(str(x) for x in values.get(name) or ())
        values["leave_out"] = tuple((str(c), str(v)) for c, v in values.get("leave_out") or ())
        return cls(**values)


@dataclass(frozen=True)
class Record:
    """One stored figure: the form, what the admin said, and the column types at that moment."""

    ident: str
    spec: Spec
    state: str = WAITING
    version: int = 1
    marks: tuple[tuple[str, str], ...] = ()  # (table.column, declared type) when confirmed
    by: str = ""
    at: str = ""


@dataclass(frozen=True)
class ApprovedFigure:
    id: str
    version: int
    name: str
    definition: str  # what it means, one sentence
    metric: mb.MetricSpec | None  # None: it can not be calculated, `blocked` says why
    grain: str  # what one line of its list is
    date_id: str  # "table.column", "" = its list has no date
    split_ids: tuple[str, ...]  # dimension ids of the model
    filter_ids: tuple[str, ...]
    dependencies: tuple[str, ...]  # "table.column"
    state: str  # approved | waiting | closed
    spec: Spec
    calculation: str = ""  # in plain words
    question: str = ""  # the ONE thing the admin should decide, "" = the app is sure
    blocked: str = ""  # why it can not be confirmed
    dates: tuple[str, ...] = ()  # date columns the admin may choose from
    extra: bool = False  # a side suggestion: kept and listed apart, the admin need not decide it
    alone: bool = False  # needs its own tick: a count of lines, a date to pick, or a figure changed since it was confirmed
    # number columns of the figure's own list that take a number condition ("more than 5"), "table.column" as the layer's
    # entry ids; `filter_ids` are the groups that take "is" / "is not" one of the stored values
    number_ids: tuple[str, ...] = ()
    said_as: tuple[str, ...] = ()  # "when people just say <word>, this figure is meant"; fixed conditions are in `calculation`


Say = Callable[..., str]  # text catalogue: say(key, **values)
Read = Callable[[str], tuple[Sequence[str], Sequence[Sequence[Any]]]]  # one read-only statement on the layer


# ------------------------------------------------------------------------------------------------ the layer as figures see it

class Layer:
    def __init__(self, build: Any, read: Read | None = None) -> None:
        self.build, self.read = build, read
        self._counted: dict[str, str] = {}
        self._copied: dict[str, frozenset[str]] = {}
        self.entries = {e.id: e for e in build.entries}
        self.tables = {e.table: e for e in build.entries if e.kind == gm.TABLE}
        self.columns: dict[str, dict[str, Any]] = {}
        for e in build.entries:
            if e.kind == gm.COLUMN:
                self.columns.setdefault(e.table, {})[e.column] = e
        self.model_tables = {t.name: t for t in build.model.tables}
        self.proposals = {p.subject: p for p in gm.list_proposals(build)}
        self.dimensions = {(d.table, d.column): d.id for d in build.model.dimensions}

    def table_names(self) -> list[str]:
        return [t for t in self.model_tables if t in self.columns or t in self.tables]

    def column(self, table: str, column: str) -> Any:
        return self.columns.get(table, {}).get(column)

    def own_key(self, table: str) -> str:
        """The column that says one line is one thing: the list's own proven key. A line per day or per half hour has none."""
        found = self.model_tables.get(table)
        if found is None or len(found.grain) > 1:
            return ""
        if not found.grain:
            return self._key_in_data(table)
        entry = self.column(table, found.grain[0])
        return found.grain[0] if entry is not None and entry.role in (gm.R_ID, gm.R_LINK, gm.R_NAME) else ""

    def _key_in_data(self, table: str) -> str:
        """The Build proved no key (it happens after it brought another list's words into this one): an own number that
        is no link and is different on every line of the data says the same. The admin is still asked."""
        if table not in self._counted:
            self._counted[table] = ""
            # a link only equal values point to, never accepted, does not make a line's own number a link
            links = {k.child_column for k in self.build.model.links if k.child_table == table and k.accepted}
            for name, entry in self.columns.get(table, {}).items():
                if self.read is None or entry.role != gm.R_ID or name in links:
                    continue
                statement = 'SELECT COUNT(*), COUNT(DISTINCT "{}") FROM "{}"'.format(name, table.replace(".", '"."'))
                try:
                    _, rows = self.read(statement)
                except sqlite3.Error:
                    continue
                if rows and rows[0][0] and rows[0][0] == rows[0][1]:
                    self._counted[table] = name
                    break
        return self._counted[table]

    def copied(self, table: str) -> frozenset[str]:
        """Columns of the list that only repeat the line it belongs to (the Build writes another list's columns into this
        one): the same name there and the same value on every linked line. Such a column is not this line's own amount or
        date."""
        if table not in self._copied:
            found: set[str] = set()
            quote = lambda name: '"{}"'.format(name.replace(".", '"."'))  # noqa: E731
            for link in self.build.model.links:
                if link.child_table != table or not getattr(link, "accepted", True) or self.read is None:
                    continue
                for name in self.columns.get(table, {}):
                    theirs = name
                    prefix = link.parent_table.split(".")[-1] + "_"
                    if theirs not in self.columns.get(link.parent_table, {}) and name.startswith(prefix):
                        theirs = name[len(prefix):]
                    if theirs not in self.columns.get(link.parent_table, {}) or any(name == c for c, _ in link.pairs()):
                        continue
                    on = " AND ".join(f'c."{c}" = p."{q}"' for c, q in link.pairs())
                    statement = (f'SELECT COUNT(*), SUM(c."{name}" IS NOT p."{theirs}") FROM {quote(table)} AS c '
                                 f'JOIN {quote(link.parent_table)} AS p ON {on}')
                    try:
                        _, rows = self.read(statement)
                    except sqlite3.Error:
                        continue
                    if rows and rows[0][0] and rows[0][1] == 0:
                        found.add(name)
            self._copied[table] = frozenset(found)
        return self._copied[table]

    def date_columns(self, table: str) -> tuple[str, ...]:
        """The dates a line can be counted by: its own; only a list with none of its own takes a linked line's date."""
        dated = tuple(c for c, e in self.columns.get(table, {}).items() if e.role == gm.R_DATE)
        return tuple(c for c in dated if c not in self.copied(table)) or dated

    def number_columns(self, table: str) -> tuple[str, ...]:
        """Entry ids of the list's amounts: a number of a line, a link or a date is never compared as an amount."""
        return tuple(e.id for e in self.columns.get(table, {}).values()
                     if gm.base_type(e.column_type) in mg._NUMERIC_TYPES  # noqa: SLF001
                     and e.role not in (gm.R_ID, gm.R_LINK, gm.R_DATE, gm.R_PERSONAL))

    def usual_date(self, table: str) -> str:
        dated = self.date_columns(table)
        entry = self.tables.get(table)
        usual = entry.date.rsplit(".", 1)[-1] if entry is not None and entry.date else ""
        if not usual:
            usual = getattr(self.model_tables.get(table), "time_column", None) or ""
        return usual if usual in dated else dated[0] if len(dated) == 1 else ""

    def one(self, table: str) -> str:
        entry = self.tables.get(table)
        return (entry.row or entry.one) if entry is not None else gm.spoken(table.split(".")[-1])

    def splits(self, table: str) -> tuple[str, ...]:
        """The groups of the list itself and of every list each line belongs to by a link (never one that repeats lines)."""
        reached, todo = {table}, [table]
        while todo:
            child = todo.pop()
            for link in self.build.model.links:
                if link.child_table == child and link.parent_table not in reached and getattr(link, "accepted", True):
                    reached.add(link.parent_table)
                    todo.append(link.parent_table)
        return tuple(d.id for d in self.build.model.dimensions if d.table in reached)


def _text_of(layer: Layer, table: str, column: str) -> str:
    entry = layer.column(table, column)
    return entry.name if entry is not None else gm.spoken(column)


def plain_words(spec: Spec, layer: Layer, say: Say) -> str:
    """"answered within target, divided by (offered calls less abandoned short)"."""

    def side(add: Sequence[str], subtract: Sequence[str]) -> str:
        text = say("BF-PLUS").join(_text_of(layer, spec.table, c) for c in add)
        for column in subtract:
            text = say("BF-LESS", left=text, right=_text_of(layer, spec.table, column))
        return say("BF-BRACKET", inner=text) if len(add) + len(subtract) > 1 and spec.kind == RATIO else text

    if spec.kind != ROWS and not spec.columns:
        return say("BF-CANNOT")
    if spec.kind == ROWS:
        text = say("BF-CALC-ROWS", one=layer.one(spec.table))
    elif spec.kind == RATIO:
        text = say("BF-CALC-RATIO", top=side(spec.add, spec.subtract), bottom=side(spec.over_add, spec.over_subtract))
    else:
        text = say("BF-CALC-" + spec.kind.upper(), what=side(spec.add, spec.subtract))
    for column, value in spec.leave_out:
        text = say("BF-CALC-WITHOUT", text=text, value=value, column=_text_of(layer, spec.table, column))
    return text


# ------------------------------------------------------------------------------------------------ the checks

def _number_column(layer: Layer, spec: Spec, column: str, choice: str) -> bool:
    """The ordinary column rules say whether this column may be added up or averaged."""
    proposal = layer.proposals.get(f"{spec.table}.{column}")
    return proposal is not None and choice in proposal.allowed


def refusal(spec: Spec, layer: Layer, say: Say, total_words: Sequence[str] = (),
            values: Callable[[str, str], Sequence[str]] | None = None) -> str:
    """"" = every part exists, fits and counts each line once; else why not, in words."""
    if spec.kind not in KINDS or spec.table not in layer.model_tables:
        return say("BF-NO-LIST", list=spec.table)
    if spec.unit not in UNITS:
        return say("BF-NO-UNIT", unit=spec.unit)
    for column in (*spec.columns, *(c for c, _ in spec.leave_out), *((spec.date,) if spec.date else ())):
        entry = layer.column(spec.table, column)
        if entry is None or entry.role == gm.R_PERSONAL:
            return say("BF-NO-COLUMN", column=column, list=gm.spoken(spec.table.split(".")[-1]))
    if spec.kind in (TOTAL, RATIO, AVERAGE):
        for column in spec.columns:  # added up over these lines, the linked line's number would be counted once per line
            if column in layer.copied(spec.table):
                return say("BF-OTHER-LIST", column=_text_of(layer, spec.table, column))
    if spec.date and spec.date not in layer.date_columns(spec.table):
        return say("BF-NOT-A-DATE", column=_text_of(layer, spec.table, spec.date))
    if spec.kind == ROWS:
        if spec.columns or not layer.own_key(spec.table):
            return say("BF-NO-OWN-NUMBER", list=gm.spoken(spec.table.split(".")[-1]))
    elif spec.kind == DIFFERENT:
        if len(spec.add) != 1 or spec.subtract or spec.over_add or spec.over_subtract:
            return say("BF-SHAPE")
    elif spec.kind == AVERAGE:
        if len(spec.add) != 1 or spec.subtract or spec.over_add or spec.over_subtract:
            return say("BF-SHAPE")
        entry = layer.column(spec.table, spec.add[0])
        if not _number_column(layer, spec, spec.add[0], gm.AVG):
            # a result per line may be averaged only where one line is one thing (a score per check), never over sub-totals
            if not (entry.per_row and layer.own_key(spec.table) and _number_column(layer, spec, spec.add[0], gm.EACH)):
                return say("BF-NO-AVERAGE", column=entry.name)
    else:
        if not spec.add or (spec.kind == RATIO) != bool(spec.over_add):
            return say("BF-SHAPE")
        for column in spec.columns:
            if not _number_column(layer, spec, column, gm.SUM):
                return say("BF-NO-SUM", column=_text_of(layer, spec.table, column))
        for add, subtract in ((spec.add, spec.subtract), (spec.over_add, spec.over_subtract)):
            if len(set((*add, *subtract))) != len(add) + len(subtract):
                return say("BF-TWICE")
        if spec.kind == RATIO and (sorted(spec.add), sorted(spec.subtract)) == (
                sorted(spec.over_add), sorted(spec.over_subtract)):
            return say("BF-SHAPE")
        sides = [{u for u in (layer.column(spec.table, c).unit for c in (*a, *s)) if u}
                 for a, s in ((spec.add, spec.subtract), (spec.over_add, spec.over_subtract))]
        if any(len(found) > 1 for found in sides):
            return say("BF-UNITS-DIFFER")
        if spec.unit == PERCENT and (spec.kind != RATIO or (all(sides) and sides[0] != sides[1])):
            return say("BF-NOT-PERCENT")
    for column, value in spec.leave_out:
        if (spec.table, column) not in layer.dimensions:
            return say("BF-NO-FILTER", column=_text_of(layer, spec.table, column))
        if value.casefold() not in {w.casefold() for w in total_words} and values is not None \
                and value not in values(spec.table, column):
            return say("BF-NO-VALUE", value=value, column=_text_of(layer, spec.table, column))
    return ""


# ------------------------------------------------------------------------------------------------ the calculation

def measure_id(table: str, column: str) -> str:
    return gm._ident(table, column)  # noqa: SLF001 - the Build's own name, the same before and after the admin's yes


def rows_measure(model: mg.Model, table: str) -> str:
    return next((m.id for m in model.measures if m.table == table and m.aggregate == mg.ROW_COUNT), "")


def formula_of(spec: Spec, layer: Layer) -> tuple[str, str | None]:
    model = layer.build.model

    def measure(column: str) -> str:
        return measure_id(spec.table, column)

    def side(add: Sequence[str], subtract: Sequence[str]) -> str:
        text = " + ".join(f"SUM({measure(c)})" for c in add)
        return "".join([text, *(f" - SUM({measure(c)})" for c in subtract)])

    if spec.kind == ROWS:
        ident = rows_measure(model, spec.table)
        if not ident:
            raise KeyError(spec.table)
        formula = f"COUNT({ident})"
    elif spec.kind == DIFFERENT:
        ident = layer.dimensions.get((spec.table, spec.add[0])) or measure_id(spec.table, spec.add[0])
        formula = f"COUNT(DISTINCT {ident})"
    elif spec.kind == AVERAGE:
        formula = f"AVG({measure(spec.add[0])})"
    elif spec.kind == TOTAL:
        formula = side(spec.add, spec.subtract)
    else:
        top = f"({side(spec.add, spec.subtract)})"
        if spec.unit == PERCENT:
            top = f"100.0 * {top}"
        formula = f"{top} / NULLIF({side(spec.over_add, spec.over_subtract)}, 0)"
    where = []
    for column, value in spec.leave_out:
        ident = layer.dimensions[(spec.table, column)]
        quoted = value.replace("'", "''")
        where.append(f"{ident} <> '{quoted}'")
    return formula, " AND ".join(where) or None


def model_for(build: Any, specs: Sequence[Spec]) -> mg.Model:
    """The model with the columns of these figures open for adding up, and each figure's list dated by its date column.
    The Build holds a measure only for a column the admin has said yes to: the others are made here, under the same names.
    This model is for calculating these figures only. It holds one date per list: figures of one list with different dates
    are calculated one at a time."""
    model = build.model
    types = {(e.table, e.column): e.column_type for e in build.entries if e.kind == gm.COLUMN}
    held = {m.id: m for m in model.measures}
    for spec in specs:
        counted = spec.kind == DIFFERENT and not any((d.table, d.column) == (spec.table, spec.add[0])
                                                     for d in model.dimensions)
        if spec.kind in (TOTAL, RATIO, AVERAGE) or counted:
            for column in spec.columns:
                ident = measure_id(spec.table, column)
                if counted:
                    held.setdefault(ident, mg.Measure(ident, spec.table, column, additivity="non_additive",
                                                      column_type=types.get((spec.table, column)), generated=True))
                else:
                    held[ident] = mg.Measure(ident, spec.table, column, additivity="additive",
                                             column_type=types.get((spec.table, column)), generated=True)
    dated: dict[str, str] = {}
    for spec in specs:
        if spec.date and dated.setdefault(spec.table, spec.date) != spec.date:
            raise ValueError(spec.table)  # two dates for one list
    tables = tuple(dataclasses.replace(t, time_column=dated[t.name], time_unit=t.time_unit or "day", date_via=None)
                   if dated.get(t.name, t.time_column) != t.time_column else t for t in model.tables)
    return dataclasses.replace(model, measures=tuple(held.values()), tables=tables)


def metric_of(spec: Spec, layer: Layer, calculation: str) -> mb.MetricSpec:
    formula, where = formula_of(spec, layer)
    return mb.MetricSpec(spec.ident, "", formula, where, (spec.name,), "" if spec.unit == NUMBER else spec.unit, spec.name,
                         definition=calculation, built_by_app=True)


def question_of(spec: Spec, layer: Layer, say: Say) -> str:
    """The one thing the app is not sure about, "" = nothing."""
    if spec.kind == ROWS:
        return say("BF-ASK-ROWS", one=layer.one(spec.table), name=spec.name)
    dated = layer.date_columns(spec.table)
    if len(dated) > 1 and not spec.date:
        return say("BF-ASK-WHICH-DATE")
    if len(dated) > 1 and spec.date != layer.usual_date(spec.table):
        return say("BF-ASK-DATE", date=_text_of(layer, spec.table, spec.date or dated[0]))
    # what is more than a plain total, and no company document or admin says it, is not something the app is sure of
    if spec.kind in (RATIO, AVERAGE, DIFFERENT) and not spec.source.startswith(_DOCUMENT) and spec.source != ADMIN:
        return say("BF-ASK-DEFINITION")
    if spec.kind == TOTAL and not spec.source.startswith(_DOCUMENT) and spec.source != ADMIN:
        if len(spec.columns) > 1:
            return say("BF-ASK-DEFINITION")
        proposal = layer.proposals.get(f"{spec.table}.{spec.add[0]}")
        if proposal is not None and proposal.certainty != gm.CLEAR and not proposal.decision:
            return say("BF-ASK-MEANING", column=_text_of(layer, spec.table, spec.add[0]))
    return ""


# ------------------------------------------------------------------------------------------------ the list

def compile_figures(build: Any, records: Sequence[Record], say: Say, *, total_words: Sequence[str] = (),
                    values: Callable[[str, str], Sequence[str]] | None = None,
                    read: Read | None = None) -> tuple[ApprovedFigure, ...]:
    """Every stored figure checked against the layer as it is now. A column or table that changed since the admin confirmed
    sends only its own figure back to waiting."""
    layer = Layer(build, read)
    averaged = {(r.spec.table, r.spec.add[0]) for r in records if r.spec.kind == AVERAGE and r.spec.add}
    written = {r.spec.name.casefold() for r in records if r.spec.source.startswith(_DOCUMENT)}
    out = []
    for record in records:
        spec = record.spec
        dated = layer.date_columns(spec.table)
        if not spec.date:  # "" stays "" when none is the usual one: the admin picks, the first is never taken silently
            spec = dataclasses.replace(spec, date=layer.usual_date(spec.table))
        undated = not spec.date and len(dated) > 1
        guessed = len(dated) > 1 and not layer.usual_date(spec.table) and spec.source != ADMIN
        now = dict(_marks(spec, layer))
        changed = [place for place, kind in record.marks if now.get(place) != kind]
        changed += [f"{spec.table}.{c}" for c in spec.columns
                    if (entry := layer.column(spec.table, c)) is not None and entry.changed]
        blocked = refusal(spec, layer, say, total_words, values)
        if not blocked and spec.source in (AI, APP) and spec.name.casefold() in written:
            blocked = say("BF-OTHERWISE-WRITTEN", name=spec.name)  # never two ways under the company's own name
        calculation = plain_words(spec, layer, say) if spec.table in layer.model_tables else ""
        metric = None
        if not blocked:
            try:
                metric = dataclasses.replace(metric_of(spec, layer, calculation), metric_id=record.ident)
                built = mb.build(metric, model_for(build, (spec,)))
                if not built.decision.allowed:
                    metric, blocked = None, built.decision.message or say("BF-CANNOT")
            except KeyError:
                blocked = say("BF-CANNOT")
        state, question = record.state, ""
        if state == APPROVED and (blocked or changed or undated):
            state = WAITING
            if changed:
                question = say("BF-CHANGED", column=", ".join(dict.fromkeys(c.rsplit(".", 1)[-1] for c in changed)))
        if state == WAITING and not blocked and not question:
            question = question_of(spec, layer, say)
        splits = layer.splits(spec.table) if spec.table in layer.model_tables else ()
        out.append(ApprovedFigure(
            record.ident, record.version, spec.name, spec.meaning, metric,
            say("BF-GRAIN", one=layer.one(spec.table)) if spec.table in layer.model_tables else "",
            f"{spec.table}.{spec.date}" if spec.date else "", splits, splits,
            tuple(place for place, _ in _marks(spec, layer)), state, spec, calculation, question, blocked, dated,
            state == WAITING and not blocked and (spec.seldom or _side(spec, layer, averaged)),
            spec.kind == ROWS or guessed or bool(changed and record.state == APPROVED),
            layer.number_columns(spec.table), spec.said_as))
    # two lines that can both be ticked under one name can not be told apart: their list is said
    names = [f.name.casefold() for f in out if not f.blocked]
    return tuple(dataclasses.replace(f, name=say("BF-NAME-OF", name=f.name, list=gm.spoken(f.spec.table.split(".")[-1])))
                 if not f.blocked and names.count(f.name.casefold()) > 1 else f for f in out)


def _identifies(layer: Layer, table: str, column: str) -> bool:
    """The column says which thing a line is about (its own number or a link), not a word that describes it."""
    entry = layer.column(table, column)
    return entry is not None and (
        entry.role in (gm.R_ID, gm.R_LINK) or column == layer.own_key(table)
        or any(k.child_table == table and k.child_column == column and k.accepted for k in layer.build.model.links))


def _side(spec: Spec, layer: Layer, averaged: set[tuple[str, str]]) -> bool:
    """Seldom a business figure, and nobody wrote it down: how many different words a column holds, or a sum of a column
    that is a score or is better averaged."""
    if spec.source.startswith(_DOCUMENT) or spec.source == ADMIN or len(spec.add) != 1:
        return False
    if spec.kind == DIFFERENT:
        return not _identifies(layer, spec.table, spec.add[0])
    if spec.kind != TOTAL or spec.subtract:
        return False
    entry = layer.column(spec.table, spec.add[0])
    proposal = layer.proposals.get(f"{spec.table}.{spec.add[0]}")
    return entry is not None and (entry.role == gm.R_SCORE or (
        (spec.table, spec.add[0]) in averaged and proposal is not None and proposal.certainty != gm.CLEAR))


def _marks(spec: Spec, layer: Layer) -> tuple[tuple[str, str], ...]:
    used = (*spec.columns, *(c for c, _ in spec.leave_out), *((spec.date,) if spec.date else ()))
    if spec.kind == ROWS and layer.own_key(spec.table):
        used = (layer.own_key(spec.table), *used)
    return tuple((f"{spec.table}.{c}", gm.base_type(entry.column_type)) for c in dict.fromkeys(used)
                 if (entry := layer.column(spec.table, c)) is not None)


def latest_full_month(first: str, last: str) -> tuple[dt.date, dt.date] | None:
    """Of dates written year first: the newest month whose last day is reached, else the newest month there is."""
    try:
        low, high = dt.date.fromisoformat(str(first)[:10]), dt.date.fromisoformat(str(last)[:10])
    except ValueError:
        return None
    start = high.replace(day=1)
    if high.day != calendar.monthrange(high.year, high.month)[1] and start > low:
        start = (start - dt.timedelta(days=1)).replace(day=1)
    return start, start + dt.timedelta(days=calendar.monthrange(start.year, start.month)[1])


def example_value(figure: ApprovedFigure, build: Any, read: Read) -> tuple[str, str]:
    """(the value, the month "YYYY-MM" or "" for all lines); ("", "") when it can not be shown."""
    if figure.metric is None:
        return "", ""
    spec = figure.spec
    model = model_for(build, (spec,))
    period = None
    try:
        if spec.date:
            dated = 'SELECT {{}}("{0}") FROM "{1}"'.format(spec.date, spec.table.replace(".", '"."'))
            _, rows = read('SELECT MIN("{0}"), MAX("{0}") FROM "{1}"'.format(spec.date, spec.table.replace(".", '"."')))
            if rows and rows[0][0] is not None:
                period = latest_full_month(rows[0][0], rows[0][1])
            if period:  # a month without one line is no example: the month of the last line up to that one
                _, rows = read(dated.format("MAX") + """ WHERE "{}" < '{}'""".format(spec.date, period[1].isoformat()))
                if rows and rows[0][0] is not None:
                    start = dt.date.fromisoformat(str(rows[0][0])[:10]).replace(day=1)
                    period = start, start + dt.timedelta(days=calendar.monthrange(start.year, start.month)[1])
        built = mb.build(figure.metric, model, period=period)
        if not built.decision.allowed:
            return "", ""
        names, rows = read(built.decision.sql("sqlite"))
        at = list(names).index(mg.VALUE_COLUMN) if mg.VALUE_COLUMN in names else len(names) - 1
        value = rows[0][at] if len(rows) == 1 else None
    except Exception as exc:  # noqa: BLE001 - an example is never needed to confirm
        _LOG.warning("business_figures_no_example kind=%s", type(exc).__name__)
        return "", ""
    month = period[0].strftime("%Y-%m") if period else ""
    return (_shown(value, spec.unit), month) if value is not None else ("", month)


def _shown(value: Any, unit: str) -> str:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    if number == number.to_integral_value():
        text = f"{int(number):,}"
    else:
        text = f"{number:,.2f}"
    return text + " %" if unit == PERCENT else text


# ------------------------------------------------------------------------------------------------ proposals

def reply_schema(columns: Sequence[str], dates: Sequence[str], rows: bool, limits: Mapping[str, Any]) -> dict[str, Any]:
    """The only form in which the AI may propose; every column is one of the list's own."""
    text = lambda most: {"type": "string", "maxLength": int(most)}  # noqa: E731
    many = {"type": "array", "maxItems": int(limits["max_parts"]), "items": {"type": "string", "enum": list(columns)}}
    figure = {"type": "object", "additionalProperties": False, "properties": {
        "name": text(limits["max_name"]), "meaning": text(limits["max_meaning"]),
        "kind": {"type": "string", "enum": [k for k in KINDS if rows or k != ROWS]},
        "add": many, "subtract": many, "divide_by_add": many, "divide_by_subtract": many,
        "unit": {"type": "string", "enum": list(UNITS)}, "date": {"type": "string", "enum": ["", *dates]},
        "leave_out_column": {"type": "string", "enum": ["", *columns]}, "leave_out_value": text(limits["max_name"]),
        "company_definition": text(limits["max_meaning"])}}
    figure["required"] = list(figure["properties"])
    return {"type": "object", "additionalProperties": False, "required": ["figures"],
            "properties": {"figures": {"type": "array", "maxItems": int(limits["max_figures_per_list"]), "items": figure}}}


def table_input(layer: Layer, table: str, values: Callable[[str, str], Sequence[str]], samples: int,
                definitions: Sequence[str]) -> dict[str, Any] | None:
    """What is sent about one list: names, kinds, meanings, a few values of the columns, the company's lines about them."""
    columns = []
    for name, entry in layer.columns.get(table, {}).items():
        if entry.role == gm.R_PERSONAL:
            continue
        proposal = layer.proposals.get(f"{table}.{name}")
        allowed = proposal.allowed if proposal is not None else ()
        line = {"name": name, "type": entry.column_type, "kind": entry.role, "meaning": entry.meaning}
        if entry.unit:
            line["unit"] = entry.unit
        if gm.SUM in allowed:
            line["may_be_added_up"] = True
        found = list(values(table, name))[:samples]
        if found:
            line["sample_values"] = found
        columns.append(line)
    if not columns or not (layer.own_key(table) or any(c.get("may_be_added_up") or c["kind"] == gm.R_SCORE
                                                       for c in columns)):
        return None  # a plain list to look things up in: nothing to make a figure of
    sent: dict[str, Any] = {"list": table, "one_line_is": layer.one(table), "columns": columns}
    if layer.own_key(table):
        sent["own_number_of_a_line"] = layer.own_key(table)
    if definitions:
        sent["company_definitions"] = list(definitions)
    return sent


def definition_lines(documents: Sequence[tuple[str, str]], layer: Layer, table: str, most: int) -> list[str]:
    """The lines of the uploaded documents that name a column of this list, or stand under a line that does."""
    names = [n for n, e in layer.columns.get(table, {}).items() if e.role != gm.R_PERSONAL]
    wanted = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9_])", re.I) \
        if names else None
    found: list[str] = []
    used = 0
    for _name, text in documents:
        for line in text.splitlines():
            line = " ".join(line.split()).strip("-* ")
            if wanted is not None and line and wanted.search(line) and "|" not in line and used + len(line) <= most:
                found.append(line)
                used += len(line)
    return found


def _flat(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+|[=/+\-*()<>]", text.casefold()))


def source_of(quoted: str, spec_columns: Sequence[str], documents: Sequence[tuple[str, str]], columns: Sequence[str]) -> str:
    """"document:<name>" only when the quoted words stand in that document AND their line names exactly the columns of the
    figure and write it as a formula ("... = ..."); a line that only mentions the columns carries nothing."""
    wanted = _flat(quoted)
    if not wanted:
        return AI
    for name, text in documents:
        for line in text.splitlines():
            if "=" in line and wanted in _flat(line):
                named = {c for c in columns if re.search(rf"(?<![A-Za-z0-9_]){re.escape(c)}(?![A-Za-z0-9_])", line, re.I)}
                if named and named == set(spec_columns):
                    return _DOCUMENT + name
    return AI


def from_reply(reply: Any, layer: Layer, table: str, documents: Sequence[tuple[str, str]],
               total_words: Sequence[str], values: Callable[[str, str], Sequence[str]]) -> list[Spec]:
    out = []
    for item in (reply or {}).get("figures") or ():
        try:
            name, kind = " ".join(str(item["name"]).split()), str(item["kind"])
            if " " not in name:
                name = " ".join(name.split("_")).strip()  # a model's column-like name, in words
            leave = []
            # an exclusion of the model's own would silently drop real lines: only a line of totals, named as one
            if item.get("leave_out_column") and str(item.get("leave_out_value") or "").strip().casefold() in {
                    w.casefold() for w in total_words}:
                leave.append((str(item["leave_out_column"]), str(item["leave_out_value"]).strip()))
            spec = Spec(name, " ".join(str(item["meaning"]).split()), kind, table,
                        tuple(item.get("add") or ()), tuple(item.get("subtract") or ()),
                        tuple(item.get("divide_by_add") or ()), tuple(item.get("divide_by_subtract") or ()),
                        str(item.get("unit") or NUMBER), str(item.get("date") or ""), tuple(leave),
                        str(item.get("company_definition") or "").strip())
        except (KeyError, TypeError):
            continue
        if not name or kind not in KINDS:
            continue
        if kind == ROWS:
            spec = dataclasses.replace(spec, add=(), subtract=(), over_add=(), over_subtract=())
        elif kind != RATIO:
            spec = dataclasses.replace(spec, over_add=(), over_subtract=())
        if kind == TOTAL and set(spec.add) & set(spec.subtract):
            spec = dataclasses.replace(spec, subtract=())  # "x less x" says nothing: the model filled the list with everything
        known = layer.columns.get(table, {})
        numbers = set(layer.number_columns(table))
        if kind == TOTAL and any(c in known and known[c].id not in numbers for c in spec.subtract):
            # a date or a name can not be taken away: the model put the list's other columns there
            spec = dataclasses.replace(spec, subtract=())
        # a written ratio is read by the app itself (written_figures); how many different ones is never a formula line
        if kind in (TOTAL, AVERAGE):
            spec = dataclasses.replace(spec, source=source_of(spec.quoted, spec.columns, documents,
                                                              tuple(layer.columns.get(table, {}))))
        out.append(with_totals_left_out(spec, layer, total_words, values))
    return out


def with_totals_left_out(spec: Spec, layer: Layer, total_words: Sequence[str],
                         values: Callable[[str, str], Sequence[str]]) -> Spec:
    """A line of totals among ordinary lines belongs to no figure: its value is found in the data itself."""
    words = {w.casefold() for w in total_words}
    leave = list(spec.leave_out)
    for name, entry in layer.columns.get(spec.table, {}).items():
        if (spec.table, name) not in layer.dimensions or any(c == name for c, _ in leave):
            continue
        leave += [(name, v) for v in values(spec.table, name) if str(v).strip().casefold() in words]
    return dataclasses.replace(spec, leave_out=tuple(leave))


def app_figures(layer: Layer, say: Say, total_words: Sequence[str],
                values: Callable[[str, str], Sequence[str]]) -> list[Spec]:
    """What the app is sure of by itself, so a figure the AI forgot is not lost: the total of every column the ordinary
    rules clearly add up."""
    out = []
    for subject, proposal in sorted(layer.proposals.items()):
        if proposal.certainty != gm.CLEAR or proposal.proposal != gm.SUM:
            continue
        entry = layer.column(proposal.table, proposal.column)
        if entry is None or entry.role == gm.R_PERSONAL:
            continue
        spec = Spec(say("BF-APP-TOTAL", column=entry.name), entry.meaning, TOTAL, proposal.table, add=(proposal.column,),
                    unit=entry.unit if entry.unit in UNITS else NUMBER, source=APP)
        out.append(with_totals_left_out(spec, layer, total_words, values))
    return out


def _sides(node: ast.AST) -> tuple[list[str], list[str]] | None:
    """(names added, names taken off) of a written sum; None = it is more than adding and taking off names."""
    if isinstance(node, ast.Name):
        return [node.id], []
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, (ast.Add, ast.Sub)):
        return None
    left, right = _sides(node.left), _sides(node.right)
    if left is None or right is None:
        return None
    add, subtract = (right[0], right[1]) if isinstance(node.op, ast.Add) else (right[1], right[0])
    return left[0] + add, left[1] + subtract


def _is_share(table: str, top: tuple[list[str], list[str]], bottom: tuple[list[str], list[str]], read: Read) -> bool:
    """True when on every line of the data the upper side is a part of the lower one: then the result is a percentage."""

    def side(found: tuple[list[str], list[str]]) -> str:
        return " + ".join(f'"{c}"' for c in found[0]) + "".join(f' - "{c}"' for c in found[1])

    statement = 'SELECT COUNT(*), SUM(({0}) < 0 OR ({0}) > ({1})) FROM "{2}"'.format(
        side(top), side(bottom), table.replace(".", '"."'))
    try:
        _, rows = read(statement)
    except sqlite3.Error:
        return False
    return bool(rows and rows[0][0] and rows[0][1] == 0)


def written_figures(layer: Layer, documents: Sequence[tuple[str, str]], total_words: Sequence[str],
                    values: Callable[[str, str], Sequence[str]], read: Read | None = None) -> list[Spec]:
    """The figures an uploaded document writes as "name = formula of column names": the company's own definition, read by
    the code itself, so it does not depend on the AI proposing it. A line in any other form is left to the AI."""
    out = []
    for title, text in documents:
        for line in text.splitlines():
            line = " ".join(line.split()).strip("-* ")
            left, sign, right = line.partition("=")
            if not sign or left.endswith(("<", ">", "!")) or right.startswith("="):
                continue
            name = " ".join(re.sub(r"\([^)]*\)", " ", re.split(r"[.;:]\s", left)[-1]).split()).strip(" :")
            name = name[:1].upper() + name[1:]
            cut = re.split(r"[,;]|\.(?:\s|$)", right, maxsplit=1)
            try:
                tree = ast.parse(cut[0].strip(), mode="eval").body
            except (SyntaxError, ValueError, RecursionError):
                continue
            ratio = isinstance(tree, ast.BinOp) and isinstance(tree.op, ast.Div)
            top = _sides(tree.left if ratio else tree)
            bottom = _sides(tree.right) if ratio else ([], [])
            if not name or top is None or bottom is None:
                continue
            used = [c.casefold() for side in (top, bottom) for part in side for c in part]
            homes = [t for t in layer.table_names() if set(used) <= {c.casefold() for c in layer.columns.get(t, {})}]
            for table in homes:
                own = {c.casefold(): c for c in layer.columns[table]}
                up, down = (([own[c.casefold()] for c in side[0]], [own[c.casefold()] for c in side[1]])
                            for side in (top, bottom))
                units = [{u for u in (layer.column(table, c).unit for c in (*side[0], *side[1])) if u}
                         for side in (up, down)]
                written = re.findall(r"[a-z]+", " ".join(cut[1:]).casefold())
                if "%" in line or (ratio and not any(units) and read is not None and _is_share(table, up, down, read)):
                    unit = PERCENT
                elif len(units[0]) == 1 and next(iter(units[0])) in UNITS:
                    unit = next(iter(units[0]))
                else:
                    unit = next((w for w in written if w in UNITS and w not in (NUMBER, PERCENT)), NUMBER)
                spec = Spec(name, line, RATIO if ratio else TOTAL, table, tuple(up[0]), tuple(up[1]), tuple(down[0]),
                            tuple(down[1]), unit, quoted=line,
                            # two tables hold these columns: the document does not say which one, so the admin is asked
                            source=_DOCUMENT + title if len(homes) == 1 else APP)
                out.append(with_totals_left_out(spec, layer, total_words, values))
    return out


def counted_things(layer: Layer, say: Say) -> list[Spec]:
    """"How many X" for every list whose lines carry their own number; the admin says whether one line is one X."""
    return [Spec(say("BF-APP-ROWS", one=layer.one(t)), say("BF-APP-ROWS-MEANS", one=layer.one(t)), ROWS, t, source=APP)
            for t in layer.table_names() if layer.own_key(t)]


def merge(records: Sequence[Record], specs: Sequence[Spec]) -> list[Record]:
    """Stored figures stay as they are; a new calculation is added once; a proposal with a document behind it, or from the
    AI, replaces the app's own words for the same calculation."""
    out = {r.ident: r for r in records}
    rank = {name: order for order, name in enumerate((APP, AI, ADMIN))}
    for spec in specs:
        old = out.get(spec.ident)
        if old is None:
            out[spec.ident] = Record(spec.ident, spec)
        elif old.state == WAITING and rank.get(spec.source, 2) > rank.get(old.spec.source, 2):
            out[spec.ident] = dataclasses.replace(old, spec=spec)
    return list(out.values())


def propose(build: Any, documents: Sequence[tuple[str, str]], ask: Callable[[str, Mapping[str, Any], str], Any],
            say: Say, *, limits: Mapping[str, Any], total_words: Sequence[str],
            values: Callable[[str, str], Sequence[str]], done: Callable[[int, int], None] = lambda *a: None,
            read: Read | None = None) -> list[Spec]:
    """One call of the chosen AI per list that holds something to count. `ask(system name, schema, text)` -> the reply."""
    layer = Layer(build, read)
    inputs = []
    for table in layer.table_names():
        lines = definition_lines(documents, layer, table, int(limits["max_definition_chars"]))
        sent = table_input(layer, table, values, int(limits["sample_values"]), lines)
        if sent is not None:
            inputs.append((table, sent))
    specs = (written_figures(layer, documents, total_words, values, read) + app_figures(layer, say, total_words, values)
             + counted_things(layer, say))
    for place, (table, sent) in enumerate(inputs):
        done(place, len(inputs))
        columns = [c["name"] for c in sent["columns"]]
        schema = reply_schema(columns, layer.date_columns(table), bool(layer.own_key(table)), limits)
        reply = ask(table, schema, json.dumps(sent, ensure_ascii=False, default=str))
        specs += from_reply(reply, layer, table, documents, total_words, values)
    done(len(inputs), len(inputs))
    return without_noise(specs, layer, documents)


def without_noise(specs: Sequence[Spec], layer: Layer, documents: Sequence[tuple[str, str]]) -> list[Spec]:
    """Of what the AI and the app made up themselves. A count of different values stays only for a column a written company
    definition names, or for the number of a thing that is counted. Where the company wrote definitions down, a total of
    a column none of them uses is seldom needed."""
    columns = {c.casefold() for found in layer.columns.values() for c in found}
    written = {word.casefold() for _name, text in documents for line in text.splitlines() if "=" in line
               for word in re.findall(r"[A-Za-z0-9_]+", line)} & columns
    keys = {layer.own_key(t) for t in layer.table_names()} - {""}
    out = []
    for spec in specs:
        if spec.source in (AI, APP) and spec.kind == DIFFERENT:
            if not spec.add or (spec.add[0].casefold() not in written and spec.add[0] not in keys):
                continue
        if spec.source in (AI, APP) and spec.kind == TOTAL and written:
            if not written & {c.casefold() for c in spec.columns}:
                spec = dataclasses.replace(spec, seldom=True)
        out.append(spec)
    return out


# ------------------------------------------------------------------------------------------------ storing and reading

def records_from(confirmations: Sequence[am.Confirmation]) -> list[Record]:
    out = []
    for c in confirmations:
        if c.kind != Q_FIGURE or not c.words:
            continue
        try:
            data = json.loads(c.words[0])
            out.append(Record(c.subject, Spec.read(data["spec"]), c.choice, int(data["version"]),
                              tuple((str(a), str(b)) for a, b in data.get("marks") or ()), c.by, c.at))
        except (ValueError, KeyError, TypeError):
            continue  # a damaged record is no figure
    return sorted(out, key=lambda r: r.ident)


def confirmations_of(records: Sequence[Record], build: Any, *, by: str, now: dt.datetime | None = None,
                     read: Read | None = None) -> list[am.Confirmation]:
    """The decisions as the store keeps them. A yes to a figure is a yes to that figure only: no column is opened for adding
    up elsewhere, where the figure's fixed exclusions would not hold (`model_for` opens them for its own calculation)."""
    layer = Layer(build, read)
    at = (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds")
    out: dict[str, am.Confirmation] = {}
    for record in records:
        spec = record.spec
        marks = _marks(spec, layer) if record.state == APPROVED else record.marks
        body = json.dumps({"spec": spec.record(), "version": record.version, "marks": marks}, ensure_ascii=False)
        out[record.ident] = am.Confirmation(Q_FIGURE, record.ident, record.state, table=spec.table, name=spec.name,
                                            words=(body,), by=by, at=at)
    return list(out.values())


def decide(records: Sequence[Record], ident: str, state: str) -> list[Record]:
    """The record with the admin's tick or cross; a changed decision is a new version."""
    return [dataclasses.replace(r, state=state, version=r.version + (r.state == APPROVED)) for r in records if r.ident == ident]


def stored_records(store: Any) -> list[Record]:
    from autorag.engine import knowledge_build as kb  # late: the build module imports the answer model

    generation = store.active_generation()
    if generation is None:
        return []
    with store.reader_for(generation) as reader:
        return records_from(kb.confirmations_from_items(reader.read_items()))


def _path(place: str) -> str:
    """"table.column" of the layer as the rights name it: "schema.table/column" of the source."""
    table, _, column = place.rpartition(".")
    return f"{table if '.' in table else 'main.' + table}/{column}"


def figures_for(knowledge: Any, principal: str, say: Say) -> list[ApprovedFigure]:
    """THE public function: the confirmed figures this person may use, checked against the layer as it is now.
    `knowledge`: app_main.AdminKnowledge. A figure with one column the person may not see is not handed out."""
    records = [r for r in stored_records(knowledge.store) if r.state == APPROVED]
    if not records:
        return []
    build = knowledge._build()  # noqa: SLF001 - the one reader of the stored layer
    out = []
    read = reader(knowledge.store.gen_dir(knowledge.store.active_generation()) / "topic.sqlite")
    for figure in compile_figures(build, records, say, read=read):
        paths = [_path(place) for place in figure.dependencies]
        if figure.state == APPROVED and paths and all(knowledge._may_see(principal, p) for p in paths):  # noqa: SLF001
            seen = tuple(n for n in figure.number_ids
                         if knowledge._may_see(principal, _path(n)))  # noqa: SLF001
            out.append(dataclasses.replace(figure, number_ids=seen))
    return out


# ------------------------------------------------------------------------------------------------ the layer's own file

def reader(path: Path) -> Read:
    """One read-only statement on the layer's data file."""

    def read(statement: str) -> tuple[list[str], list[tuple]]:
        with contextlib.closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)) as db:
            cursor = db.execute(statement)
            return [d[0] for d in cursor.description], cursor.fetchall()

    return read


def values_of(read: Read) -> Callable[[str, str], list[str]]:
    """The different values a column holds (the first thousand), as text."""
    held: dict[tuple[str, str], list[str]] = {}

    def values(table: str, column: str) -> list[str]:
        if (table, column) not in held:
            quoted = table.replace(".", '"."')
            try:
                _, rows = read(f'SELECT DISTINCT "{column}" FROM "{quoted}" WHERE "{column}" IS NOT NULL')
            except sqlite3.Error:
                rows = []
            held[(table, column)] = [str(r[0]) for r in rows]
        return held[(table, column)]

    return values


def documents_of(packages: Sequence[Any]) -> list[tuple[str, str]]:
    """(title, text) of every document the Build read."""
    out: dict[str, list[str]] = {}
    for package in packages:
        if package.payload_kind == "TEXT":
            out.setdefault(str(package.payload.title), []).extend(str(s.text) for s in package.payload.spans)
    return [(name, "\n".join(parts)) for name, parts in out.items()]


# ------------------------------------------------------------------------------------------------ the AI's proposals

_LOG = logging.getLogger(__name__)
_RUNNING: dict[str, threading.Thread] = {}
_LOCK = threading.Lock()


def read_proposed(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def write_proposed(path: Path, data: Mapping[str, Any]) -> None:
    work = Path(str(path) + ".new")
    work.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(work, path)


def proposed_records(path: Path) -> list[Record]:
    out = []
    for data in read_proposed(path).get("figures") or ():
        with contextlib.suppress(KeyError, TypeError, ValueError):
            out.append(Record(str(data["ident"]), Spec.read(data["spec"])))
    return out


def listed(store: Any, path: Path) -> list[Record]:
    """What the page lists: the admin's decisions as the layer holds them, then the proposals not decided yet."""
    stored = stored_records(store)
    known = {r.ident for r in stored}
    return stored + [r for r in proposed_records(path) if r.ident not in known]


def save_proposals(path: Path, mark: str, state: str, specs: Sequence[Spec], done: int, total: int) -> None:
    records = merge([], specs)
    write_proposed(path, {"mark": mark, "state": state, "done": done, "total": total,
                          "figures": [{"ident": r.ident, "spec": r.spec.record()} for r in records]})


def ensure_proposals(path: Path, mark: str, work: Callable[[], None]) -> dict[str, Any]:
    """Starts the proposing for this layer in the background once; returns the state as the page shows it."""
    found = read_proposed(path)
    with _LOCK:
        running = _RUNNING.get(str(path))
        alive = running is not None and running.is_alive()
        if not alive and (found.get("mark") != mark or found.get("state") == "running"):  # new layer, or broken off
            save_proposals(path, mark, "running", (), 0, 0)
            thread = threading.Thread(target=work, name="business-figures", daemon=True)
            _RUNNING[str(path)] = thread
            thread.start()
            found = read_proposed(path)
    return found


def propose_to_file(path: Path, mark: str, build: Any, documents: Sequence[tuple[str, str]], ai: Any, say: Say, *,
                    system: str, limits: Mapping[str, Any], total_words: Sequence[str], read: Read) -> None:
    """The whole round. The AI asks one list at a time and gives way to people's questions; a list it does not answer is
    left out and the round says so."""
    seconds = float(limits["seconds_per_list"])
    found: list[Spec] = []
    unanswered = 0
    progress = {"done": 0, "total": 0}

    def ask(table: str, schema: Mapping[str, Any], text: str) -> Any:
        nonlocal unanswered
        until = time.monotonic() + seconds
        pause = float(limits["pause_seconds"])
        failed = False
        while time.monotonic() < until:
            if ai is not None and ai.ready_adapter() is not None:
                # the admin waits for this list on a page that reloads itself: the same as "Learn now", or every look at
                # the page would keep the AI quiet; a person's question still stops the call and is answered first
                getattr(ai, "learn_at_once", lambda: None)()
                began, gave_way = time.monotonic(), getattr(ai, "gave_way", 0)
                reply = ai.learn_form(text, system_prompt=system, schema=schema, think=False, seconds=seconds,
                                      max_tokens=int(limits["max_reply_tokens"]))
                if reply is not None:
                    _LOG.info("business_figures_reply list=%s", table)
                    return reply
                if getattr(ai, "gave_way", 0) == gave_way and time.monotonic() - began > pause:
                    if failed:  # asked twice and nothing usable; a busy line is refused at once and not counted
                        break
                    failed = True
            time.sleep(pause)
        unanswered += 1
        _LOG.warning("business_figures_no_reply list=%s", table)
        return None

    def done(at: int, total: int) -> None:
        progress.update(done=at, total=total)
        save_proposals(path, mark, "running", app_figures(Layer(build), say, total_words, values_of(read)), at, total)

    try:
        found = propose(build, documents, ask, say, limits=limits, total_words=total_words, values=values_of(read),
                        done=done, read=read)
        state = "partly" if unanswered else "done"
    except Exception:  # noqa: BLE001 - the page says it did not work; the app's own figures stay
        _LOG.warning("business_figures_failed", exc_info=True)
        found, state = app_figures(Layer(build), say, total_words, values_of(read)), "failed"
    save_proposals(path, mark, state, found, progress["done"], progress["total"])
