"""Tests of the e-mail rule of scripts/ci/prepush_check.sh (run locally: python -m pytest scripts/ci/test_prepush_email.py).

Not under autorag/tests on purpose: the GitHub gate collects autorag/tests/test_*.py only.
Each case builds a throw-away git repo with one commit on ci/t and runs the real check script.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent / "prepush_check.sh"
# The "@" is joined at run time so this file itself never contains a full address (the upload check scans it too).
AT = "@"


def _bash() -> str:
    for cand in (r"C:\Program Files\Git\usr\bin\bash.exe", r"C:\Program Files\Git\bin\bash.exe"):
        if Path(cand).is_file():
            return cand
    found = shutil.which("bash")
    if not found:
        raise AssertionError("Git Bash is required for these tests")
    return found


def _run_check(text: str, filename: str = "docs/a.txt") -> tuple[int, str]:
    bash = _bash()
    git_bin = str(Path(bash).parent)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        repo = tmp_path / "repo"
        ext = tmp_path / "ext"
        repo.mkdir()
        ext.mkdir()
        (ext / "names.txt").write_text("Zanzibarcorp\r\n", encoding="utf-8")
        (ext / "lines.txt").write_text("docs/none.py\tnothing\n", encoding="utf-8")
        env = dict(os.environ)
        env["PATH"] = git_bin + os.pathsep + env.get("PATH", "")
        env["AUTORAG_PRIVATE_NAMES"] = str(ext / "names.txt")
        env["AUTORAG_ALLOWED_SECRETS"] = str(ext / "lines.txt")
        env["AUTORAG_ALLOWED_FILES"] = str(ext / "missing_ok.txt")

        def git(*args: str) -> None:
            subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)

        git("init", "-q")
        git("config", "user.name", "t")
        git("config", "user.email", "t@example.test")
        (repo / "base.txt").write_text("base\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        git("update-ref", "refs/remotes/origin/master", "HEAD")
        git("checkout", "-q", "-b", "ci/t")
        target = repo / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        git("add", "-A")
        git("commit", "-q", "-m", "t")
        proc = subprocess.run(
            [bash, str(_SCRIPT), "ci/t"], cwd=repo, env=env, capture_output=True, text=True, timeout=180, check=False
        )
        return proc.returncode, proc.stdout + proc.stderr


class TestEmailRuleUsesTheParsedDomain(unittest.TestCase):
    def assertPasses(self, text: str, filename: str = "docs/a.txt") -> None:
        rc, out = _run_check(text, filename)
        self.assertEqual(rc, 0, out)

    def assertStops(self, text: str, filename: str = "docs/a.txt") -> None:
        rc, out = _run_check(text, filename)
        self.assertEqual(rc, 1, out)
        self.assertIn("E-mail addresses", out)
        # the hit is reported as file:line, never with the whole address
        self.assertIn("docs/", out)

    def test_reserved_example_domains_pass(self) -> None:
        for addr in ("a" + AT + "b.example", "x" + AT + "mail.example.com", "a" + AT + "example.com", "a" + AT + "example.net", "a" + AT + "example.org",
                     "a" + AT + "corp.test", "a" + AT + "corp.invalid", "x" + AT + "mail.example.org"):
            with self.subTest(addr=addr):
                self.assertPasses(f"contact {addr} now\n")

    def test_lookalike_and_real_domains_stop(self) -> None:
        for addr in ("a" + AT + "example.com.evil.net", "a" + AT + "notexample.com", "a" + AT + "company.com", "a" + AT + "examplecom.org", "a" + AT + "example.co"):
            with self.subTest(addr=addr):
                self.assertStops(f"contact {addr} now\n")

    def test_address_followed_by_a_file_ending_or_more_text_stops(self) -> None:
        for text in ("see call_jane.doe" + AT + "example.com.md\n", "a" + AT + "b.example.txt\n", "a" + AT + "example.com_x\n", "a" + AT + "example.com1\n",
                     "a" + AT + "b.example-more\n", "a" + AT + "example.com.evil\n"):
            with self.subTest(text=text):
                self.assertStops(text)

    def test_address_at_the_end_of_a_sentence_or_line_passes(self) -> None:
        self.assertPasses("mail a" + AT + "b.example.\n")
        self.assertPasses("mail a" + AT + "b.example\n")
        self.assertPasses("(a" + AT + "b.example), thanks\n")

    def test_e_mail_in_a_file_name_stops_by_domain_too(self) -> None:
        self.assertStops("x\n", "docs/alice" + AT + "realcorp.com.txt")
        self.assertPasses("x\n", "docs/alice" + AT + "b.example")

    def test_fixed_exceptions_still_pass_and_decorators_do_not_match(self) -> None:
        self.assertPasses("noreply" + AT + "anthropic.com git" + AT + "github.com\n")
        self.assertPasses("@pytest.mark.parametrize\n")

    def test_value_is_never_printed(self) -> None:
        rc, out = _run_check("contact person" + AT + "realcorp.io now\n")
        self.assertEqual(rc, 1)
        self.assertNotIn("realcorp", out)


if __name__ == "__main__":
    unittest.main()
