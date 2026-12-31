"""A table holding several versions of the same figures (plan version, forecast run, draft / final, snapshot day) is never
added up over them; a second dimension (region, product) is not taken for a version. Invented databases; the figures are
checked with SQL written by hand. Real Build, no pack."""
from __future__ import annotations

import random

import pytest

from autorag.engine import confirm_way
from autorag.engine import generated_measures as gm
from autorag.tests.test_per_row_results import _message
from autorag.tests.test_shapes import _check, _database, _ran

MONTHS = [f"2024-{m:02d}-01" for m in range(1, 13)]
TEAMS = ("north", "south", "east")


def _planning(db) -> None:
    rng = random.Random(41)
    db.execute("CREATE TABLE call_forecast (line_id INTEGER PRIMARY KEY, month DATE NOT NULL, team TEXT NOT NULL, "
               "plan_version TEXT NOT NULL, calls INTEGER NOT NULL)")
    rows = [(month, team, version, rng.randrange(100, 900))
            for version in ("v1", "v2", "v10") for month in MONTHS for team in TEAMS]
    db.executemany("INSERT INTO call_forecast (month, team, plan_version, calls) VALUES (?,?,?,?)", rows)
    db.execute("CREATE TABLE budget (line_id INTEGER PRIMARY KEY, year INTEGER NOT NULL, department TEXT NOT NULL, "
               "status TEXT NOT NULL, amount REAL NOT NULL)")
    db.executemany("INSERT INTO budget (year, department, status, amount) VALUES (?,?,?,?)",
                   [(year, dep, status, rng.randrange(1000, 9000)) for year in (2023, 2024)
                    for dep in ("sales", "plant", "office", "stores") for status in ("draft", "final")])
    db.execute("CREATE TABLE sales (line_id INTEGER PRIMARY KEY, month DATE NOT NULL, region TEXT NOT NULL, "
               "product TEXT NOT NULL, amount REAL NOT NULL)")
    db.executemany("INSERT INTO sales (month, region, product, amount) VALUES (?,?,?,?)",
                   [(month, region, product, rng.randrange(10, 900)) for month in MONTHS
                    for region in ("coast", "hills") for product in ("tea", "coffee", "juice")])
    # the second round names only some of many items, told by a number no word explains
    db.execute("CREATE TABLE orders_plan (line_id INTEGER PRIMARY KEY, sku INTEGER NOT NULL, scenario TEXT NOT NULL, "
               "pieces INTEGER NOT NULL)")
    db.executemany("INSERT INTO orders_plan (sku, scenario, pieces) VALUES (?,?,?)",
                   [(sku, "base", rng.randrange(100, 90000)) for sku in range(1, 41)]
                   + [(sku, "high", rng.randrange(100, 90000)) for sku in range(1, 8)])
    db.execute("CREATE TABLE tickets (ticket_id INTEGER PRIMARY KEY, day DATE NOT NULL, status TEXT NOT NULL, "
               "minutes INTEGER NOT NULL)")
    db.executemany("INSERT INTO tickets (day, status, minutes) VALUES (?,?,?)",
                   [(MONTHS[i % 12], ("open", "closed")[i % 2], rng.randrange(1, 90)) for i in range(200)])


@pytest.fixture(scope="module")
def planning(tmp_path_factory):
    world, app = _database(tmp_path_factory, "planning", _planning)
    yield world, app
    world.close()


def _proposal(world, subject: str):
    return next((p for p in gm.list_proposals(world.model()) if p.subject == subject), None)


def _asked(world) -> set[str]:
    return {p.subject for p in gm.list_proposals(world.model()) if p.kind == gm.P_VERSION}


def _answer(app, statement: str):
    _path, engine, user = app
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, way.way._listing(catalogue, user), "")  # noqa: SLF001
    _plan, kind, statements, *_ = way._read(layer, statement)  # noqa: SLF001
    form, joins = statements[0]
    out, _rows = way.figures(confirm_way.Reading(form, tuple(joins), "", (), kind,
                                                 tuple((f, tuple(j)) for f, j in statements)), user)
    return out


def _choose(world, subject: str, choice: str) -> None:
    gm.confirm_one(world.store, world.model(), subject, choice, by="admin")


def test_versions_are_recognised_and_a_second_dimension_is_not(planning):
    world, _app = planning
    assert _asked(world) == {"call_forecast.plan_version", "budget.status", "orders_plan.scenario"}, _asked(world)


