"""A published topic table answered by the app's own engine: what is proven, and the decimals kept as whole numbers.

The topic file holds the ONE table of an approved group, its indexes and its readiness. A question about columns or periods
that are not proven is refused with the reasons; nothing is added up over a gap."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import closing, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import plain_tables
from autorag.engine import private_codes
from autorag.engine.config import ConfigService
from autorag.engine.execution_map import Readiness, check_period, read_readiness

FILE_NAME = "topic.sqlite"
FACTS_NAME = "topic_facts.sqlite"


@dataclass(frozen=True)
class TopicFacts:
    table: str
    ready: Readiness
    ids: dict[str, str]  # column name -> column id
    scales: dict[tuple[str, str], int]  # (table, column name) -> decimals of a whole number
    private: frozenset[str] = frozenset()  # column names held as one-way codes: only different ones are counted
    unshared: frozenset[str] = frozenset()  # key columns not proven to mean the same in every database

    named: dict[str, str] = field(default_factory=dict)  # id column -> the approved column that is the NAME of that thing
    # a list of states: (date column, the columns that name the thing; none = not proven, the lines that stand twice)
    state: tuple[str, tuple[str, ...], int] | None = None
    units: dict[tuple[str, str], str] = field(default_factory=dict)  # (table, column name) -> the unit the admin confirmed

    def of(self, table: str) -> "TopicFacts":
        return self

    def refuse_private(self, asked: Any) -> None:
        """A private column is never shown, filtered, grouped or compared; the true reason is said."""
        def name(entry: str) -> str:
            return entry.rpartition(".")[2]

        used = [*(entry for entry, _value in asked.filters), *asked.split, asked.date_column]
        for entry in [*used, asked.column]:  # an equal key may be another thing in another database: not told apart
            if entry and name(entry) in self.unshared:
                why = str(ConfigService().engine_setting("topic_table", "texts")["identity_unshared"])
                raise cg.Refused(cg.TOPIC, why=why.format(column=name(entry)))
        if asked.operation != gm.DIFFERENT:
            used.append(asked.column)
        for entry in used:
            if entry and name(entry) in self.private:
                why = str(ConfigService().engine_setting("topic_table", "texts")["private_column"])
                raise cg.Refused(cg.TOPIC, why=why.format(column=name(entry)))
    named: dict[str, str] = field(default_factory=dict)  # id column -> the approved column that is the NAME of that thing

    def unproven_state(self) -> str:
        """Why no figure of this list of states is given ("" = it is one that is proven, or no such list)."""
        if self.state is None or self.state[1]:
            return ""
        texts = ConfigService().engine_setting("topic_table", "texts")
        return str(texts["state_twice" if self.state[2] > 0 else "state_no_thing"]).format(table=self.table, count=self.state[2])

    def require(self, prepared: Any, period: tuple[dt.date, dt.date] | None) -> None:
        """Refused unless every column the plan reads is proven over the asked days (all days of the data when none)."""
        columns = [self.ids[column] for table, column in prepared.columns if table == self.table and column in self.ids]
        values = []
        for entry, value in prepared.plan.filters:
            column = entry.rpartition(".")[2]
            key = (self.ids.get(column, ""), value)
            if key in self.ready.code_values:
                values.append(key)
        if period is None:
            date = self.ready.date_column_id
            spans = [*self.ready.proven.get(date, ()),
                     *((b.start, b.end) for b in self.ready.blocks if b.start is not None)]
            if not spans:
                raise cg.Refused(cg.TOPIC, why=" ".join(b.reason for b in self.ready.blocks) or cg.TOPIC)
            period = (min(s for s, _e in spans), max(e for _s, e in spans))
        found = check_period(self.ready, columns, period[0], period[1], values)
        if found.state != "complete":
            raise cg.Refused(cg.TOPIC, why=" ".join(found.reasons))


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class TopicSet:
    """Several topic tables in one layer: each plan is checked against what is proven in the table it reads."""

    def __init__(self, held: dict[str, TopicFacts], plain: dict[tuple[str, str], int] | None = None) -> None:
        self.held = held
        self.scales = {key: places for one in held.values() for key, places in one.scales.items()}
        self.scales.update({key: places for key, places in (plain or {}).items() if places})  # tables beside the topics
        self.units = {key: unit for one in held.values() for key, unit in one.units.items()}

    def of(self, table: str) -> TopicFacts | None:
        return self.held.get(table)

    def _of(self, entries: Any) -> list[TopicFacts]:
        named = {e.rpartition(".")[0].rpartition(".")[2] for e in entries if e}
        return [facts for table, facts in self.held.items() if table in named]

    def refuse_private(self, asked: Any) -> None:
        for one in self._of([asked.column, asked.date_column, *asked.split, *(e for e, _v in asked.filters)]) or \
                self.held.values():
            one.refuse_private(asked)

    def require(self, prepared: Any, period: tuple[dt.date, dt.date] | None) -> None:
        for table, one in self.held.items():
            if any(read == table for read, _column in prepared.columns):
                one.require(prepared, period)


def facts(path: str | Path) -> TopicFacts | TopicSet:
    """`path`: the facts file beside the topic tables."""
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        held = {table: _facts_of(db, group_id, table)
                for group_id, table in db.execute("SELECT group_id,table_name FROM topic_tables").fetchall()}
        plain = {(table, name): int(scale) for table, name, scale in db.execute(
            "SELECT table_name,column_name,scale FROM topic_plain").fetchall()} \
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_plain'").fetchone() else {}
    return next(iter(held.values())) if len(held) == 1 and not plain else TopicSet(held, plain)


def _facts_of(db: sqlite3.Connection, group_id: str, table: str) -> TopicFacts:
    described = db.execute("SELECT column_id,name,scale FROM topic_columns WHERE group_id=?", (group_id,)).fetchall()
    private = db.execute("SELECT name FROM topic_columns WHERE group_id=? AND sql_type=?",
                         (group_id, private_codes.CODE_SQL_TYPE)).fetchall()
    pairs = db.execute("SELECT via,named FROM topic_lookups WHERE group_id=?", (group_id,)).fetchall() \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_lookups'").fetchone() else []
    unshared = db.execute("SELECT name FROM topic_unshared WHERE group_id=?", (group_id,)).fetchall() \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_unshared'").fetchone() else []
    held = db.execute("SELECT date_column,things,cases FROM topic_state WHERE group_id=?", (group_id,)).fetchone() \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_state'").fetchone() else None
    state = None if held is None else (str(held[0]), tuple(json.loads(held[1])), int(held[2]))
    units = db.execute("SELECT name,unit FROM topic_units WHERE group_id=?", (group_id,)).fetchall() \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_units'").fetchone() else []
    # only a name OF the thing the column points at: "queue name" for "queue id", never "team name" for "agent id"
    return TopicFacts(table, read_readiness(db, group_id), {name: column_id for column_id, name, _s in described},
                      {(table, name): int(scale) for _i, name, scale in described if scale},
                      frozenset(name for name, in private), frozenset(name for name, in unshared),
                      named={via: name for via, name in pairs
                       if (name,) not in private and cg._names_a_row(via, [name])},  # a private name is never shown
                      state=state, units={(table, name): unit for name, unit in units})


_FACTS = ("topic_tables", "topic_columns", "topic_counts", "topic_sums", "topic_findings", "topic_ready_columns",
          "topic_coverage", "topic_blocks", "topic_code_coverage", "topic_links", "topic_lookups", "topic_unshared",
          "topic_state")
_EMPTY = {"topic_unshared": "group_id TEXT,name TEXT",
          "topic_tables": "group_id TEXT,table_name TEXT,map_hash TEXT,rows INTEGER,identity_namespace TEXT",
          "topic_columns": "group_id TEXT,column_id TEXT,name TEXT,sql_type TEXT,scale INTEGER",
          **{name: "group_id TEXT" for name in ("topic_counts", "topic_sums", "topic_findings", "topic_ready_columns",
                                                "topic_coverage", "topic_blocks", "topic_code_coverage",
                                                "topic_links")}}


def write_units(held: str | Path, units: dict[str, dict[str, str]]) -> None:
    """`held`: the facts file; group id -> {column name: confirmed unit}."""
    with closing(sqlite3.connect(held)) as db:
        db.execute("CREATE TABLE topic_units (group_id TEXT, name TEXT, unit TEXT)")
        db.executemany("INSERT INTO topic_units VALUES (?,?,?)",
                       [(group, name, unit) for group, found in units.items() for name, unit in found.items()])
        db.commit()


def write_files(copy_path: str | Path, folder: str | Path, *tables: str,
                plain: Any = ()) -> tuple[Path, Path]:
    """(the topic file, the facts file). The topic file holds only the one table with its indexes: it is what questions
    read. What says how far it is proven stands beside it. No source table and no other column of the copy goes along."""
    topic, held = Path(folder) / FILE_NAME, Path(folder) / FACTS_NAME
    for path in (topic, held):
        path.unlink(missing_ok=True)
    with closing(sqlite3.connect(held)) as db:
        db.execute("ATTACH ? AS src", (str(copy_path),))
        for name in _FACTS:
            found = db.execute("SELECT sql FROM src.sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
            if found is None and name in ("topic_lookups", "topic_state"):
                continue  # a copy made before these were kept
            if found is None and not tables:
                db.execute(f"CREATE TABLE {name} ({_EMPTY[name]})")  # no topic at all: nothing to prove, nothing named
                continue
            if found is None:
                raise ValueError(f"topic_copy_incomplete:{name}")
            db.execute(found[0])
            db.execute(f"INSERT INTO main.{name} SELECT * FROM src.{name}")
        db.commit()
    declared: set[tuple[str, str]] = set()  # the source's keys the topic's table holds: not "left out"
    with closing(sqlite3.connect(topic)) as db:
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("ATTACH ? AS src", (str(copy_path),))
        for table in tables:
            columns = db.execute("SELECT c.name,c.sql_type,c.scale FROM src.topic_columns c JOIN src.topic_tables t "
                                 "USING(group_id) WHERE t.table_name=? ORDER BY c.rowid", (table,)).fetchall()
            if not columns:
                raise ValueError("topic_copy_incomplete:columns")
            # a decimal kept as a whole number is declared as the decimal it is
            definitions = ",".join(f"{_quote(n)} {f'DECIMAL_SCALED(18,{scale})' if scale and kind == 'INTEGER' else kind}"
                                   for n, kind, scale in columns)
            links = next((e["links"] for e in plain if e.get("topic") and e["name"] == table), ())
            about = next((e["about_topics"].get(table) for e in plain if "about_topics" in e), None)
            db.execute(f"CREATE TABLE {_quote(table)} ({definitions}{plain_tables.foreign_keys(links)}"
                       f"{plain_tables.about_mark(about)})")
            names = ",".join(_quote(n) for n, _k, _s in columns)
            db.execute(f"INSERT INTO main.{_quote(table)} ({names}) SELECT {names} FROM src.{_quote(table)} ORDER BY rowid")
            for statement, in db.execute("SELECT sql FROM src.sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
                                         (table,)).fetchall():
                db.execute(statement)
            keys = next((e["topic_keys"].get(table, ()) for e in plain if "topic_keys" in e), ())
            held_keys = declare_keys(db, table, [key for _said, key in keys])  # the list's own number
            declared.update(("key", said) for said, key in keys if key in held_keys)
        described = plain_tables.write(db, plain)
        db.commit()
    if described:
        with closing(sqlite3.connect(held)) as db, db:
            db.execute("CREATE TABLE topic_plain (table_name TEXT,column_name TEXT,scale INTEGER)")
            db.executemany("INSERT INTO topic_plain VALUES(?,?,?)", described)
    write_left_out(held, copy_path, plain, declared)
    write_rules(held, copy_path)
    return topic, held


def write_rules(held: Path, copy_path: str | Path) -> None:
    """The SQL text of views, procedures, functions, triggers and computed columns, as readable passages marked "rule,
    not calculated" with the object's name. Nothing is calculated from them."""
    from autorag.engine.report_rules import _lines  # late: report_rules imports the Build, which imports this module

    mark = str(ConfigService().engine_setting("topic_table", "texts")["rule_not_calculated"])
    with closing(sqlite3.connect(held)) as db, db:
        db.execute("ATTACH ? AS src", (str(copy_path),))
        if not db.execute("SELECT 1 FROM src.sqlite_master WHERE name='copy_rules'").fetchone():
            return
        closed = {name.rpartition(".")[2] for name, in
                  db.execute("SELECT name FROM topic_left_out WHERE kind='column'")}
        db.execute("CREATE TABLE topic_passages (mark TEXT,kind TEXT,object TEXT,body TEXT)")
        db.executemany("INSERT INTO topic_passages VALUES(?,?,?,?)", [
            (mark, kind, name, _lines(body, closed)) for kind, name, body in
            db.execute("SELECT kind,object,body FROM src.copy_rules").fetchall()])


