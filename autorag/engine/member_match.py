"""Card M4: different spellings of one member across a pair of columns already known to hold the same thing.

- Two values match automatically only when their keys differ by case or ordinary spaces and each key occurs exactly once
  on BOTH sides, after the caller confirms the link between the columns.
- Everything else is a proposal for the admin (shown once, id = HMAC); code never pairs columns by value overlap.
- An admin confirmation is stored as an admin item holding only HMAC-SHA256 digests of the two raw values (key passed in,
  from the install vault); undo is a later admin item that supersedes it.
- Matching is worked out again on every answer from the member lists read live for this user, so a new member that makes a
  name ambiguous is refused at once (MSG-MEM-01), and an admin match whose raw value is gone is unusable, never skipped.
Values live only in memory; `audit_summary` gives counts only. Pure code: no SQL, no store access.
"""

from __future__ import annotations

import hashlib
import hmac
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

KIND_MATCH, KIND_UNDO, OWNER_ADMIN = "member_match", "member_match_undo", "admin"
PROPOSAL_NOT_UNIQUE, PROPOSAL_CODE_NAME, PROPOSAL_GLOSSARY, PROPOSAL_LINK_UNCONFIRMED = "not_unique", "code_name", "glossary", "link_unconfirmed"
PROPOSAL_DIFFERENT_NAME = "different_name"
LINK_CONFIRMATION_QUESTION = "MSG-MEM-LINK-01"
FOUND, NOT_FOUND, AMBIGUOUS, UNUSABLE = "found", "not_found", "ambiguous", "unusable"
REFUSAL_KEY = "MSG-MEM-01"
_SEP = "\x1f"
_ENCODING = "utf-8"


def normalise(value: str) -> str:
    """Matching key for capitalization and ordinary-space differences only."""
    return "".join(value.lower().split(" "))


