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
    form, joins = confirm_way._pairs(made)[0]  # noqa: SLF001
    if kind == "calc":  # several figures put together: the parts are lists, the formula comes with them
        formula = made[3]
        reading = confirm_way.Reading(form, tuple(joins), "", (), kind, tuple(statements), formula.top, formula.low, formula)
    else:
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
            customer = rng.randrange(1, 9) + place % 6 * 5  # the same people come back in other months
            day = 29 if (year, month, number) == (2024, 2, 0) else rng.randrange(1, 28)
            for _ in range(rng.randrange(1, 4)):  # several lines of one order
                line += 1
                rows.append((line, order, customer, f"{year}-{month:02d}-{day:02d}", rng.randrange(10, 900)))
        db.executemany(f"INSERT INTO {table} VALUES (?,?,?,?,?)", rows)
    db.execute("CREATE VIEW every_order AS " + " UNION ALL ".join(
        f"SELECT * FROM orders_{year}_{month:02d}" for year, month in MONTHS))


def _workshop(db) -> None:
    """Two branches that number their tickets on their own, without any list the numbers point at."""
    for place, branch in enumerate(("north", "south")):
        db.execute(f"CREATE TABLE repairs_{branch} (entry_id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL, "
                   "device_id INTEGER NOT NULL, fault TEXT NOT NULL, amount INTEGER NOT NULL)")
        db.executemany(f"INSERT INTO repairs_{branch} VALUES (?,?,?,?,?)", [
            (i + 1, i // 2 + 1, place * 1000 + i // 3 + 1, ("glass", "hinge", "lock", "seal")[(i + place) % 4], random.Random(i * 7 + place).randrange(10, 900))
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
                      "SELECT AVG(t) FROM (SELECT ticket_id, SUM(amount) AS t FROM repairs GROUP BY ticket_id) q"):
        _refused(workshop, statement, "CAT-REFUSE-SAME-NUMBER")
    _check(workshop, "SELECT COUNT(DISTINCT device_id) FROM repairs", "SELECT COUNT(DISTINCT device_id) FROM every_repair")
    _check(workshop, "SELECT COUNT(DISTINCT fault) FROM repairs", "SELECT COUNT(DISTINCT fault) FROM every_repair")
    inner = "(SELECT device_id, SUM(amount) AS t FROM {table} GROUP BY device_id) q"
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


# ---- shape 2: different things two or more links away -----------------------------------------------------------------------

def _traders(db) -> None:
    rng = random.Random(21)
    db.execute("CREATE TABLE makers (maker_id INTEGER PRIMARY KEY, maker_name TEXT NOT NULL, town TEXT NOT NULL)")
    db.execute("CREATE TABLE goods (good_id INTEGER PRIMARY KEY, good_name TEXT NOT NULL, kind TEXT NOT NULL, "
               "maker_id INTEGER NOT NULL REFERENCES makers)")
    db.execute("CREATE TABLE buyers (buyer_id INTEGER PRIMARY KEY, buyer_name TEXT NOT NULL, region TEXT NOT NULL)")
    db.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, buyer_id INTEGER NOT NULL REFERENCES buyers, "
               "order_date DATE NOT NULL)")
    db.execute("CREATE TABLE order_lines (line_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders, "
               "good_id INTEGER NOT NULL REFERENCES goods, pieces INTEGER NOT NULL)")
    db.executemany("INSERT INTO makers VALUES (?,?,?)", [(i, f"Maker {i % 7}", TOWNS[i % 3]) for i in range(1, 16)])
    db.executemany("INSERT INTO goods VALUES (?,?,?,?)",
                   [(i, f"Good {i}", ("tool", "food", "toy")[i % 3], rng.randrange(1, 13)) for i in range(1, 41)])
    db.executemany("INSERT INTO buyers VALUES (?,?,?)", [(i, f"Buyer {i % 20}", TOWNS[i % 3]) for i in range(1, 51)])
    db.executemany("INSERT INTO orders VALUES (?,?,?)",
                   [(i, rng.randrange(1, 40), "2024-02-29" if i == 1 else f"{2023 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}")
                    for i in range(1, 121)])
    db.executemany("INSERT INTO order_lines VALUES (?,?,?,?)",  # the same good several times in one order: doubled rows
                   [(i, rng.randrange(1, 121), rng.randrange(1, 31), rng.randrange(1, 9)) for i in range(1, 401)])


def _lending(db) -> None:
    rng = random.Random(22)
    db.execute("CREATE TABLE presses (press_id INTEGER PRIMARY KEY, press_name TEXT NOT NULL, country TEXT NOT NULL)")
    db.execute("CREATE TABLE books (book_id INTEGER PRIMARY KEY, title TEXT NOT NULL, press_id INTEGER NOT NULL "
               "REFERENCES presses)")
    db.execute("CREATE TABLE copies (copy_id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES books, "
               "shelf TEXT NOT NULL)")
    db.execute("CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, copy_id INTEGER NOT NULL REFERENCES copies, "
               "lent_at DATETIME NOT NULL, days INTEGER NOT NULL)")
    db.executemany("INSERT INTO presses VALUES (?,?,?)", [(i, f"Press {i % 4}", ("NO", "SE", "DK")[i % 3]) for i in range(1, 13)])
    db.executemany("INSERT INTO books VALUES (?,?,?)", [(i, f"Title {i % 25}", rng.randrange(1, 10)) for i in range(1, 41)])
    db.executemany("INSERT INTO copies VALUES (?,?,?)", [(i, rng.randrange(1, 33), "ABC"[i % 3]) for i in range(1, 91)])
    db.executemany("INSERT INTO loans VALUES (?,?,?,?)",
                   [(i, rng.randrange(1, 70), f"2024-{i % 12 + 1:02d}-{i % 27 + 1:02d} 00:00:00", i % 20 + 1)
                    for i in range(1, 301)])


@pytest.fixture(scope="module")
def traders(tmp_path_factory):
    world, app = _database(tmp_path_factory, "traders", _traders)
    yield app
    world.close()


@pytest.fixture(scope="module")
def lending(tmp_path_factory):
    world, app = _database(tmp_path_factory, "lending", _lending)
    yield app
    world.close()


def test_different_things_two_links_away(traders, lending):
    goods = "order_lines l JOIN goods g ON l.good_id = g.good_id JOIN makers m ON g.maker_id = m.maker_id"
    bought = "order_lines l JOIN orders o ON l.order_id = o.order_id JOIN buyers b ON o.buyer_id = b.buyer_id"
    _check(traders, f"SELECT COUNT(DISTINCT m.maker_id) FROM {goods}", f"SELECT COUNT(DISTINCT m.maker_id) FROM {goods}")
    _check(traders, f"SELECT COUNT(DISTINCT m.maker_id) FROM {goods} WHERE g.kind = 'toy'",
           f"SELECT COUNT(DISTINCT m.maker_id) FROM {goods} WHERE g.kind = 'toy'")
    _check(traders, f"SELECT COUNT(DISTINCT b.buyer_id) FROM {bought} WHERE l.pieces > 5",
           f"SELECT COUNT(DISTINCT b.buyer_id) FROM {bought} WHERE l.pieces > 5")
    _check(traders, f"SELECT COUNT(DISTINCT m.town) FROM {goods} WHERE l.pieces = 1",
           f"SELECT COUNT(DISTINCT m.town) FROM {goods} WHERE l.pieces = 1")
    _check(traders, f"SELECT g.kind, COUNT(DISTINCT m.maker_id) FROM {goods} GROUP BY g.kind",  # a maker in two kinds
           f"SELECT g.kind, COUNT(DISTINCT m.maker_id) FROM {goods} GROUP BY g.kind")
    lent = ("loans l JOIN copies c ON l.copy_id = c.copy_id JOIN books b ON c.book_id = b.book_id "
            "JOIN presses p ON b.press_id = p.press_id")
    _check(lending, f"SELECT COUNT(DISTINCT p.press_id) FROM {lent}", f"SELECT COUNT(DISTINCT p.press_id) FROM {lent}")
    _check(lending, f"SELECT COUNT(DISTINCT b.book_id) FROM {lent} WHERE c.shelf = 'B'",
           f"SELECT COUNT(DISTINCT b.book_id) FROM {lent} WHERE c.shelf = 'B'")
    _check(lending, f"SELECT COUNT(DISTINCT p.country) FROM {lent} WHERE l.days > 18",
           f"SELECT COUNT(DISTINCT p.country) FROM {lent} WHERE l.days > 18")
    for app, statement in ((traders, f"SELECT COUNT(DISTINCT m.maker_name) FROM {goods}"),
                           (lending, f"SELECT COUNT(DISTINCT p.press_name) FROM {lent}")):
        assert _ran(app, statement)[0] is None, statement  # equal names are different things


# ---- shape 3: two dates of one record ------------------------------------------------------------------------------------------

def _moment(rng: random.Random, number: int) -> str:
    if number % 17 == 0:
        return "2024-02-29 00:00:00"  # leap day, midnight
    if number % 13 == 0:
        return f"2024-03-{number % 27 + 1:02d} 00:00:00"
    return (_dt.datetime(2024, 1, 1) + _dt.timedelta(seconds=rng.randrange(0, 200 * 86400))).isoformat(" ")


def _delivery(db) -> None:
    """Dates without a time: ordered, promised, delivered; delivered is sometimes empty and sometimes before ordered."""
    rng = random.Random(31)
    db.execute("CREATE TABLE parcels (parcel_id INTEGER PRIMARY KEY, carrier TEXT NOT NULL, ordered_date DATE NOT NULL, "
               "promised_date DATE NOT NULL, delivered_date DATE)")
    db.execute("CREATE TABLE parcel_events (event_id INTEGER PRIMARY KEY, parcel_id INTEGER NOT NULL REFERENCES parcels, "
               "note TEXT NOT NULL)")
    rows = []
    for number in range(1, 201):
        start = _dt.date(2024, 1, 20) + _dt.timedelta(rng.randrange(60))
        promised = start + _dt.timedelta(rng.randrange(1, 10))
        done = None if number % 11 == 0 else start + _dt.timedelta(rng.randrange(-2, 15))
        rows.append((number, ("Red", "Blue", "Green")[number % 3], start.isoformat(), promised.isoformat(),
                     None if done is None else done.isoformat()))
    db.executemany("INSERT INTO parcels VALUES (?,?,?,?,?)", rows)
    db.executemany("INSERT INTO parcel_events VALUES (?,?,?)",  # doubled child rows change nothing
                   [(i, rng.randrange(1, 201), "seen") for i in range(1, 601)])


def _helpdesk(db) -> None:
    """Moments to the second: opened and closed, some across midnight, some still open."""
    rng = random.Random(32)
    db.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, team TEXT NOT NULL, opened_at DATETIME NOT NULL, "
               "closed_at DATETIME)")
    rows = []
    for number in range(1, 181):
        opened = _dt.datetime.fromisoformat(_moment(rng, number))
        if number % 7 == 0:
            opened = opened.replace(hour=23, minute=59, second=59)
        closed = None if number % 9 == 0 else opened + _dt.timedelta(seconds=rng.choice((1, 90, 3600, 86400, 200000)))
        rows.append((number, ("A", "B")[number % 2], opened.isoformat(" "), closed and closed.isoformat(" ")))
    db.executemany("INSERT INTO calls VALUES (?,?,?,?)", rows)


