"""The same list twice (two databases, a file beside a table, a second load): noticed before anything is added.

Two lists of a topic are compared line by line over the public fields they share. A database's own record number is left
out, because a second load numbers the lines anew. Lists that only hold alike figures share no whole lines."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

_MOST_LINES = 2_000_000  # longer lists are not compared (bound of memory)
_EXAMPLES = 3
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class Copy:
    first: str  # table id of the larger list
    second: str  # table id of the list that holds its lines again
    shared: int
    lines: int  # of the smaller list
    only_second: int  # lines of the second list that are not in the first
    examples: tuple[str, ...]


def _written(value: Any) -> str | None:
    """One value however the source writes it: 5 and 5.00, a day with or without 00:00."""
    if value is None:
        return None
    text = str(value).strip()
    if _NUMBER.fullmatch(text) and not (len(text) > 1 and text[0] == "0" and text[1] != "."):
        return format(Decimal(text).normalize(), "f")
    return re.sub(r"[ T]00:00:00$", "", text)


def _lines(facts: Any, table_id: str, columns: list[str]) -> Counter | None:
    found = facts.tuples(table_id, columns, _MOST_LINES)
    return None if found is None else Counter(tuple(map(_written, row)) for row in found)


def _each_differs(lines: Counter, place: int) -> bool:
    return len({row[place] for row in lines}) == sum(lines.values())


def _only(lines: Counter, places: list[int]) -> Counter:
    result: Counter = Counter()
    for row, count in lines.items():
        result[tuple(row[i] for i in places)] += count
    return result


def _found(left: Counter, right: Counter, places: list[int]) -> float:
    """The share of the smaller list's lines that stand in the other one, by these fields."""
    a, b = _only(left, places), _only(right, places)
    return sum((a & b).values()) / min(sum(a.values()), sum(b.values()))


def same_data(topic: Any, facts: Any, share: float) -> tuple[Copy, ...]:
    """Pairs of which the smaller list holds at least `share` of its lines in the larger one."""
    if not hasattr(facts, "tuples"):
        return ()
    result, members, taken = [], sorted(topic.members, key=lambda m: (m.name, m.id)), set()
    for number, one in enumerate(members):
        for other in members[number + 1:]:
            if one.id in taken or other.id in taken:
                continue
            common = []
            for canonical in topic.canonicals:
                a, b = canonical.members.get(one.id), canonical.members.get(other.id)
                if a is None or b is None or canonical.private or "public" != a.privacy or "public" != b.privacy:
                    continue
                common.append((canonical.name, a.resource.id, b.resource.id, {a.type.kind, b.type.kind} == {"int"}))
            if len(common) < 2:
                continue
            left = _lines(facts, one.id, [a for _n, a, _b, _int in common])
            right = _lines(facts, other.id, [b for _n, _a, b, _int in common])
            if not left or not right:
                continue
            # a second load may number its lines anew: a whole number that differs on every line of both lists is then left
            # out, one field at a time, and only when the lines are not found again with it
            kept = list(range(len(common)))
            numbers = [i for i, column in enumerate(common)
                       if column[3] and _each_differs(left, i) and _each_differs(right, i)]
            trials = [kept] + [[j for j in kept if j != i] for i in numbers if len(common) > 2]
            kept = max(trials, key=lambda places: (_found(left, right, places) >= share, len(places),
                                                   _found(left, right, places)))
            left, right = _only(left, kept), _only(right, kept)
            common = [common[i][:3] for i in kept]
            first, second = one, other
            if sum(left.values()) < sum(right.values()):  # the second is the smaller list: the one left out
                first, second, left, right = other, one, right, left
                common = [(name, b, a) for name, a, b in common]
            both = left & right
            matched, lines = sum(both.values()), min(sum(left.values()), sum(right.values()))
            if matched < lines * share:
                continue
            examples = tuple(", ".join(f"{name}: {value}" for (name, _a, _b), value in zip(common, row) if value is not None)
                             for row in sorted(both, key=repr)[:_EXAMPLES])
            taken.add(second.id)
            result.append(Copy(first.id, second.id, matched, lines, sum(right.values()) - matched, examples))
    return tuple(result)
