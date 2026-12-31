"""SECOND PROOF of days, weeks, hours and of plan against actual (core-shapes3), on a database unlike the first ones: a press
shop that works over midnight (the day begins at 6), a week that begins on Sunday, days without rows, two versions of one
forecast and months in which nothing was made. Every figure is worked out again with SQL written by hand on the same rows."""
from __future__ import annotations

import datetime as _dt
import random

import pytest

from autorag.engine import core_options
from autorag.engine import generated_measures as gm
from autorag.tests.test_confirm_way import _ask
from autorag.tests.test_shapes import _check, _database, _hand, _ran

HOURS = (0, 2, 5, 6, 13, 22, 23)  # both sides of the start of a day at 6
CLOSED = (6, 11)


def _press_shop(db) -> None:
    rng = random.Random(77)
    db.execute("CREATE TABLE runs (run_id INTEGER PRIMARY KEY, press TEXT NOT NULL, finished_at DATETIME NOT NULL, "
               "parts INTEGER NOT NULL, scrap INTEGER NOT NULL)")
    rows = []
    for back in range(1, 36):
        day = _dt.date.today() - _dt.timedelta(days=back)
        if back in CLOSED:
            continue
        for _ in range(rng.randrange(4, 9)):
            parts = rng.randrange(20, 400)
            hour = rng.choice(HOURS)
            at = day + _dt.timedelta(days=1) if hour < 6 else day  # a night run belongs to the day it began
            if at >= _dt.date.today():
                hour, at = 13, day
            rows.append((len(rows) + 1, ("p1", "p2", "p3")[len(rows) % 3], f"{at.isoformat()} {hour:02d}:{rng.randrange(60):02d}:00",
                         parts, rng.randrange(0, parts // 5 + 1)))
    db.executemany("INSERT INTO runs VALUES (?,?,?,?,?)", rows)
    db.execute("CREATE TABLE demand (line_id INTEGER PRIMARY KEY, month DATE NOT NULL, press TEXT NOT NULL, "
               "plan_version TEXT NOT NULL, planned INTEGER NOT NULL, made INTEGER NOT NULL)")
    lines = []
    made = {(m, p): 0 if (m, p) in ((3, "p2"), (7, "p1")) else rng.randrange(100, 900) for m in range(1, 13)
            for p in ("p1", "p2", "p3")}  # the same actual stands in both versions: adding them up would double it
    for version in ("v1", "v2"):
        for (month, press), done in made.items():
            lines.append((len(lines) + 1, f"2024-{month:02d}-01", press, version, rng.randrange(100, 900), done))
    db.executemany("INSERT INTO demand VALUES (?,?,?,?,?,?)", lines)
    db.execute("CREATE TABLE deliveries (delivery_id INTEGER PRIMARY KEY, month DATE NOT NULL, delivered INTEGER NOT NULL)")
    db.executemany("INSERT INTO deliveries VALUES (?,?,?)",
                   [(i, f"2024-{i % 12 + 1:02d}-15", rng.randrange(50, 500)) for i in range(1, 49)])


class _Sunday:
    """The app's settings with the week beginning on Sunday."""

    def __init__(self, settings) -> None:
        self.settings = settings

    def get(self, key: str):
        return "Sunday" if key == "app.week_start" else self.settings.get(key)

    def __getattr__(self, name: str):
        return getattr(self.settings, name)


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    world, app = _database(tmp_path_factory, "pressshop", _press_shop)
    engine = app[1]
    own = tmp_path_factory.mktemp("own") / "settings.yaml"
    core_options.write(core_options.options_file(own), {"generated_measures.day_start_hour": 6})  # as the settings page does
    engine._service.user_config_path = own  # noqa: SLF001
    engine._config = _Sunday(engine._config)  # noqa: SLF001
    yield world, app
    world.close()


_DAY = "date(finished_at, '-6 hours')"
_WEEK = f"date({_DAY}, '-' || strftime('%w', {_DAY}) || ' days')"


def test_a_night_belongs_to_the_day_it_began_and_the_week_begins_on_sunday(shop):
    _world, app = shop
    _check(app, "SELECT DATE_OF(finished_at), SUM(parts) FROM runs GROUP BY DATE_OF(finished_at)",
           f"SELECT {_DAY}, SUM(parts) FROM runs GROUP BY 1")
    _check(app, "SELECT WEEK_OF(finished_at), SUM(scrap) * 100.0 / SUM(parts) FROM runs GROUP BY WEEK_OF(finished_at)",
           f"SELECT {_WEEK}, SUM(scrap) * 100.0 / SUM(parts) FROM runs GROUP BY 1")
    _check(app, "SELECT HOUR_OF(finished_at), COUNT(*) FROM runs GROUP BY HOUR_OF(finished_at)",
           "SELECT strftime('%H', finished_at) || ':00', COUNT(*) FROM runs GROUP BY 1")
    days = f"CASE strftime('%w', {_DAY}) WHEN '0' THEN '1 Sunday' WHEN '1' THEN '2 Monday' WHEN '2' THEN '3 Tuesday' " \
           "WHEN '3' THEN '4 Wednesday' WHEN '4' THEN '5 Thursday' WHEN '5' THEN '6 Friday' ELSE '7 Saturday' END"
    _check(app, "SELECT WEEKDAY(finished_at), SUM(parts) FROM runs GROUP BY WEEKDAY(finished_at)",
           f"SELECT {days}, SUM(parts) FROM runs GROUP BY 1")


def test_yesterday_and_last_week_follow_the_start_of_the_day_and_of_the_week(shop):
    _world, app = shop
    today = _dt.date.today()
    if _dt.datetime.now().hour < 6:
        today -= _dt.timedelta(days=1)  # the day that runs now began yesterday
    _check(app, "SELECT SUM(parts) FROM runs WHERE finished_at >= YESTERDAY AND finished_at < TODAY",
           f"SELECT SUM(parts) FROM runs WHERE {_DAY} = '{today - _dt.timedelta(days=1)}'")
    sunday = today - _dt.timedelta(days=(today.weekday() + 1) % 7)
    _check(app, "SELECT SUM(parts) FROM runs WHERE finished_at >= WEEK_START(1) AND finished_at < WEEK_END(1)",
           f"SELECT SUM(parts) FROM runs WHERE {_DAY} >= '{sunday - _dt.timedelta(days=7)}' AND {_DAY} < '{sunday}'")


def test_days_without_rows_are_named(shop):
    _world, app = shop
    way = app[1]._confirm_way  # noqa: SLF001
    out, _last, _model = _ask(app, "How many parts were made per day?",
                              "SELECT DATE_OF(finished_at), SUM(parts) FROM runs GROUP BY DATE_OF(finished_at)", "days")
    if out.choices:
        out = way.clicked(out.choices[0].value, app[2], "days")
    assert out.message_id is None, out.message
    for back in CLOSED:
        assert (_dt.date.today() - _dt.timedelta(days=back)).isoformat() in str(out.note_texts), out.note_texts


def test_plan_against_actual_with_two_versions_and_months_without_output(shop):
    world, app = shop
    wape = "SELECT SUM(ABS(made - planned)) * 100.0 / SUM(made) FROM demand"
    for statement in (wape, "SELECT SUM(made) FROM demand", "SELECT press, SUM(made) - SUM(planned) FROM demand GROUP BY press"):
        assert _ran(app, statement)[0] is None, statement  # before the choice: no total
    _check(app, wape + " WHERE plan_version = 'v1'", wape + " WHERE plan_version = 'v1'")
    gm.confirm_one(world.store, world.model(), "demand.plan_version", gm.NEWEST, by="admin")
    where = " WHERE plan_version = 'v2'"
    _check(app, wape, wape + where)
    _check(app, "SELECT press, SUM(made) - SUM(planned) FROM demand GROUP BY press",
           f"SELECT press, SUM(made) - SUM(planned) FROM demand{where} GROUP BY press")
    _check(app, "SELECT (SUM(made) - SUM(planned)) * 100.0 / SUM(planned) FROM demand",
           f"SELECT (SUM(made) - SUM(planned)) * 100.0 / SUM(planned) FROM demand{where}")
    _check(app, "SELECT MONTH_OF(month), RUNNING_TOTAL(SUM(made)) FROM demand GROUP BY MONTH_OF(month)",
           f"SELECT m, SUM(s) OVER (ORDER BY m) FROM (SELECT month AS m, SUM(made) AS s FROM demand{where} GROUP BY 1)")
    _check(app, "SELECT (SELECT SUM(delivered) FROM deliveries) - (SELECT SUM(made) FROM demand)",
           f"SELECT (SELECT SUM(delivered) FROM deliveries) - (SELECT SUM(made) FROM demand{where})")
    # one press made nothing in one month: its error share has no figure, never a zero
    got, why, _form = _ran(app, "SELECT press, SUM(ABS(made - planned)) * 100.0 / SUM(made) FROM demand WHERE MONTH(month) = 3 "
                                "AND YEAR(month) = 2024 GROUP BY press")
    assert got is not None and sorted(labels[0] for labels, _ in got) == ["p1", "p3"], (got, why)
    got, why, _form = _ran(app, wape + " WHERE press = 'p2' AND MONTH(month) = 3 AND YEAR(month) = 2024")
    assert got is None and why == "CALC-NO-BASE", (got, why)
    assert _hand(app, "SELECT COUNT(*) FROM demand WHERE made = 0")[0][1] == 4
