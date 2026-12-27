"""One and many of a name, for every sentence the app builds from names ("Each invoice belongs to one customer", "Number of
invoices"). Only the last word changes. `endings`: the settings `generated_measures.plural_endings` as ("plural", "singular")
pairs; `irregular`: the settings `generated_measures.irregular_words` as ("plural", "singular") pairs. `words(service)` reads both."""
from __future__ import annotations

from typing import Any, Sequence

Pairs = Sequence[tuple[str, str]]


def words(service: Any) -> tuple[Pairs, Pairs]:
    def pairs(key: str) -> Pairs:
        return tuple(tuple(str(e).casefold().split(":", 1)) for e in service.engine_setting("generated_measures", key) or ()
                     if ":" in str(e))  # type: ignore[misc]

    return pairs("plural_endings"), pairs("irregular_words")


def one(phrase: str, endings: Pairs, irregular: Pairs = ()) -> str:
    """"invoice lines" -> "invoice line"; a name already in the singular stays ("address", "status")."""
    head, _, last = phrase.rpartition(" ")
    low = last.casefold()
    for plural, singular in irregular:
        if low in (plural, singular):
            return f"{head} {singular}".strip()
    if low.endswith(("ss", "us", "is")):
        return phrase
    for plural, singular in sorted(endings, key=lambda pair: -len(pair[0])):
        if low.endswith(plural) and len(last) > len(plural):
            if plural == "ses" and not low.endswith("sses"):
                continue  # "courses" is "course": only the last "s" goes
            return f"{head} {last[:-len(plural)]}{singular}".strip()
    return phrase


def many(phrase: str, endings: Pairs, irregular: Pairs = ()) -> str:
    """"invoice" -> "invoices"; a name already in the plural stays ("sales")."""
    head, _, last = phrase.rpartition(" ")
    low = last.casefold()
    for plural, singular in irregular:
        if low in (plural, singular):
            return f"{head} {plural}".strip()
    if not low or one(last, endings, irregular) != last:
        return phrase
    if low.endswith("y") and len(low) > 1 and low[-2] not in "aeiou":
        last = last[:-1] + "ies"
    elif low.endswith(("s", "x", "ch", "sh")):
        last += "es"
    else:
        last += "s"
    return f"{head} {last}".strip()


def pointed(column: str, tables: Sequence[str], others: Sequence[str], ends: Sequence[str],
            endings: Pairs, irregular: Pairs = ()) -> str:
    """The table whose key or name a column is ("Customer ID" -> "Customers": the thing's words and one word of `ends`) when no
    other column of `others` reads the same; "" else, and then the full name stays ("Customer age")."""
    name = column.casefold().split()
    for table in tables:
        start = one(table, endings, irregular).casefold().split()
        if name[:-1] == start and name[-1] in ends and not any(
                one(o, endings, irregular).casefold().split() == start
                or o.casefold().split()[:-1] == start and o.casefold().split()[-1] in ends for o in others):
            return table
    return ""
