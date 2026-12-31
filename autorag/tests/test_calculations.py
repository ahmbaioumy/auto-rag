"""PROOF of calculations made of several figures (core-shapes2), on two unlike invented databases: every figure of the app is
worked out a second time with plain SQL written by hand on the same rows; what can not be shown to be right is refused."""
from __future__ import annotations

import datetime as _dt
import random
from decimal import Decimal

import pytest

from autorag.tests.test_confirm_way import _ask
from autorag.tests.test_shapes import _check, _closed, _database, _hand, _ran, _refused, _shop


def _phones(db) -> None:
    """A call centre: one table per call, one per half day with sums."""
    rng = random.Random(3)
    db.execute("CREATE TABLE teams (team_id INTEGER PRIMARY KEY, team_name TEXT NOT NULL)")
    db.executemany("INSERT INTO teams VALUES (?,?)", [(1, "Amber"), (2, "Birch"), (3, "Cedar")])
    db.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL REFERENCES teams, "
               "call_date DATE NOT NULL, answered TEXT NOT NULL, wait_seconds INTEGER, talk_seconds INTEGER, "
               "hold_seconds INTEGER, score INTEGER)")
    rows = []
    for i in range(1, 401):
        answered = "yes" if rng.random() < 0.8 else "no"
        wait = None if i % 37 == 0 else rng.randrange(0, 60)
        rows.append((i, rng.randrange(1, 4), f"2024-{rng.randrange(1, 4):02d}-{rng.randrange(1, 28):02d}", answered, wait,
                     rng.randrange(20, 600) if answered == "yes" else 0,
                     None if i % 11 == 0 else rng.randrange(0, 90), None if i % 5 == 0 else rng.randrange(0, 11)))
    db.executemany("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?)", rows)
    db.execute("CREATE TABLE halfdays (halfday_id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL REFERENCES teams, "
               "work_date DATE NOT NULL, offered INTEGER NOT NULL, abandoned INTEGER NOT NULL)")
    halves = []
    for i in range(1, 121):
        team = i % 3 + 1
        offered = 0 if team == 3 else rng.randrange(1, 90)  # one team is never offered anything: its base is zero
        halves.append((i, team, f"2024-{i % 3 + 1:02d}-{i % 27 + 1:02d}", offered, rng.randrange(0, offered + 1)))
    db.executemany("INSERT INTO halfdays VALUES (?,?,?,?,?)", halves)


def _bakery(db) -> None:
    """A bakery: baked and thrown away per shift, orders with a mark."""
    rng = random.Random(9)
    db.execute("CREATE TABLE bakes (bake_id INTEGER PRIMARY KEY, shop TEXT NOT NULL, bake_date DATE NOT NULL, "
               "baked INTEGER NOT NULL, sold INTEGER NOT NULL, given_away INTEGER NOT NULL, oven TEXT NOT NULL)")
    rows = []
    for i in range(1, 241):
        baked = rng.randrange(40, 300)
        sold = rng.randrange(0, baked)
        rows.append((i, ("Ferry", "Hill", "Market")[i % 3], f"2023-{i % 12 + 1:02d}-{i % 28 + 1:02d}", baked, sold,
                     rng.randrange(0, baked - sold + 1), ("stone", "deck")[i % 2]))
    db.executemany("INSERT INTO bakes VALUES (?,?,?,?,?,?,?)", rows)


@pytest.fixture(scope="module")
def phones(tmp_path_factory):
    world, app = _database(tmp_path_factory, "phones", _phones)
    yield app
    world.close()


@pytest.fixture(scope="module")
def bakery(tmp_path_factory):
    world, app = _database(tmp_path_factory, "bakery", _bakery)
    yield app
    world.close()


# ---- shape 1: ratios of sums --------------------------------------------------------------------------------------------------

def test_a_ratio_of_two_sums_is_not_a_mean_of_ratios(bakery):
    _check(bakery, "SELECT SUM(sold) * 100.0 / SUM(baked) FROM bakes",
           "SELECT SUM(sold) * 100.0 / SUM(baked) FROM bakes")
    _check(bakery, "SELECT shop, SUM(baked - sold - given_away) * 1.0 / SUM(baked) FROM bakes WHERE YEAR(bake_date) = 2023 "
                   "AND oven = 'stone' GROUP BY shop",
           "SELECT shop, SUM(baked - sold - given_away) * 1.0 / SUM(baked) FROM bakes WHERE oven = 'stone' GROUP BY shop")
    _check(bakery, "SELECT (SUM(sold) + SUM(given_away)) / NULLIF(SUM(baked), 0) FROM bakes",
           "SELECT (SUM(sold) + SUM(given_away)) * 1.0 / SUM(baked) FROM bakes")
    _refused(bakery, "SELECT AVG(sold * 1.0 / baked) FROM bakes", _ran(bakery, "SELECT AVG(sold * 1.0 / baked) FROM bakes")[1])


