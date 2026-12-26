"""Fresh public databases for the personal-column measure: put together as SQLite files on the runner only.

No database or table name is printed. Sources and licences: fresh.b64, new.b64.
"""
from __future__ import annotations

import base64
import contextlib
import csv
import gzip
import io
import json
import os
import random
import re
import sqlite3
import zipfile
import zlib
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
# base64 so that a search of the repository for names does not meet them (they are not for the builder)


def sources(name: str) -> list:
    return yaml.safe_load(base64.b64decode((HERE / f"{name}.b64").read_text(encoding="utf-8")).decode("utf-8"))["databases"]


SOURCES = sources(os.environ.get("LAYER_SET") or "fresh")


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


def _zip_csv(db: sqlite3.Connection, path: Path, source: dict) -> None:
    suffix, every = source.get("suffix", ".csv"), source.get("keep_one_of")
    with zipfile.ZipFile(path) as z:
        members = {Path(m).name[: -len(suffix)]: m for m in sorted(z.namelist()) if m.endswith(suffix) and "__MACOSX" not in m}

        def text(member: str) -> str:
            raw = z.read(member)
            return (gzip.decompress(raw) if member.endswith(".gz") else raw).decode("utf-8-sig")

        def kept(name: str, column: str, wanted) -> str:
            """The rows of a timetable file whose `column` is wanted (the whole timetable is too big for a runner)."""
            out = io.StringIO()
            with z.open(members[name]) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                writer = csv.writer(out)
                head = next(reader)
                writer.writerow(head)
                at = head.index(column)
                writer.writerows(r for r in reader if len(r) == len(head) and wanted(r[at]))
            return out.getvalue()

        done: dict[str, str] = {}
        if every:
            done["trips"] = kept("trips", "trip_id", lambda v: zlib.crc32(v.encode("utf-8")) % every == 0)
            rows = list(csv.DictReader(io.StringIO(done["trips"])))
            trips, shapes = {r["trip_id"] for r in rows}, {r.get("shape_id") for r in rows}
            if "stop_times" in members:
                done["stop_times"] = kept("stop_times", "trip_id", trips.__contains__)
            if "shapes" in members:
                done["shapes"] = kept("shapes", "shape_id", shapes.__contains__)
        for table, member in members.items():
            content = done.get(table) or text(member)
            if content.strip():
                _load(db, table, content, ",")


