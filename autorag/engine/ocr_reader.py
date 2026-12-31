"""Offline Tesseract reader for raster pages and picture files."""

from __future__ import annotations

import csv
import base64
from functools import cache
import hashlib
import io
import json
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Iterable


@dataclass(frozen=True)
class OCRWord:
    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float
    review_crop: str | None = None
    unsure: str = ""  # why a number of this word may not be used; empty = the readings agree
    doubt: bool = False  # a word without a number that another reading reads differently (asked in tables only)
    confirmed: bool = False  # the total line of its column confirms the number whatever the confidence says
    alternate_text: str = ""  # the second OCR reading at this place, when it differs
    readings_agree: bool = False  # at least one second reading found this number in the same form
    other_texts: tuple[str, ...] = ()  # what each further reading read at this place ("" = nothing)
    proposal: str = ""  # the value to fill in for the admin where one reading differs; never used without the admin


@dataclass(frozen=True)
class NumericProposal:
    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float
    usable: bool


@dataclass(frozen=True)
class OCRTableProposal:
    left: int
    top: int
    width: int
    height: int
    rows: tuple[tuple[OCRWord, ...], ...]


class OCRUnavailable(RuntimeError):
    """Tesseract is missing, invalid, or could not read the page."""

    def __init__(self, reason: str, *, program_unavailable: bool = False):
        self.program_unavailable = program_unavailable
        super().__init__(reason)


_PROCESS_LOCK = threading.Lock()
_WHITE = 255  # paper colour of a grey picture
_SINGLE_LINE_MODE = 7  # the program's page layout mode "the picture is one line of text"
_NUMBER_RE = re.compile(r"(?<!\d)[+-]?\d(?:[\d,.]*\d)?%?")
_RTL_RE = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
# A letter that looks like a digit inside or beside digits: "9O3", "l2", "5I".
_MIXED_RE = re.compile(r"\d[OoIlSBZ|]+\d|\d[OoIl|]+(?![^\W\d])|(?<![^\W\d])[OoIl|]+\d")
_SPLIT_LEFT_RE = re.compile(r"(?:\d[.,\u066b\u066c]?|^[+\-\u2212])$")
_SPLIT_RIGHT_RE = re.compile(r"^[.,\u066b\u066c]?\d")
_BROKEN_LEFT_RE = re.compile(r"\d[.,\u066b]$")
_BROKEN_RIGHT_RE = re.compile(r"\d+%?$")
# Commas group digits by three (or by two before the last three). "444,39" is a misread point or a decimal comma,
# and dropping the comma would make it a hundred times too large.
_GROUPED_RE = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?%?")


def parse_tsv(value: str) -> tuple[OCRWord, ...]:
    rows = csv.DictReader(io.StringIO(value), delimiter="\t", quoting=csv.QUOTE_NONE)
    words = []
    for row in rows:
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        try:
            confidence = float(row["conf"])
            left, top, width, height = (int(row[key]) for key in ("left", "top", "width", "height"))
        except (KeyError, TypeError, ValueError) as exc:
            raise OCRUnavailable("ocr_output_invalid") from exc
        words.append(OCRWord(row["text"].strip(), left, top, width, height, confidence))
    return tuple(words)


def _is_unsure(word: OCRWord, minimum_confidence: float) -> bool:
    return bool(word.unsure) or (not word.confirmed and word.confidence < minimum_confidence
                                 and bool(_NUMBER_RE.search(word.text)))


def numeric_proposals(words: Iterable[OCRWord], *, minimum_confidence: float) -> tuple[NumericProposal, ...]:
    out = []
    for word in words:
        for match in _NUMBER_RE.finditer(word.text):
            out.append(NumericProposal(match.group(), word.left, word.top, word.width, word.height,
                                       word.confidence, not _is_unsure(word, minimum_confidence)))
    return tuple(out)


def group_lines(words: Iterable[OCRWord], *, line_tolerance: int) -> list[list[OCRWord]]:
    """Words of one printed line, left to right. A word is joined to the line whose right-most word is at
    nearly the same height, so that a slightly turned scan keeps its table rows."""
    lines: list[list[OCRWord]] = []
    for word in sorted(words, key=lambda item: (item.left, item.top)):
        middle = word.top + word.height / 2
        near = []
        for line in lines:
            last = line[-1]
            distance = abs(middle - (last.top + last.height / 2))
            if distance <= max(line_tolerance, max(word.height, last.height) / 2):
                near.append((distance, len(near), line))
        if near:
            min(near)[2].append(word)
        else:
            lines.append([word])
    return sorted(lines, key=lambda line: line[0].top + line[0].height / 2)


