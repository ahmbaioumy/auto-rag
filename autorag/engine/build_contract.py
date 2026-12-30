"""Strict immutable contracts for staged Build proposals and execution policy."""
from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from autorag.engine.source_package import Dependency, Evidence, Hash, Version
from autorag.engine.topic_group import GroupCard

ID = Annotated[str, Field(min_length=1)]
Text = str
UTCDateTime = dt.datetime
RunState = Literal["running", "blocked", "ready", "cancelled", "failed", "published"]
UnitKind = Literal["INVENTORY", "CANDIDATES", "READ_TABLE", "READ_TEXT", "CONNECT_COLUMNS", "CONNECT_TEXT", "VERIFY", "ASK", "DECIDE", "MATERIALIZE", "CARDS_INDEX", "PUBLISH"]
UnitState = Literal["pending", "running", "succeeded", "blocked", "failed", "cancelled"]
ClaimField = Literal["meaning", "unit", "alias", "grain", "row_kind", "identity", "period", "code", "formula", "coverage", "relationship"]
CheckKind = Literal["evidence", "scope", "quote", "example", "profile", "conversion", "link", "coverage", "conflict"]
QuestionKind = Literal["membership", "grain", "identity", "mapping", "unit", "codes", "relationship", "document_rule", "coverage", "conflict", "correction", "scan", "amount"]

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

class StringValue(StrictModel):
    kind: Literal["string"]
    value: str
class StringListValue(StrictModel):
    kind: Literal["string_list"]
    value: tuple[str, ...]
class DecimalValue(StrictModel):
    kind: Literal["decimal"]
    value: str
class BooleanValue(StrictModel):
    kind: Literal["boolean"]
    value: bool
class RowKindValue(StrictModel):
    kind: Literal["row_kind"]
    value: Literal["event", "snapshot", "cumulative"]
TypedClaimValue = Annotated[Union[StringValue, StringListValue, DecimalValue, BooleanValue, RowKindValue], Field(discriminator="kind")]

class ChoiceEffect(StrictModel):
    kind: Literal["approve", "reject", "defer", "other", "select_members", "set_mapping", "set_period", "set_identity", "set_coverage", "set_relationship", "set_grain", "set_unit", "set_codes", "set_duplicate_rule", "set_correction_rule", "set_document_rule", "set_scan_values", "set_amount"]
    target_ids: tuple[ID, ...]
    values: tuple[StringValue | StringListValue | DecimalValue | BooleanValue | RowKindValue, ...]

class BuildRun(StrictModel):
    id: ID
    version: Version
    base_generation: Annotated[int, Field(ge=0)] | None
    scope_ids: tuple[ID, ...]
    inventory_hash: Hash
    authorization_hash: Hash
    settings_hash: Hash
    model_hash: Hash
    prompt_hashes: tuple[Hash, ...]
    state: RunState
    created_at: UTCDateTime
    updated_at: UTCDateTime
    published_generation: Annotated[int, Field(ge=0)] | None
    @model_validator(mode="after")
    def _times(self):
        if self.created_at.tzinfo is None or self.updated_at.tzinfo is None or self.created_at.utcoffset() != dt.timedelta(0) or self.updated_at.utcoffset() != dt.timedelta(0): raise ValueError("run_time_must_be_utc")
        if self.updated_at < self.created_at: raise ValueError("run_time_order")
        if len(set(self.scope_ids)) != len(self.scope_ids) or len(set(self.prompt_hashes)) != len(self.prompt_hashes): raise ValueError("duplicate_run_scope_or_prompt")
        return self

class WorkUnit(StrictModel):
    id: ID
    run_id: ID
    kind: UnitKind
    input_hash: Hash
    dependency_ids: tuple[ID, ...]
    subject_ids: tuple[ID, ...]
    slice_ids: tuple[ID, ...]
    state: UnitState
    attempts: Annotated[int, Field(ge=0)]
    output_hash: Hash | None
    error_code: Text | None
    started_at: UTCDateTime | None
    finished_at: UTCDateTime | None
    @model_validator(mode="after")
    def _times(self):
        if len(set(self.dependency_ids)) != len(self.dependency_ids) or len(set(self.subject_ids)) != len(self.subject_ids) or len(set(self.slice_ids)) != len(self.slice_ids): raise ValueError("duplicate_unit_identity")
        for value in (self.started_at, self.finished_at):
            if value is not None and (value.tzinfo is None or value.utcoffset() != dt.timedelta(0)): raise ValueError("unit_time_must_be_utc")
        return self

