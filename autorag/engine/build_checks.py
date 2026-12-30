"""Evidence integrity and scope checks for Build claims."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Context, Decimal, Inexact, InvalidOperation
from typing import Mapping

from autorag.engine.source_package import Envelope, TablePayload, package_hash

@dataclass(frozen=True)
class EvidenceRecord:
    id: str
    subject_id: str
    text: str
    artifact_hash: str
    complete: bool
    start: int = 0
    quote_required: bool = True
    parents: tuple[str, ...] = ()
@dataclass(frozen=True)
class CheckContext:
    allowed_subject_ids: frozenset[str]
    evidence: Mapping[str, EvidenceRecord]
    examples: Mapping[str, tuple[str, ...]]
    profiles: Mapping[str, Mapping[str, object]]
@dataclass(frozen=True)
class ClaimProposal:
    subject_id: str
    field: str
    value: str | None
    evidence_id: str | None
    quote: str | None
    profile_claim: bool = False
    example_value: str | None = None
    profile_field: str | None = None
    population_claim: bool = False
    expected_artifact_hash: str | None = None
    quote_start: int | None = None
    quote_end: int | None = None
@dataclass(frozen=True)
class ClaimCheck:
    validation: str
    reason: str
    provenance_valid: bool
    meaning_approved: bool

@dataclass(frozen=True)
class LinkFacts:
    parent_key_count: int
    distinct_parent_keys: int
    child_rows: int
    null_children: int
    orphan_children: int
    max_matches_per_child: int
    complete: bool

@dataclass(frozen=True)
class ConversionCheck:
    result: str
    converted: str | None
    reason: str

def context_from_packages(packages: tuple[Envelope, ...]) -> CheckContext:
    allowed: set[str] = set()
    evidence: dict[str, EvidenceRecord] = {}
    examples: dict[str, tuple[str, ...]] = {}
    profiles: dict[str, Mapping[str, object]] = {}
    for package in packages:
        if package_hash(package) != package.package_hash: raise ValueError("invalid_source_package")
        if package.payload_kind == "TABLE" and isinstance(package.payload, TablePayload):
            payload = package.payload
            allowed.add(payload.table.id)
            for column in payload.columns:
                column_id = column.resource.id
                allowed.add(column_id)
                if column.comment is not None:
                    evidence_id = f"metadata:{column_id}"
                    evidence[evidence_id] = EvidenceRecord(evidence_id, column_id, column.comment, package.package_hash, package.coverage.schema_complete)
            for profile in payload.profiles:
                examples[profile.column_id] = tuple(value.lexical for value in profile.examples)
                profiles[profile.column_id] = {"examined": profile.examined_rows, "population": profile.population_rows,
                                               "complete": profile.method == "full" and not profile.truncated,
                                               "null_count": profile.null_count, "distinct_count": profile.distinct_count,
                                               "minimum": profile.minimum.lexical if profile.minimum else None,
                                               "maximum": profile.maximum.lexical if profile.maximum else None,
                                               "limitations": profile.limitations}
        else:
            payload = package.payload
            allowed.add(payload.document.id)
            for span in payload.spans:
                evidence[span.id] = EvidenceRecord(span.id, payload.document.id, span.text, package.content_fingerprint,
                                                    not span.limitations and not payload.extraction_limitations, span.start)
    return CheckContext(frozenset(allowed), evidence, examples, profiles)

def check_exact_conversion(value: str, scale: str, offset: str, target_scale: int) -> ConversionCheck:
    exact = Context(prec=200, traps=[Inexact, InvalidOperation])  # the default context rounds silently after 28 digits
    try:
        converted = exact.add(exact.multiply(Decimal(value), Decimal(scale)), Decimal(offset))
        if not converted.is_finite(): raise ValueError("not_finite")
        quantized = converted.quantize(Decimal(1).scaleb(-target_scale), context=Context(prec=200))
    except (Inexact, InvalidOperation, ValueError):
        return ConversionCheck("fail", None, "invalid_decimal")
    if quantized != converted: return ConversionCheck("fail", None, "conversion_would_round")
    return ConversionCheck("pass", format(quantized, "f"), "exact_affine_conversion")

def check_link_facts(facts: LinkFacts, many_to_one: bool) -> ClaimCheck:
    if facts.parent_key_count != facts.distinct_parent_keys:
        return ClaimCheck("unsupported", "parent_key_not_unique", True, False)
    if facts.null_children < 0 or facts.orphan_children < 0 or facts.child_rows < facts.null_children or facts.orphan_children > facts.child_rows:
        return ClaimCheck("unsupported", "invalid_link_counts", True, False)
    if not facts.complete: return ClaimCheck("unknown", "link_profile_incomplete", True, False)
    if many_to_one and facts.max_matches_per_child > 1:
        return ClaimCheck("conflicting", "many_to_one_cardinality_failed", True, False)
    return ClaimCheck("supported", "link_cardinality_checked", True, False)

def check_claim(claim: ClaimProposal, context: CheckContext) -> ClaimCheck:
    if claim.subject_id not in context.allowed_subject_ids: return ClaimCheck("unsupported", "subject_outside_call", False, False)
    if claim.example_value is not None and claim.example_value not in context.examples.get(claim.subject_id, ()): return ClaimCheck("unsupported", "example_not_supplied", False, False)
    if claim.profile_claim:
        profile = context.profiles.get(claim.subject_id)
        if profile is None: return ClaimCheck("unsupported", "profile_missing", False, False)
        if claim.profile_field is None or str(profile.get(claim.profile_field)) != claim.value: return ClaimCheck("unsupported", "profile_value_mismatch", False, False)
        if claim.population_claim and not bool(profile.get("complete")): return ClaimCheck("unsupported", "population_claim_from_sample", False, False)
    if claim.value is None: return ClaimCheck("unknown", "explicit_unknown", True, False)
    if claim.evidence_id is None or claim.evidence_id not in context.evidence: return ClaimCheck("unsupported", "evidence_missing", False, False)
    evidence = context.evidence[claim.evidence_id]
    if evidence.subject_id != claim.subject_id and claim.subject_id not in evidence.parents: return ClaimCheck("unsupported", "evidence_subject_mismatch", False, False)
    if claim.expected_artifact_hash is not None and evidence.artifact_hash != claim.expected_artifact_hash: return ClaimCheck("unsupported", "evidence_revision_mismatch", False, False)
    if claim.quote is None:
        if evidence.quote_required: return ClaimCheck("unsupported", "quote_not_exact", False, False)
        exact = True  # the cited handle is one registered metadata record
    elif claim.quote_start is None and claim.quote_end is None:
        exact = bool(claim.quote.strip()) and claim.quote in evidence.text
    elif claim.quote_start is not None and claim.quote_end is not None and claim.quote_start >= evidence.start and claim.quote_end >= claim.quote_start:
        local_start = claim.quote_start - evidence.start
        local_end = claim.quote_end - evidence.start
        exact = evidence.text[local_start:local_end] == claim.quote
    else:
        exact = False
    if not exact: return ClaimCheck("unsupported", "quote_not_exact", False, False)
    if not evidence.complete: return ClaimCheck("unknown", "evidence_scope_incomplete", True, False)
    return ClaimCheck("supported", "exact_evidence_present", True, False)

def mark_conflicts(claims: tuple[ClaimProposal, ...], checks: tuple[ClaimCheck, ...]) -> tuple[ClaimCheck, ...]:
    if len(claims) != len(checks): raise ValueError("claim_check_count_mismatch")
    values: dict[tuple[str, str], set[str | None]] = {}
    for claim, check in zip(claims, checks):
        if check.validation == "supported": values.setdefault((claim.subject_id, claim.field), set()).add(claim.value)
    conflicting = {key for key, found in values.items() if len(found) > 1}
    return tuple(ClaimCheck("conflicting", "supported_statements_disagree", check.provenance_valid, False) if check.validation == "supported" and (claim.subject_id, claim.field) in conflicting else check for claim, check in zip(claims, checks))

