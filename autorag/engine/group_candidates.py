"""Deterministic, non-approving table family candidates and factual change flags."""
from __future__ import annotations
import math
import re
import statistics
from dataclasses import dataclass
from typing import Iterable

from autorag.engine.source_package import Envelope, package_hash, recombine_packages

@dataclass(frozen=True)
class SettingSpec:
    name: str
    default: float | int | tuple[float, ...]
    recommended: float | int | tuple[float, ...]
    allowed_range: str
    topic: str
    help_text: str

@dataclass(frozen=True)
class CandidateSettings:
    name_weight: float = 0.45
    schema_weight: float = 0.45
    period_weight: float = 0.10
    threshold: float = 0.55
    unit_min_values: int = 30
    unit_factors: tuple[float, ...] = (60.0, 100.0, 1000.0, 3600.0)
    unit_log_tolerance: float = 0.22314355131420976
    def __post_init__(self):
        if any(not math.isfinite(value) or value < 0 or value > 1 for value in (self.name_weight, self.schema_weight, self.period_weight, self.threshold)):
            raise ValueError("candidate_weights_and_threshold_must_be_unit_interval")
        if self.unit_min_values < 1 or not math.isfinite(self.unit_log_tolerance) or self.unit_log_tolerance < 0:
            raise ValueError("invalid_unit_jump_settings")
        if not self.unit_factors or any(not math.isfinite(value) or value <= 0 for value in self.unit_factors):
            raise ValueError("invalid_unit_factors")

CANDIDATE_SETTINGS = (
    SettingSpec("name_weight", 0.45, 0.45, "0..1", "build_candidates", "Weight for normalized table-name similarity."),
    SettingSpec("schema_weight", 0.45, 0.45, "0..1", "build_candidates", "Weight for normalized schema similarity."),
    SettingSpec("period_weight", 0.10, 0.10, "0..1", "build_candidates", "Weight for compatible parsed periods."),
    SettingSpec("threshold", 0.55, 0.55, "0..1", "build_candidates", "Minimum score for a ranked candidate."),
    SettingSpec("unit_min_values", 30, 30, "positive integer", "build_candidates", "Minimum positive finite observations per member for unit-jump assessment."),
    SettingSpec("unit_factors", (60.0,100.0,1000.0,3600.0), (60.0,100.0,1000.0,3600.0), "positive finite factors", "build_candidates", "Possible unit factors used only to flag review candidates."),
    SettingSpec("unit_log_tolerance", 0.22314355131420976, 0.22314355131420976, "nonnegative", "build_candidates", "Log ratio tolerance for a possible factor jump."),
)

@dataclass(frozen=True)
class CandidateTable:
    id: str
    name: str
    columns: tuple[str, ...]
    type_families: tuple[str, ...]
    declared_links: tuple[str, ...] = ()
    explicit_candidate: bool = False
    values_by_column: tuple[tuple[str, tuple[float, ...]], ...] = ()
    code_sets: tuple[tuple[str, tuple[str, ...]], ...] = ()

def candidate_tables_from_packages(packages: Iterable[object]) -> tuple[CandidateTable, ...]:
    result = []
    tables: dict[str, list] = {}
    for envelope in packages:
        if not isinstance(envelope, Envelope) or package_hash(envelope) != envelope.package_hash: raise ValueError("invalid_source_package")
        if getattr(envelope, "payload_kind", None) == "TABLE": tables.setdefault(envelope.resource_id, []).append(envelope)
    for parts in tables.values():  # a wide table arrives in several parts and is one candidate
        envelope = parts[0] if len(parts) == 1 else recombine_packages(parts)
        payload = envelope.payload
        columns = tuple(sorted(payload.columns, key=lambda item: item.ordinal))
        profiles = {profile.column_id: profile for profile in payload.profiles}
        values, codes = [], []
        for column in columns:
            profile = profiles.get(column.resource.id)
            if profile is None: continue
            examples = tuple(item.lexical for item in profile.examples)
            if column.type.kind in {"int", "decimal", "float64"}:
                parsed = []
                for lexical in examples:
                    try: parsed.append(float(lexical))
                    except ValueError: continue
                values.append((column.resource.name, tuple(parsed)))
            if column.type.kind == "text": codes.append((column.resource.name, examples))
        result.append(CandidateTable(id=payload.table.id, name=payload.table.name,
                                     columns=tuple(column.resource.name for column in columns),
                                     type_families=tuple(column.type.kind for column in columns),
                                     values_by_column=tuple(values), code_sets=tuple(codes)))
    return tuple(sorted(result, key=lambda item: item.id))

