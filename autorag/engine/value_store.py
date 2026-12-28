"""The prepared word-search values of one generation (run-speed): the distinct values of the text columns that may be named in a
question, read ONCE when a generation is made, kept as a file of that generation (so it is switched on, hashed and verified with
it) and searched at question time instead of reading every column from the source.

It decides nothing about rights: it belongs to no user. `answer_factory.list_members` asks the gate per column and per table row
rule on every question before a stored value is used; a table with a row rule for the user is read live with his rule.
The values themselves stand in one folder beside the generations; a generation holds only the name of its file. So a column
that may not be stored any more (a new DENY, "Keep hidden", recognised as personal) is taken out of EVERY file at once, without
touching a committed generation. While such a removal is not done, no stored value is used.

What is stored already passed THE release and the hidden-name removal. It is usable only under the same privacy policy and with
no hidden name it did not know when it was made; otherwise the column is read live, as before. No value goes to a log or an audit
entry from here.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping, Sequence

from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigService

VALUES_FILE = "member_values.json"  # the one stored name inside a generation: {"ref": name of the file with the values}
FOLDER = "member_values"  # beside the generations
ANY_SOURCE = "*"
_WAITING = ".waiting"  # a removal that was asked for and is not done
SECTION = "value_store"
GROUPED: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("member_grouped", default=())  # broken down by
# the columns whose values were not all listed for this answer (more than one query returns)
CUT: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("cut_member_lists", default=())
_LOG = logging.getLogger(__name__)
_REF = re.compile(r"[0-9a-f]+")
QUESTION: contextvars.ContextVar[str] = contextvars.ContextVar("member_question", default="")  # the question being answered
_SEPARATOR = "\x1f"
_TOKEN = re.compile(r"[^\s,;:!?()\"]+")
_WORD = re.compile(r"\w+")


def column_key(table: str, column: str) -> str:
    return f"{table}{_SEPARATOR}{column}"


def setting(service: ConfigService, key: str) -> int:
    return int(service.engine_setting(SECTION, key))


def policy_mark(service: ConfigService) -> str:
    """sha256 of every setting that decides what the release lets through."""
    config = service.load()
    mask_key = str(service.engine_setting("discovery_catalog", "mask_config_key"))
    parts = [config.get(mask_key), list(config.get("auto_build.sensitive_name_patterns") or []),
             list(config.get("auto_build.sensitive_value_patterns") or []),
             str(service.engine_setting("discovery_catalog", "mask_token")),
             service.engine_setting("restricted_names", "substring_min_length"),
             [service.engine_setting("sensitive_floor", key) for key in (
                 "name_tokens", "value_patterns", "card_pattern", "opaque_id_pattern", "value_match_min_share",
                 "whole_name_tokens", "secret_name_tokens", "secret_whole_tokens", "secret_value_ids")],
             [service.engine_setting("generated_measures", key) for key in (  # what makes a column personal: never stored
                 "personal_words", "identity_words", "person_tables", "person_columns", "key_words", "thing_words",
                 "address_value_pattern", "address_value_share")]]
    return km.sha256_hex(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str))


def name_marks(hidden_names: Collection[str]) -> set[str]:
    return {km.sha256_hex(km.normalize_hidden_name(str(name))) for name in hidden_names if str(name)}


def document(columns: Mapping[str, Mapping[str, Any]], *, service: ConfigService, hidden_names: Collection[str]) -> dict[str, Any]:
    return {"policy": policy_mark(service), "hidden": sorted(name_marks(hidden_names)), "columns": dict(columns)}


def encode(sources: Mapping[str, Mapping[str, Any]]) -> bytes:
    return json.dumps(sources, sort_keys=True, ensure_ascii=False).encode("utf-8")


def decode(raw: bytes) -> dict[str, Any]:
    loaded = json.loads(raw.decode("utf-8"))
    return dict(loaded) if isinstance(loaded, Mapping) else {}


def usable_columns(stored: Mapping[str, Any] | None, *, service: ConfigService,
                   hidden_names: Collection[str]) -> Mapping[str, Mapping[str, Any]] | None:
    """The stored columns, or None when they can not be used now (no store, another policy, a name hidden since it was made)."""
    if not stored or stored.get("policy") != policy_mark(service) or not name_marks(hidden_names) <= set(stored.get("hidden") or ()):
        return None
    columns = stored.get("columns")
    return columns if isinstance(columns, Mapping) else None


def words_of(texts: Iterable[str]) -> set[str]:
    return {word.casefold() for text in texts for word in _WORD.findall(str(text))}


def phrases(question: str, known: Collection[str], *, max_words: int, max_phrases: int) -> tuple[str, ...]:
    """The pieces of the question, as typed, that could be a value the store does not hold: up to `max_words` words in a row
    with at least one word that is neither a known word nor a bare number. Longest first, at most `max_phrases`."""
    spans = [(m.start(), m.start() + len(m.group(0).rstrip("."))) for m in _TOKEN.finditer(question)]
    spans = [(start, end) for start, end in spans if end > start]
    new = [any(not word.isdigit() and word.casefold() not in known for word in _WORD.findall(question[start:end]))
           for start, end in spans]
    found: dict[str, None] = {}
    for size in range(min(max_words, len(spans)), 0, -1):
        for first in range(len(spans) - size + 1):
            if any(new[first:first + size]):
                found.setdefault(question[spans[first][0]:spans[first + size - 1][1]])
    return tuple(found)[:max_phrases]


def _write(path: Path, data: bytes) -> None:
    """All or nothing; the content that stood there before is gone."""
    part = path.with_name(path.name + ".part")
    try:
        part.write_bytes(data)
        os.replace(part, path)
    finally:
        if part.exists():
            part.unlink()


def save(store: Any, sources: Mapping[str, Mapping[str, Any]]) -> bytes:
    """Write one value file; returns what the generation holds."""
    folder = Path(store.root) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    _write(folder / f"{name}.json", encode(sources))
    return encode({"ref": name})


def waiting(store: Any) -> bool:
    """A removal is not done: the admin is told, and no stored value is used."""
    return any((Path(store.root) / FOLDER).glob("*" + _WAITING))


def load(store: Any, held: bytes) -> dict[str, Any]:
    """The values a generation points at; none while a removal waits or when the file is gone."""
    name = str(decode(held).get("ref") or "")
    path = Path(store.root) / FOLDER / f"{name}.json"
    if waiting(store) or not _REF.fullmatch(name) or not path.is_file():
        return {}
    return decode(path.read_bytes())


def resource_path(resource: str) -> tuple[str, ...]:
    return tuple(part.casefold() for part in str(resource).split("/"))


def column_path(source_id: str, table: str, column: str) -> tuple[str, ...]:
    return tuple(part.casefold() for part in (source_id, *table.split("."), column))


def covers(refused: Collection[Sequence[str]], path: Sequence[str]) -> bool:
    """One of the refused resources is this column or stands above it."""
    return any(len(parts) <= len(path) and all(a in (ANY_SOURCE, b) for a, b in zip(parts, path)) for parts in refused)


def purge(store: Any, refused: Collection[Sequence[str]] = ()) -> None:
    """Take the refused columns out of every value file, now, and drop the files no generation points at. The column is
    marked "over": who may still read it finds its values live. Raises when it can not be done; the request then stays and
    no stored value is used until a later call succeeds."""
    folder = Path(store.root) / FOLDER
    if refused:
        folder.mkdir(parents=True, exist_ok=True)
        _write(folder / (uuid.uuid4().hex + _WAITING), json.dumps([list(parts) for parts in refused]).encode("utf-8"))
    if not folder.is_dir():
        return
    with store.commit_lock():  # no generation is being made meanwhile (its preparation may not know of the refusal yet)
        requests = list(folder.glob("*" + _WAITING))
        asked = [tuple(parts) for request in requests for parts in json.loads(request.read_text("utf-8"))]
        held = set()
        for generation in store.generation_ids():
            pointer = store.gen_dir(generation) / VALUES_FILE
            if pointer.is_file():
                held.add(str(decode(pointer.read_bytes()).get("ref")))
        for path in folder.iterdir():
            if path in requests:
                continue
            if path.suffix != ".json" or path.stem not in held:
                path.unlink()
                continue
            sources = decode(path.read_bytes())
            changed = False
            for source_id, document_ in sources.items():
                columns = document_.get("columns") or {}
                for key, entry in columns.items():
                    table, column = key.split(_SEPARATOR)
                    if "values" in entry and covers(asked, column_path(source_id, table, column)):
                        columns[key], changed = {"over": True}, True
            if changed:
                _write(path, encode(sources))
        for request in requests:
            request.unlink()


def purge_quietly(store: Any, refused: Collection[Sequence[str]] = ()) -> None:
    """`purge` after something that already happened and must stand (a DENY, a publication): a failure is logged, and the
    request left behind stops the use of the stored values and is shown to the admin."""
    try:
        purge(store, refused)
    except Exception as exc:  # noqa: BLE001
        _LOG.error("values_not_removed err=%s", type(exc).__name__)
