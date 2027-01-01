"""The new Build (order 21): every configured source -> source packages -> READ, CONNECT, ASK through the journalled runner.

It ends with the questions for the admin. Nothing is published here, so the layer in use keeps answering. Every finished
unit is in the journal: Stop and then Build again goes on where it was."""
from __future__ import annotations

import datetime as dt
import hashlib
import uuid
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import build_run, discovery, web_package_adapter
from autorag.engine.build_sources import Ids
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_runner import BuildOutcome, ModelFailure, ModelReply
from autorag.engine.copy_writer import CopyBuilder, CopyWriteError, copy_from_connector
from autorag.engine.file_package_adapter import FilePackageContext, file_state, ingest_file, note_sections
from autorag.engine.knowledge_build import KnowledgeSource, allowed_tables
from autorag.engine.model_adapter import CancelToken
from autorag.engine.sensitive import build_policy
from autorag.engine.source_package import Envelope, Rights, package_hash
from autorag.engine.source_registry import SourceRegistry
from autorag.engine.source_rows import Table
from autorag.engine.sql_package_adapter import copy_columns, copy_template, package_snapshot

SECTION = "build_route"


class AppBuildModel:
    """The app's tested model as the runner asks for it. `on_call` is told after every call."""

    def __init__(self, adapter: Any, token: CancelToken, on_call: Callable[[int], None] = lambda calls: None) -> None:
        self.adapter, self.token, self.on_call = adapter, token, on_call
        self.calls = 0

    def complete(self, instruction: str, evidence: str, schema: Any, limits: Any) -> ModelReply:
        try:
            got = self.adapter.complete_json(evidence, set(schema.get("required", ())), system_prompt=instruction,
                                             schema=schema, schema_name="reply", max_tokens=limits["max_tokens"],
                                             call_timeout_sec=limits["timeout"], retry_limit=0, cancel=self.token,
                                             template_args={"enable_thinking": False})
        except Exception as exc:
            raise ModelFailure("cancelled" if self.token.is_cancelled() else "model_call_failed") from exc
        self.calls += 1
        self.on_call(self.calls)
        return ModelReply(json.dumps(got["parsed"], ensure_ascii=False))


def _rights(source_id: str) -> Rights:
    # admin only: who may see what is decided by the source grants, never by the Build
    return Rights(policy_id="build", revision=hashlib.sha256(source_id.encode("utf-8")).hexdigest(), resource_ids=(),
                  row_scope_id="rows", allowed_roles=(), deny_roles=(), admin_only=True)


def source_packages(source: KnowledgeSource, *, svc: Any, config: Any, registry: SourceRegistry, audit: Any = None,
                    captured_at: dt.datetime | None = None, copy: CopyBuilder | None = None,
                    accept_unaligned: bool = False) -> tuple[Envelope, ...]:
    """The chosen tables of one source as packages; a column the privacy check hides carries no value. With `copy`,
    every row of the tables goes into the one local copy, without the hidden columns."""
    catalog = source.connect(list(source.catalog_tables))
    try:
        status = catalog.test_connection()
        if not status.ok:
            raise RuntimeError("source_not_reachable")
        snapshot = discovery.scan(catalog, data_connector_factory=source.connect, config_service=svc, config=config,
                                  audit_store=audit, selected_tables=config.get("sources.selected_tables") or None,
                                  write_output=False)
    finally:
        getattr(catalog, "close", lambda: None)()
    reader = source.connect(list(allowed_tables(snapshot)))
    try:
        if not reader.test_connection().ok:  # a new connector reads nothing before its probe
            raise RuntimeError("source_not_reachable")
        packages = package_snapshot(snapshot, registry=registry, server_name=source.source_id,
                                    database_name=source.source_id, rights=_rights(source.source_id),
                                    captured_at=captured_at or dt.datetime.now(dt.timezone.utc),
                                    connector=reader)
        if copy is not None:
            _copy(copy, reader, snapshot, packages, svc=svc, registry=registry, accept_unaligned=accept_unaligned)
        return packages
    finally:
        getattr(reader, "close", lambda: None)()