@dataclass(frozen=True)
class ParsedPeriod:
    value: str | None
    token: str | None
    reason: str | None
@dataclass(frozen=True)
class PairScore:
    left_id: str
    right_id: str
    name_similarity: float
    schema_similarity: float
    period_compatible: float
    score: float
    qualifying: bool
    forced: bool
@dataclass(frozen=True)
class CandidateGroup:
    seed_id: str
    member_ids: tuple[str, ...]
    weak_pairs: tuple[tuple[str, str], ...]
@dataclass(frozen=True)
class ScoreResult:
    scores: tuple[PairScore, ...]
    groups: tuple[CandidateGroup, ...]
    unassigned_ids: tuple[str, ...]
@dataclass(frozen=True)
class UnitJumpFlag:
    assessed: bool
    flagged: bool
    factor: float | None
    left_median: float | None
    right_median: float | None
    ratio: float | None
    examined_left: int
    examined_right: int
    reason: str

@dataclass(frozen=True)
class ChangeFlag:
    kind: str
    flagged: bool
    values: tuple[tuple[str, float | int | str], ...]
    reason: str

def type_conflict(left: CandidateTable, right: CandidateTable) -> ChangeFlag:
    left_types = dict(zip(left.columns, left.type_families))
    right_types = dict(zip(right.columns, right.type_families))
    mismatches = tuple(sorted((name, f"{left_types[name]}|{right_types[name]}") for name in left_types.keys() & right_types.keys() if left_types[name] != right_types[name]))
    return ChangeFlag("type_conflict", bool(mismatches), tuple((name, pair) for name, pair in mismatches), "different_type_family" if mismatches else "types_agree_or_unmatched")

def code_difference(left: tuple[str, ...], right: tuple[str, ...]) -> ChangeFlag:
    left_set, right_set = set(left), set(right)
    difference = 1.0 - _jaccard(left_set, right_set)
    return ChangeFlag("code_difference", difference > 0, (("left_count", len(left_set)), ("right_count", len(right_set)), ("jaccard_difference", difference)), "code_sets_differ" if difference > 0 else "same_sampled_codes_do_not_prove_same_meaning")

def snapshot_overlap(earlier_keys: tuple[str, ...], later_keys: tuple[str, ...], threshold: float) -> ChangeFlag:
    earlier, later = set(earlier_keys), set(later_keys)
    denominator = min(len(earlier), len(later))
    overlap = len(earlier & later) / denominator if denominator else 0.0
    return ChangeFlag("snapshot_overlap", denominator > 0 and overlap >= threshold, (("earlier_count", len(earlier)), ("later_count", len(later)), ("shared_count", len(earlier & later)), ("overlap", overlap), ("threshold", threshold)), "high_key_overlap" if denominator > 0 and overlap >= threshold else "overlap_below_threshold_or_empty")

def duplicate_payloads(rows: tuple[tuple[str, str], ...]) -> ChangeFlag:
    """rows = (business key, all other fields). Equal repeats and conflicting repeats are counted apart."""
    by_key: dict[str, list[str]] = {}
    for key, payload in rows: by_key.setdefault(key, []).append(payload)
    repeated = tuple(values for values in by_key.values() if len(values) > 1)
    conflicting = sum(len(set(values)) > 1 for values in repeated)
    reason = "conflicting_payloads_for_key" if conflicting else "equal_repeats_for_key" if repeated else "no_repeated_key"
    return ChangeFlag("duplicate_candidate", bool(repeated), (("equal_keys", len(repeated) - conflicting), ("conflicting_keys", conflicting)), reason)

