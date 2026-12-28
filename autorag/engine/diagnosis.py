"""Card M5: split the change of one figure between two periods into exact parts per member of one dimension.

Pure code over result rows the caller already planned with every guard, access rule and row rule; this module runs no SQL.
Shape is read from the checked formula tree (`formula_ast.check_formula(...).ast`):
- additive: a linear sum of SUM/COUNT terms; part of a member = its value now minus its value before;
- ratio: (linear sum of SUM/COUNT) / (linear sum of SUM/COUNT), optionally scaled; symmetric rate and mix
  (SEMANTIC_CONTRACT 5.1): rate_i = 1/2 (w0+w1)(r1-r0), mix_i = (w1-w0) 1/2 (r0+r1), so the parts add up to the change exactly;
- anything else (MIN, MAX, AVG, distinct count, a constant term, a non-additive column) cannot be split.
All arithmetic uses `fractions.Fraction`; shown values use largest remainders so shown parts add up to the shown change.
Output is data (codes, members, fractions); finished sentences come from the MSG-WHY-* templates. Claim level is at most L2.
Every limit is a parameter (`Settings`); `SETTING_KEYS` names the config keys the caller reads.
"""

from __future__ import annotations

import datetime as _dt
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Hashable, Iterable, Mapping, Sequence

from autorag.engine.knowledge_model import canonical_json

SETTING_KEYS = (
    "diagnosis.min_rows", "diagnosis.max_members", "diagnosis.max_contributors", "diagnosis.min_effect_pct",
    "diagnosis.split_dimensions", "diagnosis.baseline_day",
)
SHAPE_ADDITIVE, SHAPE_RATIO, SHAPE_NONE = "additive", "ratio", "not_splittable"
REASON_AGGREGATE, REASON_CONSTANT, REASON_NON_ADDITIVE, REASON_FORM = "aggregate", "constant_term", "non_additive", "form"
STATUS_OK, STATUS_NOT_SPLITTABLE, STATUS_TOO_FEW = "ok", "not_splittable", "too_few"
STATUS_NOT_DEFINED, STATUS_NO_CHANGE, STATUS_TOO_MANY = "not_defined", "no_change", "too_many_members"
STATUS_BAD_ROWS, STATUS_COUNTS_MISSING = "bad_rows", "counts_missing"
STATUS_NO_DATA, STATUS_COVERAGE_GAP, STATUS_TOTAL_MISMATCH = "no_data", "coverage_gap", "total_mismatch"
STATUS_REFERENCE_MISSING = "reference_missing"
FLAG_ONLY_BEFORE, FLAG_ONLY_AFTER, FLAG_FEW = "only_before", "only_after", "few"
LEVEL_CORRELATION, LEVEL_CONTRIBUTED = "L1", "L2"
BASELINE_SAME_WEEKDAY, BASELINE_PREVIOUS_DAY = "same_weekday_last_week", "previous_day"
TOGETHER_FELL, TOGETHER_ROSE = "fell_together", "rose_together"
_CONST = ""
_SPLIT_AGGREGATES = ("SUM", "COUNT")
_IDENTITY_WRAPPERS = ("NULLIF", "COALESCE")


@dataclass(frozen=True)
class Settings:
    min_rows: int
    max_members: int
    max_contributors: int
    min_effect_pct: float
    decimals: int
    reference_relative_tolerance: Fraction = Fraction(0)


@dataclass(frozen=True)
class Shape:
    kind: str
    reason: str | None
    terms: Mapping[str, Mapping[str, Any]]
    top: Mapping[str, Fraction]
    bottom: Mapping[str, Fraction]


@dataclass(frozen=True)
class Contributor:
    member: Any
    other: bool
    total: Fraction
    shown_total: Fraction
    rate: Fraction | None
    mix: Fraction | None
    shown_rate: Fraction | None
    shown_mix: Fraction | None
    support: tuple[Fraction, Fraction]
    small: bool
    flags: tuple[str, ...]
    members_inside: int


