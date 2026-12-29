"""refuse35: a stored value said the way people say it - without accents, singular for plural, one slip of the pen, or a part of
the name that only it has ("sci fi" for "Sci Fi & Fantasy"). Pure: the values handed in are already those this person may see,
and a match only ever becomes a button that shows the whole stored value."""

from __future__ import annotations

import re
import unicodedata
from enum import IntEnum, auto
from typing import Collection, Sequence

from autorag.engine import plan_list
from autorag.engine.ask_back import _one_edit

_WORD = re.compile(r"[^\W_]+")


class _Near(IntEnum):  # how loosely a piece of the question names a value, nearest first
    ACCENT = auto()
    PLURAL = auto()
    SLIP = auto()
    PART = auto()


def fold(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", word.casefold()) if not unicodedata.combining(c))


def _words(text: str) -> tuple[str, ...]:
    return tuple(fold(w) for w in _WORD.findall(text))


def _single(words: tuple[str, ...]) -> tuple[str, ...]:
    return plan_list.stems(" ".join(words))


def inside(said: str, value: str) -> bool:
    """Whether the value needs words the person did not type."""
    return len(_words(said)) < len(_words(value))


def _level(span: tuple[str, ...], value: tuple[str, ...], all_unknown: bool, slip_letters: int, part_letters: int) -> int:
    """How loosely the span names the value; 0: not at all. Lower is nearer."""
    if span == value:
        return _Near.ACCENT
    one, other = _single(span), _single(value)
    if one == other:
        return _Near.PLURAL
    if len(span) == len(value):
        for a, b in ((("".join(span)), "".join(value)), ("".join(one), "".join(other))):
            if len(a) >= slip_letters and a[:1] == b[:1] and _one_edit(a, b):
                return _Near.SLIP
    if all_unknown and len(span) < len(value) and len("".join(span)) >= part_letters \
            and any(other[at:at + len(one)] == one for at in range(len(other) - len(one) + 1)):
        return _Near.PART
    return 0


def find(question: str, unknown: Collection[str], values: Sequence[str], never: Collection[str], slip_letters: int,
         part_letters: int) -> tuple[int, int, list[str]] | None:
    """(start, end, stored values) of the first piece of the question that loosely names a stored value: the nearest kind of
    match only, longest piece first. None: no unknown word names one."""
    if not unknown:
        return None
    left = {fold(w) for word in unknown for w in _WORD.findall(word)}
    barred = {fold(w) for w in never}
    said = [(m.start(), m.end(), fold(m.group())) for m in _WORD.finditer(question)]
    stored = [(value, _words(value)) for value in dict.fromkeys(values)]
    stored = [(value, words) for value, words in stored if words and not all(w.isdigit() for w in words)]
    longest = max((len(words) for _, words in stored), default=0)
    for size in range(min(longest, len(said)), 0, -1):
        best: tuple[int, int, int, list[str]] | None = None
        for at in range(len(said) - size + 1):
            piece = said[at:at + size]
            span = tuple(w for _, _, w in piece)
            if not left & set(span) or barred & set(span) or any(w.isdigit() for w in span):
                continue
            all_unknown = set(span) <= left
            fits: dict[int, list[str]] = {}
            for value, words in stored:
                level = _level(span, words, all_unknown, slip_letters, part_letters)
                if level:
                    fits.setdefault(level, []).append(value)
            if fits and (best is None or min(fits) < best[0]):
                best = (min(fits), piece[0][0], piece[-1][1], fits[min(fits)])
        if best:
            return best[1], best[2], best[3]
    return None
