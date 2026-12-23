"""UNTESTED independent G7 reference calculations; stdlib only, no product imports."""
import math
import random
from fractions import Fraction


def evaluate_rankings(qrels, ranked, k):
    """Duplicates after first occurrence count as nonrelevant; ties retain input order."""
    if k < 1:
        raise ValueError("k must be positive")
    relevant = {key for key, grade in qrels.items() if grade > 0}
    seen = set()
    gains = []
    hits = 0
    first = None
    for rank, item in enumerate(ranked[:k], 1):
        hit = item in relevant and item not in seen
        seen.add(item)
        if hit:
            hits += 1
            if first is None:
                first = rank
        gains.append((2 ** qrels[item] - 1) / math.log2(rank + 1) if hit else 0.0)
    ideal = sorted((2 ** grade - 1 for grade in qrels.values() if grade > 0), reverse=True)[:k]
    idcg = sum(gain / math.log2(rank + 1) for rank, gain in enumerate(ideal, 1))
    return {"precision": hits / k, "recall": hits / len(relevant) if relevant else 0.0,
            "ndcg": sum(gains) / idcg if idcg else 0.0, "mrr": 1 / first if first else 0.0}


def percentile(values, p):
    if not values:
        raise ValueError("values must be nonempty")
    p = Fraction(str(p))
    if not 0 <= p <= 100:
        raise ValueError("p must be between 0 and 100")
    ordered = sorted(values)
    rank = max(1, (p.numerator * len(ordered) + p.denominator * 100 - 1) // (p.denominator * 100))
    return ordered[rank - 1]


def _linear_percentile(values, p):
    ordered = sorted(values)
    pos = (len(ordered) - 1) * p / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def paired_bootstrap_interval(baseline, candidate, seed, resamples=10000, confidence=0.95):
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise TypeError("paired inputs must be ID-to-value maps")
    ids = sorted(baseline)
    if not ids or ids != sorted(candidate) or set(ids) != set(candidate):
        raise ValueError("paired maps must have the same nonempty IDs")
    confidence = Fraction(str(confidence))
    if resamples < 1 or not 0 < confidence < 1:
        raise ValueError("invalid bootstrap parameters")
    diffs = [candidate[item] - baseline[item] for item in ids]
    rng = random.Random(seed)
    n = len(diffs)
    means = [sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples)]
    tail = (1 - confidence) / 2
    return [_linear_percentile(means, float(tail * 100)), _linear_percentile(means, float((1 - tail) * 100))]


def score_faithfulness(case):
    supported = unsupported = uncheckable = 0
    permitted_citations = set(case["permitted_citations"])
    permitted_spans = set(case["permitted_spans"])
    for claim in case["claims"]:
        if claim["number"] is not None and claim["number"] != claim["supported_number"]:
            unsupported += 1
        elif claim["citation"] is not None and (claim["citation"] not in permitted_citations or claim["span"] not in permitted_spans):
            unsupported += 1
        elif claim["number"] is None and claim["citation"] is None:
            uncheckable += 1
        else:
            supported += 1
    false_abstention = bool(case.get("refusal") and case.get("answerable", True))
    return {"supported": supported, "unsupported": unsupported, "uncheckable": uncheckable,
            "false_abstention": false_abstention,
            "faithful": unsupported == 0 and uncheckable == 0 and not false_abstention}
