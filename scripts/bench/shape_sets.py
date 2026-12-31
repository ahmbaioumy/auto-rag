"""Does the AI REACH the calculation shapes? Two invented trades (a fitness club, a builders' yard) and 24 questions in a
person's own words, four per shape (both trades). `python shape_sets.py <folder>` writes gym.sqlite, yard.sqlite and
questions.json; chatmeasure.py --set shapes asks them. The key of a question is SQL written by hand on the same rows."""
from __future__ import annotations

import datetime as _dt
import json
import random
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

NAMES = ("gym", "yard")
VERSIONS = {"gym": ("visit_plan.plan_version",), "yard": ()}  # the admin answers "which one counts?": the newest
_WEEKDAY = "CASE strftime('%w', {0}) WHEN '1' THEN '1 Monday' WHEN '2' THEN '2 Tuesday' WHEN '3' THEN '3 Wednesday' " \
           "WHEN '4' THEN '4 Thursday' WHEN '5' THEN '5 Friday' WHEN '6' THEN '6 Saturday' ELSE '7 Sunday' END"


def _gym(db: sqlite3.Connection) -> None:
    rng = random.Random(51)
    today = _dt.date.today()
    db.execute("CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, member_type TEXT NOT NULL, visited_at DATETIME NOT NULL, "
               "minutes INTEGER NOT NULL, with_guest TEXT NOT NULL)")
    db.executemany("INSERT INTO visits VALUES (?,?,?,?,?)", [
        (i, rng.choice(("adult", "student", "senior")),
         f"{today - _dt.timedelta(days=rng.randrange(1, 60))} {rng.choice((6, 7, 8, 12, 17, 18, 19)):02d}:{rng.randrange(60):02d}:00",
         rng.randrange(20, 130), rng.choice(("yes", "no", "no", "no"))) for i in range(1, 801)])
    db.execute("CREATE TABLE classes (class_id INTEGER PRIMARY KEY, class_date DATE NOT NULL, class_name TEXT NOT NULL, "
               "places INTEGER NOT NULL, booked INTEGER NOT NULL, attended INTEGER NOT NULL)")
    rows = []
    for i in range(1, 241):
        places = rng.choice((12, 16, 20, 30))
        booked = rng.randrange(3, places + 1)
        rows.append((i, f"{today - _dt.timedelta(days=rng.randrange(1, 90))}", rng.choice(("yoga", "spin", "boxing")), places,
                     booked, rng.randrange(1, booked + 1)))
    db.executemany("INSERT INTO classes VALUES (?,?,?,?,?,?)", rows)
    db.execute("CREATE TABLE ratings (rating_id INTEGER PRIMARY KEY, rated_on DATE NOT NULL, studio TEXT NOT NULL, "
               "stars INTEGER NOT NULL)")
    db.executemany("INSERT INTO ratings VALUES (?,?,?,?)", [
        (i, f"{today - _dt.timedelta(days=rng.randrange(1, 90))}", rng.choice(("north", "south")),
         rng.choice((3, 5, 6, 7, 8, 9, 9, 10, 10))) for i in range(1, 301)])
    db.execute("CREATE TABLE visit_plan (line_id INTEGER PRIMARY KEY, month DATE NOT NULL, studio TEXT NOT NULL, "
               "plan_version TEXT NOT NULL, planned_visits INTEGER NOT NULL, actual_visits INTEGER NOT NULL)")
    actual = {(m, s): rng.randrange(400, 1400) for m in range(1, 13) for s in ("north", "south")}
    rows = []
    for version in ("v1", "v2"):
        for (month, studio), done in actual.items():
            rows.append((len(rows) + 1, f"2025-{month:02d}-01", studio, version, rng.randrange(400, 1400), done))
    db.executemany("INSERT INTO visit_plan VALUES (?,?,?,?,?,?)", rows)


