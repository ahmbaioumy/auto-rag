"""WO-G6-DOCS S1-A: SQLite FTS5 keyword index with ACL prefilter, Reciprocal Rank Fusion, embedding boundary.

Authorisation is applied BEFORE ranking: only chunks the principal may see are ever candidates, so a restricted
chunk (or its count) cannot influence results. FTS5 missing -> refuse (fail closed). The embedding side is an
abstract interface plus a refusal when the model folder is absent; no vectors are ever faked (OWN-12).
"""

from __future__ import annotations

import json
import re
import sqlite3
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from autorag.engine.config import ConfigService, _REPO_ROOT
from autorag.engine.path_allow import PathRejectedError, validate_path
from autorag.engine.doc_ingest import Chunk, DocRefusal, refuse
from autorag.engine.sensitive import normalize_digits


def _setting(svc: ConfigService, key: str) -> object:
    return svc.engine_setting("doc_retrieval", key)


@dataclass(frozen=True)
class Principal:
    user: str
    roles: frozenset[str]
    is_admin: bool


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    score: float  # higher is better
    rank: int  # 1 = best


def may_see(principal: Principal, allowed_roles: Sequence[str], deny_roles: Sequence[str], admin_only: bool) -> bool:
    """Default deny; an explicit deny role always wins (even over admin)."""
    if principal.roles & frozenset(deny_roles):
        return False
    if principal.is_admin:
        return True
    if admin_only:
        return False
    return bool(principal.roles & frozenset(allowed_roles))


def _fts5_available() -> bool:
    try:
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE VIRTUAL TABLE probe USING fts5(x)")
        return True
    except sqlite3.Error:
        return False


class DocIndex:
    def __init__(self, path: str | Path = ":memory:", *, svc: ConfigService | None = None) -> None:
        self._svc = svc or ConfigService()
        if not _fts5_available():
            refuse(self._svc, "MSG-DOC-07")
        self._chunks = str(_setting(self._svc, "chunk_table"))
        self._fts = str(_setting(self._svc, "fts_table"))
        self._word_re = re.compile(str(_setting(self._svc, "query_word_pattern")))
        self._conn = sqlite3.connect(str(path))
        tokenizer = str(_setting(self._svc, "tokenizer"))
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._chunks} (id INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE NOT NULL, "
            "doc_id TEXT NOT NULL, ordinal INTEGER NOT NULL, start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL, "
            "text TEXT NOT NULL, structure TEXT NOT NULL, content_hash TEXT NOT NULL, folder TEXT NOT NULL, "
            "allowed_roles TEXT NOT NULL, deny_roles TEXT NOT NULL, admin_only INTEGER NOT NULL, authoritative INTEGER NOT NULL)"
        )
        self._conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {self._fts} USING fts5(search_text, tokenize = '{tokenizer}')"
        )
        self._conn.execute("CREATE TEMP TABLE IF NOT EXISTS allowed_ids (id INTEGER PRIMARY KEY)")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def add(self, chunks: Sequence[Chunk]) -> None:
        with self._conn:
            for ch in chunks:
                cur = self._conn.execute(
                    f"INSERT INTO {self._chunks} (chunk_id, doc_id, ordinal, start_offset, end_offset, text, structure, "
                    "content_hash, folder, allowed_roles, deny_roles, admin_only, authoritative) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ch.chunk_id, ch.doc_id, ch.ordinal, ch.start, ch.end, ch.text, ch.structure, ch.content_hash,
                        ch.folder, json.dumps(list(ch.allowed_roles)), json.dumps(list(ch.deny_roles)),
                        int(ch.admin_only), int(ch.authoritative),
                    ),
                )
                self._conn.execute(
                    f"INSERT INTO {self._fts} (rowid, search_text) VALUES (?, ?)", (cur.lastrowid, ch.search_text)
                )

    def chunk_text(self, chunk_id: str, principal: Principal) -> str:
        """Text of one chunk. Unknown and restricted ids give the same refusal (no existence leak)."""
        row = self._conn.execute(
            f"SELECT text, allowed_roles, deny_roles, admin_only FROM {self._chunks} WHERE chunk_id = ?", (chunk_id,)
        ).fetchone()
        if row is None or not may_see(principal, json.loads(row[1]), json.loads(row[2]), bool(row[3])):
            refuse(self._svc, "MSG-DOC-11")
        return str(row[0])

    def _match_query(self, query: str) -> str:
        words = self._word_re.findall(normalize_digits(query))
        return " OR ".join('"' + w + '"' for w in words)

    def search(self, query: str, principal: Principal, *, limit: int) -> list[Hit]:
        match = self._match_query(query)
        if not match or limit < 1:
            return []
        rows = self._conn.execute(
            f"SELECT id, allowed_roles, deny_roles, admin_only FROM {self._chunks}"
        ).fetchall()
        allowed = [
            (row[0],)
            for row in rows
            if may_see(principal, json.loads(row[1]), json.loads(row[2]), bool(row[3]))
        ]
        self._conn.execute("DELETE FROM temp.allowed_ids")
        self._conn.executemany("INSERT INTO temp.allowed_ids (id) VALUES (?)", allowed)
        found = self._conn.execute(
            f"SELECT c.chunk_id, bm25({self._fts}) FROM {self._fts} JOIN {self._chunks} c ON c.id = {self._fts}.rowid "
            f"WHERE {self._fts} MATCH ? AND {self._fts}.rowid IN (SELECT id FROM temp.allowed_ids) "
            f"ORDER BY bm25({self._fts}), c.id LIMIT ?",
            (match, limit),
        ).fetchall()
        self._conn.execute("DELETE FROM temp.allowed_ids")
        return [Hit(chunk_id=str(cid), score=-float(raw), rank=pos) for pos, (cid, raw) in enumerate(found, start=1)]


