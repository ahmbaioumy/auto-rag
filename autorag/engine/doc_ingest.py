"""WO-G6-DOCS S1-A: plain-text/markdown ingestion, deterministic structural chunker, ACL fields, masking.

No model, no OCR, no network. Every operational value comes from config (schema keys or g1_config `doc_ingest`).
Headings and the document title form a separate, non-quotable structural prefix; chunk text is the original span.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping, NoReturn, Sequence

from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.sensitive import SensitivePolicy, build_policy, normalize_digits


class DocRefusal(ValueError):
    """Truthful refusal carrying a message ID from strings.en.yaml."""

    def __init__(self, message_id: str, text: str) -> None:
        super().__init__(text)
        self.message_id = message_id


def refuse(svc: ConfigService, message_id: str, **fields: Any) -> NoReturn:
    raise DocRefusal(message_id, svc.get_message(message_id, **fields))


def _setting(svc: ConfigService, key: str) -> Any:
    return svc.engine_setting("doc_ingest", key)


@dataclass(frozen=True)
class ChunkSpan:
    ordinal: int
    start: int
    end: int
    text: str
    structure: str


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    ordinal: int
    start: int
    end: int
    text: str  # masked (when masking is on), quotable original span
    search_text: str  # digit-normalised structural prefix + text; search only, never quoted
    structure: str  # title > heading path; non-quotable metadata
    content_hash: str
    folder: str
    allowed_roles: tuple[str, ...]
    deny_roles: tuple[str, ...]
    admin_only: bool
    authoritative: bool


@dataclass(frozen=True)
class ExtractedSection:
    label: str
    text: str
    has_uncached_formula: bool = False
    uncached_formula_cells: tuple[str, ...] = ()
    # Fix 2p table blocks: lines from the section start through the table's first used row (0 = no table head),
    # and, for the 2nd+ block of a table, the index (in ExtractedDocument.sections) of its first block.
    table_head_lines: int = 0
    repeats_head_of: int | None = None
    unreadable: bool = False  # fixed "not read" marker page: kept out of keyword search, shown in parent text


@dataclass(frozen=True)
class ExtractedDocument:
    source_path: Path
    format_name: str
    sections: tuple[ExtractedSection, ...]
    text: str
    raw_sha256: str
    unread_pages: tuple[int, ...] = ()  # 1-based PDF page numbers that held objects but no readable text


@dataclass(frozen=True)
class GatedDocument:
    source_name: str
    format_name: str
    sections: tuple[ExtractedSection, ...]
    text: str
    raw_sha256: str
    gated_sha256: str


@dataclass(frozen=True)
class ParentPassage:
    parent_id: str
    doc_id: str
    section_label: str
    ordinal: int
    text: str
    allowed_roles: tuple[str, ...]
    deny_roles: tuple[str, ...]
    admin_only: bool
    authoritative: bool


@dataclass(frozen=True)
class PieceRightsSpan:
    start: int
    end: int
    allowed_roles: tuple[str, ...] | None = None
    deny_roles: tuple[str, ...] | None = None
    admin_only: bool | None = None


@dataclass(frozen=True)
class PieceItem:
    piece_id: str
    parent_id: str
    doc_id: str
    ordinal: int
    text: str
    search_text: str
    structure: str
    token_count: int
    allowed_roles: tuple[str, ...]
    deny_roles: tuple[str, ...]
    admin_only: bool
    authoritative: bool
    own_allowed_roles: tuple[str, ...] | None = None
    own_deny_roles: tuple[str, ...] | None = None
    own_admin_only: bool | None = None
    start_offset: int | None = None
    end_offset: int | None = None


@dataclass(frozen=True)
class CutResult:
    mode: str
    parents: tuple[ParentPassage, ...]
    pieces: tuple[PieceItem, ...]
    gated_sha256: str = ""


def chunk_text(
    text: str,
    *,
    title: str,
    max_tokens: int,
    overlap_tokens: int,
    svc: ConfigService | None = None,
) -> list[ChunkSpan]:
    """Split at headings, then paragraphs, then word windows. Tokens are whitespace-separated words."""
    svc = svc or ConfigService()
    if overlap_tokens >= max_tokens or max_tokens < 1 or overlap_tokens < 0:
        refuse(svc, "MSG-DOC-06")
    heading_re = re.compile(str(_setting(svc, "heading_pattern")))
    word_re = re.compile(str(_setting(svc, "word_pattern")))
    sep = str(_setting(svc, "structure_separator"))

    stack: list[tuple[int, str]] = []
    # sections: (structure, words, paragraph-start word indexes)
    sections: list[tuple[str, list[tuple[int, int]], set[int]]] = []
    current: list[tuple[int, int]] = []
    starts: set[int] = set()
    in_paragraph = False
    current_structure = sep.join([title])

    def flush() -> None:
        nonlocal current, starts, in_paragraph
        if current:
            sections.append((current_structure, current, starts))
        current, starts, in_paragraph = [], set(), False

    offset = 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        match = heading_re.match(body)
        if match:
            flush()
            level = len(match.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, match.group(2).strip()))
            current_structure = sep.join([title] + [name for _, name in stack])
            in_paragraph = False
        elif not body.strip():
            in_paragraph = False
        else:
            if not in_paragraph:
                starts.add(len(current))
                in_paragraph = True
            for word in word_re.finditer(body):
                current.append((offset + word.start(), offset + word.end()))
        offset += len(line)
    flush()

    spans: list[ChunkSpan] = []
    for structure, words, para_starts in sections:
        count = len(words)
        i = 0
        while i < count:
            end = min(i + max_tokens, count)
            if end < count:
                cut = [j for j in para_starts if i + overlap_tokens < j <= end]
                if cut:
                    end = max(cut)
            first, last = words[i][0], words[end - 1][1]
            spans.append(ChunkSpan(len(spans), first, last, text[first:last], structure))
            if end >= count:
                break
            nxt = end - overlap_tokens
            i = nxt if nxt > i else end
    return spans


def normalise_folder(svc: ConfigService, folder: str) -> str:
    """Relative, case-folded, "/"-separated folder with "." and ".." resolved. Anything outside the root is refused."""
    sep = str(_setting(svc, "path_separator"))
    raw = folder.strip().replace("\\", sep)
    if re.match(str(_setting(svc, "absolute_folder_pattern")), raw):
        refuse(svc, "MSG-DOC-10", folder=folder)
    parent, current = str(_setting(svc, "parent_segment")), str(_setting(svc, "current_segment"))
    parts: list[str] = []
    for segment in raw.split(sep):
        name = segment.strip()
        if not name or name == current:
            continue
        if name == parent:
            if not parts:
                refuse(svc, "MSG-DOC-10", folder=folder)
            parts.pop()
            continue
        parts.append(name.casefold())
    return sep.join(parts)


def _try_normalise(svc: ConfigService, folder: str) -> str | None:
    try:
        return normalise_folder(svc, folder)
    except DocRefusal:
        return None


def _under(svc: ConfigService, folder: str, parent: str) -> bool:
    sep = str(_setting(svc, "path_separator"))
    return folder == parent or folder.startswith(parent + sep)


def resolve_acl(folder: str, config: EngineConfig, svc: ConfigService) -> tuple[tuple[str, ...], bool]:
    """(allowed_roles, admin_only). Nearest listed ancestor folder wins; an unlisted folder is admin-only."""
    norm = normalise_folder(svc, folder)
    if not config.get("documents.role_scope_from_folder"):
        return (), True
    nearest_chars = 0
    roles: tuple[str, ...] | None = None
    for scope in config.get("documents.folder_scopes") or []:
        scope_folder = _try_normalise(svc, str(scope["folder"]))
        if scope_folder is None:  # a listed folder outside the root grants nothing (fail closed)
            continue
        if _under(svc, norm, scope_folder) and (roles is None or len(scope_folder) > nearest_chars):
            nearest_chars = len(scope_folder)
            roles = tuple(str(r) for r in scope.get("roles", ()))
    if not roles:
        return (), True
    return roles, False


def _is_authoritative(folder: str, config: EngineConfig, svc: ConfigService) -> bool:
    root = config.get("documents.authoritative_folder")
    if not root:
        return False
    root_norm = _try_normalise(svc, str(root))
    return root_norm is not None and _under(svc, normalise_folder(svc, folder), root_norm)


def read_supported_text(path: Path, *, config: EngineConfig, svc: ConfigService) -> tuple[str, str]:
    """Return (text, sha256 of the bytes) or refuse truthfully (unsupported, image-only, too large, undecodable)."""
    suffix = path.suffix.lower()
    text_ext = [str(e) for e in _setting(svc, "text_extensions")]
    if suffix in [str(e) for e in _setting(svc, "image_extensions")]:
        refuse(svc, "MSG-DOC-02", name=path.name)
    if suffix not in text_ext:
        refuse(svc, "MSG-DOC-01", name=path.name, supported=", ".join(text_ext))
    limit_mb = int(config.get("documents.max_file_mb"))
    if path.stat().st_size > limit_mb * int(_setting(svc, "bytes_per_mb")):
        refuse(svc, "MSG-DOC-04", name=path.name, limit_mb=limit_mb)
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig"), hashlib.sha256(raw).hexdigest()
    except UnicodeDecodeError:
        refuse(svc, "MSG-DOC-05", name=path.name)


def _validate_ooxml_archive(raw: bytes, *, path: Path, svc: ConfigService) -> None:
    """Validate OOXML zip entries with hardened lxml flags and block DTD/XXE/external links."""
    from lxml import etree

    xml_exts = tuple(str(e).lower() for e in _setting(svc, "xml_extensions"))
    forbidden = tuple(str(m).encode("utf-8") for m in _setting(svc, "forbidden_xml_markers"))
    parser = etree.XMLParser(
        no_network=True,
        resolve_entities=False,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
    )
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            for name in zf.namelist():
                if not name.lower().endswith(xml_exts):
                    continue
                entry_bytes = zf.read(name)
                if any(marker in entry_bytes for marker in forbidden):
                    refuse(svc, "MSG-DOC-05", name=path.name)
                etree.fromstring(entry_bytes, parser=parser)
    except DocRefusal:
        raise
    except Exception:
        refuse(svc, "MSG-DOC-05", name=path.name)


def _table_cell_text(raw: Any, svc: ConfigService) -> str | None:
    """Cell text with line breaks and tabs turned into one space; None when nothing is left."""
    pattern = str(_setting(svc, "table_cell_break_pattern"))
    text = re.sub(pattern, str(_setting(svc, "table_cell_break_replacement")), str(raw)).strip()
    return text or None


def _render_table_rows(
    rows: Sequence[Sequence[str | None]], svc: ConfigService, *, cell_sep: str | None = None
) -> list[str]:
    """One line per row. Every position up to the row's last used cell is written; an empty position gets the
    visible token (never an empty string: cutting is word based and would lose a leading or trailing tab).
    Wholly empty rows are dropped."""
    sep = str(_setting(svc, "xlsx_cell_separator")) if cell_sep is None else cell_sep
    token = str(_setting(svc, "table_empty_cell_token"))
    lines: list[str] = []
    for row in rows:
        used = [i for i, value in enumerate(row) if value is not None]
        if not used:
            continue
        lines.append(sep.join(token if value is None else value for value in row[: used[-1] + 1]))
    return lines


def _count_words(text: str, svc: ConfigService) -> int:
    """Words exactly as the parent splitter counts them (same word rule as _split_words_into_parents)."""
    return len(re.findall(str(_setting(svc, "word_pattern")), text))


def _end_of_lines(text: str, count: int) -> int:
    """Offset at the end of the first ``count`` lines (before the next line break); the whole text if shorter."""
    if count <= 0:
        return 0
    pos = 0
    for _ in range(count):
        brk = text.find("\n", pos)
        if brk < 0:
            return len(text)
        pos = brk + 1
    return pos - 1


@dataclass(frozen=True)
class _TableBlock:
    lines: tuple[str, ...]
    row_ids: tuple[int, ...]  # indexes into the table's rendered rows (0 = the first used row)
    head_lines: int  # lines from the block start through the (repeated) first row
    is_first: bool


def _table_blocks(
    rows: Sequence[str], *, limit: int, svc: ConfigService, prefix: Sequence[str] = ()
) -> list[_TableBlock]:
    """Split a rendered table into blocks of WHOLE rows that each fit into one parent (``limit`` words).

    The answer reads parents, so a row must never be torn by the parent splitter and every parent must know
    its columns: every block starts with the table's first used row, from the second block on after the repeat
    note (note and repeated row count towards the limit). A row that cannot fit even next to the repeated first
    row gets its own block that starts with the 'too long' note; the parent splitter then cuts it (visible).
    """
    if not rows:
        return []
    note = str(_setting(svc, "table_repeat_note"))
    long_note = str(_setting(svc, "table_row_too_long_note"))
    head = rows[0]
    prefix_lines = list(prefix)
    first_head = sum(p.count("\n") + 1 for p in prefix_lines) + 1
    all_ids = tuple(range(len(rows)))
    if _count_words("\n".join(prefix_lines + list(rows)), svc) <= limit:
        return [_TableBlock(tuple(prefix_lines + list(rows)), all_ids, first_head, True)]
    rep_words = _count_words(note, svc) + _count_words(head, svc)
    if rep_words >= limit:  # not one data row could follow a repeated first row: keep the table whole, say so
        return [_TableBlock(tuple([long_note] + prefix_lines + list(rows)), all_ids, first_head + 1, True)]

    blocks: list[_TableBlock] = []
    cur_lines: list[str] = prefix_lines + [head]
    cur_ids: list[int] = [0]
    cur_head = first_head
    cur_words = _count_words("\n".join(cur_lines), svc)
    cur_data = False
    cur_open = True
    for idx in range(1, len(rows)):
        words = _count_words(rows[idx], svc)
        if cur_open and cur_words + words <= limit:
            cur_lines.append(rows[idx])
            cur_ids.append(idx)
            cur_words += words
            cur_data = True
            continue
        if cur_open and (cur_data or not blocks):
            blocks.append(_TableBlock(tuple(cur_lines), tuple(cur_ids), cur_head, not blocks))
        if rep_words + words <= limit:
            cur_lines, cur_ids = [note, head, rows[idx]], [0, idx]
            cur_head = len(cur_lines) - 1  # every line of the block except the data row
            cur_words, cur_data, cur_open = rep_words + words, True, True
        else:
            long_lines = (long_note, note, head, rows[idx])
            blocks.append(_TableBlock(long_lines, (0, idx), len(long_lines) - 1, not blocks))
            cur_open = False
    if cur_open and (cur_data or not blocks):
        blocks.append(_TableBlock(tuple(cur_lines), tuple(cur_ids), cur_head, not blocks))
    return blocks


def _docx_cell_text(cell: Any, svc: ConfigService) -> str | None:
    """A cell's paragraphs and nested tables in document order, on one line; nested tables stay INSIDE the cell."""
    from docx.table import Table

    parts: list[str] = []
    for inner in cell.iter_inner_content():
        part = _docx_inline_table(inner, svc) if isinstance(inner, Table) else inner.text
        if part:
            parts.append(part)
    return _table_cell_text(str(_setting(svc, "table_cell_break_replacement")).join(parts), svc)


