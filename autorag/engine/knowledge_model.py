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
from pathlib import Path
from typing import Any, Callable, Collection, Literal, Sequence, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autorag.engine import config as _config
from autorag.engine import unicode_fold_table as _fold_table
from autorag.engine.config import get_message

AUTHORITY_NAMES: tuple[str, ...] = ("verified_admin", "installed_pack", "authoritative_document", "data_evidence", "model_draft")
TRUST_LEVELS: tuple[str, ...] = ("verified", "inferred", "low", "conflicting", "not_usable")
# Source kinds of structure items (grain from a scan snapshot, relationship): `source.file` names the SQL source that owns them.
SOURCE_KIND_SNAPSHOT, SOURCE_KIND_RELATION = "snapshot", "relationship"
STRUCTURE_SOURCE_KINDS = frozenset({SOURCE_KIND_SNAPSHOT, SOURCE_KIND_RELATION})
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


def _expand(pairs: str) -> frozenset[str]:
    """Every character in the generated range table (a string of first/last character pairs)."""
    return frozenset(chr(code) for first, last in zip(pairs[0::2], pairs[1::2]) for code in range(ord(first), ord(last) + 1))


def _pair_map(pairs: str) -> dict[str, str]:
    return dict(zip(pairs[0::2], pairs[1::2]))


_IGNORABLE = _expand(_fold_table.IGNORABLE_RANGES)
_LEADING = _expand(_fold_table.HANGUL_LEADING_RANGES)
_VOWEL = _expand(_fold_table.HANGUL_VOWEL_RANGES)
_TRAILING = _expand(_fold_table.HANGUL_TRAILING_RANGES)
_TRAILING_TO_LEADING = _pair_map(_fold_table.TRAILING_TO_LEADING)
_LETTER_FOLDS = _pair_map(_fold_table.LETTER_FOLDS)
_IOTA_SUBSCRIPT = "\u0345"  # the one mark whose case fold is a letter (iota); handled by two matching modes
_SPACE = " "
_MARKS = ("Mn", "Mc", "Me")
_FORMAT = "Cf"
_UNASSIGNED = "Cn"  # not known to this Python's Unicode data: could be a mark added later, so it is invisible to the skeleton (fail closed)


def _is_mark(char: str) -> bool:
    return unicodedata.category(char) in _MARKS


def _is_droppable(char: str, keep_marks: bool = False) -> bool:
    """A mark, a format character, an unassigned code point or a default-ignorable character: invisible to the skeleton
    (`keep_marks`: marks are kept)."""
    return (_is_mark(char) and not keep_marks) or unicodedata.category(char) in (_FORMAT, _UNASSIGNED) or char in _IGNORABLE


def _strip(text: str, keep_iota: bool, keep_marks: bool) -> str:
    return "".join(char for char in text if not _is_droppable(char, keep_marks) or (keep_iota and char == _IOTA_SUBSCRIPT))


def _is_spacing_mark(decomposed: str, keep_iota: bool) -> bool:
    """A spacing form of a mark (U+309B, U+00B4 ...) decomposes to a space plus marks only; it has no skeleton."""
    return len(decomposed) > 1 and decomposed[0] == _SPACE and not _strip(decomposed[1:], keep_iota, False)


@functools.cache  # keys are (single character, two flags): at most four entries per distinct Unicode character seen (finite), never a customer string
def _skeleton_char(char: str, keep_iota: bool, keep_marks: bool = False) -> tuple[tuple[str, bool], ...]:
    """The skeleton of ONE source character: marks, format and default-ignorable characters dropped; NFKD, case fold, NFKD again and
    drop again until nothing changes; then the generated folds (trailing jamo to leading jamo, Hebrew final forms, Persian/Arabic
    kaf and yeh, dotless i); every white-space character is one space. Each item carries `True` when it came from a trailing jamo.
    `keep_iota` keeps U+0345 so that its case fold (iota) is part of the skeleton; the default drops it like any other mark.
    `keep_marks` keeps every mark: only for a hidden name made of nothing but marks (it has no ordinary skeleton)."""
    if char == _IOTA_SUBSCRIPT and not keep_iota and not keep_marks:
        return ()
    text = _strip(char, keep_iota, keep_marks)
    seen = {text}
    while True:
        decomposed = unicodedata.normalize("NFKD", text)
        if not keep_marks and _is_spacing_mark(decomposed, keep_iota):
            return ()
        folded = _strip(unicodedata.normalize("NFKD", _strip(decomposed, keep_iota, keep_marks).casefold()), keep_iota, keep_marks)
        if folded in seen:
            break
        seen.add(folded)
        text = folded
    return tuple(
        (_SPACE, False) if item.isspace() else (_TRAILING_TO_LEADING.get(item) or _LETTER_FOLDS.get(item, item), item in _TRAILING)
        for item in text
    )


