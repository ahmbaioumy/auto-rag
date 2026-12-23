"""UNTESTED contract checks for the isolated G7 next fixture set."""
import hashlib
import json
from pathlib import Path

import pytest

from autorag.testsupport.g7_oracle_next import (
    composite_identity, gate_result, manifest_check, nearest_rank, ordering_result,
    paired_bootstrap, route_sample_manifest, safe_timing_event, timeout_pair_summary, visible_only_result,
)


ROOT = Path(__file__).parent / "fixtures" / "g7" / "next"


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def test_ordering_vectors():
    for case in load("ordering.json")["cases"]:
        result = ordering_result(case["relevant_id"], case["distractors"], case["position"], case["limit"], case["hidden_ids"])
        assert result == case["expected"]
        assert not set(case["hidden_ids"]) & set(result["order"])
    assert load("ordering.json")["cases"][-1]["expected"]["citations"] == []


def test_timing_canary_is_removed():
    doc = load("timing_canary.json")
    safe = safe_timing_event(doc["event"])
    assert safe == doc["expected"]
    serialized = json.dumps(safe)
    assert all(canary not in serialized for canary in doc["canary_values"])


def test_manifest_and_byte_flip():
    doc = load("manifest_byte_flip.json")
    original = bytes(doc["packet_bytes"])
    flipped = bytearray(original)
    flipped[doc["flip_index"]] ^= 1
    assert manifest_check(original, doc["expected_sha256"]) is doc["expected_original_valid"]
    assert manifest_check(bytes(flipped), doc["expected_sha256"]) is doc["expected_flipped_valid"]


def test_gate_vectors_match_expected_values():
    doc = load("gate_vectors.json")
    for case in doc["cases"]:
        assert gate_result(case) == case["expected"], case["id"]
    for case in doc["paired_bootstrap_cases"]:
        if case["id"] == "mismatched-question-ids":
            with pytest.raises(ValueError, match="identical nonempty IDs"):
                paired_bootstrap(case["baseline"], case["candidate"], case["seed"], case["resamples"], case["confidence"])
        else:
            result = paired_bootstrap(case["baseline"], case["candidate"], case["seed"], case["resamples"], case["confidence"])
            assert result == case["expected"]
            assert paired_bootstrap(case["baseline"], case["candidate"], case["seed"], case["resamples"], case["confidence"]) == result
    sample = route_sample_manifest(doc["sample_manifest"]["ids_by_route"])
    assert sample == doc["sample_manifest"]["expected"]


def test_composite_identity_accepts_three_repeats_and_refuses_duplicate():
    doc = load("composite_identity.json")
    assert composite_identity(doc["valid_records"]) == doc["expected_valid"]
    with pytest.raises(ValueError, match="duplicate composite identity"):
        composite_identity(doc["duplicate_records"])


def test_timeout_pairs_are_counted_not_bootstrapped():
    for case in load("timeout_pairs.json")["cases"]:
        assert timeout_pair_summary(case["pairs"]) == case["expected"], case["id"]
        assert case["expected"]["excluded_pairs"] > 0


def test_hidden_only_perturbations_do_not_change_visible_results():
    doc = load("hidden_only.json")
    outputs = []
    for case in doc["cases"]:
        result = visible_only_result(case["visible"], case["hidden"], doc["limit"])
        assert result == case["expected"], case["id"]
        outputs.append(result)
    assert all(result == outputs[0] for result in outputs)
    control = doc["visible_change_control"]
    changed = visible_only_result(control["visible"], control["hidden"], doc["limit"])
    assert changed == control["expected"]
    assert changed != outputs[0]


def test_nearest_rank_uses_exact_rank_and_timeout_is_last():
    assert nearest_rank([10, 1, 9, 2, 8, 3, 7, 4, 6, 5], 50) == {"rank": 5, "value": 5}
    assert nearest_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, "timeout"], 95) == {"rank": 10, "value": "timeout"}
    with pytest.raises(ValueError):
        nearest_rank([1, float("nan")], 50)


def test_manifest_file_hashes_all_fixture_json():
    manifest = ROOT / "SHA256SUMS.txt"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# SHA-256 frozen fixture hashes (UNTESTED)"
    listed = {}
    for line in lines[1:]:
        digest, name = line.split("  ", 1)
        listed[name] = digest
    json_files = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in ROOT.glob("*.json")}
    assert listed == json_files
