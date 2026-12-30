"""The pick way proved against the database itself on an invented delivery business: every calculation of the lists, chosen at
random, written as a statement, read by the app and calculated, gives the figure an independently written query gives. No model.

Part one runs the written statements on 300 random databases; part two runs them through the app's own Build and engine."""
from __future__ import annotations

import random
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from autorag.engine import confirm_way, pick_compile, pick_schema

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "catalog"))

AREAS = ("Amber", "Birch", "Cedar")
MAKES = ("Oxley", "Pemble", "Quarn", "Ruston")
YEARS = (2021, 2022)
DATABASES = 300
APP_ROUNDS = 6


def _fill(db: sqlite3.Connection, seed: int) -> None:
    rng = random.Random(seed)
    db.execute("CREATE TABLE depots (depot_id INTEGER PRIMARY KEY, depot_name TEXT NOT NULL, area TEXT NOT NULL)")
    db.execute("CREATE TABLE vans (van_id INTEGER PRIMARY KEY, depot_id INTEGER NOT NULL REFERENCES depots, "
               "make TEXT NOT NULL, seats INTEGER NOT NULL)")
    db.execute("CREATE TABLE trips (trip_id INTEGER PRIMARY KEY, van_id INTEGER NOT NULL REFERENCES vans, "
               "started DATE NOT NULL, km INTEGER NOT NULL)")
    db.executemany("INSERT INTO depots VALUES (?,?,?)", [(i + 1, f"Depot {i:02d}", AREAS[i % 3]) for i in range(9)])
    vans = rng.randrange(30, 45)
    db.executemany("INSERT INTO vans VALUES (?,?,?,?)", [(i + 1, rng.randrange(9) + 1, rng.choice(MAKES),
                                                          rng.randrange(2, 12)) for i in range(vans)])
    db.executemany("INSERT INTO trips VALUES (?,?,?,?)", [
        (i + 1, rng.randrange(vans - 5) + 1,  # the last vans never drive
         f"{rng.choice(YEARS)}-{rng.randrange(12) + 1:02d}-{rng.randrange(28) + 1:02d}", rng.randrange(1, 90))
        for i in range(rng.randrange(150, 400))])


def _menu() -> pick_schema.Menu:
    def column(table, name, **more):
        return pick_schema.Column(table, name, **more)

    number = {"numeric": True, "operations": frozenset({"sum", "average", "smallest", "largest"})}
    columns = [column("depots", "depot_id", numeric=True, identity=True), column("depots", "depot_name", group=True),
               column("depots", "area", group=True, values=AREAS), column("vans", "van_id", numeric=True, identity=True),
               column("vans", "depot_id", numeric=True, identity=True), column("vans", "make", group=True, values=MAKES),
               column("vans", "seats", **number), column("trips", "trip_id", numeric=True, identity=True),
               column("trips", "van_id", numeric=True, identity=True), column("trips", "started", date=True),
               column("trips", "km", **number)]
    return pick_schema.Menu(("depots", "vans", "trips"), {c.id: c for c in columns},
                            (("trips", "van_id", "vans", "van_id"), ("vans", "depot_id", "depots", "depot_id")),
                            {"depots": "depot_id", "vans": "van_id", "trips": "trip_id"})


def _choice(calculation: str, of: str, **more) -> dict:
    return {"calculation": calculation, "of": of, "for_each_thing": "none", "each_has": {"compare": "none", "number": 0},
            "other_table": "none", "conditions": [], "part": [], "date": "none", "periods": [], "group_by": "none", "top": 0,
            "order": "largest_first", **more}


def _is(column: str, value: str, compare: str = "=") -> dict:
    return {"words": "", "column": column, "compare": compare, "value": value}


TRIPS = "trips t JOIN vans v ON v.van_id = t.van_id JOIN depots d ON d.depot_id = v.depot_id"


def _when(rng: random.Random) -> tuple[dict, str]:
    """(the period as chosen, the same period as the test writes it)."""
    year = rng.choice(YEARS)
    month, last = sorted(rng.sample(range(1, 13), 2))
    kind = rng.randrange(3)
    if kind == 0:
        said, sql = str(year), f"t.started LIKE '{year}-%'"
        return {"from": said, "to": said}, sql
    if kind == 1:
        said = f"{year}-{month:02d}"
        return {"from": said, "to": said}, f"t.started LIKE '{said}-%'"
    return ({"from": f"{year}-{month:02d}", "to": f"{year}-{last:02d}"},
            f"substr(t.started, 1, 7) BETWEEN '{year}-{month:02d}' AND '{year}-{last:02d}'")


