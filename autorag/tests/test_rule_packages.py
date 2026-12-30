"""The folder with the macro reader's packages: exactly the pinned ones, nothing under GPL, LGPL or AGPL.
Runs where RULES_FOLDER names the folder (the GitHub job "rules")."""
from __future__ import annotations

import os
from pathlib import Path
import re
import socket

import pytest

_FOLDER = os.environ.get("RULES_FOLDER")
pytestmark = pytest.mark.skipif(not _FOLDER, reason="RULES_FOLDER is not set")
_COPYLEFT = re.compile(rb"(?i)GNU\s+(?:LESSER\s+|AFFERO\s+|LIBRARY\s+)?GENERAL\s+PUBLIC\s+LICEN[CS]E|\b[AL]?GPL(?:-?[23])?\b")
_TEXT = {".py", ".txt", ".md", ".rst", ""}


def _pinned() -> dict[str, str]:
    text = (Path(__file__).resolve().parents[1] / "requirements-rules.txt").read_text(encoding="utf-8")
    return dict(re.findall(r"(?m)^([A-Za-z0-9_-]+)==([0-9.]+)", text))


def test_the_folder_holds_exactly_the_pinned_packages():
    found = dict(item.name[: -len(".dist-info")].split("-", 1) for item in Path(_FOLDER).glob("*.dist-info"))
    assert found == _pinned()


def test_no_package_or_file_is_under_a_copyleft_licence():
    folder = Path(_FOLDER)
    named = []
    for metadata in folder.glob("*.dist-info/METADATA"):
        head = metadata.read_text(encoding="utf-8").split("\n\n", 1)[0]
        licences = " ".join(line for line in head.splitlines() if line.startswith(("License", "Classifier: License")))
        if _COPYLEFT.search(licences.encode()):
            named.append(metadata.parent.name)
    for path in folder.rglob("*"):
        if path.is_file() and path.suffix.lower() in _TEXT and path.name != "METADATA":
            if _COPYLEFT.search(path.read_bytes()):
                named.append(str(path.relative_to(folder)))
    assert not named, named
    assert not list(folder.rglob("pcodedmp*")) and not (folder / "oletools" / "thirdparty" / "xxxswf").exists()


def test_the_reader_runs_from_this_folder():
    from oletools import olevba

    assert Path(olevba.__file__).resolve().is_relative_to(Path(_FOLDER).resolve())


@pytest.mark.skipif(not os.environ.get("RULES_EXPECT_STANDARD_USER"), reason="not asked for")
def test_runs_as_a_normal_user():
    import ctypes

    assert ctypes.windll.shell32.IsUserAnAdmin() == 0


@pytest.mark.skipif(not os.environ.get("RULES_EXPECT_OFFLINE"), reason="not asked for")
def test_runs_without_a_way_to_the_internet():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
