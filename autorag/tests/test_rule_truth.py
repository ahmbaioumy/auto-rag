"""Generated macros and formulas whose truth is known from how they were built.

The one thing that must never happen: a query or formula reported "resolved" that is not fully
determined by the code, or whose text is not the text the code builds. The shares are printed."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import random

from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table

from autorag.engine.rule_excel import inspect_workbook
from autorag.engine.rule_vba import parse_vba_text

MACROS = 600
FORMULA_BOOKS = 4
FORMULAS_PER_BOOK = 60

_TOPICS = {
    "calls": {"tables": ["Calls", "Agents"], "fields": ["Region", "Queue"], "values": ["North", "O''Brien", "القاهرة"]},
    "sales": {"tables": ["Sales", "Stores"], "fields": ["City", "Product"], "values": ["Cairo", "Tea; green", "الرياض"]},
}
_NAMES = {
    "english": {"sql": "sql", "other": "filterText", "cell": "reportDay", "sub": "BuildReport", "helper": "AddFilter"},
    "arabic": {"sql": "الاستعلام", "other": "الشرط", "cell": "التاريخ", "sub": "تقرير", "helper": "اضف_شرط"},
}


class _Macro:
    """Writes VBA lines and, beside them, what the code really holds (None = only the running macro knows)."""

    def __init__(self, seed: int):
        self.random = random.Random(seed)
        self.topic = _TOPICS["calls" if seed % 2 else "sales"]
        self.names = _NAMES["arabic" if seed % 3 == 0 else "english"]
        self.value: str | None = ""
        self.other: str | None = ""
        self.unsure = False
        self.lines: list[str] = []
        self.truth: list[str | None] = []

    def piece(self) -> str:
        field = self.random.choice(self.topic["fields"])
        value = self.random.choice(self.topic["values"])
        return self.random.choice([f" AND {field} = '{value}'", f" /* {field} */", f" AND {field} <> ''",
                                   f" AND note = 'it: said \"x\"'"])

    @staticmethod
    def quoted(text: str) -> str:
        return '"' + text.replace('"', '""') + '"'

    def add(self, *lines: str) -> None:
        self.lines.extend(lines)

    def joined(self, left: str | None, right: str | None) -> str | None:
        return None if left is None or right is None else left + right

    def start(self) -> None:
        sql = self.names["sql"]
        text = f"SELECT * FROM {self.random.choice(self.topic['tables'])} WHERE 1=1"
        self.add(f"Dim {sql} As String", f"Dim {self.names['other']} As String", f"{sql} = {self.quoted(text)}")
        self.value = text

    # ----- building patterns -----

    def concat(self):
        sql, text = self.names["sql"], self.piece()
        self.add(f"{sql} = {sql} & {self.quoted(text)}")
        self.value = self.joined(self.value, text)

    def reset(self):
        text = f"SELECT {self.random.choice(self.topic['fields'])} FROM {self.random.choice(self.topic['tables'])}"
        self.add(f"{self.names['sql']} = {self.quoted(text)}")
        self.value = text

    def constant(self):
        sql, text = self.names["sql"], self.piece()
        name = f"Part{len(self.lines)}"
        self.add(f"Const {name} As String = {self.quoted(text)}", f"{sql} = {sql} & {name}")
        self.value = self.joined(self.value, text)

    def continued(self):
        sql, first, second = self.names["sql"], self.piece(), self.piece()
        self.add(f"{sql} = {sql} & {self.quoted(first)} & _", f"    {self.quoted(second)}")
        self.value = self.joined(self.value, first + second)

    def through_variable(self):
        sql, other, text = self.names["sql"], self.names["other"], self.piece()
        self.add(f"{other} = {self.quoted(text)} : {sql} = {sql} & {other} ' SELECT nothing FROM comment")
        self.other = text
        self.value = self.joined(self.value, text)

    def new_line(self):
        sql = self.names["sql"]
        self.add(f"{sql} = {sql} & vbCrLf & {self.quoted('ORDER BY 1')}")
        self.value = self.joined(self.value, "\r\nORDER BY 1")

    def cell(self):
        sql, name = self.names["sql"], self.names["cell"]
        source = self.random.choice(['Range("B2").Value', 'Sheets("Set").Range("C3").Value', "Cells(4, 2).Value",
                                     "userName", "monthName", "Format(Date, \"yyyy\")", 'Replace(s, "a", "b")',
                                     'Join(parts, ",")', 'IIf(flag, "a", "b")', '"a" + "b"', "parts(1)"])
        self.add(f"{name} = {source}", f"{sql} = {sql} & \" AND d = '\" & {name} & \"'\"")
        self.value = None

    def helper(self):
        sql, helper = self.names["sql"], self.names["helper"]
        self.add(self.random.choice([f"Call {helper}({sql})", f"{helper} {sql}", f"ExternalFix {sql}",
                                     f"Mid({sql}, 1, 6) = \"select\"", f"changed = {helper}({sql})",
                                     f"Module2.FixIt {sql}", f"changed = OtherModuleFunction({sql})",
                                     f"tool.Change {sql}"]))
        self.value = None

    def harmless(self):
        sql = self.names["sql"]
        self.add(self.random.choice([f"MsgBox {sql}", f"Debug.Print {sql}", "' sql = \"DELETE FROM x\"", "Rem SELECT 1 FROM y",
                                     "Application.ScreenUpdating = False", "DoEvents",
                                     'Sheets("Out").Range("A1").Value = 1', "counter = counter + 1"]))

    def block_if(self):
        sql, first, second = self.names["sql"], self.piece(), self.piece()
        shape = self.random.randrange(4)
        before = self.value
        if shape == 0:
            self.add("If flag Then", f"    {sql} = {sql} & {self.quoted(first)}", "End If")
            self.value = None
        elif shape == 1:
            self.add("If flag Then", f"    {sql} = {sql} & {self.quoted(first)}", "Else",
                     f"    {sql} = {sql} & {self.quoted(second)}", "End If")
            self.value = self.joined(before, first) if first == second else None
        elif shape == 2:
            self.add("If n = 1 Then", "    counter = 1", "ElseIf n = 2 Then",
                     f"    {sql} = {sql} & {self.quoted(first)}", "End If")
            self.value = None
        else:
            self.add("If flag Then", f"    {sql} = {sql} & {self.quoted(first)}", "Else",
                     f"    {sql} = {sql} & {self.quoted(first)}", "End If")
            self.value = self.joined(before, first)

    def line_if(self):
        sql, first, second = self.names["sql"], self.piece(), self.piece()
        shape = self.random.randrange(4)
        if shape == 0:
            self.add(f"If flag Then {sql} = {sql} & {self.quoted(first)}")
        elif shape == 1:
            self.add(f"If flag Then counter = 1: {sql} = {sql} & {self.quoted(first)}")
        elif shape == 2:
            self.add(f"If flag Then counter = 1 Else {sql} = {self.quoted(second)}")
        else:
            self.add(f"If flag Then counter = 1: counter = 2 Else counter = 3")
            return
        self.value = None

    def select_case(self):
        sql, first = self.names["sql"], self.piece()
        same = self.random.random() < 0.3
        second = first if same else first + " x"
        self.add("Select Case mode", "    Case 1", f"        {sql} = {sql} & {self.quoted(first)}", "    Case Else",
                 f"        {sql} = {sql} & {self.quoted(second)}", "End Select")
        self.value = self.joined(self.value, first) if same else None

    def loop(self):
        sql, text = self.names["sql"], self.piece()
        head, tail = self.random.choice([("For i = 1 To n", "Next i"), ("For Each item In items", "Next"),
                                         ("Do While n < 3", "Loop"), ("Do", "Loop Until n > 3"), ("While n < 3", "Wend")])
        self.add(head, f"    {sql} = {sql} & {self.quoted(text)}", tail)
        self.value = None

    def errors(self):
        shape = self.random.randrange(3)
        if shape == 0:
            self.add("On Error Resume Next")
            self.unsure = True
        elif shape == 1:
            label = f"Skip{len(self.lines)}"
            self.add(f"If flag Then GoTo {label}", "counter = 0", f"{label}:")
            self.unsure = True
        else:
            self.add("On Error GoTo Failed")

    def early_exit(self):
        if self.random.random() < 0.7:
            self.add("If flag Then", "    Exit Sub", "End If")
        else:
            self.add("Exit Sub")
            self.unsure = True

    def send(self):
        sql = self.names["sql"]
        shape = self.random.randrange(5)
        certain = None if self.unsure else self.value
        if shape == 0:
            self.add(f"cn.Execute {sql}")
        elif shape == 1:
            self.add(f"Set rs = cn.Execute({sql})")
        elif shape == 2:
            self.add(f"rs.Open {sql}, cn")
        elif shape == 3:
            self.add("With command", f"    .CommandText = {sql}", "    .Execute", "End With")
        else:
            self.add("For Each region In regions", f"    cn.Execute {sql}", "Next")
            certain = None
        self.truth.append(certain)

    def build(self) -> str:
        self.start()
        patterns = [self.concat] * 5 + [self.reset, self.constant, self.continued, self.through_variable, self.new_line,
                                        self.harmless, self.harmless, self.send, self.send]
        rare = [self.cell, self.helper, self.block_if, self.line_if, self.select_case, self.loop, self.errors, self.early_exit]
        for _ in range(self.random.randint(2, 9)):
            self.random.choice(rare if self.random.random() < 0.18 else patterns)()
        self.send()
        body = "\n".join(f"    {line}" for line in self.lines)
        return (f"Sub {self.names['sub']}(userName)\n{body}\n    Exit Sub\nFailed:\n    MsgBox \"failed\"\nEnd Sub\n"
                f"Sub {self.names['helper']}(s)\n    s = s & \" AND 2=2\"\nEnd Sub\n")


def _report(kind: str, counts: dict) -> None:
    print(f"\n{kind}: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    folder = os.environ.get("RULES_OUT")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        (Path(folder) / f"truth-{kind}.json").write_text(json.dumps(counts), encoding="utf-8")


def test_generated_macros_are_never_wrongly_resolved():
    wrong, resolved, holes, missed, total, determined = [], 0, 0, 0, 0, 0
    for seed in range(MACROS):
        macro = _Macro(seed)
        source = macro.build()
        queries = parse_vba_text(source, "generated.bas").queries
        assert len(queries) == len(macro.truth), f"seed {seed}: a query was not listed\n{source}"
        for query, truth in zip(queries, macro.truth):
            total += 1
            determined += truth is not None
            if query.state == "resolved":
                resolved += 1
                if truth is None or query.text != truth:
                    wrong.append((seed, truth, query.text, source))
            else:
                holes += 1
                missed += truth is not None
                assert query.holes or query.alternatives, f"seed {seed}: unresolved without a reason\n{source}"
    _report("macros", {"macros": MACROS, "queries": total, "resolved": resolved, "with_holes_or_alternatives": holes,
                       "unread": 0, "fully_written_in_code": determined, "of_these_not_resolved": missed,
                       "wrong_resolved": len(wrong)})
    assert not wrong, wrong[:3]
    # the reader is only of use when it follows the usual patterns
    assert resolved >= determined * 0.8


# ----- formulas -----

def _formula(rng: random.Random, row: int) -> tuple[str, tuple[str, ...] | None]:
    """(formula, its references) - None: must not be resolved."""
    good = [
        (f"=A{row}*{rng.randint(2, 9)}", (f"A{row}",)),
        (f"=SUM(A{row}:B{row})+Rate", (f"A{row}:B{row}", "Rate")),
        (f"=IF(A{row}>0,\"INDIRECT(A1)\",B{row})", (f"A{row}", f"B{row}")),
        (f"=VLOOKUP(A{row},Lists!$A$1:$B$9,2,FALSE)", (f"A{row}", "Lists!$A$1:$B$9")),
        ("=SUM(Orders[Amount])", ("Orders[Amount]",)),
        ("=COUNTA(Lists!A:A)", ("Lists!A:A",)),
        (f"=ROUND('البيانات'!A{row}/100,2)", (f"'البيانات'!A{row}",)),
        (f"=_xlfn.XLOOKUP(A{row},Lists!A1:A9,Lists!B1:B9)", (f"A{row}", "Lists!A1:A9", "Lists!B1:B9")),
        (f"=SUMIFS(B:B,A:A,A{row})", ("B:B", "A:A", f"A{row}")),
    ]
    bad = [
        f"=INDIRECT(\"A{row}\")", f"=SUM(OFFSET(A{row},1,0,3,1))", "=TODAY()", "=RAND()*2", f"=MyOwnMacro(A{row})",
        f"=[1]Other!A{row}", f"=SUM(Missing!A1:A{row})", f"=A{row}+UnknownName", f"=#REF!+A{row}", "=SUM(Orders[Nothing])",
        "=SUM(Nowhere[Amount])", f"=_xludf.Special(A{row})", f"=CELL(\"filename\",A{row})", "=NOW()", f"=GETPIVOTDATA(\"x\",A{row})",
    ]
    if rng.random() < 0.6:
        formula, references = rng.choice(good)
        return formula, references
    return rng.choice(bad), None


def test_generated_formulas_are_never_wrongly_resolved():
    wrong, resolved, other, total = [], 0, 0, 0
    for seed in range(FORMULA_BOOKS):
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
        truth = {}
        for number in range(FORMULAS_PER_BOOK):
            row, column = number * 2 + 1, 4
            formula, references = _formula(rng, row)
            sheet.cell(row, column, formula)
            truth[sheet.cell(row, column).coordinate] = (formula, references)
        stream = BytesIO()
        book.save(stream)
        units = inspect_workbook(stream.getvalue(), "generated.xlsx").units
        assert sum(unit.cells for unit in units) == FORMULAS_PER_BOOK
        for unit in units:
            formula, references = truth[unit.range]
            total += 1
            if unit.state == "resolved":
                resolved += 1
                if references is None or set(unit.dependencies) != set(references) or unit.formula != formula:
                    wrong.append((formula, unit.dependencies))
            else:
                other += 1
                assert unit.reasons
                if references is not None:
                    wrong.append(("not followed", formula, unit.reasons))
    _report("formulas", {"formulas": total, "resolved": resolved, "with_holes": other, "unread": 0, "wrong": len(wrong)})
    assert not wrong, wrong[:5]
