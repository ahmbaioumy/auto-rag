from __future__ import annotations

import datetime as dt
import unittest
from decimal import Decimal

from autorag.engine.live_contract import LiveCoverage, LiveRead, LiveRequest, LiveResult, RefusalCode


class LiveContractTests(unittest.TestCase):
    def test_result_keeps_source_read_interval_coverage_and_map_version(self) -> None:
        read = LiveRead("db-a", dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc),
                        dt.datetime(2026, 12, 1, 0, 0, 2, tzinfo=dt.timezone.utc), "snapshot", "rev-1")
        coverage = LiveCoverage(("2026-01",), (), True)
        result = LiveResult(Decimal("12.30"), "kg", 2, (read,), coverage, "map-7", "Live values can move during separate database reads.")
        self.assertEqual(result.value, Decimal("12.30"))
        self.assertEqual(result.reads, (read,))
        self.assertTrue(result.coverage.complete)
        self.assertEqual(result.map_version, "map-7")

    def test_request_requires_plan_map_identity_and_limits(self) -> None:
        request = LiveRequest({"shape": "sum"}, object(), "confirm", "actor", "rights", ("amount",), ("table-a",), True,
                              30.0, 1000, 100000, 100, 1000, 0.1, object())
        self.assertEqual(request.required_columns, ("amount",))
        with self.assertRaises(ValueError):
            LiveRequest({}, object(), "confirm", "actor", "rights", (), (), True, 0.0, 1, 1, 1, 1, 0.1, object())

    def test_refusal_codes_are_closed(self) -> None:
        self.assertEqual(RefusalCode.CONSISTENCY_UNAVAILABLE.value, "CONSISTENCY_UNAVAILABLE")
        with self.assertRaises(ValueError):
            RefusalCode("SOMETHING_NEW")


if __name__ == "__main__":
    unittest.main()
