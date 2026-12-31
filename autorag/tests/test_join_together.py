"""The joined parts TOGETHER, on the app's own Build and Publish: tables without a date over two links, different customers
over month tables, and figures worked out a second time with plain SQL on the source."""
from __future__ import annotations

import random
import sqlite3
import unittest
from contextlib import closing

import pytest

from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_plain as plain
from autorag.tests.test_shapes import _check

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

TOWNS = ("Alderby", "Brackwell", "Corvale")
MONTHS = range(1, 7)


def _depot(path, *, orders: bool) -> None:
    rng = random.Random(4)
    with closing(sqlite3.connect(path)) as db, db:
        # a list of 4 rows. A list this short is read when its names say a place or group (setting
        # generated_measures.lookup_words); any other short list stays closed until the admin opens it
        db.execute("CREATE TABLE branches (branch_id INTEGER PRIMARY KEY, branch_label TEXT NOT NULL)")
        db.executemany("INSERT INTO branches VALUES (?,?)", [(1, "North"), (2, "South"), (3, "East"), (4, "West")])
        db.execute("CREATE TABLE bays (bay_id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches, "
                   "places INTEGER NOT NULL)")
        db.executemany("INSERT INTO bays VALUES (?,?,?)", [(i, 1 + i % 4, 2 + i % 7) for i in range(1, 41)])
        db.execute("CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, town TEXT NOT NULL)")
        db.executemany("INSERT INTO customers VALUES (?,?)", [(i, TOWNS[i % 3]) for i in range(1, 61)])
        db.execute("CREATE TABLE jobs (job_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers, "
                   "opened DATE NOT NULL)")
        db.executemany("INSERT INTO jobs VALUES (?,?,?)",
                       [(i, rng.randrange(1, 61), f"2025-{1 + i % 6:02d}-{1 + i % 27:02d}") for i in range(1, 201)])
        db.execute("CREATE TABLE fittings (fitting_id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs, "
                   "pieces INTEGER NOT NULL)")
        db.executemany("INSERT INTO fittings VALUES (?,?,?)",
                       [(i, 1 + i % 200, 1 + i % 5) for i in range(1, 451)])
        line = 0
        for month in MONTHS:
            db.execute(f"CREATE TABLE visits_2025_{month:02d} (visit_id INTEGER PRIMARY KEY, "
                       "customer_id INTEGER NOT NULL REFERENCES customers, visit_date DATE NOT NULL, amount INTEGER NOT NULL)")
            rows = []
            for _ in range(70):
                line += 1
                rows.append((line, rng.randrange(1, 40), f"2025-{month:02d}-{rng.randrange(1, 28):02d}",
                             rng.randrange(10, 900)))
            line += 1  # a line on the last day: the month is recorded to its end
            rows.append((line, 1, f"2025-{month:02d}-{(31, 28, 31, 30, 31, 30)[month - 1]}", 100))
            db.executemany(f"INSERT INTO visits_2025_{month:02d} VALUES (?,?,?,?)", rows)
        db.execute("CREATE VIEW every_visit AS " + " UNION ALL ".join(f"SELECT * FROM visits_2025_{m:02d}" for m in MONTHS))


@pytest.fixture(scope="module")
def depot(tmp_path_factory):
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("together")
    original, plain.shop = plain.shop, _depot
    try:
        engine, *_ = plain.publish(folder, orders=True, case=case)
    finally:
        plain.shop = original
    yield folder / "shop.sqlite", engine, "ann"
    case.doCleanups()


def test_a_table_without_a_date_is_added_up_over_two_links(depot):
    _check(depot, "SELECT c.town, SUM(f.pieces) FROM fittings f JOIN jobs j ON j.job_id = f.job_id "
                  "JOIN customers c ON c.customer_id = j.customer_id GROUP BY c.town",
           "SELECT c.town, SUM(f.pieces) FROM fittings f JOIN jobs j ON j.job_id = f.job_id "
           "JOIN customers c ON c.customer_id = j.customer_id GROUP BY c.town")


def test_different_customers_over_the_month_tables_of_the_apps_own_layer(depot):
    _check(depot, "SELECT COUNT(DISTINCT customer_id) FROM visits",
           "SELECT COUNT(DISTINCT customer_id) FROM every_visit")


def test_a_total_over_the_month_tables_of_the_apps_own_layer(depot):
    _check(depot, "SELECT SUM(amount) FROM visits", "SELECT SUM(amount) FROM every_visit")


def test_a_list_of_four_rows_is_in_the_layer_and_names_its_groups(depot):
    statement = ("SELECT z.branch_label, SUM(b.places) FROM bays b JOIN branches z ON z.branch_id = b.branch_id "
                 "GROUP BY z.branch_label")
    _check(depot, statement, statement)
