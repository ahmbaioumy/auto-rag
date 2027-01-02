"""Is everything of a source really in the saved knowledge layer? A measurement: it repairs nothing.

    python scripts/layer/completeness.py --source database --out out/database
    python scripts/layer/completeness.py --combine artifacts --out summary

1 The source is counted by its own system tables or a plain library, never by the app's readers.
2 The layer is built the ordinary new way (build_layer, the admin's pages, publish), the PUBLISHED generation is read back.
3 Each thing of the source is: in / changed / left out with a reason the admin sees / left out on purpose without a
  visible reason / missing silently.

The Build's AI is a silent one (every question it is asked is answered "not stated"): what stands in the layer is what the
program keeps by itself. The admin takes the first offered answer of every question. All data is invented."""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(Path(__file__).resolve().parent), str(REPO / "scripts" / "sqlserver")]

import completeness_sources as made  # noqa: E402

CODE_LIMIT = 20  # a text column with at most this many different values holds codes: each value is looked for
EVERY = ("database", "sql_server", "excel", "csv", "pdf", "scanned_pdf", "word", "text", "web", "formulas",
         "sql_files", "vba", "code")

# where a thing of the source is lost: (file, a piece of the line); the number of the line is looked up at run time
PLACES = {
    "view": ("autorag/engine/plain_tables.py", "wanted = chosen(ready)"),
    "sql_text": ("autorag/engine/topic_answers.py", "No source table and no other column of the copy goes along"),
    "comment": ("autorag/engine/plain_tables.py", "definitions = \",\".join(f\"{quote(name)} {_declared("),
    "column": ("autorag/engine/plain_tables.py", "a column whose privacy could not be judged stays closed"),
    "row": ("autorag/engine/plain_tables.py", "for table_id in wanted:"),
    "table": ("autorag/engine/plain_tables.py", "if not columns:"),
    "empty_table": ("autorag/engine/plain_tables.py", "if not columns:"),
    "link": ("autorag/engine/plain_tables.py", "if any(x is None for x in (*left, *right))"),
    "key": ("autorag/engine/plain_tables.py", "if key and len(key) == len(entry[\"key\"]):"),
    "unique": ("autorag/engine/plain_tables.py", "\"key\": next(([c for c in key.columns]"),
    "index": ("autorag/engine/plain_tables.py", "def write(topic: sqlite3.Connection"),
    "paragraph": ("autorag/ui/sources_pages.py", "built = layer.build_layer(sources"),
    "heading": ("autorag/engine/pdf_library.py", "for mark in pdf.get_toc():"),
    "page": ("autorag/ui/sources_pages.py", "built = layer.build_layer(sources"),
    "web_text": ("autorag/engine/web_package_adapter.py", "pages = [page for page in result.pages if page.passages]"),
    "formula": ("autorag/engine/excel_source.py", "book = load_workbook(io.BytesIO(content), read_only=True, data_only=True"),
    "calculation": ("autorag/engine/report_rules.py", "if self._state(rule, answers) != \"approved\":"),
    "calculation_text": ("autorag/engine/report_rules.py", "approved.append({\"id\": rule[\"id\"]"),
    "sheet": ("autorag/engine/excel_source.py", "if sheet.sheet_state == \"visible\":"),
    "note": ("autorag/engine/excel_source.py", "def _title(rows"),
    "cell_comment": ("autorag/engine/excel_source.py", "def materialize_workbook("),
    "generated": ("autorag/engine/sql_connector.py", "rows = self._pragma(\"table_info\", schema, table)"),
    "decimal": ("autorag/engine/sql_package_adapter.py", "precision=precision, scale=meta.scale if precision is not None"),
    "topic_key": ("autorag/engine/topic_answers.py", "definitions = \",\".join(f\"{_quote(n)}"),
    "title": ("autorag/engine/layer_publish.py", "layer = dataclasses.replace(reading(ident"),
}


# left out by a choice written in the code, and no page of the admin says so
ON_PURPOSE = ("view", "sql_text", "calculation_text", "formula", "cell_comment")


def place(key: str) -> str:
    if key not in PLACES:
        return ""
    name, piece = PLACES[key]
    for number, line in enumerate((REPO / name).read_text(encoding="utf-8").splitlines(), 1):
        if piece in line:
            return f"{name}:{number}"
    return name


def item(kind: str, name: str, **data: Any) -> dict[str, Any]:
    return {"kind": kind, "name": name, **data}


def simple(name: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(name).casefold())


def norm(text: str) -> str:
    return " ".join(str(text).casefold().split())