def _overlap(first: OCRWord, second: OCRWord) -> bool:
    width = min(first.left + first.width, second.left + second.width) - max(first.left, second.left)
    height = min(first.top + first.height, second.top + second.height) - max(first.top, second.top)
    smaller = min(first.width * first.height, second.width * second.height)
    return width > 0 and height > 0 and smaller > 0 and width * height >= smaller / 2


def _decimal(text: str) -> Decimal | None:
    plain = text.rstrip("%").replace(",", "").replace("\u066c", "").replace("\u066b", ".")
    try:
        return Decimal(plain)
    except InvalidOperation:
        return None


def _same(text: str) -> object:
    """"225.1" and "225.10" say the same; everything else is compared as it was read."""
    value = _decimal(text)
    return text if value is None else (value, text.endswith("%"))


def _value(word: OCRWord) -> Decimal | None:
    found = _NUMBER_RE.findall(word.text)
    return _decimal(found[0]) if len(found) == 1 else None


def is_total_line(line: Iterable[OCRWord], total_words: tuple[str, ...]) -> bool:
    """A total line begins or ends (right to left) with its label. The same word inside a sentence is no total."""
    words = sorted(line, key=lambda word: word.left)
    ends = " ".join(word.text.casefold() for word in (words[0], words[-1])) if words else ""
    return any(re.search(rf"(?<!\w){re.escape(label)}(?!\w)", ends) for label in total_words)


def _sum_failures(lines: list[list[OCRWord]], unsure: dict[int, str], total_words: tuple[str, ...],
                  column_tolerance: int) -> set[int]:
    """Words of a column whose total line does not fit the values above it."""
    wrong: set[int] = set()
    for index, line in enumerate(lines):
        if not is_total_line(line, total_words):
            continue
        for total in line:
            if _value(total) is None or id(total) in unsure:
                continue
            column: list[OCRWord] = []
            for above in reversed(lines[:index]):
                cell = next((word for word in above if _value(word) is not None
                             and word.left <= total.left + total.width + column_tolerance
                             and total.left <= word.left + word.width + column_tolerance), None)
                if cell is None:
                    if column:
                        break
                    continue
                column.append(cell)
            if len(column) < 2 or any(id(cell) in unsure for cell in column):
                continue
            if sum(_value(cell) for cell in column) != _value(total):
                wrong.update(id(word) for word in (*column, total))
    return wrong


def _sum_confirmed(lines: list[list[OCRWord]], unsure: dict[int, str], total_words: tuple[str, ...],
                   column_tolerance: int, agreed: set[int]) -> set[int]:
    """Words of a column whose total line fits the values above it exactly, where nothing but a low confidence spoke
    against any of them: all readings read the same and the page's own arithmetic agrees."""
    fits: set[int] = set()
    for index, line in enumerate(lines):
        if not is_total_line(line, total_words):
            continue
        for total in line:
            if _value(total) is None:
                continue
            column: list[OCRWord] = []
            for above in reversed(lines[:index]):
                cell = next((word for word in above if _value(word) is not None
                             and word.left <= total.left + total.width + column_tolerance
                             and total.left <= word.left + word.width + column_tolerance), None)
                if cell is None:
                    if column:
                        break
                    continue
                column.append(cell)
            if len(column) < 2 or any(unsure.get(id(cell), "low_confidence") != "low_confidence"
                                      or id(cell) not in agreed for cell in (*column, total)):
                continue
            if sum(_value(cell) for cell in column) == _value(total):
                fits.update(id(word) for word in (*column, total))
    return fits


def join_decimals(words: Iterable[OCRWord], *, line_tolerance: int) -> list[OCRWord]:
    """"455." and "96" close beside each other are the one number 455.96."""
    joined: list[OCRWord] = []
    for line in group_lines(words, line_tolerance=line_tolerance):
        here: list[OCRWord] = []
        for word in line:
            first = here[-1] if here else None
            if first and _BROKEN_LEFT_RE.search(first.text) and _BROKEN_RIGHT_RE.match(word.text) \
                    and word.left - (first.left + first.width) <= max(word.height, first.height):
                top = min(first.top, word.top)
                here[-1] = OCRWord(first.text + word.text, first.left, top, word.left + word.width - first.left,
                                   max(first.top + first.height, word.top + word.height) - top,
                                   min(first.confidence, word.confidence))
            else:
                here.append(word)
        joined += here
    return joined


def same_reading(first: str, second: str) -> bool:
    """Two readings of one place say the same: the same numbers, or (without a number) the same words."""
    numbers = [_same(value) for value in _NUMBER_RE.findall(first)]
    others = [_same(value) for value in _NUMBER_RE.findall(second)]
    if numbers or others:
        return numbers == others
    return " ".join(first.casefold().split()) == " ".join(second.casefold().split())


