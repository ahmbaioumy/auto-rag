"""run-ask-plan READ-WORDS: the words of a question that name nothing, read at question time.

Spelling first, by code. Then the model answers ONE closed question per word: which entry of the visible list it stands for,
"a condition or limit", or "none of these" - a number, nothing else. A chosen entry is BOUND to the word (word -> id); the
question text is never rewritten for it, so every check still reads what the person wrote. The plan is written and checked by
the code that writes all other plans, and no number is given without the click."""

from __future__ import annotations

import difflib
import re
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_list
from autorag.engine.ask_back import _one_edit

CONDITION = "condition"  # an answer of the model: a limit on which records count; it is never dropped
_WORD = re.compile(r"[^\W_]+")


def _app_words(words: Mapping[str, Any]) -> list[str]:
    found = [w for part in ("operations", "numbers") for group in words[part].values() for w in group]
    found += [*words["split"], *words["rank"], *words["time"], *words.get("figure_words", ()), *language.load().months]
    return [t for w in found for t in _WORD.findall(w.casefold())]


def _layer_words(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    texts = [t for e in entries for t in (e["name"], e["table"], " ".join(gm.words_of(e["id"].split(".")[-1])),
                                          *(n[0] for n in e.get("names", ())), *e.get("verbs", ()))]
    return [t for text in texts for t in (*_WORD.findall(text.casefold()), *(w.casefold() for w in gm.words_of(text)))]


def unknown(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[str], words: Mapping[str, Any]) -> list[str]:
    """The words that no visible name, stored value said, or word of the app accounts for, as typed, in their order."""
    known = [*_layer_words(entries), *_app_words(words), *(t for v in values for t in _WORD.findall(v.casefold()))]
    roles = {e["role"] for e in entries}
    known += [t for role, group in words["roles"].items() if role in roles for w in group for t in _WORD.findall(w.casefold())]
    stems = {s for w in known for s in plan_list.stems(w)}
    left = language.unused_words(question, meant=words.get("harmless", ())).words
    return [w for w in dict.fromkeys(left) if not set(plan_list.stems(w)) <= stems]


def guarded(word: str, question: str, never: Sequence[str]) -> bool:
    """A word that is never corrected or read by the model: a condition, a negation or comparison, a number, or a name written
    with a capital inside the sentence (a value the data may not hold: reading it as a column would drop the restriction)."""
    at = question.find(word)
    inside = at > 0 and question[:at].rstrip()[-1:] not in ("", ".", "?", "!")
    return any(c.isdigit() for c in word) or word.casefold() in {w.casefold() for w in never} \
        or (inside and word[:1].isupper() and not word.isupper())


def spelled(question: str, left: Sequence[str], entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
            never: Sequence[str], similarity: float, letters: int) -> dict[str, str]:
    """typed word -> the word of the layer or the app it is a mistyping or a short form of; only where one word fits."""
    app = set(_app_words(words))
    targets = app | set(_layer_words(entries))
    months = language.load().months
    out: dict[str, str] = {}
    for word in left:
        typed = word.casefold()
        if guarded(word, question, never):
            continue
        usable = [t for t in targets if t.casefold() not in {w.casefold() for w in never} and len(t) > 2]
        close = [t for t in usable if len(typed) >= letters and t[:1] == typed[:1] and _one_edit(typed, t)]
        if not close and len(typed) > letters:
            close = [t for t in usable if t[:1] == typed[:1] and not typed.startswith(t) and not t.startswith(typed)
                     and difflib.SequenceMatcher(None, typed, t).ratio() >= max(similarity, 0.8)]
        if not close and len(typed) == 3:  # the usual short form of a month
            close = [m for m in months if m[:3] == typed]
        if not close and 2 <= len(typed) <= 3:  # "nr", "amt": first and last letter, the others in their order
            inside = re.compile(".*".join(map(re.escape, typed)))
            close = [t for t in app if len(t) > 3 and t[0] == typed[0] and t[-1] == typed[-1] and inside.match(t)]
        if len({plan_list.stems(t) for t in close}) == 1:
            out[word] = sorted(close, key=len)[0]
    return out


def replaced(question: str, spelling: Mapping[str, str]) -> str:
    for typed, right in spelling.items():
        question = re.sub(rf"(?<![\w-]){re.escape(typed)}(?![\w-])", right, question)
    return question


def kept(question: str, rewrite: str, protected: Sequence[str]) -> bool:
    """Whether every protected source phrase appears in the rewrite with the same whole-word count."""
    def count(text: str, phrase: str) -> int:
        if not phrase:
            return 0
        return len(re.findall(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", text, re.IGNORECASE))

    return all(count(question, phrase) == count(rewrite, phrase) for phrase in protected if count(question, phrase))


def rewritten(question: str, rewrite: str, protected: Sequence[str] = ()) -> str | None:
    """Accept a rewrite only when digits and explicitly protected source phrases retain their multiplicity."""
    if not isinstance(rewrite, str) or not rewrite.strip():
        return None
    if re.findall(r"\d+", question) != re.findall(r"\d+", rewrite) or not kept(question, rewrite, protected):
        return None
    return rewrite.strip()


def choosable(entries: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """What a word may stand for: the things and figures the person sees. Never a key, never a personal column."""
    return [e for e in entries if e["kind"] == gm.TABLE or e["role"] not in (gm.R_ID, gm.R_PERSONAL)]


def _line(entry: Mapping[str, Any], tables: Mapping[str, str]) -> str:
    name = entry["name"]
    if entry["kind"] != gm.TABLE:
        name = f"{name} of {tables.get(entry['table'], entry['table'])}"
    return f"{name} - {entry['meaning']}" if entry.get("meaning") else name


def _listing(shown: Sequence[Mapping[str, Any]], tables: Mapping[str, str]) -> str:
    lines = [f"{n}. {_line(e, tables)}" for n, e in enumerate(shown, 1)]
    lines += [f"{len(shown) + 1}. a condition or limit on which records count", f"{len(shown) + 2}. none of these"]
    return "\n".join(lines)


def systems(entries: Sequence[Mapping[str, Any]], prompt: str, asks: int) -> list[str]:
    """The system text of each time a word is asked: the whole list, turned round every second time."""
    shown = choosable(entries)
    if not shown:
        return []
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    return [prompt + "\n" + _listing(shown[::-1] if turn % 2 else shown, tables) for turn in range(max(1, asks))]


def read(question: str, left: Sequence[str], entries: Sequence[Mapping[str, Any]], planner: Any, principal_id: str,
         prompt: str, asks: int, seconds: float, tokens: int) -> list[dict[str, str | None]] | None:
    """One answer per word and per order of the list: an entry id, `CONDITION` or None ("none of these"). The whole list is
    asked for every word before the order changes, so the model reads each list once. None: the model gave no usable number."""
    shown = choosable(entries)
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    if not shown:
        return None
    number = {"type": "integer", "enum": list(range(1, len(shown) + 3))}
    schema = {"type": "object", "properties": {"number": number}, "required": ["number"], "additionalProperties": False}
    out: list[dict[str, str | None]] = []
    for turn, system in enumerate(systems(entries, prompt, asks)):
        order = shown[::-1] if turn % 2 else shown
        answers: dict[str, str | None] = {}
        for word in left:
            reply = planner.plan_form(f"Question: {question}\nWord: {word}", principal_id, system_prompt=system,
                                      schema=schema, think=False, seconds=seconds, max_tokens=tokens)
            said = (reply or {}).get("number")
            if not isinstance(said, int) or not 1 <= said <= len(order) + 2:
                return None
            answers[word] = order[said - 1]["id"] if said <= len(order) else CONDITION if said == len(order) + 1 else None
        out.append(answers)
    return out


def readings(answers: Sequence[Mapping[str, str | None]]) -> tuple[list[dict[str, str]], list[str], list[str]]:
    """(the complete word -> id readings, the words that are a condition, the words that stand for nothing). One reading per
    order of the list, together: disagreeing words never multiply into more."""
    every = list(answers[0])
    condition = [w for w in every if any(a[w] == CONDITION for a in answers)]
    nothing = [w for w in every if w not in condition and not any(a[w] for a in answers)]
    if condition or nothing:
        return [], condition, nothing
    found = [{w: a[w] or next(b[w] for b in answers if b[w]) for w in every} for a in answers]
    return [f for n, f in enumerate(found) if f not in found[:n]], [], []


def bound(entries: Sequence[Mapping[str, Any]], reading: Mapping[str, str]) -> list[dict[str, Any]]:
    """The entries with each word as one more name of its entry; a thing's word also names the column that labels the thing."""
    out = []
    for e in entries:
        mine = [w for w, identifier in reading.items() if identifier == e["id"]
                or (e["group"] and reading[w] == e["table"] and e["id"].split(".")[-1].casefold() in ("name", "title"))]
        out.append({**e, "names": [*e.get("names", ()), *([w, "ai", "bound"] for w in mine)]} if mine else dict(e))
    return out


def uses(form: Mapping[str, Any], reading: Mapping[str, str]) -> bool:
    """Every entry a word is bound to takes part in the plan: a binding is never lost on the way."""
    taken = [form["column"], *form["split"], *(f["column"] for f in form["filters"]), *([form["per"]] if form.get("per") else [])]
    return all(any(c == identifier or c.startswith(identifier + ".") for c in taken) for identifier in reading.values())
