"""Which column of a table read out of a file is about a person, and the page words of a document without such cells.

A PDF page gives every table cell a second time as plain page words, where no column is known: a long cell broken over lines
matches no mask, a person's name never does. A page whose table has such a column is therefore read without its table.
"""

from __future__ import annotations

import io
import re
from typing import Any, Iterable, Mapping, Sequence

from autorag.engine.config import ConfigService


class ColumnRule:
    """One rule for the typed table and for the page words, so both hide the same columns."""

    def __init__(self, svc: ConfigService, policy: Any):
        from autorag.engine import generated_measures as gm  # late: these two pull in the whole measure judgment
        from autorag.engine import person_evidence

        self._gm, self._evidence, self.policy = gm, person_evidence, policy
        self._settings = gm.Settings.read(svc)
        self._rules = person_evidence._Rules(svc)  # noqa: SLF001

    def private(self, name: str, values: Iterable[Any], table: str = "") -> bool:
        """By its name, by a value that is contact data (also one broken over lines), or a column of who did something."""
        if self.policy.name_match(name) or self._gm.is_personal(name, self._settings, table):
            return True
        texts = [str(value).strip() for value in values if value is not None and str(value).strip()]
        if any(self.policy.value_class(form) for text in texts for form in (text, "".join(text.split()))):
            return True
        return (self._evidence._says_who(name, self._rules, self._settings)  # noqa: SLF001
                and self._evidence._read_like_names(texts, self._rules))  # noqa: SLF001


def _overlaps(word: Mapping[str, Any], low: float, high: float) -> bool:
    return word["bottom"] > low and word["top"] < high


def _without_tables(words: Sequence[Mapping[str, Any]], tables: Sequence[tuple[tuple, list[tuple[float, float]]]]) -> list:
    """The words that are no part of a table: nothing on the height of a table (a cell too long for its border runs on to
    the side), and below it nothing that hangs on a private column as its next line."""
    kept = [word for word in words
            if not any(_overlaps(word, box[1], box[3]) for box, _private in tables)]
    for box, private in tables:
        for left, right in private:
            floor = box[3]
            for word in sorted((w for w in kept if w["top"] >= box[3] - 1 and w["x1"] > left and w["x0"] < right),
                               key=lambda item: item["top"]):
                if word["top"] - floor > word["bottom"] - word["top"]:
                    break
                floor = max(floor, word["bottom"])
                kept = [other for other in kept if abs(other["top"] - word["top"]) > 3]
    return kept


def pdf_private_pages(raw: bytes, *, svc: ConfigService, policy: Any, name: str = "") -> dict[int, str]:
    """{page number: its words without the tables} for every page with a table that has a private column."""
    import pdfplumber

    from autorag.engine import pdf_source

    rule = ColumnRule(svc, policy)
    out: dict[int, str] = {}
    with pdfplumber.open(io.BytesIO(raw)) as document:
        for number, page in enumerate(document.pages, start=1):
            found, any_private = [], False
            for item in page.find_tables():
                matrix = item.extract()
                if len(matrix) < 2:
                    continue
                width = max(len(row) for row in matrix)
                padded = [list(row) + [None] * (width - len(row)) for row in matrix]
                columns = [index for index in range(width)
                           if rule.private(" ".join(str(padded[0][index] or "").split()),
                                           (row[index] for row in padded[1:]), name)]
                spans = []
                for index in columns:
                    cells = [row.cells[index] for row in item.rows if index < len(row.cells) and row.cells[index]]
                    spans += [(min(c[0] for c in cells), max(c[2] for c in cells))] if cells else []
                any_private = any_private or bool(columns)
                found.append((item.bbox, spans))
            if any_private:
                words = _without_tables(page.extract_words(), found)
                lines, _two = pdf_source._reading_order(words, float(page.width))  # noqa: SLF001
                out[number] = "\n".join(line.text for line in lines).strip()
            page.close()
    return out


def scan_text_without_private(text: str, words: Sequence[Any], *, svc: ConfigService, policy: Any, name: str = "") -> str:
    """A scanned page: its lines that hold a word of a private cell are left out."""
    from autorag.engine import scan_table

    section = type("Scanned", (), {"method": "ocr", "ocr_words": tuple(words)})()
    rule = ColumnRule(svc, policy)
    hidden: set[str] = set()
    for table in scan_table.file_tables([section], svc):
        for index, header in enumerate(table.header):
            values = [row.cells[index].text for row in table.rows if index < len(row.cells)]
            if rule.private(header, values, name):
                hidden.update(token.casefold() for value in values for token in re.findall(r"\w{2,}", value))
    if not hidden:
        return text
    return "\n".join(line for line in text.split("\n")
                     if not hidden.intersection(token.casefold() for token in re.findall(r"\w{2,}", line)))
