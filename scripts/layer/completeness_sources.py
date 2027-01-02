"""Small invented sources for the completeness measurement: a contact centre, a shop and a repair workshop.

Every name and figure is invented. Nothing here is read by the app's own code."""
from __future__ import annotations

import datetime as dt
import re
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

QUEUES = (("BIL", "Billing"), ("DEL", "Delivery"), ("RET", "Returns"), ("TEC", "Technical help"))
CHANNELS = ("voice", "chat", "callback", "email")
STATUSES = ("A", "B", "T")  # answered, abandoned, transferred

DDL = """
CREATE TABLE queue (queue_id INTEGER PRIMARY KEY, queue_code TEXT NOT NULL UNIQUE, queue_name TEXT NOT NULL);
CREATE TABLE agent (agent_id INTEGER PRIMARY KEY, team_code TEXT NOT NULL, hired_on DATE NOT NULL);
CREATE TABLE call (call_id INTEGER PRIMARY KEY, call_date DATE NOT NULL, queue_id INTEGER NOT NULL REFERENCES queue(queue_id),
    agent_id INTEGER REFERENCES agent(agent_id), channel TEXT NOT NULL, status_code TEXT NOT NULL, wait_seconds INTEGER NOT NULL,
    talk_seconds INTEGER NOT NULL, call_cost DECIMAL(10,2) NOT NULL, remark TEXT,
    total_seconds INTEGER GENERATED ALWAYS AS (wait_seconds + talk_seconds) STORED);
CREATE TABLE queue_target (queue_code TEXT NOT NULL REFERENCES queue(queue_code), target_month TEXT NOT NULL,
    target_percent REAL NOT NULL, approved_note TEXT, PRIMARY KEY (queue_code, target_month));
CREATE TABLE holiday (holiday_date DATE PRIMARY KEY, holiday_title TEXT);
CREATE INDEX ix_call_date ON call(call_date);
CREATE VIEW v_answered_calls AS SELECT queue_id, COUNT(*) AS answered FROM call WHERE status_code = 'A' GROUP BY queue_id;
CREATE TRIGGER tr_call_cost AFTER INSERT ON call WHEN NEW.call_cost < 0 BEGIN UPDATE call SET call_cost = 0 WHERE call_id = NEW.call_id; END;
"""