def _docx_table_matrix(table: Any, svc: ConfigService) -> list[list[str | None]]:
    """Grid positions per row; a merged cell (horizontal or vertical, the same _tc repeated anywhere in THIS
    table) keeps its width: text once at the first position, the token at every other position."""
    token = str(_setting(svc, "table_empty_cell_token"))
    seen: list[tuple[Any, bool]] = []
    matrix: list[list[str | None]] = []
    for row in table.rows:
        entries: list[str | None] = [None] * int(row.grid_cols_before)
        for cell in row.cells:
            had_text = next((has for tc, has in seen if tc is cell._tc), None)
            if had_text is not None:
                entries.append(token if had_text else None)
                continue
            text = _docx_cell_text(cell, svc)
            seen.append((cell._tc, text is not None))
            entries.append(text)
        matrix.append(entries)
    return matrix


def _docx_inline_table(table: Any, svc: ConfigService) -> str | None:
    """A nested table on one line: cells joined by the nested cell separator, rows by the nested row separator."""
    rows = _render_table_rows(
        _docx_table_matrix(table, svc), svc, cell_sep=str(_setting(svc, "nested_table_cell_separator"))
    )
    return str(_setting(svc, "nested_table_row_separator")).join(rows) or None


def _content_blocks(
    label: str, items: Sequence[str | list[str]], *, limit: int, svc: ConfigService, base: int
) -> list[ExtractedSection]:
    """One heading's content (paragraph lines and rendered table rows, in order) as sections (DOCX, Markdown).

    The whole content fits into one parent -> one section, as before. Otherwise every table gets its own
    block(s) (whole rows, first row repeated) and the paragraph directly above a table goes into its first block.
    ``base`` is the index the first returned section will have in the document.
    """
    lines = [line for item in items for line in ([item] if isinstance(item, str) else item)]
    if not lines:
        return []
    whole = "\n".join(lines)
    if _count_words(whole, svc) <= limit:
        return [ExtractedSection(label=label, text=whole)]
    out: list[ExtractedSection] = []
    prose: list[str] = []

    def flush_prose() -> None:
        if prose:
            out.append(ExtractedSection(label=label, text="\n".join(prose)))
            prose.clear()

    for pos, item in enumerate(items):
        if isinstance(item, str):
            prose.append(item)
            continue
        prefix: list[str] = []
        if prose and isinstance(items[pos - 1], str):  # e.g. "in thousands": the unit note belongs to the table
            if _count_words(prose[-1], svc) + _count_words("\n".join(item[:2]), svc) <= limit:
                prefix = [prose.pop()]
        flush_prose()
        first_idx = base + len(out)
        for blk in _table_blocks(item, limit=limit, svc=svc, prefix=prefix):
            out.append(
                ExtractedSection(
                    label=label,
                    text="\n".join(blk.lines),
                    table_head_lines=blk.head_lines,
                    repeats_head_of=None if blk.is_first else first_idx,
                )
            )
    flush_prose()
    return out


