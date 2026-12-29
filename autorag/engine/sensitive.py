"""Sensitive-column detection and masking for the structure scan (WO-G2-DISC S2, A1/A7/B1/B5, OWN-17).

The built-in floor (names + value patterns) lives in g1_config.yaml `sensitive_floor`; it cannot be switched off.
Admin keys `auto_build.sensitive_name_patterns` / `sensitive_value_patterns` only ADD to it.
Person names cannot be detected generically: that is a documented limit, not a bug.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import re
import unicodedata
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from numbers import Number
from typing import Any, NamedTuple

from autorag.engine.config import ConfigError, ConfigService, EngineConfig, get_engine_setting

_ARABIC_INDIC_START = ord("٠")
_EXT_ARABIC_INDIC_START = ord("۰")
_ASCII_DIGITS = "0123456789"
_LUHN_DOUBLED = tuple(int(c) for c in "0246813579")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATOR_RE = re.compile(r"[\W_]+", re.UNICODE)

_DIGIT_TABLE = {
    _ARABIC_INDIC_START + i: d for i, d in enumerate(_ASCII_DIGITS)
} | {_EXT_ARABIC_INDIC_START + i: d for i, d in enumerate(_ASCII_DIGITS)}


def normalize_digits(text: str) -> str:
    """Map Arabic-Indic digits to ASCII 1:1 (same length, so match spans stay valid)."""
    return text.translate(_DIGIT_TABLE)


def luhn_valid(digits: str) -> bool:
    """Luhn checksum over a digit string (every second digit from the right is doubled)."""
    double_flags = itertools.cycle((False, True))
    total = sum(_LUHN_DOUBLED[int(ch)] if dbl else int(ch) for ch, dbl in zip(reversed(digits), double_flags))
    return bool(digits) and total % len(_ASCII_DIGITS) == 0


def _plain_number_text(value: Any) -> str:
    """Text of a value for pattern checks. A float/Decimal that holds a whole number becomes its digit string (no ".0", no exponent)."""
    if isinstance(value, bool):
        return str(value)
    try:
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        if isinstance(value, Decimal) and value == value.to_integral_value():
            return str(int(value))
    except (ValueError, ArithmeticError):  # NaN / infinity: keep the plain text
        pass
    return str(value)


# Release classes of a result column (WO mask-at-release). A column the caller did not classify is treated as contact_data.
RELEASE_SECRET = "secret"
RELEASE_CONTACT = "contact_data"
RELEASE_PLAIN = "plain"
RELEASE_AGGREGATE = "aggregate"


def _is_typed_number(value: Any) -> bool:
    return isinstance(value, Number) and not isinstance(value, bool)


@dataclass(frozen=True)
class ColumnVerdict:
    """Outcome of the sensitivity pass for one column."""

    sensitive: bool
    reason: str | None  # class id: name / email / hex_hash / card / ... / admin_value; None when not sensitive
    match_share: float = 0.0


# "Hidden" reasons that only say nobody could judge the column. They never make another column private.
UNJUDGED_REASONS = frozenset({"too_few_values", "not_checked", "value_check_failed"})


def column_key(name: str) -> str:
    """One column name, however it is written: CallerID, caller_id and "caller id" are the same column."""
    return _SEPARATOR_RE.sub("", unicodedata.normalize("NFKC", str(name))).casefold()


class SensitivePolicy:
    """Effective policy = built-in floor + admin add-ons (never fewer than the floor)."""

    def __init__(
        self,
        *,
        floor_name_tokens: Sequence[str],
        admin_name_tokens: Sequence[str],
        floor_value_patterns: dict[str, str],
        admin_value_patterns: Sequence[str],
        card_pattern: str,
        opaque_id_pattern: str,
        value_match_min_share: float,
        mask_token: str,
        floor_whole_tokens: Sequence[str] = (),
        secret_name_tokens: Sequence[str] = (),
        secret_whole_tokens: Sequence[str] = (),
        secret_value_ids: Sequence[str] = (),
    ) -> None:
        self._secret_name_tokens = tuple(str(t).lower() for t in secret_name_tokens if str(t).strip())
        self._secret_whole_tokens = tuple(str(t).lower() for t in secret_whole_tokens if str(t).strip())
        self._secret_value_ids = frozenset(str(t) for t in secret_value_ids)
        self._floor_whole_tokens = tuple(dict.fromkeys(str(t).lower() for t in floor_whole_tokens if str(t).strip()))
        self._floor_name_tokens = tuple(dict.fromkeys(str(t).lower() for t in floor_name_tokens if str(t).strip()))
        admin_tokens = tuple(str(t).strip().lower() for t in admin_name_tokens if str(t).strip())
        self._name_tokens = tuple(dict.fromkeys(self._floor_name_tokens + admin_tokens))
        self._floor_value_ids = tuple(floor_value_patterns)
        compiled: dict[str, re.Pattern[str]] = {k: re.compile(v) for k, v in floor_value_patterns.items()}
        for idx, raw in enumerate(admin_value_patterns):
            if str(raw).strip():
                compiled[f"admin_value_{idx}"] = re.compile(str(raw))
        self._value_patterns = compiled
        self._card = re.compile(card_pattern)
        self._opaque = re.compile(opaque_id_pattern)
        self._min_share = float(value_match_min_share)
        self._mask_token = str(mask_token)

    @property
    def mask_token(self) -> str:
        """The text `mask_text` puts where it took a value out (`discovery_catalog.mask_token`)."""
        return self._mask_token

    @property
    def floor_whole_tokens(self) -> tuple[str, ...]:
        """Floor words that count only as a whole word of the column name (so "pin" never matches "shipping")."""
        return self._floor_whole_tokens

    @property
    def floor_name_tokens(self) -> tuple[str, ...]:
        return self._floor_name_tokens

    @property
    def effective_name_tokens(self) -> tuple[str, ...]:
        return self._name_tokens

    @property
    def floor_value_ids(self) -> tuple[str, ...]:
        return self._floor_value_ids

    @property
    def effective_value_ids(self) -> tuple[str, ...]:
        return tuple(self._value_patterns) + ("card",)

    @property
    def secret_value_ids(self) -> frozenset[str]:
        return self._secret_value_ids

    def name_match(self, column_name: str) -> bool:
        """Latin tokens must start a word; non-ASCII (Arabic) tokens may sit anywhere in a word (article/prefix safe)."""
        spaced = _SEPARATOR_RE.sub(" ", _CAMEL_RE.sub(" ", str(column_name))).lower()
        words = spaced.split()
        for tok in self._floor_whole_tokens:
            parts = _SEPARATOR_RE.sub(" ", tok).split()  # "contact_no" is a phrase: its words must follow each other
            if parts and any(words[i : i + len(parts)] == parts for i in range(len(words) - len(parts) + 1)):
                return True
        return any(
            (tok in w) if not tok.isascii() else w.startswith(tok) for tok in self._name_tokens for w in words if tok
        )

    def _secret_name_match(self, column_name: str) -> bool:
        words = _SEPARATOR_RE.sub(" ", _CAMEL_RE.sub(" ", str(column_name))).lower().split()
        if any(w in self._secret_whole_tokens for w in words):
            return True
        for token in self._secret_name_tokens:
            parts = _SEPARATOR_RE.sub(" ", _CAMEL_RE.sub(" ", token)).lower().split()
            if len(parts) > 1:
                if any(words[i : i + len(parts)] == parts for i in range(len(words) - len(parts) + 1)):
                    return True
            elif parts and any(word.startswith(parts[0]) for word in words):
                return True
        return False

    def secret_name(self, name: str) -> bool:
        """A secret by its name (password, token, pin): it reads like a word nothing is called, never as protected."""
        return self._secret_name_match(name)

    def release_class(self, column_name: str, values: Iterable[Any]) -> str:
        """Release class of one result column: secret / contact_data / plain.

        A column of typed numbers is judged by its NAME only: a 10-digit total and a phone stored as a number look alike,
        so a digit pattern never decides (the name floor does). Text is judged by name and value classes.
        """
        sample = [v for v in values if v is not None]
        if self._secret_name_match(column_name):
            return RELEASE_SECRET
        if sample and all(_is_typed_number(v) for v in sample):
            return RELEASE_CONTACT if self.name_match(column_name) else RELEASE_PLAIN
        texts = [v if isinstance(v, str) else _plain_number_text(v) for v in sample]
        counts: dict[str, int] = {}
        for v in texts:
            cid = self.value_class(v)
            if cid is not None:
                counts[cid] = counts.get(cid, 0) + 1
        if sample and sum(n for c, n in counts.items() if c in self._secret_value_ids or c == "card") / len(sample) >= self._min_share:
            return RELEASE_SECRET
        return RELEASE_CONTACT if self.classify_column(column_name, texts).sensitive else RELEASE_PLAIN

    @staticmethod
    def _origin_class(origin: Any) -> str | None:
        """Class from a result column's origin. None = no origin entry at all. Anything unclear fails closed (secret)."""
        if origin is None:
            return None
        known = {RELEASE_SECRET, RELEASE_CONTACT, RELEASE_PLAIN}
        function = origin.get("function") if isinstance(origin, Mapping) else None
        source_classes = origin.get("source_classes") if isinstance(origin, Mapping) else None
        normalized = " ".join(function.upper().replace("_", " ").split()) if isinstance(function, str) else ""
        if normalized in {"COUNT", "COUNT DISTINCT"}:
            return RELEASE_AGGREGATE
        source_values = tuple(source_classes.values()) if isinstance(source_classes, Mapping) else ()
        if not normalized or not source_values or RELEASE_SECRET in source_values or any(v not in known for v in source_values):
            return RELEASE_SECRET  # explicit secret wins; missing function/sources or an unknown class must never release
        if RELEASE_CONTACT in source_values:
            strictest = RELEASE_CONTACT
        else:
            strictest = RELEASE_PLAIN
        if normalized in {"SUM", "AVG"} and strictest == RELEASE_PLAIN:
            return RELEASE_AGGREGATE
        return strictest

    def classify_result(
        self,
        rows: Sequence[dict[str, Any]],
        aggregate_origins: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, str]:
        """Classify result columns; only a known COUNT or all-plain SUM/AVG origin gets aggregate treatment.

        Any other origin class is combined with the ordinary name/value class: the stricter one wins.
        """
        origins = aggregate_origins or {}
        names: list[str] = []
        for row in rows:
            for k in row:
                if str(k) not in names:
                    names.append(str(k))
        rank = {RELEASE_PLAIN: 0, RELEASE_CONTACT: 1, RELEASE_SECRET: 2}
        out: dict[str, str] = {}
        for n in names:
            origin_class = self._origin_class(origins.get(n))
            if origin_class == RELEASE_AGGREGATE:
                out[n] = origin_class
                continue
            ordinary = self.release_class(n, (r.get(n) for r in rows))
            out[n] = ordinary if origin_class is None else max((origin_class, ordinary), key=lambda c: rank.get(c, 2))
        return out

    def mask_known(self, text: str, known: Iterable[str]) -> str:
        """Replace every whole-word occurrence of a known sensitive value inside free text."""
        values = sorted({normalize_digits(k) for k in known if k}, key=len, reverse=True)
        if not values:
            return text
        pattern = "(?<![A-Za-z0-9])(?:" + "|".join(re.escape(v) for v in values) + ")(?![A-Za-z0-9])"
        original = str(text)
        norm = normalize_digits(original)
        out: list[str] = []
        cursor = 0
        for m in re.finditer(pattern, norm, flags=re.IGNORECASE):
            out.append(original[cursor : m.start()])
            out.append(self._mask_token)
            cursor = m.end()
        out.append(original[cursor:])
        return "".join(out)

    def value_class(self, value: Any) -> str | None:
        """Class id when the WHOLE value looks like a secret/contact value, else None."""
        if value is None:
            return None
        text = normalize_digits(_plain_number_text(value)).strip()
        if not text:
            return None
        for cid, pat in self._value_patterns.items():
            if pat.fullmatch(text):
                return cid
        card = self._card.fullmatch(text)
        if card and luhn_valid(re.sub(r"\D", "", text)):
            return "card"
        return None

    def classify_column(self, column_name: str, values: Iterable[Any]) -> ColumnVerdict:
        """Sensitivity pass: name first, then value classes over the sampled non-NULL values."""
        sample = [v for v in values if v is not None]
        if self.name_match(column_name):
            return ColumnVerdict(True, "name", 1)
        if not sample:
            return ColumnVerdict(False, None, 0.0)
        counts: dict[str, int] = {}
        for v in sample:
            cid = self.value_class(v)
            if cid is not None:
                counts[cid] = counts.get(cid, 0) + 1
        if counts:
            best = max(counts, key=lambda k: counts[k])
            share = sum(counts.values()) / len(sample)
            if share >= self._min_share:
                return ColumnVerdict(True, best, share)
        return ColumnVerdict(False, None, 0.0)

    def is_opaque_id_column(self, values: Sequence[Any], min_distinct_share: float) -> bool:
        """B1(a): identifier-like codes (letters+digits) with a high distinct share. Exemptions are applied by the caller."""
        sample = [str(v) for v in values if v is not None]
        if not sample:
            return False
        coded = sum(1 for v in sample if self._opaque.fullmatch(v))
        distinct_share = len(set(sample)) / len(sample)
        return coded / len(sample) >= self._min_share and distinct_share >= float(min_distinct_share)

    def match_spans(self, text: str) -> list[tuple[int, int]]:
        """Every single match (start, end) of the masking patterns, sorted, in positions of ``text`` itself.

        This is the one core of ``mask_text``: digits are normalised 1:1 (same length), so no position moves.
        """
        norm = normalize_digits(str(text))
        spans: list[tuple[int, int]] = []
        for pat in self._value_patterns.values():
            spans.extend((m.start(), m.end()) for m in pat.finditer(norm))
        for m in self._card.finditer(norm):
            if luhn_valid(re.sub(r"\D", "", m.group(0))):
                spans.append((m.start(), m.end()))
        spans.sort()
        return spans

    def mask_text(self, text: str) -> str:
        """Mask email/phone/card/hash/ID substrings inside free text (view text, comments, samples)."""
        original = str(text)
        spans = self.match_spans(original)
        if not spans:
            return original
        merged: list[list[int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        out: list[str] = []
        cursor = 0
        for start, end in merged:
            out.append(original[cursor:start])
            out.append(self._mask_token)
            cursor = end
        out.append(original[cursor:])
        return "".join(out)

    def mask_value(self, value: Any, *, whole: bool) -> Any:
        """Whole-value mask for sensitive columns; substring mask otherwise. NULL stays NULL."""
        if value is None:
            return None
        if whole:
            return self._mask_token
        return self.mask_text(str(value))


def build_policy(config: EngineConfig, config_service: ConfigService | None = None) -> SensitivePolicy:
    """Floor from g1_config.yaml + admin add-ons from the auto_build keys."""
    svc = config_service or ConfigService()
    floor_tokens = svc.engine_setting("sensitive_floor", "name_tokens")
    floor_values = svc.engine_setting("sensitive_floor", "value_patterns")
    if not isinstance(floor_tokens, list) or not isinstance(floor_values, dict):
        raise ConfigError(svc.get_message("MSG-DISC-01"))
    try:
        return SensitivePolicy(
            floor_name_tokens=floor_tokens,
            admin_name_tokens=list(config.get("auto_build.sensitive_name_patterns") or []),
            floor_value_patterns={str(k): str(v) for k, v in floor_values.items()},
            admin_value_patterns=list(config.get("auto_build.sensitive_value_patterns") or []),
            card_pattern=str(svc.engine_setting("sensitive_floor", "card_pattern")),
            opaque_id_pattern=str(svc.engine_setting("sensitive_floor", "opaque_id_pattern")),
            value_match_min_share=float(svc.engine_setting("sensitive_floor", "value_match_min_share")),
            mask_token=str(svc.engine_setting("discovery_catalog", "mask_token")),
            floor_whole_tokens=list(svc.engine_setting("sensitive_floor", "whole_name_tokens")),
            secret_name_tokens=list(svc.engine_setting("sensitive_floor", "secret_name_tokens")),
            secret_whole_tokens=list(svc.engine_setting("sensitive_floor", "secret_whole_tokens")),
            secret_value_ids=list(svc.engine_setting("sensitive_floor", "secret_value_ids")),
        )
    except re.error as exc:
        raise ConfigError(svc.get_message("MSG-DISC-02", error_type=type(exc).__name__)) from exc


def build_floor_policy(config_service: ConfigService | None = None) -> SensitivePolicy:
    """Floor-only policy (no admin add-ons): the minimum masking that can never be switched off."""
    svc = config_service or ConfigService()
    floor_tokens = svc.engine_setting("sensitive_floor", "name_tokens")
    floor_values = svc.engine_setting("sensitive_floor", "value_patterns")
    if not isinstance(floor_tokens, list) or not isinstance(floor_values, dict):
        raise ConfigError(svc.get_message("MSG-DISC-01"))
    try:
        return SensitivePolicy(
            floor_name_tokens=floor_tokens,
            admin_name_tokens=[],
            floor_value_patterns={str(k): str(v) for k, v in floor_values.items()},
            admin_value_patterns=[],
            card_pattern=str(svc.engine_setting("sensitive_floor", "card_pattern")),
            opaque_id_pattern=str(svc.engine_setting("sensitive_floor", "opaque_id_pattern")),
            value_match_min_share=float(svc.engine_setting("sensitive_floor", "value_match_min_share")),
            mask_token=str(svc.engine_setting("discovery_catalog", "mask_token")),
            floor_whole_tokens=list(svc.engine_setting("sensitive_floor", "whole_name_tokens")),
            secret_name_tokens=list(svc.engine_setting("sensitive_floor", "secret_name_tokens")),
            secret_whole_tokens=list(svc.engine_setting("sensitive_floor", "secret_whole_tokens")),
            secret_value_ids=list(svc.engine_setting("sensitive_floor", "secret_value_ids")),
        )
    except re.error as exc:
        raise ConfigError(svc.get_message("MSG-DISC-02", error_type=type(exc).__name__)) from exc


# ---- hidden fields: "hidden" covers the VALUES, not only the field name ---------------------------
# Shared by every path that builds text from source rows or releases an answer (G5 refresh; G4 reuses it).
# Free-text documents are NOT covered here (named limit; G9 patterns).

_WORD_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_KEY_ID_LABEL = b"autorag-mark-key-id"


def hidden_key(name: str) -> str:
    """Comparison form of a field name on a hide list."""
    return unicodedata.normalize("NFKC", str(name)).casefold()


def split_hidden_row(
    row: Mapping[str, Any], hidden_names: Collection[str], *, key_column: str, ordinal: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split one source row BEFORE any text is built: (what the item builder may see, the withheld values).

    A hidden field reaches the builder as "". A hidden key column becomes a position number (`h<ordinal>`),
    so item ids stay unique without carrying a value.
    """
    hidden = {hidden_key(n) for n in hidden_names}
    allowed: dict[str, Any] = {}
    withheld: dict[str, Any] = {}
    for name, value in row.items():
        if hidden_key(name) not in hidden:
            allowed[name] = value
            continue
        withheld[name] = value
        allowed[name] = f"h{ordinal}" if hidden_key(name) == hidden_key(key_column) else ""
    return allowed, withheld


def _word_tokens(value: Any) -> list[str]:
    return _WORD_TOKEN_RE.findall(unicodedata.normalize("NFKC", str(value)).casefold())


def _digest(salt: str, tokens: Sequence[str]) -> str:
    return hashlib.sha256((salt + " ".join(tokens)).encode("utf-8")).hexdigest()


def mark_key_id(secret: bytes) -> str:
    """Public id of a mark secret (an HMAC of a fixed label): tells which secret made a stored mark without revealing it."""
    return hmac.new(secret, _KEY_ID_LABEL, hashlib.sha256).hexdigest()[:16]


def keyed_mark(secret: bytes, prefix: str, text: str) -> str:
    """`prefix` + key id + HMAC-SHA256 of `text` under the per-store secret.

    Same keyed-hash mechanism as the G9 signed tokens (stdlib `hmac` + sha256, vault-held key): WO-G9-SEC-plan-v2.md:38,57.
    A guess at a raw value cannot be checked without the secret."""
    return f"{prefix}{mark_key_id(secret)}-{hmac.new(secret, text.encode('utf-8'), hashlib.sha256).hexdigest()}"


def is_below_release_check(value: Any, min_length: int) -> bool:
    """Short or short-numeric values are not searched for in answer text (they would block ordinary answers)."""
    return len("".join(_word_tokens(value))) < min_length


def hidden_value_record(values: Iterable[Any], salt: str, *, min_length: int) -> dict[str, Any]:
    """Salted digests of withheld values, safe to store with a generation (no value is written)."""
    digests: set[str] = set()
    lengths: set[int] = set()
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        tokens = _word_tokens(value)
        if tokens and not is_below_release_check(value, min_length):
            lengths.add(len(tokens))
            digests.add(_digest(salt, tokens))
    return {"salt": salt, "lengths": sorted(lengths), "digests": sorted(digests)}


def contains_hidden_value(text: str, record: Mapping[str, Any]) -> bool:
    """True when a withheld value appears in `text` as whole words. Short values can over-refuse (fail closed)."""
    digests = set(record["digests"])
    if not digests:
        return False
    salt = str(record["salt"])
    tokens = _word_tokens(text)
    return any(
        _digest(salt, tokens[start : start + size]) in digests
        for size in record["lengths"]
        for start in range(len(tokens) - size + 1)
    )



def cut_hidden_values(text: str, record: Mapping[str, Any], marker: str) -> str:
    """`text` with every whole-word run that equals a withheld value replaced by `marker` (the rest of the text stays)."""
    digests = set(record["digests"])
    if not digests:
        return text
    salt = str(record["salt"])
    words = [(m.start(), m.end(), _word_tokens(m.group())) for m in _WORD_TOKEN_RE.finditer(text)]
    flat = [(token, index) for index, (_, _, tokens) in enumerate(words) for token in tokens]
    spans: list[tuple[int, int]] = []
    for size in record["lengths"]:
        for start in range(len(flat) - size + 1):
            window = flat[start : start + size]
            if _digest(salt, [token for token, _ in window]) in digests:
                spans.append((words[window[0][1]][0], words[window[-1][1]][1]))
    if not spans:
        return text
    spans.sort()
    out: list[str] = []
    cursor = 0
    for first, last in spans:
        if first < cursor:
            cursor = max(cursor, last)
            continue
        out.append(text[cursor:first])
        out.append(marker)
        cursor = last
    out.append(text[cursor:])
    return "".join(out)

# ---- stored items carry neither the VALUE nor the NAME of a hidden field ----------------------------
# split_hidden_row hands the item builder "" for a hidden field (builders may need the slot). Before an item is
# stored, the slot is removed completely, at every level: "" cannot be told apart from a value that is really empty.

_NAME_KEYS = ("name", "column", "field", "measure", "dimension")
_VALUE_KEYS = ("values", "value", "sample")  # words for "the values": never a value themselves, what is under them is
_ANSWER_TEXT_KEY = "text"  # the one content key an answer is built from (knowledge_refresh._release); Rule 2a keeps only it
_SCOPE_JOIN_KEY = "source_id"  # the join key of a scope: app-set, never a value
_DROP = object()
Taken = list[tuple[str, Any]]


class Words(NamedTuple):
    """The key words of the walk (settings `item_gate`): a word as a KEY is no value; what stands UNDER it usually is."""

    key: frozenset[str]        # structure_words: key text of these is no value
    fixed: frozenset[str]      # short_fixed_words: the content under them is not collected either (removed with the entry)
    technical: frozenset[str]  # schema_technical_keys: skipped only inside a hidden field's entry of the top-level schema block
    known: frozenset[str]      # field names we know (hidden and selected): the content of a name/column/field key that is one

    @property
    def key_text_free(self) -> frozenset[str]:
        return self.key | self.fixed | self.technical | frozenset(_VALUE_KEYS) | frozenset(_NAME_KEYS)


def key_words(known_fields: Collection[str] = ()) -> Words:
    def listed(name: str) -> frozenset[str]:
        return frozenset(str(k) for k in get_engine_setting("item_gate", name))

    return Words(
        listed("structure_words"), listed("short_fixed_words"), listed("schema_technical_keys"),
        frozenset(hidden_key(str(n)) for n in known_fields),
    )


def _is_hidden_text(text: Any, hidden: frozenset[str]) -> bool:
    """True when `text` is a hidden field name, in ANY spelling the display redaction (`knowledge_model.redact_hidden`) treats
    as that name (invisible characters, brackets, case ...): nothing alphanumeric is left once the hidden names are cut out.
    The walk and the display use the SAME test, so a name that is masked on screen is also a name for the walk (finding 4)."""
    if not isinstance(text, str) or not hidden:
        return False
    if hidden_key(text.strip()) in hidden:
        return True
    if not any(ch.isalnum() for ch in text):
        return False
    from autorag.engine import knowledge_model as km  # lazy: knowledge_model is the display-side owner of the redaction

    # No cache on purpose: a cache would keep raw source strings (hidden values among them) in memory after the walk.
    return not any(ch.isalnum() for ch in km.redact_hidden(text, sorted(hidden), placeholder=""))


def _hidden_name_of(value: Mapping[Any, Any], hidden: frozenset[str]) -> str | None:
    """The hidden field an entry describes (its name/column/field/... entry), or None."""
    for k in _NAME_KEYS:
        if isinstance(value.get(k), str) and _is_hidden_text(value[k], hidden):
            return str(value[k])
    return None


def _entry_hidden_name(value: Mapping[Any, Any], hidden: frozenset[str]) -> str | None:
    """The hidden field a NESTED entry is about: its name/column/field/... entry, or any other direct string value that is a
    hidden field name ({"key": "customer_id", "value": "Cedar"}; finding 5). Not used at the top level (a scope note naming a
    field does not make the whole item about it)."""
    named = _hidden_name_of(value, hidden)
    if named is not None:
        return named
    for inner in value.values():
        if _is_hidden_text(inner, hidden):
            return str(inner)
    return None


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (Mapping, list, tuple))


def _collect(
    value: Any, taken: Taken | None, name: str, hidden: frozenset[str], words: Words, technical_here: frozenset[str] = frozenset()
) -> None:
    """THE one collecting function. Everything below `value` belongs to the hidden field `name` and is its VALUE: every scalar and
    every mapping KEY, at any depth, also under text / row / where / meaning / schema ... Exceptions:
      - key TEXT that is a listed word or a known field name (`words.known`);
      - a single scalar under unit / grain / variant / direction (short fixed words; dicts/lists under them are collected);
      - the content of name / column / field / measure / dimension when it is a field name we know (`words.known`);
      - `technical_here` (type, nullable, ...): only a single scalar under the keys of a hidden field's entry in the top-level
        schema block (dicts/lists under them are collected, finding 9)."""
    if taken is None:
        return
    if isinstance(value, Mapping):
        for key, inner in value.items():
            text = str(key)
            if (text in technical_here or text in words.fixed) and _is_scalar(inner):
                continue
            if text in _NAME_KEYS and isinstance(inner, str) and (hidden_key(inner.strip()) in words.known or _is_hidden_text(inner, hidden)):
                continue
            if (
                text not in words.key_text_free and hidden_key(text.strip()) not in words.known and not _is_hidden_text(text, hidden)
                and not isinstance(key, bool)
            ):
                taken.append((name, key))
            _collect(inner, taken, name, hidden, words)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            _collect(inner, taken, name, hidden, words)
    elif value is not None and not isinstance(value, bool) and not _is_hidden_text(value, hidden):  # a hidden NAME is no value
        taken.append((name, value))


def definition_source_kinds() -> frozenset[str]:
    """Item source.kind values from a pack or company definition (never from data rows)."""
    return frozenset(str(k) for k in get_engine_setting("item_gate", "definition_source_kinds"))


def is_definition_source(source: Any) -> bool:
    """True only when `source.kind` is on `item_gate.definition_source_kinds` (pack / company definition)."""
    return source is not None and str(getattr(source, "kind", "")) in definition_source_kinds()


def _element_name(value: Any) -> str | None:
    """The field name a list element stands for: a plain string, or an entry with a name/column/field/... string."""
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        for k in _NAME_KEYS:
            if isinstance(value.get(k), str):
                return str(value[k])
    return None


def name_list(value: Any) -> list[str] | None:
    """THE one "list of names" (K2): a non-empty list whose every element is a string or a name entry ({"name": ...}).
    Returns the names in order, else None. Used by both table checks, for content and scope alike."""
    if not isinstance(value, (list, tuple)) or not value:
        return None
    names = [_element_name(v) for v in value]
    return None if any(n is None for n in names) else [str(n) for n in names]


def _is_field_element(value: Any, known: frozenset[str], hidden: frozenset[str]) -> bool:
    """True when a list element is a field name we know (or a name entry holding one), never a value."""
    name = _element_name(value)
    return name is not None and (hidden_key(name.strip()) in known or _is_hidden_text(name, hidden))


def _names_hidden(node: Any, hidden: frozenset[str]) -> bool:
    if isinstance(node, str):
        return _is_hidden_text(node, hidden)
    if isinstance(node, Mapping):
        if any(_is_hidden_text(str(k), hidden) for k in node):
            return True
        if _hidden_name_of(node, hidden) is not None:
            return True
        return any(_names_hidden(v, hidden) for v in node.values())
    if isinstance(node, (list, tuple)):
        names = name_list(node)
        if names is not None and any(_is_hidden_text(n, hidden) for n in names):
            return True
        return any(_names_hidden(v, hidden) for v in node)
    return False


def _has_data_list_of_lists(
    node: Any, known: frozenset[str], hidden: frozenset[str], excluded_paths: frozenset[tuple[str, ...]],
    path: tuple[str, ...] = (),
) -> bool:
    """A list that holds at least one list (rows), and a row element that is not a known field name (finding 6: a row list
    mixed with other elements counts too)."""
    if isinstance(node, Mapping):
        return any(_has_data_list_of_lists(v, known, hidden, excluded_paths, (*path, str(k)))
                   for k, v in node.items())
    if isinstance(node, (list, tuple)):
        if path in excluded_paths:
            return False
        rows = [row for row in node if isinstance(row, (list, tuple))]
        if rows and any(not _is_field_element(el, known, hidden) for row in rows for el in row):
            return True
        return any(_has_data_list_of_lists(v, known, hidden, excluded_paths, (*path, str(i)))
                   for i, v in enumerate(node))
    return False


def _collect_lists(
    node: Any, hidden: frozenset[str], names_out: list[tuple[Any, list[str]]], flat_out: list[Any],
    in_hidden_entry: bool = False, *, excluded_paths: frozenset[tuple[str, ...]] = (), path: tuple[str, ...] = (),
) -> None:
    """Every list of names and every flat list (not made only of lists) anywhere below `node`. A list that stands directly inside
    an entry ABOUT a hidden field is collected with that entry by the walk, so it is not counted as a parallel list."""
    if isinstance(node, Mapping):
        about_hidden = _hidden_name_of(node, hidden) is not None
        for key, value in node.items():
            _collect_lists(value, hidden, names_out, flat_out, about_hidden, excluded_paths=excluded_paths,
                           path=(*path, str(key)))
    elif isinstance(node, (list, tuple)):
        if path in excluded_paths:
            return
        names = name_list(node)
        if names is not None:
            names_out.append((node, names))
        if node and not in_hidden_entry and not all(isinstance(el, (list, tuple)) for el in node):
            flat_out.append(node)
        for index, value in enumerate(node):
            _collect_lists(value, hidden, names_out, flat_out, excluded_paths=excluded_paths,
                           path=(*path, str(index)))


def _scope_names(scope: Mapping[Any, Any], known: frozenset[str], hidden: frozenset[str]) -> list[str]:
    """The field names a scope lists in its string values (join key left out): K2 "names in the scope". Only counted as a list of
    names when it has at least two field names (one name entry is the scope's own subject, handled by the walk)."""
    names = [str(_element_name(v)) for k, v in scope.items() if k != _SCOPE_JOIN_KEY and _is_field_element(v, known, hidden)]
    return names if len(names) >= 2 else []


def _has_flat_parallel_list(
    content: Mapping[Any, Any], scope: Mapping[Any, Any], hidden: frozenset[str], known: frozenset[str],
    excluded_paths: frozenset[tuple[str, ...]] = (),
) -> bool:
    """Rule 3 (fix19b) + K2 + finding 7: a list of names holding a hidden name (strings or entries, in content or scope, or the
    scope's own field names) plus a flat list of the SAME length ANYWHERE in content or scope that holds anything other than
    known field names."""
    names_out: list[tuple[Any, list[str]]] = []
    flat_out: list[Any] = []
    _collect_lists(content, hidden, names_out, flat_out, excluded_paths=excluded_paths)
    _collect_lists(scope, hidden, names_out, flat_out, excluded_paths=excluded_paths)
    scope_list = _scope_names(scope, known, hidden)
    if scope_list:
        names_out.append((None, scope_list))
    for owner, names in names_out:
        if not any(_is_hidden_text(n, hidden) for n in names):
            continue
        for other in flat_out:
            if other is owner or len(other) != len(names):
                continue
            if any(not _is_field_element(el, known, hidden) for el in other):
                return True
    return False


def has_hidden_table_form(
    content: Mapping[Any, Any],
    scope: Mapping[Any, Any],
    hidden_names: Collection[str],
    known_fields: Collection[str] = (),
    excluded_paths: Collection[tuple[str, ...]] = (),
) -> bool:
    """True when an item has an unsafe table form (Rule 2 + Rule 3, top PM 2026-12-22, Dr.RAG audit 30; K2; findings 6, 7):
    - a hidden field is named anywhere (string, key, list of names or name entry) in `content` or `scope`, AND a list anywhere
      holds a list (a row) with at least one element that is not a known field name; OR
    - a list of names (strings or entries, in content or scope, or the scope's own field names) contains a hidden name, and a
      flat list of the same length anywhere in content or scope holds anything other than known field names.
    Nothing is guessed by position: callers refuse the item with MSG-PRV-01."""
    hidden = frozenset(hidden_key(n) for n in hidden_names if str(n).strip())
    if not hidden:
        return False
    paths = frozenset(excluded_paths)
    known = frozenset(hidden_key(str(n).strip()) for n in known_fields if str(n).strip()) | hidden
    both = (content, scope)
    if _names_hidden(both, hidden) and (
        _has_data_list_of_lists(content, known, hidden, paths)
        or _has_data_list_of_lists(scope, known, hidden, frozenset())
    ):
        return True
    return _has_flat_parallel_list(content, scope, hidden, known, paths)


def about_hidden_field(
    content: Mapping[Any, Any], scope: Mapping[Any, Any], hidden_names: Collection[str]
) -> str | None:
    """The hidden field an item is about (from its content's own name entry or its scope), or None."""
    hidden = frozenset(hidden_key(n) for n in hidden_names if str(n).strip())
    if not hidden:
        return None
    return _hidden_name_of(content, hidden) or _hidden_name_of(scope, hidden)


def _clean_hidden(
    value: Any, hidden: frozenset[str], redact: Callable[[str], str | None], top: bool, taken: Taken | None = None,
    words: Words | None = None, *, about: str | None = None, describing_top: bool = True, in_schema: bool = False,
    keep_about_text: bool = False,
) -> Any:
    """THE walk over a scope or content. With `taken` it also records the values of every hidden field it removes.

    - Rule 1: a dropped nested entry about a hidden field (its name/column/field/... entry, or any direct string value that is a
      hidden name, finding 5) goes to `_collect` AS A WHOLE, without `technical_here`, and nothing else happens with it.
      Technical words count only in the top-level schema block.
    - Rule 2: at the top level of an item about a hidden field (own name entry or `about` from scope):
        * `keep_about_text=True` (pack / company definition): only `text` and a single scalar under `words.fixed`
          (unit/grain/variant/direction) stay and are cleaned; every other key is collected and removed (finding 2).
        * `keep_about_text=False` (data / anything else, default fail-closed): text and every other scalar except `words.fixed`
          (unit/grain/variant/direction) are collected and removed.
    - Scope (`describing_top=False`): when the scope's own name entry names a hidden field, every other scope key (the join key
      left out) is collected and removed; a single scalar under `words.fixed` is removed without being collected (finding 3).
    `in_schema`: `value` is the top-level schema block."""
    words = words or key_words()
    if isinstance(value, str):
        cleaned_text = redact(value)
        return _DROP if cleaned_text is None else cleaned_text
    if isinstance(value, Mapping):
        if not top:
            entry_name = _entry_hidden_name(value, hidden)
            if entry_name is not None:
                _collect(value, taken, entry_name, hidden, words)
                return _DROP
        out: dict[Any, Any] = {}
        named = (_hidden_name_of(value, hidden) or about) if (top and describing_top) else None
        scope_named = _hidden_name_of(value, hidden) if (top and not describing_top) else None
        for key, inner in value.items():
            if _is_hidden_text(str(key), hidden):
                _collect(inner, taken, str(key), hidden, words, words.technical if in_schema else frozenset())
                continue
            if top and key in _NAME_KEYS and _is_hidden_text(inner, hidden):
                continue
            if scope_named is not None and key != _SCOPE_JOIN_KEY:
                if not (str(key) in words.fixed and _is_scalar(inner)):
                    _collect({key: inner}, taken, scope_named, hidden, words)
                continue
            if named is not None:
                kept_here = _is_scalar(inner) and (str(key) == _ANSWER_TEXT_KEY or str(key) in words.fixed)
                if keep_about_text:
                    if not kept_here:
                        _collect({key: inner}, taken, named, hidden, words)
                        continue
                else:
                    if str(key) not in words.fixed or not _is_scalar(inner):
                        _collect({key: inner}, taken, named, hidden, words)
                    continue
            new_key = key
            if isinstance(key, str):  # a name or a hidden value inside a key is cleaned like any other text
                new_key = redact(key)
                if new_key is None:
                    _clean_hidden(inner, hidden, redact, False, taken, words)  # the key is dropped, its subtree is still walked
                    continue
            cleaned = _clean_hidden(inner, hidden, redact, False, taken, words, in_schema=top and key == "schema")
            if cleaned is not _DROP:
                out.setdefault(new_key, cleaned)
        return out
    if isinstance(value, (list, tuple)):
        # A list entry that is just a hidden name (a column list) is dropped, not replaced by a placeholder.
        kept = [v for v in value if not _is_hidden_text(v, hidden)]
        return [c for c in (_clean_hidden(v, hidden, redact, False, taken, words) for v in kept) if c is not _DROP]
    if value is not None and not isinstance(value, bool) and redact(str(value)) is None:
        return _DROP  # a number (or other scalar) that equals a hidden value
    return value


def strip_hidden_names(
    value: Mapping[Any, Any], hidden_names: Collection[str], redact: Callable[[str], str | None], *,
    about: str | None = None, describing_top: bool = True, keep_about_text: bool = False,
) -> dict[Any, Any]:
    """A copy of `value` (an item's scope or content) with no hidden field name left, nested too.

    Removed: mapping keys equal to a hidden name, entries that describe a hidden field (name/column/field/...),
    and, at the top level, the name/column/field entry itself (with `describing_top`, also every other key when
    `keep_about_text=False`, or every key except `text` and single-scalar short fixed words when `keep_about_text=True`). Every string goes through
    `redact`, so a name in free text becomes the display placeholder. When `redact` returns None the text (or number)
    is a hidden VALUE: that entry, list item or key is removed.
    """
    hidden = frozenset(hidden_key(n) for n in hidden_names if str(n).strip())
    return dict(_clean_hidden(
        value, hidden, redact, True, None, key_words(),
        about=about, describing_top=describing_top, keep_about_text=keep_about_text,
    ))


def is_hashed_mark(text: str, prefix: str, no_key_label: str) -> bool:
    """True only for the EXACT form a mark hash has: `prefix` + key id + `-` + lowercase hex MAC, or `prefix` + `no_key_label` + `-` +
    a uuid hex. The prefix alone proves nothing: a source can hand over any text that starts with it (A4)."""
    if not text.startswith(prefix):
        return False
    body = text[len(prefix):]
    lower_hex = frozenset("0123456789abcdef")

    def _hex_of(part: str, length: int) -> bool:
        return len(part) == length and set(part) <= lower_hex

    head, sep, tail = body.partition("-")
    if not sep:
        return False
    if head == no_key_label:
        return _hex_of(tail, len(uuid.uuid4().hex))
    return _hex_of(head, len(mark_key_id(b""))) and _hex_of(tail, hashlib.sha256().digest_size * 2)


def split_hidden_content(
    value: Mapping[Any, Any], hidden_names: Collection[str], *, about: str | None = None, describing_top: bool = True,
    known_fields: Collection[str] = (), keep_about_text: bool = False,
) -> tuple[dict[Any, Any], Taken]:
    """(`value` without any hidden field, the withheld (field, value) pairs) - by the SAME walk as `strip_hidden_names`.

    Taken: everything that belongs to a hidden field (see `_collect`): below a hidden key, inside a nested entry that describes
    one, and at the top level when it describes one or when `about` (the hidden field the item's SCOPE is about) says so
    (with `keep_about_text=True` for pack/company definitions, only `text` and single-scalar `words.fixed` stay; with `False`, all
    except single-scalar `words.fixed` are taken).
    `known_fields`: the field names we know (never taken from an item about a hidden field, finding 1); a name/column/field
    entry holding one is a field name, not a value.
    Values are not searched for here; names stay as they are for the gate to clean."""
    hidden = frozenset(hidden_key(n) for n in hidden_names if str(n).strip())
    taken: Taken = []
    words = key_words(known_fields)
    cleaned = _clean_hidden(
        dict(value), hidden, lambda text: text, True, taken, words,
        about=about, describing_top=describing_top, keep_about_text=keep_about_text,
    )
    return dict(cleaned), taken