@functools.cache
def _ascii_folds() -> tuple[dict[int, str], frozenset[str]]:
    """`_skeleton_char` of the ASCII characters as one table; a character that does not give exactly one plain character is left out."""
    table: dict[int, str] = {}
    for code in range(128):
        found = _skeleton_char(chr(code), False)
        if len(found) == 1 and len(found[0][0]) == 1 and not found[0][1]:
            table[code] = found[0][0]
    return table, frozenset(chr(code) for code in range(128) if code not in table)


def _skeleton(text: str, keep_iota: bool, keep_marks: bool = False) -> tuple[str, list[bool], list[int], list[int]]:
    """The skeleton of a whole text (concatenated per-character skeletons, white-space runs collapsed to one space), the
    trailing-jamo flag of each skeleton character and the source span [start, stop) each came from. Linear in the text length."""
    if text.isascii():  # most values: one character gives one character, nothing to walk through (same result as below)
        table, odd = _ascii_folds()
        if odd.isdisjoint(text):
            mapped = text.translate(table)
            if _SPACE + _SPACE not in mapped:
                size = len(mapped)
                return mapped, [False] * size, list(range(size)), list(range(1, size + 1))
    chars: list[str] = []
    flags: list[bool] = []
    starts: list[int] = []
    stops: list[int] = []
    for index, char in enumerate(text):
        for item, trailing in _skeleton_char(char, keep_iota, keep_marks):
            if item == _SPACE and chars and chars[-1] == _SPACE:
                stops[-1] = index + 1
                continue
            chars.append(item)
            flags.append(trailing)
            starts.append(index)
            stops.append(index + 1)
    return "".join(chars), flags, starts, stops


def _without_spacing_marks(name: str) -> str:
    """The name without a white-space character that is directly followed by a mark. NFKC turns a spacing mark (U+309B) into exactly
    that (space + combining mark), and the registry holds NFKC forms, so such a name must also be searched without that space."""
    return "".join(char for index, char in enumerate(name) if not (char.isspace() and index + 1 < len(name) and _is_mark(name[index + 1])))


def _is_ascii_word(char: str) -> bool:
    return char.isascii() and (char.isalnum() or char == "_")


def _hangul_class(char: str, trailing: bool) -> str:
    """L (leading), V (vowel) or T (trailing, even after its fold to a leading jamo) for a Hangul jamo; empty for anything else."""
    if trailing:
        return "T"
    if char in _LEADING:
        return "L"
    return "V" if char in _VOWEL else ""


def _edges_allow(name: tuple[str, list[bool]], text: tuple[str, list[bool]], position: int, before: int, after: int) -> bool:
    """Boundary rules in skeleton space. An ASCII letter, digit or underscore at a name edge must not touch another one (a whole
    identifier); Hangul jamo edges must not cut a syllable (a leading or vowel jamo must not be followed by a vowel, a vowel or
    trailing jamo not by a trailing one, a leading not by a leading; a name starting with a leading jamo must not follow a leading
    one, a name starting with a vowel must not follow a leading or vowel jamo). Every other edge is no boundary: over-redaction is
    accepted, a missed name is not. `before` / `after` are the neighbouring skeleton indexes (-1 / len(text) for none)."""
    chars, flags = name
    shown, shown_flags = text
    if _is_ascii_word(chars[0]) and before >= 0 and _is_ascii_word(shown[before]):
        return False
    if _is_ascii_word(chars[-1]) and after < len(shown) and _is_ascii_word(shown[after]):
        return False
    first = _hangul_class(chars[0], flags[0])
    if first and before >= 0:
        neighbour = _hangul_class(shown[before], shown_flags[before])
        if (first == "L" and neighbour == "L") or (first == "V" and neighbour in ("L", "V")):
            return False
    last = _hangul_class(chars[-1], flags[-1])
    if last and after < len(shown):
        neighbour = _hangul_class(shown[after], shown_flags[after])
        if (last in ("L", "V") and neighbour == "V") or (last in ("V", "T") and neighbour == "T") or (last == "L" and neighbour == "L"):
            return False
    return True