def _case(template: str, rng: random.Random) -> tuple[dict, str]:
    """(the choice, the query of the test that gives the same figures)."""
    area, make = rng.choice(AREAS), rng.choice(MAKES)
    period, when = _when(rng)
    dated = {"date": "trips.started", "periods": [period]}
    far = [_is("depots.area", area), _is("vans.make", make)]
    said = f"d.area = '{area}' AND v.make = '{make}'"
    number = rng.randrange(1, 9)
    if template in pick_schema.FIGURES:
        function = pick_schema.FIGURES[template]
        return (_choice(template, "trips.km", conditions=far, **dated),
                f"SELECT {function}(t.km) FROM {TRIPS} WHERE {said} AND {when}")
    if template == "count_rows":
        return (_choice(template, "trips", conditions=far, **dated), f"SELECT COUNT(*) FROM {TRIPS} WHERE {said} AND {when}")
    if template == "count_different":
        return (_choice(template, "vans.van_id", conditions=[_is("depots.area", area)], **dated),
                f"SELECT COUNT(DISTINCT t.van_id) FROM {TRIPS} WHERE d.area = '{area}' AND {when}")
    if template == "count_far":  # reached over two links
        return (_choice("count_different", "depots.depot_id", conditions=[_is("vans.make", make)], **dated),
                f"SELECT COUNT(DISTINCT v.depot_id) FROM {TRIPS} WHERE v.make = '{make}' AND {when}")
    if template in pick_schema.PER_THING:
        function = pick_schema.PER_THING[template]
        return (_choice(template, "trips.km", for_each_thing="vans", **dated),
                f"SELECT {function}(x) FROM (SELECT SUM(t.km) AS x FROM {TRIPS} WHERE {when} GROUP BY t.van_id)")
    if template == "per_thing_rows":
        return (_choice("per_thing_average", "trips", for_each_thing="vans", **dated),
                f"SELECT AVG(x) FROM (SELECT COUNT(*) AS x FROM {TRIPS} WHERE {when} GROUP BY t.van_id)")
    if template == "things_having":
        return (_choice(template, "trips", for_each_thing="vans", each_has={"compare": ">", "number": number}, **dated),
                f"SELECT COUNT(*) FROM (SELECT t.van_id FROM {TRIPS} WHERE {when} GROUP BY t.van_id "
                f"HAVING COUNT(*) > {number})")
    if template == "things_with":
        return (_choice(template, "vans", other_table="trips", conditions=[_is("vans.make", make)], **dated),
                f"SELECT COUNT(DISTINCT t.van_id) FROM {TRIPS} WHERE v.make = '{make}' AND {when}")
    if template == "things_without":
        return (_choice(template, "vans", other_table="trips", conditions=[_is("vans.make", make)], **dated),
                f"SELECT COUNT(*) FROM vans v WHERE v.make = '{make}' AND v.van_id NOT IN (SELECT t.van_id FROM trips t "
                f"WHERE {when})")
    if template == "share":
        return (_choice(template, "trips", conditions=[_is("depots.area", area)], part=[_is("vans.make", make)], **dated),
                f"SELECT AVG(v.make = '{make}') * 100 FROM {TRIPS} WHERE d.area = '{area}' AND {when}")
    if template == "value_of_one":
        return (_choice(template, "vans.seats", conditions=[_is("vans.van_id", str(number))]),
                f"SELECT v.seats FROM vans v WHERE v.van_id = {number}")
    if template == "group":
        return (_choice("total", "trips.km", group_by="vans.make", **dated),
                f"SELECT v.make, SUM(t.km) FROM {TRIPS} WHERE {when} GROUP BY v.make")
    if template == "per_period":
        return (_choice("count_rows", "trips", group_by="year", date="trips.started"),
                "SELECT CAST(substr(started, 1, 4) AS INTEGER), COUNT(*) FROM trips GROUP BY 1")
    if template == "ranking":
        return (_choice("total", "trips.km", group_by="vans", top=1, **dated),
                f"WITH g AS (SELECT t.van_id AS v, SUM(t.km) AS s FROM {TRIPS} WHERE {when} GROUP BY t.van_id) "
                "SELECT v, s FROM g WHERE s = (SELECT MAX(s) FROM g)")  # every group that ties stands first
    if template == "compare_two_periods":
        return (_choice("total", "trips.km", date="trips.started",
                        periods=[{"from": "2021", "to": "2021"}, {"from": "2022", "to": "2022"}]),
                "SELECT SUM(km) FROM trips GROUP BY substr(started, 1, 4) ORDER BY substr(started, 1, 4)")
    raise AssertionError(template)


