"""Adapt existing file readers into immutable package contracts."""

from __future__ import annotations

import datetime as dt
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, Protocol, Sequence

from autorag.engine import scan_table
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    ArtifactRef, Column, Coverage, CoverageUnit, DataTime, Decision, Envelope, Grain, Locator, PackageError,
    Part, Profile, Resource, Rights, Scalar, Span, TablePayload, TextPayload, TypeSpec, Version,
    assembly_inventory_hash, package_hash,
)
from autorag.engine.file_private import ColumnRule
from autorag.engine.pdf_source import read_pdf
from autorag.engine.sensitive import SensitivePolicy, build_floor_policy
from autorag.engine.sheet_source import read_workbook
from autorag.engine.excel_source import sheet_notes
from autorag.engine.source_rows import Place, ReadError, Table, TextBlock, lexical, type_spec
from autorag.engine.text_source import read_delimited, read_text_file


class AdapterError(ValueError):
    """Stable, data-free refusal raised at the file adapter boundary."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class IdentityRegistry(Protocol):
    """Application-owned stable IDs for source and child resource paths."""

    def get_id(self, kind: str, path: tuple[str, ...]) -> str: ...


@dataclass(frozen=True)
class FilePackageContext:
    config: EngineConfig
    svc: ConfigService
    rights: Rights
    max_rows: int
    max_columns: int
    max_bytes: int
    preview_rows: int
    total_words: tuple[str, ...]
    privacy_decisions: Mapping[tuple[str, ...], Literal["public", "private", "unclassified"]] = field(default_factory=dict)
    policy: SensitivePolicy | None = None
    tokenizer: Any | None = None
    # what the admin chose: encoding, separator, tables, hidden_sheets, hidden_lines, regions (see the readers)
    choices: Mapping[str, Any] = field(default_factory=dict)
    max_unpacked_bytes: int = 500_000_000
    pdf_max_pages: int = 1000
    pdf_margin_share: float = 0.1
    all_tables: bool = False  # the admin chose the whole file: every table the reader finds
    # where the rows of a chosen table are kept: (table id, [(column id, type kind)], rows of text); private columns never
    row_sink: Any | None = None
    stop_requested: Callable[[], bool] | None = None
    select_all: bool = False  # the admin chose the files: every table without an open question is used
    judge_values: bool = False  # judge each column's values as for a database, instead of leaving it unjudged


@dataclass(frozen=True)
class RetainedText:
    content_id: str
    text: str


@dataclass(frozen=True)
class FilePackageResult:
    packages: tuple[Envelope, ...]
    coverage: Coverage
    artifacts: tuple[RetainedText, ...]
    limitations: tuple[str, ...]
    ocr_warnings: tuple[str, ...] = ()
    ocr_reviews: tuple[Mapping[str, Any], ...] = ()
    rows: tuple[tuple[str, Table], ...] = ()  # (resource id of a table package, its typed rows)
    scan_tables: tuple[Any, ...] = ()  # tables found on scanned pages, before they become packages
    scan_cells: tuple[Mapping[str, Any], ...] = ()  # cells of a scan nobody has confirmed


_OCR_REFUSALS = ("UI-SOURCE-OCR-PAGE-MISSING", "UI-SOURCE-OCR-PAGE-UNREADABLE", "UI-SOURCE-OCR-TOO-MANY-PAGES")


def _scan_limits(sections: Sequence[Any]) -> tuple[str, ...]:
    """What is said beside a passage that was read from a scan. No word or figure of the page is repeated here:
    a withheld number must not come back through this list."""
    scanned = [section for section in sections if section.method == "ocr"]
    if not scanned:
        return ()
    unsure = sum(not item.usable for section in scanned for item in section.numeric_proposals)
    lowest = min((word.confidence for section in scanned for word in section.ocr_words), default=0)
    return ("read_from_scan", f"scan_unsure_numbers:{unsure}", f"scan_lowest_confidence:{lowest:.0f}")


def _path_key(path: Path) -> tuple[str, ...]:
    return (str(path.resolve()),)


def _id(registry: IdentityRegistry, kind: str, *path: str) -> str:
    try:
        value = registry.get_id(kind, tuple(path))
    except Exception as exc:
        raise AdapterError("identity_registry_refused") from exc
    if not isinstance(value, str) or not value: raise AdapterError("identity_registry_invalid")
    return value


def _rights(base: Rights, source_id: str, resource_id: str, related: tuple[str, ...] = ()) -> Rights:
    resource_ids = tuple(sorted(set(base.resource_ids) | {source_id, resource_id, *related}))
    return base.model_copy(update={"resource_ids": resource_ids})


def _time() -> DataTime:
    instant = dt.datetime.now(dt.timezone.utc)
    return DataTime(read_started=instant, read_finished=instant, source_modified=None, snapshot_at=None,
                    basis="unestablished", consistency_token=None, source_timezone=None)


def _coverage(units: Sequence[CoverageUnit], *, inventory_complete: bool, schema_complete: bool, reasons: Sequence[str]) -> Coverage:
    normalized = tuple(units)
    inventory_hash = sha256_hex(canonical_json([
        {"resource_id": unit.resource_id, "selected": unit.selected, "state": unit.state,
         "reason": unit.reason, "locator": unit.locator.model_dump(mode="json")}
        for unit in sorted(normalized, key=lambda item: canonical_json(item.model_dump(mode="json")))
    ]))
    return Coverage(inventory_complete=inventory_complete, inventory_hash=inventory_hash, units=normalized,
                    copy_complete=False, schema_complete=schema_complete, profiles_complete=False, reasons=tuple(reasons))


def _resource(registry: IdentityRegistry, path: tuple[str, ...], kind: Literal["document", "table"], name: str,
              source_id: str, locator: Locator, parent_id: str | None = None) -> Resource:
    resource_id = _id(registry, kind, *path)
    return Resource(id=resource_id, parent_id=parent_id or source_id, source_id=source_id, kind=kind, name=name,
                    native_key=None, incarnation=_id(registry, "incarnation", *path), locator=locator)


def _envelope(*, registry: IdentityRegistry, context: FilePackageContext, path: Path, source_id: str,
              resource: Resource, payload: TablePayload | TextPayload, kind: Literal["TABLE", "TEXT"],
              coverage: Coverage, fingerprint: str, part: Part, retained: tuple[ArtifactRef, ...] = (),
              related: tuple[str, ...] = (), package_key: tuple[str, ...] = ()) -> Envelope:
    package_id = _id(registry, "package", kind, resource.id, *_path_key(path), *package_key)
    envelope = Envelope(format=Version(major=1, minor=0), package_id=package_id, revision=1, payload_kind=kind,
                        source_id=source_id, resource_id=resource.id, original_locator=resource.locator,
                        data_time=_time(), rights=_rights(context.rights, source_id, resource.id, related),
                        content_fingerprint=fingerprint, extraction_name="file_package_adapter", extraction_version="1",
                        dependencies=(), coverage=coverage, part=part, retained=retained, related_resource_ids=related,
                        package_hash=fingerprint, payload=payload)
    return envelope.model_copy(update={"package_hash": package_hash(envelope)})


def _safe_text(context: FilePackageContext, value: str) -> str:
    return context.policy.mask_text(value)


def _loc(path: Path, context: FilePackageContext, *, sheet: str | None = None, page: int | None = None, row: int | None = None,
         column: int | None = None, start: int | None = None, end: int | None = None) -> Locator:
    return Locator(uri=_safe_text(context, path.name), page=page, sheet=_safe_text(context, sheet) if sheet is not None else None, region=None, row=row, column=column,
                   start=start, end=end, selector=None)


def _text_package(*, path: Path, registry: IdentityRegistry, context: FilePackageContext, source_id: str,
                  text: str, text_parts: tuple[str, ...], title: str, locators: tuple[Locator, ...], headings: tuple[tuple[str, ...], ...],
                  coverage: Coverage, package_suffix: tuple[str, ...], linked_tables: tuple[str, ...] = (),
                  methods: tuple[str, ...] = (), limitations: tuple[tuple[str, ...], ...] = ()) -> tuple[Envelope, RetainedText]:
    if len(text_parts) != len(locators) or len(text_parts) != len(headings) or "\n\n".join(text_parts) != text:
        raise AdapterError("text_span_inventory_mismatch")
    document_path = (*_path_key(path), "document")
    document = _resource(registry, document_path, "document", _safe_text(context, path.stem), source_id, _loc(path, context))
    artifact_id = _id(registry, "content", *document_path, *package_suffix)
    artifact = ArtifactRef(content_id=artifact_id, path=f"{artifact_id}.txt", sha256=sha256_hex(text),
                           bytes=len(text.encode("utf-8")), media_type="text/plain;charset=utf-8")
    spans: list[Span] = []
    cursor = 0
    # The adapter owns the retained text layout, so every code-point range is exact by construction.
    for index, (piece, locator, heading) in enumerate(zip(text_parts, locators, headings)):
        start = cursor
        end = start + len(piece)
        method = methods[index] if methods else "native"
        span_limits = limitations[index] if limitations else ()
        spans.append(Span(id=_id(registry, "span", *document_path, *package_suffix, str(index)), locator=locator,
                          heading_path=heading, order=index, artifact_content_id=artifact_id, start=start, end=end,
                          text=piece, method=method, limitations=span_limits, rights=_rights(context.rights, source_id, document.id)))
        cursor = end + len("\n\n")
    payload = TextPayload(document=document, title=title, spans=tuple(spans), linked_table_ids=linked_tables,
                          extraction_limitations=coverage.reasons)
    part = Part(assembly_id=_id(registry, "assembly", *document_path, *package_suffix), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TEXT", payload), column_ids=(), span_ids=tuple(span.id for span in spans))
    envelope = _envelope(registry=registry, context=context, path=path, source_id=source_id, resource=document,
                         payload=payload, kind="TEXT", coverage=coverage, fingerprint=sha256_hex(text), part=part,
                         retained=(artifact,), related=linked_tables, package_key=package_suffix)
    return envelope, RetainedText(content_id=artifact_id, text=text)


def _failure(path: Path, registry: IdentityRegistry, context: FilePackageContext, reason: str, *, ocr_warning: bool = False) -> FilePackageResult:
    source_id = _id(registry, "source", *_path_key(path))
    source_resource = _resource(registry, (*_path_key(path), "source"), "document", _safe_text(context, path.name), source_id, _loc(path, context))
    unit = CoverageUnit(resource_id=source_resource.id, locator=_loc(path, context), selected=True, state="unreadable", reason=reason,
                        exclusion_decision_id=None)
    coverage = _coverage((unit,), inventory_complete=False, schema_complete=False, reasons=(reason,))
    ocr_warnings = (reason,) if ocr_warning else ()
    return FilePackageResult(packages=(), coverage=coverage, artifacts=(), limitations=(reason,), ocr_warnings=ocr_warnings)


def ingest_file(path: str | Path, *, registry: IdentityRegistry, context: FilePackageContext,
                confirmed_tables: Sequence[str] = ()) -> FilePackageResult:
    """Read one text, Markdown, PDF, CSV, or Excel file through the existing engine readers."""
    if context.policy is None:  # once per file: building it for every name took most of the time
        context = replace(context, policy=build_floor_policy(context.svc))
    source_path = Path(path)
    suffix = source_path.suffix.casefold()
    if suffix in (".csv", ".tsv", ".xlsx", ".xlsm"):
        return _workbook_file(source_path, registry=registry, context=context, confirmed_tables=tuple(confirmed_tables))
    if suffix in (".txt", ".md", ".markdown"):
        return _encoded_text_file(source_path, registry=registry, context=context)
    if suffix in context.svc.engine_setting("sources_admin", "code_kinds"):
        return _code_file(source_path, registry=registry, context=context)
    result = _text_file(source_path, registry=registry, context=context)
    if result.scan_tables:
        return _with_scan_tables(result, source_path, registry=registry, context=context,
                                 confirmed_tables=tuple(confirmed_tables))
    # a PDF may be nothing but a table with a private column: no page words are kept, the typed table still is
    if suffix == ".pdf" and (result.packages or not any(unit.state == "unreadable" for unit in result.coverage.units)):
        return _with_pdf_tables(result, source_path, registry=registry, context=context,
                                confirmed_tables=tuple(confirmed_tables))
    return result


CODE = "code_not_calculated"  # the mark of a passage of program text


def _looks_like_a_table(text: str, svc: ConfigService) -> bool:
    """Whether many lines in a row end with a figure: a table the reader did not see as one."""
    most = int(svc.engine_setting("sources_admin", "pdf_table_like_lines"))
    run = 0
    for line in text.splitlines():
        words = line.split()
        run = run + 1 if len(words) > 1 and words[-1].replace(".", "").replace(",", "").isdigit() else 0
        if run >= most:
            return True
    return False


_SHEETS = (".csv", ".tsv", ".xlsx", ".xlsm")


def file_state(path: Path, result: FilePackageResult, svc: ConfigService) -> dict[str, Any]:
    """What the Build made of one chosen file: {"state": "read" | "partly" | "not", "why": reason codes}."""
    sheet = path.suffix.casefold() in _SHEETS
    if not result.packages:
        return {"state": "not", "why": list(dict.fromkeys([*result.limitations, *result.coverage.reasons]))
                or ["file_has_no_text"]}
    why: list[str] = [reason for unit in result.coverage.units if unit.state != "complete" and (reason := unit.reason)]
    why += [reason for reason in (*result.limitations, *result.coverage.reasons)
            if reason.startswith(("pdf_", "uncached_", "typed_table", "structured_table"))]
    mapped = []
    for reason in why:
        if reason in ("typed_table_adapter_not_available_for_document_region",
                      "structured_table_cells_not_returned_as_typed_table_by_document_reader"):
            reason = "table_kept_as_text"
        elif reason in ("awaiting_admin_answer", "awaiting_table_confirmation"):
            reason = "table_not_taken" if sheet else "table_kept_as_text"
        mapped.append(reason)
    if path.suffix.casefold() == ".pdf" and not result.rows and not mapped and any(
            _looks_like_a_table(span.text, svc) for package in result.packages if package.payload_kind == "TEXT"
            for span in package.payload.spans):
        mapped.append("table_kept_as_text")
    mapped += list(result.ocr_warnings)
    mapped = list(dict.fromkeys(mapped))
    return {"state": "partly" if mapped else "read", "why": mapped}


def note_sections(sheet: str, notes: Mapping[str, Any], svc: ConfigService, *, above: bool = True) -> list[tuple[str, str]]:
    """(place, text) of what stands beside the values of a sheet: title lines, formulas and cell comments."""
    place = svc.get_message("UI-PLACE-SHEET", sheet=sheet)
    lines = list(notes.get("above") or ()) if above else []
    for column, formula in (notes.get("formulas") or {}).items():
        key = "UI-NOTE-FORMULA-OTHERS" if column in (notes.get("others") or ()) else "UI-NOTE-FORMULA"
        lines.append(svc.get_message(key, column=column, formula=formula))
    lines += [svc.get_message("UI-NOTE-FORMULA-AT", cell=cell, column=column, formula=formula)
              for cell, column, formula in notes.get("further") or ()]
    lines += [svc.get_message("UI-NOTE-COMMENT", cell=cell, column=column, text=text)
              for cell, column, text in notes.get("comments") or ()]
    return [(place, line) for line in lines if str(line).strip()]


def code_blocks(text: str, svc: ConfigService) -> list[tuple[str, int, str]]:
    """(name, first line, text) of every function or procedure, with the comments above it, and of what stands between
    them; every line of the file is in exactly one block. The text is never run or calculated."""
    start = re.compile(str(svc.engine_setting("sources_admin", "code_starts")), re.IGNORECASE)
    marks = tuple(svc.engine_setting("sources_admin", "code_comment_marks"))
    lines = text.splitlines()
    cuts: dict[int, str] = {0: ""}
    for number, line in enumerate(lines):
        found = start.match(line)
        if found is None:
            continue
        first = number
        while first > 0 and lines[first - 1].strip().startswith(marks):
            first -= 1
        cuts[first] = found["name"] or line.strip()
    ordered = sorted(cuts)
    blocks = []
    for first, after in zip(ordered, [*ordered[1:], len(lines)]):
        body = "\n".join(lines[first:after]).strip("\n")
        if body.strip():
            blocks.append((cuts[first], first + 1, body))
    return blocks


def _code_file(path: Path, *, registry: IdentityRegistry, context: FilePackageContext) -> FilePackageResult:
    """A program file as passages, one for every function or procedure, marked as code that is not calculated."""
    try:
        _proposal, text, _fingerprint = read_text_file(path, max_bytes=context.max_unpacked_bytes,
                                                       preview_lines=context.preview_rows,
                                                       encoding=str(context.choices.get("encoding") or ""))
    except ReadError as exc:
        return _failure(path, registry, context, exc.reason)
    if text is None:
        return _failure(path, registry, context, "encoding_uncertain")
    blocks = [(name or path.name, line, context.policy.mask_text(body))
              for name, line, body in code_blocks(text, context.svc)]
    if not blocks:
        return _failure(path, registry, context, "file_has_no_text")
    source_id = _id(registry, "source", *_path_key(path))
    coverage = _coverage((CoverageUnit(resource_id=source_id, locator=_loc(path, context), selected=True, state="complete",
                                       reason=None, exclusion_decision_id=None),),
                         inventory_complete=True, schema_complete=True, reasons=())
    pieces = tuple(body for _name, _line, body in blocks)
    package, artifact = _text_package(
        path=path, registry=registry, context=context, source_id=source_id, text="\n\n".join(pieces), text_parts=pieces,
        title=_safe_text(context, path.stem), locators=tuple(_loc(path, context, row=line) for _n, line, _b in blocks),
        headings=tuple((context.svc.get_message("UI-PLACE-CODE", name=name),) for name, _l, _b in blocks),
        coverage=coverage, package_suffix=("code",), limitations=tuple((CODE,) for _ in blocks))
    return FilePackageResult(packages=(package,), coverage=coverage, artifacts=(artifact,), limitations=())


def _encoded_text_file(path: Path, *, registry: IdentityRegistry, context: FilePackageContext) -> FilePackageResult:
    """A text file in another encoding than UTF-8 is handed to the reader as UTF-8, only when the encoding is certain."""
    try:
        proposal, text, _fingerprint = read_text_file(path, max_bytes=context.max_unpacked_bytes, preview_lines=context.preview_rows,
                                                      encoding=str(context.choices.get("encoding") or ""))
    except ReadError as exc:
        return _failure(path, registry, context, exc.reason)
    if text is None:
        return _failure(path, registry, context, "encoding_uncertain")
    if proposal.encoding in ("utf-8", "utf-8-sig"):
        return _text_file(path, registry=registry, context=context)
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / path.name
        copy.write_bytes(text.encode("utf-8"))
        return _text_file(copy, registry=registry, context=context, origin=path)


def _text_file(path: Path, *, registry: IdentityRegistry, context: FilePackageContext,
               origin: Path | None = None) -> FilePackageResult:
    from autorag.engine import doc_ingest

    policy = context.policy
    read_from, path = path, origin or path  # identity and locators are those of the admin's file
    try:
        extracted = doc_ingest.extract_document(read_from, config=context.config, svc=context.svc, stop=context.stop_requested)
        page_count = _pdf_page_count(path) if extracted.format_name == "pdf" else len(extracted.sections) if extracted.format_name == "image" else 0
        gated = doc_ingest.gate_extracted_document(extracted, gate=policy.mask_text, policy=policy, svc=context.svc)
        source_id = _id(registry, "source", *_path_key(path))
        document_id = _id(registry, "document", *_path_key(path))
        cut = doc_ingest.cut_passages_and_pieces(
            # the folder is relative to the document root; rights come from the caller, never from the path
            gated, doc_id=document_id, folder="", config=context.config, tokenizer=context.tokenizer,
            svc=context.svc, allowed_roles=context.rights.allowed_roles, deny_roles=context.rights.deny_roles,
            admin_only=context.rights.admin_only, authoritative=False,
        )
    except doc_ingest.DocRefusal as exc:
        reason = exc.message if exc.message_id in _OCR_REFUSALS else f"reader_refusal:{exc.message_id}"
        return _failure(path, registry, context, reason,
                        ocr_warning=exc.message_id in _OCR_REFUSALS)
    except OSError:
        return _failure(path, registry, context, "source_unreadable")

    limitations = []
    limitations.extend(section.unreadable_reason for section in extracted.sections if section.unreadable_reason)
    if extracted.format_name in ("md", "markdown"):
        limitations.append("markdown_full_heading_path_not_returned_by_reader")
    if any(section.table_regions_lines or section.table_head_lines
           or (not section.unreadable and doc_ingest._table_line_regions(section.text, context.svc))
           for section in extracted.sections):
        limitations.append("structured_table_cells_not_returned_as_typed_table_by_document_reader")
    linked_tables = tuple(_id(registry, "table", *_path_key(path), section.label, str(section_index), str(region_index))
                          for section_index, section in enumerate(extracted.sections)
                          for region_index in range(len(section.table_regions_lines) or int(section.table_head_lines > 0)))
    units: list[CoverageUnit] = []
    for table_id in linked_tables:
        units.append(CoverageUnit(resource_id=table_id, locator=_loc(path, context), selected=True, state="pending",
                                  reason="typed_table_adapter_not_available_for_document_region", exclusion_decision_id=None))
    groups: dict[str, list[Any]] = {}
    for parent in cut.parents:
        page_number = _page_number(parent.section_label, context.svc) if extracted.format_name in ("pdf", "image") else None
        if page_number in extracted.unread_pages:
            continue  # the reader's "not read" marker is not source content
        groups.setdefault(parent.section_label if extracted.format_name in ("pdf", "image") else "document", []).append(parent)
    read_pages = {_page_number(group, context.svc) for group in groups} if extracted.format_name in ("pdf", "image") else {None}
    for page_number in (range(1, page_count + 1) if extracted.format_name in ("pdf", "image") else (None,)):
        unread = page_number in extracted.unread_pages
        blank = not unread and page_number not in read_pages
        units.append(CoverageUnit(resource_id=document_id, locator=_loc(path, context, page=page_number), selected=True,
                                  state="unreadable" if unread else "complete",
                                  reason="pdf_page_has_no_readable_text" if unread else "pdf_page_is_blank" if blank else None,
                                  exclusion_decision_id=None))
    if extracted.unread_pages:
        limitations.append("pdf_page_has_no_readable_text")
    coverage = _coverage(units, inventory_complete=True,
                         schema_complete="structured_table_cells_not_returned_as_typed_table_by_document_reader" not in limitations,
                         reasons=limitations)
    packages: list[Envelope] = []
    artifacts: list[RetainedText] = []
    for group_name, parents in groups.items():
        pieces = tuple(parent.text for parent in parents)
        artifact_text = "\n\n".join(pieces)
        locators = tuple(_loc(path, context, page=_page_number(group_name, context.svc) if extracted.format_name in ("pdf", "image") else None) for _parent in parents)
        headings = tuple((parent.section_label,) for parent in parents)
        package, artifact = _text_package(path=path, registry=registry, context=context, source_id=source_id,
                                          text=artifact_text, text_parts=pieces, title=_safe_text(context, path.stem), locators=locators, headings=headings,
                                          coverage=coverage, package_suffix=(group_name,), linked_tables=linked_tables,
                                          methods=tuple(next((section.method for section in extracted.sections if section.label == parent.section_label), "native") for parent in parents),
                                          limitations=tuple(_scan_limits([section for section in extracted.sections
                                                                          if section.label == parent.section_label])
                                                            for parent in parents))
        packages.append(package)
        artifacts.append(artifact)
    ocr_warnings = tuple(section.unreadable_reason for section in extracted.sections if section.unreadable_reason)
    from autorag.engine.ocr_reader import page_review

    ocr_reviews = tuple(review for section in extracted.sections if section.method == "ocr"
                        if (review := page_review(
                            [word for word in section.ocr_words if word not in section.ocr_private_words],
                            minimum_confidence=float(context.svc.engine_setting("sources_admin", "ocr_numeric_confidence")),
                            page=section.label,
                            maximum_numbers=int(context.svc.engine_setting("sources_admin", "ocr_review_max_numbers")))))
    return FilePackageResult(packages=tuple(packages), coverage=coverage, artifacts=tuple(artifacts),
                             limitations=tuple(limitations), ocr_warnings=ocr_warnings, ocr_reviews=ocr_reviews,
                             scan_tables=tuple(scan_table.file_tables(extracted.sections, context.svc)))


def _with_scan_tables(result: FilePackageResult, path: Path, *, registry: IdentityRegistry, context: FilePackageContext,
                      confirmed_tables: tuple[str, ...]) -> FilePackageResult:
    """Add the typed tables of the scanned pages to their text packages, and list the cells nobody has confirmed."""
    source_path = _path_key(path)
    source_id = _id(registry, "source", *source_path)
    units = [unit for unit in result.coverage.units if unit.reason != "typed_table_adapter_not_available_for_document_region"]
    limitations = [item for item in result.coverage.reasons
                   if item != "structured_table_cells_not_returned_as_typed_table_by_document_reader"]
    tables: list[Envelope] = []
    typed_rows: list[tuple[str, Table]] = []
    cells: list[Mapping[str, Any]] = []
    ids: list[str] = []
    schema_complete = True
    for number, scanned in enumerate(result.scan_tables):
        table = scan_table.typed_table(scanned, scan_table.table_name(path, number))
        selected = (context.select_all or table.name in confirmed_tables) and not table.questions
        package, table_id, complete = _table_package(
            table=table, path=path, registry=registry, context=context, source_id=source_id,
            table_path=(*source_path, table.name), selected=selected, units=units, limitations=limitations)
        schema_complete = schema_complete and complete
        if not selected:
            continue
        ids.append(table_id)
        tables.append(package)
        typed_rows.append((package.resource_id, table))
        columns = {column.resource.native_key: column for column in package.payload.columns}
        mixed = {position for position, found in enumerate(table.columns, start=1) if found.reason == "mixed_values"}
        for position, found in enumerate(table.columns, start=1):
            column = columns.get(str(position))  # a column with a hidden name is not in the package and not named
            if column is not None and position in mixed:
                cells.append({"mixed": True, "file": path.name, "table": table.name, "column": column.resource.name})
        for ordinal, row in enumerate(scanned.rows, start=1):
            for position, cell in enumerate(row.cells, start=1):
                column = columns.get(str(position))
                if cell.unsure and position not in mixed and column is not None and column.privacy == "public":
                    cells.append({"table_id": package.resource_id, "column_id": column.resource.id, "row": ordinal,
                                  "page": row.page, "file": path.name, "column": column.resource.name,
                                  "read": cell.text, "second_read": cell.second_read, "crops": list(cell.crops),
                                  "readings": list(cell.readings), "agree": cell.agree, "proposal": cell.proposal,
                                  "row_name": _row_name(row, columns, position),
                                  "proofs": _public_sum_proofs(scanned, columns, row.page),
                                  "review_page_size": int(context.svc.engine_setting("sources_admin", "ocr_review_page_values")),
                                  "weak": row.weak, "why": cell.why})
    coverage = _coverage(units, inventory_complete=True, schema_complete=schema_complete,
                         reasons=tuple(dict.fromkeys(limitations)))
    texts = []
    for package in result.packages:
        payload = package.payload.model_copy(update={"linked_table_ids": tuple(ids)})
        rights = _rights(context.rights, source_id, package.resource_id, tuple(ids))
        texts.append(package.model_copy(update={"payload": payload, "rights": rights, "related_resource_ids": tuple(ids)}))
    return replace(result, packages=_finalize((*texts, *tables), coverage), coverage=coverage,
                   limitations=tuple(dict.fromkeys(limitations)), rows=tuple(typed_rows), scan_cells=tuple(cells),
                   scan_tables=())


def _row_name(row: Any, columns: Mapping[str, Any], position: int) -> str:
    """The heading of a row: its first cell, only when it is surely read, from a public column and not the cell asked."""
    first = columns.get("1")
    if position == 1 or first is None or first.privacy != "public" or not row.cells or row.cells[0].unsure:
        return ""
    return row.cells[0].text


def _public_sum_proofs(scanned: Any, columns: Mapping[str, Any], page: int) -> list[dict[str, Any]]:
    """A proof is shown only when its source column is public."""
    shown = []
    for proof_page, index, total, parts in scanned.proofs:
        column = columns.get(str(index + 1))
        if proof_page == page and column is not None and column.privacy == "public":
            shown.append({"column": scanned.header[index], "total": total, "parts": parts})
    return shown


def _pdf_page_count(path: Path) -> int:
    import pypdfium2

    pdf = pypdfium2.PdfDocument(path.read_bytes())
    try:
        return len(pdf)
    finally:
        pdf.close()


def _page_number(label: str, svc: ConfigService) -> int | None:
    prefix = str(svc.engine_setting("doc_ingest", "pdf_page_label_prefix"))
    if not label.startswith(prefix): return None
    suffix = label[len(prefix):]
    return int(suffix) if suffix.isdigit() else None


_ERROR_REASONS = {
    "formula_no_stored_value": "uncached_formula_has_no_value",
    "field_missing_in_a_short_record": "short_csv_record_error",
    "record_longer_than_header": "csv_record_longer_than_header",
    scan_table.NOT_READ: scan_table.NOT_READ,
}
_ROW_UNITS = 100  # places named one by one; the reason stands for the rest


def _table_package(*, table: Table, path: Path, registry: IdentityRegistry, context: FilePackageContext, source_id: str,
                   table_path: tuple[str, ...], selected: bool, units: list[CoverageUnit],
                   limitations: list[str]) -> tuple[Envelope | None, str, bool]:
    """(package when confirmed, table id, schema complete) for one typed table of any reader."""
    policy = context.policy
    table_id = _id(registry, "table", *table_path)
    sheet, page = table.place.sheet, table.place.page
    place = _loc(path, context, sheet=sheet, page=page)
    reasons: list[str] = []
    error_rows: dict[int, str] = {}
    for row in table._typed():
        for cell in row.cells:
            if cell.state == "error":
                reason = _ERROR_REASONS.get(cell.reason, "cell_value_unreadable")
                reasons.append(reason)
                error_rows.setdefault(cell.place.row or 0, reason)
    for row_number, reason in list(error_rows.items())[:_ROW_UNITS]:
        units.append(CoverageUnit(resource_id=table_id, locator=_loc(path, context, sheet=sheet, page=page, row=row_number or None),
                                  selected=True, state="unreadable", reason=reason, exclusion_decision_id=None))
    broken = bool(error_rows)
    asked = [question.reason for question in table.questions]
    reasons = list(dict.fromkeys([*reasons, *asked, *table.notes]))
    state = "unreadable" if broken else "pending" if asked or not selected else "complete"
    reason = reasons[0] if broken else "awaiting_admin_answer" if asked else None if selected else "awaiting_table_confirmation"
    units.append(CoverageUnit(resource_id=table_id, locator=place, selected=selected, state=state, reason=reason,
                              exclusion_decision_id=None))
    limitations.extend(reasons)
    schema_complete = not broken and not asked
    if not selected:
        return None, table_id, schema_complete
    resource = _resource(registry, table_path, "table", _safe_text(context, table.name), source_id,
                         _loc(path, context, sheet=sheet, page=page), source_id)
    columns: list[Column] = []
    profiles: list[Profile] = []
    kept: list[int] = []  # positions whose values may enter the content fingerprint
    for index, column in enumerate(table.columns):
        identity_path = (*table_path, str(column.position))
        decision = context.privacy_decisions.get(("column", *identity_path))
        sensitive_name = bool(policy.name_match(column.name))
        about_a_person = decision is None and ColumnRule(context.svc, policy).private(
            column.name, [row.cells[index].value for row in table._typed() if row.cells[index].state == "value"
                          and isinstance(row.cells[index].value, str)], path.stem)
        privacy = "private" if sensitive_name or about_a_person or decision == "private" else (decision or "unclassified")
        if privacy == "unclassified" and context.judge_values:
            privacy = _judged(context, table, index, column.name)
        elif privacy == "unclassified" and decision is None and context.row_sink is not None:
            # the Build reads every row: a column whose name and values show nothing personal is open, as a database
            # column that was checked is
            privacy = "private" if _personal(table, index, column.kind, column.scale, policy) else "public"
        if privacy not in ("public", "private", "unclassified"): raise AdapterError("invalid_privacy_decision")
        if sensitive_name:
            units.append(CoverageUnit(resource_id=_id(registry, "column", *identity_path), locator=place, selected=True,
                                      state="excluded", reason="sensitive_column_metadata_hidden", exclusion_decision_id=None))
            continue
        column_resource = Resource(id=_id(registry, "column", *identity_path), parent_id=resource.id, source_id=source_id,
                                   kind="column", name=policy.mask_text(column.name), native_key=str(column.position),
                                   incarnation=_id(registry, "incarnation", *identity_path),
                                   locator=_loc(path, context, sheet=sheet, page=page, column=column.position))
        if privacy != "private":
            kept.append(index)
        columns.append(Column(resource=column_resource, ordinal=len(columns) + 1, type=type_spec(column), nullable=True,
                              privacy=privacy, metadata_visible=True, comment=None))
        profiles.append(Profile(column_id=column_resource.id, scope_hash=context.rights.revision, method="none",
                                examined_rows=0, population_rows=None, truncated=False, null_count=None,
                                distinct_count=None, minimum=None, maximum=None, examples=(),
                                limitations=("profile_not_produced_by_reader",)))
    if context.row_sink is not None:
        rows = [[None if row.cells[index].state != "value" else lexical(row.cells[index].value) for index in kept]
                for row in table._typed()]
        context.row_sink(resource.id, [(column.resource.id, column.type.kind) for column in columns
                                       if column.privacy != "private"], rows)
        # a few masked values of each kept column, as a database side shows them to the AI
        profiles = [profile.model_copy(update={"method": "sample", "examined_rows": len(rows), "truncated": False,
                                               "examples": tuple(Scalar(type=column.type, lexical=value)
                                                                 for value in _examples(rows, place, context.preview_rows)
                                                                 if policy.mask_text(value) == value)})
                    for place, (column, profile) in enumerate(zip(columns, profiles))]
    proposal = {"name": table.name, "region": table.region, "columns": [[c.name, c.kind] for c in table.columns]}
    payload = TablePayload(table=resource, columns=tuple(columns), profiles=tuple(profiles), keys=(), links=(),
                           grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(),
                                       period_column_id=None, decision=Decision(id=_id(registry, "decision", *table_path),
                                       state="unknown", actor_id=None, decided_at=None, answer_verbatim=None,
                                       proposal_hash=sha256_hex(canonical_json(proposal)), evidence=(), dependencies=())),
                           presence=(), source_rows=None,
                           copy_table_id=_id(registry, "copy-table", *table_path), schema_hash=sha256_hex(""))
    schema_hash = sha256_hex(canonical_json({"table": resource.model_dump(mode="json"),
        "columns": [column.model_dump(mode="json") for column in columns]}))
    payload = payload.model_copy(update={"schema_hash": schema_hash})
    fingerprint = sha256_hex(canonical_json({
        "columns": [[column.resource.name, column.type.kind] for column in columns],
        "rows": [[[row.cells[index].state, "" if row.cells[index].value is None else lexical(row.cells[index].value)]
                  for index in kept] for row in table._typed()],
    }))
    part = Part(assembly_id=_id(registry, "assembly", *table_path), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TABLE", payload), column_ids=tuple(column.resource.id for column in columns), span_ids=())
    coverage = _coverage(units, inventory_complete=True, schema_complete=schema_complete, reasons=tuple(dict.fromkeys(limitations)))
    envelope = _envelope(registry=registry, context=context, path=path, source_id=source_id, resource=resource,
                         payload=payload, kind="TABLE", coverage=coverage, fingerprint=fingerprint, part=part)
    return envelope, table_id, schema_complete


def _personal(table: Table, index: int, kind: str, scale: int | None, policy: SensitivePolicy) -> bool:
    if kind in ("date", "datetime", "time", "bool") or (kind == "decimal" and scale):
        return False
    return any(cell.state == "value" and policy.mask_text(text) != text
               for row in table._typed() for cell in (row.cells[index],) for text in (lexical(cell.value) if
               cell.state == "value" else "",))


def _examples(rows: Sequence[Sequence[str | None]], place: int, most: int) -> list[str]:
    found: dict[str, None] = {}
    for row in rows:
        if row[place] is not None:
            found.setdefault(row[place])
            if len(found) >= most:
                break
    return list(found)


def _judged(context: FilePackageContext, table: Table, index: int, name: str) -> str:
    """The same checks a database column gets: too few values stay unjudged, personal values and record numbers close."""
    values = [row.cells[index].value for row in table._typed() if row.cells[index].state == "value"]
    if len(values) < int(context.config.get("auto_build.min_value_check_rows")):
        return "unclassified"
    written = [lexical(value) for value in values]
    if context.policy.classify_column(name, written).sensitive or context.policy.is_opaque_id_column(
            written, float(context.config.get("auto_build.inclusion_min_share"))):
        return "private"
    return "public"


def _finalize(packages: Sequence[Envelope], coverage: Coverage) -> tuple[Envelope, ...]:
    out = []
    for package in packages:
        package = package.model_copy(update={"coverage": coverage})
        out.append(package.model_copy(update={"package_hash": package_hash(package)}))
    return tuple(out)


def _workbook_file(path: Path, *, registry: IdentityRegistry, context: FilePackageContext,
                   confirmed_tables: tuple[str, ...]) -> FilePackageResult:
    source_path = _path_key(path)
    source_id = _id(registry, "source", *source_path)
    units: list[CoverageUnit] = []
    limitations: list[str] = []
    choices = context.choices
    try:
        if path.suffix.casefold() in (".csv", ".tsv"):
            options = dict((choices.get("tables") or {}).get(path.stem) or {})
            options.update({key: choices[key] for key in ("encoding", "separator", "header_line") if key in choices})
            read = read_delimited(path, name=path.stem, max_bytes=context.max_bytes, max_rows=context.max_rows,
                                  max_columns=context.max_columns, preview_rows=context.preview_rows,
                                  total_words=context.total_words, choices=options)
            if read.table is None:
                return _failure(path, registry, context, "encoding_uncertain" if read.questions[0].key == "encoding"
                                else "separator_uncertain")
            tables, texts, sheet_names = [read.table], list(read.text_above), (path.stem,)
        else:
            book = read_workbook(path, max_bytes=context.max_bytes, max_unpacked_bytes=context.max_unpacked_bytes,
                                 max_rows=context.max_rows, max_columns=context.max_columns,
                                 total_words=context.total_words, choices=choices)
            tables, texts = list(book.tables), list(book.texts)
            sheet_names = tuple(info.name for info in book.sheets)
            limitations.extend(book.notes)
            for info in book.sheets:
                sheet_id = _id(registry, "sheet", *source_path, info.name)

                def excluded(reason: str, row: int | None = None, column: int | None = None) -> None:
                    units.append(CoverageUnit(resource_id=sheet_id, locator=_loc(path, context, sheet=info.name, row=row,
                                              column=column), selected=False, state="excluded", reason=reason,
                                              exclusion_decision_id=None))

                if not info.read:
                    excluded("hidden_sheet_not_included_until_chosen")
                elif info.name not in (choices.get("hidden_lines") or ()):
                    for row in info.hidden_rows[:_ROW_UNITS]:
                        excluded("hidden_row_not_selected", row=row)
                    for column in info.hidden_columns[:_ROW_UNITS]:
                        excluded("hidden_column_not_selected", column=column)
    except ReadError as exc:
        return _failure(path, registry, context, exc.reason)

    packages: list[Envelope] = []
    artifacts: list[RetainedText] = []
    schema_complete = True
    table_ids: dict[str | None, list[str]] = {}
    typed_rows: list[tuple[str, Table]] = []
    for table in tables:
        sheet_name = table.place.sheet or path.stem
        selected = context.all_tables or table.name in confirmed_tables or sheet_name in confirmed_tables or (
            context.select_all and not table.questions)
        package, table_id, complete = _table_package(
            table=table, path=path, registry=registry, context=context, source_id=source_id,
            table_path=(*source_path, sheet_name, table.name), selected=selected, units=units, limitations=limitations)
        schema_complete = schema_complete and complete
        if selected:
            table_ids.setdefault(table.place.sheet, []).append(table_id)
            packages.append(package)
            typed_rows.append((package.resource_id, table))
    by_sheet: dict[str | None, list[TextBlock]] = {}
    for block in texts:
        by_sheet.setdefault(block.place.sheet, []).append(block)
    if path.suffix.casefold() in (".xlsx", ".xlsm"):
        for sheet_name, notes in sheet_notes(path.read_bytes()).items():
            for _place, line in note_sections(sheet_name, notes, context.svc, above=False):
                by_sheet.setdefault(sheet_name, []).append(TextBlock(line, Place(sheet=sheet_name)))
    for sheet_name, blocks in by_sheet.items():
        blocks = [(context.policy.mask_text(block.text), block) for block in blocks]
        blocks = [(text, block) for text, block in blocks if text]
        if not blocks:
            continue
        locators = tuple(_loc(path, context, sheet=sheet_name, row=block.place.row) for _text, block in blocks)
        heading = (_safe_text(context, sheet_name or path.stem),)
        text_coverage = _coverage(tuple(CoverageUnit(resource_id=_id(registry, "sheet", *source_path, sheet_name or path.stem),
            locator=locator, selected=True, state="complete", reason=None, exclusion_decision_id=None) for locator in locators),
            inventory_complete=True, schema_complete=True, reasons=())
        package, artifact = _text_package(path=path, registry=registry, context=context, source_id=source_id,
            text="\n\n".join(text for text, _block in blocks), text_parts=tuple(text for text, _block in blocks),
            title=_safe_text(context, path.stem), locators=locators, headings=tuple(heading for _ in blocks),
            coverage=text_coverage, package_suffix=("text-around-tables", sheet_name or path.stem),
            linked_tables=tuple(table_ids.get(sheet_name, ())))
        packages.append(package)
        artifacts.append(artifact)
    found = {table.name for table in tables} | set(sheet_names)
    if any(requested not in found for requested in confirmed_tables):
        limitations.append("confirmed_table_not_found_in_reader_inventory")
    coverage = _coverage(units, inventory_complete=True, schema_complete=schema_complete,
                         reasons=tuple(dict.fromkeys((*limitations, "retained_row_copy_not_produced_in_adapter_step"))))
    return FilePackageResult(packages=_finalize(packages, coverage), coverage=coverage, artifacts=tuple(artifacts),
                             limitations=tuple(dict.fromkeys(limitations)), rows=tuple(typed_rows))


def _with_pdf_tables(result: FilePackageResult, path: Path, *, registry: IdentityRegistry, context: FilePackageContext,
                     confirmed_tables: tuple[str, ...]) -> FilePackageResult:
    """Add the typed tables of a text PDF to its text packages and link the two."""
    source_path = _path_key(path)
    source_id = _id(registry, "source", *source_path)
    try:
        read = read_pdf(path, max_bytes=context.max_bytes, max_pages=context.pdf_max_pages,
                        margin_share=context.pdf_margin_share, total_words=context.total_words, choices=context.choices)
    except ReadError as exc:
        reason = f"pdf_tables_not_read:{exc.reason}"
        coverage = _coverage(result.coverage.units, inventory_complete=False, schema_complete=False,
                             reasons=(*result.coverage.reasons, reason))
        return FilePackageResult(_finalize(result.packages, coverage), coverage, result.artifacts,
                                 (*result.limitations, reason))
    # the typed tables replace the document reader's "not typed" places
    units = [unit for unit in result.coverage.units if unit.reason != "typed_table_adapter_not_available_for_document_region"]
    limitations = [item for item in result.coverage.reasons
                   if item != "structured_table_cells_not_returned_as_typed_table_by_document_reader"]
    limitations.extend(read.notes)
    tables: list[Envelope] = []
    ids: list[str] = []
    typed_rows: list[tuple[str, Table]] = []
    schema_complete = True
    for table in read.tables:
        selected = context.all_tables or table.name in confirmed_tables or (context.select_all and not table.questions)
        if len(read.tables) == 1:  # the only table of a file is named like the file, as a sheet or a list would be
            table = replace(table, name=path.stem)
        package, table_id, complete = _table_package(
            table=table, path=path, registry=registry, context=context, source_id=source_id,
            table_path=(*source_path, table.name), selected=selected, units=units, limitations=limitations)
        schema_complete = schema_complete and complete
        if selected:
            ids.append(table_id)
            tables.append(package)
            typed_rows.append((package.resource_id, table))
    coverage = _coverage(units, inventory_complete=True, schema_complete=schema_complete,
                         reasons=tuple(dict.fromkeys(limitations)))
    texts = []
    for package in result.packages:
        payload = package.payload.model_copy(update={"linked_table_ids": tuple(ids)})
        rights = _rights(context.rights, source_id, package.resource_id, tuple(ids))
        texts.append(package.model_copy(update={"payload": payload, "rights": rights, "related_resource_ids": tuple(ids)}))
    return FilePackageResult(_finalize((*texts, *tables), coverage), coverage, result.artifacts,
                             tuple(dict.fromkeys(limitations)), rows=tuple(typed_rows))
