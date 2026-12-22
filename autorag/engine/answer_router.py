"""G4 deterministic question routing (REUSE_MAP component 2): metric / identifier / text / mixed / refusal. No model is called.

It reads only the question text, the pack's metrics and parameters, the known document identifiers and the router word lists.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from autorag.engine import metric_builder as mb
from autorag.engine.config import EngineConfig

METRIC, IDENTIFIER, TEXT, MIXED, REFUSAL = "metric", "identifier", "text", "mixed", "refusal"
MSG_NOT_ENGLISH = "MSG-SEM-05"
MSG_UNKNOWN_PARAMETER = "MSG-SEM-07"
_QUOTED = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d|\u00ab[^\u00bb]*\u00bb')
_ASSIGNMENT = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*([^\s,?]+)")
_LATIN = "LATIN"
# Function words only (grammar, not business terms). A Latin-script question is refused when foreign ones outnumber English ones.
_ENGLISH_WORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "is", "are", "was", "were", "be", "do", "does", "did", "what",
    "which", "who", "how", "when", "where", "why", "many", "much", "for", "from", "by", "with", "per", "my", "our", "me", "we",
    "you", "it", "its", "this", "that", "these", "those", "there", "has", "have", "had", "show", "give", "list", "count", "tell",
    "can", "will", "all", "any", "most", "each",
})
_FOREIGN_WORDS = frozenset({
    # French
    "le", "la", "les", "des", "du", "de", "d", "l", "qu", "un", "une", "est", "sont", "avec", "pour", "dans", "sur", "combien",
    "quel", "quelle", "quels", "quelles", "nous", "avons", "moi", "et", "au", "aux", "ce", "cette",
    # Spanish
    "el", "los", "las", "del", "es", "que", "por", "para", "con", "cu\u00e1l", "cu\u00e1nto", "cu\u00e1ntos", "cu\u00e1ntas", "hubo", "y", "una",
    # German
    "der", "die", "das", "den", "ist", "wie", "viele", "gab", "und", "ein", "eine", "mit", "im", "welche",
    # Italian, Portuguese, Dutch
    "il", "gli", "che", "sono", "di", "quante", "quanti", "abbiamo", "o", "os", "qual", "\u00e9", "em", "hoeveel", "waren", "er",
    "het", "een",
})
_INVERTED = ("\u00bf", "\u00a1")


@dataclass(frozen=True)
class RouterSettings:
    text_cue_words: tuple[str, ...]
    exclusion_words: tuple[str, ...]

    @classmethod
    def from_config(cls, config: EngineConfig) -> "RouterSettings":
        return cls(tuple(config.get("answer.text_cue_words")), tuple(config.get("answer.exclusion_words")))


@dataclass(frozen=True)
class Route:
    kind: str
    metrics: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()
    parameters: Mapping[str, object] = field(default_factory=dict)
    message_id: str | None = None
    refused_name: str | None = None  # for the admin record


def is_english(question: str) -> bool:
    """Outside quoted names: most letters are Latin, and foreign function words do not outnumber English ones. Capitalised words
    after the first are read as names. A foreign phrase with no function word at all is not detected."""
    text = _QUOTED.sub(" ", question)
    letters = [ch for ch in text if ch.isalpha()]
    other = [ch for ch in letters if not unicodedata.name(ch, "").startswith(_LATIN)]
    if len(other) > len(letters) - len(other) or any(mark in text for mark in _INVERTED):
        return False
    words = re.findall(r"[^\W\d_]+", text)
    seen = [w.casefold() for n, w in enumerate(words) if n == 0 or not w[0].isupper()]
    return sum(w in _FOREIGN_WORDS for w in seen) <= sum(w in _ENGLISH_WORDS for w in seen)


def _words(words: Sequence[str]) -> str:
    return "|".join(re.escape(w) for w in words) or r"(?!)"


def _metrics(question: str, metrics: Sequence[mb.MetricSpec], settings: RouterSettings) -> tuple[str, ...]:
    """Longest alias first, no overlaps. A measure named to exclude it, to describe a document, or with its value given is not asked for."""
    cue, out = _words(settings.text_cue_words), _words(settings.exclusion_words)
    excluded = re.compile(rf"\b(?:{out})\s+(?:(?:the|a|an)\s+)?$", re.IGNORECASE)
    describes_after = re.compile(rf"^\s+(?:{cue})\b", re.IGNORECASE)
    describes_before = re.compile(rf"\b(?:{cue})\s+(?:of|for)\s+(?:the\s+)?$", re.IGNORECASE)
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []
    aliases = sorted(((alias, m.metric_id) for m in metrics for alias in m.aliases), key=lambda pair: (-len(pair[0]), pair))
    for alias, metric_id in aliases:
        for match in re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", question, re.IGNORECASE):
            start, end = match.span()
            if any(start < b and a < end for a, b in taken):
                continue
            taken.append((start, end))
            before, after = question[:start], question[end:]
            supplied = re.match(r"\s+\d", after)  # "AHT 90 seconds" gives an input; it does not ask for the stored value
            if not (supplied or excluded.search(before) or describes_after.search(after) or describes_before.search(before)):
                found.append((start, metric_id))
    return tuple(dict.fromkeys(metric_id for _, metric_id in sorted(found)))


def _number(text: str, default: object) -> object:
    """The value as the declared parameter's type, or None."""
    text = text.rstrip(".")
    if re.fullmatch(r"\d+", text):
        return int(text)
    if isinstance(default, float) and re.fullmatch(r"\d+\.\d+", text):
        return float(text)
    return None


def _parameters(question: str, declared: Mapping[str, object]) -> tuple[dict[str, object], str | None]:
    """(values, name that was refused). Only declared names with a plain number are accepted."""
    stated = [(m.group(1), m.group(2)) for m in _ASSIGNMENT.finditer(question)]
    for name in declared:
        spoken = re.escape(name)
        stated += [(name, m.group(1)) for m in re.finditer(rf"\b{spoken}\s+to\s+([^\s,?]+)", question, re.IGNORECASE)]
        stated += [(name, m.group(1)) for m in re.finditer(rf"\b{spoken}\s+(\d+(?:\.\d+)?)", question, re.IGNORECASE)]
    values: dict[str, object] = {}
    for name, raw in stated:
        key = name.lower()
        value = _number(raw, declared.get(key))
        if key not in declared or value is None:
            return {}, name
        values[key] = value
    return values, None


def route(question: str, *, metrics: Sequence[mb.MetricSpec], parameters: Mapping[str, object], identifiers: Sequence[str],
          settings: RouterSettings) -> Route:
    if not is_english(question):
        return Route(REFUSAL, message_id=MSG_NOT_ENGLISH)
    values, refused = _parameters(question, parameters)
    if refused is not None:
        return Route(REFUSAL, message_id=MSG_UNKNOWN_PARAMETER, refused_name=refused)
    named = tuple(i for i in identifiers if re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", question, re.IGNORECASE))
    asked = _metrics(question, metrics, settings)
    wants_text = re.search(rf"\b(?:{_words(settings.text_cue_words)})\b", question, re.IGNORECASE) is not None
    if asked:
        kind = MIXED if wants_text or named else METRIC
    else:
        kind = IDENTIFIER if named else TEXT
    return Route(kind, metrics=asked, identifiers=named, parameters=values)
