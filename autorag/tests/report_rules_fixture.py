"""An invented call list and an invented report workbook with macros: for the named test and the walk."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from pathlib import Path

from autorag.tests import rule_project_files as made

QUEUES = ("Billing", "Delivery", "Returns")
AGENTS = ("Amal Haddad", "Ben Carter", "Chen Wei", "Dina Farouk", "Erik Berg", "Farah Nasser", "Gina Rossi",
          "Hugo Martin", "Ivy Novak", "Jonas Weber", "Karim Saleh", "Lena Fischer")
BOOK = "service report.xlsm"


def rows() -> list[tuple]:
    found = []
    for number in range(1, 901):
        day = dt.date(2025, 1, 1) + dt.timedelta(days=number % 90)
        answered = 0 if number % 7 == 0 else 1
        found.append((number, QUEUES[number % 3], (number * 13) % 61, answered, 60 + (number * 7) % 300 if answered else 0,
                      day.isoformat(), AGENTS[number % len(AGENTS)]))
    return found


def database(path: Path) -> Path:
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Calls (CallId INTEGER PRIMARY KEY, QueueName TEXT NOT NULL, WaitSeconds INTEGER NOT NULL, "
                   "IsAnswered INTEGER NOT NULL, TalkSeconds INTEGER NOT NULL, CallDate DATE NOT NULL, AgentName TEXT NOT NULL)")
        db.executemany("INSERT INTO Calls VALUES (?,?,?,?,?,?,?)", rows())
        db.commit()
    return path


def _macro(name: str, sheet: str, query: str) -> str:
    pieces = [query[i:i + 80] for i in range(0, len(query), 80)]
    lines = [f"Sub {name}()", "    Dim sql As String", f'    sql = "{pieces[0]}"']
    lines += [f'    sql = sql & "{piece}"' for piece in pieces[1:]]
    lines += ["    Set rs = cn.Execute(sql)", f'    Sheets("{sheet}").Range("A2").CopyFromRecordset rs', "End Sub", ""]
    return "\n".join(lines)


def workbook() -> bytes:
    from openpyxl import Workbook

    queries = {
        "Volume": "SELECT QueueName, COUNT(*) AS CallsOffered FROM Calls GROUP BY QueueName",
        "Answering": "SELECT SUM(CASE WHEN IsAnswered = 1 THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS AnswerRate FROM Calls",
    }
    modules = {
        "Daily": "".join(_macro("Load" + sheet, sheet, text) for sheet, text in queries.items()),
        "ForManagers": _macro("SpeedForManagers", "Speed",
                              "SELECT COUNT(CASE WHEN WaitSeconds <= 20 THEN 1 END) AS AnsweredFast FROM Calls"),
        "ForClient": _macro("SpeedForClient", "Speed",
                            "SELECT COUNT(CASE WHEN WaitSeconds <= 30 THEN 1 END) AS AnsweredFast FROM Calls"),
        "Ranking": _macro("BusiestFirst", "Rank",
                          "SELECT QueueName, RANK() OVER (ORDER BY COUNT(*) DESC) AS QueuePlace FROM Calls "
                          "GROUP BY QueueName"),
    }
    data = rows()
    book = Workbook()
    sheet = book.active
    sheet.title = "Volume"
    sheet.append(["QueueName", "CallsOffered"])
    for queue in QUEUES:
        sheet.append([queue, sum(1 for r in data if r[1] == queue)])
    share = book.create_sheet("Answering")
    share.append(["AnswerRate"])
    share.append([sum(r[3] for r in data) / len(data) - 0.02])  # changed by hand: the two numbers differ
    share["A2"].number_format = "0.0%"
    return made.xlsm(made.vba_project(modules), book)
