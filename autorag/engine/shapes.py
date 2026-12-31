"""core-shapes: calculation shapes that need more than one plain table read. Each is part of the PLAN (the only thing that is
executed) and runs on the engine's one guarded path; what cannot be shown to be right here is refused with the true reason.

One table kept in parts, "how many different" and "first a figure for each thing": the parts are read together as ONE table
(`metric_guards.derived_source`), so a thing that stands in two parts is one thing. Counts of the parts are never added up."""
from __future__ import annotations

import json
import datetime as _dt
import re
from dataclasses import replace
from typing import Any, Callable, Mapping, Sequence

from sqlglot import exp

from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import ConfigService, get_message

PARTS_ROWS, SAME_NUMBER = "CAT-REFUSE-PARTS-ROWS", "CAT-REFUSE-SAME-NUMBER"


def needs_together(form: Mapping[str, Any]) -> bool:
    """Whether the figure can not be put together from the figures of the parts."""
    return bool(form.get("per")) or form.get("operation") == gm.DIFFERENT


def one_form(parts: Sequence[tuple[Mapping[str, Any], Any]], table_of: Callable[[str], str]) -> tuple[dict, tuple] | None:
    """(form, joins) of one figure over all parts, from the same statement read once for every part; None: the statements
    do not say the same about their tables."""
    tables = [table_of(form["column"]) for form, _ in parts]
    if len(parts) == 1:
        return dict(parts[0][0]), tuple(parts[0][1])
    texts = {json.dumps(form, sort_keys=True).replace(f'"{table}.', '"*.').replace(f'"{table}"', '"*"')
             for (form, _), table in zip(parts, tables)}
    if len(texts) != 1 or len(set(tables)) != len(tables):
        return None
    joins = tuple(dict.fromkeys(tuple(join) for _, found in parts for join in found))
    return {**parts[0][0], "parts": tables[1:]}, joins


# ---- the time between two dates of one row ------------------------------------------------------------------------------------

# of two numbers of one row: |a - b|; b where a is filled (the base of that difference); for the mean absolute percentage error
# (a = actual, b = plan): |a - b| / |a|, 1 where that exists, 1 where it can not because the actual is 0
PAIRS = ("absgap", "paired", "ape", "apen", "apez")
MADE = ("times", "filled", *PAIRS)  # of two numbers of one row: a × b; b where a is filled (a weighted average's two sums)
PIECES = ("dayof", "weekof", "monthof", "weekday", "hourof", "halfhour", "quarter")  # one piece of one date, to group or keep by
VALUE = "valueof"  # a number column as its own groups: how many rows hold each value (median, percentile)
_PIECE_WORDS = {"DATE_OF": "dayof", "WEEK_OF": "weekof", "MONTH_OF": "monthof", "WEEKDAY": "weekday", "HOUR_OF": "hourof",
                "HALF_HOUR_OF": "halfhour", "QUARTER_HOUR_OF": "quarter"}
_PIECE = re.compile(r"\b(" + "|".join(_PIECE_WORDS) + r")\s*\(\s*([^()]+?)\s*\)", re.IGNORECASE)
_AGO = re.compile(r"\b(TODAY|YESTERDAY|DAYS_AGO|WEEK_START|WEEK_END)\b(?:\s*\(\s*(\d{0,4})\s*\))?", re.IGNORECASE)
_GAP = re.compile(r"(?P<table>.+)\.gm_gap~(?P<kind>day|hour|minute|second|times|filled|absgap|paired|apen|apez|ape|(?:valueof|dayof|weekof|monthof|weekday|hourof|halfhour|quarter)_\d_\d+)~(?P<start>[^.~]+)~(?P<end>[^.~]+)")
# "today less n days" as other databases write it: the same as DAYS_AGO(n), computed by code
_INTERVAL = re.compile(r"\bCURRENT_DATE\s*-\s*INTERVAL\s*(?:'(\d{1,4})\s*DAYS?'|'?(\d{1,4})'?\s+DAYS?\b)", re.IGNORECASE)
# "the last n days" written without its end: the n whole days before today, as the notation teaches
_SINCE = re.compile(r'([\w."\[\]]+)\s*>=\s*DAYS_AGO\s*\(\s*[1-9]\d{0,3}\s*\)', re.IGNORECASE)
_DATEDIFF = re.compile(r"\bDATEDIFF\s*\(", re.IGNORECASE)


