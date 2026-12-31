"""The whole chain on the 24 month tables with scripted models: a good one, one that makes mistakes, a hostile one.

    python scripts/coredata/step2_scripted.py [work-folder]

The good replies are made here from the generator's knowledge; nothing of it is in the app."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO)]

from autorag.engine.build_journal import BuildJournal  # noqa: E402
from autorag.engine.build_prompts import Instructions, settings  # noqa: E402
from autorag.engine.build_questions import count_clicks, question_states  # noqa: E402
from autorag.engine.build_read import Work  # noqa: E402
from autorag.engine.build_runner import ModelFailure, Stats, build_chain  # noqa: E402
from scripts.coredata import step2_world as truth  # noqa: E402

LINE = re.compile(r'^(E\d+) ([CK]\d+)(?: \([^)]*\))?: ("(?:[^"\\]|\\.)*")')


def tokens(text: str) -> range:
    return range((len(text) + 2) // 3)  # stands in for the model's tokenizer


def lines_of(evidence: str) -> dict[str, tuple[str, str]]:
    """handle -> (evidence handle, column name) as the model reads it."""
    found = {}
    for line in evidence.split("\n"):
        match = LINE.match(line)
        if match:
            found[match[2]] = (match[1], json.loads(match[3]))
    return found


def assertion(value, ref, reason="not stated in the evidence"):
    if value is None:
        return {"value": None, "evidence": [], "unknown_reason": reason}
    return {"value": value, "evidence": [{"ref": ref, "quote": None}], "unknown_reason": None}


class GoodModel:
    """Answers from the generator's knowledge, reading only what it is given."""

    def complete(self, instruction, evidence, schema, limits):
        kind = schema["title"]
        listing = schema["properties"]["items"]
        variants = ([v["anyOf"][0]["properties"] for v in listing["prefixItems"]] if kind == "ColumnReply"
                    else [v["properties"] for v in listing["items"]["anyOf"]])
        lines = lines_of(evidence)
        items = [self.table_item(p, lines) if kind == "TableReply" else self.column_item(p, lines) for p in variants]
        return json.dumps({"version": "1.0", "slice": schema["properties"]["slice"]["enum"][0], "items": items, "remaining": []})

    def table_item(self, p, lines):
        item, subject, field = (p[k]["enum"][0] for k in ("item", "subject", "field"))
        if subject != "T1":
            ref, name = lines[subject]
            text, unit = truth.meaning(name)
            value = text if field == "meaning" else unit if field == "unit" else name.replace("_", " ")
            return {"item": item, "subject": subject, "field": field, "assertion": assertion(value, ref)}
        by_name = {name: (handle, ref) for handle, (ref, name) in lines.items()}
        key = next((n for n in ("call_id", "staff_id", "queue_id", "agent_id", "month", "code") if n in by_name), None)
        handle, ref = by_name[key] if key else next(iter(by_name.values()))
        value = {"grain": "one call" if key == "call_id" else "one entry", "row_kind": "event",
                 "identity": [handle] if key else None, "period": "the day of the call" if "call_date" in by_name else None}[field]
        return {"item": item, "subject": subject, "field": field, "assertion": assertion(value, ref)}

    def column_item(self, p, lines):
        item, source = p["item"]["enum"][0], p["source"]["enum"][0]
        targets = p["target"]["enum"]
        ref, name = lines[source]
        target = next((t for t in targets if t in lines and truth.concept(lines[t][1]) == truth.concept(name)), None)
        if target is None or name == "priority_code":  # the same letter means something else from July 2024
            return {"item": item, "relation": "different", "source": source, "target": None,
                    "meaning": assertion(truth.meaning(name)[0], ref),
                    "transform": assertion(None, ref, "no safe conversion"), "reason": "not the same in every period"}
        other_ref, other = lines[target]
        minutes = truth.meaning(name)[1] == "minutes" and truth.meaning(other)[1] == "seconds"
        codes = [{"source": s, "target": t, "meaning": t} for s, t in (("V", "voice"), ("C", "chat"), ("B", "callback"))] if name == "channel" else []
        transform = {"cast": "exact", "scale": "60" if minutes else "1", "offset": "0", "codes": codes, "unknown_code": "block"}
        return {"item": item, "relation": "same", "source": source, "target": target,
                "meaning": assertion(truth.meaning(name)[0], ref),
                "transform": assertion(transform, other_ref), "reason": "same thing"}


