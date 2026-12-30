"""Immutable source-package contract and canonical hashing."""

from __future__ import annotations

import base64
import datetime as dt
import json
import math
import re
import struct
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from autorag.engine.knowledge_model import canonical_json, sha256_hex

ID = str
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Text = str
Name = Annotated[str, Field(min_length=1)]


class PackageError(ValueError):
    """Stable, data-free package refusal."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    @model_validator(mode="after")
    def _unicode_scalars(self):
        # nested models check themselves; dumping the whole subtree at every level was slow on wide tables
        for value in self.__dict__.values():
            _check_unicode(value)
        return self


def _check_unicode(value):
    if isinstance(value, str):
        try:
            value.encode("utf-8")  # fails exactly on lone surrogates
        except UnicodeEncodeError as exc:
            raise ValueError("invalid_text") from exc
    elif isinstance(value, (tuple, list)):
        for item in value:
            _check_unicode(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_unicode(key); _check_unicode(item)


def _utc(value: dt.datetime | None, nullable: bool = False):
    if value is None and nullable:
        return
    if value is None or value.tzinfo is None or value.utcoffset() != dt.timedelta(0):
        raise ValueError("time_not_utc")


class Version(Model):
    major: Annotated[int, Field(ge=1)]
    minor: Annotated[int, Field(ge=0)]


class Dependency(Model):
    kind: Literal["source", "schema", "content", "policy", "decision", "extractor", "group"]
    id: ID
    revision: Hash


class Locator(Model):
    uri: Name
    page: Annotated[int, Field(ge=1)] | None
    sheet: Name | None
    region: Text | None
    row: Annotated[int, Field(ge=1)] | None
    column: Annotated[int, Field(ge=1)] | None
    start: Annotated[int, Field(ge=0)] | None
    end: Annotated[int, Field(ge=0)] | None
    selector: Text | None

    @model_validator(mode="after")
    def _span(self):
        if (self.start is None) != (self.end is None) or (self.start is not None and self.end < self.start):
            raise ValueError("invalid_span")
        return self


class Resource(Model):
    id: ID
    parent_id: ID | None
    source_id: ID
    kind: Literal["source", "server", "database", "schema", "table", "column", "document", "sheet", "region"]
    name: Name
    native_key: Text | None
    incarnation: ID
    locator: Locator


class Rights(Model):
    policy_id: ID
    revision: Hash
    resource_ids: tuple[ID, ...]
    row_scope_id: ID
    allowed_roles: tuple[Name, ...]
    deny_roles: tuple[Name, ...]
    admin_only: bool

    @model_validator(mode="after")
    def _unique_scope(self):
        if len(set(self.resource_ids)) != len(self.resource_ids) or len(set(self.allowed_roles)) != len(self.allowed_roles) or len(set(self.deny_roles)) != len(self.deny_roles):
            raise ValueError("duplicate_rights_entry")
        return self


class DataTime(Model):
    read_started: dt.datetime
    read_finished: dt.datetime
    source_modified: dt.datetime | None
    snapshot_at: dt.datetime | None
    basis: Literal["transaction_snapshot", "immutable_bytes", "tracked_version", "unestablished"]
    consistency_token: Text | None
    source_timezone: Name | None

    @model_validator(mode="after")
    def _times(self):
        for value in (self.read_started, self.read_finished, self.source_modified, self.snapshot_at):
            _utc(value, value is None)
        if self.read_started > self.read_finished:
            raise ValueError("invalid_time_order")
        return self


class Evidence(Model):
    content_id: ID
    content_hash: Hash
    locator: Locator
    quote: Text | None


class Decision(Model):
    id: ID
    state: Literal["unknown", "proposed", "approved", "rejected", "suspended"]
    actor_id: ID | None
    decided_at: dt.datetime | None
    answer_verbatim: Text | None
    proposal_hash: Hash
    evidence: tuple[Evidence, ...]
    dependencies: tuple[Dependency, ...]

    @model_validator(mode="after")
    def _decision(self):
        _utc(self.decided_at, self.decided_at is None)
        if self.state == "approved" and (self.actor_id is None or self.decided_at is None or not self.dependencies):
            raise ValueError("approval_evidence_required")
        if self.state == "unknown" and (self.actor_id is not None or self.decided_at is not None):
            raise ValueError("unknown_has_decision")
        return self


class CoverageUnit(Model):
    resource_id: ID
    locator: Locator
    selected: bool
    state: Literal["complete", "excluded", "unreadable", "unsupported", "missing", "removed", "pending"]
    reason: Text | None
    exclusion_decision_id: ID | None


class Coverage(Model):
    inventory_complete: bool
    inventory_hash: Hash
    units: tuple[CoverageUnit, ...]
    copy_complete: bool
    schema_complete: bool
    profiles_complete: bool
    reasons: tuple[Text, ...]


class ArtifactRef(Model):
    content_id: ID
    path: Name
    sha256: Hash
    bytes: Annotated[int, Field(ge=0)]
    media_type: Literal["application/vnd.autorag.copy+sqlite3", "text/plain;charset=utf-8"]


class Part(Model):
    assembly_id: ID
    index: Annotated[int, Field(ge=0)]
    count: Annotated[int, Field(ge=1)]
    inventory_hash: Hash
    column_ids: tuple[ID, ...]
    span_ids: tuple[ID, ...]

    @model_validator(mode="after")
    def _index(self):
        if self.index >= self.count:
            raise ValueError("invalid_part_index")
        return self


class TypeSpec(Model):
    kind: Literal["bool", "int", "decimal", "float64", "text", "date", "time", "datetime", "binary"]
    native_name: Name
    precision: Annotated[int, Field(ge=1)] | None
    scale: Annotated[int, Field(ge=0)] | None
    max_length: Annotated[int, Field(ge=0)] | None
    timezone: Name | None
    collation: Name | None

    @model_validator(mode="after")
    def _precision(self):
        if self.scale is not None and self.precision is None: raise ValueError("scale_requires_precision")
        if self.scale is not None and self.precision is not None and self.scale > self.precision: raise ValueError("scale_exceeds_precision")
        return self


class Scalar(Model):
    type: TypeSpec
    lexical: Text

    @model_validator(mode="after")
    def _lexical(self):
        kind, value = self.type.kind, self.lexical
        if kind == "bool" and value not in ("true", "false"):
            raise ValueError("invalid_scalar")
        if kind == "int" and not re.fullmatch(r"(?:0|-?[1-9][0-9]*)", value):
            raise ValueError("invalid_scalar")
        if kind == "decimal":
            if not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?", value) or (Decimal(value) == 0 and value != "0"):
                raise ValueError("invalid_scalar")
            try:
                number = Decimal(value)
                if not number.is_finite(): raise ValueError("invalid_scalar")
            except InvalidOperation as exc: raise ValueError("invalid_scalar") from exc
        if kind == "float64":
            if not re.fullmatch(r"[0-9a-f]{16}", value): raise ValueError("invalid_scalar")
            number = struct.unpack(">d", bytes.fromhex(value))[0]
            if not math.isfinite(number): raise ValueError("invalid_scalar")
        if kind == "binary":
            try:
                if base64.b64encode(base64.b64decode(value, validate=True)).decode("ascii") != value: raise ValueError("invalid_scalar")
            except Exception as exc: raise ValueError("invalid_scalar") from exc
        if kind in ("date", "time", "datetime"):
            try:
                parsed = dt.date.fromisoformat(value) if kind == "date" else (dt.time.fromisoformat(value) if kind == "time" else dt.datetime.fromisoformat(value))
                if kind == "datetime" and parsed.tzinfo is None and self.type.timezone is None: raise ValueError("invalid_scalar")
            except ValueError as exc: raise ValueError("invalid_scalar") from exc
        return self


class Column(Model):
    resource: Resource
    ordinal: Annotated[int, Field(ge=1)]
    type: TypeSpec
    nullable: bool
    privacy: Literal["public", "private", "unclassified"]
    metadata_visible: bool
    comment: Text | None


class Profile(Model):
    column_id: ID
    scope_hash: Hash
    method: Literal["full", "sample", "none"]
    examined_rows: Annotated[int, Field(ge=0)]
    population_rows: Annotated[int, Field(ge=0)] | None
    truncated: bool
    null_count: Annotated[int, Field(ge=0)] | None
    distinct_count: Annotated[int, Field(ge=0)] | None
    minimum: Scalar | None
    maximum: Scalar | None
    examples: tuple[Scalar, ...]
    limitations: tuple[Text, ...]


class Key(Model):
    id: ID
    columns: tuple[ID, ...]
    kind: Literal["primary", "unique", "candidate"]
    origin: Literal["declared", "observed", "admin"]
    validated: bool
    evidence: tuple[Evidence, ...]

    @model_validator(mode="after")
    def _nonempty(self):
        if not self.columns: raise ValueError("empty_key")
        return self


class Link(Model):
    id: ID
    left_columns: tuple[ID, ...]
    right_columns: tuple[ID, ...]
    kind: Literal["foreign_key", "candidate_join", "explains"]
    matched_rows: Annotated[int, Field(ge=0)] | None
    examined_rows: Annotated[int, Field(ge=0)] | None
    decision: Decision

    @model_validator(mode="after")
    def _pairs(self):
        if self.kind != "explains" and (not self.left_columns or len(self.left_columns) != len(self.right_columns)):
            raise ValueError("invalid_link_pairs")
        if self.kind == "explains" and not (self.left_columns or self.right_columns): raise ValueError("empty_link")
        return self


class Grain(Model):
    state: Literal["unknown", "proposed", "approved"]
    description: Text | None
    row_kind: Literal["unknown", "event", "snapshot", "cumulative"]
    identity_columns: tuple[ID, ...]
    period_column_id: ID | None
    decision: Decision

    @model_validator(mode="after")
    def _grain(self):
        if self.state == "unknown" and (self.description is not None or self.identity_columns): raise ValueError("unknown_grain_details")
        if self.state in ("proposed", "approved") and self.decision.state != self.state: raise ValueError("grain_decision_mismatch")
        if self.state == "approved" and not self.decision.evidence: raise ValueError("grain_evidence_required")
        return self


class Presence(Model):
    table_id: ID
    canonical_column_id: ID
    source_column_id: ID | None
    state: Literal["present", "absent", "unreadable", "excluded", "pending"]
    decision_id: ID | None


class TablePayload(Model):
    table: Resource
    columns: tuple[Column, ...]
    profiles: tuple[Profile, ...]
    keys: tuple[Key, ...]
    links: tuple[Link, ...]
    grain: Grain
    presence: tuple[Presence, ...]
    source_rows: Annotated[int, Field(ge=0)] | None
    copy_table_id: ID
    schema_hash: Hash
    schema_name: Text | None = None


class Span(Model):
    id: ID
    locator: Locator
    heading_path: tuple[Text, ...]
    order: Annotated[int, Field(ge=0)]
    artifact_content_id: ID
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=0)]
    text: Text
    method: Literal["native", "ocr"]
    limitations: tuple[Text, ...]
    rights: Rights

    @model_validator(mode="after")
    def _span(self):
        if self.end < self.start or len(self.text) != self.end - self.start: raise ValueError("invalid_span")
        return self


class TextPayload(Model):
    document: Resource
    title: Text
    spans: tuple[Span, ...]
    linked_table_ids: tuple[ID, ...]
    extraction_limitations: tuple[Text, ...]


class Envelope(Model):
    format: Version
    package_id: ID
    revision: Annotated[int, Field(ge=1)]
    payload_kind: Literal["TABLE", "TEXT"]
    source_id: ID
    resource_id: ID
    original_locator: Locator
    data_time: DataTime
    rights: Rights
    content_fingerprint: Hash
    extraction_name: Name
    extraction_version: Name
    dependencies: tuple[Dependency, ...]
    coverage: Coverage
    part: Part
    retained: tuple[ArtifactRef, ...]
    related_resource_ids: tuple[ID, ...]
    package_hash: Hash
    payload: TablePayload | TextPayload

    @model_validator(mode="after")
    def _envelope(self):
        if self.format != Version(major=1, minor=0): raise ValueError("unsupported_version")
        if (self.payload_kind == "TABLE") != isinstance(self.payload, TablePayload): raise ValueError("payload_kind_mismatch")
        if self.payload_kind == "TABLE":
            table = self.payload
            if table.table.id != self.resource_id or table.table.source_id != self.source_id: raise ValueError("payload_resource_mismatch")
            ids = {column.resource.id for column in table.columns}
            if len(ids) != len(table.columns): raise ValueError("duplicate_column")
            if len(self.part.column_ids) != len(set(self.part.column_ids)) or set(self.part.column_ids) != ids: raise ValueError("part_column_mismatch")
            if self.part.span_ids: raise ValueError("unexpected_span_inventory")
            if len({column.ordinal for column in table.columns}) != len(table.columns): raise ValueError("duplicate_column_ordinal")
            columns_by_id = {column.resource.id: column for column in table.columns}
            profiles = {profile.column_id: profile for profile in table.profiles}
            if len(profiles) != len(table.profiles): raise ValueError("duplicate_profile")
            if len({key.id for key in table.keys}) != len(table.keys) or len({link.id for link in table.links}) != len(table.links): raise ValueError("duplicate_relationship")
            if set(profiles) - ids: raise ValueError("unresolved_profile")
            for column_id, profile in profiles.items():
                col = columns_by_id[column_id]
                if profile.method == "none" and (profile.examined_rows != 0 or profile.population_rows is not None or profile.null_count is not None or profile.distinct_count is not None or profile.minimum is not None or profile.maximum is not None or profile.examples):
                    raise ValueError("empty_profile_has_values")
                if col.privacy != "public" and (profile.method != "none" or profile.examined_rows != 0 or profile.population_rows is not None or profile.truncated or profile.examples or any(v is not None for v in (profile.null_count, profile.distinct_count, profile.minimum, profile.maximum))):
                    raise ValueError("private_profile_value")
            if self.part.count == 1:
                for key in table.keys:
                    if not set(key.columns) <= ids: raise ValueError("unresolved_key")
                for link in table.links:
                    if not (set(link.left_columns) | set(link.right_columns)) <= (ids | set(self.related_resource_ids)): raise ValueError("unresolved_link")
                if self.part.inventory_hash != assembly_inventory_hash("TABLE", table): raise ValueError("inventory_hash_mismatch")
        if self.payload_kind == "TEXT":
            if self.payload.document.id != self.resource_id or self.payload.document.source_id != self.source_id: raise ValueError("payload_resource_mismatch")
            spans = self.payload.spans
            if len({span.id for span in spans}) != len(spans): raise ValueError("duplicate_span")
            span_ids = {span.id for span in spans}
            if len(self.part.span_ids) != len(set(self.part.span_ids)) or set(self.part.span_ids) != span_ids: raise ValueError("part_span_mismatch")
            if self.part.column_ids: raise ValueError("unexpected_column_inventory")
            retained_ids = {item.content_id for item in self.retained}
            if any(span.artifact_content_id not in retained_ids for span in spans): raise ValueError("unresolved_span_artifact")
            for previous, current in zip(spans, spans[1:]):
                if current.order < previous.order: raise ValueError("span_order")
            if self.part.count == 1 and self.part.inventory_hash != assembly_inventory_hash("TEXT", self.payload): raise ValueError("inventory_hash_mismatch")
        if self.source_id not in self.rights.resource_ids or self.resource_id not in self.rights.resource_ids: raise ValueError("rights_resource_missing")
        dependency_ids = [(item.kind, item.id, item.revision) for item in self.dependencies]
        if len(set(dependency_ids)) != len(dependency_ids): raise ValueError("duplicate_dependency")
        if len({item.content_id for item in self.retained}) != len(self.retained): raise ValueError("duplicate_artifact")
        if len(set(self.related_resource_ids)) != len(self.related_resource_ids): raise ValueError("duplicate_related_resource")
        return self


def _primitive(value):
    if isinstance(value, BaseModel): return _primitive(value.model_dump(mode="python"))
    if isinstance(value, dict):
        if any(type(key) is not str for key in value): raise PackageError("unsupported_value")
        return {key: _primitive(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)): return [_primitive(v) for v in value]
    if value is None or type(value) in (str, int, bool):
        if isinstance(value, str): _check_unicode(value)
        return value
    if isinstance(value, float):
        if not math.isfinite(value): raise PackageError("unsupported_value")
        return value
    raise PackageError("unsupported_value")


SET_LIKE_TUPLE_FIELDS: tuple[str, ...] = (
    "Envelope.dependencies", "Envelope.retained", "Envelope.related_resource_ids", "Rights.resource_ids",
    "Rights.allowed_roles", "Rights.deny_roles", "Decision.evidence", "Decision.dependencies",
    "Coverage.units", "Coverage.reasons", "Part.column_ids", "Part.span_ids", "Profile.limitations",
    "Key.evidence", "TablePayload.columns", "TablePayload.profiles", "TablePayload.keys", "TablePayload.links",
    "TablePayload.presence", "Span.limitations", "TextPayload.linked_table_ids", "TextPayload.extraction_limitations",
)
ORDERED_TUPLE_FIELDS: tuple[str, ...] = (
    "Key.columns", "Link.left_columns", "Link.right_columns", "Grain.identity_columns", "Profile.examples",
    "TextPayload.spans", "Span.heading_path",
)


def assembly_inventory_hash(payload_kind: Literal["TABLE", "TEXT"], payload: TablePayload | TextPayload) -> Hash:
    """Hash the whole table-column or text-span inventory, independent of part boundaries."""
    if payload_kind == "TABLE" and isinstance(payload, TablePayload):
        columns = [(column.resource.id, column.ordinal) for column in payload.columns]
        if len({column_id for column_id, _ordinal in columns}) != len(columns) or len({ordinal for _column_id, ordinal in columns}) != len(columns):
            raise PackageError("duplicate_inventory_identity")
        body = {"kind": payload_kind, "columns": sorted(columns, key=lambda item: item[1])}
    elif payload_kind == "TEXT" and isinstance(payload, TextPayload):
        span_ids = [span.id for span in payload.spans]
        if len(set(span_ids)) != len(span_ids): raise PackageError("duplicate_inventory_identity")
        body = {"kind": payload_kind, "span_ids": sorted(span_ids)}
    else:
        raise PackageError("inventory_kind_mismatch")
    return sha256_hex(canonical_json(body))


def _canonical_model(model: BaseModel):
    def normalize(item: BaseModel, body: dict):
        for name in item.__class__.model_fields:
            value = getattr(item, name)
            field_path = f"{item.__class__.__name__}.{name}"
            if isinstance(value, BaseModel):
                body[name] = normalize(value, body[name])
            elif isinstance(value, tuple):
                normalized = [normalize(part, dumped) if isinstance(part, BaseModel) else dumped for part, dumped in zip(value, body[name])]
                if field_path in SET_LIKE_TUPLE_FIELDS:
                    normalized.sort(key=canonical_json)  # equal sort keys below must not keep arrival order
                    if field_path in ("Envelope.dependencies", "Decision.dependencies"):
                        normalized.sort(key=lambda part: (part["kind"], part["id"], part["revision"]))
                    elif field_path == "Envelope.retained": normalized.sort(key=lambda part: part["content_id"])
                    elif field_path == "Coverage.units": pass  # no identifier of its own: the sort above is its order
                    elif field_path == "Decision.evidence" or field_path == "Key.evidence": normalized.sort(key=lambda part: (part["content_id"], part["content_hash"]))
                    elif field_path == "TablePayload.columns": normalized.sort(key=lambda part: part["resource"]["id"])
                    elif field_path == "TablePayload.profiles": normalized.sort(key=lambda part: part["column_id"])
                    elif field_path == "TablePayload.keys" or field_path == "TablePayload.links": normalized.sort(key=lambda part: part["id"])
                    elif field_path == "TablePayload.presence": normalized.sort(key=lambda part: (part["table_id"], part["canonical_column_id"]))
                    elif field_path in ("Part.column_ids", "Part.span_ids", "Rights.resource_ids", "Rights.allowed_roles", "Rights.deny_roles", "Envelope.related_resource_ids", "TextPayload.linked_table_ids", "Coverage.reasons", "Profile.limitations", "Span.limitations", "TextPayload.extraction_limitations"):
                        normalized.sort()
                    else:
                        raise PackageError("tuple_order_classification_missing")
                elif field_path not in ORDERED_TUPLE_FIELDS:
                    raise PackageError("tuple_order_classification_missing")
                body[name] = normalized
        return body
    data = normalize(model, model.model_dump(mode="json"))  # dumped once: per level was slow on wide tables
    return data  # JSON mode leaves only JSON primitives; walking it all again doubled the time


def package_hash(package: Envelope) -> str:
    if not isinstance(package, Envelope): raise PackageError("invalid_package")
    body = _canonical_model(package)
    body["package_hash"] = ""
    return sha256_hex(canonical_json(body))


def read_package(raw: bytes) -> Envelope:
    if type(raw) is not bytes: raise PackageError("invalid_input")
    try:
        doc = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant, object_pairs_hook=_unique_json_object)
        package = Envelope.model_validate_json(json.dumps(doc, ensure_ascii=False))
        if package.package_hash != package_hash(package): raise PackageError("hash_mismatch")
        return package
    except PackageError: raise
    except Exception as exc: raise PackageError("invalid_package") from exc


def _reject_json_constant(_value: str):
    raise ValueError("invalid_json_constant")


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def split_package(package: Envelope, limits: Mapping[str, int]) -> tuple[Envelope, ...]:
    if not isinstance(package, Envelope) or not isinstance(limits, Mapping) or not limits or any(type(v) is not int or v < 1 for v in limits.values()):
        raise PackageError("invalid_split_request")
    if package.package_hash != package_hash(package): raise PackageError("hash_mismatch")
    if package.part.count != 1: raise PackageError("already_split")
    if package.payload_kind == "TABLE":
        cap = limits.get("max_columns")
        if cap is None: raise PackageError("invalid_split_request")
        table = package.payload
        if len(table.columns) <= cap: return (package,)
        chunks = tuple(table.columns[i:i + cap] for i in range(0, len(table.columns), cap))
        profiles_by_column = {profile.column_id: profile for profile in table.profiles}
        payloads = tuple(table.model_copy(update={"columns": chunk, "profiles": tuple(profiles_by_column[column.resource.id] for column in chunk if column.resource.id in profiles_by_column)}) for chunk in chunks)
        part_ids = tuple(tuple(column.resource.id for column in chunk) for chunk in chunks)
        span_ids = tuple(() for _chunk in chunks)
    else:
        max_spans = limits.get("max_spans")
        max_chars = limits.get("max_chars")
        if max_spans is None and max_chars is None: raise PackageError("invalid_split_request")
        text = package.payload
        if not text.spans: return (package,)
        chunks_list: list[tuple[Span, ...]] = []
        current: list[Span] = []
        char_count = 0
        for span in text.spans:
            if max_chars is not None and len(span.text) > max_chars: raise PackageError("span_exceeds_size_limit")
            if current and ((max_spans is not None and len(current) >= max_spans) or (max_chars is not None and char_count + len(span.text) > max_chars)):
                chunks_list.append(tuple(current))
                current, char_count = [], 0
            current.append(span)
            char_count += len(span.text)
        if current: chunks_list.append(tuple(current))
        if len(chunks_list) == 1: return (package,)
        chunks = tuple(chunks_list)
        payloads = tuple(text.model_copy(update={"spans": chunk}) for chunk in chunks)
        part_ids = tuple(() for _chunk in chunks)
        span_ids = tuple(tuple(span.id for span in chunk) for chunk in chunks)
    result = []
    for index, payload in enumerate(payloads):
        part = package.model_copy(update={"part": package.part.model_copy(update={"index": index, "count": len(chunks), "column_ids": part_ids[index], "span_ids": span_ids[index]}), "payload": payload, "package_hash": package.package_hash})
        part = part.model_copy(update={"package_hash": package_hash(part)})
        result.append(part)
    return tuple(result)


def recombine_packages(parts: Sequence[Envelope]) -> Envelope:
    if not isinstance(parts, Sequence) or not parts: raise PackageError("missing_parts")
    if any(not isinstance(part, Envelope) for part in parts): raise PackageError("invalid_part")
    if any(part.package_hash != package_hash(part) for part in parts): raise PackageError("hash_mismatch")
    first = parts[0]
    count = first.part.count
    if len(parts) != count or {p.part.index for p in parts} != set(range(count)): raise PackageError("missing_parts")
    def _header(package: Envelope):
        data = package.model_dump(mode="json")
        for key in ("part", "payload", "package_hash"): data.pop(key)
        return data
    if any(_header(package) != _header(first) or package.part.assembly_id != first.part.assembly_id or package.part.count != count or package.part.inventory_hash != first.part.inventory_hash for package in parts):
        raise PackageError("conflicting_parts")
    ordered = sorted(parts, key=lambda p: p.part.index)
    if first.payload_kind == "TABLE":
        if any(package.payload_kind != "TABLE" for package in parts): raise PackageError("conflicting_parts")
        columns = tuple(column for package in ordered for column in package.payload.columns)
        ids = [column.resource.id for column in columns]
        claimed = [column_id for package in ordered for column_id in package.part.column_ids]
        if len(set(ids)) != len(ids) or set(ids) != set(claimed) or len(set(claimed)) != len(claimed): raise PackageError("inventory_mismatch")
        base = first.payload
        contexts = [(package.payload.table, package.payload.schema_hash, package.payload.keys, package.payload.links, package.payload.grain, package.payload.presence, package.payload.source_rows, package.payload.copy_table_id) for package in parts]
        if any(context != contexts[0] for context in contexts): raise PackageError("conflicting_parts")
        combined = base.model_copy(update={"columns": columns, "profiles": tuple(profile for package in ordered for profile in package.payload.profiles)})
        inventory = assembly_inventory_hash("TABLE", combined)
        result_part = first.part.model_copy(update={"index": 0, "count": 1, "column_ids": tuple(ids), "span_ids": ()})
    else:
        if any(package.payload_kind != "TEXT" for package in parts): raise PackageError("conflicting_parts")
        spans = tuple(span for package in ordered for span in package.payload.spans)
        span_ids = [span.id for span in spans]
        claimed = [span_id for package in ordered for span_id in package.part.span_ids]
        if len(set(span_ids)) != len(span_ids) or set(span_ids) != set(claimed) or len(set(claimed)) != len(claimed): raise PackageError("inventory_mismatch")
        base = first.payload
        contexts = [(package.payload.document, package.payload.title, package.payload.linked_table_ids, package.payload.extraction_limitations) for package in parts]
        if any(context != contexts[0] for context in contexts): raise PackageError("conflicting_parts")
        combined = base.model_copy(update={"spans": spans})
        inventory = assembly_inventory_hash("TEXT", combined)
        result_part = first.part.model_copy(update={"index": 0, "count": 1, "column_ids": (), "span_ids": tuple(span_ids)})
    if inventory != first.part.inventory_hash: raise PackageError("inventory_mismatch")
    result = first.model_copy(update={"part": result_part, "payload": combined, "package_hash": first.package_hash})
    result = result.model_copy(update={"package_hash": package_hash(result)})
    try:
        return Envelope.model_validate(result.model_dump(mode="python"))
    except Exception as exc:
        raise PackageError("recombined_package_invalid") from exc
