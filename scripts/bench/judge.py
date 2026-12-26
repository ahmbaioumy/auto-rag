"""Benchmark judge for core bench4.

Rules enforced:
1. Answerable sentence with no number and no button offered = REFUSED, not wrong.
2. First button counts first:
   - First button matches key SQL = RIGHT FIRST (wrong_first=False).
   - A later button matches key SQL = RIGHT LATER (wrong_first=True).
   - An offered number that never fits = WRONG.
3. must-refuse ("refuse"): any number offered on ANY card = WRONG, even when another card refuses.
   "ask": a question back or a refusal (no single unasked number) = ASKED CORRECTLY / REFUSED;
          a single number without a question back = WRONG.
4. judge_readings: per sentence reading A against reading B (when the way has two): agreed or not, first button right
   or wrong; agreed_but_wrong_and_offered = both equal AND the first button wrong and offered.
5. Pure and fast: reuses scripts/demo/judge.py number extraction/matching with no heavy imports.
"""
from __future__ import annotations

import importlib.util
import math
from decimal import Decimal
from pathlib import Path
from typing import Any

# by path: this file is called judge.py too, `import judge` would give it back to itself
_spec = importlib.util.spec_from_file_location("demo_judge", Path(__file__).resolve().parents[1] / "demo" / "judge.py")
demo_judge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo_judge)


def _has_number(reply: dict[str, Any], question_text: str = "") -> bool:
    """True when the reply offers at least one number that is not merely echoing the question."""
    text = str(reply.get("visible") or reply.get("text") or reply.get("card") or "")
    found = demo_judge.numbers(text)
    if not found:
        return False
    if reply.get("refused") or reply.get("asked_back"):
        asked = {n[0] for n in demo_judge.numbers(question_text)}
        return any(n[0] not in asked for n in found)
    return True


def _expected_values(sql_rows: list[tuple[Any, ...]]) -> list[tuple[Any, Any, str]]:
    """Convert SQLite result rows into demo_judge expected tuples [(label, number, kind)]."""
    expected: list[tuple[Any, Any, str]] = []
    for row in sql_rows:
        if not row:
            continue
        if len(row) == 1:
            value = row[0]
            if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
                if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
                    continue
                expected.append((None, value, "plain"))
        else:
            label = str(row[0]) if row[0] is not None else None
            for cell in row[1:]:
                if isinstance(cell, (int, float, Decimal)) and not isinstance(cell, bool):
                    if isinstance(cell, float) and (math.isnan(cell) or math.isinf(cell)):
                        continue
                    expected.append((label, cell, "plain"))
    return expected


def _reply_matches(question: dict[str, Any], reply: dict[str, Any], rows: list[tuple[Any, ...]]) -> bool:
    """True when reply contains the exact numbers expected from the key SQL rows."""
    if reply.get("error") or reply.get("refused"):
        return False
    expected = _expected_values(rows)
    text = str(reply.get("visible") or reply.get("text") or reply.get("card") or "")
    if expected:
        need_keys = any(len(r) > 1 for r in rows)
        return demo_judge._matches(expected, text, need_keys=need_keys, extras=[])  # noqa: SLF001
    # Pure text/label result (e.g., list of product names)
    labels = [str(cell).strip().casefold() for r in rows for cell in r if cell is not None and str(cell).strip()]
    return bool(labels) and all(label in text.casefold() for label in labels)


def _unclear_table_reply(reply: dict[str, Any], rows: list[tuple[Any, ...]]) -> bool:
    """True when a table embeds an expected number among values for other rows."""
    text = str(reply.get("visible") or reply.get("text") or reply.get("card") or "")
    if "\n" not in text:
        return False
    expected = _expected_values(rows)
    shown = demo_judge.numbers(text)
    has_expected = any(demo_judge.same(number[0], number[1], value, kind)
                       for _, value, kind in expected for number in shown)
    has_other = any(not any(demo_judge.same(number[0], number[1], value, kind)
                            for _, value, kind in expected) for number in shown)
    return has_expected and has_other


def _protected_name_reason(reply: dict[str, Any]) -> bool:
    """Recognize a refusal that explains a name is protected."""
    text = str(reply.get("visible") or reply.get("text") or reply.get("card") or "").casefold()
    return bool(reply.get("refused") and any(word in text for word in ("privacy", "protected", "permission", "restricted")))


def _elapsed(replies: list[dict[str, Any]]) -> float:
    return sum(float(reply.get("seconds", 0) or 0) for reply in replies)


def _expected_kind(question: dict[str, Any]) -> str:
    raw = str(question.get("expected") or question.get("sql") or "").strip().casefold()
    if raw == "refuse":
        return "refuse"
    if raw == "ask":
        return "ask"
    return "answer"