def judge_words(primary: Iterable[OCRWord], others: Iterable[Iterable[OCRWord]], *, minimum_confidence: float,
                line_tolerance: int, split_gap_ratio: float, total_words: tuple[str, ...],
                column_tolerance: int, sum_confirms: bool = False) -> tuple[OCRWord, ...]:
    """Mark every number that may not be used. No number is ever corrected.

    A number is unsure when its confidence is under the limit, when another reading of the same page reads
    something else at that place or nothing, when only another reading finds it, when it is printed as two
    words, when a letter stands among its digits, or when the total of its column does not fit."""
    words = join_decimals(primary, line_tolerance=line_tolerance)
    confirmed: set[int] = set()
    others = [join_decimals(reading, line_tolerance=line_tolerance) for reading in others]
    unsure: dict[int, str] = {}
    for word in words:
        found = _NUMBER_RE.findall(word.text)
        if _MIXED_RE.search(word.text):
            unsure[id(word)] = "letters_among_digits"
        if not found:
            continue
        if word.confidence < minimum_confidence:
            unsure[id(word)] = "low_confidence"
        if any("," in number and not _GROUPED_RE.fullmatch(number) for number in found):
            unsure[id(word)] = "number_form"
        for reading in others:
            same_place = sorted((item for item in reading if _overlap(word, item)), key=lambda item: item.left)
            read = [value for item in same_place for value in _NUMBER_RE.findall(item.text)]
            if [_same(value) for value in read] != [_same(value) for value in found]:
                if unsure.get(id(word), "low_confidence") == "low_confidence":
                    unsure[id(word)] = "readings_differ"
    for reading in others:
        for item in reading:
            if not _NUMBER_RE.search(item.text):
                continue
            here = [word for word in words if _overlap(word, item)]
            if any(_NUMBER_RE.search(word.text) for word in here):
                continue
            if here:
                for word in here:
                    unsure.setdefault(id(word), "one_reading_only")
            else:
                added = replace(item, unsure="one_reading_only")
                words.append(added)
                unsure[id(added)] = added.unsure
    doubtful = {id(word) for word in words if not _NUMBER_RE.search(word.text) and any(
        [item.text.casefold() for item in sorted((i for i in reading if _overlap(word, i)), key=lambda i: i.left)]
        != [word.text.casefold()] for reading in others)}
    lines = group_lines(words, line_tolerance=line_tolerance)
    for line in lines:
        for first, second in zip(line, line[1:]):
            gap = second.left - (first.left + first.width)
            if (gap <= split_gap_ratio * max(first.height, second.height)
                    and _SPLIT_LEFT_RE.search(first.text) and _SPLIT_RIGHT_RE.search(second.text)):
                for word in (first, second):
                    unsure.setdefault(id(word), "split_number")
    def agrees(word: OCRWord) -> bool:
        numbers = [_same(value) for value in _NUMBER_RE.findall(word.text)]
        return bool(numbers and others) and all(
            [_same(value) for item in reading if _overlap(word, item) for value in _NUMBER_RE.findall(item.text)]
            == numbers for reading in others)

    agreed = {id(word) for word in words if agrees(word)}
    if sum_confirms:
        for ident in _sum_confirmed(lines, unsure, total_words, column_tolerance, agreed):
            unsure.pop(ident, None)
            confirmed.add(ident)
    for ident in _sum_failures(lines, unsure, total_words, column_tolerance):
        unsure.setdefault(ident, "total_does_not_fit")
    def alternate(word: OCRWord) -> str:
        for reading in others:
            placed = sorted((item for item in reading if _overlap(word, item)), key=lambda item: item.left)
            text = " ".join(item.text for item in placed)
            if text:
                return text
        return ""

    def each(word: OCRWord) -> tuple[str, ...]:
        return tuple(" ".join(item.text for item in sorted((i for i in reading if _overlap(word, i)),
                                                           key=lambda item: item.left)) for reading in others)

    return tuple(replace(word, unsure=unsure.get(id(word), word.unsure), doubt=id(word) in doubtful,
                         other_texts=each(word),
                         alternate_text=alternate(word),
                         readings_agree=agrees(word),
                         confirmed=id(word) in confirmed and id(word) not in unsure)
                 if id(word) in unsure or id(word) in doubtful or id(word) in confirmed else word for word in words)


def text_from_words(words: Iterable[OCRWord], *, line_tolerance: int, minimum_confidence: float,
                    unverified_number: str) -> tuple[str, tuple[NumericProposal, ...]]:
    """The page as plain text. Nothing is written into the text about the scan (that is carried beside it);
    only a number that may not be used is replaced."""
    words = tuple(words)
    proposals = numeric_proposals(words, minimum_confidence=minimum_confidence)
    rendered = []
    for line in group_lines(words, line_tolerance=line_tolerance):
        if any(_RTL_RE.search(word.text) for word in line):
            line = line[::-1]
        rendered.append(" ".join(unverified_number if _is_unsure(word, minimum_confidence) else word.text
                                 for word in line))
    return "\n".join(rendered), proposals


