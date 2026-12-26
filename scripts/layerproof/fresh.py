"""Fresh public databases for the personal-column measure: put together as SQLite files on the runner only.

No database or table name is printed. Sources and licences: fresh.yaml.
"""
from __future__ import annotations

import base64
import contextlib
import csv
import io
import re
import sqlite3
import zipfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
# base64 so that a search of the repository for names does not meet them (they are not for the builder)
SOURCES = yaml.safe_load(base64.b64decode((HERE / "fresh.b64").read_text(encoding="utf-8")).decode("utf-8"))["databases"]


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _type(values: list[str]) -> str:
    filled = [v for v in values if v != ""]
    if not filled:
        return "TEXT"
    if all(re.fullmatch(r"-?(0|[1-9]\d{0,17})", v) for v in filled):
        return "INTEGER"
    if all(re.fullmatch(r"-?(0|[1-9]\d*)(\.\d+)?", v) for v in filled):
        return "REAL"
    if all(re.fullmatch(r"\d{4}-\d\d-\d\d", v) for v in filled):
        return "DATE"
    return "TEXT"


def _load(db: sqlite3.Connection, table: str, text: str, delimiter: str) -> None:
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    head, body = rows[0], [r for r in rows[1:] if len(r) == len(rows[0])]
    day_first = re.compile(r"(\d\d)/(\d\d)/(\d{4})$")
    body = [[day_first.sub(r"\3-\2-\1", v.strip()) for v in r] for r in body]
    kinds = [_type([r[i] for r in body]) for i in range(len(head))]
    key = head.index("Id") if "Id" in head and len({r[head.index("Id")] for r in body}) == len(body) else -1
    columns = ", ".join(f"{_q(c)} {kinds[i]}{' PRIMARY KEY' if i == key else ''}" for i, c in enumerate(head))
    db.execute(f"CREATE TABLE {_q(table)} ({columns})")
    db.executemany(f"INSERT INTO {_q(table)} VALUES ({','.join('?' * len(head))})",
                   [[None if v == "" else v for v in r] for r in body])


def build(number: int, work: Path, download) -> tuple[Path, str]:
    """(SQLite file, sha256 of what was downloaded) of fresh database `number`."""
    source = SOURCES[number]
    target = work / f"fresh-{number}.sqlite"
    raw = work / f"raw-{number}"
    raw.mkdir()
    digests = []

    def get(address: str, name: str) -> Path:
        path = raw / name
        digests.append(download(address, path))
        return path

    if source["kind"] == "sqlite":
        get(source["address"], "file").replace(target)
    else:
        with contextlib.closing(sqlite3.connect(target)) as db:
            if source["kind"] == "zip-csv":
                with zipfile.ZipFile(get(source["address"], "file.zip")) as z:
                    for member in sorted(z.namelist()):
                        if member.endswith(".csv") and "__MACOSX" not in member:
                            _load(db, Path(member).stem, z.read(member).decode("utf-8-sig"), ",")
            elif source["kind"] == "csv":
                for index, part in enumerate(source["files"]):
                    text = get(part["address"], f"{index}.csv").read_bytes().decode("utf-8-sig")
                    _load(db, part["table"], text, source["delimiter"])
            else:  # sql dumps of insert statements, with our own table definitions
                for statement in source["create"]:
                    db.execute(statement)
                for index, address in enumerate(source["inserts"]):
                    db.executescript(get(address, f"{index}.sql").read_text(encoding="utf-8"))
            db.commit()
    return target, " ".join(digests)