def _extract_docx(path: Path, raw: bytes, svc: ConfigService, *, limit: int) -> tuple[ExtractedSection, ...]:
    _validate_ooxml_archive(raw, path=path, svc=svc)
    try:
        import docx
        from docx.table import Table

        document = docx.Document(io.BytesIO(raw))
    except Exception:
        refuse(svc, "MSG-DOC-05", name=path.name)

    sections: list[ExtractedSection] = []
    current_label = path.stem
    items: list[str | list[str]] = []
    for block in document.iter_inner_content():  # paragraphs and tables in document order
        if isinstance(block, Table):
            rows = _render_table_rows(_docx_table_matrix(block, svc), svc)
            if rows:
                items.append(rows)
            continue
        txt = block.text.strip()
        if not txt:
            continue
        style_name = getattr(getattr(block, "style", None), "name", "") or ""
        if style_name.startswith("Heading"):
            sections.extend(_content_blocks(current_label, items, limit=limit, svc=svc, base=len(sections)))
            items = []
            current_label = txt
        else:
            items.append(txt)
    sections.extend(_content_blocks(current_label, items, limit=limit, svc=svc, base=len(sections)))
    if not sections:
        refuse(svc, "MSG-DOC-05", name=path.name)
    return tuple(sections)


def _extract_xlsx(path: Path, raw: bytes, svc: ConfigService, *, limit: int) -> tuple[ExtractedSection, ...]:
    _validate_ooxml_archive(raw, path=path, svc=svc)
    import openpyxl
    from openpyxl.utils import column_index_from_string

    wb_val = None
    wb_f = None
    try:
        wb_val = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=False)
        wb_f = openpyxl.load_workbook(io.BytesIO(raw), data_only=False, read_only=False)
        visible_state = str(_setting(svc, "xlsx_visible_state"))
        uncached_tok = str(_setting(svc, "xlsx_uncached_formula_token"))
        sections: list[ExtractedSection] = []
        for sheet_name in wb_val.sheetnames:
            ws_val = wb_val[sheet_name]
            ws_f = wb_f[sheet_name]
            if getattr(ws_val, "sheet_state", visible_state) != visible_state:
                continue
            merged_anchors: dict[tuple[int, int], tuple[int, int]] = {}
            for mrange in ws_val.merged_cells.ranges:
                anchor = (mrange.min_row, mrange.min_col)
                for r in range(mrange.min_row, mrange.max_row + 1):
                    for c in range(mrange.min_col, mrange.max_col + 1):
                        merged_anchors[(r, c)] = anchor

            token = str(_setting(svc, "table_empty_cell_token"))
            hidden_cols = [
                (int(dim.min or column_index_from_string(dim.index)), int(dim.max or dim.min or column_index_from_string(dim.index)))
                for dim in ws_val.column_dimensions.values()
                if bool(getattr(dim, "hidden", False))
            ]  # one dimension may cover a whole group of columns (min..max), not just its own letter
            visible_cols = [
                c_idx
                for c_idx in range(1, ws_val.max_column + 1)
                if not any(lo <= c_idx <= hi for lo, hi in hidden_cols)
            ]

            def _value_of(r_idx: int, c_idx: int) -> tuple[str | None, bool]:
                """(text or None, is an uncached formula)."""
                f_val = ws_f.cell(row=r_idx, column=c_idx).value
                v_val = ws_val.cell(row=r_idx, column=c_idx).value
                if isinstance(f_val, str) and f_val.startswith("=") and v_val is None:
                    return uncached_tok, True
                if v_val is None:
                    return None, False
                return _table_cell_text(v_val, svc), False

            matrix: list[list[str | None]] = []
            matrix_uncached: list[tuple[str, ...]] = []
            for r_idx in range(1, ws_val.max_row + 1):
                r_dim = ws_val.row_dimensions.get(r_idx)
                if r_dim is not None and bool(getattr(r_dim, "hidden", False)):
                    continue
                entries: list[str | None] = []
                row_uncached: list[str] = []
                for c_idx in visible_cols:
                    anchor = merged_anchors.get((r_idx, c_idx), (r_idx, c_idx))
                    if anchor != (r_idx, c_idx):  # inside a merged cell: keeps its width, text only once
                        entries.append(token if _value_of(*anchor)[0] is not None else None)
                        continue
                    text, uncached = _value_of(r_idx, c_idx)
                    if uncached:
                        row_uncached.append(str(ws_val.cell(row=r_idx, column=c_idx).coordinate))
                    entries.append(text)
                matrix.append(entries)
                matrix_uncached.append(tuple(row_uncached))
            # A column without any value in the visible part is left out for ALL rows alike (alignment stays).
            used_cols = [i for i in range(len(visible_cols)) if any(row[i] is not None for row in matrix)]
            lines: list[str] = []
            line_uncached: list[tuple[str, ...]] = []
            for entries, row_uncached in zip(matrix, matrix_uncached):
                rendered = _render_table_rows([[entries[i] for i in used_cols]], svc)
                if rendered:
                    lines.extend(rendered)
                    line_uncached.append(row_uncached)
            # A sheet is one table: blocks of whole rows that each fit into one parent (first row repeated).
            first_idx = len(sections)
            for blk in _table_blocks(lines, limit=limit, svc=svc):
                cells = tuple(coord for rid in blk.row_ids for coord in line_uncached[rid])
                sections.append(
                    ExtractedSection(
                        label=sheet_name,
                        text="\n".join(blk.lines),
                        has_uncached_formula=bool(cells),
                        uncached_formula_cells=cells,
                        table_head_lines=blk.head_lines,
                        repeats_head_of=None if blk.is_first else first_idx,
                    )
                )
        if not sections:
            refuse(svc, "MSG-DOC-05", name=path.name)
        return tuple(sections)
    except DocRefusal:
        raise
    except Exception:
        refuse(svc, "MSG-DOC-05", name=path.name)
    finally:
        for wb in (wb_val, wb_f):
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass


