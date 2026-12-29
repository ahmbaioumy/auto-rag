"""A second invented topic with other traps, on the same app code: parcels per depot and week, three databases.

Traps: the same parcel number means another parcel in each database; amounts with four decimals; a currency change; a
status letter that changes its meaning; corrections delivered in the NEXT week's table; repeated deliveries; a column that
starts late; one database has no table for one week; depot D1 is another town in each database.
"""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from autorag.engine.execution_map import check_period, read_readiness
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import materialize
from autorag.tests.topic_support import Hand, copy_sqlite, lookup

FIRST = dt.date(2025, 3, 3)
WEEKS = 8
DATABASES = ("hub_east", "hub_north", "hub_south")
RATE = Decimal("1.95583")  # one unit of the new currency in the old one
NEW_CURRENCY_FROM, NEW_STATUS_FROM, SURCHARGE_FROM = 5, 4, 3
NO_TABLE = ("hub_south", 6)
CITIES = {"hub_east": ("Elmford", "Eastby"), "hub_north": ("Northam", "Noor"), "hub_south": ("Southby", "Suno")}
OLD_STATUS = {"A": "accepted", "R": "ready"}
NEW_STATUS = {"A": "accepted", "R": "returned", "Y": "ready"}


def week_of(number: int) -> dt.date:
    return FIRST + dt.timedelta(7 * (number - 1))


def table_of(number: int) -> str:
    return f"parcels_week_{number:02d}"


def _amount(rng) -> Decimal:
    return Decimal(rng.randrange(10_000, 5_000_000)).scaleb(-4)


def generate():
    """(rows per (database, week) as delivered, the true parcels)."""
    rng = random.Random(8123)
    delivered = {(d, w): [] for d in DATABASES for w in range(1, WEEKS + 1)}
    truth = {}

    def written(week: int, parcel: dict, revision: int) -> dict:
        codes = NEW_STATUS if week >= NEW_STATUS_FROM else OLD_STATUS
        row = {"parcel_no": parcel["parcel_no"], "ship_date": parcel["ship_date"].isoformat(), "depot_code": parcel["depot"],
               "charge": str(parcel["paid"]), "insured": str(parcel["cover"]), "revision": revision,
               "status": next(letter for letter, meaning in codes.items() if meaning == parcel["status"])}
        if week >= SURCHARGE_FROM:
            row["surcharge"] = parcel["surcharge"]
        return row

    def true_value(week: int, parcel: dict) -> dict:
        factor = RATE if week >= NEW_CURRENCY_FROM else Decimal(1)
        return {**parcel, "charge": parcel["paid"] * factor, "insured": parcel["cover"] * factor}

    for database in DATABASES:
        number = 0  # every database counts its own parcels from one: the numbers collide between databases
        for week in range(1, WEEKS + 1):
            for index in range(30 + rng.randrange(20)):
                number += 1
                status = rng.choice(["accepted", "ready"] + (["returned"] if week >= NEW_STATUS_FROM else []))
                parcel = {"parcel_no": f"P{number:05d}", "ship_date": week_of(week) + dt.timedelta(rng.randrange(6)),
                          "depot": rng.choice(("D1", "D2")), "paid": _amount(rng), "status": status,
                          "cover": Decimal(rng.randrange(1, 10 ** 12)) * 1000 + Decimal("0.0001"),
                          "surcharge": rng.randrange(5)}
                delivered[(database, week)].append(written(week, parcel, 1))
                truth[(database, parcel["parcel_no"])] = {**true_value(week, parcel), "week": week, "database": database}
                if index % 15 == 0:
                    delivered[(database, week)].append(written(week, parcel, 1))
                if index % 10 == 3 and week < WEEKS and (database, week + 1) != NO_TABLE:
                    # corrected later, written the way the later week writes (currency and status letters of that week)
                    later = week + 1
                    if status == "returned" and later < NEW_STATUS_FROM:
                        continue
                    corrected = {**parcel, "paid": _amount(rng)}
                    delivered[(database, later)].append(written(later, corrected, 2))
                    truth[(database, parcel["parcel_no"])].update(true_value(later, corrected))
    lost = {key for key, value in truth.items() if (value["database"], value["week"]) == NO_TABLE}
    for key in lost:
        del truth[key]
    return delivered, truth


def write_sources(folder, delivered):
    paths = {}
    for database in DATABASES:
        path = folder / f"{database}.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE depot_list (depot_code TEXT, city TEXT)")
            db.executemany("INSERT INTO depot_list VALUES(?,?)", list(zip(("D1", "D2"), CITIES[database])))
            for week in range(1, WEEKS + 1):
                if (database, week) == NO_TABLE:
                    continue
                names = ["scan_id", "parcel_no", "ship_date", "depot_code", "charge", "insured", "status", "revision"]
                if week >= SURCHARGE_FROM:
                    names.append("surcharge")
                kinds = {"ship_date": "DATE", "revision": "INTEGER", "surcharge": "INTEGER"}
                db.execute(f"CREATE TABLE {table_of(week)} ({','.join(f'{n} {kinds.get(n, chr(84) + 'EXT')}' for n in names)})")
                db.executemany(f"INSERT INTO {table_of(week)} VALUES ({','.join('?' * len(names))})",
                               [[f"{database}-{week}-{i}" if n == "scan_id" else row.get(n) for n in names]
                                for i, row in enumerate(delivered[(database, week)])])
            db.commit()
        paths[database] = path
    return paths


