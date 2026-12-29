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
from dataclasses import dataclass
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
_NUMBER_RE = re.compile(r"(?<!\d)[+-]?\d(?:[\d,.]*\d)?%?")
_RTL_RE = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")


def parse_tsv(value: str) -> tuple[OCRWord, ...]:
    rows = csv.DictReader(io.StringIO(value), delimiter="\t")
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


def numeric_proposals(words: Iterable[OCRWord], *, minimum_confidence: float) -> tuple[NumericProposal, ...]:
    out = []
    for word in words:
        for match in _NUMBER_RE.finditer(word.text):
            out.append(NumericProposal(match.group(), word.left, word.top, word.width, word.height,
                                       word.confidence, word.confidence >= minimum_confidence))
    return tuple(out)


def text_from_words(words: Iterable[OCRWord], *, line_tolerance: int, minimum_confidence: float,
                    unverified_number: str, verified_number: str) -> tuple[str, tuple[NumericProposal, ...]]:
    ordered = sorted(words, key=lambda item: (item.top, item.left))
    lines: list[list[OCRWord]] = []
    for word in ordered:
        if not lines or abs(word.top - lines[-1][0].top) > line_tolerance:
            lines.append([word])
        else:
            lines[-1].append(word)
    proposals = numeric_proposals(ordered, minimum_confidence=minimum_confidence)
    rendered = []
    for line in lines:
        cells = []
        rtl_line = any(_RTL_RE.search(word.text) for word in line)
        for word in sorted(line, key=lambda item: item.left, reverse=rtl_line):
            if word.confidence < minimum_confidence and _NUMBER_RE.search(word.text):
                cells.append(unverified_number)
            elif _NUMBER_RE.search(word.text):
                cells.append(_NUMBER_RE.sub(
                    lambda match: verified_number.format(number=match.group(), confidence=word.confidence), word.text))
            else:
                cells.append(word.text)
        rendered.append(" ".join(cells))
    return "\n".join(rendered), proposals


def low_confidence_number_reviews(words: Iterable[OCRWord], *, minimum_confidence: float,
                                  page: str) -> tuple[dict[str, object], ...]:
    reviews = []
    for word in words:
        if word.confidence >= minimum_confidence or not _NUMBER_RE.search(word.text) or not word.review_crop:
            continue
        for proposal in numeric_proposals((word,), minimum_confidence=minimum_confidence):
            reviews.append({"page": page, "number": proposal.text, "confidence": proposal.confidence,
                            "image_data": word.review_crop})
    return tuple(reviews)


def table_proposals(words: Iterable[OCRWord], *, line_tolerance: int, column_tolerance: int,
                    minimum_rows: int) -> tuple[OCRTableProposal, ...]:
    ordered = sorted(words, key=lambda item: (item.top, item.left))
    lines: list[list[OCRWord]] = []
    for word in ordered:
        if not lines or abs(word.top - lines[-1][0].top) > line_tolerance:
            lines.append([word])
        else:
            lines[-1].append(word)
    candidates = [line for line in lines if len(line) >= 2]
    anchors: list[tuple[float, set[int]]] = []
    for row_index, line in enumerate(candidates):
        for word in line:
            anchor = next((entry for entry in anchors if abs(entry[0] - word.left) <= column_tolerance), None)
            if anchor is None:
                anchors.append((float(word.left), {row_index}))
            else:
                anchor[1].add(row_index)
    columns = [anchor for anchor in anchors if len(anchor[1]) >= minimum_rows]
    if len(columns) < 2:
        return ()
    eligible = [line for line in candidates if all(any(abs(word.left - anchor[0]) <= column_tolerance for word in line)
                                                    for anchor in columns[:2])]
    if len(eligible) < minimum_rows:
        return ()
    selected = tuple(tuple(sorted(line, key=lambda item: item.left)) for line in eligible)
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
                             english_data_name: str, arabic_data_name: str) -> tuple[Path, Path]:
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
    return _verified_program_cached(
        str(folder), str(svc.engine_setting("sources_admin", "ocr_manifest_name")),
        str(svc.engine_setting("sources_admin", "ocr_executable_name")),
        str(svc.engine_setting("sources_admin", "ocr_data_folder_name")),
        str(svc.engine_setting("sources_admin", "ocr_english_data_name")),
        str(svc.engine_setting("sources_admin", "ocr_arabic_data_name")),
    )