@pytest.fixture(scope="module")
def parcels(tmp_path_factory):
    world, app = _database(tmp_path_factory, "parcels", _delivery)
    yield app
    world.close()


@pytest.fixture(scope="module")
def helpdesk(tmp_path_factory):
    world, app = _database(tmp_path_factory, "helpdesk", _helpdesk)
    yield app
    world.close()


DAYS = "CAST(julianday({end}) - julianday({start}) AS INTEGER)"
SECONDS = "(CAST(strftime('%s', {end}) AS INTEGER) - CAST(strftime('%s', {start}) AS INTEGER))"


def test_later_than_and_days_between(parcels):
    days = DAYS.format(start="ordered_date", end="delivered_date")
    _check(parcels, "SELECT COUNT(*) FROM parcels WHERE delivered_date > promised_date",
           "SELECT COUNT(*) FROM parcels WHERE delivered_date > promised_date")
    _check(parcels, "SELECT COUNT(*) FROM parcels WHERE delivered_date = promised_date",
           "SELECT COUNT(*) FROM parcels WHERE delivered_date = promised_date")
    _check(parcels, "SELECT carrier, COUNT(*) FROM parcels WHERE delivered_date > promised_date GROUP BY carrier",
           "SELECT carrier, COUNT(*) FROM parcels WHERE delivered_date > promised_date GROUP BY carrier")
    _check(parcels, "SELECT AVG(DATEDIFF(day, ordered_date, delivered_date)) FROM parcels",
           f"SELECT AVG({days}) FROM parcels")
    _check(parcels, "SELECT MIN(DATEDIFF(day, ordered_date, delivered_date)) FROM parcels",
           f"SELECT MIN({days}) FROM parcels")
    _check(parcels, "SELECT carrier, MAX(DATEDIFF(day, ordered_date, delivered_date)) FROM parcels GROUP BY carrier",
           f"SELECT carrier, MAX({days}) FROM parcels GROUP BY carrier")
    _check(parcels, "SELECT COUNT(*) FROM parcels WHERE DATEDIFF(day, ordered_date, delivered_date) > 7",
           f"SELECT COUNT(*) FROM parcels WHERE {days} > 7")


