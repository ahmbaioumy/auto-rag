"""UNTESTED: frozen G7 oracle vectors checked by an independent stdlib oracle."""
import json
from pathlib import Path

from autorag.testsupport.g7_oracle import (
    evaluate_rankings, percentile, paired_bootstrap_interval, score_faithfulness,
)


ROOT = Path(__file__).parent / "fixtures" / "g7"


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def test_metrics_vectors_match_hand_values():
    doc = load("metrics.json")
    for case in doc["cases"]:
        got = evaluate_rankings(case["qrels"], case["ranked"], case["k"])
        for key, value in case["expected"].items():
            assert abs(got[key] - value) < 1e-5, (case["id"], key, got[key], value)
    sample = doc["percentile_sample"]
    for p in (50, 90, 95, 99):
        assert percentile(sample["values"], p) == sample["expected"][f"p{p}"]
    unsorted = doc["unsorted_percentile_case"]
    assert percentile(unsorted["values"], unsorted["percentile"]) == unsorted["expected_value"]
    for case in doc["timeout_percentile_cases"]:
        rank = (case["percentile"] * len(case["sorted_values"]) + 99) // 100
        value = case["sorted_values"][max(1, rank) - 1]
        assert rank == case["expected_rank"]
        assert value == case["expected_value"]
        assert ("PASS" if value != "timeout" and value <= case["budget_seconds"] else "FAIL") == case["expected_result"]


def test_paired_bootstrap_vector():
    case = load("bootstrap.json")
    for vector in case["cases"]:
        interval = paired_bootstrap_interval(vector["baseline"], vector["candidate"], vector["seed"], vector["resamples"], vector["confidence"])
        assert all(abs(actual - expected) < 1e-12 for actual, expected in zip(interval, vector["expected_interval"])), vector["id"]
        alternatives = vector.get("must_not_match", [])
        for alternative in alternatives:
            assert any(abs(actual - wrong) >= 1e-12 for actual, wrong in zip(vector["expected_interval"], alternative["interval"])), (vector["id"], alternative["rule"])
        assert len({tuple(alternative["interval"]) for alternative in alternatives}) == len(alternatives)


def test_faithfulness_vectors():
    for case in load("faithfulness.json")["cases"]:
        assert score_faithfulness(case) == case["expected"]
