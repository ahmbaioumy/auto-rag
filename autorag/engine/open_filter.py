"""filter31: conditions a question names by the COLUMN: a yes/no column ("caffeinated brands", "available in bottles") and
a number column next to its number ("5-star reviews"). A text value said in the question is found by the value index, not here.

Only columns this person may see are looked at, nothing is guessed: the whole name of a yes/no column has to be said, a number
has to stand beside a word of its column, and every word that negates or compares stays unexplained, so the word rule of the
app refuses the question. Each condition is offered on a button that says the column and the value."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_list

YES_NO, NUMBER = "yesno", "number"
_WORD = re.compile(r"[^\W_]+")


def _tokens(text: str) -> list[tuple[str, str, int, int]]:
    """(word as typed, its stem, start, end)."""
    return [(m.group(), (plan_list.stems(m.group()) or [m.group().casefold()])[0], m.start(), m.end())
            for m in _WORD.finditer(text)]


def _names(entry: Mapping[str, Any]) -> list[str]:
    own = " ".join(gm.words_of(entry["id"].rsplit(".", 1)[-1]))
    return list(dict.fromkeys((own, *(n for n, _ in plan_list.every_name(entry)))))


def _type(column_type: str) -> str:
    return gm.base_type(column_type)


def _stems_of(text: str) -> list[str]:
    return [stem for _, stem, _, _ in _tokens(text)]


def yes_values(entry: Mapping[str, Any], column_type: str, stored: Sequence[str], yes_types: Any,
               pairs: Mapping[str, str]) -> str | None:
    """The stored spelling of "yes" of a column that holds only yes and no; None: it is no such column."""
    if entry["role"] == gm.R_YESNO and _type(column_type) in yes_types:
        return "1"
    held = {value.strip().casefold(): value for value in stored}
    for yes, no in pairs.items():
        if held and set(held) <= {yes, no} and yes in held:
            return held[yes]
    return None


def _said_name(question: str, tokens: Sequence[tuple[str, str, int, int]], name: str,
               prefixes: Sequence[str]) -> str:
    """The piece of the question that says the whole name, word after word; "" when it does not."""
    wanted = _stems_of(name)
    while len(wanted) > 1 and wanted[0] in {s for p in prefixes for s in _stems_of(p)}:
        wanted = wanted[1:]
    size = len(wanted)
    for at in range(len(tokens) - size + 1):
        if [t[1] for t in tokens[at:at + size]] == wanted:
            return question[tokens[at][2]:tokens[at + size - 1][3]]
    return ""


def _said_number(question: str, tokens: Sequence[tuple[str, str, int, int]], stems: set[str],
                 words: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(number, the piece of the question) where a number stands beside a word of the column; never after a word that
    compares ("more than 100"), never a part of a longer number or of a date."""
    said_as = {word.casefold(): number for number, group in words.get("numbers", {}).items() for word in group}
    joiners = set(words.get("number_joiners", ()))
    compares = set(words.get("compare_words", ()))
    periods = {w.casefold() for w in (*words.get("period_words", ()), *language.load().months)}
    out = []
    for at, (word, _, start, end) in enumerate(tokens):
        number = word if word.isdigit() else said_as.get(word.casefold(), "")
        if not number or re.search(r"\d[.,/]$", question[:start]) \
                or re.match(r"[.,/]\d", question[end:]):
            continue
        if compares & {t[0].casefold() for t in tokens[max(0, at - 3):at]} or question[:start].rstrip().endswith(("<", ">")):
            continue
        if at and re.fullmatch(r"(?:19|20)\d\d", word) and tokens[at - 1][0].casefold() in periods:
            continue  # "sold in 2026" is the period asked for, never a value of the column beside it
        after = at + 1
        while after < len(tokens) and tokens[after][0].casefold() in joiners:
            after += 1
        before = at - 1
        while before >= 0 and tokens[before][0].casefold() in joiners:
            before -= 1
        if after < len(tokens) and tokens[after][1] in stems:
            out.append((number, question[start:tokens[after][3]]))
        elif before >= 0 and tokens[before][1] in stems:
            out.append((number, question[tokens[before][2]:end]))
    return out


def conditions(question: str, entries: Sequence[Mapping[str, Any]], types: Mapping[str, str],
               stored: Mapping[str, Sequence[str]], words: Mapping[str, Any], settings: Any
               ) -> list[list[dict[str, Any]]]:
    """One list per thing the question says, holding every column it may mean. `entries`: what this person may see;
    `types`: column id -> declared type; `stored`: column id -> the values this person may see."""
    tokens = _tokens(question)
    lower = question.casefold()
    pairs = {str(k).casefold(): str(v).casefold() for k, v in words.get("yes_pairs", {}).items()}
    links = words.get("yesno_link", ())
    found: dict[tuple[str, str], list[dict[str, Any]]] = {}
    things = {s for e in entries if e["kind"] == gm.TABLE for n in (e["name"], " ".join(gm.words_of(e["table"])))
              for s in _stems_of(n)}
    optional = {s for w in words.get("number_optional", ()) for s in _stems_of(w)}
    for entry in entries:
        if entry["kind"] != gm.COLUMN or entry["role"] == gm.R_PERSONAL:
            continue
        column_type = types.get(entry["id"], "")
        yes = yes_values(entry, column_type, stored.get(entry["id"], ()), settings.yesno_types, pairs)
        if yes is not None:
            for name in _names(entry):
                if set(_stems_of(name)) <= things:  # a column called like a thing: the word means the thing
                    continue
                piece = _said_name(question, tokens, name, words.get("yesno_prefix", ()))
                if piece:
                    joined = [t[0] for t in tokens if t[0].casefold() in links]
                    found.setdefault((YES_NO, piece.casefold()), []).append(
                        {"column": entry["id"], "value": next(iter(pairs), "yes") if yes == "1" else yes, "raw": yes,
                         "kind": YES_NO, "said": [piece, *joined]})
                    break
            continue
        if _type(column_type) not in settings.integer_discount_types or entry["role"] in (gm.R_ID, gm.R_DATE, gm.R_LINK) \
                or gm.is_coded(entry["id"].rsplit(".", 1)[-1], settings):
            continue
        said = {t[1] for t in tokens}
        table = set(_stems_of(" ".join(gm.words_of(entry["table"]))))
        stems: set[str] = set()
        for name in _names(entry):  # every word of one of its names is said; a word of the scale ("rating") need not be
            whole = set(_stems_of(name)) - set(words.get("number_joiners", ()))
            own = whole - table - optional or whole
            if own and own <= said:
                stems |= own
        for number, piece in _said_number(lower, tokens, stems, words):
            found.setdefault((NUMBER, number), []).append(
                {"column": entry["id"], "value": number, "raw": number, "kind": NUMBER, "said": [piece]})
    if len(found) > 1 and re.search(rf"(?<![\w-])(?:{'|'.join(map(re.escape, words.get('either_words', ('or',))))})(?![\w-])",
                                    lower):
        return []  # one or the other is no "both": not calculated
    return list(found.values())
