"""target80r: two readings of one question by the same AI over the same menu, and one click where they differ.

  stage1   no AI: the saved answers of a target80m run (M1 as first reading, M1q as second) through the rule.
  run      one arm over one part: --arm T8|T14|T30|G --part 1..4
  report   scores every saved run; the tables

The first reading is arm M1 of target80_menu, unchanged. Second readings: R1 = M1q (no thinking), R2 = the menu with
the figures in the other order, no thinking, R3 = the newest question alone first and, only if the AI says that it
refers to something before, once more with the conversation. The app compares the two CHOICES part by part. Alike =
answer; else both choices are offered in plain words and no number is shown before the click. The app orders the two
sides of a comparison and writes the sentence. A closing call is measured beside it and releases nothing.
Nothing here reads the words of a question; no key or question kind reaches a prompt."""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import json
import os
import statistics
import subprocess
import sys
import time
import traceback
import types
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_menu as M  # noqa: E402
import target80_second as T  # noqa: E402
import target80c_repairs as R  # noqa: E402

DATA = HERE / "target80_two_data"
READINGS = ("R1", "R2", "R3")
PARTS = ("figure", "period", "filters", "split", "rank", "compare", "item")
SYMMETRIC = ("values", "difference")
REFERS = "refers_before"
GOOD = ("right", "corrected", "rightly")
ONE = dt.timedelta(days=1)


def setting(name: str) -> Any:
    return json.loads((DATA / "settings.json").read_text(encoding="utf-8"))[name]


def words_file() -> dict[str, Any]:
    return json.loads((DATA / "texts.json").read_text(encoding="utf-8"))


