"""A compiled figure plan (`figure_choice`) calculated by the app's one guarded path.

There is no second calculation engine here. A side of the plan is a `catalogue.Prepared` of the confirmed figure's own
metric (the certified planner, `metric_builder.build`, writes its statement), run by `AnswerEngine._calculate_one`: rights,
stale data, row rules, partial data, release and audit as for every other figure. What a plan needs more than one of these
(a comparison, and a ratio read from the source) is added up side by side first and only then divided."""

from __future__ import annotations

import dataclasses
import datetime as _dt
import hashlib
import json
import types
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Sequence

from autorag.engine import answer_engine as ae
from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import business_figures as bf
from autorag.engine import catalogue as cg
from autorag.engine import figure_choice as fc
from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import shapes
from autorag.engine import shown_units
from autorag.engine.config import get_message

_DECIMAL = "DECIMAL(18,{})"  # as `catalogue.prepare` types a column kept as a whole number with decimals
_NUMBER_DIMENSION = "figure_number_{}"


def binding_of(engine: ae.AnswerEngine, today: Any = None) -> fc.LayerBinding:
    """The state a choice is made on, as it is now."""
    catalogue = engine.catalogue_now()
    records = sorted((r.ident, r.version, r.state) for r in bf.stored_records(engine._store))  # noqa: SLF001
    numbers = {e.id: fc.Column(e.table, e.column, True) for e in catalogue.entries
               if e.kind == gm.COLUMN and str(e.column_type).split("(")[0].strip().lower() in mg._NUMERIC_TYPES  # noqa: SLF001
               and e.role not in (gm.R_ID, gm.R_LINK, gm.R_DATE, gm.R_PERSONAL)}
    keys = {}
    tables = {t.name: t for t in catalogue.model.tables}
    columns = {e.id: e for e in catalogue.entries if e.kind == gm.COLUMN}
    for d in catalogue.model.dimensions:
        grain = tables[d.table].grain if d.table in tables else ()
        if len(grain) == 1 and grain[0] != d.column and (own := columns.get(f"{d.table}.{grain[0]}")) is not None:
            kind = str(own.column_type).split("(")[0].strip().lower()
            keys[d.id] = fc.Column(d.table, grain[0], kind in mg._NUMERIC_TYPES)  # noqa: SLF001
    dated = frozenset(t.name for t in catalogue.model.tables
                      if not t.time_column and cg._parent_date(catalogue, t) is not None)  # noqa: SLF001
    return fc.LayerBinding(
        catalogue.source_id, engine._store.active_generation(), str(catalogue.read_at or ""),  # noqa: SLF001
        hashlib.sha256(json.dumps(records).encode("utf-8")).hexdigest(), today or engine._today(),  # noqa: SLF001
        {d.id: fc.Column(d.table, d.column) for d in catalogue.model.dimensions}, numbers, dated, keys)