def _proposal_key(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    return "".join(ch for ch in text if not (ch.isspace() or unicodedata.category(ch)[0] == "P"
                                             or unicodedata.category(ch) == "Cf"))


def _mac(key: bytes, *parts: str) -> str:
    if not isinstance(key, bytes) or not key:
        raise ValueError(REFUSAL_KEY)
    return hmac.new(key, _SEP.join(parts).encode(_ENCODING), hashlib.sha256).hexdigest()


def value_hmac(key: bytes, column: str, raw: str) -> str:
    """Digest of one raw value, bound to its `table.column` so equal text in two columns gives two digests."""
    return _mac(key, column, raw)


@dataclass(frozen=True)
class Proposal:
    kind: str
    columns: tuple[str, str]
    left: tuple[str, ...]
    right: tuple[str, ...]
    pid: str
    question_id: str | None = None
    equal_count: int = 0
    examples: tuple[tuple[str, str], ...] = ()


def _proposal(key: bytes, kind: str, columns: tuple[str, str], left: Iterable[str], right: Iterable[str], *,
              question_id: str | None = None, equal_count: int = 0,
              examples: Iterable[tuple[str, str]] = ()) -> Proposal:
    left_t, right_t = tuple(sorted(left)), tuple(sorted(right))
    return Proposal(kind, columns, left_t, right_t, _mac(key, kind, *columns, *left_t, _SEP, *right_t),
                    question_id, equal_count, tuple(examples))


def pair_proposals(key: bytes, columns: tuple[str, str], pairs: Iterable[tuple[str, str]], kind: str) -> list[Proposal]:
    """(b) code-name pairs from one row of a dimension table, or (c) glossary pairs from a document; equal keys need no proposal."""
    return [_proposal(key, kind, columns, (a,), (b,)) for a, b in pairs if normalise(a) != normalise(b)]


def fresh(proposals: Iterable[Proposal], seen: Iterable[str]) -> list[Proposal]:
    """Each proposal is shown once: drop the ids the admin has already seen."""
    done = set(seen)
    return [p for p in proposals if p.pid not in done]


def admin_match_item(key: bytes, columns: tuple[str, str], left_raw: str, right_raw: str, edit_id: str,
                     effective_from: str) -> dict[str, Any]:
    """Content of the admin item for "these two spellings are the same": digests only, never the values.
    `effective_from` is an ISO timestamp; a later one wins."""
    left_h, right_h = value_hmac(key, columns[0], left_raw), value_hmac(key, columns[1], right_raw)
    return {"kind": KIND_MATCH, "id": _mac(key, KIND_MATCH, *columns, left_h, right_h), "columns": list(columns),
            "left_hmac": left_h, "right_hmac": right_h, "source": {"kind": OWNER_ADMIN, "edit_id": edit_id},
            "effective_from": effective_from, "owner": OWNER_ADMIN}


def undo_item(key: bytes, match: Mapping[str, Any], edit_id: str, effective_from: str) -> dict[str, Any]:
    """A later admin item that supersedes one match."""
    return {"kind": KIND_UNDO, "id": _mac(key, KIND_UNDO, str(match["id"]), edit_id), "supersedes": match["id"],
            "source": {"kind": OWNER_ADMIN, "edit_id": edit_id}, "effective_from": effective_from, "owner": OWNER_ADMIN}


def active_matches(items: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Admin matches still in force: per match id the latest admin item (by effective_from, then list order) wins."""
    state: dict[str, Mapping[str, Any] | None] = {}
    for item in sorted((i for i in items if i.get("owner") == OWNER_ADMIN), key=lambda i: str(i.get("effective_from"))):
        if item.get("kind") == KIND_MATCH:
            state[str(item["id"])] = item
        elif item.get("kind") == KIND_UNDO:
            state[str(item["supersedes"])] = None
    return [m for m in state.values() if m is not None]


@dataclass(frozen=True)
class Resolution:
    columns: tuple[str, str]
    keys: tuple[Mapping[str, frozenset[str]], Mapping[str, frozenset[str]]]
    component: Mapping[tuple[int, str], int]
    blocked: frozenset[tuple[int, str]]
    auto: int
    admin: int
    unusable: tuple[str, ...]
    proposals: tuple[Proposal, ...]
    unmatched_left: tuple[str, ...] = ()
    unmatched_right: tuple[str, ...] = ()


@dataclass(frozen=True)
class Lookup:
    status: str
    values: Mapping[str, tuple[str, ...]]
    columns: tuple[str, ...] = ()
    proposal: Proposal | None = None


def resolve(key: bytes, columns: tuple[str, str], left_values: Iterable[str | None], right_values: Iterable[str | None],
            admin_items: Sequence[Mapping[str, Any]] = (), *, link_confirmed: bool = False,
            max_proposals: int, max_question_examples: int) -> Resolution:
    """Matches between the two columns for this answer: automatic ones (unique on both sides) plus admin matches in force."""
    if (type(max_proposals) is not int or max_proposals < 0 or
            type(max_question_examples) is not int or max_question_examples < 0):
        raise ValueError(REFUSAL_KEY)
    sides = (frozenset(v for v in left_values if v is not None), frozenset(v for v in right_values if v is not None))
    keys: tuple[dict[str, set[str]], dict[str, set[str]]] = ({}, {})
    for s, raws in enumerate(sides):
        for raw in raws:
            if normalise(raw):
                keys[s].setdefault(normalise(raw), set()).add(raw)
    parent = {(s, raw): (s, raw) for s, raws in enumerate(sides) for raw in raws}

    def find(node: tuple[int, str]) -> tuple[int, str]:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def join(a: tuple[int, str], b: tuple[int, str]) -> None:
        parent[find(a)] = find(b)

    auto = 0
    proposals: list[Proposal] = []
    if not link_confirmed and max_proposals:
        equal_keys = sorted(set(keys[0]) & set(keys[1]))
        examples = tuple((min(keys[0][k]), min(keys[1][k])) for k in equal_keys[:max_question_examples])
        proposals.append(_proposal(key, PROPOSAL_LINK_UNCONFIRMED, columns,
                                   (left for left, _ in examples), (right for _, right in examples),
                                   question_id=LINK_CONFIRMATION_QUESTION, equal_count=len(equal_keys), examples=examples))
    right_by_proposal_key: dict[str, list[str]] = {}
    for raw in sides[1]:
        right_by_proposal_key.setdefault(_proposal_key(raw), []).append(raw)
    if link_confirmed:
        for left in sorted(sides[0]):
            fuzzy_key = _proposal_key(left)
            for right in sorted(right_by_proposal_key.get(fuzzy_key, ())):
                if normalise(left) != normalise(right) and len(proposals) < max_proposals:
                    proposals.append(_proposal(key, PROPOSAL_DIFFERENT_NAME, columns, (left,), (right,)))
    for k in sorted(set(keys[0]) & set(keys[1])):
        if link_confirmed and len(keys[0][k]) == 1 and len(keys[1][k]) == 1:
            join((0, next(iter(keys[0][k]))), (1, next(iter(keys[1][k]))))
            auto += 1
    digests = [{value_hmac(key, columns[s], raw): raw for raw in sides[s]} for s in (0, 1)]
    admin, unusable, blocked = 0, [], set()
    for item in active_matches(admin_items):
        cols = tuple(item.get("columns") or ())
        hashes = (item.get("left_hmac"), item.get("right_hmac"))
        if cols == columns[::-1]:
            hashes = hashes[::-1]
        elif cols != columns:
            continue
        found = [digests[s].get(str(hashes[s])) for s in (0, 1)]
        if None in found:
            unusable.append(str(item["id"]))
            blocked |= {(s, raw) for s, raw in enumerate(found) if raw is not None}
            continue
        join((0, found[0]), (1, found[1]))
        admin += 1
    roots: dict[tuple[int, str], int] = {}
    component = {node: roots.setdefault(find(node), len(roots)) for node in sorted(parent)}
    proposals = [p for p in proposals if not p.left or not p.right or not all(
        component[(0, left)] == component[(1, right)] for left in p.left for right in p.right
        if (0, left) in component and (1, right) in component
    )]
    for k in sorted(set(keys[0]) | set(keys[1])):
        left, right = keys[0].get(k, set()), keys[1].get(k, set())
        nodes = [(0, r) for r in left] + [(1, r) for r in right]
        if link_confirmed and (len(left) > 1 or len(right) > 1) and len({component[n] for n in nodes}) > 1:
            if len(proposals) < max_proposals:
                proposals.append(_proposal(key, PROPOSAL_NOT_UNIQUE, columns, left, right))
    frozen = tuple({k: frozenset(v) for k, v in side.items()} for side in keys)
    left_components = {component[(0, v)] for v in sides[0]}
    right_components = {component[(1, v)] for v in sides[1]}
    unmatched_left = tuple(sorted(v for v in sides[0] if component[(0, v)] not in right_components))
    unmatched_right = tuple(sorted(v for v in sides[1] if component[(1, v)] not in left_components))
    return Resolution(columns, frozen, component, frozenset(blocked), auto, admin, tuple(unusable), tuple(proposals),
                      unmatched_left, unmatched_right)  # type: ignore[arg-type]


def lookup(res: Resolution, text: str) -> Lookup:
    """Raw spellings of the member named in the question, per column, for a `col IN (...)` filter; refused when ambiguous."""
    k = normalise(text)
    nodes = [(s, raw) for s in (0, 1) for raw in sorted(res.keys[s].get(k, ()))] if k else []
    if not nodes:
        return Lookup(NOT_FOUND, {})
    groups = {res.component[n] for n in nodes}
    if len(groups) > 1:
        cols = tuple(res.columns[s] for s in (0, 1) if res.keys[s].get(k))
        proposal = next((p for p in res.proposals if set(p.left) | set(p.right) >= {raw for _, raw in nodes}), None)
        return Lookup(AMBIGUOUS, {}, cols, proposal)
    group = groups.pop()
    members = [n for n, g in res.component.items() if g == group]
    if any(n in res.blocked for n in members):
        return Lookup(UNUSABLE, {}, res.columns)
    return Lookup(FOUND, {res.columns[s]: tuple(sorted(raw for side, raw in members if side == s)) for s in (0, 1)})


def shown_names(res: Resolution, side: int) -> tuple[dict[str, str], bool]:
    """Raw spelling -> shown name for one side, for grouping two figures over a shared dimension (shown name: the smallest
    spelling on the second column, else on the first). The flag is True when any name is ambiguous: the caller must refuse."""
    ambiguous = bool(res.blocked) or any(len({res.component[(s, raw)] for raw in raws}) > 1
                                         for s in (0, 1) for raws in res.keys[s].values())
    by_group: dict[int, list[tuple[int, str]]] = {}
    for node, group in res.component.items():
        by_group.setdefault(group, []).append(node)
    out: dict[str, str] = {}
    for nodes in by_group.values():
        if {s for s, _ in nodes} == {0, 1}:
            shown = min(raw for s, raw in nodes if s == 1)
            out.update({raw: shown for s, raw in nodes if s == side})
    return out, ambiguous


def audit_summary(res: Resolution) -> dict[str, int]:
    """Counts only: no value, key or digest of a value goes to the audit or the logs."""
    return {"auto": res.auto, "admin": res.admin, "unusable": len(res.unusable), "proposals": len(res.proposals),
            "unmatched_left": len(res.unmatched_left), "unmatched_right": len(res.unmatched_right)}
