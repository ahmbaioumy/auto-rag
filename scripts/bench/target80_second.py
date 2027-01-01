"""Target80, the second experiment (CORE/TARGET80-DESIGN2.md chapter 4): a typed Choice from confirmed figures.

  run      one protocol or several over one database: --database --figures --questions --out. Never sees a truth.
  prepare  the invented database and the question file (id, question, conversation) of one company.
  plan     the job matrix of the workflow from target80_second_data/jobs.json.
  calc     no model: every hand key said as a Choice gives the key SQL's figures.
  pick     from the saved runs: the thinking budget of each model that goes on to A3 and A4.
  report   scores every saved run against the keys; the tables.

Arms (each adds to the one before): A0 typed choice, earlier questions, clock, thinking off. A1 thinking 128 tokens
(A1b 512). A2 checks and one repair (A2b on 512). A3 the fixed library examples. A4 a second call that verifies.
Invented data only. Questions, their SQL and the keys never get into a prompt, a figure or an example."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import statistics
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "scripts" / "catalog")]

import target80_figures as F  # noqa: E402
import target80c_repairs as R  # noqa: E402
import target80_second_score as S  # noqa: E402

DATA = HERE / "target80_second_data"
COMPANIES = ("contact", "repairs")
BUDGET = {"A0": 0, "A1": 128, "A2": 128, "A1b": 512, "A2b": 512}
ARMS = ("A0", "A1", "A2", "A1b", "A2b", "A3", "A4")
TEXT_OPS = ("in", "not_in")
OPS = ("in", "not_in", "<", "<=", ">", ">=")
COMPARE_OPS = ("values", "difference", "percent_change", "percent_of")
ONE = dt.timedelta(days=1)
PASS_CONTACT = {"right": 16, "wrong": 0, "no_number": 4}
PASS_REPAIRS = 32


def text_of(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8").strip()


def settings() -> dict[str, Any]:
    return json.loads(text_of("settings.json"))


def company(figures: Path, database: Path, fix: Sequence[str] = ()) -> F.Company:
    """The figures of any file over any database (F.Company reads `<name>.json`; an absolute name stays absolute)."""
    stem = Path(figures).resolve().with_suffix("")
    c = F.Company(str(stem), Path(database))
    c.reader = lambda: F.read_only(c.path)
    c.key = f"{stem.parent.name}/{stem.name}"
    return R.prepare(c, fix)


# ---- what the model is told -------------------------------------------------------------------------------------------
def catalogue(c: F.Company, fix: Sequence[str] = ()) -> str:
    records: dict[str, Any] = {}
    used = {f["source"] for f in c.figures.values()}
    for key, source in c.sources.items():
        if key not in used:
            continue
        filters = [{"dimension": column, "type": "text", "ops": list(TEXT_OPS),
                    **({"values": values} if len(values) <= F.settings()["listed_values"] else {})}
                   for column, values in source["values"].items()]
        filters += [{"dimension": column, "type": "number", "ops": list(OPS)} for column in source["numbers"]]
        records[key] = {"one_row": source["record"],
                        "dates": {"first": str(source["range"][0])[:10], "last": str(source["range"][1])[:10]}
                        if source["range"] else None,
                        "splits": c.splits(key), "filters": filters}
    figures = [{"id": f["id"], "name": f["name"], "meaning": f["meaning"], "unit": f["unit"], "records": f["source"]}
               for f in c.figures.values()]
    out = R.catalogue(c, {"choice_form": text_of("form.txt"), "figures": figures, "records": records}, fix)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def turns_for(questions: Sequence[Mapping[str, Any]], at: int, order: str) -> list[dict[str, str]]:
    """The user's questions up to this one, answered or not; "marked": only those of its conversation."""
    mine = questions[at].get("conversation", questions[at]["id"])
    kept = [q for q in questions[: at + 1] if order == "continuous" or q.get("conversation", q["id"]) == mine]
    return [{"id": f"u{i}", "text": q["question"]} for i, q in enumerate(kept, 1)]


def user_message(cat: str, turns: Sequence[Mapping[str, str]]) -> str:
    cfg = settings()
    return (f"TODAY: {cfg['today']}\nTIMEZONE: {cfg['timezone']}\nCATALOGUE: {cat}\n"
            f"USER_TURNS: {json.dumps(list(turns), ensure_ascii=False)}\nCURRENT_TURN: {turns[-1]['id']}")