def value(raw: Any) -> Any:
    """One spelling of a value, so that 7, 7.0, "7" and a date written with or without its time compare equal."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bytes):
        return raw.hex()
    if isinstance(raw, dt.datetime):
        raw = raw.date().isoformat() if raw.time() == dt.time() else raw.isoformat(sep=" ")
    if isinstance(raw, dt.date):
        raw = raw.isoformat()
    text = str(int(raw)) if isinstance(raw, bool) else str(raw).strip()
    with contextlib.suppress(ValueError, OverflowError):
        return format(float(text), ".10g")
    return re.sub(r"[ T]00:00:00(\.0+)?$", "", text)


def type_class(declared: str) -> str:
    text = str(declared).upper()
    if "DATE" in text or "TIME" in text:
        return "date"
    if any(part in text for part in ("INT", "DEC", "NUM", "REAL", "FLOA", "DOUB", "MONEY", "BIT", "BOOL")):
        return "number"
    return "text"


# ----- 1 the source, counted without the app -----------------------------------------------------------------------------

def table_item(name: str, columns: list[dict], rows: list[tuple]) -> list[dict]:
    """columns: {name, type, formula?}. One item for the table, one per column, one for the rows, one per code value."""
    out = [item("table", name)]
    for at, column in enumerate(columns):
        held = [value(row[at]) for row in rows]
        out.append(item("column", f"{name}.{column['name']}", table=name, column=column["name"],
                        type=column["type"], values=held, generated=column.get("generated", False)))
        different = sorted({v for v in held if v is not None})
        if column["type"] == "text" and 0 < len(different) <= CODE_LIMIT and len(different) < len(held):
            out += [item("code_value", f"{name}.{column['name']}={v}", table=name, column=column["name"], value=v)
                    for v in different]
    out.append(item("row", name, table=name, columns=[c["name"] for c in columns],
                    rows=[tuple(value(v) for v in row) for row in rows]))
    return out


def count_sqlite(path: Path) -> list[dict]:
    out: list[dict] = []
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        objects = db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        for kind, name, sql in objects:
            if kind == "table":
                info = db.execute(f'PRAGMA table_xinfo("{name}")').fetchall()
                rows = db.execute(f'SELECT {",".join(chr(34) + c[1] + chr(34) for c in info)} FROM "{name}"').fetchall()
                out += table_item(name, [{"name": c[1], "type": type_class(c[2]), "generated": c[6] in (2, 3)} for c in info], rows)
                for column in (c for c in info if c[6] in (2, 3)):
                    found = re.search(rf"{column[1]}\b[^,]*?\bAS\s*\((.*?)\)\s*(?:STORED|VIRTUAL)?", sql or "", re.S | re.I)
                    out.append(item("sql_text", f"computed column {name}.{column[1]}", text=found[1] if found else ""))
                key = [c[1] for c in sorted(info, key=lambda c: c[5]) if c[5]]
                if key:
                    out.append(item("key", f"{name}({','.join(key)})", table=name, columns=key))
                for index in db.execute(f'PRAGMA index_list("{name}")').fetchall():
                    columns = [r[2] for r in db.execute(f'PRAGMA index_info("{index[1]}")')]
                    if index[3] == "u":
                        out.append(item("unique", f"{name}({','.join(columns)})", table=name, columns=columns))
                    elif index[3] == "c":
                        out.append(item("index", index[1], table=name, columns=columns))
                links: dict[int, list] = {}
                for row in db.execute(f'PRAGMA foreign_key_list("{name}")'):
                    links.setdefault(row[0], []).append(row)
                for parts in links.values():
                    own, theirs = [p[3] for p in parts], [p[4] for p in parts]
                    out.append(item("link", f"{name}({','.join(own)}) -> {parts[0][2]}({','.join(theirs)})",
                                    table=name, columns=own, parent=parts[0][2], parent_columns=theirs))
            elif kind == "view":
                out.append(item("view", name))
                out.append(item("sql_text", f"view {name}", text=re.split(r"\bAS\b", sql, maxsplit=1, flags=re.I)[1]))
            elif kind == "trigger":
                out.append(item("sql_text", f"trigger {name}", text=sql.split("BEGIN", 1)[-1].rsplit("END", 1)[0]))
    return out


def count_sqlserver(database: str) -> list[dict]:
    import sqlsrv

    def ask(statement: str) -> list[tuple]:
        with sqlsrv.connect(database) as conn, conn.cursor() as cur:
            cur.execute(statement)
            return cur.fetchall()

    out: list[dict] = []
    for object_id, schema, name in ask("SELECT t.object_id, s.name, t.name FROM sys.tables t JOIN sys.schemas s "
                                       "ON s.schema_id=t.schema_id ORDER BY t.name"):
        columns = ask("SELECT c.name, y.name, c.is_computed FROM sys.columns c JOIN sys.types y ON y.user_type_id="
                      f"c.user_type_id WHERE c.object_id={object_id} ORDER BY c.column_id")
        rows = ask(f"SELECT {','.join('[' + c[0] + ']' for c in columns)} FROM [{schema}].[{name}]")
        out += table_item(name, [{"name": c[0], "type": type_class(c[1])} for c in columns], rows)
        for index_id, index, primary, unique_key, unique in ask(
                "SELECT index_id, name, is_primary_key, is_unique_constraint, is_unique FROM sys.indexes "
                f"WHERE object_id={object_id} AND index_id>0"):
            held = [r[0] for r in ask("SELECT c.name FROM sys.index_columns i JOIN sys.columns c ON c.object_id=i.object_id "
                                      f"AND c.column_id=i.column_id WHERE i.object_id={object_id} AND i.index_id={index_id} "
                                      "ORDER BY i.key_ordinal")]
            kind = "key" if primary else "unique" if unique_key or unique else "index"
            out.append(item(kind, index if kind == "index" else f"{name}({','.join(held)})", table=name, columns=held))
    links: dict[str, dict] = {}
    for link, table, column, parent, parent_column in ask(
            "SELECT f.name, OBJECT_NAME(f.parent_object_id), COL_NAME(f.parent_object_id, k.parent_column_id), "
            "OBJECT_NAME(f.referenced_object_id), COL_NAME(f.referenced_object_id, k.referenced_column_id) "
            "FROM sys.foreign_keys f JOIN sys.foreign_key_columns k ON k.constraint_object_id=f.object_id"):
        found = links.setdefault(link, {"table": table, "parent": parent, "columns": [], "parent_columns": []})
        found["columns"].append(column)
        found["parent_columns"].append(parent_column)
    out += [item("link", f"{v['table']}({','.join(v['columns'])}) -> {v['parent']}({','.join(v['parent_columns'])})", **v)
            for v in links.values()]
    for kind, name, text in ask("SELECT o.type_desc, o.name, m.definition FROM sys.sql_modules m JOIN sys.objects o "
                                "ON o.object_id=m.object_id"):
        if kind == "VIEW":
            out.append(item("view", name))
        out.append(item("sql_text", f"{kind.lower()} {name}", text=re.split(r"\bAS\b", text, maxsplit=1, flags=re.I)[-1]))
    out += [item("sql_text", f"computed column {t}.{c}", text=d.strip("()")) for t, c, d in ask(
        "SELECT OBJECT_NAME(object_id), name, definition FROM sys.computed_columns")]
    out += [item("comment", f"comment on {t}{'.' + c if c else ''}", text=str(v)) for t, c, v in ask(
        "SELECT OBJECT_NAME(major_id), COL_NAME(major_id, minor_id), CONVERT(nvarchar(4000), value) "
        "FROM sys.extended_properties WHERE class=1 AND name='MS_Description'")]
    return out


def count_workbook(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    formulas, values = load_workbook(path), load_workbook(path, data_only=True)
    out: list[dict] = []
    for sheet in formulas.worksheets:
        rows = [row for row in sheet.iter_rows() if any(c.value is not None for c in row)]
        head = next(at for at, row in enumerate(rows) if sum(c.value is not None for c in row) > 1)
        out.append(item("sheet", sheet.title, table=sheet.title))
        out += [item("note", f"{sheet.title} line {at + 1}", text=str(row[0].value)) for at, row in enumerate(rows[:head])]
        names = [str(c.value) for c in rows[head] if c.value is not None]
        width = len(names)
        body = []
        formulas_by_column: dict[int, list[tuple[str, str, int]]] = {}
        total_formulas: list[tuple[str, str, int, int]] = []
        for row in rows[head + 1:]:
            total = str(row[0].value).casefold() == "total"
            held = []
            for cell in row[:width]:
                raw = cell.value
                if isinstance(raw, str) and raw.startswith("="):
                    if total:
                        total_formulas.append((cell.coordinate, raw, cell.row, cell.column))
                    else:
                        formulas_by_column.setdefault(cell.column, []).append((cell.coordinate, raw, cell.row))
                    raw = values[sheet.title][cell.coordinate].value
                held.append(raw)
            if total:
                out.append(item("total_row", f"{sheet.title} total row", table=sheet.title))
            else:
                body.append(tuple(held))
        for column, found in formulas_by_column.items():
            first_cell, first_formula, _first_row = found[0]
            header = str(rows[head][column - 1].value)
            shape = re.sub(r"(?<=[A-Z])\d+", "#", first_formula)
            same = [entry for entry in found if re.sub(r"(?<=[A-Z])\d+", "#", entry[1]) == shape]
            out.append(item("formula", f"{sheet.title}!{first_cell}", text=first_formula, column=header,
                            coverage=tuple(entry[2] for entry in same)))
            for cell, formula, row_number in found:
                if cell == first_cell:
                    continue
                if re.sub(r"(?<=[A-Z])\d+", "#", formula) == shape:
                    reason = f"same formula as column {rows[head][column - 1].column_letter}"
                    out.append(item("formula_repeat", f"{sheet.title}!{cell}", text=formula, column=header,
                                    coverage=tuple(entry[2] for entry in same), reason=reason))
                else:
                    out.append(item("formula", f"{sheet.title}!{cell}", text=formula, column=header,
                                    coverage=(row_number,)))
        out += [item("formula", f"{sheet.title}!{cell}", text=formula,
                     column=str(rows[head][column - 1].value), coverage=(row_number,))
                for cell, formula, row_number, column in total_formulas]
        types = []
        for at in range(width):
            held = [r[at] for r in body if r[at] is not None and not isinstance(r[at], str)]
            types.append("date" if held and isinstance(held[0], (dt.date, dt.datetime)) else
                         "number" if held else "text")
        out += table_item(sheet.title, [{"name": n, "type": t} for n, t in zip(names, types)], body)
        out += [item("cell_comment", f"{sheet.title}!{c.coordinate}", text=c.comment.text)
                for row in rows for c in row if c.comment]
    return out


def count_csv(path: Path) -> list[dict]:
    import csv

    with path.open(encoding="utf-8-sig", newline="") as handle:
        head, *body = list(csv.reader(handle))
    types = []
    for at in range(len(head)):
        held = [r[at] for r in body]
        types.append("date" if all(re.fullmatch(r"\d{4}-\d\d-\d\d", v) for v in held) else
                     "number" if all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in held) else "text")
    return table_item(path.stem, [{"name": n, "type": t} for n, t in zip(head, types)], [tuple(r) for r in body])


def grid(name: str, rows: tuple[tuple[str, ...], ...]) -> list[dict]:
    """A table inside a document, as the generator wrote it."""
    head, *body = rows
    types = ["number" if all(re.fullmatch(r"-?\d+(\.\d+)?", r[at]) for r in body) else "text" for at in range(len(head))]
    return table_item(name, [{"name": n, "type": t} for n, t in zip(head, types)], list(body))


def count_pdf(path: Path) -> list[dict]:
    import pypdfium2

    pdf = pypdfium2.PdfDocument(path.read_bytes())
    out: list[dict] = []
    try:
        cells = {cell for row in made.PARTS for cell in row}
        for number in range(len(pdf)):
            text = pdf[number].get_textpage().get_text_range()
            every = [line.strip() for line in text.splitlines() if line.strip()]
            lines = [line for line in every if line not in cells
                     and not all(part in cells for part in line.split("  ") if part.strip())]
            lines = [line for line in lines if line.endswith(".") or " " in line and not any(c in line for c in cells)]
            out.append(item("page", f"{path.name} page {number + 1}", lines=every))
            out += [item("paragraph", f"page {number + 1}: {line[:60]}", text=line) for line in lines]
        out += [item("heading", mark.get_title(), text=mark.get_title()) for mark in pdf.get_toc()]
    finally:
        pdf.close()
    return out


def count_web(html: str) -> list[dict]:
    from lxml import html as parser

    tree = parser.fromstring(html)
    out = [item("page", "the web page", lines=[p.text_content().strip() for p in tree.iter("p")])]
    out += [item("web_heading", h.text_content(), text=h.text_content()) for h in tree.iter("h1", "h2", "h3")]
    out += [item("paragraph", p.text_content()[:60], text=p.text_content()) for p in tree.iter("p")]
    for table in tree.iter("table"):
        rows = tuple(tuple(c.text_content() for c in row) for row in table.iter("tr"))
        out += grid(table.findtext("caption") or "table", rows)
    return out


def count_word(path: Path) -> list[dict]:
    import docx

    document = docx.Document(path)
    out = [item("heading" if p.style.name.startswith("Heading") else "paragraph", p.text[:60], text=p.text)
           for p in document.paragraphs if p.text.strip()]
    for at, table in enumerate(document.tables, 1):
        out += grid(f"table {at}", tuple(tuple(c.text for c in row.cells) for row in table.rows))
    return out


def count_text(path: Path) -> list[dict]:
    blocks = [b.strip() for b in path.read_text(encoding="utf-8").split("\n\n") if b.strip()]
    return [item("heading" if b.startswith("#") else "paragraph", b.lstrip("# ")[:60], text=b.lstrip("# "))
            for b in blocks]


def count_calculations(path: Path) -> list[dict]:
    """The figures a rule file calculates (by the name it gives them) and its procedures, read as plain text."""
    text = path.read_text(encoding="utf-8")
    joined = re.sub(r'"\s*&\s*_?\s*"', "", text)
    out = [item("calculation", name, file=path.name) for name in re.findall(r"\bAS (\w+)\b(?! SELECT)", joined)
           if name.lower() not in ("string", "long", "double", "select")]
    out += [item("procedure", name, file=path.name) for name in re.findall(
        r"^(?:CREATE (?:VIEW|PROCEDURE)|Sub|Function) (\w+)", text, re.M)]
    return out


def count_formula_report(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    book = load_workbook(path)
    return [item("calculation", str(row[0].value), file=path.name, formula=str(row[1].value))
            for row in book["Summary"].iter_rows(min_row=2)]


def count_code(path: Path) -> list[dict]:
    import ast

    return [item("procedure", node.name, file=path.name) for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef)]


# ----- 2 the layer, as it is saved ---------------------------------------------------------------------------------------

def left_out(folder: Path) -> list[tuple[str, str, str]]:
    """What the published layer lists as not in it: (kind, name, reason)."""
    held = folder / "topic_facts.sqlite"
    if not held.is_file():
        return []
    with closing(sqlite3.connect(held)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_left_out'").fetchone():
            return []
        return [tuple(row) for row in db.execute("SELECT kind,name,reason FROM topic_left_out")]


def dump_sqlite(path: Path) -> list[str]:
    found: list[str] = []
    with closing(sqlite3.connect(path)) as db:
        virtual = [n for n, s in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")
                   if s and s.upper().startswith("CREATE VIRTUAL")]
        shadow = {f"{n}_{s}" for n in virtual for s in ("data", "idx", "content", "docsize", "config")}
        for name, sql in db.execute("SELECT name, sql FROM sqlite_master").fetchall():
            found += [sql or ""]
        for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if name in shadow:
                continue
            with contextlib.suppress(sqlite3.Error):
                for row in db.execute(f'SELECT * FROM "{name}"'):
                    found += [v for v in row if isinstance(v, str)]
    return found


def strings_of(data: Any) -> list[str]:
    if isinstance(data, str):
        return [data]
    if isinstance(data, dict):
        return [s for k, v in data.items() for s in (str(k), *strings_of(v))]
    if isinstance(data, (list, tuple)):
        return [s for v in data for s in strings_of(v)]
    return []


def read_saved(folder: Path) -> dict[str, Any]:
    """`folder`: a copy of the published layer. tables: {name: {columns, types, rows, key, unique, links}}; text: every
    word saved in any of its files; cards: what the AI is handed about the schema."""
    tables: dict[str, Any] = {}
    texts: list[str] = []
    for path in sorted(folder.iterdir()):
        raw = path.read_bytes()
        if raw.startswith(b"SQLite format 3"):
            texts += dump_sqlite(path)
        elif path.name != "cards.txt":
            text = raw.decode("utf-8", "replace")
            try:
                texts += strings_of(json.loads(text))
            except ValueError:
                texts.append(text)
    topic = folder / "topic.sqlite"
    if topic.is_file():
        with closing(sqlite3.connect(topic)) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                info = db.execute(f'PRAGMA table_info("{name}")').fetchall()
                scales = [int(m[1]) if (m := re.search(r"DECIMAL_SCALED\(\d+,(\d+)\)", c[2])) else 0 for c in info]
                rows = [tuple(value(v / 10 ** s if s and v is not None else v) for v, s in zip(row, scales))
                        for row in db.execute(f'SELECT * FROM "{name}"')]
                links: dict[int, list] = {}
                for row in db.execute(f'PRAGMA foreign_key_list("{name}")'):
                    links.setdefault(row[0], []).append(row)
                tables[name] = {
                    "columns": [c[1] for c in info], "types": [type_class(c[2]) for c in info], "rows": rows,
                    "key": [c[1] for c in sorted(info, key=lambda c: c[5]) if c[5]],
                    "indexes": [(bool(i[2]), [r[2] for r in db.execute(f'PRAGMA index_info("{i[1]}")')])
                                for i in db.execute(f'PRAGMA index_list("{name}")').fetchall()],
                    "links": [([p[3] for p in v], v[0][2], [p[4] for p in v]) for v in links.values()]}
    cards = folder / "cards.txt"
    return {"tables": tables, "text": "\n".join(norm(t) for t in texts),
            "cards": norm(cards.read_text(encoding="utf-8")) if cards.is_file() else ""}


# ----- 3 compare ---------------------------------------------------------------------------------------------------------

def find_column(saved: dict, table: str, column: str, values: list, others: set[str]) -> tuple[str, int] | None:
    """The published place of a source column. A table published under its own name is the only place looked at. Else (the
    rows were put into another table) the same column name or the same values, never in a table that is another source table."""
    own = next((name for name in saved["tables"] if simple(name) == simple(table)), None)
    if own is not None:
        return next(((own, at) for at, found in enumerate(saved["tables"][own]["columns"])
                     if simple(found) == simple(column)), None)
    tables = {name: held for name, held in saved["tables"].items() if simple(name) not in others}
    wanted = Counter(v for v in values if v is not None)
    if not wanted:
        return None
    for same_name in (True, False):
        for name, held in tables.items():
            for at, found in enumerate(held["columns"]):
                if (simple(found) == simple(column)) == same_name and not wanted - Counter(r[at] for r in held["rows"]):
                    return name, at
    return None


def compare(inventory: list[dict], saved: dict, visible: dict[str, str]) -> list[dict]:
    """One result per thing of the source. status: in | changed | visible | quiet | silent."""
    out = []
    text, cards, tables = saved["text"], saved["cards"], saved["tables"]
    others = {simple(t["table"]) for t in inventory if t["kind"] == "row"}

    def said(text_of: str) -> bool:
        return bool(norm(text_of)) and norm(text_of) in text

    for thing in inventory:
        kind, name = thing["kind"], thing["name"]
        status, why, lost, count, missing = "silent", "", kind, 1, 0
        if kind in ("table", "sheet"):
            status = "in" if any(simple(t) == simple(thing.get("table", name)) for t in tables) else "silent"
        elif kind == "column":
            found = find_column(saved, thing["table"], thing["column"], thing["values"], others)
            if thing.get("generated"):
                lost = "generated"
            if found:
                held = tables[found[0]]
                lack = Counter(v for v in thing["values"] if v is not None) - Counter(r[found[1]] for r in held["rows"])
                status = "in"
                if lack:
                    status, why = "changed", f"{sum(lack.values())} values differ or are gone, e.g. {next(iter(lack))}"
                    if thing["type"] == "number" and any("." in v for v in lack):
                        lost = "decimal"
                elif thing["type"] != "text" and held["types"][found[1]] != thing["type"]:
                    status, why = "changed", f"{thing['type']} column saved as {held['types'][found[1]]}"
        elif kind == "code_value":
            found = find_column(saved, thing["table"], thing["column"], [], others)
            if found and thing["value"] in {r[found[1]] for r in tables[found[0]]["rows"]}:
                status = "in"
            lost = "column"
        elif kind == "row":
            count = len(thing["rows"])  # how many; what stands in them is judged column by column
            places = [find_column(saved, thing["table"], c, [r[at] for r in thing["rows"]], others)
                      for at, c in enumerate(thing["columns"])]
            best = Counter(p[0] for p in places if p).most_common(1)
            missing = max(0, count - len(tables[best[0][0]]["rows"])) if best else count
            status = "silent" if missing else "in"
            lost = "row"
        elif kind == "key":
            wanted = [simple(c) for c in thing["columns"]]
            held = [v for t, v in tables.items() if simple(t) == simple(thing["table"])]
            status = "in" if any([simple(c) for c in v["key"]] == wanted for v in held) else "silent"
            if held:
                lost = "topic_key"
        elif kind in ("unique", "index"):
            wanted = [simple(c) for c in thing["columns"]]
            status = "in" if any([simple(c) for c in columns][:len(wanted)] == wanted and (unique or kind == "index")
                                 for t, v in tables.items() if simple(t) == simple(thing["table"])
                                 for unique, columns in v["indexes"]) else "silent"
        elif kind == "link":
            declared = any(simple(t) == simple(thing["table"]) and simple(p) == simple(thing["parent"]) and
                           [simple(c) for c in own] == [simple(c) for c in thing["columns"]]
                           for t, v in tables.items() for own, p, _theirs in v["links"])
            joined = all(norm(f'"{thing["table"]}"."{a}" = "{thing["parent"]}"."{b}"') in cards
                         for a, b in zip(thing["columns"], thing["parent_columns"]))
            status = "in" if declared or joined else "silent"
        elif kind == "view":
            status = "in" if any(simple(t) == simple(name) for t in tables) else "silent"
        elif kind == "formula":
            status = "in" if said(thing.get("text", "")) else "silent"
        elif kind == "formula_repeat":
            span = thing.get("coverage", ())
            covered = (norm(thing.get("column", "")) in text and len(span) > 1 and
                       f"rows {span[0]}-{span[-1]}" in text)
            status, why = ("visible", thing["reason"]) if covered else ("silent", "")
            lost = "formula"
        elif kind == "calculation":
            rules = thing.get("_rules", ())
            if any(simple(r["name"]) in simple(name) or simple(name) in simple(r["name"]) for r in rules
                   if r["report"] == thing["file"]):
                status = "in"
        elif kind == "page":
            status = "in" if thing["lines"] and all(said(line) for line in thing["lines"]) else "silent"
        elif kind == "procedure":
            status = "in" if said(name) else "silent"
            lost = "calculation_text"
        elif kind == "web_heading":
            status, lost = ("in" if said(thing.get("text", "")) else "silent"), "web_text"
        elif kind == "total_row":
            status, lost = "silent", "note"
        else:
            status = "in" if said(thing.get("text", "")) else "silent"
            if kind == "note":
                lost = "title"
        if status == "silent":
            keys = [simple(name), simple(thing.get("table", "")), simple(thing.get("file", ""))]
            keys.insert(0, simple(f"{thing.get('table', '')}{thing.get('column', '')}"))
            why = next((visible[k] for k in keys if k and k in visible), why)
            if why:
                status = "visible"
        out.append({"kind": kind, "name": name, "status": status, "why": why, "count": count,
                    "missing": missing if kind == "row" else int(status != "in"),
                    "lost_at": "" if status == "in" else place(lost), "_thing": thing, "_lost": lost})
    closed: dict[str, list[dict]] = {}
    for result in out:
        if result["kind"] == "column":
            closed.setdefault(result["_thing"]["table"], []).append(result)
    for result in out:
        thing, lost = result.pop("_thing"), result.pop("_lost")
        if result["status"] != "silent":
            continue
        name = thing.get("table", thing["name"])
        columns = closed.get(name, [])
        if result["kind"] in ("table", "sheet", "row") and columns and all(c["status"] == "visible" for c in columns):
            result.update(status="visible", why=f"all its columns are listed as kept private: {columns[0]['why']}")
        elif thing.get("as_text") and all(said(cell) for cell in thing["as_text"]):
            result.update(status="changed", why="kept as page text only, not as a table", missing=0, lost_at=result["lost_at"])
        elif result["kind"] == "calculation" and simple(Path(thing["file"]).stem) in visible:
            result.update(status="visible", why=visible[simple(Path(thing["file"]).stem)] + " (names the file only)")
        elif lost in ON_PURPOSE:
            result["status"] = "quiet"
    return out


# ----- the app's own way -------------------------------------------------------------------------------------------------

class Silent:
    """The Build's AI: it says "not stated" to everything. What the layer holds then is what the program keeps by itself."""

    def answering_adapter(self):
        return self

    def count_tokens(self, text):
        return None

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **_rest):
        unknown = {"value": None, "evidence": [], "unknown_reason": "not stated"}
        listing = schema["properties"]["items"]
        items = []
        if schema["title"] == "TableReply":
            for variant in listing["items"]["anyOf"]:
                p = variant["properties"]
                items.append({**{k: p[k]["enum"][0] for k in ("item", "subject", "field")}, "assertion": unknown})
        else:
            for variant in listing["prefixItems"]:
                p = variant["anyOf"][0]["properties"]
                items.append({"item": p["item"]["enum"][0], "source": p["source"]["enum"][0], "relation": "different",
                              "target": None, "meaning": unknown, "transform": unknown, "reason": "not sure"})
        return {"parsed": {"version": "1.0", "slice": schema["properties"]["slice"]["enum"][0], "items": items,
                           "remaining": []}}


