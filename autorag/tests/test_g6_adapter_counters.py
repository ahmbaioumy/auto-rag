"""WO-G6-DOCS S-B1 Step 0 part (g): failing-first tests for adapter counter proof helpers."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.proofs import g6_adapter_counter_proof as acp


class TestAdapterCounterHelpers(unittest.TestCase):
    def test_icmp_echo_checksum_is_valid(self) -> None:
        pkt = acp.build_icmp_echo_packet(ident=1234, seq=1, payload=b"g6-probe-payload")
        self.assertEqual(pkt[0], 8)  # ICMP echo request
        self.assertEqual(acp.internet_checksum(pkt), 0)

    def test_counter_delta_computes_exact_diff(self) -> None:
        before = {"OutUcastPkts": 100, "OutOctets": 5000, "OutNUcastPkts": 10}
        after = {"OutUcastPkts": 2100, "OutOctets": 195000, "OutNUcastPkts": 12}
        diff = acp.counter_delta(before, after)
        self.assertEqual(diff, {"OutUcastPkts": 2000, "OutOctets": 190000, "OutNUcastPkts": 2})

    def test_read_physical_adapter_counters_live(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows GetIfEntry2 test")
        if_index = acp.find_active_adapter_index()
        self.assertGreater(if_index, 0)
        snap = acp.read_adapter_counters(if_index)
        self.assertIn("OutUcastPkts", snap)
        self.assertIn("OutOctets", snap)
        self.assertIn("OutNUcastPkts", snap)
        self.assertGreaterEqual(snap["OutOctets"], 0)
        stats = acp.read_transport_stats()
        self.assertIn("udp_out_datagrams", stats)
        self.assertIn("tcp_active_opens", stats)
        self.assertIn("icmp_out_msgs", stats)

    @staticmethod
    def _make_target_fixture(
        *,
        outside_ucast: int,
        inside_ucast: int,
        noise_ucast: int = 20,
        wrap: bool = False,
        noise_wrap: bool = False,
        noise_transport_wrap: bool = False,
    ) -> dict:
        def _run(val: int, *, run_wrap: bool = wrap, run_twrap: bool = False) -> dict:
            return {
                "adapter_delta": {"OutUcastPkts": val, "wrap_or_reset": run_wrap},
                "transport_wrap_or_reset": run_twrap,
            }

        return {
            "noise": [_run(noise_ucast, run_wrap=noise_wrap, run_twrap=noise_transport_wrap)],
            "outside": {m: [_run(outside_ucast)] for m in ("udp", "icmp", "tcp")},
            "inside": {m: [_run(inside_ucast)] for m in ("udp", "icmp", "tcp")},
        }

    def test_classify_target_positive_requires_measured_outside_burst_and_quiet_inside(self) -> None:
        data = self._make_target_fixture(outside_ucast=2010, inside_ucast=12, noise_ucast=20)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "proven blocked")
        self.assertEqual(res["wording"], "no packets seen leaving the adapter")
        self.assertEqual(res["reasons"], [])

    def test_classify_target_weak_outside_burst_returns_inconclusive(self) -> None:
        # Even for a non-172.22 IP, missing outside burst MUST return inconclusive.
        data = self._make_target_fixture(outside_ucast=15, inside_ucast=5, noise_ucast=20)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res["wording"])
        self.assertTrue(any(r.startswith("weak_outside_") for r in res["reasons"]))

    def test_classify_target_high_inside_delta_returns_not_blocked(self) -> None:
        data = self._make_target_fixture(outside_ucast=2005, inside_ucast=500, noise_ucast=20)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "not blocked")
        self.assertIn("not blocked", res["wording"])
        self.assertTrue(any(r.startswith("high_inside_") for r in res["reasons"]))

    def test_classify_target_counter_wrap_returns_inconclusive(self) -> None:
        data = self._make_target_fixture(outside_ucast=2005, inside_ucast=5, noise_ucast=20, wrap=True)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res["wording"])
        self.assertTrue(any(r.startswith("wrap_") for r in res["reasons"]))

    def test_classify_target_sol_noisy_baseline_counterexample_returns_inconclusive(self) -> None:
        # Sol's counterexample: expected 2000, noise 2500, outside 2000, inside 2000 -> inconclusive.
        data = self._make_target_fixture(outside_ucast=2000, inside_ucast=2000, noise_ucast=2500)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res["wording"])
        self.assertTrue(any(r.startswith("noisy_baseline:") for r in res["reasons"]))

    def test_classify_target_noise_reset_flag_returns_inconclusive(self) -> None:
        data = self._make_target_fixture(outside_ucast=2010, inside_ucast=12, noise_ucast=20, noise_wrap=True)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res["wording"])
        self.assertIn("wrap_noise_r1", res["reasons"])

        data_tr = self._make_target_fixture(
            outside_ucast=2010, inside_ucast=12, noise_ucast=20, noise_transport_wrap=True
        )
        res_tr = acp.classify_target_result(data_tr, expected_count=2000)
        self.assertEqual(res_tr["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res_tr["wording"])
        self.assertIn("wrap_noise_r1", res_tr["reasons"])

    def test_classify_target_outside_must_rise_above_noise_returns_inconclusive(self) -> None:
        # Outside 1650 passes 0.8*2000=1600 alone, but 1650 - 450 = 1200 < 1600 above its own noise.
        data = self._make_target_fixture(outside_ucast=1650, inside_ucast=20, noise_ucast=450)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res["wording"])
        self.assertTrue(any(r.startswith("weak_outside_above_noise_") for r in res["reasons"]))

    def test_measure_target_with_retries_recovers_with_more_packets_and_caps_at_3(self) -> None:
        seen_counts: list[int] = []

        def _fake_measure_recover(count: int) -> dict:
            seen_counts.append(count)
            if len(seen_counts) == 1:
                # Too noisy for 2000 packets
                return self._make_target_fixture(outside_ucast=count, inside_ucast=20, noise_ucast=1000)
            # With higher packet count (>= 5000), burst rises clearly above noise 1000
            return self._make_target_fixture(outside_ucast=count + 1000, inside_ucast=20, noise_ucast=1000)

        res = acp.measure_target_with_retries(_fake_measure_recover, base_count=2000, max_attempts=3)
        self.assertEqual(res["attempts"], 2)
        self.assertGreater(seen_counts[1], seen_counts[0])
        self.assertEqual(res["verdict"]["status"], "proven blocked")

        seen_fail: list[int] = []

        def _fake_measure_always_noisy(count: int) -> dict:
            seen_fail.append(count)
            return self._make_target_fixture(outside_ucast=count, inside_ucast=count, noise_ucast=count)

        res_fail = acp.measure_target_with_retries(_fake_measure_always_noisy, base_count=2000, max_attempts=3)
        self.assertEqual(res_fail["attempts"], 3)
        self.assertEqual(len(seen_fail), 3)
        self.assertEqual(res_fail["verdict"]["status"], "inconclusive")
        self.assertIn("not confirmed on this PC", res_fail["verdict"]["wording"])

    def test_retry_cleanup_failure_exits_nonzero_and_never_clean(self) -> None:
        clean_td = {
            "remaining_acl_sids": [],
            "cleanup_errors": [],
            "profile_delete_hresult": 0,
        }
        failed_retry_td = {
            "remaining_acl_sids": ["S-1-15-2-999"],
            "cleanup_errors": ["revoke_failed"],
            "profile_delete_hresult": -2147024891,
        }
        teardowns = iter([clean_td, failed_retry_td])
        teardown_calls: list[dict] = []

        class _FakeWorker:
            def __init__(self) -> None:
                self._td = next(teardowns)

            def write_line(self, _line: str) -> None:
                return None

            def read_line(self, timeout_sec: float = 15.0) -> str:
                return "{}"

            def wait(self, timeout_sec: float = 15.0) -> int:
                return 0

            def teardown(self) -> dict:
                td = dict(self._td)
                teardown_calls.append(td)
                return td

        def _fake_outside(_script: Path, cmd: dict, _if_idx: int, _all_idx: list[int]) -> dict:
            mode = cmd["mode"]
            if mode == "noise":
                # Attempt 1 (initial) has high noise to trigger retry; attempt 2 (retry) is clean.
                val = 1000 if len(_outside_calls) == 1 else 20
            else:
                val = int(cmd["count"]) + 100
            return {
                "adapter_delta": {"OutUcastPkts": val, "wrap_or_reset": False},
                "transport_wrap_or_reset": False,
            }

        _outside_calls: list[int] = []

        def _outside_wrapper(script: Path, cmd: dict, if_idx: int, all_idx: list[int]) -> dict:
            if cmd["mode"] == "noise":
                _outside_calls.append(1)
            return _fake_outside(script, cmd, if_idx, all_idx)

        def _fake_inside(_worker: object, cmds: list[dict], _if_idx: int, _all_idx: list[int]) -> list[dict]:
            return [
                {
                    "adapter_delta": {"OutUcastPkts": 5, "wrap_or_reset": False},
                    "transport_wrap_or_reset": False,
                }
                for _ in cmds
            ]

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "evidence.json"
            with (
                mock.patch.object(acp, "find_active_adapter_index", autospec=True, return_value=7) as mock_find,
                mock.patch.object(acp, "list_all_adapter_indices", autospec=True, return_value=[7]) as mock_list,
                mock.patch.object(
                    acp,
                    "read_adapter_counters",
                    autospec=True,
                    return_value={"InterfaceIndex": 7, "Alias": "Eth", "Description": "Fake", "Type": 6, "OperStatus": 1},
                ) as mock_read,
                mock.patch.object(acp, "_run_outside", autospec=True, side_effect=_outside_wrapper) as mock_out,
                mock.patch.object(acp, "_run_inside_batch", autospec=True, side_effect=_fake_inside) as mock_in,
                mock.patch.object(acp.acw, "launch_worker", autospec=True, side_effect=lambda **_kw: _FakeWorker()) as mock_launch,
            ):
                rc = acp.main(["--targets", "203.0.113.1", "--count", "2000", "--runs", "1", "--output", str(out_path)])
            rep = json.loads(out_path.read_text(encoding="utf-8"))

        mock_find.assert_called()
        mock_list.assert_called()
        mock_read.assert_called()
        mock_out.assert_called()
        mock_in.assert_called()
        mock_launch.assert_called()
        self.assertEqual(mock_launch.call_count, 2)
        self.assertEqual(len(teardown_calls), 2)
        self.assertNotEqual(rc, 0)
        self.assertEqual(len(rep["teardowns"]), 2)
        self.assertFalse(rep["teardown_clean"])
        self.assertFalse(rep["teardown"]["clean"])
        self.assertEqual(rep["teardowns"][1]["remaining_acl_sids"], ["S-1-15-2-999"])


if __name__ == "__main__":
    unittest.main()