def _ended(sql: str) -> str:
    """`col >= DAYS_AGO(n)` that has no end gets `AND col < TODAY`; nothing else is touched (no OR, no NOT)."""
    if re.search(r"\b(OR|NOT)\b", sql, re.IGNORECASE):
        return sql

    def closed(found: re.Match) -> str:
        column = re.escape(found[1])
        if re.search(column + r"\s*(<|=|BETWEEN\b)", sql, re.IGNORECASE):
            return found[0]
        return f"{found[0]} AND {found[1]} < TODAY"

    return _SINCE.sub(closed, sql)


def marked(sql: str, week_start: int = 0, day_start: int = 0, today: _dt.date | None = None) -> str:
    """DATEDIFF under a name of our own: the parser would rewrite it and lose which unit was written. The pieces of a date
    become columns of our own; with `today`, the words for days counted from today become the days themselves (computed by
    code, never by the model)."""
    sql = _DATEDIFF.sub(mg.GAP + "(", sql)

    def piece(found: re.Match) -> str:
        kind = _PIECE_WORDS[found[1].upper()]
        return f"{mg.GAP}({kind}_{week_start}_{day_start}, {found[2]}, {found[2]})"

    def day(found: re.Match) -> str:
        word, number = found[1].upper(), int(found[2] or 0)
        if word.startswith("WEEK"):
            start = today - _dt.timedelta(days=(today.weekday() - week_start) % 7 + 7 * number)
            value = start + _dt.timedelta(days=7 if word == "WEEK_END" else 0)
        else:
            value = today - _dt.timedelta(days=1 if word == "YESTERDAY" else number)
        return f"'{value.isoformat()}'"

    if today is not None:
        sql = _INTERVAL.sub(lambda found: f"DAYS_AGO({found[1] or found[2]})", sql)
        sql = _ended(sql)
    parts = re.split(r"('(?:[^']|'')*')", _PIECE.sub(piece, sql))  # a written text is never changed
    if today is not None:
        parts[::2] = [_AGO.sub(day, part) for part in parts[::2]]
    return "".join(parts)


def piece_of(identifier: str) -> str:
    """"dayof", "weekday", ... of a column that is one piece of a date; "" otherwise."""
    found = _GAP.fullmatch(str(identifier))
    piece = found["kind"].split("_")[0] if found else ""
    return piece if piece in (*PIECES, VALUE) else ""


def gap_id(table: str, kind: str, start: str, end: str) -> str:
    return f"{table}.gm_gap~{kind}~{start}~{end}"


def is_gap(identifier: str) -> bool:
    return _GAP.fullmatch(str(identifier)) is not None


def gap_name(catalogue: Any, identifier: str) -> str:
    found = _GAP.fullmatch(identifier)
    names = {e.id: e.name for e in catalogue.entries}
    ends = {key: names.get(f"{found['table']}.{found[key]}", found[key]) for key in ("start", "end")}
    return get_message("GAP-NAME", unit=get_message(f"GAP-UNIT-{found['kind'].upper()}"), **ends)