def test_several_columns_above_empty_values_and_a_zero_base(phones):
    _check(phones, "SELECT SUM(talk_seconds + hold_seconds) * 1.0 / COUNT(CASE WHEN answered = 'yes' THEN 1 END) FROM calls",
           "SELECT (SUM(talk_seconds) + SUM(hold_seconds)) * 1.0 / SUM(answered = 'yes') FROM calls")
    got, why, _ = _ran(phones, "SELECT team_id, SUM(abandoned) * 100.0 / SUM(offered) FROM halfdays GROUP BY team_id")
    assert got is not None, why
    assert sorted(labels[0] for labels, _ in got) == ["Amber", "Birch"], got  # the zero base has no figure, never a 0
    _refused(phones, "SELECT SUM(abandoned) * 100.0 / SUM(offered) FROM halfdays WHERE team_id = 3", "CALC-NO-BASE")


def test_the_weighted_average_takes_the_confirmed_base_only(phones):
    _refused(phones, "SELECT SUM(score * talk_seconds) / SUM(talk_seconds) FROM calls",
             _ran(phones, "SELECT SUM(score * talk_seconds) / SUM(talk_seconds) FROM calls")[1])


def test_a_ratio_over_month_tables_and_over_a_link(tmp_path_factory):
    world, app = _database(tmp_path_factory, "monthshop", _shop)
    try:
        _check(app, "SELECT SUM(amount) * 1.0 / COUNT(DISTINCT order_id) FROM orders WHERE YEAR(order_date) = 2024",
               "SELECT SUM(amount) * 1.0 / COUNT(DISTINCT order_id) FROM every_order WHERE order_date >= '2024-01-01'")
        # persons' amounts over month tables, kept by a column of the persons: the plain way refuses, so does this one
        _refused(app, "SELECT SUM(o.amount) * 1.0 / COUNT(*) FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
                      "WHERE c.town = 'Corvale'", "CAT-REFUSE-TOO-FEW")
    finally:
        world.close()


def test_a_ratio_over_a_link(phones):
    _check(phones, "SELECT SUM(c.talk_seconds) * 1.0 / COUNT(*) FROM calls c JOIN teams t ON c.team_id = t.team_id "
                   "WHERE t.team_name = 'Birch'",
           "SELECT SUM(talk_seconds) * 1.0 / COUNT(*) FROM calls WHERE team_id = 2")


def test_a_closed_column_closes_the_calculation(phones):
    _closed(phones, "SELECT SUM(talk_seconds + hold_seconds) * 1.0 / COUNT(*) FROM calls", "calls/hold_seconds")
    _closed(phones, "SELECT SUM(abandoned) * 1.0 / SUM(offered) FROM halfdays", "halfdays/offered")


# ---- shape 2: shares of rows with OR and NOT, another condition above than below ----------------------------------------------

def test_a_share_with_not_below_and_another_condition_above(phones):
    _check(phones, "SELECT SUM(CASE WHEN answered = 'yes' AND wait_seconds <= 20 THEN 1 ELSE 0 END) * 100.0 / "
                   "SUM(CASE WHEN NOT (answered = 'no' AND wait_seconds <= 5) THEN 1 ELSE 0 END) FROM calls",
           "SELECT SUM(answered = 'yes' AND wait_seconds <= 20) * 100.0 / "
           "SUM(NOT (answered = 'no' AND wait_seconds <= 5)) FROM calls")
    _check(phones, "SELECT team_id, COUNT(CASE WHEN answered = 'no' OR wait_seconds > 30 THEN 1 END) * 100.0 / COUNT(*) "
                   "FROM calls WHERE YEAR(call_date) = 2024 GROUP BY team_id",
           "SELECT team_name, SUM(answered = 'no' OR IFNULL(wait_seconds > 30, 0)) * 100.0 / COUNT(*) FROM calls "
           "JOIN teams USING (team_id) GROUP BY team_name")