def test_elapsed_time_and_midnight(helpdesk):
    seconds = SECONDS.format(start="opened_at", end="closed_at")
    for unit, size in (("second", 1), ("minute", 60), ("hour", 3600)):
        _check(helpdesk, f"SELECT SUM(DATEDIFF({unit}, opened_at, closed_at)) FROM calls",
               f"SELECT SUM({seconds} / {size}.0) FROM calls")
    _check(helpdesk, "SELECT AVG(DATEDIFF(day, opened_at, closed_at)) FROM calls",  # calendar days: 23:59:59 + 1 s is one
           "SELECT AVG(" + DAYS.format(start="date(opened_at)", end="date(closed_at)") + ") FROM calls")
    _check(helpdesk, "SELECT COUNT(*) FROM calls WHERE DATEDIFF(hour, opened_at, closed_at) >= 24",
           f"SELECT COUNT(*) FROM calls WHERE {seconds} >= 86400")
    _check(helpdesk, "SELECT team, COUNT(*) FROM calls WHERE DATEDIFF(day, opened_at, closed_at) = 1 GROUP BY team",
           "SELECT team, COUNT(*) FROM calls WHERE " + DAYS.format(start="date(opened_at)", end="date(closed_at)")
           + " = 1 GROUP BY team")


def test_empty_and_negative_are_said_and_the_unit_is_said(parcels):
    _path, engine, user = parcels
    engine._tls.catalogue = None  # noqa: SLF001
    statement = "SELECT AVG(DATEDIFF(day, ordered_date, delivered_date)) FROM parcels"
    out = engine._confirm_way.answer("What is the average number of days to deliver?", user, "gap-1",  # noqa: SLF001
                                     _Says(statement))
    assert out.choices and "calendar days" in out.choices[0].label, out
    engine._tls.catalogue = None  # noqa: SLF001
    out = engine._confirm_way.clicked(out.choices[0].label, user, "gap-1")  # noqa: SLF001
    said = " ".join(out.note_texts)
    empty = _hand(parcels, "SELECT COUNT(*) FROM parcels WHERE delivered_date IS NULL")[0][1]
    early = _hand(parcels, "SELECT COUNT(*) FROM parcels WHERE delivered_date < ordered_date")[0][1]
    assert f"{empty} have one of the two dates empty" in said and f"{early} have the second date before" in said, said


