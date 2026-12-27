"""G9: the restamped kit ZIP differs from the ZIP at the G9 plan stamp ONLY by the new catalogue strings and their manifest line.

Compares member names and uncompressed bytes between the ZIP committed at the G9 stamp (WO-G9-SEC-STAMP.md) and the ZIP in
the working tree, checks the checked-out payload against the archive and the recorded SHA-256. Needs `git` and the stamp commit.
"""

from __future__ import annotations

import hashlib
import io
import subprocess
import unittest
import zipfile
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
_HANDOFF = _REPO / "AutoRAG_Opus_Handoff"
_ZIP = _HANDOFF / "AutoRAG_v6.4_Agent_Kit.zip"
_STAMP = "PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-STAMP.md"
_ZIP_IN_GIT = "AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip"
_ALLOWED_CHANGED_SUFFIXES = ("config/strings.en.yaml", "MANIFEST.sha256")


def _git(*args: str) -> bytes:
    done = subprocess.run(["git", *args], cwd=str(_REPO), capture_output=True, check=True)
    return done.stdout


class TestRestampMembers(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        stamp_commit = _git("log", "-1", "--format=%H", "--", _STAMP).decode("ascii").strip()
        assert stamp_commit, "the G9 stamp commit was not found"
        cls.old = zipfile.ZipFile(io.BytesIO(_git("cat-file", "blob", f"{stamp_commit}:{_ZIP_IN_GIT}")))
        cls.new = zipfile.ZipFile(_ZIP)
        cls.addClassCleanup(cls.old.close)
        cls.addClassCleanup(cls.new.close)

    def test_same_member_names(self) -> None:
        self.assertEqual(sorted(self.old.namelist()), sorted(self.new.namelist()))

    def test_only_the_strings_catalogue_and_its_manifest_line_changed(self) -> None:
        changed = sorted(n for n in self.new.namelist() if not n.endswith("/") and self.old.read(n) != self.new.read(n))
        self.assertTrue(changed)
        unexplained = [n for n in changed if not n.endswith(_ALLOWED_CHANGED_SUFFIXES)]
        self.assertEqual(unexplained, [], f"unexplained changed members: {unexplained}")
        self.assertTrue(any(n.endswith("config/strings.en.yaml") for n in changed))

    def test_catalogue_only_gained_messages_and_every_old_message_is_unchanged(self) -> None:
        name = next(n for n in self.new.namelist() if n.endswith("config/strings.en.yaml"))
        old_doc = yaml.safe_load(self.old.read(name))
        new_doc = yaml.safe_load(self.new.read(name))
        old_msgs, new_msgs = old_doc["messages"], new_doc["messages"]
        self.assertTrue(set(old_msgs) <= set(new_msgs))
        self.assertEqual({k: new_msgs[k] for k in old_msgs}, old_msgs)
        added = sorted(set(new_msgs) - set(old_msgs))
        self.assertTrue(added)
        self.assertTrue(all(k.startswith(("MSG-ACC-", "MSG-SEC-")) for k in added), added)
        self.assertEqual({k: v for k, v in new_doc.items() if k != "messages"}, {k: v for k, v in old_doc.items() if k != "messages"})

    def test_manifest_differs_only_in_the_strings_line(self) -> None:
        name = next(n for n in self.new.namelist() if n.endswith("MANIFEST.sha256"))
        old_lines = self.old.read(name).decode("utf-8").splitlines()
        new_lines = self.new.read(name).decode("utf-8").splitlines()
        self.assertEqual(len(old_lines), len(new_lines))
        differing = [n for o, n in zip(old_lines, new_lines) if o != n]
        self.assertEqual(len(differing), 1)
        self.assertIn("config/strings.en.yaml", differing[0])

    def test_checked_out_payload_equals_the_archive(self) -> None:
        mismatched: list[str] = []
        for name in self.new.namelist():
            if name.endswith("/"):
                continue
            path = _HANDOFF / name
            if not path.is_file() or path.read_bytes() != self.new.read(name):
                mismatched.append(name)
        self.assertEqual(mismatched, [])

    def test_recorded_zip_hash_matches(self) -> None:
        recorded = (_HANDOFF / "AutoRAG_v6.4_Agent_Kit.zip.sha256").read_text(encoding="ascii").split()[0]
        self.assertEqual(hashlib.sha256(_ZIP.read_bytes()).hexdigest(), recorded)


if __name__ == "__main__":
    unittest.main()
