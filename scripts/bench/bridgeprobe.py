"""Research: the app's own chat path (A) against the simple bridge the open projects build (B and T).

The 40 development questions of third_questions.json in English (meaning written before as SQL, "refuse" or "ask") on
one built layer: the invented repair business with every column and link confirmed.
A  the app's `answer` unchanged (its prompt, its reading of the question, its buttons).
B  one short instruction + the app's own cards of the layer + 3 confirmed examples + CLARIFY/MISSING + one repair with
   the checker's reason; the statement goes into the app's own translator and calculation. Nothing reads the question.
T  the same, the model fills a tool call (the semantic-layer way) instead of writing a statement.
No app file is changed: two time settings are raised in this process, the third model is added to the bench's list here.
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
import time
import traceback
from pathlib import Path
from typing import Any

import aiprobe as A
import chatmeasure as C
import notation_check as N
import runner as R

from autorag.engine import compound, confirm_way
from autorag.engine import generated_measures as gm
from autorag.engine.config import get_message

# the largest free open model that fits a 16 GB runner (30.5B weights, 13.3 GB file, Apache-2.0)
R.SETTINGS["models"]["30b"] = {
    "name": "qwen3-30b-a3b",
    "url": "https://huggingface.co/unsloth/Qwen3-30B-A3B-GGUF/resolve/d5b1d57bd0b504ac62ae6c725904e96ef228dc74/"
           "Qwen3-30B-A3B-Q3_K_S.gguf",
    "file": "Qwen3-30B-A3B-Q3_K_S.gguf",
    "sha256": "e0019fd897448d818cb2a5f64356ee6317f6c0718ecf124e48af6c8ff9f2ef5a",
}
B_TOKENS = 400
RULES = """You turn a person's question about a company's data into ONE tool call. You never calculate; the program does.
The question may be in any language or a mix of languages. The names in the CATALOGUE may be in another language: match by
meaning. A stored value is written exactly as the catalogue shows it.
Tools:
- calculate: one calculation, or two when two periods or two values are compared. operation: rows (count records, column =
  the table), different (count different values), sum, average, smallest, largest (of a column), share (part of all records:
  column = the table, filters = the part). filters: all must hold. split: the figure for each value of these columns, or
  "year"/"month". date: the date column a period is read by; year, month, or from/to (YYYY-MM-DD, both inside). top: only the
  N largest of the split (lowest: the smallest).
