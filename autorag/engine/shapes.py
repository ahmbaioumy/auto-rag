"""core-shapes: calculation shapes that need more than one plain table read. Each is part of the PLAN (the only thing that is
executed) and runs on the engine's one guarded path; what cannot be shown to be right here is refused with the true reason.

One table kept in parts, "how many different" and "first a figure for each thing": the parts are read together as ONE table
(`metric_guards.derived_source`), so a thing that stands in two parts is one thing. Counts of the parts are never added up."""
from __future__ import annotations

import json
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


# ---- the plan --------------------------------------------------------------------------------------------------------------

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
    for table in every:  # a row rule of one part is not the rule of the others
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
    return bool(form.get("parts"))


def offer(way: Any, layer: Any, question: str, principal_id: str, key: tuple[str, str], form: dict[str, Any],
          joins: Any, reply: str, confirmed: Mapping[str, Any] | None) -> Any:
    reading = way._reading(layer, form, joins, confirmed, principal_id)  # noqa: SLF001
    if reading is None:  # say the true reason
        way.engine._tls.catalogue = None  # noqa: SLF001
        out = way.engine.calculate(form, principal_id, joins).answer
        return out if out.message_id else way._refuse(principal_id, "CONFIRM-UNSURE")  # noqa: SLF001
    reading = replace(reading, sentence=f"{reading.sentence}. {get_message('CONFIRM-OVER-PARTS', count=len(form['parts']) + 1)}")
    if way._on("confirm_at_once") and not reading.marks:  # noqa: SLF001
        return way._figure(principal_id, key, question, reading, reply)  # noqa: SLF001
    return way._buttons(principal_id, key, question, [reading], reply, get_message("CONFIRM-ASK"))  # noqa: SLF001