def _real_neighbours(shown: str, starts: list[int]) -> tuple[list[int], list[int]]:
    """For the iota matching mode: for every skeleton index, the nearest skeleton index before it / at or after it that does NOT come from
    a bare U+0345. That mark is invisible in the text, so for the boundary rules its neighbours are the characters around it. Linear."""
    count = len(starts)
    previous = [-1] * (count + 1)
    nearest = -1
    for index in range(count):
        previous[index] = nearest
        if shown[starts[index]] != _IOTA_SUBSCRIPT:
            nearest = index
    previous[count] = nearest
    following = [count] * (count + 1)
    nearest = count
    for index in range(count - 1, -1, -1):
        if shown[starts[index]] != _IOTA_SUBSCRIPT:
            nearest = index
        following[index] = nearest
    return previous, following


def _bare_iota_edges(spelled: str, starts: list[int]) -> tuple[int, int]:
    """For the iota matching mode: how many skeleton characters at the start and at the end of a hidden name come from a bare U+0345.
    They are matched but are not the name's edge. A name made only of such marks has no other edge: (0, 0)."""
    bare = [spelled[start] == _IOTA_SUBSCRIPT for start in starts]
    if all(bare):
        return 0, 0
    return bare.index(False), bare[::-1].index(False)


def _run_starts(flags: list[bool]) -> list[int]:
    """For every index, where the run of True flags ending at it begins (the index itself when its flag is False). Linear."""
    starts: list[int] = []
    for index, flag in enumerate(flags):
        starts.append(starts[index - 1] if flag and index and flags[index - 1] else index)
    return starts


def _first_false_from(flags: list[bool]) -> list[int]:
    """For every index, the first index at or after it whose flag is False (len(flags) when none). Linear."""
    ends = [len(flags)] * (len(flags) + 1)
    for index in range(len(flags) - 1, -1, -1):
        ends[index] = ends[index + 1] if flags[index] else index
    return ends


class _Reach:
    """How far a match may be extended over characters that belong to it but have no skeleton, computed once per text in linear time:
    to the right over every character with an empty skeleton; to the left over format, unassigned and default-ignorable characters,
    and, for a hidden name that itself starts with a mark, also over marks."""

    def __init__(self, shown: str) -> None:
        self.shown = shown
        self._right: dict[tuple[bool, bool], list[int]] = {}
        invisible = [unicodedata.category(c) in (_FORMAT, _UNASSIGNED) or c in _IGNORABLE for c in shown]
        self._plain = _run_starts(invisible)
        self._invisible = invisible
        self._with_marks: tuple[list[bool], list[int]] | None = None

    def extend(self, start: int, stop: int, name_starts_with_mark: bool, keep_iota: bool, keep_marks: bool) -> tuple[int, int]:
        key = (keep_iota, keep_marks)
        if key not in self._right:
            self._right[key] = _first_false_from([not _skeleton_char(c, keep_iota, keep_marks) for c in self.shown])
        stop = self._right[key][stop]
        if start:
            if name_starts_with_mark:
                if self._with_marks is None:
                    flags = [invisible or _is_mark(c) for invisible, c in zip(self._invisible, self.shown)]
                    self._with_marks = (flags, _run_starts(flags))
                flags, runs = self._with_marks
                start = runs[start - 1] if flags[start - 1] else start
            else:
                start = self._plain[start - 1] if self._invisible[start - 1] else start
        return start, stop


