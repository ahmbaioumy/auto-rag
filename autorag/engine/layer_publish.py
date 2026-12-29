"""Publish of the new Build: the reconciled one table of the approved map becomes the layer the chat reads.

It takes what a finished Build leaves (the approved map, its statements, the materialized copy), so it does not care how
the Build was run. Everything is prepared beside the store and becomes valid as a whole or not at all."""
from __future__ import annotations

import dataclasses
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Sequence

from autorag.engine import finished_layer
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import package_publish, topic_answers
from autorag.engine.build_cards import make_cards
from autorag.engine.execution_map import ApprovedMap, read_readiness
from autorag.engine.knowledge_build import KnowledgeSource
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sql_connector import ReadOnlySqlConnector

LAYER = "layer"  # the resource id of a layer fed by several sources
# One fixed place: the store keeps one vault entry per store folder, so a new folder at every Publish would fill the vault.
STAGING = "layer_staging"


def layer_id(source_ids: Sequence[str]) -> str:
    """Who may ask the layer. One source: the rights on that source hold. Several: the layer is its own resource, which the
    admin grants by hand, so that a right on one database never shows the data of another."""
    return source_ids[0] if len(source_ids) == 1 else LAYER


def reading(ident: str, path: Callable[[], Path], svc: Any, audit: Any, egress: Any) -> KnowledgeSource:
    """A SQLite file as a source the app reads."""
    def connect(allowed: Sequence[str]) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sqlite(path(), allowed_tables=list(allowed), config_service=svc,
                                               audit_store=audit, egress_guard=egress)

    return KnowledgeSource(ident, connect)


def _stamp(path: Any) -> tuple[int, int] | None:
    try:
        found = Path(path).stat()
    except (OSError, TypeError):
        return None
    return found.st_mtime_ns, found.st_size


class LayerSettings:
    """The app's settings plus the layer as a source; never saved. Every load reads the settings in force now, so a column
    hidden meanwhile stays hidden."""

    def __init__(self, svc: Any, ident: str, topic: Callable[[], Path]) -> None:
        self._svc, self._ident, self._topic = svc, ident, topic
        self._built: tuple[Any, Any] = (None, None)  # (what it was built from, the settings)

    def load(self) -> Any:
        """Asked many times for one question, so kept until a settings file or the layer's file changes."""
        topic = str(self._topic())
        key = (topic, *(_stamp(p) for p in (self._svc.defaults_path, self._svc.user_config_path,
                                            self._svc.proof_override_path)))
        held, config = self._built
        if held != key:
            merged = self._svc.load().model_dump()
            connection = {"id": self._ident, "dialect": "sqlite", "server": "local", "database": topic}
            merged["sources"] = {**merged.get("sources", {}), "selected_tables": [], "sql_connections": [connection]}
            config = self._svc._validate_and_build(merged)  # noqa: SLF001 - the service's own check of a settings tree
            self._built = (key, config)
        return config

    def __getattr__(self, name: str) -> Any:
        return getattr(self._svc, name)


def publish_layer(approved: ApprovedMap, ready: Path, *, statements: Any, source_ids: Sequence[str], svc: Any,
                  data_root: Path, store: KnowledgeStore, egress: Any, actor: str,
                  audit: Any = None, packages: Sequence[Any] = ()) -> tuple[KnowledgeSource, LayerSettings]:
    """The admin's Publish. `ready` is the copy with the one table, already reconciled. Returns the source the chat reads
    from and the settings it is read with. Anything that fails leaves the layer in use as it was."""
    ident = layer_id(source_ids)
    with closing(sqlite3.connect(f"{Path(ready).resolve().as_uri()}?mode=ro", uri=True)) as db:
        table, map_hash = db.execute("SELECT table_name,map_hash FROM topic_tables WHERE group_id=?",
                                     (approved.map.group.id,)).fetchone()
        readiness = read_readiness(db)
    if map_hash != approved.map.hash:
        raise RuntimeError("layer_of_another_map")
    folder = Path(data_root) / STAGING
    shutil.rmtree(folder, ignore_errors=True)  # what an interrupted Publish left behind
    folder.mkdir(parents=True)
    try:
        topic, facts_file = topic_answers.write_files(ready, folder, table)
        staging = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
        prepared = LayerSettings(svc, ident, lambda: topic)
        kb.build_knowledge(reading(ident, lambda: topic, svc, audit, egress), store=staging, config_service=prepared,
                           config=prepared.load(), audit_store=audit, pack={})
        hidden = kb.read_hidden_names(staging, staging.active_generation())

        def model() -> Any:
            return gm.current_build(staging, ident, config_service=prepared, pack={}, hidden_names=hidden)

        # Publish is the admin's yes to the table as decided: its clear figures, and adding up where a number allows it
        gm.confirm_all_clear(staging, model(), by=actor)
        for proposal in gm.list_proposals(model()):
            if not proposal.decision and gm.OP_SUM in proposal.allowed:
                gm.confirm_one(staging, model(), proposal.subject, gm.OP_SUM, by=actor)
        cards = json.dumps(make_cards(approved, readiness, statements), ensure_ascii=False)
        package_publish.publish(staging, store, topic_file=topic, facts_file=facts_file, cards=cards.encode("utf-8"))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if svc.settings_file() is not None:  # what the data page says about the table now in use
        finished_layer.save(svc.settings_file(), finished_layer.facts(approved, readiness, packages))

    def topic_now() -> Path:
        return store.gen_dir(store.active_generation()) / topic_answers.FILE_NAME

    return reading(ident, topic_now, svc, audit, egress), LayerSettings(svc, ident, topic_now)
