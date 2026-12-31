"""Proof of the statements made of several plain ones, against the database itself, on random data of an invented bakery
group: two periods, shares, one table kept in parts, a price times its pieces, and ids shown with their names. The app's own
Build and engine; no model. Every accepted statement gives the database's figures or nothing; broken statements give nothing."""
from __future__ import annotations

import random
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from autorag.engine import confirm_way

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "catalog"))

SHOPS = ("Amberly", "Birchgate", "Cotterill", "Dovecote", "Elmsworth")
KINDS = ("rye", "spelt", "oat", "plain")
YEARS = (2021, 2022)
ROUNDS = 60


def _make(path: Path, seed: int) -> None:
    rng = random.Random(seed)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE shops (shop_id INTEGER PRIMARY KEY, shop_name TEXT NOT NULL)")
        db.executemany("INSERT INTO shops VALUES (?,?)", [(i + 1, f"{name} Bakery") for i, name in enumerate(SHOPS)])
        for table, start in (("north_bakes", 1), ("south_bakes", 100001)):  # numbers apart: no link between the parts
            db.execute(f"CREATE TABLE {table} (bake_id INTEGER PRIMARY KEY, shop_id INTEGER NOT NULL REFERENCES shops, "
                       "kind TEXT NOT NULL, baked DATE NOT NULL, loaves INTEGER NOT NULL)")
            db.executemany(f"INSERT INTO {table} VALUES (?,?,?,?,?)", [
                (start + i, rng.randrange(len(SHOPS)) + 1, rng.choice(KINDS),
                 f"{rng.choice(YEARS)}-{rng.randrange(12) + 1:02d}-{rng.randrange(28) + 1:02d}", rng.randrange(1, 90))
                for i in range(rng.randrange(300, 700))])
        db.commit()


@pytest.fixture(scope="module", params=[3, 17])
def bakery(request, tmp_path_factory):
    import world as cat_world

    path = tmp_path_factory.mktemp("bakery") / f"bakery{request.param}.sqlite"
    _make(path, request.param)
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    yield path, world.engine(auth), cat_world.USER, random.Random(request.param * 7)
    world.close()


def _database(path: Path, query: str) -> list[tuple]:
    with closing(sqlite3.connect(path)) as db:
        return db.execute(query).fetchall()


def _ran(bakery, statement: str):
    """(rows the app gives for the statement, or None when it gives no figure; its message id)."""
    _path, engine, user, _rng = bakery
    way = engine._confirm_way  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    entries = way.way._listing(catalogue, user)  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, entries, "")
    made = way._read(layer, statement)  # noqa: SLF001
    if made[0] != "plan":
        return None, made[1]
    kind, statements = made[1], made[2]
    if kind == "calc":  # several figures put together
        formula = made[3]
        form, joins = confirm_way._pairs(made)[0]  # noqa: SLF001
        out, rows = way.figures(confirm_way.Reading(form, tuple(joins), "", (), kind, tuple(statements), formula.top,
                                                    formula.low, formula), user)
        return (None, out.message_id) if out.message_id else (rows, "")
    top, low = statements[0][0].get("top", 0), bool(statements[0][0].get("low"))
    forms = [{k: v for k, v in f.items() if k != "low"} for f, _ in statements]
    if kind in ("share", "parts"):
        forms = [{**f, "top": 0} for f in forms]
    reading = confirm_way.Reading(statements[0][0], tuple(statements[0][1]), "", (), kind,
                                  tuple((f, tuple(j)) for f, (_, j) in zip(forms, statements)), top, low)
    out, rows = way.figures(reading, user)
    if out.message_id:
        return None, out.message_id
    return rows, ""


def _condition(rng: random.Random) -> str:
    year = rng.choice(YEARS)
    return rng.choice((f"YEAR(b.baked) = {year}", f"YEAR(b.baked) = {year} AND MONTH(b.baked) = {rng.randrange(12) + 1}",
                       f"b.kind = '{rng.choice(KINDS)}'", f"b.loaves > {rng.randrange(1, 80)}"))


def _oracle(condition: str) -> str:
    """The same condition as the database of the test writes it."""
    return condition.replace("YEAR(b.baked) = ", "CAST(strftime('%Y', b.baked) AS INTEGER) = ") \
        .replace("MONTH(b.baked) = ", "CAST(strftime('%m', b.baked) AS INTEGER) = ")


def test_two_periods_give_both_figures_of_the_database(bakery):
    path, _engine, _user, rng = bakery
    for _ in range(ROUNDS):
        figure = rng.choice(("COUNT(*)", "SUM(b.loaves)"))
        month = rng.randrange(12) + 1
        parts = [f"SELECT {figure} FROM north_bakes b WHERE YEAR(b.baked) = {year} AND MONTH(b.baked) = {month}"
                 for year in rng.sample(YEARS, 2)]
        rows, why = _ran(bakery, " UNION ALL ".join(parts))
        assert rows is not None, (parts, why)
        expected = [_database(path, _oracle(f"SELECT {figure} FROM north_bakes b WHERE YEAR(b.baked) = {year} "
                                            f"AND MONTH(b.baked) = {month}"))[0][0] for year in YEARS]
        assert [float(v) for _l, v in rows] == [float(v) for v in expected], parts  # the earlier year first