def _extract_pdf(path: Path, raw: bytes, svc: ConfigService) -> tuple[tuple[ExtractedSection, ...], tuple[int, ...]]:
    import pypdfium2

    pdf = None
    try:
        pdf = pypdfium2.PdfDocument(raw)
    except Exception:
        refuse(svc, "MSG-DOC-05", name=path.name)

    page_prefix = str(_setting(svc, "pdf_page_label_prefix"))
    marker = str(_setting(svc, "pdf_unreadable_marker"))
    sections: list[ExtractedSection] = []
    unread: list[int] = []  # 1-based numbers of pages with objects but no text
    try:
        for idx, page in enumerate(pdf):
            textpage = None
            try:
                textpage = page.get_textpage()
                txt = str(textpage.get_text_range() or "").strip()
                label = f"{page_prefix}{idx + 1}"
                if txt:
                    sections.append(ExtractedSection(label=label, text=txt))
                elif next(iter(page.get_objects()), None) is not None:
                    # An image, path or form without text is never dropped silently.
                    sections.append(ExtractedSection(label=label, text=marker, unreadable=True))
                    unread.append(idx + 1)
            finally:
                if textpage is not None:
                    textpage.close()
                page.close()
    except DocRefusal:
        raise
    except Exception:
        refuse(svc, "MSG-DOC-05", name=path.name)
    finally:
        if pdf is not None:
            pdf.close()

    if not any(not sec.unreadable for sec in sections):
        refuse(svc, "MSG-DOC-02", name=path.name)
    return tuple(sections), tuple(unread)


