"""Default-deny AST literal scan over autorag/engine/**/*.py (OWN-10, WO-G1 Fix Round 1 F10)."""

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
_SQL_PREFIX_RE = re.compile(
    r"^\s*(?:SELECT|INSERT|CREATE|PRAGMA|BEGIN|WITH|FROM|WHERE|DROP|UPDATE|DELETE)\b",
    re.IGNORECASE,
)
_PROMPT_HINT_RE = re.compile(
    r"\b(?:respond\s+only|you\s+are\s+an?|system\s+prompt|matching\s+the\s+requested\s+schema)\b",
    re.IGNORECASE,
)

# Protocol/RFC1918 constants explicitly permitted by config-first SKILL.md rule 4.
_ALLOWED_RFC1918_CIDRS = frozenset({"10.0.0.0", "172.16.0.0", "192.168.0.0"})

# Default-deny numeric allowlist: every permitted numeric literal must have a 1-line reason.
_ALLOWED_NUMERIC_LITERALS: dict[int | float, str] = {
    0: "Arithmetic identity, zero-based index, or success exit code",
    1: "Arithmetic unit, step increment, or single-item count",
    -1: "Arithmetic decrement or last-element slice index",
    2: "Binary split/pair unpacking or two-argument arithmetic",
    100: "Percentage scale factor (100%)",
    3: "SQL 3-part table name limit (catalog.schema.table)",
    4: "4-byte IPv4 octet count / 4-byte TDS wire length prefix / getaddrinfo sockaddr index",
    6: "IPv6 protocol version number (ipaddress.version == 6)",
    8: "8-bit byte width / 8-byte TDS packet header length",
    10: "TDS 7.x LOGINACK fixed wire-header byte length (0xAD)",
    16: "TDS 7.x LOGIN7 packet type byte (0x10) / 16-bit integer width",
    18: "TDS 7.x PRELOGIN packet type byte (0x12)",
    24: "IPv4 /24 CIDR minimum prefix length safety floor / 24-hour day",
    64: "SHA-256 hex digest length (256 bits / 4 bits per hex char)",
    80: "Standard HTTP default port (RFC 9110)",
    173: "TDS 7.x LOGINACK token byte (0xAD)",
    200: "HTTP 200 OK lower boundary (RFC 9110)",
    253: "TDS 7.x DONE token byte (0xFD)",
    255: "Single-byte bitmask (0xFF) / TDS PRELOGIN terminator",
    300: "HTTP 3xx redirection boundary (RFC 9110)",
    400: "HTTP 4xx client-error boundary (RFC 9110)",
    443: "Standard HTTPS default port (RFC 9110)",
    2048: "2048-bit RSA key size minimum for TLS certificates",
    4096: "4 KiB socket recv buffer size",
    65537: "Standard RSA public exponent (0x10001)",
    1000.0: "Milliseconds-per-second SI unit conversion",
    1946157060: "TDS 7.4 wire protocol version constant (0x74000004)",
    251658240: "TDS 7.4 product version wire constant (0x0F000000)",
}

# Non-user-facing technical strings (regexes, internal audit/log tags) with 1-line reasons.
_ALLOWED_TECHNICAL_STRINGS: dict[str, str] = {
    "injected trust, not user-store evidence": "Internal audit metadata tag for C3 test-only trust injection",
    "Before/after sha256 thumbprint snapshot via ssl.enum_certificates('ROOT') and ssl.enum_certificates('CA')": "Internal audit evidence method description in company_api_tls",
    "ms native short-burst polling residual risk (bounded_detect_and_kill; not kernel-level prevention)": "Internal machine-readable residual risk suffix in egress_guard",
    "sources.sql_server_enabled is false": "Internal audit detail reason referencing schema key",
    "Bearer ": "HTTP Authorization header scheme prefix (RFC 6750)",
    "User-Agent": "Standard HTTP header name",
    "Content-Type": "Standard HTTP header name",
}

_MESSAGE_KWARG_NAMES = frozenset({"message", "error", "detail", "reason", "prompt", "system_prompt"})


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


def _build_parent_map(tree: ast.AST) -> dict[int, ast.AST]:
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    return parents


def _has_ancestor(node: ast.AST, parents: dict[int, ast.AST], types: tuple[type[ast.AST], ...]) -> ast.AST | None:
    cur = parents.get(id(node))
    while cur is not None:
        if isinstance(cur, types):
            return cur
        cur = parents.get(id(cur))
    return None


def _numeric_context_kind(node: ast.AST, parents: dict[int, ast.AST]) -> str:
    parent = parents.get(id(node))
    if isinstance(parent, ast.keyword) and parent.value is node:
        return "operational_kwarg"
    if isinstance(parent, ast.Call) and node in parent.args:
        return "operational_positional_arg"
    if isinstance(parent, (ast.Assign, ast.AnnAssign)):
        return "operational_assignment"
    if isinstance(parent, ast.Compare):
        return "operational_comparison"
    fn = _has_ancestor(node, parents, (ast.FunctionDef, ast.AsyncFunctionDef))
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        defaults = list(fn.args.defaults) + [d for d in fn.args.kw_defaults if d is not None]
        if any(node is d or _has_ancestor(node, parents, (type(d),)) is d for d in defaults):
            return "operational_default"
    return "operational_numeric"


