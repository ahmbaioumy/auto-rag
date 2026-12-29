"""Test world of the Build: the generator's SQLite files -> source packages, full-data facts and the truth.

Development only. The truth below comes from the generator; it never goes into the app or into an instruction."""
from __future__ import annotations

import datetime as dt
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO)]

from autorag.engine.build_connect import Repeats  # noqa: E402
from autorag.engine.discovery import ColumnInfo, ForeignKeyInfo, Snapshot, TableInfo  # noqa: E402
from autorag.engine.knowledge_model import sha256_hex  # noqa: E402
from autorag.engine.source_package import Rights  # noqa: E402
from autorag.engine.source_registry import SourceRegistry  # noqa: E402
from autorag.engine.sql_package_adapter import CatalogColumn, package_snapshot  # noqa: E402
from scripts.coredata import make_data  # noqa: E402

SAMPLES = 8  # rows a discovery snapshot keeps as examples

WAITING = set(make_data.WAIT_NAMES) | {make_data.WAIT_MINUTE_NAME}
MEANING = {"call_id": ("reference of the call", None), "caller_id": ("reference of the caller", None),
           "call_date": ("day of the call", None), "talk_seconds": ("time talking", "seconds"),
           "resolved": ("whether the matter was solved", None), "channel": ("way of contact", None),
           "priority_code": ("class of service", None), "queue_id": ("waiting line", None),
           "agent_id": ("person who answered", None), "survey_score": ("mark given by the caller", None),
           "hold_seconds": ("time on hold", "seconds"), "post_call_work_seconds": ("work after the call", "seconds"),
           "delivery_id": ("number of the delivery", None), "delivery_version": ("version of the delivery", None),
           make_data.PRIVATE_COLUMN: ("number of the caller", None)}


def concept(name: str) -> str:
    return "waiting" if name in WAITING else name


def meaning(name: str) -> tuple[str, str | None]:
    if name in WAITING:
        return "time waited before an answer", "minutes" if name == make_data.WAIT_MINUTE_NAME else "seconds"
    return MEANING.get(name, (name.replace("_", " "), None))


