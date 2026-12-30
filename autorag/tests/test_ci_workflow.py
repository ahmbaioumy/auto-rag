"""Unit tests for hardened private GitHub Actions CI workflow (WO-G1 Step 12)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_WORKFLOW_PATH = _REPO_ROOT / ".github" / "workflows" / "g1-ci.yml"
_REQUIREMENTS_CI_PATH = _REPO_ROOT / "autorag" / "requirements-ci.txt"
_REQUIREMENTS_NODEPS_PATH = _REPO_ROOT / "autorag" / "requirements-nodeps.txt"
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
    "test_app6_first_run",
    "test_app6_integrated",
    "test_app8_requirements",
    "test_app8_settings_file",
    "test_app8_web_root",
    "test_app8_admin_users",
    "test_app8_admin_data",
    "test_app8_hidden_live",
    "test_app8b_repairs",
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
        self.assertIn("--no-deps", raw)
        self.assertIn("-r autorag/requirements-nodeps.txt", raw)
        setup_runs = [
            str(step.get("run", ""))
            for job in wf.get("jobs", {}).values()
            for step in job.get("steps", [])
            if "pip install" in str(step.get("run", ""))
        ]
        self.assertTrue(setup_runs, "Expected a pip install step")
        pip_lines = [
            line.strip()
            for cmd in setup_runs
            for line in cmd.splitlines()
            if "pip install" in line
        ]
        self.assertTrue(pip_lines, "Expected at least one pip install command line")
        for line in pip_lines:
            self.assertIn("--require-hashes", line)
            self.assertIn("--only-binary=:all:", line)
            self.assertTrue(
                "-r autorag/requirements-ci.txt" in line or "-r autorag/requirements-nodeps.txt" in line,
                f"Every pip install line must target autorag/requirements-ci.txt or autorag/requirements-nodeps.txt: {line}",
            )
        ci_lines = [line for line in pip_lines if "-r autorag/requirements-ci.txt" in line]
        nodeps_lines = [line for line in pip_lines if "-r autorag/requirements-nodeps.txt" in line]
        self.assertTrue(ci_lines, "Expected a pip install line for -r autorag/requirements-ci.txt")
        for line in ci_lines:
            self.assertNotIn("--no-deps", line, "Main requirements-ci.txt install must not use --no-deps")
        self.assertTrue(nodeps_lines, "Expected a pip install line for -r autorag/requirements-nodeps.txt")
        for line in nodeps_lines:
            self.assertIn("--no-deps", line, "Every requirements-nodeps.txt install line must use --no-deps")
            self.assertIn("--require-hashes", line, "Every requirements-nodeps.txt install line must use --require-hashes")
            self.assertIn("--only-binary=:all:", line, "Every requirements-nodeps.txt install line must use --only-binary=:all:")

    def _parse_pinned_requirements(self, path: Path) -> dict[tuple[str, str], str]:
        lines = path.read_text(encoding="utf-8").splitlines()
        parsed_reqs: dict[tuple[str, str], str] = {}
        idx = 0
        while idx < len(lines):
            line = lines[idx].strip()
            if not line or line.startswith("#"):
                idx += 1
                continue
            m_req = _REQ_LINE_RE.match(line)
            self.assertIsNotNone(m_req, f"Unparseable requirement line in {path.name}: {line}")
            assert m_req is not None
            pkg, ver = m_req.group(1), m_req.group(2)
            idx += 1
            self.assertLess(idx, len(lines), f"Missing --hash line for {pkg}=={ver} in {path.name}")
            m_hash = _HASH_LINE_RE.match(lines[idx])
            self.assertIsNotNone(m_hash, f"Expected --hash=sha256 line for {pkg}=={ver} in {path.name}, got {lines[idx]}")
            assert m_hash is not None
            key = (pkg.lower().replace("-", "_"), ver)
            self.assertNotIn(key, parsed_reqs, f"Duplicate requirement {pkg}=={ver} in {path.name}")
            parsed_reqs[key] = m_hash.group(1).lower()
            idx += 1
        return parsed_reqs

    def test_8_requirements_ci_hash_parity_with_offline_manifest(self) -> None:
        self.assertTrue(_REQUIREMENTS_CI_PATH.is_file(), f"Missing {_REQUIREMENTS_CI_PATH}")
        self.assertTrue(_REQUIREMENTS_NODEPS_PATH.is_file(), f"Missing {_REQUIREMENTS_NODEPS_PATH}")
        manifest = json.loads(_OFFLINE_MANIFEST_PATH.read_text(encoding="utf-8"))
        manifest_wheels: dict[tuple[str, str], str] = {}
        for asset in manifest.get("assets", []):
            if asset.get("category") == "wheel":
                asset_id = str(asset["asset_id"])
                pkg, ver = asset_id.split("==", 1)
                manifest_wheels[(pkg.lower().replace("-", "_"), ver)] = str(asset["sha256"]).lower()

        ci_reqs = self._parse_pinned_requirements(_REQUIREMENTS_CI_PATH)
        nodeps_reqs = self._parse_pinned_requirements(_REQUIREMENTS_NODEPS_PATH)

        self.assertGreater(len(ci_reqs), 0)
        self.assertGreater(len(nodeps_reqs), 0)
        self.assertFalse(any(pkg == "tokenizers" for pkg, _ in ci_reqs), "requirements-ci.txt must hold no tokenizers")
        self.assertEqual({pkg for pkg, _ in nodeps_reqs}, {"tokenizers"}, "requirements-nodeps.txt must hold ONLY tokenizers")

        overlap = set(ci_reqs) & set(nodeps_reqs)
        self.assertFalse(overlap, f"Wheels duplicated across requirements-ci.txt and requirements-nodeps.txt: {sorted(overlap)}")

        # the macro readers: a third pinned file (--no-deps, GPL part removed after install), same hashes
        rules_reqs = self._parse_pinned_requirements(_REQUIREMENTS_CI_PATH.with_name("requirements-rules.txt"))
        self.assertFalse(set(rules_reqs) & (set(ci_reqs) | set(nodeps_reqs)), "rule wheels pinned twice")
        for key, sha in rules_reqs.items():
            self.assertEqual(manifest_wheels.pop(key, None), sha, f"manifest differs for {key[0]}=={key[1]}")

        for key, manifest_sha in manifest_wheels.items():
            in_ci = key in ci_reqs
            in_nodeps = key in nodeps_reqs
            self.assertTrue(
                in_ci ^ in_nodeps,
                f"Manifest wheel {key[0]}=={key[1]} must be in exactly one of requirements-ci.txt or requirements-nodeps.txt",
            )
            sha = ci_reqs[key] if in_ci else nodeps_reqs[key]
            self.assertEqual(sha, manifest_sha, f"SHA-256 mismatch for {key[0]}=={key[1]}")

        for key, sha in {**ci_reqs, **nodeps_reqs}.items():
            self.assertIn(key, manifest_wheels, f"{key[0]}=={key[1]} missing from offline_manifest.json")
            self.assertEqual(sha, manifest_wheels[key], f"SHA-256 mismatch for {key[0]}=={key[1]}")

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


if __name__ == "__main__":
    unittest.main()
