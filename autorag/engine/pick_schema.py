"""The lists the model chooses from (`chat.reading_way` = pick | both): a JSON schema for bound output.

The menu holds only what the person may see, of the tables whose cards the model reads. The model writes no SQL: it names a
calculation and points at tables and columns; `pick_compile` writes the statement. Stored values are offered as a list where a
column has few of them."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm

NONE, NOT_CLEAR, NOT_IN_DATA = "none", "not_clear", "not_in_data"
FIGURES = {"total": "SUM", "average": "AVG", "smallest": "MIN", "largest": "MAX"}
PER_THING = {"per_thing_average": "AVG", "per_thing_smallest": "MIN", "per_thing_largest": "MAX"}
CALCULATIONS = (*FIGURES, "count_rows", "count_different", *PER_THING, "things_having", "things_with", "things_without",
                "share", "value_of_one", NOT_CLEAR, NOT_IN_DATA)
COMPARISONS = ("=", "!=", "<", "<=", ">", ">=")
MOST_LISTED = 12  # a column with at most so many stored values offers them all; else only those the question says
MOST_CONDITIONS = 5


@dataclass(frozen=True)
class Column:
    table: str  # the name on the card
    name: str
    numeric: bool = False
    date: bool = False
    group: bool = False
    identity: bool = False
    operations: frozenset = frozenset()
    values: tuple[str, ...] = ()
    product: tuple[str, str] = ()  # the two columns of a price times its pieces

    @property
    def id(self) -> str:
        return f"{self.table}.{self.name}"


@dataclass
class Menu:
    tables: tuple[str, ...]
    columns: dict[str, Column]  # "table.column" -> what may be said about it
    links: tuple[tuple[str, str, str, str], ...] = ()  # (child table, column, parent table, column)
    keys: dict[str, str] = field(default_factory=dict)  # table -> the column that tells its rows apart


def _short(identifier: str) -> str:
    return identifier.rsplit(".", 1)[-1]


def menu_of(layer: Any, chosen: Sequence[str], parts: Mapping[str, Sequence[str]]) -> Menu:
    """`layer`: confirm_way.Layer (rights already applied). `chosen`: table ids of the cards; `parts`: name -> table ids of a
    table kept in parts (offered under the one name the card gives it)."""
    called = {t: _short(t) for t in chosen}
    for name, members in parts.items():
        if members[0] in called:
            called[members[0]] = name
    columns: dict[str, Column] = {}
    keys: dict[str, str] = {}
    for table, name in called.items():
        same = next((members for part, members in parts.items() if part == name), (table,))  # the parts of one table
        for identifier in layer.columns(table):
            entry, shown = layer.raw.get(identifier), layer.shown.get(identifier)
            if entry is None or shown is None:
                continue
            kind = str(entry.column_type or "").split("(", 1)[0].strip().casefold()
            column = Column(name, entry.column, numeric=kind in cg.mg._NUMERIC_TYPES,  # noqa: SLF001
                            date=entry.role == gm.R_DATE, group=bool(shown["group"]), identity=entry.role == gm.R_ID,
                            operations=frozenset(shown["operations"]),
                            values=tuple(sorted({v for member in same
                                                 for v in layer.stored(member + identifier[len(table):])})))
            columns[column.id] = column
        key = cg._naming_key(layer.catalogue, layer.raw, table)  # noqa: SLF001
        if key is not None:
            keys[name] = key.column
    for entry in layer.catalogue.entries:
        if entry.kind == gm.PRODUCT and entry.id in layer.shown and entry.table in called and len(entry.parts) == 2:
            column = Column(called[entry.table], entry.name, numeric=True,
                            operations=frozenset(layer.shown[entry.id]["operations"]),
                            product=(entry.parts[0][0], entry.parts[1][0]))
            columns[column.id] = column
    later = {t for members in parts.values() for t in members[1:]}
    links = tuple(dict.fromkeys((called[k.child], k.column, called[k.parent], k.parent_column) for k in layer.links
                                if k.child in called and k.parent in called and k.child not in later
                                and k.parent not in later))
    return Menu(tuple(dict.fromkeys(called.values())), columns, links, keys)


def _one_of(values: Sequence[str]) -> dict[str, Any]:
    return {"type": "string", "enum": list(dict.fromkeys(values))}


def _object(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": dict(properties), "required": list(properties), "additionalProperties": False}


def _conditions(menu: Menu, question: str) -> dict[str, Any]:
    """A condition can only be what there is a ground for: a stored value the question says, any value of a short list (the
    person may have other words for it), a number where the question holds one. A column that only tells rows apart is
    no list to choose from."""
    said = f" {question.casefold()} "
    number = any(c.isdigit() for c in question)
    listed, open_ = [], []
    for column in menu.columns.values():
        if column.date or column.product:
            continue
        named = [v for v in column.values if v.casefold() in said and len(v) > 1]
        short = not column.identity and 0 < len(column.values) <= MOST_LISTED
        if short or named:
            listed.append((column.id, list(column.values) if short else named))
        elif column.numeric and number:
            open_.append(column.id)
        elif not column.values and not column.numeric and not column.identity:
            open_.append(column.id)
    branches = [_object({"column": _one_of([c]), "compare": _one_of(COMPARISONS), "value": _one_of(v)}) for c, v in listed]
    if open_:
        branches.append(_object({"column": _one_of(open_), "compare": _one_of(COMPARISONS), "value": {"type": "string"}}))
    if not branches:
        return {"type": "array", "items": {"type": "string"}, "maxItems": 0}
    return {"type": "array", "items": {"anyOf": branches}, "maxItems": MOST_CONDITIONS}


def schema(menu: Menu, question: str = "") -> dict[str, Any]:
    """One form for each calculation, with the fields that calculation uses and no other; what may be left out is left out
    when it is not used. The order of the fields is the order the model decides in."""
    columns = list(menu.columns.values())
    numbers = [c.id for c in columns if c.numeric and not c.identity and not c.date]
    # different things are told apart by a key or a name, never by a measure
    plain = [c.id for c in columns if not c.date and not c.product and (c.identity or not c.numeric)]
    groups = [c.id for c in columns if c.group and not c.identity]
    dates = [c.id for c in columns if c.date]
    conditions = _conditions(menu, question)
    when = {"date": _one_of([NONE, *dates]),
            "periods": {"type": "array", "maxItems": 2 if dates else 0,
                        "items": _object({"from": {"type": "string"}, "to": {"type": "string"}})}}
    things = [*menu.tables, *groups]
    ranked = {"group_by": _one_of([*(["year", "month"] if dates else []), *things]), "top": {"type": "integer"},
              "order": _one_of(["largest_first", "smallest_first"])}

    def form(names: Sequence[str], of: Sequence[str], fields: Mapping[str, Any] | None = None,
             may: Mapping[str, Any] | None = None) -> dict[str, Any]:
        said = {"calculation": _one_of(names), "of": _one_of(of), **(fields or {}), **when, "conditions": conditions}
        return {"type": "object", "properties": {**said, **(may or {})}, "required": list(said),
                "additionalProperties": False}

    each = {"for_each_thing": _one_of(things)}
    forms = [form(["count_rows"], menu.tables, may=ranked),
             form(["things_with", "things_without"], menu.tables, {"other_table": _one_of(menu.tables)}),
             form(["things_having"], [*menu.tables, *numbers], each,
                  {"each_has": _object({"compare": _one_of(COMPARISONS), "number": {"type": "integer"}})}),
             form(["share"], menu.tables, {"part": conditions}, ranked)]
    if plain:
        forms.append(form(["count_different"], plain, may=ranked))
    if numbers:
        forms += [form(list(FIGURES), numbers, may=ranked), form(list(PER_THING), [*menu.tables, *numbers], each),
                  form(["value_of_one"], numbers)]
    forms.append(_object({"calculation": _one_of([NOT_CLEAR, NOT_IN_DATA])}))
    # type and required beside anyOf: what the app's own call reads; the server's grammar follows anyOf
    return {"type": "object", "required": ["calculation"], "anyOf": forms}