def test_shares_with_or_in_the_bakery_and_a_closed_column(bakery):
    _check(bakery, "SELECT SUM(CASE WHEN oven = 'deck' OR baked > 200 THEN sold ELSE 0 END) * 1.0 / SUM(baked) FROM bakes",
           "SELECT SUM(CASE WHEN oven = 'deck' OR baked > 200 THEN sold ELSE 0 END) * 1.0 / SUM(baked) FROM bakes")
    _check(bakery, "SELECT COUNT(*) FROM bakes WHERE shop = 'Hill' OR shop = 'Ferry' AND NOT baked <= 100",
           "SELECT COUNT(*) FROM bakes WHERE shop = 'Hill' OR shop = 'Ferry' AND NOT baked <= 100")
    _closed(bakery, "SELECT COUNT(CASE WHEN oven = 'deck' OR baked > 200 THEN 1 END) * 1.0 / COUNT(*) FROM bakes",
            "bakes/oven")


# ---- shape 3: classes of a score and their difference in points ----------------------------------------------------------------

def test_top_class_less_bottom_class_is_in_points(phones):
    _check(phones, "SELECT (SUM(CASE WHEN score >= 9 THEN 1 ELSE 0 END) - SUM(CASE WHEN score <= 6 THEN 1 ELSE 0 END)) "
                   "* 100.0 / SUM(CASE WHEN score >= 0 THEN 1 ELSE 0 END) FROM calls",
           "SELECT (SUM(score >= 9) - SUM(score <= 6)) * 100.0 / COUNT(score) FROM calls")
    _check(phones, "SELECT team_id, SUM(CASE WHEN score >= 9 THEN 100.0 ELSE 0 END) / COUNT(*) - "
                   "SUM(CASE WHEN score <= 6 THEN 100.0 ELSE 0 END) / COUNT(*) FROM calls GROUP BY team_id",
           "SELECT team_name, (SUM(IFNULL(score >= 9, 0)) - SUM(IFNULL(score <= 6, 0))) * 100.0 / COUNT(*) FROM calls "
           "JOIN teams USING (team_id) GROUP BY team_name")


# ---- the chat: the reading is said part by part, a button, then the number -------------------------------------------------------

def test_the_chat_says_the_calculation_and_gives_the_number(bakery):
    out, last, _model = _ask(bakery, "What share of the baked was sold in the Hill shop?",
                             "SELECT SUM(sold) * 100.0 / SUM(baked) FROM bakes WHERE shop = 'Hill'", "calc")
    if out.choices:
        out = bakery[1]._confirm_way.clicked(out.choices[0].value, bakery[2], "calc")  # noqa: SLF001
        last = bakery[1]._confirm_way.last[(bakery[2], "calc")]  # noqa: SLF001
    assert out.message_id is None, out.message
    want = _hand(bakery, "SELECT SUM(sold) * 100.0 / SUM(baked) FROM bakes WHERE shop = 'Hill'")[0][1]
    assert abs(Decimal(str(last["rows"][0][1])) - want) < Decimal("0.000001"), (last["rows"], want)
    assert "\u00f7" in last["sentence"] and "%" in out.text, (last["sentence"], out.text)


# ---- shape 4: by day, week, weekday, hour and part of an hour; days counted from today ------------------------------------------

def _gates(db) -> None:
    """A swimming bath: every entry with its time, closed on some days, open past midnight."""
    rng = random.Random(21)
    db.execute("CREATE TABLE entries (entry_id INTEGER PRIMARY KEY, gate TEXT NOT NULL, entered_at DATETIME NOT NULL, "
               "people INTEGER NOT NULL)")
    rows, number = [], 0
    for back in range(1, 45):
        day = _dt.date.today() - _dt.timedelta(days=back)
        if back in (9, 14):  # closed: a day without rows
            continue
        for _ in range(rng.randrange(3, 9)):
            number += 1
            rows.append((number, ("east", "west")[number % 2], f"{day.isoformat()} {rng.choice((0, 1, 7, 12, 18, 23)):02d}:"
                         f"{rng.randrange(60):02d}:00", rng.randrange(1, 6)))
    db.executemany("INSERT INTO entries VALUES (?,?,?,?)", rows)


@pytest.fixture(scope="module")
def gates(tmp_path_factory):
    world, app = _database(tmp_path_factory, "gates", _gates)
    yield app
    world.close()


_WEEKDAYS = "CASE strftime('%w', {0}) WHEN '1' THEN '1 Monday' WHEN '2' THEN '2 Tuesday' WHEN '3' THEN '3 Wednesday' " \
            "WHEN '4' THEN '4 Thursday' WHEN '5' THEN '5 Friday' WHEN '6' THEN '6 Saturday' ELSE '7 Sunday' END"


