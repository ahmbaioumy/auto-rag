"""GitHub runners only: the app's figure for a workbook formula against LibreOffice's, invented lists.

    python scripts/coredata/formula_check.py make DIR           workbooks with formulas (openpyxl, nothing calculated)
    python scripts/coredata/formula_check.py judge DIR          Linux: LibreOffice calculates and saves them (the judge)
    python scripts/coredata/formula_check.py check DIR OUT      the app: Build, Publish, add the saved workbooks, compare

LibreOffice is never part of the app. Where it differs from Excel the lists avoid the difference and the app refuses:
TRUE/FALSE read from a workbook are numbers to LibreOffice (Excel's SUM skips them: the app refuses such a column).
Exit 1: a figure the app calls complete differs from the judge's figure.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from contextlib import closing
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO)]

ROWS = 60
# name of the table, {column: kind}; "gap" = numbers with empty cells; the others after it are there to be refused
LISTS = {
    "Shipments": {"Carrier": "word", "Region": "word", "Parcels": "whole", "Cost": "money", "Weight": "gap",
                  "Mixed": "mixed", "Flag": "truth"},
    "Readings": {"Machine": "word", "Shift": "word", "Temperature": "signed", "Output": "whole", "Faults": "zeros",
                 "Booked": "date", "Coded": "codes"},
    "Loans": {"Branch": "word", "Genre": "word", "Days": "gap", "Fee": "money", "Renewals": "zeros", "Note": "blank"},
    "Orders": {"Product": "word", "Channel": "word", "Pieces": "whole", "Score": "money", "Refund": "signed",
               "Discount": "gap"},
}
WORDS = {"Carrier": ("Northline", "northline", "Seaway", "Hillfast"), "Region": ("North", "South", "NORTH", "West"),
         "Machine": ("Press", "Lathe", "press", "Kiln"), "Shift": ("Early", "Late", "Night"),
         "Branch": ("Old Town", "Harbour", "old town", "Årsta"), "Genre": ("Crime", "Poetry", "Travel"),
         "Product": ("Lamp", "Chair", "LAMP", "Desk"), "Channel": ("Web", "Shop", "Phone")}
NUMERIC = ("whole", "money", "gap", "signed", "zeros")
HELPERS = ("Extended", "Flagged", "Kept", "Matched")  # columns of the workbook only, calculated from the list's own


def _value(kind: str, column: str, rng: random.Random):
    if kind == "word":
        return rng.choice(WORDS[column])
    if kind == "whole":
        return rng.randint(1, 40)
    if kind == "money":
        return rng.randint(100, 9999) / 100
    if kind == "gap":
        return None if rng.random() < 0.2 else rng.randint(1, 30)
    if kind == "signed":
        return rng.randint(-20, 20)
    if kind == "zeros":
        return rng.choice((0, 0, 0, 1, 2))
    if kind == "mixed":
        return "n/a" if rng.random() < 0.1 else rng.randint(1, 9)
    if kind == "truth":
        return rng.random() < 0.5
    if kind == "date":
        return dt.date(2024, 1, 1) + dt.timedelta(days=rng.randint(0, 300))
    if kind == "codes":
        return f"{rng.randint(1, 5):03d}"
    return rng.choice(("ok", "seen", None))  # "blank": some cells hold ="" (added as a formula)


def lists() -> dict[str, list[list]]:
    found = {}
    for number, (name, columns) in enumerate(LISTS.items()):
        rng = random.Random(100 + number)
        found[name] = [[_value(kind, column, rng) for column, kind in columns.items()] for _ in range(ROWS)]
    return found


class _Sheet:
    """The calculation sheet: a label in A, the formula in B, one every second row."""

    def __init__(self, sheet) -> None:
        self.sheet, self.row, self.kinds = sheet, 1, {}

    def add(self, kind: str, formula: str, criteria: tuple = ()) -> None:
        for at, value in enumerate(criteria):
            self.sheet.cell(self.row, 4 + at, value)
        label = f"f{len(self.kinds) + 1:03d}"
        self.sheet.cell(self.row, 1, label)
        self.sheet.cell(self.row, 2, formula.replace("#", str(self.row)))
        self.kinds[f"B{self.row}"] = kind
        self.row += 2


def formulas(name: str, rows: list[list], sheet: _Sheet) -> None:
    from openpyxl.utils import get_column_letter

    rng = random.Random(name)
    columns = list(LISTS[name].items())
    last = len(rows) + 1
    at = {column: get_column_letter(i + 1) for i, (column, _kind) in enumerate(columns)}
    span = {column: f"'Data {name}'!${letter}$2:${letter}${last}" for column, letter in at.items()}
    numbers = [c for c, k in columns if k in NUMERIC]
    words = [c for c, k in columns if k == "word"]
    for column in numbers:
        for function in ("SUM", "COUNT", "COUNTA", "AVERAGE", "MIN", "MAX"):
            sheet.add("aggregate", f"={function}({span[column]})")
    for column, kind in columns:
        if kind not in NUMERIC:  # text among numbers, TRUE/FALSE, dates, codes, "": refused or exact
            for function in ("SUM", "COUNT", "COUNTA", "MAX"):
                sheet.add("adversarial", f"={function}({span[column]})")
            sheet.add("adversarial", f'=COUNTIF({span[column]},"<>x")')
            sheet.add("adversarial", f'=COUNTIF({span[column]},">=2")')

    def condition(column: str) -> str:
        if column in words:
            value = rng.choice(WORDS[column])
            value = rng.choice((value, value.upper(), value.lower()))
            return rng.choice(("", "", "<>")) + value
        operator = rng.choice((">=", ">", "<", "<=", "<>", ""))
        value = rng.choice([r[[c for c, _ in columns].index(column)] for r in rows] or [1])
        return f"{operator}{1 if value is None else value}"

    for number in range(44):
        target = rng.choice(numbers)
        first, second = rng.sample(words + numbers, 2)
        function = ("SUMIF", "COUNTIF", "AVERAGEIF", "SUMIFS", "COUNTIFS", "AVERAGEIFS", "_xlfn.MINIFS",
                    "_xlfn.MAXIFS")[number % 8]
        one, two = condition(first), condition(second)
        if number % 3 == 0:  # the condition comes from a cell
            a, b, held = "$D#", "$E#", (one, two)
        else:
            a, b, held = f'"{one}"', f'"{two}"', ()
        if function == "COUNTIF":
            formula = f"=COUNTIF({span[first]},{a})"
        elif function in ("SUMIF", "AVERAGEIF"):
            formula = f"={function}({span[first]},{a},{span[target]})"
        elif function == "COUNTIFS":
            formula = f"=COUNTIFS({span[first]},{a},{span[second]},{b})"
        else:
            formula = f"={function}({span[target]},{span[first]},{a},{span[second]},{b})"
        sheet.add("conditional", formula, held)
    x, y = numbers[0], numbers[1]
    zero = f'COUNTIF({span[words[0]]},"{WORDS[words[0]][0]}zz")'
    for formula in (f"=SUM({span[x]})-SUM({span[y]})", f"=SUM({span[x]})/COUNT({span[y]})",
                    f"=(SUM({span[x]})+MAX({span[y]}))*MIN({span[x]})", f"=IFERROR(SUM({span[x]})/{zero},0)",
                    f'=IFERROR(SUM({span[x]})/{zero},"")', f"=SUM({span[x]})/{zero}",
                    f"=ROUND(AVERAGE({span[x]}),2)", f"=ROUND(SUM({span[x]})/COUNT({span[x]}),1)",
                    f"=COUNTIF({span[words[0]]},\"{WORDS[words[0]][0]}\")/COUNTA({span[words[0]]})",
                    f"=SUM({span[x]})*2", f"=SUM({span[x]})+1"):
        sheet.add("arithmetic", formula)
    for first, second in ((x, y), (y, x), (x, x)):
        sheet.add("sumproduct", f"=SUMPRODUCT({span[first]},{span[second]})")
        value = rng.choice(WORDS[words[0]])
        sheet.add("sumproduct", f'=SUMPRODUCT(({span[words[0]]}="{value}")*{span[second]})')
    # whole columns (Excel takes every cell of them: heading, total rows)
    whole = {column: f"'Data {name}'!{letter}:{letter}" for column, letter in at.items()}
    for column in numbers:
        for function in ("SUM", "COUNT", "COUNTA", "AVERAGE", "MIN", "MAX"):
            sheet.add("whole column", f"={function}({whole[column]})")
        sheet.add("whole column", f"=COUNTA({whole[column]})-1")
    for column, kind in columns:
        if kind not in NUMERIC:
            for function in ("COUNT", "COUNTA"):
                sheet.add("whole column", f"={function}({whole[column]})")
    for column in words:
        for value in (WORDS[column][0], "<>" + WORDS[column][0], column):
            sheet.add("whole column", f'=COUNTIF({whole[column]},"{value}")')
            sheet.add("whole column", f'=SUMIF({whole[column]},"{value}",{whole[x]})')
    sheet.add("whole column", f'=SUMIFS({whole[y]},{whole[words[0]]},"{WORDS[words[0]][0]}",{whole[x]},">=2")')
    sheet.add("whole column", f"=SUMPRODUCT({whole[x]},{whole[y]})")
    # the list's own helper columns, added up
    for number in range(len(HELPERS)):
        letter = get_column_letter(len(columns) + number + 1)
        sheet.add("helper column", f"=SUM('Data {name}'!{letter}2:{letter}{last})")
    letter = at[x]
    for first_row, end in ((2, last - 1), (3, last), (2, last + 1), (2, 30)):
        sheet.add("wrong range", f"=SUM('Data {name}'!{letter}{first_row}:{letter}{end})")
        sheet.add("wrong range", f"=AVERAGE('Data {name}'!{letter}{first_row}:{letter}{end})")


def blocks(book, name: str, rows: list[list]) -> None:
    """Repeated formulas: one calculation with groups."""
    from openpyxl.utils import get_column_letter

    columns = list(LISTS[name])
    words = [c for c, k in LISTS[name].items() if k == "word"]
    number = next(c for c, k in LISTS[name].items() if k in NUMERIC)
    last = len(rows) + 1
    span = {c: f"'Data {name}'!${get_column_letter(i + 1)}$2:${get_column_letter(i + 1)}${last}"
            for i, c in enumerate(columns)}
    sheet = book.create_sheet("Groups")
    group = words[1]
    labels = sorted({v.casefold(): v for v in WORDS[group]}.values())
    for row, label in enumerate(labels, 2):
        sheet.cell(row, 1, label)
        sheet.cell(row, 2, f"=SUMIF({span[group]},$A{row},{span[number]})")
        sheet.cell(row, 4, f"=COUNTIFS({span[group]},$A{row})")


def make(folder: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.utils.datetime import CALENDAR_MAC_1904

    folder.mkdir(parents=True, exist_ok=True)
    manifest = {}
    data = lists()
    books = [(name, name, False) for name in LISTS] + [("Readings 1904", "Readings", True)]
    for title, name, mac in books:
        book = Workbook()
        if mac:
            book.epoch = CALENDAR_MAC_1904
        first = book.active
        first.title = f"Data {name}"
        columns = list(LISTS[name].items())
        first.append([c for c, _ in columns])
        for number, row in enumerate(data[name], 2):
            for at, (value, (_column, kind)) in enumerate(zip(row, columns), 1):
                cell = first.cell(number, at, value)
                if kind == "blank" and value is None and number % 2:
                    cell.value = '=""'
        numbers = [chr(65 + at) for at, (_c, kind) in enumerate(columns) if kind in NUMERIC]
        word = next(chr(65 + at) for at, (_c, kind) in enumerate(columns) if kind == "word")
        value = WORDS[next(c for c, kind in columns if kind == "word")][0]
        for number, helper in enumerate(HELPERS):
            first.cell(1, len(columns) + number + 1, helper)
        for row in range(2, len(data[name]) + 2):
            x, y = numbers[0], numbers[1]
            for number, formula in enumerate((f"={x}{row}*{y}{row}", f"=IF({x}{row}>5,1,0)",
                                              f'=IF({word}{row}="{value}",{y}{row},0)', f"=IF({y}{row}<=3,{x}{row},0)")):
                first.cell(row, len(columns) + number + 1, formula)
        if name == "Orders":  # a total row without the word: only its formula says what it is
            for at, (_column, kind) in enumerate(columns, 1):
                if kind in NUMERIC:
                    letter = chr(64 + at)
                    first.cell(len(data[name]) + 2, at, f"=SUM({letter}2:{letter}{len(data[name]) + 1})")
        sheet = _Sheet(book.create_sheet("Calc"))
        formulas(name, data[name], sheet)
        blocks(book, name, data[name])
        book.save(folder / f"{title}.xlsx")
        manifest[f"{title}.xlsx"] = sheet.kinds
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    print("MADE", {name: len(kinds) for name, kinds in manifest.items()}, flush=True)


def judge(folder: Path) -> None:
    """LibreOffice opens every workbook, calculates it anew and saves it in place."""
    profile = Path(tempfile.mkdtemp())
    (profile / "user").mkdir()
    (profile / "user" / "registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse">'
        "<value>0</value></prop></item></oor:items>", encoding="utf-8")
    out = Path(tempfile.mkdtemp())
    files = sorted(folder.glob("*.xlsx"))
    subprocess.run(["soffice", f"-env:UserInstallation={profile.as_uri()}", "--headless", "--convert-to",
                    "xlsx:Calc MS Excel 2007 XML", "--outdir", str(out), *map(str, files)], check=True, timeout=600)
    for file in files:
        shutil.copy(out / file.name, file)
    print("JUDGED", [f.name for f in files], flush=True)


DATELESS = ("Shipments", "Loans")  # two unlike lists of one table without any date column: the Build must finish


def database(path: Path, only: str) -> Path:
    """One database for each list: a Build takes the lists of one topic, these four are unlike."""
    types = {"word": "TEXT", "whole": "INTEGER", "money": "REAL", "gap": "INTEGER", "signed": "INTEGER",
             "zeros": "INTEGER", "mixed": "TEXT", "truth": "INTEGER", "date": "DATE", "codes": "TEXT", "blank": "TEXT"}
    with closing(sqlite3.connect(path)) as db:
        for name, rows in ((only, lists()[only]),):
            columns = list(LISTS[name].items())
            fields = ", ".join(f'"{c}" {types[k]}' + (" NOT NULL" if k in ("word", "whole", "money", "signed", "zeros") else "")
                               for c, k in columns)
            dated = () if name in DATELESS else ('"EntryDate" DATE NOT NULL',)
            db.execute(f'CREATE TABLE "{name}" ({", ".join((f'"{name}Key" INTEGER PRIMARY KEY', fields, *dated))})')
            stored = [[n] + [v.isoformat() if isinstance(v, dt.date) else v for v in row]  # a day: the Build asks
                      + ([] if name in DATELESS else [(dt.date(2025, 1, 1) + dt.timedelta(days=n % 90)).isoformat()])
                      for n, row in enumerate(rows, 1)]
            db.executemany(f'INSERT INTO "{name}" VALUES ({",".join("?" * len(stored[0]))})', stored)
        db.commit()
    return path


def started(folder: Path, only: str):
    """The connected way in the app's own parts: Build (scripted model), answers, the figures confirmed, Publish."""
    import unittest
    from dataclasses import replace
    from types import SimpleNamespace

    from autorag import app_main
    from autorag.engine import answer_factory as af
    from autorag.engine import layer_publish, report_rules
    from autorag.engine.audit import AuditStore
    from autorag.engine.build_review_service import BuildReviewService
    from autorag.engine.config import ConfigService
    from autorag.engine.egress_guard import EgressGuard
    from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
    from autorag.engine.rights import AuthPolicySource
    from autorag.tests import test_app3_rights as tr
    from autorag.tests.test_build_publish import answer_on_the_pages, build, confirm_figures
    from autorag.ui.rule_pages_pages import Words

    tr.setUpModule()
    case = unittest.TestCase()
    data = folder / "data"
    db = database(folder / "lists.sqlite", only)
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    source = layer_publish.reading("lists", lambda: db, svc, None, egress)
    made = build([source], svc=svc, data=data)
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    service = BuildReviewService(data, svc=svc)
    held = SimpleNamespace(layer=None, engine=None, admin=None)
    rules = report_rules.ReportRules(svc, data, engine=lambda: held.engine, say=Words(svc), private=service,
                                     knowledge=lambda: held.admin)
    rules.store = store
    auth = tr._auth(case)  # noqa: SLF001

    def publisher(actor):
        held.layer = layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor,
                                               extra={report_rules.FILE: rules.payload(actor)})
        source_, shown = held.layer
        auth.grant_resource("analyst", [source_.source_id])
        gate = af.make_gate(shown, AuthPolicySource(auth))
        held.engine, _entry, held.admin = app_main.build_source_components(
            source_, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
            audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)

    service.publisher = rules.publisher = publisher
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    answer_on_the_pages(service, made)
    assert service.finish("admin") == "saved"
    assert service.publish("admin") == "saved"
    try:
        source_, shown = held.layer
        confirm_figures(store, source_.source_id, shown)
        publisher("admin")
    except Exception:  # noqa: BLE001 - said; the figures not confirmed show as "not calculated" with their reason
        print("CONFIRM-FIGURES", traceback.format_exc()[-800:], flush=True)
    who = next(principal for principal, _active, roles in auth.policy_snapshot()[1] if "analyst" in roles)
    held.keep = case  # the folder of the accounts lives as long as this
    return rules, held, who


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _close(app, judged) -> bool:
    return abs(float(app) - float(judged)) <= 1e-9 * max(1.0, abs(float(judged)))


