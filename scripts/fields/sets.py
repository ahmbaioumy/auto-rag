"""The development sets of the invented companies: build, check every key twice, list the doubtful ones.

    python -m scripts.fields.sets check OUTPUT-FOLDER [company ...]
    python -m scripts.fields.sets sqlserver OUTPUT-FOLDER        (GitHub runner only: scripts/sqlserver/setup.ps1 first)
"""
from __future__ import annotations

import collections
import hashlib
import importlib
import json
import math
import random
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import base

COMPANIES = ("cc_a", "cc_b", "telecom", "food", "fintech", "market")


def company(name: str):
    return importlib.import_module(f"{__package__}.{name}")


def generate(name: str) -> dict:
    module = company(name)
    return module.tables(random.Random(module.SEED))


def fingerprint(tables: dict) -> str:
    return hashlib.sha256(repr(sorted(tables.items())).encode()).hexdigest()[:16]


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)
    return str(a) == str(b)


def _ordered(rows: list) -> list:
    return sorted(rows, key=lambda r: ([str(c) for c in r if isinstance(c, str)], [c for c in r if not isinstance(c, str)]))


def _alike(first: list, again: list) -> bool:
    if len(first) != len(again):
        return False
    return all(len(x) == len(y) and all(_same(a, b) for a, b in zip(x, y))
               for x, y in zip(_ordered(first), _ordered(again)))


def build(name: str, folder: Path) -> tuple[list[dict], Path]:
    """(questions for the walk, the SQLite file). Every answerable key is calculated twice; a key that does not agree,
    is empty or has a shared last place carries `doubtful_key` and the walk shows it as a fault, never as a score."""
    module = company(name)
    tables = generate(name)
    path = folder / f"{name}.sqlite"
    base.write_sqlite(path, tables)
    rows = []
    with closing(sqlite3.connect(path)) as db:
        for row in module.questions(base.as_dicts(tables)):
            row = dict(row)
            second = row.pop("second")
            row["database"] = name
            if second is not None:
                bad = ""
                try:
                    first = db.execute(row["sql"]).fetchall()
                    again = second()
                    again = again if isinstance(again, list) else [(again,)]
                    if not first or any(c is None for r in first for c in r):
                        bad = "SQL gives no value"
                    elif not _alike(first, again):
                        bad = f"the two calculations differ: {first[:3]} / {again[:3]}"
                    row["key_rows"] = [list(r) for r in first]
                except Exception as error:  # noqa: BLE001 - shown in the doubtful list
                    bad = f"{type(error).__name__}: {error}"[:300]
                if bad:
                    row["doubtful_key"] = bad
            rows.append(row)
    ids = {r["id"] for r in rows}
    if len(ids) != len(rows) or any(r.get("after") and r["after"] not in ids for r in rows):
        raise ValueError(f"{name}: a question id is used twice or a follow-up points nowhere")
    return rows, path