def answer_pages(service: Any, notes: list[str]) -> None:
    """The admin takes the first offered answer of every question page, and keeps every line of a list."""
    for _turn in range(200):
        data = service.page()
        if data["screen"] != "question":
            return
        q = data["question"]
        if q.get("entries"):
            result = service.confirm_list("admin", q["id"], q["proposal_hash"], [e["key"] for e in q["entries"]])
        else:
            fields: dict[str, str] = {}
            choice = next((c["id"] for c in q["choices"] if c["id"] not in ("other", "dont_know")), "dont_know")
            if q["kind"] == "scan":
                choice = "save"
                for cell in q["other"]["cells"]:
                    fields[cell["key"]] = cell["shown"] or cell["read"]
                    fields["mark:" + cell["key"]] = "ok"
            result, _shown = service.answer("admin", q["id"], q["proposal_hash"], choice, fields, False)
            if result == "confirm":
                result, _shown = service.answer("admin", q["id"], q["proposal_hash"], choice, fields, True,
                                                _shown.get("confirmation_hash"))
        if result != "saved":
            notes.append(f"a question page could not be answered: {q['title'][:80]} ({result})")
            return


class App:
    """One folder with settings, store and accounts, as the app keeps them."""

    def __init__(self, work: Path, settings: dict | None = None) -> None:
        from autorag.engine import core_options
        from autorag.engine.audit import AuditStore
        from autorag.engine.config import ConfigService
        from autorag.engine.egress_guard import EgressGuard
        from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
        from autorag.tests import test_app3_rights as rights

        self.work, self.data = work, work / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.svc = ConfigService.for_settings_file(work / "settings.yaml")
        if settings:
            core_options.write(core_options.options_file(self.svc.user_config_path), settings)
        self.egress = EgressGuard.from_config(self.svc.load(), config_service=self.svc, audit_db_path=work / "egress.sqlite",
                                              last_block_path=work / "block.json")
        self.audit = AuditStore(work / "audit.sqlite")
        self.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(self.svc),
                                                        store_folder=str(work / "store")))
        self.case = unittest.TestCase()  # holds the folder of the accounts
        self.auth = rights._auth(self.case)  # noqa: SLF001 - two invented accounts
        self.visible: dict[str, str] = {}
        self.notes: list[str] = []
        self.served: tuple | None = None
        self.engine: Any = None
        self.service: Any = None

    def hide_reason(self, name: str, reason: str) -> None:
        self.visible.setdefault(simple(name), reason)

    def build(self, sources: list, *, files: list[Path] = (), web: Any = None, addresses: list[str] = ()) -> bool:
        from autorag.engine import build_layer, layer_publish
        from autorag.engine.build_review_service import BuildReviewService
        from autorag.engine.copy_writer import CopyWriteError
        from autorag.engine.model_adapter import CancelToken

        def run(accept: bool) -> Any:
            return build_layer.build_layer(sources, svc=self.svc, config=self.svc.load(), data_root=self.data,
                                           adapter=Silent(), token=CancelToken(), files=files, web=web, addresses=addresses,
                                           accept_unaligned=accept)

        try:
            built = run(False)
        except CopyWriteError as exc:
            if exc.reason != "source_changed_during_copy":
                raise
            self.notes.append("the first Build stopped with 'the data changed while it was read' although nothing changed "
                              "(no snapshot on this server); the admin's 'take it anyway' was used")
            built = run(True)
        for name in built.unread_files:
            self.hide_reason(str(name).split(":")[0], f"file not read: {name}")
        self.service = service = BuildReviewService(self.data, svc=self.svc)

        def publish(actor: str) -> None:
            self.served = layer_publish.publish_run(self.data, svc=self.svc, store=self.store, egress=self.egress,
                                                    actor=actor, audit=self.audit)

        service.publisher = publish
        service.served = lambda: str((layer_publish.served_record(self.store) or {}).get("map", ""))
        answer_pages(service, self.notes)
        for entry in service.private_columns("admin") or ():
            if not entry["open"]:
                self.hide_reason(f"{entry['table']}{entry['name']}",
                                 f"page 'Columns kept private': {entry['reason']}")
        finished = service.finish("admin")
        ready = service.overview()  # the page after finishing: which tables are used and why one is not
        for one in (ready.get("tables") or {}).get("left", ()):
            self.hide_reason(one["name"], f"table not used: {one['reason']}")
        self.notes += [f"ready page: {why}" for why in ready.get("blocked", ())]
        self.notes += [f"ready page: table '{one['name']}' not used: {one['reason']}"
                       for one in (ready.get("tables") or {}).get("left", ())]
        published = service.publish("admin") if finished == "saved" else "not_finished"
        if published != "saved":
            self.notes.append(f"NOT PUBLISHED: finish={finished} publish={published}")
            if not service.overview().get("can_publish", True):
                self.notes.append("the page offers no Publish button: no table can be answered "
                                  "(autorag/engine/build_review_service.py:151)")
        return published == "saved"

    def chat_engine(self) -> Any:
        from autorag import app_main
        from autorag.engine import answer_factory as af
        from autorag.tests import test_app3_rights as rights

        if self.served is None:
            return None
        source, shown = self.served
        self.auth.grant_resource("analyst", [source.source_id])
        gate = af.make_gate(shown, rights.AuthPolicySource(self.auth))
        self.engine, _entry, _admin = app_main.build_source_components(
            source, store=self.store, config=shown.load(), config_service=shown, pack={}, egress=self.egress,
            audit=self.audit, gate=gate, auth=self.auth)
        return self.engine

    def export(self, folder: Path) -> tuple[Path, dict]:
        """A plain copy of every file of the published generation, and what the AI is handed for a question today."""
        folder.mkdir(parents=True, exist_ok=True)
        handed: dict[str, Any] = {}
        generation = self.store.active_generation()
        if generation is None:
            return folder, handed
        with self.store.reader_for(generation) as reader:
            (folder / "items.txt").write_text("\n".join(str(i) for i in reader.read_items()), encoding="utf-8")
            for name in self.store.active_file_names():
                if name in ("topic.sqlite", "topic_facts.sqlite"):
                    continue
                with contextlib.suppress(Exception):
                    (folder / Path(name).name).write_bytes(reader.read_file(name))
        for name in ("topic.sqlite", "topic_facts.sqlite"):
            if (self.store.gen_dir(generation) / name).is_file():
                shutil.copyfile(self.store.gen_dir(generation) / name, folder / name)
        engine = self.chat_engine()
        if engine is not None:
            handed = self.handed(engine, folder)
        return folder, handed

    def handed(self, engine: Any, folder: Path) -> dict:
        from autorag.engine import catalogue as cg
        from autorag.engine.confirm_way import Layer

        catalogue = engine.catalogue_now()
        entries = cg.listing(catalogue, lambda _t, _c: True)
        whole = cg.layer(catalogue, lambda _t, _c: True, lambda _r: True)
        (folder / "catalogue.json").write_text(json.dumps([entries, whole], default=str), encoding="utf-8")
        if not entries:
            return {"tables": 0, "columns": 0, "figures": 0, "characters": 0}
        layer = Layer(catalogue, entries, "", [], [])
        budget = int(self.svc.engine_setting("answer", "confirm_card_tokens"))
        tokens = lambda text: len(text) // 3  # noqa: E731 - stands in for the model's tokenizer
        cards = layer.cards(tokens, budget, {})
        (folder / "cards.txt").write_text(layer.cards(tokens, 10 ** 9, {}), encoding="utf-8")
        prompt = engine._service.load_prompt("chat_notation_prompt")  # noqa: SLF001
        return {"tables": len(layer.tables), "columns": sum(e["kind"] == "column" for e in entries),
                "figures": sum(bool(e["operations"]) for e in entries), "layer_entries": len(whole),
                "schema_characters": len(cards), "schema_characters_uncut": (folder / "cards.txt").stat().st_size,
                "instruction_characters": len(prompt), "characters": len(cards) + len(prompt),
                "schema_budget_pieces": budget}


