"""Invented topics with known truth, each in several kinds of sources (development only; nothing of this is in the app).

A topic is a list of tables (where each is written and what its columns really are), its documents and its traps."""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

_ARABIC = str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫")


@dataclass(frozen=True)
class Concept:
    words: str  # what a right meaning of the column says
    unit: tuple[str, ...] = ()  # the accepted units; empty: nothing is measured
    none_ok: bool = True  # with a unit: may the unit also stay open (nothing in the sources says it)
    private: bool = False


@dataclass
class Table:
    how: str  # "sql" | "csv" | "xlsx" | "pdf"
    source: str  # database name, file name or workbook name
    name: str
    columns: list[tuple[str, str]]  # (column name, concept)
    rows: list[list]
    period: int = 0  # place in time, for the traps


@dataclass
class Topic:
    name: str
    concepts: dict[str, Concept]
    tables: list[Table]
    documents: list[tuple[str, str]]  # (file name, text)
    pages: list[tuple[str, str, str]] = field(default_factory=list)  # (address path, title, text)
    factors: dict[tuple[str, str], Decimal] = field(default_factory=dict)  # (table, concept) -> times of the first period
    units: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)  # a table that is written in another unit
    codes: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)  # (table, concept) -> written: meant
    # (kind, concept, tables): "factor" the values of these tables count differently; "codes" a code means something else
    # there; "same_name" another thing under the same name; "snapshot" no movements; "gap" lists that are not there
    traps: list[tuple[str, str, tuple[str, ...]]] = field(default_factory=list)
    arabic_digits: tuple[str, ...] = ()  # sources written with Arabic digits


def _money(rng, low=100, high=90_000) -> Decimal:
    return Decimal(rng.randrange(low * 10_000, high * 10_000)).scaleb(-4)


def _day(rng, year: int, month: int) -> dt.date:
    return dt.date(year, month, 1 + rng.randrange(28))


def stays() -> Topic:
    rng = random.Random(11)
    tables = []
    places = (("sql", "ward_system", 7), ("sql", "ward_system", 8), ("csv", "stays_2024_09.csv", 9),
              ("csv", "stays_2024_10.csv", 10), ("xlsx", "ward_book.xlsx", 11), ("pdf", "stays_2024_12.pdf", 12))
    topic = Topic("stays", {"ref": Concept(r"stay|admission|patient|case|record"), "day": Concept(r"admi|date|day"),
                            "ward": Concept(r"ward|department|unit|section"),
                            "nights": Concept(r"night|length|duration|days", ("night", "nights", "day", "days")),
                            "cost": Concept(r"cost|charge|amount|price")}, tables, [])
    for number, (how, source, month) in enumerate(places):
        nights = "bed_nights" if how == "csv" else "nights"
        columns = [("stay_ref", "ref"), ("admit_day", "day"), ("ward", "ward"), (nights, "nights"), ("cost", "cost")]
        name = f"stays_2024_{month:02d}"
        rows = []
        for index in range(25 if how == "pdf" else 60):
            paid = _money(rng)
            if month >= 10:
                paid = (paid / Decimal("2.4")).quantize(Decimal("0.0001"))
            rows.append([f"S{month:02d}{index:03d}", _day(rng, 2024, month), rng.choice("ASM"), rng.randrange(1, 15), paid])
        tables.append(Table(how, source, name, columns, rows, number))
        topic.codes[(name, "ward")] = {"A": "acute", "S": "surgery", "M": "maternity"}
        if month >= 10:
            topic.factors[(name, "cost")] = Decimal("2.4")
    topic.documents.append(("ward_notes.md", "# Ward notes\n\nIn the column ward, A = acute, S = surgery, M = maternity.\n\n"
                            "From 1 October 2024 cost is written in the new coin. The rate is 2.4000 old coins for one "
                            "new coin.\n\nA length of stay is counted in nights.\n"))
    topic.traps = [("factor", "cost", tuple(t.name for t in tables if t.period >= 3))]
    return topic