def test_the_time_for_the_server_passes_the_guard(parcels):
    """The SQL Server form of the same plan is one the read-only guard accepts."""
    from sqlglot import exp

    from autorag.engine import metric_guards as mg
    from autorag.engine.sql_guard import validate_and_bound_sql

    for kind in ("day", "second", "hour"):
        gap = exp.Anonymous(this=mg.GAP, expressions=[exp.Literal.string(kind), exp.column("a", table="t"),
                                                      exp.column("b", table="t")])
        plan = exp.select(exp.alias_(exp.Sum(this=gap), "value")).from_(exp.table_("t"))
        sql = mg.Decision(True, plan=plan, columns=("value",)).sql("tsql")
        assert "DATEDIFF" in sql.upper(), sql
        validate_and_bound_sql(sql, allowed_tables=["t"], dialect="tsql")


def test_dates_of_two_records_are_not_compared(parcels):
    assert _ran(parcels, "SELECT COUNT(*) FROM parcels p JOIN parcel_events e ON e.parcel_id = p.parcel_id "
                         "WHERE e.note > p.ordered_date")[0] is None


# ---- shape 4: by the number of a linked thing; a needless inner list -----------------------------------------------------------

def _billing(db) -> None:
    """The link column is part of the paying table's own key, so it could also be read as naming the payment."""
    rng = random.Random(41)
    db.execute("CREATE TABLE depots (depotNumber INTEGER PRIMARY KEY, depotName TEXT NOT NULL, region TEXT NOT NULL)")
    db.execute("CREATE TABLE receipts (depotNumber INTEGER NOT NULL REFERENCES depots, slipNumber TEXT NOT NULL, "
               "receiptDate DATE NOT NULL, amount INTEGER NOT NULL, PRIMARY KEY (depotNumber, slipNumber))")
    db.executemany("INSERT INTO depots VALUES (?,?,?)",
                   [(100 + i, f"Depot {chr(65 + i)}{chr(75 + i % 7)}", TOWNS[i % 3]) for i in range(20)])
    db.executemany("INSERT INTO receipts VALUES (?,?,?,?)", [
        (100 + rng.randrange(20), f"C{i:04d}", f"2024-{i % 12 + 1:02d}-{i % 27 + 1:02d}", rng.randrange(1, 900))
        for i in range(150)])