def check(out: Path, names: tuple[str, ...]) -> int:
    out.mkdir(parents=True, exist_ok=True)
    broken, lines = 0, ["# Questions with a doubtful key (development sets)", "",
                        "BROKEN = the two calculations do not give one clear key. WORDING = the key is calculated twice and "
                        "agrees, but the sentence can also be read another way (the reading used is said).", ""]
    count: collections.Counter = collections.Counter()
    for name in names:
        rows, path = build(name, out)
        module = company(name)
        data = fingerprint(generate(name))
        if data != fingerprint(generate(name)):
            raise ValueError(f"{name}: the generator is not repeatable")
        kinds = collections.Counter(r["sql"] if r["sql"] in ("refuse", "ask") else "answer" for r in rows)
        with closing(sqlite3.connect(path)) as db:
            tables = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            size = sum(db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables)
        count.update(kinds)
        count[module.FIELD] += len(rows)
        print(f"COMPANY {name} field={module.FIELD!r} tables={len(tables)} rows={size} data={data} questions={len(rows)} "
              f"{dict(kinds)}", flush=True)
        for row in rows:
            if row.get("doubtful_key"):
                broken += 1
                lines.append(f"- BROKEN {name} {row['id']} \"{row['sentence']}\": {row['doubtful_key']}")
            elif row["doubt"]:
                lines.append(f"- WORDING {name} {row['id']} \"{row['sentence']}\": {row['doubt']}")
        (out / f"questions-{name}.json").write_text(json.dumps(
            {"company": name, "field": module.FIELD, "confirmed": module.CONFIRMED, "questions": rows},
            indent=1) + "\n", encoding="utf-8")
    (out / "DOUBTFUL.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines), flush=True)
    print(f"TOTAL {dict(count)} broken keys {broken}", flush=True)
    return int(broken > 0)


def _plain(row, cols) -> tuple:
    out = []
    for value, (_, kind) in zip(row, cols):
        if value is None:
            out.append(None)
        elif kind == "DATE":
            out.append(str(value)[:10])
        elif kind == "DATETIME":
            out.append(str(value)[:19] if len(str(value)) > 16 else str(value)[:16] + ":00")
        elif kind == "REAL":
            out.append(round(float(value), 6))
        else:
            out.append(value)
    return tuple(out)


def sqlserver(out: Path) -> int:
    """Every company into SQL Server, read back row by row: the same data as the SQLite file, so the same keys."""
    import os
    import subprocess

    import pytds

    port, ca = int(os.environ["CORECHECK_SQL_PORT"]), os.environ["CORECHECK_SQL_CA"]
    password = "Fw!" + hashlib.sha256(os.urandom(16)).hexdigest()[:24]
    types = {"INTEGER": "BIGINT", "REAL": "FLOAT", "TEXT": "NVARCHAR(200)", "DATE": "DATE", "DATETIME": "DATETIME2(0)"}
    wrong = 0

    def connect(database: str = "master"):
        return pytds.connect(dsn="localhost", port=port, database=database, user="fields", password=password, cafile=ca,
                             validate_host=True, autocommit=True)

    subprocess.run(["sqlcmd", "-S", f"localhost,{port}", "-E", "-C", "-b", "-Q",
                    f"CREATE LOGIN fields WITH PASSWORD='{password}', CHECK_POLICY=OFF; "
                    "ALTER SERVER ROLE sysadmin ADD MEMBER fields"], check=True)
    for name in COMPANIES:
        tables = generate(name)
        with connect() as db, db.cursor() as cur:
            cur.execute(f"CREATE DATABASE fields_{name}")
        with connect(f"fields_{name}") as db, db.cursor() as cur:
            for table, (ddl, rows) in tables.items():
                cols = base.columns(ddl)
                cur.execute(f"CREATE TABLE [{table}] ({', '.join(f'[{c}] {types[k]}' for c, k in cols)})")
                size = 2000 // len(cols)  # one statement takes about 2,000 values
                for at in range(0, len(rows), size):
                    block = rows[at:at + size]
                    marks = ",".join("(" + ",".join(["%s"] * len(cols)) + ")" for _ in block)
                    cur.execute(f"INSERT INTO [{table}] VALUES {marks}", tuple(c for r in block for c in r))
                cur.execute(f"SELECT * FROM [{table}]")
                back = collections.Counter(_plain(r, cols) for r in cur.fetchall())
                same = back == collections.Counter(_plain(r, cols) for r in rows)
                wrong += not same
                print(f"SQLSERVER {name}.{table} rows={len(rows)} {'same' if same else 'DIFFERENT'}", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    print(f"TOTAL tables that differ: {wrong}", flush=True)
    return int(wrong > 0)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    what, folder = sys.argv[1], Path(sys.argv[2])
    raise SystemExit(sqlserver(folder) if what == "sqlserver" else check(folder, tuple(sys.argv[3:]) or COMPANIES))
