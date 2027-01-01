"""What the completeness check found missing in the knowledge layer stays repaired (order layerfull): the real Build and the
real Publish on invented data."""
from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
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


# ---- 2: an amount of a column without declared decimal places keeps the stored value ------------------------------------

def published_folder(app: checker.App, work: Path) -> Path:
    return app.export(work / "layer")[0]


def column_values(folder: Path, column: str) -> list[Decimal]:
    """Every value of one column of the published topic file, as the exact decimal it stands for."""
    with closing(sqlite3.connect(folder / "topic.sqlite")) as db:
        for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for _at, held, declared, *_rest in db.execute(f'PRAGMA table_info("{name}")').fetchall():
                if held != column:
                    continue
                scale = int(declared.split(",")[1].rstrip(")")) if declared.startswith("DECIMAL_SCALED") else None
                found = [v for v, in db.execute(f'SELECT "{held}" FROM "{name}"')]
                return [Decimal(v).scaleb(-scale) if scale is not None else Decimal(repr(v) if isinstance(v, float) else v)
                        for v in found if v is not None]
    raise AssertionError(f"{column} is not in the layer")


def amounts(count: int) -> list[Decimal]:
    return [Decimal(n % 37) / 4 + Decimal("0.5") for n in range(1, count + 1)]


def test_amounts_without_declared_places_keep_every_value(tmp_path):
    path = small_database(tmp_path / "sales.sqlite", [
        "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, sale_date DATE NOT NULL, amount DECIMAL NOT NULL, ratio NUMERIC)",
        "CREATE TABLE price (price_id INTEGER PRIMARY KEY, list_price DECIMAL NOT NULL)",
        *(f"INSERT INTO sale VALUES ({n}, '2025-{n % 6 + 1:02d}-10', {value}, {n} * 0.1 + 0.2)"
          for n, value in enumerate(amounts(600), 1)),
        *(f"INSERT INTO price VALUES ({n}, {n}.125)" for n in range(1, 41)),
    ])
    folder = published_folder(built(tmp_path / "app", path), tmp_path)
    assert len(column_values(folder, "amount")) == 600
    assert sum(column_values(folder, "amount")) == sum(amounts(600))
    assert sum(column_values(folder, "list_price")) == sum(Decimal(n) + Decimal("0.125") for n in range(1, 41))
    with closing(sqlite3.connect(path)) as db:
        stored = sorted(v for v, in db.execute("SELECT ratio FROM sale"))
    assert sorted(float(v) for v in column_values(folder, "ratio")) == stored  # to the last stored digit
