"""Python unittest wrapper for WO-G1-SQL real behavior tests (a-e) + read-only real-ops smoke & HKLM parity (S2 fix2)."""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12

from autorag.proofs.prove_g1_live_sql import compare_db_snapshots
from autorag.testsupport.native_tools import powershell_env, powershell_path
from autorag.testsupport.sql_fixture_driver import capture_db_snapshot, read_sql_registry_snapshots
from autorag.testsupport.tds_fixtures import _build_ephemeral_ca_and_server_cert_in_memory

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_PS1_BEHAVIOR_SUITE = _REPO_ROOT / "PROJECT_HQ" / "tools" / "test_sql_fixture_behavior.ps1"
_CORE_PSM1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_core.psm1"


def _make_fake_sqlcmd_rows(
    count: int = 14,
    *,
    override_state: dict[int, str] | None = None,
    override_recovery: dict[int, str] | None = None,
    override_size_pages: dict[int, int] | None = None,
) -> str:
    """Render pipe-delimited sqlcmd stdout for *count* user databases with 2 files each."""
    lines: list[str] = []
    for i in range(1, count + 1):
        name = f"UserDB_{i:02d}"
        state = (override_state or {}).get(i, "ONLINE")
        rec = (override_recovery or {}).get(i, "FULL")
        data_kb = ((override_size_pages or {}).get(i, 1024)) * 8
        log_kb = 512 * 8
        lines.append(f"{name}|{state}|{rec}|1|{name}_data|ROWS|{data_kb}")
        lines.append(f"{name}|{state}|{rec}|2|{name}_log|LOG|{log_kb}")
    return "\n".join(lines) + "\n"


class TestSqlFixtureBehavior(unittest.TestCase):
    def test_admin_core_behavior_cases_a_b_c_e(self) -> None:
        self.assertTrue(_PS1_BEHAVIOR_SUITE.is_file(), f"Missing {_PS1_BEHAVIOR_SUITE}")
        proc = subprocess.run(
            [powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_PS1_BEHAVIOR_SUITE)],
            env=powershell_env(),
            text=True,
            capture_output=True,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"PowerShell behavior suite failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        summary = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(summary["failed_count"], 0, f"Failed cases: {summary['failed']}")
        passed = set(summary["passed"])
        self.assertIn("a_happy_path_apply_winevent", passed)
        self.assertIn("a_happy_path_apply_errorlog_only", passed)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("b_")), 28)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("c_")), 9)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("e_")), 3)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("g_run_")), 5)
        admin_entry_cases = (
            "g_admin_entry_import_failure_writes_precheck_failed",
            "g_admin_entry_core_path_outside_script_root_rejected",
            "g_admin_entry_assume_elevated_ignores_core_path_override",
        )
        # The branch is decided by the real elevation state of this process (never "either"):
        # an elevated CI runner skips these cases (the suite must say so), a standard user must pass them.
        if ctypes.windll.shell32.IsUserAnAdmin():
            skipped = list(summary.get("skipped", []))
            for name in admin_entry_cases:
                matches = [x for x in skipped if x.startswith(name + ": SKIP: process is elevated")]
                self.assertEqual(len(matches), 1, f"{name} must be skipped (elevated); skipped={skipped}")
                self.assertNotIn(name, passed)
        else:
            for name in admin_entry_cases:
                self.assertIn(name, passed)

    def test_d_14_db_before_after_and_online_polling_with_fake_sqlcmd(self) -> None:
        baseline_stdout = _make_fake_sqlcmd_rows(14)

        def _proc(stdout: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args=["sqlcmd"], returncode=0, stdout=stdout, stderr="")

        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(baseline_stdout)):
            before_snap = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertEqual(len(before_snap), 14)

        # (d.1) Identical -> PASS
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(baseline_stdout)):
            after_same = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertTrue(compare_db_snapshots(before_snap, after_same)["passed"])

        # (d.2) Changed file size -> FAIL
        size_stdout = _make_fake_sqlcmd_rows(14, override_size_pages={7: 2048})
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(size_stdout)):
            after_size = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        res_size = compare_db_snapshots(before_snap, after_size)
        self.assertFalse(res_size["passed"])
        self.assertTrue(any("size" in d or "files_changed" in d for d in res_size["diffs"]))

        # (d.3) Changed state -> FAIL
        state_stdout = _make_fake_sqlcmd_rows(14, override_state={3: "RESTORING"})
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(state_stdout)):
            after_state = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertFalse(compare_db_snapshots(before_snap, after_state)["passed"])

        # (d.4) Changed recovery model -> FAIL
        rec_stdout = _make_fake_sqlcmd_rows(14, override_recovery={11: "SIMPLE"})
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(rec_stdout)):
            after_rec = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertFalse(compare_db_snapshots(before_snap, after_rec)["passed"])

        # (d.5) DBs come ONLINE after N=3 polls -> wait succeeds and compares PASS
        recovering_stdout = _make_fake_sqlcmd_rows(14, override_state={5: "RECOVERY_PENDING"})
        poll_outputs = [_proc(recovering_stdout), _proc(recovering_stdout), _proc(baseline_stdout)]
        with (
            patch("autorag.testsupport.sql_fixture_driver.subprocess.run", side_effect=poll_outputs) as mock_run,
            patch("autorag.testsupport.sql_fixture_driver.time.sleep", return_value=None),
        ):
            after_polled = capture_db_snapshot(exclude_test_db=True, wait_online_sec=30.0, poll_interval_sec=0.1)
        self.assertEqual(mock_run.call_count, 3)
        self.assertTrue(compare_db_snapshots(before_snap, after_polled)["passed"])

        # (d.6) DB never comes ONLINE within timeout -> returns non-ONLINE -> compare FAIL
        fake_clock = iter([0.0, 0.5, 1.5, 2.5, 5.0])
        with (
            patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(recovering_stdout)),
            patch("autorag.testsupport.sql_fixture_driver.time.monotonic", side_effect=lambda: next(fake_clock, 99.0)),
            patch("autorag.testsupport.sql_fixture_driver.time.sleep", return_value=None),
        ):
            after_timeout = capture_db_snapshot(exclude_test_db=True, wait_online_sec=2.0, poll_interval_sec=0.1)
        res_timeout = compare_db_snapshots(before_snap, after_timeout)
        self.assertFalse(res_timeout["passed"])
        self.assertTrue(any("db_not_online" in d for d in res_timeout["diffs"]))

    def test_real_ops_readonly_smoke_and_sqlexpress_hklm_parity(self) -> None:
        """Finding 2 + 5a: call safe read-only New-RealSqlFixtureOps ops for real (standard user, CI-safe)."""
        ca, srv, key = _build_ephemeral_ca_and_server_cert_in_memory(
            "localhost", valid_hours=24, ip_addresses=("127.0.0.1",)
        )
        pw = secrets.token_hex(16)
        pfx_bytes = pkcs12.serialize_key_and_certificates(
            name=b"smoke-cu-probe",
            key=key,
            cert=srv,
            cas=None,
            encryption_algorithm=BestAvailableEncryption(pw.encode("utf-8")),
        )

        with tempfile.TemporaryDirectory() as tmp:
            pfx_file = Path(tmp) / "smoke.pfx"
            pfx_file.write_bytes(pfx_bytes)
            scratch_acl_file = Path(tmp) / "acl_probe.txt"
            scratch_acl_file.write_text("probe", encoding="utf-8")

            ps_smoke = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module -Name $env:CORE_PSM1 -Force
