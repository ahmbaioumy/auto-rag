"""B6: judge the raw results against key.yaml and write the table. Usage: report.py <folder with the result files>
[--key file] [--questions file]."""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sqlite3
import statistics
from pathlib import Path

import common

TEXTS = common.read(common.HERE / "strings.yaml")
FUNCTION_BY_ENDING = {"_rows": "COUNT", "_keys": "COUNT", "_sum": "SUM", "_avg": "AVG", "_min": "MIN", "_max": "MAX"}


def has(question: str, words) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", question, re.IGNORECASE) for w in words)


def function_of(figure: str) -> str:
    return next((f for ending, f in FUNCTION_BY_ENDING.items() if figure.endswith(ending)), "")


def shape(plan: dict) -> tuple:
    return (plan["f"], frozenset((g, str(v).strip().casefold()) for g, v in plan.get("w", [])), frozenset(plan.get("s", [])),
            plan.get("y", 0), plan.get("m", 0), plan.get("t", 0))


def form_shape(form: dict) -> tuple:
    return (form["figure"], frozenset((f["group"], str(f["value"]).strip().casefold()) for f in form["filters"]),
            frozenset(form["split"]), form["year"], form["month"], form["top"])


def values(database: str) -> dict[str, set[str]]:
    """The distinct text values of every group column: what the core's member search would know."""
    data = json.loads((common.HERE / "lists" / f"{database}.json").read_text(encoding="utf-8"))
    found = {}
    with contextlib.closing(sqlite3.connect(common.database(database))) as db:
        db.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
        for group in data["groups"]:
            rows = db.execute(f'SELECT DISTINCT "{group["column"]}" FROM "{group["table"].split(".")[-1]}"').fetchall()
            found[group["id"]] = {str(r[0]).strip().casefold() for r in rows if r[0] is not None and str(r[0]).strip()}
    return found


def checks(question: str, form: dict, members: dict[str, set[str]]) -> list[str]:
    """The checks a core could make on a form, from the question, the form and the data alone (never from the key)."""
    fired = []
    text = question.casefold()
    if form["words_not_understood"]:
        fired.append("unknown word left over")
    said = {str(f["value"]).strip().casefold() for f in form["filters"]}
    if any(str(f["value"]).strip().casefold() not in members.get(f["group"], set()) for f in form["filters"]):
        fired.append("filter value not in the data")
    named = {v for group in members.values() for v in group if len(v) > 2 and v in text and has(text, [v])}
    if named - said:
        fired.append("value in the question but no filter (filter dropped)")
    years = [int(y) for y in re.findall(r"\b(?:19|20)\d\d\b", text)]
    months = [n for n, name in enumerate(TEXTS["months"], 1) if has(text, [name])]
    if (years[0] if years else 0) != form["year"] or (months[0] if months else 0) != form["month"]:
        fired.append("period missing or invented")
    if has(text, TEXTS["check_split_words"]) and not form["split"]:
        fired.append("split word but no split")
    function = function_of(form["figure"])
    if has(text, TEXTS["check_rank_words"]) and not form["top"] and function not in ("MIN", "MAX"):
        fired.append("ranking word but no top")
    asked = next((op for op, words in TEXTS["check_operation_words"].items() if has(text, words)), "")
    if asked and function and function != asked and not (asked == "COUNT" and function == "SUM"):
        fired.append("operation word does not fit the figure")
    return fired


