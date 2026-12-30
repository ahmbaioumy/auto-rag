"""One topic becomes valid as a whole or not at all.

The Build prepares everything in a store of its own (the staging store): the knowledge items and files the app's answers
read, plus the topic table and its cards. `publish` moves all of it into the app's store in ONE commit. Until that commit
the old layer keeps answering; a failure on the way leaves it as it is. Publishing is the admin's button, never automatic."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from autorag.engine.knowledge_store import ITEMS_FILE_NAME, KnowledgeStore, PublishResult
from autorag.engine.topic_answers import FACTS_NAME, FILE_NAME as TOPIC_FILE

CARDS_FILE = "topic_cards.json"


def publish(staging: KnowledgeStore, store: KnowledgeStore, *, topic_file: Path, facts_file: Path, cards: bytes,
            extra: Mapping[str, bytes] | None = None, streamed: Mapping[str, Path] | None = None) -> PublishResult:
    """Everything of the staging store's active generation, the topic table (streamed, it may be large) and the cards."""
    generation = staging.active_generation()
    if generation is None:
        raise ValueError("nothing_prepared")
    with staging.reader_for(generation) as reader:
        items = reader.read_items()
        files = {name: reader.read_file(name) for name in staging.active_file_names()
                 if name not in (TOPIC_FILE, FACTS_NAME) and not staging.is_derived(name)}
    payload = {**files, **(extra or {}), CARDS_FILE: cards, ITEMS_FILE_NAME: items}
    return store.publish(payload, watermarks=staging.watermarks(generation), streamed={TOPIC_FILE: Path(topic_file), FACTS_NAME: Path(facts_file),
                                   **{name: Path(path) for name, path in (streamed or {}).items()}})
