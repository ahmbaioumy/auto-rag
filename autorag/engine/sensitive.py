"""Sensitive-column detection and masking for the structure scan (WO-G2-DISC S2, A1/A7/B1/B5, OWN-17).

The built-in floor (names + value patterns) lives in g1_config.yaml `sensitive_floor`; it cannot be switched off.
Admin keys `auto_build.sensitive_name_patterns` / `sensitive_value_patterns` only ADD to it.
Person names cannot be detected generically: that is a documented limit, not a bug.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from numbers import Number
from typing import Any

from autorag.engine.config import ConfigError, ConfigService, EngineConfig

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

    def mask_text(self, text: str) -> str:
        """Mask email/phone/card/hash/ID substrings inside free text (view text, comments, samples)."""
        original = str(text)
        norm = normalize_digits(original)
        spans: list[tuple[int, int]] = []
        for pat in self._value_patterns.values():
            spans.extend((m.start(), m.end()) for m in pat.finditer(norm))
        for m in self._card.finditer(norm):
            if luhn_valid(re.sub(r"\D", "", m.group(0))):
                spans.append((m.start(), m.end()))
        if not spans:
            return original
        spans.sort()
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