_PERIOD_PATTERNS = (re.compile(r"(?<!\d)(\d{4})_(\d{2})(?!\d)"), re.compile(r"(?<!\d)(\d{4})(\d{2})(?!\d)"), re.compile(r"(?<!\d)(\d{4})-(\d{2})(?!\d)"))
def parse_period(name: str) -> ParsedPeriod:
    matches = []
    for pattern in _PERIOD_PATTERNS:
        matches.extend((match.group(0), match.group(1), match.group(2)) for match in pattern.finditer(name))
    if len(matches) != 1: return ParsedPeriod(None, None, "no_period" if not matches else "ambiguous_period")
    token, year, month = matches[0]
    if not 1 <= int(month) <= 12: return ParsedPeriod(None, token, "invalid_month")
    return ParsedPeriod(f"{year}-{month}", token, None)

def _name_tokens(name: str) -> frozenset[str]:
    parsed = parse_period(name)
    source = name.casefold()
    if parsed.token: source = source.replace(parsed.token.casefold(), " ")
    return frozenset(token for token in re.findall(r"[^\W_]+", source, flags=re.UNICODE) if token)
def _jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = set(left), set(right)
    return len(a & b) / len(a | b) if a or b else 1.0
def _schema(table: CandidateTable) -> frozenset[str]:
    return frozenset(f"{name.casefold()}::{family.casefold()}" for name, family in zip(table.columns, table.type_families))
def score_candidates(tables: tuple[CandidateTable, ...], settings: CandidateSettings = CandidateSettings(), declared_pairs: tuple[tuple[str,str], ...] = ()) -> ScoreResult:
    if not math.isclose(settings.name_weight + settings.schema_weight + settings.period_weight, 1.0): raise ValueError("candidate_weights_must_sum_to_one")
    ordered = tuple(sorted(tables, key=lambda item: item.id))
    pairs = {}
    forced_pairs = {tuple(sorted(pair)) for pair in declared_pairs}
    for table in ordered:
        forced_pairs.update(tuple(sorted((table.id, other))) for other in table.declared_links)
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            name_score = _jaccard(_name_tokens(left.name), _name_tokens(right.name))
            schema_score = _jaccard(_schema(left), _schema(right))
            lp, rp = parse_period(left.name).value, parse_period(right.name).value
            period_score = 1.0 if lp and rp else 0.0
            score = settings.name_weight * name_score + settings.schema_weight * schema_score + settings.period_weight * period_score
            key = (left.id, right.id)
            forced = key in forced_pairs or (left.explicit_candidate and right.explicit_candidate)
            pairs[key] = PairScore(*key, name_score, schema_score, period_score, score, score >= settings.threshold, forced)
    groups, assigned = [], set()
    for seed in ordered:
        if seed.id in assigned: continue
        members = [seed.id]
        for candidate in ordered:
            if candidate.id == seed.id or candidate.id in assigned: continue
            pair = pairs.get(tuple(sorted((seed.id, candidate.id))))
            if pair and (pair.qualifying or pair.forced): members.append(candidate.id)
        if len(members) > 1:
            weak = tuple((a,b) for i,a in enumerate(members) for b in members[i+1:] if (p:=pairs.get(tuple(sorted((a,b))))) and not (p.qualifying or p.forced))
            groups.append(CandidateGroup(seed.id, tuple(members), weak)); assigned.update(members)
    return ScoreResult(tuple(pairs[key] for key in sorted(pairs)), tuple(groups), tuple(table.id for table in ordered if table.id not in assigned))

def detect_unit_jump(left: tuple[float, ...], right: tuple[float, ...], settings: CandidateSettings = CandidateSettings()) -> UnitJumpFlag:
    a = tuple(v for v in left if math.isfinite(v) and v > 0)
    b = tuple(v for v in right if math.isfinite(v) and v > 0)
    if len(a) < settings.unit_min_values or len(b) < settings.unit_min_values: return UnitJumpFlag(False, False, None, None, None, None, len(a), len(b), "insufficient_positive_finite_values")
    ma, mb = statistics.median(a), statistics.median(b)
    ratio = mb / ma
    options = tuple((factor, abs(math.log(ratio / factor))) for base in settings.unit_factors for factor in (base, 1.0 / base))
    factor, distance = min(options, key=lambda item: item[1])
    return UnitJumpFlag(True, distance <= settings.unit_log_tolerance, factor if distance <= settings.unit_log_tolerance else None, ma, mb, ratio, len(a), len(b), "possible_factor_jump" if distance <= settings.unit_log_tolerance else "no_configured_factor_near_ratio")