@dataclass(frozen=True)
class Split:
    status: str
    dimension: str
    kind: str
    before: Fraction | None = None
    after: Fraction | None = None
    shown_before: Fraction | None = None
    shown_after: Fraction | None = None
    shown_change: Fraction | None = None
    support: tuple[Fraction, Fraction] | None = None
    contributors: tuple[Contributor, ...] = ()
    shown_rate: Fraction | None = None
    shown_mix: Fraction | None = None
    reason: str | None = None
    member_index: int | None = None
    period: int | None = None


class _No(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _refs(node: Any) -> set[str]:
    if isinstance(node, dict):
        found = {str(node.get("n"))} if node.get("t") == "col" else set()
        for value in node.values():
            found |= _refs(value)
        return found
    if isinstance(node, list):
        return set().union(*(_refs(v) for v in node)) if node else set()
    return set()


def _scaled(lin: Mapping[str, Fraction], by: Fraction) -> dict[str, Fraction]:
    return {k: v * by for k, v in lin.items()}


def _merged(left: Mapping[str, Fraction], right: Mapping[str, Fraction]) -> dict[str, Fraction]:
    out = dict(left)
    for k, v in right.items():
        out[k] = out.get(k, Fraction(0)) + v
    return {k: v for k, v in out.items() if v != 0 or k == _CONST}


def _constant(lin: Mapping[str, Fraction] | None) -> Fraction | None:
    return lin.get(_CONST, Fraction(0)) if lin is not None and set(lin) <= {_CONST} else None


def _lin(node: Mapping[str, Any], terms: dict, blocked: frozenset[str], bottom: bool = False) -> dict[str, Fraction] | None:
    """Linear form {term key: coefficient, "": constant}; None when a division by a non-constant is inside (maybe a ratio)."""
    tag, args = node.get("t"), node.get("a") or []
    name = node.get("n")
    if tag == "num":
        return {_CONST: Fraction(str(node.get("v")))}
    if tag == "fn" and name in _SPLIT_AGGREGATES and not node.get("d"):
        if name == _SPLIT_AGGREGATES[0] and _refs(args) & blocked:
            raise _No(REASON_NON_ADDITIVE)
        key = canonical_json(node)
        terms[key] = node
        return {key: Fraction(1)}
    if tag == "fn" and name == "CAST" and len(args) == 1:
        return _lin(args[0], terms, blocked, bottom)
    if tag == "fn" and name in _IDENTITY_WRAPPERS and len(args) == 2 and _constant(_lin(args[1], {}, blocked)) == 0:
        if name == _IDENTITY_WRAPPERS[0] and not bottom:
            raise _No(REASON_FORM)
        return _lin(args[0], terms, blocked, bottom)
    if tag == "neg" and len(args) == 1:
        inner = _lin(args[0], terms, blocked, bottom)
        return None if inner is None else _scaled(inner, Fraction(-1))
    if tag in ("add", "sub", "mul", "div"):
        parts = [_lin(a, terms, blocked, bottom or (tag == "div" and i == 1)) for i, a in enumerate(args)]
        if any(p is None for p in parts):
            return None
        if tag == "add":
            out: dict[str, Fraction] = {}
            for p in parts:
                out = _merged(out, p)
            return out
        if tag == "sub":
            return _merged(parts[0], _scaled(parts[1], Fraction(-1)))
        if tag == "div":
            by = _constant(parts[1])
            if by is None:
                return None
            if by == 0:
                raise _No(REASON_FORM)
            return _scaled(parts[0], 1 / by)
        moving = [p for p in parts if _constant(p) is None]
        if len(moving) > 1:
            raise _No(REASON_FORM)
        factor = math.prod((_constant(p) for p in parts if _constant(p) is not None), start=Fraction(1))
        return _scaled(moving[0] if moving else {_CONST: Fraction(1)}, factor)
    if tag == "fn":
        raise _No(REASON_AGGREGATE)
    raise _No(REASON_FORM)


def _ratio(node: Mapping[str, Any], terms: dict, blocked: frozenset[str]) -> tuple[dict, dict]:
    tag, args = node.get("t"), node.get("a") or []
    if tag == "fn" and node.get("n") == "CAST" and len(args) == 1:
        return _ratio(args[0], terms, blocked)
    if tag == "neg" and len(args) == 1:
        top, bottom = _ratio(args[0], terms, blocked)
        return _scaled(top, Fraction(-1)), bottom
    if tag == "div" and len(args) == 2:
        top, bottom = _lin(args[0], terms, blocked), _lin(args[1], terms, blocked, bottom=True)
        if top is not None and bottom is not None and _constant(bottom) is None:
            return top, bottom
        if top is None and _constant(bottom) not in (None, 0):
            inner_top, inner_bottom = _ratio(args[0], terms, blocked)
            return _scaled(inner_top, 1 / _constant(bottom)), inner_bottom
    if tag == "mul":
        consts = [_constant(_lin(a, {}, blocked)) if _lin_safe(a, blocked) else None for a in args]
        moving = [a for a, c in zip(args, consts) if c is None]
        if len(moving) == 1:
            top, bottom = _ratio(moving[0], terms, blocked)
            return _scaled(top, math.prod((c for c in consts if c is not None), start=Fraction(1))), bottom
    raise _No(REASON_FORM)


def _lin_safe(node: Mapping[str, Any], blocked: frozenset[str]) -> bool:
    try:
        return _lin(node, {}, blocked) is not None
    except _No:
        return False


def formula_shape(ast: Mapping[str, Any] | None, non_additive_columns: Iterable[str] = ()) -> Shape:
    """Shape of a checked formula tree: additive, ratio, or not splittable (with a reason code)."""
    blocked = frozenset(non_additive_columns)
    terms: dict[str, Mapping[str, Any]] = {}
    try:
        if not isinstance(ast, Mapping):
            raise _No(REASON_FORM)
        lin = _lin(ast, terms, blocked)
        kind, top, bottom = (SHAPE_ADDITIVE, lin, {}) if lin is not None else (SHAPE_RATIO, *_ratio(ast, terms, blocked))
        if top.get(_CONST, 0) != 0 or bottom.get(_CONST, 0) != 0 or _constant(top) is not None:
            raise _No(REASON_CONSTANT)
        top, bottom = ({k: v for k, v in part.items() if k != _CONST} for part in (top, bottom))
        return Shape(kind, None, {k: terms[k] for k in sorted(set(top) | set(bottom))}, top, bottom)
    except _No as no:
        return Shape(SHAPE_NONE, no.reason, {}, {}, {})


def to_fraction(value: Any) -> Fraction:
    """A non-NULL SQL result as an exact fraction; bool, NaN and text are refused."""
    if value is None:
        raise ValueError(type(value).__name__)
    if isinstance(value, bool):
        raise ValueError(type(value).__name__)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(type(value).__name__)
        return Fraction(repr(value))
    if isinstance(value, (int, Decimal, Fraction)):
        return Fraction(value)
    raise ValueError(type(value).__name__)


def rows_by_member(rows: Iterable[Mapping[str, Any]], member_field: str) -> dict[Hashable, Mapping[str, Any]]:
    """Plain result rows (one per member) keyed by member; a member twice is refused."""
    out: dict[Hashable, Mapping[str, Any]] = {}
    for row in rows:
        member = row[member_field]
        if member in out:
            raise ValueError(member_field)
        out[member] = row
    return out


def largest_remainder(values: Sequence[Fraction], target_units: int, scale: int) -> list[Fraction]:
    """Round each value to 1/scale so that the rounded values add up to target_units/scale exactly (ties: earlier first)."""
    floors = [math.floor(v * scale) for v in values]
    extra = target_units - sum(floors)
    if extra < 0 or extra > len(values):
        raise ValueError(extra)
    order = sorted(range(len(values)), key=lambda i: (-(values[i] * scale - floors[i]), i))
    for i in order[:extra]:
        floors[i] += 1
    return [Fraction(f, scale) for f in floors]


def _units(value: Fraction, scale: int) -> int:
    sign = -1 if value < 0 else 1
    return sign * math.floor(abs(value) * scale + Fraction(1, 2))


def _value(lin: Mapping[str, Fraction], row: Mapping[str, Any]) -> Fraction:
    if any(key not in row for key in lin):
        raise ValueError(_CONST)
    return sum((coef * to_fraction(row[key]) for key, coef in lin.items()), start=Fraction(0))


def split_change(shape: Shape, dimension: str, before: Mapping[Hashable, Mapping[str, Any]],
                 after: Mapping[Hashable, Mapping[str, Any]], settings: Settings,
                 counts: tuple[Mapping[Hashable, Any], Mapping[Hashable, Any]] | None = None, *,
                 coverage: tuple[bool, bool] = (False, False),
                 reference_totals: tuple[Any, Any] | None = None) -> Split:
    """Exact split of one figure by the members of one dimension. `before`/`after`: member -> {term key: value};
    `counts`: rows per member in each period (required for an additive figure; a ratio uses its denominator)."""
    if shape.kind == SHAPE_NONE:
        return Split(STATUS_NOT_SPLITTABLE, dimension, shape.kind)
    members = sorted(set(before) | set(after), key=lambda m: (m is None, str(m)))
    if len(members) > settings.max_members:
        return Split(STATUS_TOO_MANY, dimension, shape.kind)
    if shape.kind == SHAPE_ADDITIVE and counts is None:
        return Split(STATUS_COUNTS_MISSING, dimension, shape.kind)
    missing = [(m, i) for m in members for i, rows in enumerate((before, after)) if m not in rows]
    if missing and shape.kind == SHAPE_RATIO:
        member, period = missing[0]
        return Split(STATUS_NO_DATA, dimension, shape.kind, reason=STATUS_NO_DATA,
                     member_index=members.index(member), period=period)
    zeroable = shape.kind == SHAPE_ADDITIVE and all(node.get("n") in _SPLIT_AGGREGATES for node in shape.terms.values())
    for member, period in missing:
        if not zeroable or not coverage[period]:
            return Split(STATUS_COVERAGE_GAP, dimension, shape.kind, reason=STATUS_COVERAGE_GAP,
                         member_index=members.index(member), period=period)
    all_terms = tuple(shape.terms)
    for period, mapping in enumerate((before, after)):
        for member, rows in mapping.items():
            for term in all_terms:
                if term in rows and rows[term] is None:
                    return Split(STATUS_NO_DATA, dimension, shape.kind, reason=STATUS_NO_DATA,
                                 member_index=members.index(member), period=period)
    if counts is not None:
        for period, mapping in enumerate(counts):
            for member in members:
                if member in mapping and mapping[member] is None:
                    return Split(STATUS_NO_DATA, dimension, shape.kind, reason=STATUS_NO_DATA,
                                 member_index=members.index(member), period=period)
    def period_rows(source: Mapping[Hashable, Mapping[str, Any]], period: int) -> list[Mapping[str, Any]]:
        return [({term: 0 for term in shape.terms} if m not in source and zeroable and coverage[period]
                 else source.get(m, {})) for m in members]
    try:
        before_rows, after_rows = period_rows(before, 0), period_rows(after, 1)
        top = [(_value(shape.top, before_rows[i]), _value(shape.top, after_rows[i])) for i in range(len(members))]
        if shape.kind == SHAPE_RATIO:
            bottom = [(_value(shape.bottom, before_rows[i]), _value(shape.bottom, after_rows[i])) for i in range(len(members))]
        support = bottom if counts is None else [
            (to_fraction(counts[0].get(m, 0) if m not in counts[0] and coverage[0] and zeroable else counts[0].get(m)),
             to_fraction(counts[1].get(m, 0) if m not in counts[1] and coverage[1] and zeroable else counts[1].get(m)))
            for m in members
        ]
    except (ValueError, ZeroDivisionError):
        return Split(STATUS_BAD_ROWS, dimension, shape.kind)
    totals = (sum((s[0] for s in support), start=Fraction(0)), sum((s[1] for s in support), start=Fraction(0)))
    if shape.kind == SHAPE_ADDITIVE:
        figure = (sum((t[0] for t in top), start=Fraction(0)), sum((t[1] for t in top), start=Fraction(0)))
        parts = [(t[1] - t[0], None, None) for t in top]
    else:
        whole = (sum((b[0] for b in bottom), start=Fraction(0)), sum((b[1] for b in bottom), start=Fraction(0)))
        if 0 in whole or any(b[0] < 0 or b[1] < 0 or (b[0] == 0 and t[0] != 0) or (b[1] == 0 and t[1] != 0)
                             for t, b in zip(top, bottom)):
            return Split(STATUS_NOT_DEFINED, dimension, shape.kind, support=totals, reason=STATUS_NOT_DEFINED)
        figure = (sum((t[0] for t in top), start=Fraction(0)) / whole[0], sum((t[1] for t in top), start=Fraction(0)) / whole[1])
        parts = []
        for t, b in zip(top, bottom):
            w0, w1 = b[0] / whole[0], b[1] / whole[1]
            r0 = t[0] / b[0] if b[0] else None
            r1 = t[1] / b[1] if b[1] else None
            r0, r1 = (r1 if r0 is None else r0), (r0 if r1 is None else r1)
            r0, r1 = (r0 or Fraction(0)), (r1 or Fraction(0))
            rate, mix = (w0 + w1) / 2 * (r1 - r0), (w1 - w0) * (r0 + r1) / 2
            parts.append((rate + mix, rate, mix))
    if reference_totals is None:
        return Split(STATUS_REFERENCE_MISSING, dimension, shape.kind, reason=STATUS_REFERENCE_MISSING)

    def matches_reference(actual: Fraction, raw_reference: Any, source: Mapping[Hashable, Mapping[str, Any]],
                          terms: Iterable[str]) -> bool:
        reference = to_fraction(raw_reference)
        observed_float = isinstance(raw_reference, float) or any(
            isinstance(row.get(term), float) for row in source.values() for term in terms
        )
        if not observed_float:
            return actual == reference
        tolerance = settings.reference_relative_tolerance * max(abs(reference), abs(actual))
        return abs(actual - reference) <= tolerance

    if shape.kind == SHAPE_RATIO:
        try:
            ref_pairs = tuple(tuple(pair) for pair in reference_totals)
            if len(ref_pairs) != 2 or any(len(pair) != 2 for pair in ref_pairs):
                raise ValueError(_CONST)
            actual_pairs = tuple((sum((t[i] for t in top), Fraction(0)), sum((b[i] for b in bottom), Fraction(0)))
                                 for i in (0, 1))
            sources = (before, after)
            term_sets = (shape.top, shape.bottom)
            for period in (0, 1):
                for index in (0, 1):
                    if not matches_reference(actual_pairs[period][index], ref_pairs[period][index],
                                             sources[period], term_sets[index]):
                        return Split(STATUS_TOTAL_MISMATCH, dimension, shape.kind, reason=STATUS_TOTAL_MISMATCH)
        except (ValueError, TypeError):
            return Split(STATUS_BAD_ROWS, dimension, shape.kind, reason=STATUS_BAD_ROWS)
    else:
        try:
            references = tuple(reference_totals)
            if len(references) != 2:
                raise ValueError(_CONST)
            for period in (0, 1):
                if not matches_reference(figure[period], references[period], (before, after)[period], shape.terms):
                    return Split(STATUS_TOTAL_MISMATCH, dimension, shape.kind, reason=STATUS_TOTAL_MISMATCH)
        except (ValueError, TypeError):
            return Split(STATUS_BAD_ROWS, dimension, shape.kind, reason=STATUS_BAD_ROWS)
    scale = 10 ** settings.decimals
    shown_before, shown_after = Fraction(_units(figure[0], scale), scale), Fraction(_units(figure[1], scale), scale)
    common = {"before": figure[0], "after": figure[1], "shown_before": shown_before, "shown_after": shown_after,
              "shown_change": shown_after - shown_before, "support": totals}
    if min(totals) < settings.min_rows:
        return Split(STATUS_TOO_FEW, dimension, shape.kind, **common)
    change = figure[1] - figure[0]
    if change == 0:
        return Split(STATUS_NO_CHANGE, dimension, shape.kind, **common)
    few = [any(0 < x < settings.min_rows for x in s) for s in support]
    ranked = sorted((i for i in range(len(members)) if not few[i]), key=lambda i: (-abs(parts[i][0]), str(members[i])))
    shown_idx = ranked[: max(settings.max_contributors, 0)]
    rest = [i for i in range(len(members)) if i not in shown_idx]
    groups: list[tuple[Any, bool, list[int]]] = [(members[i], False, [i]) for i in shown_idx]
    if rest:
        groups.append((None, True, rest))
    plus = lambda idx, k: sum((parts[i][k] for i in idx), start=Fraction(0))  # noqa: E731
    totals_g = [plus(idx, 0) for _, _, idx in groups]
    shown_g = largest_remainder(totals_g, _units(shown_after, scale) - _units(shown_before, scale), scale)
    base = abs(figure[0]) if figure[0] != 0 else abs(figure[1])
    limit = to_fraction(settings.min_effect_pct) * base
    out = []
    for (member, other, idx), total, shown in zip(groups, totals_g, shown_g):
        rate = mix = shown_rate = shown_mix = None
        if shape.kind == SHAPE_RATIO:
            rate, mix = plus(idx, 1), plus(idx, 2)
            shown_rate, shown_mix = largest_remainder([rate, mix], _units(shown, scale), scale)
        flags = tuple(sorted({f for i in idx for f, on in ((FLAG_ONLY_BEFORE, members[i] not in after),
                                                           (FLAG_ONLY_AFTER, members[i] not in before), (FLAG_FEW, few[i])) if on}))
        sup = (sum((support[i][0] for i in idx), start=Fraction(0)), sum((support[i][1] for i in idx), start=Fraction(0)))
        out.append(Contributor(member, other, total, shown, rate, mix, shown_rate, shown_mix, sup, abs(total) < limit, flags, len(idx)))
    whole_rate = whole_mix = None
    if shape.kind == SHAPE_RATIO:
        whole_rate, whole_mix = largest_remainder([plus(range(len(members)), 1), plus(range(len(members)), 2)],
                                                  _units(shown_after, scale) - _units(shown_before, scale), scale)
    return Split(STATUS_OK, dimension, shape.kind, **common, contributors=tuple(out), shown_rate=whole_rate, shown_mix=whole_mix)


def choose_dimension(splits: Sequence[Split], allowed: Sequence[str] = ()) -> Split | None:
    """The split whose largest named member takes the biggest share of the change; ties by dimension id. Splits of one figure
    that disagree on before/after are refused (None). `allowed` empty = every dimension offered."""
    usable = [s for s in splits if s.status == STATUS_OK and (not allowed or s.dimension in allowed)]
    if not usable or len({(s.before, s.after) for s in usable}) != 1:
        return None
    def share(s: Split) -> Fraction:
        named = [abs(c.total) for c in s.contributors if not c.other]
        return max(named, default=Fraction(0)) / abs(s.after - s.before)
    return sorted(usable, key=lambda s: (-share(s), s.dimension))[0]


def together(splits: Sequence[Split]) -> dict[str, Any]:
    """Several figures side by side: same direction code, and the shared largest member when all have the same one. No link is claimed."""
    ok = [s for s in splits if s.status == STATUS_OK]
    signs = {(s.after > s.before) for s in ok}
    direction = None
    if len(ok) == len(splits) > 1 and len(signs) == 1:
        direction = TOGETHER_ROSE if signs.pop() else TOGETHER_FELL
    tops = {(s.dimension, s.contributors[0].member) for s in ok if s.contributors and not s.contributors[0].other}
    shared = next(iter(tops)) if len(ok) == len(splits) > 1 and len(tops) == 1 else None
    return {"direction": direction, "same_top": shared}


def claim_level(quality_warning: bool) -> str:
    """At most L2 ("contributed"); any data-quality warning (for example a partial period) caps it at L1."""
    return LEVEL_CORRELATION if quality_warning else LEVEL_CONTRIBUTED


def baseline_day(day: _dt.date, mode: str) -> _dt.date:
    """Comparison day for one day: same weekday one week earlier, or the previous day (setting `diagnosis.baseline_day`)."""
    if mode == BASELINE_SAME_WEEKDAY:
        return day - _dt.timedelta(weeks=1)
    if mode == BASELINE_PREVIOUS_DAY:
        return day - _dt.timedelta(days=1)
    raise ValueError(mode)


def baseline_month(year: int, month: int) -> tuple[int, int]:
    """A month compares with the previous month."""
    last = _dt.date(year, month, 1) - _dt.timedelta(days=1)
    return last.year, last.month
