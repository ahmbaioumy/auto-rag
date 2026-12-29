"""The new Build (order 21): every configured source -> source packages -> READ, CONNECT, ASK through the journalled runner.

It ends with the questions for the admin. Nothing is published here, so the layer in use keeps answering. Every finished
unit is in the journal: Stop and then Build again goes on where it was."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Sequence

from autorag.engine import discovery
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_prompts import Instructions, settings
from autorag.engine.build_read import Work
from autorag.engine.build_runner import BuildOutcome, ModelFailure, ModelReply, Stats, build_chain
from autorag.engine.file_package_adapter import FilePackageContext, ingest_file
from autorag.engine.knowledge_build import KnowledgeSource, allowed_tables
from autorag.engine.model_adapter import CancelToken
from autorag.engine.sensitive import build_policy
from autorag.engine.source_package import Envelope, Rights
from autorag.engine.source_registry import SourceRegistry
from autorag.engine.sql_package_adapter import package_snapshot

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
                    captured_at: dt.datetime | None = None) -> tuple[Envelope, ...]:
    """The chosen tables of one source as packages; a column the privacy check hides carries no value."""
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
        return package_snapshot(snapshot, registry=registry, server_name=source.source_id,
                                database_name=source.source_id, rights=_rights(source.source_id),
                                captured_at=captured_at or dt.datetime.now(dt.timezone.utc),
                                connector=reader)
    finally:
        getattr(reader, "close", lambda: None)()


def document_packages(paths: Sequence[Path], *, svc: Any, config: Any, registry: SourceRegistry,
                      stopped: Callable[[], bool] = lambda: False) -> tuple[tuple, list[str], list[dict[str, Any]]]:
    """(packages of the files that could be read, names of those that could not)."""
    context = FilePackageContext(
        config=config, svc=svc, rights=_rights("documents"), policy=build_policy(config, svc), total_words=(),
        max_rows=int(svc.engine_setting(SECTION, "file_max_rows")),
        max_columns=int(svc.engine_setting(SECTION, "file_max_columns")),
        max_bytes=int(svc.engine_setting(SECTION, "file_max_bytes")),
        preview_rows=int(svc.engine_setting(SECTION, "file_preview_rows")), stop_requested=stopped)
    packages: list = []
    failed: list[str] = []
    ocr_reviews: list[dict[str, Any]] = []
    for path in paths:
        result = ingest_file(path, registry=registry, context=context)
        packages += result.packages
        ocr_reviews.extend(dict(review, file=Path(path).name) for review in result.ocr_reviews)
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


def build_layer(sources: Sequence[KnowledgeSource], *, svc: Any, config: Any, data_root: Path, adapter: Any,
                token: CancelToken, stopped: Callable[[], bool] = lambda: False, audit: Any = None,
                files: Sequence[Path] = (), on_call: Callable[[int], None] = lambda calls: None) -> LayerBuild:
    """Raises ModelFailure("cancelled") after Stop; the next call goes on from the journal."""
    registry = SourceRegistry(Path(data_root) / str(svc.engine_setting(SECTION, "registry_file")))
    packages: list = []
    for source in sources:
        if stopped():
            raise ModelFailure("cancelled")
        with source.network():
            packages += source_packages(source, svc=svc, config=config, registry=registry, audit=audit)
    documents, unread, ocr_reviews = document_packages(files, svc=svc, config=config, registry=registry,
                                                        stopped=stopped) if files else ((), [], [])
    if stopped():
        raise ModelFailure("cancelled")
    packages += documents

    characters = int(svc.engine_setting("w2.ai", "chars_per_token_estimate"))

    def tokens(text: str) -> range:
        counted = adapter.count_tokens(text)
        return range(counted if counted is not None else (len(text) + characters - 1) // characters)

    model = AppBuildModel(adapter, token, on_call)
    run_id = "layer-" + hashlib.sha256("|".join(sorted(s.source_id for s in sources)).encode("utf-8")).hexdigest()[:16]
    stats = Stats()
    work = Work(run_id=run_id, journal=BuildJournal(Path(data_root) / str(svc.engine_setting(SECTION, "journal_file"))),
                model=model, instructions=Instructions(), settings=settings(), tokenizer=tokens, stats=stats,
                stopped=stopped)
    outcome = build_chain(work, tuple(packages))
    return LayerBuild(outcome, len(stats.failed_units), model.calls, tuple(unread), tuple(ocr_reviews))