def test_a_share_is_the_database_s_share(bakery):
    path, _engine, _user, rng = bakery
    for _ in range(ROUNDS):
        kind, year = rng.choice(KINDS), rng.choice(YEARS)
        grouped = rng.random() < 0.5
        base = f"YEAR(b.baked) = {year}"
        if grouped:
            statement = (f"SELECT b.shop_id, COUNT(CASE WHEN b.kind = '{kind}' THEN 1 END) * 100.0 / COUNT(*) "
                         f"FROM north_bakes b WHERE {base} GROUP BY b.shop_id")  # shown with the shop's name
            expected = _database(path, _oracle(
                f"SELECT s.shop_name, AVG(b.kind = '{kind}') FROM north_bakes b JOIN shops s ON s.shop_id = b.shop_id "
                f"WHERE {base} GROUP BY s.shop_name"))
        else:
            statement = f"SELECT COUNT(CASE WHEN b.kind = '{kind}' THEN 1 END) / COUNT(*) FROM north_bakes b WHERE {base}"
            expected = [_database(path, _oracle(f"SELECT AVG(b.kind = '{kind}') FROM north_bakes b WHERE {base}"))[0]]
        rows, why = _ran(bakery, statement)
        assert rows is not None, (statement, why)
        found = {tuple(labels): float(value) for labels, value in rows}
        assert found == pytest.approx({tuple(row[:-1]): float(row[-1]) for row in expected}), statement


def test_a_table_kept_in_parts_is_put_together_as_the_database_would(bakery):
    path, _engine, _user, rng = bakery
    both = "(SELECT * FROM north_bakes UNION ALL SELECT * FROM south_bakes)"
    for _ in range(ROUNDS):
        figure = rng.choice(("COUNT(*)", "SUM(b.loaves)", "MIN(b.loaves)", "MAX(b.loaves)", "AVG(b.loaves)",
                             "COUNT(DISTINCT b.kind)"))
        condition = _condition(rng)
        grouped = rng.random() < 0.4
        column = "b.kind, " if grouped else ""
        tail = " GROUP BY b.kind" if grouped else ""
        rows, why = _ran(bakery, f"SELECT {column}{figure} FROM bakes b WHERE {condition}{tail}")
        expected = _database(path, _oracle(f"SELECT {column}{figure} FROM {both} b WHERE {condition}{tail}"))
        if rows is None:  # nothing there: the app says so and gives no zero sum
            assert all(row[-1] in (None, 0) for row in expected), (condition, why)
            continue
        assert {tuple(l): float(v) for l, v in rows} == pytest.approx(
            {tuple(r[:-1]): float(r[-1]) for r in expected}), (figure, condition)


def test_an_id_is_shown_with_its_name(bakery):
    path, *_ = bakery
    rows, why = _ran(bakery, "SELECT b.shop_id, COUNT(*) FROM north_bakes b GROUP BY b.shop_id")
    assert rows is not None, why
    expected = dict(_database(path, "SELECT s.shop_name, COUNT(*) FROM north_bakes b JOIN shops s USING (shop_id) "
                                    "GROUP BY s.shop_name"))
    assert {labels[0]: int(value) for labels, value in rows} == expected


@pytest.mark.parametrize("statement, by_hand", [  # calculations of several figures, worked out again by the database
    ("SELECT COUNT(CASE WHEN b.kind = 'rye' OR b.kind = 'oat' THEN 1 END) / COUNT(*) FROM north_bakes b",
     "SELECT AVG(kind IN ('rye', 'oat')) FROM north_bakes"),
    ("SELECT SUM(CASE WHEN b.kind = 'rye' THEN 2 ELSE 0 END) / COUNT(*) FROM north_bakes b",
     "SELECT AVG(CASE WHEN kind = 'rye' THEN 2.0 ELSE 0 END) FROM north_bakes"),
    ("SELECT COUNT(CASE WHEN b.kind = 'rye' THEN 1 END) / COUNT(b.loaves) FROM north_bakes b",
     "SELECT AVG(kind = 'rye') FROM north_bakes"),
])
def test_a_calculation_of_several_figures_is_the_database_s(bakery, statement, by_hand):
    rows, why = _ran(bakery, statement)
    assert rows is not None, (statement, why)
    assert float(rows[0][1]) == pytest.approx(float(_database(bakery[0], by_hand)[0][0])), statement


@pytest.mark.parametrize("statement", [
    "SELECT COUNT(*) FROM north_bakes b UNION ALL SELECT SUM(b.loaves) FROM north_bakes b",
    "SELECT COUNT(*) FROM north_bakes b WHERE b.kind = 'rye' UNION ALL SELECT COUNT(*) FROM north_bakes b "
    "WHERE b.loaves > 3",
    "SELECT COUNT(*) FROM north_bakes b UNION ALL SELECT COUNT(*) FROM south_bakes b UNION ALL SELECT COUNT(*) FROM shops s",
])
def test_a_broken_statement_gives_no_figure(bakery, statement):
    rows, why = _ran(bakery, statement)
    assert rows is None and why, (statement, rows)
