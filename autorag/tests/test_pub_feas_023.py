"""Unit tests for PUB-FEAS-023 split schedule/--collect, loud cleanup, and WinVaultKeyring."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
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

        with (
            mock.patch("autorag.proofs.prove_pub_feas_023.keyring.set_password", side_effect=lambda s, k, v: store.__setitem__((s, k), v)),
            mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_password", side_effect=lambda s, k: store.get((s, k))),
            mock.patch("autorag.proofs.prove_pub_feas_023.keyring.delete_password", side_effect=lambda s, k: store.pop((s, k), None)),
        ):
            ok = pub_mod.test_synthetic_credential_lifecycle("autorag_g0_test", "autorag_g0_synthetic_test_key")
            self.assertTrue(ok)
            self.assertEqual(store, {})

    def test_collect_preserves_prior_states_and_never_falsely_marks_vault_failed_when_task_missed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            marker_dir = tmp_path / "markers"
            marker_dir.mkdir()
            out = tmp_path / "proof_pub_feas_023.json"

            # Pre-existing signed_in PASS
            pub_mod.merge_state_result(
                out,
                state="signed_in",
                task_executed=True,
                vault_accessible=True,
                backend="WinVaultKeyring",
                forced_vault_refusal_ok=True,
                within_scheduled_window=True,
            )

            # Simulate locked_screen marker written inside window
            now = datetime.now(timezone.utc)
            (marker_dir / "locked_screen.marker.json").write_text(
                json.dumps(
                    {
                        "state": "locked_screen",
                        "task_executed": True,
                        "vault_accessible": True,
                        "scheduled_for_utc": now.isoformat(),
                        "executed_utc": (now + timedelta(seconds=5)).isoformat(),
                    }
                ),
                encoding="utf-8",
            )

            # Simulate signed_out scheduled in the past with NO marker (task did not run)
            past = (now - timedelta(minutes=10)).isoformat()
            (marker_dir / "signed_out.scheduled.json").write_text(
                json.dumps({"state": "signed_out", "scheduled_for_utc": past}),
                encoding="utf-8",
            )

            with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_keyring", return_value=_FakeWinVaultBackend()):
                merged = pub_mod.collect_markers(out, marker_dir=marker_dir)

            self.assertEqual(merged["states"]["signed_in"]["status"], "PASS")
            self.assertEqual(merged["states"]["locked_screen"]["status"], "PASS")
            self.assertTrue(merged["states"]["locked_screen"]["within_scheduled_window"])
            # Missed signed_out task -> task_executed=False, vault_accessible MUST be None (unobserved), NOT False
            self.assertFalse(merged["states"]["signed_out"]["task_executed"])
            self.assertIsNone(merged["states"]["signed_out"]["vault_accessible"])
            self.assertEqual(merged["states"]["signed_out"]["fallback_action"], "catch_up_on_wake (PUB-WAKE-004)")
            self.assertEqual(merged["states"]["sleep_wake"]["status"], "PENDING_OWNER")

    def test_collect_rejects_late_execution_and_missing_or_invalid_timestamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            marker_dir = tmp_path / "markers"
            marker_dir.mkdir()
            out = tmp_path / "proof_pub_feas_023.json"
            now = datetime.now(timezone.utc)

            # Delayed execution (+60s > 45s tolerance) -> must FAIL_FALLBACK_REQUIRED (prevents post-wake false PASS)
            (marker_dir / "sleep_wake.marker.json").write_text(
                json.dumps(
                    {
                        "state": "sleep_wake",
                        "task_executed": True,
                        "vault_accessible": True,
                        "scheduled_for_utc": now.isoformat(),
                        "executed_utc": (now + timedelta(seconds=60)).isoformat(),
                    }
                ),
                encoding="utf-8",
            )
            # Missing timestamp -> must NOT pass
            (marker_dir / "locked_screen.marker.json").write_text(
                json.dumps(
                    {
                        "state": "locked_screen",
                        "task_executed": True,
                        "vault_accessible": True,
                        "scheduled_for_utc": None,
                        "executed_utc": None,
                    }
                ),
                encoding="utf-8",
            )
            # Invalid timestamp string -> must NOT pass
            (marker_dir / "signed_out.marker.json").write_text(
                json.dumps(
                    {
                        "state": "signed_out",
                        "task_executed": True,
                        "vault_accessible": True,
                        "scheduled_for_utc": "not-a-timestamp",
                        "executed_utc": "also-bad",
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_keyring", return_value=_FakeWinVaultBackend()):
                merged = pub_mod.collect_markers(out, marker_dir=marker_dir)

            for st in ("sleep_wake", "locked_screen", "signed_out"):
                self.assertFalse(merged["states"][st]["within_scheduled_window"])
                self.assertEqual(merged["states"][st]["status"], "FAIL_FALLBACK_REQUIRED")

    def test_cleanup_fails_loudly_on_schtasks_or_vault_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            bad_proc = mock.Mock(returncode=1, stdout="", stderr="ERROR: Access is denied.")
            with (
                mock.patch("autorag.proofs.prove_pub_feas_023.subprocess.run", return_value=bad_proc),
                mock.patch("autorag.proofs.prove_pub_feas_023.keyring.delete_password", return_value=None),
            ):
                with self.assertRaises(pub_mod.CleanupError):
                    pub_mod.run_cleanup(marker_dir=marker_dir)

            absent_proc = mock.Mock(returncode=1, stdout="", stderr="ERROR: The system cannot find the file specified.")
            with (
                mock.patch("autorag.proofs.prove_pub_feas_023.subprocess.run", return_value=absent_proc),
                mock.patch("autorag.proofs.prove_pub_feas_023.keyring.delete_password", return_value=None),
            ):
                res = pub_mod.run_cleanup(marker_dir=marker_dir)
                self.assertTrue(res["cleanup_ok"])


if __name__ == "__main__":
    unittest.main()
