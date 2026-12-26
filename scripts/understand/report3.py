"""Form 3: judge the raw plans against key3.yaml and write the table. Usage: report3.py <folder with the result files>.

One question, one outcome: right (offered for the click and in the key), wrong (offered and not in the key), held (no click:
"none", a form that is no plan, the core refuses, or a word of the question is left over). The core really calculates every
plan here, on the same catalogue."""
from __future__ import annotations

import json
import statistics
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import common
import lists3
import verify3

from autorag.engine import catalogue as cg  # noqa: E402
from autorag.engine import question_plan as qp  # noqa: E402

KEY = common.read(common.HERE / "key3.yaml")
WORDS = qp.words_of_the_app()


def shape(form: dict) -> tuple:
    return (form["operation"], form["column"], frozenset((f["column"], f["value"].strip().casefold()) for f in form["filters"]),
            frozenset(form["split"]), form["year"], form["month"], form["top"])


class Core:
    """One Build per database, only when a plan is not yet in the calculation cache; results are kept in the output folder."""

    def __init__(self, database: str) -> None:
        self.database, self._made = database, None
        self.entries = json.loads((common.HERE / "lists3" / f"{database}.json").read_text(encoding="utf-8"))["entries"]
        self._file = common.folder("output_folder") / f"calc3-{database}.json"
        self._seen: dict = json.loads(self._file.read_text(encoding="utf-8")) if self._file.is_file() else {}
        self.world = None

    def calculates(self, form: dict) -> bool:
        key = json.dumps([form[k] for k in ("operation", "column", "filters", "split", "year", "month", "top")], sort_keys=True)
        if key not in self._seen:
            if self._made is None:
                self._made = lists3.build(self.database)
                self.world = self._made[0]
            began = time.monotonic()
            found: list = []

            def run() -> None:
                try:
                    result = self._made[1].calculate(form, lists3.catalog_world.USER)
                    found.append(result.answer.message_id is None)
                except Exception as error:  # noqa: BLE001 - a plan that breaks the core is reported, never counted right
                    print("CORE FAULT", type(error).__name__, str(error)[:200], form, flush=True)
                    found.append(False)

            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            worker.join(common.setting("calc_cap_seconds"))
            took = time.monotonic() - began
            if not found:  # too slow to be offered to a person: counted as held, listed in the table
                print("SLOW", self.database, key, file=sys.stderr, flush=True)
            self._seen[key] = bool(found and found[0])
            print("calc", self.database, round(took, 1), self._seen[key], key, file=sys.stderr, flush=True)
            self._file.write_text(json.dumps(self._seen), encoding="utf-8")
        return self._seen[key]


