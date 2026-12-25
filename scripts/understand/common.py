"""Shared parts of the measurement program: settings, the public practice databases and their questions."""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TUNING = ROOT / "scripts" / "result" / "tuning"  # the practice questions of the result test, unchanged
DATABASES = ("chinook", "northwind", "sakila")
NONE = "none"


def read(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


CFG = read(HERE / "settings.yaml")


def setting(name: str):
    return CFG["settings"][name]["default"]


def folder(name: str) -> Path:
    path = Path(setting(name))
    path = path if path.is_absolute() else ROOT / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def fetch(url: str, target: Path, sha256: str) -> Path:
    """Download once; the file is used only when its SHA-256 is the pinned one."""
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "measurement-program"})
        with urllib.request.urlopen(request, timeout=setting("call_timeout_seconds")) as source, target.open("wb") as out:
            while block := source.read(1 << 20):
                out.write(block)
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    if digest.hexdigest() != sha256.lower():
        raise SystemExit(f"SHA-256 mismatch: {target.name}")
    return target


def database(name: str) -> Path:
    source = read(TUNING / name / "source.yaml")
    return fetch(source["download_address"], folder("data_folder") / f"{name}.sqlite", source["sha256"])


def questions(name: str, path: str | None = None) -> list[dict]:
    """The practice questions of one database; `path` = another question file (second set)."""
    if path is None:
        return read(TUNING / name / "questions.yaml")["questions"]
    data = read(Path(path))
    data = data.get(name, data)
    return data["questions"] if isinstance(data, dict) else data


def utf8() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
