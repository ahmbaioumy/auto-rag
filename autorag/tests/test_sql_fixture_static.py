"""Behavioral PowerShell AST, pure-PS reglib round-trip, fixture SQL, and PKI tests (WO-G1-SQL S2 fix1)."""

from __future__ import annotations

import json
import os
import re
import string
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.serialization import pkcs12

from autorag.testsupport.sql_fixture_driver import generate_strong_password
from autorag.testsupport.tds_fixtures import (
    check_pki_leftovers,
    generate_sql_test_pki,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_ADMIN_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_admin.ps1"
_REGLIB_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_reglib.ps1"
_RUN_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_run.ps1"
_DB_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_db.ps1"
_FIXTURE_SQL = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture.sql"


def _parse_ps1_ast(ps1_path: Path) -> dict[str, object]:
    """Parse a .ps1 file via PowerShell's native Language.Parser AST (no execution)."""
    script = r"""
$errors = $null; $tokens = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:PS1_PATH, [ref]$tokens, [ref]$errors)
$params = @()
if ($ast.ParamBlock) {
    $params = @($ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath })
}
$funcs = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) | ForEach-Object { $_.Name })
$dqs = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.ExpandableStringExpressionAst] }, $true) | ForEach-Object { $_.Value })
$cmds = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) | ForEach-Object {
    @{
        name = $_.GetCommandName()
        text = $_.Extent.Text
        start = $_.Extent.StartOffset
        end = $_.Extent.EndOffset
    }
})
$types = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.TypeExpressionAst] }, $true) | ForEach-Object {
    @{
        name = $_.TypeName.FullName
        start = $_.Extent.StartOffset
    }
})
$trys = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.TryStatementAst] }, $true) | ForEach-Object {
    @{
        start = $_.Extent.StartOffset
        end = $_.Extent.EndOffset
        body_start = $_.Body.Extent.StartOffset
        body_end = $_.Body.Extent.EndOffset
        has_finally = ($null -ne $_.Finally)
        finally_text = if ($null -ne $_.Finally) { $_.Finally.Extent.Text } else { '' }
        catches = @($_.CatchClauses | ForEach-Object {
            @{
                start = $_.Extent.StartOffset
                end = $_.Extent.EndOffset
                text = $_.Extent.Text
            }
        })
    }
})
@{
    error_count = @($errors).Count
    params = $params
    functions = $funcs
    expandable_strings = $dqs
    commands = $cmds
    types = $types
    trys = $trys
} | ConvertTo-Json -Depth 8
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        text=True,
        capture_output=True,
        check=True,
        env={**os.environ, "PS1_PATH": str(ps1_path)},
    )
    return json.loads(proc.stdout)


class TestSqlFixtureStaticAndPki(unittest.TestCase):
    def test_admin_ps1_ast_behavioral_invariants(self) -> None:
        self.assertTrue(_ADMIN_PS1.is_file(), f"Missing {_ADMIN_PS1}")
        ast_info = _parse_ps1_ast(_ADMIN_PS1)
        self.assertEqual(ast_info["error_count"], 0, "PowerShell parse errors in admin script")

        params = [str(p) for p in ast_info["params"]]  # type: ignore[index]
        self.assertNotIn("Password", params)
        self.assertNotIn("PlainPassword", params)
        self.assertEqual(
            params,
            ["Mode", "PfxPath", "PfxPasswordPath", "StatePath", "ResultPath", "RepoRoot"],
        )

        # Service names single-quoted (never unescaped $SQLEXPRESS in expandable strings)
        for dq in ast_info["expandable_strings"]:  # type: ignore[index]
            self.assertNotIn("$SQLEXPRESS", str(dq), f"Unescaped $SQLEXPRESS in double-quoted string: {dq}")

        text = _ADMIN_PS1.read_text(encoding="utf-8")
        self.assertIn("'MSSQL$SQLEXPRESS'", text)
        self.assertIn("'NT Service\\MSSQL$SQLEXPRESS'", text)

        commands: list[dict[str, object]] = ast_info["commands"]  # type: ignore[assignment]
        types: list[dict[str, object]] = ast_info["types"]  # type: ignore[assignment]
        trys: list[dict[str, object]] = ast_info["trys"]  # type: ignore[assignment]

        # 1. Add-Type -AssemblyName System.Security precedes first ProtectedData type use
        add_type_cmds = [
            c for c in commands
            if str(c.get("name", "")).lower() == "add-type" and "System.Security" in str(c.get("text", ""))
        ]
        pd_types = [t for t in types if "ProtectedData" in str(t.get("name", ""))]
        self.assertTrue(add_type_cmds, "Missing Add-Type -AssemblyName System.Security")
        self.assertTrue(pd_types, "Missing Security.Cryptography.ProtectedData reference")
        self.assertLess(
            int(add_type_cmds[0]["start"]),  # type: ignore[arg-type]
            int(pd_types[0]["start"]),  # type: ignore[arg-type]
            "Add-Type -AssemblyName System.Security must precede ProtectedData usage",
        )

        # 2. Outer try/catch/finally covers ALL pre-checks and deletes Pfx/Dpapi in finally
        outer_trys = [t for t in trys if t.get("has_finally") and "$PfxPath" in str(t.get("finally_text", ""))]
        self.assertEqual(len(outer_trys), 1, "Expected one outer try/catch/finally cleaning up PFX/DPAPI")
        outer = outer_trys[0]
        outer_body_start = int(outer["body_start"])  # type: ignore[arg-type]
        outer_body_end = int(outer["body_end"])  # type: ignore[arg-type]
        self.assertIn("$PfxPasswordPath", str(outer["finally_text"]))
        self.assertIn("Remove-Item", str(outer["finally_text"]))

        # Verify pre-check calls are strictly inside the outer try body (not outside!)
        top_level_precheck_cmds = [
            c for c in commands
            if c.get("name") in ("Test-IsElevated", "Test-PortFreeAndNotExcluded")
            and int(c["start"]) >= outer_body_start  # type: ignore[arg-type]
            and int(c["end"]) <= outer_body_end  # type: ignore[arg-type]
        ]
        self.assertGreaterEqual(len(top_level_precheck_cmds), 3, "Pre-checks must execute inside outer try body")
        # Ensure no Test-IsElevated call sits outside outer try (outside function defs)
        elev_cmds = [c for c in commands if c.get("name") == "Test-IsElevated"]
        self.assertTrue(all(outer_body_start <= int(c["start"]) <= outer_body_end for c in elev_cmds))  # type: ignore[arg-type]
        outer_catch_text = str(outer["catches"][0]["text"])  # type: ignore[index]
        self.assertIn("PRECHECK_FAILED", outer_catch_text)

        # 3. Apply rollback order & cert kept on failed restore restart (via AST inside rollback try/catch)
        outer_catch_start = int(outer["catches"][0]["start"])  # type: ignore[index,arg-type]
        outer_catch_end = int(outer["catches"][0]["end"])  # type: ignore[index,arg-type]
        rollback_trys = [
            t for t in trys
            if int(t["start"]) > outer_catch_start and int(t["end"]) < outer_catch_end  # type: ignore[arg-type]
        ]
        self.assertEqual(len(rollback_trys), 1, "Expected inner try/catch inside Apply rollback handler")
        rb_try = rollback_trys[0]
        rb_body_start = int(rb_try["body_start"])  # type: ignore[arg-type]
        rb_body_end = int(rb_try["body_end"])  # type: ignore[arg-type]
        rb_body_cmds = [
            c for c in commands
            if rb_body_start <= int(c["start"]) <= rb_body_end  # type: ignore[arg-type]
        ]

        def _first_offset(cmd_list: list[dict[str, object]], name: str) -> int:
            hits = [int(c["start"]) for c in cmd_list if c.get("name") == name]  # type: ignore[arg-type]
            self.assertTrue(hits, f"Missing command {name} in AST block")
            return hits[0]

        off_restore = _first_offset(rb_body_cmds, "Restore-WrittenRegistryValues")
        off_verify = _first_offset(rb_body_cmds, "Verify-RestoredRegistrySnapshots")
        off_restart = _first_offset(rb_body_cmds, "Restart-Service")
        off_wait = _first_offset(rb_body_cmds, "Wait-SqlRestartAndVerify")
        off_delcert = _first_offset(rb_body_cmds, "Remove-ImportedCertAndKey")
        self.assertTrue(
            off_restore < off_verify < off_restart < off_wait < off_delcert,
            "Apply rollback must execute restore -> read-back verify -> restart -> wait -> Remove-ImportedCertAndKey",
        )

        # If restore or post-restore restart throws, control jumps to rb_try's catch -> cert MUST NOT be deleted
        rb_catch_start = int(rb_try["catches"][0]["start"])  # type: ignore[index,arg-type]
        rb_catch_end = int(rb_try["catches"][0]["end"])  # type: ignore[index,arg-type]
        rb_catch_cmds = [
            c for c in commands
            if rb_catch_start <= int(c["start"]) <= rb_catch_end  # type: ignore[arg-type]
        ]
        self.assertFalse(
            any(c.get("name") == "Remove-ImportedCertAndKey" for c in rb_catch_cmds),
            "Failed restore/restart catch must KEEP cert/key (no Remove-ImportedCertAndKey)",
        )
        self.assertIn("CRASHED", str(rb_try["catches"][0]["text"]))  # type: ignore[index]
        self.assertIn("MANUAL_RECOVERY", str(rb_try["catches"][0]["text"]))  # type: ignore[index]

        # 4. Undo order inside outer try body
        undo_idx = text.index("elseif ($Mode -eq 'Undo')")
        undo_cmds = [
            c for c in commands
            if undo_idx < int(c["start"]) <= outer_body_end  # type: ignore[arg-type]
        ]
        u_restore = _first_offset(undo_cmds, "Restore-WrittenRegistryValues")
        u_verify = _first_offset(undo_cmds, "Verify-RestoredRegistrySnapshots")
        u_restart = _first_offset(undo_cmds, "Restart-Service")
        u_wait = _first_offset(undo_cmds, "Wait-SqlRestartAndVerify")
        u_delcert = _first_offset(undo_cmds, "Remove-ImportedCertAndKey")
        u_delstate = _first_offset(undo_cmds, "Remove-Item")
        self.assertTrue(
            u_restore < u_verify < u_restart < u_wait < u_delcert < u_delstate,
            "Undo must execute restore -> verify -> restart -> wait -> delete cert -> delete state",
        )

        # 5. Additional safety checks: write-once, atomic Move-Item, thumbprint-only, port/excluded, IpAddress, LoginMode, icacls R, delkey exit, dependents
        self.assertIn("Move-Item -LiteralPath $tmpPath -Destination $Path -Force", text)
        self.assertIn('Cert:\\LocalMachine\\My\\$Thumbprint', text)
        self.assertNotRegex(text, re.compile(r"Remove-Item.*Subject", re.IGNORECASE))
        self.assertIn("Get-NetTCPConnection -LocalPort $Port", text)
        self.assertIn("excludedportrange", text)
        self.assertIn("IpAddress", text)
        self.assertNotIn("IP12", text)
        self.assertIn("'LoginMode'", text)
        self.assertIn("Remove-RegistryValueIfPresent", text)
        self.assertIn("Get-CertKeyContainerInfo", text)
        self.assertIn("certutil_delkey_exit=", text)
        self.assertIn("icacls read-back failed", text)
        self.assertIn("Get-DependentServiceStates", text)
        self.assertIn("Restore-DependentServices", text)
        # Key container capture occurs before certutil -store check
        self.assertLess(text.index("Get-CertKeyContainerInfo -Cert"), text.index("'-store', 'My'"))

    def test_reglib_pure_powershell_json_roundtrip_and_kind_converter(self) -> None:
        self.assertTrue(_REGLIB_PS1.is_file(), f"Missing {_REGLIB_PS1}")
        ast_info = _parse_ps1_ast(_REGLIB_PS1)
        self.assertEqual(ast_info["error_count"], 0)

        ps_test = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. $env:REGLIB_PATH

$binOrig = [byte[]]@(0x01, 0xA5, 0xFF, 0x00, 0x42)
$multiOrig = [string[]]@('alpha', 'beta', 'gamma')

$snap = @(
    @{
        subkey = 'SOFTWARE\Test\Key'
        values = @{
            (ConvertTo-SnapshotValueKey -Name '') = @{ kind = 'String'; value = Encode-RegistryValueForJson -Value 'default-val' -Kind 'String' }
            'DwVal' = @{ kind = 'DWord'; value = Encode-RegistryValueForJson -Value 14330 -Kind 'DWord' }
            'QwVal' = @{ kind = 'QWord'; value = Encode-RegistryValueForJson -Value ([long]5000000000) -Kind 'QWord' }
            'StrVal' = @{ kind = 'String'; value = Encode-RegistryValueForJson -Value '' -Kind 'String' }
            'ExpVal' = @{ kind = 'ExpandString'; value = Encode-RegistryValueForJson -Value '%ProgramData%\x' -Kind 'ExpandString' }
            'MultiVal' = @{ kind = 'MultiString'; value = Encode-RegistryValueForJson -Value $multiOrig -Kind 'MultiString' }
            'BinVal' = @{ kind = 'Binary'; value = Encode-RegistryValueForJson -Value $binOrig -Kind 'Binary' }
        }
    }
)

$json = $snap | ConvertTo-Json -Depth 10
$parsed = @($json | ConvertFrom-Json)
$vals = $parsed[0].values

$dw = Convert-RegistryValueForKind -Value $vals.DwVal.value -Kind 'DWord'
$qw = Convert-RegistryValueForKind -Value $vals.QwVal.value -Kind 'QWord'
$str = Convert-RegistryValueForKind -Value $vals.StrVal.value -Kind 'String'
$exp = Convert-RegistryValueForKind -Value $vals.ExpVal.value -Kind 'ExpandString'
$multi = Convert-RegistryValueForKind -Value $vals.MultiVal.value -Kind 'MultiString'
$bin = Convert-RegistryValueForKind -Value $vals.BinVal.value -Kind 'Binary'
$defKey = ConvertFrom-SnapshotValueKey -Key '__DEFAULT__'

$sameCmp = Compare-RegistrySnapshots -ExpectedSnapshots $parsed -ActualSnapshots $parsed

# Mutated snapshot with added value and changed binary
$mutated = @($json | ConvertFrom-Json)
$mutated[0].values | Add-Member -NotePropertyName 'UnexpectedAdded' -NotePropertyValue ([pscustomobject]@{ kind = 'DWord'; value = 1 })
$mutated[0].values.BinVal.value = [Convert]::ToBase64String([byte[]]@(0x99))
$diffCmp = Compare-RegistrySnapshots -ExpectedSnapshots $parsed -ActualSnapshots $mutated

@{
    dw_type = $dw.GetType().FullName
    dw_val = $dw
    qw_type = $qw.GetType().FullName
    qw_val = $qw
    str_type = $str.GetType().FullName
    str_val = $str
    exp_val = $exp
    multi_type = $multi.GetType().FullName
    multi_len = $multi.Length
    bin_type = $bin.GetType().FullName
    bin_hex = ([BitConverter]::ToString($bin))
    default_key_empty = ($defKey -eq '')
    same_equal = $sameCmp.equal
    diff_equal = $diffCmp.equal
    diff_list = $diffCmp.diffs
} | ConvertTo-Json -Depth 6
"""
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_test],
            text=True,
            capture_output=True,
            check=True,
            env={**os.environ, "REGLIB_PATH": str(_REGLIB_PS1)},
        )
        res = json.loads(proc.stdout)
        self.assertEqual(res["dw_type"], "System.Int32")
        self.assertEqual(res["dw_val"], 14330)
        self.assertEqual(res["qw_type"], "System.Int64")
        self.assertEqual(res["qw_val"], 5000000000)
        self.assertEqual(res["str_type"], "System.String")
        self.assertEqual(res["str_val"], "")
        self.assertEqual(res["exp_val"], r"%ProgramData%\x")
        self.assertEqual(res["multi_type"], "System.String[]")
        self.assertEqual(res["multi_len"], 3)
        self.assertEqual(res["bin_type"], "System.Byte[]")
        self.assertEqual(res["bin_hex"], "01-A5-FF-00-42")
        self.assertTrue(res["default_key_empty"])
        self.assertTrue(res["same_equal"])
        self.assertFalse(res["diff_equal"])
        diffs = res["diff_list"]
        self.assertTrue(any("added_value" in d and "UnexpectedAdded" in d for d in diffs))
        self.assertTrue(any("value_mismatch" in d and "BinVal" in d for d in diffs))

    def test_launcher_and_db_ps1_parse_cleanly(self) -> None:
        for path in (_RUN_PS1, _DB_PS1):
            self.assertTrue(path.is_file(), f"Missing {path}")
            ast_info = _parse_ps1_ast(path)
            self.assertEqual(ast_info["error_count"], 0, f"Parse errors in {path}")
            self.assertNotIn("Password", [str(p) for p in ast_info["params"]])  # type: ignore[index]

        run_text = _RUN_PS1.read_text(encoding="utf-8")
        self.assertIn("-WindowStyle Hidden", run_text)
        self.assertIn("1223", run_text)
        self.assertIn("NO_ELEVATION", run_text)
        self.assertIn("TIMEOUT_RUNNING", run_text)
        # Finding 10: stale ResultPath archived before Start-Process
        self.assertIn(".old-", run_text)
        self.assertLess(run_text.index(".old-"), run_text.index("Start-Process"))

        db_text = _DB_PS1.read_text(encoding="utf-8")
        self.assertIn("[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)", db_text)

    def test_fixture_sql_grep_safety(self) -> None:
        self.assertTrue(_FIXTURE_SQL.is_file(), f"Missing {_FIXTURE_SQL}")
        sql = _FIXTURE_SQL.read_text(encoding="utf-8")
        lower = sql.lower()
        for forbidden in ("sp_configure", "alter server configuration", "xp_", "openrowset", "opendatasource"):
            self.assertNotIn(forbidden, lower, f"Forbidden SQL construct found: {forbidden}")
        self.assertIn("AutoRAG_G1_Test", sql)
        self.assertIn("autorag_ro", sql)
        dbs = set(re.findall(r"(?i)(?:CREATE\s+DATABASE|USE)\s+\[?([A-Za-z0-9_]+)\]?", sql))
        self.assertEqual(dbs, {"AutoRAG_G1_Test"})

    def test_pki_generator_10yr_san_leaf_only_and_zero_plaintext_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pki_dir = Path(tmp) / "sql_test_pki"
            res = generate_sql_test_pki(
                pki_dir,
                hostname="localhost",
                computer_name="DEVBOX-TEST",
                ip_addresses=("127.0.0.1",),
                valid_days=3650,
                protect_dpapi=True,
            )
            ca_pem = Path(res["ca_pem"])
            pfx_path = Path(res["pfx_path"])
            dpapi_path = Path(res["dpapi_path"])
            self.assertTrue(ca_pem.is_file())
            self.assertTrue(pfx_path.is_file())
            self.assertTrue(dpapi_path.is_file())

            leftovers_before = check_pki_leftovers(pki_dir)
            self.assertEqual(leftovers_before["private_key_hits"], [])
            self.assertEqual(leftovers_before["key_files"], [])
            self.assertEqual(leftovers_before["private_key_grep_exit"], 1)
            self.assertEqual(leftovers_before["key_or_pfx_exit"], 0)

            unprotect_cmd = (
                "Add-Type -AssemblyName System.Security; "
                "$b = [IO.File]::ReadAllBytes($env:DPAPI_IN_PATH); "
                "$p = [Security.Cryptography.ProtectedData]::Unprotect($b, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser); "
                "[Text.Encoding]::UTF8.GetString($p)"
            )
            pw = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", unprotect_cmd],
                text=True,
                env={**os.environ, "DPAPI_IN_PATH": str(dpapi_path)},
            ).strip()
            priv_key, leaf_cert, extra_cas = pkcs12.load_key_and_certificates(pfx_path.read_bytes(), pw.encode("utf-8"))
            self.assertIsNotNone(priv_key)
            self.assertIsNotNone(leaf_cert)
            self.assertEqual(extra_cas, [])
            assert leaf_cert is not None

            self.assertGreaterEqual(leaf_cert.not_valid_after_utc, datetime.now(timezone.utc) + timedelta(days=365 * 9))

            san = leaf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            dns_names = set(san.get_values_for_type(x509.DNSName))
            ip_addrs = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
            self.assertEqual(dns_names, {"localhost", "DEVBOX-TEST"})
            self.assertEqual(ip_addrs, {"127.0.0.1"})

            pfx_path.unlink()
            dpapi_path.unlink()
            leftovers_after = check_pki_leftovers(pki_dir)
            self.assertTrue(leftovers_after["clean"])
            self.assertEqual(leftovers_after["private_key_grep_exit"], 1)
            self.assertEqual(leftovers_after["key_or_pfx_exit"], 1)

    def test_strong_password_generator_meets_policy_and_3_of_4_classes(self) -> None:
        symbols = set("!@#$%^&*()-_=+[]")
        for _ in range(20):
            pw = generate_strong_password(36)
            self.assertGreaterEqual(len(pw), 32)
            self.assertLessEqual(len(pw), 128)
            classes = sum(
                [
                    any(c in string.ascii_uppercase for c in pw),
                    any(c in string.ascii_lowercase for c in pw),
                    any(c in string.digits for c in pw),
                    any(c in symbols for c in pw),
                ]
            )
            self.assertGreaterEqual(classes, 3)


if __name__ == "__main__":
    unittest.main()
