"""Typed knowledge item (SC 10.1), authority names (10.2), trust map (D10), canonical JSON and provenance hashes (10.5)."""

from __future__ import annotations

import datetime as _dt
import functools
import hashlib
import inspect
import json
import re
import unicodedata
import yaml
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Collection, Literal, Sequence, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autorag.engine import config as _config
from autorag.engine.config import get_message

AUTHORITY_NAMES: tuple[str, ...] = ("verified_admin", "installed_pack", "authoritative_document", "data_evidence", "model_draft")
TRUST_LEVELS: tuple[str, ...] = ("verified", "inferred", "low", "conflicting", "not_usable")
OWNERS: tuple[str, ...] = ("system", "admin")
DIRECTIONS: tuple[str, ...] = ("higher_better", "lower_better", "target_band", "none")
_SEMI_FORMS: tuple[str, ...] = ("avg", "first", "last")
_ADDITIVE_PLAIN: tuple[str, ...] = ("additive", "non_additive")
_SEMI_PREFIX = "semi_additive:"
_NON_PREFIX = "non_additive:"
_NEUTRAL = "neutral"
_NONE = "none"
_TRUST_MAP: dict[str, str] = {
    "verified-proof": "verified",
    "inferred": "inferred",
    "corroboration_needed": "low",
    "ambiguous": "conflicting",
    "rejected": "not_usable",
}
_FALLBACK_TRUST = "not_usable"
_ENCODING = "utf-8"
_KIND_FALLBACK = "x"


_F = TypeVar("_F", bound=Callable[..., Any])


