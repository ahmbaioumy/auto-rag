"""Adapt existing file readers into immutable package contracts."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Protocol, Sequence

from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    ArtifactRef, Column, Coverage, CoverageUnit, DataTime, Decision, Envelope, Grain, Locator, PackageError,
    Part, Profile, Resource, Rights, Span, TablePayload, TextPayload, TypeSpec, Version,
    assembly_inventory_hash, package_hash,
)
from autorag.engine.sensitive import SensitivePolicy, build_floor_policy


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
        for unit in sorted(normalized, key=lambda item: (item.resource_id, item.locator.page or 0, item.locator.row or 0))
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


def _policy(context: FilePackageContext) -> SensitivePolicy:
    return context.policy or build_floor_policy(context.svc)


def _safe_text(context: FilePackageContext, value: str) -> str:
    return _policy(context).mask_text(value)


def _loc(path: Path, context: FilePackageContext, *, sheet: str | None = None, page: int | None = None, row: int | None = None,
         column: int | None = None, start: int | None = None, end: int | None = None) -> Locator:
    return Locator(uri=_safe_text(context, path.name), page=page, sheet=_safe_text(context, sheet) if sheet is not None else None, region=None, row=row, column=column,
                   start=start, end=end, selector=None)


def _text_package(*, path: Path, registry: IdentityRegistry, context: FilePackageContext, source_id: str,
                  text: str, text_parts: tuple[str, ...], title: str, locators: tuple[Locator, ...], headings: tuple[tuple[str, ...], ...],
                  coverage: Coverage, package_suffix: tuple[str, ...], linked_tables: tuple[str, ...] = ()) -> tuple[Envelope, RetainedText]:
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
        spans.append(Span(id=_id(registry, "span", *document_path, *package_suffix, str(index)), locator=locator,
                          heading_path=heading, order=index, artifact_content_id=artifact_id, start=start, end=end,
                          text=piece, method="native", limitations=(), rights=_rights(context.rights, source_id, document.id)))
        cursor = end + len("\n\n")
    payload = TextPayload(document=document, title=title, spans=tuple(spans), linked_table_ids=linked_tables,
                          extraction_limitations=coverage.reasons)
    part = Part(assembly_id=_id(registry, "assembly", *document_path, *package_suffix), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TEXT", payload), column_ids=(), span_ids=tuple(span.id for span in spans))
    envelope = _envelope(registry=registry, context=context, path=path, source_id=source_id, resource=document,
                         payload=payload, kind="TEXT", coverage=coverage, fingerprint=sha256_hex(text), part=part,
                         retained=(artifact,), related=linked_tables, package_key=package_suffix)
    return envelope, RetainedText(content_id=artifact_id, text=text)


def _failure(path: Path, registry: IdentityRegistry, context: FilePackageContext, reason: str) -> FilePackageResult:
    source_id = _id(registry, "source", *_path_key(path))
    source_resource = _resource(registry, (*_path_key(path), "source"), "document", _safe_text(context, path.name), source_id, _loc(path, context))
    unit = CoverageUnit(resource_id=source_resource.id, locator=_loc(path, context), selected=True, state="unreadable", reason=reason,
                        exclusion_decision_id=None)
    coverage = _coverage((unit,), inventory_complete=False, schema_complete=False, reasons=(reason,))
    return FilePackageResult(packages=(), coverage=coverage, artifacts=(), limitations=(reason,))


def ingest_file(path: str | Path, *, registry: IdentityRegistry, context: FilePackageContext,
                confirmed_tables: Sequence[str] = ()) -> FilePackageResult:
    """Read one text, Markdown, PDF, CSV, or Excel file through the existing engine readers."""
    source_path = Path(path)
    suffix = source_path.suffix.casefold()
    if suffix in (".csv", ".xlsx", ".xlsm"):
        return _workbook_file(source_path, registry=registry, context=context, confirmed_tables=tuple(confirmed_tables))
    return _text_file(source_path, registry=registry, context=context)


def _text_file(path: Path, *, registry: IdentityRegistry, context: FilePackageContext) -> FilePackageResult:
    from autorag.engine import doc_ingest

    policy = context.policy or build_floor_policy(context.svc)
    try:
        if path.suffix.casefold() in (".txt", ".md", ".markdown"):
            text, raw_hash = doc_ingest.read_supported_text(path, config=context.config, svc=context.svc)
            if path.suffix.casefold() in (".md", ".markdown"):
                sections = doc_ingest._split_markdown_sections(text, stem=path.stem, svc=context.svc)
            else:
                sections = (doc_ingest.ExtractedSection(label=path.stem, text=text),)
            extracted = doc_ingest.ExtractedDocument(path, path.suffix.casefold().lstrip("."), sections, text, raw_hash)
        else:
            extracted = doc_ingest.extract_document(path, config=context.config, svc=context.svc)
        gated = doc_ingest.gate_extracted_document(extracted, gate=policy.mask_text, policy=policy, svc=context.svc)
        source_id = _id(registry, "source", *_path_key(path))
        document_id = _id(registry, "document", *_path_key(path))
        cut = doc_ingest.cut_passages_and_pieces(
            gated, doc_id=document_id, folder=str(path.parent), config=context.config, tokenizer=context.tokenizer,
            svc=context.svc, allowed_roles=context.rights.allowed_roles, deny_roles=context.rights.deny_roles,
            admin_only=context.rights.admin_only, authoritative=False,
        )
    except doc_ingest.DocRefusal as exc:
        return _failure(path, registry, context, f"reader_refusal:{exc.message_id}")
    except OSError:
        return _failure(path, registry, context, "source_unreadable")

    limitations = []
    if extracted.format_name in ("md", "markdown"):
        limitations.append("markdown_full_heading_path_not_returned_by_reader")
    if extracted.format_name == "pdf":
        limitations.append("pdf_page_count_not_returned_for_blank_pages")
    if any(section.table_regions_lines or section.table_head_lines for section in extracted.sections):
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
        group = parent.section_label if extracted.format_name == "pdf" else "document"
        groups.setdefault(group, []).append(parent)
    for parent in cut.parents:
        page_number = _page_number(parent.section_label, context.svc) if extracted.format_name == "pdf" else None
        unread = page_number in extracted.unread_pages if page_number is not None else False
        units.append(CoverageUnit(resource_id=document_id, locator=_loc(path, context, page=page_number), selected=True,
                                  state="unreadable" if unread else "complete",
                                  reason="pdf_page_has_no_readable_text" if unread else None,
                                  exclusion_decision_id=None))
    for page_number in extracted.unread_pages:
        units.append(CoverageUnit(resource_id=document_id, locator=_loc(path, context, page=page_number), selected=True,
                                  state="unreadable", reason="pdf_page_has_no_readable_text", exclusion_decision_id=None))
    coverage = _coverage(units, inventory_complete=not bool(extracted.unread_pages) and extracted.format_name != "pdf",
                         schema_complete=not bool(linked_tables), reasons=limitations)
    packages: list[Envelope] = []
    artifacts: list[RetainedText] = []
    for group_name, parents in groups.items():
        pieces = tuple(parent.text for parent in parents)
        artifact_text = "\n\n".join(pieces)
        locators = tuple(_loc(path, context, page=_page_number(group_name, context.svc) if extracted.format_name == "pdf" else None) for _parent in parents)
        headings = tuple((parent.section_label,) for parent in parents)
        package, artifact = _text_package(path=path, registry=registry, context=context, source_id=source_id,
                                          text=artifact_text, text_parts=pieces, title=path.stem, locators=locators, headings=headings,
                                          coverage=coverage, package_suffix=(group_name,), linked_tables=linked_tables)
        packages.append(package)
        artifacts.append(artifact)
    if extracted.unread_pages and not groups:
        limitations.append("reader_refused_all_unreadable_pdf_pages_without_page_inventory")
    return FilePackageResult(packages=tuple(packages), coverage=coverage, artifacts=tuple(artifacts), limitations=tuple(limitations))


def _page_number(label: str, svc: ConfigService) -> int | None:
    prefix = str(svc.engine_setting("doc_ingest", "pdf_page_label_prefix"))
    if not label.startswith(prefix): return None
    suffix = label[len(prefix):]
    return int(suffix) if suffix.isdigit() else None


def _workbook_file(path: Path, *, registry: IdentityRegistry, context: FilePackageContext,
                   confirmed_tables: tuple[str, ...]) -> FilePackageResult:
    from autorag.engine import excel_source

    source_path = _path_key(path)
    source_id = _id(registry, "source", *source_path)
    units: list[CoverageUnit] = []
    limitations: list[str] = []
    packages: list[Envelope] = []
    artifacts: list[RetainedText] = []
    try:
        if path.suffix.casefold() == ".csv":
            proposal = excel_source.propose_workbook(path, max_rows=context.max_rows, max_columns=context.max_columns,
                max_bytes=context.max_bytes, preview_rows=context.preview_rows, total_words=context.total_words)
            _delimiter, rows = excel_source._csv_rows(path.read_bytes())
            table_results = [(proposal["tables"][0], None, rows, None)]
            hidden_sheets = ()
            sheet_names = (str(proposal["tables"][0]["sheet"]),)
            excluded_rows = excluded_columns = ()
        else:
            content, _fingerprint = excel_source._snapshot(path)
            if len(content) > context.max_bytes: return _failure(path, registry, context, "workbook_size_limit")
            sheets, hidden_sheets = excel_source._xlsx_sheets(content, context.max_rows, context.max_columns)
            table_results = []
            sheet_names = tuple(str(sheet["title"]) for sheet in sheets) + tuple(str(name) for name in hidden_sheets)
            excluded_rows = []
            excluded_columns = []
            for index, sheet in enumerate(sheets):
                try:
                    proposal = excel_source._propose_table(sheet, excel_source._safe_name(sheet["title"], index + 1),
                        context.preview_rows, context.total_words)
                except excel_source.WorkbookReadError as exc:
                    reason = "merged_header_cells_not_readable" if "MERGED-CELLS" in str(exc) else "table_shape_unreadable"
                    table_results.append((None, sheet, (), reason))
                    continue
                table_results.append((proposal, sheet, sheet["rows"] if proposal is not None else (),
                                      None if proposal is not None else "visible_sheet_has_no_table"))
                excluded_rows.extend(f"{sheet['title']}:{row}" for row in sorted(sheet["hidden_rows"]))
                excluded_columns.extend(f"{sheet['title']}:{column}" for column in sorted(sheet["hidden_columns"]))
    except excel_source.WorkbookReadError as exc:
        reason = "encoding_uncertain" if "ENCODING-UNCLEAR" in str(exc) else "separator_uncertain" if "SEPARATOR-UNCLEAR" in str(exc) else "workbook_reader_incomplete"
        return _failure(path, registry, context, reason)
    except OSError:
        return _failure(path, registry, context, "source_unreadable")

    for hidden_name in hidden_sheets:
        hidden_id = _id(registry, "sheet", *source_path, str(hidden_name))
        units.append(CoverageUnit(resource_id=hidden_id, locator=_loc(path, context, sheet=str(hidden_name)), selected=False,
                                  state="excluded", reason="hidden_sheet_not_included_until_chosen", exclusion_decision_id=None))
    for row in excluded_rows:
        sheet_name, row_number = str(row).rsplit(":", 1)
        row_id = _id(registry, "sheet", *source_path, sheet_name)
        units.append(CoverageUnit(resource_id=row_id, locator=_loc(path, context, sheet=sheet_name, row=int(row_number)), selected=False,
                                  state="excluded", reason="hidden_row_not_selected", exclusion_decision_id=None))
    for column in excluded_columns:
        sheet_name, column_number = str(column).rsplit(":", 1)
        sheet_id = _id(registry, "sheet", *source_path, sheet_name)
        units.append(CoverageUnit(resource_id=sheet_id, locator=_loc(path, context, sheet=sheet_name, column=int(column_number)), selected=False,
                                  state="excluded", reason="hidden_column_not_selected", exclusion_decision_id=None))

    proposed_names: set[str] = set()
    for table, sheet, rows, absent_reason in table_results:
        if table is None:
            sheet_name = str(sheet["title"])
            sheet_id = _id(registry, "sheet", *source_path, sheet_name)
            units.append(CoverageUnit(resource_id=sheet_id, locator=_loc(path, context, sheet=sheet_name), selected=sheet_name in confirmed_tables,
                                      state="unsupported" if absent_reason != "visible_sheet_has_no_table" else "complete",
                                      reason=absent_reason, exclusion_decision_id=None))
            if absent_reason == "merged_header_cells_not_readable":
                limitations.append("merged_header_cells_not_returned_as_confirmed_columns")
            continue
        table_name = str(table["name"])
        sheet_name = str(table["sheet"])
        proposed_names.add(table_name)
        table_path = (*source_path, sheet_name, table_name)
        table_id = _id(registry, "table", *table_path)
        selected = table_name in confirmed_tables or sheet_name in confirmed_tables
        schema_complete = True
        table_reasons = []
        if any("FORMULA-NO-RESULT" in str(column.get("reason")) for column in table["columns"]):
            schema_complete = False
            table_reasons.append("uncached_formula_has_no_value")
        short_rows = []
        if path.suffix.casefold() == ".csv":
            required_width = max((int(column.get("source_column", 0)) for column in table["columns"]), default=0)
            header_row = int(table["header_row"])
            short_rows = [index for index, row in enumerate(rows[header_row:], start=header_row + 1) if len(row) < required_width]
            for row_number in short_rows:
                units.append(CoverageUnit(resource_id=table_id, locator=_loc(path, context, sheet=sheet_name, row=row_number),
                                          selected=True, state="unreadable", reason="short_csv_record_error", exclusion_decision_id=None))
                table_reasons.append("short_csv_record_error")
        units.append(CoverageUnit(resource_id=table_id, locator=_loc(path, context, sheet=sheet_name), selected=selected,
                                  state="complete" if selected else "pending", reason=None if selected else "awaiting_table_confirmation",
                                  exclusion_decision_id=None))
        limitations.extend(table_reasons)
        if not selected: continue
        table_resource = _resource(registry, table_path, "table", _safe_text(context, table_name), source_id, _loc(path, context, sheet=sheet_name), source_id)
        policy = _policy(context)
        columns: list[Column] = []
        profiles: list[Profile] = []
        for column in table["columns"]:
            name = str(column["name"])
            source_column = str(column.get("source_column", len(columns) + 1))
            identity_path = (*table_path, source_column)
            decision = context.privacy_decisions.get(("column", *identity_path))
            sensitive_name = bool(policy.name_match(name))
            privacy = "private" if sensitive_name or decision == "private" else (decision or "unclassified")
            if privacy not in ("public", "private", "unclassified"): raise AdapterError("invalid_privacy_decision")
            if sensitive_name:
                column_id = _id(registry, "column", *identity_path)
                units.append(CoverageUnit(resource_id=column_id, locator=_loc(path, context, sheet=sheet_name), selected=True,
                                          state="excluded", reason="sensitive_column_metadata_hidden", exclusion_decision_id=None))
                continue
            resource = Resource(id=_id(registry, "column", *identity_path), parent_id=table_resource.id, source_id=source_id,
                                kind="column", name=name, native_key=source_column,
                                incarnation=_id(registry, "incarnation", *identity_path),
                                locator=_loc(path, context, sheet=sheet_name, column=int(source_column)))
            reader_type = str(column.get("type") or "text")
            kind = {"number": "decimal", "date": "date", "text": "text"}.get(reader_type, "text")
            type_spec = TypeSpec(kind=kind, native_name=reader_type, precision=None, scale=None, max_length=None,
                                 timezone=None, collation=None)
            columns.append(Column(resource=resource, ordinal=len(columns) + 1, type=type_spec, nullable=True,
                                  privacy=privacy, metadata_visible=True, comment=None))
            profiles.append(Profile(column_id=resource.id, scope_hash=context.rights.revision, method="none", examined_rows=0,
                                    population_rows=None, truncated=False, null_count=None, distinct_count=None,
                                    minimum=None, maximum=None, examples=(), limitations=("profile_not_produced_by_reader",)))
        payload = TablePayload(table=table_resource, columns=tuple(columns), profiles=tuple(profiles), keys=(), links=(),
                               grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(),
                                           period_column_id=None, decision=Decision(id=_id(registry, "decision", *table_path),
                                           state="unknown", actor_id=None, decided_at=None, answer_verbatim=None,
                                           proposal_hash=sha256_hex(canonical_json(table)), evidence=(), dependencies=())),
                               presence=(), source_rows=None,
                               copy_table_id=_id(registry, "copy-table", *table_path), schema_hash=sha256_hex(""))
        schema_hash = sha256_hex(canonical_json({"table": table_resource.model_dump(mode="json"),
            "columns": [column.model_dump(mode="json") for column in columns]}))
        payload = payload.model_copy(update={"schema_hash": schema_hash})
        file_coverage = _coverage(units, inventory_complete=True, schema_complete=schema_complete, reasons=tuple(dict.fromkeys(limitations)))
        part = Part(assembly_id=_id(registry, "assembly", *table_path), index=0, count=1,
                    inventory_hash=assembly_inventory_hash("TABLE", payload), column_ids=tuple(column.resource.id for column in columns), span_ids=())
        packages.append(_envelope(registry=registry, context=context, path=path, source_id=source_id, resource=table_resource,
                                  payload=payload, kind="TABLE", coverage=file_coverage, fingerprint=schema_hash, part=part))
        title = policy.mask_text(str(table.get("title") or ""))
        if title:
            title_locator = _loc(path, context, sheet=sheet_name, row=max(int(table["header_row"]) - 1, 1))
            text_coverage = _coverage((CoverageUnit(resource_id=table_id, locator=title_locator, selected=True,
                state="complete", reason=None, exclusion_decision_id=None),), inventory_complete=True, schema_complete=True,
                reasons=("only_table_title_text_returned_by_workbook_reader",))
            text_package, artifact = _text_package(path=path, registry=registry, context=context, source_id=source_id,
                text=title, text_parts=(title,), title=title, locators=(title_locator,), headings=((_safe_text(context, sheet_name),),), coverage=text_coverage,
                package_suffix=("table-title", table_name), linked_tables=(table_id,))
            packages.append(text_package)
            artifacts.append(artifact)
        else:
            limitations.append("table_adjacent_prose_not_returned_by_workbook_reader")
    for requested in confirmed_tables:
        if requested not in proposed_names and requested not in sheet_names:
            limitations.append("confirmed_table_not_found_in_reader_inventory")
    coverage = _coverage(units, inventory_complete=True,
                         schema_complete=not any("merged_header" in reason or "uncached_formula" in reason for reason in limitations),
                         reasons=tuple(dict.fromkeys((*limitations, "retained_row_copy_not_produced_in_adapter_step"))))
    finalized = []
    for package in packages:
        package = package.model_copy(update={"coverage": coverage})
        finalized.append(package.model_copy(update={"package_hash": package_hash(package)}))
    return FilePackageResult(packages=tuple(finalized), coverage=coverage, artifacts=tuple(artifacts),
                             limitations=tuple(dict.fromkeys(limitations)))
