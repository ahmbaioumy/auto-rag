"""stop09: what a ranking question asks that a plan must not turn into something else. All words are settings
(`answer.ranking_bindings`); nothing here reads data.

- the smallest groups ("least", "worst"): no reading ranks that way, and the largest would be a wrong number;
- "which region has the highest revenue": the total of each region, never the largest single record unless it is asked;
- "most expensive": a price of the thing, never another figure.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine.config import get_engine_setting


def settings() -> Mapping[str, Any]:
    return get_engine_setting("answer", "ranking_bindings")


def said(question: str, phrases: Sequence[str]) -> list[str]:
    text = question.casefold()
    return [p for p in phrases if re.search(rf"(?<![\w-]){re.escape(p)}(?![\w-])", text)]


def cannot(question: str) -> str:
    """The message id of a ranking no reading can express; "" when there is none."""
    own = settings()
    text = question.casefold()
    for phrase in own["not_smallest_phrases"]:
        text = text.replace(phrase, " ")
    return "PLAN-SAY-NO-BOTTOM" if said(text, own["smallest_words"]) else ""


def single_record(question: str) -> list[str]:
    """The words that ask for the largest single record."""
    return said(question, settings()["single_record_words"])


def records_named(question: str, table: str, words: Mapping[str, Any]) -> bool:
    """"the largest order": a ranking word right before the records' own name, so one record may be meant as well."""
    before = "|".join(re.escape(w) for w in words.get("rank_by_group", ()))
    name = " ".join(gm.words_of(table)).casefold()
    one = name[:-1] if name.endswith("s") else name
    return bool(before) and re.search(rf"(?<![\w-])(?:{before}) (?:\w+ )?{re.escape(one)}(?![\w-])",
                                      question.casefold()) is not None


def one_record_for_a_total(question: str, form: Mapping[str, Any], entry: Mapping[str, Any],
                           words: Mapping[str, Any]) -> bool:
    """A ranking of groups by their largest single record although the figure can be added up and nothing asks for one."""
    return bool(form.get("split") and form.get("top") and form.get("operation") == gm.OP_MAX
                and gm.OP_SUM in (*entry["operations"], *entry["waiting"]) and said(question, words.get("rank_by_group", ()))
                and not single_record(question) and not records_named(question, entry["table"], words))


def price_asked(question: str) -> list[str]:
    """"expensive": only a price answers it."""
    return said(question, settings()["price_adjectives"])
