"""Static AST/text checks for WO-G1-SQL PowerShell scripts, fixture SQL, and PKI hygiene (S2)."""

from __future__ import annotations

import json
import os
import re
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
_RUN_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_run.ps1"
_DB_PS1 = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture_db.ps1"
_FIXTURE_SQL = _REPO_ROOT / "PROJECT_HQ" / "tools" / "sql_test_fixture.sql"


def _parse_ps1_ast(ps1_path: Path) -> dict[str, object]:
    """Parse a .ps1 file via PowerShell's native Language.Parser AST (no execution)."""
    script = (
        "$errors = $null; $tokens = $null; "
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:PS1_PATH, [ref]$tokens, [ref]$errors); "
        "$params = @(); if ($ast.ParamBlock) { $params = @($ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath }) }; "
        "$funcs = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) | ForEach-Object { $_.Name }); "
        "$trys = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.TryStatementAst] }, $true)).Count; "
        "$dqs = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.ExpandableStringExpressionAst] }, $true) | ForEach-Object { $_.Value }); "
        "@{ error_count = @($errors).Count; params = $params; functions = $funcs; try_count = $trys; expandable_strings = $dqs } | ConvertTo-Json -Depth 5"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        text=True,
        capture_output=True,
        check=True,
        env={**os.environ, "PS1_PATH": str(ps1_path)},
    )
    return json.loads(proc.stdout)


class TestSqlFixtureStaticAndPki(unittest.TestCase):
    def test_admin_ps1_ast_and_safety_invariants(self) -> None:
        self.assertTrue(_ADMIN_PS1.is_file(), f"Missing {_ADMIN_PS1}")
        ast_info = _parse_ps1_ast(_ADMIN_PS1)
        self.assertEqual(ast_info["error_count"], 0, "PowerShell parse errors in admin script")

        params = [str(p) for p in ast_info["params"]]  # type: ignore[index]
        # No plaintext password parameter (only PfxPasswordPath pointing to DPAPI file)
        self.assertNotIn("Password", params)
        self.assertNotIn("PlainPassword", params)
        self.assertEqual(
            params,
            ["Mode", "PfxPath", "PfxPasswordPath", "StatePath", "ResultPath", "RepoRoot"],
        )

        # Service names must be single-quoted (never unescaped $SQLEXPRESS in expandable strings)
        for dq in ast_info["expandable_strings"]:  # type: ignore[index]
            self.assertNotIn("$SQLEXPRESS", str(dq), f"Unescaped $SQLEXPRESS in double-quoted string: {dq}")

        text = _ADMIN_PS1.read_text(encoding="utf-8")
        self.assertIn("'MSSQL$SQLEXPRESS'", text)
        self.assertIn("'NT Service\\MSSQL$SQLEXPRESS'", text)

        # Write-once state + atomic tmp -> Move-Item
        self.assertIn("Test-Path -LiteralPath $StatePath", text)
        self.assertIn("Move-Item -LiteralPath $tmpPath -Destination $Path -Force", text)

        # try/catch rollback present
        self.assertGreaterEqual(int(ast_info["try_count"]), 1)  # type: ignore[arg-type]
        self.assertIn("ROLLED_BACK", text)

        # Deletion by thumbprint only (never by subject)
        self.assertIn('Cert:\\LocalMachine\\My\\$Thumbprint', text)
        self.assertNotRegex(text, re.compile(r"Remove-Item.*Subject", re.IGNORECASE))

        # Rollback & Undo order: restore registry -> read back & compare -> restart & verify -> delete cert
        self.assertIn("Restore-RegistrySnapshots", text)
        self.assertIn("Registry verification failed", text)
        undo_section = text.split("elseif ($Mode -eq 'Undo')", 1)[1]
        idx_restore = undo_section.index("Restore-RegistrySnapshots")
        idx_restart = undo_section.index("Restart-Service")
        idx_delcert = undo_section.index("Remove-ImportedCertAndKey")
        self.assertLess(idx_restore, idx_restart)
        self.assertLess(idx_restart, idx_delcert)

        # Port & excluded-range pre-check
        self.assertIn("Get-NetTCPConnection -LocalPort $Port", text)
        self.assertIn("netsh int ipv4 show excludedportrange protocol=tcp", text)

        # 127.0.0.1 lookup by IpAddress, not hardcoded IP12
        self.assertIn("IpAddress", text)
        self.assertNotIn("IP12", text)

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
        # Ensure no other CREATE DATABASE / USE target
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

            # G1: No plaintext private key anywhere under pki_dir
            leftovers_before = check_pki_leftovers(pki_dir)
            self.assertEqual(leftovers_before["private_key_hits"], [])
            self.assertEqual(leftovers_before["key_files"], [])
            self.assertEqual(leftovers_before["private_key_grep_exit"], 1)
            self.assertEqual(leftovers_before["key_or_pfx_exit"], 0)  # srv.pfx present before import

            # Unprotect DPAPI password via PowerShell and load leaf-only PFX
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
            self.assertEqual(extra_cas, [])  # leaf-only PFX (cas=None)
            assert leaf_cert is not None

            # 10-year lifetime
            self.assertGreaterEqual(leaf_cert.not_valid_after_utc, datetime.now(timezone.utc) + timedelta(days=365 * 9))

            # SANs include localhost, computer name, and 127.0.0.1
            san = leaf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            dns_names = set(san.get_values_for_type(x509.DNSName))
            ip_addrs = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
            self.assertEqual(dns_names, {"localhost", "DEVBOX-TEST"})
            self.assertEqual(ip_addrs, {"127.0.0.1"})

            # Simulate post-import cleanup
            pfx_path.unlink()
            dpapi_path.unlink()
            leftovers_after = check_pki_leftovers(pki_dir)
            self.assertTrue(leftovers_after["clean"])
            self.assertEqual(leftovers_after["private_key_grep_exit"], 1)
            self.assertEqual(leftovers_after["key_or_pfx_exit"], 1)

    def test_strong_password_generator_meets_policy(self) -> None:
        pw = generate_strong_password(36)
        self.assertGreaterEqual(len(pw), 32)
        self.assertLessEqual(len(pw), 128)


if __name__ == "__main__":
    unittest.main()