def _is_sentence_like(text: str) -> bool:
    stripped = text.strip()
    if not stripped or " " not in stripped:
        return False
    if _SQL_PREFIX_RE.match(stripped):
        return False
    if stripped.startswith("(?") or stripped.startswith("^"):
        return False
    if "SELECT " in stripped and " FROM " in stripped:
        return False
    if "INSERT INTO " in stripped or "CREATE TABLE " in stripped or "CREATE TRIGGER " in stripped:
        return False
    words = [w for w in stripped.split() if any(c.isalpha() for c in w)]
    if len(words) >= 3:
        return True
    if stripped.endswith((".", "!", "?")) and len(words) >= 2:
        return True
    return False


def _is_inside_sql_joined_str(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    parent = parents.get(id(node))
    if isinstance(parent, ast.JoinedStr) and parent.values:
        first = parent.values[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return bool(_SQL_PREFIX_RE.match(first.value))
    return False


def _is_inside_get_message_call(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    cur = parents.get(id(node))
    while cur is not None:
        if isinstance(cur, ast.Call):
            fn = cur.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if name in ("get_message", "_msg_off_01", "_msg_off_03", "safety_floor", "get", "engine_setting", "load_prompt"):
                return True
        cur = parents.get(id(cur))
    return False


def scan_python_file(path: Path) -> list[LiteralViolation]:
    """Default-deny AST scan for operational numeric literals, user-facing strings, prompts, URLs, and IPs."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    doc_ids = _docstring_node_ids(tree)
    parents = _build_parent_map(tree)
    violations: list[LiteralViolation] = []
    rel = str(path)
    negated_constant_ids: set[int] = set()

    # Track negated numeric literals (-1, -5.0, etc.) as a single value.
    for node in ast.walk(tree):
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            if (
                isinstance(node.operand, ast.Constant)
                and isinstance(node.operand.value, (int, float))
                and not isinstance(node.operand.value, bool)
            ):
                negated_constant_ids.add(id(node.operand))
                val = -node.operand.value
                if val not in _ALLOWED_NUMERIC_LITERALS:
                    violations.append(
                        LiteralViolation(
                            file=rel,
                            line=node.lineno,
                            kind=_numeric_context_kind(node, parents),
                            detail=f"Unapproved numeric literal {val!r}",
                        )
                    )

    for node in ast.walk(tree):
        # 1. Default-deny numeric literals.
        if (
            isinstance(node, ast.Constant)
            and id(node) not in negated_constant_ids
            and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool)
        ):
            val = node.value
            if val not in _ALLOWED_NUMERIC_LITERALS:
                violations.append(
                    LiteralViolation(
                        file=rel,
                        line=node.lineno,
                        kind=_numeric_context_kind(node, parents),
                        detail=f"Unapproved numeric literal {val!r}",
                    )
                )

        # 2. String literals (excluding docstrings).
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in doc_ids:
                continue
            text = node.value
            if not text:
                continue

            if _URL_RE.search(text) and text.lower() not in ("http://", "https://"):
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

            if text in _ALLOWED_TECHNICAL_STRINGS or text.strip() in _ALLOWED_TECHNICAL_STRINGS:
                continue

            if _PROMPT_HINT_RE.search(text):
                violations.append(
                    LiteralViolation(
                        file=rel,
                        line=node.lineno,
                        kind="hardcoded_prompt",
                        detail=f"Prompt literal must live in autorag/config/prompts/: {text[:60]!r}",
                    )
                )
                continue

            if _is_inside_get_message_call(node, parents) or _is_inside_sql_joined_str(node, parents):
                continue

            in_raise = _has_ancestor(node, parents, (ast.Raise,)) is not None
            parent = parents.get(id(node))
            in_msg_kwarg = (
                isinstance(parent, ast.keyword)
                and parent.arg is not None
                and parent.arg.lower() in _MESSAGE_KWARG_NAMES
            )

            if (in_raise or in_msg_kwarg or _is_sentence_like(text)) and _is_sentence_like(text):
                violations.append(
                    LiteralViolation(
                        file=rel,
                        line=node.lineno,
                        kind="hardcoded_user_message",
                        detail=f"User-facing string must come from strings.en.yaml: {text[:70]!r}",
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
            "DEFAULT_PORT = 1433\n"
            "def connect(sock, login_timeout: float = 5.0) -> str:\n"
            "    sock.settimeout(7.5)\n"
            '    if login_timeout > 30:\n'
            '        raise ValueError("Database connection failed unexpectedly.")\n'
            '    return "Respond only with valid JSON matching the requested schema."\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_file = Path(tmp) / "planted_bad.py"
            tmp_file.write_text(planted_code, encoding="utf-8")
            violations = scan_python_file(tmp_file)
            kinds = {v.kind for v in violations}
            self.assertIn("hardcoded_url", kinds)
            self.assertIn("hardcoded_ip", kinds)
            self.assertIn("operational_assignment", kinds)
            self.assertIn("operational_default", kinds)
            self.assertIn("operational_positional_arg", kinds)
            self.assertIn("operational_comparison", kinds)
            self.assertIn("hardcoded_user_message", kinds)
            self.assertIn("hardcoded_prompt", kinds)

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