class Claim(StrictModel):
    id: ID
    subject_ids: tuple[ID, ...]
    field: ClaimField
    value: TypedClaimValue | None
    evidence: tuple[Evidence, ...]
    dependencies: tuple[Dependency, ...]
    unknown_reason: Text | None
    validation: Literal["pending", "supported", "unsupported", "conflicting"]
    check_ids: tuple[ID, ...]
    @model_validator(mode="after")
    def _value_or_reason(self):
        if (self.value is None) != (self.unknown_reason is not None): raise ValueError("claim_value_reason_mismatch")
        return self

class CheckResult(StrictModel):
    id: ID
    kind: CheckKind
    input_hash: Hash
    scope_hash: Hash
    examined: Annotated[int, Field(ge=0)]
    population: Annotated[int, Field(ge=0)] | None
    complete: bool
    result: Literal["pass", "fail", "unknown"]
    evidence: tuple[Evidence, ...]
    reason: Text | None
    @model_validator(mode="after")
    def _population(self):
        if self.population is not None and self.examined > self.population: raise ValueError("examined_exceeds_population")
        return self

class QuestionScope(StrictModel):
    subject_ids: tuple[ID, ...]
    period_start: UTCDateTime | None
    period_end: UTCDateTime | None
    @model_validator(mode="after")
    def _period(self):
        if (self.period_start is None) != (self.period_end is None): raise ValueError("period_pair_required")
        if self.period_start and (self.period_start.tzinfo is None or self.period_end.tzinfo is None or self.period_start >= self.period_end): raise ValueError("invalid_period")
        return self

class Choice(StrictModel):
    id: ID
    label: Text
    effect: ChoiceEffect
    consequence: Text

class Question(StrictModel):
    id: ID
    kind: QuestionKind
    proposal_hash: Hash
    subject_ids: tuple[ID, ...]
    scope: QuestionScope
    choices: tuple[Choice, ...]
    evidence: tuple[Evidence, ...]
    dependencies: tuple[Dependency, ...]
    wording: Text
    state: Literal["open", "answered", "deferred", "superseded"]
    @model_validator(mode="after")
    def _choices(self):
        ids = tuple(choice.id for choice in self.choices)
        if len(set(ids)) != len(ids): raise ValueError("duplicate_choice_id")
        return self

class Answer(StrictModel):
    id: ID
    question_id: ID
    proposal_hash: Hash
    actor_id: ID
    time: UTCDateTime
    choice_id: ID | None
    verbatim: Text
    confirmed_patch_hash: Hash | None
    decision_ids: tuple[ID, ...]
    # the list confirmed as one: the columns the admin left in it; None = the question is no such list
    selected_ids: tuple[ID, ...] | None = None
    @model_validator(mode="after")
    def _time(self):
        if self.time.tzinfo is None or self.time.utcoffset() != dt.timedelta(0): raise ValueError("answer_time_must_be_utc")
        return self

class PeriodBinding(StrictModel):
    period_role: ID
    canonical_date_column_id: ID
    timezone: ID
    mapping_time_column_id: ID | None
    decision_id: ID
class DeliveryPolicy(StrictModel):
    identity_rule_id: ID
    comparison_column_ids: tuple[ID, ...]
    technical_column_ids: tuple[ID, ...]
    repeat_action: Literal["keep_all", "collapse_equal_same_identity"]
    precedence_keys: tuple[ID, ...]
    missing_marker_policy: Literal["distinct", "null", "block"]
    null_marker_policy: Literal["distinct", "missing", "block"]
    tie_action: Literal["block"]
    decision_ids: tuple[ID, ...]
class NumericEncoding(StrictModel):
    canonical_column_id: ID
    encoding: Literal["int64_scaled", "decimal_text", "float64"]
    decimal_scale: Annotated[int, Field(ge=0)]
    exact_cast_policy: Literal["block", "exact_only"]
    aggregate_implementation: ID
class CoverageRule(StrictModel):
    member_id: ID
    column_id: ID
    interval_start: UTCDateTime | None
    interval_end: UTCDateTime | None
    state: Literal["complete", "partial", "absent", "unknown"]
    reason: Text
    evidence: tuple[Evidence, ...]
    decision_id: ID
    @model_validator(mode="after")
    def _interval(self):
        if (self.interval_start is None) != (self.interval_end is None): raise ValueError("coverage_interval_pair")
        if self.interval_start and (self.interval_start >= self.interval_end): raise ValueError("coverage_interval_order")
        if self.state == "complete" and self.interval_start is None: raise ValueError("complete_interval_required")
        return self
