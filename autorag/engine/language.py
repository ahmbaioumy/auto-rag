"""The one English language file (kit `config/language.en.yaml`) and its single loader.

Every English word list the answer path needs (latest words, breakdown words, filler, document words, number words, magnitude
words) lives in that versioned file and is read only here. Admins add their own terms through the pack glossary, not here.
Nothing is cached across processes: the file is read once per process (restart after an edit). A missing or malformed file fails
closed with the catalogue messages MSG-CFG-14 / MSG-CFG-15 / MSG-CFG-03.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Collection, Iterable

from autorag.engine.config import ConfigError, ConfigService, get_message

LANGUAGE_FILE = "language.en.yaml"
_VERSION_KEY = "version"
_LISTS = ("latest_words", "grouping_words", "grouping_exceptions", "filler_words", "document_words", "magnitude_words")
_NUMBER_LISTS = ("units", "tens", "scales", "ambiguous")
_TOKEN = re.compile(r"[^\W_]+(?:[-'\u2019][^\W_]+)*")


@dataclass(frozen=True)
class Language:
    version: int
    latest_words: tuple[str, ...]
    grouping_words: tuple[str, ...]
    grouping_exceptions: tuple[str, ...]
    filler_words: tuple[str, ...]
    document_words: tuple[str, ...]
    magnitude_words: tuple[str, ...]
    units: tuple[str, ...]  # zero .. nineteen, in order: the position is the value
    tens: tuple[str, ...]  # twenty .. ninety, in order: (position + 2) * 10
    scales: tuple[str, ...]  # hundred, thousand
    ambiguous: tuple[str, ...]  # number words with no single exact value (half, dozen, none ...)

    def alternatives(self, words: Iterable[str]) -> str:
        return "|".join(re.escape(w) for w in sorted(set(words), key=lambda w: (-len(w), w))) or r"(?!)"

    def asks_for_latest(self, question: str) -> bool:
        return re.search(rf"(?<!\w)(?:{self.alternatives(self.latest_words)})(?!\w)", question, re.IGNORECASE) is not None

    def asks_for_breakdown(self, question: str) -> bool:
        """A grouping word followed by a word that is not one of its exceptions ("per cent" is a percentage, not a breakdown)."""
        keep = self.alternatives(self.grouping_exceptions)
        return re.search(rf"(?<!\w)(?:{self.alternatives(self.grouping_words)})\s+(?!(?:{keep})(?!\w))\w+", question, re.IGNORECASE) is not None


def _fail(key: str) -> ConfigError:
    return ConfigError(get_message("MSG-CFG-03", config_key=f"{LANGUAGE_FILE}:{key}", detail=key))


def _words(raw: Any, key: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw or not all(isinstance(w, str) and w.strip() for w in raw):
        raise _fail(key)
    return tuple(w.strip().casefold() for w in raw)


def parse(raw: Any) -> Language:
    """Validate and build; used by `load` and by tests."""
    if not isinstance(raw, dict) or not isinstance(raw.get(_VERSION_KEY), int):
        raise _fail(_VERSION_KEY)
    numbers = raw.get("number_words")
    if not isinstance(numbers, dict):
        raise _fail("number_words")
    lists = {key: _words(raw.get(key), key) for key in _LISTS}
    spelled = {key: _words(numbers.get(key), f"number_words.{key}") for key in _NUMBER_LISTS}
    units, tens, scales = spelled["units"], spelled["tens"], spelled["scales"]
    # the value of a unit or ten word is its position, so the order is checked at both ends
    if units[0] != "zero" or units[-1] != "nineteen" or tens[0] != "twenty" or tens[-1] != "ninety" or scales != ("hundred", "thousand"):
        raise _fail("number_words")
    return Language(version=raw[_VERSION_KEY], **lists, **spelled)


@functools.lru_cache(maxsize=None)
def load(path: str | None = None) -> Language:
    """The language file next to the kit strings file (or an explicit path)."""
    service = ConfigService()
    target = Path(path) if path else service.strings_path.with_name(LANGUAGE_FILE)
    return parse(service._read_yaml_dict(target, "language"))


def unexplained_words(question: str, *, phrases: Collection[str], words: Collection[str],
                      explained: Callable[[str], bool] = lambda token: False) -> list[str]:
    """Words of the question that nothing accounts for. Known phrases (metric names, glossary terms and their synonyms, listed
    filter values, dimension names) are removed first; then each remaining word must be a known filler/cue word or be accepted by
    `explained`. Digit-only tokens (numbers, dates) are checked elsewhere, not here. Letter case never matters."""
    text = question
    for phrase in sorted({p for p in phrases if p and p.strip()}, key=len, reverse=True):
        text = re.sub(rf"(?<![\w-]){re.escape(phrase.strip())}(?![\w-])", " ", text, flags=re.IGNORECASE)
    known = {w.casefold() for w in words}
    left: list[str] = []
    for token in _TOKEN.findall(text):
        if not any(ch.isalpha() for ch in token):
            continue
        folded = token.casefold().replace("\u2019", "'").removesuffix("'s")
        if folded in known or explained(token) or token.casefold() in known:
            continue
        if token not in left:
            left.append(token)
    return left
