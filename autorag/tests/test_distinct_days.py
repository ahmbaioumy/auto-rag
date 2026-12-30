""""How many different" over many days is asked of the index that holds the values, for any table and column name."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing

from sqlglot import exp

from autorag.engine import metric_guards as mg
from autorag.engine.execution_map import Readiness, check_period


def _decision(first: dt.date, after: dt.date):
    plan = exp.select(exp.Count(this=exp.Distinct(expressions=[exp.column("parcel")])).as_("v")).from_("sent").where(
        exp.and_(exp.GTE(this=exp.column("shipped"), expression=mg._day(first)),
                 exp.LT(this=exp.column("shipped"), expression=mg._day(after))))
    return mg.Decision(allowed=True, plan=plan)


def test_a_long_range_uses_the_value_index_and_counts_the_same():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sent (shipped DATE, parcel TEXT, weight INTEGER, note TEXT)")
        days = [(dt.date(2025, 1, 1) + dt.timedelta(n % 400)).isoformat() for n in range(4000)]
        db.executemany("INSERT INTO sent(shipped,parcel) VALUES(?,?)", [(day, f"p{n % 700}") for n, day in enumerate(days)])
        db.execute("CREATE INDEX sent_period ON sent(shipped)")
        db.execute("CREATE INDEX sent_d0 ON sent(parcel, shipped)")
        long = _decision(dt.date(2025, 1, 1), dt.date(2025, 12, 1))
        short = _decision(dt.date(2025, 3, 1), dt.date(2025, 4, 1))
        how = lambda sql: " ".join(row[-1] for row in db.execute("EXPLAIN QUERY PLAN " + sql))
        assert "sent_d0" in how(long.sql("sqlite")) and "sent_period" in how(short.sql("sqlite"))
        assert db.execute(long.sql("sqlite")).fetchone() == db.execute(long.plan.sql("sqlite")).fetchone()
        assert "COALESCE" not in long.plan.sql("sqlite")  # the certified plan stays as it was


def test_a_column_missing_for_months_in_a_row_is_said_once():
    months = [dt.date(2024, month, 1) for month in range(1, 6)]
    ready = Readiness("day", {"day": "day", "x": "x"}, proven={"day": [(months[0], months[4])]})
    for start, end in ((0, 1), (1, 2), (3, 4)):
        ready.block("x", (months[start], months[end]), "column_absent", f"from {months[start]}")
    found = check_period(ready, ("x",), months[0], months[4])
    assert found.reasons == ("from 2024-01-01", "from 2024-04-01")