def test_a_linked_number_stands_for_the_linked_thing(tmp_path_factory):
    world, app = _database(tmp_path_factory, "billing", _billing)
    try:
        _check(app, "SELECT depotNumber, SUM(amount) FROM receipts GROUP BY depotNumber",
               "SELECT d.depotName, SUM(r.amount) FROM receipts r JOIN depots d "
               "ON r.depotNumber = d.depotNumber GROUP BY d.depotNumber")
        _check(app, "SELECT AVG(v) FROM (SELECT amount AS v FROM receipts WHERE YEAR(receiptDate) = 2024 "
                    "AND amount > 100) q", "SELECT AVG(amount) FROM receipts WHERE amount > 100")
        _check(app, "SELECT COUNT(*) FROM (SELECT slipNumber FROM receipts WHERE amount > 500) AS q",
               "SELECT COUNT(*) FROM receipts WHERE amount > 500")
        _check(app, "SELECT SUM(q.amount) FROM (SELECT amount, depotNumber FROM receipts) q WHERE q.depotNumber = 105",
               "SELECT SUM(amount) FROM receipts WHERE depotNumber = 105")
        for statement in ("SELECT COUNT(*) FROM (SELECT DISTINCT amount FROM receipts) q",
                          "SELECT SUM(amount) FROM (SELECT amount FROM receipts LIMIT 3) q",
                          "SELECT SUM(amount) FROM (SELECT slipNumber FROM receipts) q"):
            got = _ran(app, statement)[0]
            if "DISTINCT" in statement:  # the figure-per-thing form: it may answer, and then as the database would
                assert got is None or got[0][1] == _hand(app, statement)[0][1], (statement, got)
            else:
                assert got is None, statement
    finally:
        world.close()


# ---- shape 5: a link over two columns together ---------------------------------------------------------------------------------

def _prices(db) -> None:
    rng = random.Random(51)
    db.execute("CREATE TABLE price_list (product_no INTEGER NOT NULL, region TEXT NOT NULL, price_band TEXT NOT NULL, "
               "PRIMARY KEY (product_no, region))")
    db.execute("CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, product_no INTEGER NOT NULL, region TEXT NOT NULL, "
               "pieces INTEGER NOT NULL, FOREIGN KEY (product_no, region) REFERENCES price_list)")
    listed = [(p, r) for p in range(1, 9) for r in ("north", "south", "east")]  # each part repeats, the pair never
    db.executemany("INSERT INTO price_list VALUES (?,?,?)", [(p, r, ("low", "mid", "high")[rng.randrange(3)])
                                                             for p, r in listed])
    db.executemany("INSERT INTO sales VALUES (?,?,?,?)",
                   [(i, *rng.choice(listed), rng.randrange(1, 9)) for i in range(1, 301)])