def redact_hidden(text: object, hidden_names: Collection[str], placeholder: str | None = None) -> str:
    """The one display-time redaction: every hidden name becomes the strings placeholder. Fail closed: a name that is shown in any
    spelling is hidden; a name that is hidden when it should not be is accepted.
    The caller passes names explicitly; an empty collection means none hidden.

    Both texts are reduced to a skeleton (`_skeleton_char`: marks, format and default-ignorable characters dropped, compatibility
    forms, case and the generated folds applied, white space collapsed) with a map back to the source characters, and the name's
    skeleton is searched in the text's. Boundaries are checked in skeleton space (`_edges_allow`); the redacted source span is
    extended over the invisible characters that belong to the match (`_extend_span`); overlapping or touching spans merge into one
    placeholder. Linear apart from the plain substring search per name."""
    shown = str(text)
    names = sorted({str(n) for n in hidden_names if n}, key=len, reverse=True)
    if not names or not shown:
        return shown
    return _replace_spans(shown, _hidden_matches(shown, names), placeholder)


_SkeletonOf = Callable[..., tuple[str, list[bool], list[int], list[int]]]
# names are few and repeat for every text they are searched in (their lists are only read, never changed)
_name_skeleton_of = functools.lru_cache(maxsize=4096)(_skeleton)


@functools.lru_cache(maxsize=4096)
def _joined_pattern(name_skeleton: str, substring_min_length: int) -> re.Pattern[str] | None:
    words = [w for w in _NAME_PARTS.split(name_skeleton) if w]
    if not words:
        return None  # a name with no letter or digit: `redact_hidden` finds it as written
    joined = r"[\W_]*".join(re.escape(w) for w in words)
    if sum(len(w) for w in words) < substring_min_length:
        joined = rf"(?<![^\W_]){joined}(?:s|\d+)?(?![^\W_])"
    return re.compile(joined)


def _hidden_matches(shown: str, names: Sequence[str], of_name: _SkeletonOf | None = None) -> list[tuple[int, int]]:
    """The source spans `redact_hidden` replaces (see there); `names` are non-empty, longest first."""
    of_name = of_name or _name_skeleton_of  # the skeleton of a NAME may be remembered by a caller with many texts
    modes = [False]
    if any(_skeleton_char(char, True) != _skeleton_char(char, False) for char in set(shown).union(*names)):
        modes.append(True)  # a U+0345 or a letter that decomposes to it: also match with its iota case fold
    matches: list[tuple[int, int]] = []
    pending: list[tuple[int, int, bool, bool, bool]] = []
    views: dict[tuple[bool, bool], tuple[str, list[bool], list[int], list[int], list[int] | None, list[int] | None]] = {}
    searches = [(name, name) for name in names]
    searches.extend((name, plain) for name in names if (plain := _without_spacing_marks(name)) != name)
    empty_names: set[str] = set()
    for keep_iota in modes:
        for name, spelled in searches:
            name_skeleton, name_flags, name_starts, _ = of_name(spelled, keep_iota)
            keep_marks = not name_skeleton  # a name made only of marks is searched with its marks
            if keep_marks:
                name_skeleton, name_flags, name_starts, _ = of_name(spelled, keep_iota, True)
                if not name_skeleton:
                    empty_names.add(name)  # only invisible characters: searched as the exact characters below
                    continue
            if (keep_iota, keep_marks) not in views:
                built = _skeleton(shown, keep_iota, keep_marks)
                near = _real_neighbours(shown, built[2]) if keep_iota else (None, None)
                views[(keep_iota, keep_marks)] = (*built, *near)
            skeleton, flags, starts, stops, previous, following = views[(keep_iota, keep_marks)]
            leading_mark = _is_mark(name[0])
            lead, trail = _bare_iota_edges(spelled, name_starts) if keep_iota and not keep_marks else (0, 0)
            core = (name_skeleton[lead:len(name_skeleton) - trail], name_flags[lead:len(name_flags) - trail])
            offset = 0
            while True:
                position = skeleton.find(name_skeleton, offset)
                if position < 0:
                    break
                offset = position + 1
                end = position + len(name_skeleton)
                # the boundary rules look at the name's real edges: a bare U+0345 at an edge of the name is part of the match, not an edge
                before = previous[position + lead] if previous is not None else position + lead - 1
                after = following[end - trail] if following is not None else end - trail
                if _edges_allow(core, (skeleton, flags), position + lead, before, after):
                    pending.append((starts[position], stops[end - 1], leading_mark, keep_iota, keep_marks))
    for name in empty_names:
        offset = 0
        while True:
            position = shown.find(name, offset)
            if position < 0:
                break
            offset = position + 1
            matches.append((position, position + len(name)))
    if pending:
        reach = _Reach(shown)
        matches.extend(reach.extend(*item) for item in pending)
    return matches


