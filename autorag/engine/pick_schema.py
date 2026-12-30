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
MOST_VALUES = 40  # a column with more stored values is not listed value by value: the model writes the value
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
        for identifier in layer.columns(table):
            entry, shown = layer.raw.get(identifier), layer.shown.get(identifier)
            if entry is None or shown is None:
                continue
            kind = str(entry.column_type or "").split("(", 1)[0].strip().casefold()
            column = Column(name, entry.column, numeric=kind in cg.mg._NUMERIC_TYPES,  # noqa: SLF001
                            date=entry.role == gm.R_DATE, group=bool(shown["group"]), identity=entry.role == gm.R_ID,
                            operations=frozenset(shown["operations"]),
                            values=tuple(sorted(set(layer.stored(identifier)))))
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


def _conditions(menu: Menu) -> dict[str, Any]:
    plain = [c for c in menu.columns.values() if not c.date and not c.product]
    listed = [c for c in plain if 0 < len(c.values) <= MOST_VALUES]
    open_ = [c.id for c in plain if c not in listed]
    branches = [_object({"words": {"type": "string"}, "column": _one_of([c.id]), "compare": _one_of(COMPARISONS),
                         "value": _one_of(c.values)}) for c in listed]
    if open_:
        branches.append(_object({"words": {"type": "string"}, "column": _one_of(open_), "compare": _one_of(COMPARISONS),
                                 "value": {"type": "string"}}))
    if not branches:
        return {"type": "array", "items": {"type": "string"}, "maxItems": 0}
    return {"type": "array", "items": {"anyOf": branches}, "maxItems": MOST_CONDITIONS}


def schema(menu: Menu) -> dict[str, Any]:
    """The order of the fields is the order the model decides in."""
    columns = list(menu.columns)
    groups = [c.id for c in menu.columns.values() if c.group]
    dates = [c.id for c in menu.columns.values() if c.date]
    conditions = _conditions(menu)
    return _object({
        "calculation": _one_of(CALCULATIONS),
        "of": _one_of([*menu.tables, *columns]),
        "for_each_thing": _one_of([NONE, *menu.tables, *groups]),
        "each_has": _object({"compare": _one_of((NONE, *COMPARISONS)), "number": {"type": "integer"}}),
        "other_table": _one_of([NONE, *menu.tables]),
        "conditions": conditions,
        "part": conditions,
        "date": _one_of([NONE, *dates]),
        "periods": {"type": "array", "maxItems": 2,
                    "items": _object({"from": {"type": "string"}, "to": {"type": "string"}})},
        "group_by": _one_of([NONE, *(["year", "month"] if dates else []), *menu.tables, *groups]),
        "top": {"type": "integer"},
        "order": _one_of(["largest_first", "smallest_first"]),
    })
