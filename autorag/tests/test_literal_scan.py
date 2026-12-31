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
    r"^\s*(?:SELECT|INSERT|CREATE|PRAGMA|BEGIN|WITH|FROM|WHERE|DROP|UPDATE|DELETE|SAVEPOINT|ROLLBACK|RELEASE)\b",
    re.IGNORECASE,
)
_PROMPT_HINT_RE = re.compile(
    r"\b(?:respond\s+only|you\s+are\s+an?|system\s+prompt|matching\s+the\s+requested\s+schema)\b",
    re.IGNORECASE,
)

# Protocol/RFC1918 constants explicitly permitted by config-first SKILL.md rule 4.
_ALLOWED_RFC1918_CIDRS = frozenset({"10.0.0.0", "172.16.0.0", "192.168.0.0"})

# Small numbers and byte/bit constants permitted ONLY in safe non-operational contexts
# (arithmetic, indexing/slicing, range() bounds, bit ops, len()/protocol comparisons).
_ALLOWED_SMALL_INTS: frozenset[int] = frozenset({0, 1, -1, 2, 100})
# 100.0 converts pack percentage tolerances to fractions; 1e-12 is the documented
# floating point allowance used only when checking an exact equation.
_ALLOWED_SMALL_FLOATS: frozenset[float] = frozenset({0.0})
_FILE_SCOPED_FLOAT_CONSTANTS: dict[tuple[str, str], tuple[float, str]] = {
    ("binding_proof.py", "_PERCENT"): (100.0, "pack percentages are converted to fractions"),
    ("binding_proof.py", "_EXACT_EQUATION_ALLOWANCE"): (1e-12, "floating point allowance for an exact equation"),
    ("test_loop_control.py", "_CATALOGUE_FIND_LIMIT_SEC"): (1.0, "S0 find catalogue performance ceiling"),
}
_FILE_SCOPED_INT_CONSTANTS: dict[tuple[str, str], tuple[int, str]] = {
    ("test_loop_control.py", "_CATALOGUE_PERF_COUNT"): (200, "S0 performance regression uses a two-hundred-entry catalogue"),
    ("ocr_reader.py", "_SINGLE_LINE_MODE"): (7, "the OCR program's own number for the layout mode 'one line of text'"),
}
_ALLOWED_BYTE_BIT_CONSTANTS: frozenset[int] = frozenset(
    {
        3,
        4,
        6,
        8,
        10,
        16,
        18,
        24,
        64,
        80,
        173,
        200,
        253,
        255,
        300,
        400,
        443,
        2048,
        4096,
        65537,
        1946157060,
        251658240,
    }
)
_ALLOWED_SI_FLOATS: frozenset[float] = frozenset({1000.0})
_ALLOWED_CRYPTO_PARAMS = frozenset({"public_exponent", "key_size"})

_FORBIDDEN_NUMERIC_CALL_RE = re.compile(
    r"(?:^|_)(?:time|socket|thread|sleep|settimeout|listen|join|wait|timeout|port|limit)(?:$|_)|(?:^|_)max_",
    re.IGNORECASE,
)
_FORBIDDEN_NUMERIC_NAME_RE = re.compile(
    r"(?:^|_)(?:timeout|wait|port|limit|max|min|size|len|retries|interval|delay|ms|sec)(?:$|_)",
    re.IGNORECASE,
)
_STATUS_DICT_TEXT_KEYS = frozenset(
    {"summary", "message", "error", "detail", "reason", "description", "hint", "title", "label"}
)