def _split_markdown_sections(text: str, *, stem: str, svc: ConfigService) -> tuple[ExtractedSection, ...]:
    """Split Markdown at headings, never inside fenced code, HTML blocks or YAML front matter.

    ATX headings (# to ###### with up to 3 leading spaces) and setext headings (=== / --- under a PLAIN
    paragraph: no list item, quote, table row, HTML line, indented code, heading or rule; a multi-line
    paragraph is the whole heading text). A fence closes only on fence characters of the same kind, at least
    as long, plus spaces. In doubt: NO heading (the label is coarser, the text stays complete).
    Every source line lands in exactly one section (the heading line opens its section), so nothing is lost
    and a heading without a body stays findable. Text before the first heading is labelled with the file name.
    """

    def _rx(key: str) -> re.Pattern[str]:
        return re.compile(str(_setting(svc, key)))

    atx_re = _rx("markdown_atx_pattern")
    fence_open_re = _rx("markdown_fence_pattern")
    fence_close_re = _rx("markdown_fence_close_pattern")
    setext_re = _rx("markdown_setext_pattern")
    non_para_re = _rx("markdown_non_paragraph_pattern")
    code_re = _rx("markdown_indented_code_pattern")
    html_re = _rx("markdown_html_start_pattern")
    fm_open_re = _rx("markdown_front_matter_open_pattern")
    fm_close_re = _rx("markdown_front_matter_close_pattern")

    sections: list[ExtractedSection] = []
    label = stem
    buf: list[str] = []

    def flush() -> None:
        body = "".join(buf).strip()
        if body:
            sections.append(ExtractedSection(label=label, text=body))

    lines = text.splitlines(keepends=True)
    start = 0
    if lines and fm_open_re.match(lines[0].rstrip("\r\n")):
        # YAML front matter stays text of the first section and never creates a heading.
        close = next((i for i in range(1, len(lines)) if fm_close_re.match(lines[i].rstrip("\r\n"))), None)
        if close is not None:
            buf.extend(lines[: close + 1])
            start = close + 1
    fence: str | None = None
    para: list[str] = []  # the plain-text lines directly above (all at the end of buf)
    in_html = False
    for line in lines[start:]:
        body_line = line.rstrip("\r\n")
        if fence is not None:
            close_m = fence_close_re.match(body_line)
            if close_m and close_m.group(1)[0] == fence[0] and len(close_m.group(1)) >= len(fence):
                fence = None
            buf.append(line)
            continue
        if not body_line.strip():
            buf.append(line)
            para, in_html = [], False
            continue
        if in_html:
            buf.append(line)
            continue
        open_m = fence_open_re.match(body_line)
        if open_m:
            fence = open_m.group(1)
            buf.append(line)
            para = []
            continue
        if not para and (html_re.match(body_line) or code_re.match(body_line)):
            in_html = html_re.match(body_line) is not None
            buf.append(line)
            continue
        atx = atx_re.match(body_line)
        if atx:
            flush()
            label, buf = atx.group(2).strip(), [line]
            para = []
            continue
        if setext_re.match(body_line):
            if para and not any(non_para_re.match(p) for p in para):
                head_lines = buf[-len(para):]
                del buf[-len(para):]
                flush()
                label = " ".join(p.strip() for p in para)
                buf = head_lines + [line]
            else:
                buf.append(line)  # a rule, or an underline below a list/quote/table/...: text, not a heading
            para = []
            continue
        buf.append(line)
        para.append(body_line)
    flush()
    return tuple(sections) if sections else (ExtractedSection(label=stem, text=text),)


def _split_long_markdown_tables(
    sections: Sequence[ExtractedSection], *, limit: int, svc: ConfigService
) -> tuple[ExtractedSection, ...]:
    """A Markdown section that does not fit into one parent and holds a pipe table: the same block rule as DOCX
    (whole rows, first row repeated, the line directly above goes with the table). Other sections stay as they are."""
    row_re = re.compile(str(_setting(svc, "markdown_table_row_pattern")))
    out: list[ExtractedSection] = []
    for sec in sections:
        lines = [line.rstrip("\r") for line in sec.text.split("\n")]
        if _count_words(sec.text, svc) <= limit or not any(row_re.match(line) for line in lines):
            out.append(sec)
            continue
        items: list[str | list[str]] = []
        for line in lines:
            if not line.strip():
                continue
            if row_re.match(line):
                last = items[-1] if items else None
                if isinstance(last, list):
                    last.append(line)
                else:
                    items.append([line])
            else:
                items.append(line)
        out.extend(_content_blocks(sec.label, items, limit=limit, svc=svc, base=len(out)))
    return tuple(out)


def extract_document(
    path: Path,
    *,
    config: EngineConfig,
    svc: ConfigService | None = None,
) -> ExtractedDocument:
    """Pure document extractor for txt/md/docx/pdf/xlsx. Stores nothing."""
    svc = svc or ConfigService()
    path = Path(path)
    suffix = path.suffix.lower()
    text_ext = [str(e).lower() for e in _setting(svc, "text_extensions")]
    office_ext = [str(e).lower() for e in _setting(svc, "office_extensions")]
    image_ext = [str(e).lower() for e in _setting(svc, "image_extensions")]
    if suffix in image_ext:
        refuse(svc, "MSG-DOC-02", name=path.name)
    allowed = text_ext + office_ext
    if suffix not in allowed:
        refuse(svc, "MSG-DOC-01", name=path.name, supported=", ".join(allowed))
    limit_mb = int(config.get("documents.max_file_mb"))
    if path.stat().st_size > limit_mb * int(_setting(svc, "bytes_per_mb")):
        refuse(svc, "MSG-DOC-04", name=path.name, limit_mb=limit_mb)

    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if suffix in text_ext:
        try:
            txt = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            refuse(svc, "MSG-DOC-05", name=path.name)
        if suffix in [str(e).lower() for e in _setting(svc, "markdown_extensions")]:
            limit = int(config.get("retrieval.parent_max_words"))
            secs = _split_long_markdown_tables(
                _split_markdown_sections(txt, stem=path.stem, svc=svc), limit=limit, svc=svc
            )
        else:
            secs = (ExtractedSection(label=path.stem, text=txt),)
        return ExtractedDocument(
            source_path=path,
            format_name=suffix.lstrip("."),
            sections=secs,
            text=txt,
            raw_sha256=digest,
        )

    if suffix == ".docx":
        secs = _extract_docx(path, raw, svc, limit=int(config.get("retrieval.parent_max_words")))
    elif suffix == ".xlsx":
        secs = _extract_xlsx(path, raw, svc, limit=int(config.get("retrieval.parent_max_words")))
    else:
        secs, unread_pages = _extract_pdf(path, raw, svc)
        return ExtractedDocument(
            source_path=path,
            format_name=suffix.lstrip("."),
            sections=secs,
            text="\n\n".join(s.text for s in secs if s.text),
            raw_sha256=digest,
            unread_pages=unread_pages,
        )
    joined = "\n\n".join(s.text for s in secs if s.text)
    return ExtractedDocument(
        source_path=path,
        format_name=suffix.lstrip("."),
        sections=secs,
        text=joined,
        raw_sha256=digest,
    )


def _is_extend_char(ch: str) -> bool:
    if unicodedata.category(ch) in ("Mn", "Mc", "Me"):
        return True
    if ch in ("\u200c", "\u200d", "\ufe0e", "\ufe0f"):
        return True
    if "\U0001f3fb" <= ch <= "\U0001f3ff":
        return True
    if "\U000e0020" <= ch <= "\U000e007f":
        return True
    return False


def _is_regional_indicator(ch: str) -> bool:
    return "\U0001f1e6" <= ch <= "\U0001f1ff"


def _is_grapheme_boundary(text: str, idx: int) -> bool:
    if idx <= 0 or idx >= len(text):
        return True
    prev_ch = text[idx - 1]
    curr_ch = text[idx]
    if prev_ch == "\r" and curr_ch == "\n":
        return False
    if prev_ch == "\u200d":
        return False
    if _is_extend_char(curr_ch):
        return False
    if _is_regional_indicator(prev_ch) and _is_regional_indicator(curr_ch):
        ri_count = 0
        j = idx - 1
        while j >= 0 and _is_regional_indicator(text[j]):
            ri_count += 1
            j -= 1
        if ri_count & 1:
            return False
    return True