@dataclass(frozen=True)
class _Prepared(cg.Prepared):
    """A confirmed figure as the guarded path reads it (see `Prepared`)."""

    figure: Any = None  # business_figures.Spec
    several: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (dimension, "=" | "!=", stored values asked)
    numbers: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (dimension, comparison, numbers as stored)
    measured: tuple[tuple[str, str], ...] = ()  # (measure id, its words) whose values must be there in every month asked
    places: tuple[tuple[str, str, int], ...] = ()  # (table, column, decimals) of columns kept as whole numbers
    walk: bool = False  # asked for each day, month or year, or for the first and last day with data
    texts: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (dimension, comparison, a thing's own code as stored)
    day_list: bool = False  # only the days with data are asked (`_Run.data_days`)
    filled: tuple[str, ...] = ()  # columns a line needs a value of, when read from the source
    fixed: frozenset[tuple[str, str]] = frozenset()  # (dimension, value) of the figure's own exclusions

    @property
    def asked(self) -> tuple[str, ...]:
        return tuple(value for _, _, values in self.several for value in values)

    @property
    def composite(self) -> bool:
        """More than one plain sum of one column: the source statement of the live switch cannot say it."""
        return self.figure.kind == bf.RATIO or len(self.figure.columns) > 1 or bool(self.spec.where)

    @property
    def shown_filters(self) -> tuple[tuple[str, str], ...]:
        return tuple((d, cg.shown(", ".join(v), op)) for d, op, v in (*self.several, *self.numbers, *self.texts))

    @property
    def key(self) -> str:
        return json.dumps([super().key, self.spec.formula, self.spec.where, self.several, self.numbers, self.texts,
                           self.day_list, self.filled], ensure_ascii=False)

    def extend(self, catalogue: Any) -> Any:
        """The catalogue of this one answer: the figure's columns open for adding up (`business_figures.model_for`)."""
        opened = bf.model_for(types.SimpleNamespace(model=catalogue.model, entries=catalogue.entries), (self.figure,))
        places = {(table, column): number for table, column, number in self.places}
        measures = tuple(replace(m, column_type=_DECIMAL.format(places[(m.table, m.column)]))
                         if (m.table, m.column) in places else m for m in opened.measures)
        tables = opened.tables
        if self.dated is not None:
            tables = tuple(self.dated if t.name == self.dated.name else t for t in tables)
        model = replace(opened, tables=tables, measures=measures, dimensions=(*opened.dimensions, *self.extra))
        return replace(catalogue, metrics=(*catalogue.metrics, self.spec), model=model)


class _No(Exception):
    def __init__(self, answer: ae.Answer) -> None:
        self.answer = answer


def _no(message_id: str) -> _No:
    return _No(ae.Answer(ar.REFUSAL, message_id=message_id, message=get_message(message_id)))


@dataclass(frozen=True)
class _Side:
    """The rows of one side: labels, value and which thing each is about."""

    answer: ae.Answer
    rows: tuple[tuple[tuple[str, ...], Any], ...]
    who: tuple[Any, ...]
    places: int | None = None


class _Run:
    def __init__(self, engine: ae.AnswerEngine, plan: fc.FigurePlan, principal_id: str) -> None:
        self.engine, self.plan, self.principal = engine, plan, principal_id
        self.periods: dict[fc.Operand, str] = {}  # the days each side was calculated over, both ends inside
        self.gaps: list[ae.AnswerNote] = []  # "data on n of m days", for each side that misses some
        self.incomplete: list[str] = []  # why a statement about these numbers can not be checked
        self.verdict: ae.AnswerNote | None = None

    @property
    def live(self) -> bool:
        """The admin's switch: figures read from the source (as `AnswerEngine` decides it)."""
        return self.engine.live is not None and self.engine.live.mode() == "live" \
            and self.engine.catalogue_now().topic is not None

    @staticmethod
    def added_alone(spec: bf.Spec) -> bool:
        """The source statement adds up one column: more than that is read column by column."""
        return spec.kind == bf.RATIO or len(spec.columns) > 1 or bool(spec.leave_out)

    # -------------------------------------------------------------------------------------------- one figure, prepared
    def prepared(self, operand: fc.Operand, spec: bf.Spec, metric: mb.MetricSpec, ranged: bool = False) -> _Prepared:
        engine, binding = self.engine, self.plan.binding
        catalogue = engine.catalogue_now()
        entries = cg.entries_by_id(catalogue)
        if any(getattr(entries.get(f"{spec.table}.{c}"), "role", "") == gm.R_STOCK for c in spec.columns):
            raise _no(fc.STOCK)
        column = f"{spec.table}.{spec.add[0]}" if spec.add else ""
        operation = {bf.ROWS: gm.ROWS, bf.DIFFERENT: gm.DIFFERENT, bf.AVERAGE: gm.OP_AVG}.get(spec.kind, gm.OP_SUM)
        if spec.kind == bf.ROWS:
            column = spec.table
        dims = binding.dimensions
        split = tuple(f"{dims[d].table}.{dims[d].column}" for d in operand.splits if d not in fc.TIME_SPLITS)
        asked = cg.Plan(operation, column, split=split, date_column=f"{spec.table}.{spec.date}" if spec.date else "",
                        days=operand.period)
        # rights first: without them nothing about the figure's columns is said
        conditions = [fc.column_of(binding, c.dimension) for c in operand.conditions]
        if any(found is None for found in conditions):
            raise _no(fc.STALE)
        used = tuple(dict.fromkeys([*((spec.table, c) for c in (*spec.columns, *(c for c, _ in spec.leave_out))),
                                    *((c.table, c.column) for c in conditions)]))
        paths = [f"{path}/{c}" for table, c in used for path in mb.table_paths((table,), catalogue.source_id)]
        if paths and not engine._gate.check(self.principal, tuple(paths)).allowed:  # noqa: SLF001
            raise cg.Refused(cg.UNKNOWN, name=operand.figure.name)
        engine._plan_rights(catalogue, asked, self.principal)  # noqa: SLF001
        if catalogue.topic is not None:
            catalogue.topic.refuse_private(asked)
        base = cg.prepare(catalogue, asked, operation_words=operation)
        if base.operation != operation:  # rows that would be multiplied through a link table: another figure than asked
            raise _no(fc.BAD_SPLIT)
        shapes.proven(engine, catalogue, base, self.principal)
        if catalogue.topic is not None:
            catalogue.topic.require(base, self.covered(catalogue.topic, spec.table, engine._ending_today(operand.period)))  # noqa: SLF001
        walk = ranged or bool(set(operand.splits) & set(fc.TIME_SPLITS))
        if (operand.period or walk) and not base.time_column:
            base = self.dated_by_parent(catalogue, base, spec.table)

        scales = catalogue.topic.scales if catalogue.topic is not None else {}
        places = tuple((spec.table, c, scales[(spec.table, c)]) for c in spec.columns
                       if operation not in (gm.ROWS, gm.DIFFERENT) and scales.get((spec.table, c)))
        several, numbers, texts, extra, literal = [], [], [], list(base.extra), {}
        for at, (condition, found) in enumerate(zip(operand.conditions, conditions)):
            key = condition.dimension.startswith(fc.KEY)
            if not key and condition.dimension not in binding.numbers:
                several.append((condition.dimension, "=" if condition.op == fc.IN else "!=", condition.values))
                literal[condition.dimension] = ("", False)  # looked up among the stored values by `_plan_filters`
                continue
            name = _NUMBER_DIMENSION.format(at)
            extra.append(mg.Dimension(name, found.table, found.column, entries[f"{found.table}.{found.column}"].column_type))
            op = {fc.IN: "=", fc.NOT_IN: "!="}.get(condition.op, condition.op)
            if key and not found.number:
                texts.append((name, op, tuple(str(v) for v in condition.values)))
                literal[name] = ("", False)
                continue
            # the layer keeps decimals as whole numbers (the switch "live" takes that back: `_live_conditions`)
            places_of = scales.get((found.table, found.column), 0)
            numbers.append((name, op, tuple(format(Decimal(v).scaleb(places_of), "f") for v in condition.values)))
            literal[name] = ("", True)
        opened = bf.model_for(types.SimpleNamespace(model=catalogue.model, entries=catalogue.entries), (spec,))
        measures = tuple(replace(m, column_type=_DECIMAL.format(p)) if p else m for m, p in (
            (m, dict(((t, c), n) for t, c, n in places).get((m.table, m.column))) for m in opened.measures
            if m.table == spec.table and m.column in spec.columns))
        values = {f.name: getattr(base, f.name) for f in dataclasses.fields(cg.Prepared)}
        values.update(
            name=operand.figure.name, spec=metric, measures=measures or base.measures, filters=(), literal=literal,
            compare={}, extra=tuple(extra), automatic=False, text=False,
            columns=tuple(dict.fromkeys((*base.columns, *used))))
        measured = tuple((bf.measure_id(spec.table, c), gm.spoken(c)) for c in spec.columns) \
            if spec.kind in (bf.TOTAL, bf.RATIO, bf.AVERAGE) else ()
        return _Prepared(**values, figure=spec, several=tuple(several), numbers=tuple(numbers), places=places, walk=walk,
                         measured=measured, texts=tuple(texts),
                         fixed=frozenset((c.dimension, v) for c in operand.conditions if c.fixed for v in c.values))

    @staticmethod
    def covered(topic: Any, table: str, period: Any) -> Any:
        """A period that reaches over the first or last day the list covers is answered for the days it has, and the
        answer says how many those are (`coverage`); a hole inside the list stays a hole and is refused by its reason."""
        facts = topic.of(table) if period is not None else None
        spans = facts.ready.proven.get(facts.ready.date_column_id) if facts is not None else None
        if not spans:
            return period
        start, end = max(period[0], min(s for s, _ in spans)), min(period[1], max(e for _, e in spans))
        if start >= end:
            raise _no(ae.MSG_NO_DATA)
        return start, end

    @staticmethod
    def dated_by_parent(catalogue: Any, base: cg.Prepared, name: str) -> cg.Prepared:
        """A split over time of lines without a date of their own: `prepare` looks for the line they belong to only when it
        is given the time itself."""
        own = next((t for t in catalogue.model.tables if t.name == name), None)
        dated = cg._parent_date(catalogue, own) if own is not None else None  # noqa: SLF001
        if dated is None:
            raise _no(fc.NO_DATE)
        via = dated.date_via
        columns = (*base.columns, (name, via[0]), (via[1], via[2]), (via[1], via[3]))
        return replace(base, dated=dated, time_column=mg.ROW_DATE, columns=tuple(dict.fromkeys(columns)))

    # -------------------------------------------------------------------------------------------- one side of the plan
    def side(self, operand: fc.Operand, top: int = 0) -> _Side:
        spec = operand.figure.spec
        self.same_name(operand)
        if self.live and self.added_alone(spec):
            side = self.added_up(operand, top)
        else:
            side = self.calculated(operand, spec, operand.figure.metric, top)
        if side.answer.message_id:
            if self.live and side.answer.message_id == ae.MSG_NO_DATA:
                self.coverage(operand)  # lines without a value are not "no data": refused by that reason, as on the layer
            return side
        walk = bool(set(operand.splits) & set(fc.TIME_SPLITS))
        if operand.period is None:
            asked = get_message(ae._ALL_DATES)  # noqa: SLF001
        else:
            asked = f"{operand.period[0].isoformat()} - {(operand.period[1] - _dt.timedelta(days=1)).isoformat()}"
        lines = side.answer.source_lines
        # one calculation says the days its query applied; a walk's last source line knows only its own last piece
        self.periods[operand] = asked if walk or not (lines and lines[0].period) else lines[0].period
        if walk:
            lines = tuple(dict.fromkeys(replace(line, period=asked) for line in lines))
            side = replace(side, answer=replace(side.answer, source_lines=lines))
        self.coverage(operand)
        return side

    # -------------------------------------------------------------------------------------- what each number says of itself
    def unit(self, spec: bf.Spec) -> str:
        """The figure's confirmed unit; a count says what it counts; never a guessed one."""
        if spec.unit != bf.NUMBER:
            return "%" if spec.unit == bf.PERCENT else spec.unit
        if spec.kind in (bf.ROWS, bf.DIFFERENT):
            return get_message("FIG-UNIT-ROWS" if spec.kind == bf.ROWS else "FIG-UNIT-DIFFERENT")
        units = getattr(self.engine.catalogue_now().topic, "units", {})
        return shown_units.same(units.get((spec.table, c), "") for c in spec.columns) or get_message("FIG-UNIT-NUMBER")

    def claims(self) -> list[ae.AnswerNote]:
        """One per number. A share (a part of the same figure and days as its whole) is one number: it says the
        condition of its upper part and the per cent, never "no filters"."""
        part, whole = self.plan.primary, self.plan.other
        if self.plan.operation == fc.PERCENT_OF and whole is not None \
                and (part.figure.id, part.period) == (whole.figure.id, whole.period) \
                and set(whole.conditions) <= set(part.conditions):
            return [self.claim(part, unit="%")]
        return [self.claim(o) for o in self.plan.operands]

    def claim(self, operand: fc.Operand, unit: str = "") -> ae.AnswerNote:
        """Figure, days, filters, split, unit and layer version of one side: as data and as one sentence."""
        binding, clean = self.plan.binding, self.engine._clean  # noqa: SLF001
        said = []
        for name, op, values in (*((c.dimension, c.op, c.values) for c in operand.conditions), *operand.fixed_scope):
            column = fc.column_of(binding, name)
            word = gm.spoken(column.column if column else name.rpartition(".")[2])
            value = ", ".join(str(v) for v in values)
            op = {fc.IN: "=", fc.NOT_IN: "!="}.get(op, op)
            said.append(get_message("UI-SOURCE-FILTER-IS", name=word, value=value) if op == "="
                        else f"{word} {cg.shown(value, op)}")
        split = ", ".join(s if s in fc.TIME_SPLITS else gm.spoken(binding.dimensions[s].column) for s in operand.splits)
        values = (("figure_id", operand.figure.id), ("figure", operand.figure.name), ("period", self.periods[operand]),
                  ("filters", "; ".join(said) or get_message(ae._NO_FILTERS)),  # noqa: SLF001
                  ("split", split or get_message("FIG-NONE")), ("unit", unit or self.unit(operand.figure.spec)),
                  ("version", str(binding.generation if binding.generation is not None else binding.data_revision)))
        # the app's own id of the confirmed figure is no stored value: not cleaned like one
        return ae.AnswerNote("claim", tuple((key, value if key == "figure_id" else clean(value)) for key, value in values),
                             "FIG-CLAIM")

    def claimed(self, side: _Side) -> _Side:
        notes = [*side.answer.answer_notes, *self.claims(), *self.gaps]
        if self.verdict is not None:
            notes.append(self.verdict)
        if self.plan.operation in (fc.DIFFERENCE, fc.CHANGE, fc.PERCENT_OF):
            unit = self.unit(self.plan.primary.figure.spec) if self.plan.operation == fc.DIFFERENCE else "%"
            notes.append(ae.AnswerNote("claim_result", (
                ("operation", get_message("FIG-OP-" + self.plan.operation.upper().replace("_", "-"))), ("unit", unit)),
                "FIG-CLAIM-RESULT"))
        return replace(side, answer=replace(side.answer, answer_notes=tuple(notes),
                                            note_texts=ae.note_sentences(tuple(notes))))

    def calculated(self, operand: fc.Operand, spec: bf.Spec, metric: mb.MetricSpec, top: int = 0,
                   check_zero: bool = True) -> _Side:
        engine = self.engine
        prepared = self.prepared(operand, spec, metric)
        prepared = replace(prepared, plan=replace(prepared.plan, top=top, low=self.plan.low))
        time = next((s for s in operand.splits if s in fc.TIME_SPLITS), "")

        def lower_is_zero(period: Any) -> ae.Answer | None:
            if not check_zero or spec.kind != bf.RATIO:
                return None
            return self.zero(replace(operand, period=period, splits=tuple(s for s in operand.splits if s != time)))

        places = self.places(operand, [m.column_type for m in prepared.measures])
        if time:
            try:
                found = engine._over_time(prepared, self.principal, time, operand.splits.index(time), lower_is_zero)  # noqa: SLF001
            except _No as no:
                return _Side(no.answer, (), ())
            return _Side(found.answer, found.rows, found.who, places)
        out, call = engine._calculate_one(prepared, self.principal, prepared.plan.period())  # noqa: SLF001
        if out.message_id:
            if out.message_id == ae.MSG_NO_DATA:
                out = lower_is_zero(operand.period) or out
            return _Side(out, (), ())
        return _Side(out, tuple(call.rows), tuple(call.who), places)

    def column_sum(self, operand: fc.Operand, column: str) -> _Side:
        """One column of the figure added up under the same scope, the fixed exclusions as conditions."""
        spec = operand.figure.spec
        leg = replace(spec, kind=bf.TOTAL, add=(column,), subtract=(), over_add=(), over_subtract=(), leave_out=())
        metric = replace(operand.figure.metric, formula=f"SUM({bf.measure_id(spec.table, column)})", where=None, unit="")
        return self.calculated(self.without(operand), leg, metric, check_zero=False)

    def without(self, operand: fc.Operand) -> fc.Operand:
        """The figure's fixed exclusions as conditions of the question."""
        spec, dims = operand.figure.spec, self.plan.binding.dimensions
        left = []
        for column, value in spec.leave_out:
            name = next((d for d, c in dims.items() if (c.table, c.column) == (spec.table, column)), None)
            if name is None:
                raise _no(fc.STALE)
            left.append(fc.Condition(name, fc.NOT_IN, (value,), fixed=True))
        return replace(operand, conditions=(*operand.conditions, *left))

    def zero(self, operand: fc.Operand) -> ae.Answer | None:
        """A ratio without a number: the true reason when rows are there and the lower side adds up to nothing."""
        spec = operand.figure.spec
        totals: dict[Any, Decimal] = {}
        for column, sign in (*((c, 1) for c in spec.over_add), *((c, -1) for c in spec.over_subtract)):
            side = self.column_sum(operand, column)
            if side.answer.message_id:
                return None
            for thing, (_, value) in zip(side.who, side.rows):
                if ae._is_number(value):  # noqa: SLF001
                    totals[thing.match] = totals.get(thing.match, Decimal()) + sign * av.exact_number(value)
        if any(total == 0 for total in totals.values()):
            return _no(fc.ZERO).answer
        return None

    def added_up(self, operand: fc.Operand, top: int) -> _Side:
        """Read from the source: every column is one sum of its own; the sides are added up first and then divided."""
        spec = operand.figure.spec
        if spec.kind not in (bf.TOTAL, bf.RATIO):  # one calculation, the exclusions as conditions
            metric = replace(operand.figure.metric, where=None)
            return self.calculated(self.without(operand), replace(spec, leave_out=()), metric, top)
        sides = {column: self.column_sum(operand, column) for column in spec.columns}
        for side in sides.values():
            if side.answer.message_id:
                return side
        first = sides[spec.columns[0]]
        values = {column: {t.match: v for t, (_, v) in zip(side.who, side.rows)} for column, side in sides.items()}
        if any(set(found) != set(values[spec.columns[0]]) for found in values.values()):
            raise _no(fc.SCOPE)
        rows = []
        for thing, (labels, _) in zip(first.who, first.rows):
            def total(add: Sequence[str], subtract: Sequence[str]) -> Decimal:
                found = [(values[c][thing.match], 1) for c in add] + [(values[c][thing.match], -1) for c in subtract]
                if not all(ae._is_number(v) for v, _ in found):  # noqa: SLF001
                    raise _no(ae.MSG_NO_DATA)
                return sum((sign * av.exact_number(v) for v, sign in found), Decimal())

            value = total(spec.add, spec.subtract)
            if spec.kind == bf.RATIO:
                lower = total(spec.over_add, spec.over_subtract)
                if lower == 0:
                    raise _no(fc.ZERO)
                value = (value * (100 if spec.unit == bf.PERCENT else 1)) / lower
            rows.append((labels, value))
        kept = ae.cg_top(list(zip(rows, first.who)), top, lambda pair: pair[0][1], self.plan.low)
        places = first.places if spec.kind == bf.TOTAL else self.places(operand, [])
        out = self.joined(list(sides.values()), [row for row, _ in kept], places)
        return _Side(out, tuple(row for row, _ in kept), tuple(who for _, who in kept), places)

    def data_days(self, operand: fc.Operand) -> tuple[int, Any, Any, int, frozenset[str]]:
        """(days with a value of every column the figure adds up, first and last day with a line, lines without such a
        value, months that have lines and not one value: read from the source only) of one side, inside its period. Read
        under the same guards as the number."""
        spec, metric, side = operand.figure.spec, operand.figure.metric, replace(operand, splits=())
        columns = spec.columns if spec.kind in (bf.TOTAL, bf.RATIO, bf.AVERAGE) else ()
        live = self.live
        if live:  # the source lists one column at a time, the fixed exclusions as conditions
            if spec.leave_out:
                side, spec = self.without(side), replace(spec, leave_out=())
                metric = replace(metric, where=None)
            if self.added_alone(spec) and spec.columns:
                spec = replace(spec, kind=bf.TOTAL, add=spec.columns[:1], subtract=(), over_add=(), over_subtract=())
                metric = replace(metric, formula=f"SUM({bf.measure_id(spec.table, spec.add[0])})", where=None, unit="")
        prepared = replace(self.prepared(side, spec, metric, ranged=True), range_only=True, day_list=True)
        if not live:
            found = self.days_of(prepared)
            return (0, None, None, 0, frozenset()) if found is None else (*found, frozenset())
        lines = self.days_of(prepared)
        if lines is None:
            return 0, None, None, 0, frozenset()
        valued = (self.days_of(replace(prepared, filled=columns)) or {}) if columns else lines
        months = {day.rpartition("-")[0] for day in lines} - {day.rpartition("-")[0] for day in valued}  # "2024-02-15": "2024-02"
        return (len(valued), _dt.date.fromisoformat(min(lines)), _dt.date.fromisoformat(max(lines)),
                sum(lines.values()) - sum(valued.values()), frozenset(months))

    def days_of(self, prepared: _Prepared) -> Any:
        out, call = self.engine._calculate_one(prepared, self.principal, prepared.plan.period())  # noqa: SLF001
        if out.message_id and out.message_id != ae.MSG_NO_DATA:
            raise _No(out)
        return call.days

    def coverage(self, operand: fc.Operand) -> None:
        """Says how many of the days asked have data, and refuses a month with lines and no value where nothing else
        has looked yet (read from the source)."""
        binding, period = self.plan.binding, operand.period
        if not fc._has_date(operand.figure, binding) or period is None and not self.plan.claim and not self.live:  # noqa: SLF001
            return
        # the list itself, not the asker's conditions: "no late parcel that day" is no missing day
        have, _, _, without, months = self.data_days(replace(operand, conditions=()))
        if months:
            raise _No(ae.Answer(ar.REFUSAL, message_id="FIG-INCOMPLETE", message=get_message(
                "FIG-INCOMPLETE", measure=", ".join(gm.spoken(c) for c in operand.figure.spec.columns),
                period=sorted(months)[0])))
        if without:
            self.incomplete.append(get_message("FIG-LINES-WITHOUT", name=operand.figure.name, count=without))
        if period is None:
            return
        whole = (period[1] - period[0]).days
        if have < whole:
            self.incomplete.append(get_message("FIG-DAYS", name=operand.figure.name, period=self.periods[operand],
                                               have=have, asked=whole))
        asked = (min(period[1], binding.today + _dt.timedelta(days=1)) - period[0]).days
        if have < asked:
            note = ae.AnswerNote("days_with_data", (("name", self.engine._clean(operand.figure.name)),  # noqa: SLF001
                                 ("period", self.periods[operand]), ("have", have), ("asked", asked)), "FIG-DAYS")
            if note not in self.gaps:
                self.gaps.append(note)

    def same_name(self, operand: fc.Operand) -> None:
        """A name that two different things carry is not one thing: the app asks which one is meant."""
        binding, spec = self.plan.binding, operand.figure.spec
        for condition in operand.conditions:
            if condition.dimension not in binding.keys or condition.dimension in operand.splits:
                continue
            probe = replace(operand, conditions=(replace(condition, op=fc.IN),), splits=(condition.dimension,))
            found = self.added_up(probe, 0) if self.live and self.added_alone(spec) \
                else self.calculated(probe, spec, operand.figure.metric, check_zero=False)
            if len(found.rows) > len({str(v).strip().casefold() for v in condition.values}):
                raise _No(ae.Answer(ar.REFUSAL, message_id="FIG-SAME-NAME", message=get_message(
                    "FIG-SAME-NAME", value=self.engine._clean(", ".join(str(v) for v in condition.values)),  # noqa: SLF001
                    count=len(found.rows))))

    def same_days(self) -> None:
        """Two different figures are set against each other only when their data start and end alike."""
        one, other = self.plan.operands
        if one.figure.id == other.figure.id or not all(fc._has_date(o.figure, self.plan.binding) for o in (one, other)):  # noqa: SLF001
            return
        if self.data_days(one)[1:3] != self.data_days(other)[1:3]:
            raise _no(fc.SCOPE)

    # -------------------------------------------------------------------------------------------- the whole plan
    def places(self, operand: fc.Operand, types_of: Sequence[str]) -> int | None:
        engine = self.engine
        return ae._places(operand.figure.metric.formula, engine._connector.dialect, list(types_of),  # noqa: SLF001
                          av.VerifierSettings.from_config(engine._config))  # noqa: SLF001

    def joined(self, sides: Sequence[_Side], rows: Sequence[tuple[tuple[str, ...], Any]], places: int | None,
               percent: bool = False, parts: Sequence[str] = ()) -> ae.Answer:
        """One answer of several calculations: every note, source line and resource of all of them."""
        outs = [side.answer for side in sides]
        notes = []
        for at, out in enumerate(outs):
            for note in out.answer_notes:
                if parts and note.kind == "partial_data_range":  # said of the side it is true of, never of the whole
                    said = ae.note_sentences((note,))
                    notes += [ae.AnswerNote("state_part", (("part", parts[at]), ("text", text)), ae.MSG_STATE_PART)
                              for text in said]
                elif note not in notes:
                    notes.append(note)
        out = self.engine._combined(replace(outs[-1], answer_notes=()), rows, places, percent=percent)  # noqa: SLF001
        return replace(
            out, answer_notes=tuple(notes), note_texts=ae.note_sentences(tuple(notes)),
            resources=tuple(dict.fromkeys(r for o in outs for r in o.resources)),
            source_lines=tuple(dict.fromkeys(line for o in outs for line in o.source_lines)))

    # ------------------------------------------------------------------------------------------------ a statement
    def unchecked(self, reason: str) -> _Side:
        return _Side(ae.Answer(ar.REFUSAL, message_id="FIG-VERDICT-UNKNOWN",
                               message=get_message("FIG-VERDICT-UNKNOWN", reason=reason)), (), ())

    def statement(self) -> _Side:
        """Both sides by the same guarded way; right, not right, or can not be checked. Never right with data missing."""
        plan = self.plan
        sides = []
        try:
            for operand in plan.operands:
                side = self.side(operand)
                if side.answer.message_id:
                    return self.unchecked(side.answer.message or get_message(side.answer.message_id))
                sides.append(side)
            if plan.other is not None:
                self.same_days()
        except _No as no:
            return self.unchecked(no.answer.message or get_message(no.answer.message_id))
        except cg.Refused as refused:
            return self.unchecked(self.engine._refusal(refused, self.principal).message)  # noqa: SLF001
        if not all(len(s.rows) == 1 and ae._is_number(s.rows[0][1]) for s in sides):  # noqa: SLF001
            return self.unchecked(get_message(ae.MSG_NO_DATA))
        values = [av.exact_number(s.rows[0][1]) for s in sides]
        shown = av.VerifierSettings.from_config(self.engine._config).display_decimals  # noqa: SLF001

        def written(value: Decimal, places: int | None) -> str:
            kept = value.quantize(Decimal(1).scaleb(-(shown if places is None else places)), rounding="ROUND_HALF_UP")
            if places is None and kept == kept.to_integral_value():
                kept = kept.to_integral_value()
            return format(kept, ",f")

        def named(operand: fc.Operand, side: _Side, value: Decimal) -> str:
            return get_message("FIG-VERDICT-SIDE", name=self.engine._clean(operand.figure.name),  # noqa: SLF001
                               period=self.periods[operand], value=written(value, side.places),
                               unit=self.unit(operand.figure.spec))

        left = values[0]
        if plan.other is not None:
            right, against = values[1], named(plan.other, sides[1], values[1])
        else:
            right, against = plan.number, format(plan.number, ",f")
            if plan.claim in ("eq", "ne"):  # compared at the places the statement names
                left = left.quantize(Decimal(1).scaleb(min(0, plan.number.as_tuple().exponent)), rounding="ROUND_HALF_UP")
        truth = {"eq": left == right, "ne": left != right, "lt": left < right, "le": left <= right, "gt": left > right,
                 "ge": left >= right}[plan.claim]
        first = named(plan.primary, sides[0], values[0])
        if self.incomplete:
            verdict = "unknown"
            said = get_message("FIG-VERDICT-UNKNOWN", reason=" ".join(
                (*dict.fromkeys(self.incomplete), get_message("FIG-VERDICT-NUMBERS", left=first, right=against))))
        else:
            stands = "EQ" if left == right else "GT" if left > right else "LT"
            verdict = "true" if truth else "false"
            said = get_message("FIG-VERDICT-TRUE" if truth else "FIG-VERDICT-FALSE", left=first, right=against,
                               relation=get_message("FIG-REL-" + (plan.claim.upper() if truth else stands)))
        self.verdict = ae.AnswerNote("claim_verdict", (("verdict", verdict), ("said", said)), "FIG-VERDICT-SAID")
        labels = [self.part_label(o, plan) or o.figure.name for o in plan.operands] if plan.other is not None \
            else [plan.primary.figure.name]
        rows = [((label,), side.rows[0][1]) for label, side in zip(labels, sides)]
        return _Side(self.joined(sides, rows, sides[0].places), tuple(rows), ())

    def whole(self) -> _Side:
        plan = self.plan
        if plan.claim:
            return self.statement()
        if plan.other is None:
            side = self.side(plan.primary, plan.top)
            if plan.top and not side.answer.message_id and side.answer.row_limited:
                raise _no(fc.CUT)
            return side
        first, second = self.side(plan.primary), self.side(plan.other)
        for side in (first, second):
            if side.answer.message_id:
                return side
            if side.answer.row_limited:
                raise _no(fc.CUT)
        percent = plan.operation in (fc.CHANGE, fc.PERCENT_OF)
        if plan.operation != fc.VALUES:
            self.same_days()
        if plan.operation == fc.VALUES:
            labels = [self.part_label(o, plan) for o in plan.operands]
            rows = [((*((label,) if label else ()), *said), value)
                    for label, side in zip(labels, (first, second)) for said, value in side.rows]
            out = self.joined((first, second), rows, first.places,
                              parts=[self.part_label(o, plan) or o.figure.name for o in plan.operands])
            return _Side(out, tuple(rows), ())
        theirs = {thing.match: value for thing, (_, value) in zip(second.who, second.rows)}
        ours = {thing.match for thing in first.who}
        rows = [(thing, value, theirs.get(thing.match)) for thing, (_, value) in zip(first.who, first.rows)]
        if ours != set(theirs):
            if not (self.part_of_a_count() and ours <= set(theirs)):
                raise _no(fc.SCOPE)
            rows += [(thing, 0, value) for thing, (_, value) in zip(second.who, second.rows) if thing.match not in ours]
        if not rows or not all(ae._is_number(a) and ae._is_number(b) for _, a, b in rows):  # noqa: SLF001
            raise _no(ae.MSG_NO_DATA)
        found = []
        for labels, (_, value, base) in zip(ae._labels([thing for thing, _, _ in rows]), rows):  # noqa: SLF001
            one, other = av.exact_number(value), av.exact_number(base)
            if plan.operation == fc.DIFFERENCE:
                found.append((labels, one - other))
                continue
            if other == 0:
                raise _no(fc.ZERO)
            found.append((labels, 100 * (one - other if plan.operation == fc.CHANGE else one) / other))
        found = ae.cg_top(found, plan.top, lambda row: row[1], plan.low)
        out = self.joined((first, second), found, first.places, percent,
                          parts=[self.part_label(o, plan) or o.figure.name for o in plan.operands])
        return _Side(out, tuple(found), ())

    def part_of_a_count(self) -> bool:
        """A share of lines: a group of the whole that has no line of the part has 0 of them, not "no data"."""
        plan = self.plan
        one, other = plan.primary, plan.other
        return (plan.operation == fc.PERCENT_OF and other is not None and one.figure.id == other.figure.id
                and one.figure.spec.kind == bf.ROWS and one.period == other.period
                and set(other.conditions) <= set(one.conditions))

    @staticmethod
    def part_label(operand: fc.Operand, plan: fc.FigurePlan) -> str:
        """What tells the two sides apart: the figure, the period, the conditions, as far as they differ."""
        one, two = plan.operands
        said = []
        if one.figure.id != two.figure.id:
            said.append(operand.figure.name)
        if one.period != two.period:
            said.append(get_message("FIG-ALL") if operand.period is None else
                        f"{operand.period[0].isoformat()}..{(operand.period[1] - _dt.timedelta(days=1)).isoformat()}")
        if one.conditions != two.conditions:
            said.append("; ".join(cg.shown(", ".join(str(v) for v in c.values), {fc.IN: "=", fc.NOT_IN: "!="}.get(c.op, c.op))
                                  for c in operand.conditions) or get_message("FIG-ALL"))
        return ", ".join(said)


def _stale(engine: ae.AnswerEngine, plan: fc.FigurePlan) -> bool:
    """The data or an approval changed after the choice was compiled."""
    was, now = plan.binding, binding_of(engine, plan.binding.today)
    if (was.source_id, was.approval_revision, was.data_revision) != (now.source_id, now.approval_revision, now.data_revision):
        return True
    if was.generation == now.generation:
        return False
    if was.generation is None or now.generation is None:
        return True
    return not engine._store.only_words_since(was.generation, now.generation)  # noqa: SLF001


def execute_rows(plan: fc.FigurePlan, principal_id: str, engine: ae.AnswerEngine) -> ae.Calculation:
    """The released answer (or the refusal with its reason) and the numbers as rows of (labels, value). As
    `AnswerEngine.calculate`: a result of several calculations comes from one state of the data, and is released once."""
    tls = engine._tls  # noqa: SLF001
    for _again in (False, True):
        tls.states = states = []
        try:
            if _stale(engine, plan):
                out = _no(fc.STALE).answer
                engine._record(principal_id, out, ae._Call())  # noqa: SLF001
                return ae.Calculation(out)
            access = engine._ask_back._access(principal_id)  # noqa: SLF001
            tls.asked_for, tls.made, tls.cut, tls.part_resources, tls.principal = None, None, False, [], principal_id
            try:
                run = _Run(engine, plan, principal_id)
                side = run.whole()
                if not side.answer.message_id:
                    side = run.claimed(side)
            except _No as no:
                engine._record(principal_id, no.answer, ae._Call())  # noqa: SLF001
                return ae.Calculation(no.answer)
            except cg.Refused as refused:
                return ae.Calculation(engine._refusal(refused, principal_id))  # noqa: SLF001
            if side.answer.message_id:
                if side.answer.message_id == "FIG-VERDICT-UNKNOWN":
                    engine._record(principal_id, side.answer, ae._Call())  # noqa: SLF001
                return ae.Calculation(side.answer)
            result = engine._calculation(side.answer, side.rows)  # noqa: SLF001
            result = engine._one_release(result, access, principal_id, tuple(dict.fromkeys(tls.part_resources)))  # noqa: SLF001
        finally:
            tls.states = None
        if engine._one_state(states):  # noqa: SLF001
            return result
    out = ae.Answer(ar.REFUSAL, message_id=ae.MSG_DATA_UPDATED, message=get_message(ae.MSG_DATA_UPDATED))
    engine._record(principal_id, out, ae._Call())  # noqa: SLF001
    return ae.Calculation(out)


def execute_figure_plan(plan: fc.FigurePlan, principal_id: str, engine: ae.AnswerEngine) -> ae.Answer:
    """`engine` makes the answer handoff of every calculation itself, so that no calculation runs on an older authorization."""
    return execute_rows(plan, principal_id, engine).answer
