"""G4 text and identifier paths: permission first, then mask, then an in-memory SQLite FTS5 index of the permitted passages only."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, replace
from typing import Collection, Sequence

from autorag.engine import policy_gate as pg


@dataclass(frozen=True)
class Passage:
    passage_id: str
    resource: str  # ACL path: folder/document
    text: str


def _permitted(passages: Sequence[Passage], gate: pg.PolicyGate, principal_id: str, hidden_names: Collection[str]) -> list[Passage]:
    allowed = set(gate.permitted(principal_id, [p.resource for p in passages], surface=pg.Surface.INDEX))
    # G5 SEAM: masking. Cleaning text afterwards is not enough (hidden column VALUES); replace with the shared G5 function.
    return [replace(p, text=gate.mask_output(p.text, hidden_names=hidden_names)) for p in passages if p.resource in allowed]


def lookup(identifiers: Collection[str], passages: Sequence[Passage], gate: pg.PolicyGate, principal_id: str, *,
           hidden_names: Collection[str] = ()) -> list[Passage]:
    wanted = {i.casefold() for i in identifiers}
    return [p for p in _permitted(passages, gate, principal_id, hidden_names) if p.passage_id.casefold() in wanted]


def search(question: str, passages: Sequence[Passage], gate: pg.PolicyGate, principal_id: str, *, ignore_words: Collection[str],
           limit: int, hidden_names: Collection[str] = ()) -> list[Passage]:
    ignored = {w.casefold() for w in ignore_words}
    terms = [t for t in re.findall(r"\w+", question) if t.casefold() not in ignored]
    visible = _permitted(passages, gate, principal_id, hidden_names)
    if not terms or not visible:
        return []
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE passages USING fts5(body)")
        conn.executemany("INSERT INTO passages(rowid, body) VALUES (?, ?)", [(n, p.text) for n, p in enumerate(visible)])
        query = " OR ".join(f'"{t}"' for t in terms)
        hits = conn.execute("SELECT rowid FROM passages WHERE passages MATCH ? ORDER BY rank, rowid LIMIT ?", (query, limit))
        return [visible[n] for (n,) in hits]
    finally:
        conn.close()