def with_gaps(catalogue: Any, plan: Any) -> Any:
    """The catalogue with an entry for every time between two dates the plan names. Both must be date columns the catalogue
    has; the person's rights are asked for those two columns."""
    from autorag.engine import catalogue as cg

    known = {e.id: e for e in catalogue.entries}
    made: dict[str, Any] = {}
    for name in (plan.column, *(column for column, _ in plan.filters), *plan.groups):
        found = _GAP.fullmatch(name)
        if found is None or name in known or name in made:
            continue
        ends = [known.get(f"{found['table']}.{found[key]}") for key in ("start", "end")]
        numbers, piece = found["kind"] in MADE, piece_of(name)
        if piece == VALUE:  # the values of a number column: never of a result per row, never of persons' amounts
            column = ends[0]
            if column is None or column.kind != gm.COLUMN or column.table != found["table"] or column.role not in (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_PRICE, gm.R_SCORE, gm.R_STOCK, gm.R_UNKNOWN) \
                    or column.per_row or ends[1] is not column:
                raise cg.Refused(cg.UNKNOWN, name=name)
            if any((t, c) == (column.table, column.column) for t, c, _ in catalogue.person_amounts):
                raise cg.Refused("CAT-REFUSE-TOO-FEW", k=ConfigService().engine_setting("generated_measures", "min_persons_in_group"))
            made[name] = gm.Entry(name, gm.COLUMN, found["table"], name[len(found["table"]) + 1:], column.name, column.name,
                                  gm.R_GROUP, (), column_type="TEXT", parts=((column.column, column.column_type),))
            continue
        if any(e is None or e.kind != gm.COLUMN or e.table != found["table"] for e in ends) \
                or (not numbers and any(e.role != gm.R_DATE for e in ends)) \
                or (numbers and found["kind"] not in PAIRS and (not ends[0].per_row or ends[0].base != ends[1].column)) \
                or (found["kind"] in PAIRS and any(e.per_row or e.role == gm.R_DATE for e in ends)):  # the confirmed base only
            raise cg.Refused(cg.UNKNOWN, name=name)
        if piece:
            said = get_message(f"PIECE-{piece.upper()}", date=ends[0].name)
            made[name] = gm.Entry(name, gm.COLUMN, found["table"], name[len(found["table"]) + 1:], said, said, gm.R_GROUP,
                                  (), column_type="TEXT", parts=((ends[0].column, ends[0].column_type),))
            continue
        said = gap_name(catalogue, name) if not numbers else get_message(
            f"CALC-{found['kind'].upper()}", share=ends[0].name, base=ends[1].name)
        column = name[len(found["table"]) + 1:]
        operations = (gm.OP_SUM,) if numbers else (gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX)
        made[name] = gm.Entry(name, gm.COLUMN, found["table"], column, said, said, gm.R_QUANTITY,
                              tuple((op, True) for op in operations),
                              column_type="INTEGER" if found["kind"] in ("day", "second") else "REAL",
                              parts=tuple((e.column, e.column_type) for e in ends))
    return replace(catalogue, entries=(*catalogue.entries, *made.values())) if made else catalogue


def _gaps_of(prepared: Any) -> list[tuple[str, str, str, str]]:
    named = [*((m.table, m.column) for m in prepared.measures), *((d.table, d.column) for d in prepared.extra)]
    found = []
    for table, column in dict.fromkeys(named):
        one = _GAP.fullmatch(f"{table}.{column}")
        if one is not None:
            found.append((column, one["kind"], one["start"], one["end"]))
    return found


def remarks(engine: Any, prepared: Any, principal_id: str) -> list[tuple[str, tuple, str]]:
    """What is said beside a figure about times between dates: how many records have an empty date, how many are negative."""
    table = prepared.union
    if not table.gaps:
        return []
    said: list[tuple[str, tuple, str]] = []
    source = engine._catalogue.source_id  # noqa: SLF001
    rule = engine._gate.row_filter(principal_id, f"{source}/{table.name.replace('.', '/')}")  # noqa: SLF001
    if rule is not None and not pg.lets_every_row(rule):
        return [("gap_left_out", (), "GAP-NOTE-LEFT-OUT")]
    for made, kind, _start, _end in table.gaps:
        if kind in MADE or kind.split("_")[0] in (*PIECES, VALUE):
            continue
        column = exp.column(made, table="gm_t")

        def count(condition: exp.Expression) -> int:
            rows = mg.derived_source(table, "gm_t")
            return int(_scalar(engine, exp.select(exp.alias_(exp.Count(this=exp.Star()), mg.VALUE_COLUMN))
                               .from_(rows).where(condition)) or 0)

        empty = count(exp.Is(this=column, expression=exp.Null()))
        name = next((m.column for m in prepared.measures if m.column == made), "")
        if empty:
            said.append(("gap_empty", (("n", empty),), "GAP-NOTE-EMPTY"))
        if name and (negative := count(exp.LT(this=column.copy(), expression=exp.Literal.number(0)))):
            said.append(("gap_negative", (("n", negative),), "GAP-NOTE-NEGATIVE"))
    return said


