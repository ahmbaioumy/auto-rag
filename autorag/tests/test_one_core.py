"""onecore O1, structural: there is ONE way to figures. Read over the source (like the core purity scan), no data needed.

1. Only the modules named here may run a query on a data connection (`execute_query`); a new module that does fails this test.
2. Only the calculation core (answer_engine.py) may plan a measure (`metric_builder.build`, `visible_rows`) for an answer.
3. The answer-time modules around the core (the AI loop, its tools, the AI runner, ask back, the app, the pages) never build SQL
   (no sqlglot select or aggregate is constructed there) and never import the connector.
UNTESTED when written (25 Dec 2026): run on GitHub. Red before: loop_tools.py called execute_query (via `_read`), mb.build
(`_plan`, `_latest_period`), mb.visible_rows (`_count`) and built a SELECT with GROUP BY / ORDER BY (`_latest_period`).
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SKIP_PARTS = {"tests", "proofs", "testsupport", "__pycache__"}

# module (path below autorag/) -> why it may run a query
_MAY_QUERY = {
    "engine/answer_engine.py": "THE calculation core: every figure of an answer",
    "engine/answer_factory.py": "the member list of one user (names only, no figure)",
    "engine/sql_connector.py": "the connector itself",
    "engine/app_sources.py": "a wrapper: re-reads the changed workbook, then hands the caller's query to the connector",
    "engine/discovery.py": "build time: what the tables hold",
    "engine/binding_proof.py": "build time: which column is meant",
    "engine/join_evidence.py": "build time: how tables join",
    "engine/knowledge_refresh.py": "build and daily update: capture of the knowledge layer",
    "ui/sources_pages.py": "the admin's connection test",
    "engine/shapes.py": "what must hold before a figure over parts, and the counts said beside a time figure (guarded release)",
}
_MAY_PLAN = {"engine/answer_engine.py", "engine/metric_builder.py"}
_AROUND_THE_CORE = {"engine/answer_loop.py", "engine/loop_tools.py", "engine/ai_path.py", "engine/ask_back.py", "app_main.py"}
_BUILDERS = {"select", "Select", "Sum", "Count", "Avg", "Min", "Max", "Group", "Order", "subquery", "Subquery"}


def _modules() -> list[tuple[str, ast.AST]]:
    found = []
    for path in sorted(_ROOT.rglob("*.py")):
        rel = path.relative_to(_ROOT)
        if _SKIP_PARTS & set(rel.parts):
            continue
        found.append((rel.as_posix(), ast.parse(path.read_text(encoding="utf-8-sig"))))
    return found


def _called(tree: ast.AST) -> list[tuple[str, str]]:
    """(object name or "", attribute or function name) of every call."""
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                owner = func.value.id if isinstance(func.value, ast.Name) else ""
                calls.append((owner, func.attr))
            elif isinstance(func, ast.Name):
                calls.append(("", func.id))
    return calls


class OneWayToFigures(unittest.TestCase):
    def test_only_the_named_modules_run_queries(self) -> None:
        wrong = sorted(name for name, tree in _modules()
                       if any(attr == "execute_query" for _, attr in _called(tree)) and name not in _MAY_QUERY)
        self.assertEqual(wrong, [])

    def test_only_the_core_plans_a_measure(self) -> None:
        wrong = []
        for name, tree in _modules():
            for owner, attr in _called(tree):
                if (owner in ("mb", "metric_builder") and attr in ("build", "visible_rows")) and name not in _MAY_PLAN:
                    wrong.append(f"{name}: {owner}.{attr}")
        self.assertEqual(wrong, [])

    def test_the_modules_around_the_core_build_no_sql_and_import_no_connector(self) -> None:
        wrong = []
        for name, tree in _modules():
            if name not in _AROUND_THE_CORE and not name.startswith("ui/"):
                continue
            for owner, attr in _called(tree):
                if owner in ("exp", "sqlglot") and attr in _BUILDERS:
                    wrong.append(f"{name}: {owner}.{attr}")
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("sql_connector") and name != "ui/sources_pages.py":
                    wrong.append(f"{name}: imports sql_connector")
        self.assertEqual(wrong, [])

    def test_the_loop_tools_get_figures_only_from_the_core(self) -> None:
        source = (_ROOT / "engine" / "loop_tools.py").read_text(encoding="utf-8")
        self.assertIn("self.e.figures(", source)
        for gone in ("def _read(", "def _count(", "def _state(", "def _run(", "def _plan(", "execute_query", "mb.build(",
                     "visible_rows("):
            self.assertNotIn(gone, source)


if __name__ == "__main__":
    unittest.main()
