"""Does a converted column still look like one measure? The tables of a group are compared with each other.

For every number column: the typical value (median, zeros apart) and the spread (upper over lower quarter).
The tables converted with one factor are compared, all rows together, with the tables taken as they are; those are also
cut at every point in time and the two sides compared. "Far" apart means a factor may be wrong or a conversion forgotten. "Far" asks the admin a second time. "Near" proves nothing
and is never shown as a proof. A true change of the business looks the same as a wrong factor, and a factor close to one
(a small currency rate) or a change of every table at once cannot be seen at all.
"""
from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

NEAR, FAR, NOT_COMPARABLE = "near", "far", "not_comparable"


@dataclass(frozen=True)
class Part:
    """One table of one column after conversion. `factor`: what the values were multiplied with (1 = taken as they are)."""

    table_id: str
    order: str  # sorts the tables in time
    values: Sequence[float]  # without zeros and empty values
    zeros: int
    factor: float = 1.0


@dataclass(frozen=True)
class Figures:
    result: str  # near | far | not_comparable
    tables: tuple[str, ...]  # the suspect tables when far
    typical: float | None  # typical value of the suspect tables (far) or of all
    typical_others: float | None
    ratio: float | None
    spread: float | None
    spread_others: float | None
    zero_share: float | None
    zero_share_others: float | None
    applied_factor: float | None
    better_factor: float | None  # a usual factor that fits clearly better than the applied one


def _spread(values: Sequence[float]) -> float | None:
    if len(values) < 4:
        return None
    low, _middle, high = statistics.quantiles(values, n=4)
    return high / low if low > 0 and high > 0 else None


def _share(zeros: int, values: int) -> float | None:
    return zeros / (zeros + values) if zeros + values else None


def _apart(before: Sequence[Part], after: Sequence[Part]) -> bool:
    """A step, not the ups and downs of the year: every table of one side lies above every table of the other."""
    one, two = ([statistics.median(p.values) for p in side] for side in (before, after))
    return min(one) > max(two) or min(two) > max(one)


def compare(parts: Sequence[Part], *, least: int, distinct: int, far_ratio: float, better_margin: float,
            spread_limit: float, usual_factors: Sequence[float]) -> Figures:
    """`parts`: every table of one column. A column with few different values (marks, small counts) is not comparable."""
    parts = sorted((p for p in parts if p.values), key=lambda p: (p.order, p.table_id))
    empty = Figures(NOT_COMPARABLE, (), None, None, None, None, None, None, None, None, None)
    if len({v / (p.factor or 1.0) for p in parts for v in p.values[:1000]}) < distinct:
        return empty

    def pooled(side):
        values = [v for part in side for v in part.values]
        if len(values) < least:
            return None
        middle = statistics.median(values)
        return (middle, _spread(values), _share(sum(part.zeros for part in side), len(values))) if middle > 0 else None

    plain = [p for p in parts if p.factor == 1.0]
    pairs: list[tuple[list, list]] = []  # (in doubt, what it is compared with)
    for factor in sorted({p.factor for p in parts if p.factor != 1.0}):
        converted = [p for p in parts if p.factor == factor]
        pairs.append((converted, plain or [p for p in parts if p.factor != factor]))
    # a forgotten conversion: the tables taken as they are, cut between two points in time
    cuts = []
    for point in sorted({p.order for p in plain})[1:]:
        before, after = [p for p in plain if p.order < point], [p for p in plain if p.order >= point]
        low, high = pooled(before), pooled(after)
        if low and high and len({p.order for p in before}) > 1 and len({p.order for p in after}) > 1 \
                and _apart(before, after):
            size = [sum(len(p.values) for p in side) for side in (before, after)]
            cuts.append((abs(math.log(high[0] / low[0])), (before, after) if size[0] < size[1] else (after, before)))
    if cuts:
        pairs.append(max(cuts, key=lambda c: c[0])[1])
    found = []
    for suspects, others in pairs:
        one, other = pooled(suspects), pooled(others)
        if one and other:
            found.append((abs(math.log(one[0] / other[0])), suspects, one, other))
    if not found:  # nothing converted and no step: all tables look alike, when there is enough to look at
        whole = pooled(parts)
        if not whole or len({p.order for p in parts}) < 2:
            return empty
        return Figures(NEAR, (), whole[0], whole[0], 1.0, whole[1], whole[1], whole[2], whole[2], None, None)
    distance, suspects, (typical, spread, zeros), (typical_others, spread_others, zeros_others) = \
        max(found, key=lambda item: item[0])
    ratio = typical / typical_others
    result = FAR if distance > math.log(far_ratio) else NEAR
    if spread and spread_others and max(spread, spread_others) / min(spread, spread_others) > spread_limit:
        result = NOT_COMPARABLE  # another shape altogether: a factor can not be read from it
    applied = statistics.median(p.factor for p in suspects)
    better = None
    if result == FAR and applied:
        candidates = sorted({*usual_factors, *(1.0 / f for f in usual_factors), 1.0})
        best = min(candidates, key=lambda f: abs(math.log(ratio * f / applied)))
        rest = abs(math.log(ratio * best / applied))
        if rest + math.log(better_margin) < distance and rest <= math.log(far_ratio):
            better = best
    return Figures(result, tuple(sorted(p.table_id for p in suspects)) if result == FAR else (), typical, typical_others,
                   ratio, spread, spread_others, zeros, zeros_others, applied, better)
