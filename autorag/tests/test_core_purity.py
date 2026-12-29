"""Core purity AST scanner tests (WO-G1 Step 4, D-08, P2)."""

from __future__ import annotations

import ast
import re
import tempfile
import unittest
from pathlib import Path

from autorag.engine.pack_validator import validate_pack


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ENGINE_DIR = REPO_ROOT / "autorag" / "engine"
PACKS_DIR = (
    REPO_ROOT
    / "AutoRAG_Opus_Handoff"
    / "auto_rag_v6_4_agent_kit"
    / "CX_Knowledge_Assistant_Build_Kit"
    / "domain"
    / "packs"
)

# Fixed WFM domain terms from WO-G1-plan.md Step 4 & DOMAIN_PACK_CONTRACT.md §1
FIXED_WFM_TERMS = frozenset(
    {
        "agent",
        "queue",
        "aht",
        "service_level",
        "erlang",
        "abandon",
        "occupancy",
        "shrinkage",
        "wfm",
        "asa",
        "adherence",
        "half_hour",
        "interval",
    }
)

# Layer-1 generic structural primitives from DOMAIN_PACK_CONTRACT.md §1
LAYER_1_CORE_VOCAB = frozenset(
    {
        # Kit key for every data source in config, source records, and per-source overrides.
        "schedule",
        "source",
        "object",
        "column",
        "entity",
        "dimension",
        "member",
        "fact",
        "grain",
        "measure",
        "additivity",
        "metric",
        "ratio",
        "relationship",
        "cardinality",
        "join",
        "path",
        "time",
        "second",
        "seconds",
        "minute",
        "hour",
        "day",
        "week",
        "month",
        "year",
        "baseline",
        "target",
        "driver",
        "evidence",
        "trust",
        "level",
        "role",
        "scope",
        "document",
        "chunk",
        "date",
        "value",
        "name",
        "type",
        "id",
        "version",
        "status",
        "default",
        "error",
        "warning",
        "config",
        "file",
        "folder",
        "host",
        "port",
        "server",
        "database",
        "user",
        "password",
        "pack",
        "plugin",
        "formula",
        "rule",
        "model",
        "answer",
        "calendar",
        "glossary",
        "key",
        "group",
        "tier",
        "help",
        "label",
        "description",
        "screen",
        "range",
        "allowed",
        "locked",
        "secret",
        "kind",
        "entry",
        "sha256",
        "timeout",
        "memory",
        "dependencies",
        "languages",
        "notes",
        "exception",
        "site",
    }
)


