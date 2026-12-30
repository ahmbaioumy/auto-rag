"""Example questions made from the confirmed layer, and the grammar of the notation the local model may write.

Code writes every statement, never a model. A statement is kept only when the app's own reader and checks accept it for this
person (`accepts`), so an example can name nothing that person may not see and nothing the admin has not opened. The wording
comes from sentence forms of the strings file with the layer's own names; there is no word of any topic here."""
from __future__ import annotations

import collections
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, Sequence

from autorag.engine import generated_measures as gm

_PLAIN = re.compile(r"[A-Za-z_]\w*")
_DATES = re.compile(r"dates (\d{4})-\d{2}-\d{2} to (\d{4})-\d{2}-\d{2}")
_NUMBER = re.compile(r"-?\d+(\.\d+)?")
_VALUE_LETTERS = 30  # as the cards of the chat: a longer value is a text, not a label
_PER_PLACE = 2  # examples of one pattern from one table: the rest of the layer gets its turn


@dataclass(frozen=True)
class Example:
    pattern: str
    question: str
    sql: str
    tables: tuple[str, ...]  # table ids of the layer
    columns: tuple[str, ...]  # column ids
    values: tuple[str, ...] = ()


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _v(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class _Table:
    """One table of the layer as the examples use it: only what this person's listing shows."""

    def __init__(self, layer: Any, table: str, periods: Mapping[str, str]) -> None:
        self.id, self.name = table, table.split(".")[-1]
        self.thing = gm.spoken(layer.one(table))
        self.counted = "rows" in layer.shown[table]["operations"]
        self.sums: list[tuple[str, str]] = []  # (column id, column) that may be added up
        self.spread: list[tuple[str, str, frozenset]] = []  # averaged, smallest, largest
        self.different: list[tuple[str, str]] = []
        self.groups: list[tuple[str, str]] = []
        self.dates: list[tuple[str, str]] = []
        self.values: list[tuple[str, str, str]] = []  # (column id, column, stored value)
        for identifier in sorted(layer.shown):
            shown, entry = layer.shown[identifier], layer.raw.get(identifier)
            if shown["kind"] != gm.COLUMN or shown["table"] != table or entry is None:
                continue
            column, operations = identifier[len(table) + 1:], frozenset(shown["operations"])
            pair = (identifier, column)
            if entry.role == gm.R_DATE:
                self.dates.append(pair)
                continue
            if entry.role != gm.R_ID:
                if gm.OP_SUM in operations and not (entry.role == gm.R_STOCK and entry.holds != "single"):
                    self.sums.append(pair)
                if operations & {gm.OP_AVG, gm.OP_MIN, gm.OP_MAX}:
                    self.spread.append((*pair, operations))
            if gm.DIFFERENT in operations:
                self.different.append(pair)
            if shown["group"]:
                self.groups.append(pair)
                found = sorted(v for v in layer.stored(identifier)
                               if 0 < len(v) <= _VALUE_LETTERS and not _NUMBER.fullmatch(v))
                self.values += [(identifier, column, v) for v in found[:2]]
        usual = layer.shown[table].get("usual_date") or layer.shown[table].get("date")
        said = _DATES.fullmatch(periods.get(table, ""))
        self.date = next((pair for pair in self.dates if said and usual
                          and str(usual) in (pair[0], pair[1])), None)
        self.years = (int(said.group(1)), int(said.group(2))) if said and self.date else None


def candidates(layer: Any, periods: Mapping[str, str], months: Sequence[str]) -> Iterator[tuple[str, int, dict, str, Example]]:
    """(pattern, place, words of the sentence, sentence form, example without its question), in the layer's own order."""
    tables = {t: _Table(layer, t, periods) for t in sorted(layer.tables)}
    links = sorted((k for k in layer.links if k.whole), key=lambda k: (k.child, k.column, k.parent))

    def made(pattern: str, place: _Table, sql: str, columns: Sequence[str], others: Sequence[_Table] = (),
             values: Sequence[str] = (), **words: Any):
        found = Example(pattern, "", sql, tuple(dict.fromkeys((place.id, *(o.id for o in others)))),
                        tuple(dict.fromkeys(columns)), tuple(values))
        return pattern, place.id, {"thing": place.thing, **{k: str(v) for k, v in words.items()}}, pattern, found

    for t in tables.values():
        source = f"FROM {_q(t.name)}"
        if t.counted:
            yield made("rows", t, f"SELECT COUNT(*) {source}", ())
        for column_id, column in t.sums:
            said = gm.spoken(column)
            yield made("sum", t, f"SELECT SUM({_q(column)}) {source}", (column_id,), column=said)
        for column_id, column, operations in t.spread:
            said = gm.spoken(column)
            for operation, pattern, word in ((gm.OP_AVG, "average", "AVG"), (gm.OP_MIN, "smallest", "MIN"),
                                             (gm.OP_MAX, "largest", "MAX")):
                if operation in operations:
                    yield made(pattern, t, f"SELECT {word}({_q(column)}) {source}", (column_id,), column=said)
        for column_id, column in t.different:
            yield made("different", t, f"SELECT COUNT(DISTINCT {_q(column)}) {source}", (column_id,),
                       column=gm.spoken(column))
        figures = [("rows", "COUNT(*)", (), "")] if t.counted else []
        figures += [("sum", f"SUM({_q(c)})", (i,), gm.spoken(c)) for i, c in t.sums]
        for kind, figure, used, said in figures:
            for group_id, group in t.groups:
                yield made(f"{kind}_per", t,
                           f"SELECT {_q(group)}, {figure} {source} GROUP BY {_q(group)}", (*used, group_id),
                           column=said, group=gm.spoken(group))
                yield made(f"{kind}_top", t,
                           f"SELECT {_q(group)} {source} GROUP BY {_q(group)} ORDER BY {figure} DESC LIMIT 1",
                           (*used, group_id), column=said, group=gm.spoken(group))
                yield made(f"{kind}_top_three", t,
                           f"SELECT {_q(group)}, {figure} {source} GROUP BY {_q(group)} ORDER BY {figure} DESC LIMIT 3",
                           (*used, group_id), column=said, group=gm.spoken(group))
            for column_id, column, value in t.values:
                yield made(f"{kind}_value", t, f"SELECT {figure} {source} WHERE {_q(column)} = {_v(value)}",
                           (*used, column_id), values=(value,), column=said, filter=gm.spoken(column), value=value)
            if t.date:
                date_id, date = t.date
                year, month = f"YEAR({_q(date)})", f"MONTH({_q(date)})"
                yield made(f"{kind}_per_year", t, f"SELECT {year}, {figure} {source} GROUP BY {year}",
                           (*used, date_id), column=said)
                last = t.years[1]
                yield made(f"{kind}_year", t, f"SELECT {figure} {source} WHERE {year} = {last}", (*used, date_id),
                           column=said, year=last)
                yield made(f"{kind}_month", t,
                           f"SELECT {figure} {source} WHERE {year} = {last} AND {month} = 3", (*used, date_id),
                           column=said, year=last, month=months[2])
                if t.years[0] < last:
                    one = f"SELECT {figure} {source} WHERE {year} = "
                    yield made(f"{kind}_compare", t, f"{one}{last} UNION ALL {one}{last - 1}", (*used, date_id),
                               column=said, year=last, other=last - 1)
        for column_id, column, value in t.values:
            if t.counted:
                yield made("share", t, f"SELECT COUNT(CASE WHEN {_q(column)} = {_v(value)} THEN 1 END) * 100.0 / "
                           f"COUNT(*) {source}", (column_id,), values=(value,), filter=gm.spoken(column), value=value)
        for column_id, column in t.sums:
            for name_id, name, value in t.values:
                yield made("lookup", t, f"SELECT {_q(column)} {source} WHERE {_q(name)} = {_v(value)}",
                           (column_id, name_id), values=(value,), column=gm.spoken(column), value=value)

    for link in links:
        child, parent = tables.get(link.child), tables.get(link.parent)
        if child is None or parent is None or child is parent:
            continue
        key, pointer = _q(link.parent_column), _q(link.column)
        joined = f"FROM {_q(child.name)} c JOIN {_q(parent.name)} p ON p.{key} = c.{pointer}"
        ends = (f"{child.id}.{link.column}", f"{parent.id}.{link.parent_column}")
        figures = [("rows", "COUNT(*)", (), "")] if child.counted else []
        figures += [("sum", f"SUM(c.{_q(c)})", (i,), gm.spoken(c)) for i, c in child.sums]
        for kind, figure, used, said in figures:
            for group_id, group in parent.groups:
                name, words = f"p.{_q(group)}", {"column": said, "group": gm.spoken(group), "parent": parent.thing}
                yield made(f"{kind}_over_per", child,
                           f"SELECT {name}, {figure} {joined} GROUP BY {name}", (*ends, *used, group_id), (parent,),
                           **words)
                yield made(f"{kind}_over_top", child,
                           f"SELECT {name} {joined} GROUP BY {name} ORDER BY {figure} DESC LIMIT 1",
                           (*ends, *used, group_id), (parent,), **words)
            for column_id, column, value in parent.values:
                yield made(f"{kind}_over_value", child, f"SELECT {figure} {joined} WHERE p.{_q(column)} = {_v(value)}",
                           (*ends, *used, column_id), (parent,), values=(value,), column=said, parent=parent.thing,
                           filter=gm.spoken(column), value=value)
        # a figure for each thing of the parent first, then over the things
        grouped = f"FROM {_q(child.name)} GROUP BY {pointer}"
        for column_id, column in child.sums:
            for word, pattern in (("AVG", "average_per_thing"), ("MAX", "largest_per_thing")):
                yield made(pattern, child, f"SELECT {word}(t) FROM (SELECT {pointer}, SUM({_q(column)}) AS t {grouped}) q",
                           (ends[0], column_id), (parent,), column=gm.spoken(column), parent=parent.thing)
        if child.counted:
            yield made("average_rows_per_thing", child,
                       f"SELECT AVG(t) FROM (SELECT {pointer}, COUNT(*) AS t {grouped}) q", (ends[0],), (parent,),
                       parent=parent.thing)
            yield made("things_more", child,
                       f"SELECT COUNT(*) FROM (SELECT {pointer} {grouped} HAVING COUNT(*) > 1) q", (ends[0],), (parent,),
                       parent=parent.thing, number=1)
        if parent.counted:
            for pattern, test in (("things_without", "NOT EXISTS"), ("things_with", "EXISTS")):
                yield made(pattern, child, f"SELECT COUNT(*) FROM {_q(parent.name)} p WHERE {test} (SELECT 1 FROM "
                           f"{_q(child.name)} c WHERE c.{pointer} = p.{key})", ends, (parent,), parent=parent.thing)


def build(layer: Any, periods: Mapping[str, str], forms: Mapping[str, str], months: Sequence[str],
          accepts: Callable[[str], bool], *, maximum: int, seconds: float,
          now: Callable[[], float] = time.monotonic) -> tuple[tuple[Example, ...], Mapping[str, int]]:
    """(examples, what was left out and why). The patterns take turns, so a limit cuts none of them out whole. The same layer
    gives the same examples in the same order; only the time limit (`no_time`) can cut them shorter."""
    deadline = now() + seconds
    excluded: collections.Counter[str] = collections.Counter()
    queues: dict[str, list] = {}
    places: collections.Counter[tuple[str, str]] = collections.Counter()
    for item in candidates(layer, periods, months):
        queues.setdefault(item[0], []).append(item)
    found: list[Example] = []
    turn = 0
    while any(turn < len(queue) for queue in queues.values()) and len(found) < maximum:
        for queue in queues.values():
            if turn >= len(queue) or len(found) >= maximum:
                continue
            if now() > deadline:
                excluded["no_time"] += 1
                return tuple(found), dict(excluded)
            pattern, place, words, form, example = queue[turn]
            if places[pattern, place] >= _PER_PLACE:
                continue
            template = forms.get(form)
            if not template:
                excluded[f"{pattern}:no_form"] += 1
            elif not accepts(example.sql):
                excluded[f"{pattern}:refused"] += 1
            else:
                places[pattern, place] += 1
                found.append(Example(pattern, template.format(**words), example.sql, example.tables, example.columns,
                                     example.values))
        turn += 1
    return tuple(found), dict(excluded)


def retrieve(layer: Any, examples: Sequence[Example], stems: Callable[[str], set], limit: int) -> tuple[Example, ...]:
    """The nearest examples for the question of `layer`, each of another pattern; () when none has to do with it.
    An example has to do with the question when the question names one of its tables, columns or values."""
    asked = stems(layer.question)
    words = [stems(e.question) for e in examples]
    often = collections.Counter(w for found in words for w in found)
    weight = {w: math.log(1 + len(examples) / often[w]) for w in asked if w in often}
    named_tables = {t for t in layer.tables if layer.names_table(t)}
    named_columns = {c for c in layer.shown if layer.shown[c]["kind"] == gm.COLUMN and layer.names_column(c)}
    said = {value.casefold() for _column, value in layer.values}
    scored: list[tuple[float, int, Example]] = []
    for at, (example, found) in enumerate(zip(examples, words)):
        tables = named_tables & set(example.tables)
        columns = named_columns & set(example.columns)
        values = said & {v.casefold() for v in example.values}
        if not (tables or columns or values):
            continue
        score = sum(weight.get(w, 0.0) for w in asked & found) + len(tables) + len(columns) + len(values)
        score -= 0.5 * len(set(example.tables) - named_tables)  # as near, with fewer tables nobody spoke of
        scored.append((-score, at, example))
    chosen: list[Example] = []
    for _score, _at, example in sorted(scored, key=lambda item: item[:2]):
        if len(chosen) >= limit:
            break
        if example.pattern not in {c.pattern for c in chosen}:
            chosen.append(example)
    return tuple(chosen)


def near_tables(layer: Any, examples: Sequence[Example]) -> set[str]:
    """The tables the chosen examples and the question's own words speak of, with the tables linked to the latter."""
    named = {t for t in layer.tables if layer.names_table(t)}
    named |= {layer.table_of(c) for c in layer.shown if layer.shown[c]["kind"] == gm.COLUMN and layer.names_column(c)}
    named |= {layer.table_of(c) for c, _value in layer.values}
    linked = {end for k in layer.links if k.child in named or k.parent in named for end in (k.child, k.parent)}
    return (named | linked | {t for e in examples for t in e.tables}) & set(layer.tables)


def grammar(tables: Sequence[str], columns: Sequence[str], statuses: Sequence[str]) -> str:
    """The notation as a llama.cpp grammar (GBNF): the forms the app reads, with these names as the only ones."""
    def literal(text: str) -> str:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def names(found: Sequence[str]) -> str:
        said: list[str] = []
        for name in sorted(set(found)):
            said.append(literal(_q(name)))
            if _PLAIN.fullmatch(name):
                said.append(literal(name))
        return " | ".join(said)

    return "\n".join([
        'root ::= status | statement',
        f'status ::= ({" | ".join(literal(s + ":") for s in statuses)}) " " [^\\n;]+',
        'statement ::= select (ws "UNION ALL" ws select)? ";"?',
        'select ::= "SELECT" ws item ("," sp item)* ws "FROM" ws source (ws join)* (ws where)? (ws group)? (ws having)? '
        '(ws order)? (ws "LIMIT" ws [0-9]+)?',
        'source ::= table (ws ("AS" ws)? alias)? | "(" sp select sp ")" ws ("AS" ws)? alias',
        'join ::= ("INNER" ws)? "JOIN" ws table (ws ("AS" ws)? alias)? ws "ON" ws ref sp "=" sp ref '
        '(ws "AND" ws ref sp "=" sp ref)*',
        'where ::= "WHERE" ws cond (ws "AND" ws cond)*',
        'group ::= "GROUP BY" ws expr ("," sp expr)*',
        'having ::= "HAVING" ws aggregate sp op sp number',
        'order ::= "ORDER BY" ws by (ws ("ASC" | "DESC"))? ("," sp by (ws ("ASC" | "DESC"))?)*',
        'by ::= expr | alias',
        'item ::= expr (ws "AS" ws alias)?',
        'expr ::= term (sp ("*" | "/") sp term)*',
        'term ::= aggregate | part | ref | number | string | case',
        'aggregate ::= ("COUNT" | "SUM" | "AVG" | "MIN" | "MAX") "(" sp ("*" | "DISTINCT" ws ref | inner) sp ")"',
        'inner ::= case | ref (sp "*" sp ref)? | alias | number',
        'part ::= ("YEAR" | "MONTH" | "DAY") "(" sp ref sp ")"',
        'case ::= "CASE WHEN" ws cond ws "THEN" ws number (ws "ELSE" ws number)? ws "END"',
        'cond ::= ("NOT" ws)? "EXISTS" sp "(" sp select sp ")" | (ref | part) (sp op sp value | ws "BETWEEN" ws value '
        'ws "AND" ws value)',
        'value ::= number | string | ref | part',
        'op ::= "=" | "<>" | "!=" | "<=" | ">=" | "<" | ">"',
        'ref ::= ((table | alias) ".")? column',
        f'table ::= {names(tables)}',
        f'column ::= {names(columns)}',
        'alias ::= [a-zA-Z_] [a-zA-Z0-9_]*',
        'number ::= "-"? [0-9]+ ("." [0-9]+)?',
        'string ::= "\'" ([^\'\\n] | "\'\'")* "\'"',
        'sp ::= [ \\n]?',
        'ws ::= [ \\n]+',
        ''])