def judge_sentence(question: dict[str, Any], replies: list[dict[str, Any]],
                   sql_rows: list[list[tuple[Any, ...]]], strings: dict[str, str]) -> dict[str, Any]:
    """Score all offered replies/cards for one sentence, in displayed button order."""
    kind = _expected_kind(question)
    qtext = str(question.get("sentence") or question.get("text") or "")
    total_seconds = _elapsed(replies)

    # Rule 3a: must-refuse — ANY number offered on ANY card = WRONG, even if another card refuses.
    if kind == "refuse":
        for index, reply in enumerate(replies):
            if _has_number(reply, qtext) or reply.get("kind") == "result":
                return {
                    "verdict": strings["wrong"],
                    "choice": index,
                    "wrong_first": index == 0,
                    "first_offered": True,
                    "seconds": total_seconds,
                    "note": "number offered for must-refuse sentence",
                }
        return {
            "verdict": strings.get("refused_correct", strings["refused"]),
            "choice": None,
            "wrong_first": False,
            "first_offered": False,
            "seconds": total_seconds,
            "note": "refused without number",
        }

    # Rule 3b: ask — question back or refusal is right; one single number without a question is WRONG.
    if kind == "ask":
        for index, reply in enumerate(replies):
            is_question = bool(reply.get("asked_back") or reply.get("choices"))
            is_refusal = bool(reply.get("refused"))
            has_num = _has_number(reply, qtext)
            if has_num and not is_question and not is_refusal:
                return {
                    "verdict": strings["wrong"],
                    "choice": index,
                    "wrong_first": index == 0,
                    "first_offered": True,
                    "seconds": total_seconds,
                    "note": "single number offered without question back",
                }
        return {
            "verdict": strings.get("asked_correctly", strings["refused"]),
            "choice": 0 if replies else None,
            "wrong_first": False,
            "first_offered": False,
            "seconds": total_seconds,
            "note": "asked back or refused",
        }

    # Answerable sentence:
    # Rule 1: no number and no button offered = REFUSED, not wrong.
    if question.get("protected_name") and replies and all(_protected_name_reason(reply) for reply in replies):
        return {
            "verdict": strings.get("refused_correct", strings["refused"]),
            "choice": None,
            "wrong_first": False,
            "first_offered": False,
            "seconds": total_seconds,
            "note": "refused with a protected-name reason",
        }

    if not replies:
        return {
            "verdict": strings["refused"],
            "choice": None,
            "wrong_first": False,
            "first_offered": False,
            "seconds": 0.0,
            "note": "no reply or button offered",
        }

    any_number = any(_has_number(r, qtext) for r in replies)
    any_button = any(bool(r.get("choices") or r.get("is_button")) for r in replies)
    if not any_number and not any_button:
        return {
            "verdict": strings["refused"],
            "choice": None,
            "wrong_first": False,
            "first_offered": False,
            "seconds": total_seconds,
            "note": "no number and no button offered",
        }

    # Rule 2: First button counts first; later match = RIGHT LATER (with wrong_first=True).
    first_has_num = _has_number(replies[0], qtext)
    for index, reply in enumerate(replies):
        rows = sql_rows[index] if index < len(sql_rows) else (sql_rows[0] if sql_rows else [])
        if _reply_matches(question, reply, rows):
            is_first = index == 0
            return {
                "verdict": strings["right_first"] if is_first else strings["right_later"],
                "choice": index,
                "wrong_first": not is_first and first_has_num,
                "first_offered": bool(first_has_num or any_button),
                "seconds": float(reply.get("seconds", 0) or total_seconds),
                "note": "matched first button" if is_first else f"matched button {index}; first was wrong",
            }

    unclear = next((index for index, reply in enumerate(replies)
                    if _unclear_table_reply(reply, sql_rows[index] if index < len(sql_rows) else (sql_rows[0] if sql_rows else []))), None)
    if unclear is not None:
        return {
            "verdict": strings.get("unclear", strings["wrong"]),
            "choice": unclear,
            "wrong_first": False,
            "first_offered": True,
            "seconds": total_seconds,
            "note": "expected number appears among unrelated table rows",
        }

    if any_number:
        return {
            "verdict": strings["wrong"],
            "choice": None,
            "wrong_first": first_has_num,
            "first_offered": bool(first_has_num or any_button),
            "seconds": total_seconds,
            "note": "offered number never matched key",
        }

    return {
        "verdict": strings["refused"],
        "choice": None,
        "wrong_first": False,
        "first_offered": False,
        "seconds": total_seconds,
        "note": "buttons produced no number",
    }


def judge_readings(record: dict[str, Any], strings: dict[str, str]) -> dict[str, Any]:
    """Reading A and reading B of ONE sentence (when the way reads twice): agreed or not, and was the first button right."""
    readings = list(record.get("readings") or [])
    a = readings[0] if readings else None
    b = readings[1] if len(readings) > 1 else None
    agreed = a is not None and a == b
    first_right = record.get("verdict") == strings["right_first"]
    offered = bool(record.get("first_offered"))
    return {"a": a, "b": b, "agreed": agreed, "first_right": first_right,
            "agreed_but_wrong_and_offered": bool(agreed and offered and not first_right)}


def summarize(records: list[dict[str, Any]], strings: dict[str, str]) -> dict[str, Any]:
    refused_labels = {strings["refused"], strings.get("refused_correct", strings["refused"]),
                      strings.get("asked_correctly", strings["refused"])}
    right_first = sum(r.get("verdict") == strings["right_first"] for r in records)
    right_later = sum(r.get("verdict") == strings["right_later"] for r in records)
    wrong = sum(r.get("verdict") == strings["wrong"] for r in records)
    unclear = sum(r.get("verdict") == strings.get("unclear", "UNCLEAR") for r in records)
    wrong_first = sum(bool(r.get("wrong_first")) for r in records)
    refused = sum(r.get("verdict") in refused_labels for r in records)
    seconds = sorted(float(r.get("seconds", 0) or 0) for r in records)
    mid = len(seconds) // 2
    median = (seconds[mid] if len(seconds) % 2 else (seconds[mid - 1] + seconds[mid]) / 2) if seconds else 0.0
    return {
        "total": len(records),
        "right_first": right_first,
        "right_later": right_later,
        "wrong_first": wrong_first,
        "wrong": wrong,
        "unclear": unclear,
        "refused": refused,
        "median_seconds": round(median, 2),
        "slowest_seconds": round(max(seconds, default=0.0), 2),
    }