def _rooms(db) -> None:
    rng = random.Random(52)
    db.execute("CREATE TABLE rooms (building TEXT NOT NULL, room_no INTEGER NOT NULL, floor_name TEXT NOT NULL, "
               "seats INTEGER NOT NULL, PRIMARY KEY (building, room_no))")
    db.execute("CREATE TABLE bookings (booking_id INTEGER PRIMARY KEY, building TEXT NOT NULL, room_no INTEGER NOT NULL, "
               "booked_at DATETIME NOT NULL, hours INTEGER NOT NULL, "
               "FOREIGN KEY (building, room_no) REFERENCES rooms (building, room_no))")
    listed = [(b, n) for b in ("Ash", "Birch", "Cedar") for n in range(1, 7)]
    db.executemany("INSERT INTO rooms VALUES (?,?,?,?)", [(b, n, ("ground", "upper")[n % 2], 4 + n) for b, n in listed])
    db.executemany("INSERT INTO bookings VALUES (?,?,?,?,?)",
                   [(i, *rng.choice(listed), f"2024-{i % 12 + 1:02d}-{i % 27 + 1:02d} 00:00:00", rng.randrange(1, 5))
                    for i in range(1, 251)])


def test_a_link_over_two_columns(tmp_path_factory):
    for name, make, child, column, parent, keys, attribute in (
            ("prices", _prices, "sales", "pieces", "price_list", ("product_no", "region"), "price_band"),
            ("rooms", _rooms, "bookings", "hours", "rooms", ("building", "room_no"), "floor_name")):
        world, app = _database(tmp_path_factory, name, make)
        try:
            on = " AND ".join(f"c.{k} = p.{k}" for k in keys)
            join = f"{child} c JOIN {parent} p ON {on}"
            statement = f"SELECT p.{attribute}, SUM(c.{column}) FROM {join} GROUP BY p.{attribute}"
            _check(app, statement, statement)
            value = _hand(app, f"SELECT {attribute}, COUNT(*) FROM {parent} GROUP BY {attribute}")[0][0][0]
            statement = f"SELECT SUM(c.{column}) FROM {join} WHERE p.{attribute} = '{value}'"
            _check(app, statement, statement)
            assert _ran(app, f"SELECT SUM(c.{column}) FROM {child} c JOIN {parent} p ON c.{keys[0]} = p.{keys[0]}")[0] is None
            with closing(sqlite3.connect(app[0])) as db:  # a row without its parent arrives after the Build
                db.execute("PRAGMA foreign_keys = OFF")
                names = [r[1] for r in db.execute(f"PRAGMA table_info({child})")]
                row = list(db.execute(f"SELECT * FROM {child} LIMIT 1").fetchone())
                row[0], row[names.index(keys[1])] = 9999, "nowhere" if keys[1] == "region" else 99
                db.execute(f"INSERT INTO {child} VALUES ({','.join('?' * len(row))})", row)
                db.commit()
            assert _ran(app, statement)[0] is None, "a figure over a link with a row without parent"
        finally:
            world.close()


# ---- shape 6: many to many -----------------------------------------------------------------------------------------------------

def _labels_of(db) -> None:
    rng = random.Random(61)
    db.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, order_date DATE NOT NULL, amount INTEGER NOT NULL)")
    db.execute("CREATE TABLE topics (topic_id INTEGER PRIMARY KEY, theme TEXT NOT NULL)")
    db.execute("CREATE TABLE order_topics (order_id INTEGER NOT NULL REFERENCES orders, topic_id INTEGER NOT NULL REFERENCES topics)")
    db.executemany("INSERT INTO orders VALUES (?,?,?)",
                   [(i, f"{2023 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}", rng.randrange(10, 500)) for i in range(1, 121)])
    db.executemany("INSERT INTO topics VALUES (?,?)", [(i, ("gift", "rush", "bulk", "new")[i % 4]) for i in range(1, 13)])
    pairs = [(o, t) for o in range(1, 101) for t in rng.sample(range(1, 13), rng.randrange(0, 5))]
    db.executemany("INSERT INTO order_topics VALUES (?,?)", pairs + pairs[::3])  # the same pair written twice


def _courses(db) -> None:
    rng = random.Random(62)
    db.execute("CREATE TABLE students (student_id INTEGER PRIMARY KEY, student_name TEXT NOT NULL, grant_amount INTEGER NOT NULL)")
    db.execute("CREATE TABLE courses (course_id INTEGER PRIMARY KEY, subject TEXT NOT NULL)")
    db.execute("CREATE TABLE enrolments (enrolment_id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students, "
               "course_id INTEGER NOT NULL REFERENCES courses)")
    db.executemany("INSERT INTO students VALUES (?,?,?)",
                   [(i, f"Learner {i % 30}", rng.randrange(100, 900)) for i in range(1, 61)])
    db.executemany("INSERT INTO courses VALUES (?,?)", [(i, ("art", "maths", "music")[i % 3]) for i in range(1, 13)])
    db.executemany("INSERT INTO enrolments VALUES (?,?,?)",
                   [(i, rng.randrange(1, 55), rng.randrange(1, 13)) for i in range(1, 221)])


