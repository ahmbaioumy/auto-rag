"""Unit tests for hardened private GitHub Actions CI workflow (WO-G1 Step 12)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_WORKFLOW_PATH = _REPO_ROOT / ".github" / "workflows" / "g1-ci.yml"
_REQUIREMENTS_CI_PATH = _REPO_ROOT / "autorag" / "requirements-ci.txt"
_OFFLINE_MANIFEST_PATH = _REPO_ROOT / "autorag" / "manifests" / "offline_manifest.json"

_SHA40_RE = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-/]+@[0-9a-f]{40}$")
_REQ_LINE_RE = re.compile(r"^([A-Za-z0-9_.\-]+)==([A-Za-z0-9_.\-+]+)\s*\\?$")
_HASH_LINE_RE = re.compile(r"^\s*--hash=sha256:([0-9a-f]{64})\s*$")

_REQUIRED_SYNTHETIC_TESTS = (
    "test_config",
    "test_pack_validator",
    "test_core_purity",
    "test_egress_and_audit",
    "test_sql_guard",
    "test_sql_connector",
    "test_oi35_pytds_tls",
    "test_c3_company_api",
    "test_literal_scan",
    "test_ci_workflow",
    "test_live_sql_proof",
    "test_sql_fixture_static",
    "test_sql_fixture_behavior",
    "test_g2_fixture_static",
    "test_g2_sensitive",
    "test_g2_discovery",
    "test_g2_join_evidence",
    "test_g2_report",
    "test_g2_catalog_golden",
    "test_engine_import_guard",
    "test_native_tools",
    "test_tds_tls_getters",
    "test_g3_definition",
    "test_g3_fixture",
    "test_g3_formula",
    "test_g3_import",
    "test_g3_metrics",
    "test_g3_model",
    "test_g3_report",
    "test_g3_resolve",
    "test_g3_store",
)


def _load_workflow() -> tuple[str, dict[str, Any]]:
    if not _WORKFLOW_PATH.is_file():
        raise FileNotFoundError(f"Missing CI workflow: {_WORKFLOW_PATH}")
    raw = _WORKFLOW_PATH.read_text(encoding="utf-8")
    # PyYAML parses unquoted `on:` as boolean True; handle both `True` and `"on"`.
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise AssertionError("Workflow YAML must parse to a mapping")
    return raw, data


class TestCIWorkflow(unittest.TestCase):
    def test_1_runs_on_windows_latest(self) -> None:
        _raw, wf = _load_workflow()
        jobs = wf.get("jobs", {})
        self.assertTrue(jobs, "Workflow must define at least one job")
        for job_name, job in jobs.items():
            self.assertEqual(job.get("runs-on"), "windows-latest", f"Job {job_name} must run on windows-latest")

    def test_2_minimal_permissions_contents_read(self) -> None:
        _raw, wf = _load_workflow()
        self.assertEqual(wf.get("permissions"), {"contents": "read"})

    def test_3_safe_triggers_push_and_pull_request_only(self) -> None:
        _raw, wf = _load_workflow()
        triggers = wf.get("on", wf.get(True))
        self.assertIsInstance(triggers, dict, "Triggers must be a mapping")
        self.assertEqual(set(triggers.keys()), {"push", "pull_request"})

    def test_4_all_uses_pinned_to_40_hex_sha(self) -> None:
        _raw, wf = _load_workflow()
        uses_list: list[str] = []
        for job in wf.get("jobs", {}).values():
            for step in job.get("steps", []):
                if "uses" in step:
                    uses_list.append(str(step["uses"]).strip())
        self.assertGreaterEqual(len(uses_list), 2, "Expected at least checkout and setup-python actions")
        for uses in uses_list:
            self.assertRegex(uses, _SHA40_RE, f"Action '{uses}' must be pinned to a 40-hex commit SHA")

    def test_5_checkout_persist_credentials_false(self) -> None:
        _raw, wf = _load_workflow()
        found_checkout = False
        for job in wf.get("jobs", {}).values():
            for step in job.get("steps", []):
                uses = str(step.get("uses", ""))
                if uses.startswith("actions/checkout@"):
                    found_checkout = True
                    with_cfg = step.get("with", {})
                    self.assertIs(
                        with_cfg.get("persist-credentials"),
                        False,
                        "actions/checkout must set persist-credentials: false",
                    )
        self.assertTrue(found_checkout, "Workflow must include actions/checkout")

    def test_6_zero_secrets_references(self) -> None:
        raw, _wf = _load_workflow()
        self.assertNotIn("secrets.", raw, "Private G1 CI workflow must not reference secrets.*")

    def test_7_setup_uses_require_hashes_and_only_binary(self) -> None:
        raw, wf = _load_workflow()
        self.assertIn("--require-hashes", raw)
        self.assertIn("--only-binary=:all:", raw)
        self.assertIn("-r autorag/requirements-ci.txt", raw)
        setup_runs = [
            str(step.get("run", ""))
            for job in wf.get("jobs", {}).values()
            for step in job.get("steps", [])
            if "pip install" in str(step.get("run", ""))
        ]
        self.assertTrue(setup_runs, "Expected a pip install step")
        for cmd in setup_runs:
            self.assertIn("--require-hashes", cmd)
            self.assertIn("--only-binary=:all:", cmd)
            self.assertIn("-r autorag/requirements-ci.txt", cmd)

    def test_8_requirements_ci_hash_parity_with_offline_manifest(self) -> None:
        manifest = json.loads(_OFFLINE_MANIFEST_PATH.read_text(encoding="utf-8"))
        manifest_wheels: dict[tuple[str, str], str] = {}
        for asset in manifest.get("assets", []):
            if asset.get("category") == "wheel":
                asset_id = str(asset["asset_id"])
                pkg, ver = asset_id.split("==", 1)
                manifest_wheels[(pkg.lower().replace("-", "_"), ver)] = str(asset["sha256"]).lower()

        lines = _REQUIREMENTS_CI_PATH.read_text(encoding="utf-8").splitlines()
        parsed_reqs: list[tuple[str, str, str]] = []
        idx = 0
        while idx < len(lines):
            line = lines[idx].strip()
            if not line or line.startswith("#"):
                idx += 1
                continue
            m_req = _REQ_LINE_RE.match(line)
            self.assertIsNotNone(m_req, f"Unparseable requirement line: {line}")
            assert m_req is not None
            pkg, ver = m_req.group(1), m_req.group(2)
            idx += 1
            self.assertLess(idx, len(lines), f"Missing --hash line for {pkg}=={ver}")
            m_hash = _HASH_LINE_RE.match(lines[idx])
            self.assertIsNotNone(m_hash, f"Expected --hash=sha256 line for {pkg}=={ver}, got {lines[idx]}")
            assert m_hash is not None
            parsed_reqs.append((pkg.lower().replace("-", "_"), ver, m_hash.group(1).lower()))
            idx += 1

        self.assertGreater(len(parsed_reqs), 0)
        for norm_pkg, ver, sha in parsed_reqs:
            self.assertIn((norm_pkg, ver), manifest_wheels, f"{norm_pkg}=={ver} missing from offline_manifest.json")
            self.assertEqual(sha, manifest_wheels[(norm_pkg, ver)], f"SHA-256 mismatch for {norm_pkg}=={ver}")

    def test_9_offline_env_and_synthetic_model_free_test_scope(self) -> None:
        raw, wf = _load_workflow()
        test_steps = [
            step
            for job in wf.get("jobs", {}).values()
            for step in job.get("steps", [])
            if "unittest" in str(step.get("run", "")) or "check_kit.py" in str(step.get("run", ""))
        ]
        self.assertTrue(test_steps, "Workflow must run synthetic unit tests")
        combined_env: dict[str, str] = {}
        combined_run = []
        for step in test_steps:
            for k, v in (step.get("env") or {}).items():
                combined_env[str(k)] = str(v)
            combined_run.append(str(step.get("run", "")))

        for env_key, env_val in (
            ("HF_HUB_OFFLINE", "1"),
            ("TRANSFORMERS_OFFLINE", "1"),
            ("PIP_NO_INDEX", "1"),
            ("NO_PROXY", "*"),
        ):
            self.assertEqual(combined_env.get(env_key), env_val, f"Test step must set {env_key}={env_val}")

        run_text = "\n".join(combined_run)
        for mod in _REQUIRED_SYNTHETIC_TESTS:
            self.assertIn(mod, run_text, f"Workflow test step must run {mod}")
        self.assertIn("pytest -q -p no:cacheprovider autorag/tests/test_g3_oracle.py", run_text, "the pytest-style G3 oracle tests must run too")
        self.assertIn("check_kit.py", run_text)
        self.assertIn("check_agent_skills.py", run_text)
        self.assertNotIn("autorag_staging", raw, "CI workflow must not depend on local autorag_staging/")
        self.assertNotIn(".gguf", raw.lower(), "CI workflow must not download or run GGUF models")


_GATE_WORKFLOW_PATH = _REPO_ROOT / ".github" / "workflows" / "gate-branch-ci.yml"
_EXPR_RE = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
_PARSE_CHECKER_PS1 = r"""
param([string]$Dir)
$bad = 0
foreach ($f in Get-ChildItem -LiteralPath $Dir -Filter *.ps1.txt | Sort-Object Name) {
    $text = [System.IO.File]::ReadAllText($f.FullName)
    $tokens = $null; $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
    foreach ($e in $errors) {
        $bad++
        Write-Output ("PARSE ERROR in {0} line {1}: {2}" -f $f.Name, $e.Extent.StartLineNumber, $e.Message)
    }
}
Write-Output ("parse errors: {0}" -f $bad)
exit ([int]($bad -gt 0))
"""


def _pwsh_run_blocks() -> list[tuple[str, str]]:
    """Every run block that executes in PowerShell (shell pwsh/powershell, or default on windows)."""
    blocks: list[tuple[str, str]] = []
    for path in sorted((_REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_id, job in (wf.get("jobs") or {}).items():
            default_shell = ((job.get("defaults") or {}).get("run") or {}).get("shell")
            for idx, step in enumerate(job.get("steps") or []):
                run = step.get("run")
                shell = step.get("shell", default_shell)
                if run is None or shell not in (None, "pwsh", "powershell"):
                    continue
                blocks.append((f"{path.stem}.{job_id}.step{idx}", _EXPR_RE.sub("x", str(run))))
    return blocks


class TestGateWorkflowShellSyntax(unittest.TestCase):
    def test_every_powershell_run_block_parses_without_errors(self) -> None:
        exe = shutil.which("pwsh") or shutil.which("powershell")
        self.assertIsNotNone(exe, "pwsh or powershell is required to parse-check the workflow")
        blocks = _pwsh_run_blocks()
        self.assertTrue(any(name.startswith("gate-branch-ci.") for name, _ in blocks))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for name, text in blocks:
                (tmp_path / f"{name}.ps1.txt").write_text(text, encoding="utf-8")
            checker = tmp_path / "checker.ps1"
            checker.write_text(_PARSE_CHECKER_PS1, encoding="utf-8-sig")
            proc = subprocess.run(
                [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(checker), str(tmp_path)],
                capture_output=True, text=True, timeout=120, check=False,
            )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_gate_tests_uploads_junit_xml_only_even_on_failure(self) -> None:
        wf = yaml.safe_load(_GATE_WORKFLOW_PATH.read_text(encoding="utf-8"))
        self.assertEqual(wf["permissions"], {"contents": "read"})
        steps = wf["jobs"]["gate-tests"]["steps"]
        uploads = [st for st in steps if str(st.get("uses", "")).startswith("actions/upload-artifact@")]
        self.assertEqual(len(uploads), 1)
        up = uploads[0]
        self.assertRegex(up["uses"], _SHA40_RE)
        self.assertEqual(str(up.get("if", "")).strip(), "always()")
        self.assertEqual(up["with"].get("retention-days"), 7)
        self.assertTrue(str(up["with"]["path"]).strip().endswith("*.xml"))
        self.assertNotIn("\n", str(up["with"]["path"]).strip())


_STUB_WRAPPER_PS1 = r"""
param([string]$StepFile, [string]$Work, [string]$XmlFile)
$ErrorActionPreference = 'Continue'
$env:RUNNER_TEMP = Join-Path $Work 'rt'
New-Item -ItemType Directory -Force -Path $env:RUNNER_TEMP | Out-Null
$env:GITHUB_STEP_SUMMARY = Join-Path $Work 'summary.md'
$env:JOB_ID = 'invented'; $env:JOB_KIND = 'portable'
$env:JOB_TARGETS_JSON = '["autorag/tests/test_x.py"]'
$global:xmlText = [System.IO.File]::ReadAllText($XmlFile)
function python {
  foreach ($a in $args) { if ("$a" -like '--junitxml=*') { $x = "$a".Substring(11) } }
  [System.IO.File]::WriteAllText($x, $global:xmlText)
  $global:LASTEXITCODE = 0
}
Set-Location $Work
& $StepFile
exit $LASTEXITCODE
"""


class TestGateSkipAllowance(unittest.TestCase):
    """Run the real gate-tests step with a stub pytest that writes an invented JUnit file."""

    _ALLOWED = "autorag/tests/test_x.py\tsuite.test_x.TestA.test_live\tNeeds a live server"

    def _run_step(self, testcases: str) -> tuple[int, str]:
        exe = shutil.which("pwsh") or shutil.which("powershell")
        self.assertIsNotNone(exe)
        wf = yaml.safe_load(_GATE_WORKFLOW_PATH.read_text(encoding="utf-8"))
        step = next(st for st in wf["jobs"]["gate-tests"]["steps"] if str(st.get("name", "")).startswith("Run ${{"))
        n = testcases.count("<testcase")
        skipped = testcases.count("<skipped")
        xml = (
            f'<testsuites><testsuite name="pytest" tests="{n}" skipped="{skipped}" failures="0" errors="0" time="0.01">'
            f"{testcases}</testsuite></testsuites>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "ci").mkdir()
            (work / "ci" / "allowed_skips.txt").write_text(self._ALLOWED + "\n", encoding="utf-8")
            (work / "step.ps1").write_text(str(step["run"]), encoding="utf-8-sig")
            (work / "wrap.ps1").write_text(_STUB_WRAPPER_PS1, encoding="utf-8-sig")
            (work / "in.xml").write_text(xml, encoding="utf-8")
            proc = subprocess.run(
                [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(work / "wrap.ps1"),
                 str(work / "step.ps1"), str(work), str(work / "in.xml")],
                capture_output=True, text=True, timeout=120, check=False,
            )
        return proc.returncode, proc.stdout + proc.stderr

    @staticmethod
    def _case(cls: str, name: str, reason: str | None = None) -> str:
        sk = f'<skipped message="{reason}"/>' if reason else ""
        return f'<testcase classname="{cls}" name="{name}">{sk}</testcase>'

    def test_listed_skip_with_a_passing_test_is_green_and_marked_pc_only(self) -> None:
        rc, out = self._run_step(
            self._case("suite.test_x.TestA", "test_ok")
            + self._case("suite.test_x.TestA", "test_live", "Needs a live server")
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("PC ONLY, not run here", out)

    def test_same_reason_on_another_test_name_is_red(self) -> None:
        rc, out = self._run_step(
            self._case("suite.test_x.TestA", "test_ok")
            + self._case("suite.test_x.TestA", "test_other_live", "Needs a live server")
        )
        self.assertNotEqual(rc, 0, out)
        self.assertIn("without exact allowance", out)

    def test_file_with_only_allowed_skips_is_red(self) -> None:
        rc, out = self._run_step(self._case("suite.test_x.TestA", "test_live", "Needs a live server"))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("pc_only.txt", out)


if __name__ == "__main__":
    unittest.main()
