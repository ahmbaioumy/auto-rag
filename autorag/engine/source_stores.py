"""One knowledge store per source (PM decision 26 Dec, several sources, point 1): review, hidden names, proof, layer and ticks of
a source live in its own folder.

Today's single store is taken over WHERE IT IS: the source whose data it holds is written down once as its owner
(`store_home.json`, one small file replaced in one step) and nothing is copied or rebuilt. Every other source gets its own folder
below it. What is the app's and not one source's (the build state with the connection checks and the PDF selection) stays in the
home store. The owner is read from what the store holds, never from "the first connection", and never changes: a new source can
not inherit another one's data, not even after that one was removed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path

from autorag.engine import knowledge_refresh as kref
from autorag.engine import source_review as sr
from autorag.engine.knowledge_store import KnowledgeStore

HOME_FILE = "store_home.json"  # technical file and folder names of the store, not settings
SOURCES_FOLDER = "sources"
_LOG = logging.getLogger("autorag.source_stores")


class SourceStores:
    """The store factory: `for_source(source id)`. `home` is the store folder of the settings."""

    def __init__(self, home: KnowledgeStore) -> None:
        self.home = home
        self._folders: dict[str, KnowledgeStore] = {}
        self._lock = threading.RLock()

    def owner(self) -> str:
        """The source the home store belongs to; "" = none yet."""
        try:
            value = json.loads((Path(self.home.root) / HOME_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        return str(value.get("source_id") or "") if isinstance(value, dict) else ""

    def adopt(self, source_ids: Sequence[str]) -> str:
        """Writes down, once, whose the home store is: the source its active version holds (the first configured one of them);
        an empty store goes to the first source that asks."""
        ids = [str(i) for i in source_ids if str(i)]
        with self._lock:
            found = self.owner()
            if found:
                return found
            held = self._held()
            found = next((i for i in ids if i in held), min(held) if held else (ids[0] if ids else ""))
            if found:
                self._write_owner(found)
            return found

    def for_source(self, source_id: str) -> KnowledgeStore:
        sid = str(source_id)
        with self._lock:
            if not sid or self.adopt([sid]) == sid:
                return self.home
            return self._folder(hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16])

    def all(self) -> list[KnowledgeStore]:
        """The home store and every source folder that exists (a removed source's values are purged too)."""
        with self._lock:
            below = Path(self.home.root) / SOURCES_FOLDER
            if below.is_dir():
                for path in sorted(below.iterdir()):
                    if path.is_dir():
                        self._folder(path.name)
            return [self.home, *self._folders.values()]

    def recover(self, source_ids: Sequence[str]) -> None:
        """At start: each source's store cleans up what an interrupted publish left and falls back to a whole version. A store
        that can not be recovered is named in the log; the others start."""
        self.adopt(source_ids)
        for sid in source_ids:
            try:
                self.for_source(sid).recover()
            except Exception as exc:  # noqa: BLE001 - its reads fail closed; another source is not held back by it
                _LOG.error("source_store_recovery_failed error_type=%s", type(exc).__name__)

    def _folder(self, name: str) -> KnowledgeStore:
        if name not in self._folders:
            folder = Path(self.home.root) / SOURCES_FOLDER / name
            self._folders[name] = KnowledgeStore(dataclasses.replace(self.home.settings, store_folder=str(folder)))
        return self._folders[name]

    def _held(self) -> set[str]:
        """The source ids the home store's active version has a structure or a review for; unreadable = none known."""
        try:
            generation = self.home.active_generation()
            if generation is None:
                return set()
            held = set(sr.read_reviews(self.home, generation))
            path = self.home.gen_dir(generation) / kref._STRUCTURE_SNAPSHOTS_NAME  # noqa: SLF001
            if path.exists():
                with self.home.reader_for(generation) as reader:
                    held |= set(kref._structure_snapshots(reader.read_file(path.name)))  # noqa: SLF001
            return {str(i) for i in held if str(i)}
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("source_store_owner_unread error_type=%s", type(exc).__name__)
            return set()

    def _write_owner(self, source_id: str) -> None:
        root = Path(self.home.root)
        fd, temp = tempfile.mkstemp(prefix=HOME_FILE, suffix=".tmp", dir=str(root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"source_id": source_id}, handle)
            os.replace(temp, root / HOME_FILE)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
