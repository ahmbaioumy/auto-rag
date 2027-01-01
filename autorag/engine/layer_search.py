"""A short list from a large layer: figures, stored values, example questions and document passages for one conversation.

The search only ranks. It never chooses, never answers and never says that nothing fits: that is the AI's work. It reads
the turns as typed (no word list, no rule about what was asked). An entry the user may not see is taken out BEFORE
anything is ranked, so it changes no order and no count. What does not fit into the list is counted, never hidden.

Reused: rank fusion, digit normalisation and document passages (doc_index), the embedding provider of the app
(embedding_adapter, any object with `embed`), FTS5 words and meaning over cards as in the bench's `Search`.

Ways: "words" (whole words and groups of three letters, for typing mistakes), "meaning" (vectors), "joined" (both, by
rank). The newest turn, the one before it and all older turns together are searched apart and their lists are taken in
turn, the newest first.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any, Callable, Iterable, Mapping, Sequence

import yaml

from autorag.engine.doc_index import rrf_fuse
from autorag.engine.doc_ingest import DocRefusal
from autorag.engine.sensitive import normalize_digits

FIGURE, VALUE, EXAMPLE, PASSAGE = "figure", "value", "example", "passage"
WORDS, MEANING, JOINED = "words", "meaning", "joined"
WAYS = (WORDS, MEANING, JOINED)
_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class Entry:
    """One thing of the layer. `texts`: what is searched, the shown name or value first. `needs`: everything the user
    must be allowed to see to get this entry (tables and columns); an entry that names nothing is closed."""

    kind: str
    ident: str
    source: str
    texts: tuple[str, ...]
    needs: tuple[str, ...]
    table: str = ""
    column: str = ""


@dataclass(frozen=True)
class Hit:
    kind: str
    ident: str
    source: str
    text: str
    table: str = ""
    column: str = ""


@dataclass(frozen=True)
class Result:
    hits: tuple[Hit, ...]  # per kind, best first
    left_out: Mapping[str, int]  # per kind: entries this user may see that are not in the list
    way: str
    generation: Any

    def of(self, kind: str) -> list[Hit]:
        return [h for h in self.hits if h.kind == kind]


@cache
def entries() -> dict[str, dict[str, Any]]:
    """The settings with their name, default, recommended value, range and topic."""
    path = files("autorag").joinpath("engine", "layer_search.proposal.yaml")
    return dict(yaml.safe_load(path.read_text(encoding="utf-8")))


def _checked(name: str, value: Any) -> Any:
    entry = entries().get(name)
    if entry is None:
        raise ValueError(name)
    allowed = entry["range"]
    if isinstance(entry["default"], str):
        ok = value in allowed
    else:
        ok = type(value) is int and allowed[0] <= value <= allowed[-1]
    if not ok:
        raise ValueError(name)
    return value


def _words(text: str) -> list[str]:
    return _WORD.findall(normalize_digits(str(text)).casefold())


def _padded(text: str) -> str:
    """Words between single spaces, so that the first and last letters of a word make groups of their own."""
    return f" {' '.join(_words(text))} "


def _groups(word: str) -> Iterable[str]:
    """The groups of three letters of one word: what the FTS5 trigram index holds."""
    padded = f" {word} "
    return (padded[at:at + 3] for at in range(len(padded) - 2))


class _Prepared:
    """One generation: the entries and their vectors. The word indexes are made per set of visible entries."""

    def __init__(self, generation: Any, layer: Sequence[Entry], vectors: dict[str, Any], owner: "Layer") -> None:
        self.generation, self.entries, self.vectors = generation, tuple(layer), vectors
        self.indexes: dict[bytes, sqlite3.Connection] = {}
        self.matrix, self.owners = None, None
        if owner.embed and self.entries:
            import numpy as np

            cards = [owner.pieces(". ".join(t for t in e.texts if t)) for e in self.entries]
            owner.learn(vectors, [piece for card in cards for piece in card])
            self.matrix = np.asarray([vectors[p] for card in cards for p in card], dtype=np.float32)
            self.owners = np.asarray([at for at, card in enumerate(cards) for _ in card])
            self.vectors = {p: vectors[p] for card in cards for p in card}  # those of texts that are gone are dropped


class Layer:
    """The search over the layer of the published generation.

    `current()` names the published generation and `load(generation)` gives its entries; both are asked on every search,
    so a new generation is used at once. `embed`: the embedding provider (`embed(texts)`) or such a function; None =
    words only."""

    def __init__(self, load: Callable[[Any], Sequence[Entry]], current: Callable[[], Any], *, embed: Any = None,
                 settings: Mapping[str, Any] | None = None) -> None:
        self.load, self.current = load, current
        self.provider = embed
        self.embed = getattr(embed, "embed", embed)
        self.settings = {name: entry["default"] for name, entry in entries().items()}
        for name, value in (settings or {}).items():
            self.settings[name] = _checked(name, value)
        self._ready: _Prepared | None = None
        self._lock = threading.RLock()  # one search at a time: the indexes and vectors are shared
        self._asked: dict[str, Any] = {}  # vectors of turns already searched, the last used last (memory only)

    # ---- preparing ----------------------------------------------------------------------------------------------------
    def pieces(self, text: str) -> list[str]:
        """The text, cut into parts the meaning model can read whole (it refuses longer ones)."""
        limit = getattr(self.provider, "max_seq_length", None)
        count = getattr(self.provider, "count_query_tokens", None)
        if not text.strip():
            return []
        if limit is None or count is None or len(text) < 2 or count(text) <= limit:
            return [text]
        middle = len(text) // 2
        cut = text.rfind(" ", 1, middle + 1)
        cut = cut if cut > 0 else middle
        return [*self.pieces(text[:cut]), *self.pieces(text[cut:])]

    def learn(self, known: dict[str, Any], texts: Sequence[str]) -> None:
        new = [t for t in dict.fromkeys(texts) if t not in known]
        size = self.settings["embed_batch"]
        for at in range(0, len(new), size):
            known.update(zip(new[at:at + size], self.embed(new[at:at + size])))

    def _prepared(self) -> _Prepared:
        generation = self.current()
        if self._ready is None or self._ready.generation != generation:
            old = self._ready
            layer = self.load(generation)
            known = dict(old.vectors) if old else {}
            ready = _Prepared(generation, layer, known, self)
            for index in (old.indexes.values() if old else ()):
                index.close()
            self._ready = ready
        return self._ready

    def prepare(self) -> Any:
        """Reads the published generation now (otherwise the first search does); returns its name."""
        with self._lock:
            return self._prepared().generation

    def _index(self, ready: _Prepared, visible: Sequence[int]) -> sqlite3.Connection:
        """Word and letter-group indexes over the visible entries only, one pair of tables per kind."""
        key = ",".join(map(str, visible)).encode("ascii")
        found = ready.indexes.pop(key, None)
        if found is None:
            found = sqlite3.connect(":memory:", check_same_thread=False)
            tokenizer = self.settings["word_tokenizer"]
            kinds: dict[str, list[int]] = {}
            for at in visible:
                kinds.setdefault(ready.entries[at].kind, []).append(at)
            for kind, rows in kinds.items():
                if kind not in (FIGURE, VALUE, EXAMPLE):
                    raise ValueError(kind)
                found.execute(f"CREATE VIRTUAL TABLE words_{kind} USING fts5(body, tokenize = '{tokenizer}')")
                found.execute(f"CREATE VIRTUAL TABLE letters_{kind} USING fts5(body, tokenize = 'trigram')")
                found.executemany(f"INSERT INTO words_{kind} (rowid, body) VALUES (?, ?)",
                                  [(at, normalize_digits(" ".join(ready.entries[at].texts))) for at in rows])
                found.executemany(f"INSERT INTO letters_{kind} (rowid, body) VALUES (?, ?)",
                                  [(at, "".join(map(_padded, ready.entries[at].texts))) for at in rows])
            while len(ready.indexes) >= self.settings["prepared_rights"]:
                ready.indexes.pop(next(iter(ready.indexes))).close()
        ready.indexes[key] = found  # the last used stands last
        return found

    # ---- searching ----------------------------------------------------------------------------------------------------
    def _rank(self, ready: _Prepared, index: sqlite3.Connection, kind: str, rows: Sequence[int], query: str,
              way: str, scores: Any) -> list[int]:
        """The visible entries of one kind for one query text, best first; those that match nothing are missing."""
        rankings: list[list[int]] = []
        if way != MEANING:
            words = list(dict.fromkeys(_words(query)))
            for table, terms in ((f"words_{kind}", words),
                                 (f"letters_{kind}", list(dict.fromkeys(g for w in words for g in _groups(w))))):
                if terms:
                    match = " OR ".join(f'"{t}"' for t in terms)
                    rankings.append([r[0] for r in index.execute(
                        f"SELECT rowid FROM {table} WHERE {table} MATCH ? ORDER BY bm25({table}), rowid", (match,))])
        k = self.settings["rank_k"]
        by_words = [i for i, _ in rrf_fuse(rankings, k=k)]
        if scores is None:
            return by_words
        by_meaning = sorted(rows, key=lambda at: -scores[at])
        if way == MEANING:
            return by_meaning
        return [i for i, _ in rrf_fuse([by_words, by_meaning], k=k)]

    def _scores(self, ready: _Prepared, turns: Sequence[str]) -> Any:
        """Closeness of every entry to these turns: its best piece against the best piece of any of them. Each turn is
        read on its own, so one seen before is not read again."""
        pieces = [p for turn in turns for p in self.pieces(turn)]
        if not pieces or ready.matrix is None:
            return None
        import numpy as np

        self.learn(self._asked, pieces)
        for piece in pieces:
            self._asked[piece] = self._asked.pop(piece)
        asked = np.asarray([self._asked[p] for p in pieces], dtype=np.float32)
        while len(self._asked) > self.settings["remembered_texts"]:
            del self._asked[next(iter(self._asked))]
        close = (ready.matrix @ asked.T).max(axis=1)
        best = np.full(len(ready.entries), -np.inf, dtype=np.float32)
        np.maximum.at(best, ready.owners, close)
        return best

    def _turned(self, lists: Sequence[Sequence[Any]]) -> list[Any]:
        """The lists taken in turn; the first (the newest question) has `newest_turn_places` places in each round."""
        places = [self.settings["newest_turn_places"] if at == 0 else 1 for at in range(len(lists))]
        out: dict[Any, None] = {}
        done = [0] * len(lists)
        while any(done[at] < len(items) for at, items in enumerate(lists)):
            for at, items in enumerate(lists):
                out.update(dict.fromkeys(items[done[at]:done[at] + places[at]]))
                done[at] += places[at]
        return list(out)

    def search(self, turns: Sequence[str], allowed: Callable[[Sequence[str]], bool], **asked: Any) -> Result:
        """The list for a conversation; see `_search`. Safe to call from several requests."""
        with self._lock:
            return self._search(turns, allowed, **asked)

    def _search(self, turns: Sequence[str], allowed: Callable[[Sequence[str]], bool], *, way: str | None = None,
               limit: int | None = None, keep: Sequence[str] = (), documents: Sequence[Any] | None = None) -> Result:
        """The list for a conversation.

        turns: every user turn as typed, the newest last. allowed(needs): the user's rights, asked on every search.
        limit: places per kind (the AI may ask again with more). keep: ids of the figures and values offered in the
        last answer; they stay, before the others. documents: (DocIndex, Principal) and, when the index holds vectors, its embedding provider."""
        length = _checked("list_length", self.settings["list_length"] if limit is None else limit)
        chosen = self.settings["way"] if way is None else _checked("way", way)
        if self.embed is None:
            if way in (MEANING, JOINED):
                raise ValueError(way)
            chosen = WORDS
        ready = self._prepared()
        visible = [at for at, e in enumerate(ready.entries) if e.needs and allowed(e.needs)]
        index = self._index(ready, visible)
        turns = [str(t) for t in turns]
        older = turns[:-1]
        groups = [g for g in (turns[-1:], older[-1:], older[:-1]) if any(t.strip() for t in g)]
        queries = ["\n".join(g) for g in groups]
        scores = [None if chosen == WORDS else self._scores(ready, g) for g in groups]
        hits: list[Hit] = []
        left: dict[str, int] = {}
        for kind in (FIGURE, VALUE, EXAMPLE):
            rows = [at for at in visible if ready.entries[at].kind == kind]
            if not rows:
                continue
            ranked = self._turned([self._rank(ready, index, kind, rows, q, chosen, s) for q, s in zip(queries, scores)])
            kept = [at for at in rows if ready.entries[at].ident in keep]
            full = list(dict.fromkeys([*kept, *ranked, *rows]))  # what matches nothing follows in the layer's order
            shown = full[:max(length, len(kept))]
            left[kind] = len(rows) - len(shown)
            for at in shown:
                e = ready.entries[at]
                hits.append(Hit(kind, e.ident, e.source, e.texts[0] if e.texts else "", e.table, e.column))
        if documents is not None:
            found = self._passages(groups, *documents)
            if found:
                hits += found[:length]
                left[PASSAGE] = len(found) - len(found[:length])
        return Result(tuple(hits), left, chosen, ready.generation)

    def _passages(self, groups: Sequence[Sequence[str]], index: Any, principal: Any, provider: Any = None) -> list[Hit]:
        """Document passages through the document index, which holds their rights and their own word search. Every
        turn is asked apart, and one too long for the index in parts, so that nothing of a long chat is cut off."""
        had: dict[str, Any] = {}

        def ask(text: str) -> list[list[str]]:
            try:
                found = index.grouped_search(text, principal, limit=self.settings["passage_pool"], provider=provider)
            except DocRefusal as why:
                if why.message_id != "MSG-DOC-13" or len(text) < 2:  # the query is longer than a passage
                    raise
                middle = len(text) // 2
                cut = text.rfind(" ", 1, middle + 1)
                cut = cut if cut > 0 else middle
                return [*ask(text[:cut]), *ask(text[cut:])]
            had.update({p.parent_id: p for p in found})
            return [[p.parent_id for p in found]]

        lists = []
        for group in groups:
            ranked = [r for turn in group if turn.strip() for r in ask(turn)]
            lists.append([i for i, _ in rrf_fuse(ranked, k=self.settings["rank_k"])])
        return [Hit(PASSAGE, i, had[i].doc_id, had[i].text) for i in self._turned(lists)]
