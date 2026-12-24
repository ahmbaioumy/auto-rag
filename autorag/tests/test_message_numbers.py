"""WO-join3-b4: one message number means one thing: one text in the two catalogues, one constant name in the code."""

from __future__ import annotations

import ast
import collections
import re
import unittest
from pathlib import Path

import yaml

from autorag.engine.config import ConfigService

_ROOT = Path(__file__).resolve().parents[1]
_ID = re.compile(r"MSG-[A-Z0-9]+-\d+")
# older second names of one number, all with the same meaning; a new pair is a clash of two branches and must get its own number
_KNOWN_SECOND_NAMES = {
    "MSG-ACC-02": {"MSG_CHANGED", "MSG_REVOKED"},
    "MSG-ACC-04": {"MSG_VAULT", "_MSG_ACC_04"},
    "MSG-KNW-01": {"MSG_NOTHING_FOUND", "MSG_NO_REVIEW", "MSG_UNKNOWN"},
    "MSG-KNW-04": {"MSG_NEEDS_CONFIRMATION", "MSG_UNCONFIRMED"},
    "MSG-PRV-01": {"MSG_REFUSED", "_MSG_PRIVACY"},
    "MSG-PRV-04": {"MSG_HIDE_CHANGED", "MSG_PRIVACY_CHANGED"},
    "MSG-SEC-13": {"MSG_NOT_SAVED", "_MSG_CHANGED_MEANWHILE"},
}


def _messages(node: object):
    """(number, text) of every message in a catalogue, at any depth."""
    if isinstance(node, dict):
        for key, value in node.items():
            if _ID.fullmatch(str(key)):
                yield str(key), value
            else:
                yield from _messages(value)


def _constants(source: str):
    """(number, name) of every module constant that is assigned a message number."""
    for node in ast.parse(source).body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            pairs = (zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple)
                     else [(target, node.value)])
            for name, value in pairs:
                if isinstance(name, ast.Name) and isinstance(value, ast.Constant) and _ID.fullmatch(str(value.value)):
                    yield value.value, name.id


class MessageNumbers(unittest.TestCase):
    def test_a_number_has_one_text_in_the_kit_and_the_proposal_file(self) -> None:
        texts = collections.defaultdict(set)
        for path in (ConfigService().strings_path, _ROOT / "ui" / "strings.proposal.yaml"):
            found = list(_messages(yaml.safe_load(Path(path).read_text(encoding="utf-8"))))
            self.assertTrue(found, path)
            for number, text in found:
                texts[number].add(str(text))
        self.assertEqual({number: sorted(t) for number, t in texts.items() if len(t) > 1}, {})

    def test_a_number_stands_for_one_constant_in_the_code(self) -> None:
        names = collections.defaultdict(set)
        for path in _ROOT.rglob("*.py"):
            if "tests" not in path.parts:
                for number, name in _constants(path.read_text(encoding="utf-8-sig")):
                    names[number].add(name)
        self.assertIn("MSG-SEM-40", names)
        self.assertEqual({number: sorted(n) for number, n in names.items()
                          if len(n) > 1 and not n <= _KNOWN_SECOND_NAMES.get(number, set())}, {})


if __name__ == "__main__":
    unittest.main()
