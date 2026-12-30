"""A condition of the question that is not in the plan: values the question writes and the reading does not use.

No word lists: only what can be seen in the writing itself (numbers and dates, quoted text) and the stored values the app
found in the question. What is used neither in the PLAN nor in the sentence shown to the person is a reason to ask back.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_QUOTED = re.compile(r"(?<!\w)[\"'“‘«]([^\"'“”‘’«»]+)[\"'”’»](?!\w)")


def _numbers(text: str) -> set[str]:
    """Every number of a text, a date as its parts; "1,000" and "1000", "07" and "7" are the same number."""
    found = set()
    for written in _NUMBER.findall(text):
        plain = re.sub(r",(?=\d{3}(?!\d))", "", written).replace(",", ".")
        parts = plain.split(".")
        if len(parts) > 2:  # a date written with points
            found.update(part.lstrip("0") or "0" for part in parts)
            continue
        whole = parts[0].lstrip("0") or "0"
        fraction = parts[1].rstrip("0") if len(parts) == 2 else ""
        found.add(f"{whole}.{fraction}" if fraction else whole)
    return found


def _holds(text: str, value: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(value.casefold())}(?!\w)", text) is not None


def unused(question: str, form: Mapping[str, Any], sentence: str, stored_values: Iterable[str] = ()) -> tuple[str, ...]:
    """What the question writes that neither the plan (`form`: the catalogue PLAN as a mapping) nor `sentence` says."""
    said = [str(item.get("value", "")) for item in form.get("filters") or ()]
    said += [str(form[key]) for key in ("year", "month", "top") if form.get(key)]
    said.append(sentence)
    everything = " \n ".join(said).casefold()
    used_numbers = _numbers(everything)
    missing: list[str] = []
    for value in stored_values:
        if _holds(question.casefold(), value) and value.casefold() not in everything:
            missing.append(value)
    for quoted in _QUOTED.findall(question):
        if quoted.strip().casefold() not in everything:
            missing.append(quoted.strip())
    missing += sorted(_numbers(question) - used_numbers)
    return tuple(dict.fromkeys(missing))
