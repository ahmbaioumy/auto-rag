"""Meaning ranker process contract, timeout handling, and local model smoke test."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from autorag.engine import meaning_ranker
from autorag.engine import plan_way
from autorag.engine import question_plan


class _Worker:
    def __init__(self, reply: str = "") -> None:
        self.reply = reply
        self.written: list[str] = []
        self.closed = False
        self.timeout: float | None = None

    def write_line(self, text: str) -> None:
        self.written.append(text)

    def read_line(self, *, timeout_sec: float) -> str:
        self.timeout = timeout_sec
        return self.reply

    def teardown(self) -> dict[str, object]:
        self.closed = True
        return {}


class MeaningRankerProtocolTests(unittest.TestCase):
    def test_trusted_manifest_matches_configured_pins_and_package_size(self) -> None:
        service = meaning_ranker.ConfigService()
        manifest_path = meaning_ranker._REPO_ROOT / meaning_ranker._value(service, "manifest_path")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        pins = service.engine_setting("meaning_ranker", "model_pins")
        sizes = service.engine_setting("meaning_ranker", "model_file_sizes")
        self.assertEqual({name: item["sha256"] for name, item in manifest["files"].items()}, pins)
        self.assertEqual({name: item["size"] for name, item in manifest["files"].items()}, sizes)
        self.assertEqual(manifest["dimension"], meaning_ranker._value(service, "model_dimension"))
        package_size = meaning_ranker._value(service, "package_size_bytes")
        self.assertEqual(sum(sizes.values()), package_size)

    def test_build_prepare_sends_texts_once_without_question(self) -> None:
        worker = _Worker(json.dumps({"prepared": 2}))
        ranker = meaning_ranker.MeaningRanker(worker_factory=lambda: worker, timeout_sec=0.4)

        ranker.prepare(["Order value", "Customer count"])

        self.assertEqual(json.loads(worker.written[0]), {"prepare_texts": ["Order value", "Customer count"]})

    def test_rank_sends_question_and_only_the_supplied_visible_texts(self) -> None:
        worker = _Worker(json.dumps({"scores": [[0.25, 0.75]]}))
        ranker = meaning_ranker.MeaningRanker(worker_factory=lambda: worker, timeout_sec=0.4)

        scores = ranker.rank("How much did customers spend?", ["Customer count", "Order value"])

        self.assertEqual(scores, [0.25, 0.75])
        self.assertEqual(json.loads(worker.written[0]), {
            "questions": ["How much did customers spend?"],
            "texts": ["Customer count", "Order value"],
        })
        self.assertEqual(worker.timeout, 0.4)

    def test_invalid_response_closes_worker_and_reports_unavailable(self) -> None:
        worker = _Worker(json.dumps({"scores": [[math.nan]]}))
        ranker = meaning_ranker.MeaningRanker(worker_factory=lambda: worker, timeout_sec=0.4)

        with self.assertRaises(meaning_ranker.MeaningUnavailable):
            ranker.rank("question", ["visible text"])

        self.assertTrue(worker.closed)

    def test_timeout_closes_worker_and_allows_fallback(self) -> None:
        class TimedOut(_Worker):
            def read_line(self, *, timeout_sec: float) -> str:
                raise TimeoutError("timed out")

        worker = TimedOut()
        ranker = meaning_ranker.MeaningRanker(worker_factory=lambda: worker, timeout_sec=0.4)

        with self.assertRaises(meaning_ranker.MeaningUnavailable):
            ranker.rank("question", ["visible text"])

        self.assertTrue(worker.closed)

    def test_one_failure_restarts_worker_in_background(self) -> None:
        class TimedOut(_Worker):
            def read_line(self, *, timeout_sec: float) -> str:
                raise TimeoutError("timed out")

        restarted = threading.Event()
        made = []

        def factory():
            if made:
                restarted.set()
                return _Worker(json.dumps({"scores": [[0.8]]}))
            worker = TimedOut()
            made.append(worker)
            return worker

        ranker = meaning_ranker.MeaningRanker(worker_factory=factory, timeout_sec=0.4)
        with self.assertRaises(meaning_ranker.MeaningUnavailable):
            ranker.rank("revenue", ["Line amount"])
        self.assertTrue(restarted.wait(2.0))
        self.assertEqual(ranker.rank("revenue", ["Line amount"]), [0.8])
        ranker.close()


@unittest.skipUnless(os.name == "nt", "the model worker requires Windows AppContainer")
class RealMeaningModelTests(unittest.TestCase):
    def test_approved_snapshot_loads_and_ranks_without_runtime_network(self) -> None:
        """The test stages the approved snapshot; the AppContainer worker itself has no network capability."""
        service = meaning_ranker.ConfigService()
        temp_prefix = meaning_ranker._value(service, "test_temp_prefix")
        model_path = Path(tempfile.mkdtemp(prefix=temp_prefix, dir=meaning_ranker._REPO_ROOT))
        self.addCleanup(shutil.rmtree, model_path, ignore_errors=True)
        urls = service.engine_setting("meaning_ranker", "model_file_urls")
        timeout_sec = meaning_ranker._value(service, "test_download_timeout_sec")
        chunk_bytes = meaning_ranker._value(service, "test_download_chunk_bytes")
        pins = service.engine_setting("meaning_ranker", "model_pins")
        for filename, expected_hash in pins.items():
            target = model_path / filename
            with urllib.request.urlopen(urls[filename], timeout=timeout_sec) as response, target.open("wb") as output:
                digest = hashlib.sha256()
                while block := response.read(chunk_bytes):
                    digest.update(block)
                    output.write(block)
            self.assertEqual(digest.hexdigest(), expected_hash, filename)

        ranker = meaning_ranker.MeaningRanker(service=service, model_path=model_path)
        self.addCleanup(ranker.close)
        positive_pairs = [
            ("revenue", "amount earned from sales"), ("staff", "employees on payroll"),
            ("city", "place where a customer lives"), ("shipment", "delivery of an order"),
            ("invoice", "bill sent to a buyer"), ("refund", "money returned to a customer"),
            ("quantity", "number of units sold"), ("supplier", "vendor providing goods"),
            ("profit", "earnings after costs"), ("buyer", "customer who purchased"),
            ("salary", "employee compensation"), ("warehouse", "place where stock is stored"),
        ]
        ranker.prepare([related for _, related in positive_pairs])
        for query, related in positive_pairs:
            scores = ranker.rank(query, [related, "number of rainstorms in the Pacific Ocean"])
            self.assertGreater(scores[0], scores[1], query)
        # the model finds something similar for every word ("before" scores above the minimum): these are kept out by the
        # app, which never asks the model about a condition word, a number or a stored value
        words = question_plan.words_of_the_app()
        for query in ("not", "2024", "before", "more", "Dubai", "late", "under", "between"):
            self.assertEqual(plan_way.terms_of(query, words, ["Dubai"]), [], query)


if __name__ == "__main__":
    unittest.main()
