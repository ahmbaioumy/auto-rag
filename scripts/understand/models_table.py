"""Small table of the form 3 run, judged by the shape of the plan alone (no Build): quick thinking off, wording A.
Usage: models_table.py <folder with the result files>."""
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import common
from autorag.engine import question_plan as qp
import verify3

KEY = common.read(common.HERE / "key3.yaml")
WORDS = qp.words_of_the_app()


def shape(f: dict) -> tuple:
    return (f["operation"], f["column"], frozenset((x["column"], x["value"].strip().casefold()) for x in f["filters"]),
            frozenset(f["split"]), f["year"], f["month"], f["top"])


def main() -> None:
    common.utf8()
    folder = Path(sys.argv[1])
    ranked = {}
    for path in folder.rglob("meaning3-*.json"):
        item = json.loads(path.read_text(encoding="utf-8"))
        ranked.update({(item["database"], r["number"]): r["ranked"] for r in item["runs"]})
    rows: dict = defaultdict(Counter)
    took: dict = defaultdict(list)
    memory: dict = Counter()
    for path in sorted(folder.rglob("ai3-form3a-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        model, database = item["model"], item["database"]
        entries = json.loads((common.HERE / "lists3" / f"{database}.json").read_text(encoding="utf-8"))["entries"]
        memory[model] = max(memory[model], item.get("memory_mb", 0))
        for run in item["runs"]:
            entry = KEY[database][run["number"]]
            if run["think"] != "off" or entry["class"] == "no_key":
                continue
            took[model].append(run["seconds"])
            part = "set 1" if database in common.DATABASES else "set 2"
            c = rows[(model, part)]
            form, wanted = run["form"], {shape(verify3.form_of(p)) for p in entry.get("plans", [])}
            usable = form is not None and form["column"] != "none"
            right = usable and shape(form) in wanted
            c["answerable" if wanted else "other"] += 1
            c["right"] += right
            c["wrong_sure"] += usable and not right and form["sure"] == "yes"
            meant = qp.choices(run["question"], ranked.get((database, run["number"]), []), entries, WORDS)
            shown = ([form] if usable else []) + [m for m in meant if not usable or shape(m) != shape(form)]
            c["in3"] += any(shape(f) in wanted for f in shown[:3])
            c["meaning3"] += any(shape(f) in wanted for f in meant[:3])
    print("| model | set | right first | right within 3 (meaning alone) | wrong while sure | s median / slowest | memory MB |")
    print("|---|---|---|---|---|---|---|")
    for (model, part), c in sorted(rows.items()):
        print(f"| {model} | {part} | {c['right']} of {c['answerable']} | {c['in3']} ({c['meaning3']}) | "
              f"{c['wrong_sure']} of {c['answerable'] + c['other']} | {statistics.median(took[model]):.1f} / "
              f"{max(took[model]):.1f} | {memory[model]} |")


if __name__ == "__main__":
    main()
