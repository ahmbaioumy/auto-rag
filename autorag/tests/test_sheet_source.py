"""Difficult workbooks (made here)."""

from __future__ import annotations

import datetime as dt
import zipfile
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from autorag.engine.sheet_source import read_workbook
from autorag.engine.source_rows import QuestionOpen

LIMITS = {"max_bytes": 5_000_000, "max_unpacked_bytes": 50_000_000, "max_rows": 10_000, "max_columns": 100,
          "total_words": ("total",)}


def _read(path: Path, **choices):
    return read_workbook(path, choices=choices, **LIMITS)


def _save(tmp_path: Path, book) -> Path:
    path = tmp_path / "book.xlsx"
    book.save(path)
    return path


def _sheet(rows, title="S"):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    return book, sheet


def _values(table):
    return [[cell.value for cell in row.cells] for row in table.rows()]


def test_tables_beside_and_under_each_other_with_title_and_note(tmp_path: Path):
    book, _ = _sheet((("Report May",), (), ("Queue", "Calls", None, "Agent", "Hours"), ("North", 4, None, "A1", 7),
                      ("South", 5, None, "A2", 8), (), (), ("City", "Staff"), ("Cairo", 3), (), ("Figures are final.",)))
    read = _read(_save(tmp_path, book))
    assert [table.region for table in read.tables] == ["A3:B5", "D3:E5", "A8:B9"]
    assert [[column.name for column in table.columns] for table in read.tables] == [
        ["Queue", "Calls"], ["Agent", "Hours"], ["City", "Staff"]]
    assert _values(read.tables[1]) == [["A1", Decimal(7)], ["A2", Decimal(8)]]
    assert [block.text for block in read.texts] == ["Report May", "Figures are final."]


def test_merged_header_lines_are_joined(tmp_path: Path):
    book, sheet = _sheet((("Queue", "Calls", None), (None, "In", "Out"), ("North", 4, 1), ("South", 5, 2)))
    sheet.merge_cells("A1:A2")
    sheet.merge_cells("B1:C1")
    table = _read(_save(tmp_path, book)).tables[0]
    assert [column.name for column in table.columns] == ["Queue", "Calls / In", "Calls / Out"]
    assert _values(table) == [["North", Decimal(4), Decimal(1)], ["South", Decimal(5), Decimal(2)]]


def test_unmerged_two_line_header_is_asked(tmp_path: Path):
    book, _ = _sheet(((None, "Inbound", None), ("Queue", "Calls", "Hours"), ("North", 4, 1)))
    path = _save(tmp_path, book)
    table = _read(path).tables[0]
    assert [question.key for question in table.questions] == ["table:S:header_lines"]
    answered = _read(path, tables={"S": {"header_lines": 2}}).tables[0]
    assert [column.name for column in answered.columns] == ["Queue", "Inbound / Calls", "Inbound / Hours"]


def test_totals_left_out_only_after_a_yes(tmp_path: Path):
    book, _ = _sheet((("Queue", "Calls"), ("North", 4), ("South", 5), ("Total", 9)))
    path = _save(tmp_path, book)
    table = _read(path).tables[0]
    assert table.total_rows == (4,)
    with pytest.raises(QuestionOpen):
        table.rows()
    assert len(_values(_read(path, tables={"S": {"totals": "exclude"}}).tables[0])) == 2
    assert len(_values(_read(path, tables={"S": {"totals": "keep"}}).tables[0])) == 3


def test_formula_without_stored_value_is_a_named_cell(tmp_path: Path):
    book, _ = _sheet((("Queue", "Calls"), ("North", "=1+2"), ("South", 5)))
    read = _read(_save(tmp_path, book))
    assert "uncached_formula_has_no_value" in read.notes
    cell = next(read.tables[0].rows()).cells[1]
    assert (cell.state, cell.reason, cell.place.row, cell.place.column) == ("error", "formula_no_stored_value", 2, 2)


def test_hidden_sheet_row_and_column_only_when_chosen(tmp_path: Path):
    book, sheet = _sheet((("Queue", "Secret", "Calls"), ("North", 1, 4), ("Old", 2, 100), ("South", 3, 5)))
    sheet.row_dimensions[3].hidden = True
    sheet.column_dimensions["B"].hidden = True
    archive = book.create_sheet("Archive")
    archive.sheet_state = "hidden"
    archive.append(("Queue", "Calls"))
    archive.append(("West", 2))
    path = _save(tmp_path, book)
    read = _read(path)
    assert [info.name for info in read.sheets if not info.read] == ["Archive"]
    assert read.sheets[0].hidden_rows == (3,) and read.sheets[0].hidden_columns == (2,)
    assert [column.name for column in read.tables[0].columns] == ["Queue", "Calls"] and len(read.tables) == 1
    assert _values(read.tables[0]) == [["North", Decimal(4)], ["South", Decimal(5)]]
    chosen = _read(path, hidden_sheets=["Archive"], hidden_lines=["S"])
    assert len(chosen.tables) == 2 and len(_values(chosen.tables[0])) == 3 and len(chosen.tables[0].columns) == 3


def test_rows_below_an_empty_line_are_asked_not_lost(tmp_path: Path):
    book, _ = _sheet((("Queue", "Calls"), ("North", 4), (), ("South", 5)))
    path = _save(tmp_path, book)
    first = _read(path).tables[0]
    assert any(question.key == "table:S:continues" for question in first.questions)
    joined = _read(path, tables={"S": {"continues": "yes"}}).tables
    assert len(joined) == 1 and _values(joined[0]) == [["North", Decimal(4)], ["South", Decimal(5)]]


def _raw_numbers(tmp_path: Path, date1904: bool) -> Path:
    """Numbers written as the decimal text we want in the file, which openpyxl itself could not write."""
    book, sheet = _sheet((("Amount", "Day"), (111, 222)))
    sheet["B2"].number_format = "yyyy-mm-dd"
    if date1904:
        from openpyxl.utils.datetime import CALENDAR_MAC_1904
        book.epoch = CALENDAR_MAC_1904
    plain = _save(tmp_path, book)
    changed = tmp_path / "raw.xlsx"
    with zipfile.ZipFile(plain) as source, zipfile.ZipFile(changed, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = data.replace(b"<v>111</v>", b"<v>12345678901234567890.123456789</v>")
                data = data.replace(b"<v>222</v>", b"<v>45000</v>")
            target.writestr(item, data)
    return changed


@pytest.mark.parametrize("date1904, day", [(False, dt.date(2023, 3, 15)), (True, dt.date(2027, 3, 16))])
def test_exact_numbers_and_both_date_systems(tmp_path: Path, date1904: bool, day: dt.date):
    read = _read(_raw_numbers(tmp_path, date1904))
    assert read.date_system == (1904 if date1904 else 1900)
    row = next(read.tables[0].rows())
    assert row.cells[0].value == Decimal("12345678901234567890.123456789")
    assert row.cells[1].value == day
