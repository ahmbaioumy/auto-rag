"""What the completeness check found missing in the knowledge layer stays repaired (order layerfull): the real Build and the
real Publish on invented data."""
from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "layer"))

import completeness as checker  # noqa: E402


def small_database(path: Path, statements: list[str]) -> Path:
    with closing(sqlite3.connect(path)) as db:
        for statement in statements:
            db.execute(statement)
        db.commit()
    return path


def built(work: Path, path: Path) -> checker.App:
    app = checker.App(work)
    app.build([checker.database_source(app, checker.sqlite_entry(path))])
    return app


PEOPLE = [
    "CREATE TABLE visit (visit_id INTEGER PRIMARY KEY, visit_date DATE NOT NULL, client_email TEXT NOT NULL, minutes INTEGER NOT NULL)",
    *(f"INSERT INTO visit VALUES ({n}, '2025-{n % 6 + 1:02d}-10', 'person{n}@example.org', {n % 50})" for n in range(1, 121)),
]


def test_the_report_rules_page_opens_when_a_column_is_closed(tmp_path):
    from autorag.engine import report_rules
    from autorag.ui.rule_pages_pages import Words

    app = built(tmp_path / "app", small_database(tmp_path / "visits.sqlite", PEOPLE))
    engine = app.chat_engine()
    rules = report_rules.ReportRules(app.svc, app.data, engine=lambda: engine, say=Words(app.svc), private=app.service)
    rules.store = app.store
    assert rules.add({"totals.sql": b"SELECT SUM(minutes) AS TotalMinutes FROM visit"}) == 1
    names = [item["name"] for report in rules.overview("ann")["reports"] for item in report["items"]]
    assert names