def page_review(words: Iterable[OCRWord], *, minimum_confidence: float, page: str,
                maximum_numbers: int) -> dict[str, object] | None:
    """One question for one page: all its unsure numbers with their cut-out pictures."""
    unsure = [word for word in words if _is_unsure(word, minimum_confidence)]
    if not unsure:
        return None
    shown = [word for word in unsure if word.review_crop][:maximum_numbers]
    return {"page": page, "count": len(unsure),
            "numbers": [{"number": word.text, "confidence": word.confidence, "why": word.unsure or "low_confidence",
                         "image_data": word.review_crop} for word in shown]}


def table_proposals(words: Iterable[OCRWord], *, line_tolerance: int, column_tolerance: int,
                    minimum_rows: int) -> tuple[OCRTableProposal, ...]:
    candidates = [line for line in group_lines(words, line_tolerance=line_tolerance) if len(line) >= 2]
    anchors: list[tuple[float, set[int]]] = []
    for row_index, line in enumerate(candidates):
        for word in line:
            anchor = next((entry for entry in anchors if abs(entry[0] - word.left) <= column_tolerance), None)
            if anchor is None:
                anchors.append((float(word.left), {row_index}))
            else:
                anchor[1].add(row_index)
    columns = sorted((anchor for anchor in anchors if len(anchor[1]) >= minimum_rows), key=lambda item: item[0])
    if len(columns) < 2:
        return ()
    eligible = [line for line in candidates if all(any(abs(word.left - anchor[0]) <= column_tolerance for word in line)
                                                    for anchor in columns[:2])]
    if len(eligible) < minimum_rows:
        return ()
    selected = tuple(tuple(line) for line in eligible)
    left = min(word.left for line in selected for word in line)
    top = min(word.top for line in selected for word in line)
    right = max(word.left + word.width for line in selected for word in line)
    bottom = max(word.top + word.height for line in selected for word in line)
    return (OCRTableProposal(left, top, right - left, bottom - top, selected),)


def _program_folder(svc) -> Path:
    folder_name = str(svc.engine_setting("sources_admin", "ocr_folder_name"))
    if Path(folder_name).name != folder_name or folder_name in (".", ".."):
        raise OCRUnavailable("ocr_program_folder_setting_invalid", program_unavailable=True)
    return Path(__file__).resolve().parents[2] / folder_name


def _child(root: Path, name: str) -> Path:
    if Path(name).name != name or name in (".", ".."):
        raise OCRUnavailable("ocr_program_file_setting_invalid", program_unavailable=True)
    return root / name


@cache
def _verified_program_cached(folder_name: str, manifest_name: str, executable_name: str, data_folder_name: str,
                             english_data_name: str, arabic_data_name: str,
                             program_state: tuple[int, int] | None) -> tuple[Path, Path]:
    folder = Path(folder_name)
    manifest_path = _child(folder, manifest_name)
    data_folder = _child(folder, data_folder_name)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest["sha256"]
        manifest_key = manifest_path.relative_to(folder).as_posix()
        actual_files = {item.relative_to(folder).as_posix() for item in folder.rglob("*")
                        if item.is_file() and item.relative_to(folder).as_posix() != manifest_key}
        if set(entries) != actual_files:
            raise OCRUnavailable("ocr_program_checksum_invalid", program_unavailable=True)
        required = [_child(folder, executable_name), _child(data_folder, english_data_name),
                    _child(data_folder, arabic_data_name)]
        root = folder.resolve()
        for relative, expected in entries.items():
            item = (folder / relative).resolve()
            if not item.is_relative_to(root) or not item.is_file():
                raise OCRUnavailable("ocr_program_checksum_invalid", program_unavailable=True)
            digest = hashlib.sha256(item.read_bytes()).hexdigest()
            if expected != digest:
                raise OCRUnavailable("ocr_program_checksum_invalid", program_unavailable=True)
        if any(item.relative_to(folder).as_posix() not in entries for item in required):
            raise OCRUnavailable("ocr_program_checksum_invalid", program_unavailable=True)
    except OCRUnavailable:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise OCRUnavailable("ocr_program_missing_or_damaged", program_unavailable=True) from exc
    return required[0], data_folder


def _verified_program(svc) -> tuple[Path, Path]:
    folder = _program_folder(svc)
    executable_name = str(svc.engine_setting("sources_admin", "ocr_executable_name"))
    # A program that was changed while the app runs is checked again before it is started: Windows can
    # answer a damaged program file with a window that nobody sees, and the start then never returns.
    try:
        state = _child(folder, executable_name).stat()
        program_state = (state.st_size, state.st_mtime_ns)
    except OSError:
        program_state = None
    return _verified_program_cached(
        str(folder), str(svc.engine_setting("sources_admin", "ocr_manifest_name")),
        executable_name,
        str(svc.engine_setting("sources_admin", "ocr_data_folder_name")),
        str(svc.engine_setting("sources_admin", "ocr_english_data_name")),
        str(svc.engine_setting("sources_admin", "ocr_arabic_data_name")),
        program_state,
    )