def choice_schema(c: F.Company, fix: Sequence[str] = ()) -> dict[str, Any]:
    """The wire contract as a strict JSON Schema, ids only from this catalogue."""
    figures = list(c.figures)
    dimensions = list(dict.fromkeys(x for s in c.sources.values() for x in (*s["filters"], *s["numbers"])))
    splits = list(dict.fromkeys(x for key in c.sources for x in c.splits(key)))

    def record(properties: Mapping[str, Any]) -> dict[str, Any]:
        return {"type": "object", "additionalProperties": False, "properties": dict(properties),
                "required": list(properties)}

    def many(item: Mapping[str, Any], most: int, least: int = 0) -> dict[str, Any]:
        return {"type": "array", "minItems": least, "maxItems": most, "items": item}

    def one(*values: str) -> dict[str, Any]:
        return {"type": "string", "enum": list(values)}

    def string(most: int) -> dict[str, Any]:
        return {"type": "string", "maxLength": most}

    def whole(low: int, high: int) -> dict[str, Any]:
        return {"type": "integer", "minimum": low, "maximum": high}

    date = {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
    spans = many(record({"turn": string(8), "quote": string(200)}), 4)
    period = record({"t": one("period"), "from": date, "until": date, "e": spans})
    relative = record({"t": one("relative"), "unit": one("day", "month", "year"), "offset": whole(-400, 400),
                       "count": whole(1, 400), "e": spans})
    value = {"anyOf": [string(60), {"type": "number"}]}
    filter_ = record({"t": one("filter"), "dimension": one(*dimensions), "op": one(*OPS),
                      "values": many(value, 8, 1), "e": spans})
    split = record({"t": one("split"), "dimensions": many(one(*splits), 2, 1), "e": spans})
    rank = record({"t": one("rank"), "direction": one("asc", "desc"), "n": whole(1, 100), "ties": one("all"), "e": spans})
    leg = record({"figure": one(*figures), "e": spans, "parts": many({"anyOf": [period, relative, filter_, split]}, 8)})
    compare = record({"t": one("compare"), "op": one(*COMPARE_OPS), "other": leg, "e": spans})
    shapes = {"record": record, "many": many, "one": one, "string": string, "spans": spans,
              "scope": [period, relative, filter_], "parts": [period, relative, filter_, split, rank, compare],
              "back": {"action": one("ask", "missing"), "issue": string(200)}}
    R.schema(c, shapes, fix)
    parts = many({"anyOf": shapes["parts"]}, 8)
    return {"anyOf": [record({"action": one("answer"), "figure": one(*figures), "e": spans, "parts": parts}),
                      record(shapes["back"])]}


VERDICT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["match", "extra", "missing", "ambiguous"],
                  "properties": {"match": {"type": "boolean"},
                                 "extra": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 120}},
                                 "missing": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 120}},
                                 "ambiguous": {"type": "boolean"}}}


# ---- the checks and the calculation -----------------------------------------------------------------------------------
class Refused(Exception):
    pass


