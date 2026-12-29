"""The new Build (order 21): every configured source -> source packages -> READ, CONNECT, ASK through the journalled runner.

It ends with the questions for the admin. Nothing is published here, so the layer in use keeps answering. Every finished
unit is in the journal: Stop and then Build again goes on where it was."""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Sequence

from autorag.engine import discovery, knowledge_build as kb
from autorag.engine import generated_measures as gm
from autorag.engine import package_publish, topic_answers
from autorag.engine.build_cards import make_cards
from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import decide, verify
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_prompts import Instructions, settings
from autorag.engine.build_read import Work
from autorag.engine.build_runner import BuildOutcome, ModelFailure, ModelReply, Stats, build_chain
from autorag.engine.copy_writer import CopyBuilder, copy_from_connector
from autorag.engine.file_package_adapter import FilePackageContext, ingest_file
from autorag.engine.knowledge_build import KnowledgeSource, allowed_tables
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import materialize
from autorag.engine.model_adapter import CancelToken
from autorag.engine.sensitive import build_policy
from autorag.engine.source_package import Envelope, Rights
from autorag.engine.source_registry import SourceRegistry
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_package_adapter import copy_columns, copy_template, package_snapshot

SECTION = "build_route"
LAYER = "layer"  # the resource id of a layer fed by several sources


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


@dataclass(frozen=True)
class Looked:
    """One source as far as the Build may read it: its packages and the connector that copies exactly those tables."""

    packages: tuple[Envelope, ...]
    schemas: dict[str, str]  # table id -> schema
    reader: Any


def look(source: KnowledgeSource, *, svc: Any, config: Any, registry: SourceRegistry, audit: Any = None,
         captured_at: dt.datetime | None = None) -> Looked:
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
    if not reader.test_connection().ok:  # a new connector reads nothing before its probe
        raise RuntimeError("source_not_reachable")
    packages = package_snapshot(snapshot, registry=registry, server_name=source.source_id,
                                database_name=source.source_id, rights=_rights(source.source_id),
                                captured_at=captured_at or dt.datetime.now(dt.timezone.utc), connector=reader)
    schemas = {t.name: t.schema_name for t in snapshot.tables}
    return Looked(packages, {p.resource_id: schemas[p.payload.table.name] for p in packages}, reader)


def copy_sources(looked: Sequence[Looked], target: Path, *, svc: Any, stopped: Callable[[], bool]) -> frozenset[str]:
    """Every chosen table into one file, all rows. Returns the columns whose values are not copied."""
    def setting(key: str) -> Any:
        return svc.engine_setting("copy_writer", key)

    unsupported = frozenset(setting("unsupported_types"))
    closed: set[str] = set()
    target.unlink(missing_ok=True)
    with CopyBuilder(target, batch_size=int(setting("batch_size")), largest_copy_bytes=int(setting("largest_copy_bytes")),
                     max_sqlite_columns=int(setting("max_sqlite_columns"))) as builder:
        for source in looked:
            for package in source.packages:
                if stopped():
                    raise ModelFailure("cancelled")
                columns = copy_columns(package, unsupported_types=unsupported)
                closed |= {c.id for c in columns if c.private or c.reason}
                template = copy_template(package, columns, data_time_id=package.resource_id).model_copy(
                    update={"table_id": package.resource_id})
                copy_from_connector(builder, connector=source.reader, schema=source.schemas[package.resource_id],
                                    table=package.payload.table.name, table_id=package.resource_id, columns=columns,
                                    timeout_sec=float(setting("table_timeout_seconds")),
                                    change_retries=int(setting("change_retries")), copy_table_template=template,
                                    name=package.resource_id)
        builder.finish()
    return frozenset(closed)


def document_packages(paths: Sequence[Path], *, svc: Any, config: Any, registry: SourceRegistry) -> tuple[tuple, list[str]]:
    """(packages of the files that could be read, names of those that could not)."""
    context = FilePackageContext(
        config=config, svc=svc, rights=_rights("documents"), policy=build_policy(config, svc), total_words=(),
        max_rows=int(svc.engine_setting(SECTION, "file_max_rows")),
        max_columns=int(svc.engine_setting(SECTION, "file_max_columns")),
        max_bytes=int(svc.engine_setting(SECTION, "file_max_bytes")),
        preview_rows=int(svc.engine_setting(SECTION, "file_preview_rows")))
    packages: list = []
    failed: list[str] = []
    for path in paths:
        result = ingest_file(path, registry=registry, context=context)
        packages += result.packages
        if not result.packages:
            failed.append(Path(path).name)
    return tuple(packages), failed


@dataclass(frozen=True)
class LayerBuild:
    outcome: BuildOutcome
    failed_units: int
    calls: int
    unread_files: tuple[str, ...]
    packages: tuple[Envelope, ...]
    copy: Path
    facts: CopyFacts
    source_ids: tuple[str, ...]