- ask_user: the question can be read in two ways or names nothing to count. Write "question" in the person's language.
- not_available: the catalogue does not hold what is asked."""
OPERATIONS = ["rows", "different", "sum", "average", "smallest", "largest", "share"]


SHORT = """You turn a person's question about a company's data into one SQL SELECT over the SCHEMA below. The program checks
the statement and calculates itself. Join only along the LINKS. Write a stored value exactly as the schema shows it.
Allowed: COUNT, SUM, AVG, MIN, MAX; WHERE conditions joined by AND; YEAR(date) and MONTH(date); GROUP BY; ORDER BY the
figure with LIMIT; UNION ALL to compare two periods; COUNT(CASE WHEN ..) * 100.0 / COUNT(*) for a share.
Reply with the statement only. If the question can be read in two ways reply CLARIFY: <question back>. If the data does
not hold what is asked reply MISSING: <what>.
EXAMPLES confirmed for this data:
QUESTION: What was the shortest finished job, in hours?
SELECT MIN(hours) FROM jobs WHERE state = 'Finished';
QUESTION: How many pieces did finished jobs take?
SELECT SUM(f.pieces) FROM fittings f JOIN jobs j ON j.job_id = f.job_id WHERE j.state = 'Finished';
QUESTION: How many cancelled jobs were there in each month of 2018?
SELECT MONTH(opened), COUNT(*) FROM jobs WHERE state = 'Cancelled' AND YEAR(opened) = 2018 GROUP BY MONTH(opened);"""


def layer_of(database: Any) -> tuple[Any, str]:
    """The app's layer as this person may see it, and its cards; no question goes into either."""
    engine = database.engine
    way, user = engine._confirm_way, database.bench.user  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue, engine._tls.ask_members = catalogue, None  # noqa: SLF001
    entries = way.way._listing(catalogue, user)  # noqa: SLF001
    members = engine._ask_back._members(user)  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, entries, "", members, members)
    periods = way._periods_of(catalogue, entries, user)  # noqa: SLF001
    cards = layer.cards(lambda t: len(t) // 4 + 1, 100_000, periods)
    engine._tls.catalogue = None  # noqa: SLF001
    return layer, cards


def statement(database: Any, layer: Any, raw: str) -> tuple[str, dict[str, Any]]:
    """(status, {"rows"} or {"refusal", "why"}): the app's own check and calculation of one reply."""
    engine = database.engine
    way, user = engine._confirm_way, database.bench.user  # noqa: SLF001
    try:
        engine._tls.catalogue = layer.catalogue  # noqa: SLF001
        made = way._read(layer, raw)  # noqa: SLF001
        if made[0] == "refused":
            return "", {"refusal": str(made[2] or "not_read"), "why": str(made[1])}
        if made[0] != "plan":
            return made[0], {}
        kind, parts = made[1], made[2]
        forms = [form for form, _ in parts]
        top, low = forms[0].get("top", 0), bool(forms[0].get("low"))
        if kind != compound.ONE:
            forms = [{k: v for k, v in f.items() if k != "low"} for f in forms]
            if kind != compound.COMPARE:
                forms = [{**f, "top": 0} for f in forms]
        joined = tuple((f, tuple(j)) for f, (_, j) in zip(forms, parts))
        reading = confirm_way.Reading(forms[0], joined[0][1], "", (), kind, joined, top, low)
        out, rows = way.figures(reading, user)
        if out.message_id:
            return "", {"refusal": str(out.message_id), "why": str(out.message)}
        return "plan", {"rows": [[*labels, value] for labels, value in rows]}
    except Exception as error:  # noqa: BLE001 - counted and named, never a number
        traceback.print_exc()
        return "", {"refusal": f"engine_{type(error).__name__}"}


def way_bridge(llm: Any, database: Any, system: str, schema: Any, read: Any, question: str, kind: str, key: list,
               share: bool) -> dict[str, Any]:
    user = f"QUESTION: {question}"
    raw = llm.chat(system, user, B_TOKENS, schema=schema)["raw"]
    status, made = read(raw)
    record: dict[str, Any] = {"raw": raw, "first_request": judged(kind, status, made, key, share)}
    if status == "" and "rows" not in made:  # ONE repair round with the checker's own reason
        again = llm.chat(system, user, B_TOKENS, schema=schema, more=(
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "The program cannot calculate that: " + (made.get("why") or made.get("refusal", ""))
             + "\nSend a corrected reply that keeps every condition of the question."}))["raw"]
        status, made = read(again)
        record["raw_again"] = again
    record.update(rows=made.get("rows", [])[:12], refusal=made.get("refusal", ""),
                  request=judged(kind, status, made, key, share))
    return record


def catalogue_of(database: Any) -> tuple[str, list[str], list[str]]:
    """(the catalogue as short text, table ids, column ids) from the same list the app gives its older way."""
    entries = {e.id: e for e in database.catalogue.entries}
    listed = [i["id"] for i in database.listed if i["id"] in entries]
    tables = list(dict.fromkeys(entries[i].table for i in listed))
    links = [k for k in database.catalogue.model.links if k.accepted and not k.private
             and k.child_table in tables and k.parent_table in tables]
    keys = {f"{k.child_table}.{k.child_column}" for k in links} | {f"{k.parent_table}.{k.parent_column}" for k in links}
    columns = list(dict.fromkeys([*(i for i in listed if entries[i].kind == gm.COLUMN),
                                  *(i for i in entries if i in keys)]))
    names = {d.id: f"{d.table}.{d.column}" for d in database.catalogue.model.dimensions}
    stored: dict[str, list[str]] = {}
    for dimension, value in database.engine._ask_back._members(database.bench.user):  # noqa: SLF001
        found = stored.setdefault(names.get(dimension, dimension), [])
        if len(found) < 8 and len(value) <= 30:
            found.append(value)
    lines = []
    for table in tables:
        lines.append(f"TABLE {table}")
        for column in columns:
            entry = entries[column]
            if entry.table == table:
                values = f" values: {', '.join(stored[column])}" if column in stored else ""
                lines.append(f"  {column} ({str(entry.column_type) or 'text'}){values}")
    lines += [f"LINK {k.child_table}.{k.child_column} -> {k.parent_table}.{k.parent_column}" for k in links]
    return "\n".join(lines), tables, columns


