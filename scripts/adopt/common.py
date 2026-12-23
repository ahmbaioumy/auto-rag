"""Shared trial pieces: invented SQLite figures, the two example tools, the scripted stand-in for the model."""
import os, pathlib, sqlite3
HERE = pathlib.Path(__file__).resolve().parent
DB = pathlib.Path(os.environ.get("TRIAL_DB", HERE / "work" / "trial-data.sqlite"))

def init_db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB) as db:
        db.execute("create table if not exists daily(team text, handled integer, wait_seconds integer)")
        db.execute("delete from daily")
        db.executemany("insert into daily values(?,?,?)", [("North", 120, 48), ("South", 95, 62), ("East", 143, 39)])

def handled_by_team():
    with sqlite3.connect(DB) as db:
        rows = db.execute("select team, handled from daily order by team").fetchall()
    return "Handled contacts (invented): " + ", ".join(f"{t} {n}" for t, n in rows), ["team", "handled"], [dict(team=t, handled=n) for t, n in rows]

def average_wait():
    with sqlite3.connect(DB) as db:
        v = db.execute("select round(avg(wait_seconds)) from daily").fetchone()[0]
    return f"Average wait (invented): {int(v)} seconds", ["average_wait_seconds"], [dict(average_wait_seconds=int(v))]

TOOLS = {"handled_by_team": handled_by_team, "average_wait": average_wait}

def scripted_model(question):
    """Stand-in for the model: the same fixed choice every time. This trial tests the SCREEN and the LOOP, not the model."""
    return "average_wait" if "wait" in question.lower() else "handled_by_team"