class World:
    def __init__(self, folder: Path, calls_per_month: int = 200, months: tuple[str, ...] | None = None):
        self.folder = Path(folder)
        built = make_data.build(self.folder, calls_per_month)
        registry = SourceRegistry(self.folder / "ids.sqlite")
        self.files: dict[str, Path] = {}
        self.where: dict[str, tuple[str, str]] = {}  # table id -> (database, table)
        self.column_name: dict[str, tuple[str, str]] = {}  # column id -> (table id, name)
        packages = []
        for output in built["outputs"]:
            database = output["database"]
            self.files[database] = Path(output["sqlite"])
            tables, catalogue, foreign = [], {}, []
            with sqlite3.connect(output["sqlite"]) as db:
                for table in output["tables"]:
                    name = table["name"]
                    if months is not None and not any(name == f"calls_{m.replace('-', '_')}" for m in months):
                        continue
                    tables.append(self._table(db, table, catalogue))
                    foreign += [ForeignKeyInfo(schema_name="calls", table=name, columns=(column,), ref_schema="calls",
                                               ref_table=target, ref_columns=(there,))
                                for column, target, there in table["foreign_keys"]]
            db.close()
            rights = Rights(policy_id="coredata-test", revision=sha256_hex(database), resource_ids=(), row_scope_id="rows",
                            allowed_roles=("coredata-test",), deny_roles=(), admin_only=False)
            made = package_snapshot(Snapshot(dialect="tsql", tables=tables, foreign_keys=foreign), registry=registry,
                                    server_name="local-test", database_name=database, rights=rights, catalogue=catalogue,
                                    captured_at=dt.datetime.now(dt.timezone.utc))
            for info, package in zip(tables, made):
                self.where[package.resource_id] = (database, info.name)
                for column in package.payload.columns:
                    self.column_name[column.resource.id] = (package.resource_id, column.resource.name)
            packages += made
        self.packages = tuple(packages)

    def _table(self, db, table, catalogue) -> TableInfo:
        name, columns, rows = table["name"], [], table["rows"]
        step = max(1, rows // SAMPLES)
        for ordinal, (column, kind) in enumerate(table["columns"], 1):
            type_name = kind.split("(")[0].lower()
            private = column == make_data.PRIVATE_COLUMN
            distinct, low, high = db.execute(f'SELECT COUNT(DISTINCT "{column}"), MIN("{column}"), MAX("{column}") FROM "{name}"').fetchone()
            columns.append(ColumnInfo(name=column, type_name=type_name, declared_type_name=type_name, nullable=True,
                                      ordinal=ordinal, checked=True, sensitive=private,
                                      sensitive_reason="phone" if private else None,
                                      distinct_count=None if private else distinct,
                                      min_value=None if private else low, max_value=None if private else high))
            precision, _, scale = kind.partition("(")[2].rstrip(")").partition(",")
            exact = type_name == "decimal"
            catalogue[("calls", name, column)] = CatalogColumn(
                precision=int(precision) if exact else None, scale=int(scale) if exact else None,
                declared_length=None, collation=None)
        names = [column for column, _ in table["columns"]]
        quoted = ", ".join(f'"{c}"' for c in names)
        samples = [dict(zip(names, row)) for row in db.execute(f'SELECT {quoted} FROM "{name}"').fetchall()[::step][:SAMPLES]]
        for sample in samples:
            sample.pop(make_data.PRIVATE_COLUMN, None)
        return TableInfo(schema_name="calls", name=name, columns=columns, primary_key=tuple(table["primary_key"]),
                         row_count=rows, samples=samples)

    # ---- facts counted over all rows (the app will count them from its complete copy)
    def _rows(self, table_id: str, sql: str) -> list[tuple]:
        database, table = self.where[table_id]
        db = sqlite3.connect(self.files[database])
        try:
            return db.execute(sql.format(table=f'"{table}"')).fetchall()
        finally:
            db.close()

    def codes(self, table_id, column_id, limit):
        name = self.column_name[column_id][1]
        found = self._rows(table_id, f'SELECT DISTINCT "{name}" FROM {{table}} WHERE "{name}" IS NOT NULL LIMIT {limit + 1}')
        return None if len(found) > limit else tuple(sorted(str(row[0]) for row in found))

    def numbers(self, table_id, column_id):
        name = self.column_name[column_id][1]
        try:
            return tuple(float(row[0]) for row in self._rows(
                table_id, f'SELECT "{name}" FROM {{table}} WHERE "{name}" IS NOT NULL LIMIT 500'))
        except ValueError:
            return ()

    def unique_share(self, table_id, column_id):
        name = self.column_name[column_id][1]
        (distinct, rows), = self._rows(table_id, f'SELECT COUNT(DISTINCT "{name}"), COUNT("{name}") FROM {{table}}')
        return distinct / rows if rows > 1 else None

    def repeats(self, table_id, column_id, ignore):
        database, table = self.where[table_id]
        key = self.column_name[column_id][1]
        skipped = {self.column_name[c][1] for c in ignore}
        ids = {name: c for c, (t, name) in self.column_name.items() if t == table_id}
        names = [n for n in ids if n != key and n not in skipped]
        grouped: dict[object, list[tuple]] = {}
        quoted = ", ".join(f'"{n}"' for n in (key, *names))
        for row in self._rows(table_id, f"SELECT {quoted} FROM {{table}}"):
            grouped.setdefault(row[0], []).append(row[1:])
        identical = conflicting = 0
        markers = set()
        for rows in grouped.values():
            if len(rows) < 2:
                continue
            if len(set(rows)) == 1:
                identical += 1
                continue
            conflicting += 1
            for index, name in enumerate(names):
                values = {row[index] for row in rows}
                if None in values and len(values) == 2 and name != make_data.PRIVATE_COLUMN:
                    markers.add((ids[name], str(next(v for v in values if v is not None))))
        return Repeats(identical, conflicting, tuple(sorted(markers)))

    def month_tables(self) -> dict[str, str]:
        """table id -> YYYY-MM for the monthly call tables."""
        result = {}
        for table_id, (_database, name) in self.where.items():
            parts = name.split("_")
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                result[table_id] = f"{parts[1]}-{parts[2]}"
        return result