def approved(found, *, namespace="source", new_factor=str(RATE)):
    hand = Hand(found)
    hand.column("parcel_no", "text")
    hand.column("ship_date", "date")
    hand.column("depot_code", "text")
    hand.column("charge", "decimal", unit="old currency", scale=9)
    hand.column("insured", "decimal", unit="old currency", scale=9, as_text=True)
    hand.column("status", "text")
    hand.column("revision", "int")
    hand.column("surcharge", "int")
    for database in DATABASES:
        for week in range(1, WEEKS + 1):
            parts = {n: (n, "1", None) for n in ("parcel_no", "ship_date", "depot_code", "revision")}
            factor = new_factor if week >= NEW_CURRENCY_FROM else "1"
            parts["charge"] = ("charge", factor, None)
            parts["insured"] = ("insured", factor, None)
            parts["status"] = ("status", "1", NEW_STATUS if week >= NEW_STATUS_FROM else OLD_STATUS)
            if week >= SURCHARGE_FROM:
                parts["surcharge"] = ("surcharge", "1", None)
            hand.member(database, table_of(week), week_of(week), week_of(week + 1), parts)
    return hand.approved(name="parcels", date="ship_date", identity=("parcel_no",), namespace=namespace,
                         compared=("parcel_no", "ship_date", "depot_code", "charge", "insured", "status", "surcharge"),
                         marker=("revision",), confirmed_far=frozenset({"charge", "insured"}),
                         lookups=(lookup(found, "depot_code", "depot_city", "depot_list", "depot_code", "city", DATABASES),))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("parcels")
    delivered, truth = generate()
    paths = write_sources(folder, delivered)
    copy = folder / "copy.sqlite"
    found = copy_sqlite(paths, copy, decimals={"charge": (12, 4), "insured": (24, 4)})
    pristine = copy.read_bytes()
    approval = approved(found)
    result = materialize(copy, approval)
    return {"copy": copy, "pristine": pristine, "found": found, "approved": approval, "result": result, "truth": truth,
            "folder": folder}


def _ask(path, sql, *values):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(sql, values).fetchall()


def test_the_table_holds_exactly_the_true_parcels(built):
    report = reconcile(built["copy"], built["approved"])
    print(report.report)
    assert report.ok, report.failures
    truth = built["truth"]
    rows = _ask(built["copy"], "SELECT source_table,parcel_no,ship_date,depot_city,charge,insured,status FROM parcels")
    got = {(table.split(".")[0], number): (day, city, Decimal(charge).scaleb(-9), Decimal(insured), status)
           for table, number, day, city, charge, insured, status in rows}
    assert len(rows) == len(got) == len(truth)
    wanted = {key: (v["ship_date"].isoformat(), CITIES[key[0]][("D1", "D2").index(v["depot"])], v["charge"], v["insured"],
                    v["status"]) for key, v in truth.items()}
    assert got == wanted
    assert built["result"].superseded > 0 and report.in_more_than_one_source > 0
    # the invented amounts are drawn alike before and after the currency change, so their true values jump: the app asks
    assert all(f.startswith("conversion_far:") for f in built["result"].findings), built["result"].findings


def test_sums_of_four_decimal_amounts_are_exact_and_periods_are_honest(built):
    path = built["copy"]
    total = _ask(path, "SELECT SUM(charge) FROM parcels WHERE ship_date<?", week_of(NO_TABLE[1]).isoformat())[0][0]
    wanted = sum(v["charge"] for v in built["truth"].values() if v["week"] < NO_TABLE[1])
    assert Decimal(total).scaleb(-9) == wanted
    with closing(sqlite3.connect(path)) as connection:
        ready = read_readiness(connection)

    def check(columns, first, after, values=()):
        return check_period(ready, columns, week_of(first), week_of(after), values).state

    assert check(("charge",), 1, 5) == "complete"
    assert check(("charge", "depot_city"), 1, WEEKS + 1) == "partial"  # one database has no table for one week
    assert check(("charge",), NO_TABLE[1], NO_TABLE[1] + 1) == "not_possible"
    assert check(("surcharge",), 1, 5) == "partial" and check(("surcharge",), 1, 3) == "not_possible"
    assert check(("status",), 1, 5, (("status", "returned"),)) == "partial"
    assert check(("status",), 4, 6, (("status", "returned"),)) == "complete"
    assert check(("charge",), WEEKS + 1, WEEKS + 2) == "not_possible"


def _variant(built, name, **changes):
    copy = built["folder"] / f"{name}.sqlite"
    copy.write_bytes(built["pristine"])
    return copy, materialize(copy, approved(built["found"], **changes))


def test_one_identity_over_all_databases_is_blocked(built):
    _copy, result = _variant(built, "group-wide", namespace="group")
    assert any(block.code == "conflicting_rows" for block in result.readiness.blocks)


def test_a_forgotten_currency_factor_shows_against_the_true_amounts(built):
    copy, _result = _variant(built, "no-rate", new_factor="1")
    total = _ask(copy, "SELECT SUM(charge) FROM parcels")[0][0]
    assert Decimal(total).scaleb(-9) != sum(v["charge"] for v in built["truth"].values())