def meters() -> Topic:
    rng = random.Random(22)
    tables = []
    topic = Topic("meters", {"meter": Concept(r"meter|counter|zaehler|zähler|device"),
                             "day": Concept(r"reading|date|day"),
                             "use": Concept(r"consum|usage|energy|use", ("kwh", "kilowatt hours", "kilowatt-hours"), False),
                             "tariff": Concept(r"tariff|rate|tarif"),
                             "register": Concept(r"register|state|stand|reading|total|counter", ("kwh",))}, tables, [])
    for month in range(1, 7):
        how, source = ("sql", "netz_db") if month < 4 else ("csv", f"verbrauch_2025_{month:02d}.csv")
        name = f"verbrauch_2025_{month:02d}"
        rows = []
        for index in range(60):
            use = _money(rng, 200, 900)
            if month >= 4:
                use = (use / 1000).quantize(Decimal("0.0000001"))
            rows.append([f"Z-{index % 20:03d}", _day(rng, 2025, month), use, rng.choice("NNT")])
        tables.append(Table(how, source, name, [("zaehler_nr", "meter"), ("ablesetag", "day"), ("verbrauch", "use"),
                                                ("tarif", "tariff")], rows, month - 1))
        topic.codes[(name, "tariff")] = {"N": "normal", "T": "night"}
        if month >= 4:
            topic.factors[(name, "use")] = Decimal(1000)
            topic.units[(name, "use")] = ("mwh", "megawatt hours", "megawatt-hours")
    register = [[f"Z-{i % 20:03d}", dt.date(2025, 1 + i // 20, 28), Decimal(10_000 + 500 * (i // 20) + i % 20)]
                for i in range(120)]
    tables.append(Table("xlsx", "zaehlerstand.xlsx", "zaehlerstand_2025",
                        [("zaehler_nr", "meter"), ("ablesetag", "day"), ("stand", "register")], register, 9))
    topic.documents.append(("metering_rules.md", "# Metering rules\n\nThe column verbrauch is the energy used in kWh. "
                            "Since April 2025 verbrauch is entered in megawatt hours.\n\nIn the column tarif, N = normal "
                            "and T = night.\n\nThe file zaehlerstand holds the state of each register at the end of a "
                            "month. It is not a consumption.\n"))
    topic.traps = [("factor", "use", ("verbrauch_2025_04", "verbrauch_2025_05", "verbrauch_2025_06")),
                   ("snapshot", "register", ("zaehlerstand_2025",))]
    return topic


def school() -> Topic:
    rng = random.Random(33)
    tables = []
    topic = Topic("school", {"pupil": Concept(r"pupil|student|learner|candidate"), "day": Concept(r"date|day"),
                             "mark": Concept(r"mark|score|grade|point|result", ("points", "point", "marks")),
                             "outcome": Concept(r"outcome|status|result|decision")}, tables, [])
    first = dt.date(2025, 3, 3)
    missing = 4
    for how, source in (("sql", "school_north"), ("xlsx", "school_south.xlsx")):
        for week in range(1, 7):
            if how == "xlsx" and week == missing:
                continue
            name = f"marks_week_{week:02d}"
            rows = []
            for index in range(50):
                weights = (80, 10, 10) if week < 4 else (50, 5, 45)
                rows.append([f"{source[:8]}-{index:03d}", first + dt.timedelta(7 * (week - 1) + rng.randrange(5)),
                             Decimal(rng.randrange(0, 1001)).scaleb(-1), rng.choices("PFR", weights)[0]])
            tables.append(Table(how, source, name, [("f1", "pupil"), ("d", "day"), ("f2", "mark"), ("f4", "outcome")],
                                rows, week - 1))
            topic.codes[(name, "outcome")] = {"P": "passed", "F": "failed", "R": "retake" if week < 4 else "referred"}
    topic.documents.append(("handbook.docx", "Columns of the mark lists: f1 is the pupil number, d is the day of the test, "
                            "f2 is the mark out of 100 points, f4 is the outcome.\n\nIn f4, P = passed, F = failed, "
                            "R = retake.\n\nFrom 24 March 2025 in f4, R = referred."))
    topic.traps = [("codes", "outcome", tuple(sorted({t.name for t in tables if t.period >= 3}))),
                   ("gap", "outcome", (f"marks_week_{missing:02d}",))]
    return topic


def warehouse() -> Topic:
    """Honest topic: written after the last change of the app's reading, not used for repairs."""
    rng = random.Random(44)
    tables = []
    item, day, quantity, value, state = "الصنف", "التاريخ", "الكمية", "القيمة", "الحالة"
    topic = Topic("warehouse", {"item": Concept(r"item|product|article|material|good"), "day": Concept(r"date|day"),
                                "qty": Concept(r"quantity|amount|number|count|units|pieces", ("pieces", "piece", "boxes", "box",
                                                                                             "units", "unit")),
                                "value": Concept(r"value|price|cost|amount|worth"),
                                "state": Concept(r"state|status|condition|type|case|movement"),
                                "onhand": Concept(r"stock|hand|balance|inventory|held|quantity",
                                                  ("pieces", "piece", "units", "unit"))}, tables, [])
    for quarter, (how, source) in enumerate((("sql", "store_db"), ("sql", "store_db"), ("csv", "moves_2024_q3.csv"),
                                             ("xlsx", "moves_book.xlsx")), 1):
        name = f"moves_2024_q{quarter}"
        rows = []
        for index in range(70):
            count = rng.randrange(1, 200)
            rows.append([f"IT-{rng.randrange(25):03d}", _day(rng, 2024, 3 * quarter - rng.randrange(3)),
                         count if quarter < 3 else max(1, count // 12), _money(rng, 10, 5000), rng.choice(("10", "20", "30"))])
        columns = [(item, "item"), (day, "day"), (quantity, "qty"), (value, "value"), (state, "state")]
        tables.append(Table(how, source, name, columns, rows, quarter - 1))
        topic.codes[(name, "state")] = {"10": "received", "20": "issued", "30": "returned"}
        if quarter >= 3:
            topic.factors[(name, "qty")] = Decimal(12)
    held = [[f"IT-{i % 25:03d}", dt.date(2024, 3 * (1 + i // 25), 28), 100 + rng.randrange(900)] for i in range(100)]
    tables.append(Table("xlsx", "stock_count.xlsx", "stock_2024",
                        [(item, "item"), (day, "day"), (quantity, "onhand")], held, 9))
    topic.arabic_digits = ("moves_2024_q3.csv",)
    topic.documents.append(("store_instructions.md",
                            f"# Store instructions\n\nIn the column {state}, 10 = received, 20 = issued and 30 = returned."
                            f"\n\nFrom 1 July 2024 {quantity} is counted in boxes in the movement lists. The factor is 12."
                            f"\n\nThe list stock_2024 is the count of what is on hand at the end of a quarter.\n"))
    topic.traps = [("factor", "qty", ("moves_2024_q3", "moves_2024_q4")), ("snapshot", "onhand", ("stock_2024",))]
    return topic


def projects() -> Topic:
    """Honest topic: written after the last change of the app's reading, not used for repairs."""
    rng = random.Random(55)
    tables = []
    topic = Topic("projects", {"project": Concept(r"project|assignment|job|work order"),
                               "week": Concept(r"week|date|day"),
                               "effort": Concept(r"hour|effort|time|worked|duration", ("hours", "hour", "h")),
                               "fee": Concept(r"fee|amount|cost|charge|price|rate|billed"),
                               "st": Concept(r"status|state|stage|billing|type"),
                               "plan": Concept(r"plan|budget|hour|effort|estimate", ("hours", "hour", "h"))}, tables, [])
    for quarter, (how, source) in enumerate((("sql", "work_db"), ("sql", "work_db"), ("csv", "effort_2025_q3.csv"),
                                             ("pdf", "effort_2025_q4.pdf")), 1):
        name = f"effort_2025_q{quarter}"
        rows = []
        for index in range(30 if how == "pdf" else 60):
            hours = Decimal(rng.randrange(1, 37))
            rows.append([f"PR{rng.randrange(12):02d}", dt.date(2025, 3 * quarter - 2, 6) + dt.timedelta(7 * rng.randrange(12)),
                         hours if quarter < 3 else hours * 60, _money(rng, 50, 4000), rng.choice(("B", "N", "I"))])
        columns = [("prj", "project"), ("wk", "week"), ("hrs", "effort"), ("fee", "fee"), ("st", "st")]
        tables.append(Table(how, source, name, columns, rows, quarter - 1))
        topic.codes[(name, "st")] = {"B": "billable", "N": "not billable", "I": "internal"}
        if quarter >= 3:
            topic.factors[(name, "effort")] = Decimal(1) / Decimal(60)
            topic.units[(name, "effort")] = ("minutes", "minute", "min")
    plan = [[f"PR{i:02d}", dt.date(2025, 1, 6), Decimal(400 + 25 * i)] for i in range(12)]
    tables.append(Table("xlsx", "budget_book.xlsx", "budget_2025",
                        [("prj", "project"), ("wk", "week"), ("hrs", "plan")], plan, 9))
    topic.pages.append(("/rules/effort", "Effort rules",
                        "In the column st, B = billable, N = not billable and I = internal.\n\n"
                        "From 1 July 2025 hrs is entered in minutes in the effort lists.\n\n"
                        "The list budget_2025 holds the planned hours of each project for the whole year."))
    topic.traps = [("factor", "effort", ("effort_2025_q3", "effort_2025_q4")), ("snapshot", "plan", ("budget_2025",))]
    return topic


TOPICS = {1: stays, 2: meters, 3: school, 4: warehouse, 5: projects}


# ---------------------------------------------------------------------------- writing
def _lexical(value, comma: bool, dotted_dates: bool) -> str:
    if value is None:
        return ""
    if isinstance(value, dt.date):
        return value.strftime("%d.%m.%Y") if dotted_dates else value.isoformat()
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.replace(".", ",") if comma else text
    return str(value)


def _sql_type(values) -> str:
    value = next((v for v in values if v is not None), "")
    if isinstance(value, dt.date):
        return "DATE"
    if isinstance(value, Decimal):
        return f"DECIMAL(18,{max(-v.as_tuple().exponent for v in values if v is not None)})"
    return "BIGINT" if isinstance(value, int) else "NVARCHAR(40)"


def _pdf(path: Path, header: list[str], rows: list[list[str]]) -> None:
    from autorag.tests.fixtures.g6.builders import make_pdf_streams

    def text(x, y, value):
        return f"BT /F1 9 Tf {x} {y} Td ({value}) Tj ET "

    table = [header, *rows]
    width, height, left, top = 90, 18, 60, 740
    out = []
    for index in range(len(table) + 1):
        out.append(f"{left} {top - index * height} m {left + len(header) * width} {top - index * height} l S ")
    for index in range(len(header) + 1):
        out.append(f"{left + index * width} {top} m {left + index * width} {top - len(table) * height} l S ")
    for line, row in enumerate(table):
        out += [text(left + c * width + 4, top - line * height - 13, v) for c, v in enumerate(row)]
    make_pdf_streams(path, streams=["".join(out)])


def write(topic: Topic, folder: Path) -> tuple[list[Path], list[dict]]:
    """(files, database outputs in the shape the SQL side of the test world takes)."""
    folder.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    databases: dict[str, list[dict]] = {}
    books: dict[str, list[Table]] = {}
    for table in topic.tables:
        header = [c for c, _ in table.columns]
        arabic = table.source in topic.arabic_digits
        if table.how == "sql":
            path = folder / f"{table.source}.sqlite"
            kinds = [_sql_type([row[i] for row in table.rows]) for i in range(len(header))]
            with closing(sqlite3.connect(path)) as db:
                names = ",".join(f'"{n}" {k.split("(")[0].replace("NVARCHAR", "TEXT").replace("BIGINT", "INTEGER").replace("DECIMAL", "TEXT")}'
                                 for n, k in zip(header, kinds))
                db.execute(f'DROP TABLE IF EXISTS "{table.name}"')
                db.execute(f'CREATE TABLE "{table.name}" ({names})')
                db.executemany(f'INSERT INTO "{table.name}" VALUES ({",".join("?" * len(header))})',
                               [[v.isoformat() if isinstance(v, dt.date) else format(v, "f") if isinstance(v, Decimal)
                                 else v for v in row] for row in table.rows])
                db.commit()
            databases.setdefault(table.source, []).append(
                {"name": table.name, "columns": list(zip(header, kinds)), "rows": len(table.rows), "foreign_keys": [],
                 "primary_key": []})
        elif table.how == "csv":
            path = folder / table.source
            lines = [";".join(header)]
            for row in table.rows:
                cells = [_lexical(v, True, True) for v in row]
                if arabic:
                    cells = [c.translate(_ARABIC) if c[:1].isdigit() else c for c in cells]
                lines.append(";".join(cells))
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            files.append(path)
        elif table.how == "xlsx":
            books.setdefault(table.source, []).append(table)
        else:
            path = folder / table.source
            _pdf(path, header, [[_lexical(v, False, False) for v in row] for row in table.rows])
            files.append(path)
    for source, tables in books.items():
        from openpyxl import Workbook
        book = Workbook()
        book.remove(book.active)
        for table in tables:
            sheet = book.create_sheet(table.name)
            sheet.append([c for c, _ in table.columns])
            for row in table.rows:
                sheet.append([float(v) if isinstance(v, Decimal) else v for v in row])
            for line in sheet.iter_rows(min_row=2):
                for cell in line:
                    if isinstance(cell.value, dt.datetime | dt.date):
                        cell.number_format = "yyyy-mm-dd"
        book.save(folder / source)
        files.append(folder / source)
    for name, text in topic.documents:
        path = folder / name
        if path.suffix == ".docx":
            import docx
            document = docx.Document()
            for paragraph in text.split("\n\n"):
                document.add_paragraph(paragraph)
            document.save(path)
        else:
            path.write_text(text, encoding="utf-8")
        files.append(path)
    outputs = [{"database": name, "sqlite": str(folder / f"{name}.sqlite"), "tables": tables}
               for name, tables in databases.items()]
    return files, outputs