# ---- the plan --------------------------------------------------------------------------------------------------------------

def derived(catalogue: Any, prepared: Any) -> Any:
    """`prepared` whose table is read with its other parts, or with the times between its dates."""
    from autorag.engine import catalogue as cg

    plan, gaps = prepared.plan, _gaps_of(prepared)
    if not plan.parts and not gaps:
        return prepared
    base = prepared.measures[0].table
    if any(d.table != base for d in prepared.extra if d.column.startswith("gm_gap~")):
        raise cg.Refused(cg.GROUP, name=base)  # the two dates belong to another table than the counted rows
    if plan.parts:
        prepared = together(catalogue, prepared)
    own = prepared.union or prepared.dated or next(t for t in catalogue.model.tables if t.name == base)
    if own.date_via:
        raise cg.Refused(cg.BAD_FORM)
    if plan.parts:
        own = replace(own, keep=tuple(sorted({*own.keep, *(column for _, _, start, end in gaps for column in (start, end))}
                                             - {made for made, *_ in gaps})))
    return replace(prepared, union=replace(own, gaps=tuple(gaps)))


def together(catalogue: Any, prepared: Any) -> Any:
    """`prepared` whose table is read with all its parts."""
    from autorag.engine import catalogue as cg

    plan, base = prepared.plan, prepared.measures[0].table
    tables = {t.name: t for t in catalogue.model.tables}

    def columns_of(table: str) -> frozenset:
        return frozenset((e.column, str(e.column_type).lower()) for e in catalogue.entries
                         if e.table == table and e.kind == gm.COLUMN)

    def words(table: str) -> set[str]:
        return {w.casefold() for w in gm.words_of(table.rsplit(".", 1)[-1])}

    common = words(base)
    for part in plan.parts:
        common &= words(part)
        if part == base or part not in tables or columns_of(part) != columns_of(base):
            raise cg.Refused(cg.BAD_FORM)
    own = prepared.dated or tables.get(base)
    if not common or own is None or own.date_via or cg.entries_by_id(catalogue)[plan.column].table != base:
        raise cg.Refused(cg.BAD_FORM)
    keep = {column for table, column in prepared.columns if table == base and column}
    keep |= {m.column for m in prepared.measures if m.table == base and m.aggregate != mg.ROW_COUNT}
    if own.time_column:
        keep.add(own.time_column)
    if prepared.per and prepared.per[0] == base:
        keep.add(prepared.per[1])
    world = mg._World(catalogue.model)  # noqa: SLF001
    for table in {t for t, _ in prepared.columns} - {base, *plan.parts}:  # the link the planner will take to that table
        how, path = world.route(base, table)
        if how == "up":
            keep.add(path[0].child_column)
    return replace(prepared, union=replace(own, parts=plan.parts, keep=tuple(sorted(keep))))


