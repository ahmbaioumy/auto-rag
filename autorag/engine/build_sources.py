"""All kinds of sources for one Build: files, approved web pages and SQL packages -> packages and the facts over every row.

Thin glue: the readers and the package adapters do the reading. The rows of the file tables are kept in one local file,
typed by the reader and written as text, so that the app counts over them the same way as over a database."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from autorag.engine.build_facts import SqlFacts
from autorag.engine.file_package_adapter import FilePackageContext, ingest_file
from autorag.engine.source_registry import SourceRegistry
from autorag.engine.sensitive import build_floor_policy
from autorag.engine.source_rows import ReadError
from autorag.engine.web_package_adapter import WebPackageContext, ingest_web


_SENTENCE = re.compile(r"[^\W\d_]{2,}[\"')\]]*[.!?](?=\s|$)")


class Ids:
    """The application's identity registry, also for the child kinds of documents."""

    def __init__(self, registry: SourceRegistry):
        self.registry = registry

    def get_id(self, kind: str, path: tuple[str, ...]) -> str:
        if kind in SourceRegistry.KINDS:
            return self.registry.get_id(kind, path)
        return self.registry.get_id("document", (kind, *path))


class Held(SqlFacts):
    """Where every table of the Build stands: the kept rows of files, and whatever a database side says."""

    def __init__(self, store: str | Path, private: Iterable[str] = ()):
        self.store = Path(store)
        self.places: dict[str, tuple[Path, str, dict[str, str]]] = {}
        self.row_places: dict[str, tuple[int | None, ...]] = {}
        self.private = frozenset(private)

    def keep(self, table_id: str, columns: Sequence[tuple[str, str]], rows: Iterable[Sequence[str | None]]) -> None:
        """`columns`: (column id, type kind) of what may be kept; private columns never arrive here."""
        name = f"t{len(self.places) + 1}"
        fields = {column_id: f"c{number}" for number, (column_id, _kind) in enumerate(columns, 1)}
        declared = {"int": "INTEGER"}
        with closing(sqlite3.connect(self.store)) as db:
            db.execute(f"DROP TABLE IF EXISTS {name}")
            db.execute(f"CREATE TABLE {name} ({','.join(f'{fields[i]} {declared.get(k, chr(84) + 'EXT')}' for i, k in columns) or 'none_kept TEXT'})")
            if columns:
                db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(columns))})", [list(row) for row in rows])
            db.commit()
        self.places[table_id] = (self.store, name, fields)

    def add(self, other: SqlFacts, table_ids: Iterable[str]) -> None:
        """Tables that stand somewhere else (a database side with its own `locate`)."""
        for table_id in table_ids:
            self.places[table_id] = other.locate(table_id)
        self.private = self.private | other.private

    def locate(self, table_id: str) -> tuple[Path, str, dict[str, str]]:
        return self.places.get(table_id) or (self.store, "(SELECT 1 WHERE 0)", {})


@dataclass
class Gathered:
    packages: tuple[Any, ...]
    facts: Held
    problems: list[tuple[str, str]] = field(default_factory=list)  # (source name, reason): named, never silent


def gather(context: FilePackageContext, registry: SourceRegistry, store: str | Path, *, files: Sequence[str | Path] = (),
           urls: Sequence[str] = (), web: Any = None, databases: Sequence[tuple[Sequence[Any], SqlFacts]] = ()) -> Gathered:
    """`databases`: (packages, facts) of the SQL side; `web`: a `WebReader` (off unless the admin switched it on).
    Every table of a chosen file is taken; what a reader cannot read is named in `problems`."""
    facts = Held(store)
    ids = Ids(registry)
    context = replace(context, row_sink=facts.keep, all_tables=True,
                      policy=context.policy or build_floor_policy(context.svc))
    packages: list[Any] = []
    problems: list[tuple[str, str]] = []

    def take(path: Path, name: str) -> None:
        result = ingest_file(path, registry=ids, context=context)
        tables = any(p.payload_kind == "TABLE" for p in result.packages)
        # a document that is nothing but its table has no sentence: the table is read as a table, not a second time
        packages.extend(p for p in result.packages if not (tables and p.payload_kind == "TEXT" and not any(
            _SENTENCE.search(span.text) for span in p.payload.spans)))
        if not result.packages:
            problems.extend((name, reason) for reason in (result.limitations or ("nothing_read",)))

    for entry in files:
        take(Path(entry), Path(entry).name)
    for url in urls:
        if web is None:
            problems.append((url, "web_reading_is_off"))
            continue
        try:
            result = ingest_web(web, (url,), registry=ids,
                                context=WebPackageContext(context.rights, row_sink=facts.keep, policy=context.policy,
                                                          preview_rows=context.preview_rows, svc=context.svc))
        except ReadError as exc:
            problems.append((url, exc.reason))
            continue
        packages.extend(result.packages)
        for table in result.tables:
            facts.row_places[table.envelope.resource_id] = table.row_places
        problems.extend((url, question) for question in result.questions)
        problems.extend((unit.locator.uri, unit.reason or unit.state) for unit in result.coverage.units
                        if unit.state in ("unreadable", "missing"))
    for found, other in databases:
        packages.extend(found)
        facts.add(other, [p.resource_id for p in found if p.payload_kind == "TABLE"])
    facts.private = facts.private | frozenset(c.resource.id for p in packages if p.payload_kind == "TABLE"
                                              for c in p.payload.columns if c.privacy == "private")
    return Gathered(tuple(packages), facts, problems)
