"""CSV and text: proposals with reasons, questions instead of guesses, typed rows with named error places."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from autorag.engine.source_rows import QuestionOpen, ReadError
from autorag.engine.text_source import read_delimited

LIMITS = {"max_bytes": 5_000_000, "max_rows": 10_000, "max_columns": 100, "preview_rows": 3, "total_words": ("total",)}


def _read(tmp_path: Path, content: bytes, **choices):
    path = tmp_path / "data.csv"
    path.write_bytes(content)
    return read_delimited(path, name="data", choices=choices, **LIMITS)


ARABIC = "الفرع,المكالمات\nالشمال,4\nالجنوب,5\n"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_arabic_in_unicode_is_read_without_a_question(tmp_path: Path, encoding: str):
    result = _read(tmp_path, ARABIC.encode(encoding))
    assert [column.name for column in result.table.columns] == ["الفرع", "المكالمات"]
    assert [row.mapping(("a", "b")) for row in result.table.rows()] == [{"a": "الشمال", "b": Decimal(4)},
                                                                        {"a": "الجنوب", "b": Decimal(5)}]


@pytest.mark.parametrize("encoding, first", [("cp1256", "cp1256"), ("utf-16-le", "utf-16-le")])
def test_unclear_encoding_is_a_question_with_preview(tmp_path: Path, encoding: str, first: str):
    content = ARABIC.encode(encoding)
    result = _read(tmp_path, content)
    assert result.table is None and result.questions[0].key == "encoding"
    assert result.encoding.candidates[0][0] == first and result.encoding.candidates[0][1]
    chosen = _read(tmp_path, content, encoding=encoding)
    assert [column.name for column in chosen.table.columns] == ["الفرع", "المكالمات"]


def test_western_european_bytes_propose_1252_first(tmp_path: Path):
    content = "Name;City\nJosé;Málaga\nRené;Orléans\n".encode("cp1252")
    result = _read(tmp_path, content)
    assert result.table is None and result.encoding.candidates[0][0] == "cp1252"
    rows = list(_read(tmp_path, content, encoding="cp1252").table.rows())
    assert rows[0].cells[0].value == "José"


def test_wrong_encoding_choice_is_refused(tmp_path: Path):
    with pytest.raises(ReadError, match="encoding_does_not_fit"):
        _read(tmp_path, ARABIC.encode("cp1256"), encoding="utf-8")


def test_two_fitting_separators_are_a_question(tmp_path: Path):
    content = b"a;b,c\n1;2,3\n4;5,6\n"
    result = _read(tmp_path, content)
    assert result.table is None and result.questions[0].key == "separator"
    assert set(result.questions[0].options) == {";", ","}


def test_decimal_sign_is_read_from_all_values_and_asked_when_both_fit(tmp_path: Path):
    both = _read(tmp_path, b"Queue;Cost\nNorth;1,500\nSouth;2,250\n")
    with pytest.raises(QuestionOpen):
        both.table.rows()
    assert both.questions[0].options == ("period_decimal", "comma_decimal")
    answered = _read(tmp_path, b"Queue;Cost\nNorth;1,500\nSouth;2,250\n", columns={2: {"number_format": "comma_decimal"}})
    assert [row.cells[1].value for row in answered.table.rows()] == [Decimal("1.500"), Decimal("2.250")]
    # one value far down decides: nothing to ask
    decided = _read(tmp_path, b"Queue;Cost\n" + b"North;1,500\n" * 500 + b"South;2,25\n")
    assert not decided.questions and decided.table.columns[1].number_format == "comma_decimal"
    assert decided.table.columns[1].scale == 2


def test_long_decimals_are_exact(tmp_path: Path):
    result = _read(tmp_path, b"k,v\na,12345678901234567890.123456789\n")
    assert next(result.table.rows()).cells[1].value == Decimal("12345678901234567890.123456789")


def test_date_order(tmp_path: Path):
    both = _read(tmp_path, b"d,n\n01/02/2025,1\n03/04/2025,2\n")
    assert both.questions[0].options == ("day_first", "month_first")
    answered = _read(tmp_path, b"d,n\n01/02/2025,1\n03/04/2025,2\n", columns={1: {"date_order": "month_first"}})
    assert next(answered.table.rows()).cells[0].value == dt.date(2025, 1, 2)
    decided = _read(tmp_path, b"d,n\n01/02/2025,1\n25/04/2025,2\n")
    assert not decided.questions
    assert next(decided.table.rows()).cells[0].value == dt.date(2025, 2, 1)
    mixed = _read(tmp_path, b"d,n\n13/02/2025,1\n02/13/2025,2\n")
    assert mixed.table.columns[0].kind == "text" and mixed.table.columns[0].reason == "mixed_date_orders"


def test_short_and_long_records_are_error_cells_with_place_never_null(tmp_path: Path):
    result = _read(tmp_path, b"a,b,c\nx,1,2\ny,3\nz,4,5,6\n")
    rows = list(result.table.rows())
    assert [cell.state for cell in rows[1].cells] == ["value", "value", "error"]
    assert rows[1].cells[2].place.row == 3 and rows[1].cells[2].place.column == 3
    assert all(cell.state == "error" for cell in rows[2].cells)
    with pytest.raises(ReadError, match="cell_error"):
        rows[1].mapping(("a", "b", "c"))


def test_totals_line_stays_until_a_yes(tmp_path: Path):
    content = b"Queue,Calls\nNorth,4\nSouth,5\nTotal,9\n"
    asked = _read(tmp_path, content)
    with pytest.raises(QuestionOpen):
        asked.table.rows()
    assert asked.table.total_rows == (4,)
    assert len(list(_read(tmp_path, content, totals="exclude").table.rows())) == 2
    assert len(list(_read(tmp_path, content, totals="keep").table.rows())) == 3


def test_locked_and_missing_and_too_large_are_named(tmp_path: Path, monkeypatch):
    with pytest.raises(ReadError, match="source_missing"):
        read_delimited(tmp_path / "none.csv", name="x", **LIMITS)
    path = tmp_path / "big.csv"
    path.write_bytes(b"a,b\n1,2\n")
    with pytest.raises(ReadError, match="size_limit_exceeded"):
        read_delimited(path, name="x", **{**LIMITS, "max_bytes": 3})

    def locked(self):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "read_bytes", locked)
    with pytest.raises(ReadError, match="source_locked"):
        read_delimited(path, name="x", **LIMITS)