def text(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8").strip()


# ---- 1: two choices, part by part ---------------------------------------------------------------------------------------
def days_in(c: Any, figure: str, part: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """The days of a period inside the data; None = every day there is (no period said, or all of it)."""
    if not part:
        return None
    first, until = dt.date.fromisoformat(part["from"]), dt.date.fromisoformat(part["until"])
    held = c.sources[c.figures[figure]["source"]]["range"]
    if held:
        low, high = dt.date.fromisoformat(str(held[0])[:10]), dt.date.fromisoformat(str(held[1])[:10]) + ONE
        inside = (max(first, low), min(until, high))
        if inside == (low, high):
            return None
        if inside[0] < inside[1]:
            first, until = inside
    return first.isoformat(), until.isoformat()


def canon_leg(c: Any, figure: str, parts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    meta = c.figures[figure]
    source = c.sources[meta["source"]]
    period = next((p for p in parts if p["t"] == "period"), None)
    sets: dict[str, set] = {}
    bounds = []
    for p in parts:
        if p["t"] != "filter":
            continue
        column, op, values = p["dimension"], p["op"], p["values"]
        if column in source["filters"]:
            every = set(source["values"][column])
            chosen = {str(v) for v in values} if op == "in" else every - {str(v) for v in values}
            sets[column] = sets.get(column, chosen) & chosen
        else:
            bounds.append((column, op, tuple(sorted(float(v) for v in values))))
    counted = meta.get("part") or () if meta["kind"] == "share" else ()
    kept = [(column, tuple(sorted(values))) for column, values in sets.items()
            if column in counted or values != set(source["values"][column])]
    return {"figure": figure, "period": days_in(c, figure, period),
            "filters": tuple(sorted([*((a, "in", b) for a, b in kept), *bounds], key=repr)),
            "split": tuple(sorted(d for p in parts if p["t"] == "split" for d in p["dimensions"]))}


def canon_claim(c: Any, part: Mapping[str, Any]) -> tuple:
    def side(value: Mapping[str, Any]) -> tuple:
        if value["of"] == "number":
            return ("number", float(value["value"]))
        leg = canon_leg(c, value["figure"], value["parts"])
        return (value["of"], *(leg[k] for k in ("figure", "period", "filters")))

    left, relation, right = side(part["left"]), part["relation"], side(part["right"])
    if relation in ("lt", "le"):
        left, relation, right = right, {"lt": "gt", "le": "ge"}[relation], left
    if relation in ("eq", "ne"):
        left, right = sorted((left, right), key=repr)
    return left, relation, right


def canon(c: Any, choice: Mapping[str, Any]) -> dict[str, Any]:
    parts = choice.get("parts") or []
    rank = next((p for p in parts if p["t"] == "rank"), None)
    item = next((p for p in parts if p["t"] == "item"), None)
    compare = next((p for p in parts if p["t"] == "compare"), None)
    legs = [canon_leg(c, choice["figure"], parts)]
    op = ""
    if compare:
        legs.append(canon_leg(c, compare["other"]["figure"], compare["other"].get("parts") or []))
        op = compare["op"]
        if op in SYMMETRIC and legs[0]["split"] == legs[1]["split"]:
            op = "both"  # the app shows both values and their difference for either word
    return {"legs": legs, "op": op, "rank": (rank["direction"], rank["n"]) if rank else None,
            "item": (item["dimension"], item["value"]) if item else None,
            "claims": {canon_claim(c, p) for p in parts if p["t"] == "claim"}}


def compare(c: Any, a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """Two readable answer choices: {"alike", "different": names of the parts}. Numbers are never looked at."""
    one, two = canon(c, a), canon(c, b)
    different = [name for name in ("rank", "item", "claims") if one[name] != two[name]]
    if one["op"] != two["op"]:
        different.append("comparison")

    def legs(order: Sequence[int]) -> list[str]:
        found = []
        for at, other in enumerate(order):
            if at < len(one["legs"]) and other < len(two["legs"]):
                found += [k if at == 0 else f"other {k}" for k in one["legs"][at]
                          if one["legs"][at][k] != two["legs"][other][k]]
        return found

    if len(one["legs"]) != len(two["legs"]):
        different += legs((0,))
    elif len(one["legs"]) == 2 and one["op"] in ("both", "values") and one["op"] == two["op"]:
        different += min(legs((0, 1)), legs((1, 0)), key=len)
    else:
        different += legs(range(len(one["legs"])))
    return {"alike": not different, "different": different}


# ---- plain words, and 3: the order and the sentence of a comparison ------------------------------------------------------
def number(value: Any) -> str:
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return f"{int(value):,}" if isinstance(value, (int, float)) else str(value)


def period_words(days: tuple[str, str] | None) -> str:
    said = words_file()
    if not days:
        return said["all_data"]
    first, until = (dt.date.fromisoformat(d) for d in days)
    year = first.year
    if (first, until) == (dt.date(year, 1, 1), dt.date(year + 1, 1, 1)):
        return said["year"].format(year=year)
    if first.day == 1 and until == M.month_start(year, first.month + 1):
        return said["month"].format(month=said["months"][first.month - 1], year=year)
    if first.day == 1 and first.month % 3 == 1 and until == M.month_start(year, first.month + 3):
        return said["quarter"].format(quarter=(first.month + 2) // 3, year=year)
    if until == first + ONE:
        return first.isoformat()
    return said["span"].format(first=first.isoformat(), last=(until - ONE).isoformat())


def filter_words(filters: Sequence[Mapping[str, Any]]) -> list[str]:
    said = words_file()
    return [said["filter"].format(column=p["dimension"], operator=said["operators"][p["op"]],
                                  values=", ".join(str(v) for v in p["values"])) for p in filters if p["t"] == "filter"]


def leg_words(c: Any, figure: str, parts: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """The words of each part of one leg, by part name."""
    said = words_file()
    period = next((p for p in parts if p["t"] == "period"), None)
    split = [d for p in parts if p["t"] == "split" for d in p["dimensions"]]
    out = {"figure": c.figures[figure]["name"],
           "period": period_words((period["from"], period["until"]) if period else None)}
    if filter_words(parts):
        out["filters"] = "; ".join(filter_words(parts))
    if split:
        out["split"] = said["split"].format(columns=", ".join(split))
    return out


def part_words(c: Any, choice: Mapping[str, Any]) -> dict[str, str]:
    said = words_file()
    parts = choice.get("parts") or []
    out = leg_words(c, choice["figure"], parts)
    for p in parts:
        if p["t"] == "rank":
            out["rank"] = said[p["direction"]].format(n=p["n"])
        if p["t"] == "item":
            out["item"] = said["item"].format(value=p["value"])
        if p["t"] == "compare":
            other = leg_words(c, p["other"]["figure"], p["other"].get("parts") or [])
            out["compare"] = f"{said['versus'][p['op']]} {', '.join(other.values())}"
    return out


def claim_words(c: Any, part: Mapping[str, Any]) -> str:
    def side(value: Mapping[str, Any]) -> str:
        if value["of"] == "number":
            return number(value["value"])
        got = ", ".join(leg_words(c, value["figure"], value["parts"]).values())
        return words_file()["records"].format(figure=got) if value["of"] == "records" else got

    return words_file()["claim"].format(left=side(part["left"]), relation=R.words()["relations"][part["relation"]],
                                        right=side(part["right"]))


def plain(c: Any, choice: Mapping[str, Any]) -> str:
    """One choice as a button says it: every compared part stands in it."""
    if choice.get("action") != "answer":
        return words_file()[choice["action"]].format(reason=choice.get("concept", ""))
    said = list(part_words(c, choice).values())
    said += [claim_words(c, p) for p in choice.get("parts") or [] if p["t"] == "claim"]
    return " · ".join(said)


def legs_of(choice: Mapping[str, Any]) -> list[tuple[str, Sequence[Mapping[str, Any]]]]:
    parts = choice.get("parts") or []
    return [(choice["figure"], parts)] + [(p["other"]["figure"], p["other"].get("parts") or [])
                                          for p in parts if p["t"] == "compare"]


def labels(c: Any, choice: Mapping[str, Any]) -> list[str]:
    """One name per leg: what differs between the two sides, else the figure."""
    each = [leg_words(c, figure, parts) for figure, parts in legs_of(choice)]
    if len(each) == 1:
        return [", ".join(each[0].values())]
    names = [k for k in ("figure", "period", "filters") if each[0].get(k) != each[1].get(k)] or ["figure"]
    return [", ".join(leg.get(k, words_file()["all_data"]) for k in names) for leg in each]


def position(c: Any, figure: str, parts: Sequence[Mapping[str, Any]]) -> tuple:
    """Where a side stands in the layer's own lists."""
    source = c.sources[c.figures[figure]["source"]]
    found = [list(c.figures).index(figure)]
    for p in parts:
        if p["t"] == "filter" and p["dimension"] in source["values"]:
            listed = source["values"][p["dimension"]]
            found += sorted(listed.index(str(v)) for v in p["values"] if str(v) in listed)
    return tuple(found)


def sentence(c: Any, choice: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any] | None:
    """{"text", "checks": [{"group", "high", "low", "amount"}]} of a shown comparison; None where there is none."""
    rows = result.get("rows") or []
    if not rows or len(legs_of(choice)) < 2:
        return None
    legs = legs_of(choice)
    said, name = words_file(), labels(c, choice)
    op = next(p["op"] for p in choice["parts"] if p["t"] == "compare")
    order = [0, 1]
    if op in SYMMETRIC:  # by date, the later side first; else as the layer lists them
        starts = [next((p["from"] for p in parts if p["t"] == "period"), "") for _, parts in legs]
        if all(starts) and starts[0] != starts[1]:
            order = sorted((0, 1), key=lambda i: starts[i], reverse=True)
        else:
            order = sorted((0, 1), key=lambda i: position(c, *legs[i]))
    values = [{tuple(r["group"]): r for r in rows if r["leg"] == n} for n in (0, 1)]
    lines, checks = [], []
    for group in dict.fromkeys([*values[order[0]], *values[order[1]]]):
        where = f" ({', '.join(group)})" if group else ""
        for n in order:
            if group in values[n]:
                lines.append(said["sentence_value"].format(label=name[n] + where, value=number(values[n][group]["value"])))
        if any(group not in v for v in values) or values[0][group]["unit"] != values[1][group]["unit"]:
            continue
        a, b = (values[n][group]["value"] for n in order)
        first, second = name[order[0]] + where, name[order[1]] + where
        if op in SYMMETRIC:
            if a == b:
                lines.append(said["sentence_same"].format(first=first, second=second))
                continue
            high, low = (order[0], order[1]) if a > b else (order[1], order[0])
            checks.append({"group": list(group), "high": high, "low": low, "amount": abs(a - b)})
            lines.append(said["sentence_higher"].format(high=name[high] + where, low=name[low] + where,
                                                        amount=number(abs(a - b))))
        elif b:
            amount = 100.0 * (a - b) / b if op == "percent_change" else 100.0 * a / b
            lines.append(said[f"sentence_{op}"].format(first=first, second=second, amount=number(amount)))
    return {"text": " ".join(lines), "checks": checks}


def sentence_holds(result: Mapping[str, Any], told: Mapping[str, Any]) -> bool:
    values = {(r["leg"], tuple(r["group"])): r["value"] for r in result["rows"]}
    return all(values[x["high"], tuple(x["group"])] > values[x["low"], tuple(x["group"])]
               and abs(values[x["high"], tuple(x["group"])] - values[x["low"], tuple(x["group"])] - x["amount"]) < 1e-9
               and number(x["amount"]) in told["text"] for x in told["checks"])


# ---- 2: the outcome of two readings -------------------------------------------------------------------------------------
def readable(reading: Mapping[str, Any]) -> bool:
    refusal = (reading.get("result") or {}).get("refusal", "")
    return bool(reading.get("choice")) and not reading.get("error") and not refusal.startswith("check failed")


def shared_claims(c: Any, reading: Mapping[str, Any], others: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The reading's result with only the claims that both readings carry: only those may say "Not quite"."""
    result = dict(reading["result"])
    if "claims" not in result:
        return result
    mine = [p for p in reading["choice"].get("parts") or [] if p["t"] == "claim"]
    theirs = [{canon_claim(c, p) for p in o["choice"].get("parts") or [] if p["t"] == "claim"} for o in others]
    keep = [all(canon_claim(c, p) in t for t in theirs) and len(theirs) > 0 for p in mine]
    notes = iter(result.get("notes") or [])
    paired = [(x, next(notes) if x["status"] != "true" else None) for x in result["claims"]]
    result["claims"] = [x for (x, _), ok in zip(paired, keep) if ok]
    result["notes"] = [note for (_, note), ok in zip(paired, keep) if ok and note]
    return result


def decide(c: Any, first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, Any]:
    """{"outcome": "answer" | "click" | "none", "options": the readings shown, "different": parts}."""
    out: dict[str, Any] = {"outcome": "none", "options": [], "different": []}
    if first.get("error") or second.get("error"):
        return out
    have = [r for r in (first, second) if readable(r)]
    if not any(r["choice"]["action"] == "answer" for r in have):
        return out  # both ask back or say missing, or neither is a choice
    both = len(have) == 2 and all(r["choice"]["action"] == "answer" for r in have)
    if both:
        got = compare(c, first["choice"], second["choice"])
        out["different"] = got["different"]
        if got["alike"]:
            shown = {**first, "result": shared_claims(c, first, [second])}
            return {**out, "outcome": "answer", "options": [shown]}
    elif len(have) == 2:
        out["different"] = ["ask or missing"]
    else:
        out["different"] = ["one reading has no choice"]
    options = [{**r, "result": shared_claims(c, r, [o for o in (first, second) if o is not r and readable(o)])}
               for r in have]
    return {**out, "outcome": "click", "options": options}


def chips(c: Any, choice: Mapping[str, Any], marks: Sequence[str]) -> dict[str, Any]:
    """The parts taken over from earlier turns as data, and the first line that says them."""
    if choice.get("action") != "answer":
        return {"chips": [], "line": ""}
    said = part_words(c, choice)
    found = [{"part": p, "text": said[p]} for p in PARTS if p in marks and p in said]
    line = words_file()["still"].format(parts=", ".join(x["text"] for x in found)) if found else ""
    return {"chips": found, "line": line}


# ---- the readings -------------------------------------------------------------------------------------------------------
class Reading:
    """A server for one reading: its prompt slot, one more line after the turns, one more field in the form."""

    def __init__(self, inner: Any, slot: int = 0, line: str = "", marks: bool = False, refers: bool = False) -> None:
        self.inner, self.slot, self.line, self.marks, self.refers, self.had = inner, slot, line, marks, refers, []

    def form(self, schema: Mapping[str, Any]) -> dict[str, Any]:
        out = copy.deepcopy(dict(schema))
        answer, back = out["anyOf"]
        if self.marks:
            answer["properties"]["from_before"] = {"type": "array", "maxItems": len(PARTS),
                                                   "items": {"type": "string", "enum": list(PARTS)}}
        if self.refers:
            back["properties"]["reason"]["enum"].append(REFERS)
        return out

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        if path == "/apply-template" and self.line:
            messages = [dict(m) for m in body["messages"]]
            messages[1]["content"] += "\n" + self.line
            body = {**body, "messages": messages}
        if path == "/completion":
            body = {**body, "id_slot": self.slot}
            if "json_schema" in body and (self.marks or self.refers):
                body["json_schema"] = self.form(body["json_schema"])
        got = self.inner.post(path, body)
        if self.marks and path == "/completion" and "json_schema" in body:
            menu = T.read_json(got.get("content") or "")
            self.had = [x for x in menu.pop("from_before", None) or [] if x in PARTS]
            if menu:
                got = {**got, "content": json.dumps(menu, ensure_ascii=False)}
        return got


def read_once(server: Any, c: Any, turns: Sequence[Mapping[str, str]], arm: str, ids: Sequence[str],
              fix: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"menu": {}, "choice": {}, "result": {"refusal": "not finished"}}
    try:
        M.ask_menu(server, c, turns, arm, ids, fix, out)
    except TimeoutError:
        out.update(error="timeout", result={"refusal": "timeout"})
    except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
        if type(error).__name__ == "Blocked":
            raise
        traceback.print_exc()
        kind = f"{type(error).__name__}: {error}"[:300]
        out.update(error="timeout" if "timed out" in kind.casefold() else kind, result={"refusal": kind})
    return out


def second_reading(server: Any, name: str, c: Any, turns: Sequence[Mapping[str, str]], fix: Sequence[str]) -> dict:
    """R1, R2 or R3 over `server` (anything with .post)."""
    ids = list(c.figures)
    earlier = len(turns) > 1
    marked = Reading(server, 1 if name == "R2" else 0, text("mark.txt") if earlier else "", marks=earlier)
    if name == "R1":
        out = read_once(marked, c, turns, "M1q", ids, fix)
    elif name == "R2":
        out = read_once(marked, c, turns, "M1q", ids[::-1], fix)
    else:
        if earlier:
            alone = Reading(server, 0, text("refers.txt"), refers=True)
            out = read_once(alone, c, turns[-1:], "M1q", ids, fix)
            if out["menu"].get("reason") != REFERS:
                return {**out, "marks": []}
        out = read_once(marked, c, turns, "M1q", ids, fix)
        out["went_back"] = earlier
    return {**out, "marks": marked.had}


# ---- 4: the closing call, measured beside --------------------------------------------------------------------------------
def facts(c: Any, reading: Mapping[str, Any]) -> list[dict[str, str]]:
    choice, result = reading["choice"], reading["result"]
    name, said = labels(c, choice), words_file()
    out = []
    for row in (result.get("rows") or [])[: setting("shown_rows")]:
        where = f" ({', '.join(row['group'])})" if row["group"] else ""
        out.append(said["fact"].format(label=name[row["leg"]] + where, value=number(row["value"]), unit=row["unit"]))
    told = sentence(c, choice, result)
    if told:
        out.append(told["text"])
    return [{"id": f"f{i}", "text": t} for i, t in enumerate(out, 1)]


def closing(server: Any, c: Any, turns: Sequence[Mapping[str, str]], reading: Mapping[str, Any],
            slot: int) -> dict[str, Any]:
    known = facts(c, reading)
    schema = {"type": "object", "additionalProperties": False, "required": ["contradicted", "fact"],
              "properties": {"contradicted": {"type": "string", "enum": ["yes", "no"]},
                             "fact": {"type": "string", "enum": [*(x["id"] for x in known), "none"]}}}
    user = (f"USER_TURNS: {json.dumps(list(turns), ensure_ascii=False)}\n"
            f"FACTS: {json.dumps(known, ensure_ascii=False)}")
    messages = [{"role": "system", "content": text("closing.txt")}, {"role": "user", "content": user}]
    reply = T.generate(Reading(server, slot), messages, schema, 0, setting("closing_tokens"), slot)
    got = T.read_json(reply["raw"])
    fact = next((x["text"] for x in known if x["id"] == got.get("fact")), "")
    said = words_file()["not_quite"].format(fact=fact) if got.get("contradicted") == "yes" and fact else ""
    return {"contradicted": got.get("contradicted", ""), "fact": got.get("fact", ""), "text": said, "facts": known}


# ---- one run -------------------------------------------------------------------------------------------------------------
def all_questions(which: str) -> list[dict[str, Any]]:
    return [q for part in ("a", "b") for q in M.part_questions(part)]


def part_of(rows: Sequence[Any], part: int, of: int) -> list[Any]:
    """Contiguous shares: one business stays in the prompt memory."""
    return list(rows[len(rows) * (part - 1) // of: len(rows) * part // of])


def readings_of(arm: str) -> tuple[str, ...]:
    if arm == "T8":
        return READINGS
    chosen = setting("chosen")
    if chosen not in READINGS:
        raise SystemExit("settings.json: choose the second reading first (chosen = R1, R2 or R3)")
    return (chosen,)


class Bench:
    """The companies of the questions and their databases, made once."""

    def __init__(self, folder: Path, fix: Sequence[str]) -> None:
        self.folder, self.fix, self.had = folder, fix, {}

    def __call__(self, name: str) -> Any:
        if name not in self.had:
            self.had[name] = T.company(T.figures_of(name), M.database_of(name, self.folder), self.fix)
        return self.had[name]


def run(args: argparse.Namespace) -> int:
    if args.arm == "G":
        return run_gpt(args)
    import target80_probe as P

    cfg, fix = M.config(), R.parsed(M.config("jobs.json")["repairs"])
    model, names = setting("arms")[args.arm], readings_of(args.arm)
    allowed = setting("seconds")[model]
    questions = part_of(all_questions(args.set), args.part, setting("parts"))
    if args.smoke:
        questions = questions[: setting("smoke_questions")]
    slots = 3 if "R2" in names else 2
    payload: dict[str, Any] = {"arm": args.arm, "part": args.part, "model": model, "set": args.set,
                               "seconds_allowed": allowed, "commit": os.environ.get("GITHUB_SHA", ""),
                               "warm_seconds": {}, "records": []}
    log_dir = args.out.resolve().parent
    log_dir.mkdir(parents=True, exist_ok=True)
    bench, began = Bench(log_dir / "db", fix), time.monotonic()
    with P.model_server(model, args.model_cache, log_dir, slots=slots,
                        context=slots * setting("context_per_slot")) as (server, pinned):
        payload["model_file"] = {"name": pinned["name"], "sha256": pinned["sha256"]}
        timed = M.Timed(server, False)
        for q in questions:
            if time.monotonic() - began > setting("minutes") * 60:
                break
            c = bench(q["company"])
            turns = [{"id": f"u{i}", "text": t} for i, t in enumerate(q["turns"], 1)]
            if q["company"] not in payload["warm_seconds"]:
                spent = M.warm(server, "M1", c, list(c.figures), fix)
                if "R2" in names:
                    spent += M.warm(Reading(server, 1), "M1q", c, list(c.figures)[::-1], fix)
                payload["warm_seconds"][q["company"]] = spent
            record = {"id": q["id"], "set": q["set"], "company": q["company"], "turns": q["turns"],
                      "question": q["turns"][-1], "B": {}}
            timed.deadline, timed.calls, start = time.monotonic() + allowed, [], time.monotonic()
            record["A"] = read_once(timed, c, turns, "M1", list(c.figures), fix)
            record["A"].update(seconds=round(time.monotonic() - start, 1), calls=timed.calls)
            for name in names:  # each reading gets what the first left of the question's time
                timed.deadline, timed.calls = time.monotonic() + allowed - record["A"]["seconds"], []
                start = time.monotonic()
                got = second_reading(timed, name, c, turns, fix)
                got.update(seconds=round(time.monotonic() - start, 1), calls=timed.calls)
                record["B"][name] = got
            if readable(record["A"]) and record["A"]["result"].get("rows"):
                timed.deadline, timed.calls, start = time.monotonic() + allowed, [], time.monotonic()
                try:
                    record["closing"] = closing(timed, c, turns, record["A"], slots - 1)
                except Exception as error:  # noqa: BLE001 - measured beside; its failure costs no answer
                    traceback.print_exc()
                    record["closing"] = {"error": f"{type(error).__name__}: {error}"[:200]}
                record["closing"]["seconds"] = round(time.monotonic() - start, 1)
            payload["records"].append(record)
            T.save(args.out, payload)
            print(f"SENT {args.arm} {q['id']} A {record['A']['seconds']}s "
                  + " ".join(f"{n} {x['seconds']}s {decide(c, record['A'], x)['outcome']}" for n, x in record["B"].items())
                  + f" closing={record.get('closing', {}).get('contradicted')} "
                  f"menu={json.dumps(record['A']['menu'], ensure_ascii=False)[:300]}", flush=True)
    return 0 if payload["records"] else 1


def run_gpt(args: argparse.Namespace) -> int:
    """Arm G: the GPT adapter of gpttest in the llama server's place; one call at a time; a restart goes on."""
    import gpttest as G

    G.NORMAL_MAX_USED = setting("gpt_max_used")
    G.subprocess = types.SimpleNamespace(run=whole_tree_run(setting("gpt_call_seconds")),
                                         TimeoutExpired=subprocess.TimeoutExpired)
    fix, name = R.parsed(M.config("jobs.json")["repairs"]), setting("chosen")
    if name not in READINGS:
        raise SystemExit("settings.json: choose the second reading first")
    folder = args.out.resolve()
    bench = Bench(G.WORK / "two", fix)
    G.catalog_file()

    class Strict(G.Codex):
        """The menu form has parts that may be left out; the output schema wants them all, null allowed."""

        def __init__(self, replies: Path, effort: str) -> None:
            super().__init__(replies)
            self.effort, self.spent = effort, 0.0

        def post(self, path: str, body: dict) -> dict:
            if "json_schema" in body:
                body = {**body, "json_schema": all_required(body["json_schema"])}
            G.EFFORT = self.effort
            got = super().post(path, body)
            if "gpt_seconds" in got:
                self.spent += got["gpt_seconds"]
                got = {**got, "content": json.dumps(without_null(T.read_json(got["content"])), ensure_ascii=False)}
            return got

    tries: dict[str, int] = {}
    waiting = list(all_questions(args.set))
    while waiting:
        q = waiting.pop(0)
        path = folder / "records" / f"{q['id']}.json"
        if path.exists():
            continue
        c = bench(q["company"])
        turns = [{"id": f"u{i}", "text": t} for i, t in enumerate(q["turns"], 1)]
        first = Strict(folder / "replies", setting("gpt_first_effort"))
        other = Strict(folder / "replies", setting("gpt_second_effort"))
        try:
            record = {"id": q["id"], "set": q["set"], "company": q["company"], "turns": q["turns"],
                      "question": q["turns"][-1], "A": read_once(first, c, turns, "M1q", list(c.figures), fix)}
            record["A"]["seconds"] = round(first.spent, 1)
            got = second_reading(other, name, c, turns, fix)
            got["seconds"] = round(other.spent, 1)
            record["B"] = {name: got}
            if readable(record["A"]) and record["A"]["result"].get("rows"):
                other.spent = 0.0
                record["closing"] = {**closing(other, c, turns, record["A"], 0), "seconds": 0}
                record["closing"]["seconds"] = round(other.spent, 1)
        except G.Blocked as why:
            print(f"BLOCKED at {q['id']}: {why}", flush=True)
            tries[q["id"]] = tries.get(q["id"], 0) + 1
            if tries[q["id"]] >= setting("gpt_tries") or "usage" in str(why):
                return 3
            waiting.insert(0, q)
            continue
        T.save(path, record)
        print(f"DONE {q['id']} A {record['A']['seconds']}s B {got['seconds']}s {decide(c, record['A'], got)['outcome']}",
              flush=True)
    records = [json.loads((folder / "records" / f"{q['id']}.json").read_text(encoding="utf-8"))
               for q in all_questions(args.set)]
    T.save(folder / "run-G.json", {"arm": "G", "model": G.MODEL, "set": args.set, "records": records,
                                   "seconds_allowed": setting("seconds")["gpt"]})
    return 0


def whole_tree_run(seconds: float) -> Any:
    """subprocess.run whose time limit also ends the children: the codex shim's own process keeps the pipes open."""

    def run_one(command: Sequence[str], input: bytes | None = None, capture_output: bool = False,
                timeout: float | None = None, **more: Any) -> Any:
        if input is None:  # a short local command
            return subprocess.run(command, capture_output=capture_output, timeout=timeout, **more)
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   **{k: v for k, v in more.items() if k != "check"})
        try:
            out, err = process.communicate(input, timeout=seconds)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, out, err)

    return run_one


def all_required(schema: Any) -> Any:
    if isinstance(schema, list):
        return [all_required(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: all_required(v) for k, v in schema.items() if k != "properties"}
    if "properties" in schema:
        needed = set(schema.get("required") or [])
        out["properties"] = {k: all_required(v) if k in needed else {"anyOf": [all_required(v), {"type": "null"}]}
                             for k, v in schema["properties"].items()}
        out["required"] = list(schema["properties"])
    return out


def without_null(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: without_null(v) for k, v in value.items() if v is not None}
    return [without_null(v) for v in value] if isinstance(value, list) else value


# ---- the score -----------------------------------------------------------------------------------------------------------
def judged(c: Any, scorer: Any, reading: Mapping[str, Any], truth: Mapping[str, Any], due: str) -> tuple[str, str]:
    """M.verdict, except that the sign of a difference is not looked at: the app orders the sides; its sentence is."""
    choice, result = copy.deepcopy(reading["choice"]), reading["result"]
    told = sentence(c, choice, result)
    for part in choice.get("parts") or []:
        if part["t"] == "compare" and part["op"] == "difference":
            part["op"] = "values"
    got = M.verdict(scorer, {**reading, "choice": choice}, truth, due)
    if told and got[0] in GOOD and not sentence_holds(result, told):
        return "wrong", "the sentence"
    return got


def outcome_of(c: Any, scorer: Any, record: Mapping[str, Any], second: str, truth: Mapping[str, Any],
               due: str, allowed: float) -> dict[str, Any]:
    first, other = record["A"], record["B"][second]
    seconds = round(first["seconds"] + other["seconds"], 1)
    late = seconds > allowed or "timeout" in (first.get("error"), other.get("error"))
    got = decide(c, first, other) if not late else {"outcome": "none", "options": [], "different": []}
    verdicts = [judged(c, scorer, x, truth, due) for x in got["options"]]
    if got["outcome"] == "none":
        result, cause = M.verdict(scorer, {"choice": {}, "result": {"refusal": "timeout" if late else "no choice"}},
                                  truth, due)
        kind, cause = ("at_once", "rightly no number") if result == "rightly" else ("no_number", cause)
    elif got["outcome"] == "answer":
        result, cause = verdicts[0]
        kind = "at_once" if result in GOOD else result
        cause = "rightly no number" if result == "rightly" else cause
    else:
        right = next((v for v in verdicts if v[0] in GOOD), None)
        kind, cause = ("one_click", "") if right else ("click_none", " | ".join(v[1] for v in verdicts))
    shown = [x["result"] for x in got["options"] if x["result"].get("rows")]
    false = any(y["status"] == "false" for x in shown for y in x.get("claims") or [])
    options = [{"words": plain(c, x["choice"]), "verdict": v[0], "rows": (x["result"].get("rows") or [])[:4],
                "sentence": (sentence(c, x["choice"], x["result"]) or {}).get("text", ""),
                "notes": x["result"].get("notes") or []} for x, v in zip(got["options"], verdicts)]
    taken = chips(c, got["options"][0]["choice"], other.get("marks") or []) if got["outcome"] == "answer" else \
        {"chips": [], "line": ""}
    end = record.get("closing") or {}
    return {"id": record["id"], "set": record["set"], "due": due, "kind": kind, "cause": cause, "seconds": seconds,
            "timeout": late, "click": got["outcome"] == "click", "different": got["different"],
            "question": record["question"], "options": options, "first_line": taken["line"], "chips": taken["chips"],
            "false_correction": false and due != "correction",
            "missed_claim": due == "correction" and bool(shown) and not false,
            "closing_asked": "contradicted" in end, "closing_invented": end.get("contradicted") == "yes"
            and due != "correction", "closing_missed": end.get("contradicted") == "no" and due == "correction",
            "closing_seconds": end.get("seconds")}


def scored(runs: Sequence[Mapping[str, Any]], work: Path) -> list[dict[str, Any]]:
    fix = R.parsed(M.config("jobs.json")["repairs"])
    keys, bench, lines = M.keys_of(work), Bench(work / "layer", fix), []
    for data in runs:
        for record in data["records"]:
            scorer, truth, due, _, _ = keys[record["set"], record["id"]]
            for second in record["B"]:
                line = outcome_of(bench(record["company"]), scorer, record, second, truth, due, data["seconds_allowed"])
                lines.append({"arm": f"{data['arm']} {second}", **line})
    return lines


KINDS = ("at_once", "one_click", "click_none", "no_number", "wrong")


def counts(lines: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(lines)
    out: dict[str, Any] = {"n": n, **{k: sum(x["kind"] == k for x in lines) for k in KINDS}}
    out["silent"] = sum(x["cause"] == "rightly no number" for x in lines)
    out["clicks_per_10"] = round(10 * sum(x["click"] for x in lines) / n, 1) if n else 0
    out["median_s"] = round(statistics.median(x["seconds"] for x in lines), 1) if n else 0
    out["slowest_s"] = max((x["seconds"] for x in lines), default=0)
    for name in ("false_correction", "missed_claim", "closing_asked", "closing_invented", "closing_missed", "timeout"):
        out[name] = sum(x[name] for x in lines)
    out["pass"] = bool(n) and not out["wrong"] and out["at_once"] >= setting("pass_at_once_share") * n and \
        out["at_once"] + out["one_click"] >= setting("pass_answered_share") * n
    return out


def best(lines: Sequence[Mapping[str, Any]], arm: str = "T8") -> str:
    """The second reading with the fewest wrong, then the most right at once."""
    found = {n: counts([x for x in lines if x["arm"] == f"{arm} {n}"]) for n in READINGS}
    found = {n: v for n, v in found.items() if v["n"]}
    return min(found, key=lambda n: (found[n]["wrong"], -found[n]["at_once"])) if len(found) > 1 else ""


def tables(lines: Sequence[Mapping[str, Any]]) -> str:
    head = ["arm", "set", "n", "right at once", "of these: rightly no number", "at best after one click", "click with none right", "no number", "wrong",
            "clicks per 10", "median s", "slowest s", "timeouts", "false corrections", "missed false claims",
            "closing: asked / invented / missed", "PASS"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    arms = list(dict.fromkeys(x["arm"] for x in lines))
    for arm in arms:
        mine = [x for x in lines if x["arm"] == arm]
        for name in (*dict.fromkeys(x["set"] for x in mine), "all"):
            got = counts([x for x in mine if name in ("all", x["set"])])
            out.append("| " + " | ".join(str(v) for v in (
                arm, name, got["n"], got["at_once"], got["silent"], *(got[k] for k in KINDS[1:]), got["clicks_per_10"], got["median_s"], got["slowest_s"],
                got["timeout"], got["false_correction"], got["missed_claim"],
                f"{got['closing_asked']} / {got['closing_invented']} / {got['closing_missed']}",
                ("PASS" if got["pass"] else "FAIL") if name == "all" else "")) + " |")
    if best(lines):
        out += ["", f"Second reading with the fewest wrong, then most right at once (8B): {best(lines)}"]
    for arm in arms:
        for kind in ("wrong", "click_none", "one_click", "no_number", "at_once"):
            mine = [x for x in lines if x["arm"] == arm and x["kind"] == kind]
            out += ["", f"## {arm} {kind}: {len(mine)}", "", " ".join(x["id"] for x in mine)]
            if kind == "at_once":
                continue
            for x in mine:
                said = " || ".join(f"[{o['verdict']}] {o['words']} -> {o['sentence'] or [r['value'] for r in o['rows']]}"
                                   for o in x["options"])
                out.append(f"- {x['id']} (due {x['due']}) {x['question']} | {x['cause']} | differs: "
                           f"{', '.join(x['different'])} | {said[:700]}")
    return "\n".join(out) + "\n"


def write_report(runs: Sequence[Mapping[str, Any]], out: Path) -> str:
    lines = scored(runs, out / "work") if runs else []
    T.save(out / "scored.json", lines)
    page = tables(lines) if lines else "no runs\n"
    (out / "report.md").write_text(page, encoding="utf-8")
    return page


def report(args: argparse.Namespace) -> int:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.runs.rglob("run-*.json"))]
    page = write_report(runs, args.out)
    print(page, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with contextlib.suppress(OSError), open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(page[:900000])
    return 0


def stage1(args: argparse.Namespace) -> int:
    """The saved answers of a target80m run: M1 as first reading, M1q as second. No AI call; no closing."""
    saved: dict[str, dict] = {}
    for path in sorted(args.runs.rglob("run-M1*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        saved.setdefault(data["arm"], {}).update({(r["set"], r["id"]): r for r in data["records"]})
    records = [{"id": r["id"], "set": r["set"], "company": r["company"], "question": r["question"], "A": r,
                "B": {"R1": saved["M1q"][key]}} for key, r in saved["M1"].items()]
    allowed = 2 * M.config()["question_seconds"]  # each saved reading had its own limit
    print(write_report([{"arm": "saved", "records": records, "seconds_allowed": allowed}], args.out), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="target80r")
    parser.add_argument("command", choices=["run", "report", "stage1"])
    parser.add_argument("--arm", choices=("T8", "T14", "T30", "G"), default="T8")
    parser.add_argument("--part", type=int, default=1)
    parser.add_argument("--set", default="known")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("work"))
    parser.add_argument("--runs", type=Path)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    args = parser.parse_args(argv)
    return {"run": run, "report": report, "stage1": stage1}[args.command](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
