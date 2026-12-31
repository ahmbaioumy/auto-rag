"""PROOF of the mean absolute percentage error (core-shapes3 5): only for a pair the admin has named, computed from the rows,
the rows with an actual of 0 left out and counted; every figure is worked out again by plain SQL."""
from __future__ import annotations

import random

import pytest

from autorag.engine import calc
from autorag.tests.test_confirm_way import _ask
from autorag.tests.test_shapes import _check, _database, _hand, _ran


def _orders(db) -> None:
    rng = random.Random(13)
    db.execute("CREATE TABLE demand (line_id INTEGER PRIMARY KEY, site TEXT NOT NULL, planned_units INTEGER NOT NULL, "
               "sold_units INTEGER)")
    db.executemany("INSERT INTO demand VALUES (?,?,?,?)", [
        (i, ("east", "west")[i % 2], rng.randrange(1, 90), 0 if i % 17 == 0 else None if i % 23 == 0
         else rng.randrange(1, 90)) for i in range(1, 241)])


ERROR = ("SELECT {0}AVG(ABS(sold_units - planned_units) * 100.0 / ABS(sold_units)) FROM demand WHERE sold_units <> 0 "
         "AND sold_units IS NOT NULL{1}")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    world, made = _database(tmp_path_factory, "demand", _orders)
    yield made
    world.close()


@pytest.fixture
def named(monkeypatch):
    real = calc.get_engine_setting
    monkeypatch.setattr(calc, "get_engine_setting", lambda section, key, *a, **k: ["demand: sold_units / planned_units"]
                        if key == "mape_figures" else real(section, key, *a, **k))


def test_a_pair_nobody_has_named_has_no_figure(app):
    got, why, _form = _ran(app, "SELECT MAPE(sold_units, planned_units) FROM demand")
    assert got is None and "administrator" in why, (got, why)


def test_the_error_is_computed_row_by_row(app, named):
    _check(app, "SELECT MAPE(sold_units, planned_units) FROM demand", ERROR.format("", ""))
    _check(app, "SELECT site, MAPE(sold_units, planned_units) FROM demand GROUP BY site",
           ERROR.format("site, ", " GROUP BY site"))
    _check(app, "SELECT MAPE(sold_units, planned_units) FROM demand WHERE site = 'west'",
           ERROR.format("", " AND site = 'west'"))
    got, why, _form = _ran(app, "SELECT MAPE(planned_units, sold_units) FROM demand")  # the other way round is not named
    assert got is None and "administrator" in why, (got, why)


def test_the_answer_says_what_it_is_and_how_many_rows_were_left_out(app, named):
    out, last, _model = _ask(app, "What is the MAPE of sold units against planned units?",
                             "SELECT MAPE(sold_units, planned_units) FROM demand", "mape")
    said = out.message or ""
    if out.choices:
        said = out.choices[0].value
        out = app[1]._confirm_way.clicked(out.choices[0].value, app[2], "mape")  # noqa: SLF001
    print(said, out.text, out.note_texts)
    assert "MAPE" in said and "row by row" in said
    zeros = _hand(app, "SELECT COUNT(*) FROM demand WHERE sold_units = 0")[0][1]
    assert any(f"is 0: {zeros}." in note for note in out.note_texts), out.note_texts
    assert "mention" not in said, said
    assert not any(w in note for note in out.note_texts for w in ("has no date", "were not counted", "rows where")), out.note_texts
    want = float(_hand(app, ERROR.format("", ""))[0][1])
    assert f"{want:.2f}%" in out.text.replace(",", ""), (out.text, want)
