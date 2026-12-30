"""Which column of a table read out of a file is about a person, and the text of a document without such cells.

One rule (`ColumnRule.columns`) for every kind of document that holds tables: Word, spreadsheets read as text, text and
CSV inside documents, web pages, PDF pages and scanned pages. A long cell broken over lines matches no mask and a person's
name never does, so the cells are closed by their column before any text is cut, indexed or shown.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import replace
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
        self._address = re.compile(str(svc.engine_setting("generated_measures", "address_value_pattern")), re.IGNORECASE)
        ingest = lambda key: str(svc.engine_setting("doc_ingest", key))
        self._empty = ingest("table_empty_cell_token")
        self._nested_cell, self._nested_row = ingest("nested_table_cell_separator"), ingest("nested_table_row_separator")
        self._heading_lines = int(svc.engine_setting("doc_ingest", "table_heading_lines"))
        self._address_share = float(svc.engine_setting("generated_measures", "address_value_share"))
        self._field_words = int(svc.engine_setting("doc_ingest", "table_field_max_words"))

    def private(self, name: str, values: Iterable[Any], table: str = "", whole: bool = True) -> bool:
        """By its name, by a value that is contact data (also one broken over lines), or a column of who did something."""
        if self.policy.name_match(name) or self._gm.is_personal(name, self._settings, table):
            return True
        texts = [str(value).strip() for value in values if value is not None and str(value).strip()]
        # whole=False (a table written in text): the masks hide a whole contact value in its cell, so only a value they can
        # not see, one broken over lines, closes the column
        if any(self.policy.value_class("".join(text.split())) and (whole or not self.policy.value_class(text)
                                                                    and self.policy.mask_text(text) == text)
               or whole and self.policy.value_class(text) for text in texts):
            return True
        # street addresses are contact data under every heading, also under none
        if texts and sum(bool(self._address.search(text)) for text in texts) >= self._address_share * len(texts):
            return True
        return (self._evidence._says_who(name, self._rules, self._settings)  # noqa: SLF001
                and self._evidence._read_like_names(texts, self._rules))  # noqa: SLF001


    def columns(self, matrix: Sequence[Sequence[Any]], table: str = "", whole: bool = True) -> tuple[set[int], bool]:
        """(the private columns, is the first line a heading) of a table given as its lines of cells."""
        rows = [["" if cell is None or str(cell).strip() == self._empty else " ".join(str(cell).split()) for cell in row]
                for row in matrix]
        width = max((len(row) for row in rows), default=0)
        rows = [row + [""] * (width - len(row)) for row in rows]
        if not rows or width == 0:
            return set(), True
        heading = not _holds_data(rows[0])
        # a heading over two or three lines (or a title line above it): every early line without figures may name
        heads = [rows[0]] + [row for row in rows[1:self._heading_lines] if not _holds_data(row)]
        private = set()
        for index in range(width):
            values = [row[index] for row in (rows[1:] if heading else rows)]
            names = [row[index] for row in heads if row[index]]
            names += [" ".join(names)] if len(names) > 1 else []
            if any(self.private(name, values, table, whole) for name in names or [""]):
                private.add(index)
            elif not heading and self._by_content([value for value in values if value]):
                private.add(index)
        return private, heading

    def _by_content(self, values: Sequence[str]) -> bool:
        """No heading: a column of names (two or three words with capitals)."""
        names = [value for value in values if len(value.split()) > 1]
        return bool(names) and (len(names) >= self._rules.share * len(values)
                                and self._evidence._read_like_names(names, self._rules))  # noqa: SLF001

    def closed(self, matrix: Sequence[Sequence[str]], table: str = "") -> list[list[str]]:
        """The same lines with every cell of a private column replaced by the empty-cell mark. Heading words stay."""
        private, heading = self.columns(matrix, table, whole=False)
        out = []
        for number, row in enumerate(matrix):
            made = []
            for index, cell in enumerate(row):
                said = cell.strip()
                if index in private and said and not (heading and number == 0) and not (
                        number < self._heading_lines and self._is_heading_word(said, table)):
                    made.append(self._empty)
                else:
                    made.append(self._nested(cell, table))
            out.append(made)
        return out

    def _is_heading_word(self, text: str, table: str) -> bool:
        return not _holds_data([text]) and bool(self.policy.name_match(text)
                                                or self._gm.is_personal(text, self._settings, table))

    def _nested(self, cell: str, table: str) -> str:
        """A table inside a table cell stands on one line in its cell."""
        if self._nested_cell not in cell or self._nested_row not in cell:
            return cell
        rows = [row.split(self._nested_cell) for row in cell.split(self._nested_row)]
        return self._nested_row.join(self._nested_cell.join(row) for row in self.closed(rows, table))

    def close_text(self, text: str, table: str = "") -> str:
        """Running text stays as it is; the tables written in it (tabs, pipes, commas, semicolons) lose private cells."""
        lines = text.split("\n")
        for delimiter, records in self._tables(lines):
            for (first, last, cells), new in zip(records, self.closed([record[2] for record in records], table)):
                if new != cells:
                    _write(lines, first, last, delimiter, new)
        return "\n".join(lines)

    def close_masked(self, original: str, masked: str, mask: Any, table: str = "") -> str:
        """The masked text without the private cells. The columns are decided from the text as read, and the masks have
        seen every cell (a number split over cells is only found so); a cell they hid as a whole keeps their mark."""
        lines, out = original.split("\n"), masked.split("\n")
        for delimiter, records in self._tables(lines):
            made = self.closed([record[2] for record in records], table)
            changed = [(record, new) for record, new in zip(records, made) if new != record[2]]
            if not changed:
                continue
            # a mask that joined wrapped lines of the running text above moved the table up by as many lines
            shift = next((shift for shift in dict.fromkeys((0, len(out) - len(lines)))
                          if all(_same_record(out, record, new, shift, delimiter, mask) for record, new in changed)), None)
            if shift is None:  # the masks changed the shape of the table: close first, then mask
                return str(mask(self.close_text(original, table)))
            for (first, last, cells), new in changed:
                now = _cells(out[first + shift:last + shift], delimiter)
                _write(out, first + shift, last + shift, delimiter,
                       [seen if done == was or _MARK.fullmatch(seen.strip()) else str(mask(done))
                        for was, done, seen in zip(cells, new, now)])
        return "\n".join(out)

    def _tables(self, lines: Sequence[str]) -> Iterable[tuple[str, list[tuple[int, int, list[str]]]]]:
        start = 0
        while start < len(lines):
            found = self._block(lines, start)
            if found is None:
                start += 1
                continue
            yield found
            start = found[1][-1][1]

    def _block(self, lines: Sequence[str], start: int) -> tuple[str, list[tuple[int, int, list[str]]]] | None:
        """(delimiter, [(first line, line after, cells)]) of the table that starts at this line, two lines or more."""
        head = lines[start].rstrip("\r")
        for delimiter in ("\t", "|", ";", ","):
            if delimiter not in head:
                continue
            records: list[tuple[int, int, list[str]]] = []
            if delimiter in "\t|":
                end = start
                while end < len(lines) and delimiter in lines[end]:
                    records.append((end, end + 1, lines[end].rstrip("\r").split(delimiter)))
                    end += 1
            else:
                reader = csv.reader((lines[number].rstrip("\r") + "\n" for number in range(start, len(lines))), delimiter=delimiter,
                                    skipinitialspace=True)
                at = start
                try:
                    for cells in reader:
                        if (len(cells) < 2 or (records and len(cells) != len(records[0][2]))
                                or any(len(cell.split()) > self._field_words for cell in cells)):
                            break
                        records.append((at, start + reader.line_num, cells))
                        at = start + reader.line_num
                except csv.Error:
                    pass
            if len(records) > 1:
                return delimiter, records
        return None


_MARK = re.compile(r"\[[^\[\]]+\]")  # what a mask writes instead of a whole cell


def _cells(lines: Sequence[str], delimiter: str) -> list[str]:
    """The cells of one record that stands on these lines."""
    if delimiter in "\t|":
        return lines[0].rstrip("\r").split(delimiter) if len(lines) == 1 else []
    text = "\n".join(line.rstrip("\r") for line in lines)
    return next(csv.reader(io.StringIO(text), delimiter=delimiter, skipinitialspace=True), [])


def _same_record(out: Sequence[str], record: tuple, new: Sequence[str], shift: int, delimiter: str, mask: Any) -> bool:
    """Whether the masked lines at this place are this record: as many cells, its public cells as read or masked."""
    first, last, cells = record
    if first + shift < 0 or last + shift > len(out):
        return False
    now = _cells(out[first + shift:last + shift], delimiter)
    return len(now) == len(cells) and all(done != was or seen in (was, str(mask(was))) or _MARK.fullmatch(seen.strip())
                                          for was, done, seen in zip(cells, new, now))


def _write(lines: list[str], first: int, last: int, delimiter: str, cells: Sequence[str]) -> None:
    """One record written back; a record of several lines keeps its number of lines."""
    end = "\r" if lines[last - 1].endswith("\r") else ""
    written = io.StringIO()
    if delimiter in ",;":
        csv.writer(written, delimiter=delimiter, lineterminator="").writerow(cells)
    else:
        written.write(delimiter.join(cells))
    lines[first:last] = [written.getvalue() + end] + [end] * (last - first - 1)


def _holds_data(row: Sequence[str]) -> bool:
    return any("@" in cell or any(char.isdigit() for char in cell) for cell in row)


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
                columns = sorted(rule.columns(padded, name)[0])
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


def scan_private(words: Sequence[Any], *, svc: ConfigService, policy: Any, name: str = "") -> tuple[list, tuple]:
    """A scanned page: (the words outside its tables with a private column, the words of the private cells)."""
    from autorag.engine import scan_table
    from autorag.engine.ocr_reader import group_lines

    setting = lambda key: svc.engine_setting("sources_admin", key)
    rule = ColumnRule(svc, policy)
    lines = group_lines(words, line_tolerance=int(setting("ocr_line_tolerance_px")))
    cells = [scan_table._cells(line, float(setting("ocr_cell_gap_ratio"))) for line in lines]  # noqa: SLF001
    tables: list[list[int]] = []  # the line numbers of each run of lines with two cells or more, and its next lines
    for number, line in enumerate(lines):
        previous = tables[-1] if tables and tables[-1][-1] == number - 1 else None
        height = max(word.height for word in line)
        near = previous and min(w.top for w in line) - max(w.top + w.height for w in lines[number - 1]) <= height
        if len(cells[number]) > 1:
            previous.append(number) if previous else tables.append([number])
        elif near:
            previous.append(number)
    dropped, secret = set(), []
    for run in (run for run in tables if len(run) > 1):
        widest = max((cells[n] for n in run[:3]), key=len)
        spans = [(cell[0].left, cell[-1].left + cell[-1].width) for cell in widest]
        matrix, placed = [], []
        for number in run:
            found: list[list] = [[] for _ in spans]
            for cell in cells[number]:
                found[scan_table._column(cell, spans)] += cell  # noqa: SLF001
            placed.append(found)
            matrix.append([" ".join(word.text for word in cell) for cell in found])
        private, heading = rule.columns(matrix, name)
        if not private:
            continue
        secret += [word for found in placed[1 if heading else 0:] for index in private for word in found[index]]
        dropped.update(id(word) for number in run for word in lines[number])
    return [word for word in words if id(word) not in dropped], tuple(secret)


def close_sections(original: Sequence[Any], masked: Sequence[Any], *, svc: ConfigService, policy: Any, mask: Any,
                   name: str = "") -> tuple:
    """The one place every document passes: the tables in the text of its sections lose their private cells."""
    rule = ColumnRule(svc, policy)
    return tuple(made if made.unreadable or made.method == "ocr"
                 else replace(made, text=rule.close_masked(read.text, made.text, mask, name))
                 for read, made in zip(original, masked))
