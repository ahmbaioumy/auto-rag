"""The completeness checker turns red when one column, one row, one code value or one page is removed from a layer copy."""
from __future__ import annotations

import re
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "layer"))

import completeness as checker  # noqa: E402


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    return checker.measure("database", tmp_path_factory.mktemp("database"))


@pytest.fixture(scope="module")
def pdf(tmp_path_factory):
    return checker.measure("pdf", tmp_path_factory.mktemp("pdf"))


def damaged(result, tmp_path, change) -> dict:
    """(the things that are red now and were not before) after `change` on a copy of the saved layer."""
    copy = Path(shutil.copytree(result["folder"], tmp_path / "copy"))
    change(copy)
    after = checker.compare(result["inventory"], checker.read_saved(copy), result["visible"])
    before = {(r["kind"], r["name"]): (r["status"], r["missing"]) for r in result["results"]}
    return {(r["kind"], r["name"]): r for r in after if (r["status"], r["missing"]) != before[r["kind"], r["name"]]}


def sql(copy: Path, statement: str) -> None:
    with closing(sqlite3.connect(copy / "topic.sqlite")) as db:
        db.execute(statement)
        db.commit()


def published(copy: Path, column: str) -> str:
    return next(name for name, held in checker.read_saved(copy)["tables"].items() if column in held["columns"])


def test_the_untouched_copy_says_the_same(database, tmp_path):
    assert not damaged(database, tmp_path, lambda copy: None)
    found = {(r["kind"], r["name"]): r["status"] for r in database["results"]}
    assert found["column", "call.wait_seconds"] == "in"
    assert found["code_value", "call.channel=chat"] == "in"
    assert found["row", "call"] == "in"


def test_a_removed_column_is_red(database, tmp_path):
    def change(copy):
        sql(copy, f'ALTER TABLE "{published(copy, "talk_seconds")}" DROP COLUMN talk_seconds')

    assert ("column", "call.talk_seconds") in damaged(database, tmp_path, change)


def test_a_removed_row_is_red(database, tmp_path):
    def change(copy):
        table = published(copy, "wait_seconds")
        sql(copy, f'DELETE FROM "{table}" WHERE rowid = (SELECT MIN(rowid) FROM "{table}")')

    found = damaged(database, tmp_path, change)
    assert found["row", "call"]["missing"] == 1


def test_a_removed_code_value_is_red(database, tmp_path):
    def change(copy):
        sql(copy, f'UPDATE "{published(copy, "channel")}" SET channel = \'voice\' WHERE channel = \'chat\'')

    assert ("code_value", "call.channel=chat") in damaged(database, tmp_path, change)


def test_a_removed_page_is_red(pdf, tmp_path):
    page = next(t for t in pdf["inventory"] if t["kind"] == "page" and t["name"].endswith("page 2"))
    assert next(r for r in pdf["results"] if r["name"] == page["name"])["status"] == "in"

    def change(copy):
        gone = [re.compile(re.escape(line), re.IGNORECASE) for line in page["lines"]]
        for path in copy.iterdir():
            if path.read_bytes().startswith(b"SQLite format 3"):
                with closing(sqlite3.connect(path)) as db:
                    names = [n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                             if not re.search(r"_(data|idx|content|docsize|config)$", n)]
                    for name in names:
                        for row in db.execute(f'SELECT rowid, * FROM "{name}"').fetchall():
                            columns = [d[0] for d in db.execute(f'SELECT * FROM "{name}" LIMIT 0').description]
                            for column, held in zip(columns, row[1:]):
                                if isinstance(held, str):
                                    new = held
                                    for pattern in gone:
                                        new = pattern.sub("", new)
                                    if new != held:
                                        db.execute(f'UPDATE "{name}" SET "{column}"=? WHERE rowid=?', (new, row[0]))
                    db.commit()
            else:
                text = path.read_text(encoding="utf-8", errors="replace")
                for pattern in gone:
                    text = pattern.sub("", text)
                path.write_text(text, encoding="utf-8")

    assert (page["kind"], page["name"]) in damaged(pdf, tmp_path, change)
