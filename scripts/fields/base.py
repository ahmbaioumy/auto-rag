"""Invented test companies: what every company module shares. DEVELOPMENT sets (builders may read them).

A company module has NAME, FIELD, SEED, CONFIRMED (figure -> the definition the admin confirmed), tables(rng)
-> {table: (column DDL, rows)} and questions(t) -> [question], t = {table: [dict]}. Every answerable question has a key
twice: SQL over the database (SQLite) and, separately, Python over the generated rows. No company here is real."""
from __future__ import annotations

import collections
import datetime as dt
import sqlite3
from contextlib import closing
from pathlib import Path

FIRST = ("Ada", "Bilal", "Carla", "Deniz", "Elif", "Farid", "Gina", "Hadi", "Ines", "Jonas", "Karim", "Lina", "Mona",
         "Nils", "Omar", "Pia", "Rami", "Sara", "Tarek", "Vera", "Wael", "Yara")
LAST = ("Abbot", "Brandt", "Castel", "Dorn", "Ekman", "Falk", "Greer", "Holm", "Iversen", "Jarvis", "Kessel", "Lorne")


class Tie(Exception):
    """A ranked key whose last place is shared: doubtful."""


def day(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def days(first: str, last: str):
    at, end = day(first), day(last)
    while at <= end:
        yield at
        at += dt.timedelta(days=1)


def person(rng) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def q(ident: str, role: str, sentence: str, sql: str, second, after: str | None = None, uses: str = "",
      doubt: str = "") -> dict:
    row = {"id": ident, "role": role, "sentence": sentence, "sql": sql, "second": second, "uses": uses, "doubt": doubt}
    if after:
        row["after"] = after
    return row


def no(ident: str, role: str, sentence: str, kind: str, why: str, after: str | None = None) -> dict:
    """kind: "refuse" (the data cannot say it, or must not) | "ask" (several readings: a question back)."""
    row = {"id": ident, "role": role, "sentence": sentence, "sql": kind, "second": None, "why": why, "doubt": ""}
    if after:
        row["after"] = after
    return row


# -- the second calculation -------------------------------------------------------------------------------------------
def total(rows, column: str):
    return sum(r[column] or 0 for r in rows)


def pct(top: float, bottom: float) -> float:
    return 100.0 * top / bottom


def group(rows, key, figure) -> dict:
    found = collections.defaultdict(list)
    for r in rows:
        found[key(r)].append(r)
    return {k: figure(v) for k, v in found.items()}


def listed(figures: dict) -> list[tuple]:
    return [(k, v) for k, v in sorted(figures.items(), key=lambda kv: str(kv[0]))]


def top(figures: dict, n: int = 1, lowest: bool = False) -> list[tuple]:
    order = sorted(figures.items(), key=lambda kv: kv[1], reverse=not lowest)
    if len(order) > n and abs(order[n - 1][1] - order[n][1]) < 1e-9:
        raise Tie(f"place {n} is shared: {order[n - 1]} {order[n]}")
    return order[:n]


# -- files -------------------------------------------------------------------------------------------------------------
def write_sqlite(path: Path, tables: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db:
        for name, (ddl, rows) in tables.items():
            db.execute(f"CREATE TABLE {name} ({ddl})")
            if rows:
                db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)
        db.commit()


def columns(ddl: str) -> list[tuple[str, str]]:
    """[(column, type word)] of a column list without table constraints."""
    return [(part.split()[0], part.split()[1].upper()) for part in ddl.split(",")]


def as_dicts(tables: dict) -> dict:
    return {name: [dict(zip([c for c, _ in columns(ddl)], row)) for row in rows] for name, (ddl, rows) in tables.items()}
