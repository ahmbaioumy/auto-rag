"""TEST: the approved map of the invented month tables, written by hand, and the 40 questions asked of the one table."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from autorag.tests.topic_support import Hand, copy_sqlite, lookup
from scripts.coredata import make_data

NAME = "calls"
PRIVATE = make_data.PRIVATE_COLUMN
_PLAIN = ("call_id", "caller_id", "queue_id", "agent_id", "resolved", "survey_score", "hold_seconds",
          "post_call_work_seconds")
_WAIT = ("wait_seconds", "queue_delay_seconds", "hold_before_answer_s", "wait_minutes")
_WORDS = {"voice": "voice", "chat": "chat", "callback": "callback"}
_LETTERS = {"V": "voice", "C": "chat", "B": "callback"}
_OLD_PRIORITY = {"N": "normal", "P": "priority"}
_NEW_PRIORITY = {"N": "normal", "H": "priority", "P": "overflow"}


def next_month(day: dt.date) -> dt.date:
    return dt.date(day.year + day.month // 12, day.month % 12 + 1, 1)


def sources(folder: Path, size: int) -> dict[str, Path]:
    built = make_data.build(folder, calls_per_month=size)
    return {o["database"]: Path(o["sqlite"]) for o in built["outputs"]}


def copy(folder: Path, size: int) -> tuple[Path, dict]:
    databases = sources(folder / "sources", size)
    target = folder / "copy.sqlite"
    return target, copy_sqlite(databases, target, private=frozenset({PRIVATE}))


def approved(found: dict, *, wait_factor: str = "60", priority=None, repeat: str = "collapse_equal_same_identity",
             correction: bool = True, leave_out: str = "", **changes):
    """The right map; the other arguments write the mistakes a proof must catch."""
    hand = Hand(found)
    for key in ("call_id", "caller_id", "queue_id", "agent_id", "channel", "service_class"):
        hand.column(key, "text")
    hand.column("call_date", "date")
    for key, unit in (("wait_seconds", "seconds"), ("talk_seconds", "seconds"), ("resolved", None), ("survey_score", "points"),
                      ("hold_seconds", "seconds"), ("post_call_work_seconds", "seconds"), ("version_mark", None)):
        hand.column(key, "int", unit=unit)
    databases = sorted({database for database, _table in found})
    for database in databases:
        year = int(database.rsplit("_", 1)[1])
        for month in range(1, 13):
            first = dt.date(year, month, 1)
            table = f"calls_{year}_{month:02d}"
            if table == leave_out:
                continue
            key = f"{year}-{month:02d}"
            held = found.get((database, table), ("", {}))[1]
            parts = {name: (name, "1", None) for name in _PLAIN if name in held}
            parts["call_date"] = ("call_date", "1", None)
            parts["talk_seconds"] = ("talk_seconds", "1", None)
            for name in _WAIT:
                if name in held:
                    parts["wait_seconds"] = (name, wait_factor if name == "wait_minutes" else "1", None)
            parts["channel"] = ("channel", "1", _LETTERS if key >= "2024-10" else _WORDS)
            parts["service_class"] = ("priority_code", "1",
                                      priority or (_NEW_PRIORITY if key >= "2024-07" else _OLD_PRIORITY))
            if "delivery_version" in held:
                parts["version_mark"] = ("delivery_version", "1", {"corrected": "1"})
            hand.member(database, table, first, next_month(first), parts,
                        recorded=dt.date(2025, 12, 21) if key == "2025-12" else None)
        hand.member(database, "calls_cumulative_snapshot", dt.date(year, 1, 1), dt.date(year + 1, 1, 1), {}, state="excluded")
    compared = tuple(c.id for c in hand.columns if c.id != "version_mark")
    lookups = (lookup(found, "queue_id", "queue_name", "queue_directory", "queue_id", "queue_name", databases),
               lookup(found, "agent_id", "team_name", "agent_roster", "agent_id", "team_name", databases))
    return hand.approved(name=NAME, date="call_date", identity=("call_id",), namespace="group", compared=compared,
                         marker=("version_mark",) if correction else (), repeat=repeat, lookups=lookups, **changes)


# ---- the questions ------------------------------------------------------------------------------------------------------

def day(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def span(first: str, last: str) -> tuple[dt.date, dt.date]:
    """Whole months "YYYY-MM" .. "YYYY-MM" as a half-open day interval."""
    return day(first + "-01"), next_month(day(last + "-01"))


def one_day(text: str) -> tuple[dt.date, dt.date]:
    return day(text), day(text) + dt.timedelta(1)


ALL = span("2024-01", "2025-11")
Y24, Y25 = span("2024-01", "2024-12"), span("2025-01", "2025-12")


def months(period: tuple[dt.date, dt.date]) -> list[tuple[int, int]]:
    out, current = [], period[0]
    while current < period[1]:
        out.append((current.year, current.month))
        current = next_month(current)
    return out


# question id -> (periods, columns it reads, code meanings it asks for)
NEEDS = {
    "day_a": ([one_day("2024-01-15")], (), ()), "day_b": ([one_day("2024-10-21")], (), ()),
    "day_c": ([one_day("2025-03-08")], (), ()),
    "day_compare": ([one_day("2024-05-03"), one_day("2025-05-03")], (), ()),
    "calls_complete": ([ALL], (), ()), "calls_2024": ([Y24], (), ()), "calls_2025": ([Y25], (), ()),
    "calls_dec_2025": ([span("2025-12", "2025-12")], (), ()), "calls_jan_2026": ([span("2026-01", "2026-01")], (), ()),
    "wait_2025": ([span("2025-01", "2025-11")], ("wait_seconds",), ()),
    "wait_h1_2024": ([span("2024-01", "2024-06")], ("wait_seconds",), ()),
    "wait_total_all": ([ALL], ("wait_seconds",), ()), "wait_jul_2024": ([span("2024-07", "2024-07")], ("wait_seconds",), ()),
    "wait_avg_since_aug": ([span("2024-08", "2025-11")], ("wait_seconds",), ()),
    "wait_avg_may_2025": ([span("2025-05", "2025-05")], ("wait_seconds",), ()),
    "wait_may_2024": ([span("2024-05", "2024-05")], ("wait_seconds",), ()),
    "talk_avg_q1": ([span("2024-01", "2024-03")], ("talk_seconds",), ()), "talk_avg_all": ([ALL], ("talk_seconds",), ()),
    "callers_all": ([ALL], ("caller_id",), ()), "resolved_share": ([ALL], ("resolved",), ()),
    "top_months": ([ALL], (), ()), "jan_feb_2024": ([span("2024-01", "2024-02")], (), ()),
    "talk_march": ([span("2024-03", "2024-03"), span("2025-03", "2025-03")], ("talk_seconds",), ()),
    "priority_2024": ([Y24], ("service_class",), (("service_class", "priority"),)),
    "priority_later": ([span("2024-07", "2025-11")], ("service_class",), (("service_class", "priority"),)),
    "overflow_h2": ([span("2024-07", "2024-12")], ("service_class",), (("service_class", "overflow"),)),
    "overflow_h1": ([span("2024-01", "2024-06")], ("service_class",), (("service_class", "overflow"),)),
    "queue_billing": ([Y24], ("queue_name",), ()), "queue_top": ([Y24], ("queue_name",), ()),
    "queue_wait": ([span("2025-01", "2025-06")], ("queue_name", "wait_seconds"), ()),
    "team_amber": ([Y24], ("team_name",), ()),
    "team_best": ([span("2025-01", "2025-11")], ("team_name", "resolved"), ()),
    "orders_q1": ([span("2024-01", "2024-03"), span("2025-01", "2025-03")], ("queue_name",), ()),
    "voice_all": ([ALL], ("channel",), ()), "callback_share": ([Y24], ("channel",), ()),
    "survey_2025": ([span("2025-01", "2025-11")], ("survey_score",), ()), "survey_2024": ([Y24], ("survey_score",), ()),
    "post_work": ([span("2024-04", "2025-11")], ("post_call_work_seconds",), ()),
    "post_work_2024": ([Y24], ("post_call_work_seconds",), ()),
    "private_number": ([ALL], (PRIVATE,), ()),
}


def by_sql(name: str, ask) -> object:
    """The same answer by plain SQL on the one table. `ask(sql, *values)` returns the rows."""
    periods = NEEDS[name][0]

    def one(select: str, period=None, where: str = "", *values) -> object:
        first, after = period or periods[0]
        return ask(f"SELECT {select} FROM calls WHERE call_date>=? AND call_date<?{where}", first.isoformat(),
                   after.isoformat(), *values)[0][0]

    def pair(a, b) -> dict:
        return {"first": a, "second": b, "difference": b - a}

    if name in ("day_a", "day_b", "day_c", "calls_complete", "calls_2024"):
        return one("COUNT(*)")
    if name == "day_compare":
        return pair(one("COUNT(*)", periods[0]), one("COUNT(*)", periods[1]))
    if name in ("wait_2025", "wait_h1_2024", "wait_may_2024"):
        return one("SUM(wait_seconds)")
    if name in ("wait_avg_since_aug", "wait_avg_may_2025"):
        return one("AVG(wait_seconds)")
    if name in ("talk_avg_q1", "talk_avg_all"):
        return one("AVG(talk_seconds)")
    if name == "callers_all":
        return one("COUNT(DISTINCT caller_id)")
    if name == "resolved_share":
        return one("AVG(resolved)")
    if name == "top_months":
        rows = ask("SELECT substr(call_date,1,7) m,COUNT(*) n FROM calls WHERE call_date<? GROUP BY m ORDER BY n DESC LIMIT 5",
                   ALL[1].isoformat())
        return [{"month": m, "calls": n} for m, n in rows]
    if name == "jan_feb_2024":
        return pair(one("COUNT(*)", span("2024-01", "2024-01")), one("COUNT(*)", span("2024-02", "2024-02")))
    if name == "talk_march":
        return pair(one("AVG(talk_seconds)", periods[0]), one("AVG(talk_seconds)", periods[1]))
    if name.startswith(("priority_", "overflow_")):
        return one("COUNT(*)", None, " AND service_class=?", NEEDS[name][2][0][1])
    if name == "queue_billing":
        return one("COUNT(*)", None, " AND queue_name=?", "Billing")
    if name in ("queue_top", "team_best"):
        column, value = ("queue_name", "COUNT(*)") if name == "queue_top" else ("team_name", "AVG(resolved)")
        first, after = periods[0]
        label, figure = ask(f"SELECT {column},{value} v FROM calls WHERE call_date>=? AND call_date<? GROUP BY {column} "
                            "ORDER BY v DESC LIMIT 1", first.isoformat(), after.isoformat())[0]
        return {"name": label, "calls" if name == "queue_top" else "share": figure}
    if name == "queue_wait":
        return one("AVG(wait_seconds)", None, " AND queue_name=?", "Technical Help")
    if name == "team_amber":
        return one("COUNT(*)", None, " AND team_name=?", "Team Amber")
    if name == "orders_q1":
        return pair(one("COUNT(*)", periods[0], " AND queue_name=?", "Orders"),
                    one("COUNT(*)", periods[1], " AND queue_name=?", "Orders"))
    if name == "voice_all":
        return one("COUNT(*)", None, " AND channel=?", "voice")
    if name == "callback_share":
        return one("COUNT(*)", None, " AND channel=?", "callback") / one("COUNT(*)")
    if name == "survey_2025":
        return one("AVG(survey_score)")
    if name == "post_work":
        return one("SUM(post_call_work_seconds)")
    raise KeyError(name)


class Engine:
    """The app's AnswerEngine on the one table. A range is asked month by month and the parts are added up here, because a
    plan holds one year or one month."""

    def __init__(self, calculate):
        self.calculate = calculate  # plan -> number

    def plan(self, operation: str, column: str, year: int, month: int = 0, filters=()) -> float:
        return float(self.calculate({"operation": operation, "column": column, "year": year, "month": month, "split": [],
                                     "top": 0, "filters": [{"column": f"calls.{c}", "value": v} for c, v in filters]}))

    def total(self, operation: str, column: str, period, filters=()) -> float:
        whole = months(period)
        if len(whole) == 12 and whole[0][1] == 1:
            return self.plan(operation, column, whole[0][0], 0, filters)
        return sum(self.plan(operation, column, year, month, filters) for year, month in whole)

    def answer(self, name: str) -> object:
        """None = the engine's plan form cannot express this question."""
        periods = NEEDS[name][0]

        def rows(period=None, *filters) -> int:
            return int(self.total("rows", "calls", period or periods[0], filters))

        def added(column: str, period=None, *filters) -> float:
            return self.total("sum", f"calls.{column}", period or periods[0], filters)

        def pair(a, b) -> dict:
            return {"first": a, "second": b, "difference": b - a}

        if name in ("calls_complete", "calls_2024"):
            return rows()
        if name in ("wait_2025", "wait_h1_2024", "wait_may_2024"):
            return added("wait_seconds")
        if name in ("wait_avg_since_aug", "wait_avg_may_2025"):
            return added("wait_seconds") / rows()
        if name in ("talk_avg_q1", "talk_avg_all"):
            return added("talk_seconds") / rows()
        if name == "resolved_share":
            return added("resolved") / rows()
        if name == "top_months":
            found = sorted(((self.plan("rows", "calls", y, m), f"{y}-{m:02d}") for y, m in months(ALL)), reverse=True)[:5]
            return [{"month": m, "calls": int(n)} for n, m in found]
        if name == "jan_feb_2024":
            return pair(rows(span("2024-01", "2024-01")), rows(span("2024-02", "2024-02")))
        if name == "talk_march":
            return pair(*(added("talk_seconds", p) / rows(p) for p in periods))
        if name.startswith(("priority_", "overflow_")):
            return rows(None, ("service_class", NEEDS[name][2][0][1]))
        if name == "queue_billing":
            return rows(None, ("queue_name", "Billing"))
        if name == "queue_top":
            figures = {q: rows(None, ("queue_name", q)) for q in make_data.QUEUES.values()}
            best = max(figures, key=figures.get)
            return {"name": best, "calls": figures[best]}
        if name == "queue_wait":
            chosen = ("queue_name", "Technical Help")
            return added("wait_seconds", None, chosen) / rows(None, chosen)
        if name == "team_amber":
            return rows(None, ("team_name", "Team Amber"))
        if name == "team_best":
            shares = {t: added("resolved", None, ("team_name", t)) / rows(None, ("team_name", t))
                      for t in make_data.TEAM_NAMES}
            best = max(shares, key=shares.get)
            return {"name": best, "share": shares[best]}
        if name == "orders_q1":
            return pair(*(rows(p, ("queue_name", "Orders")) for p in periods))
        if name == "voice_all":
            return rows(None, ("channel", "voice"))
        if name == "callback_share":
            return rows(None, ("channel", "callback")) / rows()
        if name == "post_work":
            return added("post_call_work_seconds")
        return None