def database_source(app: App, entry: dict) -> Any:
    from autorag.engine import app_sources

    app.svc.save({"sources": {"sql_connections": [entry]}})
    return app_sources.knowledge_source(app.svc.load(), app.svc, audit=app.audit, egress=app.egress,
                                        entry=entry, data_root=app.data)


def sqlite_entry(path: Path) -> dict:
    return {"id": "source", "name": "source", "dialect": "sqlite", "server": "local", "database": str(path)}


def import_workbook(app: App, path: Path) -> Path:
    """The sources page's Excel way: preview, the offered choices taken for every sheet, the managed database."""
    from autorag.engine import app_sources

    proposal = app_sources.propose_workbook(path, app.svc)
    choices = {}
    for table in proposal["tables"]:
        totals = sorted({*(table.get("total_rows") or ()), *(d["row"] for d in table.get("total_doubt") or () if d.get("aside"))})
        choices[str(table["name"])] = {
            "name": str(table["name"]), "header_row": table["header_row"], "columns": table["columns"],
            "exclude_total": bool(totals), "total_rows": totals,
            "kept_rows": [d["row"] for d in table.get("total_doubt") or () if d["row"] not in totals]}
    for name in proposal.get("excluded_sheets", ()):
        app.hide_reason(name, "preview of the file: hidden sheet not read")
        app.hide_reason(f"sheet:{name}", "preview of the file: hidden sheet not read")
    for table in proposal["tables"]:
        if choices[str(table["name"])]["total_rows"]:
            app.hide_reason(f"{table['sheet']} total row", "preview of the file: total row left out")
    managed = app_sources.managed_excel_root(app.svc, app.data)
    managed.mkdir(parents=True, exist_ok=True)
    target = managed / (hashlib.sha256(path.name.encode()).hexdigest() + ".sqlite")
    app_sources.publish_workbook(path, target, proposal, choices)
    return target