class RelationshipRule(StrictModel):
    source_key_ids: tuple[ID, ...]
    target_key_ids: tuple[ID, ...]
    cardinality_check_id: ID
    unmatched_policy: Literal["block", "retain_unmatched", "exclude_approved"]
    period_start: UTCDateTime | None
    period_end: UTCDateTime | None
    decision_id: ID
class ExecutionMap(StrictModel):
    version: Version
    group: GroupCard
    period_binding: PeriodBinding
    delivery_policy: DeliveryPolicy
    numeric_encodings: tuple[NumericEncoding, ...]
    coverage_rules: tuple[CoverageRule, ...]
    relationship_rules: tuple[RelationshipRule, ...]
    hash: Hash
    @model_validator(mode="after")
    def _unique(self):
        if len({x.canonical_column_id for x in self.numeric_encodings}) != len(self.numeric_encodings): raise ValueError("duplicate_numeric_encoding")
        return self

class Reply(StrictModel):
    version: Literal["1.0"]
    slice: ID
    items: tuple[ID, ...]
    remaining: tuple[ID, ...]

def validate_reply(reply: Reply, expected_slice: str, ordered_handles: tuple[str, ...]) -> tuple[str, ...]:
    if reply.slice != expected_slice: raise ValueError("reply_slice_mismatch")
    combined = reply.items + reply.remaining
    if len(combined) != len(set(combined)) or set(combined) != set(ordered_handles): raise ValueError("reply_not_exhaustive")
    return reply.items

class EvidenceQuote(StrictModel):
    ref: ID
    quote: Annotated[str, Field(max_length=240)] | None
_NOT_KNOWN = frozenset({"", "unknown", "not known", "not stated", "not specified", "not mentioned", "none", "n/a"})


class Assertion(StrictModel):
    value: str | tuple[str, ...] | None
    evidence: tuple[EvidenceQuote, ...]
    unknown_reason: Annotated[str, Field(max_length=160)] | None
    @model_validator(mode="after")
    def _support(self):
        # a model writes null and no reason, or the word "unknown" with a reason or without a citation: that says
        # "not known", not that the whole reply is wrong
        if (isinstance(self.value, str) and self.value.strip().casefold() in _NOT_KNOWN
                and (self.unknown_reason is not None or not self.evidence)):
            object.__setattr__(self, "value", None)
        if self.value is None and self.unknown_reason is None: object.__setattr__(self, "unknown_reason", "not stated")
        if len(self.evidence) > 3: raise ValueError("too_many_evidence_refs")
        if (self.value is None) != (self.unknown_reason is not None): raise ValueError("assertion_reason_mismatch")
        if self.value is not None and not self.evidence: raise ValueError("assertion_evidence_required")
        return self
class TableItem(StrictModel):
    item: ID
    subject: ID
    field: Literal["meaning", "unit", "alias", "grain", "row_kind", "identity", "period"]
    assertion: Assertion
    @model_validator(mode="after")
    def _field_value(self):
        if self.field == "identity" and self.assertion.value is not None and not isinstance(self.assertion.value, tuple): raise ValueError("identity_requires_column_list")
        if self.field != "identity" and self.assertion.value is not None and not isinstance(self.assertion.value, str): raise ValueError("field_requires_string")
        if self.field == "row_kind" and self.assertion.value is not None and self.assertion.value not in {"event", "snapshot", "cumulative"}: raise ValueError("invalid_row_kind")
        return self
class TableReply(StrictModel):
    version: Literal["1.0"]
    slice: ID
    items: tuple[TableItem, ...]
    remaining: tuple[ID, ...]
    @model_validator(mode="after")
    def _limit(self):
        if len(self.items) > 8: raise ValueError("too_many_table_items")
        return self
class TextStatement(StrictModel):
    kind: Literal["definition", "unit", "code", "formula", "coverage", "exception"]
    claim: Assertion
    effective_period: Assertion
class TextItem(StrictModel):
    item: ID
    statements: tuple[TextStatement, ...]
    @model_validator(mode="after")
    def _limit(self):
        if len(self.statements) > 4: raise ValueError("too_many_statements")
        return self
class TextReply(StrictModel):
    version: Literal["1.0"]
    slice: ID
    items: tuple[TextItem, ...]
    remaining: tuple[ID, ...]
