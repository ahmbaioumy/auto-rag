"""PROOF of the further calculation shapes on invented databases: every figure the app gives is worked out a second time
with plain SQL written by hand on the same rows; what can not be shown to be right is refused with the true reason."""
from __future__ import annotations

import datetime as _dt
import random
import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from autorag.engine import confirm_way

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "catalog"))


def _database(tmp_path_factory, name: str, make):
    import world as cat_world

    path = tmp_path_factory.mktemp(name) / f"{name}.sqlite"
    with closing(sqlite3.connect(path)) as db:
        make(db)
        db.commit()
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    return world, (path, world.engine(auth), cat_world.USER)


def _ran(app, statement: str):
    """([(labels, figure)], "", form) of the statement, or (None, why not, form)."""
    _path, engine, user = app
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, way.way._listing(catalogue, user), "")  # noqa: SLF001
    made = way._read(layer, statement)  # noqa: SLF001
    if made[0] != "plan":
        return None, made[1], None
    kind, statements = made[1], made[2]
    form, joins = statements[0]
    reading = confirm_way.Reading(form, tuple(joins), "", (), kind, tuple((f, tuple(j)) for f, j in statements))
    out, rows = way.figures(reading, user)
    if out.message_id:
        return None, out.message_id, form
    return [(tuple(labels), Decimal(str(value))) for labels, value in rows], "", form


def _hand(app, sql: str) -> list[tuple[tuple[str, ...], Decimal]]:
    with closing(sqlite3.connect(app[0])) as db:
        return [(tuple(str(x) for x in row[:-1]), Decimal(str(row[-1]))) for row in db.execute(sql)]


def _check(app, statement: str, sql: str) -> dict:
    got, why, form = _ran(app, statement)
    want = _hand(app, sql)
    assert got is not None, f"{statement}: refused {why} ({form})"

    def plain(rows):
        return sorted((tuple(x.casefold() for x in labels), round(value, 6)) for labels, value in rows)

    assert plain(got) == plain(want), f"{statement}: app {plain(got)[:8]}, by hand {plain(want)[:8]}"
    return form


def _refused(app, statement: str, reason: str) -> None:
    got, why, _form = _ran(app, statement)
    assert got is None and why == reason, f"{statement}: {got} {why}"


# ---- shape 1: one table kept in parts ----------------------------------------------------------------------------------------

MONTHS = [(year, month) for year in (2023, 2024) for month in range(1, 13)]
TOWNS = ("Alderby", "Brackwell", "Corvale")


def _shop(db) -> None:
    rng = random.Random(11)
    db.execute("CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL, town TEXT NOT NULL)")
    db.executemany("INSERT INTO customers VALUES (?,?,?)",
                   [(i, f"Person {i % 40}", TOWNS[i % 3]) for i in range(1, 121)])  # equal names, different numbers
    line = 0
    for place, (year, month) in enumerate(MONTHS):
        table = f"orders_{year}_{month:02d}"
        db.execute(f"CREATE TABLE {table} (line_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, "
                   "customer_id INTEGER NOT NULL REFERENCES customers, order_date DATE NOT NULL, amount INTEGER NOT NULL)")
        rows = []
        for number in range(12):
            order = place * 100 + number + 1
            customer = rng.randrange(1, 90)  # the same people come back in other months
            day = 29 if (year, month, number) == (2024, 2, 0) else rng.randrange(1, 28)
            for _ in range(rng.randrange(1, 4)):  # several lines of one order
                line += 1
                rows.append((line, order, customer, f"{year}-{month:02d}-{day:02d}", rng.randrange(1, 200)))
        db.executemany(f"INSERT INTO {table} VALUES (?,?,?,?,?)", rows)
    db.execute("CREATE VIEW every_order AS " + " UNION ALL ".join(
        f"SELECT * FROM orders_{year}_{month:02d}" for year, month in MONTHS))


