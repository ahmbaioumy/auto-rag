"""core-percent: a column that is itself a result per row (a percentage, a rate, an average, a quotient) is never added up
and never averaged over several rows; one row is shown as it stands. Invented databases; the figures are checked with SQL
written by hand. Real Build, no pack; the admin confirms everything the page recommends and offers."""
from __future__ import annotations

import random
from decimal import Decimal

import pytest

from autorag.engine import confirm_way
from autorag.engine import generated_measures as gm
from autorag.engine.config import get_message
from autorag.engine.discovery import quotient_columns
from autorag.tests.test_shapes import _check, _database, _hand, _ran

DAYS = [f"2024-03-{d:02d}" for d in range(1, 29)]


def _desk(db) -> None:
    rng = random.Random(31)
    db.execute("CREATE TABLE intervals (interval_id INTEGER PRIMARY KEY, day DATE NOT NULL, counter TEXT NOT NULL, "
               "offered INTEGER NOT NULL, handled INTEGER NOT NULL, handled_percent REAL NOT NULL)")
    rows = []
    for i in range(1, 201):
        offered = rng.randrange(3, 200)
        handled = rng.randrange(1, offered + 1)
        rows.append((i, DAYS[i % 28], ("red", "blue")[i % 2], offered, handled, round(100 * handled / offered, 1)))
    db.executemany("INSERT INTO intervals VALUES (?,?,?,?,?,?)", rows)


def _fuel(db) -> None:
    rng = random.Random(32)
    db.execute("CREATE TABLE daily_fuel (day DATE PRIMARY KEY, litres INTEGER NOT NULL, avg_price REAL NOT NULL)")
    db.executemany("INSERT INTO daily_fuel VALUES (?,?,?)",
                   [(day, rng.randrange(100, 9000), round(rng.uniform(1.1, 2.4), 3)) for day in DAYS])


def _kiln(db) -> None:
    """No word of a name says what `yield` is: only the two other columns of the row prove it."""
    rng = random.Random(33)
    db.execute("CREATE TABLE batches (batch_id INTEGER PRIMARY KEY, kiln TEXT NOT NULL, put_in INTEGER NOT NULL, "
               "came_out INTEGER NOT NULL, yield REAL NOT NULL)")
    rows = []
    for i in range(1, 81):
        put_in = rng.randrange(40, 900)
        came_out = rng.randrange(put_in // 2, put_in)
        rows.append((i, ("east", "west")[i % 2], put_in, came_out, round(came_out / put_in, 4)))
    db.executemany("INSERT INTO batches VALUES (?,?,?,?,?)", rows)


def _measured(db) -> None:
    """One value per thing: an average of these is right."""
    rng = random.Random(34)
    db.execute("CREATE TABLE readings (reading_id INTEGER PRIMARY KEY, room TEXT NOT NULL, temperature REAL NOT NULL)")
    db.executemany("INSERT INTO readings VALUES (?,?,?)",
                   [(i, ("hall", "lab")[i % 2], round(rng.uniform(17, 27), 1)) for i in range(1, 121)])
    db.execute("CREATE TABLE answers (answer_id INTEGER PRIMARY KEY, question TEXT NOT NULL, score INTEGER NOT NULL)")
    db.executemany("INSERT INTO answers VALUES (?,?,?)",
                   [(i, ("speed", "care")[i % 2], rng.randrange(1, 6)) for i in range(1, 151)])
    db.execute("CREATE TABLE halls (check_id INTEGER PRIMARY KEY, hall TEXT NOT NULL, occupancy REAL NOT NULL)")
    db.executemany("INSERT INTO halls VALUES (?,?,?)",
                   [(i, ("north", "south")[i % 2], round(rng.uniform(0.05, 0.98), 2)) for i in range(1, 91)])


def _app(name, make):
    @pytest.fixture(scope="module")
    def fixture(tmp_path_factory):
        world, app = _database(tmp_path_factory, name, make)
        yield world, app
        world.close()

    return fixture


desk = _app("desk", _desk)
fuel = _app("fuel", _fuel)
kiln = _app("kiln", _kiln)
measured = _app("measured", _measured)

WRONG = [("desk", "intervals", "handled_percent"), ("fuel", "daily_fuel", "avg_price"), ("kiln", "batches", "yield")]


def _message(app, statement: str) -> str:
    """The words of the refusal."""
    _path, engine, user = app
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, way.way._listing(catalogue, user), "")  # noqa: SLF001
    made = way._read(layer, statement)  # noqa: SLF001
    if made[0] == "VERSION":
        return get_message(made[1], **made[2])
    if made[0] != "plan":
        return str(made[1])
    kind, statements = made[1], made[2]
    if kind == "calc":
        form, joins = confirm_way._pairs(made)[0]  # noqa: SLF001
        formula = made[3]
        out, _rows = way.figures(confirm_way.Reading(form, tuple(joins), "", (), kind, tuple(statements), 0, False,
                                                     formula), user)
        return str(out.message)
    form, joins = statements[0]
    out, _rows = way.figures(confirm_way.Reading(form, tuple(joins), "", (), kind,
                                                 tuple((f, tuple(j)) for f, j in statements)), user)
    return str(out.message)