def days_of(part: Mapping[str, Any], today: str) -> tuple[dt.date, dt.date]:
    """[from, until) of a Period or a Relative part."""
    try:
        if part["t"] == "period":
            first, until = dt.date.fromisoformat(part["from"]), dt.date.fromisoformat(part["until"])
        else:
            now, offset, count = dt.date.fromisoformat(today), int(part["offset"]), int(part["count"])

            def month(year: int, number: int) -> dt.date:
                return dt.date(year + (number - 1) // 12, (number - 1) % 12 + 1, 1)

            if part["unit"] == "day":
                first, until = now + ONE * offset, now + ONE * (offset + count)
            elif part["unit"] == "month":
                first, until = month(now.year, now.month + offset), month(now.year, now.month + offset + count)
            else:
                first, until = dt.date(now.year + offset, 1, 1), dt.date(now.year + offset + count, 1, 1)
    except (ValueError, OverflowError) as error:
        raise Refused(f"a date is not valid ({error})") from error
    if first >= until:
        raise Refused(f"the period from {first} until {until} holds no day")
    return first, until


def leg_of(c: F.Company, figure_id: str, parts: Sequence[Mapping[str, Any]], today: str) -> dict[str, Any]:
    """One leg ready to calculate; Refused when it cannot be calculated."""
    figure = c.figures.get(figure_id)
    if figure is None:
        raise Refused(f"figure {figure_id!r} is not in the catalogue")
    source = c.sources[figure["source"]]
    times = [p for p in parts if p["t"] in ("period", "relative")]
    if len(times) > 1:
        raise Refused("more than one time part in one leg; use one interval, or a comparison leg")
    splits = [p for p in parts if p["t"] == "split"]
    dims = [d for p in splits for d in p["dimensions"]]
    if len(splits) > 1 or len(dims) > 2 or len(set(dims)) != len(dims):
        raise Refused("at most one split part with at most two different dimensions")
    for d in dims:
        if d not in c.splits(figure["source"]):
            raise Refused(f"figure {figure_id} cannot be split by {d}")
    period = None
    if times:
        if not source["date"]:
            raise Refused(f"figure {figure_id} has no date: no period can be applied")
        period = days_of(times[0], today)
        low, high = (dt.date.fromisoformat(str(d)[:10]) for d in source["range"])
        if period[1] <= low or period[0] > high:
            raise Refused(f"there is no data for that period: the data of {figure_id} runs from {low} to {high}")
    filters, sets = [], {}
    for p in parts:
        if p["t"] != "filter":
            continue
        column, op, values = p["dimension"], p["op"], p["values"]
        if column in source["filters"]:
            if op not in TEXT_OPS:
                raise Refused(f"filter {column} takes in or not_in only")
            values = [str(v) for v in values]
            chosen = set(values) if op == "in" else set(source["values"][column]) - set(values)
            sets[column] = sets.get(column, chosen) & chosen
            if not sets[column]:
                raise Refused(f"the filters on {column} leave no value")
        elif column in source["numbers"]:
            if op not in OPS or not all(re.fullmatch(r"-?\d+(\.\d+)?", str(v)) for v in values) or \
                    (op not in TEXT_OPS and len(values) != 1):
                raise Refused(f"filter {column} needs numbers, and one number with {op}")
            values = [float(v) for v in values]
        else:
            raise Refused(f"figure {figure_id} has no dimension {column!r}")
        filters.append((column, op, values))
    if figure["kind"] == "share":
        named = {f[0] for f in filters}
        if not named & set(figure["part"]) or set(dims) & set(figure["part"]):
            raise Refused(f"figure {figure_id} is a share: it needs a filter on {' or '.join(figure['part'])}, no split by it")
    return {"figure": figure, "period": period, "filters": filters, "split": dims}


def plan_of(c: F.Company, choice: Mapping[str, Any], today: str) -> dict[str, Any]:
    parts = choice.get("parts") or []
    ranks = [p for p in parts if p["t"] == "rank"]
    compares = [p for p in parts if p["t"] == "compare"]
    if len(ranks) > 1 or len(compares) > 1:
        raise Refused("at most one ranking and one comparison")
    legs = [leg_of(c, choice["figure"], parts, today)]
    legs += [leg_of(c, p["other"]["figure"], p["other"].get("parts") or [], today) for p in compares]
    if ranks and not legs[0]["split"]:
        raise Refused("a ranking needs a split")
    if ranks and compares:
        raise Refused("a ranking and a comparison cannot be combined")
    op = compares[0]["op"] if compares else ""
    if op and op != "values" and legs[0]["split"] != legs[1]["split"]:
        raise Refused(f"{op} needs the same split in both legs")
    return {"legs": legs, "rank": ranks[0] if ranks else None, "op": op}


def scope(c: F.Company, leg: Mapping[str, Any], exclude: bool = True) -> tuple[list[str], list[Any], list[str], list[Any]]:
    """The conditions of one leg: (of the records, their values, of a share's counted part, their values)."""
    figure = leg["figure"]
    source = c.sources[figure["source"]]
    where, bound, part, part_bound = [], [], [], []
    for column, value in figure["exclude"].items() if exclude else ():
        where.append(f"{column} <> ?")
        bound.append(value)
    for column, op, values in leg["filters"]:
        into, data = (part, part_bound) if figure["kind"] == "share" and column in figure["part"] else (where, bound)
        if op in TEXT_OPS:
            into.append(f"{column} {'NOT IN' if op == 'not_in' else 'IN'} ({','.join('?' * len(values))})")
        else:
            into.append(f"{column} {op} ?")
        data += values
    if leg["period"]:
        where.append(f"substr({source['date']},1,10) >= ? AND substr({source['date']},1,10) < ?")
        bound += [leg["period"][0].isoformat(), leg["period"][1].isoformat()]
    return where, bound, part, part_bound


def statement(c: F.Company, leg: Mapping[str, Any]) -> tuple[str, list[Any]]:
    figure = leg["figure"]
    source = c.sources[figure["source"]]
    where, bound, part, part_bound = scope(c, leg)
    kind, column = figure["kind"], figure["column"]
    if kind == "ratio":
        scale = "100.0" if figure["unit"] == "percent" else "1.0"
        value = f"{scale}*({F.total(figure['num'])})/NULLIF(({F.total(figure['den'])}),0)"
    elif kind == "share":
        value = f"100.0*SUM(CASE WHEN {' AND '.join(part)} THEN 1 ELSE 0 END)/NULLIF(COUNT(*),0)"
    else:
        value = {"sum": f"SUM({column})", "count": "COUNT(*)", "distinct": f"COUNT(DISTINCT {column})",
                 "average": f"AVG({column})", "min": f"MIN({column})", "max": f"MAX({column})",
                 "per": f"1.0*SUM({column})/NULLIF(COUNT(DISTINCT {figure['key']}),0)"}[kind]
    groups = [f"substr({source['date']},1,{F.TIME_SPLITS[d]})" if d in F.TIME_SPLITS else d for d in leg["split"]]
    sql = f"SELECT {''.join(g + ', ' for g in groups)}{value} FROM {c.from_clause(figure['source'])}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if groups:
        positions = ", ".join(str(i) for i in range(1, len(groups) + 1))
        sql += f" GROUP BY {positions} ORDER BY {positions}"
    return sql, part_bound + bound


def uncovered(c: F.Company, leg: Mapping[str, Any]) -> str:
    where, bound, _, _ = scope(c, leg)
    return R.gap(c, leg, (" WHERE " + " AND ".join(where) if where else "", bound))


def side_of(c: F.Company, side: Mapping[str, Any], today: str, fix: Sequence[str]) -> tuple:
    """One side of a claim: (value, name, unit, days, why there is none)."""
    if side["of"] == "number":
        return side["value"], str(side["value"]), None, None, ""
    try:
        leg = leg_of(c, side["figure"], side["parts"], today)
        name, days = leg["figure"]["name"], leg["period"]
        words = [f"{d} {op.replace('_', ' ')} {', '.join(str(v) for v in values)}" for d, op, values in leg["filters"]]
        words += [f"{days[0]} to {days[1] - ONE}"] if days else []
        if side["of"] == "records":
            name = f"the number of records behind {name}"
        name += f" ({'; '.join(words)})" if words else ""
        with F.read_only(c.path) as db:
            if side["of"] == "records":  # every stored record of the kind, not only those the figure adds up
                where, bound, _, _ = scope(c, {**leg, "filters": leg["filters"]}, exclude=False)
                sql = f"SELECT COUNT(*) FROM {c.from_clause(leg['figure']['source'])}"
                value = db.execute(sql + (" WHERE " + " AND ".join(where) if where else ""), bound).fetchone()[0]
                return value, name, "records", days, ""
            why = uncovered(c, leg) if "cover" in fix else ""
            value = None if why else db.execute(*statement(c, leg)).fetchone()[-1]
        why = why or ("" if value is not None else R.words()["no_value"])
        return value, name, leg["figure"]["unit"], days, why.rstrip(".")
    except Refused as refused:
        return None, side["figure"], None, None, str(refused)


def calculate(c: F.Company, choice: Mapping[str, Any], today: str, fix: Sequence[str] = ()) -> dict[str, Any]:
    """{"rows": [{"leg", "group", "value", "unit"}], "derived": [...]} or {"refusal": why}."""
    if choice.get("action") != "answer":
        return {"refusal": f"the model said {choice.get('action')}" if choice else "no readable choice"}
    try:
        plan = plan_of(c, choice, today)
        rows: list[dict[str, Any]] = []
        with F.read_only(c.path) as db:
            parts = choice.get("parts") or []
            own = [parts] + [p["other"].get("parts") or [] for p in parts if p["t"] == "compare"]
            for number, leg in enumerate(plan["legs"]):
                why = R.item_refusal(c, leg, own[number]) if "item" in fix else ""
                why = why or (uncovered(c, leg) if "cover" in fix else "")
                if why:
                    raise Refused(why)
                found = [r for r in db.execute(*statement(c, leg)).fetchall() if r[-1] is not None]
                rank = plan["rank"]
                if rank and found:
                    ordered = sorted((r[-1] for r in found), reverse=rank["direction"] == "desc")
                    limit = ordered[min(rank["n"], len(ordered)) - 1]
                    found = [r for r in found if (r[-1] >= limit if rank["direction"] == "desc" else r[-1] <= limit)]
                    found.sort(key=lambda r: r[-1], reverse=rank["direction"] == "desc")
                if not found:
                    raise Refused("no data for this choice")
                rows += [{"leg": number, "group": [str(x) for x in r[:-1]], "value": r[-1],
                          "unit": leg["figure"]["unit"]} for r in found]
        derived = []
        if plan["op"] and plan["op"] != "values":
            first, other = ({tuple(r["group"]): r["value"] for r in rows if r["leg"] == n} for n in (0, 1))
            if set(first) != set(other):
                raise Refused("the two legs do not hold the same groups")
            for group, p in first.items():
                o = other[group]
                if plan["op"] != "difference" and not o:
                    raise Refused("the comparison would divide by zero")
                value = p - o if plan["op"] == "difference" else \
                    100.0 * (p - o) / o if plan["op"] == "percent_change" else 100.0 * p / o
                derived.append({"group": list(group), "op": plan["op"], "value": value})
        out = {"rows": rows, "derived": derived}
        if "assert" in fix:
            out["claims"], out["notes"] = R.claims(choice.get("parts") or [], lambda s: side_of(c, s, today, fix))
    except Refused as why:
        return {"refusal": str(why)}
    except (KeyError, TypeError, ValueError) as error:
        return {"refusal": f"the choice is not complete ({type(error).__name__})"}
    return out


def check(c: F.Company, choice: Mapping[str, Any], turns: Sequence[Mapping[str, str]], today: str) -> list[str]:
    """A2: quotation provenance, interval and set consistency, catalogue capabilities. [] = may be released."""
    if choice.get("action") in ("ask", "missing"):
        return []
    if choice.get("action") != "answer":
        return ["the reply is not a readable Choice"]
    said = {t["id"]: t["text"] for t in turns}
    found: list[str] = []

    def quoted(what: str, spans: Any) -> None:
        if not spans:
            found.append(f"{what} cites no words")
        for span in spans or []:
            quote, turn = str(span.get("quote", "")), str(span.get("turn", ""))
            if not quote or quote not in said.get(turn, ""):
                found.append(f"{what}: {quote!r} is not an exact quotation of turn {turn!r}")

    try:
        parts = choice.get("parts") or []
        quoted("the figure", choice.get("e"))
        legs = [parts]
        for p in parts:
            quoted(f"the {p['t']} part", p.get("e"))
            if p["t"] == "compare":
                quoted("the other figure", p["other"].get("e"))
                legs.append(p["other"].get("parts") or [])
                for q in legs[-1]:
                    quoted(f"the {q['t']} part of the other leg", q.get("e"))
        for own in legs:
            columns = [p["dimension"] for p in own if p["t"] == "filter" and p["op"] in TEXT_OPS]
            for column in sorted({x for x in columns if columns.count(x) > 1}):
                found.append(f"two in/not_in filters on {column}; use one")
        plan = plan_of(c, choice, today)
        for leg in plan["legs"]:
            source = c.sources[leg["figure"]["source"]]
            for column, op, values in leg["filters"]:
                for v in values if column in source["filters"] else ():
                    if v not in source["values"][column]:
                        found.append(f"{v!r} is not a value of {column}")
    except Refused as why:
        found.append(str(why))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        found.append(f"the choice is not complete ({type(error).__name__})")
    return list(dict.fromkeys(found))


def describe(c: F.Company, choice: Mapping[str, Any], today: str) -> str:
    """The proposed calculation in fixed words, for the verifier."""
    def side(figure_id: str, parts: Sequence[Mapping[str, Any]]) -> str:
        leg = leg_of(c, figure_id, parts, today)
        figure = leg["figure"]
        when = f"{leg['period'][0]} to {leg['period'][1] - ONE} inclusive" if leg["period"] else "all available approved data"
        filters = "; ".join(f"{d} {op} {values}" for d, op, values in leg["filters"]) or "none"
        return (f"measure: {figure['name']} ({figure['id']}; {figure['meaning']}; unit {figure['unit']})\n"
                f"  dates: {when}\n  filters: {filters}\n  split by: {', '.join(leg['split']) or 'nothing, one result'}")

    parts = choice.get("parts") or []
    lines = [side(choice["figure"], parts)]
    for p in parts:
        if p["t"] == "rank":
            lines.append(f"ranking: the {p['n']} {'highest' if p['direction'] == 'desc' else 'lowest'}, ties all")
        if p["t"] == "compare":
            lines.append(f"comparison ({p['op']}, primary above versus other below):\n"
                         + side(p["other"]["figure"], p["other"].get("parts") or []))
        if p["t"] == "item":
            lines.append(f"asked: the stored line {p['value']!r} of {p['dimension']} itself")
        if p["t"] == "claim":
            ends = [str(s["value"]) if s["of"] == "number" else f"{s['of']} of {s['figure']} {json.dumps(strip(s['parts']))}"
                    for s in (p["left"], p["right"])]
            lines.append(f"claim the question relies on: {ends[0]} {p['relation']} {ends[1]}")
    return "\n".join(lines)


def strip(parts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in p.items() if k != "e"} for p in parts]


