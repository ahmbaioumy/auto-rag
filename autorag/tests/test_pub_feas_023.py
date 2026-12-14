"""Unit tests for PUB-FEAS-023 schtasks + WinVaultKeyring proof (WO-G0 Step 8)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.proofs import prove_pub_feas_023 as pub_mod


class _FakePlaintextBackend:
    pass


class _FakeWinVaultBackend:
    pass


_FakeWinVaultBackend.__name__ = "WinVaultKeyring"


class TestPubFeas023(unittest.TestCase):
    def test_verify_keyring_backend_accepts_winvault_and_rejects_plaintext(self):
        with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_keyring", return_value=_FakeWinVaultBackend()):
            self.assertEqual(pub_mod.verify_winvault_backend(), "WinVaultKeyring")

        with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_keyring", return_value=_FakePlaintextBackend()):
            with self.assertRaises(pub_mod.VaultUnavailableError) as ctx:
                pub_mod.verify_winvault_backend()
            self.assertIn("MSG-ACC-04", str(ctx.exception))

    def test_forced_vault_unavailable_fails_closed_off_vault_008(self):
        with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_password", side_effect=RuntimeError("vault locked")):
            with self.assertRaises(pub_mod.VaultUnavailableError) as ctx:
                pub_mod.read_vault_secret_fail_closed("autorag_g0_test", "autorag_g0_synthetic_test_key")
            self.assertIn("OFF-VAULT-008", str(ctx.exception))
            self.assertIn("MSG-ACC-04", str(ctx.exception))

    def test_synthetic_credential_roundtrip_and_cleanup(self):
        store: dict[tuple[str, str], str] = {}

        def _set(svc, key, val):
            store[(svc, key)] = val

        def _get(svc, key):
            return store.get((svc, key))

        def _del(svc, key):
            store.pop((svc, key), None)

        with (
            mock.patch("autorag.proofs.prove_pub_feas_023.keyring.set_password", side_effect=_set),
            mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_password", side_effect=_get),
            mock.patch("autorag.proofs.prove_pub_feas_023.keyring.delete_password", side_effect=_del),
        ):
            ok = pub_mod.test_synthetic_credential_lifecycle("autorag_g0_test", "autorag_g0_synthetic_test_key")
            self.assertTrue(ok)
            self.assertEqual(store, {})

    def test_schtasks_command_uses_rl_limited_and_state_merger(self):
        cmd = pub_mod.build_schtasks_create_cmd("AutoRAG_G0_PubFeas", "C:\\python.exe -V", "23:59")
        self.assertIn("/RL", cmd)
        self.assertIn("LIMITED", cmd)
        self.assertNotIn("HIGHEST", cmd)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "proof_pub_feas_023.json"
            merged = pub_mod.merge_state_result(
                out,
                state="signed_in",
                task_executed=True,
                vault_accessible=True,
                backend="WinVaultKeyring",
                forced_vault_refusal_ok=True,
            )
            states = merged["states"]
            self.assertEqual(states["signed_in"]["status"], "PASS")
            self.assertTrue(states["signed_in"]["task_executed"])
            self.assertTrue(states["signed_in"]["vault_accessible"])
            for pending in ("locked_screen", "sleep_wake", "signed_out"):
                self.assertEqual(states[pending]["status"], "PENDING_OWNER")
                self.assertIsNone(states[pending]["task_executed"])
                self.assertIsNone(states[pending]["vault_accessible"])


if __name__ == "__main__":
    unittest.main()
