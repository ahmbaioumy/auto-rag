"""WO-G6-DOCS S1-A: SQLite FTS5 keyword index with ACL prefilter, Reciprocal Rank Fusion, embedding boundary.

Authorisation is applied BEFORE ranking: only chunks the principal may see are ever candidates, so a restricted
chunk (or its count) cannot influence results. FTS5 missing -> refuse (fail closed). The embedding side is an
abstract interface plus a refusal when the model folder is absent; no vectors are ever faked (OWN-12).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import tempfile
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from autorag.engine.config import ConfigService, _REPO_ROOT
from autorag.engine.path_allow import PathRejectedError, validate_path
from autorag.engine.doc_ingest import Chunk, CutResult, DocRefusal, refuse
from autorag.engine.sensitive import normalize_digits

_LOG = logging.getLogger(__name__)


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


@dataclass(frozen=True)
class ParentHit:
    parent_id: str
    doc_id: str
    section_label: str
    score: float
    piece_ids: tuple[str, ...]
    text: str
    source_path: str | None = None


def may_see(principal: Principal, allowed_roles: Sequence[str], deny_roles: Sequence[str], admin_only: bool) -> bool:
    """Default deny; an explicit deny role always wins (even over admin)."""
    if principal.roles & frozenset(deny_roles):
        return False
    if principal.is_admin:
        return True
    if admin_only:
        return False
    return bool(principal.roles & frozenset(allowed_roles))


def _piece_visible(
    principal: Principal,
    doc_allowed_json: str,
    doc_deny_json: str,
    doc_admin: int,
    own_allowed_json: str | None,
    own_deny_json: str | None,
    own_admin: int | None,
) -> bool:
    doc_allowed = json.loads(doc_allowed_json)
    if not may_see(principal, doc_allowed, json.loads(doc_deny_json), bool(doc_admin)):
        return False
    if own_allowed_json is None and own_deny_json is None and own_admin is None:
        return True
    eff_allowed = json.loads(own_allowed_json) if own_allowed_json is not None else doc_allowed
    eff_deny = json.loads(own_deny_json) if own_deny_json is not None else ()
    eff_admin = bool(own_admin) if own_admin is not None else False
    return may_see(principal, eff_allowed, eff_deny, eff_admin)


def _merge_intervals(spans: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((s, e) for s, e in spans if s < e)
    if not ordered:
        return []
    merged = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _subtract_intervals(
    base_spans: Sequence[tuple[int, int]],
    subtract_spans: Sequence[tuple[int, int]],
) -> list[tuple[int, int]]:
    base = _merge_intervals(base_spans)
    subs = _merge_intervals(subtract_spans)
    if not base or not subs:
        return base
    out: list[tuple[int, int]] = []
    for bs, be in base:
        cur = bs
        for hs, he in subs:
            if he <= cur:
                continue
            if hs >= be:
                break
            if hs > cur:
                out.append((cur, hs))
            cur = max(cur, he)
            if cur >= be:
                break
        if cur < be:
            out.append((cur, be))
    return out


def extend_ranges_to_rows(
    text: str, ranges: Sequence[tuple[int, int]], regions: Sequence[tuple[int, int, int]]
) -> list[tuple[int, int]]:
    """Expand matches touching a table to the head and complete source lines in that region."""
    expanded = list(ranges)
    for start, head_end, end in regions:
        for left, right in ranges:
            if left >= end or right <= start:
                continue
            row_start = max(start, text.rfind("\n", start, left) + 1)
            line_end = text.find("\n", right, end)
            row_end = end if line_end < 0 else line_end
            expanded.append((start, head_end))
            expanded.append((row_start, row_end))
    return _merge_intervals(expanded)


def _decode_table_regions(raw: str) -> tuple[list[tuple[int, int, int]], tuple[int, ...]]:
    data = json.loads(raw)
    if isinstance(data, dict):
        regions = data.get("regions", ())
        truncated = data.get("heads_before_parent", ())
    else:
        regions, truncated = data, ()
    return [tuple(map(int, region)) for region in regions], tuple(map(int, truncated))


def _uncovered_nonspace_spans(text: str, spans: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    uncovered: list[tuple[int, int]] = []
    cursor = 0
    for start, end in _merge_intervals(spans):
        if cursor < start and text[cursor:start].strip():
            uncovered.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < len(text) and text[cursor:].strip():
        uncovered.append((cursor, len(text)))
    return uncovered


def _render_parent_ranges(
    text: str,
    expanded: Sequence[tuple[int, int]],
    visible: Sequence[tuple[int, int]],
    hidden: Sequence[tuple[int, int]],
    regions: Sequence[tuple[int, int, int]],
    heads_before_parent: Sequence[int],
    gap_marker: str,
) -> str:
    rendered = _render_ranges(text, visible, gap_marker, hidden_spans=hidden)
    if not visible:
        return rendered
    first_start = visible[0][0]
    table_edge_missing = any(
        any(es < end and ee > start for es, ee in expanded)
        and (
            (start in heads_before_parent)
            or any(hs < head_end and he > start for hs, he in hidden)
            or any(hs < min(end, first_start) and he > start for hs, he in hidden)
        )
        for start, head_end, end in regions
    )
    if table_edge_missing and not rendered.startswith(gap_marker):
        rendered = gap_marker + rendered
    tail_missing = any(
        any(es < end and ee > start for es, ee in expanded)
        and any(hs < end and he > max(start, visible[-1][1]) for hs, he in hidden)
        for start, _head_end, end in regions
    )
    if tail_missing:
        rendered += gap_marker
    return rendered


def _render_ranges(
    parent_text: str,
    ranges: Sequence[tuple[int, int]],
    gap_marker: str,
    hidden_spans: Sequence[tuple[int, int]] = (),
) -> str:
    p_len = len(parent_text)
    clipped = _merge_intervals([(max(0, s), min(p_len, e)) for s, e in ranges if max(0, s) < min(p_len, e)])
    if not clipped:
        return ""
    hid = _merge_intervals([(max(0, s), min(p_len, e)) for s, e in hidden_spans if max(0, s) < min(p_len, e)])
    out: list[str] = []
    for i, (s, e) in enumerate(clipped):
        if i > 0:
            prev_e = clipped[i - 1][1]
            gap_text = parent_text[prev_e:s]
            gap_has_non_space = bool(gap_text.strip())
            gap_has_hidden = any(hs < s and he > prev_e for hs, he in hid)
            if gap_has_non_space or gap_has_hidden:
                out.append(gap_marker)
            else:
                out.append(gap_text)
        out.append(parent_text[s:e])
    return "".join(out)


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
        self._parents = str(_setting(self._svc, "parent_table"))
        self._vectors = str(_setting(self._svc, "vector_table"))
        self._vectors_fts = str(_setting(self._svc, "vector_fts_table"))
        self._meta = str(_setting(self._svc, "meta_table"))
        self._pending = str(_setting(self._svc, "pending_table"))
        self._sources = str(_setting(self._svc, "sources_table"))
        self._change_log = str(_setting(self._svc, "change_log_table"))
        self._db_path = str(path)
        self._word_re = re.compile(str(_setting(self._svc, "query_word_pattern")))
        self._conn = sqlite3.connect(str(path))
        self._conn.execute("PRAGMA secure_delete = ON")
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
        self._conn.execute(f"INSERT INTO {self._fts}({self._fts}, rank) VALUES('secure-delete', 1)")
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._parents} (parent_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, "
            "section_label TEXT NOT NULL, ordinal INTEGER NOT NULL, text TEXT NOT NULL, "
            "allowed_roles TEXT NOT NULL, deny_roles TEXT NOT NULL, admin_only INTEGER NOT NULL, authoritative INTEGER NOT NULL, "
            f"{_setting(self._svc, 'table_regions_column')} {_setting(self._svc, 'table_regions_definition')})"
        )
        parent_columns = {str(row[1]) for row in self._conn.execute(f"PRAGMA table_info({self._parents})")}
        regions_column = str(_setting(self._svc, "table_regions_column"))
        if regions_column not in parent_columns:
            self._conn.execute(
                f"ALTER TABLE {self._parents} ADD {regions_column} {_setting(self._svc, 'table_regions_definition')}"
            )
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._vectors} (id INTEGER PRIMARY KEY, piece_id TEXT UNIQUE NOT NULL, "
            "parent_id TEXT NOT NULL, doc_id TEXT NOT NULL, ordinal INTEGER NOT NULL, text TEXT NOT NULL, "
            "vector_blob BLOB NOT NULL, dim INTEGER NOT NULL, "
            "allowed_roles TEXT NOT NULL, deny_roles TEXT NOT NULL, admin_only INTEGER NOT NULL, "
            "own_allowed_roles TEXT, own_deny_roles TEXT, own_admin_only INTEGER, "
            "authoritative INTEGER NOT NULL, start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL)"
        )
        self._conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {self._vectors_fts} USING fts5(search_text, tokenize = '{tokenizer}')"
        )
        self._conn.execute(f"INSERT INTO {self._vectors_fts}({self._vectors_fts}, rank) VALUES('secure-delete', 1)")
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._meta} (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        layout_key = str(_setting(self._svc, "table_layout_meta_key"))
        layout_row = self._conn.execute(f"SELECT value FROM {self._meta} WHERE key = ?", (layout_key,)).fetchone()
        if layout_row is None:
            parent_count_row = self._conn.execute(f"SELECT COUNT(*) FROM {self._parents}").fetchone()
            if parent_count_row and int(parent_count_row[0]) == 0:
                self._conn.execute(
                    f"INSERT INTO {self._meta} (key, value) VALUES (?, ?)",
                    (layout_key, str(_setting(self._svc, "table_layout_version"))),
                )
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._pending} (doc_id TEXT PRIMARY KEY, source_path TEXT NOT NULL, "
            "content_hash TEXT NOT NULL, status TEXT NOT NULL)"
        )
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._sources} (doc_id TEXT PRIMARY KEY, source_path TEXT NOT NULL, "
            "content_hash TEXT NOT NULL)"
        )
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self._change_log} "
            "(seq INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT NOT NULL, op TEXT NOT NULL, payload TEXT NOT NULL)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _read_tx(self) -> Iterator[None]:
        """Run all SELECTs of a read call in one explicit read transaction, always ended in finally."""
        started = not self._conn.in_transaction
        if started:
            self._conn.execute("BEGIN")
        try:
            yield
        finally:
            if started and self._conn.in_transaction:
                self._conn.rollback()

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
        with self._read_tx():
            rows = self._conn.execute(
                f"SELECT id, allowed_roles, deny_roles, admin_only FROM {self._chunks}"
            ).fetchall()
            allowed = [
                int(row[0])
                for row in rows
                if may_see(principal, json.loads(row[1]), json.loads(row[2]), bool(row[3]))
            ]
            if not allowed:
                return []
            found = self._conn.execute(
                f"SELECT c.chunk_id, bm25({self._fts}) FROM {self._fts} JOIN {self._chunks} c ON c.id = {self._fts}.rowid "
                f"WHERE {self._fts} MATCH ? AND {self._fts}.rowid IN (SELECT value FROM json_each(?)) "
                f"ORDER BY bm25({self._fts}), c.id LIMIT ?",
                (match, json.dumps(allowed), limit),
            ).fetchall()
        return [Hit(chunk_id=str(cid), score=-float(raw), rank=pos) for pos, (cid, raw) in enumerate(found, start=1)]

    def _validate_doc_query_length(
        self,
        query: str,
        *,
        provider: EmbeddingProvider | None,
        tokenizer: Any | None,
    ) -> None:
        from autorag.engine.embedding_adapter import count_tokens_with_special

        tok_count: int | None = None
        limit_tokens = int(self._svc.load().get("retrieval.chunk_max_tokens"))
        if provider is not None and hasattr(provider, "count_query_tokens"):
            tok_count = int(provider.count_query_tokens(query))
            if hasattr(provider, "max_seq_length"):
                limit_tokens = min(limit_tokens, int(provider.max_seq_length))
        elif tokenizer is not None:
            tok_count = count_tokens_with_special(tokenizer, query)
            trunc = getattr(tokenizer, "truncation", None)
            if isinstance(trunc, dict) and isinstance(trunc.get("max_length"), int):
                limit_tokens = min(limit_tokens, int(trunc["max_length"]))

        if tok_count is not None and tok_count > limit_tokens:
            words = len(query.split())
            reserve = int(self._svc.engine_setting("doc_ingest", "special_token_reserve"))
            usable = max(1, limit_tokens - reserve)
            max_words = max(1, math.floor(words * (usable / tok_count)))
            refuse(self._svc, "MSG-DOC-13", words=words, max_words=max_words)

    def _get_meta(self, key: str) -> str | None:
        row = self._conn.execute(f"SELECT value FROM {self._meta} WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row is not None else None

    def _set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            f"INSERT INTO {self._meta} (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _require_current_table_layout(self) -> None:
        fp_key = str(_setting(self._svc, "meta_chunk_fingerprint_key"))
        layout_key = str(_setting(self._svc, "table_layout_meta_key"))
        rows = self._conn.execute(
            f"SELECT key, value FROM {self._meta} WHERE key IN (?, ?)", (fp_key, layout_key)
        ).fetchall()
        meta = {str(key): str(value) for key, value in rows}
        if meta.get(layout_key) != str(_setting(self._svc, "table_layout_version")):
            refuse(self._svc, "MSG-DOC-06")

    def index_status(self) -> dict[str, Any]:
        mode_key = str(_setting(self._svc, "meta_mode_key"))
        hash_key = str(_setting(self._svc, "meta_model_hash_key"))
        notice_key = str(_setting(self._svc, "meta_notice_key"))
        fp_key = str(_setting(self._svc, "meta_chunk_fingerprint_key"))
        ver_key = str(_setting(self._svc, "meta_adapter_version_key"))
        with self._read_tx():
            pending_row = self._conn.execute(f"SELECT COUNT(*) FROM {self._pending}").fetchone()
            return {
                "mode": self._get_meta(mode_key),
                "model_hash": self._get_meta(hash_key),
                "pending_count": int(pending_row[0]) if pending_row else 0,
                "notice": self._get_meta(notice_key),
                "chunk_fingerprint": self._get_meta(fp_key),
                "adapter_version": self._get_meta(ver_key),
            }

    def chunk_settings_fingerprint(self, config: EngineConfig, *, model_hash: str | None = None) -> str:
        payload = {
            "chunk_max_tokens": int(config.get("retrieval.chunk_max_tokens")),
            "chunk_overlap_tokens": int(config.get("retrieval.chunk_overlap_tokens")),
            "parent_max_words": int(config.get("retrieval.parent_max_words")),
            "adapter_version": str(_setting(self._svc, "adapter_pad_fix_version")),
            "table_layout_version": str(_setting(self._svc, "table_layout_version")),
            "model_hash": model_hash or "",
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def add_passages_and_pieces(
        self,
        cut: CutResult,
        *,
        vectors: Sequence[Sequence[float]] | None = None,
        model_hash: str | None = None,
        config: EngineConfig | None = None,
        source_path: str | None = None,
        content_hash: str | None = None,
    ) -> None:
        """Write one cut. The index never holds vectors of two models: vectors need the hash of the model that made
        them, and if other documents already have pieces, the stored hash must equal it (MSG-DOC-16, before any
        change). Mode, hash and fingerprint are read INSIDE the same write transaction as the insert."""
        if not isinstance(cut, CutResult) or not cut.gated_sha256:
            refuse(self._svc, "MSG-DOC-12", reason=str(self._svc.engine_setting("doc_ingest", "missing_gate_reason")))
        mode_key = str(_setting(self._svc, "meta_mode_key"))
        hash_key = str(_setting(self._svc, "meta_model_hash_key"))
        fp_key = str(_setting(self._svc, "meta_chunk_fingerprint_key"))
        ver_key = str(_setting(self._svc, "meta_adapter_version_key"))
        if vectors is not None and model_hash is None:
            refuse(self._svc, "MSG-DOC-16")
        if vectors is not None and len(vectors) != len(cut.pieces):
            refuse(self._svc, "MSG-DOC-03", path="")

        parent_texts = {p.parent_id: p.text for p in cut.parents}
        for piece in cut.pieces:
            s_off = piece.start_offset
            e_off = piece.end_offset
            if (
                s_off is None
                or e_off is None
                or isinstance(s_off, bool)
                or isinstance(e_off, bool)
            ):
                _LOG.error("piece_position_invalid reason=%s", "missing_or_bool_offset")
                refuse(self._svc, "MSG-DOC-15")
            p_text = parent_texts.get(piece.parent_id)
            if p_text is None:
                _LOG.error("piece_position_invalid reason=%s", "missing_parent")
                refuse(self._svc, "MSG-DOC-15")
            if s_off < 0 or e_off < s_off or e_off > len(p_text):
                _LOG.error("piece_position_invalid reason=%s", "out_of_range_offset")
                refuse(self._svc, "MSG-DOC-15")
            if p_text[s_off:e_off] != piece.text:
                _LOG.error("piece_position_invalid reason=%s", "text_slice_mismatch")
                refuse(self._svc, "MSG-DOC-15")

        import numpy as np

        doc_ids = {p.doc_id for p in cut.parents} | {p.doc_id for p in cut.pieces}
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            layout_key = str(_setting(self._svc, "table_layout_meta_key"))
            current_layout = str(_setting(self._svc, "table_layout_version"))
            existing_layout = self._get_meta(layout_key)
            parent_count = int(self._conn.execute(f"SELECT COUNT(*) FROM {self._parents}").fetchone()[0])
            if parent_count and existing_layout != current_layout:
                refuse(self._svc, "MSG-DOC-06")
            if not parent_count:
                self._set_meta(layout_key, current_layout)
            existing_mode = self._get_meta(mode_key)
            if existing_mode is not None and existing_mode != cut.mode:
                refuse(self._svc, "MSG-DOC-09")
            if model_hash is not None:
                other_row = self._conn.execute(
                    f"SELECT COUNT(*) FROM {self._vectors} WHERE doc_id NOT IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(doc_ids)),),
                ).fetchone()
                if int(other_row[0]) > 0 and self._get_meta(hash_key) != model_hash:
                    refuse(self._svc, "MSG-DOC-16")
            fp: str | None = None
            if config is not None:
                fp = self.chunk_settings_fingerprint(config, model_hash=model_hash)
                existing_fp = self._get_meta(fp_key)
                if existing_fp is not None and existing_fp != fp:
                    refuse(self._svc, "MSG-DOC-06")

            for did in doc_ids:
                self._delete_document_rows_in_tx(did)
            self._set_meta(mode_key, cut.mode)
            if model_hash is not None:
                self._set_meta(hash_key, model_hash)
            if fp is not None:
                self._set_meta(fp_key, fp)
                self._set_meta(ver_key, str(_setting(self._svc, "adapter_pad_fix_version")))
            if source_path is not None and content_hash is not None:
                for doc_id in {p.doc_id for p in cut.parents}:
                    self._conn.execute(
                        f"INSERT INTO {self._sources} (doc_id, source_path, content_hash) VALUES (?, ?, ?)",
                        (doc_id, source_path, content_hash),
                    )
                    self._record_change_in_tx(
                        doc_id,
                        "upsert",
                        {"source_path": source_path, "content_hash": content_hash},
                    )
            for parent in cut.parents:
                self._conn.execute(
                    f"INSERT INTO {self._parents} "
                    "(parent_id, doc_id, section_label, ordinal, text, allowed_roles, deny_roles, admin_only, authoritative, table_regions) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        parent.parent_id, parent.doc_id, parent.section_label, parent.ordinal, parent.text,
                        json.dumps(list(parent.allowed_roles)), json.dumps(list(parent.deny_roles)),
                        int(parent.admin_only), int(parent.authoritative),
                        json.dumps({"regions": parent.table_regions, "heads_before_parent": parent.table_heads_before_parent}),
                    ),
                )
            for idx, piece in enumerate(cut.pieces):
                vec = vectors[idx] if vectors is not None else ()
                arr = np.asarray(vec, dtype=np.float32)
                blob = arr.tobytes()
                dim = int(arr.shape[0]) if arr.ndim == 1 else 0
                cur = self._conn.execute(
                    f"INSERT INTO {self._vectors} "
                    "(piece_id, parent_id, doc_id, ordinal, text, vector_blob, dim, "
                    "allowed_roles, deny_roles, admin_only, own_allowed_roles, own_deny_roles, own_admin_only, "
                    "authoritative, start_offset, end_offset) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        piece.piece_id, piece.parent_id, piece.doc_id, piece.ordinal, piece.text,
                        sqlite3.Binary(blob), dim,
                        json.dumps(list(piece.allowed_roles)), json.dumps(list(piece.deny_roles)),
                        int(piece.admin_only),
                        json.dumps(list(piece.own_allowed_roles)) if piece.own_allowed_roles is not None else None,
                        json.dumps(list(piece.own_deny_roles)) if piece.own_deny_roles is not None else None,
                        int(piece.own_admin_only) if piece.own_admin_only is not None else None,
                        int(piece.authoritative),
                        piece.start_offset,
                        piece.end_offset,
                    ),
                )
                self._conn.execute(
                    f"INSERT INTO {self._vectors_fts} (rowid, search_text) VALUES (?, ?)",
                    (cur.lastrowid, piece.search_text),
                )
            self._conn.commit()
        except BaseException:
            if self._conn.in_transaction:
                self._conn.rollback()
            raise

    def parent_text(self, parent_id: str, principal: Principal) -> str:
        """Visible text for one parent passage.

        All pieces visible -> stored parent text unchanged.
        Partial visibility -> merged visible ranges minus hidden ranges (hidden piece wins), gaps marked.
        """
        with self._read_tx():
            self._require_current_table_layout()
            prow = self._conn.execute(
                f"SELECT text, allowed_roles, deny_roles, admin_only, table_regions FROM {self._parents} WHERE parent_id = ?",
                (parent_id,),
            ).fetchone()
            if prow is None or not may_see(principal, json.loads(prow[1]), json.loads(prow[2]), bool(prow[3])):
                refuse(self._svc, "MSG-DOC-11")
            piece_rows = self._conn.execute(
                f"SELECT text, allowed_roles, deny_roles, admin_only, own_allowed_roles, own_deny_roles, own_admin_only, "
                f"start_offset, end_offset "
                f"FROM {self._vectors} WHERE parent_id = ? ORDER BY ordinal",
                (parent_id,),
            ).fetchall()
        if not piece_rows:
            refuse(self._svc, "MSG-DOC-11")
        visible_spans: list[tuple[int, int]] = []
        hidden_spans: list[tuple[int, int]] = []
        for (
            _text,
            p_allowed,
            p_deny,
            p_admin,
            own_allowed,
            own_deny,
            own_admin,
            s_off,
            e_off,
        ) in piece_rows:
            span = (int(s_off), int(e_off))
            if _piece_visible(principal, p_allowed, p_deny, p_admin, own_allowed, own_deny, own_admin):
                visible_spans.append(span)
            else:
                hidden_spans.append(span)
        if not visible_spans:
            refuse(self._svc, "MSG-DOC-11")
        parent_str = str(prow[0])
        hidden_spans.extend(_uncovered_nonspace_spans(parent_str, [*visible_spans, *hidden_spans]))
        table_regions, heads_before_parent = _decode_table_regions(str(prow[4]))
        expanded = extend_ranges_to_rows(parent_str, visible_spans, table_regions)
        touches_truncated = any(
            start in heads_before_parent and any(es < end and ee > start for es, ee in expanded)
            for start, _head_end, end in table_regions
        )
        if not hidden_spans and not touches_truncated:
            return parent_str
        allowed_ranges = _subtract_intervals(expanded, hidden_spans)
        if not allowed_ranges:
            refuse(self._svc, "MSG-DOC-11")
        gap_marker = str(_setting(self._svc, "hidden_gap_marker"))
        rendered = _render_parent_ranges(
            parent_str, expanded, allowed_ranges, hidden_spans, table_regions, heads_before_parent, gap_marker
        )
        if not rendered:
            refuse(self._svc, "MSG-DOC-11")
        return rendered

    def grouped_search(
        self,
        query: str,
        principal: Principal,
        *,
        limit: int,
        query_vector: Sequence[float] | None = None,
        provider: EmbeddingProvider | None = None,
        tokenizer: Any | None = None,
        query_model_hash: str | None = None,
    ) -> list[ParentHit]:
        """Hybrid search. A vector (from ``provider`` or a ready ``query_vector``) is used only when the model
        that made it is proven to be the model that built the index: the index must have a stored hash, the
        caller must give one (``provider.model_hash`` or ``query_model_hash``) and both must be equal; else MSG-DOC-16.
        """
        if limit < 1:
            return []
        self._validate_doc_query_length(query, provider=provider, tokenizer=tokenizer)
        mode_key = str(_setting(self._svc, "meta_mode_key"))
        hash_key = str(_setting(self._svc, "meta_model_hash_key"))
        words_mode = str(self._svc.engine_setting("doc_ingest", "index_mode_words"))
        tokens_mode = str(self._svc.engine_setting("doc_ingest", "index_mode_tokens"))

        def caller_hash() -> str | None:
            raw = getattr(provider, "model_hash", None) if provider is not None else query_model_hash
            return str(raw) if raw is not None else None

        def check_model(mode: str | None, stored: str | None, given: str | None) -> None:
            if mode == words_mode:
                refuse(self._svc, "MSG-DOC-09")
            if mode == tokens_mode and (stored is None or given is None or stored != given):
                refuse(self._svc, "MSG-DOC-16")

        uses_vector = query_vector is not None or provider is not None
        if query_vector is None and provider is not None:
            for attempt in range(2):
                given_hash = caller_hash()
                with self._read_tx():
                    pre_mode = self._get_meta(mode_key)
                    pre_hash = self._get_meta(hash_key)
                check_model(pre_mode, pre_hash, given_hash)

                # Embed strictly outside any DB transaction so concurrent writers are never blocked.
                embedded_vec = provider.embed([query])[0]

                with self._read_tx():
                    cur_mode = self._get_meta(mode_key)
                    cur_hash = self._get_meta(hash_key)
                    if cur_mode != pre_mode or cur_hash != pre_hash or caller_hash() != given_hash:
                        pass  # Exit tx cleanly before retrying once or refusing.
                    else:
                        check_model(cur_mode, cur_hash, caller_hash())
                        return self._grouped_search_in_tx(
                            query, principal, limit=limit, query_vector=embedded_vec
                        )
                if attempt == 0:
                    continue
                refuse(self._svc, "MSG-DOC-16")

        with self._read_tx():
            self._require_current_table_layout()
            mode = self._get_meta(mode_key)
            stored_hash = self._get_meta(hash_key)
            if uses_vector:
                check_model(mode, stored_hash, caller_hash())
            return self._grouped_search_in_tx(
                query, principal, limit=limit, query_vector=query_vector
            )

    def _grouped_search_in_tx(
        self,
        query: str,
        principal: Principal,
        *,
        limit: int,
        query_vector: Sequence[float] | None,
    ) -> list[ParentHit]:
            self._require_current_table_layout()
            rows = self._conn.execute(
                f"SELECT id, piece_id, parent_id, doc_id, vector_blob, dim, "
                "allowed_roles, deny_roles, admin_only, own_allowed_roles, own_deny_roles, own_admin_only, "
                f"start_offset, end_offset FROM {self._vectors}"
            ).fetchall()
            allowed_rows: list[tuple[int, str, str, str, Any, int, int, int]] = []
            hidden_spans_by_parent: dict[str, list[tuple[int, int]]] = {}
            all_spans_by_parent: dict[str, list[tuple[int, int]]] = {}
            for (
                row_id,
                piece_id,
                parent_id,
                doc_id,
                vec_blob,
                dim,
                p_allowed,
                p_deny,
                p_admin,
                own_allowed,
                own_deny,
                own_admin,
                s_off,
                e_off,
            ) in rows:
                span = (int(s_off), int(e_off))
                all_spans_by_parent.setdefault(str(parent_id), []).append(span)
                if _piece_visible(principal, p_allowed, p_deny, p_admin, own_allowed, own_deny, own_admin):
                    allowed_rows.append((int(row_id), str(piece_id), str(parent_id), str(doc_id), vec_blob, int(dim), span[0], span[1]))
                else:
                    hidden_spans_by_parent.setdefault(str(parent_id), []).append(span)
            if not allowed_rows:
                return []

            allowed_by_id = {row_id: pid for row_id, pid, _par, _doc, _blob, _dim, _s, _e in allowed_rows}
            allowed_by_pid = {pid: (par_id, doc_id, s_off, e_off) for _rid, pid, par_id, doc_id, _blob, _dim, s_off, e_off in allowed_rows}

            rankings: list[list[str]] = []
            match = self._match_query(query)
            if match:
                kw_found = self._conn.execute(
                    f"SELECT v.piece_id FROM {self._vectors_fts} JOIN {self._vectors} v ON v.id = {self._vectors_fts}.rowid "
                    f"WHERE {self._vectors_fts} MATCH ? AND {self._vectors_fts}.rowid IN (SELECT value FROM json_each(?)) "
                    f"ORDER BY bm25({self._vectors_fts}), v.id",
                    (match, json.dumps(list(allowed_by_id))),
                ).fetchall()
                if kw_found:
                    rankings.append([str(r[0]) for r in kw_found])

            if query_vector is not None:
                import numpy as np

                q_vec = np.asarray(query_vector, dtype=np.float32)
                scored_vecs: list[tuple[str, float]] = []
                for _rid, pid, _par, _doc, vec_blob, dim, _s, _e in allowed_rows:
                    if dim <= 0 or dim != int(q_vec.shape[0]):
                        continue
                    v_arr = np.frombuffer(vec_blob, dtype=np.float32)
                    scored_vecs.append((pid, float(np.dot(q_vec, v_arr))))
                scored_vecs.sort(key=lambda item: -item[1])
                if scored_vecs:
                    rankings.append([pid for pid, _ in scored_vecs])

            if not rankings:
                return []

            fusion_k = int(self._svc.load().get("retrieval.fusion_k"))
            fused = rrf_fuse(rankings, k=fusion_k)

            grouped: dict[str, dict[str, Any]] = {}
            for piece_id, score in fused:
                pinfo = allowed_by_pid.get(piece_id)
                if pinfo is None:
                    continue
                parent_id, doc_id, s_off, e_off = pinfo
                if parent_id not in grouped:
                    grouped[parent_id] = {
                        "doc_id": doc_id,
                        "score": score,
                        "piece_ids": [],
                        "spans": [],
                    }
                grouped[parent_id]["piece_ids"].append(piece_id)
                grouped[parent_id]["spans"].append((s_off, e_off))

            selected: list[tuple[str, dict[str, Any], list[tuple[int, int]], list[tuple[int, int]]]] = []
            for pid, info in grouped.items():
                hid_spans = hidden_spans_by_parent.get(pid, [])
                ranges = _subtract_intervals(info["spans"], hid_spans) if hid_spans else _merge_intervals(info["spans"])
                if not ranges:
                    continue
                selected.append((pid, info, ranges, hid_spans))
                if len(selected) >= limit:
                    break
            if not selected:
                return []

            sel_pids = [pid for pid, _, _, _ in selected]
            placeholders = ", ".join("?" for _ in sel_pids)
            parent_meta_rows = self._conn.execute(
                f"SELECT p.parent_id, p.doc_id, s.source_path, p.section_label, p.text, p.table_regions "
                f"FROM {self._parents} p LEFT JOIN {self._sources} s ON s.doc_id = p.doc_id "
                f"WHERE parent_id IN ({placeholders})",
                sel_pids,
            ).fetchall()
            parent_meta = {
                str(parent): (str(doc), None if source is None else str(source), str(label), str(body),
                              *_decode_table_regions(str(regions)))
                for parent, doc, source, label, body, regions in parent_meta_rows
            }
            gap_marker = str(_setting(self._svc, "hidden_gap_marker"))

            hits: list[ParentHit] = []
            for pid, info, ranges, hid_spans in selected:
                doc_id, source_path, sec_label, p_text, table_regions, heads_before_parent = parent_meta[pid]
                hid_spans.extend(_uncovered_nonspace_spans(p_text, all_spans_by_parent.get(pid, [])))
                expanded = extend_ranges_to_rows(p_text, info["spans"], table_regions)
                ranges = _subtract_intervals(expanded, hid_spans)
                hit_text = _render_parent_ranges(
                    p_text, expanded, ranges, hid_spans, table_regions, heads_before_parent, gap_marker
                )
                if not hit_text:
                    continue
                hits.append(
                    ParentHit(
                        parent_id=pid,
                        doc_id=doc_id,
                        source_path=source_path,
                        section_label=sec_label,
                        score=float(info["score"]),
                        piece_ids=tuple(info["piece_ids"]),
                        text=hit_text,
                    )
                )
            return hits

    def _record_change_in_tx(self, doc_id: str, op: str, payload: dict[str, Any]) -> None:
        self._conn.execute(
            f"INSERT INTO {self._change_log} (doc_id, op, payload) VALUES (?, ?, ?)",
            (doc_id, op, json.dumps(payload)),
        )

    def current_change_seq(self) -> int:
        return self._max_change_seq()

    def _max_change_seq(self) -> int:
        row = self._conn.execute(f"SELECT COALESCE(MAX(seq), 0) FROM {self._change_log}").fetchone()
        return int(row[0]) if row else 0

    def mark_model_unavailable(self, doc_id: str, *, source_path: str, content_hash: str) -> None:
        notice_key = str(_setting(self._svc, "meta_notice_key"))
        with self._conn:
            self._conn.execute(
                f"INSERT OR REPLACE INTO {self._pending} (doc_id, source_path, content_hash, status) "
                "VALUES (?, ?, ?, ?)",
                (doc_id, source_path, content_hash, "MSG-DOC-03"),
            )
            self._set_meta(notice_key, "MSG-DOC-03")
            self._record_change_in_tx(
                doc_id,
                "upsert",
                {"source_path": source_path, "content_hash": content_hash},
            )

    def _delete_document_rows_in_tx(self, doc_id: str) -> None:
        rowids = self._conn.execute(
            f"SELECT id FROM {self._vectors} WHERE doc_id = ?", (doc_id,)
        ).fetchall()
        for (rid,) in rowids:
            self._conn.execute(f"DELETE FROM {self._vectors_fts} WHERE rowid = ?", (rid,))
        self._conn.execute(f"DELETE FROM {self._vectors} WHERE doc_id = ?", (doc_id,))
        self._conn.execute(f"DELETE FROM {self._parents} WHERE doc_id = ?", (doc_id,))
        self._conn.execute(f"DELETE FROM {self._sources} WHERE doc_id = ?", (doc_id,))
        self._conn.execute(f"DELETE FROM {self._pending} WHERE doc_id = ?", (doc_id,))

    def delete_document(self, doc_id: str) -> None:
        with self._conn:
            self._delete_document_rows_in_tx(doc_id)
            self._record_change_in_tx(doc_id, "delete", {})

    def _apply_acl_in_tx(
        self,
        doc_id: str,
        *,
        allowed_roles: Sequence[str],
        deny_roles: Sequence[str],
        admin_only: bool,
    ) -> None:
        a_json = json.dumps(list(allowed_roles))
        d_json = json.dumps(list(deny_roles))
        adm = int(admin_only)
        self._conn.execute(
            f"UPDATE {self._parents} SET allowed_roles = ?, deny_roles = ?, admin_only = ? WHERE doc_id = ?",
            (a_json, d_json, adm, doc_id),
        )
        self._conn.execute(
            f"UPDATE {self._vectors} SET allowed_roles = ?, deny_roles = ?, admin_only = ? WHERE doc_id = ?",
            (a_json, d_json, adm, doc_id),
        )

    def update_document_acl(
        self,
        doc_id: str,
        *,
        allowed_roles: Sequence[str],
        deny_roles: Sequence[str],
        admin_only: bool,
    ) -> None:
        with self._conn:
            self._apply_acl_in_tx(
                doc_id,
                allowed_roles=allowed_roles,
                deny_roles=deny_roles,
                admin_only=admin_only,
            )
            self._record_change_in_tx(
                doc_id,
                "acl",
                {
                    "allowed_roles": list(allowed_roles),
                    "deny_roles": list(deny_roles),
                    "admin_only": bool(admin_only),
                },
            )

    def reconcile_model_return(self, model_hash: str) -> str:
        with self._read_tx():
            mode = self._get_meta(str(_setting(self._svc, "meta_mode_key")))
            tokens_mode = str(self._svc.engine_setting("doc_ingest", "index_mode_tokens"))
            stored_hash = self._get_meta(str(_setting(self._svc, "meta_model_hash_key")))
        if mode == tokens_mode and stored_hash == model_hash:
            return str(_setting(self._svc, "mode_change_catchup"))
        return str(_setting(self._svc, "mode_change_reread"))

    def _copy_from_shadow_in_tx(self, shadow: DocIndex, *, start_seq: int = 0) -> None:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            newer_changes = self._conn.execute(
                f"SELECT doc_id, op, payload FROM {self._change_log} WHERE seq > ? ORDER BY seq ASC",
                (start_seq,),
            ).fetchall()
            for tbl in (self._parents, self._vectors, self._vectors_fts, self._meta, self._pending, self._sources):
                self._conn.execute(f"DELETE FROM {tbl}")
            for tbl in (self._parents, self._vectors, self._meta, self._pending, self._sources):
                rows = shadow._conn.execute(f"SELECT * FROM {tbl}").fetchall()
                if rows:
                    placeholders = ", ".join("?" for _ in rows[0])
                    self._conn.executemany(f"INSERT INTO {tbl} VALUES ({placeholders})", rows)
            fts_rows = shadow._conn.execute(f"SELECT rowid, search_text FROM {self._vectors_fts}").fetchall()
            if fts_rows:
                self._conn.executemany(
                    f"INSERT INTO {self._vectors_fts} (rowid, search_text) VALUES (?, ?)", fts_rows
                )
            for doc_id, op, raw_payload in newer_changes:
                payload = json.loads(raw_payload)
                if op == "delete":
                    self._delete_document_rows_in_tx(str(doc_id))
                elif op == "acl":
                    self._apply_acl_in_tx(
                        str(doc_id),
                        allowed_roles=payload.get("allowed_roles", ()),
                        deny_roles=payload.get("deny_roles", ()),
                        admin_only=bool(payload.get("admin_only", False)),
                    )
                elif op == "upsert":
                    self._delete_document_rows_in_tx(str(doc_id))
                    self._conn.execute(
                        f"INSERT OR REPLACE INTO {self._pending} (doc_id, source_path, content_hash, status) "
                        "VALUES (?, ?, ?, ?)",
                        (
                            str(doc_id),
                            str(payload.get("source_path", "")),
                            str(payload.get("content_hash", "")),
                            "MSG-DOC-03",
                        ),
                    )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def rebuild_index_atomic(
        self,
        items: Sequence[tuple[CutResult, Sequence[Sequence[float]] | None, str, str]],
        *,
        config: EngineConfig,
        start_seq: int,
        model_hash: str | None = None,
        before_swap_hook: Callable[[], None] | None = None,
    ) -> None:
        """Build complete new index in a shadow DB and copy into live DB in ONE write transaction."""
        start_seq = int(start_seq)
        for cut, _vecs, _src_path, _c_hash in items:
            if not isinstance(cut, CutResult) or not cut.gated_sha256:
                refuse(self._svc, "MSG-DOC-12", reason=str(self._svc.engine_setting("doc_ingest", "missing_gate_reason")))
        tmp_path: Path | None = None
        if self._db_path != ":memory:":
            target = Path(self._db_path)
            fd, tmp_name = tempfile.mkstemp(prefix=".idx_", suffix=".tmp", dir=str(target.parent))
            os.close(fd)
            tmp_path = Path(tmp_name)
            shadow = DocIndex(tmp_path, svc=self._svc)
        else:
            shadow = DocIndex(":memory:", svc=self._svc)

        try:
            for cut, vecs, src_path, c_hash in items:
                shadow.add_passages_and_pieces(
                    cut,
                    vectors=vecs,
                    model_hash=model_hash,
                    config=config,
                    source_path=src_path,
                    content_hash=c_hash,
                )
            if before_swap_hook is not None:
                before_swap_hook()
            self._copy_from_shadow_in_tx(shadow, start_seq=start_seq)
        finally:
            try:
                shadow.close()
            except Exception:
                pass
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink()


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
