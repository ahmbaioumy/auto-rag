"""One code written as a number in one source and as text with zeros in another (invented data)."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing

import pytest

from autorag.tests import test_build_periods as tp

SITES = {1: "harbour hall", 2: "station hall", 3: "park hall"}


def build(tmp_path, with_list: bool):
    class World(tp.scripted.truth.World):
        def __init__(self, folder, *_):
            self.folder, path = folder, folder / "data.sqlite"
            tables, self.data = [], []
            with closing(sqlite3.connect(path)) as db:
                for month, kind in ((1, "INTEGER"), (2, "TEXT"), (3, "TEXT")):
                    name = f"gym_2025_{month:02d}"
                    db.execute(f'CREATE TABLE "{name}" ("call_id" INTEGER, "visit_day" DATE, "site" {kind}, "fee" INTEGER)')
                    rows = [(month * 100 + i, dt.date(2025, month, 1 + 5 * (i // 3)).isoformat(),
                             1 + i % 3 if kind == "INTEGER" else f"{1 + i % 3:02d}", 3 + i % 4) for i in range(18)]
                    db.executemany(f'INSERT INTO "{name}" VALUES (?,?,?,?)', rows)
                    self.data += [(name, *row) for row in rows]
                    tables.append({"name": name, "columns": [("call_id", "INTEGER"), ("visit_day", "DATE"),
                                                             ("site", kind), ("fee", "INTEGER")],
                                   "rows": len(rows), "primary_key": [], "foreign_keys": []})
                if with_list:
                    db.execute('CREATE TABLE "sites" ("site" TEXT, "description" TEXT)')
                    db.executemany('INSERT INTO "sites" VALUES (?,?)', [(f"{k:02d}", v) for k, v in SITES.items()])
                    tables.append({"name": "sites", "columns": [("site", "TEXT"), ("description", "TEXT")],
                                   "rows": 3, "primary_key": [], "foreign_keys": []})
                db.commit()
            self._load({"outputs": [{"database": "shop", "sqlite": str(path), "tables": tables}]}, None, "main", "role")

    folder = tmp_path / "gym"
    folder.mkdir()
    world = World(folder)
    outcome = tp.build_chain(tp.scripted.work_for(folder, tp.scripted.GoodModel()), world.packages, world)
    return world, outcome


def codes_of(outcome) -> dict:
    page = next(iter(p for p in outcome.findings.code_pages.values()
                     if any("01" in codes for codes in p.meanings.values())))
    return {code: meaning for codes in page.meanings.values() for code, meaning in codes.items()}


def test_a_list_proves_that_both_forms_are_one_code(tmp_path):
    _world, outcome = build(tmp_path, True)
    assert codes_of(outcome) == {"1": SITES[1], "2": SITES[2], "3": SITES[3],
                                 "01": SITES[1], "02": SITES[2], "03": SITES[3]}


def test_without_a_list_it_is_asked_as_codes_and_no_zero_is_lost(tmp_path):
    _world, outcome = build(tmp_path, False)
    assert set(codes_of(outcome)) == {"1", "2", "3", "01", "02", "03"}
    assert not any(codes_of(outcome).values())
    question = next(q for q in outcome.questions if q.kind == "codes")
    shown = " ".join(e.quote or "" for e in question.evidence)
    assert "site: 1" in shown and "site: 01" in shown, shown