def _workshop(db) -> None:
    """Two branches that number their tickets on their own, without any list the numbers point at."""
    for place, branch in enumerate(("north", "south")):
        db.execute(f"CREATE TABLE repairs_{branch} (entry_id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL, "
                   "card_id INTEGER NOT NULL, fault TEXT NOT NULL, minutes INTEGER NOT NULL)")
        db.executemany(f"INSERT INTO repairs_{branch} VALUES (?,?,?,?,?)", [
            (i + 1, i // 2 + 1, place * 1000 + i // 3 + 1, ("glass", "hinge", "lock", "seal")[(i + place) % 4], i % 9 + 1)
            for i in range(60)])
    db.execute("CREATE VIEW every_repair AS SELECT * FROM repairs_north UNION ALL SELECT * FROM repairs_south")


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    world, app = _database(tmp_path_factory, "monthshop", _shop)
    yield app
    world.close()


@pytest.fixture(scope="module")
def workshop(tmp_path_factory):
    world, app = _database(tmp_path_factory, "branches", _workshop)
    yield app
    world.close()


def test_a_customer_in_many_month_tables_is_one_customer(shop):
    form = _check(shop, "SELECT COUNT(DISTINCT customer_id) FROM orders",
                  "SELECT COUNT(DISTINCT customer_id) FROM every_order")
    assert len(form["parts"]) == 23, form
    added = _hand(shop, "SELECT SUM(n) FROM (" + " UNION ALL ".join(
        f"SELECT COUNT(DISTINCT customer_id) AS n FROM orders_{y}_{m:02d}" for y, m in MONTHS) + ")")[0][1]
    assert added > _hand(shop, "SELECT COUNT(DISTINCT customer_id) FROM every_order")[0][1]  # adding would be wrong
    _check(shop, "SELECT COUNT(DISTINCT customer_id) FROM orders WHERE YEAR(order_date) = 2024",
           "SELECT COUNT(DISTINCT customer_id) FROM every_order WHERE order_date >= '2024-01-01'")
    _check(shop, "SELECT COUNT(DISTINCT o.customer_id) FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
                 "WHERE c.town = 'Corvale'",
           "SELECT COUNT(DISTINCT o.customer_id) FROM every_order o JOIN customers c ON o.customer_id = c.customer_id "
           "WHERE c.town = 'Corvale'")
    _check(shop, "SELECT c.town, COUNT(DISTINCT o.customer_id) FROM orders o JOIN customers c "
                 "ON o.customer_id = c.customer_id GROUP BY c.town",
           "SELECT c.town, COUNT(DISTINCT o.customer_id) FROM every_order o JOIN customers c "
           "ON o.customer_id = c.customer_id GROUP BY c.town")
    _check(shop, "SELECT COUNT(DISTINCT order_id) FROM orders", "SELECT COUNT(DISTINCT order_id) FROM every_order")


def test_a_figure_per_thing_is_made_over_all_parts(shop):
    for key in ("order_id", "customer_id"):
        inner = f"(SELECT {key}, SUM(amount) AS t FROM {{table}} GROUP BY {key}) q"
        _check(shop, "SELECT AVG(t) FROM " + inner.format(table="orders"),
               "SELECT AVG(t) FROM " + inner.format(table="every_order"))
    inner = "(SELECT customer_id FROM {table} GROUP BY customer_id HAVING COUNT(*) > 4) q"
    _check(shop, "SELECT COUNT(*) FROM " + inner.format(table="orders"),
           "SELECT COUNT(*) FROM " + inner.format(table="every_order"))


def test_the_same_number_is_the_same_thing_only_if_it_is_known(workshop):
    for statement in ("SELECT COUNT(DISTINCT ticket_id) FROM repairs",
                      "SELECT AVG(t) FROM (SELECT ticket_id, SUM(minutes) AS t FROM repairs GROUP BY ticket_id) q"):
        _refused(workshop, statement, "CAT-REFUSE-SAME-NUMBER")
    _check(workshop, "SELECT COUNT(DISTINCT card_id) FROM repairs", "SELECT COUNT(DISTINCT card_id) FROM every_repair")
    _check(workshop, "SELECT COUNT(DISTINCT fault) FROM repairs", "SELECT COUNT(DISTINCT fault) FROM every_repair")
    inner = "(SELECT card_id, SUM(minutes) AS t FROM {table} GROUP BY card_id) q"
    _check(workshop, "SELECT MAX(t) FROM " + inner.format(table="repairs"),
           "SELECT MAX(t) FROM " + inner.format(table="every_repair"))


def test_rights_of_every_part_are_needed(shop):
    """A closed column of one part closes the whole figure."""
    _path, engine, user = shop
    _got, _why, form = _ran(shop, "SELECT COUNT(DISTINCT customer_id) FROM orders")
    check = engine._gate.check  # noqa: SLF001
    closed = form["parts"][5].replace(".", "/")

    class _No:
        allowed = False

    engine._gate.check = lambda who, paths: _No() if any(closed in p for p in paths) else check(who, paths)  # noqa: SLF001
    try:
        engine._tls.catalogue = None  # noqa: SLF001
        assert engine.calculate(form, user).answer.message_id == "CAT-REFUSE-UNKNOWN"
    finally:
        engine._gate.check = check  # noqa: SLF001


class _Says:
    def __init__(self, statement: str) -> None:
        self.statement = statement

    def count_tokens(self, text: str) -> int:
        return len(text) // 4

    def plan_form(self, _question, _principal, **_more):
        return {"reply": self.statement}


def test_the_whole_turn_says_the_parts_are_read_together(shop):
    _path, engine, user = shop
    engine._tls.catalogue = None  # noqa: SLF001
    out = engine._confirm_way.answer("How many different customers placed orders?", user, "shape-1",  # noqa: SLF001
                                     _Says("SELECT COUNT(DISTINCT customer_id) FROM orders"))
    said = f"{out.read_note} {out.message} {' '.join(c.label for c in out.choices or ())}"
    assert "24 tables are read together" in said, said