def _points_at_nothing(book, home: str, formula: str) -> bool:
    """Every cell the formula names is empty (a named table has its rows: not nothing)."""
    from openpyxl.formula import Tokenizer
    from openpyxl.utils.cell import range_boundaries

    for token in Tokenizer(formula).items:
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        if "[" in token.value:
            return False
        prefix, mark, address = token.value.rpartition("!")
        sheet = book[prefix.strip("'") if mark else home]
        if token.value == "Rate":
            sheet, address = book["Lists"], "D1"
        left, top, right, bottom = range_boundaries(address.replace("$", ""))
        for row in sheet.iter_rows(min_row=top or 1, max_row=bottom or sheet.max_row,
                                   min_col=left or 1, max_col=right or sheet.max_column):
            if any(cell.value is not None and cell.data_type != "f" for cell in row):
                return False
    return True


def truth_240(say) -> None:
    """How many of the 240 formulas of the readers' own test are now calculations, and why the others are not."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table

    from autorag.engine.rule_contract import rules_payload
    from autorag.engine.rule_formula import formula_rules
    from autorag.tests import test_rule_truth as truth

    found, total, kinds = Counter(), 0, Counter()
    by_nature = ("INDIRECT", "OFFSET", "TODAY", "RAND", "NOW(", "#REF!", "MyOwnMacro", "[1]", "Missing!", "UnknownName",
                 "Orders[Nothing]", "Nowhere[", "_xludf", "CELL(", "GETPIVOTDATA")
    for seed in range(truth.FORMULA_BOOKS):
        rng = random.Random(seed)
        book = Workbook()
        sheet = book.active
        sheet.title = "Calls" if seed % 2 else "المبيعات"
        book.create_sheet("Lists")
        book.create_sheet("البيانات")
        book.defined_names["Rate"] = DefinedName("Rate", attr_text="Lists!$D$1")
        orders = book.create_sheet("Orders")
        orders.append(["Id", "Amount"])
        orders.append([1, 2])
        orders.add_table(Table(displayName="Orders", ref="A1:B2"))
        for number in range(truth.FORMULAS_PER_BOOK):
            row = number * 2 + 1
            sheet.cell(row, 4, truth._formula(rng, row)[0])  # noqa: SLF001
        stream = BytesIO()
        book.save(stream)
        content = stream.getvalue()
        for unit in rules_payload({"truth.xlsx": content}).units:
            if unit.kind != "formula":
                continue
            for rule in formula_rules(content, unit):
                total += 1
                text = unit.evidence
                if rule.state == "understood":
                    kinds["understood"] += 1
                elif any(word in text.replace('"INDIRECT(A1)"', "") for word in by_nature):
                    kinds["refused by nature (NOW, TODAY, RAND, INDIRECT, OFFSET, #REF!, macro, other file, no such name)"] += 1
                elif _points_at_nothing(book, unit.locator.split(":", 1)[1].rsplit("!", 1)[0], text):
                    kinds["points at nothing in its workbook (every cell it names is empty)"] += 1
                else:
                    kinds["refused although a person would expect a figure"] += 1
                reason = "understood: " + unit.evidence[:30] if rule.state == "understood" else rule.reason
                found[re.sub(r"\b[A-Z]{1,3}\d+(:[A-Z]{1,3}\d+)?\b", "(cell)", reason) if rule.state != "understood" else reason] += 1
    say(f"THE 240: {total} formulas")
    for kind, count in kinds.most_common():
        say(f"  {count:4d}  {kind}")
    say("  by reason:")
    for reason, count in found.most_common():
        say(f"  {count:4d}  {reason}")


def check(folder: Path, out: Path) -> int:
    from openpyxl import load_workbook

    from autorag.engine import report_rules, rule_chain as chain

    out.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []

    def say(text: str) -> None:
        lines.append(text)
        print(text.encode("ascii", "backslashreplace").decode("ascii"), flush=True)

    limit = int(os.environ.get("FORMULA_CHECK_LIMIT", "0"))  # on a slow PC: every n-th formula only, no table
    only_list = os.environ.get("FORMULA_CHECK_LIST")
    if not limit and only_list in (None, "Shipments"):
        truth_240(say)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    tally, reasons, wrong = Counter(), Counter(), []

    def one(name: str, sheet: str, cell: str, kind: str, found: list) -> None:  # `rules`, `held`, `who`: of the list
        expected = judged[name][sheet][cell].value
        formula = load_formulas[name][sheet][cell].value
        if not found:
            wrong.append(f"{name} {sheet}!{cell} not listed at all: {formula}")
            return
        rule = found[0]
        measure = rule["measure"]
        if measure.form is None or measure.state != chain.UNDERSTOOD:
            tally[kind, "not understood"] += 1
            reasons[getattr(measure, "said", "") or measure.reason] += 1
            if not (getattr(measure, "said", "") or measure.reason):
                wrong.append(f"{name} {sheet}!{cell} no reason: {formula}")
            return
        try:
            figures = chain.calculate(measure.form, report_rules.part_values(held.engine, who, []))
        except report_rules.NotCalculated as refusal:
            tally[kind, "not calculated"] += 1
            reasons["engine: " + str(refusal)] += 1
            return
        places = getattr(measure, "formula_output_cells", {})
        pairs = [(label, c) for label, cells in places.items() for c in cells] if measure.group_names else [("", cell)]
        by_label = {chain.group_label(k): v for k, v in figures.items()}
        for label, at in pairs:
            expected = judged[name][sheet][at].value
            value = by_label.get(label)
            if value is None:
                nothing = isinstance(expected, str) or expected is None \
                    or expected == 0 and ("no_value_at_zero" in measure.form.notes or bool(label))
                tally[kind, "no value" if nothing else "no value but judge has one"] += 1
                if not nothing:
                    tally["no value where the judge has", str(expected)] += 1
                continue
            if _number(expected) is None or not _close(value, expected):
                wrong.append(f"{name} {sheet}!{at} app={value} judge={expected!r} {formula}")
                tally[kind, "WRONG"] += 1
                continue
            tally[kind, "same"] += 1
        if int(cell.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")) % 3 and kind != "group block":
            return  # the page's own comparison is a second calculation: for every third formula
        status = rules._compare(rule, who)["status"]  # noqa: SLF001 - what the admin's page says
        if status == "differs" and not any(line.startswith(f"{name} {sheet}!{cell} ") for line in wrong):
            wrong.append(f"{name} {sheet}!{cell} the page says differs although the figure is the same: {formula}")

    judged = {name: load_workbook(folder / name, data_only=True) for name in manifest}
    load_formulas = {name: load_workbook(folder / name, data_only=False) for name in manifest}
    total, begun = 0, time.monotonic()
    for only in [name for name in LISTS if only_list in (None, name)]:
        books = [name for name in manifest if name.startswith(only)]
        rules, held, who = started(Path(tempfile.mkdtemp(prefix="formula_check_")), only)
        assert rules.add({name: (folder / name).read_bytes() for name in books}) == len(books)
        read = rules._read(who)  # noqa: SLF001
        assert read is not None
        print(f"{only}: built and read after {time.monotonic() - begun:.0f} s", flush=True)
        by_place = {}
        for rule in read["rules"]:
            unit = rule["measure"].place.split("!")
            by_place.setdefault((rule["report"], unit[0].rsplit(":", 1)[-1], unit[-1]), []).append(rule)
        for name in books:
            for cell, kind in list(manifest[name].items())[::limit or 1]:
                total += 1
                one(name, "Calc", cell, kind, by_place.get((name, "Calc", cell), []))
            for (report, sheet, address), found in by_place.items():
                if report == name and sheet == "Groups":
                    total += 1
                    one(name, sheet, address.split(":")[0], "group block", found)
    say(f"FORMULAS {total}")
    for (kind, result), count in sorted(tally.items()):
        say(f"  {kind:14s} {result:28s} {count}")
    say("NOT UNDERSTOOD OR NOT CALCULATED, by reason:")
    for reason, count in Counter({k.split(" (")[0][:150]: v for k, v in reasons.items()}).most_common(45):
        say(f"  {count:4d}  {reason}")
    say(f"WRONG {len(wrong)}")
    for line in wrong[:80]:
        say("  " + line)
    same = sum(count for (kind, result), count in tally.items() if result == "same")
    if same < (30 if only_list else 150) and not limit:  # a proof that calculates little proves little
        say(f"TOO LITTLE CALCULATED: {same} figures compared")
        wrong.append("too little")
    (out / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if wrong else 0


if __name__ == "__main__":
    step, where = sys.argv[1], Path(sys.argv[2]).resolve()
    if step == "make":
        make(where)
    elif step == "judge":
        judge(where)
    else:
        raise SystemExit(check(where, Path(sys.argv[3]).resolve()))
