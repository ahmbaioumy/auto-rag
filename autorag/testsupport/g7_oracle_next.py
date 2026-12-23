"""UNTESTED stdlib-only reference rules for the G7 next fixture slice."""
import hashlib
import json
import math
import random
from fractions import Fraction


def nearest_rank(values, percentile):
    if not values:
        raise ValueError("values must be nonempty")
    vals = [float("inf") if value == "timeout" else value for value in values]
    if any(isinstance(value, float) and (math.isnan(value) or value == -math.inf) for value in vals):
        raise ValueError("NaN and negative infinity are invalid")
    p = Fraction(str(percentile))
    if not 0 <= p <= 100:
        raise ValueError("percentile out of range")
    ordered = sorted(vals)
    rank = max(1, (p.numerator * len(ordered) + 100 * p.denominator - 1) // (100 * p.denominator))
    value = ordered[rank - 1]
    return {"rank": rank, "value": "timeout" if value == math.inf else value}


def ordering_result(relevant_id, distractors, position, limit, excluded_ids=()):
    if position not in ("first", "middle", "last"):
        raise ValueError("unknown position")
    excluded = set(excluded_ids)
    items = [item for item in distractors if item not in excluded]
    include_relevant = relevant_id not in excluded
    index = {"first": 0, "middle": len(items) // 2, "last": len(items)}[position]
    if include_relevant:
        items.insert(index, relevant_id)
    included = include_relevant and relevant_id in items[:limit]
    return {"order": items, "selected": items[:limit], "answer": "Fictional value 42 units." if included else None,
            "citations": [relevant_id] if included else [],
            "truncated": len(items) > limit}


def safe_timing_event(event):
    allowed = ("request_id", "outcome", "message_code", "total_ms", "config_fingerprint")
    return {key: event[key] for key in allowed if key in event}


def manifest_check(data, expected_sha256):
    return hashlib.sha256(data).hexdigest() == expected_sha256


def route_sample_manifest(ids_by_route):
    if set(ids_by_route) != {"metric_sql", "identifier", "text", "mixed", "refusal"}:
        raise ValueError("sample must have the five frozen routes")
    if any(len(ids) != 10 for ids in ids_by_route.values()):
        raise ValueError("sample requires ten IDs per route")
    all_ids = [item for route in sorted(ids_by_route) for item in ids_by_route[route]]
    if len(all_ids) != len(set(all_ids)):
        raise ValueError("sample IDs must be unique")
    payload = json.dumps(ids_by_route, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"total": len(all_ids), "counts_by_route": {route: len(ids_by_route[route]) for route in sorted(ids_by_route)},
            "sha256": hashlib.sha256(payload).hexdigest()}


def paired_bootstrap(baseline, candidate, seed, resamples, confidence):
    if not baseline or set(baseline) != set(candidate):
        raise ValueError("paired maps must have identical nonempty IDs")
    if resamples < 1 or not 0 < confidence < 1:
        raise ValueError("invalid bootstrap settings")
    ids = sorted(baseline)
    differences = [candidate[item] - baseline[item] for item in ids]
    rng = random.Random(seed)
    n = len(ids)
    means = [sum(differences[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples)]
    ordered = sorted(means)
    tail = (1 - confidence) / 2
    def linear(p):
        position = (len(ordered) - 1) * p
        low, high = math.floor(position), math.ceil(position)
        return ordered[low] + (ordered[high] - ordered[low]) * (position - low)
    return {"mean_difference": sum(differences) / n,
            "interval": [linear(tail), linear(1 - tail)]}


def gate_result(case):
    kind = case["kind"]
    if kind == "recall":
        measured = 100 * case["hits"] / case["questions"]
        status = "FAIL" if case["configured_min_pct"] < 85 else ("PASS" if measured >= 85 else "HOLD")
        return {"measured_pct": measured, "status": status}
    if kind == "faithfulness":
        denominator = case["supported"] + case["unsupported"] + case["uncheckable"]
        measured = 100 * case["supported"] / denominator if denominator else 0.0
        status = "FAIL" if case["configured_min_pct"] < 95 else "PASS"
        if status == "PASS" and (measured < 95 or case.get("false_abstention", False) or case.get("wrong_number", False)):
            status = "HOLD"
        return {"measured_pct": measured, "status": status}
    if kind == "report_only":
        return {"precision": case["precision"], "mrr": case["mrr"], "status": "PASS" if case["recall_pct"] >= 85 and case["faithfulness_pct"] >= 95 and not case["wrong_number"] else "HOLD"}
    if kind == "worst_repeat":
        score = min(case["repeat_scores_pct"])
        return {"gate_pct": score, "status": "PASS" if score >= 95 else "HOLD"}
    if kind == "deadline":
        return {"status": "FAIL" if case["open_seconds"] > case["budget_seconds"] else "PASS"}
    if kind == "failure_rate":
        rate = 100 * case["failures_and_timeouts"] / case["requests"]
        return {"rate_pct": rate, "status": "HOLD" if rate > case["target_pct"] else "PASS"}
    raise ValueError("unknown gate vector kind")


def composite_identity(records):
    keys = [tuple(row[key] for key in ("run", "variant", "repeat", "stratum", "concurrency", "question_id")) for row in records]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate composite identity")
    return {"accepted": len(records), "partitions": len({key[:5] for key in keys})}


def timeout_pair_summary(pairs):
    left = [pair["left"] for pair in pairs]
    right = [pair["right"] for pair in pairs]
    left_timeouts = sum(value == "timeout" for value in left)
    right_timeouts = sum(value == "timeout" for value in right)
    return {"bootstrap_pairs": sum(a != "timeout" and b != "timeout" for a, b in zip(left, right)),
            "excluded_pairs": sum(a == "timeout" or b == "timeout" for a, b in zip(left, right)),
            "left_timeouts": left_timeouts, "right_timeouts": right_timeouts,
            "both_timeouts": sum(a == "timeout" and b == "timeout" for a, b in zip(left, right)),
            "left_p50": nearest_rank(left, 50)["value"], "left_p95": nearest_rank(left, 95)["value"],
            "right_p50": nearest_rank(right, 50)["value"], "right_p95": nearest_rank(right, 95)["value"]}


def visible_only_result(visible, hidden, limit):
    del hidden  # hidden corpus data cannot affect any returned value
    ordered = sorted(visible, key=lambda row: (-row["score"], row["piece_id"]))
    selected = ordered[:limit]
    return {"results": [row["piece_id"] for row in selected], "order": [row["piece_id"] for row in ordered],
            "count": len(ordered), "limit_cut": len(ordered) > limit,
            "messages": ["Results shown from authorized fictional pieces."]}
