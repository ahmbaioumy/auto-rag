"""The model's choice (see `pick_schema`) written as one statement of the notation; code chooses the joins.

Nothing is read or calculated here: the statement goes the way of every other statement (translator, rights, marks, buttons).
A choice that does not fit together is refused with the reason, never completed."""
from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from autorag.engine import pick_schema as ps


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Written:
    status: str = ""  # "CLARIFY" | "MISSING": the model's own answer, no statement
    sql: str = ""
    why: str = ""  # the choice cannot be written


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _paths(menu: ps.Menu, start: str) -> dict[str, list[tuple[tuple[str, str, str, str], ...]]]:
    """Every way up the links from `start`: table -> the chains of links that reach it."""
    found: dict[str, list] = {start: [()]}

    def walk(table: str, seen: frozenset, chain: tuple) -> None:
        for link in menu.links:
            if link[0] == table and link[2] not in seen:
                found.setdefault(link[2], []).append((*chain, link))
                walk(link[2], seen | {link[2]}, (*chain, link))

    walk(start, frozenset({start}), ())
    return found


class _Statement:
    """The tables of one SELECT: the counted one (`root`) and what hangs above it."""

    def __init__(self, menu: ps.Menu, root: str, tables: Sequence[str]) -> None:
        self.menu, self.root = menu, root
        self.paths = _paths(menu, root)
        self.links: list[tuple[str, str, str, str]] = []
        for table in tables:
            self.reach(table)

    def reach(self, table: str) -> None:
        chains = self.paths.get(table)
        if not chains:
            raise Refused(f"'{table}' is not above '{self.root}' along the links, so its columns cannot be used there.")
        if len(chains) > 1:
            raise Refused(f"Several connections lead from '{self.root}' to '{table}'.")
        for link in chains[0]:
            if link not in self.links:
                self.links.append(link)

    def source(self) -> str:
        said, present = f"FROM {_q(self.root)}", {self.root}
        while True:
            ready = [link for link in self.links if link[0] in present and link[2] not in present]
            if not ready:
                return said
            child, column, parent, key = ready[0]
            said += f" JOIN {_q(parent)} ON {_q(child)}.{_q(column)} = {_q(parent)}.{_q(key)}"
            present.add(parent)


def _lowest(menu: ps.Menu, tables: Sequence[str]) -> str:
    """The one table nearest to them from which every table is reached upward."""
    scored = []
    for start in menu.tables:
        paths = _paths(menu, start)
        if all(t in paths for t in tables):
            scored.append((sum(len(paths[t][0]) for t in set(tables)), start))
    if not scored:
        raise Refused("The chosen tables do not hang together along the links.")
    scored.sort()
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        raise Refused("The chosen tables can be connected in two ways.")
    return scored[0][1]


def _column(menu: ps.Menu, identifier: str) -> ps.Column:
    found = menu.columns.get(identifier)
    if found is None:
        raise Refused(f"'{identifier}' is not a column of the lists.")
    return found


def _said(column: ps.Column) -> str:
    return f"{_q(column.table)}.{_q(column.name)}"


def _condition(menu: ps.Menu, item: Mapping[str, Any]) -> tuple[str, str]:
    """(table, the condition in the notation)."""
    column = _column(menu, str(item.get("column", "")))
    compare, value = str(item.get("compare", "")), str(item.get("value", ""))
    if compare not in ps.COMPARISONS or column.date or column.product:
        raise Refused("A condition compares one plain column with one value; dates are said as periods.")
    literal = value if column.numeric and re.fullmatch(r"-?\d+(?:\.\d+)?", value) else "'" + value.replace("'", "''") + "'"
    return column.table, f"{_said(column)} {compare} {literal}"


def _day(text: str, last: bool) -> tuple[dt.date, int]:
    """(first or last day of "2019", "2019-03" or "2019-03-15", how many parts were said)."""
    found = re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", text.strip())
    if not found:
        raise Refused("A period is written as a year, a year-month or a day.")
    year, month, day = (int(x) if x else 0 for x in found.groups())
    try:
        if day:
            return dt.date(year, month, day), 3
        if month:
            return dt.date(year, month, calendar.monthrange(year, month)[1] if last else 1), 2
        return dt.date(year, 12, 31) if last else dt.date(year, 1, 1), 1
    except ValueError as error:
        raise Refused("That is no day of the calendar.") from error