def declare_keys(db: sqlite3.Connection, table: str, keys: list[list[str]]) -> list[list[str]]:
    """Declare as unique each key that every published line proves: no empty part and no line twice. -> those declared."""
    proven = []
    for number, key in enumerate(keys):
        empty = " OR ".join(f"{_quote(name)} IS NULL OR {_quote(name)}=''" for name in key)
        if db.execute(f"SELECT 1 FROM {_quote(table)} WHERE {empty} LIMIT 1").fetchone():
            continue
        with suppress(sqlite3.IntegrityError):
            db.execute(f"CREATE UNIQUE INDEX {_quote(f'{table} key {number}')} ON {_quote(table)} "
                       f"({','.join(map(_quote, key))})")
            proven.append(key)
    return proven


def write_left_out(held: Path, copy_path: str | Path, plain: Any, declared: set[tuple[str, str]] = frozenset()) -> None:
    """The layer says what of the source is not in it and why: what was not copied, and what was not carried over."""
    found = [tuple(item) for entry in plain for item in entry.get("left_out", ()) if tuple(item[:2]) not in declared]
    with closing(sqlite3.connect(held)) as db, db:
        db.execute("ATTACH ? AS src", (str(copy_path),))
        if db.execute("SELECT 1 FROM src.sqlite_master WHERE name='copy_not_copied'").fetchone():
            found += [("column" if column else "object", f"{source}.{column}" if column else source, reason)
                      for source, column, reason in db.execute("SELECT source_name,column_name,reason FROM src.copy_not_copied")]
        texts = ConfigService().engine_setting("topic_table", "texts")
        db.execute("CREATE TABLE topic_left_out (kind TEXT,name TEXT,reason TEXT)")
        db.executemany("INSERT INTO topic_left_out VALUES(?,?,?)", list(dict.fromkeys(
            (kind, name, str(texts.get(reason, reason))) for kind, name, reason in found)))
