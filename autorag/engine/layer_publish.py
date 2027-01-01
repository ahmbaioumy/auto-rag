"""Publish of the new Build: the reconciled one table of the approved map becomes the layer the chat reads.

It takes what a finished Build leaves (the approved map, its statements, the materialized copy), so it does not care how
the Build was run. Everything is prepared beside the store and becomes valid as a whole or not at all."""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import build_run
from autorag.engine import plain_tables
from autorag.engine import finished_layer
from autorag.engine import shown_units
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer
from autorag.engine import package_publish, refresh_wire, topic_answers, web_package_adapter
from autorag.engine.build_cards import make_cards
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_contract import ExecutionMap
from autorag.engine.execution_map import (AmountRule, ApprovedMap, LookupColumn, LookupRule, LookupTarget,
                                          read_readiness)
from autorag.engine.knowledge_build import KnowledgeSource
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.sensitive import build_policy
from autorag.engine.source_package import Decision, Envelope
from autorag.engine.sql_connector import ReadOnlySqlConnector

LAYER = "layer"  # the resource id of a layer fed by several sources
# One fixed place: the store keeps one vault entry per store folder, so a new folder at every Publish would fill the vault.
STAGING = "layer_staging"
WEB_PASSAGES = "web_passages.sqlite"  # the quotable text of the web pages of this publication
RECORD = "topic_layer.json"  # in every generation of a layer: whose layer it is
MAPS = "published_maps.json"  # the maps and table packages this publication was made with (the live way reads these)
_PARTS = {c.__name__: c for c in (ApprovedMap, LookupRule, LookupTarget, LookupColumn, AmountRule, Decision,
                                  ExecutionMap)}


def _packed(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {"~d": type(value).__name__,
                "v": {f.name: _packed(getattr(value, f.name)) for f in dataclasses.fields(value)}}
    if isinstance(value, (Decision, ExecutionMap)):
        return {"~m": type(value).__name__, "v": value.model_dump_json()}
    if isinstance(value, frozenset):
        return {"~s": sorted(value)}
    return [_packed(v) for v in value] if isinstance(value, (tuple, list)) else value


def _unpacked(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_unpacked(v) for v in value)
    if not isinstance(value, dict):
        return value
    if "~s" in value:
        return frozenset(value["~s"])
    if "~m" in value:
        return _PARTS[value["~m"]].model_validate_json(value["v"])
    return _PARTS[value["~d"]](**{k: _unpacked(v) for k, v in value["v"].items()})


def published_maps(store: KnowledgeStore) -> tuple[tuple[Any, ...], tuple[Any, ...]] | None:
    """(maps, table packages) of the layer in use; None for a publication that did not keep them."""
    generation = store.active_generation()
    if generation is None or not (store.gen_dir(generation) / MAPS).is_file():
        return None
    with store.reader_for(generation) as reader:
        held = json.loads(reader.read_file(MAPS).decode("utf-8"))
    return (tuple(_unpacked(m) for m in held["maps"]),
            tuple(Envelope.model_validate_json(p) for p in held["packages"]))


def layer_id(source_ids: Sequence[str]) -> str:
    """Who may ask the layer. One source: the rights on that source hold. Several: the layer is its own resource, which the
    admin grants by hand, so that a right on one database never shows the data of another."""
    return source_ids[0] if len(source_ids) == 1 else LAYER


class PinnedConnector:
    """Reads the layer file of the generation the answer is built from, so that one answer never mixes two publications."""

    def __init__(self, path: Callable[[int], Path], current: Callable[[], int], connect: Callable[[Path], Any]) -> None:
        self._path, self._current, self._connect = path, current, connect
        self._open: dict[int, Any] = {}
        self._tls = threading.local()

    def pin(self, generation: int | None) -> None:
        self._tls.generation = generation

    def _connector(self) -> Any:
        generation = getattr(self._tls, "generation", None)
        generation = self._current() if generation is None else generation
        if generation not in self._open:
            connector = self._connect(self._path(generation))
            if not connector.test_connection().ok:  # a new connector reads nothing before its probe
                raise RuntimeError("layer_not_readable")
            self._open[generation] = connector
        return self._open[generation]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connector(), name)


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
        key = (topic, *(_stamp(p) for p in (self._svc.defaults_path, self._svc.user_config_path)))
        held, config = self._built
        if held != key:
            merged = self._svc.load().model_dump()
            connection = {"id": self._ident, "dialect": "sqlite", "server": "local", "database": topic}
            # the layer is a local file: what a proof unlocked for its SQL source (locked in the app) is not carried
            locked = {key.split(".", 1)[1]: value for key, value in getattr(self._svc, "_locked_keys", {}).items()
                      if key.startswith("sources.")}
            merged["sources"] = {**merged.get("sources", {}), **locked, "selected_tables": [],
                                 "sql_connections": [connection]}
            if merged["sources"].get("sql_driver") == "python-tds" and not merged["sources"].get("python_tds_enabled"):
                driver = self._svc._schema["sources"]["sql_driver"]["default"]  # noqa: SLF001 - the proof's driver goes too
                merged["sources"]["sql_driver"] = driver
            config = self._svc._validate_and_build(merged)  # noqa: SLF001 - the service's own check of a settings tree
            self._built = (key, config)
        return config

    def __getattr__(self, name: str) -> Any:
        return getattr(self._svc, name)