def _proposal(world, subject: str):
    return next(p for p in gm.list_proposals(world.model()) if p.subject == subject)


@pytest.mark.parametrize("name, table, column", WRONG)
@pytest.mark.parametrize("statement", ["SELECT AVG({column}) FROM {table}", "SELECT SUM({column}) FROM {table}"])
def test_a_result_per_row_is_never_added_up_or_averaged(request, name, table, column, statement):
    _world, app = request.getfixturevalue(name)
    text = statement.format(column=column, table=table)
    got, why, _form = _ran(app, text)
    assert got is None and why, f"{text}: {got}"


@pytest.mark.parametrize("name, table, column", WRONG)
def test_the_refusal_says_why_and_the_admin_is_asked_one_question(request, name, table, column):
    world, app = request.getfixturevalue(name)
    said = _message(app, f"SELECT AVG({column}) FROM {table}")
    assert "share of" in said, said
    proposal = _proposal(world, f"{table}.{column}")
    assert gm.is_asked(proposal) and any(c.startswith("of:") for c in proposal.allowed), proposal


def test_one_row_is_shown_as_it_stands(fuel):
    _world, app = fuel
    _check(app, "SELECT avg_price FROM daily_fuel WHERE day = '2024-03-05'",
           "SELECT avg_price FROM daily_fuel WHERE day = '2024-03-05'")


def test_the_columns_it_is_made_of_are_still_added_up(kiln):
    _world, app = kiln
    _check(app, "SELECT SUM(came_out) FROM batches", "SELECT SUM(came_out) FROM batches")


def test_the_chosen_base_is_kept_and_named(kiln):
    world, app = kiln
    gm.confirm_one(world.store, world.model(), "batches.yield", "of:put_in", by="admin")
    proposal = _proposal(world, "batches.yield")
    assert proposal.decision == "of:put_in" and not gm.is_asked(proposal), proposal
    # with the confirmed base the average is weighted by it: the total that came out over the total put in
    _check(app, "SELECT AVG(yield) FROM batches", "SELECT SUM(yield * put_in) / SUM(put_in) FROM batches")
    _check(app, "SELECT kiln, AVG(yield) FROM batches GROUP BY kiln",
           "SELECT kiln, SUM(yield * put_in) / SUM(put_in) FROM batches GROUP BY kiln")
    plain = _hand(app, "SELECT AVG(yield) FROM batches")[0][1]
    assert abs(plain - _ran(app, "SELECT AVG(yield) FROM batches")[0][0][1]) > Decimal("0.001")  # not the mean of ratios
    got, why, _form = _ran(app, "SELECT SUM(yield) FROM batches")
    assert got is None and why, got


@pytest.mark.parametrize("table, column", [("readings", "temperature"), ("answers", "score")])
def test_one_measured_value_per_thing_is_still_averaged(measured, table, column):
    _world, app = measured
    _check(app, f"SELECT AVG({column}) FROM {table}", f"SELECT AVG({column}) FROM {table}")


def test_parts_of_one_without_a_telling_name_are_a_question_the_admin_can_answer(measured):
    world, app = measured
    proposal = _proposal(world, "halls.occupancy")
    got, why, _form = _ran(app, "SELECT AVG(occupancy) FROM halls")
    assert got is None and why and gm.is_asked(proposal) and gm.EACH in proposal.allowed, (got, proposal)
    gm.confirm_one(world.store, world.model(), "halls.occupancy", gm.EACH, by="admin")
    _check(app, "SELECT AVG(occupancy) FROM halls", "SELECT AVG(occupancy) FROM halls")
    assert _ran(app, "SELECT SUM(occupancy) FROM halls")[0] is None