def _period(date: ps.Column, item: Mapping[str, Any]) -> str:
    start_said = str(item.get("from", "")).strip()
    end_said = str(item.get("to", "")).strip() or start_said
    first, parts = _day(start_said, False)
    last, _ = _day(end_said, True)
    name = _said(date)
    if start_said == end_said and parts == 1:
        return f"YEAR({name}) = {first.year}"
    if start_said == end_said and parts == 2:
        return f"YEAR({name}) = {first.year} AND MONTH({name}) = {first.month}"
    if last < first:
        raise Refused("The period ends before it starts.")
    return f"{name} >= '{first.isoformat()}' AND {name} < '{(last + dt.timedelta(1)).isoformat()}'"


def _key_in(statement_root: str, menu: ps.Menu, thing: str) -> tuple[str, ps.Column | None, str]:
    """(table the key column stands in, None, column name) of "one thing each": a column as chosen, or for a table the column
    of the lower table that points at it (the thing's own key where it is the counted table)."""
    if thing in menu.columns:
        column = menu.columns[thing]
        return column.table, column, column.name
    if thing not in menu.tables:
        raise Refused(f"'{thing}' is not a table or column of the lists.")
    if thing == statement_root:
        if thing not in menu.keys:
            raise Refused(f"The rows of '{thing}' have no column that tells them apart.")
        return thing, None, menu.keys[thing]
    chains = _paths(menu, statement_root).get(thing) or []
    if len(chains) != 1:
        raise Refused(f"'{thing}' cannot be reached from '{statement_root}' in exactly one way.")
    child, column, _, _ = chains[0][-1]
    return child, None, column


def _figure(menu: ps.Menu, calculation: str, column: ps.Column) -> str:
    function = ps.FIGURES[calculation]
    if column.product:
        one, two = column.product
        return f"{function}({_q(column.table)}.{_q(one)} * {_q(column.table)}.{_q(two)})"
    return f"{function}({_said(column)})"


def _where(parts: Sequence[str]) -> str:
    return " WHERE " + " AND ".join(parts) if parts else ""