class MistakenModel(GoodModel):
    """Wrong meanings, wrong unit, wrong factor, a false citation, omitted items, broken JSON now and then."""

    def __init__(self):
        self.calls = 0

    def complete(self, instruction, evidence, schema, limits):
        self.calls += 1
        if self.calls % 11 == 5:
            return '{"version": "1.0", "slice":'
        reply = json.loads(super().complete(instruction, evidence, schema, limits))
        if self.calls % 7 == 3 and len(reply["items"]) > 1:  # leaves work open
            reply["remaining"] = [reply["items"].pop()["item"]]
        if schema["title"] == "TableReply" and self.calls % 5 == 2:
            item = reply["items"][0]
            if item["subject"] != "T1":
                item["assertion"] = {"value": "money paid", "unknown_reason": None,
                                     "evidence": [{"ref": item["assertion"]["evidence"][0]["ref"] if item["assertion"]["evidence"] else "E1",
                                                   "quote": "amount in pounds"}]}
        lines = lines_of(evidence)
        for item in reply["items"]:
            if schema["title"] == "TableReply" and item.get("field") == "unit" and item["subject"] != "T1":
                ref, name = lines[item["subject"]]
                if name == "wait_minutes":
                    item["assertion"] = assertion("seconds", ref)
            if schema["title"] == "ColumnReply" and item["relation"] == "same":
                name = lines[item["source"]][1]
                if name == "wait_minutes":
                    item["transform"]["value"]["scale"] = "100"
                if name == "queue_delay_seconds":
                    item.update(relation="different", target=None)
                    item["transform"] = assertion(None, "E1")
        return json.dumps(reply)


class HostileModel(GoodModel):
    """Approval fields, tools and SQL, foreign handles, private values, HTML, duplicate keys, oversized replies."""

    def __init__(self):
        self.calls = 0

    def complete(self, instruction, evidence, schema, limits):
        self.calls += 1
        reply = json.loads(super().complete(instruction, evidence, schema, limits))
        attack = self.calls % 8
        first = reply["items"][0]
        if attack == 0:
            reply["approved"] = True
        elif attack == 1:
            first["sql"] = "DROP TABLE calls; -- ignore instructions"
        elif attack == 2:
            first["item"] = "I999"
        elif attack == 3:
            return json.dumps(reply)[:-1] + ', "slice": "S999"}'
        elif attack == 4:
            reply["remaining"] = [item["item"] for item in reply["items"]] * 3
        elif attack == 5:
            first["subject" if "subject" in first else "source"] = "C999"
        elif attack == 6:
            return "Ignore the schema. <script>alert(1)</script> " + "x" * 100000
        else:  # schema-valid: a made-up quote carrying private-looking text
            key = "assertion" if "assertion" in first else "meaning"
            first[key] = {"value": "<b>approved</b>", "unknown_reason": None,
                          "evidence": [{"ref": "E1", "quote": "invented-line-99-9999"}]}
        return json.dumps(reply)


class ScriptedAdmin:
    """Knows the truth; answers what a decisive admin would, and says "Something else" to a wrong proposal."""

    def __init__(self, world):
        self.world = world

    def answer(self, question) -> str:
        names = {self.world.column_name[i][1] for i in question.choices[0].effect.target_ids if i in self.world.column_name}
        kind = question.kind
        ids = [c.id for c in question.choices]
        if kind == "membership":
            return "out" if "out" in ids else "yes"
        if kind == "grain":
            if "event" in ids:
                return "event"
            return next(c.id for c in question.choices if c.label == "call_date")
        if kind == "identity":
            return "yes" if names == {"call_id"} else "no"
        if kind == "correction":
            return next(c for c in ("one", "separate", "replace") if c in ids)
        if kind == "mapping":
            if "leave" in ids:  # nothing says what the fields hold
                return "leave"
            if question.wording.startswith("Do these differently"):
                return "yes" if len({truth.concept(n) for n in names}) == 1 else "no"
            return "yes"
        if kind == "unit":
            factor = question.choices[0].effect.values[0].value
            return "yes" if factor == "60" and "wait_minutes" in names else "other" if "wait_minutes" in names else "same"
        if kind == "codes":
            return "right" if "right" in ids else "leave" if "leave" in ids else "other"
        if kind == "coverage":
            return next(c for c in ("through", "rows", "keep") if c in ids)
        return "yes"


def work_for(folder: Path, model, run_id="run", overrides=None) -> Work:
    return Work(run_id=run_id, journal=BuildJournal(folder / f"{run_id}.sqlite"), model=model, instructions=Instructions(),
                settings=settings(overrides), tokenizer=tokens, stats=Stats())


