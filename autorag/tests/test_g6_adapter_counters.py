"""WO-G6-DOCS S-B1 Step 0 part (g): failing-first tests for adapter counter proof helpers."""

from __future__ import annotations

import os
import unittest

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
        self.assertEqual(res["status"], "OBSERVED_SUPPRESSED")
        self.assertEqual(res["wording"], "no packets seen leaving the adapter")
        self.assertEqual(res["reasons"], [])

    def test_classify_target_weak_outside_burst_returns_hold(self) -> None:
        # Even for a non-172.22 IP, missing outside burst MUST return HOLD.
        data = self._make_target_fixture(outside_ucast=15, inside_ucast=5, noise_ucast=20)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "HOLD")
        self.assertIn("not proven", res["wording"])
        self.assertTrue(any(r.startswith("weak_outside_") for r in res["reasons"]))

    def test_classify_target_high_inside_delta_returns_hold(self) -> None:
        data = self._make_target_fixture(outside_ucast=2005, inside_ucast=500, noise_ucast=20)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "HOLD")
        self.assertTrue(any(r.startswith("high_inside_") for r in res["reasons"]))

    def test_classify_target_counter_wrap_returns_hold(self) -> None:
        data = self._make_target_fixture(outside_ucast=2005, inside_ucast=5, noise_ucast=20, wrap=True)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "HOLD")
        self.assertTrue(any(r.startswith("wrap_") for r in res["reasons"]))

    def test_classify_target_sol_noisy_baseline_counterexample_returns_not_proven(self) -> None:
        # Sol's counterexample: expected 2000, noise 2500, outside 2000, inside 2000 -> must NOT be proven.
        data = self._make_target_fixture(outside_ucast=2000, inside_ucast=2000, noise_ucast=2500)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "HOLD")
        self.assertIn("not proven", res["wording"])
        self.assertTrue(any(r.startswith("noisy_baseline:") for r in res["reasons"]))

    def test_classify_target_noise_reset_flag_returns_not_proven(self) -> None:
        data = self._make_target_fixture(outside_ucast=2010, inside_ucast=12, noise_ucast=20, noise_wrap=True)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "HOLD")
        self.assertIn("not proven", res["wording"])
        self.assertIn("wrap_noise_r1", res["reasons"])

        data_tr = self._make_target_fixture(
            outside_ucast=2010, inside_ucast=12, noise_ucast=20, noise_transport_wrap=True
        )
        res_tr = acp.classify_target_result(data_tr, expected_count=2000)
        self.assertEqual(res_tr["status"], "HOLD")
        self.assertIn("not proven", res_tr["wording"])
        self.assertIn("wrap_noise_r1", res_tr["reasons"])

    def test_classify_target_outside_must_rise_above_noise_returns_not_proven(self) -> None:
        # Outside 1650 passes 0.8*2000=1600 alone, but 1650 - 450 = 1200 < 1600 above its own noise.
        data = self._make_target_fixture(outside_ucast=1650, inside_ucast=20, noise_ucast=450)
        res = acp.classify_target_result(data, expected_count=2000)
        self.assertEqual(res["status"], "HOLD")
        self.assertIn("not proven", res["wording"])
        self.assertTrue(any(r.startswith("weak_outside_above_noise_") for r in res["reasons"]))


if __name__ == "__main__":
    unittest.main()