def main() -> None:
    common.utf8()
    folder = Path(sys.argv[1])
    plans = {}  # (model, database, wording, think, number) -> (form or None, seconds, question)
    meta = {}
    for path in sorted(folder.rglob("ai3-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if item["set"] not in ("form3a", "form3b"):
            continue
        meta[(item["model"], item["database"], item["wording"])] = item
        for run in item["runs"]:
            plans[(item["model"], item["database"], item["wording"], run["think"], run["number"])] = (
                run["form"], run["seconds"], run["question"])
    ranked = {}
    for path in sorted(folder.rglob("meaning3-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        ranked.update({(item["database"], r["number"]): r["ranked"] for r in item["runs"]})
    cores = {d: Core(d) for d in (*common.DATABASES, *common.SECOND)}
    if len(sys.argv) > 2:  # fill the calculation cache of one database only (one process per database)
        only = sys.argv[2]
        for (_m, database, _w, _t, number), (form, _took, _q) in plans.items():
            if database == only and form is not None and form["column"] != cg.NONE:
                cores[only].calculates(form)
        for (database, number), found in ranked.items():
            if database == only:
                question = common.questions(database)[number - 1]["question"]
                for form in qp.choices(question, found, cores[only].entries, WORDS):
                    cores[only].calculates(form)
        print("cached", only, flush=True)
        return

    def keys(database: str, number: int) -> set:
        return {shape(verify3.form_of(p)) for p in KEY[database][number].get("plans", [])}

    def offer(database: str, form, question: str, words_on: bool = True):
        """The plan when it would be shown for a click, else why it is held back."""
        core = cores[database]
        if form is None:
            return None, "no form"
        if form["column"] == cg.NONE:
            return None, "none"
        if not core.calculates(form):
            return None, "core refuses"
        if words_on and qp.unused(question, form, core.entries, WORDS):
            return None, "word left over"
        return form, ""

    def judge(database: str, number: int, form) -> str:
        return "held" if form is None else ("right" if shape(form) in keys(database, number) else "wrong")

    groups = defaultdict(Counter)  # (model, think, how, set) -> counts
    seconds = defaultdict(list)
    misses, wrongs = defaultdict(Counter), []
    for (model, database, wording, think, number), (form, took, question) in plans.items():
        entry = KEY[database][number]
        if entry["class"] == "no_key":
            continue
        part = "set 1" if database in common.DATABASES else "set 2"
        kind = "plan" if entry["class"] == "plan" else "other"
        if wording != "a":
            continue
        seconds[(model, think)].append(took)
        first, why = offer(database, form, question)
        plain, _ = offer(database, form, question, words_on=False)
        verdict = judge(database, number, first)
        counts = groups[(model, think, part)]
        counts[f"{kind}_n"] += 1
        counts[f"{kind}_{verdict}"] += 1
        counts[f"{kind}_nocheck_{judge(database, number, plain)}"] += 1
        read = form is not None and form["column"] != cg.NONE and shape(form) in keys(database, number)
        counts[f"{kind}_read"] += read
        second = [offer(database, m, question)[0] for m in qp.choices(question, ranked.get((database, number), []),
                                                                        cores[database].entries, WORDS)]
        shown = ([first] if first else []) + [m for m in second if m and (not first or shape(m) != shape(first))]
        counts[f"{kind}_in3"] += any(shape(f) in keys(database, number) for f in shown[:3])
        meant = [m for m in second if m][:3]
        counts[f"{kind}_meaning3"] += any(shape(f) in keys(database, number) for f in meant)
        if verdict == "wrong":
            wrongs.append((model, think, database, number, question, form,
                           qp.checks(question, form, cores[database].entries, WORDS)))
        if kind == "plan" and verdict != "right":
            if read:
                cause = "read right, held: " + why
            elif form is None or form["column"] == cg.NONE:
                cause = "model says none / no form"
            else:
                wanted = keys(database, number)
                names = ("operation", "column", "filters", "split", "year", "month", "top")
                near = min(wanted, key=lambda w: sum(a != b for a, b in zip(w, shape(form))))
                cause = "wrong " + "+".join(n for n, a, b in zip(names, near, shape(form)) if a != b)
            misses[(model, think)][cause] += 1
    lines = ["# Form 3 (catalogue plan). Both question sets had been seen before the keys were written.", "",
             "right / WRONG / held = what the person would be offered for the click from the model's plan. read = plan equals the "
             "key, offered or not. in 3 = key among the model's plan plus two by meaning. Other questions (nothing to express, "
             "private, underspecified): right behaviour is no offer.", "",
             "| model | think | set | answerable: read / offered right / WRONG / held | within 3 (by meaning alone) | without the "
             "word rule: right / WRONG | other questions: offered (wrong) of n | s median / slowest |",
             "|---|---|---|---|---|---|---|---|"]
    for (model, think, part), c in sorted(groups.items()):
        t = seconds[(model, think)]
        lines.append(f"| {model} | {think} | {part} | {c['plan_read']} / {c['plan_right']} / {c['plan_wrong']} / {c['plan_held']} of "
                     f"{c['plan_n']} | {c['plan_in3']} ({c['plan_meaning3']}) | {c['plan_nocheck_right']} / {c['plan_nocheck_wrong']} | "
                     f"{c['other_wrong']} of {c['other_n']} | {statistics.median(t):.1f} / {max(t):.1f} |")
    lines += ["", "## Two wordings: both readings the same, and calculable (a direct answer would rest on this)", "",
              "| model | think | agree and right | agree and WRONG | agree, WRONG, and no check fires | do not agree |",
              "|---|---|---:|---:|---:|---:|"]
    agree = defaultdict(Counter)
    for (model, database, wording, think, number), (form, _took, question) in plans.items():
        other = plans.get((model, database, "b", think, number))
        if wording != "a" or other is None or KEY[database][number]["class"] == "no_key":
            continue
        c = agree[(model, think)]
        a, b = offer(database, form, question, words_on=False)[0], offer(database, other[0], question, words_on=False)[0]
        if not a or not b or shape(a) != shape(b):
            c["differ"] += 1
            continue
        verdict = judge(database, number, a)
        c[verdict] += 1
        c["quiet"] += verdict == "wrong" and not qp.checks(question, a, cores[database].entries, WORDS)
    lines += [f"| {m} | {t} | {c['right']} | {c['wrong']} | {c['quiet']} | {c['differ']} |" for (m, t), c in sorted(agree.items())]
    lines += ["", "## Thinking: never / always / automatic (think only when a check fires on the quick plan)", "",
              "| model | way | offered right | offered WRONG | s median | s mean |", "|---|---|---:|---:|---:|---:|"]
    for model in sorted({k[0] for k in plans}):
        ways = {w: (Counter(), []) for w in ("never", "always", "automatic")}
        for (m, database, wording, think, number), (form, took, question) in plans.items():
            thought = plans.get((m, database, wording, "short", number))
            if m != model or wording != "a" or think != "off" or thought is None or KEY[database][number]["class"] == "no_key":
                continue
            again = form is None or bool(qp.checks(question, form, cores[database].entries, WORDS)) or form["sure"] == "no"
            for way, (f, t) in (("never", (form, took)), ("always", thought[:2]),
                                ("automatic", (thought[0], took + thought[1]) if again else (form, took))):
                ways[way][0][judge(database, number, offer(database, f, question)[0])] += 1
                ways[way][1].append(t)
        lines += [f"| {model} | {w} | {c['right']} | {c['wrong']} | {statistics.median(t):.1f} | {statistics.mean(t):.1f} |"
                  for w, (c, t) in ways.items() if t]
    lines += ["", "## Misses of the answerable questions by cause", ""]
    for (model, think), c in sorted(misses.items()):
        lines.append(f"- {model} {think}: " + "; ".join(f"{cause} {n}" for cause, n in c.most_common()))
    lines += ["", "## Offered and WRONG, one by one", ""]
    for model, think, database, number, question, form, fired in wrongs:
        lines.append(f"- {model} {think}, {database} {number} \"{question}\": {qp.sentence(form, cores[database].entries)} "
                     f"checks: {', '.join(fired) or 'NONE'}")
    lines += ["", "## Runs", ""]
    for (model, database, wording), item in sorted(meta.items()):
        if wording == "a":
            lines.append(f"- {model} {database}: memory {item.get('memory_mb', '?')} MB, {item['cores']}/{item['logical']} cores, "
                         f"{item['threads']} threads, {len(item['runs'])} calls")
    for path in sorted(folder.rglob("ai3-form3at2-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        for think in ("off", "short"):
            took = [r["seconds"] for r in item["runs"] if r["think"] == think]
            if took:
                lines.append(f"- 2 threads, {item['model']} {think}: median {statistics.median(took):.1f} s ({len(took)} questions)")
    (folder / "TABLE-form3.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    for core in cores.values():
        if core.world:
            core.world.close()


if __name__ == "__main__":
    main()