def proven(engine: Any, catalogue: Any, prepared: Any, principal_id: str) -> None:
    """What must hold NOW before a figure over several parts is made; else `cg.Refused` with the true reason."""
    from autorag.engine import catalogue as cg

    if prepared.union is None:
        return
    base, others = prepared.union.name, prepared.union.parts
    every = (base, *others)
    for table in every if others else ():  # a row rule of one part is not the rule of the others
        rule = engine._gate.row_filter(principal_id, f"{catalogue.source_id}/{table.replace('.', '/')}")  # noqa: SLF001
        if rule is not None and not pg.lets_every_row(rule):
            raise cg.Refused(PARTS_ROWS)
    crowd = {(d.table, d.column) for d in catalogue.model.dimensions if d.persons} \
        | {(t, c) for t, c, _ in catalogue.person_amounts}
    if any((table, column) in crowd for table, column in prepared.columns if table in every):
        raise cg.Refused("CAT-REFUSE-TOO-FEW", k=ConfigService().engine_setting("generated_measures", "min_persons_in_group"))

    def target(table: str, column: str) -> set[tuple[str, str]]:
        return {(k.parent_table, k.parent_column) for k in catalogue.model.links
                if k.accepted and not k.private and (k.child_table, k.child_column) == (table, column)}

    for column in prepared.union.keep:  # a link that is followed, or a key that says whose thing it is: the same in every part
        here = target(base, column)
        if here and any(target(part, column) != here for part in others):
            for parent, _ in here:
                if any(t == parent for t, _ in prepared.columns):
                    raise cg.Refused(cg.WAY, table_a=base, table_b=parent)
    if not others:
        return
    if prepared.per:
        key = prepared.per[1] if prepared.per[0] == base else ""
    else:
        key = prepared.measures[0].column if prepared.operation == gm.DIFFERENT and prepared.measures[0].table == base else ""
    if not key:
        return
    said = [target(table, key) for table in every]
    if len(said[0]) == 1 and all(found == said[0] for found in said):
        return  # the layer says so: the same number names the same row of one list
    entry = cg.entries_by_id(catalogue).get(f"{base}.{key}")
    if entry is None or not (entry.role in (gm.R_ID, gm.R_LINK, gm.R_PERSONAL) or cg._names_a_row(base, [key])):  # noqa: SLF001
        return  # a value (a town, a status) is what it says
    if _scalar(engine, _in_two_parts(every, key)) != 0:
        raise cg.Refused(SAME_NUMBER, name=entry.name)


def _in_two_parts(tables: Sequence[str], column: str) -> exp.Select:
    """How many values of `column` stand in more than one of the tables."""
    rows: exp.Expression | None = None
    for index, table in enumerate(tables):
        alias = f"gm_u{index}"
        value = exp.column(column, table=alias)
        one = exp.select(exp.alias_(value, "gm_v")).distinct().from_(mg._table_node(table).as_(alias)) \
            .where(exp.Not(this=exp.Is(this=value.copy(), expression=exp.Null())))  # noqa: SLF001
        rows = one if rows is None else exp.union(rows, one, distinct=False)
    twice = exp.select(exp.column("gm_v")).from_(rows.subquery("gm_a")).group_by(exp.column("gm_v")) \
        .having(exp.GT(this=exp.Count(this=exp.Star()), expression=exp.Literal.number(1)))
    return exp.select(exp.alias_(exp.Count(this=exp.Star()), mg.VALUE_COLUMN)).from_(twice.subquery("gm_b"))


def _scalar(engine: Any, query: exp.Select) -> Any:
    decision = mg.Decision(True, plan=mg._quote_reserved(query), columns=(mg.VALUE_COLUMN,))  # noqa: SLF001
    rows = engine._release(engine._connector.execute_query(decision.sql(engine._connector.dialect)), decision)  # noqa: SLF001
    return next(iter(rows[0].values())) if rows else None


# ---- the chat ----------------------------------------------------------------------------------------------------------------

def is_shape(form: Mapping[str, Any]) -> bool:
    """A plan the other readings of the confirm way can not be made for: it is offered as it was read, or not at all."""
    return bool(form.get("parts")) or is_gap(form.get("column", "")) \
        or any(is_gap(item.get("column", "")) for item in form.get("filters", ()))


