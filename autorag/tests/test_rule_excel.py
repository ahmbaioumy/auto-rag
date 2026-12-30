from io import BytesIO
from openpyxl import Workbook
from autorag.engine.rule_excel import inspect_workbook


def _workbook(rows):
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    for row, col, formula in rows:
        sheet.cell(row, col, formula)
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_relative_formula_signature_keeps_constants_and_absolute_references():
    data = _workbook([(1, 2, "=A1*5"), (2, 2, "=A2*7"), (3, 2, "=$A3*5"), (4, 2, "=$A4*5")])
    result = inspect_workbook(data, "different.xlsx")
    assert [(unit.range, unit.note) for unit in result.units] == [
        ("B1", "differs_from_cells_around_it"), ("B2", "differs_from_cells_around_it"), ("B3:B4", None)
    ]


def test_formula_grouping_is_per_column_and_row_and_can_form_areas():
    data = _workbook([(1, 2, "=A1+1"), (2, 2, "=A2+1"), (1, 3, "=B1+1"), (2, 3, "=B2+1"),
                      (1, 5, "=A1+1"), (2, 5, "=A2+1")])
    result = inspect_workbook(data, "areas.xlsx")
    assert {(unit.range, unit.cells) for unit in result.units} == {("B1:C2", 4), ("E1:E2", 2)}


def test_ten_thousand_relative_formula_copies_are_one_unit():
    data = _workbook([(row, 2, f"=A{row}*2") for row in range(1, 10001)])
    result = inspect_workbook(data, "large_formula_run.xlsx")
    assert len(result.units) == 1
    assert result.units[0].range == "B1:B10000"
    assert result.units[0].cells == 10000


def test_dependencies_include_ranges_tables_names_other_workbooks_and_skip_text():
    data = _workbook([(1, 2, '=SUM(A:A)+SUM(Other!B2:B9)+SUM([Book.xlsx]Sheet1!C:C)+SUM(Table1[Amount])+NamedTotal+LEN("A1" )')])
    result = inspect_workbook(data, "dependencies.xlsx")
    dependencies = result.units[0].dependencies
    assert "A:A" in dependencies
    assert "Other!B2:B9" in dependencies
    assert "[Book.xlsx]Sheet1!C:C" in dependencies
    assert "Table1[Amount]" in dependencies
    assert "NamedTotal" in dependencies
    assert "A1" not in dependencies


def test_path_input_reports_missing_cached_values_and_formula_row_count():
    with __import__("tempfile").TemporaryDirectory() as folder:
        path = __import__("pathlib").Path(folder) / "invented.xlsx"
        path.write_bytes(_workbook([(1, 2, "=A1+1"), (2, 2, "=A2+1")]))
        result = inspect_workbook(str(path), "invented.xlsx")
    assert result.units[0].stored_result_state == "missing"
    assert result.units[0].cells == 2
    assert result.units[0].result_note == "excel_saved_result_may_be_stale"


def test_hidden_sheet_and_forty_hand_checked_formula_cases():
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    cases = (
        ("B1", "=A1+1"), ("C2", "=B2+2"), ("D3", "=C3+3"), ("E4", "=D4+4"), ("F5", "=E5+5"),
        ("G6", "=F6+6"), ("H7", "=G7+7"), ("I8", "=H8+8"), ("J9", "=I9+9"), ("K10", "=J10+10"),
        ("L11", "=K11+11"), ("M12", "=L12+12"), ("N13", "=M13+13"), ("O14", "=N14+14"), ("P15", "=O15+15"),
        ("Q16", "=P16+16"), ("R17", "=Q17+17"), ("S18", "=R18+18"), ("T19", "=S19+19"), ("U20", "=T20+20"),
        ("V21", "=U21+21"), ("W22", "=V22+22"), ("X23", "=W23+23"), ("Y24", "=X24+24"), ("Z25", "=Y25+25"),
        ("AA26", "=Z26+26"), ("AB27", "=AA27+27"), ("AC28", "=AB28+28"), ("AD29", "=AC29+29"), ("AE30", "=AD30+30"),
        ("AF31", "=AE31+31"), ("AG32", "=AF32+32"), ("AH33", "=AG33+33"), ("AI34", "=AH34+34"), ("AJ35", "=AI35+35"),
        ("AK36", "=AJ36+36"), ("AL37", "=AK37+37"), ("AM38", "=AL38+38"), ("AN39", "=AM39+39"), ("AO40", "=AN40+40"),
    )
    for cell, formula in cases:
        sheet[cell] = formula
    hidden = book.create_sheet("Hidden")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "=Data!A1"
    stream = BytesIO()
    book.save(stream)
    result = inspect_workbook(stream.getvalue(), "forty.xlsx")
    assert len([unit for unit in result.units if unit.sheet == "Data"]) == 40
    assert [(unit.range, unit.formula) for unit in result.units if unit.sheet == "Data"] == list(cases)
    assert "Hidden" in result.hidden_sheets