TEMPLATES = (*pick_schema.FIGURES, "count_rows", "count_different", "count_far", *pick_schema.PER_THING, "per_thing_rows",
             "things_having", "things_with", "things_without", "share", "value_of_one", "group", "per_period", "ranking",
             "compare_two_periods")


def _sqlite(seed: int) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.create_function("YEAR", 1, lambda value: int(str(value)[:4]))
    db.create_function("MONTH", 1, lambda value: int(str(value)[5:7]))
    _fill(db, seed)
    return db


def _rows(db: sqlite3.Connection, sql: str) -> list:
    return sorted((tuple(None if v is None else round(float(v), 6) if not isinstance(v, str) else v for v in row)
                   for row in db.execute(sql).fetchall()), key=repr)


def test_every_written_statement_gives_the_figure_on_300_random_databases():
    menu = _menu()
    for seed in range(DATABASES):
        rng = random.Random(seed + 9000)
        with closing(_sqlite(seed)) as db:
            for template in TEMPLATES:
                choice, oracle = _case(template, rng)
                written = pick_compile.write(menu, choice)
                assert written.sql, (template, written.why)
                sql = written.sql
                if template == "ranking":  # the statement names the group, the figure stands beside it
                    assert _rows(db, sql)[0][-1] == _rows(db, oracle)[0][-1], (seed, sql)
                elif template in ("group", "per_period"):
                    assert _rows(db, sql) == _rows(db, oracle), (seed, template, sql)
                elif template == "compare_two_periods":
                    assert sorted(_rows(db, sql)) == sorted(_rows(db, oracle)), (seed, sql)
                else:
                    assert _rows(db, sql) == _rows(db, oracle), (seed, template, sql)