def test_by_day_week_weekday_hour_and_half_hour(gates):
    _check(gates, "SELECT DATE_OF(entered_at), SUM(people) FROM entries GROUP BY DATE_OF(entered_at)",
           "SELECT date(entered_at), SUM(people) FROM entries GROUP BY 1")
    _check(gates, "SELECT WEEK_OF(entered_at), SUM(people) FROM entries GROUP BY WEEK_OF(entered_at)",
           "SELECT date(entered_at, '-' || ((strftime('%w', entered_at) + 6) % 7) || ' days'), SUM(people) FROM entries GROUP BY 1")
    _check(gates, "SELECT WEEKDAY(entered_at), COUNT(*) FROM entries GROUP BY WEEKDAY(entered_at)",
           f"SELECT {_WEEKDAYS.format('entered_at')}, COUNT(*) FROM entries GROUP BY 1")
    _check(gates, "SELECT HOUR_OF(entered_at), COUNT(*) FROM entries WHERE gate = 'east' GROUP BY HOUR_OF(entered_at)",
           "SELECT strftime('%H', entered_at) || ':00', COUNT(*) FROM entries WHERE gate = 'east' GROUP BY 1")
    _check(gates, "SELECT HALF_HOUR_OF(entered_at), SUM(people) FROM entries GROUP BY HALF_HOUR_OF(entered_at)",
           "SELECT strftime('%H', entered_at) || CASE WHEN strftime('%M', entered_at) < '30' THEN ':00' ELSE ':30' END, "
           "SUM(people) FROM entries GROUP BY 1")


def test_days_counted_from_today_and_a_weekday_kept(gates):
    today = _dt.date.today()
    yesterday, week = today - _dt.timedelta(days=1), today - _dt.timedelta(days=today.weekday())
    _check(gates, "SELECT SUM(people) FROM entries WHERE entered_at >= YESTERDAY AND entered_at < TODAY",
           f"SELECT SUM(people) FROM entries WHERE date(entered_at) = '{yesterday}'")
    _check(gates, "SELECT SUM(people) FROM entries WHERE entered_at >= WEEK_START(1) AND entered_at < WEEK_END(1)",
           f"SELECT SUM(people) FROM entries WHERE entered_at >= '{week - _dt.timedelta(days=7)}' AND entered_at < '{week}'")
    _check(gates, "SELECT COUNT(*) FROM entries WHERE WEEKDAY(entered_at) = 'Monday' AND entered_at >= DAYS_AGO(28) "
                  "AND entered_at < TODAY",
           f"SELECT COUNT(*) FROM entries WHERE strftime('%w', entered_at) = '1' AND entered_at >= "
           f"'{today - _dt.timedelta(days=28)}' AND entered_at < '{today}'")


def test_a_closed_date_column_closes_its_pieces(gates):
    _closed(gates, "SELECT HOUR_OF(entered_at), COUNT(*) FROM entries GROUP BY HOUR_OF(entered_at)", "entries/entered_at")


def test_days_without_rows_are_named(gates):
    way = gates[1]._confirm_way  # noqa: SLF001
    closed = (_dt.date.today() - _dt.timedelta(days=9)).isoformat()
    out, last, _model = _ask(gates, "How many people entered per day?",
                             "SELECT DATE_OF(entered_at), SUM(people) FROM entries GROUP BY DATE_OF(entered_at)", "days")
    if out.choices:
        out = way.clicked(out.choices[0].value, gates[2], "days")
    assert out.message_id is None, out.message
    assert closed in str(out.note_texts), (out.note_texts, out.text)
    assert "gm_gap" not in str(out.read_note), out.read_note


# ---- shape 5: plan against actual, from two columns and from two tables --------------------------------------------------------