def test_a_quotient_is_proven_a_typed_price_is_not():
    rng = random.Random(35)
    lines, parts = [], []
    for _ in range(60):
        price, pieces = round(rng.uniform(5, 90), 2), rng.randrange(1, 9)
        lines.append({"price": price, "pieces": pieces, "total": round(price * pieces, 2)})
        put_in = rng.randrange(40, 900)
        came_out = rng.randrange(put_in // 2, put_in)
        parts.append({"put_in": put_in, "came_out": came_out, "kept": came_out / put_in})  # stored unrounded
    assert quotient_columns(["price", "pieces", "total"], lines, 5) == {}
    assert quotient_columns(["put_in", "came_out", "kept"], parts, 5) == {"kept": "came_out/put_in"}


def test_an_old_yes_to_the_average_is_asked_again_and_says_why(fuel):
    world, app = fuel
    old = gm.decision("daily_fuel.avg_price", gm.AVG, by="admin", table="daily_fuel", column="avg_price",
                      column_type=_proposal(world, "daily_fuel.avg_price").column_type)
    gm._save(world.store, [old], None, world.svc, "confirm_one", "admin")  # noqa: SLF001
    proposal = _proposal(world, "daily_fuel.avg_price")
    assert not proposal.decision and gm.is_asked(proposal) and "before" in proposal.reason, proposal
    assert _ran(app, "SELECT AVG(avg_price) FROM daily_fuel")[0] is None
    assert _hand(app, "SELECT COUNT(*) FROM daily_fuel")[0][1] == Decimal(len(DAYS))


def _clinic(db) -> None:
    """Nothing in a name, a sign or another column says that `fill` is a per cent; the table counts patients in a column."""
    rng = random.Random(36)
    db.execute("CREATE TABLE wards (ward_day_id INTEGER PRIMARY KEY, ward TEXT NOT NULL, patient_count INTEGER NOT NULL, "
               "fill REAL NOT NULL, linen_kilos REAL NOT NULL)")
    db.executemany("INSERT INTO wards VALUES (?,?,?,?,?)",
                   [(i, ("east", "west")[i % 2], rng.randrange(1, 60), round(rng.uniform(40, 99), 1),
                     round(rng.uniform(300, 900), 2)) for i in range(1, 91)])


clinic = _app("clinic", _clinic)


def test_a_column_to_a_hundred_beside_a_count_is_a_question(clinic):
    world, app = clinic
    proposal = _proposal(world, "wards.fill")
    assert gm.is_asked(proposal) and gm.EACH in proposal.allowed, proposal
    assert _ran(app, "SELECT AVG(fill) FROM wards")[0] is None
    assert _proposal(world, "wards.linen_kilos").kind != gm.P_RESULT
    gm.confirm_one(world.store, world.model(), "wards.fill", gm.EACH, by="admin")
    _check(app, "SELECT AVG(fill) FROM wards", "SELECT AVG(fill) FROM wards")


def test_a_column_beside_a_count_may_be_said_to_be_an_amount(clinic):
    world, app = clinic
    assert gm.AMOUNT in _proposal(world, "wards.fill").allowed
    gm.confirm_one(world.store, world.model(), "wards.fill", gm.AMOUNT, by="admin")
    _check(app, "SELECT SUM(fill) FROM wards", "SELECT SUM(fill) FROM wards")


def test_a_plain_average_says_how_many_rows(clinic):
    _world, app = clinic
    said = _average_notes(app, "SELECT AVG(linen_kilos) FROM wards WHERE ward = 'east'")
    want = _hand(app, "SELECT COUNT(*) FROM wards WHERE ward = 'east'")[0][1]
    assert any(f"Average of {want} rows" in text for text in said), said


def _average_notes(app, statement: str):
    _path, engine, user = app
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, way.way._listing(catalogue, user), "")  # noqa: SLF001
    made = way._read(layer, statement)  # noqa: SLF001
    assert made[0] == "plan", made
    kind, statements = made[1], made[2]
    form, joins = statements[0]
    out, _rows = way.figures(confirm_way.Reading(form, tuple(joins), "", (), kind,
                                                 tuple((f, tuple(j)) for f, j in statements)), user)
    assert out.message_id is None, out.message
    return out.note_texts