def build_layer(sources: Sequence[KnowledgeSource], *, svc: Any, config: Any, data_root: Path, adapter: Any,
                token: CancelToken, stopped: Callable[[], bool] = lambda: False, audit: Any = None,
                files: Sequence[Path] = (), on_call: Callable[[int], None] = lambda calls: None) -> LayerBuild:
    """Raises ModelFailure("cancelled") after Stop; the next call goes on from the journal."""
    registry = SourceRegistry(Path(data_root) / str(svc.engine_setting(SECTION, "registry_file")))
    packages: list = []
    looked: list[Looked] = []
    copy = Path(data_root) / str(svc.engine_setting(SECTION, "copy_file"))
    with contextlib.ExitStack() as held:
        for source in sources:
            if stopped():
                raise ModelFailure("cancelled")
            held.enter_context(source.network())
            looked.append(look(source, svc=svc, config=config, registry=registry, audit=audit))
            held.callback(getattr(looked[-1].reader, "close", lambda: None))
            packages += looked[-1].packages
        closed = copy_sources(looked, copy, svc=svc, stopped=stopped)
    facts = CopyFacts(copy, closed)
    documents, unread = document_packages(files, svc=svc, config=config, registry=registry) if files else ((), [])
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
    outcome = build_chain(work, tuple(packages), facts)
    return LayerBuild(outcome, len(stats.failed_units), model.calls, tuple(unread), tuple(packages), copy, facts,
                      tuple(sorted(s.source_id for s in sources)))


def saved_answers(journal_file: Path) -> dict[str, Answer]:
    """The admin's answers as the journal holds them (the latest one per question)."""
    journal = BuildJournal(journal_file)
    with journal._connect() as db:  # noqa: SLF001 - the journal has no reader of whole answers
        rows = db.execute("SELECT answer_id,question_id,proposal_hash,actor_id,verbatim,choice_id,answered_at FROM answers "
                          "WHERE suspended=0 ORDER BY rowid").fetchall()
    return {question: Answer(id=answer_id, question_id=question, proposal_hash=proposal, actor_id=actor,
                             time=dt.datetime.fromisoformat(at), choice_id=choice, verbatim=words,
                             confirmed_patch_hash=sha256_hex(words), decision_ids=())
            for answer_id, question, proposal, actor, words, choice, at in rows}


def layer_id(source_ids: Sequence[str]) -> str:
    """Who may ask the layer. One source: the rights on that source hold. Several: the layer is its own resource, which the
    admin grants by hand, so that a right on one database never shows the data of another."""
    return source_ids[0] if len(source_ids) == 1 else LAYER


def publish_layer(built: LayerBuild, answers: dict, *, svc: Any, config: Any, data_root: Path, store: KnowledgeStore,
                  egress: Any, actor: str, audit: Any = None) -> KnowledgeSource:
    """The admin's Publish: answers -> approved map -> the one table -> prepared beside the store -> valid as a whole.
    Returns the source the chat reads from. Anything that fails leaves the layer in use as it was."""
    approved = decide(built.outcome, answers, built.packages, built.facts, actor=actor,
                      at=dt.datetime.now(dt.timezone.utc))
    verify(approved, built.packages)
    ident = layer_id(built.source_ids)
    Path(data_root).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data_root, prefix="layer-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        work = folder / "copy.sqlite"
        shutil.copyfile(built.copy, work)
        result = materialize(work, approved)
        report = reconcile(work, approved)
        if not report.ok:
            raise RuntimeError("layer_does_not_reconcile")
        topic, facts_file = topic_answers.write_files(work, folder, result.table)
        staging = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
        merged = config.model_dump()
        merged["sources"] = {**merged.get("sources", {}), "selected_tables": [], "sql_connections": [
            {"id": ident, "dialect": "sqlite", "server": "local", "database": str(topic)}]}
        prepared = svc._validate_and_build(merged)  # noqa: SLF001 - settings for this one reading, never saved
        kb.build_knowledge(_reading(ident, lambda: topic, svc, audit, egress), store=staging, config_service=svc,
                           config=prepared, audit_store=audit, pack={})
        hidden = kb.read_hidden_names(staging, staging.active_generation())

        def model() -> Any:
            return gm.current_build(staging, ident, config_service=svc, pack={}, hidden_names=hidden)

        # Publish is the admin's yes to the table as decided: its clear figures, and adding up where a number allows it
        gm.confirm_all_clear(staging, model(), by=actor)
        for proposal in gm.list_proposals(model()):
            if not proposal.decision and gm.OP_SUM in proposal.allowed:
                gm.confirm_one(staging, model(), proposal.subject, gm.OP_SUM, by=actor)
        cards = json.dumps(make_cards(approved, result.readiness, built.outcome.statements), ensure_ascii=False)
        package_publish.publish(staging, store, topic_file=topic, facts_file=facts_file, cards=cards.encode("utf-8"))

    def topic_now() -> Path:
        return store.gen_dir(store.active_generation()) / topic_answers.FILE_NAME

    return _reading(ident, topic_now, svc, audit, egress)


def _reading(ident: str, path: Callable[[], Path], svc: Any, audit: Any, egress: Any) -> KnowledgeSource:
    def connect(allowed: Sequence[str]) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sqlite(path(), allowed_tables=list(allowed), config_service=svc,
                                               audit_store=audit, egress_guard=egress)

    return KnowledgeSource(ident, connect)
