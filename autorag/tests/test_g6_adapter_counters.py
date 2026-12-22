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


if __name__ == "__main__":
    unittest.main()
