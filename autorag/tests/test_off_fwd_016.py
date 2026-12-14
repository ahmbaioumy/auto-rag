"""Unit tests for OFF-FWD-016 component evidence & pymssql capability inspection (WO-G0 Step 9)."""

import unittest

from autorag.proofs import prove_off_fwd_016 as fwd_mod


class TestOffFwd016(unittest.TestCase):
    def test_ipv4_only_pinning_rejects_non_ipv4_or_non_loopback(self):
        fwd_mod.validate_forwarder_bind("127.0.0.1")
        for bad in ("0.0.0.0", "::1", "localhost", "10.0.0.5"):
            with self.assertRaises(fwd_mod.ForwarderConfigError):
                fwd_mod.validate_forwarder_bind(bad)

    def test_trust_server_certificate_rejected_with_msg_off_03(self):
        for bad_cfg in (
            {"TrustServerCertificate": "yes"},
            {"trustservercertificate": True},
            {"connection_string": "Server=db.local;TrustServerCertificate=yes;"},
        ):
            with self.assertRaises(fwd_mod.ForwarderConfigError) as ctx:
                fwd_mod.reject_trust_server_certificate(bad_cfg)
            self.assertIn("MSG-OFF-03", str(ctx.exception))

        # Safe config passes
        fwd_mod.reject_trust_server_certificate({"TrustServerCertificate": "no", "Encrypt": "yes"})

    def test_tls_forwarder_positive_and_mismatched_hostname_negative_controls(self):
        res = fwd_mod.run_tls_forwarder_component_checks()
        self.assertTrue(res["valid_cert_positive_control"])
        self.assertTrue(res["mismatched_hostname_negative_control"])

    def test_pymssql_capability_inspection(self):
        cap = fwd_mod.inspect_pymssql_capability()
        self.assertIn("pymssql_version", cap)
        self.assertIn("pymssql_hostname_pin_supported", cap)
        self.assertFalse(cap["pymssql_hostname_pin_supported"])


if __name__ == "__main__":
    unittest.main()