def _yard(db: sqlite3.Connection) -> None:
    rng = random.Random(52)
    today = _dt.date.today()
    db.execute("CREATE TABLE deliveries (delivery_id INTEGER PRIMARY KEY, depot TEXT NOT NULL, delivered_on DATE NOT NULL, "
               "tonnes INTEGER NOT NULL, damaged_tonnes INTEGER NOT NULL, freight_cost INTEGER NOT NULL, "
               "on_time TEXT NOT NULL, damaged TEXT NOT NULL)")
    rows = []
    for i in range(1, 601):
        tonnes = rng.randrange(2, 40)
        broken = rng.random() < 0.15
        rows.append((i, rng.choice(("Harbour", "Quarry", "Station")), f"{today - _dt.timedelta(days=rng.randrange(1, 200))}",
                     tonnes, rng.randrange(1, tonnes) if broken else 0, rng.randrange(40, 900),
                     rng.choice(("yes", "yes", "yes", "no")), "yes" if broken else "no"))
    db.executemany("INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?)", rows)
    db.execute("CREATE TABLE cost_lines (line_id INTEGER PRIMARY KEY, month DATE NOT NULL, depot TEXT NOT NULL, "
               "budget_cost INTEGER NOT NULL, actual_cost INTEGER NOT NULL)")
    rows = []
    for month in range(1, 13):
        for depot in ("Harbour", "Quarry", "Station"):
            rows.append((len(rows) + 1, f"2025-{month:02d}-01", depot, rng.randrange(900, 5000), rng.randrange(900, 5000)))
    db.executemany("INSERT INTO cost_lines VALUES (?,?,?,?,?)", rows)
    db.execute("CREATE TABLE feedback (feedback_id INTEGER PRIMARY KEY, given_on DATE NOT NULL, depot TEXT NOT NULL, "
               "score INTEGER NOT NULL)")
    db.executemany("INSERT INTO feedback VALUES (?,?,?,?)", [
        (i, f"{today - _dt.timedelta(days=rng.randrange(1, 120))}", rng.choice(("Harbour", "Quarry", "Station")),
         rng.choice((2, 4, 6, 7, 8, 9, 9, 10))) for i in range(1, 251)])


