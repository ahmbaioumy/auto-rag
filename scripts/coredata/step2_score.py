"""The strict score of a run against the generator's truth (measurement only, nothing of it is in the app).

A meaning is right only when it names the column AND adds nothing false; a unit is right only when it is the unit (or
none, where nothing is counted); a meaning of a code only when it is the generator's. Invented = wrong.

    python scripts/coredata/step2_score.py <folder with calls.jsonl files>     score recorded replies of an earlier run"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO)]

from scripts.coredata import make_data  # noqa: E402

WAITING = set(make_data.WAIT_NAMES) | {make_data.WAIT_MINUTE_NAME}
# what names the column at all
NAMES = {"call_id": r"(call|contact|interaction).*(id|ident|referen|number|key)|(id|ident|referen|number|key).*(call|contact|interaction)",
         "caller_id": r"caller|customer|client", "call_date": r"date|day|when",
         "waiting": r"wait|queue|delay|before.*answer|until.*answer",
         "talk_seconds": r"talk|conversation|speak", "resolved": r"resolv|solved|solution",
         "channel": r"channel|medium|way of contact|contact (method|type)|type of contact|communication",
         "priority_code": r"priority|service class|class of service|urgen", "queue_id": r"queue|line|department",
         "agent_id": r"agent|employee|staff|person|operator|representative",
         "survey_score": r"survey|satisf|rating|score|feedback|mark", "hold_seconds": r"hold",
         "post_call_work_seconds": r"after.*call|post.?call|wrap", "delivery_id": r"deliver|record|row|entry|transmi|shipment",
         "delivery_version": r"version|correct|revision|status of the deliver",
         make_data.PRIVATE_COLUMN: r"caller|phone|number"}
# what would be a claim the data does not make
FALSE = {"talk_seconds": r"duration of the call|call dur|length of the call",
         "hold_seconds": r"duration of the call(?!.*hold)", "delivery_id": r"or (the )?call",
         "resolved": r"number of", "caller_id": r"\bagent\b", "call_id": r"\bcaller\b"}
CODES = {"channel": {"V": "voice", "C": "chat", "B": "callback", "voice": "voice", "chat": "chat", "callback": "callback"}}
_PAIR = re.compile(r"(?<![\w])([A-Z0-9]{1,3})(?![\w])['\"]?\s*(?:=|:|\bfor\b|\bmeans\b)\s*['\"]?([A-Za-z]+)")


def concept(name: str) -> str:
    return "waiting" if name in WAITING else name


def code_truth(column: str, code: str, month: str) -> str | None:
    if column == "priority_code":
        if code == "P":
            return "priority" if month < make_data.value_of("priority_code_change_from") else "overflow"
        return {"N": "normal", "H": "priority"}.get(code)
    return CODES.get(column, {}).get(code)


def unit_of(name: str) -> str | None:
    if name == make_data.WAIT_MINUTE_NAME:
        return "minutes"
    seconds = name in WAITING or name in ("talk_seconds", "hold_seconds", "post_call_work_seconds")
    return "seconds" if seconds else None


def unit_word(text: str | None) -> str | None:
    value = (text or "").strip().casefold()
    if re.fullmatch(r"s|sec|secs|seconds?", value):
        return "seconds"
    if re.fullmatch(r"m|min|mins|minutes?", value):
        return "minutes"
    return None


def meaning_state(name: str, said: str | None, month: str) -> str:
    if said is None:
        return "missing"
    if not re.search(NAMES[concept(name)], said, re.I) or re.search(FALSE.get(name, r"(?!)"), said, re.I):
        return "wrong"
    units = {u for u in ("seconds", "minutes", "hours") if re.search(rf"\b{u[:-1]}s?\b", said, re.I)}
    if units and units != {unit_of(name)}:
        return "wrong"
    for code, word in _PAIR.findall(said):
        truth = code_truth(name, code, month)
        if truth is None or not truth.startswith(word.casefold()):
            return "wrong"
    return "right"


def unit_state(name: str, said: str | None) -> str:
    expected = unit_of(name)
    if expected is None:
        allowed = said is None or said.strip().casefold() in ("none", "no unit", "n/a", "unitless")
        points = name == "survey_score" and said is not None and said.strip().casefold() in ("points", "score")
        return "right" if allowed or points else "wrong"
    return "missing" if said is None else "right" if unit_word(said) == expected else "wrong"


def empty() -> dict:
    return {"right": 0, "missing": 0, "wrong": 0}


def recorded(folder: Path, kept=lambda field, value: value) -> dict:
    """The replies of a run as they were (`kept`: what the app would now keep of each value)."""
    result = {"meaning": empty(), "unit": empty(), "codes": empty(), "wrong_list": []}
    for path in sorted(Path(folder).rglob("calls.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            call = json.loads(line)
            names = dict(re.findall(r'^E\d+ (C\d+)(?: \([^)]*\))?: "([^"]+)"', call["evidence"], re.M))
            table = re.match(r'TABLE "calls_(\d{4})_(\d{2})"', call["evidence"])
            month = f"{table[1]}-{table[2]}" if table else ""
            for item in json.loads(call["reply"])["items"]:
                if call["kind"] == "TableReply" and item["subject"] != "T1" and table:
                    name, field = names[item["subject"]], item["field"]
                    said = item["assertion"]["value"]
                    said = None if said is None else kept(field, said)
                    state = (meaning_state(name, said, month) if field == "meaning" else
                             unit_state(name, said) if field == "unit" else None)
                    if state:
                        result[field][state] += 1
                        if state == "wrong":
                            result["wrong_list"].append(f"{month} {name} {field}: {said!r}")
                elif call["kind"] == "ColumnReply" and item["transform"]["value"]:
                    name = names.get(item["source"], "")
                    month = re.search(rf'{item["source"]} \((\d{{4}}-\d{{2}})\)', call["evidence"])
                    for code in kept("codes", item["transform"]["value"]["codes"]) or ():
                        truth = code_truth(name, code["source"], month[1] if month else "")
                        state = "right" if truth and code["target"].casefold() == truth else "wrong"
                        result["codes"][state] += 1
                        if state == "wrong":
                            result["wrong_list"].append(f"{name} code {code['source']} -> {code['target']}")
    return result


def pages(world, findings) -> dict:
    """The meanings of codes the app proposes on its code pages."""
    result = {**empty(), "wrong_list": []}
    months = world.month_tables()
    for page in findings.code_pages.values():
        for table_id, codes in page.meanings.items():
            column = next(world.column_name[c.resource.id][1] for canonical in findings.topic.canonicals
                          if canonical.id == page.canonical_id for t, c in canonical.members.items() if t == table_id)
            for code, meaning in codes.items():
                truth = code_truth(column, code, months.get(table_id, ""))
                state = "missing" if meaning is None else "right" if meaning.casefold() == truth else "wrong"
                result[state] += 1
                if state == "wrong":
                    result["wrong_list"].append(f"{months.get(table_id)} {column} code {code} -> {meaning}")
    return result


def claims(world, found) -> dict:
    """The strict score of what the app holds after its checks."""
    months = world.month_tables()
    held = {(c.subject_ids[0], c.field): c for c in found}
    result = {"meaning": empty(), "unit": empty(), "wrong_list": [], "taken_over": 0}
    for column_id, (table_id, name) in world.column_name.items():
        if table_id not in months:
            continue
        for field in ("meaning", "unit"):
            claim = held.get((column_id, field))
            said = str(claim.value.value) if claim and claim.value is not None and claim.validation == "supported" else None
            state = (meaning_state(name, said, months[table_id]) if field == "meaning" else unit_state(name, said))
            result[field][state] += 1
            result["taken_over"] += bool(claim and claim.check_ids[:1] == ("taken_over",))
            if state != "right":
                result["wrong_list"].append(f"{months[table_id]} {name} {field}: {state} ({said!r})")
    return result


if __name__ == "__main__":
    from autorag.engine.build_prompts import settings
    from autorag.engine.build_read import not_a_unit, supported_text

    def now(field, value):
        if field == "codes":
            return []  # codes are no longer taken from the AI
        if field == "unit":
            return None if not_a_unit(value, settings()) else value
        return supported_text(value, None) if field == "meaning" else value

    for label, kept in (("as they were", lambda _f, v: v), ("as the app keeps them now", now)):
        found = recorded(Path(sys.argv[1]), kept)
        print(label, {k: found[k] for k in ("meaning", "unit", "codes")})
        for line in sorted(set(found["wrong_list"]))[:int(sys.argv[2]) if len(sys.argv) > 2 else 0]:
            print("  ", line)