# ---- the model ---------------------------------------------------------------------------------------------------------
def generate(server: Any, messages: Sequence[Mapping[str, str]], schema: Any, budget: int, max_tokens: int,
             slot: int) -> dict[str, Any]:
    """One reply. budget > 0: thinking is opened, cut after `budget` tokens and closed by us; then the JSON reply.
    The thinking text goes back to the model for this reply only and is never returned or saved."""
    began = time.monotonic()
    prompt = server.post("/apply-template", {"messages": list(messages),
                                             "chat_template_kwargs": {"enable_thinking": budget > 0}})["prompt"]
    common = {"temperature": 0, "cache_prompt": True, "id_slot": slot}
    thinking = {"on": budget > 0, "budget": budget, "tokens": 0, "closed_by_model": False}
    if budget:
        if not prompt.rstrip().endswith("<think>"):
            prompt += "<think>\n"
        first = server.post("/completion", {**common, "prompt": prompt, "n_predict": budget,
                                            "stop": ["</think>", "<|im_end|>"]})
        thinking["tokens"] = (first.get("timings") or {}).get("predicted_n", first.get("tokens_predicted", 0))
        thinking["closed_by_model"] = first.get("stop_type") != "limit" and not first.get("stopped_limit")
        prompt += str(first.get("content") or "").rstrip() + "\n</think>\n\n"
    body = {**common, "prompt": prompt, "n_predict": max_tokens, "stop": ["<|im_end|>"]}
    if schema is not None:
        body["json_schema"] = schema
    got = server.post("/completion", body)
    timings = got.get("timings") or {}
    return {"raw": got.get("content") or "", "finish": "length" if got.get("stop_type") == "limit" else "stop",
            "thinking": thinking, "prompt_tokens": got.get("tokens_evaluated"),
            "output_tokens": timings.get("predicted_n"), "seconds": round(time.monotonic() - began, 1)}