def test_before_the_choice_there_is_no_total_and_the_reason_is_said(planning):
    _world, app = planning
    for statement in ("SELECT SUM(calls) FROM call_forecast", "SELECT COUNT(*) FROM call_forecast",
                      "SELECT team, AVG(calls) FROM call_forecast GROUP BY team", "SELECT SUM(amount) FROM budget"):
        assert _ran(app, statement)[0] is None, statement
    said = _message(app, "SELECT SUM(calls) FROM call_forecast")
    assert "v1, v2, v10" in said and "admin" in said, said


def test_a_named_version_and_each_version_on_its_own_line_are_answered(planning):
    _world, app = planning
    _check(app, "SELECT SUM(calls) FROM call_forecast WHERE plan_version = 'v2'",
           "SELECT SUM(calls) FROM call_forecast WHERE plan_version = 'v2'")
    _check(app, "SELECT plan_version, SUM(calls) FROM call_forecast GROUP BY plan_version",
           "SELECT plan_version, SUM(calls) FROM call_forecast GROUP BY plan_version")
    assert _ran(app, "SELECT SUM(calls) FROM call_forecast WHERE plan_version <> 'v1'")[0] is None


def test_tables_without_versions_are_added_up_as_before(planning):
    _world, app = planning
    _check(app, "SELECT region, SUM(amount) FROM sales GROUP BY region",
           "SELECT region, SUM(amount) FROM sales GROUP BY region")
    _check(app, "SELECT SUM(amount) FROM sales", "SELECT SUM(amount) FROM sales")
    _check(app, "SELECT SUM(minutes) FROM tickets", "SELECT SUM(minutes) FROM tickets")


def test_the_version_that_counts(planning):
    world, app = planning
    _choose(world, "budget.status", "only:final")
    _check(app, "SELECT SUM(amount) FROM budget", "SELECT SUM(amount) FROM budget WHERE status = 'final'")
    _check(app, "SELECT department, SUM(amount) FROM budget GROUP BY department",
           "SELECT department, SUM(amount) FROM budget WHERE status = 'final' GROUP BY department")
    _check(app, "SELECT SUM(amount) FROM budget WHERE status = 'draft'",
           "SELECT SUM(amount) FROM budget WHERE status = 'draft'")
    said = _message(app, "SELECT SUM(amount) FROM budget")
    assert said == "", said


def test_the_newest_version_is_read_by_its_number(planning):
    world, app = planning
    _choose(world, "call_forecast.plan_version", gm.NEWEST)
    _check(app, "SELECT SUM(calls) FROM call_forecast", "SELECT SUM(calls) FROM call_forecast WHERE plan_version = 'v10'")
    _check(app, "SELECT team, SUM(calls) FROM call_forecast GROUP BY team",
           "SELECT team, SUM(calls) FROM call_forecast WHERE plan_version = 'v10' GROUP BY team")
    _check(app, "SELECT 100.0 * SUM(CASE WHEN team = 'north' THEN calls ELSE 0 END) / SUM(calls) FROM call_forecast",
           "SELECT 100.0 * SUM(CASE WHEN team = 'north' THEN calls ELSE 0 END) / SUM(calls) FROM call_forecast "
           "WHERE plan_version = 'v10'")


def test_ask_every_time_and_not_a_version(planning):
    world, app = planning
    _choose(world, "call_forecast.plan_version", gm.VERSION_ASK)
    assert _ran(app, "SELECT SUM(calls) FROM call_forecast")[0] is None
    assert "which one" in _message(app, "SELECT SUM(calls) FROM call_forecast")
    _choose(world, "call_forecast.plan_version", gm.VERSIONS_ALL)
    _check(app, "SELECT SUM(calls) FROM call_forecast", "SELECT SUM(calls) FROM call_forecast")
    with pytest.raises(ValueError):
        _choose(world, "call_forecast.plan_version", gm.HIDDEN)


def test_the_build_page_asks_one_question_and_the_answer_names_the_version(tmp_path_factory):
    world, app = _database(tmp_path_factory, "asked", _planning)
    try:
        from autorag import app_main
        from autorag.ui import understood_pages, understood_view
        from autorag.ui.server import _text

        admin = app_main.AdminKnowledge(world.store, app[1].catalogue_now().source_id, world.svc)
        data = understood_pages.collect(admin, "admin")
        asked = {d["subject"] for d in data["doubts"] if d["cause"] == "version"}
        assert asked == {"call_forecast.plan_version", "budget.status", "orders_plan.scenario"}, data["doubts"]
        page = understood_view.page(data, lambda key, **values: _text(world.svc, key, **values), "")
        assert "Which one counts?" in page and "Only final counts" in page and "Always the newest one counts" in page
        _choose(world, "budget.status", "only:final")
        out = _answer(app, "SELECT SUM(amount) FROM budget")
        assert any("status = final" in text for text in out.note_texts), (out.answer_notes, out.note_texts)
    finally:
        world.close()
