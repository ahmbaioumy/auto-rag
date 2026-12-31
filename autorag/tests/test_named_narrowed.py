"""PROOF (core-shapes3 5): an approved calculation of a report asked with a period, a group and a value of the person's own is
worked out again, and checked against plain SQL; any other word means: no rule. No workbook is read here (test_report_rules)."""
from __future__ import annotations

import contextlib
import json
import random
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from autorag.engine import report_rules
from autorag.tests.test_shapes import _database

FILLER = "what is was the a an of me show our for all by each"


def _phones(db) -> None:
    rng = random.Random(5)
    db.execute("CREATE TABLE Calls (CallId INTEGER PRIMARY KEY, QueueName TEXT NOT NULL, WaitSeconds INTEGER NOT NULL, "
               "CallDate DATE NOT NULL)")
    db.executemany("INSERT INTO Calls VALUES (?,?,?,?)", [
        (i, ("Billing", "Delivery", "Returns")[i % 3], rng.randrange(0, 61),
         f"{2024 + i % 2}-{rng.randrange(1, 13):02d}-{rng.randrange(1, 28):02d}") for i in range(1, 601)])


def _part(text: str, operation: str) -> dict:
    return {"text": text, "operation": operation, "when_none": "zero", "null_to_zero": False, "whole": False, "times": ""}


RULE = {"name": "AnsweredFast", "report": "service report.xlsm", "percent": True, "period": "all", "form": {
    "groups": [], "combine": {"divide": "part", "before": "", "after": "", "whole": False, "when_null": False, "round": None},
    "parts": [_part("SELECT COUNT(*) FROM [dbo].[Calls] WHERE [WaitSeconds] <= 20", "rows"),
              _part("SELECT COUNT(*) FROM [dbo].[Calls]", "rows")]}}


class _Store:
    def __init__(self, folder):
        self.folder = folder
        (folder / report_rules.FILE).write_text(json.dumps([RULE]), encoding="utf-8")

    def active_generation(self):
        return 1

    def gen_dir(self, _generation):
        return self.folder

    @contextlib.contextmanager
    def reader_for(self, _generation):
        yield SimpleNamespace(read_file=lambda name: (self.folder / name).read_bytes())


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    world, made = _database(tmp_path_factory, "named", _phones)
    yield made, _Store(tmp_path_factory.mktemp("rules"))
    world.close()


def _ask(app, question: str):
    (_path, engine, user), store = app

    def say(key, **values):
        return FILLER if key == "filler" else f"{key} " + " ".join(str(v) for v in values.values())

    return report_rules.answer(question, user, engine, store, say)


def _share(app, where: str) -> str:
    with closing(sqlite3.connect(app[0][0])) as db:
        found = db.execute(f"SELECT SUM(WaitSeconds <= 20) * 100.0 / COUNT(*) FROM Calls WHERE {where}").fetchone()[0]
    return f"{found:.2f}"


@pytest.mark.parametrize("question, where, said", [
    ("answered fast for Billing", "QueueName = 'Billing'", "Billing"),
    ("answered fast in 2024", "CallDate LIKE '2024-%'", "2024"),
    ("show answered fast in March 2025", "CallDate LIKE '2025-03-%'", "2025-03"),
    ("answered fast for Returns in 2025", "QueueName = 'Returns' AND CallDate LIKE '2025-%'", "Returns"),
])
def test_a_named_calculation_with_a_period_and_a_value(app, question, where, said):
    out = _ask(app, question)
    assert out is not None and out.message_id is None, out and out.message
    assert _share(app, where) in out.text and said in out.read_note, (out.text, out.read_note)


def test_a_named_calculation_for_each_group(app):
    out = _ask(app, "answered fast by queue in 2024")
    assert out is not None and out.message_id is None, out and out.message
    for queue in ("Billing", "Delivery", "Returns"):
        assert queue.casefold() in out.text and _share(app, f"QueueName = '{queue}' AND CallDate LIKE '2024-%'") in out.text, out.text


@pytest.mark.parametrize("question", [
    "answered fast for Billing last week", "answered fast for long calls", "answered fast in March",
    "answered fast for Billing and Delivery", "answered fast by colour", "answered fast over 30 seconds in 2024"])
def test_a_word_that_is_not_read_means_no_rule(app, question):
    assert _ask(app, question) is None, question