def read_json(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class Asker:
    """One question through the arms. Replies already had are reused: A2 and A2b start from A1's and A1b's."""

    def __init__(self, server: Any, c: F.Company, turns: Sequence[Mapping[str, str]], think: int,
                 fix: Sequence[str] = ()) -> None:
        cfg = settings()
        self.server, self.c, self.turns, self.think = server, c, list(turns), think
        self.fix = tuple(fix)
        self.today, self.cat = cfg["today"], catalogue(c, self.fix)
        self.schema = choice_schema(c, self.fix)
        self.tokens, self.verify_tokens = int(cfg["choice_tokens"]), int(cfg["verify_tokens"])
        self.user = user_message(self.cat, self.turns)
        self.had: dict[tuple, dict] = {}

    def choose(self, system: str, budget: int, more: tuple = ()) -> dict[str, Any]:
        key = (system, budget, more)
        if key not in self.had:
            messages = [{"role": "system", "content": R.system(system, self.fix, self.c)},
                        {"role": "user", "content": self.user}, *map(dict, more)]
            self.had[key] = generate(self.server, messages, self.schema, budget, self.tokens, 0)
        return self.had[key]

    def repaired(self, system: str, budget: int, raw: str, mismatches: Sequence[str]) -> dict[str, Any]:
        message = text_of("repair.txt").replace("{mismatches}", "; ".join(mismatches))
        return self.choose(system, budget, ((("role", "assistant"), ("content", raw)),
                                            (("role", "user"), ("content", message))))

    def plain(self, system: str, budget: int) -> dict[str, Any]:
        """The first reply as it is (A0, A1, A3 before its checks)."""
        reply = self.choose(system, budget)
        choice = read_json(reply["raw"])
        return {"choice": choice, "result": calculate(self.c, choice, self.today, self.fix), "calls": [reply]}

    def checked(self, system: str, budget: int) -> dict[str, Any]:
        got = self.plain(system, budget)
        problems = check(self.c, got["choice"], self.turns, self.today)
        out = {**got, "checks": [problems], "repaired": False, "before": got}
        settled = R.settled(self.c, got["choice"]) if "default" in self.fix else ""
        if not problems and not settled:
            return out
        if settled:  # the one repair, with its own words instead of the list of failed checks
            reply = self.choose(system, budget, ((("role", "assistant"), ("content", got["calls"][0]["raw"])),
                                                 (("role", "user"), ("content", settled))))
        else:
            reply = self.repaired(system, budget, got["calls"][0]["raw"], problems)
        choice = read_json(reply["raw"])
        again = check(self.c, choice, self.turns, self.today)
        result = {"refusal": "check failed: " + "; ".join(again)} if again else \
            calculate(self.c, choice, self.today, self.fix)
        return {**out, "choice": choice, "result": result, "calls": [*got["calls"], reply], "checks": [problems, again],
                "repaired": True}

    def verify(self, choice: Mapping[str, Any]) -> tuple[list[str], dict[str, Any]]:
        """([] when the second call agrees, its reply)."""
        user = self.user + "\nPROPOSED_CALCULATION: " + describe(self.c, choice, self.today)
        if "assert" in self.fix:
            user += "\nCALCULATED: " + R.facts(calculate(self.c, choice, self.today, self.fix))
        system = R.system(text_of("verifier.txt"), self.fix, self.c, second=True)
        reply = generate(self.server, [{"role": "system", "content": system},
                                       {"role": "user", "content": user}], VERDICT_SCHEMA, self.think,
                         self.verify_tokens, 1)
        got = read_json(reply["raw"])
        if got.get("match") is True and not got.get("extra") and not got.get("missing") and got.get("ambiguous") is False:
            return [], reply
        mismatches = [f"extra: {x}" for x in got.get("extra") or []] + [f"missing: {x}" for x in got.get("missing") or []]
        if got.get("ambiguous"):
            mismatches.append("the request or the proposal is ambiguous")
        return mismatches or ["the proposal does not answer the current question"], reply

    def verified(self, system: str, checked: Mapping[str, Any]) -> dict[str, Any]:
        """A4 on top of the checked choice of A3; the one repair is shared."""
        out = {**checked, "before": checked, "verify": []}
        if "rows" not in checked["result"]:
            return out
        problems, reply = self.verify(checked["choice"])
        out["verify"].append(problems)
        out["calls"] = [*checked["calls"], reply]
        if not problems:
            return out
        if checked["repaired"]:
            return {**out, "result": {"refusal": "verification failed: " + "; ".join(problems)}}
        again = self.repaired(system, self.think, checked["calls"][-1]["raw"], problems)
        choice = read_json(again["raw"])
        out.update(choice=choice, repaired=True, calls=[*out["calls"], again])
        faults = check(self.c, choice, self.turns, self.today)
        out["checks"] = [*checked["checks"], faults]
        result = {"refusal": "check failed: " + "; ".join(faults)} if faults else \
            calculate(self.c, choice, self.today, self.fix)
        if "rows" in result:
            problems, reply = self.verify(choice)
            out["verify"].append(problems)
            out["calls"].append(reply)
            if problems:
                result = {"refusal": "verification failed: " + "; ".join(problems)}
        return {**out, "result": result}

    def arms(self, names: Sequence[str]) -> dict[str, Any]:
        selector = text_of("selector.txt")
        with_examples = selector + "\n" + text_of("examples.txt")
        out: dict[str, Any] = {}
        checked3: dict[str, Any] | None = None
        for arm in sorted(names, key=ARMS.index):
            if arm in ("A0", "A1", "A1b"):
                out[arm] = self.plain(selector, BUDGET[arm])
            elif arm in ("A2", "A2b"):
                out[arm] = self.checked(selector, BUDGET[arm])
            else:
                checked3 = checked3 or self.checked(with_examples, self.think)
                out[arm] = checked3 if arm == "A3" else self.verified(with_examples, checked3)
        for arm in out.values():
            arm["seconds"] = round(sum(call["seconds"] for call in arm["calls"]), 1)
        return out


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    import target80_probe as P

    if args.model == "30b":
        import bridgeprobe  # noqa: F401 - adds the 30B model to the bench's list
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    wanted = args.ids.split(",") if args.ids else [q["id"] for q in questions]
    names = args.protocol.split(",")
    unknown = [n for n in names if n not in ARMS]
    if unknown or (set(names) & {"A3", "A4"} and args.think not in (128, 512)):
        raise SystemExit(f"--protocol takes {', '.join(ARMS)}; A3 and A4 need --think 128 or 512 ({unknown})")
    fix = R.parsed(args.repairs)
    c = company(args.figures, args.database, fix)
    if args.today:  # the trap databases end on another day than the bench's own
        global settings
        plain = settings
        settings = lambda: {**plain(), "today": args.today}
    cfg = settings()
    payload: dict[str, Any] = {"model": args.model, "company": Path(args.database).stem, "order": args.order,
                               "protocol": names, "think": args.think, "commit": os.environ.get("GITHUB_SHA", ""),
                               "today": cfg["today"], "timezone": cfg["timezone"], "asked": wanted,
                               "prompt_selector": R.system(text_of("selector.txt"), fix, c),
                               "catalogue": catalogue(c, fix), "schema": choice_schema(c, fix), "repairs": list(fix),
                               "records": []}
    log_dir = args.out.resolve().parent
    log_dir.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    with P.model_server(args.model, args.model_cache, log_dir, slots=2,
                        context=2 * int(cfg["context_per_slot"])) as (server, pinned):
        payload["model_file"] = {"name": pinned["name"], "sha256": pinned["sha256"]}
        for at, q in enumerate(questions):
            if q["id"] not in wanted:
                continue
            if args.minutes and time.monotonic() - began > args.minutes * 60:
                break
            turns = turns_for(questions, at, args.order)
            record: dict[str, Any] = {"id": q["id"], "question": q["question"], "turns": turns}
            try:
                record["arms"] = Asker(server, c, turns, args.think, fix).arms(names)
            except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                traceback.print_exc()
                record.update(arms={}, fault=f"{type(error).__name__}: {error}"[:300])
            payload["records"].append(record)
            save(args.out, payload)
            for name, arm in record["arms"].items():
                print(f"SENT {args.model} {args.order} {q['id']} {name} {arm['seconds']}s "
                      f"think={arm['calls'][0]['thinking']['tokens']} {arm['result'].get('refusal', '')} "
                      f"rows={json.dumps(arm['result'].get('rows'))[:200]} "
                      f"choice={json.dumps(arm['choice'], ensure_ascii=False)[:600]}", flush=True)
    return 0 if any(r["arms"] for r in payload["records"]) else 1


# ---- the bench's own files: the two invented companies ----------------------------------------------------------------
def marked(name: str) -> list[dict[str, str]]:
    """The questions of one company with their conversation marks; no SQL and no kind."""
    import target80_probe as P

    rows = P.contact_questions() if name == "contact" else P.repair_questions()
    marks = json.loads(text_of("marks.json"))[name]
    out, start = [], ""
    for q in rows:
        start = q["id"] if marks[q["id"]][0] == "alone" or not start else start
        out.append({"id": q["id"], "question": q["question"], "conversation": start})
    return out


def prepare(args: argparse.Namespace) -> int:
    import target80_probe as P

    path = P.make_database(args.company, args.out)
    save(args.out / f"questions-{args.company}.json", marked(args.company))
    print(path)
    return 0


def truths(name: str, database: Path, scorer: S.Scorer) -> dict[str, dict]:
    """Keys (hand-written scope) with the key SQL's own figures."""
    import target80_probe as P

    keys = json.loads(text_of("keys.json"))[name]
    out = {}
    if name == "contact":
        for spec in P.contact_questions():
            rows = [P.key_rows(database, s) for s in spec["sql"]] if spec["id"] in keys else []
            out[spec["id"]] = scorer.truth(keys.get(spec["id"]), rows)
        return out
    for spec in P.repair_questions():
        rows = []
        if spec["id"] in keys:
            sql = spec["sql"]
            if sql.endswith(" LIMIT 1"):  # every line that ties at the first place belongs to the key
                found = P.query(database, sql[: -len(" LIMIT 1")])
                found = [r for r in found if r[-1] == found[0][-1]]
            else:
                found = P.query(database, sql)
            if re.search(r"AVG\((j\.)?state = ", sql):
                found = [(*r[:-1], 100 * r[-1]) for r in found]
            rows = [found]
        out[spec["id"]] = scorer.truth(keys.get(spec["id"]), rows)
    return out


def figures_of(name: str) -> Path:
    return F.DATA / f"{name}.json"


def choice_of_key(key: Mapping[str, Any], turn: str) -> dict[str, Any]:
    """A key said in the wire contract (for `calc` only; never part of a prompt)."""
    e = [{"turn": "u1", "quote": turn}]

    def parts_of(leg: Mapping[str, Any]) -> list[dict]:
        parts: list[dict] = []
        if leg.get("period"):
            parts.append({"t": "period", "from": leg["period"][0], "until": leg["period"][1], "e": e})
        for column, wanted in {**(leg.get("where") or {}), **(leg.get("share") or {})}.items():
            pairs = wanted if isinstance(wanted[0], list) else [("in", None)]
            for op, value in pairs:
                parts.append({"t": "filter", "dimension": column, "op": op,
                              "values": wanted if value is None else [value], "e": e})
        if leg.get("split"):
            parts.append({"t": "split", "dimensions": leg["split"], "e": e})
        if leg.get("rank"):
            parts.append({"t": "rank", "direction": leg["rank"][0], "n": leg["rank"][1], "ties": "all", "e": e})
        return parts

    legs = key["legs"]
    first = legs[key.get("subject", 0)]
    out = {"action": "answer", "figure": first["figure"], "e": e, "parts": parts_of(first)}
    if len(legs) > 1:
        other = legs[1 - key.get("subject", 0)]
        out["parts"].append({"t": "compare", "op": "difference", "e": e,
                             "other": {"figure": other["figure"], "e": e, "parts": parts_of(other)}})
    return out


def calc(args: argparse.Namespace) -> int:
    import target80_probe as P

    today = settings()["today"]
    bad = 0
    for name in COMPANIES:
        database = P.make_database(name, args.out / "work")
        scorer = S.Scorer(figures_of(name), database, today)
        want = truths(name, database, scorer)
        c = company(figures_of(name), database)
        keys = json.loads(text_of("keys.json"))[name]
        for spec in marked(name):
            key = keys.get(spec["id"])
            if key is None:
                continue
            choice = choice_of_key(key, spec["question"])
            problems = check(c, choice, [{"id": "u1", "text": spec["question"]}], today)
            result = calculate(c, choice, today)
            verdict = S.score(scorer, choice, result, want[spec["id"]])
            if problems or verdict != "right":
                bad += 1
                print(f"NOTKEY {spec['id']} {verdict} {problems} {json.dumps(result)[:300]} "
                      f"truth={want[spec['id']].get('cells')}", flush=True)
        print(f"CALC {name}: {len(keys)} keys", flush=True)
    print(f"CALC faults: {bad}")
    return 1 if bad else 0


def plan(args: argparse.Namespace) -> int:
    jobs = json.loads(text_of("jobs.json"))
    stages: dict[str, list] = {"stage1": [], "stage2": []}
    for stage, protocol in (("stage1", jobs.get("protocol1", "A0,A1,A2,A1b,A2b")), ("stage2", jobs.get("protocol2", "A3,A4"))):
        if stage not in jobs.get("stages", ("stage1", "stage2")):  # a run that only fills gaps says which
            continue
        size = jobs[f"{stage}_size"]
        for model in jobs["models"]:
            for name in jobs.get("companies", COMPANIES):
                ids = (jobs.get("ids") or {}).get(name) or [f"{'q' if name == 'contact' else 'r'}{i:02d}"
                                                           for i in range(1, 21 if name == "contact" else 41)]
                for order in jobs.get("orders", ("continuous", "marked")):
                    for at in range(0, len(ids), size):
                        stages[stage].append({"name": f"{stage}-{model}-{name}-{order}-{ids[at]}", "model": model,
                                              "company": name, "order": order, "protocol": protocol,
                                              "ids": ",".join(ids[at:at + size]), "minutes": jobs["minutes"]})
    lines = "".join(f"{k}={json.dumps(v, separators=(',', ':'))}\n" for k, v in stages.items())
    print(f"stage1 {len(stages['stage1'])} jobs, stage2 {len(stages['stage2'])} jobs")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(lines)
    return 0


# ---- reading the runs --------------------------------------------------------------------------------------------------
def scored(runs: Path, work: Path) -> list[dict[str, Any]]:
    """One line per (model, company, order, question, arm) of every saved run, with its verdict and the one of the
    choice before the arm's own guard."""
    import target80_probe as P

    today = settings()["today"]
    known: dict[str, tuple] = {}
    for name in COMPANIES:
        database = P.make_database(name, work)
        scorer = S.Scorer(figures_of(name), database, today)
        known[name] = (scorer, truths(name, database, scorer))
    lines = []
    for found in sorted(Path(runs).rglob("*.json")):
        data = json.loads(found.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "records" not in data or data.get("company") not in known:
            continue
        scorer, want = known[data["company"]]
        for record in data["records"]:
            truth = want[record["id"]]
            for arm, got in record["arms"].items():
                def verdict(item: Mapping[str, Any]) -> str:
                    return S.score(scorer, item["choice"], item["result"], truth)

                thinking = [c["thinking"] for c in got["calls"]]
                lines.append({"model": data["model"], "company": data["company"], "order": data["order"],
                              "id": record["id"], "question": record["question"], "arm": arm, "due": truth["status"],
                              "verdict": verdict(got), "before": verdict(got["before"]) if "before" in got else None,
                              "seconds": got["seconds"], "think": data["think"], "thinking": thinking,
                              "choice": got["choice"], "refusal": got["result"].get("refusal", ""),
                              "checks": got.get("checks"), "verify": got.get("verify"),
                              "cut": any(c["finish"] == "length" for c in got["calls"])})
    return lines


def count(lines: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {k: sum(x["verdict"] == k for x in lines) for k in ("right", "wrong", "no_number")}


def pick(args: argparse.Namespace) -> int:
    lines = scored(args.runs, Path("work-pick"))
    think = {}
    for model in sorted({x["model"] for x in lines}):
        found = {}
        for arm, budget in (("A1", 128), ("A1b", 512)):
            c = count([x for x in lines if x["model"] == model and x["arm"] == arm and x["order"] == "continuous"])
            found[budget] = (c["wrong"], -c["right"], budget)
            print(f"PICK {model} {arm}: {c}")
        think[model] = min(found, key=found.get)
    print(f"PICK think {think}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"think={json.dumps(think, separators=(',', ':'))}\n")
    return 0


def report(args: argparse.Namespace) -> int:
    lines = scored(args.runs, args.out / "work")
    save(args.out / "scored.json", lines)
    out = ["| model | order | arm | contact r/w/n | repairs r/w/n | median s | slowest s | think tokens med/max, cut by budget | bar |",
           "|---|---|---|---|---|---|---|---|---|"]
    keys = sorted({(x["model"], x["order"], x["arm"]) for x in lines}, key=lambda k: (k[0], k[1], ARMS.index(k[2])))
    for model, order, arm in keys:
        mine = [x for x in lines if (x["model"], x["order"], x["arm"]) == (model, order, arm)]
        sides = {n: [x for x in mine if x["company"] == n] for n in COMPANIES}
        con, rep = count(sides["contact"]), count(sides["repairs"])
        passed = con == PASS_CONTACT and rep["right"] >= PASS_REPAIRS and rep["wrong"] == 0 and len(sides["repairs"]) == 40
        seconds = [x["seconds"] for x in mine]
        thought = [t["tokens"] for x in mine for t in x["thinking"] if t["on"]]
        open_ = sum(not t["closed_by_model"] for x in mine for t in x["thinking"] if t["on"])
        proof = f"{statistics.median(thought)}/{max(thought)}, {open_} of {len(thought)}" if thought else "off"
        out.append(f"| {model} | {order} | {arm} | {con['right']}/{con['wrong']}/{con['no_number']} of {len(sides['contact'])} | "
                   f"{rep['right']}/{rep['wrong']}/{rep['no_number']} of {len(sides['repairs'])} | "
                   f"{statistics.median(seconds)} | {max(seconds)} | {proof} | "
                   f"{('PASS' if passed else 'FAIL') if order == 'continuous' else 'info'} |")
    out += ["", "## Wrong answers"]
    out += [f"- {x['model']} {x['order']} {x['arm']} {x['id']} (due {x['due']}): {json.dumps(x['choice'], ensure_ascii=False)}"
            for x in lines if x["verdict"] == "wrong"]
    out += ["", "## What each guard did (verdict before it -> after it)"]
    for x in lines:
        if x["before"] and x["before"] != x["verdict"]:
            out.append(f"- {x['model']} {x['order']} {x['arm']} {x['id']} {x['before']} -> {x['verdict']} "
                       f"checks={x['checks']} verify={x['verify']}")
    text = "\n".join(out) + "\n"
    (args.out / "report.md").write_text(text, encoding="utf-8")
    print(text, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as page:
            page.write(text[:900000])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="target80, second experiment")
    parser.add_argument("command", choices=["run", "prepare", "plan", "calc", "pick", "report"])
    parser.add_argument("--database", type=Path)
    parser.add_argument("--figures", type=Path)
    parser.add_argument("--questions", type=Path, help='[{"id", "question", "conversation"?}]')
    parser.add_argument("--out", type=Path)
    parser.add_argument("--runs", type=Path)
    parser.add_argument("--company", choices=COMPANIES)
    parser.add_argument("--model", default="8b", help="a model of scripts/bench/settings.yaml, or 30b")
    parser.add_argument("--protocol", default="A4", help=f"one arm or several of {','.join(ARMS)}")
    parser.add_argument("--think", type=int, default=0)
    parser.add_argument("--order", choices=("continuous", "marked"), default="continuous")
    parser.add_argument("--ids", default="")
    parser.add_argument("--minutes", type=float, default=0)
    parser.add_argument("--today", default="")
    parser.add_argument("--repairs", default="", help=f"the switches of target80c: {', '.join(R.REPAIRS)}")
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    args = parser.parse_args(argv)
    return {"run": run, "prepare": prepare, "plan": plan, "calc": calc, "pick": pick, "report": report}[args.command](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
