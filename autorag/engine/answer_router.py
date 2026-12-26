"""G4 deterministic question routing (REUSE_MAP component 2): metric / identifier / text / mixed / refusal. No model is called.

It reads only the question text, the pack's metrics and parameters, the known document identifiers and the router word lists.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Collection, Mapping, Sequence

from autorag.engine import language
from autorag.engine import metric_builder as mb
from autorag.engine.config import EngineConfig

METRIC, IDENTIFIER, TEXT, MIXED, REFUSAL = "metric", "identifier", "text", "mixed", "refusal"
MSG_NOT_ENGLISH = "MSG-SEM-05"
MSG_UNKNOWN_PARAMETER = "MSG-SEM-07"
_QUOTED = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d|\u00ab[^\u00bb]*\u00bb')
_ASSIGNMENT = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*([^\s,?]+)")
_LATIN = "LATIN"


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
    parameter_spans: tuple[tuple[str, int, int], ...] = ()  # (parameter, start, end) of every stated value, by position in the question


def is_english(question: str) -> bool:
    """Outside quoted names: most letters are Latin, and foreign function words do not outnumber English ones. Capitalised words
    after the first are read as names. The foreign list also holds common foreign question words that are never English
    ("ventas", "moyen"), so a foreign phrase with no function word is found too (BL-G4-02)."""
    text = _QUOTED.sub(" ", question)
    letters = [ch for ch in text if ch.isalpha()]
    other = [ch for ch in letters if not unicodedata.name(ch, "").startswith(_LATIN)]
    lang = language.load()  # function words per language: kit `config/language.en.yaml`
    if len(other) > len(letters) - len(other) or any(mark in text for mark in lang.foreign_marks):
        return False
    words = re.findall(r"[^\W\d_]+", text)
    seen = [w.casefold() for n, w in enumerate(words) if n == 0 or not w[0].isupper()]
    return sum(w in lang.foreign_words for w in seen) <= sum(w in lang.english_words for w in seen)


def _words(words: Sequence[str]) -> str:
    return "|".join(re.escape(w) for w in words) or r"(?!)"


def _metrics(question: str, metrics: Sequence[mb.MetricSpec], settings: RouterSettings) -> tuple[str, ...]:
    """Longest alias first, no overlaps. A measure named to exclude it or to describe a document is not asked for. A number right
    after a measure name never takes the measure away (M3): "AHT 90", "AHT 01/12/2026" and "AHT 2026" all ask for it, and the engine's
    rest rule then reads the period or refuses the number nothing accounts for (never a text answer around it)."""
    cue, out = _words(settings.text_cue_words), _words(settings.exclusion_words)
    lang = language.load()
    article, link = lang.alternatives(lang.article_words), lang.alternatives(lang.describing_words)
    excluded = re.compile(rf"\b(?:{out})\s+(?:(?:{article})\s+)?$", re.IGNORECASE)
    describes_after = re.compile(rf"^\s+(?:{cue})\b", re.IGNORECASE)
    describes_before = re.compile(rf"\b(?:{cue})\s+(?:{link})\s+(?:(?:{article})\s+)?$", re.IGNORECASE)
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
            if not (excluded.search(before) or describes_after.search(after) or describes_before.search(before)):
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


def _parameters(question: str, declared: Mapping[str, object],
                dimensions: Collection[str] = ()) -> tuple[dict[str, object], str | None, tuple[tuple[str, int, int], ...]]:
    """(values, name that was refused, where each stated value stands: (name, start, end) per occurrence, in question order). Only
    declared names with a plain number are accepted. `team=Tier1` names a dimension of the model, not a setting: it is a filter the
    engine reads from the member value, never an unknown setting. Every occurrence is reported by position, so a parameter stated
    twice ("concurrency 1 and concurrency 2") is seen twice and the engine refuses it, never keeps one silently."""
    own = {d.casefold() for d in dimensions} - {n.casefold() for n in declared}
    assign = language.load().alternatives(language.load().assignment_words)
    stated = [(m.group(1), m.group(2), m.span()) for m in _ASSIGNMENT.finditer(question) if m.group(1).casefold() not in own]
    for name in declared:
        spoken = re.escape(name)
        stated += [(name, m.group(1), m.span()) for m in re.finditer(rf"\b{spoken}\s+(?:{assign})\s+([^\s,?]+)", question, re.IGNORECASE)]
        stated += [(name, m.group(1), m.span()) for m in re.finditer(rf"\b{spoken}\s+(\d+(?:\.\d+)?)", question, re.IGNORECASE)]
    values: dict[str, object] = {}
    spans: dict[int, tuple[str, int, int]] = {}
    for name, raw, (start, end) in sorted(stated, key=lambda item: item[2]):
        key = name.lower()
        value = _number(raw, declared.get(key))
        if key not in declared or value is None:
            return {}, name, ()
        values[key] = value
        spans.setdefault(start, (key, start, end))  # one occurrence matched by two spellings of the rule is one occurrence
    return values, None, tuple(spans.values())


def route(question: str, *, metrics: Sequence[mb.MetricSpec], parameters: Mapping[str, object], identifiers: Sequence[str],
          settings: RouterSettings, dimensions: Collection[str] = ()) -> Route:
    if not is_english(question):
        return Route(REFUSAL, message_id=MSG_NOT_ENGLISH)
    values, refused, spans = _parameters(question, parameters, dimensions)
    if refused is not None:
        return Route(REFUSAL, message_id=MSG_UNKNOWN_PARAMETER, refused_name=refused)
    named = tuple(i for i in identifiers if re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", question, re.IGNORECASE))
    asked = _metrics(question, metrics, settings)
    wants_text = re.search(rf"\b(?:{_words(settings.text_cue_words)})\b", question, re.IGNORECASE) is not None
    if asked:
        kind = MIXED if wants_text or named else METRIC
    else:
        kind = IDENTIFIER if named else TEXT
    return Route(kind, metrics=asked, identifiers=named, parameters=values, parameter_spans=spans)