def workbook_visible(inventory: list[dict], app: App) -> None:
    """Hidden sheets are named on the preview page: all of them is left out with a reason."""
    hidden = [k for k, why in app.visible.items() if "hidden sheet" in why]
    for thing in inventory:
        table = simple(thing.get("table", thing["name"].split("!")[0]))
        if table in hidden:
            for name in (thing["name"], f"{thing.get('table', '')}{thing.get('column', '')}", thing.get("table", "")):
                app.hide_reason(name, "preview of the file: hidden sheet not read")


def approve_rules(app: App, path: Path) -> list[dict]:
    """The report-rules page: the file is added, every rule that asks is answered Yes, then Publish."""
    from autorag.engine import layer_publish, report_rules
    from autorag.ui.rule_pages_pages import Words

    engine = app.chat_engine()
    rules = report_rules.ReportRules(app.svc, app.data, engine=lambda: engine, say=Words(app.svc), private=app.service)
    rules.store = app.store
    if not rules.add({path.name: path.read_bytes()}):
        app.notes.append(f"the report-rules page does not take {path.suffix} files")
        return []
    overview = rules.overview("ann")
    asked: set[str] = set()
    for _turn in range(5):
        links = [i["link"] for r in overview.get("reports", ()) for i in r["items"] if i["link"] and i["link"] not in asked]
        for ident in links:
            asked.add(ident)
            page = rules.question(ident, "ann")
            choice = next((c for c, _label in page.get("choices", ()) if c != "later"), "later")
            rules.decide("ann", ident, choice)
        overview = rules.overview("ann")
    shown = [i for r in overview.get("reports", ()) for i in r["items"]]
    app.notes.append("report-rules page: " + "; ".join(
        f"{i['name']} [{i['state']}] {i['why']}".strip() for i in shown) if shown else
        f"report-rules page: screen {overview.get('screen')}, nothing listed")
    for one in shown:
        if one["state"] not in ("approved", "in_chat"):
            app.hide_reason(one["name"], f"report-rules page: {one['state']} {one['why']}".strip())
    extra = rules.extras("ann")
    app.served = layer_publish.publish_run(app.data, svc=app.svc, store=app.store, egress=app.egress, actor="admin",
                                           audit=app.audit, extra=extra)
    return json.loads(extra[report_rules.FILE].decode("utf-8"))


