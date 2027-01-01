"""The general repairs of target80c (CORE/TARGET80-REPAIRS.md), each switched on alone through target80_second.

  assert    claims a question relies on are marked by the model, checked here by the approved calculations and said in
            fixed words; the second call gets what was calculated.
  item      the figure's fixed exclusions and the stored entries of the same label are shown; asking for one is not
            answered with the figure.
  default   what the source's own definitions say a business word means; a question back about it is repaired once.
  cover     closed columns leave the catalogue; a month whose measure is stored empty gives no figure for the period.

Every text shown or told to the model is a file of target80c_data. Nothing here reads a question."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

DATA = Path(__file__).resolve().parent / "target80c_data"
REPAIRS = ("assert", "item", "default", "cover")
RELATIONS = ("eq", "ne", "lt", "le", "gt", "ge")


def text(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8").strip()


def words() -> dict[str, Any]:
    return json.loads(text("texts.json"))


def parsed(value: str) -> tuple[str, ...]:
    names = tuple(x for x in str(value or "").split(",") if x)
    unknown = [x for x in names if x not in REPAIRS]
    if unknown:
        raise SystemExit(f"--repairs takes {', '.join(REPAIRS)} ({unknown})")
    return names


def prepare(c: Any, fix: Sequence[str]) -> Any:
    """What the switches change of the loaded figures: closed columns out, approved defaults in."""
    c.terms = []
    if "cover" in fix:
        closed = json.loads(text("closed.json")).get(c.key, {})
        for key, source in c.sources.items():
            shut = {*source.get("closed", ()), *closed.get(key, ())}
            for part in ("filters", "splits", "numbers"):
                source[part] = [x for x in source[part] if x not in shut]
            for column in shut:
                source["values"].pop(column, None)
    if "default" in fix:
        c.terms = json.loads(text("defaults.json")).get(c.key, [])
    return c


# ---- what the model is told -------------------------------------------------------------------------------------------
def stored_entries(c: Any, figure: Mapping[str, Any]) -> list[dict[str, Any]]:
    """For each value the figure never counts: how many stored lines of that label one date holds."""
    source = c.sources[figure["source"]]
    out = []
    for column, value in figure["exclude"].items():
        group = f" GROUP BY substr({source['date']},1,10)" if source["date"] else ""
        sql = f"SELECT COUNT(*) FROM {c.from_clause(figure['source'])} WHERE {column} = ?{group}"
        with c.reader() as db:
            found = [r[0] for r in db.execute(sql, [value]).fetchall()]
        if found and max(found):
            out.append({"dimension": column, "value": value, "per_date": max(found)})
    return out


def catalogue(c: Any, out: dict[str, Any], fix: Sequence[str]) -> dict[str, Any]:
    if "item" in fix:
        for shown in out["figures"]:
            figure = c.figures[shown["id"]]
            if figure["exclude"]:
                shown.update(never_counted=dict(figure["exclude"]), stored_entries=stored_entries(c, figure))
        out["choice_form"] += "\n" + text("form_item.txt")
    if "assert" in fix:
        out["choice_form"] += "\n" + text("form_claim.txt")
    if "default" in fix and c.terms:
        out["approved_defaults"] = [{k: t[k] for k in ("id", "concept", "figure", "definition")} for t in c.terms]
        out["choice_form"] += "\n" + text("form_default.txt")
    return out


def system(base: str, fix: Sequence[str], c: Any, second: bool = False) -> str:
    """The selector's (or the second call's) instructions with the lines of the switches that are on."""
    stem = "verifier" if second else "selector"
    more = [text(f"{stem}_{name}.txt") for name in ("item", "assert", "default")
            if name in fix and (name != "default" or c.terms)]
    return "\n".join([base, *more])


def schema(c: Any, shapes: dict[str, Any], fix: Sequence[str]) -> None:
    """Adds the new parts and fields to the shapes of target80_second.choice_schema."""
    record, many, one, string = (shapes[k] for k in ("record", "many", "one", "string"))
    figures = list(c.figures)
    columns = list(dict.fromkeys(x for f in c.figures.values() for x in f["exclude"]))
    if "item" in fix and columns:
        shapes["parts"].append(record({"t": one("item"), "dimension": one(*columns), "value": string(60),
                                       "e": shapes["spans"]}))
    if "assert" in fix:
        scope = many({"anyOf": shapes["scope"]}, 8)
        side = {"anyOf": [record({"of": one("number"), "value": {"type": "number"}}),
                          record({"of": one("figure", "records"), "figure": one(*figures), "parts": scope})]}
        shapes["parts"].append(record({"t": one("claim"), "left": side, "relation": one(*RELATIONS), "right": side,
                                       "e": shapes["spans"]}))
    if "default" in fix and c.terms:
        shapes["back"]["concept"] = one("", *(t["id"] for t in c.terms))


def settled(c: Any, choice: Mapping[str, Any]) -> str:
    """The message of the one repair when the question back is about something an approved default settles."""
    if choice.get("action") != "ask":
        return ""
    found = next((t for t in c.terms if t["id"] == choice.get("concept")), None)
    return words()["settled"].format(**found) if found else ""


# ---- the calculation ---------------------------------------------------------------------------------------------------
def needed(figure: Mapping[str, Any]) -> list[str]:
    if figure["kind"] == "ratio":
        return [x.lstrip("-") for x in (*figure["num"], *figure["den"])]
    return [figure["column"]] if figure["column"] and figure["kind"] not in ("count", "share") else []


def gap(c: Any, leg: Mapping[str, Any], conditions: tuple[str, list[Any]]) -> str:
    """"" or the reason: a month of the asked scope has lines, and a column the figure needs is empty in all of them."""
    figure = leg["figure"]
    date, columns = c.sources[figure["source"]]["date"], needed(figure)
    if not date or not columns:
        return ""
    where, bound = conditions
    sql = (f"SELECT substr({date},1,7), {', '.join(f'COUNT({x})' for x in columns)} FROM "
           f"{c.from_clause(figure['source'])}{where} GROUP BY 1 ORDER BY 1")
    with c.reader() as db:
        found = db.execute(sql, bound).fetchall()
    for at, column in enumerate(columns, 1):
        months = [str(r[0]) for r in found if not r[at]]
        if months:
            return words()["gap"].format(name=figure["name"], column=column, months=", ".join(months))
    return ""


def item_refusal(c: Any, leg: Mapping[str, Any], parts: Sequence[Mapping[str, Any]]) -> str:
    """"" or why a request for a stored entry is not answered with the figure."""
    figure = leg["figure"]
    for part in parts:
        never = str(figure["exclude"].get(part.get("dimension"), "")) if part["t"] == "item" else ""
        if not never or never.casefold() != str(part["value"]).strip().casefold():
            continue
        count = next((x["per_date"] for x in stored_entries(c, figure) if x["dimension"] == part["dimension"]), 0)
        return words()["item_many" if count > 1 else "item_one"].format(count=count, value=never,
                                                                       name=figure["name"])
    return ""


def holds(left: float, relation: str, right: float) -> bool:
    same = math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-6)
    return {"eq": same, "ne": not same, "lt": left < right and not same, "le": left < right or same,
            "gt": left > right and not same, "ge": left > right or same}[relation]


def claims(parts: Sequence[Mapping[str, Any]], value_of: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """(one checked line per claim, the fixed texts to show). value_of(side) -> (value, name, unit, period, why not)."""
    said, notes, out = words(), [], []
    for part in parts:
        if part["t"] != "claim":
            continue
        sides = [value_of(part["left"]), value_of(part["right"])]
        why = next((s[4] for s in sides if s[4]), "")
        kinds = [part["left"]["of"], part["right"]["of"]]
        if not why and "records" in kinds and "number" not in kinds and sides[0][3] != sides[1][3]:
            why = said["periods"]
        if not why and kinds == ["figure", "figure"] and sides[0][2] != sides[1][2]:
            why = said["units"]
        status = "unknown" if why else "true" if holds(sides[0][0], part["relation"], sides[1][0]) else "false"
        fields = {"left": sides[0][1], "right": sides[1][1], "relation": said["relations"][part["relation"]], "why": why,
                  "left_value": sides[0][0], "right_value": sides[1][0]}
        out.append({"status": status, "left": sides[0][0], "right": sides[1][0], "about": f"{sides[0][1]} "
                    f"{fields['relation']} {sides[1][1]}"})
        if status != "true":
            shown = {k: round(v, 2) if isinstance(v, float) else v for k, v in fields.items()}
            notes.append(said[status].format(**shown))
    return out, notes


def facts(result: Mapping[str, Any]) -> str:
    """What the app calculated, for the second call."""
    return json.dumps({"rows": result.get("rows", [])[:10], "derived": result.get("derived", [])[:10],
                       "claims": result.get("claims", [])}, ensure_ascii=False, default=str)
