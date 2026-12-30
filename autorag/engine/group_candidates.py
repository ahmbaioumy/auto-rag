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
    resemble_share: float = 0.75
    same_days_share: float = 0.5
    def __post_init__(self):
        if any(not math.isfinite(value) or value < 0 or value > 1 for value in (self.name_weight, self.schema_weight, self.period_weight, self.threshold)):
            raise ValueError("candidate_weights_and_threshold_must_be_unit_interval")
        if self.unit_min_values < 1 or not math.isfinite(self.unit_log_tolerance) or self.unit_log_tolerance < 0:
            raise ValueError("invalid_unit_jump_settings")
        if not self.unit_factors or any(not math.isfinite(value) or value <= 0 for value in self.unit_factors):
            raise ValueError("invalid_unit_factors")

CANDIDATE_SETTINGS = (
    SettingSpec("same_days_share", 0.5, 0.5, "0..1", "build_candidates", "Share of the shorter list's days that another list must hold too for the two to be different lists, not one series."),
    SettingSpec("name_weight", 0.45, 0.45, "0..1", "build_candidates", "Weight for normalized table-name similarity."),
    SettingSpec("schema_weight", 0.45, 0.45, "0..1", "build_candidates", "Weight for normalized schema similarity."),
    SettingSpec("period_weight", 0.10, 0.10, "0..1", "build_candidates", "Weight for compatible parsed periods."),
    SettingSpec("threshold", 0.55, 0.55, "0..1", "build_candidates", "Minimum score for a ranked candidate."),
    SettingSpec("unit_min_values", 30, 30, "positive integer", "build_candidates", "Minimum positive finite observations per member for unit-jump assessment."),
    SettingSpec("unit_factors", (60.0,100.0,1000.0,3600.0), (60.0,100.0,1000.0,3600.0), "positive finite factors", "build_candidates", "Possible unit factors used only to flag review candidates."),
    SettingSpec("resemble_share", 0.75, 0.75, "0..1", "build_candidates", "Share of columns holding the same kind of values from which a list that was not joined is asked about."),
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

_SEQUENCE = re.compile(r"\d+|[^\W\d_]{1,2}\d+|\d+[^\W\d_]{1,2}")  # 2024, 01, q1, w07, 2nd: a place in a series

def _name_tokens(name: str) -> frozenset[str]:
    parsed = parse_period(name)
    source = name.casefold()
    if parsed.token: source = source.replace(parsed.token.casefold(), " ")
    return frozenset(token for token in re.findall(r"[^\W_]+", source, flags=re.UNICODE) if not _SEQUENCE.fullmatch(token))

def stem(name: str) -> str:
    """The name of a list without the part that says which month, week or number it is."""
    return " ".join(sorted(_name_tokens(name))) or name.casefold()
def _jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = set(left), set(right)
    return len(a & b) / len(a | b) if a or b else 1.0
_NUMBERS = frozenset({"int", "decimal", "float64", "bool"})

def _family(kind: str) -> str:
    return "number" if kind in _NUMBERS else "date" if kind in ("date", "datetime", "time") else kind

def _schema_similarity(left: CandidateTable, right: CandidateTable) -> float:
    """Shared column names; one source may write numbers or days as text, which is the same column."""
    a = {name.casefold(): _family(kind) for name, kind in zip(left.columns, left.type_families)}
    b = {name.casefold(): _family(kind) for name, kind in zip(right.columns, right.type_families)}
    same = sum(a[n] == b[n] or "text" in (a[n], b[n]) for n in a.keys() & b.keys())
    return same / len(a.keys() | b.keys()) if a or b else 1.0

def _shape(value: str) -> str:
    return re.sub(r"[^\W\d_]+", "a", re.sub(r"\d+", "9", value.strip()))

def _signatures(table: CandidateTable) -> list[tuple[str, frozenset[str]]]:
    """Per column: what kind of values it holds, whatever it is called."""
    texts = dict(table.code_sets)
    found = []
    for name, kind in zip(table.columns, table.type_families):
        family, shapes = _family(kind), frozenset()
        if family == "text":
            shapes = frozenset(_shape(v) for v in texts.get(name, ()))
            if shapes and shapes <= {"9", "9.9", "9,9", "-9", "-9.9"}: family, shapes = "number", frozenset()
        found.append((family, shapes))
    return found

def content_share(left: CandidateTable, right: CandidateTable) -> float:
    """Share of the columns that find a partner with the same kind of values, in any order and under any name."""
    a, b = _signatures(left), _signatures(right)
    if min(len(a), len(b)) < 3 or abs(len(a) - len(b)) > 1: return 0.0
    if not any(f == "date" for f, _ in a) or not any(f == "date" for f, _ in b): return 0.0
    free, matched = list(b), 0
    for family, shapes in a:
        hit = next((i for i, (other, theirs) in enumerate(free) if other == family and (family != "text" or shapes & theirs)), None)
        if hit is not None:
            free.pop(hit); matched += 1
    return matched / max(len(a), len(b))

def same_days(tables: tuple[CandidateTable, ...], days: dict, settings: CandidateSettings = CandidateSettings()) -> set:
    """Pairs of lists that are no series: their names say no period and both record the same days, so each one holds
    something else. `days`: table id -> {date column name: (first day, last day)}. The same name (the same list of
    several databases) is left as it is."""
    from autorag.engine.build_periods import name_period

    found = set()
    for index, left in enumerate(tables):
        for right in tables[index + 1:]:
            if left.name.casefold() == right.name.casefold() or any(
                    name_period(t.name) or parse_period(t.name).token for t in (left, right)):
                continue
            mine, theirs = days.get(left.id, {}), days.get(right.id, {})
            for column in mine.keys() & theirs.keys():
                (a, b), (c, d) = mine[column], theirs[column]
                shared = (min(b, d) - max(a, c)).days + 1
                if shared > settings.same_days_share * (min((b - a).days, (d - c).days) + 1):
                    found.add(frozenset((left.id, right.id)))
    return found


def left_out(tables: tuple[CandidateTable, ...], groups: tuple["CandidateGroup", ...],
             settings: CandidateSettings = CandidateSettings(), apart: set = frozenset()) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(the main lists, the ids that resemble them but were not joined). Nothing here joins: each one is asked."""
    by_id = {t.id: t for t in tables}
    size = lambda ids: (len(ids), sum(len(by_id[i].columns) for i in ids))
    if groups:
        main = max(groups, key=lambda g: size(g.member_ids)).member_ids
    else:
        ranked = sorted((t for t in tables if any(content_share(t, o) >= settings.resemble_share for o in tables if o.id != t.id)),
                        key=lambda t: (-len(t.columns), t.name, t.id))
        if not ranked: return (), ()
        main = (ranked[0].id,)
    inside = set(main)
    found = [t.id for t in tables if t.id not in inside
             and not any(frozenset((t.id, i)) in apart for i in main)
             and max(content_share(t, by_id[i]) for i in main) >= settings.resemble_share]
    return tuple(main), tuple(found)

def dated(table: CandidateTable) -> bool:
    """A list with a date column records something over time; one without explains others (master data, codes)."""
    return any(family == "date" for family, _shapes in _signatures(table))


def cryptic(name: str) -> bool:
    """A column name that says nothing by itself (f1, d, hrs): its reading is a guess."""
    return any(c.isdigit() for c in name) or len(name) <= 2 or name.isascii() and not set("aeiouyAEIOUY") & set(name)

def not_english(name: str) -> bool:
    return any(c.isalpha() and not c.isascii() for c in name)
def score_candidates(tables: tuple[CandidateTable, ...], settings: CandidateSettings = CandidateSettings(), declared_pairs: tuple[tuple[str,str], ...] = (), apart: set = frozenset()) -> ScoreResult:
    if not math.isclose(settings.name_weight + settings.schema_weight + settings.period_weight, 1.0): raise ValueError("candidate_weights_must_sum_to_one")
    ordered = tuple(sorted(tables, key=lambda item: item.id))
    pairs = {}
    forced_pairs = {tuple(sorted(pair)) for pair in declared_pairs}
    for table in ordered:
        forced_pairs.update(tuple(sorted((table.id, other))) for other in table.declared_links)
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            name_score = _jaccard(_name_tokens(left.name), _name_tokens(right.name))
            schema_score = _schema_similarity(left, right)
            lp, rp = parse_period(left.name).value, parse_period(right.name).value
            period_score = 1.0 if lp and rp else 0.0
            score = settings.name_weight * name_score + settings.schema_weight * schema_score + settings.period_weight * period_score
            key = (left.id, right.id)
            forced = key in forced_pairs or (left.explicit_candidate and right.explicit_candidate)
            joined = frozenset(key) not in apart
            pairs[key] = PairScore(*key, name_score, schema_score, period_score, score, joined and score >= settings.threshold,
                                   joined and forced)
    groups, assigned = [], set()
    for seed in ordered:
        if seed.id in assigned: continue
        members = [seed.id]
        for candidate in ordered:
            if candidate.id == seed.id or candidate.id in assigned: continue
            pair = pairs.get(tuple(sorted((seed.id, candidate.id))))
            if pair and (pair.qualifying or pair.forced) and not any(frozenset((m, candidate.id)) in apart for m in members):
                members.append(candidate.id)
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