def tool_schema(tables: list[str], columns: list[str]) -> dict[str, Any]:
    text = {"type": "string", "maxLength": 200}
    column = {"type": "string", "enum": columns}
    calculation = {"type": "object", "additionalProperties": False,
                   "properties": {
                       "operation": {"type": "string", "enum": OPERATIONS},
                       "column": {"type": "string", "enum": [*tables, *columns]},
                       "filters": {"type": "array", "maxItems": 4, "items": {
                           "type": "object", "additionalProperties": False,
                           "properties": {"column": column, "op": {"type": "string", "enum": ["=", "<>", "<", "<=", ">", ">="]},
                                          "value": text}, "required": ["column", "op", "value"]}},
                       "split": {"type": "array", "maxItems": 2, "items": {"type": "string",
                                                                           "enum": [*columns, "year", "month"]}},
                       "date": column, "year": {"type": "integer"}, "month": {"type": "integer"},
                       "from": text, "to": text, "top": {"type": "integer"}, "lowest": {"type": "boolean"}},
                   "required": ["operation", "column", "filters", "split"]}

    def tool(name: str, field: str, value: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "additionalProperties": False, "required": ["tool", field],
                "properties": {"tool": {"type": "string", "enum": [name]}, field: value}}

    return {"anyOf": [tool("calculate", "calculations", {"type": "array", "minItems": 1, "maxItems": 2, "items": calculation}),
                      tool("ask_user", "question", text), tool("not_available", "what", text)]}


def as_form(call: dict[str, Any]) -> dict[str, Any]:
    form = {k: call[k] for k in ("operation", "column", "split") if k in call}
    form["filters"] = [{"column": f["column"], "value": str(f["value"]), "op": f.get("op", "=")} for f in call["filters"]]
    for key in ("year", "month", "top"):
        if call.get(key):
            form[key] = int(call[key])
    for key in ("from", "to", "date"):
        if call.get(key):
            form[key] = call[key]
    if call.get("lowest"):
        form["low"] = True
    return form


def figures(database: Any, forms: list[dict[str, Any]]) -> dict[str, Any]:
    """The app's own calculation of the request: rows, or why the app will not calculate it."""
    rows: list[list[Any]] = []
    for form in forms:
        database.engine._tls.catalogue = None  # noqa: SLF001
        try:
            got = database.engine.calculate(form, database.bench.user)
        except Exception as error:  # noqa: BLE001 - counted and named, never a number
            traceback.print_exc()
            return {"refusal": f"engine_{type(error).__name__}"}
        if got.answer.message_id:
            return {"refusal": str(got.answer.message_id), "why": str(got.answer.message)}
        rows += [[*labels, value] for labels, value in got.rows]
    return {"rows": rows}


def judged(kind: str, status: str, made: dict[str, Any], key: list[tuple[Any, ...]], share: bool) -> str:
    """right | wrong | asks | unusable. For a question that must not get a figure: asking or "not there" is right."""
    if status in ("CLARIFY", "MISSING", "UNSUPPORTED"):
        if kind != "answer":
            return "right"
        return "asks" if status == "CLARIFY" else "unusable"
    if "rows" not in made:
        return "right" if kind == "refuse" else "unusable"
    if kind != "answer":
        return "wrong"
    rows = made["rows"]
    columns = [""] * len(rows[0]) if rows else []
    keys = [key, [(*r[:-1], r[-1] * 100) for r in key]] if share else [key]
    return "right" if rows and any(N.rows_match(columns, rows, k) for k in keys) else "wrong"