def _snap_start_left(text: str, idx: int) -> int:
    pos = max(0, min(idx, len(text)))
    while pos > 0 and not _is_grapheme_boundary(text, pos):
        pos -= 1
    return pos


def _snap_end_right(text: str, idx: int) -> int:
    pos = max(0, min(idx, len(text)))
    while pos < len(text) and not _is_grapheme_boundary(text, pos):
        pos += 1
    return pos


def _snap_end_left(text: str, idx: int, min_idx: int) -> int:
    pos = max(min_idx, min(idx, len(text)))
    while pos > min_idx and not _is_grapheme_boundary(text, pos):
        pos -= 1
    return pos


def _split_words_into_parents(text: str, *, max_words: int) -> list[tuple[int, int, str]]:
    word_spans = [m.span() for m in re.finditer(r"\S+", text)]
    if not word_spans:
        return []
    out: list[tuple[int, int, str]] = []
    for i in range(0, len(word_spans), max_words):
        first = word_spans[i][0]
        last = word_spans[min(i + max_words, len(word_spans)) - 1][1]
        out.append((first, last, text[first:last]))
    return out


def _split_parent_by_rights(
    p_len: int,
    rights_spans: Sequence[PieceRightsSpan],
) -> list[tuple[int, int, PieceRightsSpan | None, bool]]:
    """Split [0, p_len) at every rights border into rights-homogeneous segments.

    Overlapping spans combine as: allowed = intersection (empty tuple means nobody, never None),
    deny = union, admin_only = OR. Sorted by (start, end) only.
    Returns (start, end, own_rights_or_none, has_own_rights_neighbor).
    When a segment has own rights or borders one, it is cut with overlap=0.
    """
    if not rights_spans:
        return [(0, p_len, None, False)]
    active = sorted(
        (
            (max(0, r.start), min(p_len, r.end), r)
            for r in rights_spans
            if max(0, r.start) < min(p_len, r.end)
        ),
        key=lambda item: (item[0], item[1]),
    )
    if not active:
        return [(0, p_len, None, False)]
    borders = sorted(
        {0, p_len}
        | {s for s, _e, _r in active}
        | {e for _s, e, _r in active}
    )
    raw_segs: list[tuple[int, int, PieceRightsSpan | None]] = []
    for a, b in zip(borders, borders[1:]):
        if a >= b:
            continue
        covering = [r for s, e, r in active if s <= a and e >= b]
        if not covering:
            raw_segs.append((a, b, None))
            continue
        allowed_sets = [set(r.allowed_roles) for r in covering if r.allowed_roles is not None]
        if allowed_sets:
            merged_allowed: tuple[str, ...] | None = tuple(sorted(set.intersection(*allowed_sets)))
        else:
            merged_allowed = None
        deny_lists = [r.deny_roles for r in covering if r.deny_roles is not None]
        if deny_lists:
            deny_union: set[str] = set()
            for dl in deny_lists:
                deny_union.update(dl)
            merged_deny: tuple[str, ...] | None = tuple(sorted(deny_union))
        else:
            merged_deny = None
        admin_vals = [bool(r.admin_only) for r in covering if r.admin_only is not None]
        merged_admin: bool | None = any(admin_vals) if admin_vals else None
        raw_segs.append(
            (
                a,
                b,
                PieceRightsSpan(
                    start=a,
                    end=b,
                    allowed_roles=merged_allowed,
                    deny_roles=merged_deny,
                    admin_only=merged_admin,
                ),
            )
        )
    result: list[tuple[int, int, PieceRightsSpan | None, bool]] = []
    for i, (s, e, r_obj) in enumerate(raw_segs):
        has_own_neighbor = r_obj is not None
        if i > 0 and raw_segs[i - 1][2] is not None:
            has_own_neighbor = True
        if i + 1 < len(raw_segs) and raw_segs[i + 1][2] is not None:
            has_own_neighbor = True
        result.append((s, e, r_obj, has_own_neighbor))
    return result


def _trim_slice_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    sub = text[start:end]
    l_trim = len(sub) - len(sub.lstrip())
    r_trim = len(sub) - len(sub.rstrip())
    return start + l_trim, end - r_trim


def _cut_segment_tokens(
    p_text: str,
    seg_start: int,
    seg_end: int,
    *,
    cut_tok: Any,
    body_budget: int,
    piece_cap: int,
    seg_overlap: int,
) -> list[tuple[int, int, str, int]]:
    seg_text = p_text[seg_start:seg_end]
    if not seg_text.strip():
        return []
    enc = cut_tok.encode(seg_text, add_special_tokens=False)
    spans = [(s, e) for s, e in enc.offsets if s < e]
    if not spans:
        cs, ce = _trim_slice_bounds(seg_text, 0, len(seg_text))
        if cs >= ce:
            return []
        txt = seg_text[cs:ce]
        full_len = len(cut_tok.encode(txt, add_special_tokens=True).ids)
        return [(seg_start + cs, seg_start + ce, txt, full_len)]

    out: list[tuple[int, int, str, int]] = []
    start_i = 0
    covered_end = 0
    forced_start: int | None = None
    while True:
        if forced_start is not None:
            pos = forced_start
            forced_start = None
            while pos < len(seg_text) and seg_text[pos].isspace():
                pos += 1
            if pos >= len(seg_text):
                break
            start_i = 0
            while start_i < len(spans) and spans[start_i][1] <= pos:
                start_i += 1
            raw_start = pos
        else:
            if start_i >= len(spans):
                if seg_text[covered_end:].strip():
                    raw_start = covered_end
                else:
                    break
            else:
                raw_start = spans[start_i][0]
                if covered_end == 0 and seg_text[:raw_start].strip():
                    raw_start = 0
                elif raw_start > covered_end and seg_text[covered_end:raw_start].strip():
                    raw_start = covered_end

        if start_i < len(spans):
            end_i = min(start_i + body_budget, len(spans))
            raw_end = spans[end_i - 1][1]
        else:
            end_i = len(spans)
            raw_end = len(seg_text)
        if end_i >= len(spans) and seg_text[raw_end:].strip():
            raw_end = len(seg_text)

        cs = _snap_start_left(seg_text, raw_start)
        ce = _snap_end_right(seg_text, raw_end)
        cs, ce = _trim_slice_bounds(seg_text, cs, ce)
        if cs >= ce:
            if end_i >= len(spans):
                break
            start_i = max(start_i + 1, end_i)
            continue

        piece_txt = seg_text[cs:ce]
        full_len = len(cut_tok.encode(piece_txt, add_special_tokens=True).ids)
        while full_len > piece_cap:
            if end_i > start_i + 1:
                end_i -= 1
                cand_end = _snap_end_right(seg_text, spans[end_i - 1][1])
                _, trimmed_end = _trim_slice_bounds(seg_text, cs, cand_end)
                if trimmed_end <= cs:
                    break
                ce = trimmed_end
                piece_txt = seg_text[cs:ce]
                full_len = len(cut_tok.encode(piece_txt, add_special_tokens=True).ids)
            else:
                next_ce = _snap_end_left(seg_text, ce - 1, cs)
                if next_ce <= cs:
                    break
                _, trimmed_end = _trim_slice_bounds(seg_text, cs, next_ce)
                if trimmed_end <= cs:
                    break
                ce = trimmed_end
                piece_txt = seg_text[cs:ce]
                full_len = len(cut_tok.encode(piece_txt, add_special_tokens=True).ids)

        out.append((seg_start + cs, seg_start + ce, piece_txt, full_len))
        covered_end = max(covered_end, ce)
        if ce >= len(seg_text) or not seg_text[ce:].strip():
            break

        if end_i == 0 or (end_i - 1 < len(spans) and ce < spans[end_i - 1][1]):
            forced_start = ce
        else:
            next_i = end_i if seg_overlap == 0 else max(start_i + 1, end_i - seg_overlap)
            if next_i >= len(spans) or next_i <= start_i:
                forced_start = ce
            else:
                start_i = next_i
                if spans[start_i][0] > ce and seg_text[ce : spans[start_i][0]].strip():
                    forced_start = ce
    return out