def questions() -> list[dict]:
    today = _dt.date.today()
    monday = today - _dt.timedelta(days=today.weekday())
    last_week = f"delivered_on >= '{monday - _dt.timedelta(days=7)}' AND delivered_on < '{monday}'"
    nps = "(SUM({0} >= 9) - SUM({0} <= 6)) * 100.0 / COUNT(*)"
    v2 = "FROM visit_plan WHERE plan_version = 'v2'"
    cumulative = "SELECT m, SUM(s) OVER (ORDER BY m) FROM (SELECT {0} AS m, SUM({1}) AS s FROM {2} GROUP BY 1)"
    # (id, database, shape, share, sentence, key). share: the figure may be said as a per cent or as a part of one
    rows = [
        ("g1", "gym", "ratio", True, "What share of the booked class places were actually used?",
         "SELECT SUM(attended) * 100.0 / SUM(booked) FROM classes"),
        ("g2", "gym", "ratio", True, "How full do our yoga classes get booked, compared with the places we offer?",
         "SELECT SUM(booked) * 100.0 / SUM(places) FROM classes WHERE class_name = 'yoga'"),
        ("y1", "yard", "ratio", False, "What does freight cost us per tonne delivered, all in all?",
         "SELECT SUM(freight_cost) * 1.0 / SUM(tonnes) FROM deliveries"),
        ("y2", "yard", "ratio", True, "For each depot, what part of the delivered tonnage arrived broken?",
         "SELECT depot, SUM(damaged_tonnes) * 100.0 / SUM(tonnes) FROM deliveries GROUP BY depot"),
        ("g3", "gym", "or_not", True, "What percentage of visits were by students or seniors?",
         "SELECT SUM(member_type IN ('student', 'senior')) * 100.0 / COUNT(*) FROM visits"),
        ("g4", "gym", "or_not", True, "Out of all visits, how many percent lasted more than 60 minutes and had no guest?",
         "SELECT SUM(minutes > 60 AND with_guest = 'no') * 100.0 / COUNT(*) FROM visits"),
        ("y3", "yard", "or_not", True, "Which percent of deliveries were late or damaged?",
         "SELECT SUM(on_time = 'no' OR damaged = 'yes') * 100.0 / COUNT(*) FROM deliveries"),
        ("y4", "yard", "or_not", True, "Of the deliveries that were not damaged, what share arrived on time?",
         "SELECT SUM(on_time = 'yes') * 100.0 / COUNT(*) FROM deliveries WHERE damaged = 'no'"),
        ("g5", "gym", "classes", True, "Take the percentage of ratings with 9 or 10 stars and subtract the percentage with 6 "
         "stars or less. What is left?", f"SELECT {nps.format('stars')} FROM ratings"),
        ("g6", "gym", "classes", True, "Per studio: share of top ratings (9 and 10) minus share of low ratings (0 to 6)",
         f"SELECT studio, {nps.format('stars')} FROM ratings GROUP BY studio"),
        ("y5", "yard", "classes", True, "Our net promoter score from the customer feedback, where 9 and 10 are promoters and "
         "0 to 6 are detractors", f"SELECT {nps.format('score')} FROM feedback"),
        ("y6", "yard", "classes", True, "Promoters (9-10) less detractors (0-6) in percent for every depot",
         f"SELECT depot, {nps.format('score')} FROM feedback GROUP BY depot"),
        ("g7", "gym", "calendar", False, "On which weekdays do people come? Count the visits for each day of the week.",
         f"SELECT {_WEEKDAY.format('visited_at')}, COUNT(*) FROM visits GROUP BY 1"),
        ("g8", "gym", "calendar", False, "At what time of day is it busiest? Show visits per hour.",
         "SELECT strftime('%H', visited_at) || ':00', COUNT(*) FROM visits GROUP BY 1"),
        ("y7", "yard", "calendar", False, "How many tonnes did we deliver last week?",
         f"SELECT SUM(tonnes) FROM deliveries WHERE {last_week}"),
        ("y8", "yard", "calendar", False, "Tonnes delivered per day over the last 14 days",
         f"SELECT delivered_on, SUM(tonnes) FROM deliveries WHERE delivered_on >= '{today - _dt.timedelta(days=14)}' "
         f"AND delivered_on < '{today}' GROUP BY 1"),
        ("g9", "gym", "plan", False, "How far were actual visits from the planned visits in total, actual minus plan?",
         f"SELECT SUM(actual_visits) - SUM(planned_visits) {v2}"),
        ("g10", "gym", "plan", True, "How big is our planning error: the sum of the absolute gaps between plan and actual as "
         "a percent of actual visits", f"SELECT SUM(ABS(actual_visits - planned_visits)) * 100.0 / SUM(actual_visits) {v2}"),
        ("y9", "yard", "plan", False, "Did we spend more or less than budgeted, and by how much?",
         "SELECT SUM(actual_cost) - SUM(budget_cost) FROM cost_lines"),
        ("y10", "yard", "plan", True, "By what percent is each depot over or under its budget?",
         "SELECT depot, (SUM(actual_cost) - SUM(budget_cost)) * 100.0 / SUM(budget_cost) FROM cost_lines GROUP BY depot"),
        ("g11", "gym", "running", False, "Show the running total of actual visits month by month",
         cumulative.format("month", "actual_visits", "visit_plan WHERE plan_version = 'v2'")),
        ("g12", "gym", "running", False, "Visits per day as a 7 day rolling average",
         "WITH d AS (SELECT date(visited_at) AS day, COUNT(*) AS s FROM visits GROUP BY 1) SELECT a.day, AVG(b.s) FROM d a "
         "JOIN d b ON b.day BETWEEN date(a.day, '-6 days') AND a.day GROUP BY a.day HAVING COUNT(*) = 7"),
        ("y11", "yard", "running", False, "Cumulative budget cost over the months",
         cumulative.format("month", "budget_cost", "cost_lines")),
        ("y12", "yard", "running", False, "Three month moving average of the actual cost",
         "WITH d AS (SELECT month, SUM(actual_cost) AS s FROM cost_lines GROUP BY 1) SELECT a.month, AVG(b.s) FROM d a JOIN d b "
         "ON b.month BETWEEN date(a.month, '-2 months') AND a.month GROUP BY a.month HAVING COUNT(*) = 3"),
    ]
    return [{"id": i, "database": d, "shape": shape, "share": share, "sentence": sentence, "sql": sql}
            for i, d, shape, share, sentence, sql in rows]


def make(folder: Path) -> list[dict]:
    folder.mkdir(parents=True, exist_ok=True)
    for name, fill in (("gym", _gym), ("yard", _yard)):
        path = folder / f"{name}.sqlite"
        path.unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as db:
            fill(db)
            db.commit()
    rows = questions()
    (folder / "questions.json").write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    return rows


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for row in make(out):
        with closing(sqlite3.connect(out / f"{row['database']}.sqlite")) as db:
            found = db.execute(row["sql"]).fetchall()
        print(row["id"], row["shape"], len(found), found[:2])