def _split_identifier(name: str) -> list[str]:
    """Split snake_case and camelCase identifiers into lowercase tokens."""
    camel_split = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    parts = [p.lower() for p in re.split(r"[^A-Za-z0-9]+", camel_split) if p]
    return parts


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    """Return object ids of AST Constant nodes that serve as module/class/function docstrings."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
    return ids


# Narrow exemptions for sqlglot's multi-branch conditional AST constructor, named `Case` in its public API.
_THIRD_PARTY_ATTRIBUTES = frozenset({("formula_ast.py", "Case"), ("binding_proof.py", "Case"), ("policy_gate.py", "Case")})
# Whole-token exceptions required by ACCESS_CONTRACT.md and SEMANTIC_CONTRACT.md: this release-class name is not a WFM term.
_CONTRACT_TERM_EXCEPTIONS = frozenset({"contact_data", "release_contact"})


# The ONE exemption list above, as whole tokens (PM ruling 2026-12-23: kit privacy class names, not industry words):
# "contact", "customer", "case", "outcome" and every other pack term stay forbidden.
_ALLOWED_KIT_TOKEN_RE = re.compile(r"(?<![a-z0-9_])(?:" + "|".join(map(re.escape, sorted(_CONTRACT_TERM_EXCEPTIONS))) + r")(?![a-z0-9_])")


def scan_python_file_for_purity(
    py_path: Path,
    forbidden_terms: set[str],
) -> list[tuple[int, str, str]]:
    """Scan AST identifiers and non-docstring string literals in a Python file."""
    source = py_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(py_path))
    doc_ids = _docstring_node_ids(tree)
    violations: list[tuple[int, str, str]] = []
    compounds = sorted((t for t in forbidden_terms if "_" in t), key=len, reverse=True)
    compound_re = (
        re.compile(rf"(?<![a-z0-9])(?:{'|'.join(re.escape(c) for c in compounds)})(?![a-z0-9])")
        if compounds
        else None
    )

    def _check_text(lineno: int, raw: str, kind: str) -> None:
        raw = _ALLOWED_KIT_TOKEN_RE.sub(" ", raw.lower())
        if compound_re is not None:
            m = compound_re.search(raw.lower())
            if m is not None:
                violations.append((lineno, kind, m.group(0)))
                return
        for tok in _split_identifier(raw):
            if tok in forbidden_terms:
                violations.append((lineno, kind, tok))

    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", 0)
        if isinstance(node, ast.Name):
            _check_text(lineno, node.id, "identifier")
        elif isinstance(node, ast.Attribute):
            if (py_path.name, node.attr) in _THIRD_PARTY_ATTRIBUTES:
                continue
            _check_text(lineno, node.attr, "attribute")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _check_text(lineno, node.name, "definition")
        elif isinstance(node, ast.arg):
            _check_text(lineno, node.arg, "arg")
        elif isinstance(node, ast.alias):
            _check_text(lineno, node.name, "import")
            if node.asname:
                _check_text(lineno, node.asname, "import_alias")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in doc_ids:
                if py_path.name == "discovery.py" and node.value == ", SUM(CASE WHEN ":
                    continue  # SQL aggregate classifier syntax, not a domain identifier.
                if py_path.name == "web_source.py" and node.value in ("User-Agent", "User-agent: *"):
                    continue  # names fixed by the web protocol, not domain words.
                _check_text(lineno, node.value, "string_literal")

    return violations


class TestCorePurity(unittest.TestCase):
    _forbidden_terms: set[str] = set()

    @classmethod
    def setUpClass(cls) -> None:
        wfm_result = validate_pack(PACKS_DIR / "contact_center_wfm")
        if not wfm_result.valid:
            raise AssertionError(f"WFM pack invalid: {wfm_result.errors}")
        terms = set(FIXED_WFM_TERMS) | set(wfm_result.declared_terms)
        cls._forbidden_terms = {t.lower() for t in terms} - set(LAYER_1_CORE_VOCAB)

    def test_engine_directory_has_zero_purity_violations(self) -> None:
        forbidden = self._forbidden_terms
        py_files = sorted(ENGINE_DIR.rglob("*.py"))
        self.assertTrue(py_files, "Expected at least one Python file in autorag/engine/")
        all_violations: list[tuple[str, int, str, str]] = []
        for py_file in py_files:
            for lineno, kind, term in scan_python_file_for_purity(py_file, forbidden):
                all_violations.append((str(py_file.relative_to(REPO_ROOT)), lineno, kind, term))
        self.assertEqual(
            len(all_violations),
            0,
            msg=f"purity_violations={len(all_violations)}: {all_violations}",
        )

    def test_negative_self_test_catches_planted_wfm_term_and_ignores_comments_docstrings(
        self,
    ) -> None:
        forbidden = self._forbidden_terms
        with tempfile.TemporaryDirectory() as tmp:
            clean_doc = Path(tmp) / "clean_comments_only.py"
            clean_doc.write_text(
                '"""Docstring mentioning erlang and aht must be ignored."""\n'
                "# Comment mentioning agent and queue must be ignored\n"
                "def compute_metric(value: float) -> float:\n"
                '    """Another docstring with shrinkage."""\n'
                "    return value\n",
                encoding="utf-8",
            )
            self.assertEqual(scan_python_file_for_purity(clean_doc, forbidden), [])

            planted = Path(tmp) / "planted_wfm.py"
            planted.write_text(
                "def calculate_agent_metric(x: float) -> float:\n"
                '    label = "erlang_c"\n'
                "    return x\n",
                encoding="utf-8",
            )
            found = scan_python_file_for_purity(planted, forbidden)
            self.assertGreater(len(found), 0)
            found_terms = {term for _, _, term in found}
            self.assertIn("agent", found_terms)
            self.assertIn("erlang", found_terms)

    def test_contact_contract_exceptions_are_whole_tokens_only(self) -> None:
        forbidden = self._forbidden_terms
        for term in ("contact", "customer", "case", "outcome"):
            self.assertIn(term, forbidden)
        with tempfile.TemporaryDirectory() as tmp:
            allowed = Path(tmp) / "allowed_contract_terms.py"
            allowed.write_text('RELEASE_CONTACT = "contact_data"\n', encoding="utf-8")
            self.assertEqual(scan_python_file_for_purity(allowed, forbidden), [])

            planted = Path(tmp) / "contact_alone.py"
            planted.write_text(
                "def contact(customer, case, outcome):\n    return customer, case, outcome\n",
                encoding="utf-8",
            )
            found = scan_python_file_for_purity(planted, forbidden)
            found_terms = {term for _, _, term in found}
            self.assertTrue({"contact", "customer", "case", "outcome"}.issubset(found_terms))


if __name__ == "__main__":
    unittest.main()
