"""Guarded wording for calculated answers.

The model may select or repeat a prepared fact sentence. It cannot introduce a
new proposition: accepted sentences must match a fact made from the checked
plan and calculated result. This intentionally favors a plain answer over an
unproved paraphrase.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import loop_string_values
from autorag.engine import answer_verifier as av
from autorag.engine.egress_guard import EgressBlockedError


@dataclass(frozen=True)
class ResultInput:
    plan: Mapping[str, Any]
    rows: tuple[Mapping[str, Any], ...]
    unit: str
    period: str
    source: str
    plain_answer: str
    verifier_settings: av.VerifierSettings


@dataclass(frozen=True)
class WordingSettings:
    enabled: bool
    timeout_ms: int
    max_sentences: int
    retry_limit: int


@dataclass(frozen=True)
class WordingResult:
    text: str
    label_id: str = "UI-WORDED-RESULT-LABEL"


def prepare_facts(item: ResultInput) -> tuple[tuple[str, str], ...]:
    """Return named, exact fact sentences. Data strings are quoted and never instructions."""
    strings = loop_string_values.load()
    facts: list[tuple[str, str]] = []
    for index, row in enumerate(item.rows):
        label = str(row.get("label", "result"))
        value = str(row.get("value", ""))
        unit = str(row.get("unit", item.unit))
        shown_unit = av._unit_word(unit)
        # JSON quoting keeps hostile labels visibly as data in the model context.
        row_template = strings["AI-RESULT-FACT-ROW-PERCENT" if unit in ("percent", "ratio") else "AI-RESULT-FACT-ROW"]
        sentence = row_template.format(label=json.dumps(label, ensure_ascii=False), value=value, unit=shown_unit)
        facts.append((f"row_{index}", sentence))
    numeric = tuple((index, row, Decimal(str(row["raw_value"]))) for index, row in enumerate(item.rows)
                    if isinstance(row.get("raw_value"), (int, float, Decimal)) and not isinstance(row.get("raw_value"), bool))
    if len(numeric) == len(item.rows) and numeric and len({str(row.get("unit", item.unit)) for _, row, _ in numeric}) == 1:
        unit = str(numeric[0][1].get("unit", item.unit))
        is_percent = unit in ("percent", "ratio")
        shown_unit = "" if is_percent else av._unit_word(unit)
        values = tuple(value for _, _, value in numeric)
        highest, lowest = max(values), min(values)
        for index, row, value in numeric:
            label = json.dumps(str(row.get("label", "result")), ensure_ascii=False)
            shown = row["value"]
            if value == highest:
                rank_template = strings["AI-RESULT-FACT-RANK-PERCENT" if is_percent else "AI-RESULT-FACT-RANK"]
                facts.append((f"rank_high_{index}", rank_template.format(
                    label=label, rank=strings["AI-RESULT-RANK-HIGHEST"], value=shown, unit=shown_unit)))
            if value == lowest:
                rank_template = strings["AI-RESULT-FACT-RANK-PERCENT" if is_percent else "AI-RESULT-FACT-RANK"]
                facts.append((f"rank_low_{index}", rank_template.format(
                    label=label, rank=strings["AI-RESULT-RANK-LOWEST"], value=shown, unit=shown_unit)))
        for left_pos, (left_idx, left_row, left_value) in enumerate(numeric):
            for right_idx, right_row, right_value in numeric[left_pos + 1:]:
                if left_value == right_value or str(left_row.get("label", "result")).casefold() == \
                        str(right_row.get("label", "result")).casefold():
                    continue
                if left_value > right_value:
                    high_row, low_row, difference = left_row, right_row, left_value - right_value
                    direction = strings["AI-RESULT-DIRECTION-MORE"]
                else:
                    high_row, low_row, difference = right_row, left_row, right_value - left_value
                    direction = strings["AI-RESULT-DIRECTION-MORE"]
                shown_difference = av._shown(av.ClaimRecord("wording", "difference", difference, unit),
                                             item.verifier_settings)
                high_label = json.dumps(str(high_row.get("label", "result")), ensure_ascii=False)
                low_label = json.dumps(str(low_row.get("label", "result")), ensure_ascii=False)
                comparison_template = strings["AI-RESULT-FACT-COMPARISON-PERCENT" if is_percent else
                    "AI-RESULT-FACT-COMPARISON"]
                facts.append((f"difference_{left_idx}_{right_idx}", comparison_template.format(
                    higher=high_label, direction=direction, lower=low_label, difference=shown_difference,
                    unit=shown_unit)))
        total = sum(values, Decimal())
        if total > Decimal() and all(value >= Decimal() for value in values):
            for index, row, value in numeric:
                share = value / total
                shown_share = av._shown(av.ClaimRecord("wording", "share", share, "percent"), item.verifier_settings)
                facts.append((f"share_{index}", strings["AI-RESULT-FACT-SHARE"].format(
                    label=json.dumps(str(row.get("label", "result")), ensure_ascii=False), share=shown_share)))
    if item.period:
        facts.append(("period", strings["AI-RESULT-FACT-PERIOD"].format(period=json.dumps(item.period, ensure_ascii=False))))
    if item.source:
        facts.append(("source", strings["AI-RESULT-FACT-SOURCE"].format(source=json.dumps(item.source, ensure_ascii=False))))
    return tuple(facts)


def _sentences(text: str) -> tuple[str, ...] | None:
    if not isinstance(text, str) or not text.strip():
        return None
    parts = tuple(part.strip() for part in av._SENTENCE.split(text.strip()) if part.strip())
    return parts or None


def validate_wording(text: str, facts: Sequence[tuple[str, str]], max_sentences: int,
                     verify_fact: Callable[[str, str], bool] | None = None) -> bool:
    """Accept only prepared fact sentences; reject any added number or direction claim by exact matching."""
    parts = _sentences(text)
    if parts is None or len(parts) > max_sentences:
        return False
    by_sentence = {sentence.casefold(): name for name, sentence in facts}
    for part in parts:
        name = by_sentence.get(part.casefold())
        if name is None:
            return False
        if verify_fact is not None and not verify_fact(name, part):
            return False
        if verify_fact is None and name not in ("period", "source"):
            return False
    return True


def word_result(adapter: Any, item: ResultInput, settings: WordingSettings, *, verify_fact: Callable[[str, str], bool],
                deadline: float | None = None) -> WordingResult | None:
    """Ask the existing local model adapter to choose prepared fact sentences; fail closed to the plain answer."""
    if not settings.enabled or not item.rows:
        return None
    if any(isinstance(row.get("raw_value"), (int, float, Decimal)) and row.get("raw_value") == 0 for row in item.rows):
        return None
    try:
        facts = prepare_facts(item)
        if not facts:
            return None
        prompt = loop_string_values.load()["AI-RESULT-WORDING-INSTRUCTION"].format(
            max_sentences=settings.max_sentences, facts=json.dumps(dict(facts), ensure_ascii=False))
        effective_deadline = deadline if deadline is not None else time.monotonic() + settings.timeout_ms / 1000
        reply = adapter.complete_json(
            prompt,
            {"text"},
            system_prompt=loop_string_values.load()["AI-RESULT-WORDING-INSTRUCTION"].format(
                max_sentences=settings.max_sentences, facts=""),
            schema_name="result_wording",
            deadline=effective_deadline,
            retry_limit=settings.retry_limit,
            schema={"type": "object", "properties": {"text": {"type": "string"}},
                    "required": ["text"], "additionalProperties": False},
        )
        text = reply.get("parsed", {}).get("text", "")
        if time.monotonic() > effective_deadline:
            return None
        if validate_wording(text, facts, settings.max_sentences, verify_fact):
            return WordingResult(text=text)
    except EgressBlockedError:
        raise
    except Exception:
        return None
    return None
