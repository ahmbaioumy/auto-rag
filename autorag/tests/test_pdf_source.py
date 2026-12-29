"""Text PDFs made here: ruled tables, page text, repeated head and foot, two columns, a page without text."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from autorag.engine.pdf_source import read_pdf
from autorag.tests.fixtures.g6.builders import make_pdf_streams

LIMITS = {"max_bytes": 5_000_000, "max_pages": 50, "margin_share": 0.1, "total_words": ("total",)}


def _text(x: int, y: int, value: str) -> str:
    return f"BT /F1 10 Tf {x} {y} Td ({value}) Tj ET "


def _grid(rows: list[tuple[str, ...]], left: int = 72, top: int = 600, width: int = 120, height: int = 20) -> str:
    out = []
    columns = len(rows[0])
    for index in range(len(rows) + 1):
        y = top - index * height
        out.append(f"{left} {y} m {left + columns * width} {y} l S ")
    for index in range(columns + 1):
        x = left + index * width
        out.append(f"{x} {top} m {x} {top - len(rows) * height} l S ")
    for line, row in enumerate(rows):
        for column, value in enumerate(row):
            out.append(_text(left + column * width + 5, top - line * height - 14, value))
    return "".join(out)


def _page(number: int, body: str) -> str:
    return _text(72, 760, "Harbor Operations Manual") + body + _text(280, 30, f"Page {number}")


def test_table_with_page_place_and_linked_text(tmp_path: Path):
    rows = [("Queue", "Calls"), ("North", "4"), ("South", "5")]
    path = make_pdf_streams(tmp_path / "t.pdf", streams=[
        _page(1, _text(72, 650, "Calls are counted when answered.") + _grid(rows) + _text(72, 500, "After the table.")),
        _page(2, _text(72, 650, "Second page text.")),
        _page(3, "100 100 200 200 re f "),
    ])
    read = read_pdf(path, **LIMITS)
    table = read.tables[0]
    assert table.name == "page1_table1" and table.place.page == 1
    assert [column.name for column in table.columns] == ["Queue", "Calls"]
    assert [[cell.value for cell in row.cells] for row in table.rows()] == [["North", Decimal(4)], ["South", Decimal(5)]]
    first = read.pages[0]
    assert first.table_names == ("page1_table1",)
    body = [block.text for block in first.texts if not block.repeated]
    assert body == ["Calls are counted when answered.\nAfter the table."]
    assert [block.text for block in first.texts if block.repeated] == ["Harbor Operations Manual", "Page 1"]
    assert read.unread_pages == (3,) and read.pages[2].state == "no_text"
    assert "pdf_page_has_no_readable_text" in read.notes


def test_two_columns_are_read_column_by_column(tmp_path: Path):
    body = "".join(_text(72, 700 - 20 * i, f"left line {i}") + _text(360, 700 - 20 * i, f"right line {i}")
                   for i in range(8))
    path = make_pdf_streams(tmp_path / "c.pdf", streams=[body])
    page = read_pdf(path, **LIMITS).pages[0]
    assert page.two_columns
    lines = page.texts[0].text.split("\n")
    assert lines == [f"left line {i}" for i in range(8)] + [f"right line {i}" for i in range(8)]


def test_totals_in_a_pdf_table_are_asked(tmp_path: Path):
    rows = [("Queue", "Calls"), ("North", "4"), ("South", "5"), ("Total", "9")]
    path = make_pdf_streams(tmp_path / "s.pdf", streams=[_grid(rows)])
    table = read_pdf(path, **LIMITS).tables[0]
    assert table.total_rows == (4,) and table.questions
    left = read_pdf(path, choices={"tables": {"page1_table1": {"totals": "exclude"}}}, **LIMITS).tables[0]
    assert len(list(left.rows())) == 2