_NAME_PARTS = re.compile(r"[\W_]+")  # what separates the words of a name: white space, `_`, `-`, `.` and every other separator


def _joined_matches(shown: str, names: Sequence[str], substring_min_length: int,
                    of_name: _SkeletonOf | None = None) -> list[tuple[int, int]]:
    """The source spans of every name written with its words joined by any separators or by none ("cora_nilsen", "Cora-Nilsen",
    "CoraNilsen", "customer_id" as "Customer-ID"). Searched in the text's skeleton (`_skeleton`: compatibility forms such as fullwidth
    letters, case, marks and invisible characters folded exactly as in `redact_hidden`) and mapped back to the source characters, also
    over the invisible characters around the match (`_Reach`). A name of at least `substring_min_length` letters/digits is found
    anywhere, also inside a longer word ("customer_ids", "customerid2"); a shorter one only between word borders (the text's start or
    end, white space, `_` or any other separator), optionally followed by "s" or a number ("Al", "_Al_", "Als", "Al2"; never
    "Alpha"). Over-hiding is accepted, a missed name is not."""
    of_name = of_name or _name_skeleton_of  # the skeleton of a NAME may be remembered by a caller with many texts
    skeleton, _, starts, stops = _skeleton(shown, False)
    if not skeleton:
        return []
    reach: _Reach | None = None  # walks the whole text: only when something was found
    found: list[tuple[int, int]] = []
    for name in names:
        pattern = _joined_pattern(of_name(name, False)[0], substring_min_length)
        if pattern is None:
            continue
        for match in pattern.finditer(skeleton):
            if match.end() > match.start():
                reach = reach or _Reach(shown)
                found.append(reach.extend(starts[match.start()], stops[match.end() - 1], False, False, False))
    return found


def restricted_finder(hidden_names: Collection[str]) -> Callable[[object], list[tuple[int, int]]]:
    """`find_restricted` for many texts under the same names: the names and the length setting are read once (a settings read
    per member value made one question take minutes). The matching is the same."""
    names = sorted({str(n) for n in hidden_names if n}, key=len, reverse=True)
    minimum = int(_config.get_engine_setting("restricted_names", "substring_min_length")) if names else 0

    of_name = functools.cache(_skeleton)  # lives as long as this finder; only the names go through it

    def find(text: object) -> list[tuple[int, int]]:
        shown = str(text)
        if not names or not shown:
            return []
        return _hidden_matches(shown, names, of_name) + _joined_matches(shown, names, minimum, of_name)

    return find


def restricted_redactor(hidden_names: Collection[str], placeholder: str | None = None) -> Callable[[object], str]:
    """`redact_restricted` for many texts under the same names."""
    find = restricted_finder(hidden_names)
    return lambda text: _replace_spans(str(text), find(text), placeholder)


def find_restricted(text: object, hidden_names: Collection[str]) -> list[tuple[int, int]]:
    """THE one restricted-name finder of the answer path: the source spans of every hidden name in `text`, in any spelling. Used by
    `policy_gate.PolicyGate.redact_names` (every answer surface) and by the answer verifier (a draft that holds one is refused), so
    both always see the same names. It is `redact_hidden`'s matching (Unicode skeleton, identifier edges) plus the joined forms of
    `_joined_matches`; the length limit is the technical setting `restricted_names.substring_min_length` (engine settings file)."""
    return restricted_finder(hidden_names)(text)


def redact_restricted(text: object, hidden_names: Collection[str], placeholder: str | None = None) -> str:
    """`text` with every span `find_restricted` reports replaced by the placeholder (overlapping or touching spans merge)."""
    shown = str(text)
    return _replace_spans(shown, find_restricted(shown, hidden_names), placeholder)


def _replace_spans(shown: str, matches: Sequence[tuple[int, int]], placeholder: str | None) -> str:
    if not matches:
        return shown
    word = placeholder if placeholder is not None else get_message("MSG-KRP-HIDDEN-FIELD")
    chosen: list[list[int]] = []
    for start, stop in sorted(matches):
        if chosen and start <= chosen[-1][1]:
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
