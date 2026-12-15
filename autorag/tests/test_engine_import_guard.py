"""AST guard: autorag/engine/**/*.py must never import autorag.testsupport, autorag.tests, or autorag.proofs."""

from __future__ import annotations

import ast
import tomllib
import unittest
from pathlib import Path

_FORBIDDEN_PREFIXES = ("autorag.testsupport", "autorag.tests", "autorag.proofs")


class TestEngineImportGuard(unittest.TestCase):
    def test_engine_never_imports_testsupport_tests_or_proofs(self) -> None:
        engine_root = Path(__file__).resolve().parents[1] / "engine"
        py_files = sorted(engine_root.rglob("*.py"))
        self.assertGreater(len(py_files), 0)

        violations: list[str] = []
        for py_file in py_files:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == _FORBIDDEN_PREFIXES or alias.name.startswith(
                            tuple(f"{p}." for p in _FORBIDDEN_PREFIXES)
                        ) or alias.name in _FORBIDDEN_PREFIXES:
                            violations.append(f"{py_file}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    mod = node.module
                    if mod in _FORBIDDEN_PREFIXES or mod.startswith(tuple(f"{p}." for p in _FORBIDDEN_PREFIXES)):
                        violations.append(f"{py_file}:{node.lineno} from {mod} import ...")

        self.assertEqual(violations, [], f"Forbidden engine imports found: {violations}")

    def test_pyproject_excludes_testsupport(self) -> None:
        pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        excludes = data.get("tool", {}).get("setuptools", {}).get("packages", {}).get("find", {}).get("exclude", [])
        self.assertTrue(
            any("testsupport" in item for item in excludes),
            f"autorag/pyproject.toml must exclude autorag.testsupport*: got {excludes!r}",
        )
