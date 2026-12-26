"""The prepared word-search values of one generation (run-speed): the distinct values of the text columns that may be named in a
question, read ONCE when a generation is made, kept as a file of that generation (so it is switched on, hashed and verified with
it) and searched at question time instead of reading every column from the source.

It decides nothing about rights: it belongs to no user. `answer_factory.list_members` asks the gate per column and per table row
rule on every question before a stored value is used; a table with a row rule for the user is read live with his rule.
What is stored already passed THE release and the hidden-name removal. It is usable only under the same privacy policy and with
no hidden name it did not know when it was made; otherwise the column is read live, as before. No value goes to a log or an audit
entry from here.
"""

from __future__ import annotations

import contextvars
import json
import re
from typing import Any, Collection, Iterable, Mapping

from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigService

VALUES_FILE = "member_values.json"  # the one stored name inside a generation
SECTION = "value_store"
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
