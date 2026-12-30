"""Text PDFs: tables as typed tables with page and place, the page text in reading order, repeated head and foot lines.

A page without text is named as not read; it is never taken as empty.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine.source_rows import Broken, Place, Question, ReadError, Table, TextBlock, finish_table
from autorag.engine.text_source import file_bytes

_RIGHT_TO_LEFT = re.compile("[\u0590-\u08ff\ufb1d-\ufefc]")


@dataclass(frozen=True)
class PdfPage:
    number: int
    state: str  # "read" | "blank" | "no_text"
    texts: tuple[TextBlock, ...]  # in reading order, head and foot lines included and marked
    table_names: tuple[str, ...]
    two_columns: bool = False


@dataclass(frozen=True)
class PdfRead:
    pages: tuple[PdfPage, ...]
    tables: tuple[Table, ...]
    notes: tuple[str, ...]
    fingerprint: str
    unread_pages: tuple[int, ...] = field(default=())


@dataclass(frozen=True)
class _Line:
    top: float
    bottom: float
    text: str


def _lines(words: Sequence[Mapping[str, Any]]) -> list[list[Mapping[str, Any]]]:
    lines: list[list[Mapping[str, Any]]] = []
    for word in sorted(words, key=lambda item: (item["top"], item["x0"])):
        if lines and abs(word["top"] - lines[-1][0]["top"]) <= 3:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda item: item["x0"]) for line in lines]


def _join(words: Sequence[Mapping[str, Any]]) -> _Line:
    return _Line(min(word["top"] for word in words), max(word["bottom"] for word in words),
                 " ".join(word["text"] for word in words))


def _gutter(lines: Sequence[Sequence[Mapping[str, Any]]], width: float) -> float | None:
    """A clear empty strip between two text columns, or None."""
    best: tuple[int, float] | None = None
    for step in range(int(width * 0.3), int(width * 0.7), 4):
        split = crossing = 0
        for line in lines:
            if any(word["x0"] - 6 < step < word["x1"] + 6 for word in line):
                crossing += 1
            elif any(word["x1"] <= step for word in line) and any(word["x0"] >= step for word in line):
                left = max(word["x1"] for word in line if word["x1"] <= step)
                right = min(word["x0"] for word in line if word["x0"] >= step)
                split += right - left >= 24
        if split >= 5 and crossing <= split // 2 and (best is None or split > best[0]):
            best = (split, float(step))
    return None if best is None else best[1]


def _reading_order(words: Sequence[Mapping[str, Any]], width: float) -> tuple[list[_Line], bool]:
    lines = _lines(words)
    gutter = _gutter(lines, width)
    if gutter is None:
        return [_join(line) for line in lines], False
    out: list[_Line] = []
    left: list[_Line] = []
    right: list[_Line] = []
    for line in lines:
        if any(word["x0"] < gutter < word["x1"] for word in line):  # a line over both columns ends the band
            out += left + right + [_join(line)]
            left, right = [], []
            continue
        for side, target in (([w for w in line if w["x1"] <= gutter], left), ([w for w in line if w["x0"] >= gutter], right)):
            if side:
                target.append(_join(side))
    return out + left + right, True


def _cell(value: Any) -> Any:
    if value is None:
        return Broken("merged_or_missing_cell")
    return " ".join(str(value).split())


def read_pdf(path: str | Path | bytes, *, max_bytes: int, max_pages: int, margin_share: float, total_words: Sequence[str],
             choices: Mapping[str, Any] | None = None) -> PdfRead:
    """choices: tables {table name: {totals, direction "yes", columns{position: {...}}}}."""
    import pdfplumber

    choices = dict(choices or {})
    table_choices = choices.get("tables") or {}
    content, fingerprint = file_bytes(path, max_bytes)
    tables: list[Table] = []
    drafts: list[tuple[int, bool, bool, list[tuple[float, float, str]], list[str], bool]] = []
    notes: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as document:
            if len(document.pages) > max_pages:
                raise ReadError("page_limit_exceeded")
            for number, page in enumerate(document.pages, start=1):
                found = []
                for item in page.find_tables():
                    matrix = item.extract()
                    if len(matrix) >= 2 and max(len(row) for row in matrix) >= 2:
                        found.append((item.bbox, matrix))
                boxes = [box for box, _matrix in found]

                def outside(obj: Mapping[str, Any], boxes: list = boxes) -> bool:
                    if obj.get("object_type") != "char":
                        return True
                    x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                    return not any(box[0] <= x <= box[2] and box[1] <= y <= box[3] for box in boxes)

                words = page.filter(outside).extract_words()
                lines, two = _reading_order(words, float(page.width))
                height = float(page.height)
                marked = [(line.top / height, line.bottom / height, line.text) for line in lines]
                names = []
                for index, (box, matrix) in enumerate(found, start=1):
                    name = f"page{number}_table{index}"
                    names.append(name)
                    tables.append(_table(name, number, box, matrix, table_choices.get(name) or {}, total_words))
                drawn = bool(page.images or page.curves or page.rects or page.lines)
                drafts.append((number, bool(page.chars), drawn, marked, names, two))
                page.close()
    except ReadError:
        raise
    except Exception as exc:
        raise ReadError("pdf_unreadable") from exc

    def in_margin(top: float, bottom: float) -> bool:
        return bottom <= margin_share or top >= 1 - margin_share

    seen: dict[str, set[int]] = {}
    for number, _chars, _drawn, lines, _names, _two in drafts:
        for top, bottom, text in lines:
            if in_margin(top, bottom):
                seen.setdefault(re.sub(r"\d+", "#", text), set()).add(number)
    needed = max(2, (len(drafts) + 1) // 2)
    repeated = {key for key, pages in seen.items() if len(pages) >= needed}
    pages = []
    for number, chars, drawn, lines, names, two in drafts:
        blocks: list[TextBlock] = []
        body: list[str] = []
        head: list[TextBlock] = []
        foot: list[TextBlock] = []
        for top, bottom, text in lines:
            if in_margin(top, bottom) and re.sub(r"\d+", "#", text) in repeated:
                (head if top < 0.5 else foot).append(TextBlock(text, Place(page=number), repeated=True))
            else:
                body.append(text)
        if body:
            blocks.append(TextBlock("\n".join(body), Place(page=number)))
        # a picture with nothing but a head or foot line is a scanned page, not a page that was read
        if drawn and not body and not names:
            state = "no_text"
        else:
            state = "read" if chars else "blank"
        pages.append(PdfPage(number, state, tuple(head + blocks + foot), tuple(names), two))
        if _RIGHT_TO_LEFT.search(" ".join(text for _t, _b, text in lines)):
            notes.append("right_to_left_text_order_unproven")
    unread = tuple(page.number for page in pages if page.state == "no_text")
    if unread:
        notes.append("pdf_page_has_no_readable_text")
    return PdfRead(tuple(pages), tuple(tables), tuple(dict.fromkeys(notes)), fingerprint, unread)


def _table(name: str, page: int, box: tuple[float, float, float, float], matrix: list[list[Any]],
           choices: Mapping[str, Any], words: Sequence[str]) -> Table:
    width = max(len(row) for row in matrix)
    padded = [list(row) + [None] * (width - len(row)) for row in matrix]
    header = [" ".join(str(value or "").split()) for value in padded[0]]
    data = [(Place(row=number, page=page), [_cell(value) for value in row])
            for number, row in enumerate(padded[1:], start=2)]
    notes, questions = [], []
    if any(not item for item in header):
        notes.append("column_without_a_name")
    if _RIGHT_TO_LEFT.search(" ".join(str(value or "") for row in padded for value in row)) \
            and choices.get("direction") != "yes":
        notes.append("right_to_left_text_order_unproven")
        questions.append(Question(f"table:{name}:direction", "check_that_right_to_left_text_reads_correctly", ("yes",)))
    return finish_table(name=name, header=[item or f"column_{index + 1}" for index, item in enumerate(header)], data=data,
                        positions=list(range(1, width + 1)), place=Place(row=1, page=page),
                        region="page %d at %.0f,%.0f,%.0f,%.0f" % (page, *box), choices=choices, words=words,
                        notes=notes, questions=questions)