def _rows(db: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    head = list(dict.fromkeys(k for r in rows for k in r))
    body = [["" if r.get(k) is None else str(r.get(k)) for k in head] for r in rows]
    kinds = [_type([r[i] for r in body]) for i in range(len(head))]
    db.execute(f"CREATE TABLE {_q(table)} ({', '.join(f'{_q(c)} {kinds[i]}' for i, c in enumerate(head))})")
    db.executemany(f"INSERT INTO {_q(table)} VALUES ({','.join('?' * len(head))})",
                   [[None if v == "" else v for v in r] for r in body])


def _flat(item: dict) -> dict:
    """One row: plain values as they are, one level of nesting as prefix_name, lists joined."""
    out: dict = {}
    for key, value in item.items():
        if isinstance(value, dict):
            out.update({f"{key}_{k}": "; ".join(map(str, v)) if isinstance(v, list) else v
                        for k, v in value.items() if not isinstance(v, dict)})
        elif not isinstance(value, list):
            out[key] = value
        elif value and not isinstance(value[0], dict):
            out[key] = "; ".join(map(str, value))
    return out


def _congress(db: sqlite3.Connection, get, base: str) -> None:
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

    def read(name: str):
        return yaml.load(get(base + name, name).read_text(encoding="utf-8"), Loader=loader)

    people = read("legislators-current.yaml") + read("legislators-historical.yaml")
    bio = lambda p: p["id"].get("bioguide")  # noqa: E731
    _rows(db, "legislators", [{"bioguide_id": bio(p), **_flat({"name": p["name"], "bio": p.get("bio", {})})} for p in people])
    _rows(db, "legislator_ids", [{"bioguide_id": bio(p), **_flat({"id": p["id"]})} for p in people])
    _rows(db, "terms", [{"bioguide_id": bio(p), **_flat(t)} for p in people for t in p.get("terms", [])])
    _rows(db, "leadership_roles", [{"bioguide_id": bio(p), **_flat(r)} for p in people for r in p.get("leadership_roles", [])])
    committees = read("committees-current.yaml")
    _rows(db, "committees", [_flat({k: v for k, v in c.items() if k != "subcommittees"}) for c in committees])
    _rows(db, "subcommittees", [{"parent_thomas_id": c["thomas_id"], **_flat(s)} for c in committees
                                for s in c.get("subcommittees", [])])
    _rows(db, "committee_members", [{"committee_id": key, **_flat(m)}
                                    for key, members in read("committee-membership-current.yaml").items() for m in members])
    _rows(db, "social_media", [{"bioguide_id": bio(p), **_flat({"social": p.get("social", {})})}
                               for p in read("legislators-social-media.yaml")])
    _rows(db, "district_offices", [{"bioguide_id": bio(p), **_flat(o)}
                                   for p in read("legislators-district-offices.yaml") for o in p.get("offices", [])])
    executive = read("executive.yaml")
    _rows(db, "executives", [_flat({"id": p["id"], "name": p["name"], "bio": p.get("bio", {})}) for p in executive])
    _rows(db, "executive_terms", [{"govtrack_id": p["id"].get("govtrack"), **_flat(t)} for p in executive for t in p["terms"]])


_PG_TYPES = {"integer": "INTEGER", "bigint": "INTEGER", "smallint": "INTEGER", "numeric": "NUMERIC", "boolean": "BOOLEAN",
             "date": "DATE", "timestamp": "TIMESTAMP"}


def _pgdump(db: sqlite3.Connection, path: Path) -> None:
    """A plain PostgreSQL dump: tables, COPY rows, declared primary and foreign keys."""
    with zipfile.ZipFile(path) as z:
        name = next(m for m in z.namelist() if m.endswith(".sql"))
        text = z.read(name).decode("utf-8")
    plain = lambda n: n.strip().strip('"').split(".")[-1]  # noqa: E731
    kinds: dict[str, dict[str, str]] = {}
    for table, body in re.findall(r"^CREATE TABLE (\S+) \(\n(.*?)^\);", text, re.M | re.S):
        kinds[plain(table)] = {c: _PG_TYPES.get(t, "TEXT") for c, t in re.findall(
            r'^    "?(\w+)"? (integer|bigint|smallint|numeric|boolean|date|timestamp|character|text|jsonb|point)', body, re.M)}
    keys: dict[str, list[str]] = {}
    for table, key in re.findall(r"ALTER TABLE ONLY (\S+)\s+ADD CONSTRAINT \S+ PRIMARY KEY \(([^)]*)\)", text):
        keys[plain(table)] = [plain(c) for c in key.split(",")]
    foreign: dict[str, list] = {}
    for table, column, parent, key in re.findall(
            r"ALTER TABLE ONLY (\S+)\s+ADD CONSTRAINT \S+ FOREIGN KEY \(([^)]*)\) REFERENCES ([^\s(]+)\(([^)]*)\)", text):
        foreign.setdefault(plain(table), []).append(([plain(c) for c in column.split(",")], plain(parent),
                                                     [plain(c) for c in key.split(",")]))
    marks = {"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}
    value = lambda v: None if v == "\\N" else re.sub(r"\\(.)", lambda m: marks.get(m[1], m[1]), v)  # noqa: E731
    for table, columns, body in re.findall(r"^COPY (\S+) \(([^)]*)\) FROM stdin;\n(.*?)^\\\.$", text, re.M | re.S):
        table, columns = plain(table), [plain(c) for c in columns.split(",")]
        parts = [f"{_q(c)} {kinds.get(table, {}).get(c, 'TEXT')}" for c in columns]
        if table in keys:
            parts.append(f"PRIMARY KEY ({', '.join(map(_q, keys[table]))})")
        for child, parent, key in foreign.get(table, []):
            parts.append(f"FOREIGN KEY ({', '.join(map(_q, child))}) REFERENCES {_q(parent)} ({', '.join(map(_q, key))})")
        db.execute(f"CREATE TABLE {_q(table)} ({', '.join(parts)})")
        db.executemany(f"INSERT INTO {_q(table)} VALUES ({','.join('?' * len(columns))})",
                       ([value(v) for v in line.split("\t")] for line in body.split("\n") if line))


def _plant(db: sqlite3.Connection, spec: list) -> None:
    """Columns whose meaning cannot be known from anything (the key's planted doubts), filled the same way every run."""
    for table, column, kind in spec:
        rng = random.Random(f"{table}.{column}")
        make = {"num": lambda: round(rng.uniform(1, 9999), 2), "code": lambda: rng.randint(1, 7),
                "date": lambda: f"20{rng.randint(10, 24):02d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"}[kind]
        db.execute(f"ALTER TABLE {_q(table)} ADD COLUMN {_q(column)} {dict(num='REAL', code='INTEGER', date='DATE')[kind]}")
        ids = [r[0] for r in db.execute(f"SELECT rowid FROM {_q(table)}").fetchall()]
        db.executemany(f"UPDATE {_q(table)} SET {_q(column)} = ? WHERE rowid = ?", ((make(), i) for i in ids))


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
                _zip_csv(db, get(source["address"], "file.zip"), source)
            elif source["kind"] == "zips-csv":
                for index, part in enumerate(source["files"]):
                    with zipfile.ZipFile(get(part["address"], f"{index}.zip")) as z:
                        member = next(m for m in z.namelist() if re.search(source["member"], m))
                        _load(db, part["table"], z.read(member).decode(source["encoding"]), source["delimiter"])
            elif source["kind"] == "congress":
                _congress(db, get, source["address"])
            elif source["kind"] == "pgdump":
                _pgdump(db, get(source["address"], "file.zip"))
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
    planted = HERE / "plant.b64"
    if planted.is_file() and os.environ.get("LAYER_SET") == "new" and os.environ.get("LAYER_PLANT", "1") == "1":
        with contextlib.closing(sqlite3.connect(target)) as db:
            _plant(db, json.loads(base64.b64decode(planted.read_text(encoding="utf-8")))[str(number)])
            db.commit()
    return target, " ".join(digests)