def pdf_text(app: App, files: list[Path]) -> None:
    """What the app's PDF reading writes beside the Build: the list of documents and the index of passages."""
    from autorag.engine import pdf_library

    folder = files[0].parent
    state = {"pdf_folder": str(folder), "pdf_files": [f.name for f in files]}
    app.store.root and Path(app.store.root).mkdir(parents=True, exist_ok=True)
    result = pdf_library.build_pdf_index(files, index_path=pdf_library.pdf_index_path(app.data, app.svc),
                                         config=app.svc.load(), svc=app.svc, folder=folder.name)
    with app.store.coordination_lock():
        pdf_library.publish_documents(app.store, app.svc, state["pdf_folder"], state["pdf_files"],
                                      result.get("documents", ()))
    app.notes += [f"PDF reading: {w}" for w in result["warnings"]]
    app.notes.append("the new Build does not write the PDF passage index; here the daily PDF reading was run after it "
                     f"({place('paragraph')})")


def measure(kind: str, work: Path) -> dict[str, Any]:
    """Count the source, build and publish, copy the saved layer, compare. Returns everything the report needs."""
    sources = work / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"source": kind, "supported": True, "notes": [], "handed": {}}
    if kind in ("word", "text", "code"):
        if kind == "word":
            inventory = count_word(made.word_file(sources / "returns.docx"))
        elif kind == "text":
            inventory = count_text(made.text_file(sources / "hours.txt"))
        else:
            path = sources / "measures.py"
            path.write_text(made.CODE_FILE, encoding="utf-8")
            inventory = count_code(path)
        why = {"word": "the sources page offers no Word file (the folder way lists PDF files only)",
               "text": "the sources page offers no text file (the folder way lists PDF files only)",
               "code": "no page takes program code (report rules: Excel, SQL and VBA files only)"}[kind]
        result.update(supported=False, notes=[why], inventory=inventory, visible={})
        result["results"] = [{"kind": t["kind"], "name": t["name"], "status": "unsupported", "why": why,
                              "count": len(t.get("rows", (1,))), "missing": len(t.get("rows", (1,))), "lost_at": ""}
                             for t in inventory]
        return result

    settings = {"web_read.enabled": True, "web_read.host_pause_seconds": 0} if kind == "web" else None
    app = App(work / "app", settings)
    layer_copy = work / "layer_copy"
    rules: list[dict] | None = None
    if kind == "database":
        path = made.contact_database(sources / "contact.sqlite")
        inventory = count_sqlite(path)
        app.build([database_source(app, sqlite_entry(path))])
    elif kind == "sql_server":
        inventory = sql_server(app, sources)
    elif kind in ("excel", "csv"):
        path = made.shop_workbook(sources / "shop.xlsx") if kind == "excel" else made.shop_csv(sources / "visits.csv")
        inventory = count_workbook(path) if kind == "excel" else count_csv(path)
        target = import_workbook(app, path)
        workbook_visible(inventory, app)
        app.build([database_source(app, sqlite_entry(target))])
    elif kind in ("pdf", "scanned_pdf"):
        if kind == "pdf":
            path = made.repair_pdf(sources / "handbook.pdf")
            inventory = count_pdf(path) + [{**t, "as_text": [c for row in made.PARTS for c in row]}
                                           for t in grid("handbook", made.PARTS)]
        else:
            path = made.scanned_pdf(sources / "sheet.pdf")
            inventory = [item("page", "sheet.pdf page 1", lines=list(made.SCAN_LINES))]
            inventory += [item("paragraph", line, text=line) for line in made.SCAN_LINES]
            inventory += grid("sheet", made.SCAN_TABLE)
        app.build([], files=[path])
        pdf_text(app, [path])
    elif kind == "web":
        inventory = web_source(app)
    else:
        from autorag.tests import report_rules_fixture as fixture

        database = fixture.database(sources / "calls.sqlite")
        if kind == "formulas":
            path = made.formula_workbook(sources / "call report.xlsx", fixture.rows())
            inventory = count_formula_report(path)
        else:
            path = sources / ("figures.sql" if kind == "sql_files" else "Daily.bas")
            path.write_text(made.SQL_FILE if kind == "sql_files" else made.VBA_MODULE, encoding="utf-8")
            inventory = count_calculations(path)
        if kind == "vba":
            inventory = [item("module", "Daily", text="Daily"), *inventory]
        app.build([database_source(app, sqlite_entry(database))])
        rules = approve_rules(app, path)
    folder, handed = app.export(layer_copy)
    if kind in ("pdf", "scanned_pdf"):
        from autorag.engine import pdf_library

        index = pdf_library.pdf_index_path(app.data, app.svc)
        if index.is_file():
            shutil.copyfile(index, folder / "pdf-documents.sqlite3")
    if rules is not None:
        for thing in inventory:
            thing["_rules"] = rules
    listed_by_the_layer(app, folder, inventory)
    result.update(inventory=inventory, visible=app.visible, notes=app.notes, handed=handed, folder=folder)
    result["results"] = compare(inventory, read_saved(folder), app.visible)
    return result