def _copy(copy: CopyBuilder, reader: Any, snapshot: Any, packages: Sequence[Envelope], *, svc: Any,
          registry: SourceRegistry, accept_unaligned: bool) -> None:
    unsupported = frozenset(svc.engine_setting("copy_writer", "unsupported_types"))
    schema_of = {t.name: t.schema_name for t in snapshot.tables}
    for package in packages:
        table = package.payload.table.name
        columns = copy_columns(package, unsupported_types=unsupported)
        # the Build, DECIDE and the one table know a table by the id of its resource
        template = copy_template(package, columns, data_time_id=registry.get_id("time", (package.source_id, table)))
        template = template.model_copy(update={"table_id": package.resource_id})
        copy_from_connector(copy, connector=reader, schema=schema_of[table], table=table, table_id=package.resource_id,
                            columns=columns, timeout_sec=float(svc.engine_setting("copy_writer", "table_timeout_seconds")),
                            change_retries=int(svc.engine_setting("copy_writer", "change_retries")),
                            accept_unaligned=accept_unaligned, copy_table_template=template)


def _copy_file_table(copy: CopyBuilder, package: Envelope, table: Table, *, svc: Any, registry: SourceRegistry) -> None:
    """The typed rows of a table read out of a file or a scan, written into the copy like a database table. A cell
    that may not be used is empty in the copy; what becomes of it is decided by the admin's answer."""
    columns = copy_columns(package, unsupported_types=frozenset(svc.engine_setting("copy_writer", "unsupported_types")))
    template = copy_template(package, columns, data_time_id=registry.get_id("time", (package.source_id, table.name)))
    template = template.model_copy(update={"table_id": package.resource_id})
    writer = copy.table(package.resource_id, columns=columns, copy_table_template=template, name=table.name)
    places = {column.resource.id: int(column.resource.native_key) - 1 for column in package.payload.columns}
    order = [places[column.id] for column in writer.columns]
    batch: list[list[Any]] = []
    for row in table._typed():  # noqa: SLF001 - no question is open for a table that is used
        batch.append([row.cells[n].value if row.cells[n].state == "value" else None for n in order])
        if len(batch) >= copy.batch_size:
            writer.add(batch)
            batch = []
    writer.add(batch)
    writer.close(consistency_basis="file")


def document_packages(paths: Sequence[Path], *, svc: Any, config: Any, registry: SourceRegistry,
                      stopped: Callable[[], bool] = lambda: False, copy: CopyBuilder | None = None,
                      scan_cells: list | None = None,
                      states: dict[str, Any] | None = None) -> tuple[tuple, list[str], list[dict[str, Any]]]:
    """(packages of the files that could be read, names of those that could not)."""
    context = FilePackageContext(
        config=config, svc=svc, rights=_rights("documents"), policy=build_policy(config, svc), total_words=(),
        max_rows=int(svc.engine_setting(SECTION, "file_max_rows")),
        max_columns=int(svc.engine_setting(SECTION, "file_max_columns")),
        max_bytes=int(svc.engine_setting(SECTION, "file_max_bytes")),
        preview_rows=int(svc.engine_setting(SECTION, "file_preview_rows")), stop_requested=stopped,
        select_all=copy is not None, judge_values=copy is not None)
    packages: list = []
    failed: list[str] = []
    ocr_reviews: list[dict[str, Any]] = []
    for path in paths:
        result = ingest_file(path, registry=registry, context=context)
        packages += result.packages
        if copy is not None:
            by_resource = {package.resource_id: package for package in result.packages if package.payload_kind == "TABLE"}
            for resource_id, table in result.rows:
                _copy_file_table(copy, by_resource[resource_id], table, svc=svc, registry=registry)
        if scan_cells is not None:
            scan_cells.extend(result.scan_cells)
        ocr_reviews.extend(dict(review, file=Path(path).name) for review in result.ocr_reviews)
        if states is not None:
            states[Path(path).name] = file_state(Path(path), result, svc)
        if not result.packages and not result.ocr_warnings:
            failed.append(Path(path).name)
        failed.extend(f"{Path(path).name}: {warning}" for warning in result.ocr_warnings)
    return tuple(packages), failed, ocr_reviews


@dataclass(frozen=True)
class LayerBuild:
    outcome: BuildOutcome
    failed_units: int
    calls: int
    unread_files: tuple[str, ...]
    ocr_reviews: tuple[dict[str, Any], ...] = ()
    web: Any = None  # web_package_adapter.WebPackageResult of the approved addresses
    file_states: Mapping[str, Any] = field(default_factory=dict)  # name -> what was made of each chosen file