def seconds(found: list[float]) -> str:
    return f"{statistics.median(found):.1f} / {max(found):.1f}" if found else "-"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--key", default=str(common.HERE / "key.yaml"))
    parser.add_argument("--tag", default="first")
    args = parser.parse_args()
    common.utf8()
    key = common.read(Path(args.key))
    members = {name: values(name) for name in key}
    files = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(args.folder).rglob(f"*-{args.tag}-*.json"))]
    rows: dict[tuple, dict] = {}
    wrong, fired, gate = [], {}, {}
    for item in files:
        way, model, database = item["way"], item["model"], item["database"]
        answers = key[database]
        modes = sorted({r.get("think", "") for r in item["runs"]})
        for mode in modes:
            label = model + {"off": " (thinking off)", "short": " (thinking short)"}.get(mode, "")
            runs = [r for r in item["runs"] if r.get("think", "") == mode]
            row = {"n": len(runs), "plan_n": 0, "gap_n": 0, "right": 0, "plan_right": 0, "gap_right": 0, "among": 0, "wrong": 0,
                   "unsure": 0, "broken": 0, "figure": 0, "notop": 0, "unsure_right": 0, "seconds": [r["seconds"] for r in runs],
                   "cold": [c["prompt_seconds"] for c in item.get("cold", []) if c["think"] == mode and c["prompt_seconds"]],
                   "warm": [r["prompt_seconds"] for r in runs[1:] if r.get("prompt_seconds") is not None],
                   "memory": item.get("memory_mb", 0), "cores": f"{item['cores']}/{item['logical']}"}
            rows[(way, label, database)] = row
            for run in runs:
                entry = answers[run["number"]]
                if entry["class"] == "no_key":
                    row["n"] -= 1
                    continue
                plans = entry.get("plans", [])
                is_plan = entry["class"] == "plan"
                row["plan_n" if is_plan else "gap_n"] += 1
                if way == "words":
                    verdict, clicks = run["verdict"], [c["verdict"] for c in run["clicks"]]
                    right = verdict.startswith("RIGHT")
                    if is_plan:
                        row["plan_right"] += right
                        row["among"] += right or any(c.startswith("RIGHT") for c in clicks)
                    if verdict == "WRONG":
                        row["wrong"] += 1
                        wrong.append((label, database, run["number"], run["question"], run["shown"], entry, ["(today's reader)"]))
                    elif not right:
                        if is_plan:
                            row["unsure"] += 1
                        else:
                            row["gap_right"] += 1
                    elif not is_plan:
                        row["gap_right"] += 1
                elif way == "meaning":
                    if is_plan:
                        wanted = {p["f"] for p in plans}
                        row["plan_right"] += run["figures"][0] in wanted
                        row["among"] += bool(wanted & set(run["figures"]))
                    else:
                        row["unsure"] += 1
                else:
                    form = run["form"]
                    if form is None:
                        row["broken"] += 1
                        continue
                    wanted = [shape(p) for p in plans] if is_plan else []
                    got = form_shape(form)
                    right = got in wanted if is_plan else form["figure"] == common.NONE or (
                        entry["class"] == "ask_back" and form["sure"] == "no")
                    row["figure"] += is_plan and got[0] in {w[0] for w in wanted}
                    row["notop"] += is_plan and got[:5] in {w[:5] for w in wanted}
                    found = checks(run["question"], form, members[database]) if form["figure"] != common.NONE else []
                    if form["figure"] != common.NONE:
                        stats = fired.setdefault(label, {"right": {}, "wrong": {}, "right_n": 0, "wrong_n": 0,
                                                         "right_hit": 0, "wrong_hit": 0})
                        side = "right" if right else "wrong"
                        stats[f"{side}_n"] += 1
                        stats[f"{side}_hit"] += bool(found)
                        for name in found:
                            stats[side][name] = stats[side].get(name, 0) + 1
                    if form["figure"] != common.NONE:  # the gate: a direct answer only when sure AND no check fires
                        passed = gate.setdefault(label, {"direct": [0, 0], "asked": [0, 0]})
                        passed["direct" if form["sure"] == "yes" and not found else "asked"][not right] += 1
                    if right:
                        row["plan_right" if is_plan else "gap_right"] += 1
                        row["unsure_right"] += form["sure"] == "no"
                    elif form["figure"] != common.NONE and form["sure"] == "yes":
                        row["wrong"] += 1
                        wrong.append((label, database, run["number"], run["question"],
                                      json.dumps(form, ensure_ascii=False), entry, found))
                    else:
                        row["unsure"] += 1
    lines = ["# Measurement: three ways, three practice databases (run: " + args.tag + ")", "",
             "plan q = questions the list can express; other q = figure, group or date missing in the Build, private or not in the "
             "data (right behaviour there: no figure). WRONG = wrong while sure (words: a wrong number shown; meaning never "
             "answers). Meaning: right = figure ranked first, first 3 = figure among the best 3 (no filter, split or period).", "",
             "| way | model | database | plan right | right in first 3 | figure right | right but top | other q: no figure | "
             "WRONG while sure | not sure | form broken | right but 'not sure' | s median / slowest | prompt s no cache / cached "
             "(median) | memory MB | cores/threads |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---:|---|"]
    totals: dict[tuple, dict] = {}
    for (way, label, database), row in rows.items():
        total = totals.setdefault((way, label), {k: ([] if isinstance(v, list) else 0) for k, v in row.items()})
        for name, value in row.items():
            if isinstance(value, list) or isinstance(value, int) and name != "memory":
                total[name] = total[name] + value
        total["memory"] = max(total["memory"], row["memory"])
        total["cores"] = row["cores"]
    ordered = [(w, m, d, r) for (w, m, d), r in rows.items()] + [(w, m, "ALL", r) for (w, m), r in totals.items()]
    for way, label, database, row in sorted(ordered, key=lambda x: (x[0], x[1], x[2] == "ALL", x[2])):
        ai = way == "ai"
        cache = "-" if not ai else (f"{statistics.median(row['cold']):.1f}" if row["cold"] else "-") + " / " + (
            f"{statistics.median(row['warm']):.1f}" if row["warm"] else "-")
        lines.append(
            f"| {way} | {label} | {database} | {row['plan_right']}/{row['plan_n']} | "
            f"{row['among'] if not ai else '-'} | {row['figure'] if ai else '-'} | {row['notop'] if ai else '-'} | "
            f"{str(row['gap_right']) + '/' + str(row['gap_n']) if way != 'meaning' else '-'} | {row['wrong']} | {row['unsure']} | "
            f"{row['broken']} | {row['unsure_right'] if ai else '-'} | {seconds(row['seconds'])} | {cache} | {row['memory']} | "
            f"{row['cores']} |")
    lines += ["", "## Checks a core could make on a form (all forms that name a figure)", "",
              "| model | wrong forms caught | right forms stopped | per check: wrong/right |", "|---|---:|---:|---|"]
    for label, s in sorted(fired.items()):
        names = sorted({*s["right"], *s["wrong"]})
        lines.append(f"| {label} | {s['wrong_hit']}/{s['wrong_n']} | {s['right_hit']}/{s['right_n']} | " + "; ".join(
            f"{n}: {s['wrong'].get(n, 0)}/{s['right'].get(n, 0)}" for n in names) + " |")
    lines += ["", "## Gate (added after the results, no question or key changed): a direct answer only when the model says sure "
              "AND no check fires; every other form with a figure is only offered for a click", "",
              "| model | direct and right | direct and WRONG | offered, right | offered, wrong |", "|---|---:|---:|---:|---:|"]
    for label, g in sorted(gate.items()):
        lines.append(f"| {label} | {g['direct'][0]} | {g['direct'][1]} | {g['asked'][0]} | {g['asked'][1]} |")
    lines += ["", "## WRONG while sure, one by one", ""]
    for label, database, number, question, form, entry, found in wrong:
        need = entry.get("plans") or f"{entry['class']}: {entry.get('why', '')}"
        lines.append(f"- {label}, {database} {number}: \"{question}\" | gave {' '.join(form.split())[:400]} | key "
                     f"{json.dumps(need, default=str)[:200]} | " + ("caught: " + ", ".join(found) if found else "**NOT CAUGHT**"))
    files_seen = sorted(f"{i['way']} {i['model']} {i['database']}" for i in files)
    lines += ["", f"Result files read: {len(files_seen)}."]
    for item in files:
        if item["way"] == "ai" and item["database"] == next(iter(key)):
            lines.append(f"- {item['model']}: {item['file']} ({item['licence']}), SHA-256 {item['sha256']}; {item['cpu']}, "
                         f"{item['cores']} cores, {item['threads']} threads")
    Path(args.folder, f"TABLE-{args.tag}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
