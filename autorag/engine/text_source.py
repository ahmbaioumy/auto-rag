"""CSV and text files: encoding and separator are proposed with a reason and a preview, or chosen by the admin."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine import excel_source
from autorag.engine.source_rows import Broken, Place, Question, ReadError, Table, TextBlock, finish_table

ENCODINGS = ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1256", "cp1252")
SEPARATORS = (",", ";", "\t", "|")
_ARABIC = re.compile("[\u0600-\u06ff]")


@dataclass(frozen=True)
class EncodingProposal:
    encoding: str  # the proposal (or the admin's choice)
    certain: bool  # False: the admin has to choose before anything is read
    reason: str
    candidates: tuple[tuple[str, tuple[str, ...]], ...]  # (encoding, first lines as this encoding shows them)


@dataclass(frozen=True)
class TextFileRead:
    encoding: EncodingProposal
    separator: str
    separator_reason: str
    questions: tuple[Question, ...]
    table: Table | None
    text_above: tuple[TextBlock, ...]
    fingerprint: str


_FILE_REASONS = {"MISSING": "source_missing", "LOCKED": "source_locked", "UNREADABLE": "source_unreadable",
                 "CHANGED-DURING-READ": "source_changed_during_read"}


def file_bytes(path: str | Path | bytes, max_bytes: int) -> tuple[bytes, str]:
    """Read once from a path or in-memory upload; no partial or oversized content is returned."""
    if isinstance(path, bytes):
        if len(path) > max_bytes:
            raise ReadError("size_limit_exceeded")
        return path, hashlib.sha256(path).hexdigest()
    source = Path(path)
    try:
        size = source.stat().st_size
    except FileNotFoundError as exc:
        raise ReadError("source_missing") from exc
    except OSError as exc:
        raise ReadError("source_unreadable") from exc
    if size > max_bytes:
        raise ReadError("size_limit_exceeded")
    try:
        content, fingerprint = excel_source._snapshot(source)
    except excel_source.WorkbookReadError as exc:
        raise ReadError(_FILE_REASONS.get(str(exc).removeprefix("UI-SOURCE-EXCEL-"), "source_unreadable")) from exc
    if len(content) > max_bytes:
        raise ReadError("size_limit_exceeded")
    return content, fingerprint["sha256"]


def _decodes(content: bytes, encoding: str) -> str | None:
    try:
        text = content.decode(encoding)
    except (UnicodeError, LookupError):
        return None
    return None if "\x00" in text else text.lstrip("\ufeff")


def _lines(text: str, limit: int) -> tuple[str, ...]:
    return tuple(text[:limit * 400].splitlines()[:limit])


def propose_encoding(content: bytes, preview_lines: int, chosen: str = "") -> EncodingProposal:
    def only(encoding: str, certain: bool, reason: str) -> EncodingProposal:
        text = _decodes(content, encoding)
        if text is None:
            raise ReadError("encoding_does_not_fit_the_file")
        return EncodingProposal(encoding, certain, reason, ((encoding, _lines(text, preview_lines)),))

    if chosen:
        if chosen not in ENCODINGS:
            raise ReadError("encoding_not_supported")
        return only(chosen, True, "chosen_by_admin")
    if content.startswith(b"\xef\xbb\xbf"):
        return only("utf-8-sig", True, "utf8_mark_at_the_start")
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return only("utf-16", True, "utf16_mark_at_the_start")

    def question(names: Sequence[str], reason: str) -> EncodingProposal:
        shown = tuple((name, _lines(text, preview_lines)) for name in names if (text := _decodes(content, name)) is not None)
        if not shown:
            raise ReadError("encoding_unknown")
        return EncodingProposal(shown[0][0], False, reason, shown)

    if b"\x00" in content:
        little, big = content[1::2].count(0), content[0::2].count(0)
        names = ("utf-16-le", "utf-16-be") if little >= big else ("utf-16-be", "utf-16-le")
        return question(names, "looks_like_utf16_without_a_mark")
    if _decodes(content, "utf-8") is not None:
        return only("utf-8", True, "all_bytes_are_valid_utf8")
    arabic = _decodes(content, "cp1256") or ""
    high = sum(byte >= 0x80 for byte in content)
    # Arabic text is runs of letters; accented Latin letters stand alone between plain letters
    in_runs = sum(len(run) for run in re.findall("[\u0600-\u06ff]{2,}", arabic))
    if in_runs * 2 >= high:
        return question(("cp1256", "cp1252"), "not_utf8_and_the_other_letters_form_arabic_words")
    return question(("cp1252", "cp1256"), "not_utf8_and_the_other_letters_stand_alone_as_in_western_european_text")


def _records(text: str, separator: str) -> list[list[str]]:
    try:
        return list(csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True))
    except csv.Error as exc:
        raise ReadError("csv_quotes_or_fields_unreadable") from exc


def propose_separator(text: str) -> tuple[str, str, tuple[str, ...]]:
    """(separator or "", reason, candidates). A separator must split the line of names; two that fit are a question."""
    lines = text[:262144].splitlines()[:1000]
    fitting, lenient, splitting = [], [], []
    lines = [line for line in lines if line.strip()]
    split = {separator: list(csv.reader(lines, delimiter=separator)) for separator in SEPARATORS}
    # the line of names is the first line that any separator splits (title lines above it stay whole)
    named = next((index for index in range(len(lines[:20]))
                  if any(index < len(rows) and len(rows[index]) > 1 for rows in split.values())), 0)
    for separator in SEPARATORS:
        rows = split[separator]
        if len(rows) <= named:
            continue
        width = len(rows[named])
        if width < 2:
            continue
        body = rows[named:]
        splitting.append((separator, width, sum(len(row) == width for row in body) / len(body)))
        same = sum(len(row) == width for row in body) / len(body)
        if same >= 0.8:
            fitting.append((separator, width, same))
        elif all(len(row) <= width for row in body):
            lenient.append((separator, width, same))
    found = fitting or lenient or splitting  # uneven records are named later, row by row
    if len(found) == 1:
        separator, width, same = found[0]
        return separator, f"splits the names into {width} columns and {same:.0%} of the first lines the same way", (separator,)
    if not found:
        return "", "no_separator_splits_the_line_of_names", SEPARATORS
    return "", "more_than_one_separator_fits", tuple(item[0] for item in found)


def read_delimited(path: str | Path | bytes, *, name: str, max_bytes: int, max_rows: int, max_columns: int, preview_rows: int,
                   total_words: Sequence[str], choices: Mapping[str, Any] | None = None) -> TextFileRead:
    """choices: encoding, separator, header_line (1-based; 0 = no names), totals, columns{position: {...}}."""
    choices = dict(choices or {})
    content, fingerprint = file_bytes(path, max_bytes)
    encoding = propose_encoding(content, preview_rows, str(choices.get("encoding") or ""))
    if not encoding.certain:
        question = Question("encoding", encoding.reason, tuple(item[0] for item in encoding.candidates))
        return TextFileRead(encoding, "", "", (question,), None, (), fingerprint)
    text = _decodes(content, encoding.encoding)
    if text is None:
        raise ReadError("encoding_does_not_fit_the_file")
    chosen = str(choices.get("separator") or "")
    if chosen:
        separator, reason, candidates = chosen, "chosen_by_admin", (chosen,)
    else:
        separator, reason, candidates = propose_separator(text)
    if not separator:
        return TextFileRead(encoding, "", reason, (Question("separator", reason, candidates),), None, (), fingerprint)
    records = _records(text, separator)
    numbered = [(number, row) for number, row in enumerate(records, start=1) if any(value.strip() for value in row)]
    if not numbered:
        raise ReadError("file_has_no_table")
    if len(numbered) > max_rows:
        raise ReadError("size_limit_exceeded")
    wanted = choices.get("header_line")
    if wanted is None:
        start = excel_source._header_index(numbered)
        header_line, header = numbered[start]
    elif int(wanted) == 0:
        start, header_line, header = -1, 0, []
    else:
        matches = [index for index, (number, _row) in enumerate(numbered) if number == int(wanted)]
        if not matches:
            raise ReadError("header_line_not_found")
        start = matches[0]
        header_line, header = numbered[start]
    above = tuple(TextBlock(" ".join(value for value in row if value.strip()), Place(row=number))
                  for number, row in numbered[:max(start, 0)])
    body = numbered[start + 1:]
    width = len(header) if header else max(len(row) for _number, row in body or numbered)
    while header and width and not header[width - 1].strip() and all(len(row) < width or not row[width - 1].strip()
                                                                     for _number, row in body):
        width -= 1  # separators at the end of every line are no columns
    if width > max_columns:
        raise ReadError("size_limit_exceeded")
    notes: list[str] = []
    names = []
    for index in range(width):
        written = header[index].strip() if index < len(header) else ""
        if not written and header:
            notes.append("column_without_a_name")
        names.append(written or f"column_{index + 1}")
    data = []
    for number, row in body:
        if any(value.strip() for value in row[width:]):
            notes.append("csv_record_longer_than_header")
            cells: list[Any] = [Broken("record_longer_than_header")] * width
        else:
            cells = list(row[:width])
            if len(cells) < width:
                notes.append("short_csv_record_error")
                cells += [Broken("field_missing_in_a_short_record")] * (width - len(cells))
        data.append((Place(row=number), cells))
    table = finish_table(name=name, header=names, data=data, positions=list(range(1, width + 1)),
                         place=Place(row=header_line or None), region=f"line {header_line}", choices=choices,
                         words=total_words, notes=notes)
    return TextFileRead(encoding, separator, reason, table.questions, table, above, fingerprint)


def read_text_file(path: str | Path | bytes, *, max_bytes: int, preview_lines: int,
                   encoding: str = "") -> tuple[EncodingProposal, str | None, str]:
    """(proposal, the text or None while the encoding is a question, fingerprint) for txt and markdown."""
    content, fingerprint = file_bytes(path, max_bytes)
    proposal = propose_encoding(content, preview_lines, encoding)
    return proposal, _decodes(content, proposal.encoding) if proposal.certain else None, fingerprint