@pytest.fixture(scope="module", params=[5, 23])
def business(request, tmp_path_factory):
    import world as cat_world

    path = tmp_path_factory.mktemp("delivery") / f"delivery{request.param}.sqlite"
    with closing(sqlite3.connect(path)) as db:
        _fill(db, request.param)
        db.commit()
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    engine = world.engine(auth)
    way = engine._confirm_way  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    entries = way.way._listing(catalogue, cat_world.USER)  # noqa: SLF001
    members = engine._ask_back._members(cat_world.USER)  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, entries, "", members, members)
    layer.cards(lambda text: len(text) // 4, 100000, {})
    chosen, parts = layer.carded
    yield path, engine, cat_world.USER, layer, pick_schema.menu_of(layer, chosen, parts), request.param
    world.close()


def test_the_lists_hold_the_tables_links_and_values_of_the_layer(business):
    *_, menu, _seed = business
    assert set(menu.tables) == {"depots", "vans", "trips"}
    assert ("trips", "van_id", "vans", "van_id") in menu.links
    assert set(menu.columns["vans.make"].values) == set(MAKES)
    forms = pick_schema.schema(menu, "how many trips of Oxley vans")["anyOf"]
    rows = forms[0]["properties"]
    assert "vans.make" in rows["group_by"]["enum"] and "trips.started" in rows["date"]["enum"]
    assert "group_by" not in forms[0]["required"]  # left out when not used
    offered = {branch["properties"]["column"]["enum"][0]: branch["properties"]["value"].get("enum", [])
               for branch in rows["conditions"]["items"]["anyOf"]}
    assert set(MAKES) <= set(offered["vans.make"]) and "trips.trip_id" not in offered


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_app_calculates_the_choice_as_the_database_would(business, template):
    path, engine, user, layer, menu, seed = business
    way = engine._confirm_way  # noqa: SLF001
    rng = random.Random(seed * 100 + TEMPLATES.index(template))
    answered = 0
    for _ in range(APP_ROUNDS):
        choice, oracle = _case(template, rng)
        written = pick_compile.write(menu, choice)
        assert written.sql, (template, written.why)
        engine._tls.catalogue = layer.catalogue  # noqa: SLF001
        made = way._read(layer, written.sql)  # noqa: SLF001
        assert made[0] == "plan", (template, written.sql, made)
        kind, statements = made[1], made[2]
        top, low = statements[0][0].get("top", 0), bool(statements[0][0].get("low"))
        forms = [{k: v for k, v in f.items() if k != "low"} for f, _ in statements]
        if kind in ("share", "parts"):
            forms = [{**f, "top": 0} for f in forms]
        reading = confirm_way.Reading(statements[0][0], tuple(statements[0][1]), "", (), kind,
                                      tuple((f, tuple(j)) for f, (_, j) in zip(forms, statements)), top, low)
        out, rows = way.figures(reading, user)
        with closing(sqlite3.connect(path)) as db:
            expected = db.execute(oracle).fetchall()
        if out.message_id:  # no figure is allowed only where there is nothing to count
            assert all(row[-1] in (None, 0) for row in expected), (template, written.sql, out.message_id)
            continue
        answered += 1
        if template == "share":  # the app holds a share as a part of one and shows it in percent
            expected = [(float(row[-1]) / 100,) for row in expected]
        assert sorted(float(v) for _l, v in rows) == pytest.approx(sorted(float(r[-1]) for r in expected)), \
            (template, written.sql)
    assert answered


@pytest.mark.parametrize("choice", [
    _choice("total", "vans.make"),
    _choice("count_different", "vans.seats"),  # a measure tells no things apart
    _choice("things_having", "vans", for_each_thing="vans", each_has={"compare": ">", "number": 5}),
    _choice("total", "vans.seats", conditions=[_is("trips.km", "3")]),  # a parent's figure would be added up per trip
    _choice("count_rows", "vans.seats"),
    _choice("total", "trips.km", periods=[{"from": "2021", "to": "2021"}]),  # no date column named
    _choice("total", "trips.km", top=3),
    _choice("per_thing_average", "trips.km"),
    _choice("things_without", "vans"),
    _choice("share", "trips"),
    _choice("total", "trips.km", conditions=[_is("vans.colour", "red")]),
])
def test_a_choice_that_does_not_fit_together_is_refused_with_the_reason(choice):
    written = pick_compile.write(_menu(), choice)
    assert not written.sql and written.why


def test_a_table_kept_in_parts_offers_the_values_of_every_part():
    held = {"north.kind": ["rye"], "south.kind": ["oat"]}
    entry = SimpleNamespace(column="kind", column_type="TEXT", role="group", kind="column", table="north")
    layer = SimpleNamespace(columns=lambda table: [f"{table}.kind"], raw={"north.kind": entry}, links=[],
                            shown={"north.kind": {"group": True, "operations": []}},
                            stored=lambda identifier: held.get(identifier, []),
                            catalogue=SimpleNamespace(entries=[]))
    original = pick_schema.cg._naming_key  # noqa: SLF001
    pick_schema.cg._naming_key = lambda *_: None  # noqa: SLF001
    try:
        menu = pick_schema.menu_of(layer, ["north"], {"bakes": ["north", "south"]})
    finally:
        pick_schema.cg._naming_key = original  # noqa: SLF001
    assert menu.columns["bakes.kind"].values == ("oat", "rye")


def test_the_two_answers_without_a_statement():
    assert pick_compile.write(_menu(), _choice("not_clear", "trips")).status == "CLARIFY"
    assert pick_compile.write(_menu(), _choice("not_in_data", "trips")).status == "MISSING"


def test_agreement_is_the_same_calculation_however_it_was_written():
    form = {"operation": "rows", "column": "a", "filters": [{"column": "b", "value": "X", "op": "="},
                                                             {"column": "c", "value": "1", "op": ">"}],
            "split": [], "year": 0, "month": 0, "top": 0}
    turned = {**form, "filters": list(reversed(form["filters"])), "date": "d"}
    other = {**form, "year": 2021, "date": "d"}
    one = confirm_way._meaning(("plan", "one", [(form, ())], ""))  # noqa: SLF001
    assert one == confirm_way._meaning(("plan", "one", [(turned, ())], ""))  # noqa: SLF001
    assert one != confirm_way._meaning(("plan", "one", [(other, ())], ""))  # noqa: SLF001
