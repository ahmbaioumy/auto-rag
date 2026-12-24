"""Structure scan for a read-only SQL source (WO-G2-DISC S2): catalog, profile, sensitive hiding, safe samples.

Two phases (A4): phase 1 reads only the catalog allowlist; phase 2 reads user tables minus the excluded tables and
the login-users table. Nothing in a snapshot or an audit event carries a data value from a sensitive column, a driver
error text or a hidden table name (A7, B3). Join labelling is a later step (S3); the HTML report is S4.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sqlglot import exp

from autorag.engine import date_text
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.sensitive import SensitivePolicy, build_policy
from autorag.engine.sql_connector import (
    CatalogColumn,
    ReadOnlySqlConnector,
    SqliteCatalogReader,
)

_WORD_RE = r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])"
_IDENT_STRIP = '[]"`'


# --------------------------------------------------------------------------------------------------
# Snapshot models
# --------------------------------------------------------------------------------------------------
def _finite(value: Any) -> Any:
    """A non-finite float cannot survive JSON, so it is stored as its text (inf, -inf, nan) before anything is hashed."""
    return str(value) if isinstance(value, float) and not math.isfinite(value) else value


class _SnapModel(BaseModel):
    # forbid: a stored file may hold only fields the model knows, so the file's own bytes are what the hash covers
    model_config = ConfigDict(extra="forbid")


class BlindSpot(_SnapModel):
    reason_id: str
    message: str
    schema_name: str | None = None
    table: str | None = None
    column: str | None = None
    count: int | None = None
    error_type: str | None = None


class ColumnInfo(_SnapModel):
    name: str
    type_name: str
    nullable: bool
    ordinal: int
    sensitive: bool = False
    sensitive_reason: str | None = None
    unreadable: bool = False
    checked: bool = False  # True once the column went through the value check (S2-m1)
    # R13: hidden only because it has too few values, no name pattern matches, and it sits in a declared PK/unique/FK constraint.
    # The column stays hidden; the join step may COUNT it (never read a value) for the declared link.
    key_few_values: bool = False
    # S8-M3: a type the database cannot compare or sort (xml, text, image, geography...): counted, never DISTINCT/MIN/MAX/joined.
    not_comparable: bool = False
    fill_rate: float | None = None
    distinct_count: int | None = None
    max_length: int | None = Field(default=None, exclude_if=lambda value: value is None)
    min_value: Any = None
    max_value: Any = None
    comment: str | None = None
    declared_type_name: str | None = Field(default=None, exclude_if=lambda value: value is None)
    type_inferred: bool = Field(default=False, exclude_if=lambda value: value is False)
    type_inference_mixed: bool = Field(default=False, exclude_if=lambda value: value is False)
    type_inference_shares: dict[str, float] = Field(default_factory=dict, exclude_if=lambda value: not value)
    date_text_form: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # filled values that form does not read (None: it reads all), and a few of them, cleaned like sample values
    date_text_unreadable: int | None = Field(default=None, exclude_if=lambda value: value is None)
    date_text_examples: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)

    @field_validator("min_value", "max_value", mode="before")
    @classmethod
    def _bounds_finite(cls, value: Any) -> Any:
        return _finite(value)


class TableInfo(_SnapModel):
    schema_name: str
    name: str
    columns: list[ColumnInfo] = Field(default_factory=list)
    primary_key: tuple[str, ...] = ()
    unique_keys: list[tuple[str, ...]] = Field(default_factory=list)
    indexes: list[tuple[str, ...]] = Field(default_factory=list)
    row_count: int | None = None
    comment: str | None = None
    samples: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("samples", mode="before")
    @classmethod
    def _samples_finite(cls, value: Any) -> Any:
        return [{k: _finite(v) for k, v in row.items()} for row in value] if isinstance(value, list) else value


class ViewInfo(_SnapModel):
    schema_name: str
    name: str
    columns: list[str] = Field(default_factory=list)
    definition: str | None = None


class ProcedureInfo(_SnapModel):
    schema_name: str
    name: str
    definition: str | None = None


class ForeignKeyInfo(_SnapModel):
    schema_name: str
    table: str
    columns: tuple[str, ...]
    ref_schema: str
    ref_table: str
    ref_columns: tuple[str, ...]
    disabled: bool = False
    not_trusted: bool = False


SNAPSHOT_SCHEMA_VERSION = 2
_HASH_FIELDS = {"content_sha256", "hash_source"}


class Snapshot(_SnapModel):
    schema_version: int = SNAPSHOT_SCHEMA_VERSION
    content_sha256: str | None = None
    hash_source: str | None = None  # "scan" when the scan wrote the hash, "computed" when the reader had to compute it
    dialect: str
    tables: list[TableInfo] = Field(default_factory=list)
    views: list[ViewInfo] = Field(default_factory=list)
    procedures: list[ProcedureInfo] = Field(default_factory=list)
    foreign_keys: list[ForeignKeyInfo] = Field(default_factory=list)
    blind_spots: list[BlindSpot] = Field(default_factory=list)
    queries_used: int = 0


class SnapshotHashMismatchError(ValueError):
    """The stored content hash of a snapshot does not match its content (stored hash, computed hash)."""


def snapshot_content_sha256(snap: Snapshot) -> str:
    """SHA-256 of the canonical snapshot JSON (sorted keys, compact separators, UTF-8) without the hash fields."""
    doc = snap.model_dump(mode="json", exclude=_HASH_FIELDS)
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    try:
        payload = canonical.encode("utf-8")
    except UnicodeEncodeError:
        # Keep the historical byte representation for ordinary snapshots; JSON escaping makes lone surrogates valid.
        payload = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def read_snapshot(source: Snapshot | dict[str, Any] | str | bytes) -> Snapshot:
    """Read a stored snapshot. No `schema_version` = version 1 (hash computed here); a stored hash that does not match is refused."""
    if isinstance(source, Snapshot):
        doc: dict[str, Any] = source.model_dump(mode="json")
    elif isinstance(source, dict):
        doc = dict(source)
    else:
        doc = json.loads(source)
    old = "schema_version" not in doc
    if old:
        doc["schema_version"] = 1
    stored = doc.get("content_sha256")
    snap = Snapshot.model_validate(doc)
    computed = snapshot_content_sha256(snap)
    if stored and stored != computed:
        raise SnapshotHashMismatchError(stored, computed)
    if not stored:
        snap.content_sha256, snap.hash_source = computed, "computed"
    return snap


# --------------------------------------------------------------------------------------------------
# Internal catalog structures shared by both dialect readers
# --------------------------------------------------------------------------------------------------
@dataclass
class _Obj:
    schema: str
    name: str
    kind: str  # table | view | procedure
    oid: int | None = None
    definition: str | None = None
    row_count: int | None = None
    comment: str | None = None


@dataclass
class _RawCatalog:
    objects: list[_Obj] = field(default_factory=list)
    columns: dict[tuple[str, str], list[CatalogColumn]] = field(default_factory=dict)
    column_comments: dict[tuple[str, str, str], str] = field(default_factory=dict)
    primary: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)
    unique: dict[tuple[str, str], list[tuple[str, ...]]] = field(default_factory=dict)
    indexes: dict[tuple[str, str], list[tuple[str, ...]]] = field(default_factory=dict)
    fks: list[ForeignKeyInfo] = field(default_factory=list)
    comments_supported: bool = False
    truncated: bool = False
    denied: list[str] = field(default_factory=list)


class _BudgetExhausted(Exception):
    """Raised internally when the discovery query budget is used up."""


class _Budget:
    def __init__(self, limit: int) -> None:
        self.limit = int(limit)
        self.used = 0

    def take(self) -> None:
        if self.used >= self.limit:
            raise _BudgetExhausted
        self.used += 1


def _norm_ident(name: str) -> str:
    return str(name).strip().strip(_IDENT_STRIP).lower()


def _leaf(name: str) -> str:
    return _norm_ident(str(name).split(".")[-1])


# --------------------------------------------------------------------------------------------------
# SQL Server catalog statements (joins only, plain literals, exact sys.* names)
# --------------------------------------------------------------------------------------------------
def sqlserver_catalog_statements(
    page_rows: int, cursor: int = 0, config_service: ConfigService | None = None
) -> dict[str, str]:
    """The fixed catalog SELECTs, one per topic, paged by object_id (`cursor` = last object_id already read)."""
    svc = config_service or ConfigService()
    tab, view, proc = (str(svc.engine_setting("discovery_catalog", k)) for k in ("object_type_table", "object_type_view", "object_type_procedure"))
    prop = str(svc.engine_setting("discovery_catalog", "comment_property_name"))
    n, c = int(page_rows), int(cursor)
    return {
        "objects": (
            f"SELECT TOP {n} o.object_id AS oid, s.name AS sch, o.name AS nm, o.type AS typ "
            "FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id "
            f"WHERE o.is_ms_shipped = 0 AND o.type IN ('{tab}', '{view}', '{proc}') AND o.object_id > {c} "
            "ORDER BY o.object_id"
        ),
        "definitions": (
            f"SELECT TOP {n} m.object_id AS oid, m.definition AS def "
            "FROM sys.sql_modules m JOIN sys.objects o ON o.object_id = m.object_id "
            f"WHERE o.is_ms_shipped = 0 AND m.object_id > {c} ORDER BY m.object_id"
        ),
        "columns": (
            f"SELECT TOP {n} c.object_id AS oid, c.column_id AS cid, c.name AS nm, t.name AS tp, c.is_nullable AS nul "
            "FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id "
            "JOIN sys.objects o ON o.object_id = c.object_id "
            f"WHERE o.is_ms_shipped = 0 AND o.type IN ('{tab}', '{view}') AND c.object_id > {c} "
            "ORDER BY c.object_id, c.column_id"
        ),
        "indexes": (
            f"SELECT TOP {n} i.object_id AS oid, i.index_id AS iid, i.name AS nm, i.is_primary_key AS pk, "
            "i.is_unique AS uq, i.is_unique_constraint AS uc, i.has_filter AS hf, i.is_disabled AS dis, i.is_hypothetical AS hyp, ic.key_ordinal AS ko, c.name AS cn "
            "FROM sys.indexes i JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id "
            "JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id "
            "JOIN sys.objects o ON o.object_id = i.object_id "
            f"WHERE o.is_ms_shipped = 0 AND o.type IN ('{tab}', '{view}') AND i.index_id > 0 "
            f"AND ic.is_included_column = 0 AND i.object_id > {c} ORDER BY i.object_id, i.index_id, ic.key_ordinal"
        ),
        "foreign_keys": (
            f"SELECT TOP {n} f.object_id AS fid, f.parent_object_id AS oid, f.referenced_object_id AS roid, "
            "f.is_disabled AS dis, f.is_not_trusted AS nt, fc.constraint_column_id AS ord, "
            "pc.name AS pcn, rc.name AS rcn "
            "FROM sys.foreign_keys f JOIN sys.foreign_key_columns fc ON fc.constraint_object_id = f.object_id "
            "JOIN sys.columns pc ON pc.object_id = fc.parent_object_id AND pc.column_id = fc.parent_column_id "
            "JOIN sys.columns rc ON rc.object_id = fc.referenced_object_id AND rc.column_id = fc.referenced_column_id "
            f"WHERE f.parent_object_id > {c} ORDER BY f.parent_object_id, f.object_id, fc.constraint_column_id"
        ),
        "comments": (
            f"SELECT TOP {n} ep.major_id AS oid, ep.minor_id AS cid, ep.value AS txt "
            "FROM sys.extended_properties ep JOIN sys.objects o ON o.object_id = ep.major_id "
            f"WHERE ep.class = 1 AND ep.name = '{prop}' AND o.is_ms_shipped = 0 AND ep.major_id > {c} "
            "ORDER BY ep.major_id, ep.minor_id"
        ),
        "row_counts": (
            f"SELECT TOP {n} p.object_id AS oid, SUM(p.rows) AS cnt "
            "FROM sys.partitions p JOIN sys.objects o ON o.object_id = p.object_id "
            f"WHERE o.is_ms_shipped = 0 AND o.type = '{tab}' AND p.index_id IN (0, 1) AND p.object_id > {c} "
            "GROUP BY p.object_id ORDER BY p.object_id"
        ),
    }


class _Scanner:
    def __init__(
        self,
        catalog: ReadOnlySqlConnector,
        factory: Callable[[Sequence[str]], ReadOnlySqlConnector],
        svc: ConfigService,
        config: EngineConfig,
        audit_store: AuditStore | None,
        catalog_page_rows: int | None,
    ) -> None:
        self.catalog, self.factory, self.svc, self.cfg, self.audit = catalog, factory, svc, config, audit_store
        self.dialect = "sqlite" if catalog.dialect == "sqlite" else "tsql"
        self.policy: SensitivePolicy = build_policy(config, svc)
        self.budget = _Budget(int(config.get("auto_build.max_discovery_queries")))
        self.snap = Snapshot(dialect=self.dialect)
        self.spots: list[BlindSpot] = []
        self._settings: dict[str, Any] = {}
        self._messages: dict[tuple[str, tuple[tuple[str, Any], ...]], str] = {}
        row_cap = int(config.get("sources.max_rows_per_query"))
        page = int(catalog_page_rows) if catalog_page_rows is not None else int(self.cat("catalog_page_rows"))
        self.page_rows = min(page, row_cap)
        self.mask_on = bool(config.get(str(self.cat("mask_config_key"))))
        self._check_catalog_allowlist(catalog)
        self.hidden = {_norm_ident(t) for t in (config.get("auto_build.excluded_tables") or []) if str(t).strip()}
        users = str(config.get("auth.users_table") or "").strip()
        if users:
            self.hidden.add(_norm_ident(users))
        self.hidden_leaves = {_leaf(h) for h in self.hidden}
        self.hidden_count = 0

    # ---- helpers -----------------------------------------------------------------------------
    def _check_catalog_allowlist(self, catalog: ReadOnlySqlConnector) -> None:
        got = {_norm_ident(t) for t in catalog.allowed_tables}
        want = {_norm_ident(t) for t in self.cat("sqlserver_tables")} if self.dialect == "tsql" else set()
        if got != want:
            raise ConfigError(self.svc.get_message("MSG-DISC-07"))

    def cat(self, key: str) -> Any:
        if key not in self._settings:
            self._settings[key] = self.svc.engine_setting("discovery_catalog", key)
        return self._settings[key]

    def spot(self, reason: str, *, schema: str | None = None, table: str | None = None, column: str | None = None, count: int | None = None, **fmt: Any) -> None:
        memo = (reason, tuple(sorted(fmt.items())))
        if memo not in self._messages:
            self._messages[memo] = self.svc.get_message(f"MSG-DISC-BS-{reason}", **fmt)
        msg = self._messages[memo]
        error_type = fmt.get("error_type")
        self.spots.append(
            BlindSpot(reason_id=reason, message=msg, schema_name=schema, table=table, column=column, count=count, error_type=error_type)
        )

    def is_hidden(self, schema: str, name: str) -> bool:
        return _norm_ident(name) in self.hidden_leaves or _norm_ident(f"{schema}.{name}") in self.hidden

    @staticmethod
    def mentions_names(text: str | None, names: set[str]) -> bool:
        return bool(text) and any(re.search(_WORD_RE.format(re.escape(n)), str(text), re.IGNORECASE) for n in names if n)

    def mentions_hidden(self, text: str | None) -> bool:
        if not text:
            return False
        return any(re.search(_WORD_RE.format(re.escape(h)), text, re.IGNORECASE) for h in self.hidden_leaves if h)

    def text(self, value: str | None) -> str | None:
        return None if value is None else self.policy.mask_text(str(value))

    def _q(self, name: str) -> str:
        if self.dialect == "tsql":
            return "[" + str(name).replace("]", "]]") + "]"
        return '"' + str(name).replace('"', '""') + '"'

    def _ref(self, schema: str, name: str) -> str:
        if self.dialect == "sqlite" and schema == "main":
            return self._q(name)
        return f"{self._q(schema)}.{self._q(name)}"

    def _allowed_name(self, schema: str, name: str) -> str:
        if self.dialect == "sqlite" and schema == "main":
            return name
        return f"{schema}.{name}"

    def _family(self, type_name: str) -> str:
        base = re.sub(r"\(.*", "", str(type_name)).strip().lower()
        fams = self.cat("type_families")
        for fam in ("number", "date"):
            if base in [str(x).lower() for x in fams[fam]]:
                return fam
        return "text"

    # ---- catalog: SQL Server -----------------------------------------------------------------
    def _paged(self, conn: ReadOnlySqlConnector, name: str, raw: _RawCatalog) -> list[dict[str, Any]]:
        n, cursor, rows_all = self.page_rows, 0, []
        while True:
            self.budget.take()
            sql = sqlserver_catalog_statements(n, cursor, self.svc)[name]
            rows = conn.execute_query(sql)
            if len(rows) < n:
                rows_all.extend(rows)
                return rows_all
            last = rows[-1]["oid"]
            kept = [r for r in rows if r["oid"] != last]
            if not kept:
                raw.truncated = True
                rows_all.extend(rows)
                cursor = last
            else:
                rows_all.extend(kept)
                cursor = kept[-1]["oid"]

    def read_sqlserver(self) -> _RawCatalog:
        raw = _RawCatalog(comments_supported=True)
        conn = self.catalog
        kinds = {
            str(self.cat("object_type_table")): "table",
            str(self.cat("object_type_view")): "view",
            str(self.cat("object_type_procedure")): "procedure",
        }
        by_oid: dict[int, _Obj] = {}
        failed: str | None = None
        object_rows: list[dict[str, Any]] = []
        try:
            object_rows = self._paged(conn, "objects", raw)
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception as exc:
            failed = type(exc).__name__
        if failed is not None:
            raise ConfigError(self.svc.get_message("MSG-DISC-08", error_type=failed))
        for r in object_rows:
            o = _Obj(str(r["sch"]), str(r["nm"]), kinds.get(str(r["typ"]).strip(), "table"), int(r["oid"]))
            raw.objects.append(o)
            by_oid[o.oid or 0] = o
        for topic, fn in (
            ("definitions", self._defs),
            ("columns", self._cols),
            ("indexes", self._idx),
            ("foreign_keys", self._fks),
            ("comments", self._comments),
            ("row_counts", self._counts),
        ):
            try:
                rows = self._paged(conn, topic, raw)
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception:
                raw.denied.append(topic)
                continue
            fn(raw, by_oid, rows)
        return raw

    @staticmethod
    def _defs(raw: _RawCatalog, by_oid: dict[int, _Obj], rows: list[dict[str, Any]]) -> None:
        for r in rows:
            o = by_oid.get(int(r["oid"]))
            if o is not None and r["def"] is not None:
                o.definition = str(r["def"])

    @staticmethod
    def _cols(raw: _RawCatalog, by_oid: dict[int, _Obj], rows: list[dict[str, Any]]) -> None:
        for r in rows:
            o = by_oid.get(int(r["oid"]))
            if o is not None:
                raw.columns.setdefault((o.schema, o.name), []).append(
                    CatalogColumn(str(r["nm"]), str(r["tp"]), bool(r["nul"]), int(r["cid"]), 0)
                )

    @staticmethod
    def _idx(raw: _RawCatalog, by_oid: dict[int, _Obj], rows: list[dict[str, Any]]) -> None:
        grouped: dict[tuple[int, int], list[dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault((int(r["oid"]), int(r["iid"])), []).append(r)
        for (oid, _iid), parts in grouped.items():
            o = by_oid.get(oid)
            if o is None:
                continue
            key = (o.schema, o.name)
            cols = tuple(str(p["cn"]) for p in sorted(parts, key=lambda p: int(p["ko"])))
            raw.indexes.setdefault(key, []).append(cols)
            if bool(parts[0]["pk"]):
                raw.primary[key] = cols
            elif parts[0].get("dis") == 0 and parts[0].get("hyp") == 0 and (bool(parts[0]["uc"]) or (bool(parts[0]["uq"]) and parts[0].get("hf") == 0)):
                # a filtered unique index is unique only for the rows its filter keeps; a disabled or hypothetical one enforces nothing;
                # a row with a missing flag is unknown: none of these is a key
                raw.unique.setdefault(key, []).append(cols)

    @staticmethod
    def _fks(raw: _RawCatalog, by_oid: dict[int, _Obj], rows: list[dict[str, Any]]) -> None:
        grouped: dict[int, list[dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(int(r["fid"]), []).append(r)
        for parts in grouped.values():
            parent, ref = by_oid.get(int(parts[0]["oid"])), by_oid.get(int(parts[0]["roid"]))
            if parent is None or ref is None:
                continue
            ordered = sorted(parts, key=lambda p: int(p["ord"]))
            raw.fks.append(
                ForeignKeyInfo(
                    schema_name=parent.schema,
                    table=parent.name,
                    columns=tuple(str(p["pcn"]) for p in ordered),
                    ref_schema=ref.schema,
                    ref_table=ref.name,
                    ref_columns=tuple(str(p["rcn"]) for p in ordered),
                    disabled=bool(parts[0]["dis"]),
                    not_trusted=bool(parts[0]["nt"]),
                )
            )

    @staticmethod
    def _comments(raw: _RawCatalog, by_oid: dict[int, _Obj], rows: list[dict[str, Any]]) -> None:
        names: dict[tuple[str, str], dict[int, str]] = {}
        for (sch, tbl), cols in raw.columns.items():
            names[(sch, tbl)] = {c.ordinal: c.name for c in cols}
        for r in rows:
            o = by_oid.get(int(r["oid"]))
            if o is None or r["txt"] is None:
                continue
            if int(r["cid"]) == 0:
                o.comment = str(r["txt"])
            else:
                col = names.get((o.schema, o.name), {}).get(int(r["cid"]))
                if col:
                    raw.column_comments[(o.schema, o.name, col)] = str(r["txt"])

    @staticmethod
    def _counts(raw: _RawCatalog, by_oid: dict[int, _Obj], rows: list[dict[str, Any]]) -> None:
        for r in rows:
            o = by_oid.get(int(r["oid"]))
            if o is not None and r["cnt"] is not None:
                o.row_count = int(r["cnt"])

    # ---- catalog: SQLite ---------------------------------------------------------------------
    def read_sqlite(self) -> _RawCatalog:
        raw = _RawCatalog(comments_supported=False)
        reader = SqliteCatalogReader(self.catalog, before_query=self.budget.take)

        def call(fn: Callable[..., Any], *args: Any) -> Any:
            return fn(*args)

        for schema in call(reader.list_schemas):
            if schema.lower() == "temp":
                continue
            for obj in call(reader.list_objects, schema):
                o = _Obj(schema, obj.name, obj.kind, definition=obj.sql if obj.kind == "view" else None)
                raw.objects.append(o)
                key = (schema, obj.name)
                raw.columns[key] = call(reader.list_columns, obj.name, schema)
                if obj.kind != "table":
                    continue
                pk = [c.name for c in sorted((c for c in raw.columns[key] if c.pk_position > 0), key=lambda c: c.pk_position)]
                if pk:
                    raw.primary[key] = tuple(pk)
                for k in call(reader.list_keys, obj.name, schema):
                    if k.kind == "unique":
                        raw.unique.setdefault(key, []).append(k.columns)
                for ix in call(reader.list_indexes, obj.name, schema):
                    raw.indexes.setdefault(key, []).append(ix.columns)
                for fk in call(reader.list_foreign_keys, obj.name, schema):
                    raw.fks.append(
                        ForeignKeyInfo(
                            schema_name=schema,
                            table=obj.name,
                            columns=fk.columns,
                            ref_schema=schema,
                            ref_table=fk.ref_table,
                            ref_columns=fk.ref_columns,
                        )
                    )
        return raw

    # ---- phase 2: data ----------------------------------------------------------------------
    def _run(self, conn: ReadOnlySqlConnector, sql: str) -> list[dict[str, Any]]:
        self.budget.take()
        return conn.execute_query(sql)

    def _top(self, n: int, body: str, cols: str) -> str:
        if self.dialect == "tsql":
            return f"SELECT TOP {n} {cols} {body}"
        return f"SELECT {cols} {body} LIMIT {n}"

    def _capped(self, ref: str, cols: str) -> str:
        return f"({self._top(int(self.cfg.get('auto_build.profile_sample_rows')), f'FROM {ref}', cols)}) AS s"

    def profile_table(
        self,
        conn: ReadOnlySqlConnector,
        t: TableInfo,
        raw: _RawCatalog,
        values: dict[tuple[str, str, str], list[Any]],
    ) -> None:
        ref = self._ref(t.schema_name, t.name)
        cap = int(self.cfg.get("auto_build.profile_sample_rows"))
        by_name = {c.name: self.policy.name_match(c.name) for c in t.columns}
        declared = self._declared_key_columns(t, raw)
        readable = list(t.columns)
        for c in readable:
            c.not_comparable = not self._comparable(c.type_name) or self._binary_type(c.type_name)
        aggregate: dict[str, Any] | None = None
        while readable:
            infer = [(i, c) for i, c in enumerate(readable)
                     if self._needs_type_inference(c.type_name) and not self._binary_type(c.type_name)]
            date_text = [(i, c) for i, c in enumerate(readable) if self._is_declared_text(c.type_name)]
            parts = "".join(
                f", COUNT({self._q(c.name)}) AS c{i}"
                + ("" if by_name[c.name] or c.not_comparable else f", COUNT(DISTINCT {self._q(c.name)}) AS d{i}")
                for i, c in enumerate(readable)
            )
            for i, c in infer:
                for family in ("integer", "number", "date", "text"):
                    parts += f", SUM(CASE WHEN {self._type_predicate(c.name, family)} THEN 1 ELSE 0 END) AS type_{family}_{i}"
            for i, c in date_text:
                parts += self._date_text_counts(c.name, i)
            source = self._capped(ref, ", ".join(self._q(c.name) for c in readable))
            try:
                aggregate = self._run(conn, f"SELECT COUNT(*) AS n{parts} FROM {source}")[0]
                break
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception:
                bad = []
                for c in readable:
                    try:
                        self._run(conn, f"SELECT COUNT({self._q(c.name)}) AS c FROM {self._capped(ref, self._q(c.name))}")
                    except (_BudgetExhausted, EgressBlockedError):
                        raise
                    except Exception:
                        bad.append(c.name)
                if not bad:
                    self.spot("profile_failed", schema=t.schema_name, table=t.name)
                    return
                for c in t.columns:
                    if c.name in bad:
                        c.unreadable = True
                readable = [c for c in readable if c.name not in bad]
        if aggregate is None:
            return
        binary_columns = [c for c in readable if self._binary_type(c.type_name)]
        if binary_columns:
            length = "length" if self.dialect == "sqlite" else "DATALENGTH"
            sql = "SELECT " + ", ".join(
                f"MAX({length}({self._q(c.name)})) AS l{i}" for i, c in enumerate(binary_columns)
            ) + f" FROM {ref}"
            try:
                length_row = self._run(conn, sql)[0]
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception:
                length_row = {}
                self.spot("profile_failed", schema=t.schema_name, table=t.name)
            for i, c in enumerate(binary_columns):
                c.max_length = int(length_row[f"l{i}"]) if length_row.get(f"l{i}") is not None else None
        total = int(aggregate["n"])
        if total >= cap and (t.row_count is None or t.row_count > cap):
            self.spot("profiling_capped", schema=t.schema_name, table=t.name)
        elif t.row_count is None:
            t.row_count = total
        min_rows = int(self.cfg.get("auto_build.min_value_check_rows"))
        for i, c in infer:
            self._apply_value_type(c, aggregate, i)
        for i, c in date_text:
            self._apply_date_text_form(c, aggregate, i)
        value_rows = int(self.cat("value_check_rows"))
        candidates: list[tuple[int, ColumnInfo]] = []
        for i, c in enumerate(readable):
            filled = int(aggregate[f"c{i}"])
            c.fill_rate = (filled / total) if total else 0.0
            if self._binary_type(c.type_name):
                c.sensitive, c.sensitive_reason, c.checked = True, "binary_value", True
                self.spot("binary_value_not_usable", schema=t.schema_name, table=t.name, column=c.name)
            elif 0 < filled < min_rows:
                c.sensitive, c.sensitive_reason, c.checked = True, "too_few_values", True
                c.key_few_values = (not by_name[c.name]) and c.name in declared
            elif by_name[c.name]:
                c.sensitive, c.sensitive_reason, c.checked = True, "name", True
            elif filled:
                candidates.append((i, c))
            else:
                c.distinct_count, c.checked = self._distinct(aggregate, i), True
        if candidates:
            self._value_checks(conn, t, raw, ref, candidates, aggregate, value_rows, values)

    def _value_checks(
        self,
        conn: ReadOnlySqlConnector,
        t: TableInfo,
        raw: _RawCatalog,
        ref: str,
        candidates: list[tuple[int, ColumnInfo]],
        aggregate: dict[str, Any],
        value_rows: int,
        values: dict[tuple[str, str, str], list[Any]],
    ) -> None:
        cols = ", ".join(self._q(c.name) for _, c in candidates)
        tests = [f"WHERE {self._q(c.name)} IS NOT NULL" for _, c in candidates]
        where = " OR ".join(t_.split(" ", 1)[1] for t_ in tests)
        failed: str | None = None
        rows: list[dict[str, Any]] = []
        try:
            rows = self._run(conn, self._top(value_rows, f"FROM {ref} WHERE {where}", cols))
        except _BudgetExhausted:
            for _, c in candidates:
                c.sensitive, c.sensitive_reason = True, "value_check_failed"
            raise
        except EgressBlockedError:
            raise
        except Exception as exc:
            failed = type(exc).__name__
        if failed is not None:
            for _, c in candidates:
                c.sensitive, c.sensitive_reason = True, "value_check_failed"
            self.spot("value_check_failed", schema=t.schema_name, table=t.name, error_type=failed)
            return
        min_rows = int(self.cfg.get("auto_build.min_value_check_rows"))
        for pos, (i, c) in enumerate(candidates):
            sample = [r[c.name] for r in rows if r.get(c.name) is not None]
            filled = int(aggregate[f"c{i}"])
            if any(isinstance(value, (bytes, bytearray, memoryview)) for value in sample):
                c.sensitive, c.sensitive_reason, c.checked, c.distinct_count = True, "binary_value", True, None
                self.spot("binary_value_not_usable", schema=t.schema_name, table=t.name, column=c.name)
                continue
            if len(sample) < min(filled, value_rows):
                try:
                    sample = self._follow_up(conn, ref, c, value_rows, tests[pos])
                except _BudgetExhausted:
                    for _, rest in candidates[pos:]:
                        rest.sensitive, rest.sensitive_reason = True, "value_check_failed"
                    raise
                except EgressBlockedError:
                    raise
                except Exception as exc:
                    c.sensitive, c.sensitive_reason = True, "value_check_failed"
                    self.spot("value_check_failed", schema=t.schema_name, table=t.name, error_type=type(exc).__name__)
                    continue
                if len(sample) < min_rows:
                    c.sensitive, c.sensitive_reason, c.checked = True, "too_few_values", True
                    c.key_few_values = c.name in self._declared_key_columns(t, raw)  # candidates are never name-matched
                    values[(t.schema_name, t.name, c.name)] = sample  # memory only: remask_known_values masks it in text (S2-m2)
                    continue
            values[(t.schema_name, t.name, c.name)] = sample
            verdict = self.policy.classify_column(c.name, sample)
            c.checked = True
            if verdict.sensitive:
                c.sensitive, c.sensitive_reason = True, str(verdict.reason)
            else:
                c.distinct_count = self._distinct(aggregate, i)

    @staticmethod
    def _distinct(aggregate: dict[str, Any], i: int) -> int | None:
        """Distinct count of column i; None when it was not asked for (a type the database cannot compare)."""
        value = aggregate.get(f"d{i}")
        return None if value is None else int(value)

    def _comparable(self, type_name: str) -> bool:
        base = re.sub(r"\(.*", "", str(type_name)).strip().lower()
        return base not in {str(x).lower() for x in self.cat("non_comparable_types").get(self.dialect, [])}

    def _binary_type(self, type_name: str) -> bool:
        base = re.sub(r"\(.*", "", str(type_name)).strip().lower()
        return base in {str(value).lower() for value in self.cat("binary_types").get(self.dialect, [])}

    def _is_declared_text(self, type_name: str) -> bool:
        base = re.sub(r"\(.*", "", str(type_name)).strip().casefold()
        return base in {str(value).casefold() for value in self.cat("type_families").get("text", [])}

    def _date_text_present(self, column: str) -> str:
        """Not NULL, not empty, not only spaces: anything else is a missing date."""
        value = self._q(column)
        if self.dialect == "tsql":
            return f"CONVERT(nvarchar(max), {value}) <> ''"
        return f"TRIM({value}) <> ''"

    def _date_text_counts(self, column: str, index: int) -> str:
        """The aggregates for one text column: filled values, values per form, filled values either day / month order reads, and the
        first and last month of the compact form. Counts and months only, never a value."""
        present = self._date_text_present(column)
        forms = self.cat("date_text_formats")
        tests = {form: self._date_text_predicate(column, form) for form in forms}
        filled = "filled"
        parts = f", SUM(CASE WHEN {present} THEN 1 ELSE 0 END) AS dt_{filled}_{index}"
        for form, test in tests.items():
            parts += f", SUM(CASE WHEN {present} AND {test} THEN 1 ELSE 0 END) AS dt_{form}_{index}"
        for form in tests:
            other = f"mdy{form[3:]}"
            if form.startswith("dmy") and other in tests:
                either, alias = f"(({tests[form]}) OR ({tests[other]}))", f"either{form[3:]}"
                parts += f", SUM(CASE WHEN {present} AND {either} THEN 1 ELSE 0 END) AS dt_{alias}_{index}"
            if str(forms[form]["separator"]) == "":
                cut = "SUBSTRING" if self.dialect == "tsql" else "substr"
                month = f"{cut}({self._q(column)}, {forms[form]['year_start']}, {forms[form]['day_start'] - forms[form]['year_start']})"
                # the month of the values the form reads (NULL elsewhere, so MIN and MAX skip them)
                picked = f"IIF({present} AND {tests[form]}, {month}, NULL)"
                parts += f", MIN({picked}) AS first_{form}_{index}, MAX({picked}) AS last_{form}_{index}"
        return parts

    def _date_text_predicate(self, column: str, form: str) -> str:
        """The very reading queries use (`date_text.value`): a value counts here exactly when a query can read it."""
        years = self._compact_years() if str(self.cat("date_text_formats")[form]["separator"]) == "" else None
        read = date_text.value(exp.column(exp.to_identifier(column, quoted=True)), form, self.dialect, years)
        return f"({read.sql(dialect=self.dialect)}) IS NOT NULL"

    def _compact_years(self) -> tuple[int, int]:
        first, last = (int(self.cfg.get(f"auto_build.date_text_{end}_year")) for end in ("min", "max"))
        return first, last

    def _apply_date_text_form(self, column: ColumnInfo, aggregate: Mapping[str, Any], index: int) -> None:
        filled = int(aggregate.get(f"dt_filled_{index}") or 0)
        if not filled or filled < int(self.cfg.get("auto_build.date_text_min_values")):
            return
        # a candidate while the values it does not read stay within the share a period answer may leave out (same setting)
        allowed = float(self.cfg.get("answer.max_unreadable_date_share")) * filled
        forms = self.cat("date_text_formats")
        matched = {form: int(aggregate.get(f"dt_{form}_{index}") or 0) for form in forms}
        complete = [form for form, count in matched.items() if count == filled]
        near = [form for form, count in matched.items() if filled - count <= allowed]
        for separator in ("slash", "dash", "dot"):
            pair = (f"dmy_{separator}", f"mdy_{separator}")
            # both orders read everything, or each value has exactly some order but no order reads all of them: one question
            either = int(aggregate.get(f"dt_either_{separator}_{index}") or 0)
            # no value tells the order: both read the same values (all of them, or all but the unreadable share). One order that
            # reads everything decides alone (13/04).
            both = all(form in complete for form in pair) or (
                not any(form in complete for form in pair) and all(form in near and matched[form] == either for form in pair))
            # some values read only as day/month and others only as month/day: no one order is right for the column
            clash = all(0 < either - matched[form] for form in pair) and filled - either <= allowed
            if clash:
                column.date_text_form = f"mixed_{separator}"
                return
            if both:
                column.date_text_form = f"ambiguous_{separator}"
                column.date_text_unreadable = (filled - either) or None
                return
        found = complete or near
        if len(found) != 1:
            return
        form = found[0]
        column.date_text_unreadable = (filled - matched[form]) or None
        # Eight digits are a date or a number. Real dates that run over a month boundary cannot be a plain running number (it would
        # pass day 31); within one month they could be, so the admin is asked. The column name plays no part.
        unsure = str(forms[form]["separator"]) == "" and aggregate.get(f"first_{form}_{index}") == aggregate.get(f"last_{form}_{index}")
        column.date_text_form = "ambiguous_compact" if unsure else form

    def _needs_type_inference(self, declared: str) -> bool:
        normalized = str(declared or "").split("(", 1)[0].strip().casefold()
        return normalized in {str(t).strip().casefold() for t in self.cat("type_inference_uninformative")}

    def _type_predicate(self, column: str, family: str) -> str:
        name = self._q(column)
        if self.dialect == "sqlite":
            if family == "integer":
                return f"typeof({name}) = 'integer'"
            if family == "number":
                return f"typeof({name}) IN ('integer', 'real')"
            if family == "date":
                return (f"typeof({name}) = 'text' AND ({name} LIKE '____-__-__' OR {name} LIKE '____-__-__ %' "
                        f"OR {name} LIKE '____-__-__T%') AND date({name}) IS NOT NULL")
            return f"typeof({name}) = 'text'"
        canonical = (f"TRY_CONVERT(nvarchar(max), {name}) NOT LIKE '0[0-9]%' "
                     f"AND TRY_CONVERT(nvarchar(max), {name}) NOT LIKE '-0[0-9]%' "
                     f"AND TRY_CONVERT(nvarchar(max), {name}) NOT LIKE '+0[0-9]%' ")
        if family == "integer":
            return f"TRY_CONVERT(bigint, {name}) IS NOT NULL AND {canonical}"
        if family == "number":
            return f"TRY_CONVERT(float, {name}) IS NOT NULL AND {canonical}"
        if family == "date":
            text = f"TRY_CONVERT(nvarchar(max), {name})"
            return (f"TRY_CONVERT(date, {name}, 23) IS NOT NULL AND {text} LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]%' "
                    f"AND (LEN({text}) = 10 OR SUBSTRING({text}, 11, 1) IN (' ', 'T'))")
        return f"TRY_CONVERT(nvarchar(max), {name}) IS NOT NULL"

    def _apply_value_type(self, column: ColumnInfo, aggregate: Mapping[str, Any], index: int) -> None:
        non_null = int(aggregate.get(f"c{index}") or 0)
        if non_null < int(self.cat("type_inference_min_values")):
            return
        families = ("integer", "number", "date", "text")
        shares = {family: int(aggregate.get(f"type_{family}_{index}") or 0) / non_null for family in families}
        column.type_inference_shares = shares
        threshold = float(self.cat("type_inference_min_share"))
        inferred = next((family for family in families if shares[family] >= threshold), None)
        inferred_count = int(aggregate.get(f"type_{inferred}_{index}") or 0) if inferred else 0
        mixed = inferred is None or inferred_count != non_null
        effective = "text" if mixed else {"integer": "integer", "number": "numeric", "date": "date", "text": "text"}[inferred]
        if column.type_name:
            column.declared_type_name = column.type_name
        column.type_name = effective
        column.type_inferred = True
        column.type_inference_mixed = mixed

    @staticmethod
    def _declared_key_columns(t: TableInfo, raw: _RawCatalog) -> set[str]:
        """Columns of this table named by a declared primary key, unique key or foreign key (either side)."""
        found: set[str] = set(t.primary_key)
        for key in t.unique_keys:
            found.update(key)
        for fk in raw.fks:
            if (fk.schema_name, fk.table) == (t.schema_name, t.name):
                found.update(fk.columns)
            if (fk.ref_schema, fk.ref_table) == (t.schema_name, t.name):
                found.update(fk.ref_columns)
        return found

    def _follow_up(self, conn: ReadOnlySqlConnector, ref: str, c: ColumnInfo, value_rows: int, test: str) -> list[Any]:
        rows = self._run(conn, self._top(value_rows, f"FROM {ref} {test}", self._q(c.name)))
        return [r[c.name] for r in rows if r.get(c.name) is not None]

    def hide_unchecked(self, tables: list[TableInfo]) -> None:
        """A column that never went through the value check is hidden, never shown as clean (S2-m1)."""
        for t in tables:
            for c in t.columns:
                if not c.checked and not c.sensitive and not c.unreadable:
                    c.sensitive, c.sensitive_reason = True, "not_checked"

    def finish_sensitivity(
        self, tables: list[TableInfo], raw: _RawCatalog, values: dict[tuple[str, str, str], list[Any]]
    ) -> set[tuple[str, str, str]]:
        """Opaque-id rule (B1a): evaluated after the sensitivity pass; keys and join candidates are exempt."""
        exempt_cols: set[tuple[str, str, str]] = set()
        key_cols: set[tuple[str, str, str]] = set()
        for t in tables:
            k = (t.schema_name, t.name)
            for group in [raw.primary.get(k, ())] + list(raw.unique.get(k, [])):
                key_cols.update((t.schema_name, t.name, c) for c in group)
        for fk in raw.fks:
            key_cols.update((fk.schema_name, fk.table, c) for c in fk.columns)
            key_cols.update((fk.ref_schema, fk.ref_table, c) for c in fk.ref_columns)
        distinct_share = float(self.cfg.get("auto_build.opaque_id_min_distinct_share"))
        inclusion = float(self.cfg.get("auto_build.inclusion_min_share"))
        sets = {k: {str(v) for v in vs} for k, vs in values.items()}
        for t in tables:
            for c in t.columns:
                key = (t.schema_name, t.name, c.name)
                if c.sensitive or c.unreadable:
                    continue
                vals = values.get(key, [])
                if not self.policy.is_opaque_id_column(vals, distinct_share):
                    continue
                mine = sets[key]
                overlaps = any(
                    other[:2] != key[:2] and mine and len(mine & theirs) / len(mine) >= inclusion
                    for other, theirs in sets.items()
                )
                if key in key_cols or overlaps:
                    exempt_cols.add(key)
                else:
                    c.sensitive, c.sensitive_reason = True, "opaque_id"
        for t in tables:
            for c in t.columns:
                if c.sensitive:
                    c.distinct_count = None
        return exempt_cols

    def _known_values(self, tables: list[TableInfo], values: dict[tuple[str, str, str], list[Any]]) -> set[str]:
        """Sampled values of hidden columns, long enough to be searched for in free text."""
        floor = int(self.cat("mask_known_value_min_length"))
        return {
            str(v).strip()
            for t in tables
            for c in t.columns
            if c.sensitive
            for v in values.get((t.schema_name, t.name, c.name), [])
            if len(str(v).strip()) >= floor
        }

    def remask_known_values(self, tables: list[TableInfo], values: dict[tuple[str, str, str], list[Any]]) -> None:
        """Mask sampled values of hidden columns inside comments and view/procedure text before storage (B1a, A7)."""
        known = self._known_values(tables, values)
        if not known:
            return

        def fix(text: str | None) -> str | None:
            return None if text is None else self.policy.mask_known(text, known)

        for t in tables:
            t.comment = fix(t.comment)
            for c in t.columns:
                c.comment = fix(c.comment)
        for v in self.snap.views:
            v.definition = fix(v.definition)
        for p in self.snap.procedures:
            p.definition = fix(p.definition)

    def min_max(self, conn: ReadOnlySqlConnector, t: TableInfo) -> None:
        ref = self._ref(t.schema_name, t.name)
        eligible = [
            (i, c)
            for i, c in enumerate(t.columns)
            if not c.sensitive and not c.unreadable and not c.not_comparable and self._family(c.type_name) in ("number", "date")
        ]
        if not eligible:
            return
        parts = ", ".join(f"MIN({self._q(c.name)}) AS lo{i}, MAX({self._q(c.name)}) AS hi{i}" for i, c in eligible)
        try:
            row = self._run(conn, f"SELECT {parts} FROM {ref}")[0]
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception:
            self.spot("profile_failed", schema=t.schema_name, table=t.name)
            return
        for i, c in eligible:
            # S8-M1: the privacy check only saw a sample, so the lowest/highest value of the whole table is checked again here,
            # once at the source. The snapshot (JSON) and the HTML report both read this masked value.
            c.min_value, c.max_value = self._mask_sample(row.get(f"lo{i}")), self._mask_sample(row.get(f"hi{i}"))

    def _mask_sample(self, value: Any) -> Any:
        value = _finite(value)
        if not self.mask_on or value is None:
            return value
        if isinstance(value, str):
            return self.policy.mask_text(value)
        return self.policy.mask_value(value, whole=True) if self.policy.value_class(value) else value

    def date_examples(self, conn: ReadOnlySqlConnector, t: TableInfo, exempt: set[tuple[str, str, str]], known: set[str]) -> None:
        """Up to a few unreadable values per candidate date column, for the admin's question. Only columns whose values may be
        shown, cleaned like sample values."""
        ref = self._ref(t.schema_name, t.name)
        for c in t.columns:
            if not c.date_text_unreadable or c.sensitive or c.unreadable:
                continue
            kind = str(c.date_text_form).removeprefix("ambiguous_")
            forms = [f for f in self.cat("date_text_formats") if f == kind or f in (f"dmy_{kind}", f"mdy_{kind}", f"ymd_{kind}")]
            if str(c.date_text_form).startswith("ambiguous_") and kind != "compact":
                forms = [f"dmy_{kind}", f"mdy_{kind}"]
            read = " OR ".join(f"({self._date_text_predicate(c.name, f)})" for f in forms)
            name = self._q(c.name)
            body = f"FROM {ref} WHERE {self._date_text_present(c.name)} AND IIF({read}, 1, 0) = 0 ORDER BY {name}"
            try:
                rows = self._run(conn, self._top(int(self.cat("date_text_examples")), body, name))
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception as exc:
                self.spot("sample_failed", schema=t.schema_name, table=t.name, error_type=type(exc).__name__)
                continue
            hidden = self.mask_on and (t.schema_name, t.name, c.name) in exempt
            found = [self.policy.mask_value(r.get(c.name), whole=True) if hidden else self._mask_sample(r.get(c.name)) for r in rows]
            c.date_text_examples = tuple(self.policy.mask_known(str(v), known) for v in found if v is not None)

    def samples(self, conn: ReadOnlySqlConnector, t: TableInfo, raw: _RawCatalog, exempt: set[tuple[str, str, str]]) -> None:
        shown = [c for c in t.columns if not c.sensitive and not c.unreadable]
        if not shown:
            return
        if not t.primary_key:
            self.spot("unstable_sample_order", schema=t.schema_name, table=t.name)
            return
        ref = self._ref(t.schema_name, t.name)
        order = ", ".join(self._q(c) for c in t.primary_key)
        cols = ", ".join(self._q(c.name) for c in shown)
        failed: str | None = None
        rows: list[dict[str, Any]] = []
        try:
            rows = self._run(conn, self._top(int(self.cfg.get("auto_build.sample_rows_shown")), f"FROM {ref} ORDER BY {order}", cols))
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception as exc:
            failed = type(exc).__name__
        if failed is not None:
            self.spot("sample_failed", schema=t.schema_name, table=t.name, error_type=failed)
            return
        for r in rows:
            sample = {
                    c.name: (
                        self.policy.mask_value(_finite(r.get(c.name)), whole=True)
                        if self.mask_on and (t.schema_name, t.name, c.name) in exempt
                        else self._mask_sample(r.get(c.name))
                    )
                    for c in shown
                }
            binary = {name for name, value in sample.items() if isinstance(value, (bytes, bytearray, memoryview))}
            for name in binary:
                col = next((candidate for candidate in t.columns if candidate.name == name), None)
                if col is not None:
                    col.sensitive, col.sensitive_reason, col.distinct_count = True, "binary_value", None
                sample.pop(name, None)
            t.samples.append(sample)
        for name in sorted({c.name for c in t.columns if c.sensitive_reason == "binary_value"}):
            self.spot("binary_value_not_usable", schema=t.schema_name, table=t.name, column=name)

    # ---- run ----------------------------------------------------------------------------------
    def run(self) -> Snapshot:
        status = self.catalog.test_connection()
        if not status.ok:
            raise ConfigError(self.svc.get_message("MSG-DISC-05"))
        self.spot("standing_visibility_limit")
        self.spot("person_names_limit")
        raw = _RawCatalog()
        stopped = False
        try:
            raw = self.read_sqlite() if self.dialect == "sqlite" else self.read_sqlserver()
        except _BudgetExhausted:
            stopped = True
        if raw.truncated:
            self.spot("scan_possibly_incomplete")
        for topic in raw.denied:
            self.spot("catalog_query_denied", what=topic)
        if not raw.comments_supported:
            self.spot("comments_not_supported")
        tables = self._assemble(raw)
        values: dict[tuple[str, str, str], list[Any]] = {}
        exempt: set[tuple[str, str, str]] = set()
        if not stopped and tables:
            try:
                exempt = self._phase2(tables, raw, values)
            except _BudgetExhausted:
                stopped = True
        if stopped:
            self.spot("limit_reached")
        self.hide_unchecked(tables)
        self._flags(tables, raw)
        self.snap.tables, self.snap.queries_used = tables, self.budget.used
        self.snap.blind_spots = self.spots
        self.snap.foreign_keys = [
            f for f in raw.fks if not self.is_hidden(f.schema_name, f.table) and not self.is_hidden(f.ref_schema, f.ref_table)
        ]
        del exempt, values
        self.snap.content_sha256, self.snap.hash_source = snapshot_content_sha256(self.snap), "scan"
        self._audit_done()
        self._write()
        return self.snap

    def _withheld_views(self, raw: _RawCatalog) -> set[tuple[str, str]]:
        """Views whose text names a hidden table, plus every view whose text names such a view (any depth; a cycle just stops).

        Known limit (over-hiding, never a leak): a withheld view is matched by its short name only, so a withheld view called e.g. `status`
        also withholds an unrelated view that uses that word, or a same-named view in another schema.
        """
        views = [o for o in raw.objects if o.kind == "view" and not self.is_hidden(o.schema, o.name)]
        withheld = {(o.schema, o.name) for o in views if self.mentions_hidden(o.definition)}
        changed = bool(withheld)
        while changed:
            changed = False
            names = {_norm_ident(n) for _, n in withheld}
            for o in views:
                if (o.schema, o.name) in withheld or not o.definition:
                    continue
                if self.mentions_names(o.definition, names):
                    withheld.add((o.schema, o.name))
                    changed = True
        return withheld

    def _assemble(self, raw: _RawCatalog) -> list[TableInfo]:
        tables: list[TableInfo] = []
        withheld_views = self._withheld_views(raw)
        withheld_names = {_norm_ident(n) for _, n in withheld_views}
        for o in raw.objects:
            if self.is_hidden(o.schema, o.name):
                self.hidden_count += 1
                continue
            key = (o.schema, o.name)
            cols = raw.columns.get(key, [])
            if o.kind == "table":
                tables.append(
                    TableInfo(
                        schema_name=o.schema,
                        name=o.name,
                        columns=[
                            ColumnInfo(
                                name=c.name,
                                type_name=c.type_name,
                                nullable=c.nullable,
                                ordinal=c.ordinal,
                                comment=self.text(raw.column_comments.get((o.schema, o.name, c.name))),
                            )
                            for c in cols
                        ],
                        primary_key=raw.primary.get(key, ()),
                        unique_keys=list(dict.fromkeys(tuple(k) for k in raw.unique.get(key, []))),
                        indexes=list(raw.indexes.get(key, [])),
                        row_count=o.row_count,
                        comment=self.text(o.comment),
                    )
                )
            elif o.kind == "view":
                withheld = (o.schema, o.name) in withheld_views
                self.snap.views.append(
                    ViewInfo(
                        schema_name=o.schema,
                        name=o.name,
                        columns=[] if withheld else [c.name for c in cols],
                        definition=None if withheld else self.text(o.definition),
                    )
                )
                if withheld:
                    self.spot("built_on_hidden_table", schema=o.schema, table=o.name)
                if o.definition is None:
                    self.spot("view_definition_unreadable", schema=o.schema, table=o.name)
            else:
                withheld = self.mentions_hidden(o.definition) or self.mentions_names(o.definition, withheld_names)
                self.snap.procedures.append(
                    ProcedureInfo(schema_name=o.schema, name=o.name, definition=None if withheld else self.text(o.definition))
                )
                if withheld:
                    self.spot("built_on_hidden_table", schema=o.schema, table=o.name)
                if o.definition is None:
                    self.spot("procedure_definition_unreadable", schema=o.schema, table=o.name)
        return tables

    def _connect(self, tables: list[TableInfo]) -> ReadOnlySqlConnector:
        conn = self.factory([self._allowed_name(t.schema_name, t.name) for t in tables])
        if not conn.test_connection().ok:
            raise ConfigError(self.svc.get_message("MSG-DISC-05"))
        return conn

    def _phase2(
        self, tables: list[TableInfo], raw: _RawCatalog, values: dict[tuple[str, str, str], list[Any]]
    ) -> set[tuple[str, str, str]]:
        conn = self._connect(tables)
        try:
            for t in tables:
                self.profile_table(conn, t, raw, values)
        except _BudgetExhausted:
            self.hide_unchecked(tables)
            self.finish_sensitivity(tables, raw, values)
            self.remask_known_values(tables, values)
            raise
        self.hide_unchecked(tables)
        exempt = self.finish_sensitivity(tables, raw, values)
        self.remask_known_values(tables, values)
        live = [t for t in tables if any(not c.sensitive and not c.unreadable for c in t.columns)]
        if not live:
            return exempt
        if len(live) != len(tables):
            conn = self._connect(live)
        for t in live:
            self.min_max(conn, t)
        for t in live:
            self.samples(conn, t, raw, exempt)
            self.date_examples(conn, t, exempt, self._known_values(tables, values))
        return exempt

    def _flags(self, tables: list[TableInfo], raw: _RawCatalog) -> None:
        for t in tables:
            if not t.primary_key:
                self.spot("table_without_primary_key", schema=t.schema_name, table=t.name)
            if raw.comments_supported and not t.comment:
                self.spot("missing_comment", schema=t.schema_name, table=t.name)
            for c in t.columns:
                if c.unreadable:
                    self.spot("column_not_readable", schema=t.schema_name, table=t.name, column=c.name)
                elif c.sensitive and c.sensitive_reason == "value_check_failed":
                    continue
                elif c.sensitive and c.sensitive_reason == "not_checked":
                    self.spot("not_checked", schema=t.schema_name, table=t.name, column=c.name)
                elif c.sensitive and c.sensitive_reason == "too_few_values":
                    self.spot("too_few_values", schema=t.schema_name, table=t.name, column=c.name)
                elif c.sensitive:
                    self.spot("sensitive_column_hidden", schema=t.schema_name, table=t.name, column=c.name)
        if self.hidden_count:
            self.spot("excluded_by_setting", count=self.hidden_count)

    def _audit_done(self) -> None:
        if self.audit is None:
            return
        self.audit.record_event(
            kind="discovery_scan_done",
            rule_id=str(self.cat("audit_rule_id")),
            pid=os.getpid(),
            protocol="SQLITE" if self.dialect == "sqlite" else "TDS",
            remote_ip=str(self.cfg.get("network.engine_host")),
            remote_port=int(self.svc.engine_setting("audit", "sentinel_no_port")),
            details={
                "tables": len(self.snap.tables),
                "views": len(self.snap.views),
                "procedures": len(self.snap.procedures),
                "hidden_columns": sum(1 for t in self.snap.tables for c in t.columns if c.sensitive),
                "blind_spots": len(self.snap.blind_spots),
                "queries": self.snap.queries_used,
            },
        )

    def _write(self) -> None:
        out = self.cfg.get("discovery.output_dir")
        if not out:
            return
        target = Path(str(out))
        target.mkdir(parents=True, exist_ok=True)
        (target / str(self.cat("snapshot_filename"))).write_text(self.snap.model_dump_json(indent=2), encoding="utf-8")


def scan(
    catalog_connector: ReadOnlySqlConnector,
    *,
    data_connector_factory: Callable[[Sequence[str]], ReadOnlySqlConnector],
    config_service: ConfigService | None = None,
    config: EngineConfig | None = None,
    audit_store: AuditStore | None = None,
    catalog_page_rows: int | None = None,
) -> Snapshot:
    """Run the two-phase structure scan and return a snapshot that holds no sensitive value."""
    svc = config_service or ConfigService()
    cfg = config or svc.load()
    return _Scanner(catalog_connector, data_connector_factory, svc, cfg, audit_store, catalog_page_rows).run()