def _cut_segment_words(
    p_text: str,
    seg_start: int,
    seg_end: int,
    *,
    body_budget: int,
    seg_overlap: int,
) -> list[tuple[int, int, str, int]]:
    seg_text = p_text[seg_start:seg_end]
    word_spans = [m.span() for m in re.finditer(r"\S+", seg_text)]
    if not word_spans:
        return []
    out: list[tuple[int, int, str, int]] = []
    start_i = 0
    while start_i < len(word_spans):
        end_i = min(start_i + body_budget, len(word_spans))
        cs = word_spans[start_i][0]
        ce = word_spans[end_i - 1][1]
        piece_txt = seg_text[cs:ce]
        out.append((seg_start + cs, seg_start + ce, piece_txt, end_i - start_i))
        if end_i >= len(word_spans):
            break
        start_i = end_i if seg_overlap == 0 else max(start_i + 1, end_i - seg_overlap)
    return out


def gate_extracted_document(
    doc: ExtractedDocument,
    *,
    gate: Callable[[str], str],
    svc: ConfigService | None = None,
) -> GatedDocument:
    """Gate extracted document (file name, section labels, and text) before any cutting."""
    svc = svc or ConfigService()
    if not isinstance(doc, ExtractedDocument) or gate is None or not callable(gate):
        refuse(svc, "MSG-DOC-12", reason=str(_setting(svc, "missing_gate_reason")))
    gated_name = str(gate(doc.source_path.stem))
    gated_sections = tuple(
        replace(sec, label=str(gate(sec.label)), text=str(gate(sec.text)))
        for sec in doc.sections
    )
    joined = "\n\n".join(s.text for s in gated_sections if s.text)
    gated_sha = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    return GatedDocument(
        source_name=gated_name,
        format_name=doc.format_name,
        sections=gated_sections,
        text=joined,
        raw_sha256=doc.raw_sha256,
        gated_sha256=gated_sha,
    )


def _unbounded_tokenizer_copy(tokenizer: Any) -> Any:
    """Return an unbounded tokenizer, reusing it directly if already unbounded."""
    if hasattr(tokenizer, "unbounded_tokenizer"):
        return tokenizer.unbounded_tokenizer
    if getattr(tokenizer, "truncation", None) is None and getattr(tokenizer, "padding", None) is None:
        return tokenizer
    cut_tok = type(tokenizer).from_str(tokenizer.to_str())
    cut_tok.no_truncation()
    cut_tok.no_padding()
    return cut_tok


def cut_passages_and_pieces(
    doc: GatedDocument,
    *,
    doc_id: str,
    folder: str,
    config: EngineConfig,
    tokenizer: Any | None = None,
    svc: ConfigService | None = None,
    deny_roles: tuple[str, ...] = (),
    allowed_roles: tuple[str, ...] | None = None,
    admin_only: bool | None = None,
    authoritative: bool | None = None,
    section_piece_rights: Mapping[int, Sequence[PieceRightsSpan]] | None = None,
) -> CutResult:
    """Pure cutter: accepts ONLY a GatedDocument; splits sections into parents and pieces."""
    svc = svc or ConfigService()
    if not isinstance(doc, GatedDocument) or not doc.gated_sha256:
        refuse(svc, "MSG-DOC-12", reason=str(_setting(svc, "missing_gate_reason")))
    norm_folder = normalise_folder(svc, folder)
    if allowed_roles is None or admin_only is None:
        resolved_allowed, resolved_admin = resolve_acl(norm_folder, config, svc)
        allowed_roles = resolved_allowed if allowed_roles is None else allowed_roles
        admin_only = resolved_admin if admin_only is None else admin_only
    if authoritative is None:
        authoritative = _is_authoritative(norm_folder, config, svc)

    parent_max_words = int(config.get("retrieval.parent_max_words"))
    piece_cap = int(config.get("retrieval.chunk_max_tokens"))
    overlap = int(config.get("retrieval.chunk_overlap_tokens"))
    if overlap >= piece_cap or piece_cap < 1 or overlap < 0:
        refuse(svc, "MSG-DOC-06")

    parent_sep = str(_setting(svc, "parent_id_separator"))
    piece_sep = str(_setting(svc, "piece_id_separator"))
    struct_sep = str(_setting(svc, "structure_separator"))

    parents: list[ParentPassage] = []
    pieces: list[PieceItem] = []

    cut_tok: Any | None = None
    if tokenizer is not None:
        mode = str(_setting(svc, "index_mode_tokens"))
        trunc_cfg = getattr(tokenizer, "truncation", None)
        if isinstance(trunc_cfg, dict) and isinstance(trunc_cfg.get("max_length"), int):
            piece_cap = min(piece_cap, int(trunc_cfg["max_length"]))
        reserve = int(_setting(svc, "special_token_reserve"))
        body_budget = piece_cap - reserve
        if body_budget < 1 or overlap >= body_budget:
            refuse(svc, "MSG-DOC-06")
        cut_tok = _unbounded_tokenizer_copy(tokenizer)
    else:
        mode = str(_setting(svc, "index_mode_words"))
        body_budget = piece_cap

    parent_ord = 0
    piece_ord = 0
    for sec_idx, sec in enumerate(doc.sections):
        sec_rights = list(section_piece_rights.get(sec_idx, ())) if section_piece_rights else []
        if section_piece_rights and sec.repeats_head_of is not None:
            # A repeated first row is never more visible than the original: every rights span that touches the
            # original block from its start through its first row also covers the repeat (note + row) here.
            src = doc.sections[sec.repeats_head_of]
            src_end = _end_of_lines(src.text, src.table_head_lines)
            dst_end = _end_of_lines(sec.text, sec.table_head_lines)
            sec_rights.extend(
                replace(r, start=0, end=dst_end)
                for r in section_piece_rights.get(sec.repeats_head_of, ())
                if r.start < src_end and r.end > 0
            )
        for p_start, p_end, p_text in _split_words_into_parents(sec.text, max_words=parent_max_words):
            parent_id = f"{doc_id}{parent_sep}{parent_ord}"
            parents.append(
                ParentPassage(
                    parent_id=parent_id,
                    doc_id=doc_id,
                    section_label=sec.label,
                    ordinal=parent_ord,
                    text=p_text,
                    allowed_roles=allowed_roles,
                    deny_roles=deny_roles,
                    admin_only=admin_only,
                    authoritative=authoritative,
                )
            )
            structure = f"{doc.source_name}{struct_sep}{sec.label}" if sec.label else doc.source_name
            rel_rights = [
                PieceRightsSpan(
                    start=r.start - p_start,
                    end=r.end - p_start,
                    allowed_roles=r.allowed_roles,
                    deny_roles=r.deny_roles,
                    admin_only=r.admin_only,
                )
                for r in sec_rights
                if r.end > p_start and r.start < p_end
            ]
            segments = _split_parent_by_rights(len(p_text), rel_rights)
            for seg_start, seg_end, own_rights, no_overlap in segments:
                seg_overlap = 0 if no_overlap else overlap
                if cut_tok is not None:
                    slices = _cut_segment_tokens(
                        p_text,
                        seg_start,
                        seg_end,
                        cut_tok=cut_tok,
                        body_budget=body_budget,
                        piece_cap=piece_cap,
                        seg_overlap=seg_overlap,
                    )
                else:
                    slices = _cut_segment_words(
                        p_text,
                        seg_start,
                        seg_end,
                        body_budget=body_budget,
                        seg_overlap=seg_overlap,
                    )
                for cs, ce, piece_txt, tok_count in slices:
                    # The fixed "not read" marker is shown in the parent text but never matches a keyword search.
                    search_body = "" if sec.unreadable else piece_txt
                    pieces.append(
                        PieceItem(
                            piece_id=f"{parent_id}{piece_sep}{piece_ord}",
                            parent_id=parent_id,
                            doc_id=doc_id,
                            ordinal=piece_ord,
                            text=piece_txt,
                            search_text=normalize_digits(f"{structure}\n{search_body}"),
                            structure=structure,
                            token_count=tok_count,
                            allowed_roles=allowed_roles,
                            deny_roles=deny_roles,
                            admin_only=admin_only,
                            authoritative=authoritative,
                            own_allowed_roles=own_rights.allowed_roles if own_rights is not None else None,
                            own_deny_roles=own_rights.deny_roles if own_rights is not None else None,
                            own_admin_only=own_rights.admin_only if own_rights is not None else None,
                            start_offset=cs,
                            end_offset=ce,
                        )
                    )
                    piece_ord += 1
            parent_ord += 1

    return CutResult(mode=mode, parents=tuple(parents), pieces=tuple(pieces), gated_sha256=doc.gated_sha256)