# Non-user-facing technical strings (regexes, internal audit/log tags) with 1-line reasons.
_ALLOWED_TECHNICAL_STRINGS: dict[str, str] = {
    " THEN 1 ELSE 0 END) AS type_": "SQL aggregate classifier expression; generated inside guarded metadata query",
    ") IN ('integer', 'real')": "SQLite typeof predicate for numeric value classification",
    ") IS NOT NULL": "SQL non-null predicate for aggregate value classification",
    ") NOT LIKE '0[0-9]%' AND TRY_CONVERT(nvarchar(max), ": "SQL Server canonical numeric text check; prevents stripping leading zeroes from codes",
    ") NOT LIKE '-0[0-9]%' AND TRY_CONVERT(nvarchar(max), ": "SQL Server signed canonical numeric text check; preserves coded identifiers",
    ") IS NOT NULL AND ": "SQL classifier conversion predicate fragment",
    ", 23) IS NOT NULL AND ": "SQL Server ISO-8601 date conversion predicate fragment",
    " LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]%' AND (LEN(": "SQL Server date shape guard; accepts ISO date with optional time",
    " LIKE '____-__-__T%') AND date(": "SQLite ISO date shape guard; rejects digit-only year and code values",
    "injected trust, not user-store evidence": "Internal audit metadata tag for C3 test-only trust injection",
    "Before/after sha256 thumbprint snapshot via ssl.enum_certificates('ROOT') and ssl.enum_certificates('CA')": "Internal audit evidence method description in company_api_tls",
    "ms polling; measured gaps reported per run (bounded_detect_and_kill; not kernel-level prevention)": "Internal machine-readable residual risk suffix in egress_guard",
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


def _call_callee_parts(call: ast.Call) -> list[str]:
    fn = call.func
    parts: list[str] = []
    if isinstance(fn, ast.Name):
        parts.append(fn.id)
    elif isinstance(fn, ast.Attribute):
        parts.append(fn.attr)
        if isinstance(fn.value, ast.Name):
            parts.append(fn.value.id)
    return parts


def _is_len_call(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len"


def _is_len_or_count_expr(node: ast.AST) -> bool:
    if _is_len_call(node):
        return True
    if isinstance(node, ast.Name) and "count" in node.id.lower():
        return True
    if isinstance(node, ast.Attribute) and "count" in node.attr.lower():
        return True
    if isinstance(node, ast.Call) and any("count" in p.lower() for p in _call_callee_parts(node)):
        return True
    return False


def _is_forbidden_numeric_context(node: ast.AST, parents: dict[int, ast.AST]) -> str | None:
    direct_parent = parents.get(id(node))
    is_si_unit_factor = (
        isinstance(node, ast.Constant)
        and type(node.value) is float
        and node.value in _ALLOWED_SI_FLOATS
        and isinstance(direct_parent, ast.BinOp)
        and isinstance(direct_parent.op, (ast.Mult, ast.Div))
    )
    cur = node
    parent = direct_parent
    while isinstance(parent, (ast.BinOp, ast.UnaryOp)):
        cur = parent
        parent = parents.get(id(cur))
    if isinstance(parent, ast.keyword) and parent.value is cur:
        if parent.arg in _ALLOWED_CRYPTO_PARAMS:
            return None
        if parent.arg and _FORBIDDEN_NUMERIC_NAME_RE.search(parent.arg):
            return "operational_kwarg"
        call = parents.get(id(parent))
        if isinstance(call, ast.Call) and any(_FORBIDDEN_NUMERIC_CALL_RE.search(p) for p in _call_callee_parts(call)):
            return "operational_kwarg"
    if isinstance(parent, ast.Call) and cur in parent.args:
        if any(_FORBIDDEN_NUMERIC_CALL_RE.search(p) for p in _call_callee_parts(parent)):
            return "operational_positional_arg"
    if isinstance(parent, ast.Assign) and parent.value is cur:
        if is_si_unit_factor:
            return None
        for target in parent.targets:
            tname = target.id if isinstance(target, ast.Name) else (target.attr if isinstance(target, ast.Attribute) else "")
            if tname and _FORBIDDEN_NUMERIC_NAME_RE.search(tname):
                return "operational_assignment"
    if isinstance(parent, ast.AnnAssign) and parent.value is cur:
        if is_si_unit_factor:
            return None
        target = parent.target
        tname = target.id if isinstance(target, ast.Name) else (target.attr if isinstance(target, ast.Attribute) else "")
        if tname and _FORBIDDEN_NUMERIC_NAME_RE.search(tname):
            return "operational_assignment"
    return None


def _is_allowed_numeric_in_context(val: int | float, node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    if _is_forbidden_numeric_context(node, parents) is not None:
        return False

    parent = parents.get(id(node))

    # Distinguish int vs float strictly (2.0 != 2).
    if type(val) is float:
        if val in _ALLOWED_SMALL_FLOATS:
            return True
        if val in _ALLOWED_SI_FLOATS:
            return isinstance(parent, ast.BinOp) and isinstance(parent.op, (ast.Mult, ast.Div))
        return False

    if type(val) is not int:
        return False
    if val not in _ALLOWED_SMALL_INTS and val not in _ALLOWED_BYTE_BIT_CONSTANTS:
        return False

    compared = node
    compare_parent = parent
    while isinstance(compare_parent, (ast.BinOp, ast.UnaryOp)):
        compared = compare_parent
        compare_parent = parents.get(id(compared))
    if isinstance(compare_parent, ast.Compare):
        if val in (0, 1, -1):
            return True
        if _is_len_call(compare_parent.left) or any(
            _is_len_call(item) for item in compare_parent.comparators
        ):
            return val in (0, 1, -1, 2, 3)
        return False

    # 1. Arithmetic & bit ops.
    if isinstance(parent, ast.BinOp) and isinstance(
        parent.op,
        (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift),
    ):
        return True
    if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Invert):
        return True
    if isinstance(parent, ast.AugAssign) and isinstance(
        parent.op,
        (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift),
    ):
        return True

    # 2. Indexing / slicing (small ints and byte/bit constants, NOT HTTP 300/400 boundaries).
    if isinstance(parent, (ast.Subscript, ast.Slice)) and val not in (200, 300, 400):
        return True

    # 3. range() bounds.
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id == "range" and node in parent.args:
        return True

    # 4. Membership / protocol constant checks (e.g. `port in (80, 443)`, `80 if ... else 443`, `parsed.port or 443`).
    if isinstance(parent, ast.Tuple) and isinstance(parents.get(id(parent)), ast.Compare):
        return True
    if isinstance(parent, (ast.IfExp, ast.BoolOp)) and val in (80, 443):
        return True

    # 6. Cryptographic/wire-protocol constants in struct.pack / bytes / recv / read / rsa.generate_private_key.
    if isinstance(parent, ast.Call):
        callee = _call_callee_parts(parent)
        if any(c in ("pack", "unpack", "pack_into", "unpack_from", "bytes", "bytearray", "recv", "read") for c in callee):
            return val in _ALLOWED_BYTE_BIT_CONSTANTS or val in _ALLOWED_SMALL_INTS
    if isinstance(parent, ast.keyword) and parent.arg in _ALLOWED_CRYPTO_PARAMS:
        return val in _ALLOWED_BYTE_BIT_CONSTANTS

    # 7. Small ints (0, 1, -1, 2, 100) in non-forbidden contexts (assign, default, return, non-forbidden call arg/kwarg).
    if val in _ALLOWED_SMALL_INTS:
        return True

    # 8. Byte/bit constants in module-level protocol constant assignments (e.g. _TDS_HEADER_LEN = 8).
    if isinstance(parent, ast.Assign) and val in _ALLOWED_BYTE_BIT_CONSTANTS:
        return True
    if _numeric_context_kind(node, parents) == "operational_default" and val in _ALLOWED_BYTE_BIT_CONSTANTS:
        return True

    return False


def _is_file_scoped_float(path: Path, node: ast.Constant, parents: dict[int, ast.AST]) -> bool:
    parent = parents.get(id(node))
    if isinstance(parent, ast.Assign) and parent.value is node:
        targets = parent.targets
    elif isinstance(parent, ast.AnnAssign) and parent.value is node:
        targets = [parent.target]
    else:
        return False
    return any(isinstance(target, ast.Name)
               and _FILE_SCOPED_FLOAT_CONSTANTS.get((path.name, target.id), (None, ""))[0] == node.value
               for target in targets)


def _is_file_scoped_int(path: Path, node: ast.Constant, parents: dict[int, ast.AST]) -> bool:
    if type(node.value) is not int:
        return False
    parent = parents.get(id(node))
    if isinstance(parent, ast.Assign) and parent.value is node:
        targets = parent.targets
    elif isinstance(parent, ast.AnnAssign) and parent.value is node:
        targets = [parent.target]
    else:
        return False
    return any(isinstance(target, ast.Name)
               and _FILE_SCOPED_INT_CONSTANTS.get((path.name, target.id), (None, ""))[0] == node.value
               for target in targets)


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


_ACCESSOR_CALL_NAMES = frozenset(
    {
        "get_message",
        "_msg_off_01",
        "_msg_off_03",
        "safety_floor",
        "engine_setting",
        "get_engine_setting",
        "load_prompt",
        "get_prompt",
        "sql_allowed_functions",
    }
)


def _is_catalogue_key_arg(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    """Exempt only the first positional string argument passed directly to a config/message accessor."""
    parent = parents.get(id(node))
    if not isinstance(parent, ast.Call):
        return False
    fn = parent.func
    name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
    if name not in _ACCESSOR_CALL_NAMES:
        return False
    return bool(parent.args) and parent.args[0] is node


# The files of the Build: a value that is no setting of the admin stands here with its reason (core2-period step 5).
# (file, pattern of the finding, reason). Anything not listed is a finding.
_NUM = r"Unapproved numeric literal (?:{})$"
_CODE = r"""strings\.en\.yaml: '(?:[a-z0-9]+(?:_[a-z0-9]+)+|cancelled|MODEL_INCOMPLETE)'$"""
_CODE_REASON = "internal code of an error or state, compared by the program; screens take their words from the strings files"
_BUILD_REASONS: tuple[tuple[str, str, str], ...] = tuple(
    (name, _CODE, _CODE_REASON) for name in (
        "build_checks.py", "build_connect.py", "build_contract.py", "build_decide.py", "build_journal.py", "build_layer.py",
        "build_model_lease.py", "build_prompts.py", "build_read.py", "build_run.py", "build_runner.py")
) + (
    ("build_periods.py", _NUM.format("-?(?:2|3|4|5|6|7|12|13|31|2000)"),
     "the calendar itself: days of a week, months of a year, quarter and half year, century of a two-digit year"),
    ("build_findings.py", _NUM.format("7"), "place of the month part in a written date"),
    ("build_findings.py", _NUM.format("2"), "a readable word has at least two letters"),
    ("build_findings.py", _NUM.format(r"0\.5|1000"),
     "bound of a proof, not a choice of the admin: share of a list a code column uses, rows looked at for examples"),
    ("build_connect.py", _NUM.format(r"-2|1\.0|2"), "arithmetic: last but one, one divided by a factor, two lists make a series"),
    ("build_connect.py", _NUM.format("1000"), "bound of work: codes of one column looked at"),
    ("build_contract.py", _NUM.format("1|4|8|160|240"), "bounds of the reply format of the AI, part of the contract"),
    ("build_copies.py", _NUM.format("2000000|3"), "bound of memory: longest list compared; lines shown as examples"),
    ("build_checks.py", _NUM.format("200"), "digits of exact decimal arithmetic"),
    ("build_decide.py", _NUM.format("9|18|60"), "digits and decimal places of exact decimal arithmetic and of the column type"),
    ("build_facts.py", _NUM.format(r"500|1\.0"), "bound of work: numbers sampled per column; the share 1 means all"),
    ("build_journal.py", _NUM.format("5|7"), "place of a field in a row of the journal"),
    ("build_layer.py", _NUM.format("0"), "no second try inside one call; the runner repeats"),
    ("build_prompts.py", _NUM.format("80|120"), "length bound of a field in the reply format of the AI"),
    ("build_questions.py", _NUM.format("9|12"), "digits a factor is rounded to; how many names one question lists"),
    ("build_read.py", _NUM.format("4"), "shortest word from which the Arabic article is taken off"),
    ("build_review_service.py", _NUM.format("-2|100"), "writing of a number on the screen: cut '.0', no decimals from 100 on"),
    ("build_run.py", _NUM.format(r"1\.0"), "the factor one: nothing is converted"),
    ("build_runner.py", _NUM.format(r"1\.0|3600(?:\.0)?"), "factor one; seconds of an hour and the most one line of a list holds"),
    ("build_sources.py", _NUM.format("60|84"), "length of a page title used as a list name; letter T of a column type"),
    ("build_texts.py", _NUM.format(r"0\.5|60|240|3600"), "square root, seconds of a minute and an hour, length of a quoted place"),
    ("build_texts.py", r"strings\.en\.yaml: .*(?:\\\\b|january february)", "pattern or month words that read a sentence of a document"),
    ("build_review_service.py", r"strings\.en\.yaml: '\(\.\*\?\) from ", "pattern that reads a stored sentence"),
    ("build_periods.py", r"strings\.en\.yaml: .*\(\?", "pattern that reads a period in a name"),
)


def _has_reason(path: Path, violation: "LiteralViolation") -> bool:
    return path.parent.name == "engine" and any(
        path.name == name and re.search(pattern, violation.detail) for name, pattern, _why in _BUILD_REASONS)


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
                if not _is_allowed_numeric_in_context(val, node, parents):
                    violations.append(
                        LiteralViolation(
                            file=rel,
                            line=node.lineno,
                            kind=_is_forbidden_numeric_context(node, parents) or _numeric_context_kind(node, parents),
                            detail=f"Unapproved numeric literal {val!r}",
                        )
                    )

    for node in ast.walk(tree):
        # 1. Default-deny numeric literals (context-aware).
        if (
            isinstance(node, ast.Constant)
            and id(node) not in negated_constant_ids
            and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool)
        ):
            val = node.value
            if (not _is_allowed_numeric_in_context(val, node, parents)
                    and not _is_file_scoped_float(path, node, parents)
                    and not _is_file_scoped_int(path, node, parents)):
                violations.append(
                    LiteralViolation(
                        file=rel,
                        line=node.lineno,
                        kind=_is_forbidden_numeric_context(node, parents) or _numeric_context_kind(node, parents),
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

            if _is_catalogue_key_arg(node, parents) or _is_inside_sql_joined_str(node, parents):
                continue

            parent = parents.get(id(node))
            # Direct string literal passed to an exception constructor in `raise Exc("...")`.
            in_exc_ctor = False
            if isinstance(parent, ast.Call) and node in parent.args:
                if isinstance(parents.get(id(parent)), ast.Raise):
                    in_exc_ctor = True
            elif isinstance(parent, ast.keyword) and parent.value is node:
                call_node = parents.get(id(parent))
                if isinstance(call_node, ast.Call) and isinstance(parents.get(id(call_node)), ast.Raise):
                    in_exc_ctor = True

            in_msg_kwarg = (
                isinstance(parent, ast.keyword)
                and parent.arg is not None
                and parent.arg.lower() in _MESSAGE_KWARG_NAMES
            )
            in_status_dict = False
            if isinstance(parent, ast.Dict) and _has_ancestor(parent, parents, (ast.Return,)) is not None:
                for k, v in zip(parent.keys, parent.values):
                    if v is node and isinstance(k, ast.Constant) and isinstance(k.value, str):
                        if k.value.lower() in _STATUS_DICT_TEXT_KEYS:
                            in_status_dict = True
                            break

            if in_exc_ctor or in_msg_kwarg or in_status_dict or _is_sentence_like(text):
                violations.append(
                    LiteralViolation(
                        file=rel,
                        line=node.lineno,
                        kind="hardcoded_user_message",
                        detail=f"User-facing string must come from strings.en.yaml: {text[:70]!r}",
                    )
                )

    return [v for v in violations if not _has_reason(path, v)]


def scan_engine_directory(engine_dir: Path = _ENGINE_DIR) -> list[LiteralViolation]:
    all_violations: list[LiteralViolation] = []
    for py_file in sorted(engine_dir.rglob("*.py")):
        all_violations.extend(scan_python_file(py_file))
    return all_violations


class TestLiteralScan(unittest.TestCase):
    def test_binding_proof_float_constants_are_allowed_only_by_named_file_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            allowed = Path(tmp) / "binding_proof.py"
            denied = Path(tmp) / "other.py"
            source = "_PERCENT = 100.0\n_EXACT_EQUATION_ALLOWANCE = 1e-12\n"
            allowed.write_text(source, encoding="utf-8")
            denied.write_text(source, encoding="utf-8")
            self.assertFalse([v for v in scan_python_file(allowed) if v.kind.startswith("operational_")])
            self.assertEqual(len([v for v in scan_python_file(denied) if v.kind.startswith("operational_")]), 2)

    def test_loop_retry_limit_literal_has_no_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "answer_loop.py"
            candidate.write_text("_LOOP_RETRY_LIMIT = 1\n", encoding="utf-8")
            self.assertTrue([v for v in scan_python_file(candidate) if v.kind.startswith("operational_")])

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

    def test_negative_self_test_context_aware_and_short_strings(self) -> None:
        snippets = {
            "settimeout_400": "sock.settimeout(400)\n",
            "settimeout_arith": "sock.settimeout(400 * 1)\n",
            "settimeout_neg": "sock.settimeout(-400)\n",
            "join_timeout_2_0": "t.join(timeout=2.0)\n",
            "join_timeout_arith": "t.join(timeout=1 + 2)\n",
            "x_timeout_10": "x_timeout = 10\n",
            "x_timeout_arith": "x_timeout = 400 * 1\n",
            "elapsed_gt_400": "def f(elapsed):\n    return elapsed > 400\n",
            "elapsed_gt_arithmetic": "def f(elapsed):\n    return elapsed > 400 * 1\n",
            "elapsed_gt_negative": "def f(elapsed):\n    return elapsed > -400\n",
            "len_gt_99999": "def f(items):\n    return len(items) > 99999\n",
            "row_count_gt_5000": "def f(row_count):\n    return row_count > 5000\n",
            "len_gt_3_5": "def f(items):\n    return len(items) > 3.5\n",
            "elapsed_gt_1_0": "def f(elapsed):\n    return elapsed > 1.0\n",
            "raise_short": 'raise ValueError("bad")\n',
            "status_dict_short": 'def f():\n    return {"summary": "ok"}\n',
            "generic_get": 'def f(d):\n    return d.get("User-visible message here.")\n',
            "accessor_kwarg": 'get_message("MSG-SQL-01", detail="Hardcoded user message here.")\n',
            "accessor_nested": 'get_message("MSG-SQL-01", detail=helper("User message here."))\n',
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, code in snippets.items():
                tmp_file = Path(tmp) / f"{name}.py"
                tmp_file.write_text(code, encoding="utf-8")
                violations = scan_python_file(tmp_file)
                self.assertGreater(
                    len(violations),
                    0,
                    f"Expected context-aware literal scan to flag {name}: {code!r}",
                )

    def test_r09_allows_safe_comparisons_and_catalogue_key(self) -> None:
        safe_code = (
            "def f(x, count, row_count):\n"
            "    a = len(x) > 0\n"
            "    b = count == 1\n"
            "    c = row_count > 0\n"
            "    d = row_count != -1\n"
            '    msg = get_message("MSG-SQL-01")\n'
            "    return (a, b, c, d, msg)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_file = Path(tmp) / "safe.py"
            tmp_file.write_text(safe_code, encoding="utf-8")
            violations = scan_python_file(tmp_file)
            self.assertEqual(violations, [])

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