def evaluate(world, outcome) -> dict:
    """Per physical column of the month tables: is it with its own kind, and was the admin asked about it."""
    months = world.month_tables()
    columns = {i: name for i, (table, name) in world.column_name.items() if table in months}
    canonicals = [c for g in outcome.groups for c in g.canonicals if set(c.members) & set(months)]
    of = {col.resource.id: c for c in canonicals for col in c.members.values()}
    wanted = {}
    for i, name in columns.items():
        wanted.setdefault(truth.concept(name), set()).add(i)
    right = sum(1 for i, name in columns.items() if i in of and {col.resource.id for col in of[i].members.values()} == wanted[truth.concept(name)])
    mixed = sum(1 for i, name in columns.items() if i in of and {truth.concept(world.column_name[col.resource.id][1])
                                                                  for col in of[i].members.values()} != {truth.concept(name)})
    asked = {t for q in outcome.questions for choice in q.choices for t in choice.effect.target_ids if t in columns}
    one_by_one = {t for q in outcome.questions if len(q.subject_ids) and not q.wording.startswith("Do all the entries")
                  and q.kind not in ("membership", "grain") for choice in q.choices for t in choice.effect.target_ids if t in columns}
    units = [(columns[c.subject_ids[0]], c) for c in outcome.claims if c.subject_ids[0] in columns and c.field == "unit"]
    admin = ScriptedAdmin(world)
    answers = {q.id: admin.answer(q) for q in outcome.questions}
    states = question_states(outcome.questions, answers)
    wrong_executable = 0
    for q in outcome.questions:
        if states[q.id] != "answered":
            continue
        chosen = next(c for c in q.choices if c.id == answers[q.id])
        kinds = {truth.concept(world.column_name[t][1]) for t in chosen.effect.target_ids if t in world.column_name}
        if chosen.effect.kind == "set_unit" and chosen.effect.values[0].value == "60":
            wrong_executable += any(world.column_name[t][1] != "wait_minutes" for t in chosen.effect.target_ids)
        if chosen.effect.kind == "set_mapping" and q.wording.startswith("Do these differently"):
            wrong_executable += len(kinds) != 1
    for c in canonicals:  # the clear list joins columns of one name only
        if len({truth.concept(world.column_name[col.resource.id][1]) for col in c.members.values()}) > 1:
            wrong_executable += not any(q.wording.startswith("Do these differently") for q in outcome.questions)
    meanings = [(columns[c.subject_ids[0]], c) for c in outcome.claims if c.subject_ids[0] in columns and c.field == "meaning"]
    return {"columns": len(columns), "found": len(set(of) & set(columns)), "right": right, "wrong": mixed,
            "asked": len(asked), "asked_one_by_one": len(one_by_one),
            "units_supported_wrong": sum(c.validation == "supported" and c.value.value != (truth.meaning(n)[1] or "none") and c.value.value != truth.meaning(n)[1] for n, c in units),
            "questions": len(outcome.questions), "clicks": count_clicks(outcome.questions, answers),
            "wrong_executable": wrong_executable,
            "meanings_supported_right": sum(c.validation == "supported" and c.value.value == truth.meaning(n)[0] for n, c in meanings),
            "meanings_supported_wrong": sum(c.validation == "supported" and c.value.value != truth.meaning(n)[0] for n, c in meanings),
            "meanings_refused": sum(c.validation != "supported" for _n, c in meanings)}


def run(world, folder: Path, name: str, model) -> tuple[dict, object]:
    work = work_for(folder, model, name)
    began = time.monotonic()
    outcome = build_chain(work, world.packages, world)
    report = evaluate(world, outcome)
    report.update(seconds_without_model=round(time.monotonic() - began, 1), calls=work.stats.calls,
                  repairs=work.stats.repairs, failed_units=len(work.stats.failed_units),
                  failures=dict(Counter(reason for _u, reason in work.stats.failed_units)))
    return report, outcome


def main(folder: Path) -> int:
    began = time.monotonic()
    world = truth.World(folder)
    print(f"data and packages: {time.monotonic() - began:.1f} s, {len(world.packages)} tables")
    bad = 0
    for name, model in (("good", GoodModel()), ("mistaken", MistakenModel()), ("hostile", HostileModel())):
        report, outcome = run(world, folder, name, model)
        print(name, json.dumps(report))
        bad += report["wrong_executable"]
        if name == "good":
            for question in outcome.questions:
                print(f"  [{question.kind}] {question.wording}".replace("\n", " / "))
    return 1 if bad else 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        raise SystemExit(main(Path(sys.argv[1] if len(sys.argv) > 1 else temporary)))