def way_a(asked: Any, database: Any, question: str, conversation: str, kind: str, key: list, share: bool) -> dict[str, Any]:
    engine, way, user = asked.engine, asked.engine._confirm_way, asked.user  # noqa: SLF001
    place = (user, conversation)
    asked.ai.calls.clear()
    out = engine.answer(question, user, conversation_id=conversation, ai=asked.ai, learn=False)
    last = way.last.get(place, {})
    record: dict[str, Any] = {"raw": last.get("reply", ""), "first_raw": last.get("first", ""),
                              "model_calls": len(asked.ai.calls), "message_id": str(out.message_id or ""),
                              "said": str(out.message or out.text or "")[:300],
                              "why": last.get("why", "") or last.get("first_why", "")}
    status, made = statement(database, asked.layer, record["raw"]) if record["raw"] else ("", {})
    record["request"] = "not_asked" if not record["raw"] else judged(kind, status, made, key, share)
    record.update(rows=made.get("rows", [])[:12], refusal=made.get("refusal", ""))
    # what the person who takes the first button gets from the app today
    if out.choices:
        pending = way._pending.get(place)  # noqa: SLF001
        shown = dict(pending.shown) if pending else {}
        labels = [c.label for c in out.choices if c.label != get_message("CONFIRM-NONE")]
        record["marks"] = list(shown[labels[0]].marks) if labels and labels[0] in shown else []
        record["buttons"] = []
        for label in labels:
            engine._tls.catalogue = None  # noqa: SLF001
            if label not in shown:
                record["buttons"].append("unknown")
                continue
            got, rows = way.figures(shown[label], user)
            record["buttons"].append("refused" if got.message_id else
                                     judged(kind, "", {"rows": [[*l, v] for l, v in rows]}, key, share))
        app = record["buttons"][0] if record["buttons"] else "none"
        record["app"] = "first_button_" + app
    elif out.message_id:
        record["app"] = "refused"
    elif last.get("rows") is not None:
        record["app"] = "at_once_" + judged(kind, "", {"rows": [[*l, v] for l, v in last["rows"]]}, key, share)
    else:
        said = str(out.text or out.message or "").replace(",", "")
        wanted = [f"{float(r[-1]):g}" for r in key]  # a first sorting only; every such text is read by hand
        found = bool(wanted) and all(w in said.split() or w in [x.strip(".") for x in said.split()] for w in wanted)
        record["app"] = "at_once_text_" + ("right" if kind == "answer" and found else "read")
    return record