def rrf_fuse(rankings: Sequence[Sequence[str]], *, k: int) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: score(id) = sum over lists of 1 / (k + rank), rank starting at 1. Ties keep first-seen order."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        seen: set[str] = set()
        for rank, item in enumerate(ranking, start=1):
            if item in seen:
                continue
            seen.add(item)
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    return sorted(scores.items(), key=lambda pair: -pair[1])


class EmbeddingProvider(ABC):
    """Boundary for the real offline embedding model (part B). No implementation here may invent vectors."""

    @property
    @abstractmethod
    def dimension(self) -> int: ...

    @abstractmethod
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def load_embedding_provider(
    model_path: str | Path,
    svc: ConfigService | None = None,
    *,
    expected_hashes: dict[str, str] | None = None,
) -> EmbeddingProvider:
    """Load real offline ONNX embedding provider with mandatory trusted SHA-256 pins.

    Fail closed: unsafe path -> MSG-DOC-08; missing/unpinned/tampered/incompatible -> MSG-DOC-03;
    missing runtime packages or forbidden network clients present -> MSG-DOC-09.
    """
    from autorag.engine import embedding_adapter

    svc = svc or ConfigService()
    model_setting = svc.setting_label("retrieval.embedding_model_path")
    try:
        folder = validate_path(model_path, base=_REPO_ROOT, allow_lan=False, svc=svc)
    except PathRejectedError:
        refuse(svc, "MSG-DOC-08", setting=model_setting, path=str(model_path))
    manifest = folder / str(_setting(svc, "embedding_manifest_name"))
    if not folder.is_dir() or not manifest.is_file():
        refuse(svc, "MSG-DOC-03", path=str(model_path))
    artifacts = embedding_adapter.verify_model_manifest(
        folder,
        expected_hashes=expected_hashes,
        require_trusted_pins=True,
        svc=svc,
    )
    return embedding_adapter.load_onnx_adapter(artifacts, svc=svc)  # type: ignore[return-value]


__all__ = [
    "DocIndex", "DocRefusal", "EmbeddingProvider", "Hit", "Principal", "load_embedding_provider", "may_see", "rrf_fuse",
]