def test_linking_rows_never_multiply_money(tmp_path_factory):
    for name, make, bridge, fact, key, money, goal, goal_key, value in (
            ("labels", _labels_of, "order_topics", "orders", "order_id", "amount", "topics", "topic_id", "theme"),
            ("courses", _courses, "enrolments", "students", "student_id", "grant_amount", "courses", "course_id", "subject")):
        world, app = _database(tmp_path_factory, name, make)
        try:
            join = (f"{bridge} b JOIN {fact} f ON b.{key} = f.{key} JOIN {goal} g ON b.{goal_key} = g.{goal_key}")
            word = _hand(app, f"SELECT {value}, COUNT(*) FROM {goal} GROUP BY {value}")[0][0][0]
            has = (f"EXISTS (SELECT 1 FROM {bridge} b JOIN {goal} g ON b.{goal_key} = g.{goal_key} "
                   f"WHERE b.{key} = f.{key} AND g.{value} = '{word}')")
            for figure in ("SUM", "AVG", "MAX"):
                _check(app, f"SELECT {figure}(f.{money}) FROM {join} WHERE g.{value} = '{word}'",
                       f"SELECT {figure}(f.{money}) FROM {fact} f WHERE {has}")
            _check(app, f"SELECT g.{value}, SUM(f.{money}) FROM {join} GROUP BY g.{value}",
                   f"SELECT v, SUM(m) FROM (SELECT DISTINCT g.{value} AS v, f.{key}, f.{money} AS m FROM {join}) GROUP BY v")
            _check(app, f"SELECT g.{value}, COUNT(DISTINCT f.{key}) FROM {join} GROUP BY g.{value}",
                   f"SELECT g.{value}, COUNT(DISTINCT f.{key}) FROM {join} GROUP BY g.{value}")
            assert _ran(app, f"SELECT SUM(f.{money}) FROM {join}")[0] is None  # which rows were meant is not said
            assert _ran(app, f"SELECT SUM(f.{money}) FROM {join} WHERE b.{goal_key} = 1 AND g.{value} = '{word}'")[0] is None
        finally:
            world.close()


# ---- rights on the other new paths ---------------------------------------------------------------------------------------------

def _closed(app, statement: str, path: str) -> None:
    """The statement gives a figure; with `path` closed to the person it gives none."""
    _file, engine, _user = app
    assert _ran(app, statement)[0], statement
    check = engine._gate.check  # noqa: SLF001

    class _No:
        allowed = False

    engine._gate.check = lambda who, paths: _No() if any(path in p for p in paths) else check(who, paths)  # noqa: SLF001
    try:
        assert _ran(app, statement)[0] is None, f"{statement}: a figure although {path} is closed"
    finally:
        engine._gate.check = check  # noqa: SLF001


def test_a_closed_table_or_column_closes_every_shape(tmp_path_factory):
    for name, make, statement, path in (
            ("far", _traders, "SELECT COUNT(DISTINCT m.maker_id) FROM order_lines l JOIN goods g ON l.good_id = g.good_id "
                              "JOIN makers m ON g.maker_id = m.maker_id", "goods/maker_id"),
            ("gap", _delivery, "SELECT AVG(DATEDIFF(day, ordered_date, delivered_date)) FROM parcels",
             "parcels/delivered_date"),
            ("two", _prices, "SELECT SUM(c.pieces) FROM sales c JOIN price_list p ON c.product_no = p.product_no AND "
                             "c.region = p.region WHERE p.price_band = 'low'", "price_list/region"),
            ("many", _labels_of, "SELECT SUM(f.amount) FROM order_topics b JOIN orders f ON b.order_id = f.order_id JOIN "
                                 "topics g ON b.topic_id = g.topic_id WHERE g.theme = 'rush'", "order_topics")):
        world, app = _database(tmp_path_factory, name, make)
        try:
            _closed(app, statement, path)
        finally:
            world.close()