def normalize_hidden_name(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


class KnowledgeRefusedError(Exception):
    """An owner-facing S4 action was refused with a fixed plain-language message (strings MSG-*); nothing was changed."""

    def __init__(self, message_id: str, **fields: Any) -> None:
        self.message_id = message_id
        super().__init__(get_message(message_id, **fields))


def owner_boundary(error: type[KnowledgeRefusedError], message_id: str) -> Callable[[_F], _F]:
    """Owner boundary: any unexpected error inside the wrapped entry becomes `error(message_id)` (a fixed message, no parameters,
    so nothing raw reaches the owner); the original is chained (`from exc`) for logs only. A refusal already made passes through,
    and a wrong call (missing or extra argument) is a programmer mistake that stays a `TypeError`."""

    def decorate(func: _F) -> _F:
        signature = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            signature.bind(*args, **kwargs)
            try:
                return func(*args, **kwargs)
            except KnowledgeRefusedError:
                raise
            except Exception as exc:
                raise error(message_id) from exc

        return wrapper  # type: ignore[return-value]

    return decorate


def additivity_parts(value: str | None) -> tuple[str | None, str | None]:
    """Split a stored additivity into (form, detail): form is additive, non_additive or semi_additive; detail is the reason or time rule, if any."""
    if value is None:
        return None, None
    if value.startswith(_NON_PREFIX):
        return _ADDITIVE_PLAIN[1], value[len(_NON_PREFIX):]
    if value.startswith(_SEMI_PREFIX):
        return _SEMI_PREFIX.rstrip(":"), value[len(_SEMI_PREFIX):]
    return value, None


class ItemSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: str
    locator: str
    file: str | None = None
    pack_id: str | None = None
    pack_version: str | None = None
    edit_id: str | None = None
    draft_id: str | None = None
    hidden_refs: list[str] = Field(default_factory=list)


class InputHash(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    sha256: str
    hash_source: str | None = None


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    item_sha256: str
    inputs: list[InputHash] = Field(default_factory=list)
    hash_source: str | None = None
    formula_hash: str | None = None
    dialect: str | None = None
    sqlglot_version: str | None = None


class Grain(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    keys: list[str] = Field(default_factory=list)
    time_grain: str | None = None


class KnowledgeItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    item_id: str
    kind: str
    subject: str
    scope: dict[str, str] = Field(default_factory=dict)
    effective_from: _dt.date | None = None
    effective_to: _dt.date | None = None
    grain: Grain = Field(default_factory=Grain)
    additivity: str | None = None
    authority: Literal[AUTHORITY_NAMES]  # type: ignore[valid-type]
    owner: Literal[OWNERS]  # type: ignore[valid-type]
    trust_level: Literal[TRUST_LEVELS] | None = None  # type: ignore[valid-type]
    source: ItemSource | None = None
    provenance: Provenance | None = None
    version: int = 1
    traceable: bool = True
    admin_conflict: bool = False
    usable: bool = True
    unusable_reason: str | None = None
    content: dict[str, Any] = Field(default_factory=dict)
    content_sha256: str = ""

    @field_validator("additivity")
    @classmethod
    def _additivity_form(cls, value: str | None, info: Any) -> str | None:
        if value is None or value in _ADDITIVE_PLAIN:
            return value
        if value.startswith(_NON_PREFIX) and len(value) > len(_NON_PREFIX):
            return value
        if value.startswith(_SEMI_PREFIX) and value[len(_SEMI_PREFIX):] in _SEMI_FORMS:
            return value
        raise ValueError(get_message("MSG-KNW-13", subject=info.data.get("subject", "")))

    @model_validator(mode="after")
    def _checks(self) -> "KnowledgeItem":
        if self.effective_from is not None and self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError(get_message("MSG-KNW-08", subject=self.subject))
        if self.traceable and (self.source is None or self.provenance is None):
            raise ValueError(get_message("MSG-KNW-12", subject=self.subject))
        return self

    @property
    def eligible(self) -> bool:
        return self.traceable and not self.admin_conflict and self.usable and self.trust_level != _FALLBACK_TRUST

    def covers_date(self, day: _dt.date) -> bool:
        return (self.effective_from is None or self.effective_from <= day) and (self.effective_to is None or day < self.effective_to)


def map_trust(label: str) -> str:
    """D10: one-way map from the join-evidence label to the stored trust level; unknown labels are not usable."""
    return _TRUST_MAP.get(label, _FALLBACK_TRUST)


def normalize_direction(value: str, subject: str = "") -> str:
    if value == _NEUTRAL:
        return _NONE
    if value not in DIRECTIONS:
        raise ValueError(get_message("MSG-KNW-14", subject=subject or value))
    return value


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(data: str | bytes) -> str:
    raw = data.encode(_ENCODING) if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def item_sha256(doc: dict[str, Any]) -> str:
    return sha256_hex(canonical_json(doc))


_HANGUL_L = (("\u1100", "\u115f"), ("\ua960", "\ua97c"))
_HANGUL_V = (("\u1160", "\u11a7"), ("\ud7b0", "\ud7c6"))
_HANGUL_T = (("\u11a8", "\u11ff"), ("\ud7cb", "\ud7fb"))
_HANGUL_SYLLABLES = (("\uac00", "\ud7a3"),)


def _in_ranges(char: str, ranges: tuple[tuple[str, str], ...]) -> bool:
    return any(low <= char <= high for low, high in ranges)


@functools.cache  # keys are single characters: at most one entry per distinct Unicode character seen (finite), never a customer string
def _compat(char: str) -> str:
    """One character with its compatibility form applied (half-width kana, compatibility jamo, ligatures). NFKC of a text equals NFKC
    of the concatenated per-character forms, so this is context-free and only canonical composition is left across characters."""
    return unicodedata.normalize("NFKC", char) or char


def _joins_previous(previous: str, char: str) -> bool:
    """True when `char` can take part in a canonical composition with the text before it, so both stay one segment. After the
    compatibility forms are applied the only second halves of a canonical composition are combining marks (any M* character, also
    after a symbol or letter, not after space, punctuation or a control character) and Hangul V / T jamo after an L / V jamo or a syllable."""
    lead = _compat(char)[0]
    last = _compat(previous)[-1]
    if unicodedata.category(lead)[0] == "M":
        # no canonical composite has a space, punctuation or control character as its base; a symbol can have one (`<` + U+0338)
        return unicodedata.category(last)[0] not in "ZPC"
    if _in_ranges(last, _HANGUL_L) and _in_ranges(lead, _HANGUL_V):
        return True
    return _in_ranges(lead, _HANGUL_T) and (_in_ranges(last, _HANGUL_V) or _in_ranges(last, _HANGUL_SYLLABLES))


_ORPHAN = "\x00"  # stands where a mark has no base before it, so a match never runs across it


def _clusters(folded: str, *, orphans: bool) -> tuple[str, list[tuple[str, ...]]] | None:
    """NFD text as base characters with nonzero-CCC marks; leading marks form an explicit orphan cluster."""
    bases: list[str] = []
    marks: list[list[str]] = []
    for char in unicodedata.normalize("NFD", folded):
        if unicodedata.combining(char) > 0:
            if bases:
                marks[-1].append(char)
                continue
            bases.append(_ORPHAN)
            marks.append([char])
            continue
        bases.append(char)
        marks.append([])
    return "".join(bases), [tuple(m) for m in marks]


def _contains_marks(have: tuple[tuple[str, int], ...], need: tuple[tuple[str, int], ...]) -> bool:
    available = Counter(have)
    required = Counter(need)
    if any(available[mark] < count for mark, count in required.items()):
        return False
    extra = available - required
    return all(mark[1] > 0 for mark in extra.elements())


def _normalized_text_view(shown: str) -> tuple[str, list[tuple[int, int]], list[int]]:
    """Return full-text NFD(NFKC+casefold) and source spans, canonically reordered in linear time."""
    compatibility: list[tuple[str, tuple[int, int], int]] = []
    for source_index, char in enumerate(shown):
        source_ccc = unicodedata.combining(char)
        for normalized in unicodedata.normalize("NFKD", char):
            compatibility.append((normalized, (source_index, source_index + 1), source_ccc))

    def canonical_order(atoms: list[tuple[str, tuple[int, int], int]]) -> list[tuple[str, tuple[int, int], int]]:
        ordered: list[tuple[str, tuple[int, int], int]] = []
        buckets: dict[int, list[tuple[str, tuple[int, int], int]]] = {}

        def flush() -> None:
            for ccc in sorted(buckets):
                ordered.extend(buckets[ccc])
            buckets.clear()

        for atom in atoms:
            ccc = unicodedata.combining(atom[0])
            if ccc == 0:
                flush()
                ordered.append(atom)
            else:
                buckets.setdefault(ccc, []).append(atom)
        flush()
        return ordered

    compatibility = canonical_order(compatibility)
    folded_atoms: list[tuple[str, tuple[int, int], int]] = []
    for char, span, source_ccc in compatibility:
        for folded in char.casefold():
            for normalized in unicodedata.normalize("NFD", folded):
                folded_atoms.append((normalized, span, source_ccc))
    ordered = canonical_order(folded_atoms)
    return "".join(char for char, _, _ in ordered), [span for _, span, _ in ordered], [ccc for _, _, ccc in ordered]


def _mark_view(
    folded: str, spans: list[tuple[int, int]], source_cccs: list[int],
) -> tuple[str, list[tuple[tuple[str, int], ...]], list[tuple[int, int]]]:
    """Build base/mark clusters from the full normalized view, retaining each cluster's source extent."""
    bases: list[str] = []
    marks: list[list[tuple[str, int]]] = []
    base_spans: list[tuple[int, int]] = []
    for char, (start, stop), source_ccc in zip(folded, spans, source_cccs):
        ccc = unicodedata.combining(char) or source_ccc
        if ccc > 0:
            if bases:
                marks[-1].append((char, ccc))
                old_start, old_stop = base_spans[-1]
                base_spans[-1] = (min(old_start, start), max(old_stop, stop))
            else:
                bases.append(_ORPHAN)
                marks.append([(char, ccc)])
                base_spans.append((start, stop))
            continue
        bases.append(char)
        marks.append([])
        base_spans.append((start, stop))
    return "".join(bases), [tuple(group) for group in marks], base_spans


def _segments(shown: str) -> list[tuple[int, int]]:
    """Split into (start, stop) segments: a base character plus every following character that can compose into it."""
    pieces: list[tuple[int, int]] = []
    start = 0
    for index in range(1, len(shown)):
        if not _joins_previous(shown[index - 1], shown[index]):
            pieces.append((start, index))
            start = index
    if shown:
        pieces.append((start, len(shown)))
    return pieces


def _view(
    shown: str, pieces: list[tuple[int, int]], fold: Callable[[str], str],
) -> tuple[str, list[tuple[int, int]], list[int]]:
    """The folded text of every segment joined, the source span of each folded character and the segment number of each."""
    parts: list[str] = []
    spans: list[tuple[int, int]] = []
    owners: list[int] = []
    for number, (start, stop) in enumerate(pieces):
        folded = fold(shown[start:stop])
        parts.append(folded)
        spans.extend([(start, stop)] * len(folded))
        owners.extend([number] * len(folded))
    return "".join(parts), spans, owners


def redact_hidden(text: object, hidden_names: Collection[str], placeholder: str | None = None) -> str:
    """The one display-time redaction: every hidden name (whole identifier, any case) becomes the strings placeholder.
    The caller passes names explicitly; an empty collection means none hidden. Normalized text and offsets are built in one full-text pass.

    Matching uses the full NFKC+casefold view at Unicode word boundaries. A second canonical-decomposition view keeps each hidden
    name's own marks exact; only extra nonzero-CCC marks after its final name cluster are absorbed."""
    shown = str(text)
    raw_names = {str(n) for n in hidden_names if n}
    names = {normalize_hidden_name(name) for name in raw_names}
    if not names:
        return shown
    is_word = lambda char: bool(char) and (char == "_" or char.isalnum() or unicodedata.category(char)[0] == "M")
    matches: list[tuple[int, int]] = []
    # Normalize the full text, decomposed only to map characters back to source spans.
    folded_text, spans, source_cccs = _normalized_text_view(shown)
    for name in sorted(names, key=len, reverse=True):
        pattern = unicodedata.normalize("NFD", name)
        offset = 0
        while True:
            pos = folded_text.find(pattern, offset)
            if pos < 0:
                break
            stop = pos + len(pattern)
            offset = pos + 1
            left = folded_text[pos - 1] if pos else ""
            right = folded_text[stop] if stop < len(folded_text) else ""
            if not (is_word(left) or is_word(right)):
                source_start = min(span[0] for span in spans[pos:stop])
                source_stop = max(span[1] for span in spans[pos:stop])
                matches.append((source_start, source_stop))
    # Exact internal marks; only extra marks on the final matched cluster may be absorbed.
    base_text, marks, base_spans = _mark_view(folded_text, spans, source_cccs)
    for name in sorted(raw_names, key=len, reverse=True):
        name_view, name_spans, name_cccs = _normalized_text_view(name)
        need_base, need_marks, _ = _mark_view(name_view, name_spans, name_cccs)
        if not need_base:
            continue
        last = len(need_base) - 1
        offset = 0
        while True:
            pos = base_text.find(need_base, offset)
            if pos < 0:
                break
            stop = pos + len(need_base)
            offset = pos + 1
            left = base_text[pos - 1] if pos else ""
            right = base_text[stop] if stop < len(base_text) else ""
            if is_word(left) or is_word(right):
                continue
            if all(marks[pos + i] == need_marks[i] for i in range(last)) and _contains_marks(marks[pos + last], need_marks[last]):
                source_start = min(span[0] for span in base_spans[pos:stop])
                source_stop = max(span[1] for span in base_spans[pos:stop])
                matches.append((source_start, source_stop))
    if not matches:
        return shown
    word = placeholder if placeholder is not None else get_message("MSG-KRP-HIDDEN-FIELD")
    # Leftmost first, longer first; overlapping matches merge into one redacted span so no part of a name survives.
    chosen: list[list[int]] = []
    for start, stop in sorted(matches, key=lambda pair: (pair[0], -(pair[1] - pair[0]))):
        if chosen and start < chosen[-1][1]:
            chosen[-1][1] = max(chosen[-1][1], stop)
            continue
        chosen.append([start, stop])
    output: list[str] = []
    cursor = 0
    for start, stop in chosen:
        output.extend((shown[cursor:start], word))
        cursor = stop
    output.append(shown[cursor:])
    return "".join(output)


DEFINITION_FIELDS: tuple[str, ...] = ("kind", "subject", "grain", "additivity", "content")
DERIVED_DISPLAY_CONTENT_KEYS: tuple[str, ...] = ("formula_text",)


def definition_content(item: "KnowledgeItem") -> dict[str, Any]:
    """The content that says something: `content` without the derived display fields (the text shown for a formula is rendered from
    the hashed AST, so the formula hash already carries its identity)."""
    return {key: value for key, value in item.content.items() if key not in DERIVED_DISPLAY_CONTENT_KEYS}


def definition_sha256(item: "KnowledgeItem") -> str:
    """R-S4-2: hash of what an item says, over exactly `DEFINITION_FIELDS` (grain includes its time grain; content holds the formula
    hash and measure references, never the derived display fields). Never owner, authority, trust level, source, provenance (and its
    input hashes), id, dates or scope: owner is step 0's job, authority is rank, trust is usability, scope and dates are compared on
    their own."""
    shown = item.model_dump(mode="json", include=set(DEFINITION_FIELDS))
    shown["content"] = {key: value for key, value in shown["content"].items() if key not in DERIVED_DISPLAY_CONTENT_KEYS}
    return item_sha256(shown)


_WORDS: dict[tuple[str, str, str], str] = {}


def _word(message_id: str, **fields: Any) -> str:
    """`get_message` for the fixed definition words, read once per strings file CONTENT (the file is parsed on every plain call);
    a file that cannot be read is never cached."""
    service = _config._default_service()
    path = Path(str(service.strings_path))
    if not path.is_file():
        raise _config.ConfigError(f"missing:strings:{path}")
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise _config.ConfigError(f"unreadable:strings:{path}") from exc
    content_key = hashlib.sha256(content).hexdigest()
    key = (str(path), content_key, message_id)
    if key not in _WORDS:
        strings = yaml.safe_load(content.decode("utf-8"))
        if not isinstance(strings, dict):
            raise _config.ConfigError(f"invalid_yaml_root:strings:{path}")
        _WORDS[key] = _config._message_template(strings, message_id, path)
    template = _WORDS[key]
    return template.format(**fields) if fields else template


_DEFINITION_ID_LENGTH = 8
_MSG_DEF_ID = "MSG-KRP-DEF-ID"
_MSG_DEF_NONE = "MSG-KRP-DEF-NONE"
_MSG_DEF_OTHER = "MSG-KRP-DEF-OTHER"
_MSG_DEF_GRAIN_KEYS = "MSG-KRP-DEF-grain-keys"
_MSG_DEF_GRAIN_TIME = "MSG-KRP-DEF-grain-time"
_FIELD_LABEL_IDS: dict[str, str] = {
    "kind": "MSG-KRP-DEF-kind", "subject": "MSG-KRP-DEF-subject", "additivity": "MSG-KRP-DEF-additivity",
}
_CONTENT_LABELLED: tuple[str, ...] = (
    "meaning", "formula", "definition", "measure_ref", "where", "unit", "direction", "variant", "layout",
    "row_ratio_average", "formula_hash",
)
_CONTENT_LABEL_IDS: dict[str, str] = {key: f"MSG-KRP-DEF-c-{key}" for key in _CONTENT_LABELLED}
_MSG_DEF_READING = "MSG-KRP-DEF-c-formula_text"
DEFINITION_LABEL_IDS: tuple[str, ...] = (
    *_FIELD_LABEL_IDS.values(), _MSG_DEF_GRAIN_KEYS, _MSG_DEF_GRAIN_TIME, *_CONTENT_LABEL_IDS.values(), _MSG_DEF_OTHER, _MSG_DEF_READING,
)
_PLAIN_KEY = re.compile(r"[A-Za-z0-9_.\-]+")
_LINE_BREAK = "\n"


def definition_id(item: "KnowledgeItem") -> str:
    """The short, owner-facing name of a definition: the first hex digits of `definition_sha256`."""
    return definition_sha256(item)[:_DEFINITION_ID_LENGTH]


def definition_id_words(item: "KnowledgeItem") -> str:
    return _word(_MSG_DEF_ID, definition_id=definition_id(item))


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


_MSG_HIDDEN = "MSG-KRP-HIDDEN-FIELD"
_MSG_HIDDEN_NUMBERED = "MSG-KRP-HIDDEN-FIELD-NUMBERED"
_Redact = Callable[[Any], Any]


def _numbered_key(original: str, names: frozenset[str], number: int) -> str:
    """A collided key with only its placeholder numbered; a key with no hidden name in it (two raw keys that print alike) is just the numbered word."""
    word = _word(_MSG_HIDDEN_NUMBERED, number=number)
    key = redact_hidden(original, names, word)
    return word if key == original else key


def _redact_raw(value: Any, names: frozenset[str], word: str) -> Any:
    """Redact raw values before encoding; collided mapping keys get distinct configured labels."""
    if isinstance(value, str):
        return redact_hidden(value, names, word)
    if isinstance(value, list):
        return [_redact_raw(v, names, word) for v in value]
    if isinstance(value, dict):
        entries = sorted(value.items(), key=lambda kv: (str(kv[0]), type(kv[0]).__name__, repr(kv[0])))
        pairs = [(str(k), redact_hidden(str(k), names, word), _redact_raw(v, names, word)) for k, v in entries]
        groups: dict[str, list[tuple[str, str, Any]]] = {}
        for pair in pairs:
            groups.setdefault(pair[1], []).append(pair)
        reserved = {rendered for rendered, group in groups.items() if len(group) == 1}
        output: dict[str, Any] = {}
        ordinal = 1
        for rendered, group in groups.items():
            if len(group) == 1:
                original, _, nested = group[0]
                output[rendered] = nested
                continue
            # A literal numbered placeholder in real content can still resemble a hidden key;
            # that residual is accepted, like a literal hidden-field placeholder value.
            for original, _, nested in group:
                # Number only the placeholder inside the key: the visible text around the hidden name stays readable.
                key = _numbered_key(original, names, ordinal)
                while key in reserved or key in output:
                    ordinal += 1
                    key = _numbered_key(original, names, ordinal)
                output[key] = nested
                reserved.add(key)
                ordinal += 1
        return output
    return value


def _redactor(hidden_names: Collection[str] | None, placeholder: str | None) -> _Redact:
    names = frozenset(normalize_hidden_name(str(n)) for n in hidden_names if n) if hidden_names else frozenset()
    if not names:
        return lambda value: value
    word = placeholder if placeholder is not None else _word(_MSG_HIDDEN)
    return lambda value: _redact_raw(value, names, word)


def _definition_value(value: Any, red: _Redact) -> str:
    """One value on one line, never ambiguous: None is the strings word, text is plain unless it could be mistaken for another
    kind of value (JSON, the none word, a line break or backslash), in which case it is quoted; everything else is canonical JSON.
    The quoting is decided on the raw value; what is shown is the REDACTED value, so encoding can never hide a name from the redaction."""
    none_word = _word(_MSG_DEF_NONE)
    if value is None:
        return none_word
    if isinstance(value, str):
        risky = value == none_word or value.startswith("(") or "\n" in value or "\r" in value or "\\" in value
        shown = red(value)
        return canonical_json(shown) if risky or _is_json(value) else shown
    return canonical_json(red(value))


def _definition_line(label: str, value: Any, red: _Redact) -> str:
    return f"{label}: {_definition_value(value, red)}"


def _other_label(key: str) -> str:
    return _word(_MSG_DEF_OTHER, key=key if _PLAIN_KEY.fullmatch(key) else canonical_json(key))


def _content_lines(content: dict[str, Any], red: _Redact) -> list[str]:
    ordered = [key for key in _CONTENT_LABELLED if key in content] + sorted(key for key in content if key not in _CONTENT_LABEL_IDS)
    return [
        _definition_line(_word(_CONTENT_LABEL_IDS[key]) if key in _CONTENT_LABEL_IDS else _other_label(red(key)), content[key], red)
        for key in ordered
    ]


def render_definition(item: "KnowledgeItem", hidden_names: Collection[str] | None = None, placeholder: str | None = None) -> str:
    """The one canonical text of what an item says, one `label: value` line per piece, driven by `DEFINITION_FIELDS` (every hashed
    field, and every key of `content` except the derived display keys, exactly as `definition_sha256` sees them).
    With no `hidden_names` it is the UNREDACTED identity text: equal exactly when equal `definition_sha256`, with no condition.
    With `hidden_names` (an empty collection means none) it is the owner text: every raw value is redacted BEFORE it is quoted or
    encoded, so no neighbouring character can protect a hidden name. Callers escape for their output format afterwards."""
    red = _redactor(hidden_names, placeholder)
    shown = item.model_dump(mode="json", include=set(DEFINITION_FIELDS))
    shown["content"] = {key: value for key, value in shown["content"].items() if key not in DERIVED_DISPLAY_CONTENT_KEYS}
    lines: list[str] = []
    for field in DEFINITION_FIELDS:
        value = shown[field]
        if field == "content":
            lines.extend(_content_lines(value, red))
        elif field == "grain":
            keys = value["keys"]
            lines.append(_definition_line(_word(_MSG_DEF_GRAIN_KEYS), keys if keys else None, red))
            lines.append(_definition_line(_word(_MSG_DEF_GRAIN_TIME), value["time_grain"], red))
        elif field in _FIELD_LABEL_IDS:
            lines.append(_definition_line(_word(_FIELD_LABEL_IDS[field]), value, red))
        else:
            lines.append(_definition_line(_other_label(red(field)), value, red))
    return _LINE_BREAK.join(lines)


def render_reading_line(item: "KnowledgeItem", hidden_names: Collection[str] | None = None, placeholder: str | None = None) -> str:
    """The readable formula, for reading only: a separate labelled line OUTSIDE the canonical text (it is derived, never hashed);
    empty when the item has none. Redacted like `render_definition` when `hidden_names` is given (raw value first, then encoded)."""
    value = item.content.get("formula_text")
    return "" if value is None else _definition_line(_word(_MSG_DEF_READING), value, _redactor(hidden_names, placeholder))


def build_provenance(
    content: dict[str, Any],
    inputs: Sequence[tuple[str, bytes | str, str | None]],
    formula_hash: str | None = None,
    dialect: str | None = None,
    sqlglot_version: str | None = None,
) -> Provenance:
    """Item hash over the content, every input hash and the formula facts; a str input is an already computed SHA-256."""
    hashes = [
        InputHash(name=name, sha256=sha256_hex(data) if isinstance(data, bytes) else data, hash_source=source)
        for name, data, source in inputs
    ]
    sources = sorted({h.hash_source for h in hashes if h.hash_source})
    body = {
        "content": content,
        "inputs": [h.model_dump(mode="json") for h in hashes],
        "formula_hash": formula_hash,
        "dialect": dialect,
        "sqlglot_version": sqlglot_version,
    }
    return Provenance(
        item_sha256=item_sha256(body),
        inputs=hashes,
        hash_source=sources[0] if len(sources) == 1 else None,
        formula_hash=formula_hash,
        dialect=dialect,
        sqlglot_version=sqlglot_version,
    )


def build_item(
    *,
    item_id: str,
    kind: str,
    subject: str,
    scope: dict[str, str],
    effective_from: _dt.date | None,
    effective_to: _dt.date | None,
    grain: Grain,
    additivity: str | None,
    authority: str,
    owner: str,
    trust_level: str | None,
    source: ItemSource | None,
    inputs: Sequence[tuple[str, bytes | str, str | None]],
    content: dict[str, Any],
    version: int = 1,
    formula_hash: str | None = None,
    dialect: str | None = None,
    sqlglot_version: str | None = None,
    usable: bool = True,
    unusable_reason: str | None = None,
    traceable: bool = True,
) -> KnowledgeItem:
    """Build one item; the content hash ignores id, source and dates; no source means stored with traceable=false."""
    shared = {
        "kind": kind, "subject": subject, "scope": scope, "grain": grain.model_dump(mode="json"), "additivity": additivity,
        "authority": authority, "owner": owner, "trust_level": trust_level, "content": content,
    }
    content_hash = item_sha256(shared)
    keep = traceable and source is not None
    provenance = None
    if keep:
        identity = {
            "item_id": item_id,
            "source": source.model_dump(mode="json") if source else None,
            "effective_from": effective_from.isoformat() if effective_from else None,
            "effective_to": effective_to.isoformat() if effective_to else None,
            "content_sha256": content_hash,
        }
        provenance = build_provenance(identity, inputs, formula_hash, dialect, sqlglot_version)
    return KnowledgeItem(
        item_id=item_id, kind=kind or _KIND_FALLBACK, subject=subject, scope=scope, effective_from=effective_from,
        effective_to=effective_to, grain=grain, additivity=additivity, authority=authority, owner=owner,  # type: ignore[arg-type]
        trust_level=trust_level, source=source, provenance=provenance, version=version, traceable=keep,  # type: ignore[arg-type]
        usable=usable, unusable_reason=unusable_reason, content=content, content_sha256=content_hash,
    )
