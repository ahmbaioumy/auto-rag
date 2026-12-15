"""AST literal scan over autorag/engine/**/*.py (OWN-10, WO-G1 Step 12)."""

from __future__ import annotations

import ast
import re
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_ENGINE_DIR = _REPO_ROOT / "autorag" / "engine"

_URL_RE = re.compile(r"https?://|wss?://|ftp://", re.IGNORECASE)
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

# Protocol/RFC1918 constants explicitly permitted by config-first SKILL.md rule 4.
_ALLOWED_RFC1918_CIDRS = frozenset({"10.0.0.0", "172.16.0.0", "192.168.0.0"})
_ALLOWED_PROTOCOL_NUMBERS = frozenset(
    {
        0,
        1,
        2,
        3,
        4,
        6,
        8,
        -1,
        0x04,
        0x10,
        0x12,
        24,
        25,
        80,
        200,
        253,
        300,
        400,
        443,
        1433,
        2048,
        4096,
        10000,
        65537,
    }
)
_OPERATIONAL_PARAM_NAMES = frozenset(
    {
        "timeout",
        "timeout_s",
        "login_timeout",
        "poll_s",
        "kill_wait_s",
        "max_tokens",
        "max_rows",
        "threshold",
        "port",
        "url",
        "endpoint",
        "host",
    }
)
_BANNED_USER_MSG_FRAGMENTS = (
    "TrustServerCertificate=yes is prohibited",
    "Safety floor violation on",
    "Locked setting '",
    "company model routes require",
    "'python-tds' requires",
)


@dataclass(frozen=True)
class LiteralViolation:
    file: str
    line: int
    kind: str
    detail: str


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                val = node.body[0].value
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    ids.add(id(val))
    return ids


def scan_python_file(path: Path) -> list[LiteralViolation]:
    """Scan a Python file via AST for hard-coded operational literals outside config/."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    doc_ids = _docstring_node_ids(tree)
    violations: list[LiteralViolation] = []
    rel = str(path)

    for node in ast.walk(tree):
        # 1. Check operational parameter defaults (e.g. login_timeout=5.0, max_tokens=64).
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            all_args = list(node.args.args) + list(node.args.kwonlyargs)
            pos_defaults = [None] * (len(node.args.args) - len(node.args.defaults)) + list(
                node.args.defaults
            )
            all_defaults = pos_defaults + list(node.args.kw_defaults)
            for arg, default in zip(all_args, all_defaults):
                if default is None:
                    continue
                if arg.arg.lower() in _OPERATIONAL_PARAM_NAMES and isinstance(default, ast.Constant):
                    val = default.value
                    if val is None or isinstance(val, bool):
                        continue
                    if isinstance(val, (int, float)) and val not in _ALLOWED_PROTOCOL_NUMBERS:
                        violations.append(
                            LiteralViolation(
                                file=rel,
                                line=default.lineno,
                                kind="operational_default",
                                detail=f"Parameter '{arg.arg}' has hard-coded operational default {val!r}",
                            )
                        )
                    elif isinstance(val, str) and val.strip():
                        violations.append(
                            LiteralViolation(
                                file=rel,
                                line=default.lineno,
                                kind="operational_default",
                                detail=f"Parameter '{arg.arg}' has hard-coded operational default {val!r}",
                            )
                        )

        # 2. Check timeout=... keyword arguments in calls (e.g. httpx.Client(..., timeout=5.0)).
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg and kw.arg.lower() in _OPERATIONAL_PARAM_NAMES and isinstance(
                    kw.value, ast.Constant
                ):
                    val = kw.value.value
                    if isinstance(val, (int, float)) and not isinstance(val, bool) and val not in _ALLOWED_PROTOCOL_NUMBERS:
                        violations.append(
                            LiteralViolation(
                                file=rel,
                                line=kw.value.lineno,
                                kind="operational_kwarg",
                                detail=f"Keyword '{kw.arg}' uses hard-coded literal {val!r}",
                            )
                        )

        # 3. Check string constants (excluding docstrings) for URLs, IPs, and user messages.
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in doc_ids:
                continue
            text = node.value
            if _URL_RE.search(text):
                # Allow scheme-only prefix checks like "http://" or "https://" when < 12 chars.
                if text.lower() not in ("http://", "https://"):
                    violations.append(
                        LiteralViolation(
                            file=rel,
                            line=node.lineno,
                            kind="hardcoded_url",
                            detail=f"Hard-coded URL literal {text[:60]!r}",
                        )
                    )
            for ip_match in _IPV4_RE.findall(text):
                if ip_match in _ALLOWED_RFC1918_CIDRS:
                    continue
                violations.append(
                    LiteralViolation(
                        file=rel,
                        line=node.lineno,
                        kind="hardcoded_ip",
                        detail=f"Hard-coded IPv4 literal {ip_match!r}",
                    )
                )
            for frag in _BANNED_USER_MSG_FRAGMENTS:
                if frag in text:
                    violations.append(
                        LiteralViolation(
                            file=rel,
                            line=node.lineno,
                            kind="hardcoded_user_message",
                            detail=f"User-facing message must come from strings.en.yaml: {frag!r}",
                        )
                    )

    return violations


def scan_engine_directory(engine_dir: Path = _ENGINE_DIR) -> list[LiteralViolation]:
    all_violations: list[LiteralViolation] = []
    for py_file in sorted(engine_dir.rglob("*.py")):
        all_violations.extend(scan_python_file(py_file))
    return all_violations


class TestLiteralScan(unittest.TestCase):
    def test_negative_self_test_catches_planted_literals(self) -> None:
        planted_code = (
            '"""Module docstring."""\n'
            'ENDPOINT = "https://api.example.com/v1"\n'
            'HOST = "127.0.0.1"\n'
            "def connect(login_timeout: float = 5.0) -> None:\n"
            '    raise ValueError("Safety floor violation on x")\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_file = Path(tmp) / "planted_bad.py"
            tmp_file.write_text(planted_code, encoding="utf-8")
            violations = scan_python_file(tmp_file)
            kinds = {v.kind for v in violations}
            self.assertIn("hardcoded_url", kinds)
            self.assertIn("hardcoded_ip", kinds)
            self.assertIn("operational_default", kinds)
            self.assertIn("hardcoded_user_message", kinds)
            self.assertGreaterEqual(len(violations), 4)

    def test_engine_has_zero_operational_literals(self) -> None:
        violations = scan_engine_directory(_ENGINE_DIR)
        formatted = "\n".join(f"{v.file}:{v.line} [{v.kind}] {v.detail}" for v in violations)
        self.assertEqual(
            len(violations),
            0,
            f"Found {len(violations)} operational literal violation(s) in autorag/engine:\n{formatted}",
        )


if __name__ == "__main__":
    unittest.main()