def _setting(svc, key: str):
    return svc.engine_setting("sources_admin", key)


def _failed_run(svc) -> OCRUnavailable:
    """A program damaged or removed while the app runs is told apart from a page that cannot be read."""
    _verified_program_cached.cache_clear()
    try:
        _verified_program(svc)
    except OCRUnavailable as exc:
        return exc
    return OCRUnavailable("ocr_page_failed")


def read_once(image, *, svc, page_mode: int, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    """One run of the program over one picture. The picture goes in through standard input and the program
    starts in its own folder, so no path with blanks or other letters is given to it as text."""
    executable, data_folder = _verified_program(svc)
    arguments = [str(executable), "stdin", "stdout", "-l", str(_setting(svc, "ocr_languages")),
                 "--tessdata-dir", data_folder.name, "--oem", str(_setting(svc, "ocr_engine_mode")),
                 "--psm", str(page_mode), "-c", "tessedit_create_tsv=1"]
    poll_interval = float(_setting(svc, "ocr_poll_interval_sec"))
    with tempfile.TemporaryFile() as feed:
        image.save(feed, format="PPM")  # PNM: the program is built without picture libraries
        feed.seek(0)
        with _PROCESS_LOCK:
            if stop is not None and stop():
                raise OCRUnavailable("ocr_stopped")
            deadline = time.monotonic() + float(_setting(svc, "ocr_page_timeout_sec"))
            try:
                process = subprocess.Popen(arguments, stdin=feed, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           shell=False, cwd=str(data_folder.parent),
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:  # missing, damaged, or held back by a virus scanner
                _verified_program_cached.cache_clear()
                raise OCRUnavailable("ocr_program_missing_or_damaged", program_unavailable=True) from exc
            try:
                while True:
                    if stop is not None and stop():
                        raise OCRUnavailable("ocr_stopped")
                    try:
                        stdout, _stderr = process.communicate(timeout=poll_interval)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            failure = _failed_run(svc)  # a damaged program can also just hang
                            raise failure if failure.program_unavailable else OCRUnavailable("ocr_page_timeout")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
    if process.returncode:
        raise _failed_run(svc)
    try:
        return parse_tsv(stdout.decode("utf-8", errors="strict"))
    except UnicodeError as exc:
        raise OCRUnavailable("ocr_output_invalid") from exc


def parse_readings(value: str) -> tuple[tuple[int, int], ...]:
    """"75:6,150:4" = further readings as (picture size in percent, page layout mode)."""
    try:
        readings = tuple((int(size), int(mode)) for size, mode in
                         (part.split(":") for part in value.split(",") if part.strip()))
    except ValueError as exc:
        raise OCRUnavailable("ocr_readings_setting_invalid", program_unavailable=True) from exc
    if not readings or any(not 25 <= size <= 400 or not 0 <= mode <= 13 for size, mode in readings):
        raise OCRUnavailable("ocr_readings_setting_invalid", program_unavailable=True)
    return readings


def read_scaled(image, *, svc, percent: int, page_mode: int,
                stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    """A further reading at another size; positions are given back in the size of the first reading."""
    ratio = percent / 100
    limit = int(_setting(svc, "ocr_max_image_pixels"))
    ratio = min(ratio, (limit / (image.width * image.height)) ** 0.5)
    other = image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))))
    try:
        words = read_once(other, svc=svc, page_mode=page_mode, stop=stop)
    finally:
        other.close()
    return tuple(replace(word, left=round(word.left / ratio), top=round(word.top / ratio),
                         width=round(word.width / ratio), height=round(word.height / ratio)) for word in words)


def judge_settings(svc) -> dict[str, object]:
    return {"minimum_confidence": float(_setting(svc, "ocr_numeric_confidence")),
            "line_tolerance": int(_setting(svc, "ocr_line_tolerance_px")),
            "split_gap_ratio": float(_setting(svc, "ocr_split_gap_ratio")),
            "total_words": tuple(part.strip().casefold() for part in str(_setting(svc, "ocr_total_words")).split(",")
                                 if part.strip()),
            "column_tolerance": int(_setting(svc, "ocr_table_column_tolerance_px")),
            "sum_confirms": bool(_setting(svc, "ocr_sum_confirms"))}


