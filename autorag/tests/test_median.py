"""PROOF of median and percentile (core-shapes3 5) on the two invented databases of test_calculations: every figure is worked
out a second time by sorting the rows SQL returns."""
from __future__ import annotations

import datetime as _dt
import sqlite3
from contextlib import closing
from decimal import Decimal

from autorag.engine import calc, shapes
from autorag.tests.test_confirm_way import _ask, _click, _figures
from autorag.tests.test_calculations import bakery, phones  # noqa: F401
from autorag.tests.test_shapes import _check, _closed, _database, _ran


def _by_hand(app, sql: str, share: int = 50) -> dict:
    """{group: point} from the plain rows (group, value) of `sql`, counted one row at a time."""
    groups: dict = {}
    with closing(sqlite3.connect(app[0])) as db:
        for *labels, value in db.execute(sql):
            if value is not None:
                groups.setdefault(tuple(str(x).casefold() for x in labels), []).append(Decimal(str(value)))
    made = {}
    for labels, values in groups.items():
        values.sort()
        place = Decimal((len(values) - 1) * share) / 100
        low = int(place)
        high = min(low + 1, len(values) - 1)
        made[labels] = round(values[low] + (values[high] - values[low]) * (place - low), 6)
    return made


def _same(app, statement: str, sql: str, share: int = 50) -> None:
    got, why, form = _ran(app, statement)
    assert got is not None, f"{statement}: refused {why} ({form})"
    want = _by_hand(app, sql, share)
    found = {tuple(x.casefold() for x in labels): round(value, 6) for labels, value in got}
    assert found == want, f"{statement}: app {found}, by hand {want}"


def test_the_point_between_two_rows():
    assert calc.point_of({Decimal(1): Decimal(1), Decimal(3): Decimal(1)}, Decimal(50)) == 2
    assert calc.point_of({Decimal(1): Decimal(3), Decimal(9): Decimal(1)}, Decimal(50)) == 1
    assert calc.point_of({Decimal(5): Decimal(1)}, Decimal(90)) == 5


def test_the_median_of_a_column_alone_grouped_and_with_a_condition(bakery):
    _same(bakery, "SELECT MEDIAN(sold) FROM bakes", "SELECT sold FROM bakes")
    _same(bakery, "SELECT shop, MEDIAN(baked) FROM bakes GROUP BY shop", "SELECT shop, baked FROM bakes")
    _same(bakery, "SELECT PERCENTILE(sold, 90) FROM bakes WHERE oven = 'stone'",
          "SELECT sold FROM bakes WHERE oven = 'stone'", 90)


def test_empty_values_are_left_out(phones):
    _same(phones, "SELECT MEDIAN(wait_seconds) FROM calls WHERE answered = 'yes'",
          "SELECT wait_seconds FROM calls WHERE answered = 'yes'")


def test_a_closed_column_has_no_median(phones):
    _closed(phones, "SELECT MEDIAN(talk_seconds) FROM calls", "talk_seconds")


def test_negative_values(tmp_path_factory):
    def balances(db):
        db.execute("CREATE TABLE accounts (account_id INTEGER PRIMARY KEY, branch TEXT NOT NULL, balance INTEGER NOT NULL)")
        db.executemany("INSERT INTO accounts VALUES (?,?,?)",
                       [(i, ("north", "south")[i % 2], (i * 37) % 101 - 60) for i in range(1, 201)])

    world, app = _database(tmp_path_factory, "balances", balances)
    try:
        _same(app, "SELECT MEDIAN(balance) FROM accounts", "SELECT balance FROM accounts")
        _same(app, "SELECT branch, PERCENTILE(balance, 25) FROM accounts GROUP BY branch",
              "SELECT branch, balance FROM accounts", 25)
    finally:
        world.close()


def test_the_answer_says_that_it_is_the_middle_value_and_of_what(bakery):
    out, last, _model = _ask(bakery, "What is the 90th percentile of sold in the Hill shop?",
                             "SELECT PERCENTILE(sold, 90) FROM bakes WHERE shop = 'Hill'", "median")
    said = f"{out.text or ''} {' '.join(str(c) for c in (out.choices or ()))} {out.message or ''}"
    print(said)
    assert "90 %" in said and "percentile" in said and "Hill" in said
    assert "count rows" not in said.casefold() and 'mention "90"' not in said
    if out.choices:
        got = _click(bakery, "median", out.choices[0].value)
    else:
        got = _figures(last)
    want = _by_hand(bakery, "SELECT sold FROM bakes WHERE shop = 'Hill'", 90)[()]
    assert round(Decimal(str(got[0])), 2) == round(want, 2)


# ---- what the model writes besides the taught forms (seen in run 52882544648) -------------------------------------------------

def test_a_condition_that_is_true_of_every_row_changes_nothing(bakery):
    _check(bakery, "SELECT SUM(CASE WHEN sold >= 100 THEN 1 ELSE 0 END) * 100.0 / NULLIF(SUM(CASE WHEN sold IS NOT NULL "
                   "THEN 1 ELSE 0 END), 0) FROM bakes", "SELECT SUM(sold >= 100) * 100.0 / COUNT(*) FROM bakes")


def test_over_after_the_running_total_and_months_kept_as_first_days(tmp_path_factory):
    def costs(db):
        db.execute("CREATE TABLE cost_lines (line_id INTEGER PRIMARY KEY, month DATE NOT NULL, amount INTEGER NOT NULL)")
        db.executemany("INSERT INTO cost_lines VALUES (?,?,?)",
                       [(i, f"2025-{(i - 1) % 12 + 1:02d}-01", 100 + i * 7 % 53) for i in range(1, 37)])

    world, app = _database(tmp_path_factory, "costs", costs)
    try:
        running = "SELECT m, SUM(s) OVER (ORDER BY m) FROM (SELECT month AS m, SUM(amount) AS s FROM cost_lines GROUP BY 1)"
        _check(app, "SELECT RUNNING_TOTAL(SUM(amount)) OVER (ORDER BY month) FROM cost_lines GROUP BY month", running)
        three = ("WITH d AS (SELECT month, SUM(amount) AS s FROM cost_lines GROUP BY 1) SELECT a.month, AVG(b.s) FROM d a "
                 "JOIN d b ON b.month BETWEEN date(a.month, '-2 months') AND a.month GROUP BY a.month HAVING COUNT(*) = 3")
        _check(app, "SELECT DATE_OF(month), ROLLING_AVG(SUM(amount), 3) FROM cost_lines GROUP BY DATE_OF(month)", three)
        got, why, _ = _ran(app, "SELECT RUNNING_TOTAL(SUM(amount)) OVER (ORDER BY month DESC) FROM cost_lines GROUP BY month")
        assert got is None, got
    finally:
        world.close()


def test_today_less_an_interval_is_the_day_counted_by_the_program():
    today = _dt.date(2026, 3, 20)
    said = shapes.marked("SELECT COUNT(*) FROM t WHERE d >= CURRENT_DATE - INTERVAL '14 days'", today=today)
    assert said.endswith("d >= '2026-03-06' AND d < '2026-03-20'"), said
    ended = shapes.marked("SELECT COUNT(*) FROM t WHERE d >= DAYS_AGO(3) AND d < TODAY AND x = 1", today=today)
    assert ended.count("<") == 1, ended