def contact_database(path: Path) -> Path:
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.executescript(DDL)
        db.executemany("INSERT INTO queue VALUES (?,?,?)", [(i, code, name) for i, (code, name) in enumerate(QUEUES, 1)])
        db.executemany("INSERT INTO agent VALUES (?,?,?)",
                       [(i, f"T{i % 3 + 1}", f"2023-0{i % 8 + 1}-15") for i in range(1, 13)])
        rows = []
        for n in range(1, 601):
            day = dt.date(2025, 1, 1) + dt.timedelta(days=n % 180)
            rows.append((n, day.isoformat(), n % 4 + 1, n % 12 + 1, CHANNELS[(n // 3) % 4], STATUSES[(n // 5) % 3],
                         (n * 13) % 91, 30 + (n * 7) % 400, round(0.5 + (n % 37) * 0.25, 2),
                         "Caller asked about the parcel." if n % 50 == 0 else None))
        db.executemany("INSERT INTO call (call_id,call_date,queue_id,agent_id,channel,status_code,wait_seconds,"
                       "talk_seconds,call_cost,remark) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        db.executemany("INSERT INTO queue_target VALUES (?,?,?,?)",
                       [(code, f"2025-{m:02d}", 80.0 + m / 2, None) for code, _name in QUEUES for m in range(1, 7)])
        db.commit()
    return path


# what a SQL Server database holds beside the tables of the file above
SERVER_OBJECTS = (
    "ALTER TABLE queue ALTER COLUMN queue_code nvarchar(450) NOT NULL",
    "ALTER TABLE queue ADD CONSTRAINT uq_queue_code UNIQUE (queue_code)",
    "ALTER TABLE queue_target ADD CONSTRAINT fk_target_queue FOREIGN KEY (queue_code) REFERENCES queue(queue_code)",
    "CREATE VIEW v_answered_calls AS SELECT queue_id, COUNT(*) AS answered FROM call WHERE status_code = 'A' GROUP BY queue_id",
    "CREATE PROCEDURE p_calls_of_queue @queue int AS SELECT COUNT(*) AS calls_of_queue FROM call WHERE queue_id = @queue",
    "CREATE FUNCTION f_minutes (@seconds int) RETURNS decimal(10,2) AS BEGIN RETURN @seconds / 60.0 END",
    "ALTER TABLE call ADD total_seconds AS (wait_seconds + talk_seconds)",
    "EXEC sp_addextendedproperty 'MS_Description', 'One line for every call that reached a queue.', 'SCHEMA', 'dbo', "
    "'TABLE', 'call'",
    "EXEC sp_addextendedproperty 'MS_Description', 'Seconds the caller waited before an answer.', 'SCHEMA', 'dbo', "
    "'TABLE', 'call', 'COLUMN', 'wait_seconds'",
)


def shop_workbook(path: Path) -> Path:
    from openpyxl import Workbook, load_workbook
    from openpyxl.comments import Comment

    book = Workbook()
    sales = book.active
    sales.title = "Sales"
    sales.append(["Shop sales of the first half year, net of returns"])
    sales.append(["Sale No", "Sale Date", "Product", "Units", "Unit Price", "Line Total"])
    for n in range(1, 41):
        row = n + 2
        sales.append([n, dt.date(2025, n % 6 + 1, n % 27 + 1), ("Kettle", "Toaster", "Blender", "Iron")[n % 4],
                      n % 5 + 1, 10 + n % 7, f"=D{row}*E{row}"])
    sales.append(["Total", None, None, "=SUM(D3:D42)", None, None])
    sales["D2"].comment = Comment("Units handed over to the buyer.", "shop")
    stock = book.create_sheet("Stock")
    stock.append(["Product", "Shelf", "In Stock"])
    for at, product in enumerate(("Kettle", "Toaster", "Blender", "Iron"), 1):
        stock.append([product, f"S{at}", 5 * at])
    hidden = book.create_sheet("OldPrices")
    hidden.append(["Product", "Old Price"])
    hidden.append(["Kettle", 9])
    hidden.sheet_state = "hidden"
    book.save(path)
    keep_results(path, {"Sales": {**{f"F{n + 2}": (n % 5 + 1) * (10 + n % 7) for n in range(1, 41)},
                                  "D43": sum(n % 5 + 1 for n in range(1, 41))}})
    formulas = load_workbook(path, data_only=False, read_only=True)
    try:
        sales = formulas["Sales"]
        header = next(row[0].row for row in sales.iter_rows()
                      if any(cell.value == "Sale No" for cell in row))
        total = sales.max_row
        data_rows = range(header + 1, total)
        assert all(sales[f"F{row}"].value == f"=D{row}*E{row}" for row in data_rows)
        assert sales[f"D{total}"].value == f"=SUM(D{header + 1}:D{total - 1})"
    finally:
        formulas.close()
    return path


def keep_results(path: Path, results: dict[str, dict[str, float]]) -> None:
    """Write beside each formula the figure a spreadsheet program would have saved (openpyxl writes the formula only)."""
    from openpyxl import load_workbook

    names = load_workbook(path, read_only=True).sheetnames
    with zipfile.ZipFile(path) as book:
        parts = {name: book.read(name) for name in book.namelist()}
    for sheet, cells in results.items():
        part = f"xl/worksheets/sheet{names.index(sheet) + 1}.xml"
        text = parts[part].decode("utf-8")
        for cell, figure in cells.items():
            text, done = re.subn(rf'(<c r="{cell}"[^>]*><f>[^<]*</f>)(<v\s*/>|<v></v>)', rf"\g<1><v>{figure}</v>", text)
            assert done == 1, cell
        parts[part] = text.encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        for name, content in parts.items():
            book.writestr(name, content)


def shop_csv(path: Path) -> Path:
    lines = ["visit_no,visit_date,store_code,basket_value,paid_by"]
    for n in range(1, 61):
        lines.append(f"{n},2025-{n % 6 + 1:02d}-{n % 27 + 1:02d},ST{n % 3 + 1},{12 + n % 40}.50,{('card', 'cash')[n % 2]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


PARTS = (("Part", "Price", "Stock"), *((f"Part type {chr(65 + n)}", str(20 + n * 7), str(3 + n * 11)) for n in range(22)))
PDF_PAGES = (
    ("Repair workshop handbook", "The warranty period of the cobalt pump is 18 months."),
    ("Service intervals", "The service interval of the amber valve is 400 operating hours."),
    ("Storage rules", "The storage temperature of the copper seal must stay below 30 degrees."),
)
PDF_HEADINGS = ("Warranty", "Service", "Storage")


def repair_pdf(path: Path) -> Path:
    """Three pages of sentences, a fourth with one table, bookmarks on the first page."""
    from autorag.tests.fixtures.g6 import builders

    streams = ["".join(f"BT /F1 12 Tf 72 {720 - 40 * at} Td ({line}) Tj ET\n" for at, line in enumerate(page))
               for page in PDF_PAGES]
    streams.append("".join(f"BT /F1 12 Tf {x} {700 - 24 * line} Td ({cell}) Tj ET\n"
                           for line, row in enumerate(PARTS) for x, cell in zip((72, 260, 430), row)))
    builders.make_pdf_streams(path, streams=streams, headings=PDF_HEADINGS)
    return path


SCAN_LINES = ("Repair workshop monthly sheet", "All work was checked on the last day of the month.")
SCAN_TABLE = (("Bench", "Repairs", "Hours"), *((f"Bench {n}", str(30 + n * 3), str(150 + n * 7)) for n in range(1, 10)))


def scanned_pdf(path: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    picture = Image.new("L", (1700, 1300), 255)
    draw = ImageDraw.Draw(picture)
    font = ImageFont.truetype("arial.ttf", 40)
    for at, line in enumerate(SCAN_LINES):
        draw.text((120, 100 + 80 * at), line, fill=0, font=font)
    for line, row in enumerate(SCAN_TABLE):
        for x, cell in zip((120, 620, 1120), row):
            draw.text((x, 360 + 80 * line), cell, fill=0, font=font)
    picture.save(path, resolution=200)
    return path


def word_file(path: Path) -> Path:
    import docx

    document = docx.Document()
    document.add_heading("Returns policy", level=1)
    document.add_paragraph("A buyer may return a kettle within 30 days with the receipt.")
    document.add_heading("Refunds", level=2)
    document.add_paragraph("The refund is paid to the same card within five working days.")
    table = document.add_table(rows=3, cols=2)
    for at, row in enumerate((("Product", "Days"), ("Kettle", "30"), ("Iron", "14"))):
        for cell, text in zip(table.rows[at].cells, row):
            cell.text = text
    document.save(path)
    return path


def text_file(path: Path) -> Path:
    path.write_text("# Opening hours\n\nThe contact centre answers from 8 to 20 on working days.\n\n"
                    "## Holidays\n\nOn public holidays only the technical queue is open.\n", encoding="utf-8")
    return path


WEB_PAGE = ("<html><head><title>Workshop prices</title></head><body><h1>Workshop prices</h1>"
            "<p>The amber warranty lasts twenty four months for every cobalt pump.</p><h2>Prices</h2>"
            "<table><caption>repair_price</caption><tr><th>job_code</th><th>hours</th><th>price</th></tr>"
            + "".join(f"<tr><td>J{n:02d}</td><td>{n % 4 + 1}</td><td>{40 + n * 3}</td></tr>" for n in range(1, 21))
            + "</table><h2>Terms</h2><p>Spare filters are ordered from the Lisbon depot.</p></body></html>")

SQL_FILE = """-- calls offered and answered
SELECT QueueName, COUNT(*) AS CallsOffered FROM Calls GROUP BY QueueName;
GO
SELECT SUM(CASE WHEN IsAnswered = 1 THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS AnswerRate FROM Calls;
GO
CREATE VIEW v_fast_calls AS SELECT COUNT(CASE WHEN WaitSeconds <= 20 THEN 1 END) AS AnsweredFast FROM Calls;
GO
CREATE PROCEDURE p_talk_time AS SELECT SUM(TalkSeconds) AS TalkTotal FROM Calls;
GO
"""

VBA_MODULE = """Attribute VB_Name = "Daily"
Sub LoadVolume()
    Dim sql As String
    sql = "SELECT QueueName, COUNT(*) AS CallsOffered FROM Calls GROUP BY QueueName"
    Set rs = cn.Execute(sql)
    Sheets("Volume").Range("A2").CopyFromRecordset rs
End Sub

Sub LoadWaiting()
    Dim sql As String
    sql = "SELECT AVG(WaitSeconds) AS AverageWait FROM Calls"
    Set rs = cn.Execute(sql)
    Sheets("Waiting").Range("A2").CopyFromRecordset rs
End Sub

Function ServiceShare(answered As Long, offered As Long) As Double
    If offered = 0 Then
        ServiceShare = 0
    Else
        ServiceShare = answered / offered
    End If
End Function
"""


def formula_workbook(path: Path, rows: list[tuple]) -> Path:
    """A report over the invented call list (autorag/tests/report_rules_fixture.rows), its figures made by formulas."""
    from openpyxl import Workbook

    book = Workbook()
    data = book.active
    data.title = "Data"
    data.append(["CallId", "QueueName", "WaitSeconds", "IsAnswered", "TalkSeconds", "CallDate", "AgentName"])
    for row in rows:
        data.append(list(row))
    last = len(rows) + 1
    summary = book.create_sheet("Summary")
    summary.append(["Figure", "Value"])
    summary.append(["Calls", f"=COUNT(Data!A2:A{last})"])
    summary.append(["Talk seconds", f"=SUM(Data!E2:E{last})"])
    summary.append(["Billing calls", f'=COUNTIF(Data!B2:B{last},"Billing")'])
    summary.append(["Answered share", f"=SUM(Data!D2:D{last})/COUNT(Data!A2:A{last})"])
    book.save(path)
    keep_results(path, {"Summary": {"B2": len(rows), "B3": sum(r[4] for r in rows),
                                    "B4": sum(r[1] == "Billing" for r in rows), "B5": sum(r[3] for r in rows) / len(rows)}})
    return path


CODE_FILE = '''def service_level(answered_fast: int, offered: int) -> float:
    """Share of the offered calls answered within twenty seconds."""
    return answered_fast / offered if offered else 0.0


def handle_time(talk: int, hold: int, wrap: int) -> int:
    return talk + hold + wrap
'''