$ops = New-RealSqlFixtureOps

# 1. TestMachineKeyFile on missing name (exercises $script:DefaultMachineKeysDir closure!)
$mkMissing = & $ops.TestMachineKeyFile 'nonexistent_probe_xyz_999'

# 2. GetTcpListeners on free high port
$listeners = @(& $ops.GetTcpListeners 59997)

# 3. GetExcludedPortRanges
$netsh = & $ops.GetExcludedPortRanges

# 4. UnprotectDpapi roundtrip on scratch blob
$secret = 'SmokeDpapiRoundtrip_2026!'
$enc = [Security.Cryptography.ProtectedData]::Protect(
    [Text.Encoding]::UTF8.GetBytes($secret),
    $null,
    [Security.Cryptography.DataProtectionScope]::CurrentUser
)
$decBytes = [byte[]](& $ops.UnprotectDpapi $enc)
$decText = [Text.Encoding]::UTF8.GetString($decBytes)

# 5. GetCurrentUserSid
$sid = & $ops.GetCurrentUserSid

# 6. icacls read-back format check on scratch file
$icaclsRead = & (Join-Path $env:SystemRoot 'System32\icacls.exe') $env:SCRATCH_ACL_FILE 2>&1
$icaclsRc = $LASTEXITCODE
$icaclsJoined = $icaclsRead -join "`n"

# 7. CurrentUser throwaway CSP cert -> real GetCertKeyInfo + certutil -user -v -store (deleted in finally)
$thumb = ''
$keyInfo = $null
$storeVHasKeySpec1 = $false
try {
    $impOut = & (Join-Path $env:SystemRoot 'System32\certutil.exe') -user -f -p $env:PFX_PW -csp 'Microsoft Enhanced RSA and AES Cryptographic Provider' -importpfx My $env:PFX_PATH NoRoot 2>&1
    if ($LASTEXITCODE -ne 0) { throw "certutil -user -importpfx failed: $($impOut -join ' ')" }
    $c = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq 'CN=localhost' -and $_.Issuer -eq 'CN=AutoRAG-Ephemeral-CA' } | Select-Object -First 1
    $thumb = $c.Thumbprint
    $keyInfo = & $ops.GetCertKeyInfo $thumb 'Cert:\CurrentUser\My'
    $vRes = & $ops.VerifyCertStore $thumb 'CurrentUser'
    $vOut = ($vRes.output) -join "`n"
    $storeVHasKeySpec1 = ($vOut -match 'KeySpec\s*=\s*1\b') -and ($vOut -match 'Microsoft Enhanced RSA and AES Cryptographic Provider')
}
finally {
    if ($thumb -and (Test-Path -LiteralPath "Cert:\CurrentUser\My\$thumb")) {
        Remove-Item -LiteralPath "Cert:\CurrentUser\My\$thumb" -DeleteKey -Force
    }
}