def publish_layer(approved: ApprovedMap | Sequence[ApprovedMap], ready: Path, *, statements: Any, source_ids: Sequence[str], svc: Any,
                  data_root: Path, store: KnowledgeStore, egress: Any, actor: str,
                  audit: Any = None, packages: Sequence[Any] = (),
                  extra: dict[str, bytes] | None = None,
                  passages: Path | None = None,
                  listed_names: frozenset[str] = frozenset(),
                  listed_units: Mapping[str, str] | None = None,
                  revision: str = "") -> tuple[KnowledgeSource, LayerSettings]:
    """The admin's Publish. `ready` is the copy with the one table, already reconciled. Returns the source the chat reads
    from and the settings it is read with. Anything that fails leaves the layer in use as it was."""
    ident = layer_id(source_ids)
    maps = [approved] if isinstance(approved, ApprovedMap) else list(approved)
    tables, readiness, twice = [], [], []
    with closing(sqlite3.connect(f"{Path(ready).resolve().as_uri()}?mode=ro", uri=True)) as db:
        for one in maps:
            table, map_hash = db.execute("SELECT table_name,map_hash FROM topic_tables WHERE group_id=?",
                                         (one.map.group.id,)).fetchone()
            if map_hash != one.map.hash:
                raise RuntimeError("layer_of_another_map")
            tables.append(table)
            readiness.append(read_readiness(db, one.map.group.id))
            held = db.execute("SELECT cases FROM topic_state WHERE group_id=?", (one.map.group.id,)).fetchone() \
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_state'").fetchone() else None
            twice.append(0 if held is None else int(held[0]))
        plain = plain_tables.plan(db, packages, maps, {one.map.group.id: table for one, table in zip(maps, tables)})
        if not maps and not any(not entry.get("topic") for entry in plain) and not passages:
            raise RuntimeError("nothing_to_publish")
    said = web_package_adapter.passages_held(passages, svc)[2] if passages else ""
    folder = Path(data_root) / STAGING
    shutil.rmtree(folder, ignore_errors=True)  # what an interrupted Publish left behind
    folder.mkdir(parents=True)
    try:
        topic, facts_file = topic_answers.write_files(ready, folder, *tables, plain=plain)
        topic_answers.write_units(facts_file, {one.map.group.id: shown_units.confirmed(
            one.map.group, one.map.group.mappings, listed_units or {}) for one in maps})
        quoted = _with_rules(passages, folder, facts_file, extra, svc)
        staging = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
        prepared = LayerSettings(svc, ident, lambda: topic)
        layer = dataclasses.replace(reading(ident, lambda: topic, svc, audit, egress), judged_at_source=True)
        kb.build_knowledge(layer, store=staging, config_service=prepared,
                           config=prepared.load(), audit_store=audit, pack={})
        # What the admin has confirmed about figures stays; publishing itself confirms nothing
        kept = [*_confirmed(store, ident),
                *(item for one in maps for item in _no_second_product(one, staging, ident, prepared, actor))]
        kept += _other_names(maps, tables, staging, ident, prepared, actor, listed_names)
        if kept:
            kb.republish(staging, staging.active_generation(), add_items=kept)
        cards = json.dumps([card for one, ready_of in zip(maps, readiness) for card in make_cards(one, ready_of, statements)],
                           ensure_ascii=False)
        package_publish.publish(staging, store, topic_file=topic, facts_file=facts_file, cards=cards.encode("utf-8"),
                                extra={RECORD: json.dumps({"source_id": ident, "by": actor, "revision": revision,
                                                           "sources": list(source_ids),
                                                           "map": build_run.layer_mark(maps, Path(ready), said)}).encode("utf-8"),
                                       MAPS: json.dumps({"maps": [_packed(m) for m in maps], "packages": [
                                           p.model_dump_json() for p in packages if p.payload_kind == "TABLE"]},
                                           ensure_ascii=False).encode("utf-8"), **(extra or {})},
                                streamed={WEB_PASSAGES: quoted} if quoted else None)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if maps and svc.settings_file() is not None:  # what the data page says about the table now in use
        first, *more = [{**finished_layer.facts(one, ready_of, packages), "state_cases": cases}
                        for one, ready_of, cases in zip(maps, readiness, twice)]
        finished_layer.save(svc.settings_file(), {**first, "more": more})

    return _served(ident, store, svc, audit, egress)