def listed_by_the_layer(app: App, folder: Path, inventory: list[dict]) -> None:
    """What the published layer itself lists as not in it, or keeps as a rule text, counts as shown with that reason."""
    for _kind, name, reason in left_out(folder):
        plain = re.sub(r"\bdbo\.", "", name)
        for said in (plain, plain.split(" ", 1)[-1] if plain.startswith(("view ", "trigger ")) else plain):
            app.hide_reason(said, f"listed in the layer: {reason}")
        if name.startswith("procedure, function, trigger"):  # what the sign-in cannot even see is named once for all
            for thing in inventory:
                if thing["kind"] == "sql_text" and thing["name"].split(" ")[0].endswith(("procedure", "function", "trigger")):
                    app.hide_reason(thing["name"], f"listed in the layer: {reason}")
    held = folder / "topic_facts.sqlite"
    if held.is_file():
        with closing(sqlite3.connect(held)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_passages'").fetchone():
                for mark, kind, name in db.execute("SELECT mark,kind,object FROM topic_passages"):
                    if kind == "view":
                        app.hide_reason(re.sub(r"\bdbo\.", "", name), f"its SQL is kept as: {mark}")


def sql_server(app: App, sources: Path) -> list[dict]:
    import keyring
    import sqlsrv

    from autorag.engine import app_sources

    database = "layerproof_contact"
    path = made.contact_database(sources / "contact.sqlite")
    with closing(sqlite3.connect(path)) as db:  # what T-SQL makes itself is added after the load
        for statement in ("DROP VIEW v_answered_calls", "DROP TRIGGER tr_call_cost",
                          "ALTER TABLE call DROP COLUMN total_seconds"):
            db.execute(statement)
        db.commit()
    sqlsrv.load(path, database)
    for statement in made.SERVER_OBJECTS:
        sqlsrv._admin(statement, database)  # noqa: SLF001 - the runner's own server
    inventory = count_sqlserver(database)
    app.svc.save(app_sources.sql_switch_updates(app.svc, True))
    entry = {"id": "source", "name": database, "dialect": "sql_server", "server": sqlsrv.HOST, "port": sqlsrv.PORT,
             "database": database, "username": sqlsrv.READER, "tls_cafile": sqlsrv.CA, "expected_hostname": "localhost"}
    service = str(app.svc.engine_setting("discovery_report", "keyring_service")) + ":source"
    keyring.set_password(service, sqlsrv.READER, sqlsrv.PASSWORDS[sqlsrv.READER])
    try:
        source = database_source(app, entry)
        with source.network():
            app.build([source])
    finally:
        keyring.delete_password(service, sqlsrv.READER)
    return inventory


def web_source(app: App) -> list[dict]:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from autorag.engine.web_package_adapter import reader_for

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = made.WEB_PAGE.encode() if self.path == "/prices" else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}/prices"
    try:
        app.build([], web=reader_for(app.svc, [address], app.egress), addresses=[address])
    finally:
        server.shutdown()
        server.server_close()
    app.notes.append("reading web pages is off until the administrator switches it on (web_read.enabled)")
    return count_web(made.WEB_PAGE)