def recognize_image(image_path: Path, *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    executable, data_folder = _verified_program(svc)
    arguments = [str(executable), str(image_path), "stdout", "-l",
                 str(svc.engine_setting("sources_admin", "ocr_languages")), "--tessdata-dir", str(data_folder),
                 "--oem", str(svc.engine_setting("sources_admin", "ocr_engine_mode")),
                 "--psm", str(svc.engine_setting("sources_admin", "ocr_page_segmentation")), "tsv"]
    timeout = float(svc.engine_setting("sources_admin", "ocr_page_timeout_sec"))
    poll_interval = float(svc.engine_setting("sources_admin", "ocr_poll_interval_sec"))
    deadline = time.monotonic() + timeout
    with _PROCESS_LOCK:
        if stop is not None and stop():
            raise OCRUnavailable("ocr_stopped")
        try:
            process = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, shell=False)
        except OSError as exc:
            raise OCRUnavailable("ocr_program_missing_or_damaged", program_unavailable=True) from exc
        try:
            while process.poll() is None:
                if stop is not None and stop():
                    process.terminate()
                    try:
                        process.communicate(timeout=poll_interval)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()
                    raise OCRUnavailable("ocr_stopped")
                try:
                    stdout, stderr = process.communicate(timeout=min(poll_interval, max(0.0, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        process.kill()
                        process.communicate()
                        raise OCRUnavailable("ocr_page_timeout")
                    continue
                if process.returncode:
                    raise OCRUnavailable("ocr_page_failed")
                try:
                    return _attach_review_crops(parse_tsv(stdout.decode("utf-8", errors="strict")), image_path,
                                                float(svc.engine_setting("sources_admin", "ocr_numeric_confidence")),
                                                int(svc.engine_setting("sources_admin", "ocr_review_crop_max_pixels")))
                except UnicodeError as exc:
                    raise OCRUnavailable("ocr_output_invalid") from exc
            stdout, _stderr = process.communicate()
            if process.returncode:
                raise OCRUnavailable("ocr_page_failed")
            try:
                return _attach_review_crops(parse_tsv(stdout.decode("utf-8", errors="strict")), image_path,
                                            float(svc.engine_setting("sources_admin", "ocr_numeric_confidence")),
                                            int(svc.engine_setting("sources_admin", "ocr_review_crop_max_pixels")))
            except UnicodeError as exc:
                raise OCRUnavailable("ocr_output_invalid") from exc
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def _attach_review_crops(words: tuple[OCRWord, ...], image_path: Path, minimum_confidence: float,
                         maximum_crop_pixels: int) -> tuple[OCRWord, ...]:
    from PIL import Image

    if not any(word.confidence < minimum_confidence and _NUMBER_RE.search(word.text) for word in words):
        return words
    try:
        with Image.open(image_path) as image:
            enriched = []
            for word in words:
                crop_data = None
                if word.confidence < minimum_confidence and _NUMBER_RE.search(word.text):
                    left = max(0, word.left)
                    top = max(0, word.top)
                    right = min(image.width, word.left + word.width)
                    bottom = min(image.height, word.top + word.height)
                    if right > left and bottom > top:
                        buffer = io.BytesIO()
                        crop = image.crop((left, top, right, bottom))
                        if crop.width * crop.height > maximum_crop_pixels:
                            ratio = (maximum_crop_pixels / (crop.width * crop.height)) ** 0.5
                            crop = crop.resize((max(1, int(crop.width * ratio)), max(1, int(crop.height * ratio))))
                        try:
                            crop.save(buffer, format="PNG")
                        finally:
                            crop.close()
                        crop_data = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
                enriched.append(OCRWord(word.text, word.left, word.top, word.width, word.height,
                                        word.confidence, crop_data))
            return tuple(enriched)
    except OSError:
        return words


def recognize_image_file(path: str | Path, *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    from PIL import Image

    source = Path(path)
    try:
        with Image.open(source) as image, tempfile.TemporaryDirectory() as folder:
            if getattr(image, "n_frames", 1) > 1:
                raise OCRUnavailable("ocr_picture_unreadable")
            if image.width * image.height > int(svc.engine_setting("sources_admin", "ocr_max_image_pixels")):
                raise OCRUnavailable("ocr_picture_too_large")
            image.load()
            target = Path(folder) / "page.png"
            image.convert("RGB").save(target, format="PNG")
            return recognize_image(target, svc=svc, stop=stop)
    except OCRUnavailable:
        raise
    except Exception as exc:
        raise OCRUnavailable("ocr_picture_unreadable") from exc


def recognize_pdf_page(page, *, svc, stop: Callable[[], bool] | None = None) -> tuple[OCRWord, ...]:
    from PIL import Image

    dpi = int(svc.engine_setting("sources_admin", "ocr_resolution_dpi"))
    try:
        scale = dpi / 72  # PDF page dimensions are points, with 72 points per inch.
        if page.get_width() * page.get_height() * scale * scale > int(svc.engine_setting("sources_admin", "ocr_max_image_pixels")):
            raise OCRUnavailable("ocr_picture_too_large")
        bitmap = page.render(scale=scale)
        image = None
        try:
            image = bitmap.to_pil()
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "page.png"
                image.save(target, format="PNG")
                return recognize_image(target, svc=svc, stop=stop)
        finally:
            if image is not None:
                image.close()
            bitmap.close()
    except OCRUnavailable:
        raise
    except Exception as exc:
        raise OCRUnavailable("ocr_picture_unreadable") from exc
