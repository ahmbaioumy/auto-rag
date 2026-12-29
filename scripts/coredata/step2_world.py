"""Test world of the Build: the generator's SQLite files -> source packages, full-data facts and the truth.

Development only. The truth below comes from the generator; it never goes into the app or into an instruction."""
from __future__ import annotations

import datetime as dt
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO)]

from autorag.engine.build_facts import SqlFacts  # noqa: E402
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


class World(SqlFacts):
    def __init__(self, folder: Path, calls_per_month: int = 200, months: tuple[str, ...] | None = None):
        self.folder = Path(folder)
        self._load(make_data.build(self.folder, calls_per_month), months, "calls", "coredata-test")

    def _load(self, built: dict, months, schema: str, role: str) -> None:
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
                    tables.append(self._table(db, table, catalogue, schema))
                    foreign += [ForeignKeyInfo(schema_name=schema, table=name, columns=(column,), ref_schema=schema,
                                               ref_table=target, ref_columns=(there,))
                                for column, target, there in table["foreign_keys"]]
            db.close()
            rights = Rights(policy_id=role, revision=sha256_hex(database), resource_ids=(), row_scope_id="rows",
                            allowed_roles=(role,), deny_roles=(), admin_only=False)
            made = package_snapshot(Snapshot(dialect="tsql", tables=tables, foreign_keys=foreign), registry=registry,
                                    server_name="local-test", database_name=database, rights=rights, catalogue=catalogue,
                                    captured_at=dt.datetime.now(dt.timezone.utc))
            for info, package in zip(tables, made):
                self.where[package.resource_id] = (database, info.name)
                for column in package.payload.columns:
                    self.column_name[column.resource.id] = (package.resource_id, column.resource.name)
            packages += made
        self.packages = tuple(packages)
        self.private = frozenset(i for i, (_t, name) in self.column_name.items() if name == make_data.PRIVATE_COLUMN)

    def _table(self, db, table, catalogue, schema="calls") -> TableInfo:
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
            catalogue[(schema, name, column)] = CatalogColumn(
                precision=int(precision) if exact else None, scale=int(scale) if exact else None,
                declared_length=None, collation=None)
        names = [column for column, _ in table["columns"]]
        quoted = ", ".join(f'"{c}"' for c in names)
        samples = [dict(zip(names, row)) for row in db.execute(f'SELECT {quoted} FROM "{name}"').fetchall()[::step][:SAMPLES]]
        for sample in samples:
            sample.pop(make_data.PRIVATE_COLUMN, None)
        return TableInfo(schema_name=schema, name=name, columns=columns, primary_key=tuple(table["primary_key"]),
                         row_count=rows, samples=samples)

    # ---- facts counted over all rows (the app counts them from its complete copy)
    def locate(self, table_id):
        database, table = self.where[table_id]
        columns = {i: f'"{name}"' for i, (owner, name) in self.column_name.items() if owner == table_id}
        return self.files[database], f'"{table}"', columns

    def month_tables(self) -> dict[str, str]:
        """table id -> YYYY-MM for the monthly call tables."""
        result = {}
        for table_id, (_database, name) in self.where.items():
            parts = name.split("_")
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                result[table_id] = f"{parts[1]}-{parts[2]}"
        return result


class ParcelWorld(World):
    """The second invented topic (weekly parcel lists, three databases), to see whether anything is made for calls."""

    def __init__(self, folder: Path):
        from autorag.tests import test_topic_parcels as parcels
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        delivered, _truth = parcels.generate()
        outputs = []
        for database, path in parcels.write_sources(self.folder, delivered).items():
            tables = []
            with sqlite3.connect(path) as db:
                for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                    columns = [(c[1], {"TEXT": "NVARCHAR(40)", "INTEGER": "BIGINT", "DATE": "DATE"}[c[2]])
                               for c in db.execute(f'PRAGMA table_info("{name}")')]
                    rows = db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                    tables.append({"name": name, "columns": columns, "rows": rows, "foreign_keys": [],
                                   "primary_key": ["scan_id"] if name.startswith("parcels_") else ["depot_code"]})
            db.close()
            outputs.append({"database": database, "sqlite": str(path), "tables": tables})
        self._load({"outputs": outputs}, None, "parcels", "coredata-test")

