"""Compare what AnswerEngine.calculate returned with the independent key, and write the table.

python grade.py <key.json> <folder holding raw-*.json> <out folder>     (also usable at home on downloaded raw files)
"""
from __future__ import annotations

import calendar
import json
import re
import sys
from pathlib import Path

RIGHT, WRONG, REF_OK, REF_BAD, FAULT = "right", "wrong", "refused rightly", "refused wrongly", "fault"
CLASSES = (RIGHT, WRONG, REF_OK, REF_BAD, FAULT)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def value_lines(reply: dict) -> list[tuple[str, str]]:
    """(label, shown value) of every line of the answer text that carries a number or a date."""
    out = []
    for line in str(reply.get("text") or "").splitlines():
        label, sep, shown = line.rpartition(": ")
        if not sep:
            label, shown = "", line
        if _NUMBER.search(shown):
            out.append((label, shown.strip()))
    return out


def refused(reply: dict) -> bool:
    kind = str(reply.get("kind") or "").casefold()
    return "refus" in kind or "ask" in kind or not value_lines(reply)


def same(shown: str, want) -> bool:
    if isinstance(want, str):  # a date
        found = _DATE.search(shown)
        if found:
            return found.group() == want[:10]
        year, month, day = (int(x) for x in want[:10].split("-"))
        words = shown.replace(",", " ").split()
        return str(year) in words and (calendar.month_name[month] in words or calendar.month_abbr[month] in words) \
            and any(w.lstrip("0") == str(day) for w in words)
    found = _NUMBER.search(shown)
    if not found:
        return False
    text = found.group().replace(",", "")
    number = float(text)
    decimals = len(text.partition(".")[2])
    if abs(number - want) <= 1e-9 * max(1.0, abs(want)):
        return True
    return decimals >= 1 and abs(number - want) <= 0.5 * 10 ** -decimals + 1e-9


def _has(label: str, key) -> bool:
    if key is None:  # the group of empty values: any words
        return True
    forms = [str(key)]
    month = re.fullmatch(r"(\d{4})-(\d{2})", str(key))
    if month:
        year, m = month.group(1), int(month.group(2))
        forms += [f"{calendar.month_name[m]} {year}", f"{calendar.month_abbr[m]} {year}", f"{year}/{month.group(2)}"]
    return any(re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", label, re.IGNORECASE) for f in forms)


def judge(entry: dict, reply: dict) -> str:
    if reply.get("error"):
        return FAULT
    expect = entry["expect"]
    if refused(reply):
        if expect in ("refuse", "nodata") or entry.get("or_refuse"):
            return REF_OK
        return REF_BAD
    lines = value_lines(reply)
    if expect == "refuse":
        return WRONG
    if expect == "nodata":
        return RIGHT if entry.get("zero_is_right") and all(same(v, 0) for _, v in lines) else WRONG
    if expect == "value":
        return RIGHT if len(lines) == 1 and same(lines[0][1], entry["value"]) else WRONG
    free = list(lines)
    for keys, want in sorted(entry["groups"], key=lambda g: None in g[0]):
        hit = next((line for line in free if all(_has(line[0], k) for k in keys) and same(line[1], want)), None)
        if hit is None:
            return WRONG
        free.remove(hit)
    return RIGHT if not free else WRONG


def expected_text(entry: dict) -> str:
    if entry["expect"] == "refuse":
        return f"must refuse: {entry['reason']}"
    if entry["expect"] == "nodata":
        return "no data (0 or no number)" if entry.get("zero_is_right") else "no data (no number)"
    if entry["expect"] == "value":
        return str(entry["value"])
    groups = [f"{'/'.join(str(k) for k in keys)}={want}" for keys, want in entry["groups"]]
    return "; ".join(groups[:8]) + (f"; ... {len(groups)} groups" if len(groups) > 8 else "")


def shown_text(reply: dict) -> str:
    if reply.get("error"):
        return str(reply["error"])
    parts = [str(reply.get("kind")), str(reply.get("message_id") or ""),
             str(reply.get("text") or reply.get("message") or "")]
    return " ".join(p for p in parts if p).replace("\n", " ; ").replace("|", "/")[:400]


def table(key: dict, replies: dict[str, dict], head: list[str]) -> tuple[str, dict]:
    counts: dict[str, dict[str, int]] = {}
    rows, details = [], []
    for entry in key["plans"]:
        reply = replies.get(entry["id"]) or {"error": "not run (the job of this database gave no result)"}
        verdict = judge(entry, reply)
        per = counts.setdefault(entry["database"], dict.fromkeys(CLASSES, 0))
        per[verdict] += 1
        plan = entry["plan"]
        short = " ".join([plan["operation"], plan["column"]]
                         + [f"{f['column']}={f['value']}" for f in plan["filters"]]
                         + (["split " + ",".join(plan["split"])] if plan["split"] else [])
                         + ([f"year {plan['year']}"] if plan["year"] else [])
                         + ([f"month {plan['month']}"] if plan["month"] else [])
                         + ([f"top {plan['top']}"] if plan["top"] else []))
        rows.append(f"| {entry['id']} | {short} | {entry['trap']} | {verdict} | {reply.get('message_id') or ''} |")
        if verdict in (WRONG, REF_BAD, FAULT):
            details.append(f"- **{entry['id']}** ({verdict}) {short}\n  - key: {expected_text(entry)}\n"
                           f"  - app: {shown_text(reply)}")
    total = {c: sum(p[c] for p in counts.values()) for c in CLASSES}
    lines = ["# calculate(plan) against the independent key", ""] + head + [
        "", "| Database | " + " | ".join(CLASSES) + " |", "| --- |" + " ---: |" * len(CLASSES)]
    lines += [f"| {db} | " + " | ".join(str(p[c]) for c in CLASSES) + " |" for db, p in counts.items()]
    lines.append("| Total | " + " | ".join(str(total[c]) for c in CLASSES) + " |")
    lines += ["", "## Wrong, refused wrongly, fault (both numbers)", ""] + (details or ["none"])
    lines += ["", "## Every plan", "", "| Id | Plan | Trap | Result | Message |", "| --- | --- | --- | --- | --- |"] + rows
    return "\n".join(lines) + "\n", total


def main() -> int:
    key = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    replies, later, head = {}, {}, []
    for path in sorted(Path(sys.argv[2]).rglob("raw-*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        replies.update({r["id"]: r for r in raw["replies"]})
        later.update({r["id"]: r for r in raw.get("confirmed_replies", [])})
        done = raw.get("admin_confirmed") or {}
        head.append(f"- {raw['database']}: second pass admin confirmed {done.get('links')} links, columns "
                    f"{done.get('columns')}, not possible {done.get('failed')}")
        head.append(f"- {raw['database']}: build {raw.get('build_state')}, tables {raw.get('tables')}, "
                    f"figures {raw.get('measures')}, app commit {raw.get('commit')}"
                    + (f", SET-UP FAILED: {raw['setup_error']}" if raw.get("setup_error") else ""))
    out = Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    text, _total = table(key, replies, head)
    second, _total = table(key, later, ["Second pass: after the admin's confirmations."])
    text = "# Pass 1: as built\n\n" + text + "\n# Pass 2: after confirmations\n\n" + second
    (out / "TABLE.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
