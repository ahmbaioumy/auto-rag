"""Shared parts of the measurement program: settings, the public practice databases and their questions."""
from __future__ import annotations

import contextlib
import hashlib
import shutil
import sqlite3
import sys
import urllib.request
import zipfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TUNING = ROOT / "scripts" / "result" / "tuning"  # the practice questions of the result test, unchanged
DATABASES = ("chinook", "northwind", "sakila")
NONE = "none"
SECOND = ("california_schools", "debit_card_specializing", "european_football_2")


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


def _bird(name: str) -> Path:
    bird, data = CFG["bird"], folder("data_folder")
    target = data / f"{name}.sqlite"
    if not target.is_file():
        inner = data / "dev_databases.zip"
        if not inner.is_file():
            with zipfile.ZipFile(fetch(bird["url"], data / "dev.zip", bird["zip_sha256"])) as outer:
                with outer.open(bird["inner"]) as source, inner.open("wb") as out:
                    shutil.copyfileobj(source, out, 1 << 20)
        with zipfile.ZipFile(inner) as archive:
            member = next(i for i in archive.namelist() if i.endswith(f"{name}/{name}.sqlite") and "__MACOSX" not in i)
            with archive.open(member) as source, target.open("wb") as out:
                shutil.copyfileobj(source, out, 1 << 20)
    return fetch("", target, bird["databases"][name])  # already there: only the SHA-256 is checked


def database(name: str) -> Path:
    if name in SECOND:
        return _bird(name)
    source = read(TUNING / name / "source.yaml")
    return fetch(source["download_address"], folder("data_folder") / f"{name}.sqlite", source["sha256"])


def questions(name: str) -> list[dict]:
    """The practice questions of one database: first set from the result test, second set from questions2.yaml."""
    if name not in SECOND:
        return read(TUNING / name / "questions.yaml")["questions"]
    out = []
    for item in read(HERE / "questions2.yaml"):
        if item["database"] != name:
            continue
        sql = item.get("sql")
        kind = "must refuse" if not sql else "number"
        if sql:
            with contextlib.closing(sqlite3.connect(database(name))) as db:
                rows = db.execute(sql).fetchmany(2)
            kind = "number" if len(rows) == 1 and len(rows[0]) == 1 else "list"
        out.append({"question": item["question"], "sql": sql or "SELECT 1", "kind": kind,
                    "answerable": "yes" if sql else "no", "allowed_period_wording": [], "required_terms": []})
    return out


def utf8() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
