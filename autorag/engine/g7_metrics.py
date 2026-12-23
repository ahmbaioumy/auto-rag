"""Deterministic stdlib retrieval, percentile, and paired bootstrap metrics for G7 (UNTESTED).

All thresholds and run settings (k, percentile p, bootstrap seed, resample count,
and confidence level) are passed as explicit caller parameters with no hard-coded
defaults (OWN-10).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
import math
import random

_PCT_SCALE = 100

_ERR_INVALID_K = "invalid_k"
_ERR_EMPTY_VALUES = "empty_values"
_ERR_INVALID_PERCENTILE = "invalid_percentile"
_ERR_ID_MISMATCH = "id_mismatch"
_ERR_NAN_VALUE = "nan_value"
_ERR_NON_FINITE_VALUE = "non_finite_value"
_ERR_NEGATIVE_INFINITY = "negative_infinity"
_ERR_INVALID_RESAMPLES = "invalid_resamples"
_ERR_INVALID_CONFIDENCE = "invalid_confidence"


@dataclass(frozen=True)
class PairedBootstrapResult:
    """Result of a paired candidate-minus-baseline bootstrap interval."""

    mean_diff: float
    lower: float
    upper: float
    resamples: int
    confidence: float
    seed: int


def _validate_k(k: int) -> None:
    if k <= 0:
        raise ValueError(_ERR_INVALID_K)


def _positive_relevances(qrels: Mapping[str, int]) -> list[int]:
    return [rel for rel in qrels.values() if rel > 0]


def _deduped_topk_relevances(
    qrels: Mapping[str, int],
    ranked: Sequence[str],
    k: int,
) -> list[int]:
    """Return per-position relevance for ranked[:k], scoring duplicate IDs as 0.

    Each position retains its original rank index; if a document ID already
    appeared earlier in ranked[:k], the repeat contributes 0 relevance.
    """
    seen: set[str] = set()
    out: list[int] = []
    for doc_id in ranked[:k]:
        if doc_id in seen:
            out.append(0)
            continue
        seen.add(doc_id)
        rel = qrels.get(doc_id, 0)
        out.append(rel if rel > 0 else 0)
    return out


def precision_at_k(qrels: Mapping[str, int], ranked: Sequence[str], k: int) -> float:
    """Unique relevant hits in ranked[:k] divided by k; missing ranks are nonrelevant."""
    _validate_k(k)
    rels = _deduped_topk_relevances(qrels, ranked, k)
    hits = sum(1 for rel in rels if rel > 0)
    return hits / k


def recall_at_k(qrels: Mapping[str, int], ranked: Sequence[str], k: int) -> float:
    """Unique relevant hits in ranked[:k] divided by total relevant items in qrels."""
    _validate_k(k)
    total_rel = len(_positive_relevances(qrels))
    if total_rel == 0:
        return 0.0
    rels = _deduped_topk_relevances(qrels, ranked, k)
    hits = sum(1 for rel in rels if rel > 0)
    return hits / total_rel


def ndcg_at_k(qrels: Mapping[str, int], ranked: Sequence[str], k: int) -> float:
    """Normalized DCG@k using gain=(2^rel - 1) and discount=log2(rank + 1)."""
    _validate_k(k)
    ideal_rels = sorted(_positive_relevances(qrels), reverse=True)[:k]
    idcg = sum(
        ((2 ** rel) - 1) / math.log2(rank + 1)
        for rank, rel in enumerate(ideal_rels, start=1)
    )
    if idcg <= 0.0:
        return 0.0
    rels = _deduped_topk_relevances(qrels, ranked, k)
    dcg = sum(
        ((2 ** rel) - 1) / math.log2(rank + 1)
        for rank, rel in enumerate(rels, start=1)
        if rel > 0
    )
    return dcg / idcg


def mrr_at_k(qrels: Mapping[str, int], ranked: Sequence[str], k: int) -> float:
    """MRR@k: reciprocal rank of the first relevant result within ranked[:k], else 0.0.

    A first relevant hit beyond rank k scores 0.0.
    """
    _validate_k(k)
    for rank, doc_id in enumerate(ranked[:k], start=1):
        if qrels.get(doc_id, 0) > 0:
            return 1 / rank
    return 0.0


def percentile(values: Sequence[float], p: float | int | Fraction) -> float:
    """Nearest-rank percentile: sorted value at exact rank ceil(p*n/100), at least 1.

    Only +math.inf is allowed, as the "over budget" timeout marker: it sorts to the
    end and is never dropped. NaN and -math.inf are refused.
    """
    if not values:
        raise ValueError(_ERR_EMPTY_VALUES)
    if any(math.isnan(float(v)) for v in values):
        raise ValueError(_ERR_NAN_VALUE)
    if any(float(v) == -math.inf for v in values):
        raise ValueError(_ERR_NEGATIVE_INFINITY)
    pct = p if isinstance(p, Fraction) else Fraction(str(p))
    if pct < 0 or pct > _PCT_SCALE:
        raise ValueError(_ERR_INVALID_PERCENTILE)
    sorted_vals = sorted(float(v) for v in values)
    n = len(sorted_vals)
    rank = max(1, math.ceil((pct * n) / _PCT_SCALE))
    return sorted_vals[rank - 1]


def _bootstrap_linear_percentile(sorted_means: Sequence[float], p: Fraction) -> float:
    """Endpoint rule of bootstrap.json: linear interpolation at h=(B-1)*p.

    p is a fraction in [0, 1]; the interpolation is between adjacent sorted means.
    Kept separate from nearest-rank percentile() (different rule).
    """
    if not sorted_means:
        raise ValueError(_ERR_EMPTY_VALUES)
    if p < 0 or p > 1:
        raise ValueError(_ERR_INVALID_PERCENTILE)
    h = (len(sorted_means) - 1) * p
    lo = math.floor(h)
    hi = math.ceil(h)
    if lo == hi:
        return sorted_means[lo]
    return sorted_means[lo] + float(h - lo) * (sorted_means[hi] - sorted_means[lo])


def _check_bootstrap_value(value: float) -> float:
    number = float(value)
    if math.isnan(number):
        raise ValueError(_ERR_NAN_VALUE)
    if math.isinf(number):
        raise ValueError(_ERR_NON_FINITE_VALUE)
    return number


def paired_bootstrap(
    baseline: Mapping[str, float],
    candidate: Mapping[str, float],
    seed: int,
    resamples: int,
    confidence: float,
) -> PairedBootstrapResult:
    """Paired candidate-minus-baseline mean difference with a seeded bootstrap interval.

    Follows the drawing stated in autorag/tests/fixtures/g7/bootstrap.json: IDs are
    sorted lexicographically, rng=random.Random(seed), each resample makes n draws
    of rng.randrange(n) in order over the sorted IDs, the statistic is the mean of
    candidate minus baseline, and endpoints come from _bootstrap_linear_percentile().

    baseline and candidate are ID->value maps whose ID sets must be identical;
    otherwise ValueError reports the number of missing and extra IDs. NaN and
    infinite values are refused. confidence is a fraction strictly between 0 and 1
    (a 95 percent interval is passed as its fraction), otherwise ValueError.
    """
    # A mapping cannot hold duplicate IDs, so the S-B raw-data reader must refuse
    # duplicate IDs itself before building these maps.
    missing = set(baseline) - set(candidate)
    extra = set(candidate) - set(baseline)
    if missing or extra:
        raise ValueError(
            f"{_ERR_ID_MISMATCH}: missing_in_candidate={len(missing)} extra_in_candidate={len(extra)}"
        )
    ids = sorted(baseline)
    n = len(ids)
    if n == 0:
        raise ValueError(_ERR_EMPTY_VALUES)
    if resamples <= 0:
        raise ValueError(_ERR_INVALID_RESAMPLES)
    if not (0 < confidence < 1):
        raise ValueError(_ERR_INVALID_CONFIDENCE)

    diffs = [_check_bootstrap_value(candidate[i]) - _check_bootstrap_value(baseline[i]) for i in ids]
    observed_mean = sum(diffs) / n
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(resamples):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        means.append(total / n)
    sorted_means = sorted(means)

    conf = Fraction(str(confidence))
    lower_p = (1 - conf) / 2
    upper_p = (1 + conf) / 2
    return PairedBootstrapResult(
        mean_diff=observed_mean,
        lower=_bootstrap_linear_percentile(sorted_means, lower_p),
        upper=_bootstrap_linear_percentile(sorted_means, upper_p),
        resamples=resamples,
        confidence=confidence,
        seed=seed,
    )