def embed_cut_result(
    cut: CutResult,
    *,
    provider: Any,
    svc: ConfigService | None = None,
) -> list[list[float]]:
    """Embed ONLY piece texts from a gated CutResult.

    Providers that set ``checks_length_in_embed = True`` (such as OnnxEmbeddingAdapter)
    perform the single authoritative length check inside ``embed()``; this wrapper only
    checks length for providers that do not check inside ``embed()``.
    """
    svc = svc or ConfigService()
    if not isinstance(cut, CutResult) or not cut.gated_sha256:
        refuse(svc, "MSG-DOC-12", reason=str(_setting(svc, "missing_gate_reason")))
    if not cut.pieces:
        return []
    if not bool(getattr(provider, "checks_length_in_embed", False)):
        raw_cap = getattr(provider, "max_seq_length", None)
        if isinstance(raw_cap, int) and not isinstance(raw_cap, bool) and raw_cap > 0:
            tok = getattr(provider, "unbounded_tokenizer", None) or getattr(provider, "_tokenizer", None)
            if tok is not None and hasattr(tok, "encode"):
                check_tok = _unbounded_tokenizer_copy(tok)
                for piece in cut.pieces:
                    actual_tokens = len(check_tok.encode(piece.text, add_special_tokens=True).ids)
                    if actual_tokens > raw_cap:
                        refuse(svc, "MSG-DOC-14", value=actual_tokens, model_cap=raw_cap)
            elif hasattr(provider, "count_query_tokens"):
                for piece in cut.pieces:
                    actual_tokens = int(provider.count_query_tokens(piece.text))
                    if actual_tokens > raw_cap:
                        refuse(svc, "MSG-DOC-14", value=actual_tokens, model_cap=raw_cap)
            else:
                for piece in cut.pieces:
                    if piece.token_count > raw_cap:
                        refuse(svc, "MSG-DOC-14", value=piece.token_count, model_cap=raw_cap)
    return provider.embed([p.text for p in cut.pieces])


def ingest_file(
    path: Path,
    *,
    doc_id: str,
    folder: str,
    config: EngineConfig,
    svc: ConfigService | None = None,
    deny_roles: tuple[str, ...] = (),
    policy: SensitivePolicy | None = None,
) -> list[Chunk]:
    """Read, chunk, mask and attach ACL fields to every chunk. Nothing is stored here."""
    svc = svc or ConfigService()
    folder = normalise_folder(svc, folder)
    text, digest = read_supported_text(Path(path), config=config, svc=svc)
    title = Path(path).stem
    if config.get("privacy.mask_customer_data"):
        policy = policy or build_policy(config, svc)
        text = policy.mask_text(text)  # mask the whole document first: no value can straddle a chunk edge
        title = policy.mask_text(title)
    spans = chunk_text(
        text,
        title=title,
        max_tokens=int(config.get("retrieval.chunk_max_tokens")),
        overlap_tokens=int(config.get("retrieval.chunk_overlap_tokens")),
        svc=svc,
    )
    allowed, admin_only = resolve_acl(folder, config, svc)
    authoritative = _is_authoritative(folder, config, svc)
    joiner = str(_setting(svc, "chunk_id_separator"))
    chunks: list[Chunk] = []
    for span in spans:
        stored = span.text
        chunks.append(
            Chunk(
                chunk_id=f"{doc_id}{joiner}{span.ordinal}",
                doc_id=doc_id,
                ordinal=span.ordinal,
                start=span.start,
                end=span.end,
                text=stored,
                search_text=normalize_digits(f"{span.structure} {stored}"),
                structure=span.structure,
                content_hash=digest,
                folder=folder,
                allowed_roles=allowed,
                deny_roles=tuple(deny_roles),
                admin_only=admin_only,
                authoritative=authoritative,
            )
        )
    return chunks
