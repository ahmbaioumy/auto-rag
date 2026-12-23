"""Tests for autorag.engine.g7_metrics against frozen G7 fixtures (UNTESTED)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from fractions import Fraction
import tempfile
import unittest
from pathlib import Path

from autorag.engine import g7_metrics

_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "g7"
_SHA256_FILE = _FIXTURES_DIR / "SHA256SUMS.txt"


_HEADER_LINES = frozenset(
    {
        "SHA-256 frozen fixture hashes (UNTESTED)",
        "# SHA-256 frozen fixture hashes (UNTESTED)",
    }
)
_HASH_LINE = re.compile(r"^([0-9A-Fa-f]{64})\s+(\S.*)$")
_REQUIRED_FIXTURES = ("metrics.json", "bootstrap.json", "faithfulness.json")


def _parse_sha256sums(sums_path: Path) -> dict[str, str]:
    """Parse '<64 hex><whitespace><filename>' lines; only the one known header is allowed."""
    if not sums_path.is_file():
        raise AssertionError(f"Missing fixture checksum file: {sums_path}")
    entries: dict[str, str] = {}
    for raw_line in sums_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line in _HEADER_LINES:
            continue
        match = _HASH_LINE.match(line)
        if match is None:
            raise AssertionError(f"Malformed SHA256SUMS line: {raw_line!r}")
        entries[match.group(2).strip()] = match.group(1).lower()
    if not entries:
        raise AssertionError(f"No checksum entries found in {sums_path}")
    return entries


def _verify_fixture_hashes(fixtures_dir: Path) -> None:
    """Fail loudly if any fixture listed in SHA256SUMS.txt is missing or altered."""
    sums_path = fixtures_dir / "SHA256SUMS.txt"
    expected = _parse_sha256sums(sums_path)
    for filename, expected_digest in sorted(expected.items()):
        target = fixtures_dir / filename
        if not target.is_file():
            raise AssertionError(f"Missing fixture file listed in SHA256SUMS.txt: {target}")
        actual_digest = hashlib.sha256(target.read_bytes()).hexdigest().lower()
        if actual_digest != expected_digest:
            raise AssertionError(
                f"SHA-256 mismatch for {filename}: expected {expected_digest}, got {actual_digest}"
            )
    missing = [name for name in _REQUIRED_FIXTURES if name not in expected]
    if missing:
        raise AssertionError(f"SHA256SUMS.txt does not list required fixtures: {missing}")


def _load_fixture(name: str) -> dict:
    return json.loads((_FIXTURES_DIR / name).read_text(encoding="utf-8"))


class TestG7FixtureIntegrity(unittest.TestCase):
    def test_frozen_fixture_sha256sums_match(self) -> None:
        _verify_fixture_hashes(_FIXTURES_DIR)

    def test_sha256_check_fails_loudly_on_tampered_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sample = tmp_dir / "metrics.json"
            sample.write_text('{"tampered": true}\n', encoding="utf-8")
            (tmp_dir / "SHA256SUMS.txt").write_text(
                "0" * 64 + "  metrics.json\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(AssertionError, "SHA-256 mismatch"):
                _verify_fixture_hashes(tmp_dir)


class TestG7HashParserNegatives(unittest.TestCase):
    def _write_sums(self, tmp_dir: Path, text: str, *, bom: bool = False) -> None:
        encoding = "utf-8-sig" if bom else "utf-8"
        (tmp_dir / "SHA256SUMS.txt").write_text(text, encoding=encoding)

    def _good_lines(self, tmp_dir: Path, names: tuple[str, ...]) -> str:
        lines = []
        for name in names:
            (tmp_dir / name).write_text("{}\n", encoding="utf-8")
            digest = hashlib.sha256((tmp_dir / name).read_bytes()).hexdigest()
            lines.append(f"{digest}  {name}\n")
        return "".join(lines)

    def test_malformed_line_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            body = self._good_lines(tmp_dir, _REQUIRED_FIXTURES)
            self._write_sums(tmp_dir, body + "not-a-hash-line metrics.json\n")
            with self.assertRaisesRegex(AssertionError, "Malformed"):
                _verify_fixture_hashes(tmp_dir)

    def test_unknown_comment_line_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            body = self._good_lines(tmp_dir, _REQUIRED_FIXTURES)
            self._write_sums(tmp_dir, "# some other comment\n" + body)
            with self.assertRaisesRegex(AssertionError, "Malformed"):
                _verify_fixture_hashes(tmp_dir)

    def test_listed_file_missing_on_disk_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            body = self._good_lines(tmp_dir, _REQUIRED_FIXTURES)
            (tmp_dir / _REQUIRED_FIXTURES[0]).unlink()
            self._write_sums(tmp_dir, body)
            with self.assertRaisesRegex(AssertionError, "Missing fixture file"):
                _verify_fixture_hashes(tmp_dir)

    def test_required_fixture_not_listed_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            body = self._good_lines(tmp_dir, _REQUIRED_FIXTURES[1:])
            self._write_sums(tmp_dir, body)
            with self.assertRaisesRegex(AssertionError, "required fixtures"):
                _verify_fixture_hashes(tmp_dir)

    def test_bom_and_known_header_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            body = self._good_lines(tmp_dir, _REQUIRED_FIXTURES)
            header = sorted(_HEADER_LINES)[0]
            self._write_sums(tmp_dir, header + "\n" + body, bom=True)
            _verify_fixture_hashes(tmp_dir)


class TestG7MetricsAgainstFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _verify_fixture_hashes(_FIXTURES_DIR)
        cls.metrics_fixture = _load_fixture("metrics.json")
        cls.bootstrap_fixture = _load_fixture("bootstrap.json")

    def test_retrieval_metric_cases(self) -> None:
        for case in self.metrics_fixture["cases"]:
            with self.subTest(case=case["id"]):
                qrels = case["qrels"]
                ranked = case["ranked"]
                k = case["k"]
                expected = case["expected"]

                self.assertAlmostEqual(
                    g7_metrics.precision_at_k(qrels, ranked, k),
                    expected["precision"],
                    delta=1e-9,
                )
                self.assertAlmostEqual(
                    g7_metrics.recall_at_k(qrels, ranked, k),
                    expected["recall"],
                    delta=1e-9,
                )
                self.assertAlmostEqual(
                    g7_metrics.ndcg_at_k(qrels, ranked, k),
                    expected["ndcg"],
                    delta=1e-9,
                )
                self.assertAlmostEqual(
                    g7_metrics.mrr_at_k(qrels, ranked, k),
                    expected["mrr"],
                    delta=1e-9,
                )

    def test_percentile_sample_fixture(self) -> None:
        sample = self.metrics_fixture["percentile_sample"]
        values = sample["values"]
        expected = sample["expected"]
        self.assertEqual(expected, {"p50": 5, "p90": 9, "p95": 10, "p99": 10})
        for key, pct in (("p50", 50), ("p90", 90), ("p95", 95), ("p99", 99)):
            with self.subTest(percentile=key):
                self.assertEqual(
                    g7_metrics.percentile(values, pct),
                    float(expected[key]),
                )

    def test_timeout_percentile_cases_fixture(self) -> None:
        for case in self.metrics_fixture["timeout_percentile_cases"]:
            with self.subTest(case=case["id"]):
                numeric_values = [
                    math.inf if item == "timeout" else float(item)
                    for item in case["sorted_values"]
                ]
                got = g7_metrics.percentile(numeric_values, case["percentile"])
                expected_val = (
                    math.inf
                    if case["expected_value"] == "timeout"
                    else float(case["expected_value"])
                )
                self.assertEqual(got, expected_val)
                outcome = "PASS" if got <= float(case["budget_seconds"]) else "FAIL"
                self.assertEqual(outcome, case["expected_result"])

    def test_percentile_unsorted_fixture_case(self) -> None:
        case = self.metrics_fixture["unsorted_percentile_case"]
        self.assertEqual(
            g7_metrics.percentile(case["values"], case["percentile"]),
            float(case["expected_value"]),
        )
        self.assertEqual(
            sorted(case["values"])[case["expected_rank"] - 1],
            case["expected_value"],
        )

    def test_paired_bootstrap_every_fixture_case(self) -> None:
        cases = self.bootstrap_fixture["cases"]
        self.assertGreaterEqual(len({case["seed"] for case in cases}), 2)
        for case in cases:
            with self.subTest(case=case["id"]):
                res = g7_metrics.paired_bootstrap(
                    case["baseline"],
                    case["candidate"],
                    seed=case["seed"],
                    resamples=case["resamples"],
                    confidence=case["confidence"],
                )
                exp_low, exp_high = case["expected_interval"]
                exact_diffs = [
                    Fraction(repr(case["candidate"][i])) - Fraction(repr(case["baseline"][i]))
                    for i in case["baseline"]
                ]
                exact_mean = sum(exact_diffs) / len(exact_diffs)
                self.assertAlmostEqual(res.mean_diff, float(exact_mean), delta=1e-9)
                self.assertAlmostEqual(res.lower, exp_low, delta=1e-9)
                self.assertAlmostEqual(res.upper, exp_high, delta=1e-9)
                self.assertEqual(res.seed, case["seed"])
                self.assertEqual(res.resamples, case["resamples"])
                self.assertEqual(res.confidence, case["confidence"])
                for banned in case.get("must_not_match", []):
                    with self.subTest(case=case["id"], rule=banned["rule"]):
                        got = [res.lower, res.upper]
                        self.assertFalse(
                            all(
                                abs(g - w) <= 1e-9
                                for g, w in zip(got, banned["interval"])
                            ),
                            banned["rule"],
                        )

    def test_nonflat_fixture_case_present_with_alternatives(self) -> None:
        cases = [
            c for c in self.bootstrap_fixture["cases"] if c.get("must_not_match")
        ]
        self.assertGreaterEqual(len(cases), 1)

    def test_paired_bootstrap_seed_changes_varied_interval(self) -> None:
        varied = [c for c in self.bootstrap_fixture["cases"] if c["id"].startswith("varied")]
        self.assertGreaterEqual(len(varied), 2)
        self.assertNotEqual(varied[0]["expected_interval"], varied[1]["expected_interval"])


class TestG7MetricsEdgeCases(unittest.TestCase):
    def test_k_larger_than_ranked_list_treats_missing_as_nonrelevant(self) -> None:
        qrels = {"A": 1}
        ranked = ["A"]
        self.assertAlmostEqual(g7_metrics.precision_at_k(qrels, ranked, 4), 0.25, delta=1e-9)
        self.assertAlmostEqual(g7_metrics.recall_at_k(qrels, ranked, 4), 1.0, delta=1e-9)
        self.assertAlmostEqual(g7_metrics.ndcg_at_k(qrels, ranked, 4), 1.0, delta=1e-9)
        self.assertAlmostEqual(g7_metrics.mrr_at_k(qrels, ranked, 4), 1.0, delta=1e-9)

    def test_duplicate_ids_counted_once_at_first_rank(self) -> None:
        qrels = {"A": 1, "B": 1}
        ranked = ["A", "A", "B"]
        self.assertAlmostEqual(g7_metrics.precision_at_k(qrels, ranked, 2), 0.5, delta=1e-9)
        self.assertAlmostEqual(g7_metrics.recall_at_k(qrels, ranked, 2), 0.5, delta=1e-9)
        self.assertAlmostEqual(g7_metrics.precision_at_k(qrels, ranked, 3), 2.0 / 3.0, delta=1e-9)
        self.assertAlmostEqual(g7_metrics.recall_at_k(qrels, ranked, 3), 1.0, delta=1e-9)

    def test_non_positive_qrels_are_not_relevant(self) -> None:
        qrels = {"A": 0, "B": -1}
        ranked = ["A", "B"]
        self.assertEqual(g7_metrics.precision_at_k(qrels, ranked, 2), 0.0)
        self.assertEqual(g7_metrics.recall_at_k(qrels, ranked, 2), 0.0)
        self.assertEqual(g7_metrics.ndcg_at_k(qrels, ranked, 2), 0.0)
        self.assertEqual(g7_metrics.mrr_at_k(qrels, ranked, 2), 0.0)

    def test_invalid_k_raises(self) -> None:
        for bad_k in (0, -1):
            with self.subTest(k=bad_k):
                with self.assertRaises(ValueError):
                    g7_metrics.precision_at_k({"A": 1}, ["A"], bad_k)
                with self.assertRaises(ValueError):
                    g7_metrics.recall_at_k({"A": 1}, ["A"], bad_k)
                with self.assertRaises(ValueError):
                    g7_metrics.ndcg_at_k({"A": 1}, ["A"], bad_k)
                with self.assertRaises(ValueError):
                    g7_metrics.mrr_at_k({"A": 1}, ["A"], bad_k)

    def test_mrr_at_k_ignores_hits_beyond_k(self) -> None:
        qrels = {"C": 1}
        ranked = ["A", "B", "C"]
        self.assertEqual(g7_metrics.mrr_at_k(qrels, ranked, 2), 0.0)
        self.assertAlmostEqual(g7_metrics.mrr_at_k(qrels, ranked, 3), 1 / 3, delta=1e-9)

    def test_percentile_edge_cases(self) -> None:
        self.assertEqual(g7_metrics.percentile([7.0], 50), 7.0)
        self.assertEqual(g7_metrics.percentile([10, 2, 6], 50), 6.0)
        self.assertEqual(g7_metrics.percentile([1, 2, 3, 4], 0), 1.0)
        # Exact Fraction rank avoids IEEE-754 float drift (e.g. 0.14 * 100 > 14.0).
        hundred = list(range(1, 101))
        self.assertEqual(g7_metrics.percentile(hundred, 14), 14.0)
        self.assertEqual(g7_metrics.percentile(hundred, 29), 29.0)
        self.assertEqual(g7_metrics.percentile(hundred, 57), 57.0)
        with self.assertRaises(ValueError):
            g7_metrics.percentile([], 50)
        with self.assertRaises(ValueError):
            g7_metrics.percentile([1, 2], -1)
        with self.assertRaises(ValueError):
            g7_metrics.percentile([1, 2], 101)

    def test_percentile_refuses_nan_and_negative_inf_but_allows_inf_timeout(self) -> None:
        with self.assertRaises(ValueError):
            g7_metrics.percentile([1.0, math.nan, 3.0], 50)
        with self.assertRaises(ValueError):
            g7_metrics.percentile([1.0, -math.inf, 3.0], 50)
        self.assertEqual(g7_metrics.percentile([1.0, math.inf], 100), math.inf)

    def test_bootstrap_linear_percentile_is_separate_from_nearest_rank(self) -> None:
        values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
        self.assertEqual(g7_metrics.percentile(values, 95), 10.0)
        self.assertAlmostEqual(
            g7_metrics._bootstrap_linear_percentile(values, Fraction(str(0.95))),
            9.55,
            delta=1e-9,
        )

    def test_paired_bootstrap_determinism_zero_diff_and_validation(self) -> None:
        ids = ["q1", "q2", "q3", "q4", "q5"]
        base = dict(zip(ids, [0.2, 0.5, 0.1, 0.9, 0.4]))
        cand = dict(zip(ids, [0.3, 0.4, 0.2, 0.9, 0.6]))
        conf = 0.95
        r1 = g7_metrics.paired_bootstrap(base, cand, seed=42, resamples=500, confidence=conf)
        r2 = g7_metrics.paired_bootstrap(base, cand, seed=42, resamples=500, confidence=conf)
        self.assertEqual(r1, r2)

        zero = g7_metrics.paired_bootstrap(base, base, seed=17, resamples=200, confidence=conf)
        self.assertEqual(zero.mean_diff, 0.0)
        self.assertEqual(zero.lower, 0.0)
        self.assertEqual(zero.upper, 0.0)

        one = {"q1": 0.1}
        two = {"q1": 0.2}
        with self.assertRaises(ValueError):
            g7_metrics.paired_bootstrap({}, {}, seed=1, resamples=10, confidence=conf)
        with self.assertRaises(ValueError):
            g7_metrics.paired_bootstrap(one, two, seed=1, resamples=0, confidence=conf)

    def test_paired_bootstrap_refuses_bad_confidence(self) -> None:
        one = {"q1": 0.1}
        two = {"q1": 0.2}
        for bad in (0, 1, -0.5, 1.5, 95, math.nan):
            with self.subTest(confidence=bad):
                with self.assertRaises(ValueError):
                    g7_metrics.paired_bootstrap(one, two, seed=1, resamples=10, confidence=bad)

    def test_paired_bootstrap_refuses_mismatched_ids_with_counts(self) -> None:
        base = {"a": 0.0, "b": 0.0, "c": 0.0}
        cand = {"a": 1.0, "d": 1.0}
        with self.assertRaises(ValueError) as ctx:
            g7_metrics.paired_bootstrap(base, cand, seed=1, resamples=10, confidence=0.5)
        message = str(ctx.exception)
        self.assertIn("missing_in_candidate=" + str(len({"b", "c"})), message)
        self.assertIn("extra_in_candidate=" + str(len({"d"})), message)

    def test_paired_bootstrap_refuses_nan_and_inf_values(self) -> None:
        for bad in (math.nan, math.inf):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    g7_metrics.paired_bootstrap(
                        {"a": 0.0}, {"a": bad}, seed=1, resamples=10, confidence=0.5
                    )
                with self.assertRaises(ValueError):
                    g7_metrics.paired_bootstrap(
                        {"a": bad}, {"a": 0.0}, seed=1, resamples=10, confidence=0.5
                    )


if __name__ == "__main__":
    unittest.main()