class TransformCode(StrictModel):
    source: str
    target: str
    meaning: str
_DECIMAL = r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?"
class Transform(StrictModel):
    cast: Literal["identity", "exact"]
    scale: str
    offset: str
    codes: tuple[TransformCode, ...]
    unknown_code: Literal["block"]
    @model_validator(mode="after")
    def _exact_values(self):
        # a model writes a mark like ":" where nothing is to be converted: read as "0", which drops the conversion only
        for name in ("scale", "offset"):
            if not re.search(r"\d", getattr(self, name)): object.__setattr__(self, name, "0")
        if self.scale == "0": object.__setattr__(self, "cast", "exact")
        if not re.fullmatch(_DECIMAL, self.scale) or not re.fullmatch(_DECIMAL, self.offset): raise ValueError("invalid_affine_value")
        sources = tuple(item.source for item in self.codes)
        if len(set(sources)) != len(sources): raise ValueError("duplicate_code_source")
        if self.cast == "identity" and (self.scale != "1" or self.offset != "0" or self.codes): raise ValueError("invalid_identity_transform")
        return self
class TransformAssertion(StrictModel):
    value: Transform | None
    evidence: tuple[EvidenceQuote, ...]
    unknown_reason: Annotated[str, Field(max_length=160)] | None
    @model_validator(mode="after")
    def _support(self):
        # a model writes scale "0" for "nothing to convert": that conversion is dropped, not the whole reply
        if self.value is not None and Decimal(self.value.scale) == 0:
            object.__setattr__(self, "value", None)
            object.__setattr__(self, "unknown_reason", "no usable conversion")
        if self.value is None and self.unknown_reason is None: object.__setattr__(self, "unknown_reason", "not stated")
        if len(self.evidence) > 3: raise ValueError("too_many_evidence_refs")
        if (self.value is None) != (self.unknown_reason is not None): raise ValueError("assertion_reason_mismatch")
        if self.value is not None and not self.evidence: raise ValueError("assertion_evidence_required")
        return self
class ColumnItem(StrictModel):
    item: ID
    relation: Literal["same", "different", "unknown"]
    source: ID
    target: ID | None
    meaning: Assertion
    transform: TransformAssertion
    reason: Annotated[str, Field(max_length=160)]
    @model_validator(mode="after")
    def _relation(self):
        if self.relation == "same" and self.target is None: raise ValueError("same_requires_target")
        if self.relation != "same" and self.target is not None: raise ValueError("nonmatch_target_forbidden")
        if self.relation != "same" and self.transform.value is not None: raise ValueError("nonmatch_transform_forbidden")
        return self
class ColumnReply(StrictModel):
    version: Literal["1.0"]
    slice: ID
    items: tuple[ColumnItem, ...]
    remaining: tuple[ID, ...]
    @model_validator(mode="after")
    def _limit(self):
        if len(self.items) > 4: raise ValueError("too_many_column_items")
        return self
class TextLinkItem(StrictModel):
    item: ID
    statement: ID
    target: ID
    relation: Literal["covered", "adds", "conflicts", "unrelated", "unknown"]
    affected_field: Literal["meaning", "unit", "code", "formula", "coverage", "period"]
    applicability: Assertion
    explanation: Assertion
class TextLinkReply(StrictModel):
    version: Literal["1.0"]
    slice: ID
    items: tuple[TextLinkItem, ...]
    remaining: tuple[ID, ...]
    @model_validator(mode="after")
    def _limit(self):
        if len(self.items) > 4: raise ValueError("too_many_text_links")
        return self
class QuestionWording(StrictModel):
    question: ID
    text: Annotated[str, Field(max_length=240)]

def parse_reply(model: type[BaseModel], text: str) -> BaseModel:
    def _pairs(pairs):
        found = dict(pairs)
        if len(found) != len(pairs): raise ValueError("duplicate_json_key")
        return found
    json.loads(text, object_pairs_hook=_pairs)
    return model.model_validate_json(text)

def validate_work_items(reply: object, expected_slice: str, ordered_handles: tuple[str, ...]) -> tuple[str, ...]:
    if getattr(reply, "slice", None) != expected_slice: raise ValueError("reply_slice_mismatch")
    item_handles = tuple(item.item for item in getattr(reply, "items", ()))
    remaining = tuple(getattr(reply, "remaining", ()))
    combined = item_handles + remaining
    if len(combined) != len(set(combined)) or set(combined) != set(ordered_handles): raise ValueError("reply_not_exhaustive")
    return item_handles
