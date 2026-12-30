"""Convert approved web reads into immutable source packages."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Protocol, Sequence

from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    ArtifactRef, Column, Coverage, CoverageUnit, DataTime, Decision, Envelope, Grain, Locator, Part, Profile, Resource,
    Rights, Span, TablePayload, TextPayload, TypeSpec, Version, assembly_inventory_hash, package_hash,
)
from autorag.engine.source_rows import Broken
from autorag.engine.sensitive import SensitivePolicy
from autorag.engine.web_source import WebPage, WebReader


class WebAdapterError(ValueError):
    """Data-free refusal at the web package boundary."""


class IdentityRegistry(Protocol):
    def get_id(self, kind: str, path: tuple[str, ...]) -> str: ...


@dataclass(frozen=True)
class WebPackageContext:
    rights: Rights
    policy: SensitivePolicy
    row_sink: object | None = None


@dataclass(frozen=True)
class WebPackageResult:
    packages: tuple[Envelope, ...]
    coverage: Coverage
    artifacts: tuple[tuple[str, str], ...]
    changed_urls: tuple[str, ...] = ()
    unchanged_urls: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    table_rows: tuple[tuple[str, tuple[str, ...], tuple[tuple[str, ...], ...]], ...] = ()
    table_row_places: tuple[tuple[str, tuple[int | None, ...]], ...] = ()


def _id(registry: IdentityRegistry, kind: str, *path: str) -> str:
    try:
        value = registry.get_id(kind, tuple(path))
    except Exception as exc:
        raise WebAdapterError("identity_registry_refused") from exc
    if not isinstance(value, str) or not value:
        raise WebAdapterError("identity_registry_invalid")
    return value


def _coverage(units: tuple[CoverageUnit, ...], complete: bool) -> Coverage:
    body = [{"resource_id": item.resource_id, "selected": item.selected, "state": item.state,
             "reason": item.reason, "locator": item.locator.model_dump(mode="json")} for item in units]
    return Coverage(inventory_complete=complete, inventory_hash=sha256_hex(canonical_json(body)), units=units,
                    copy_complete=False, schema_complete=complete, profiles_complete=False, reasons=())


def _private_column(table, index: int, policy: SensitivePolicy) -> bool:
    if policy.name_match(table.columns[index].name) or policy.mask_text(table.columns[index].name) != table.columns[index].name:
        return True
    return any(not isinstance(values[index], Broken) and policy.mask_text(str(values[index])) != str(values[index])
               for _place, values in table.raw_rows())


def _make_text(page: WebPage, *, registry: IdentityRegistry, context: WebPackageContext,
               coverage: Coverage) -> tuple[Envelope, tuple[str, str]] | None:
    kept = []
    masked_text = False
    for index, block in enumerate(page.texts):
        safe_text = context.policy.mask_text(block.text) if context.policy is not None else block.text
        masked_text = masked_text or safe_text != block.text
        if safe_text.strip():
            kept.append((index, safe_text))
    if not kept:
        return None
    pieces = tuple(piece for _index, piece in kept)
    text = "\n\n".join(pieces)
    source_id = _id(registry, "source", page.url)
    document_path = (page.url, "document")
    document_id = _id(registry, "document", *document_path)
    title = context.policy.mask_text(page.title) if context.policy is not None else page.title
    document = Resource(
        id=document_id, parent_id=source_id, source_id=source_id, kind="document", name=title or page.url,
        native_key=None, incarnation=_id(registry, "incarnation", *document_path),
        locator=Locator(uri=page.url, page=None, sheet=None, region=None, row=None, column=None,
                        start=None, end=None, selector=None))
    content_id = _id(registry, "content", *document_path, page.fingerprint)
    artifact = ArtifactRef(content_id=content_id, path=f"{content_id}.txt", sha256=sha256_hex(text),
                           bytes=len(text.encode("utf-8")), media_type="text/plain;charset=utf-8")
    spans = []
    cursor = 0
    for order, (source_index, piece) in enumerate(kept):
        end = cursor + len(piece)
        locator = Locator(uri=page.url, page=None, sheet=None, region=None, row=None, column=None,
                          start=cursor, end=end, selector=None)
        span_rights = context.rights.model_copy(update={"resource_ids": tuple(sorted(set(context.rights.resource_ids) | {source_id, document_id}))})
        heading = page.heading_paths[source_index] if source_index < len(page.heading_paths) else ()
        spans.append(Span(id=_id(registry, "span", *document_path, page.fingerprint, str(order)), locator=locator,
                          heading_path=heading, order=order, artifact_content_id=content_id, start=cursor, end=end,
                          text=piece, method="native",
                          limitations=("foreign_source_text", "sensitive_text_masked") if masked_text else ("foreign_source_text",),
                          rights=span_rights))
        cursor = end + 2
    limitations = ("foreign_source_text", "sensitive_text_masked") if masked_text else ("foreign_source_text",)
    payload = TextPayload(document=document, title=title, spans=tuple(spans), linked_table_ids=(),
                          extraction_limitations=limitations)
    part = Part(assembly_id=_id(registry, "assembly", *document_path, page.fingerprint), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TEXT", payload), column_ids=(), span_ids=tuple(s.id for s in spans))
    rights = context.rights.model_copy(update={"resource_ids": tuple(sorted(set(context.rights.resource_ids) | {source_id, document_id}))})
    instant = page.read_at.astimezone(dt.timezone.utc)
    envelope = Envelope(format=Version(major=1, minor=0), package_id=_id(registry, "package", "TEXT", page.url, page.fingerprint),
                        revision=1, payload_kind="TEXT", source_id=source_id, resource_id=document_id,
                        original_locator=document.locator,
                        data_time=DataTime(read_started=instant, read_finished=instant, source_modified=None, snapshot_at=None,
                                           basis="unestablished", consistency_token=None, source_timezone=None),
                        rights=rights, content_fingerprint=page.fingerprint, extraction_name="web_package_adapter",
                        extraction_version="1", dependencies=(), coverage=coverage, part=part, retained=(artifact,),
                        related_resource_ids=(), package_hash=page.fingerprint, payload=payload)
    return envelope.model_copy(update={"package_hash": package_hash(envelope)}), (content_id, text)


def _make_table(page: WebPage, table, *, registry: IdentityRegistry, context: WebPackageContext,
                coverage: Coverage) -> tuple[Envelope, tuple[str, tuple[str, ...], tuple[tuple[str, ...], ...]],
                                             tuple[str, tuple[int | None, ...]]]:
    source_id = _id(registry, "source", page.url)
    table_path = (page.url, "table", table.name)
    table_id = _id(registry, "table", *table_path)
    locator = Locator(uri=page.url, page=None, sheet=None, region=table.region, row=None, column=None,
                      start=None, end=None, selector=table.name)
    resource = Resource(id=table_id, parent_id=source_id, source_id=source_id, kind="table", name=table.name,
                        native_key=None, incarnation=_id(registry, "incarnation", *table_path), locator=locator)
    source_rows = tuple((place, values) for place, values in table.raw_rows())
    kept_positions = []
    columns = []
    for source_index, item in enumerate(table.columns):
        if _private_column(table, source_index, context.policy):
            continue
        kept_positions.append(source_index)
        path = (*table_path, str(item.position))
        column_id = _id(registry, "column", *path)
        col_resource = Resource(id=column_id, parent_id=table_id, source_id=source_id, kind="column",
                                name=item.name, native_key=str(item.position),
                                incarnation=_id(registry, "incarnation", *path),
                                locator=Locator(uri=page.url, page=None, sheet=None, region=table.region, row=None,
                                                column=item.position, start=None, end=None, selector=table.name))
        columns.append(Column(resource=col_resource, ordinal=item.position,
                              type=TypeSpec(kind="text", native_name="text", precision=None, scale=None,
                                            max_length=None, timezone=None, collation=None), nullable=True,
                              privacy="public" if context.policy is not None else "unclassified",
                              metadata_visible=True, comment=None))
    proposal = {"name": table.name, "header": [item.name for item in table.columns]}
    grain = Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(), period_column_id=None,
                  decision=Decision(id=_id(registry, "decision", *table_path), state="unknown", actor_id=None,
                                    decided_at=None, answer_verbatim=None, proposal_hash=sha256_hex(canonical_json(proposal)),
                                    evidence=(), dependencies=()))
    schema_hash = sha256_hex(canonical_json({"table": resource.model_dump(mode="json"),
                                             "columns": [column.model_dump(mode="json") for column in columns]}))
    payload = TablePayload(table=resource, columns=tuple(columns), profiles=tuple(
        Profile(column_id=column.resource.id, scope_hash=context.rights.revision, method="none", examined_rows=0,
                population_rows=None, truncated=False, null_count=None, distinct_count=None, minimum=None, maximum=None,
                examples=(), limitations=("profile_not_produced_by_reader",)) for column in columns), keys=(), links=(),
        grain=grain, presence=(), source_rows=None, copy_table_id=_id(registry, "copy-table", *table_path),
        schema_hash=schema_hash)
    # Reader-owned raw strings retain punctuation and digit glyphs; merged cells stay explicit markers.
    raw_rows: list[tuple[str, ...]] = []
    row_places: list[int | None] = []
    for place, values in source_rows:
        row_places.append(place.row)
        raw_rows.append(tuple(value.reason if isinstance(value, Broken) else str(value)
                              for index, value in enumerate(values) if index in kept_positions))
    raw_inventory = (table_id, tuple(column.resource.id for column in columns), tuple(raw_rows))
    if context.row_sink is not None:
        kept_columns = [(column.resource.id, column.type.kind) for column in columns]
        context.row_sink(table_id, kept_columns, raw_rows)
    part = Part(assembly_id=_id(registry, "assembly", *table_path, page.fingerprint), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TABLE", payload),
                column_ids=tuple(column.resource.id for column in columns), span_ids=())
    rights = context.rights.model_copy(update={"resource_ids": tuple(sorted(set(context.rights.resource_ids) |
                                                                             {source_id, table_id, *(c.resource.id for c in columns)}))})
    instant = page.read_at.astimezone(dt.timezone.utc)
    package = Envelope(format=Version(major=1, minor=0),
                       package_id=_id(registry, "package", "TABLE", page.url, table.name, page.fingerprint),
                       revision=1, payload_kind="TABLE", source_id=source_id, resource_id=table_id,
                       original_locator=locator,
                       data_time=DataTime(read_started=instant, read_finished=instant, source_modified=None, snapshot_at=None,
                                          basis="unestablished", consistency_token=None, source_timezone=None),
                       rights=rights, content_fingerprint=page.fingerprint, extraction_name="web_package_adapter",
                       extraction_version="1", dependencies=(), coverage=coverage, part=part, retained=(),
                       related_resource_ids=(), package_hash=page.fingerprint, payload=payload)
    return package.model_copy(update={"package_hash": package_hash(package)}), raw_inventory, (table_id, tuple(row_places))


def ingest_web(reader: WebReader, addresses: Sequence[str], *, registry: IdentityRegistry,
               context: WebPackageContext, previous: WebPackageResult | None = None) -> WebPackageResult:
    """Read explicitly selected pages during Build/update and package their text and table inventory."""
    if not addresses:
        raise WebAdapterError("web_address_required")
    read = reader.read(addresses[0]) if len(addresses) == 1 else _read_many(reader, addresses)
    previous_by_url = {}
    if previous:
        for package in previous.packages:
            previous_by_url.setdefault(package.original_locator.uri, []).append(package)
    previous_artifacts = {content_id: text for content_id, text in previous.artifacts} if previous else {}
    previous_table_rows = {table_id: item for item in previous.table_rows} if previous else {}
    previous_row_places = {table_id: item for table_id, item in previous.table_row_places} if previous else {}
    units: list[CoverageUnit] = []
    changed, unchanged, questions = [], [], []
    pages = list(read.pages)
    out: list[Envelope] = []
    artifacts: list[tuple[str, str]] = []
    table_rows = []
    table_row_places = []
    for page in pages:
        source_id = _id(registry, "source", page.url)
        resource_id = _id(registry, "document", page.url, "document")
        locator = Locator(uri=page.url, page=None, sheet=None, region=None, row=None, column=None,
                          start=None, end=None, selector=None)
        old = previous_by_url.get(page.url, [])
        if page.state == "missing" and old:
            out.extend(old)
            for package in old:
                for artifact in package.retained:
                    if artifact.content_id in previous_artifacts:
                        artifacts.append((artifact.content_id, previous_artifacts[artifact.content_id]))
                    if package.payload_kind == "TABLE" and package.resource_id in previous_table_rows:
                        table_rows.append(previous_table_rows[package.resource_id])
                    if package.payload_kind == "TABLE" and package.resource_id in previous_row_places:
                        table_row_places.append(previous_row_places[package.resource_id])
            units.append(CoverageUnit(resource_id=resource_id, locator=locator, selected=True, state="missing",
                                      reason="page_missing_previous_state_retained", exclusion_decision_id=None))
            questions.append(f"page_missing:{page.url}")
            continue
        if page.state != "read":
            units.append(CoverageUnit(resource_id=resource_id, locator=locator, selected=True, state="unreadable",
                                      reason=page.reason, exclusion_decision_id=None))
            continue
        if old and all(item.content_fingerprint == page.fingerprint for item in old):
            out.extend(old)
            for package in old:
                for artifact in package.retained:
                    if artifact.content_id in previous_artifacts:
                        artifacts.append((artifact.content_id, previous_artifacts[artifact.content_id]))
                    if package.payload_kind == "TABLE" and package.resource_id in previous_table_rows:
                        table_rows.append(previous_table_rows[package.resource_id])
                    if package.payload_kind == "TABLE" and package.resource_id in previous_row_places:
                        table_row_places.append(previous_row_places[package.resource_id])
            unchanged.append(page.url)
            units.append(CoverageUnit(resource_id=resource_id, locator=locator, selected=True, state="complete",
                                      reason=None, exclusion_decision_id=None))
            continue
        changed.append(page.url)
        units.append(CoverageUnit(resource_id=resource_id, locator=locator, selected=True, state="complete",
                                  reason=None, exclusion_decision_id=None))
        for table in page.tables:
            table_id = _id(registry, "table", page.url, "table", table.name)
            table_locator = Locator(uri=page.url, page=None, sheet=None, region=table.region, row=None, column=None,
                                    start=None, end=None, selector=table.name)
            units.append(CoverageUnit(resource_id=table_id, locator=table_locator, selected=True, state="complete",
                                      reason=None, exclusion_decision_id=None))
            for index, column in enumerate(table.columns):
                if _private_column(table, index, context.policy):
                    column_id = _id(registry, "column", page.url, "table", table.name, str(column.position))
                    column_locator = Locator(uri=page.url, page=None, sheet=None, region=table.region, row=None,
                                             column=column.position, start=None, end=None, selector=table.name)
                    units.append(CoverageUnit(resource_id=column_id, locator=column_locator, selected=True,
                                              state="excluded", reason="sensitive_column_not_packaged",
                                              exclusion_decision_id=None))
        for number in range(page.unreadable_table_count):
            unreadable_id = _id(registry, "table", page.url, "unreadable-table", str(number))
            units.append(CoverageUnit(resource_id=unreadable_id, locator=locator, selected=True, state="unreadable",
                                      reason="table_structure_not_supported", exclusion_decision_id=None))
    coverage = _coverage(tuple(units), not questions and all(unit.state == "complete" for unit in units))
    for page in pages:
        if page.state != "read" or page.url not in changed:
            continue
        made = _make_text(page, registry=registry, context=context, coverage=coverage)
        if made:
            package, artifact = made
            out.append(package)
            artifacts.append(artifact)
        for table in page.tables:
            table_package, raw_inventory, row_places = _make_table(page, table, registry=registry, context=context,
                                                                   coverage=coverage)
            out.append(table_package)
            table_rows.append(raw_inventory)
            table_row_places.append(row_places)
    finalized = tuple(item.model_copy(update={"coverage": coverage}) for item in out)
    finalized = tuple(item.model_copy(update={"package_hash": package_hash(item)}) for item in finalized)
    return WebPackageResult(finalized, coverage, tuple(artifacts), tuple(changed), tuple(unchanged), tuple(questions),
                            tuple(table_rows), tuple(table_row_places))


def _read_many(reader: WebReader, addresses: Sequence[str]):
    from autorag.engine.web_source import WebRead
    pages = []
    notes = []
    for address in addresses:
        result = reader.read(address)
        pages.extend(result.pages)
        notes.extend(result.notes)
    return WebRead(tuple(pages), not notes and all(page.state == "read" for page in pages), tuple(notes))
