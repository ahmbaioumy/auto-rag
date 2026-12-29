from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace

from autorag.engine.live_contract import LiveRequest, LiveRefusal, RefusalCode
from autorag.engine.live_execute import ServerStatementGate, execute_many, execute_one, merge_partial_results


class LiveExecuteTests(unittest.TestCase):
    def _request(self) -> LiveRequest:
        return LiveRequest({"shape": "count"}, object(), "confirmed", "actor", "rights", ("id",), ("m",), False,
                           2.0, 100, 10000, 10, 100, 0.1, threading.Event())

    def test_one_statement_checks_before_and_before_release(self) -> None:
        seen: list[str] = []

        class Connector:
            def execute_query(self, sql, params, *, deadline):
                seen.append("statement")
                return [{"_value": 1, "_result_present": 1, "_issue_marker": 0}]

        rows = execute_one(self._request(), Connector(), "server", SimpleNamespace(sql="SELECT 1", parameters=()),
                           check_before=lambda _r: seen.append("before"),
                           check_before_release=lambda _r: seen.append("release"), cancelled=lambda: False,
                           deadline_seconds=2.0)
        self.assertEqual(rows, [{"_value": 1}])
        self.assertEqual(seen, ["before", "statement", "release"])

    def test_cancelled_request_releases_nothing(self) -> None:
        class Connector:
            def execute_query(self, sql, params, *, deadline):
                return [{"_value": 1, "_result_present": 1, "_issue_marker": 0}]

        with self.assertRaises(LiveRefusal) as caught:
            execute_one(self._request(), Connector(), "server", SimpleNamespace(sql="SELECT 1", parameters=()),
                        check_before=lambda _r: None, check_before_release=lambda _r: None,
                        cancelled=lambda: True, deadline_seconds=2.0)
        self.assertEqual(caught.exception.code, RefusalCode.CANCELLED)

    def test_conversion_diagnostic_refuses_the_number(self) -> None:
        class Connector:
            def execute_query(self, sql, params, *, deadline):
                return [{"_value": 7, "_bad_amount": 1, "_result_present": 1}]

        with self.assertRaises(LiveRefusal) as caught:
            execute_one(self._request(), Connector(), "server", SimpleNamespace(sql="SELECT", parameters=(), diagnostics=("_bad_amount",)),
                        check_before=lambda _r: None, check_before_release=lambda _r: None,
                        cancelled=lambda: False, deadline_seconds=2.0)
        self.assertEqual(caught.exception.code, RefusalCode.CONVERSION_FAILED)

    def test_gate_serializes_same_server(self) -> None:
        gate = ServerStatementGate()
        first = gate.acquire("server", 2.0, 0.1, lambda: False)
        result: list[bool] = []
        thread = threading.Thread(target=lambda: result.append(gate.acquire("server", 2.0, 0.1, lambda: False).locked()))
        thread.start()
        first.release()
        thread.join()
        self.assertEqual(result, [True])

    def test_partial_grouped_sums_join_by_dimensions(self) -> None:
        merged = merge_partial_results(
            (({"region": "North", "_value": 4}, {"region": "South", "_value": 3}),
             ({"region": "North", "_value": 6},)),
            shape="sum", dimensions=("region",), result_row_limit=10,
        )
        self.assertEqual(merged, [{"region": "North", "_value": 10}, {"region": "South", "_value": 3}])

    def test_distinct_counts_use_exchanged_keys_and_refuse_over_limit(self) -> None:
        keys = (({"region": "North", "_key": "a"}, {"region": "North", "_key": "b"}),
                ({"region": "North", "_key": "b"}, {"region": "South", "_key": "a"}))
        merged = merge_partial_results(keys, shape="distinct_count", dimensions=("region",),
                                        distinct_key_limit=4, result_row_limit=10)
        self.assertEqual(merged, [{"region": "North", "_value": 2}, {"region": "South", "_value": 1}])
        with self.assertRaises(LiveRefusal) as caught:
            merge_partial_results(keys, shape="distinct_count", dimensions=("region",),
                                   distinct_key_limit=3, result_row_limit=10)
        self.assertEqual(caught.exception.code, RefusalCode.DISTINCT_KEYS_EXCEEDED)

    def test_average_merges_sum_and_count_not_local_averages(self) -> None:
        merged = merge_partial_results(
            (({"_sum": "10", "_count": 2},), ({"_sum": "30", "_count": 1},)),
            shape="average", dimensions=(), result_scale=2, result_row_limit=10,
        )
        self.assertEqual(merged, [{"_value": "13.33"}])

    def test_execute_many_runs_sources_then_merges_their_partial_groups(self) -> None:
        class Connector:
            def __init__(self, amount):
                self.amount = amount

            def execute_query(self, sql, params, *, deadline):
                return [{"region": "North", "_value": self.amount, "_result_present": 1}]

        request = self._request()
        request = LiveRequest(SimpleNamespace(shape="sum", dimensions=("region",), result_scale=None), request.execution_map,
                              request.confirmation_id, request.actor_id, request.rights_revision,
                              request.required_columns, request.members, request.require_common_snapshot,
                              request.deadline_seconds, request.transferred_rows, request.received_bytes,
                              request.result_rows, request.distinct_keys, request.cancellation_poll_seconds,
                              request.cancellation)
        merged = execute_many(
            request,
            (("server-a", Connector(4), SimpleNamespace(sql="SELECT", parameters=(), diagnostics=())),
             ("server-b", Connector(6), SimpleNamespace(sql="SELECT", parameters=(), diagnostics=()))),
            check_before=lambda _r: None, check_before_release=lambda _r: None,
            cancelled=lambda: False, deadline_seconds=2.0,
        )
        self.assertEqual(merged, [{"region": "North", "_value": 10}])


if __name__ == "__main__":
    unittest.main()
