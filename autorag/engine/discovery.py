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
from decimal import Decimal
from pathlib import Path
from typing import Any, Collection

from pydantic import BaseModel, ConfigDict, Field, field_validator

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.sensitive import UNJUDGED_REASONS, SensitivePolicy, build_policy, column_key
from autorag.engine.private_codes import CODE_SQL_TYPE
from autorag.engine.sql_connector import (
    Unreadable,
    CatalogColumn,
    ReadOnlySqlConnector,
    SqliteCatalogReader,
)

_WORD_RE = r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])"
_IDENT_STRIP = '[]"`'


# --------------------------------------------------------------------------------------------------
# Snapshot models
# --------------------------------------------------------------------------------------------------
def _not_text(value: Any) -> bool:
    """A picture or file: binary content, or text holding a NUL character. Never sampled and never stored."""
    return isinstance(value, (bytes, bytearray, memoryview)) or (isinstance(value, str) and "\x00" in value)


def _finite(value: Any) -> Any:
    """A non-finite float cannot survive JSON, so it is stored as its text (inf, -inf, nan) before anything is hashed.
    Binary content that got this far is dropped: it cannot be hashed either and is never stored."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return None
    return str(value) if isinstance(value, float) and not math.isfinite(value) else value


# The app's own topic file keeps a decimal as a whole number (value times 10^scale) and says so in the declared type.
_SCALED_TYPE = re.compile(r"DECIMAL_SCALED\(\d+,\s*(\d+)\)", re.IGNORECASE)


def _as_written(type_name: str, values: Sequence[Any]) -> Sequence[Any]:
    """The values as a person would write them: the privacy check must not read 12.5 kept as 12500000000 as a phone number."""
    found = _SCALED_TYPE.fullmatch(str(type_name).strip())
    if found is None:
        return values
    scale = int(found.group(1))
    return [Decimal(v).scaleb(-scale).normalize() if isinstance(v, int) else v for v in values]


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


def _between_zero_and_one(low: Any, high: Any) -> bool:
    try:
        return 0 <= float(low) and float(high) <= 1
    except (TypeError, ValueError, OverflowError):
        return False


class ColumnInfo(_SnapModel):
    name: str
    type_name: str
    nullable: bool
    ordinal: int
    sensitive: bool = False
    sensitive_reason: str | None = None
    # the column whose state this one took over, because both have the same name ("schema.table.column")
    sensitive_from: str = Field(default="", exclude_if=lambda value: not value)
    unreadable: bool = False
    # held as one-way codes of a private value: told apart and counted, never read, listed, grouped or matched by name
    coded: bool = Field(default=False, exclude_if=lambda value: not value)
    checked: bool = False  # True once the column went through the value check (S2-m1)
    # R13: hidden only because it has too few values, no name pattern matches, and it sits in a declared PK/unique/FK constraint.
    # The column stays hidden; the join step may COUNT it (never read a value) for the declared link.
    key_few_values: bool = False
    # S8-M3: a type the database cannot compare or sort (xml, text, image, geography...): counted, never DISTINCT/MIN/MAX/joined.
    not_comparable: bool = False
    # most sample values look like a street address: the column waits for the admin like a personal one
    address_values: bool = Field(default=False, exclude_if=lambda value: not value)
    # every value of a number column lies between 0 and 1: a rate (the values themselves are not kept in a generation)
    share_of_one: bool = Field(default=False, exclude_if=lambda value: not value)
    # why the table and the kind of values say the column is about a person (`person_evidence.judge`); "" = they do not
    person: str = Field(default="", exclude_if=lambda value: not value)
    fill_rate: float | None = None
    distinct_count: int | None = None
    max_length: int | None = Field(default=None, exclude_if=lambda value: value is None)
    min_value: Any = None
    max_value: Any = None
    comment: str | None = None
    declared_type_name: str | None = None
    # a text column whose EVERY value is a month ("month": 2012-07, "month_number": 201207) or a day written with the day and
    # month order nobody has said ("day_month": 03/04/2012; recognised, never read as a date)
    date_form: str = Field(default="", exclude_if=lambda value: not value)
    type_inferred: bool = False
    type_inference_mixed: bool = False
    type_inference_shares: dict[str, float] = Field(default_factory=dict)

    # what the values of a text column are besides text: "code" (identifies), "number_text" (numbers stored as text),
    # "text" (free text); "" = none of these
    looks: str = Field(default="", exclude_if=lambda value: not value)
    # L2c (`person_evidence.judge`): a place, category or status of many persons (groups and filters of totals only), and a
    # column judged NOT to be about a person, whatever a word of its name says
    crowd: bool = Field(default=False, exclude_if=lambda value: not value)
    # facts of a number's range, kept because a stored snapshot holds no smallest or largest value
    bad_values: int = Field(default=0, exclude_if=lambda value: not value)  # values of the Build's sample that could not be read
    negative: bool = Field(default=False, exclude_if=lambda value: not value)
    running: bool = Field(default=False, exclude_if=lambda value: not value)  # every row another whole number, one by one
    cleared: bool = Field(default=False, exclude_if=lambda value: not value)
    # measured by `person_evidence.judge`: why a text is no sure group ("values": long, web, mail or code; "varied": hardly
    # repeats); a running total per thing; a date that is never later than the table's other dates in the rows read
    unclear: str = Field(default="", exclude_if=lambda value: not value)
    cumulative: bool = Field(default=False, exclude_if=lambda value: not value)
    first_date: bool = Field(default=False, exclude_if=lambda value: not value)
    part_of_one: bool = Field(default=False, exclude_if=lambda value: not value)  # fractions from 0 to 1, not all zero
    # "a/b": in every row read, this number is the quotient (or per cent) of two other columns of the row
    quotient_of: str = Field(default="", exclude_if=lambda value: not value)

    # hidden only because too few values were there to judge: no name, value or table says it is about a person
    few_only: bool = Field(default=False, exclude_if=lambda value: not value)

    @property
    def about_a_person(self) -> bool:
        """What the values say, for the one rule `generated_measures.is_personal`."""
        return bool(self.address_values or self.person)

    @field_validator("min_value", "max_value", mode="before")
    @classmethod
    def _bounds_finite(cls, value: Any) -> Any:
        return _finite(value)


def quotient_columns(names: list[str], rows: list[dict[str, Any]], least: int) -> dict[str, str]:
    """{column: "a/b"} for every column that in EVERY row read equals a / b or 100 * a / b of two other columns, as far as its
    own decimals go. A whole number counts only as a per cent of two whole numbers (a count is no quotient). Where two of the
    found columns are each other's quotient (a = b * c) neither is named: which one is the result is not proven. Where
    a = b * c holds exactly in every row and c has no more decimals than a, c is what was typed (a price) and a the result."""
    values: dict[str, list[float | None]] = {}
    for name in names:
        column: list[float | None] = []
        for row in rows:
            try:
                number = float(row[name]) if row.get(name) is not None else None
            except (TypeError, ValueError):
                number = None
            column.append(number)
        values[name] = column
    decimals = {n: max((len(f"{v:.6f}".rstrip("0").split(".")[1]) for v in values[n] if v is not None), default=0)
                for n in names}
    varied = {n for n in names if len({v for v in values[n] if v is not None}) > 1}

    def holds(c: str, a: str, b: str, scale: int) -> bool:
        slack = 0.5 * 10 ** -decimals[c] * 1.0001
        seen = 0
        for got, top, under in zip(values[c], values[a], values[b]):
            if got is None or top is None or not under:
                continue
            if abs(got - scale * top / under) > slack + 1e-9 * abs(got):
                return False
            seen += 1
        return seen >= least

    def typed(c: str, a: str, b: str) -> bool:  # a = b * c exactly: an amount of pieces at a price, not a quotient
        return decimals[c] <= decimals[a] and all(
            abs(top - got * under) <= 1e-9 * max(1.0, abs(top))
            for got, top, under in zip(values[c], values[a], values[b]) if got is not None and top is not None and under)

    found: dict[str, tuple[str, str]] = {}
    for c in names:
        if c not in varied:
            continue
        for a in names:
            for b in names:
                if len({a, b, c}) != 3 or a not in varied or b not in varied or c in found:
                    continue
                for scale in (1, 100):
                    if not decimals[c] and (scale == 1 or decimals[a] or decimals[b]
                                            or any(v is not None and not 0 <= v <= 100 for v in values[c])):
                        continue
                    if holds(c, a, b, scale) and not (scale == 1 and typed(c, a, b)):
                        found[c] = (a, b)
                        break
    mutual = {c for c, (a, b) in found.items() if b in found and found[b] == (a, c)}
    return {c: f"{a}/{b}" for c, (a, b) in found.items() if c not in mutual}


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
    persons: bool = Field(default=False, exclude_if=lambda value: not value)  # one row is a person
    table_facts: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda value: not value)
    table_judgment: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda value: not value)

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
SELECTED_TABLE_MISSING = "selected_table_missing"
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
    """Read a stored snapshot. No `schema_version` = version 1 (hash computed here); a stored hash that does not match is refused.

    The stored hash covers the file as stored (`_SnapModel` allows no unknown field), so a snapshot written before the model
    gained a field with a default is still read; the returned object carries the hash of its present form."""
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
        body = {k: v for k, v in doc.items() if k not in _HASH_FIELDS}
        as_stored = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if stored != hashlib.sha256(as_stored).hexdigest():
            raise SnapshotHashMismatchError(stored, computed)
    if stored != computed:
        snap.content_sha256 = computed
    if not stored:
        snap.hash_source = "computed"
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
    unseen_target: list[tuple[str, str]] = field(default_factory=list)  # tables with a declared key to a table not told to us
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


_TEXT_DAY = "text_day"  # a declared text column counted for the values that are a day
_TEXT_FORMS = ("month", "month_number", "day_month")  # and for those that are a month or an unclear day (`date_form`)


def _norm_ident(name: str) -> str:
    return str(name).strip().strip(_IDENT_STRIP).lower()


def _leaf(name: str) -> str:
    return _norm_ident(str(name).split(".")[-1])


# --------------------------------------------------------------------------------------------------
# SQL Server catalog statements (joins only, plain literals, exact sys.* names)
# --------------------------------------------------------------------------------------------------
def sqlserver_catalog_statements(
    page_rows: int, cursor: int = 0, config_service: ConfigService | None = None, after_column: int | None = None
) -> dict[str, str]:
    """The fixed catalog SELECTs, one per topic, paged by object_id (`cursor` = last object_id already read)."""
    svc = config_service or ConfigService()
    tab, view, proc = (str(svc.engine_setting("discovery_catalog", k)) for k in ("object_type_table", "object_type_view", "object_type_procedure"))
    prop = str(svc.engine_setting("discovery_catalog", "comment_property_name"))
    n, c = int(page_rows), int(cursor)
    # `after_column`: the rest of ONE object (`cursor`) that has more columns than a page holds
    place = f"c.object_id > {c}" if after_column is None else f"c.object_id = {c} AND c.column_id > {int(after_column)}"
    return {
        "objects": (
            f"SELECT TOP {n} o.object_id AS oid, s.name AS sch, o.name AS nm, o.type AS typ, COUNT(c.column_id) AS columns "
            "FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id "
            "LEFT JOIN sys.columns c ON c.object_id = o.object_id "
            f"WHERE o.is_ms_shipped = 0 AND o.type IN ('{tab}', '{view}', '{proc}') AND o.object_id > {c} "
            "GROUP BY o.object_id, s.name, o.name, o.type ORDER BY o.object_id"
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
            f"WHERE o.is_ms_shipped = 0 AND o.type IN ('{tab}', '{view}') AND {place} "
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
        # what can lead to another server or run code when read (`read_sqlserver`: decided before the first data SELECT)
        "external_tables": (
            f"SELECT TOP {n} t.object_id AS oid, t.name AS external_name FROM sys.tables t "
            f"WHERE t.is_external = 1 AND t.object_id > {c} ORDER BY t.object_id"
        ),
        "synonyms": (
            f"SELECT TOP {n} y.object_id AS oid, s.name AS synonym_schema, y.name AS synonym_name, y.base_object_name AS base "
            f"FROM sys.synonyms y JOIN sys.schemas s ON s.schema_id = y.schema_id WHERE y.object_id > {c} ORDER BY y.object_id"
        ),
        "computed_columns": (
            f"SELECT TOP {n} cc.object_id AS oid, cc.name AS computed_name, cc.definition AS def "
            "FROM sys.computed_columns cc JOIN sys.objects o ON o.object_id = cc.object_id "
            f"WHERE o.is_ms_shipped = 0 AND cc.object_id > {c} ORDER BY cc.object_id, cc.column_id"
        ),
    }


_ABOUT = re.compile(r"/\*autorag-about (\{.*?\})\*/", re.DOTALL)  # written by `plain_tables.about_mark`
_SQL_NOISE = re.compile(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", re.DOTALL)  # comments and text literals
_SQL_NAME = r'(?:\[(?:[^\]]|\]\])*\]|"(?:[^"]|"")*"|[^\W\d][\w$#@]*)'
_REMOTE_ROWSET = re.compile(r"\b(?:OPENQUERY|OPENROWSET|OPENDATASOURCE)\b", re.IGNORECASE)
_FOUR_PARTS = re.compile(_SQL_NAME + r"(?:\s*\.\s*(?:" + _SQL_NAME + r")?){3,}")
_QUALIFIED_CALL = re.compile(_SQL_NAME + r"\s*\.\s*" + _SQL_NAME + r"\s*\(")  # a function of the database, or a CLR method


def _reaches_another_server(definition: str) -> bool:
    text = _SQL_NOISE.sub(" ", definition)
    return bool(_REMOTE_ROWSET.search(text) or _FOUR_PARTS.search(text))


class _Scanner:
    def __init__(
        self,
        catalog: ReadOnlySqlConnector,
        factory: Callable[[Sequence[str]], ReadOnlySqlConnector],
        svc: ConfigService,
        config: EngineConfig,
        audit_store: AuditStore | None,
        catalog_page_rows: int | None,
        selected_tables: Sequence[str] | None = None,
        write_output: bool = True,
        judged_at_source: bool = False,
    ) -> None:
        self.judged_at_source = judged_at_source
        self.catalog, self.factory, self.svc, self.cfg, self.audit = catalog, factory, svc, config, audit_store
        # Selection acts before profiling: a table outside it is never assembled, so it is never profiled or sampled.
        self.selected = [str(t).strip() for t in (selected_tables or []) if str(t).strip()]
        self.write_output = write_output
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

    @staticmethod
    def _sel_match(sel: str, schema: str, name: str) -> bool:
        """A "schema.name" entry matches exactly; a bare name matches that table name in any schema."""
        return _norm_ident(sel) in (_norm_ident(f"{schema}.{name}"), _norm_ident(name))

    def is_selected(self, schema: str, name: str) -> bool:
        return not self.selected or any(self._sel_match(s, schema, name) for s in self.selected)

    def spot_missing_selection(self, tables: list[TableInfo]) -> None:
        """A selected table that is not a table with visible columns for this login is a blind spot (refresh: incomplete)."""
        for sel in self.selected:
            if not any(self._sel_match(sel, t.schema_name, t.name) and t.columns for t in tables):
                # Engine reason code; the admin wording is a kit gap (G5-STEP2-MESSAGES.md).
                self.spots.append(BlindSpot(reason_id=SELECTED_TABLE_MISSING, message=SELECTED_TABLE_MISSING, table=sel))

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
                rows_all.extend(rows)
                cursor = last
                if name != "columns":
                    raw.truncated = True
                    continue
                while len(rows) == n:  # one table is wider than a page: its other columns, page by page
                    self.budget.take()
                    rows = conn.execute_query(sqlserver_catalog_statements(
                        n, last, self.svc, after_column=int(rows[-1]["cid"]))[name])
                    rows_all.extend(rows)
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
        # External tables, synonyms and computed columns decide what may be read at all: where one of these lists cannot
        # be read, nothing is read.
        safety: dict[str, list[dict[str, Any]]] = {}
        for topic in ("external_tables", "synonyms", "computed_columns"):
            try:
                safety[topic] = self._paged(conn, topic, raw)
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception as exc:
                failed = type(exc).__name__
                break
        if failed is not None:
            raise ConfigError(self.svc.get_message("MSG-DISC-08", error_type=failed))
        for r in safety["external_tables"]:
            o = by_oid.pop(int(r["oid"]), None)
            if o is not None:  # its rows lie on another system: gone before anything selects from, counts or profiles it
                raw.objects.remove(o)
                self.spot("external_table_not_read", schema=o.schema, table=o.name)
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
        self._leave_out(raw, by_oid, safety)
        return raw

    def _leave_out(self, raw: _RawCatalog, by_oid: dict[int, _Obj], safety: dict[str, list[dict[str, Any]]]) -> None:
        """Computed columns that run a function (or whose text cannot be read) are no columns of the scan. Synonyms and views
        are never selected from; those that lead to another server are named with that reason."""
        for r in safety["computed_columns"]:
            o = by_oid.get(int(r["oid"]))
            if o is None:
                continue
            text = None if r["def"] is None else _SQL_NOISE.sub(" ", str(r["def"]))
            if text is not None and not _QUALIFIED_CALL.search(text):
                continue
            key, name = (o.schema, o.name), str(r["computed_name"])
            raw.columns[key] = [c for c in raw.columns.get(key, []) if c.name != name]
            raw.indexes[key] = [k for k in raw.indexes.get(key, []) if name not in k]
            raw.unique[key] = [k for k in raw.unique.get(key, []) if name not in k]
            if name in raw.primary.get(key, ()):
                del raw.primary[key]
            raw.fks = [f for f in raw.fks
                       if not (((f.schema_name, f.table) == key and name in f.columns)
                               or ((f.ref_schema, f.ref_table) == key and name in f.ref_columns))]
            self.spot("computed_column_definition_unreadable" if text is None else "computed_column_calls_function",
                      schema=o.schema, table=o.name, column=name)
        for r in safety["synonyms"]:
            if r["base"] is None or _FOUR_PARTS.search(str(r["base"])):
                self.spot("remote_object_not_read", schema=str(r["synonym_schema"]), table=str(r["synonym_name"]))
        for o in raw.objects:
            if o.kind == "view" and o.definition and _reaches_another_server(o.definition):
                self.spot("remote_object_not_read", schema=o.schema, table=o.name)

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
                if parent is not None:
                    raw.unseen_target.append((parent.schema, parent.name))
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
                about = _ABOUT.search(obj.sql or "") if obj.kind == "table" else None
                if about:  # the source's descriptions, which the publish kept in the table's definition
                    said = json.loads(about.group(1))
                    o.comment = said.get("table") or None
                    raw.column_comments.update({(schema, obj.name, column): text
                                                for column, text in said.get("columns", {}).items()})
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
        for c in t.columns:
            c.coded = str(c.type_name or "").strip().upper() == CODE_SQL_TYPE
        by_name = {c.name: not c.coded and self.policy.name_match(c.name) for c in t.columns}
        declared = self._declared_key_columns(t, raw)
        readable = list(t.columns)
        text_types = {str(v).casefold() for v in self.svc.engine_setting("answer_model", "dimension_types")}
        for c in readable:
            c.not_comparable = not self._comparable(c.type_name) or self._binary_type(c.type_name)
        aggregate: dict[str, Any] | None = None
        while readable:
            infer = [(i, c) for i, c in enumerate(readable)
                     if self._needs_type_inference(c.type_name) and not self._binary_type(c.type_name)]
            parts = "".join(
                f", COUNT({self._q(c.name)}) AS c{i}"
                + ("" if by_name[c.name] or c.not_comparable else f", COUNT(DISTINCT {self._q(c.name)}) AS d{i}")
                for i, c in enumerate(readable)
            )
            counted: list[tuple[str, str]] = []  # (kind_column, test): how many rows pass it
            if self.dialect == "sqlite":  # any column can hold any value here, so the values themselves are counted too
                counted = [(f"blob_{i}", f"typeof({self._q(c.name)}) = 'blob'") for i, c in enumerate(readable)]
            counted += [(f"{family}_{i}", self._type_predicate(c.name, family))
                        for i, c in infer for family in ("integer", "number", "date", "text")]
            textual = [(i, c) for i, c in enumerate(readable)  # never a column hidden by its name
                       if not by_name[c.name] and not c.not_comparable and str(c.type_name or "").split("(", 1)[0].strip().casefold() in text_types]
            counted += [(f"date_{i}", self._type_predicate(c.name, _TEXT_DAY)) for i, c in textual]
            counted += [(f"{form}_{i}", self._type_predicate(c.name, form)) for i, c in textual for form in _TEXT_FORMS]
            for alias, test in counted:
                parts += f", SUM(CASE WHEN {test} THEN 1 ELSE 0 END) AS type_{alias}"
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
        if total < cap:  # every value was looked at: a text column whose every value is a day is a date column
            self._read_as_dates(textual, aggregate)
        elif t.row_count is None:  # a file database keeps no row counts: counted, so no page says less than there is
            try:
                t.row_count = int(self._run(conn, f"SELECT COUNT(*) AS n FROM {ref}")[0]["n"])
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception:
                self.spot("profile_failed", schema=t.schema_name, table=t.name)
        if total >= cap and (t.row_count is None or t.row_count > cap):
            self.spot("profiling_capped", schema=t.schema_name, table=t.name)
        elif t.row_count is None:
            t.row_count = total
        one_each = self._one_line_each(aggregate, total)
        min_rows = {c.name: self._min_rows(t, total, c.name, declared, one_each) for c in readable}
        for i, c in infer:
            self._apply_value_type(c, aggregate, i)
        value_rows = int(self.cat("value_check_rows"))
        candidates: list[tuple[int, ColumnInfo]] = []
        for i, c in enumerate(readable):
            filled = int(aggregate[f"c{i}"])
            c.fill_rate = (filled / total) if total else 0.0
            if self._binary_type(c.type_name) or int(aggregate.get(f"type_blob_{i}") or 0):
                c.sensitive, c.sensitive_reason, c.checked = True, "binary_value", True
                self.spot("binary_value_not_usable", schema=t.schema_name, table=t.name, column=c.name)
            elif c.coded:  # one-way codes: nothing to judge and nothing to read; only counted
                c.distinct_count, c.checked = self._distinct(aggregate, i), True
            elif 0 < filled < min_rows[c.name]:
                c.sensitive, c.sensitive_reason, c.checked = True, "too_few_values", True
                c.key_few_values = (not by_name[c.name]) and c.name in declared
                if not by_name[c.name]:  # its few values are still read: an address or a phone number among them counts
                    candidates.append((i, c))
            elif by_name[c.name]:
                c.sensitive, c.sensitive_reason, c.checked = True, "name", True
            elif filled:
                candidates.append((i, c))
            else:
                c.distinct_count, c.checked = self._distinct(aggregate, i), True
        if candidates:
            self._value_checks(conn, t, raw, ref, candidates, aggregate, value_rows, values)

    def _read_as_dates(self, textual: Sequence[tuple[int, ColumnInfo]], aggregate: Mapping[str, Any]) -> None:
        for i, column in textual:
            filled = int(aggregate.get(f"c{i}") or 0)
            if filled >= int(self.cat("type_inference_min_values")) and filled == int(aggregate.get(f"type_date_{i}") or 0):
                column.declared_type_name, column.type_name, column.type_inferred = column.type_name, "date", True
                continue
            if filled >= int(self.cat("type_inference_min_values")):
                column.date_form = next((form for form in _TEXT_FORMS
                                         if filled == int(aggregate.get(f"type_{form}_{i}") or 0)), "")

    def _needs_type_inference(self, declared: str) -> bool:
        normalized = str(declared or "").split("(", 1)[0].strip().casefold()
        return normalized in {str(t).strip().casefold() for t in self.cat("type_inference_uninformative")}

    def _type_predicate(self, column: str, family: str) -> str:
        name = self._q(column)
        if family == _TEXT_DAY and self.dialect != "sqlite":  # no "IS NULL": that marks the one value-check query of a table
            converted = f"TRY_CONVERT(nvarchar(max), {name})"
            return (f"TRY_CONVERT(date, {name}, 23) >= '0001-01-01' AND {converted} LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]%' "
                    f"AND (LEN({converted}) = 10 OR SUBSTRING({converted}, 11, 1) IN (' ', 'T'))")
        if family in _TEXT_FORMS:
            return self._form_predicate(name, family)
        family = "date" if family == _TEXT_DAY else family
        if self.dialect == "sqlite":
            if family == "integer":
                return f"typeof({name}) = 'integer'"
            if family == "number":
                return f"typeof({name}) IN ('integer', 'real')"
            if family == "date":
                return (f"typeof({name}) = 'text' AND ({name} LIKE '____-__-__' OR {name} LIKE '____-__-__ %' "
                        f"OR {name} LIKE '____-__-__T%') AND date({name}) IS NOT NULL")
            return f"typeof({name}) = 'text'"
        canonical_number = (f"TRY_CONVERT(nvarchar(max), {name}) NOT LIKE '0[0-9]%' "
                            f"AND TRY_CONVERT(nvarchar(max), {name}) NOT LIKE '-0[0-9]%' "
                            f"AND TRY_CONVERT(nvarchar(max), {name}) NOT LIKE '+0[0-9]%' ")
        if family == "integer":
            return f"TRY_CONVERT(bigint, {name}) IS NOT NULL AND {canonical_number}"
        if family == "number":
            return f"TRY_CONVERT(float, {name}) IS NOT NULL AND {canonical_number}"
        if family == "date":
            converted = f"TRY_CONVERT(nvarchar(max), {name})"
            return (f"TRY_CONVERT(date, {name}, 23) IS NOT NULL AND {converted} LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]%' "
                    f"AND (LEN({converted}) = 10 OR SUBSTRING({converted}, 11, 1) IN (' ', 'T'))")
        return f"TRY_CONVERT(nvarchar(max), {name}) IS NOT NULL"

    def _form_predicate(self, name: str, form: str) -> str:
        if self.dialect == "sqlite":
            if form == "month":  # REPLACE builds the first day: the query guard allows no "||"
                return f"typeof({name}) = 'text' AND {name} LIKE '____-__' AND date(replace('gm-01', 'gm', {name})) IS NOT NULL"
            if form == "month_number":
                day = f"replace(replace('yyyy-mm-01', 'yyyy', substr({name}, 1, 4)), 'mm', substr({name}, 5, 2))"
                return f"typeof({name}) = 'text' AND {name} LIKE '______' AND date({day}) IS NOT NULL"
            shapes = " OR ".join(f"{name} LIKE '__{mark}__{mark}____'" for mark in ("/", ".", "-"))
            return f"typeof({name}) = 'text' AND ({shapes}) AND date(replace('gm-01-01', 'gm', substr({name}, 7, 4))) IS NOT NULL"
        text, two = f"TRY_CONVERT(nvarchar(max), {name})", "[0-9][0-9]"
        if form == "month":
            return f"{text} LIKE '{two}{two}-[0-1][0-9]' AND TRY_CONVERT(date, {text} + '-01', 23) >= '0001-01-01'"
        if form == "month_number":
            return (f"{text} LIKE '{two}{two}[0-1][0-9]' "
                    f"AND TRY_CONVERT(date, LEFT({text}, 4) + '-' + RIGHT({text}, 2) + '-01', 23) >= '0001-01-01'")
        return " OR ".join(f"{text} LIKE '{two}{mark}{two}{mark}{two}{two}'" for mark in ("/", ".", "-"))

    def _apply_value_type(self, column: ColumnInfo, aggregate: Mapping[str, Any], index: int) -> None:
        non_null = int(aggregate.get(f"c{index}") or 0)
        if non_null < int(self.cat("type_inference_min_values")):
            return
        shares = {family: int(aggregate.get(f"type_{family}_{index}") or 0) / non_null
                  for family in ("integer", "number", "date", "text")}
        column.type_inference_shares = shares
        threshold = float(self.cat("type_inference_min_share"))
        inferred = next((family for family in ("integer", "number", "date", "text") if shares[family] >= threshold), None)
        candidate_count = int(aggregate.get(f"type_{inferred}_{index}") or 0) if inferred else 0
        mixed = inferred is None or candidate_count != non_null
        effective = "text" if mixed else {"integer": "integer", "number": "numeric", "date": "date", "text": "text"}[inferred]
        if column.type_name:
            column.declared_type_name = column.type_name
        column.type_name = effective
        column.type_inferred = True
        column.type_inference_mixed = mixed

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
            rows = []  # one column that cannot be read must not hide the others: each is read on its own below
        declared = self._declared_key_columns(t, raw)
        for pos, (i, c) in enumerate(candidates):
            sample = [r[c.name] for r in rows if r.get(c.name) is not None]
            filled = int(aggregate[f"c{i}"])
            if any(_not_text(value) for value in sample):
                self._unusable(t, c)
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
                    if self._not_decodable(exc):
                        self._unusable(t, c)
                    else:
                        c.sensitive, c.sensitive_reason = True, "value_check_failed"
                        self.spot("value_check_failed", schema=t.schema_name, table=t.name, column=c.name, error_type=type(exc).__name__)
                    continue
                if any(_not_text(value) for value in sample):
                    self._unusable(t, c)
                    continue
                lines = int(aggregate["n"])
                if len(sample) < self._min_rows(t, lines, c.name, declared, self._one_line_each(aggregate, lines)):
                    c.sensitive, c.sensitive_reason, c.checked = True, "too_few_values", True
                    c.key_few_values = c.name in self._declared_key_columns(t, raw)  # candidates are never name-matched
                    values[(t.schema_name, t.name, c.name)] = sample  # memory only: remask_known_values masks it in text (S2-m2)
                    verdict = self.policy.classify_column(c.name, [str(value) for value in sample])
                    if verdict.sensitive:
                        c.sensitive_reason = str(verdict.reason)
                    continue
            sample, lost = self._readable(sample)
            if lost and not sample:  # nothing of it is text: a picture or a file
                self._unusable(t, c)
                continue
            c.bad_values = lost
            values[(t.schema_name, t.name, c.name)] = sample
            verdict = self.policy.classify_column(c.name, _as_written(c.type_name, sample))
            c.checked = True
            if verdict.sensitive:
                c.sensitive, c.sensitive_reason = True, str(verdict.reason)
            else:
                c.distinct_count = self._distinct(aggregate, i)

    @staticmethod
    def _readable(sample: list[Any]) -> tuple[list[Any], int]:
        readable = [v for v in sample if not isinstance(v, Unreadable)]
        return readable, len(sample) - len(readable)

    def _unusable(self, t: TableInfo, c: ColumnInfo) -> None:
        """This one column holds a picture, a file or unreadable text: hidden from every later step, the others stay."""
        c.sensitive, c.sensitive_reason, c.checked, c.distinct_count = True, "binary_value", True, None
        c.min_value = c.max_value = None
        self.spot("binary_value_not_usable", schema=t.schema_name, table=t.name, column=c.name)

    def _not_decodable(self, exc: Exception) -> bool:
        return self.dialect == "sqlite" and "decode" in str(exc).lower()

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
                if c.sensitive or c.unreadable or c.coded:
                    continue
                vals = values.get(key, [])
                if self.judged_at_source:  # a finished layer: this rule judged its columns at the real source already
                    continue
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
        exempt_cols -= self._strictest_by_name(tables, key_cols)
        for t in tables:
            for c in t.columns:
                if c.sensitive:
                    c.distinct_count = None
        return exempt_cols

    def _strictest_by_name(
        self, tables: list[TableInfo], key_cols: set[tuple[str, str, str]]
    ) -> set[tuple[str, str, str]]:
        """A column name that is private in one table is private in every table: the copies of one value (a month, a
        running total, a wide table) look like a link to each other and would else be left open. A column nobody could
        judge (too few rows, for example) closes nothing elsewhere. A declared key may look like an identifier (that
        is what a key is), so "opaque_id" elsewhere does not close it; every other private reason does."""
        private: dict[str, dict[str, str]] = {}
        for t in tables:
            for c in t.columns:
                where = f"{t.schema_name}.{t.name}.{c.name}"
                if not c.coded and self.policy.name_match(c.name):  # private by its name, however few rows the table has
                    private.setdefault(column_key(c.name), {})["name"] = where
                if c.sensitive and c.sensitive_reason not in UNJUDGED_REASONS | {"binary_value"}:
                    private.setdefault(column_key(c.name), {}).setdefault(str(c.sensitive_reason), where)
        closed: set[tuple[str, str, str]] = set()
        for t in tables:
            for c in t.columns:
                key = (t.schema_name, t.name, c.name)
                found = private.get(column_key(c.name), {})
                if key in key_cols:
                    found = {reason: where for reason, where in found.items() if reason != "opaque_id"}
                if not found or c.coded or c.unreadable or (c.sensitive and c.sensitive_reason not in UNJUDGED_REASONS):
                    continue
                reason, c.sensitive_from = next(iter(found.items()))
                if not c.sensitive:  # an unjudged column keeps its own reason: it is still reported as not judged
                    c.sensitive, c.sensitive_reason, c.checked = True, reason, True
                closed.add(key)
        return closed

    def remask_known_values(self, tables: list[TableInfo], values: dict[tuple[str, str, str], list[Any]]) -> None:
        """Mask sampled values of hidden columns inside comments and view/procedure text before storage (B1a, A7)."""
        floor = int(self.cat("mask_known_value_min_length"))
        known = {
            str(v).strip()
            for t in tables
            for c in t.columns
            if c.sensitive
            for v in values.get((t.schema_name, t.name, c.name), [])
            if len(str(v).strip()) >= floor
        }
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
            if not c.sensitive and not c.coded and not c.unreadable and not c.not_comparable and self._family(c.type_name) in ("number", "date")
        ]
        if not eligible:
            return
        def read(wanted: list[tuple[int, ColumnInfo]]) -> dict[str, Any]:
            parts = ", ".join(f"MIN({self._q(c.name)}) AS lo{i}, MAX({self._q(c.name)}) AS hi{i}" for i, c in wanted)
            return self._run(conn, f"SELECT {parts} FROM {ref}")[0]

        try:
            row = read(eligible)
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception:
            row = {}
            for i, c in list(eligible):
                try:
                    row.update(read([(i, c)]))
                except (_BudgetExhausted, EgressBlockedError):
                    raise
                except Exception as exc:
                    eligible.remove((i, c))
                    if self._not_decodable(exc):
                        self._unusable(t, c)
                    else:
                        self.spot("profile_failed", schema=t.schema_name, table=t.name, column=c.name)
        for i, c in eligible:
            if _not_text(row.get(f"lo{i}")) or _not_text(row.get(f"hi{i}")):
                self._unusable(t, c)
                continue
            # S8-M1: the privacy check only saw a sample, so the lowest/highest value of the whole table is checked again here,
            # once at the source. The snapshot (JSON) and the HTML report both read this masked value.
            c.share_of_one = _between_zero_and_one(row.get(f"lo{i}"), row.get(f"hi{i}"))
            c.min_value, c.max_value = self._mask_sample(row.get(f"lo{i}")), self._mask_sample(row.get(f"hi{i}"))

    def quotients(self, conn: ReadOnlySqlConnector, t: TableInfo) -> None:
        """Which numbers of a table are worked out from two others of the same row (`quotient_columns`); names only are kept."""
        keys = {c for k in (t.primary_key, *t.unique_keys) for c in k}
        numbers = [c for c in t.columns if not c.sensitive and not c.coded and not c.unreadable and not c.not_comparable
                   and c.name not in keys and self._family(c.type_name) == "number"]
        numbers = numbers[: int(self.svc.engine_setting("generated_measures", "quotient_max_columns"))]
        if len(numbers) < 3:
            return
        cols = ", ".join(self._q(c.name) for c in numbers)
        top = int(self.svc.engine_setting("generated_measures", "quotient_rows"))
        try:
            rows = self._run(conn, self._top(top, f"FROM {self._ref(t.schema_name, t.name)}", cols))
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception:
            self.spot("profile_failed", schema=t.schema_name, table=t.name, column=numbers[0].name)
            return
        found = quotient_columns([c.name for c in numbers], rows,
                                 int(self.svc.engine_setting("generated_measures", "quotient_min_rows")))
        for c in numbers:
            c.quotient_of = found.get(c.name, "")

    def _mask_sample(self, value: Any) -> Any:
        value = _finite(value)
        if not self.mask_on or value is None:
            return value
        if isinstance(value, str):
            return self.policy.mask_text(value)
        return self.policy.mask_value(value, whole=True) if self.policy.value_class(value) else value

    def samples(self, conn: ReadOnlySqlConnector, t: TableInfo, raw: _RawCatalog, exempt: set[tuple[str, str, str]]) -> None:
        shown = [c for c in t.columns if not c.sensitive and not c.coded and not c.unreadable]
        if not shown:
            return
        if not t.primary_key:
            self.spot("unstable_sample_order", schema=t.schema_name, table=t.name)
            return
        ref = self._ref(t.schema_name, t.name)
        order = ", ".join(self._q(c) for c in t.primary_key)
        top = int(self.cfg.get("auto_build.sample_rows_shown"))

        def read(wanted: list[ColumnInfo]) -> list[dict[str, Any]]:
            cols = ", ".join(self._q(c.name) for c in wanted)
            return self._run(conn, self._top(top, f"FROM {ref} ORDER BY {order}", cols))

        try:
            rows = read(shown)
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception as exc:
            failed = type(exc).__name__
            good: list[ColumnInfo] = []
            for c in shown:
                try:
                    read([c])
                    good.append(c)
                except (_BudgetExhausted, EgressBlockedError):
                    raise
                except Exception as one:
                    if self._not_decodable(one):
                        self._unusable(t, c)
            rows = []
            if good and len(good) < len(shown):
                shown = good
                try:
                    rows = read(shown)
                    failed = ""
                except (_BudgetExhausted, EgressBlockedError):
                    raise
                except Exception as again:
                    failed = type(again).__name__
            if failed:
                self.spot("sample_failed", schema=t.schema_name, table=t.name, error_type=failed)
                return
        for c in [c for c in shown if any(_not_text(r.get(c.name)) for r in rows)]:
            self._unusable(t, c)
            shown = [other for other in shown if other is not c]
        for r in rows:
            t.samples.append({
                c.name: (
                    self.policy.mask_value(_finite(r.get(c.name)), whole=True)
                    if self.mask_on and (t.schema_name, t.name, c.name) in exempt
                    else self._mask_sample(r.get(c.name))
                )
                for c in shown
            })
        self._address_values(shown, rows)

    def _address_values(self, shown: list[ColumnInfo], rows: list[dict[str, Any]]) -> None:
        """Value pattern of a street address on the sample rows (only the yes/no is kept, never a value)."""
        pattern = re.compile(str(self.svc.engine_setting("generated_measures", "address_value_pattern")), re.IGNORECASE)
        share = float(self.svc.engine_setting("generated_measures", "address_value_share"))
        for c in shown:
            values = [v for v in (r.get(c.name) for r in rows) if isinstance(v, str) and v.strip()]
            if values and sum(bool(pattern.search(v)) for v in values) >= share * len(values):
                c.address_values = True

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
        self.spot_missing_selection(tables)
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
        once: set[tuple[str, str | None, str | None, str | None]] = set()
        self.spots = [
            spot for spot in self.spots
            if spot.reason_id != "binary_value_not_usable"
            or not ((key := (spot.reason_id, spot.schema_name, spot.table, spot.column)) in once or once.add(key))
        ]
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
            if not self.is_selected(o.schema, o.name):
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
        from autorag.engine import person_evidence  # late: it imports generated_measures, which imports this module

        person_evidence.judge(tables, values, [((fk.schema_name, fk.table, fk.columns[0]), (fk.ref_schema, fk.ref_table, fk.ref_columns[0]))
                                               for fk in raw.fks if len(fk.columns) == 1], self.svc,
                              lambda t, wanted, top: self._run(conn, self._top(
                                  top, f"FROM {self._ref(t.schema_name, t.name)}", ", ".join(self._q(c) for c in wanted))),
                              # count35: every declared key, also to a table that was not read
                              declared=[((fk.schema_name, fk.table), (fk.ref_schema, fk.ref_table)) for fk in raw.fks]
                              + [(place, ("", "")) for place in raw.unseen_target],
                              told={place: [c.name for c in cols] for place, cols in raw.columns.items()})
        self._mark_few_only(tables, person_evidence.PERSON_TABLE)
        self.drop_personal_values(tables)
        self._report_bad_values(tables)
        try:  # last, after the personal columns are dropped: the checks above keep their reads
            for t in live:
                self.quotients(conn, t)
        except _BudgetExhausted:
            self.spot("limit_reached")
        return exempt

    def _mark_few_only(self, tables: list[TableInfo], table_of_persons: str) -> None:
        """The columns that are hidden for one reason alone: too few values to judge. "A column of a table of persons" is no
        sign of its own here; the words of a personal column (names, pay, street) count as everywhere."""
        from autorag.engine import generated_measures as gm  # late: it imports this module

        settings = gm.Settings.read(self.svc)
        for t in tables:
            for c in t.columns:
                if not c.sensitive or c.sensitive_reason != "too_few_values" or c.sensitive_from or c.unreadable or c.coded:
                    continue
                signed = c.address_values or (c.person and c.person != table_of_persons)
                c.few_only = not signed and not gm.is_personal(c.name, settings, t.name, False, c.cleared)

    @staticmethod
    def _one_line_each(aggregate: dict[str, Any], total: int) -> bool:
        """A column holds a different value in every row: a list with one line for each thing, its key declared or not."""
        return total > 1 and any(k[0] == "d" and k[1:].isdigit() and v is not None and int(v) == total
                                 for k, v in aggregate.items())

    def _min_rows(self, t: TableInfo, total: int, column: str, declared: Collection[str], one_each: bool = False) -> int:
        """How many filled values a column needs to be checked. A whole lookup table of places or branches (with a primary
        key or one line for each thing, not about persons) smaller than that: its few values are the groups; the name and value patterns still apply.
        The same holds for a key that points at such a table (its words name it). Every other short column stays hidden."""
        if self.judged_at_source:  # a finished layer: a list with few lines was judged at the real source already
            return 0
        needed = int(self.cfg.get("auto_build.min_value_check_rows"))
        if not (0 < total < needed and (t.primary_key or one_each)):
            return needed
        from autorag.engine import generated_measures as gm  # late: generated_measures imports this module

        settings = gm.Settings.read(self.svc)
        words = gm.words_of(column)
        if (column in declared and bool(words) and words[-1].casefold() in settings.key_words
                and gm.names_one_of(column, settings.lookup_words, settings)):
            return 1
        about_a_lookup = any(gm.names_one_of(name, settings.lookup_words, settings) for name in (t.name, *(c.name for c in t.columns)))
        return 1 if about_a_lookup and not gm.about_persons(t.name, settings) else needed

    def _report_bad_values(self, tables: list[TableInfo]) -> None:
        """One line per column with values that could not be read; of a protected column only the count, never its name."""
        from autorag.engine import generated_measures as gm  # late: generated_measures imports this module

        settings = gm.Settings.read(self.svc)
        for t in tables:
            for c in t.columns:
                if c.bad_values:
                    hidden = c.sensitive or gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)
                    self.spot("values_unreadable", schema=t.schema_name, table=t.name, column=None if hidden else c.name,
                              count=c.bad_values, n=c.bad_values)

    def drop_personal_values(self, tables: list[TableInfo]) -> None:
        """No value of a column that may say something about a person stays in a snapshot: no sample, no smallest, no largest
        (`generated_measures.is_personal`, the one rule)."""
        from autorag.engine import generated_measures as gm  # late: generated_measures imports this module

        settings = gm.Settings.read(self.svc)
        for t in tables:
            for c in t.columns:
                if gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared):
                    c.min_value = c.max_value = None
                    for row in t.samples:
                        row.pop(c.name, None)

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
        if not out or not self.write_output:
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
    selected_tables: Sequence[str] | None = None,
    write_output: bool = True,
    judged_at_source: bool = False,
) -> Snapshot:
    """Run the two-phase structure scan and return a snapshot that holds no sensitive value.

    `selected_tables` (None/empty = all) limits the tables BEFORE profiling; `write_output=False` writes no file
    (the refresh path stores the snapshot only inside a published generation).
    `judged_at_source`: the file read is a finished layer; a code column left open at the real source stays open."""
    svc = config_service or ConfigService()
    cfg = config or svc.load()
    return _Scanner(
        catalog_connector, data_connector_factory, svc, cfg, audit_store, catalog_page_rows, selected_tables, write_output,
        judged_at_source,
    ).run()


def without_values(snap: Snapshot) -> Snapshot:
    """The snapshot as a generation stores it (PM ruling 2): structure, types, keys and counts; no samples, no min/max."""
    doc = snap.model_dump(mode="json")
    for table in doc["tables"]:
        table["samples"] = []
        for col in table["columns"]:
            col["min_value"] = col["max_value"] = None
    out = Snapshot.model_validate(doc)
    out.content_sha256, out.hash_source = snapshot_content_sha256(out), "computed"
    return out
