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


PLANTED = "planted errors.xlsx"
TALK = sum(row[4] for row in rows())


def with_saved(content: bytes, values: dict[int, dict[str, object]]) -> bytes:
    """The workbook as a spreadsheet program saves it: beside each formula the figure it showed. {sheet number: cells}."""
    from io import BytesIO
    from xml.etree import ElementTree
    from zipfile import ZIP_DEFLATED, ZipFile

    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ElementTree.register_namespace("", main)
    out = BytesIO()
    with ZipFile(BytesIO(content)) as source, ZipFile(out, "w", ZIP_DEFLATED) as target:
        for item in source.infolist():
            payload = source.read(item.filename)
            for number, cells in values.items():
                if item.filename != f"xl/worksheets/sheet{number}.xml":
                    continue
                root = ElementTree.fromstring(payload)
                for node in root.iter(f"{{{main}}}c"):
                    if node.get("r") in cells:
                        value = node.find(f"{{{main}}}v")
                        if value is None:
                            value = ElementTree.SubElement(node, f"{{{main}}}v")
                        value.text = str(cells[node.get("r")])
                payload = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
            target.writestr(item, payload)
    return out.getvalue()


def planted_workbook() -> bytes:
    """The call list with six planted errors, 200 equal formulas and one right figure."""
    from io import BytesIO

    from openpyxl import Workbook

    data = rows()
    last = len(data) + 1
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet.append(["CallId", "QueueName", "WaitSeconds", "IsAnswered", "TalkSeconds", "CallDate", "AgentName"])
    for row in data:
        sheet.append(list(row))
    sheet.cell(last + 1, 1, "Total")
    sheet.cell(last + 1, 5, f"=SUM(E2:E{last})")
    summary = book.create_sheet("Summary")
    saved: dict[str, object] = {}
    for at, (label, formula, figure) in enumerate((
            ("overall talk time", f"=SUM(Data!E2:E{last})", TALK),
            ("talk time first part", "=SUM(Data!E2:E800)", sum(r[4] for r in data[:799])),
            ("quick calls", f'=COUNTIFS(Data!C2:C{last},"<=25")', sum(r[2] <= 20 for r in data)),
            ("talk with total", f"=SUM(Data!E2:E{last + 1})", TALK),
            ("caller talk time", f"=SUM(Data!C2:C{last})", TALK),
            ("waiting seconds", f"=SUM(Data!C2:C{last})", sum(r[2] for r in data) - 500),
            ("talk entries", f"=COUNT(Data!E2:E{last})", 850)), 1):
        summary.cell(2 * at, 1, label)
        summary.cell(2 * at, 2, formula)
        saved[f"B{2 * at}"] = figure
    block = book.create_sheet("Block")
    repeated: dict[str, object] = {}
    for number in range(2, 202):
        queue = QUEUES[number % 3]
        block.cell(number, 1, queue)
        block.cell(number, 2, f"=COUNTIF(Data!$B$2:$B${last},A{number})")
        repeated[f"B{number}"] = sum(r[1] == queue for r in data)
    typed = book.create_sheet("Typed")
    for number in (2, 4):
        typed.cell(number, 2, f"=SUM(Data!$E$2:$E${last})")
    typed.cell(3, 2, 9)
    stream = BytesIO()
    book.save(stream)
    return with_saved(stream.getvalue(), {1: {f"E{last + 1}": TALK}, 2: saved, 3: repeated,
                                          4: {"B2": TALK, "B4": TALK}})
