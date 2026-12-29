"""Immutable topic-group execution-map contract and consistency checks."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    DataTime, Decision, Dependency, Envelope, Evidence, Grain, Hash, Link, Model, Name, PackageError,
    Presence, Rights, Scalar, TypeSpec, Version,
)


class CanonicalColumn(Model):
    id: str
    name: Name
    type: TypeSpec
    meaning: str | None
    unit: str | None
    aliases: tuple[str, ...]
    decision: Decision


class Member(Model):
    table_id: str
    source_id: str
    schema_hash: Hash
    content_hash: Hash
    period_start: dt.datetime | None
    period_end: dt.datetime | None
    period_meaning: str | None
    state: Literal["proposed", "approved", "excluded", "suspended"]
    decision: Decision

    @model_validator(mode="after")
    def _period_and_decision(self):
        if (self.period_start is None) != (self.period_end is None): raise ValueError("period_pair_required")
        if self.period_start is not None and (self.period_start.tzinfo is None or self.period_end.tzinfo is None or self.period_start.utcoffset() != dt.timedelta(0) or self.period_end.utcoffset() != dt.timedelta(0) or self.period_start >= self.period_end): raise ValueError("invalid_period")
        expected = "approved" if self.state == "excluded" else self.state
        if self.decision.state != expected: raise ValueError("member_decision_mismatch")
        return self


class CodePair(Model):
    source: Scalar
    target: Scalar
    meaning: str


class Mapping(Model):
    id: str
    table_id: str
    source_column_id: str
    canonical_column_id: str
    effective_from: dt.datetime | None
    effective_to: dt.datetime | None
    cast: Literal["identity", "exact"]
    scale: str
    offset: str
    codes: tuple[CodePair, ...]
    unknown_code: Literal["block", "identity"]
    decision: Decision

    @model_validator(mode="after")
    def _mapping(self):
        decimal = r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?"
        if not re.fullmatch(decimal, self.scale) or not re.fullmatch(decimal, self.offset) or any(value != "0" and Decimal(value) == 0 for value in (self.scale, self.offset)): raise ValueError("invalid_affine_value")
        if (self.effective_from is not None and self.effective_from.tzinfo is None) or (self.effective_to is not None and self.effective_to.tzinfo is None): raise ValueError("naive_mapping_time")
        if self.effective_from is not None and self.effective_to is not None and self.effective_from >= self.effective_to: raise ValueError("invalid_mapping_interval")
        if self.cast == "identity" and (self.scale != "1" or self.offset != "0" or self.codes): raise ValueError("invalid_identity_mapping")
        sources = [pair.source for pair in self.codes]
        if len(set((item.type.kind, item.type.native_name, item.lexical) for item in sources)) != len(sources): raise ValueError("duplicate_code_source")
        if self.unknown_code == "identity" and self.decision.state != "approved": raise ValueError("identity_passthrough_unapproved")
        return self


class IdentityRule(Model):
    canonical_key_ids: tuple[str, ...]
    namespace: Literal["table", "source", "group"]
    decision: Decision

    @model_validator(mode="after")
    def _identity(self):
        if self.decision.state == "approved" and not self.canonical_key_ids: raise ValueError("identity_key_required")
        return self


class CorrectionRule(Model):
    mode: Literal["none", "latest", "priority"]
    order_column_ids: tuple[str, ...]
    table_priority: tuple[str, ...]
    direction: Literal["ascending", "descending"]
    ties: Literal["block"]
    decision: Decision

    @model_validator(mode="after")
    def _correction(self):
        if self.mode == "none" and (self.order_column_ids or self.table_priority): raise ValueError("unexpected_correction_order")
        if len(set(self.order_column_ids)) != len(self.order_column_ids) or len(set(self.table_priority)) != len(self.table_priority): raise ValueError("duplicate_correction_order")
        return self


class GroupCard(Model):
    format: "Version"
    id: str
    revision: Annotated[int, Field(ge=1)]
    name: Name
    members: tuple[Member, ...]
    columns: tuple[CanonicalColumn, ...]
    mappings: tuple[Mapping, ...]
    presence: tuple[Presence, ...]
    grain: Grain
    identity: IdentityRule
    correction: CorrectionRule
    links: tuple[Link, ...]
    rights: Rights
    dependencies: tuple[Dependency, ...]
    decision: Decision
    content_hash: Hash

    @model_validator(mode="after")
    def _group(self):
        table_ids = [m.table_id for m in self.members]
        column_ids = [c.id for c in self.columns]
        if len(set(table_ids)) != len(table_ids) or len(set(column_ids)) != len(column_ids): raise ValueError("duplicate_group_identity")
        if any(mapping.table_id not in table_ids or mapping.canonical_column_id not in column_ids for mapping in self.mappings): raise ValueError("unresolved_mapping")
        for index, left in enumerate(self.mappings):
            for right in self.mappings[index + 1:]:
                if (left.table_id, left.canonical_column_id) != (right.table_id, right.canonical_column_id): continue
                left_start = left.effective_from or dt.datetime.min.replace(tzinfo=dt.timezone.utc)
                right_start = right.effective_from or dt.datetime.min.replace(tzinfo=dt.timezone.utc)
                left_end = left.effective_to or dt.datetime.max.replace(tzinfo=dt.timezone.utc)
                right_end = right.effective_to or dt.datetime.max.replace(tzinfo=dt.timezone.utc)
                if left_start < right_end and right_start < left_end: raise ValueError("overlapping_mapping")
        expected = {(table, col) for table in table_ids for col in column_ids}
        present = {(p.table_id, p.canonical_column_id) for p in self.presence}
        if len(present) != len(self.presence) or present != expected: raise ValueError("presence_inventory_mismatch")
        mapped = {(m.table_id, m.canonical_column_id) for m in self.mappings}
        if any(p.state == "absent" and (p.table_id, p.canonical_column_id) in mapped for p in self.presence): raise ValueError("absent_column_mapped")
        if self.correction.mode == "priority" and (len(self.correction.table_priority) != len(table_ids) or set(self.correction.table_priority) != set(table_ids)): raise ValueError("incomplete_priority")
        if self.correction.mode == "latest" and (not self.correction.order_column_ids or self.correction.decision.state != "approved"): raise ValueError("latest_order_unapproved")
        if self.correction.mode == "priority" and self.correction.decision.state != "approved": raise ValueError("priority_unapproved")
        if not set(self.identity.canonical_key_ids) <= set(column_ids): raise ValueError("identity_column_missing")
        if not set(self.correction.order_column_ids) <= set(column_ids): raise ValueError("correction_column_missing")
        if not set(self.grain.identity_columns) <= set(column_ids) or (self.grain.period_column_id is not None and self.grain.period_column_id not in column_ids): raise ValueError("grain_column_missing")
        return self


def group_hash(group: GroupCard) -> str:
    """The hash a group must carry: every unordered list in a fixed order, its own hash left out."""
    def normalize(value, field=None):
        if isinstance(value, dict): return {key: normalize(item, key) for key, item in value.items()}
        if isinstance(value, list):
            items = [normalize(item) for item in value]
            if field == "dependencies": return sorted(items, key=lambda item: (item["kind"], item["id"], item["revision"]))
            if field in ("members", "columns", "mappings", "links"): return sorted(items, key=lambda item: (item.get("table_id", ""), item.get("canonical_column_id", ""), item.get("id", "")))
            if field == "presence": return sorted(items, key=lambda item: (item["table_id"], item["canonical_column_id"]))
            if field == "codes": return sorted(items, key=lambda item: (item["source"]["type"]["kind"], item["source"]["type"]["native_name"], item["source"]["lexical"]))
            if field == "evidence": return sorted(items, key=lambda item: (item["content_id"], item["content_hash"]))
            if field == "resource_ids": return sorted(items)
            if field in ("allowed_roles", "deny_roles"): return sorted(items)
            return items
        return value
    body = normalize(group.model_dump(mode="json"))
    body["content_hash"] = ""
    return sha256_hex(canonical_json(body))


def validate_group(group: GroupCard, packages: tuple[Envelope, ...] | list[Envelope]) -> None:
    if not isinstance(group, GroupCard) or not isinstance(packages, (tuple, list)) or any(not isinstance(package, Envelope) for package in packages): raise PackageError("invalid_group_input")
    if len({package.resource_id for package in packages}) != len(packages): raise PackageError("duplicate_member_package")
    if group.content_hash != group_hash(group): raise PackageError("group_hash_mismatch")
    available = {package.resource_id: package for package in packages}
    for member in group.members:
        package = available.get(member.table_id)
        if package is None or package.source_id != member.source_id: raise PackageError("member_package_missing")
        if package.payload_kind != "TABLE" or package.payload.table.id != member.table_id: raise PackageError("member_table_mismatch")
        if package.payload.schema_hash != member.schema_hash or package.content_fingerprint != member.content_hash: raise PackageError("member_revision_mismatch")
        source_columns = {column.resource.id for column in package.payload.columns}
        mapped = {m.source_column_id for m in group.mappings if m.table_id == member.table_id}
        if not mapped <= source_columns: raise PackageError("mapping_column_missing")
        presence = {(p.canonical_column_id, p.state) for p in group.presence if p.table_id == member.table_id}
        for column in group.columns:
            state = next((state for col, state in presence if col == column.id), None)
            if state == "present" and not any(m.table_id == member.table_id and m.canonical_column_id == column.id for m in group.mappings): raise PackageError("present_mapping_missing")
            if state == "absent" and any(m.table_id == member.table_id and m.canonical_column_id == column.id for m in group.mappings): raise PackageError("absent_column_mapped")
    if group.identity.namespace in ("source", "group") and group.identity.decision.state != "approved": raise PackageError("identity_namespace_unapproved")