def run(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    A.STEP_SECONDS = 1800
    questions = json.loads((Path(__file__).parent / "third_questions.json").read_text(encoding="utf-8"))
    folder = args.out.resolve() / "work"
    C.made_up(folder)
    records: list[dict[str, Any]] = []
    out_file = args.out / f"bridge-{args.model}-{args.way}.json"

    def save() -> None:
        out_file.write_text(json.dumps(records, indent=1, default=str, ensure_ascii=False) + "\n", encoding="utf-8")

    database = A.Database("repairs", (folder / "repairs.sqlite").resolve())
    other, server = None, None
    try:
        server, adapter, ai = R._serve(database.bench, args.model, args.model_cache.resolve())  # noqa: SLF001
        llm = A.Server(adapter)
        database.prepare(ai)
        other = A.confirmed_copy(database, ai)
        keep_on = other.engine._confirm_way._on  # noqa: SLF001
        asked = C.Asked(other.engine, other.bench.user, ai)
        way = other.engine._confirm_way  # noqa: SLF001
        way._on = keep_on  # the app's own switches, not those of the measurement  # noqa: SLF001
        own_set = way._set  # noqa: SLF001
        way._set = lambda k: 900 if k in ("confirm_model_seconds", "confirm_first_read_seconds") else own_set(k)  # noqa: SLF001
        asked.layer, cards = layer_of(other)
        bridges: dict[str, tuple[str, Any, Any]] = {}
        if args.way == "B":
            text, tables, columns = catalogue_of(other)

            def tool_read(raw: str) -> tuple[str, dict[str, Any]]:
                try:
                    call = json.loads(raw)
                    if call["tool"] == "ask_user":
                        return "CLARIFY", {}
                    if call["tool"] == "not_available":
                        return "MISSING", {}
                    forms = [as_form(c) for c in call["calculations"]]
                except (ValueError, KeyError, TypeError):
                    return "", {"refusal": "not_a_tool_call"}
                made = figures(other, forms)
                return ("plan" if "rows" in made else ""), made

            bridges["B"] = (SHORT + "\n\nSCHEMA\n" + cards, None, lambda raw: statement(other, asked.layer, raw))
            bridges["T"] = (RULES + "\n\nCATALOGUE\n" + text, tool_schema(tables, columns), tool_read)
            for name, (system, _, _) in bridges.items():
                print(f"SYSTEM {name} ({len(system)} characters)\n{system}", flush=True)
        # all questions of one way, then of the next: the model keeps its reading of the instruction
        for way_name in (bridges or ["A"]):
            for row in questions:
                if args.minutes and time.monotonic() - A.STARTED > args.minutes * 60:
                    break
                name, said = row["id"], row["sentence"]
                kind = "answer" if row.get("sql") else str(row.get("kind", "refuse"))
                record: dict[str, Any] = {"id": name, "way": way_name, "kind": kind, "question": said}
                try:
                    key: list = []
                    if kind == "answer":
                        key, doubt = R._key(other.path, row)  # noqa: SLF001
                        if doubt:
                            raise RuntimeError(f"doubtful key: {doubt}")
                        key = C.with_ties(other.path, row["sql"], key)
                    record["key"] = [list(k) for k in key[:12]]
                    share = "state = " in str(row.get("sql", "")).split("FROM")[0]
                    began = time.monotonic()
                    if way_name == "A":
                        record.update(A.limited(way_a, asked, other, said, name, kind, key, share))
                    else:
                        system, schema, read = bridges[way_name]
                        record.update(A.limited(way_bridge, llm, other, system, schema, read, said, kind, key, share))
                    record["seconds"] = round(time.monotonic() - began, 1)
                except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                    traceback.print_exc()
                    record.update(request="fault", fault=f"{type(error).__name__}: {error}"[:300])
                records.append(record)
                save()
                print(f"SENT {args.model} {way_name} {name} [{record['request']}] {record.get('app', '')} "
                      f"{record.get('buttons', '')} {record.get('seconds')}s {record.get('refusal', '')} "
                      f"rows={str(record.get('rows'))[:160]} key={str(record.get('key'))[:160]} "
                      f"said={record.get('said', '')[:200]!r} "
                      f"{(record.get('raw_again') or record.get('raw') or record.get('message_id') or '')[:300]!r}", flush=True)
            found = [r for r in records if r["way"] == way_name]
            if found:
                print(f"SCORE {args.model} way {way_name} {len(found)}: "
                      f"request {dict(collections.Counter(r['request'] for r in found))} "
                      f"app {dict(collections.Counter(r.get('app', '') for r in found)) if way_name == 'A' else '-'} "
                      f"seconds median {statistics.median([r.get('seconds', 0) for r in found])}", flush=True)
    finally:
        save()
        if server is not None:
            print(f"TOTAL model {args.model}: server memory peak {C.peak_gb(server)} GB", flush=True)
            try:
                server.stop()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        for one in (database, other):
            if one is not None:
                one.bench.close()
    return 0 if any(r["request"] != "fault" for r in records) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="App chat path against the simple bridge")
    parser.add_argument("--model", required=True)
    parser.add_argument("--way", choices=["A", "B"], required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--minutes", type=float, default=0)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