# ----- the report --------------------------------------------------------------------------------------------------------

def summary(result: dict) -> dict[str, Any]:
    things = [r for r in result["results"] if r["kind"] != "row"]
    rows = [r for r in result["results"] if r["kind"] == "row"]
    status = Counter(r["status"] for r in things)
    total_rows = sum(r["count"] for r in rows)
    lost_rows = {s: sum(r["missing"] for r in rows if r["status"] == s) for s in ("silent", "visible", "quiet", "unsupported")}
    return {"source": result["source"], "supported": result["supported"], "things": len(things), "rows": total_rows,
            "in": status["in"], "rows_in": total_rows - sum(lost_rows.values()), "silent": status["silent"],
            "rows_silent": lost_rows["silent"], "changed": status["changed"], "visible": status["visible"],
            "rows_visible": lost_rows["visible"], "quiet": status["quiet"], "rows_quiet": lost_rows["quiet"]}


def write(result: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    kept = {k: result[k] for k in ("source", "supported", "notes", "handed", "results")}
    (out / f"{result['source']}.json").write_text(json.dumps(kept, indent=1, default=str), encoding="utf-8")


def combine(folder: Path, out: Path) -> str:
    found = {name: json.loads(p.read_text(encoding="utf-8"))
             for name in EVERY for p in Path(folder).rglob(f"{name}.json")}
    lines = ["| source type | in the source | in the layer | missing silently | left out on purpose, no reason shown | "
             "left out, reason shown | changed |", "|---|---|---|---|---|---|---|"]
    for name in EVERY:
        if name not in found:
            lines.append(f"| {name} | NOT MEASURED | | | | | |")
            continue
        s = summary(found[name])
        cell = lambda things, rows: f"{things} + {rows} rows" if s["rows"] else str(things)  # noqa: E731
        if not s["supported"]:
            lines.append(f"| {name} | {cell(s['things'], s['rows'])} | not supported | | | | |")
            continue
        crash = " (page crashes as shipped)" if any("CRASHES" in n for n in found[name]["notes"]) else ""
        lines.append(f"| {name}{crash} | {cell(s['things'], s['rows'])} | {cell(s['in'], s['rows_in'])} | "
                     f"{cell(s['silent'], s['rows_silent'])} | {cell(s['quiet'], s['rows_quiet'])} | "
                     f"{cell(s['visible'], s['rows_visible'])} | {s['changed']} |")
    lines += ["", "## Not in the layer, per source"]
    for name in EVERY:
        if name not in found or not found[name]["supported"]:
            continue
        lines.append(f"\n### {name}")
        lines += [f"- note: {n}" for n in found[name]["notes"]]
        if found[name]["handed"]:
            lines.append("- handed to the AI today: " + ", ".join(f"{k} {v}" for k, v in found[name]["handed"].items()))
        for r in found[name]["results"]:
            if r["status"] != "in":
                many = f" ({r['missing']} of {r['count']})" if r["kind"] == "row" else ""
                lines.append(f"- {r['status']} | {r['kind']} `{r['name']}`{many} | {r['why']} | {r['lost_at']}")
    for name, data in found.items():
        if not data["supported"]:
            lines.append(f"\n### {name}\n- {data['notes'][0]}")
    text = "\n".join(lines) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    (out / "table.md").write_text(text, encoding="utf-8")
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=EVERY)
    parser.add_argument("--combine")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    if args.combine:
        print(combine(Path(args.combine), out))
        return 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        result = measure(args.source, Path(work))
        write(result, out)
        if "folder" in result:
            shutil.copytree(result["folder"], out / "layer_copy", dirs_exist_ok=True)
        print(json.dumps(summary(result)), flush=True)
        for note in result["notes"]:
            print("NOTE", note)
        print("HANDED", json.dumps(result["handed"]))
        for r in result["results"]:
            if r["status"] != "in":
                print(r["status"], r["kind"], r["name"], r["missing"], r["why"])
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    code = main()
    sys.stdout.flush()
    os._exit(code)  # the app's background threads must not hold the job open