# 8. Real SQLEXPRESS HKLM snapshot round-trip (skipped gracefully if SQLEXPRESS absent, e.g. CI)
$hklmPresent = $false
$hklmSnaps = @()
$hklmRoundtripOk = $false
$netSnap = Read-RegistryKeySnapshot -Ops $ops -SubKeyPath "$($ops.BaseSqlKey)\SuperSocketNetLib"
if ($null -ne $netSnap) {
    $hklmPresent = $true
    $all = [System.Collections.Generic.List[object]]::new()
    $loginSnap = Read-RegistryKeySnapshot -Ops $ops -SubKeyPath $ops.BaseSqlKey -OnlyNames @('LoginMode')
    if ($null -ne $loginSnap) { $all.Add($loginSnap) }
    $all.Add($netSnap)
    $all.Add((Read-RegistryKeySnapshot -Ops $ops -SubKeyPath "$($ops.BaseSqlKey)\SuperSocketNetLib\Tcp"))
    $all.Add((Read-RegistryKeySnapshot -Ops $ops -SubKeyPath "$($ops.BaseSqlKey)\SuperSocketNetLib\Np"))
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey($ops.RegistryHive, $ops.RegistryView)
    $tk = $hklm.OpenSubKey("$($ops.BaseSqlKey)\SuperSocketNetLib\Tcp", $false)
    foreach ($sub in ($tk.GetSubKeyNames() | Sort-Object)) {
        $all.Add((Read-RegistryKeySnapshot -Ops $ops -SubKeyPath "$($ops.BaseSqlKey)\SuperSocketNetLib\Tcp\$sub"))
    }
    $tk.Close(); $hklm.Close()
    $jsonSnaps = @($all) | ConvertTo-Json -Depth 10
    $parsedSnaps = $jsonSnaps | ConvertFrom-Json
    if ($parsedSnaps -isnot [array]) { $parsedSnaps = @($parsedSnaps) }
    Test-RestoredRegistrySnapshots -Ops $ops -Snapshots $parsedSnaps
    $hklmRoundtripOk = $true
    $hklmSnaps = @($all)
}

@{
    mk_missing = $mkMissing
    listeners_count = $listeners.Count
    netsh_exit = $netsh.exit_code
    netsh_lines = @($netsh.output).Count
    dpapi_match = ($decText -eq $secret)
    sid_valid = ($sid -match '^S-1-')
    icacls_rc = $icaclsRc
    icacls_has_perm = ($icaclsJoined -match ':(?:\([^)]*\))*\([^)]*[RFM][^)]*\)')
    cert_is_cng = $keyInfo.is_cng
    cert_provider = $keyInfo.provider_name
    cert_key_number = $keyInfo.key_number
    cert_has_ukc = (-not [string]::IsNullOrEmpty($keyInfo.unique_key_container_name))
    store_v_keyspec1 = $storeVHasKeySpec1
    hklm_present = $hklmPresent
    hklm_roundtrip_ok = $hklmRoundtripOk
    hklm_snapshots = $hklmSnaps
} | ConvertTo-Json -Depth 12 -Compress
"""
            proc = subprocess.run(
                [powershell_path(), "-NoProfile", "-Command", ps_smoke],
                text=True,
                capture_output=True,
                env=powershell_env(
                    {
                        "CORE_PSM1": str(_CORE_PSM1),
                        "PFX_PATH": str(pfx_file),
                        "PFX_PW": pw,
                        "SCRATCH_ACL_FILE": str(scratch_acl_file),
                    }
                ),
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Read-only real-ops smoke test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            res = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertFalse(res["mk_missing"])
            self.assertEqual(res["netsh_exit"], 0)
            self.assertGreater(res["netsh_lines"], 0)
            self.assertTrue(res["dpapi_match"])
            self.assertTrue(res["sid_valid"])
            self.assertEqual(res["icacls_rc"], 0)
            self.assertTrue(res["icacls_has_perm"])
            self.assertFalse(res["cert_is_cng"])
            self.assertEqual(res["cert_provider"], "Microsoft Enhanced RSA and AES Cryptographic Provider")
            self.assertEqual(res["cert_key_number"], "Exchange")
            self.assertTrue(res["cert_has_ukc"])
            self.assertTrue(res["store_v_keyspec1"])

            if res["hklm_present"]:
                self.assertTrue(res["hklm_roundtrip_ok"])
                py_snaps = read_sql_registry_snapshots()
                ps_snaps = res["hklm_snapshots"]
                py_map = {s["subkey"].lower(): s["values"] for s in py_snaps}
                ps_map = {s["subkey"].lower(): s["values"] for s in ps_snaps}
                self.assertEqual(set(py_map.keys()), set(ps_map.keys()))
                for subk in sorted(py_map):
                    self.assertEqual(
                        ps_map[subk],
                        py_map[subk],
                        f"PS vs Python HKLM registry snapshot parity mismatch on {subk}",
                    )


if __name__ == "__main__":
    unittest.main()