def _plans(db) -> None:
    """A farm: planned and picked weight per field and month (some not yet picked), and two tables of money."""
    rng = random.Random(31)
    db.execute("CREATE TABLE picks (pick_id INTEGER PRIMARY KEY, field TEXT NOT NULL, month_date DATE NOT NULL, "
               "planned INTEGER NOT NULL, picked INTEGER)")
    rows = []
    for i in range(1, 97):
        planned = rng.randrange(50, 500)
        rows.append((i, ("north", "south", "west")[i % 3], f"2024-{i % 12 + 1:02d}-01", planned,
                     None if i % 13 == 0 else max(0, planned + rng.randrange(-60, 90))))
    db.executemany("INSERT INTO picks VALUES (?,?,?,?,?)", rows)
    for name in ("budget", "spend"):
        db.execute(f"CREATE TABLE {name} (line_id INTEGER PRIMARY KEY, spent_on DATE NOT NULL, {name}_amount INTEGER NOT NULL)")
        db.executemany(f"INSERT INTO {name} VALUES (?,?,?)",
                       [(i, f"2024-{i % 12 + 1:02d}-10", rng.randrange(100, 900)) for i in range(1, 61)])


@pytest.fixture(scope="module")
def farm(tmp_path_factory):
    world, app = _database(tmp_path_factory, "farm", _plans)
    yield app
    world.close()


def test_difference_percent_bias_and_weighted_error(farm):
    both = "FROM picks WHERE picked IS NOT NULL"
    _check(farm, "SELECT SUM(ABS(picked - planned)) * 100.0 / SUM(picked) FROM picks",
           f"SELECT SUM(ABS(picked - planned)) * 100.0 / SUM(picked) {both}")
    _check(farm, "SELECT field, SUM(ABS(planned - picked)) / SUM(picked) FROM picks WHERE YEAR(month_date) = 2024 GROUP BY field",
           f"SELECT field, SUM(ABS(picked - planned)) * 1.0 / SUM(picked) {both} GROUP BY field")
    _check(farm, "SELECT SUM(picked) - SUM(planned) FROM picks", "SELECT SUM(picked) - SUM(planned) FROM picks")
    _check(farm, "SELECT (SUM(picked) - SUM(planned)) * 100.0 / SUM(planned) FROM picks",
           "SELECT (SUM(picked) - SUM(planned)) * 100.0 / SUM(planned) FROM picks")
    _refused(farm, "SELECT AVG(ABS(picked - planned) * 1.0 / picked) FROM picks",
             _ran(farm, "SELECT AVG(ABS(picked - planned) * 1.0 / picked) FROM picks")[1])
    _closed(farm, "SELECT SUM(ABS(picked - planned)) * 1.0 / SUM(picked) FROM picks", "picks/planned")


def test_plan_and_actual_in_two_tables(farm):
    _check(farm, "SELECT (SELECT SUM(spend_amount) FROM spend) - (SELECT SUM(budget_amount) FROM budget)",
           "SELECT (SELECT SUM(spend_amount) FROM spend) - (SELECT SUM(budget_amount) FROM budget)")
    _check(farm, "SELECT (SELECT SUM(spend_amount) FROM spend WHERE MONTH(spent_on) = 3 AND YEAR(spent_on) = 2024) * 100.0 "
                 "/ (SELECT SUM(budget_amount) FROM budget WHERE MONTH(spent_on) = 3 AND YEAR(spent_on) = 2024)",
           "SELECT (SELECT SUM(spend_amount) FROM spend WHERE spent_on LIKE '2024-03%') * 100.0 / "
           "(SELECT SUM(budget_amount) FROM budget WHERE spent_on LIKE '2024-03%')")


# ---- shape 6: running totals and rolling averages; an incomplete window has no figure ------------------------------------------

def test_running_total_and_rolling_average(farm, gates):
    _check(farm, "SELECT MONTH_OF(month_date), RUNNING_TOTAL(SUM(planned)) FROM picks GROUP BY MONTH_OF(month_date)",
           "SELECT m, SUM(s) OVER (ORDER BY m) FROM (SELECT month_date AS m, SUM(planned) AS s FROM picks GROUP BY 1)")
    _check(gates, "SELECT DATE_OF(entered_at), ROLLING_AVG(SUM(people), 3) FROM entries GROUP BY DATE_OF(entered_at)",
           "WITH d AS (SELECT date(entered_at) AS day, SUM(people) AS s FROM entries GROUP BY 1) "
           "SELECT a.day, AVG(b.s) FROM d a JOIN d b ON b.day BETWEEN date(a.day, '-2 days') AND a.day "
           "GROUP BY a.day HAVING COUNT(*) = 3")


def test_a_number_column_is_not_a_condition(bakery):
    got, why, _ = _ran(bakery, "SELECT SUM(CASE WHEN sold THEN 1 ELSE 0 END) * 100.0 / SUM(CASE WHEN baked THEN 1 ELSE 0 END) "
                               "FROM bakes")
    assert got is None, (got, why)
