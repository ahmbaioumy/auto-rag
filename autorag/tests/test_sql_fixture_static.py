"""Targeted PowerShell AST, pure-PS reglib round-trip, fixture SQL grep, and PKI tests (WO-G1-SQL S2 fix1b).

Behavioral admin invariants (Apply/Undo/rollback/pre-checks/cert-keep-on-restore-fail/14-DB wait)
are tested directly against a scratch HKCU tree in test_sql_fixture_behavior.py.
This module keeps only AST/static checks that add independent value (parse safety, no password
parameter, single-quoted service names, Add-Type before ProtectedData, fixture SQL grep, PKI).
"""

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

from autorag.testsupport.native_tools import powershell_env, powershell_path
from autorag.testsupport.sql_fixture_driver import generate_strong_password
from autorag.testsupport.tds_fixtures import (
    check_pki_leftovers,
    generate_sql_test_pki,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_ADMIN_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_admin.ps1"
_CORE_PSM1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_core.psm1"
_REGLIB_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_reglib.ps1"
_RUN_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_run.ps1"
_DB_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_db.ps1"
_FIXTURE_SQL = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture.sql"


def _parse_ps1_ast(ps1_path: Path) -> dict[str, object]:
    """Parse a .ps1/.psm1 file via PowerShell's native Language.Parser AST (no execution)."""
    script = r"""
$errors = $null; $tokens = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:PS1_PATH, [ref]$tokens, [ref]$errors)
$params = @()
if ($ast.ParamBlock) {
    $params = @($ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath })
}
$dqs = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.ExpandableStringExpressionAst] }, $true) | ForEach-Object { $_.Value })
$cmds = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) | ForEach-Object {
    @{
        name = $_.GetCommandName()
        text = $_.Extent.Text
        start = $_.Extent.StartOffset
    }
})
$types = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.TypeExpressionAst] }, $true) | ForEach-Object {
    @{
        name = $_.TypeName.FullName
        start = $_.Extent.StartOffset
    }
})
@{
    error_count = @($errors).Count
    params = $params
    expandable_strings = $dqs
    commands = $cmds
    types = $types
} | ConvertTo-Json -Depth 6
"""
    proc = subprocess.run(
        [powershell_path(), "-NoProfile", "-Command", script],
        text=True,
        capture_output=True,
        check=True,
        env=powershell_env({"PS1_PATH": str(ps1_path)}),
    )
    return json.loads(proc.stdout)


class TestSqlFixtureStaticAndPki(unittest.TestCase):
    def test_all_ps_scripts_parse_no_password_param_and_single_quoted_service_names(self) -> None:
        for path in (_ADMIN_PS1, _CORE_PSM1, _REGLIB_PS1, _RUN_PS1, _DB_PS1):
            self.assertTrue(path.is_file(), f"Missing {path}")
            ast_info = _parse_ps1_ast(path)
            self.assertEqual(ast_info["error_count"], 0, f"PowerShell parse errors in {path}")
            params = [str(p) for p in ast_info["params"]]  # type: ignore[index]
            self.assertNotIn("Password", params, f"Plaintext Password parameter forbidden in {path}")
            self.assertNotIn("PlainPassword", params, f"PlainPassword parameter forbidden in {path}")
            for dq in ast_info["expandable_strings"]:  # type: ignore[index]
                self.assertNotIn(
                    "$SQLEXPRESS",
                    str(dq),
                    f"Unescaped $SQLEXPRESS in expandable string in {path.name}: {dq}",
                )

        admin_ast = _parse_ps1_ast(_ADMIN_PS1)
        self.assertEqual(
            [str(p) for p in admin_ast["params"]],  # type: ignore[index]
            ["Mode", "PfxPath", "PfxPasswordPath", "StatePath", "ResultPath", "RepoRoot", "ExpectedUserSid"],
        )

        # Add-Type -AssemblyName System.Security precedes first ProtectedData type use in core module
        core_ast = _parse_ps1_ast(_CORE_PSM1)
        commands: list[dict[str, object]] = core_ast["commands"]  # type: ignore[assignment]
        types: list[dict[str, object]] = core_ast["types"]  # type: ignore[assignment]
        add_type_cmds = [
            c for c in commands
            if str(c.get("name", "")).lower() == "add-type" and "System.Security" in str(c.get("text", ""))
        ]
        pd_types = [t for t in types if "ProtectedData" in str(t.get("name", ""))]
        self.assertTrue(add_type_cmds, "Missing Add-Type -AssemblyName System.Security in core module")
        self.assertTrue(pd_types, "Missing Security.Cryptography.ProtectedData in core module")
        self.assertLess(
            int(add_type_cmds[0]["start"]),  # type: ignore[arg-type]
            int(pd_types[0]["start"]),  # type: ignore[arg-type]
            "Add-Type -AssemblyName System.Security must precede ProtectedData usage",
        )

    def test_reglib_pure_powershell_json_roundtrip_and_kind_converter(self) -> None:
        ps_test = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. $env:REGLIB_PATH

$binOrig = [byte[]]@(0x01, 0xA5, 0xFF, 0x00, 0x42)
$multiOrig = [string[]]@('alpha', 'beta', 'gamma')
$multiEmpty = [string[]]@()
$multiSingle = [string[]]@('solo-item')

$snap = @(
    @{
        subkey = 'SOFTWARE\Test\Key'
        values = @{
            (ConvertTo-SnapshotValueKey -Name '') = @{ kind = 'String'; value = Encode-RegistryValueForJson -Value 'default-val' -Kind 'String' }
            'DwVal' = @{ kind = 'DWord'; value = Encode-RegistryValueForJson -Value 14330 -Kind 'DWord' }
            'QwVal' = @{ kind = 'QWord'; value = Encode-RegistryValueForJson -Value ([long]5000000000) -Kind 'QWord' }
            'StrVal' = @{ kind = 'String'; value = Encode-RegistryValueForJson -Value '' -Kind 'String' }
            'ExpVal' = @{ kind = 'ExpandString'; value = Encode-RegistryValueForJson -Value '%ProgramData%\x' -Kind 'ExpandString' }
            'EmptyMulti' = @{ kind = 'MultiString'; value = [string[]](Encode-RegistryValueForJson -Value $multiEmpty -Kind 'MultiString') }
            'SingleMulti' = @{ kind = 'MultiString'; value = [string[]](Encode-RegistryValueForJson -Value $multiSingle -Kind 'MultiString') }
            'MultiVal' = @{ kind = 'MultiString'; value = [string[]](Encode-RegistryValueForJson -Value $multiOrig -Kind 'MultiString') }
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
$multi0 = Convert-RegistryValueForKind -Value $vals.EmptyMulti.value -Kind 'MultiString'
$multi1 = Convert-RegistryValueForKind -Value $vals.SingleMulti.value -Kind 'MultiString'
$bin = Convert-RegistryValueForKind -Value $vals.BinVal.value -Kind 'Binary'
$defKey = ConvertFrom-SnapshotValueKey -Key '__DEFAULT__'

$sameCmp = Compare-RegistrySnapshots -ExpectedSnapshots $parsed -ActualSnapshots $parsed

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
    multi0_type = $multi0.GetType().FullName
    multi0_len = $multi0.Length
    multi1_type = $multi1.GetType().FullName
    multi1_len = $multi1.Length
    json_has_empty_array = ($json -match '"EmptyMulti"\s*:\s*\{\s*"value"\s*:\s*\[\s*\]|"EmptyMulti"\s*:\s*\{\s*"kind"\s*:\s*"MultiString"\s*,\s*"value"\s*:\s*\[\s*\]')
    bin_type = $bin.GetType().FullName
    bin_hex = ([BitConverter]::ToString($bin))
    default_key_empty = ($defKey -eq '')
    same_equal = $sameCmp.equal
    diff_equal = $diffCmp.equal
    diff_list = $diffCmp.diffs
} | ConvertTo-Json -Depth 6
"""
        proc = subprocess.run(
            [powershell_path(), "-NoProfile", "-Command", ps_test],
            text=True,
            capture_output=True,
            check=True,
            env=powershell_env({"REGLIB_PATH": str(_REGLIB_PS1)}),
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
        self.assertEqual(res["multi0_type"], "System.String[]")
        self.assertEqual(res["multi0_len"], 0)
        self.assertEqual(res["multi1_type"], "System.String[]")
        self.assertEqual(res["multi1_len"], 1)
        self.assertTrue(res["json_has_empty_array"])
        self.assertEqual(res["bin_type"], "System.Byte[]")
        self.assertEqual(res["bin_hex"], "01-A5-FF-00-42")
        self.assertTrue(res["default_key_empty"])
        self.assertTrue(res["same_equal"])
        self.assertFalse(res["diff_equal"])
        diffs = res["diff_list"]
        self.assertTrue(any("added_value" in d and "UnexpectedAdded" in d for d in diffs))
        self.assertTrue(any("value_mismatch" in d and "BinVal" in d for d in diffs))

    def test_no_bare_native_tool_names_in_fixture_scripts(self) -> None:
        bare = {"certutil", "icacls", "netsh", "whoami", "powershell", "sqlcmd", "reg", "sc", "net", "cmd"}
        for path in (_ADMIN_PS1, _CORE_PSM1, _REGLIB_PS1, _RUN_PS1, _DB_PS1):
            ast_info = _parse_ps1_ast(path)
            for c in ast_info["commands"]:  # type: ignore[union-attr]
                name = str(c.get("name", "")).lower()
                stem = name[:-4] if name.endswith(".exe") else name
                self.assertNotIn(stem, bare, f"Bare native call '{name}' in {path.name}: {c.get('text')}")
            src = path.read_text(encoding="utf-8")
            code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
            self.assertIsNone(
                re.search(r"(?i)-FilePath\s+['\"]?(?:certutil|icacls|netsh|whoami|powershell|sqlcmd)(?:\.exe)?['\"]?(?:\s|$)", code),
                f"Bare -FilePath native name in {path.name}",
            )
            self.assertIsNone(
                re.search(r"(?im)^\s*&?\s*['\"]?(?:certutil|icacls|netsh|whoami|powershell|sqlcmd)(?:\.exe)?['\"]?\s", code),
                f"Bare native invocation at line start in {path.name}",
            )
        run_src = _RUN_PS1.read_text(encoding="utf-8")
        self.assertNotIn("whoami", "\n".join(ln for ln in run_src.splitlines() if not ln.lstrip().startswith("#")))
        self.assertIn("Get-FixtureLaunchPlan", run_src)

    def test_fixtures_have_no_user_identifiers(self) -> None:
        fixtures = _REPO_ROOT / "autorag" / "tests" / "fixtures" / "real_outputs"
        user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
        needles = ["C:\\Users\\", "c:\\users\\", "S-1-5-21-"]
        if user:
            needles.append(user.lower())
        files = [p for p in fixtures.rglob("*") if p.is_file()]
        self.assertTrue(files)
        for p in files:
            text = p.read_bytes().decode("utf-8", errors="replace").lower()
            for n in needles:
                self.assertNotIn(n.lower(), text, f"{p.name} leaks {n!r}")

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
                [powershell_path(), "-NoProfile", "-Command", unprotect_cmd],
                text=True,
                env=powershell_env({"DPAPI_IN_PATH": str(dpapi_path)}),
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