def _ink_in(pixels, box, others, dark: int) -> bool:
    """Is there a stroke in this strip that no word accounts for? A thin full-height ruling line does not count."""
    left, top, right, bottom = box
    height = bottom - top
    if right <= left or height <= 0:
        return False
    strokes = 0
    for x in range(left, right):
        found = 0
        for y in range(top, bottom):
            if pixels[x, y] < dark and not any(a <= x < c and b <= y < d for a, b, c, d in others):
                found += 1
        if 0.25 * height <= found < height:
            strokes += 1
    return strokes >= max(3, round(0.15 * height))


def _unread_mark(pixels, box, others, text: str, dark: int) -> bool:
    """Is there a decimal point, a thousands comma, a minus sign or a whole digit on the page that the read number
    does not hold? The small marks are too flat to count as a stroke; a digit never lies only at the foot or only
    at the middle of a line. More upright shapes than the number has characters means one was not read."""
    left, top, right, bottom, word_left = box
    height = bottom - top
    if right <= left or height < 8:
        return False
    columns = []
    for x in range(left, right):
        columns.append([y for y in range(top, bottom)
                        if pixels[x, y] < dark and not any(a <= x < c and b <= y < d for a, b, c, d in others)])
    start, digit_seen, shapes = None, False, 0
    # "%" can fall apart into two shapes; touching digits only make the count smaller
    expected = sum(2 if c == "%" else 1 for c in text if c not in " .,-\u2212\u066b\u066c")
    for offset, found in enumerate([*columns, []]):
        if found and start is None:
            start = offset
        if found or start is None:
            continue
        part = columns[start:offset]
        high = min(min(column) for column in part) - top
        low = max(max(column) for column in part) - top
        width, start, first = offset - start, None, start + left
        dots = sum(len(column) for column in part)
        if high >= 0.65 * height:
            if (width >= 2 and low - high >= 1 and dots >= 4 and width <= 0.4 * height
                    and first >= word_left and not any(mark in text for mark in ".,\u066b\u066c")):
                return True
        elif high >= 0.3 * height and low <= 0.8 * height:
            if (width >= max(3, 0.15 * height) and dots >= width and not digit_seen
                    and not text.startswith(("-", "\u2212"))):
                return True
        elif low - high >= 0.5 * height:
            digit_seen = True
            ruled = top >= 3 and any(pixels[x, top - 3] < dark for x in range(first, first + width))
            shapes += not ruled
    return shapes > expected