def _rules(facts_file: Path, report_texts: bytes | None) -> list[tuple[str, str, str, str, str]]:
    """(file or object, kind, object, mark, text) of every rule text of the layer: of the database and of the report files."""
    found = []
    with closing(sqlite3.connect(f"{Path(facts_file).resolve().as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_passages'").fetchone():
            found = [(name, kind, name, mark, body) for mark, kind, name, body in
                     db.execute("SELECT mark,kind,object,body FROM topic_passages")]
    found += [(item["file"], item["kind"], item["object"], item["mark"], item["text"])
              for item in json.loads(report_texts or b"[]")]
    return found


def _with_rules(passages: Path | None, folder: Path, facts_file: Path, extra: Mapping[str, bytes] | None,
                svc: Any) -> Path | None:
    """The passage index to publish: the Build's texts and every rule text, each marked "not calculated" and with the
    object's name. A rule needs the right of the layer, as a figure of it does."""
    from autorag.engine import report_rules  # late: report_rules imports the Build, which imports this module

    rules = _rules(facts_file, (extra or {}).get(report_rules.TEXTS_FILE))
    if not rules:
        return passages
    held = folder / WEB_PASSAGES
    if passages:
        shutil.copyfile(passages, held)
    at = dt.datetime.now(dt.timezone.utc).isoformat()
    config = svc.load()
    web_package_adapter.add_passages(held, [
        ("rule-" + hashlib.sha256("|".join((source, kind, name, body)).encode("utf-8")).hexdigest()[:32],
         f"{at} {web_package_adapter.SOURCE_NOTE}{source}", source,
         [(f"{kind} {name}, {mark}", f"{kind} {name}\n{body}")])
        for source, kind, name, mark, body in rules], config=config, svc=svc, policy=build_policy(config, svc))
    return held


def layer_lists(store: KnowledgeStore) -> dict[str, list]:
    """What the layer in use lists as left out, with the reason, and its rule texts; for the administrator's page."""
    if served_record(store) is None:
        return {}
    from autorag.engine import report_rules  # late, as above

    generation = store.active_generation()
    facts_file = store.gen_dir(generation) / topic_answers.FACTS_NAME
    with store.reader_for(generation) as reader:
        texts = reader.read_file(report_rules.TEXTS_FILE) \
            if (store.gen_dir(generation) / report_rules.TEXTS_FILE).is_file() else None
    with closing(sqlite3.connect(f"{facts_file.resolve().as_uri()}?mode=ro", uri=True)) as db:
        left = [tuple(row) for row in db.execute("SELECT kind,name,reason FROM topic_left_out")] \
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_left_out'").fetchone() else []
    return {"left_out": left, "rules": [(kind, name, mark, body) for _s, kind, name, mark, body in _rules(facts_file, texts)]}


def _listed_names(record: Mapping[str, Any]) -> frozenset[str]:
    """The other names the admin took from the list, as the run holds them."""
    return frozenset(
        name.strip().casefold() for entry in record.get("metadata_entries", ())
        if entry["other_names"]["approved"] and not entry["private"]
        for name in str(entry["other_names"]["value"] or "").replace(";", "\n").replace(",", "\n").splitlines()
        if name.strip())


def _listed_units(record: Mapping[str, Any]) -> dict[str, str]:
    """source column id -> the unit the admin confirmed in the description list, as the run holds it."""
    return {entry["item_id"]: str(entry["unit"]["value"]) for entry in record.get("metadata_entries", ())
            if entry["unit"]["approved"] and entry["unit"]["value"] and not entry["private"]}


def _no_second_product(approved: ApprovedMap, staging: KnowledgeStore, ident: str, prepared: Any,
                       actor: str) -> list[Any]:
    """A price the admin said the worth of a line for is not offered times a quantity beside it: its amount stands in a
    column of its own, and an amount is never multiplied again."""
    prices = {str(c.name) for rule in approved.amounts for c in approved.map.group.columns
              if c.id == rule.price_column_id}
    if not prices:
        return []
    build = gm.current_build(staging, ident, config_service=prepared, pack={},
                             hidden_names=kb.read_hidden_names(staging, staging.active_generation()))
    return [kb.confirmation_item(gm.decision(p.subject, gm.HIDDEN, by=actor, table=p.table, column=p.column,
                                             column_type=p.column_type))
            for p in gm.list_proposals(build) if "*" in p.column and p.column.split("*")[0] in prices]


def _other_names(maps: Sequence[ApprovedMap], tables: Sequence[str], staging: KnowledgeStore, ident: str, prepared: Any,
                 actor: str, listed: frozenset[str]) -> list[Any]:
    """The names the admin's own list gives a confirmed column are words the chat knows it by. What a month merely
    called the column is not the admin's word and is not published."""
    wanted = {(table, str(column.name)): words for one, table in zip(maps, tables) for column in one.map.group.columns
              if column.decision.state == "approved"
              and (words := [word for word in column.aliases if word.casefold() in listed])}
    if not wanted:
        return []
    build = gm.current_build(staging, ident, config_service=prepared, pack={},
                             hidden_names=kb.read_hidden_names(staging, staging.active_generation()))
    return [kb.confirmation_item(knowledge_layer.name_decision(entry.id, word, knowledge_layer.NAME_USE, by=actor))
            for entry in build.entries if entry.kind == gm.COLUMN
            for (table, name), words in wanted.items()
            if entry.column == name and entry.table.split(".")[-1] == table for word in words]


def _confirmed(store: KnowledgeStore, ident: str) -> list[Any]:
    """The admin's decisions about the figures of the layer in use, when it is the same layer that is published again."""
    record = served_record(store)
    if record is None or record["source_id"] != ident:
        return []
    with store.reader_for(store.active_generation()) as reader:
        return [kb.confirmation_item(c) for c in kb.confirmations_from_items(reader.read_items())]


def _served(ident: str, store: KnowledgeStore, svc: Any, audit: Any, egress: Any) -> tuple[KnowledgeSource, LayerSettings]:
    def topic_of(generation: int) -> Path:
        return store.gen_dir(generation) / topic_answers.FILE_NAME

    def topic_now() -> Path:
        return topic_of(store.active_generation())

    def connect(allowed: Sequence[str]) -> PinnedConnector:
        made = PinnedConnector(topic_of, store.active_generation,
                               lambda path: reading(ident, lambda: path, svc, audit, egress).connect(allowed))
        made.test_connection()
        return made

    return KnowledgeSource(ident, connect, judged_at_source=True), LayerSettings(svc, ident, topic_now)


def published(store: KnowledgeStore, svc: Any, audit: Any, egress: Any) -> tuple[KnowledgeSource, LayerSettings] | None:
    """The layer the store serves now, or None when what it serves is not one."""
    record = served_record(store)
    return None if record is None else _served(str(record["source_id"]), store, svc, audit, egress)


def served_record(store: KnowledgeStore) -> dict[str, Any] | None:
    generation = store.active_generation()
    if generation is None or not (store.gen_dir(generation) / RECORD).is_file():
        return None
    with store.reader_for(generation) as reader:
        return json.loads(reader.read_file(RECORD).decode("utf-8"))


def publish_run(root: Path, *, svc: Any, store: KnowledgeStore, egress: Any, actor: str,
                audit: Any = None, extra: dict[str, bytes] | None = None) -> tuple[KnowledgeSource, LayerSettings]:
    """Publish what the last Build of the app prepared in `root`. build_run.RunError when it is not (or no longer) ready."""
    root = Path(root)
    refresh_wire.recover_published(root, svc)
    outcome, packages, maps = build_run.approve_all(root, svc)
    ready = BuildJournal(build_run.file_of(root, svc, "journal_file")).ready()
    if ready is None or ready[0].startswith(build_run.NOTHING):
        raise build_run.RunError("build_changed")
    maps = build_run.prepared(build_run.file_of(root, svc, "ready_file"), maps)
    if ready[0] != build_run.layer_mark(maps, build_run.file_of(root, svc, "ready_file"),
                                        build_run.passages_of(root, svc)[2]):
        raise build_run.RunError("build_changed")
    record = json.loads(build_run.file_of(root, svc, "run_file").read_text(encoding="utf-8"))
    # what the daily update compares with is set aside first, and becomes the baseline with this revision of the layer
    revision = refresh_wire.remember_published(root, svc, maps, store_folder=str(store.settings.store_folder))
    served = publish_layer(maps, build_run.file_of(root, svc, "ready_file"), revision=revision, statements=outcome.statements,
                         source_ids=record["sources"], svc=svc, data_root=root, store=store, egress=egress, actor=actor,
                         audit=audit, packages=packages, extra=extra,
                         passages=found if (found := root / str(svc.engine_setting("web_read", "passages_file"))).is_file()
                         else None, listed_names=_listed_names(record), listed_units=_listed_units(record))
    refresh_wire.keep_published(root)
    return served
