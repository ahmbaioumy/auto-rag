"""The tables of a scanned page, built from the words the reading program found.

A cell that may not be used is never guessed: it is left without a value and listed, with its cut-out picture, for the one
question of its page. That holds for a number the readings do not agree on, for a doubted name, and for a place of a table
where nothing was read at all."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine.ocr_reader import (_NUMBER_RE, _RTL_RE, OCRWord, _is_unsure, _value, group_lines, is_total_line,
                                       same_reading)
from autorag.engine.source_rows import Broken, Place, Table, finish_table

NOT_READ = "scan_number_not_read"


@dataclass(frozen=True)
class ScanCell:
    text: str  # as read; "" = nothing was read there
    unsure: bool
    crops: tuple[str, ...] = ()
    why: str = ""
    second_read: str = ""
    readings: tuple[str, ...] = ()  # every different thing the readings saw here, the first reading first
    agree: bool = False  # something was read and every reading saw the same
    proposal: str = ""  # filled in for the admin where one reading differs


@dataclass(frozen=True)
class ScanRow:
    page: int
    cells: tuple[ScanCell, ...]
    weak: bool = False  # the whole page reads badly: a new scan is worth more than typing


@dataclass(frozen=True)
class ScanTable:
    header: tuple[str, ...]
    rows: tuple[ScanRow, ...]
    proofs: tuple[tuple[int, int, str, tuple[str, ...]], ...] = ()  # page, column index, total, confirmed parts


def _cells(line: Sequence[OCRWord], gap_ratio: float) -> list[list[OCRWord]]:
    """The words of one line that stand close together are one cell."""
    cells: list[list[OCRWord]] = []
    for word in sorted(line, key=lambda item: item.left):
        if cells and word.left - (cells[-1][-1].left + cells[-1][-1].width) <= gap_ratio * max(word.height, cells[-1][-1].height):
            cells[-1].append(word)
        else:
            cells.append([word])
    return cells


def _text(words: Sequence[OCRWord]) -> str:
    if any(_RTL_RE.search(word.text) for word in words):
        words = words[::-1]
    return " ".join(word.text for word in words)


def _readings(cell: Sequence[OCRWord]) -> tuple[tuple[str, ...], bool]:
    """(the different readings of one cell, True when all of them say the same)."""
    first = _text(cell)
    others = [" ".join(_text([replace(w, text=w.other_texts[i] if i < len(w.other_texts) else w.text)
                              for w in cell]).split())
              for i in range(max(len(w.other_texts) for w in cell))]
    found = [first] if first else []
    for text in others:
        if text and not any(same_reading(text, held) for held in found):
            found.append(text)
    agree = bool(first) and not any(w.unsure == "one_reading_only" for w in cell) \
        and all(same_reading(first, text) for text in others)
    return tuple(found), agree


def _column(cell: Sequence[OCRWord], spans: Sequence[tuple[float, float]]) -> int:
    left, right = cell[0].left, cell[-1].left + cell[-1].width
    overlap = [min(right, end) - max(left, start) for start, end in spans]
    if max(overlap) > 0:
        return overlap.index(max(overlap))
    middle = (left + right) / 2
    return min(range(len(spans)), key=lambda n: abs(middle - (spans[n][0] + spans[n][1]) / 2))


def _sum_proofs(lines: Sequence[Sequence[OCRWord]], spans: Sequence[tuple[float, float]], *, page: int,
                total_words: Sequence[str], minimum_confidence: float) -> tuple:
    """Expose only exact arithmetic whose total and every part have agreeing usable readings."""
    proofs = []
    for index, line in enumerate(lines):
        if not is_total_line(line, total_words):
            continue
        for total in line:
            total_value = _value(total)
            if total_value is None or _is_unsure(total, minimum_confidence) or not total.readings_agree:
                continue
            column_index = _column((total,), spans)
            parts = []
            part_values = []
            for above in reversed(lines[:index]):
                found = next((word for word in above if _value(word) is not None
                              and _column((word,), spans) == column_index), None)
                if found is None:
                    if parts:
                        break
                    continue
                if _is_unsure(found, minimum_confidence) or not found.readings_agree:
                    parts = []
                    part_values = []
                    break
                parts.append(found.text)
                part_values.append(_value(found))
            if len(parts) > 1 and sum(part_values) == total_value:
                proofs.append((page, column_index, total.text, tuple(reversed(parts))))
    return tuple(proofs)


def page_table(words: Sequence[OCRWord], *, page: int, minimum_confidence: float, text_confidence: float,
               line_tolerance: int, gap_ratio: float, minimum_rows: int, total_words: Sequence[str],
               sum_proofs: bool = True) -> ScanTable | None:
    """The first table of a page: a line of names without numbers, and under it lines with numbers. A total line ends it."""
    lines = group_lines(words, line_tolerance=line_tolerance)
    sureness = sorted(word.confidence for word in words)
    weak = bool(sureness) and sureness[len(sureness) // 2] < minimum_confidence
    for start, line in enumerate(lines):
        header = _cells(line, gap_ratio)
        if len(header) < 2 or any(_NUMBER_RE.search(word.text) for word in line):
            continue
        body = []
        for below in lines[start + 1:]:
            if is_total_line(below, total_words) or len(_cells(below, gap_ratio)) < 2 \
                    or not any(_NUMBER_RE.search(word.text) for word in below):
                break
            body.append(below)
        if len(body) + 1 < minimum_rows:
            continue
        spans = [(cell[0].left, cell[-1].left + cell[-1].width) for cell in header]
        for below in body:  # a column is as wide as its widest cell
            for cell in _cells(below, gap_ratio):
                n = _column(cell, spans)
                spans[n] = (min(spans[n][0], cell[0].left), max(spans[n][1], cell[-1].left + cell[-1].width))
        rows = []
        for below in body:
            found: list[list[OCRWord]] = [[] for _ in header]
            for cell in _cells(below, gap_ratio):
                found[_column(cell, spans)] += cell
            rows.append(ScanRow(page, tuple(
                ScanCell("", True, (), "nothing_read") if not cell else
                ScanCell(_text(cell),
                         any(_is_unsure(w, minimum_confidence) if _NUMBER_RE.search(w.text)
                             else w.doubt or w.confidence < text_confidence for w in cell),
                         tuple(w.review_crop for w in cell if w.review_crop),
                         next((w.unsure or "low_confidence" for w in cell if w.unsure or w.doubt), ""),
                         " ".join(w.alternate_text for w in cell if w.alternate_text), *_readings(cell),
                         proposal=cell[0].proposal if len(cell) == 1 else "")
                for cell in found), weak))
        proofs = _sum_proofs(lines, spans, page=page, total_words=total_words,
                             minimum_confidence=minimum_confidence) if sum_proofs else ()
        return ScanTable(tuple(_text(cell) for cell in header), tuple(rows), proofs)
    return None


def file_tables(sections: Sequence[Any], svc: Any) -> list[ScanTable]:
    """The tables of all scanned pages of one file; the same names on a later page go on in the same table."""
    def setting(key: str):
        return svc.engine_setting("sources_admin", key)

    total_words = tuple(part.strip().casefold() for part in str(setting("ocr_total_words")).split(",") if part.strip())
    found: list[ScanTable] = []
    for number, section in enumerate(sections, start=1):
        if section.method != "ocr":
            continue
        table = page_table(section.ocr_words, page=number,
                           minimum_confidence=float(setting("ocr_numeric_confidence")),
                           text_confidence=float(setting("ocr_text_confidence")),
                           line_tolerance=int(setting("ocr_line_tolerance_px")),
                           gap_ratio=float(setting("ocr_cell_gap_ratio")),
                           minimum_rows=int(setting("ocr_table_minimum_rows")), total_words=total_words,
                           sum_proofs=bool(setting("ocr_sum_confirms")))
        if table is None:
            continue
        same = next((n for n, held in enumerate(found) if held.header == table.header), None)
        if same is None:
            found.append(table)
        else:
            found[same] = ScanTable(table.header, found[same].rows + table.rows, found[same].proofs + table.proofs)
    return found


def typed_table(table: ScanTable, name: str) -> Table:
    """The same typed table any other reader gives; a cell that may not be used is an error cell, never a value."""
    data = [(Place(row=number, page=row.page),
             [Broken(NOT_READ) if cell.unsure else cell.text for cell in row.cells])
            for number, row in enumerate(table.rows, start=1)]
    return finish_table(name=name, header=table.header, data=data, positions=list(range(1, len(table.header) + 1)),
                        place=Place(page=table.rows[0].page), region="scan", choices={"totals": "keep"}, words=())


def table_name(path: str | Path, number: int) -> str:
    return Path(path).stem if number == 0 else f"{Path(path).stem} table {number + 1}"