def _write(menu: ps.Menu, choice: Mapping[str, Any]) -> str:
    calculation = str(choice.get("calculation", ""))
    of = str(choice.get("of", ""))
    thing = str(choice.get("for_each_thing", ps.NONE))
    other = str(choice.get("other_table", ps.NONE))
    conditions = [_condition(menu, c) for c in choice.get("conditions") or ()]
    part = [_condition(menu, c) for c in choice.get("part") or ()]
    periods = list(choice.get("periods") or ())
    date_id = str(choice.get("date", ps.NONE))
    group = str(choice.get("group_by", ps.NONE))
    top = choice.get("top") if isinstance(choice.get("top"), int) else 0
    date = None if date_id in (ps.NONE, "") else _column(menu, date_id)
    if date is not None and not date.date:
        raise Refused("The chosen date is no date column.")
    if periods and date is None:
        raise Refused("A period needs the date column it is read from.")
    if group in ("year", "month") and date is None:
        raise Refused("Grouping by year or month needs the date column.")
    if len(periods) == 2 and periods[0] == periods[1]:
        periods = periods[:1]
    column = menu.columns.get(of)
    home = column.table if column else of
    if home not in menu.tables:
        raise Refused(f"'{of}' is not a table or column of the lists.")

    per_thing = calculation in ps.PER_THING or calculation == "things_having"
    if calculation not in ("things_with", "things_without") and other != ps.NONE and not per_thing:
        other = ps.NONE  # a list the calculation does not use
    group_table = ""
    if group not in (ps.NONE, "year", "month"):
        group_table = menu.columns[group].table if group in menu.columns else group

    used = [t for t, _ in (*conditions, *part)] + ([date.table] if date else []) + ([group_table] if group_table else [])
    if per_thing and thing != ps.NONE:
        used.append(menu.columns[thing].table if thing in menu.columns else thing)

    # ---- things that have none of another table ----------------------------------------------------------------------------
    if calculation == "things_without":
        if column is not None or other == ps.NONE:
            raise Refused("Things without rows: 'of' is the table of the things and 'other_table' the table of the rows.")
        links = [k for k in menu.links if k[0] == other and k[2] == home]
        if len(links) != 1:
            raise Refused(f"'{other}' does not point at '{home}' over exactly one link.")
        _, key, _, parent_key = links[0]
        inside = [sql for table, sql in conditions if table == other]
        outside = [sql for table, sql in conditions if table == home]
        if len(inside) + len(outside) != len(conditions) or (date and date.table != other) or len(periods) > 1 \
                or group != ps.NONE:
            raise Refused("Things without rows take conditions only on the things themselves and on those rows.")
        inside = [f"{_q(other)}.{_q(key)} = {_q(home)}.{_q(parent_key)}", *inside,
                  *[_period(date, p) for p in periods]]
        exists = f"NOT EXISTS (SELECT 1 FROM {_q(other)} WHERE {' AND '.join(inside)})"
        return f"SELECT COUNT(*) FROM {_q(home)}{_where([*outside, exists])}"

    # ---- how many things have at least one row --------------------------------------------------------------------------------
    if calculation == "things_with":
        if column is not None:
            raise Refused("Things with rows: 'of' is the table of the things.")
        root = _lowest(menu, [home, *used, *([other] if other != ps.NONE else [])])
        if root == home:
            calculation = "count_rows"  # no other table is meant: the rows of the table themselves
        else:
            table, _, key = _key_in(root, menu, home)
            made = _Statement(menu, root, [table, *used, home, *([other] if other != ps.NONE else [])])
            found = [sql for _, sql in conditions]
            if len(periods) > 1 or group != ps.NONE:
                raise Refused("Things with rows are counted for one period and without groups.")
            found += [_period(date, p) for p in periods]
            name = f"{_q(table)}.{_q(key)}"
            return f"SELECT COUNT(*) FROM (SELECT {name} {made.source()}{_where(found)} GROUP BY {name}) q"

    # ---- a figure for each thing first ------------------------------------------------------------------------------------------
    if per_thing:
        if thing == ps.NONE:
            raise Refused("Say which things 'for_each_thing' means.")
        if len(periods) > 1 or group != ps.NONE or top:
            raise Refused("A figure for each thing is calculated for one period, without groups.")
        root = _lowest(menu, [home, *used]) if column is None or column.identity else home
        table, _, key = _key_in(root, menu, thing)
        if column is None and table == home and key == menu.keys.get(home):
            raise Refused(f"Each row of '{home}' is one thing of its own: count the rows ('count_rows') with a condition.")
        made = _Statement(menu, root, [home, table, *used])
        found = [sql for _, sql in conditions] + [_period(date, p) for p in periods]
        name = f"{_q(table)}.{_q(key)}"
        if column is None or column.identity:
            inner = "COUNT(*)" if column is None or (column.table == root and column.name != key and
                                                     "different" not in column.operations) \
                else f"COUNT(DISTINCT {_said(column)})"
        else:
            inner = _figure(menu, "total", column)
        middle = f"{made.source()}{_where(found)} GROUP BY {name}"
        if calculation == "things_having":
            have = choice.get("each_has") or {}
            compare, number = str(have.get("compare", ps.NONE)), have.get("number")
            having = ""
            if compare != ps.NONE:
                if compare not in ps.COMPARISONS or not isinstance(number, int):
                    raise Refused("'each_has' needs a comparison and a number.")
                having = f" HAVING {inner} {compare} {number}"
            return f"SELECT COUNT(*) FROM (SELECT {name} {middle}{having}) q"
        return f"SELECT {ps.PER_THING[calculation]}(t) FROM (SELECT {name}, {inner} AS t {middle}) q"

    # ---- one figure ---------------------------------------------------------------------------------------------------------------
    if calculation in ps.FIGURES:
        if column is None or not column.numeric:
            raise Refused("A total, average, smallest or largest needs a column of numbers in 'of'.")
        figure, root = _figure(menu, calculation, column), home
    elif calculation in ("count_rows", "share"):
        if column is not None:
            raise Refused(f"'{calculation}' counts the rows of a table: choose the table in 'of'.")
        figure, root = "COUNT(*)", home
        below = [t for t, _ in conditions if t not in _paths(menu, root)]
        if below and calculation == "count_rows":
            return _write(menu, {**choice, "calculation": "things_with", "other_table": below[0]})
    elif calculation == "count_different":
        if column is None or column.product or (column.numeric and not column.identity):
            raise Refused("Counting different things needs a column in 'of' that tells things apart, not a measure.")
        root = _lowest(menu, [home, *used])
        figure = f"COUNT(DISTINCT {_said(column)})"
        if root != home and not any(k[0] == root and k[2] == home and k[3] == column.name for k in menu.links):
            # reached over several links: the column of the lower table that points at it, or grouped by it first
            table, key = home, column.name
            if menu.keys.get(home) == column.name:
                table, _, key = _key_in(root, menu, home)
            made = _Statement(menu, root, [table, *used])
            if len(periods) > 1 or group != ps.NONE:
                raise Refused("Things reached over several links are counted for one period and without groups.")
            found = [sql for _, sql in conditions] + [_period(date, p) for p in periods]
            name = f"{_q(table)}.{_q(key)}"
            return f"SELECT COUNT(*) FROM (SELECT {name} {made.source()}{_where(found)} GROUP BY {name}) q"
    elif calculation == "value_of_one":
        if column is None or not column.numeric or not conditions or group != ps.NONE or periods or top:
            raise Refused("One stored number of one thing needs a column of numbers and a condition that names the thing.")
        root = _lowest(menu, [home, *used])
        made = _Statement(menu, root, [home, *used])
        return f"SELECT {_said(column)} {made.source()}{_where([sql for _, sql in conditions])}"
    else:
        raise Refused(f"'{calculation}' is not a calculation of the list.")

    tables = [home, *used]
    group_names: list[str] = []
    selected: list[str] = []
    if group == "year":
        group_names = [f"YEAR({_said(date)})"]
    elif group == "month":
        group_names = [f"YEAR({_said(date)})", f"MONTH({_said(date)})"]
    elif group != ps.NONE:
        table, _, key = _key_in(root, menu, group)
        tables.append(table)
        group_names = [f"{_q(table)}.{_q(key)}"]
    selected = list(group_names)
    if top and (not group_names or top < 0):
        raise Refused("'top' needs something to group by.")
    made = _Statement(menu, root, tables)

    def one(period: Mapping[str, Any] | None) -> str:
        found = [sql for _, sql in conditions] + ([_period(date, period)] if period else [])
        if calculation == "share":
            if not part:
                raise Refused("A share needs the conditions of the part in 'part'.")
            share = " AND ".join(sql for _, sql in part)
            shown = f"COUNT(CASE WHEN {share} THEN 1 END) * 100.0 / COUNT(*)"
        else:
            shown = figure
        sql = f"SELECT {', '.join([*selected, shown])} {made.source()}{_where(found)}"
        if group_names:
            sql += " GROUP BY " + ", ".join(group_names)
        if top:
            direction = "ASC" if choice.get("order") == "smallest_first" else "DESC"
            sql += f" ORDER BY {shown} {direction} LIMIT {top}"
        return sql

    return " UNION ALL ".join(one(p) for p in (periods or [None]))


def write(menu: ps.Menu, choice: Mapping[str, Any]) -> Written:
    calculation = str(choice.get("calculation", ""))
    if calculation == ps.NOT_CLEAR:
        return Written(status="CLARIFY")
    if calculation == ps.NOT_IN_DATA:
        return Written(status="MISSING")
    try:
        return Written(sql=_write(menu, choice))
    except Refused as error:
        return Written(why=str(error))
