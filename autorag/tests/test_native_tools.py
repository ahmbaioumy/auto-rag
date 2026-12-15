"""Tests for absolute native-tool resolution (no PATH / cwd hijack of sqlcmd/powershell)."""

from __future__ import annotations

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from autorag.testsupport import native_tools
from autorag.testsupport import sql_fixture_driver

_REPO = Path(__file__).resolve().parent.parent.parent
_BANNED = {"sqlcmd", "powershell", "certutil", "icacls", "netsh", "whoami"}
_SUBPROCESS_FUNCS = {"run", "Popen", "call", "check_call", "check_output"}


def _first_argv_const(call: ast.Call) -> str | None:
    arg = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "args"), None)
    if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
        first = arg.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
    elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value.split()[0] if arg.value.split() else None
    return None


def find_bare_calls(paths: list[Path]) -> list[str]:
    bad: list[str] = []
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if not (isinstance(fn, ast.Attribute) and fn.attr in _SUBPROCESS_FUNCS):
                continue
            if not (isinstance(fn.value, ast.Name) and fn.value.id == "subprocess"):
                continue
            first = _first_argv_const(node)
            if first is None:
                continue
            name = first.lower()
            if name.endswith(".exe"):
                name = name[:-4]
            if name in _BANNED:
                bad.append(f"{path}:{node.lineno}: bare {first!r}")
    return bad


class NativeToolsHelperTests(unittest.TestCase):
    def test_powershell_path_absolute_and_exists(self) -> None:
        p = native_tools.powershell_path()
        self.assertTrue(os.path.isabs(p))
        self.assertTrue(p.lower().endswith(os.path.join("windowspowershell", "v1.0", "powershell.exe")))
        self.assertTrue(os.path.isfile(p))

    def test_sqlcmd_path_absolute_and_exists_when_installed(self) -> None:
        try:
            p = native_tools.sqlcmd_path()
        except FileNotFoundError:
            self.skipTest("sqlcmd not installed on this machine")
        self.assertTrue(os.path.isabs(p))
        self.assertEqual(os.path.basename(p).lower(), "sqlcmd.exe")
        self.assertTrue(os.path.isfile(p))

    def test_sqlcmd_missing_raises_clear_error(self) -> None:
        with patch.object(native_tools, "sqlcmd_candidates", return_value=[]):
            with self.assertRaises(FileNotFoundError):
                native_tools.sqlcmd_path()

    def test_no_bare_native_tool_subprocess_calls(self) -> None:
        files = sorted((_REPO / "autorag").rglob("*.py")) + sorted((_REPO / "PROJECT_HQ" / "tools").glob("*.py"))
        self.assertGreater(len(files), 10)
        self.assertEqual(find_bare_calls(files), [])

    def test_static_scanner_detects_bare_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "x.py"
            f.write_text("import subprocess\nsubprocess.run(['sqlcmd', '-Q', 'x'])\nsubprocess.Popen(['powershell.exe'])\n", encoding="utf-8")
            self.assertEqual(len(find_bare_calls([f])), 2)

    def test_hijack_on_path_and_cwd_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as evil, tempfile.TemporaryDirectory() as cwd_dir:
            for d in (evil, cwd_dir):
                for n in ("sqlcmd.exe", "powershell.exe"):
                    Path(d, n).write_bytes(b"MZ fake")
            old_cwd = os.getcwd()
            real_ps = native_tools.powershell_path()
            try:
                os.chdir(cwd_dir)
                with patch.dict(os.environ, {"PATH": evil + os.pathsep + os.environ.get("PATH", "")}):
                    ps = native_tools.powershell_path()
                    self.assertEqual(ps, real_ps)
                    self.assertNotIn(evil.lower(), ps.lower())
                    self.assertNotIn(cwd_dir.lower(), ps.lower())
                    try:
                        sq = native_tools.sqlcmd_path()
                    except FileNotFoundError:
                        sq = None
                    if sq is not None:
                        self.assertNotIn(evil.lower(), sq.lower())
                        self.assertNotIn(cwd_dir.lower(), sq.lower())
                    # driver really uses the resolver: argv[0] passed to subprocess is the absolute path
                    with patch("autorag.testsupport.sql_fixture_driver.subprocess.run") as run:
                        run.return_value.stdout = ""
                        try:
                            sql_fixture_driver._query_db_snapshot_once()
                        except Exception:
                            pass
                        if sq is not None:
                            argv = run.call_args.args[0]
                            self.assertEqual(argv[0], sq)
                            self.assertTrue(os.path.isabs(argv[0]))
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