def _gap_reading(way: Any, layer: Any, form: dict[str, Any], joins: Any, confirmed: Mapping[str, Any] | None,
                 principal_id: str) -> Any:
    """The reading of a plan about times between dates, worded here. None: the plan or the rights do not allow it."""
    from autorag.engine import catalogue as cg
    from autorag.engine import confirm_way, question_plan as qp

    engine = way.engine
    engine._tls.catalogue = layer.catalogue  # noqa: SLF001
    try:
        plan = cg.read_plan(form)
        engine._plan_rights(layer.catalogue, plan, principal_id)  # noqa: SLF001
        cg.prepare(layer.catalogue, plan, operation_words=plan.operation)
    except cg.Refused:
        return None
    gaps = [item for item in form["filters"] if is_gap(item["column"])]
    plain = {**form, "filters": [item for item in form["filters"] if not is_gap(item["column"])]}
    figure = is_gap(form["column"])
    if figure:
        plain |= {"column": _GAP.fullmatch(form["column"])["table"], "operation": gm.ROWS}
    marks = list(confirm_way.assumed(layer, plain, confirmed))
    words = [qp.plan_words(plain, layer.entries)]
    if figure:
        words.insert(0, get_message(f"GAP-OP-{form['operation'].upper()}", what=gap_name(layer.catalogue, form["column"])))
    for item in gaps:
        name, op = gap_name(layer.catalogue, item["column"]), item.get("op", "=")
        words.append(get_message("GAP-SAY-ONLY", what=name, op=cg.COMPARISONS[op], value=item["value"]))
        if item["value"] != "0" and item["value"] not in layer.numbers:
            marks.append(f"{name} {cg.COMPARISONS[op]} {item['value']}")
    sentence = f"{'. '.join(words)} ({layer.row_words(layer.table_of(plain['column']))})"
    if marks:
        sentence = f"{sentence}. {get_message('CONFIRM-ASSUMED', what='; '.join(marks))}"
    return confirm_way.Reading(form, tuple(joins), sentence, tuple(marks))


def offer(way: Any, layer: Any, question: str, principal_id: str, key: tuple[str, str], form: dict[str, Any],
          joins: Any, reply: str, confirmed: Mapping[str, Any] | None) -> Any:
    timed = is_gap(form["column"]) or any(is_gap(item["column"]) for item in form["filters"])
    make = (lambda: _gap_reading(way, layer, form, joins, confirmed, principal_id)) if timed \
        else (lambda: way._reading(layer, form, joins, confirmed, principal_id))  # noqa: SLF001
    reading = make()
    if reading is None:  # say the true reason
        way.engine._tls.catalogue = None  # noqa: SLF001
        out = way.engine.calculate(form, principal_id, joins).answer
        return out if out.message_id else way._refuse(principal_id, "CONFIRM-UNSURE")  # noqa: SLF001
    if form.get("parts"):
        over = get_message("CONFIRM-OVER-PARTS", count=len(form["parts"]) + 1)
        reading = replace(reading, sentence=f"{reading.sentence}. {over}")
    if way._on("confirm_at_once") and not reading.marks:  # noqa: SLF001
        return way._figure(principal_id, key, question, reading, reply)  # noqa: SLF001
    return way._buttons(principal_id, key, question, [reading], reply, get_message("CONFIRM-ASK"))  # noqa: SLF001


def said_entries(entries: Sequence[Mapping[str, Any]], form: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
    """The entries of the sentence, with a name for every piece of a date the plan groups or keeps by."""
    named = {str(i) for i in (*form.get("split", ()), *(f["column"] for f in form.get("filters", ()))) if piece_of(i)}
    if not named:
        return entries
    known = {e["id"]: e for e in entries}
    made = []
    for name in named:
        found = _GAP.fullmatch(name)
        date = known.get(f"{found['table']}.{found['start']}", {}).get("name", found["start"])
        made.append({"id": name, "kind": gm.COLUMN, "table": found["table"], "role": gm.R_GROUP,
                     "name": get_message(f"PIECE-{piece_of(name).upper()}", date=date)})
    return [*entries, *made]
