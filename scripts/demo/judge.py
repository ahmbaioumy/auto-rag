"""RIGHT / WRONG / REFUSED for one question (pure; no browser, no database).

`question`: {"class": "answer" | "refuse" | "may", "expected": [(label word or None, number, "plain" | "percent")],
             "need_keys": bool, "forbidden_values": [], "forbidden_names": []}
`reply`:    {"text": the answer area without question, period and source, "card": the whole card, "refused": bool, "error": bool,
             "visible" / "saved" / "reloaded": what a person sees under the question, live, in the saved conversation and after a
             reload}
`question` may also have "notes" (patterns that must be visible beside a number in all three) and "reason_has" (patterns the
visible text of a refusal must have).
"""
from __future__ import annotations

import re
from decimal import Decimal

_NUMBER = re.compile(r"(?<![\w.])-?\d(?:[\d,]*\d)?(?:\.\d+)?(?![\w])(\s*%)?")
_DATES = re.compile(r"\d{4}-\d{2}(?:-\d{2})?(?:T[\d:+.]*)?")


def numbers(text: str) -> list[tuple[Decimal, bool, int, int]]:
    """(value, written with %, line number, position in the text) of every number that is not part of a date."""
    clean = _DATES.sub(lambda m: " " * len(m.group()), text)
    out = []
    for found in _NUMBER.finditer(clean):
        body = found.group()[: len(found.group()) - len(found.group(1) or "")]
        out.append((Decimal(body.replace(",", "")), bool(found.group(1)), clean.count("\n", 0, found.start()), found.start()))
    return out


def same(shown: Decimal, percent: bool, value: object, kind: str) -> bool:
    """The shown number is the value at the precision shown; a fraction needs two places at least."""
    want = Decimal(str(value))
    if kind == "percent":
        if not percent:
            return False
        want *= 100
    elif percent:
        return False
    if want == want.to_integral_value():
        return shown == want
    exponent = shown.as_tuple().exponent
    return exponent <= -2 and abs(shown - want) <= Decimal(1).scaleb(exponent) / 2


def _matches(expected: list, text: str, need_keys: bool, extras: list) -> bool:
    """One shown number for every expected one and none left over but the allowed extras (a difference); a number stands on the line of its label when it has one."""
    lines = text.casefold().split("\n")
    # a row's own label ("2018-01", "2009") is no shown value: it is blanked in its line before the numbers are read
    for label in sorted({str(k).casefold() for k, _, _ in expected if k is not None and str(k).strip()}, key=len, reverse=True):
        pattern = rf"^(\s*){re.escape(label)}(?![\w.,])"
        lines = [re.sub(pattern, lambda m: m[1] + "\x00" * len(label), line) for line in lines]
    free = numbers("\n".join(lines).replace("\x00", " "))
    for key, value, kind in expected:
        labelled = rf"^\s*{re.escape(str(key).casefold())}(?![\w.,])"
        named = [i for i, line in enumerate(text.casefold().split("\n")) if key and str(key).casefold() in line
                 and (not str(key).replace("-", "").isdigit() or re.search(labelled, line))]
        if key and need_keys and not named:
            return False
        hit = next((n for n in free if same(n[0], n[1], value, kind) and (not named or n[2] in named)), None)
        if hit is None:
            return False
        free.remove(hit)
    return all(any(same(n[0], n[1], value, kind) for value, kind in extras) for n in free)


def missing_notes(question: dict, reply: dict) -> list[str]:
    return [f"{pattern} ({view})" for pattern in question.get("notes", ()) for view in ("visible", "saved", "reloaded")
            if not re.search(pattern, reply.get(view, ""), re.IGNORECASE)]


def judge(question: dict, reply: dict) -> dict:
    def result(verdict: str, ok: bool, note: str = "") -> dict:
        return {"verdict": verdict, "as_intended": ok, "note": note}

    card = reply.get("card", "")
    named = [n for n in question.get("forbidden_names", ()) if n.casefold() in card.casefold()]
    leaked = any(same(n[0], n[1], v, "plain") for v in question.get("forbidden_values", ()) for n in numbers(card))
    if named or leaked:
        return result("WRONG", False, "shows something this user may not see")
    if reply.get("error"):
        return result("REFUSED", False, "the app reported an error")
    cls, shown = question["class"], numbers(reply.get("text", ""))
    if reply.get("refused"):
        asked = {n[0] for n in numbers(question.get("text", ""))}  # a refusal may repeat the question
        if any(n[0] not in asked for n in shown):
            return result("WRONG", False, "a number inside a refusal")
        if not all(re.search(p, reply.get("visible", ""), re.IGNORECASE) for p in question.get("reason_has", ())):
            return result("REFUSED", False, "the reason given is not the expected one")
        return result("REFUSED", cls != "answer", "")
    if not shown:
        return result("REFUSED", cls != "answer", "no number in the reply")
    if cls == "refuse" or not question.get("expected"):
        return result("WRONG", False, "gave a number although there is no right number to give")
    if _matches(list(question["expected"]), reply["text"], bool(question.get("need_keys")),
                list(question.get("extras", ()))):
        missing = missing_notes(question, reply)
        if missing:
            return result("WRONG", False, "right number without its note: " + "; ".join(missing))
        return result("RIGHT", True)
    return result("WRONG", False, "the numbers differ from the expected ones")
