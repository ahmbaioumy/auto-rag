"""Every table the administrator did not leave out is in the layer, with or without a date of its own.

A table that records something over time and was answered about stands as the one table of its topic. Every other table
(products, offices, order lines, a list that was never dated) stands beside it as it is in the copy: the same values, the
declared keys and the declared links, without the columns that stay closed. Such a list has no proof per period: a
period of it is read through a proven link to a dated table, or refused."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from autorag.engine import private_codes
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import exact_keeping

ROLES = ("explains", "listed")  # the roles in build_tables whose table is published as it is
_TYPES = {"int": "INTEGER", "bool": "INTEGER", "float64": "REAL", "date": "DATE", "datetime": "DATETIME"}


def quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def chosen(ready: sqlite3.Connection) -> list[str]:
    """The table ids the last Build put beside the topic tables."""
    if not ready.execute("SELECT 1 FROM sqlite_master WHERE name='build_tables'").fetchone():
        return []
    return [table for table, role in ready.execute("SELECT table_id,role FROM build_tables ORDER BY rowid")
            if role in ROLES]


def _declared(column_type: str, scale: int | None) -> str:
    if column_type == "scaled_integer":
        return f"DECIMAL_SCALED(18,{scale})" if scale else "INTEGER"
    return _TYPES.get(column_type, "TEXT")


def plan(ready: sqlite3.Connection, packages: Sequence[Any], maps: Sequence[Any],
         topic_names: dict[str, str]) -> list[dict[str, Any]]:
    """What to create: one entry per plain table. `topic_names`: group id -> name of its one table.
    Links are only the declared ones; one that points at a topic of a single list is followed to that topic's table."""
    wanted = chosen(ready)
    tables = {p.resource_id: p for p in packages if p.payload_kind == "TABLE"}
    held: dict[str, dict[str, tuple[str, str, str, int | None]]] = {}
    for table_id, physical, column_id, short, storage, scale in ready.execute(
            "SELECT table_id,physical_table,column_id,physical_column,storage_kind,scale FROM copy_layout"):
        held.setdefault(table_id, {})[column_id] = (physical, short, storage, scale)
    said: dict[tuple[str, str], str] = {}  # (source table id, source column id or "") -> the source's own description
    if ready.execute("SELECT 1 FROM sqlite_master WHERE name='copy_about'").fetchone():
        said = {(table_id, column_id or ""): text for table_id, column_id, text in
                ready.execute("SELECT table_id,column_id,text FROM copy_about")}
    taken = {name.casefold() for name in topic_names.values()}
    made: dict[str, dict[str, Any]] = {}
    where: dict[str, tuple[str, str]] = {}  # source column id -> (published table, published column)
    for table_id in wanted:
        package = tables.get(table_id)
        if package is None:
            continue
        columns = []
        for column in sorted(package.payload.columns, key=lambda c: c.ordinal):
            place = held.get(table_id, {}).get(column.resource.id)
            # a column the app keeps closed (personal, or not judged for a reason other than too few values) stays out
            if place is None or column.privacy != "public" or place[2] in (private_codes.STORAGE, "binary"):
                continue
            columns.append((column.resource.id, column.resource.name, *place))
        if not columns:
            continue
        name, number = package.payload.table.name, 1
        while name.casefold() in taken:
            number += 1
            name = f"{package.payload.table.name} {number}"
        taken.add(name.casefold())
        made[table_id] = {"table_id": table_id, "name": name, "columns": columns, "links": [],
                          "about": {"table": said.get((table_id, ""), ""),
                                    "columns": {c[1]: said[table_id, c[0]] for c in columns if (table_id, c[0]) in said}},
                          "key": next(([c for c in key.columns] for key in package.payload.keys
                                       if key.kind == "primary"), []),
                          "unique": [list(key.columns) for key in package.payload.keys if key.kind == "unique"]}
        for column_id, column_name, *_ in columns:
            where[column_id] = (name, column_name)
    for one in maps:  # the key of a topic of one list keeps its meaning in the topic's table
        group = one.map.group
        members = [m.table_id for m in group.members if m.state == "approved"]
        name = topic_names.get(group.id)
        if len(members) != 1 or name is None:
            continue
        canonical = {c.id: c.name for c in group.columns}
        for mapping in group.mappings:
            if mapping.table_id == members[0] and mapping.scale in ("1", "1.0") and not mapping.codes:
                where.setdefault(mapping.source_column_id, (name, str(canonical[mapping.canonical_column_id])))
    names = {column.resource.id: f"{p.payload.table.name}.{column.resource.name}"
             for p in tables.values() for column in p.payload.columns}
    topic_keys: dict[str, list[tuple[str, list[str]]]] = {}  # the source's keys of a topic of one list, under the topic's names
    for one in maps:
        group = one.map.group
        members = [m.table_id for m in group.members if m.state == "approved"]
        name = topic_names.get(group.id)
        if len(members) != 1 or name is None or (package := tables.get(members[0])) is None:
            continue
        for key in package.payload.keys:
            if all(where.get(c, ("",))[0] == name for c in key.columns):
                topic_keys.setdefault(name, []).append(
                    (_key_said(package, key, names), [where[c][1] for c in key.columns]))
    about_topics: dict[str, dict[str, Any]] = {}
    for one in maps:  # a topic's table says what its source tables and columns say
        group = one.map.group
        name = topic_names.get(group.id)
        if name is None:
            continue
        members = [m.table_id for m in group.members if m.state == "approved"]
        canonical = {c.id: c.name for c in group.columns}
        held_about = about_topics.setdefault(name, {"table": " ".join(dict.fromkeys(
            said[m, ""] for m in members if (m, "") in said)), "columns": {}})
        for mapping in group.mappings:
            if (mapping.table_id, mapping.source_column_id) in said and mapping.canonical_column_id in canonical:
                held_about["columns"].setdefault(str(canonical[mapping.canonical_column_id]),
                                                 said[mapping.table_id, mapping.source_column_id])
    topic_links: dict[str, list] = {}
    in_parts = {m.source_column_id for one in maps for m in one.map.group.mappings} - set(where)
    texts = ConfigService().engine_setting("topic_table", "texts")
    left_out = [("column", names[column.resource.id], str(column.comment or column.privacy))
                for p in tables.values() for column in p.payload.columns if column.privacy != "public"]
    merged = {m.table_id for one in maps for m in one.map.group.members if m.state == "approved"}
    left_out += [("key", _key_said(p, key, names), str(texts["key_of_topic"]))
                 for table_id, p in tables.items() if table_id in merged for key in p.payload.keys]
    for table_id, package in tables.items():
        for link in package.payload.links:
            if link.kind != "foreign_key":
                continue
            left = [where.get(c) for c in link.left_columns]
            right = [where.get(c) for c in link.right_columns]
            ends = (*link.left_columns, *link.right_columns)
            missing = [c for c in ends if c not in where]
            if missing and set(missing) <= in_parts:
                why = texts["link_not_kept_parts"]
            elif missing:
                why = texts["link_not_kept_column"].format(
                    column=", ".join(names.get(c, c) for c in missing if c not in in_parts))
            elif len({t for t, _c in left}) != 1 or len({t for t, _c in right}) != 1:
                why = texts["link_not_kept_parts"]
            elif left[0][0] == right[0][0]:
                why = texts["link_not_kept_own"]
            elif table_id not in made and left[0][0] not in topic_names.values():
                why = texts["link_not_kept_column"].format(column=names.get(link.left_columns[0], ""))
            else:
                why = ""
            if why:
                ends_said = [", ".join(names.get(c, c) for c in side) for side in (link.left_columns, link.right_columns)]
                left_out.append(("link", " -> ".join(ends_said), str(why)))
                continue
            found = ([c for _t, c in left], right[0][0], [c for _t, c in right])
            if table_id in made:
                made[table_id]["links"].append(found)
            elif left[0][0] in topic_names.values():
                topic_links.setdefault(left[0][0], []).append(found)
    return [*made.values(), *({"name": name, "links": links, "topic": True} for name, links in topic_links.items()),
            {"name": None, "links": [], "topic": True, "left_out": left_out, "about_topics": about_topics,
             "topic_keys": topic_keys}]