def build_layer(sources: Sequence[KnowledgeSource], *, svc: Any, config: Any, data_root: Path, adapter: Any,
                token: CancelToken, stopped: Callable[[], bool] = lambda: False, audit: Any = None,
                files: Sequence[Path] = (), on_call: Callable[[int], None] = lambda calls: None,
                accept_unaligned: bool = False,
                after_copy: Callable[[Path, Sequence[Envelope]], None] | None = None,
                web: Any = None, addresses: Sequence[str] = (),
                on_documents: Callable[[Sequence[str]], None] | None = None) -> LayerBuild:
    """`after_copy` (the daily update): sees the finished copy before anything is read by the AI; what it raises ends the
    Build there. Raises ModelFailure("cancelled") after Stop; the next call goes on from the journal. CopyWriteError
    "source_changed_during_copy": a table kept changing; the admin chooses on the questions page. `addresses` without
    `web`: web reading is off, so what was read last of them is used. `on_documents`: sees the names of the files that
    could not be read before the copy replaces the old one; what it raises ends the Build there."""
    data_root = Path(data_root)
    registry = SourceRegistry(data_root / str(svc.engine_setting(SECTION, "registry_file")))
    packages: list = []
    read = None
    scan_cells: list = []
    states: dict[str, Any] = {}
    try:
        with CopyBuilder(build_run.file_of(data_root, svc, "copy_file"),
                         batch_size=int(svc.engine_setting("copy_writer", "batch_size")),
                         largest_copy_bytes=int(svc.engine_setting("copy_writer", "largest_copy_bytes")),
                         max_sqlite_columns=int(svc.engine_setting("copy_writer", "max_sqlite_columns"))) as copy:
            for source in sources:
                if stopped():
                    raise ModelFailure("cancelled")
                with source.network():
                    packages += at_the_columns(source_packages(
                        source, svc=svc, config=config, registry=registry, audit=audit, copy=copy,
                        accept_unaligned=accept_unaligned), source, svc=svc, config=config)
            documents, unread, ocr_reviews = document_packages(files, svc=svc, config=config, registry=registry,
                                                                stopped=stopped, copy=copy,
                                                                scan_cells=scan_cells, states=states) \
                if files else ((), [], [])
            if on_documents is not None:
                on_documents(unread)
            if addresses:
                if stopped():
                    raise ModelFailure("cancelled")
                read = web_pages(web, addresses, svc=svc, config=config, data_root=data_root, registry=registry)
                web_package_adapter.copy_tables(copy, read, Ids(registry))
                packages += read.packages
            copy.finish()
    except CopyWriteError as exc:
        if exc.reason == "source_changed_during_copy":
            BuildJournal(build_run.file_of(data_root, svc, "journal_file")).note_copy("changed", "build")
        raise
    if stopped():
        raise ModelFailure("cancelled")
    if after_copy is not None:
        after_copy(build_run.file_of(data_root, svc, "copy_file"), packages)
    if stopped():  # pressed while the copy was finished: nothing of this run is taken
        raise ModelFailure("cancelled")
    packages += documents

    characters = int(svc.engine_setting("w2.ai", "chars_per_token_estimate"))

    def tokens(text: str) -> range:
        counted = adapter.count_tokens(text)
        return range(counted if counted is not None else (len(text) + characters - 1) // characters)

    model = AppBuildModel(adapter, token, on_call)
    # web pages are their own part of the layer: a right on one database never shows what stands on a page
    source_ids = sorted([s.source_id for s in sources]
                        + (["web-" + web_package_adapter.address_key("|".join(sorted(addresses)))[:16]] if read else []))
    passages = data_root / str(svc.engine_setting("web_read", "passages_file"))
    # every text of this Build, each passage with its place: one revision with the tables when it is published
    web_package_adapter.write_passages(passages, read, config=config, svc=svc, policy=build_policy(config, svc),
                                       documents=documents, notes=workbook_notes(sources, svc))
    # the project keeps its name over all runs (the journal and the answers hang on it); each update run has its own
    project = "layer-" + hashlib.sha256("|".join(source_ids).encode("utf-8")).hexdigest()[:16]
    inputs = {"update_id": uuid.uuid4().hex, "sources": source_ids,
              "files": [[p.name, hashlib.sha256(p.read_bytes()).hexdigest()] for p in map(Path, files)],
              "tables": sorted(config.get("sources.selected_tables") or ()),
              "web": web_package_adapter.page_marks(read), "unread": sorted(unread)}
    if after_copy is None:  # the administrator's own Build asks about them; a daily update holds them back and goes on
        inputs["held_columns"] = sorted(build_run.held_columns(data_root))
    from autorag.engine.metadata_inventory import build_inventory
    from autorag.engine.metadata_review import MetadataReviewService
    metadata_path = data_root / str(svc.engine_setting("metadata_exchange", "review_database_filename"))
    review = MetadataReviewService(metadata_path,
                                   busy_timeout_seconds=svc.engine_setting("metadata_exchange", "busy_timeout_seconds"))
    metadata_entries = tuple(entry for entry in review.confirmed_entries(build_inventory(packages))
                             if not entry.private)
    outcome, stats = build_run.execute(data_root, svc, packages, model, tokens, run_id=project, stopped=stopped,
                                       inputs=inputs, scan_cells=scan_cells, metadata_entries=metadata_entries)
    journal = BuildJournal(build_run.file_of(data_root, svc, "journal_file"))
    journal.note_copy("copied", "build")
    return LayerBuild(outcome, len(stats.failed_units), model.calls, tuple(unread), tuple(ocr_reviews), read, states)


def workbook_notes(sources: Sequence[KnowledgeSource], svc: Any) -> list[tuple[str, str, str, list[tuple[str, str]]]]:
    """What the connected workbooks say beside their values (titles, formulas, comments), as passages."""
    held = []
    for source in sources:
        book = getattr(source, "workbook", dict)() or {}
        sections = [section for notes in (book.get("tables") or {}).values()
                    for section in note_sections(str(notes.get("sheet") or ""), notes, svc)]
        if sections:
            held.append((source.source_id, f"{book.get('read_at')} {web_package_adapter.SOURCE_NOTE}{book.get('file_name')}",
                         str(book.get("file_name")), sections))
    return held


def at_the_columns(packages: Sequence[Envelope], source: KnowledgeSource, *, svc: Any,
                   config: Any) -> tuple[Envelope, ...]:
    """The formula and the comments of a connected workbook's column stand at that column, as its description."""
    sheets = (getattr(source, "workbook", dict)() or {}).get("tables") or {}
    if not sheets:
        return tuple(packages)
    mask = build_policy(config, svc).mask_text
    plain = lambda name: "".join(c for c in str(name).casefold() if c.isalnum())  # noqa: E731 - header as a column name
    out = []
    for package in packages:
        notes = sheets.get(package.payload.table.name) if package.payload_kind == "TABLE" else None
        said: dict[str, list[str]] = {}
        for column, formula in ((notes or {}).get("formulas") or {}).items():
            said.setdefault(plain(column), []).append(svc.get_message("UI-NOTE-FORMULA", column=column, formula=formula))
        for cell, column, text in (notes or {}).get("comments") or ():
            said.setdefault(plain(column), []).append(
                svc.get_message("UI-NOTE-COMMENT", cell=cell, column=column, text=text))
        if not said:
            out.append(package)
            continue
        columns = tuple(c.model_copy(update={"comment": mask(" ".join(said[plain(c.resource.name)]))})
                        if plain(c.resource.name) in said and c.privacy != "private" else c for c in package.payload.columns)
        changed = package.model_copy(update={"payload": package.payload.model_copy(update={"columns": columns})})
        out.append(changed.model_copy(update={"package_hash": package_hash(changed)}))
    return tuple(out)


def web_pages(reader: Any, addresses: Sequence[str], *, svc: Any, config: Any, data_root: Path,
              registry: SourceRegistry) -> Any:
    """The approved addresses read now; what can not be read keeps its last state, which is kept on this PC."""
    kept = Path(data_root) / str(svc.engine_setting("web_read", "state_file"))
    context = web_package_adapter.WebPackageContext(_rights("web"), build_policy(config, svc),
                                                    preview_rows=int(svc.engine_setting(SECTION, "file_preview_rows")), svc=svc)
    previous = web_package_adapter.load_state(kept)
    read = (web_package_adapter.kept_pages(previous, addresses) if reader is None else
            web_package_adapter.ingest_web(reader, addresses, registry=Ids(registry), context=context, previous=previous))
    web_package_adapter.save_state(kept, read)
    return read