def mark_ink_beside(image, words: Iterable[OCRWord], *, reach: float, dark: int = 128,
                    mark_dark: int = 170) -> tuple[OCRWord, ...]:
    """A number with unread ink directly left or right of it may have lost digits or its sign: it is not used.
    The same holds for a point or a minus sign that the page shows and the reading does not."""
    words = tuple(words)
    if not reach:
        return words
    gray = image.convert("L")
    pixels = gray.load()
    boxes = [(w.left - 1, w.top - 1, w.left + w.width + 1, w.top + w.height + 1) for w in words]
    marked = []
    for number, word in enumerate(words):
        if not word.unsure and _NUMBER_RE.search(word.text):
            top = max(0, word.top + word.height // 8)
            bottom = min(gray.height, word.top + word.height - word.height // 8)
            span = max(1, round(reach * word.height))
            others = [box for n, box in enumerate(boxes) if n != number and box[1] < bottom and box[3] > top]
            left = (max(0, word.left - span), top, max(0, word.left - 2), bottom)
            right = (min(gray.width, word.left + word.width + 2), top, min(gray.width, word.left + word.width + span), bottom)
            whole = (left[0], max(0, word.top), min(gray.width, word.left + word.width),
                     min(gray.height, word.top + word.height), word.left - 1)
            if (_ink_in(pixels, left, others, dark) or _ink_in(pixels, right, others, dark)
                    or _unread_mark(pixels, whole, others, word.text, mark_dark)):
                word = replace(word, unsure="ink_beside", confirmed=False)
        marked.append(word)
    gray.close()
    return tuple(marked)


def _majority(word: OCRWord) -> str:
    """The number that all page readings but one saw, when the one left over reads something else or nothing.
    "" = there is no such number, or something beside the text of a reading is no part of a number."""
    readings = [word.text, *word.other_texts]
    numbers = [text.replace(" ", "") for text in readings if _NUMBER_RE.search(text)]
    for value in numbers:
        same = [text for text in numbers if same_reading(value, text)]
        if len(same) < 2 or len(same) != len(readings) - 1 or not _NUMBER_RE.fullmatch(value):
            continue
        if len(numbers) < len(readings) and not same_reading(word.text.replace(" ", ""), value):
            return ""  # the first reading saw nothing: a case that was not measured
        return value
    return ""


def _pieces(words: tuple[OCRWord, ...], *, line_tolerance: int, gap_ratio: float) -> set[int]:
    """The words with another number close beside them on their line: each may be one part of a printed number."""
    found: set[int] = set()
    for line in group_lines(words, line_tolerance=line_tolerance):
        for left, right in zip(line, line[1:]):
            if right.left - (left.left + left.width) <= gap_ratio * max(left.height, right.height) \
                    and all(any(ch.isdigit() for ch in word.text) for word in (left, right)):
                found.update((id(left), id(right)))
    return found


def cut_reading(image, word: OCRWord, *, svc, percent: int, border: int,
                stop: Callable[[], bool] | None = None) -> str:
    """One number cut out of the page, made larger and read once more as a single line."""
    from PIL import Image, ImageOps

    margin = word.height // 4
    part = image.crop((max(0, word.left - margin), max(0, word.top - margin),
                       min(image.width, word.left + word.width + margin),
                       min(image.height, word.top + word.height + margin))).convert("L")
    part = part.resize((max(1, part.width * percent // 100), max(1, part.height * percent // 100)),
                       Image.Resampling.BICUBIC)
    part = ImageOps.expand(part, border=border, fill=_WHITE)
    return "".join(item.text for item in read_once(part, svc=svc, page_mode=_SINGLE_LINE_MODE,
                                                   stop=stop)).replace(" ", "")


def propose(image, words: Iterable[OCRWord], *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    """Where the page readings differ in one of them only, the number is cut out and read once more. Only when that
    reading gives the same number, no unread mark stands beside it and no other number stands close by, is it offered to the admin filled in. The word
    stays unsure: the admin looks at the picture and decides."""
    words = tuple(words)
    percent = int(_setting(svc, "ocr_cut_reading_percent"))
    if not percent:
        return words
    border = int(_setting(svc, "ocr_cut_reading_border_px"))
    pieces = _pieces(words, line_tolerance=int(_setting(svc, "ocr_line_tolerance_px")),
                     gap_ratio=float(_setting(svc, "ocr_split_gap_ratio")))
    found: dict[int, str] = {}
    heights = sorted(word.height for word in words if _NUMBER_RE.search(word.text))
    for index, word in enumerate(words):
        value = _majority(word) if word.unsure == "readings_differ" and id(word) not in pieces else ""
        # far lower than the page's numbers: the place is empty or only dirt, nothing is offered there
        if not value or word.height * 2 < heights[len(heights) // 2]:
            continue
        again = cut_reading(image, word, svc=svc, percent=percent, border=border, stop=stop)
        if _NUMBER_RE.fullmatch(again) and same_reading(again, value):
            found[index] = value
    if not found:
        return words
    checked = mark_ink_beside(image, [replace(word, unsure="", text=found[index]) if index in found else word
                                      for index, word in enumerate(words)],
                              reach=float(_setting(svc, "ocr_ink_reach_ratio")))
    return tuple(replace(word, proposal=found[index]) if index in found and not checked[index].unsure else word
                 for index, word in enumerate(words))


def check_sure(image, words: Iterable[OCRWord], *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    """On a poor page all readings can make the same mistake. There a number is used without asking only when the
    number cut out and read alone says the same; otherwise it is asked, with both readings. A page is poor when more
    than the set share of its numbers is already doubtful. A number that the total of its column confirms stays."""
    words = tuple(words)
    limit = float(_setting(svc, "ocr_numeric_confidence"))
    numbers = [word for word in words if _NUMBER_RE.search(word.text)]
    doubted = sum(_is_unsure(word, limit) for word in numbers)
    if doubted * 100 <= float(_setting(svc, "ocr_poor_page_doubtful_percent")) * len(numbers):
        return words
    percent = int(_setting(svc, "ocr_cut_reading_percent"))
    border = int(_setting(svc, "ocr_cut_reading_border_px"))
    checked = []
    for word in words:
        if _NUMBER_RE.search(word.text) and not word.confirmed and not _is_unsure(word, limit):
            text = word.text.replace(" ", "")
            # with the cut-out reading switched off nothing can confirm the number: it is asked
            again = cut_reading(image, word, svc=svc, percent=percent, border=border, stop=stop) if percent else ""
            same = bool(_NUMBER_RE.search(again)) and same_reading(again, text) \
                and bool(_NUMBER_RE.fullmatch(again) or not _NUMBER_RE.fullmatch(text))
            if not same:
                other = "" if same_reading(again, text) else again
                word = replace(word, unsure="readings_differ", other_texts=(other,), alternate_text=other,
                               readings_agree=False)
        checked.append(word)
    return tuple(checked)


def skew_angle(image, maximum: float, step: float = 0.25) -> float:
    """The small turn that makes the printed lines level: the one where dark and light rows differ most. 0 = level."""
    from PIL import Image, ImageOps

    small = ImageOps.invert(image.convert("L"))
    small.thumbnail((800, 800))
    small = small.point(lambda value: 255 if value > 96 else 0)

    def spread(angle: float) -> float:
        turned = small.rotate(angle, fillcolor=0, resample=Image.Resampling.BILINEAR)
        rows = turned.resize((1, turned.height), resample=Image.Resampling.BOX).tobytes()
        mean = sum(rows) / len(rows)
        return sum((value - mean) ** 2 for value in rows)

    count = int(maximum / step)
    best = max((n * step for n in range(-count, count + 1)), key=lambda angle: (spread(angle), -abs(angle)))
    return best if count and spread(best) > spread(0.0) * 1.02 else 0.0


def straightened(image, maximum: float):
    from PIL import Image

    angle = skew_angle(image, maximum) if maximum else 0.0
    if not angle:
        return image, 0.0
    return image.rotate(angle, fillcolor=(255, 255, 255) if image.mode == "RGB" else 255,
                        resample=Image.Resampling.BICUBIC), angle


def recognize_picture(image, *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    """Read one picture in several ways and mark the numbers that may not be used."""
    further = parse_readings(str(_setting(svc, "ocr_extra_readings")))
    settings = judge_settings(svc)
    image, _angle = straightened(image, float(_setting(svc, "ocr_straighten_degrees")))
    first = read_scaled(image, svc=svc, percent=int(_setting(svc, "ocr_first_reading_percent")),
                        page_mode=int(_setting(svc, "ocr_page_segmentation")), stop=stop)
    others = [read_scaled(image, svc=svc, percent=size, page_mode=mode, stop=stop) for size, mode in further]
    words = judge_words(first, others, **settings)
    words = mark_ink_beside(image, words, reach=float(_setting(svc, "ocr_ink_reach_ratio")))
    words = propose(image, words, svc=svc, stop=stop)
    words = check_sure(image, words, svc=svc, stop=stop)
    return _attach_review_crops(words, image, settings["minimum_confidence"],
                                int(_setting(svc, "ocr_review_crop_max_pixels")))


def _attach_review_crops(words: tuple[OCRWord, ...], image, minimum_confidence: float,
                         maximum_crop_pixels: int) -> tuple[OCRWord, ...]:
    enriched = []
    for word in words:
        if _is_unsure(word, minimum_confidence) or word.doubt:
            margin = word.height // 2  # a tight cut can not be judged by eye
            box = (max(0, word.left - margin), max(0, word.top - margin),
                   min(image.width, word.left + word.width + margin),
                   min(image.height, word.top + word.height + margin))
            if box[2] > box[0] and box[3] > box[1]:
                buffer = io.BytesIO()
                crop = image.crop(box)
                if crop.width * crop.height > maximum_crop_pixels:
                    ratio = (maximum_crop_pixels / (crop.width * crop.height)) ** 0.5
                    crop = crop.resize((max(1, int(crop.width * ratio)), max(1, int(crop.height * ratio))))
                try:
                    crop.save(buffer, format="PNG")
                finally:
                    crop.close()
                word = replace(word, review_crop="data:image/png;base64,"
                               + base64.b64encode(buffer.getvalue()).decode("ascii"))
        enriched.append(word)
    return tuple(enriched)


def picture_page_count(path: str | Path) -> int:
    """Pages of a picture file (a scan is often one TIFF with many). A file that does not open counts as one
    page; reading it then names the fault."""
    from PIL import Image

    try:
        with Image.open(Path(path)) as image:
            return max(1, int(getattr(image, "n_frames", 1)))
    except Exception:
        return 1


def recognize_image_file(path: str | Path, *, svc, stop: Callable[[], bool] | None = None,
                         page: int = 0) -> tuple[OCRWord, ...]:
    from PIL import Image

    try:
        with Image.open(Path(path)) as image:
            if page:
                image.seek(page)
            if image.width * image.height > int(_setting(svc, "ocr_max_image_pixels")):
                raise OCRUnavailable("ocr_picture_too_large")
            with image.convert("RGB") as picture:
                return recognize_picture(picture, svc=svc, stop=stop)
    except OCRUnavailable:
        raise
    except Exception as exc:
        raise OCRUnavailable("ocr_picture_unreadable") from exc


def recognize_pdf_page(page, *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    dpi = int(_setting(svc, "ocr_resolution_dpi"))
    try:
        scale = dpi / 72  # PDF page dimensions are points, with 72 points per inch.
        if page.get_width() * page.get_height() * scale * scale > int(_setting(svc, "ocr_max_image_pixels")):
            raise OCRUnavailable("ocr_picture_too_large")
        bitmap = page.render(scale=scale)
        image = None
        try:
            image = bitmap.to_pil().convert("RGB")
            return recognize_picture(image, svc=svc, stop=stop)
        finally:
            if image is not None:
                image.close()
            bitmap.close()
    except OCRUnavailable:
        raise
    except Exception as exc:
        raise OCRUnavailable("ocr_picture_unreadable") from exc