def _key_said(package: Any, key: Any, names: dict[str, str]) -> str:
    return f"{package.payload.table.name}({','.join(names[c].rpartition('.')[2] for c in key.columns)})"


def about_mark(about: Any) -> str:
    """The source's descriptions, kept inside the table's own definition in the published file (`discovery.read_sqlite`
    reads them back): a database file has no other place for them."""
    if not about or not (about["table"] or about["columns"]):
        return ""
    return " /*autorag-about " + json.dumps(about, ensure_ascii=False).replace("*/", "*\\/") + "*/"


def foreign_keys(links: Sequence[tuple[list[str], str, list[str]]]) -> str:
    return "".join(f",FOREIGN KEY({','.join(map(quote, own))}) REFERENCES {quote(parent)}({','.join(map(quote, theirs))})"
                   for own, parent, theirs in links)


def write(topic: sqlite3.Connection, entries: Sequence[dict[str, Any]]) -> list[tuple[str, str, int]]:
    """Create the plain tables in the topic file from the attached copy `src`; (table, column, decimals) of each."""
    described = []
    for entry in entries:
        if entry.get("topic"):
            continue
        by_id = {c[0]: c[1] for c in entry["columns"]}
        # an amount with no declared decimal places stands in the copy as its exact text: kept as a number where every
        # stored value can be, so that it adds up to the last digit
        exact = {column_id: exact_keeping(v for v, in topic.execute(
            f"SELECT DISTINCT {short} FROM src.{part} WHERE {short} IS NOT NULL"))
            for column_id, _n, part, short, storage, _scale in entry["columns"] if storage == "decimal_text"}
        types = {"scaled_integer": lambda places: _declared("scaled_integer", places),
                 "float64": lambda _places: "REAL", "decimal_text": lambda _places: "TEXT"}
        definitions = ",".join(
            f"{quote(name)} {types[exact[column_id][0]](exact[column_id][1]) if column_id in exact else _declared(storage, scale)}"
            for column_id, name, _p, _s, storage, scale in entry["columns"])
        key = [by_id[c] for c in entry["key"] if c in by_id]
        if key and len(key) == len(entry["key"]):
            definitions += f",PRIMARY KEY({','.join(map(quote, key))})"
        topic.execute(f"CREATE TABLE {quote(entry['name'])} ({definitions}{foreign_keys(entry['links'])}"
                      f"{about_mark(entry.get('about'))})")
        parts = sorted({c[2] for c in entry["columns"]})
        alias = {part: f"p{n}" for n, part in enumerate(parts)}
        topic.create_function("exact_scaled", 2, lambda value, places:
                              None if value is None else int(Decimal(str(value)).scaleb(places)), deterministic=True)
        shown = ",".join(
            f"exact_scaled({alias[c[2]]}.{c[3]},{exact[c[0]][1]})" if exact.get(c[0], ("",))[0] == "scaled_integer"
            else f"{alias[c[2]]}.{c[3]}" for c in entry["columns"])
        joins = "".join(f" JOIN src.{part} {alias[part]} USING(row_ordinal)" for part in parts[1:])
        topic.execute(f"INSERT OR IGNORE INTO main.{quote(entry['name'])} SELECT {shown} FROM src.{parts[0]} p0{joins} "
                      "ORDER BY p0.row_ordinal")
        if topic.execute(f"SELECT COUNT(*) FROM main.{quote(entry['name'])}").fetchone()[0] != \
                topic.execute(f"SELECT COUNT(*) FROM src.{parts[0]}").fetchone()[0]:
            raise ValueError("topic_copy_incomplete:plain_rows")  # a row lost on the way would be a wrong figure
        for number, unique in enumerate(entry.get("unique", ())):  # the source's other keys, after every row is in
            if all(c in by_id for c in unique):
                index = quote(f"{entry['name']} unique {number}")
                topic.execute(f"CREATE UNIQUE INDEX {index} ON {quote(entry['name'])} "
                              f"({','.join(quote(by_id[c]) for c in unique)})")
        described += [(entry["name"], name, exact[column_id][1] if exact.get(column_id, ("",))[0] == "scaled_integer"
                       else int(scale or 0) if storage == "scaled_integer" else 0)
                      for column_id, name, _p, _s, storage, scale in entry["columns"]]
    return described
