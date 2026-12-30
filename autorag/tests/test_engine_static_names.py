"""Static check: no test table, no invented origin in `autorag/engine` (strings, docstrings AND comments).

Fails on: the words synthetic / fixture, names like g5_..., a 64-character hex literal, and "<c>" * 64.
An exception is allowed only by file + text + reason, in ALLOWED below.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[1] / "engine"

_PATTERNS = {
    "word synthetic/fixture": re.compile(r"(?i)synthetic|fixture"),
    "g<number>_ name": re.compile(r"\bg\d+_\w"),
    "64-char hex literal": re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])"),
}

# (file name, text that must appear in the hit, reason). Anything not listed here is a failure.
ALLOWED: tuple[tuple[str, str, str], ...] = (
    ("audit.py", '"0" * 64', "_GENESIS_HASH: start of the audit hash chain, not a provenance"),
    ("config.py", "g1_config.yaml", "the engine's own config file name, not a table"),
    ("reader_registry.py", "g1_config.yaml", "the engine's own config file name, not a table"),
    ("core_options.py", "g1_config.yaml", "the engine's own config file name, not a table"),
    ("finished_layer.py", "g1_config.yaml", "the engine's own config file name, not a table"),
    ("discovery_cli.py", "g1_config.yaml", "docstring names the engine's own config file"),
    ("sensitive.py", "g1_config.yaml", "docstring names the engine's own config file"),
    ("metric_guards.py", "g3_", "generated SQL alias prefix (risk: a real column with that name)"),
    ("knowledge_report.py", "fixture", "item source kind 'fixture' of the knowledge contract"),
    ("audit.py", "g9_security", "name of the G9 settings section in the engine settings file, not a test table (PM ruling 2026-12-23)"),
    ("auth_session.py", "g9_security", "name of the G9 settings section in the engine settings file, not a test table (PM ruling 2026-12-23)"),
    ("auth_store.py", "g9_security", "name of the G9 settings section in the engine settings file, not a test table (PM ruling 2026-12-23)"),
    ("model_adapter.py", "g9_security", "name of the G9 settings section in the engine settings file, not a test table (PM ruling 2026-12-23)"),
    ("private_codes.py", "g9_security", "name of the G9 settings section in the engine settings file, not a test table (PM ruling 2026-12-23)"),
    ("win_owner.py", "g9_security", "name of the G9 settings section in the engine settings file, not a test table (PM ruling 2026-12-23)"),
    ("unicode_fold_table.py", "GENERATED FILE", "docstring lists SHA-256 digests of the Unicode data files (generated file)"),
)


def _allowed(file_name: str, hit_text: str) -> bool:
    return any(file_name == f and needle in hit_text for f, needle, _reason in ALLOWED)


def scan(engine_dir: Path) -> list[str]:
    """Return one line per forbidden hit: file:line: kind: text."""
    hits: list[str] = []
    for path in sorted(engine_dir.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        found: list[tuple[int, str]] = []
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                found.append((node.lineno, node.value))
            elif (
                isinstance(node, ast.BinOp)
                and isinstance(node.op, ast.Mult)
                and isinstance(node.left, ast.Constant)
                and isinstance(node.left.value, str)
                and len(node.left.value) == 1
                and isinstance(node.right, ast.Constant)
                and node.right.value == 64
            ):
                text = f'"{node.left.value}" * 64'
                if not _allowed(path.name, text):
                    hits.append(f"{path.name}:{node.lineno}: repeated character * 64: {text}")
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                found.append((tok.start[0], tok.string))
        for line, text in found:
            for kind, rx in _PATTERNS.items():
                m = rx.search(text)
                if m and not _allowed(path.name, text):
                    hits.append(f"{path.name}:{line}: {kind}: {text.strip()[:100]!r}")
    return hits


def test_engine_has_no_test_table_names_or_invented_hashes() -> None:
    hits = scan(ENGINE_DIR)
    assert not hits, "forbidden names in autorag/engine:\n" + "\n".join(hits)


def test_allowed_list_entries_still_match_something() -> None:
    """An exception that no longer matches anything must be removed, so the list cannot rot."""
    seen = set()
    for f, needle, _reason in ALLOWED:
        text = (ENGINE_DIR / f).read_text(encoding="utf-8")
        if needle in text:
            seen.add((f, needle))
    assert seen == {(f, n) for f, n, _ in ALLOWED}
