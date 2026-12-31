"""Which reader takes which file, the limits it works with, and what happened to a file since the last read.

A file that cannot be read now (locked, changed while reading, broken) keeps its old state and is named.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from autorag.engine.config import ConfigService
from autorag.engine.config import SETTINGS_FILE
from autorag.engine.source_rows import ReadError
from autorag.engine.text_source import file_bytes

READERS = {
    ".csv": "delimited", ".tsv": "delimited",
    ".txt": "text", ".md": "text", ".markdown": "text",
    ".xlsx": "workbook", ".xlsm": "workbook",
    ".pdf": "pdf", ".docx": "document",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image",
    ".bmp": "image", ".gif": "image", ".webp": "image",
}
SECTION = "sources_admin"
LIMIT_KEYS = ("excel_max_file_bytes", "excel_max_rows", "excel_max_columns", "excel_preview_rows", "excel_total_words",
              "file_max_unpacked_bytes", "pdf_page_limit", "pdf_margin_percent", "web_enabled", "web_max_bytes",
              "web_timeout_sec", "web_max_pages", "web_max_redirects", "ocr_page_timeout_sec", "ocr_resolution_dpi",
              "ocr_numeric_confidence", "ocr_line_tolerance_px", "ocr_engine_mode", "ocr_page_segmentation",
              "ocr_first_reading_percent",
              "ocr_poll_interval_sec", "ocr_max_image_pixels", "ocr_review_crop_max_pixels",
              "ocr_table_minimum_rows", "ocr_table_column_tolerance_px", "ocr_max_picture_pages",
              "ocr_review_max_numbers", "ocr_split_gap_ratio",
              "ocr_cell_gap_ratio", "ocr_text_confidence",
              "ocr_straighten_degrees", "ocr_ink_reach_ratio",
              "ocr_cut_reading_percent", "ocr_cut_reading_border_px",
              "ocr_poor_page_doubtful_percent")
_SETTINGS_FILE = Path(__file__).resolve().parents[1] / "config" / "g1_config.yaml"


def reader_for(name: str) -> str:
    suffix = Path(name).suffix.casefold()
    if suffix == ".xls":
        raise ReadError("old_excel_format_save_as_xlsx")
    if suffix not in READERS:
        raise ReadError("file_kind_not_supported")
    return READERS[suffix]


def setting_specs() -> dict[str, dict[str, Any]]:
    """Default, recommended, range and help of every limit, as written in the settings file."""
    section = yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8"))[SECTION]
    return {key: section[key] for key in LIMIT_KEYS}


def load_limits(svc: ConfigService, chosen: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The limits in force; a value outside its range is refused, never silently bent."""
    chosen = dict(chosen or {})
    if set(chosen) - set(LIMIT_KEYS):
        raise ReadError("unknown_setting")
    specs = setting_specs()
    out = {}
    for key in LIMIT_KEYS:
        value = chosen[key] if key in chosen else svc.engine_setting(SECTION, key)
        bounds = specs[key].get("range")
        if isinstance(bounds, list) and len(bounds) == 2 and all(type(item) in (int, float) for item in bounds):
            if type(value) not in (int, float) or not bounds[0] <= value <= bounds[1]:
                raise ReadError(f"setting_outside_its_range:{key}")
        if key == "web_enabled" and type(value) is not bool:
            raise ReadError(f"setting_outside_its_range:{key}")
        out[key] = value
    return out


@dataclass(frozen=True)
class FileState:
    path: str
    fingerprint: str  # SHA-256 of the content
    size: int


@dataclass(frozen=True)
class FileCheck:
    status: str  # "new" | "unchanged" | "changed" | "renamed" | "copy" | "kept_old"
    state: FileState | None  # what is true now; with "kept_old" the old state
    previous: FileState | None = None
    reason: str = field(default="")


def check_file(path: str | Path, known: Mapping[str, FileState], max_bytes: int) -> FileCheck:
    """Compare a file with what was read before, by content: the same file under a new name is recognised."""
    source = Path(path)
    key = str(source.resolve())
    old = known.get(key)
    try:
        content, fingerprint = file_bytes(source, max_bytes)
    except ReadError as exc:
        return FileCheck("kept_old", old, old, exc.reason)
    now = FileState(key, fingerprint, len(content))
    if old:
        return FileCheck("unchanged" if old.fingerprint == fingerprint else "changed", now, old)
    same = [state for state in known.values() if state.fingerprint == fingerprint]
    if same:
        gone = [state for state in same if not Path(state.path).exists()]
        return FileCheck("renamed", now, gone[0]) if gone else FileCheck("copy", now, same[0])
    return FileCheck("new", now)
