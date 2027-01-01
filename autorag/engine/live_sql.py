"""The approved map as ONE read-only statement for SQL Server: the source calculates, only results travel.

It does in the source what `mapped_relation` does on the copy: converts every table of the group to the canonical columns,
rejects what that would reject, collapses equal repeats, lets the latest correction win, joins the approved lists, and only
then filters and adds up. Everything that would block a number there comes back as a row of its own beside the figures, so
the caller refuses instead of showing a changed figure. What can not be written exactly is refused here with its reason.

The statement has one shape of row: kind, t (member), g0.. (labels), v (exact figure), w (float figure), c (count),
e0.. (values that could not be converted, one per column)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from autorag.engine import generated_measures as gm
from autorag.engine.build_contract import ExecutionMap
from autorag.engine.execution_map import ApprovedMap
from autorag.engine.live_contract import SourceColumn, SourceTable, refusal

BINARY = "Latin1_General_100_BIN2"  # sql_connector's one allowed collation: texts compared letter by letter
_TEXT = ("char", "varchar", "nchar", "nvarchar")
_INTEGER = ("tinyint", "smallint", "int", "bigint", "bit")
_EXACT = ("decimal", "numeric", "money", "smallmoney")
_FLOAT = ("float", "real")
_TIMES = {"day": 10, "month": 7, "year": 4}  # characters of the date written as year-month-day
_TEXT_PLACES = 12  # decimals a number written as text may have; more is refused, never rounded


@dataclass(frozen=True)
class Member:
    table: SourceTable
    database: str
    schema: str
    start: dt.date
    end: dt.date
    source_id: str  # as the map names it


@dataclass(frozen=True)
class Ask:
    """One calculation in canonical ids. `filters`: (column id, comparison, stored value; "in" and "not_in" take several);
    `groups`: column id | day | month | year."""

    operation: str
    measure: str = ""
    filters: tuple[tuple[str, str, str | tuple[str, ...]], ...] = ()
    groups: tuple[str, ...] = ()
    start: dt.date | None = None
    end: dt.date | None = None


@dataclass(frozen=True)
class Link:
    via: str
    column: str
    place: int
    tables: tuple[tuple[str, SourceTable, str, str], ...]  # (database, table, schema, source id)
    keys: tuple[SourceColumn, ...]
    values: tuple[SourceColumn, ...]
    block_unmatched: bool


@dataclass(frozen=True)
class Statement:
    sql: str
    columns: tuple[str, ...]  # canonical ids of the e0.. flags
    places: int  # decimals of v
    links: tuple[Link, ...]


def quote(name: str) -> str:
    if not name or "\x00" in name:
        raise refusal("MAP_INVALID")
    return "[" + name.replace("]", "]]") + "]"


def literal(value: str) -> str:
    return "N'" + value.replace("'", "''") + "'"


def _day(value: dt.date) -> str:
    return f"CONVERT(date, '{value.isoformat()}', 23)"


def _same_text(expression: str, value: str) -> str:
    """Equal letter by letter; the server alone would ignore blanks at the end."""
    return (f"{expression} = {literal(value)} AND DATALENGTH(CAST({expression} AS NVARCHAR(4000))) = "
            f"{len(value.encode('utf-16-le'))}")


def _raw(column: SourceColumn, alias: str) -> str:
    collate = f" COLLATE {BINARY}" if column.native in _TEXT else ""
    return f"{quote(column.name)}{collate} AS {alias}"


def _number_of_text(r: str) -> str:
    """A text as `mapped_relation` reads a number: digits, one optional point, one optional minus. Else NULL."""
    t = f"LTRIM(RTRIM({r}))"
    u = f"CASE WHEN {t} LIKE '-%' THEN SUBSTRING({t}, 2, 4000) ELSE {t} END"
    fine = "[0-9]" * (_TEXT_PLACES + 1)
    return (f"CASE WHEN {u} <> '' AND NOT ({u}) LIKE '%[^0-9.]%' AND NOT ({u}) LIKE '.%' AND NOT ({u}) LIKE '%.' "
            f"AND NOT ({u}) LIKE '%.%.%' AND NOT ({u}) LIKE '%.{fine}%' "
            f"THEN TRY_CONVERT(DECIMAL(25, {_TEXT_PLACES}), {t}) END")


def _value(column_kind: str, places: int, mapping, source: SourceColumn, r: str) -> str:
    """The canonical value of one raw column, NULL where it can not be had exactly (the caller flags that)."""
    native = source.native
    factor, offset = Decimal(mapping.scale), Decimal(mapping.offset)
    plain = r if native in _TEXT else f"CONVERT(NVARCHAR(50), {r})" if native in _INTEGER else None
    if mapping.codes:
        if plain is None or native == "bit":
            raise refusal("CONVERSION_UNPROVEN", column=source.name)
        cases = " ".join(f"WHEN {_same_text(plain, p.source.lexical)} THEN {literal(p.target.lexical)}" for p in mapping.codes)
        found = f"CASE {cases} END"
        if column_kind == "text":
            return found
        if column_kind in ("int", "bool"):
            return f"TRY_CONVERT(BIGINT, {found})"
        raise refusal("CONVERSION_UNPROVEN", column=source.name)
    if column_kind == "text":
        if factor != 1 or offset != 0 or plain is None or native == "bit":
            raise refusal("CONVERSION_UNPROVEN", column=source.name)
        return plain
    if column_kind == "date":
        if native == "date":
            return r
        if native in _TEXT:
            shape = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
            return f"CASE WHEN {r} LIKE '{shape}' AND DATALENGTH(CAST({r} AS NVARCHAR(40))) = 20 THEN TRY_CONVERT(date, {r}, 23) END"
        raise refusal("CONVERSION_UNPROVEN", column=source.name)
    if column_kind == "float64":
        if native not in _FLOAT + _INTEGER + _EXACT:
            raise refusal("CONVERSION_UNPROVEN", column=source.name)
        x = f"CONVERT(FLOAT, {r})"
        if factor != 1 or offset != 0:
            x = f"({x} * CONVERT(FLOAT, '{factor}') + CONVERT(FLOAT, '{offset}'))"
        return x
    if column_kind not in ("int", "bool", "decimal"):
        raise refusal("CONVERSION_UNPROVEN", column=source.name)
    if native in _INTEGER:
        x, scale = f"CONVERT(DECIMAL(19, 0), {r})", 0
    elif native in _EXACT:
        scale = source.scale or 0
        x = f"TRY_CONVERT(DECIMAL(19, {scale}), {r})" if (source.precision or 38) > 19 else r
    elif native in _TEXT:
        x, scale = _number_of_text(r), _TEXT_PLACES
    else:  # a float written into an exact column has no one exact value
        raise refusal("CONVERSION_UNPROVEN", column=source.name)
    if factor != 1 or offset != 0:
        f_places = max(0, -factor.as_tuple().exponent)
        o_places = max(0, -offset.as_tuple().exponent)
        if scale + f_places > 18 or len(factor.as_tuple().digits) > 12:
            raise refusal("CONVERSION_UNPROVEN", column=source.name)
        x = f"({x} * CONVERT(DECIMAL(12, {f_places}), '{factor:f}') + CONVERT(DECIMAL(18, {o_places}), '{offset:f}'))"
    target = "BIGINT" if column_kind in ("int", "bool") else f"DECIMAL(38, {places})"
    return f"CASE WHEN TRY_CONVERT({target}, {x}) = {x} THEN TRY_CONVERT({target}, {x}) END"


def _links(approved: ApprovedMap, tables: dict[str, SourceTable], places: dict[str, tuple[str, str]],
           sources: set[str], wanted: set[str]) -> list[Link]:
    out = []
    for rule in approved.lookups:
        for index, column in enumerate(rule.columns):
            if column.id not in wanted:
                continue
            if rule.decision.state != "approved":
                raise refusal("MAP_INVALID")
            found, keys, values = [], [], []
            for target in rule.targets:
                if target.source_id not in sources:
                    continue
                table = tables.get(target.table_id)
                if table is None or target.table_id not in places:
                    raise refusal("SOURCE_CHANGED", what=column.name)
                database, schema = places[target.table_id]
                found.append((database, table, schema, target.source_id))
                keys.append(table.columns[target.key_column_id])
                values.append(table.columns[target.value_column_ids[index]])
            if {t[3] for t in found} != sources:
                raise refusal("COVERAGE_INCOMPLETE", what=column.name)
            out.append(Link(rule.via_column_id, column.id, index, tuple(found), tuple(keys), tuple(values),
                            rule.unmatched == "block"))
    return out


def compile_live(approved: ApprovedMap, tables: dict[str, SourceTable], members: list[Member],
                 lists: dict[str, tuple[str, str]], ask: Ask) -> Statement:
    """`lists`: linked table id -> (database, schema). Every member of the group is read: a later one can correct an earlier
    one. Only the columns that identity, corrections, the comparison of repeats and the question need are read."""
    execution: ExecutionMap = approved.map
    group, policy, correction = execution.group, execution.delivery_policy, execution.group.correction
    date_id = execution.period_binding.canonical_date_column_id
    identity = tuple(group.identity.canonical_key_ids)
    if not identity or group.identity.decision.state != "approved" or group.correction.decision.state != "approved":
        raise refusal("MAP_INVALID")
    if correction.mode not in ("none", "latest") or len(correction.order_column_ids) > 1:
        raise refusal("CORRECTION_UNSUPPORTED")
    if execution.period_binding.mapping_time_column_id or any(m.effective_from or m.effective_to for m in group.mappings):
        raise refusal("DATED_MAPPING_UNSUPPORTED")
    marker = correction.order_column_ids[0] if correction.mode == "latest" and correction.order_column_ids else ""
    linked = {c.id: (rule.via_column_id, c) for rule in approved.lookups for c in rule.columns}
    asked = [ask.measure, *(f[0] for f in ask.filters), *(g for g in ask.groups if g not in _TIMES)]
    wanted_links = {c for c in asked if c in linked}
    collapse = policy.repeat_action == "collapse_equal_same_identity"
    compared = list(policy.comparison_column_ids) if collapse else []
    columns = {c.id: c for c in group.columns}
    needed = [date_id, *identity, *compared, *(c for c in asked if c and c not in linked), *(linked[c][0] for c in wanted_links)]
    needed = [c for c in dict.fromkeys(needed) if c != marker]
    if not set(needed) <= set(columns):
        raise refusal("MAP_INVALID")
    encodings = {e.canonical_column_id: e.decimal_scale for e in execution.numeric_encodings}
    every = [*needed, *([marker] if marker else [])]
    name = {c: f"c{i}" for i, c in enumerate(needed)}
    flag = {c: i for i, c in enumerate(every)}
    mapping = {(m.table_id, m.canonical_column_id): m for m in group.mappings if m.decision.state == "approved"}
    sources = sorted({m.source_id for m in members})
    namespace = group.identity.namespace
    keys = [name[c] for c in identity]

    parts = []
    for number, member in enumerate(members):
        raws, values, flags = {}, [], []
        for column_id in every:
            found = mapping.get((member.table.table_id, column_id))
            out = "mk" if column_id == marker else name[column_id]
            kind = columns[column_id].type.kind
            places = encodings.get(column_id, 0)
            if kind == "float64" and column_id in identity:
                raise refusal("CONVERSION_UNPROVEN", column=columns[column_id].name)
            sql_type = {"int": "BIGINT", "bool": "BIGINT", "float64": "FLOAT", "date": "date",
                        "decimal": f"DECIMAL(38, {places})"}.get(kind, "NVARCHAR(4000)")
            if found is None:  # the column is not in this table: the proven periods say whether a question may use it
                values.append(f"CAST(NULL AS {sql_type}) AS {out}")
                flags.append(f"0 AS e{flag[column_id]}")
                continue
            source = member.table.columns[found.source_column_id]
            raw = raws.setdefault(found.source_column_id, f"r{len(raws)}")
            value = _value(kind, places, found, source, raw)
            if kind == "text":
                value = f"CAST({value} AS NVARCHAR(4000))"
            values.append(f"{value} AS {out}")
            flags.append(f"CASE WHEN {raw} IS NOT NULL AND ({value}) IS NULL THEN 1 ELSE 0 END AS e{flag[column_id]}")
        inner = ", ".join(_raw(member.table.columns[c], alias) for c, alias in raws.items())
        table = f"{quote(member.database)}.{quote(member.schema)}.{quote(member.table.name)}"
        if not inner:
            raise refusal("MAP_INVALID")
        rows = f"SELECT {', '.join([*values, *flags])} FROM (SELECT {inner} FROM {table}) AS x"
        key_bad = " OR ".join(f"y.{k} IS NULL" for k in keys)
        marker_bad = f" OR y.e{flag[marker]} = 1" if marker else ""
        ns = {"group": "0", "source": str(sources.index(member.source_id)), "table": str(number)}[namespace]
        parts.append(
            f"SELECT {number} AS t, {sources.index(member.source_id)} AS s, {ns} AS ns, "
            f"CASE WHEN y.{name[date_id]} IS NULL OR y.{name[date_id]} >= {_day(member.end)} OR {key_bad}{marker_bad} "
            f"THEN 1 ELSE 0 END AS rej, CASE WHEN y.{name[date_id]} < {_day(member.start)} THEN 1 ELSE 0 END AS late, "
            + ", ".join([*(f"y.{name[c]} AS {name[c]}" for c in needed), *(["y.mk AS mk"] if marker else []),
                         *(f"y.e{i} AS e{i}" for i in range(len(every)))])
            + f" FROM ({rows}) AS y")

    def text_column(column_id: str) -> bool:
        return columns[column_id].type.kind == "text"

    def lengths(alias: str, ids) -> list[str]:  # blanks at the end make another value
        return [f"DATALENGTH({alias}.{name[c]})" for c in ids if text_column(c)]

    key_names = ["ns", *keys]
    ctes = [f"m AS ({' UNION ALL '.join(parts)})",
            f"ok AS (SELECT * FROM m WHERE rej = 0)"]
    group_keys = ", ".join([*(f"ok.{k}" for k in key_names), *lengths("ok", identity)])
    ctes.append(f"tw AS (SELECT {', '.join(f'ok.{k} AS {k}' for k in key_names)}, "
                + ("MAX(ok.mk) AS top_mark, COUNT(ok.mk) AS marked, " if marker else "")
                + f"COUNT(*) AS n FROM ok GROUP BY {group_keys} HAVING COUNT(*) > 1)")

    def on(left: str, right: str) -> str:
        same = [f"{left}.{k} = {right}.{k}" for k in key_names]
        same += [f"DATALENGTH({left}.{name[c]}) = DATALENGTH({right}.{name[c]})" for c in identity if text_column(c)]
        return " AND ".join(same)

    if collapse:
        kept = list(dict.fromkeys([*identity, *needed]))
        best = f"tw.{keys[0]} IS NULL"
        if marker:  # the latest correction wins; an empty mark is earlier than every mark
            top = "tw.top_mark" if correction.direction == "descending" else None
            if top is None:
                raise refusal("CORRECTION_UNSUPPORTED")
            best += " OR ok.mk = tw.top_mark OR tw.top_mark IS NULL"
        group_by = ", ".join(["ok.ns", *(f"ok.{name[c]}" for c in kept), *lengths("ok", kept)])
        ctes.append(f"kp AS (SELECT ok.ns AS ns, {', '.join(f'ok.{name[c]} AS {name[c]}' for c in kept)}, "
                    f"MIN(ok.s) AS s, MIN(ok.t) AS t, MIN(ok.late) AS late FROM ok LEFT JOIN tw ON {on('tw', 'ok')} "
                    f"WHERE {best} GROUP BY {group_by})")
    else:
        ctes.append(f"kp AS (SELECT ns, {', '.join(name[c] for c in needed)}, s, t, late FROM ok)")
    ctes.append(f"bk AS (SELECT {', '.join(f'kp.{k} AS {k}' for k in key_names)}"
                + f" FROM kp GROUP BY {', '.join([*(f'kp.{k}' for k in key_names), *lengths('kp', identity)])} "
                f"HAVING COUNT(*) > 1)")

    links = _links(approved, tables, lists, set(sources), wanted_links)
    joins, chosen = [], {}
    for index, link in enumerate(links):
        via = columns[link.via]
        selects = []
        for (database, table, schema, source_id), key, value in zip(link.tables, link.keys, link.values):
            if (key.native in _TEXT) != (via.type.kind == "text") or value.native in _FLOAT:
                raise refusal("CONVERSION_UNPROVEN", column=linked[link.column][1].name)
            shown = "r1" if value.native in _TEXT else "CONVERT(NVARCHAR(4000), r1)"
            selects.append(
                f"SELECT {sources.index(source_id)} AS s, r0 AS k, {shown} AS v FROM (SELECT {_raw(key, 'r0')}, "
                f"{_raw(value, 'r1')} FROM {quote(database)}.{quote(schema)}.{quote(table.name)}) AS x WHERE r0 IS NOT NULL")
        ctes.append(f"lk{index} AS ({' UNION ALL '.join(selects)})")
        match = f"l{index}.s = kp.s AND l{index}.k = kp.{name[link.via]}"
        if via.type.kind == "text":
            match += f" AND DATALENGTH(l{index}.k) = DATALENGTH(kp.{name[link.via]})"
        joins.append(f" LEFT JOIN lk{index} AS l{index} ON {match}")
        chosen[link.column] = f"l{index}.v"

    def of(column_id: str) -> str:
        return chosen.get(column_id) or f"kp.{name[column_id]}"

    def is_text(column_id: str) -> bool:
        return column_id in chosen or text_column(column_id)

    where = [f"bk.{keys[0]} IS NULL"]
    if ask.start is not None:
        where += [f"kp.{name[date_id]} >= {_day(ask.start)}", f"kp.{name[date_id]} < {_day(ask.end)}"]
    for column_id, comparison, value in ask.filters:
        if comparison == "filled":
            where.append(f"{of(column_id)} IS NOT NULL")
            continue
        if comparison in ("in", "not_in"):
            if is_text(column_id):
                any_of = " OR ".join(f"({_same_text(of(column_id), one)})" for one in value)
            else:
                numbers = [Decimal(one) for one in value]
                if not all(number.is_finite() for number in numbers):
                    raise refusal("PLAN_UNSUPPORTED")
                any_of = f"{of(column_id)} IN ({', '.join(f'{number:f}' for number in numbers)})"
            where.append(f"({any_of})" if comparison == "in" else f"{of(column_id)} IS NOT NULL AND NOT ({any_of})")
            continue
        if comparison not in ("=", "!=", "<", "<=", ">", ">="):
            raise refusal("PLAN_UNSUPPORTED")
        if is_text(column_id):
            if comparison == "=":
                where.append(_same_text(of(column_id), value))
            elif comparison == "!=":
                where.append(f"{of(column_id)} IS NOT NULL AND NOT ({_same_text(of(column_id), value)})")
            else:
                raise refusal("PLAN_UNSUPPORTED")
        else:
            number = Decimal(value)
            if not number.is_finite():
                raise refusal("PLAN_UNSUPPORTED")
            where.append(f"{of(column_id)} {'<>' if comparison == '!=' else comparison} {number:f}")
    groups, lengths_of_groups = [], []
    for index, item in enumerate(ask.groups):
        if item in _TIMES:
            expression = f"CONVERT(NVARCHAR({_TIMES[item]}), kp.{name[date_id]}, 23)"
            groups.append(f"{expression} AS g{index}")
            continue
        expression = of(item)
        groups.append(f"{expression if is_text(item) else f'CONVERT(NVARCHAR(4000), {expression})'} AS g{index}")
        if is_text(item):  # blanks at the end make another group
            groups.append(f"DATALENGTH({expression}) AS gl{index}")
            lengths_of_groups.append(f"gl{index}")
    measure = of(ask.measure) if ask.measure else ""
    kind = columns[ask.measure].type.kind if ask.measure in columns else "text"
    places = encodings.get(ask.measure, 0) if kind == "decimal" else 0
    if ask.operation in (gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX) and kind not in ("int", "bool", "decimal", "float64"):
        raise refusal("PLAN_UNSUPPORTED")
    # filtered rows with the lost late rows taken out
    mine = f"tw AS t2 ON {on('t2', 'kp')}"
    body = (f" FROM kp LEFT JOIN bk ON {on('bk', 'kp')} LEFT JOIN {mine}" + "".join(joins)
            + f" WHERE {' AND '.join(where)} AND (kp.late = 0 OR t2.{keys[0]} IS NOT NULL)")
    ctes.append("f AS (SELECT " + ", ".join([*groups, f"{measure or '1'} AS x"]) + body + ")")

    labels = [f"g{i}" for i in range(len(ask.groups))]
    width, flags = len(labels), len(every)

    def row(kind_: str, t: str = "-1", g=(), v: str = "", w: str = "", c: str = "", e=()) -> str:
        cells = [f"{literal(kind_)} AS kind", f"{t} AS t",
                 *(f"{g[i] if i < len(g) else 'CAST(NULL AS NVARCHAR(4000))'} AS g{i}" for i in range(max(width, 1))),
                 f"{v or f'CAST(NULL AS DECIMAL(38, {places}))'} AS v", f"{w or 'CAST(NULL AS FLOAT)'} AS w",
                 f"{c or 'CAST(0 AS BIGINT)'} AS c",
                 *(f"{e[i] if i < len(e) else 'CAST(0 AS BIGINT)'} AS e{i}" for i in range(flags))]
        return "SELECT " + ", ".join(cells)

    count = "COUNT_BIG(*)"
    by = (" GROUP BY " + ", ".join([*labels, *lengths_of_groups])) if labels else ""
    if ask.operation == gm.ROWS:
        result = row("figure", g=labels, c=count) + " FROM f" + by
    elif ask.operation == gm.DIFFERENT:
        distinct = [*labels, *lengths_of_groups, "x", *(["DATALENGTH(x) AS xl"] if is_text(ask.measure) else [])]
        result = (row("figure", g=labels, c=count) + f" FROM (SELECT DISTINCT {', '.join(distinct)} FROM f "
                  "WHERE x IS NOT NULL) AS d" + by)
    elif ask.operation in (gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX):
        function = {gm.OP_MIN: "MIN", gm.OP_MAX: "MAX"}.get(ask.operation, "SUM")
        if kind == "float64":
            figure = {"w": f"{function}(x)"}
        else:
            figure = {"v": f"{function}(CAST(x AS DECIMAL(38, {places})))"}
        result = row("figure", g=labels, c="COUNT_BIG(x)", **figure) + " FROM f" + by
    else:
        raise refusal("PLAN_UNSUPPORTED")

    branches = [result,
                row("values", t="t", c="SUM(CAST(rej AS BIGINT))",
                    e=[f"SUM(CAST(e{i} AS BIGINT))" for i in range(flags)]) + " FROM m GROUP BY t",
                row("conflict", t="ok.t", c=count) + f" FROM ok JOIN bk ON {on('bk', 'ok')} GROUP BY ok.t",
                row("late", t="kp.t", g=[f"CONVERT(NVARCHAR(10), kp.{name[date_id]}, 23)"], c=count)
                + f" FROM kp LEFT JOIN {mine} WHERE kp.late = 1 AND t2.{keys[0]} IS NULL "
                  f"GROUP BY kp.t, kp.{name[date_id]}"]
    if not collapse:
        branches.append(row("repeat", t="ok.t", c=count) + f" FROM ok JOIN tw ON {on('tw', 'ok')} GROUP BY ok.t")
    elif marker and policy.null_marker_policy == "block":
        branches.append(row("unmarked", t="ok.t", c=count) + f" FROM ok JOIN tw ON {on('tw', 'ok')} "
                        "WHERE tw.marked > 0 AND tw.marked < tw.n GROUP BY ok.t")
    for index, link in enumerate(links):
        same_key = f"l.s = kp.s AND l.k = kp.{name[link.via]}"
        lengths_of_key = ", DATALENGTH(k)" if columns[link.via].type.kind == "text" else ""
        if columns[link.via].type.kind == "text":
            same_key += f" AND DATALENGTH(l.k) = DATALENGTH(kp.{name[link.via]})"
        branches.append(row("manylink", t=str(index), c=count)
                        + f" FROM (SELECT s, k FROM lk{index} GROUP BY s, k{lengths_of_key} HAVING COUNT(*) > 1) AS q "
                          "HAVING COUNT(*) > 0")
        if link.block_unmatched:
            branches.append(row("unmatched", t="kp.t", g=[literal(str(index))], c=count)
                            + f" FROM kp LEFT JOIN lk{index} AS l ON {same_key} WHERE kp.{name[link.via]} IS NOT NULL "
                              "AND l.k IS NULL GROUP BY kp.t")
    sql = f"WITH {', '.join(ctes)} SELECT * FROM ({' UNION ALL '.join(branches)}) AS answer"
    return Statement(sql, tuple(every), places, tuple(links))
