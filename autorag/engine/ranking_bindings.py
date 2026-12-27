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


def _stem(word: str) -> str:
    word = word.casefold()
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ses", "xes", "ches", "shes")):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[^\W\d_]+", text)}


def head(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
         words: Mapping[str, Any]) -> tuple[str, set[str]] | None:
    """What stands right after "which" / "top N" / "best N": (the word as typed, the ids a result may be grouped by for it).
    None: the question has no such beginning. An empty set: the word leads to no group."""
    own = settings()
    typed = re.findall(r"[^\W_]+", question)
    low = [w.casefold() for w in typed]
    lead = next((i for i, w in enumerate(low) if w in own["group_leads"]), None)
    if lead is None:
        return None
    numbers = {w for n, group in words["numbers"].items() for w in (n, *group)}
    skip = {*own["group_leads"], *own["group_skip"], *numbers, *words["rank"], *words.get("rank_by_group", ()),
            *(w for _, value in values for w in value.casefold().split())}
    at = lead + 1
    while at < len(low) and (low[at] in skip or low[at].isdigit()):
        at += 1
    phrase = []
    while at < len(low) and low[at] not in own["group_ends"]:
        phrase.append(typed[at])
        at += 1
    if not phrase:
        return None
    tables = {e["id"]: e for e in entries if e.get("kind") == gm.TABLE}
    columns = [e for e in entries if e.get("kind") == gm.COLUMN and e.get("group")]

    def names(entry: Mapping[str, Any]) -> set[str]:
        return {s for n in entry.get("names", ()) for s in _stems(n[0])}

    def table_of(stem: str) -> set[str]:
        return {i for i, t in tables.items() if stem in _stems(" ".join((t["name"], *gm.words_of(t["table"])))) | names(t)}

    def columns_of(stem: str) -> set[str]:
        out = set()
        for e in columns:
            table = tables.get(e["table"], {"name": e["table"]})
            mine = _stems(" ".join((e["name"], *gm.words_of(e["id"].split(".")[-1])))) - {"name", "title"}
            mine -= _stems(" ".join((table["name"], *gm.words_of(e["table"]))))
            if stem in mine | names(e):
                out.add(e["id"])
        return out

    for place, word in enumerate(phrase):
        stem = _stem(word)
        if stem in (_stem(w) for w in words["time"]):
            return word, {"year", "month"}
        found_tables, found = table_of(stem), columns_of(stem)
        for later in phrase[place + 1:]:  # "customer city": the column of that table
            narrow = {i for i in columns_of(_stem(later)) if i.rsplit(".", 1)[0] in found_tables}
            if narrow:
                return later, narrow
        for table in found_tables:  # the thing itself: its number, or the columns that name one of them
            found |= {table} | {e["id"] for e in columns if e["table"] == table
                                and _stems(" ".join(gm.words_of(e["id"].split(".")[-1]))) - _stems(
                                    " ".join((tables[table]["name"], *gm.words_of(table), *own["name_words"]))) == set()}
        if found:
            return word, found
    return phrase[0], set()
