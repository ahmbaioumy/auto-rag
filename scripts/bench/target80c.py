"""The measurement of target80c: which repairs on which questions, and the tables. The model run itself is
target80_second.py (arm A4 with --repairs).

  prepare   databases and question files (id, question, conversation): the sixty of target80b and the 116 of gpttest
  plan      the job matrix of the workflow from target80c_data/jobs.json
  report    scores every saved run by target80c_data/rubric.txt; ordinary questions and traps apart

The 116 are regression evidence only. No key, question kind or SQL reaches a prompt."""
from __future__ import annotations

import argparse
import collections
import json
import os
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_second as T  # noqa: E402
import target80_second_score as S  # noqa: E402

DATA = HERE / "target80c_data"
SIXTY = {"contact": 20, "repairs": 40}
TRAPS = {"contact": ("contact116", "contact"), "hire": ("hire116", "hire")}


def config() -> dict:
    return json.loads((DATA / "jobs.json").read_text(encoding="utf-8"))


def frozen() -> dict:
    return json.loads((HERE / "gpttest_data" / "keys.json").read_text(encoding="utf-8"))


def traps(out: Path) -> dict[str, Path]:
    import gpttest as G

    G.WORK = out / "trap-fixture"
    built = G.databases(G.fixtures())
    found = {}
    for name, path in built.items():
        target = out / f"{name}116.sqlite"
        target.write_bytes(Path(path).read_bytes())
        found[name] = target
    return found


def prepare(args) -> int:
    import target80_probe as P

    args.out.mkdir(parents=True, exist_ok=True)
    if args.set == "t60":
        name = args.company
        P.make_database(name, args.out)
        T.save(args.out / f"questions-{name}.json", T.marked(name))
        return 0
    traps(args.out)
    T.save(args.out / f"questions-{args.company}116.json",
           [{"id": i, "question": k["question"], "conversation": i} for i, k in frozen().items()
            if k["business"] == args.company])
    return 0


def ids_of(kind: str, company: str) -> list[str]:
    if kind == "t60":
        return [f"{'q' if company == 'contact' else 'r'}{i:02d}" for i in range(1, SIXTY[company] + 1)]
    return [i for i, k in frozen().items() if k["business"] == company]


def plan(args) -> int:
    cfg = config()
    jobs = []
    for model in cfg["models"]:
        for name, part in cfg["runs"].items():
            for where in part["on"]:
                kind, company = where.split("-")
                ids, size = ids_of(kind, company), cfg["size"]
                for at in range(0, len(ids), size):
                    jobs.append({"name": f"{model}-{name}-{where}-{at // size + 1}", "model": model, "config": name,
                                 "repairs": part["repairs"], "set": kind, "company": company,
                                 "database": company if kind == "t60" else f"{company}116",
                                 "figures": ("target80_data" if kind == "t60" else "gpttest_data") + f"/{company}.json",
                                 "order": "continuous" if kind == "t60" else "marked",
                                 "today": "" if kind == "t60" else "2026-12-30",
                                 "think": cfg["think"][model], "minutes": cfg["minutes"],
                                 "ids": ",".join(ids[at:at + size])})
    print(f"{len(jobs)} jobs, {sum(len(j['ids'].split(',')) for j in jobs)} question runs")
    if len(jobs) > 256:
        raise SystemExit("a matrix takes 256 jobs")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"jobs={json.dumps(jobs, separators=(',', ':'))}\n")
    return 0


def scored(runs: Path, work: Path) -> list[dict]:
    import gpttest as G
    import target80_probe as P

    work.mkdir(parents=True, exist_ok=True)
    today = T.settings()["today"]  # gpttest has put the trap day in; both are set explicitly below
    today = json.loads((HERE / "target80_second_data" / "settings.json").read_text(encoding="utf-8"))["today"]
    sixty = {}
    G.TODAY = today
    for name in SIXTY:
        database = P.make_database(name, work)
        scorer = S.Scorer(T.figures_of(name), database, today)
        sixty[name] = (scorer, T.truths(name, database, scorer))
    G.TODAY = "2026-12-30"
    built = traps(work)
    trap = {name: S.Scorer(HERE / "gpttest_data" / f"{name}.json", built[name], G.TODAY) for name in TRAPS}
    keys = frozen()
    judged_file = DATA / "judged.json"
    judged = json.loads(judged_file.read_text(encoding="utf-8")) if judged_file.exists() else {}
    lines = []
    for found in sorted(Path(runs).rglob("run-*.json")):
        data = json.loads(found.read_text(encoding="utf-8"))
        name = data["company"]
        model_config = found.stem[len("run-"):].rsplit("-", 3)[0]
        for record in data["records"]:
            qid, arm = record["id"], record["arms"].get("A4")
            base = {"config": model_config, "model": data["model"], "id": qid, "question": record["question"]}
            if name.endswith("116"):
                key = keys[qid]
                base.update(set="t116", group="trap" if key["kind"] == "trap" else "ordinary", due=key["due"])
            else:
                truth = sixty[name][1][qid]
                base.update(set="t60", group="ordinary" if truth["status"] == "answer" else "trap",
                            due="number" if truth["status"] == "answer" else "none")
            if not arm:
                lines.append({**base, "verdict": "crash", "seconds": 0, "said": record.get("fault", "")})
                continue
            result, choice = arm["result"], arm["choice"]
            shown = bool(result.get("rows"))
            if base["set"] == "t116":
                G.TODAY = "2026-12-30"
                kind = G.kind_of(trap[name[:-3]], key, {"choice": choice, "result": result})
                verdict = {"right": "right", "wrong": "wrong", "true_but_due": "wrong", "stopped": "no_number",
                           "held": "unjudged"}[kind]
                if verdict == "unjudged" and f"{model_config} {qid}" in judged:
                    verdict = "rightly" if judged[f"{model_config} {qid}"][0] else "off_target"
            else:
                kind = S.score(sixty[name][0], choice, result, sixty[name][1][qid])
                verdict = "rightly" if kind == "no_number" and base["due"] == "none" else kind
            notes = result.get("notes") or []
            hand = judged.get(f"{model_config} {qid}")
            if notes and hand and shown:  # rubric: a number with a correction is judged by hand
                verdict = hand[0] if isinstance(hand[0], str) else verdict
            lines.append({**base, "verdict": verdict, "seconds": arm["seconds"], "shown": shown, "notes": notes,
                          "claims": result.get("claims"), "choice": choice, "refusal": result.get("refusal", ""),
                          "rows": result.get("rows", [])[:4]})
    return lines


def report(args) -> int:
    lines = scored(args.runs, args.out / "work")
    T.save(args.out / "scored.json", lines)
    names = ("right", "rightly", "corrected", "wrong", "no_number", "off_target", "unjudged", "crash")
    out = ["| model and repairs | set | group | n | " + " | ".join(names) + " | notes shown | median s | slowest s |",
           "|" + "---|" * (len(names) + 7)]
    for key in sorted({(x["config"], x["set"], x["group"]) for x in lines}):
        mine = [x for x in lines if (x["config"], x["set"], x["group"]) == key]
        seconds = [x["seconds"] for x in mine]
        out.append(f"| {key[0]} | {key[1]} | {key[2]} | {len(mine)} | "
                   + " | ".join(str(sum(x["verdict"] == n for x in mine)) for n in names)
                   + f" | {sum(bool(x.get('notes')) for x in mine)} | {statistics.median(seconds)} | {max(seconds)} |")
    out += ["", "## Wrong, and every shown correction"]
    out += [f"- {x['config']} {x['set']} {x['id']} **{x['verdict']}** due {x['due']}: {x['question']} -> "
            f"{json.dumps(x.get('choice'), ensure_ascii=False)[:500]} rows={json.dumps(x.get('rows'))[:160]} "
            f"notes={x.get('notes')} {x.get('refusal', '')}"
            for x in lines if x["verdict"] == "wrong" or x.get("notes")]
    text = "\n".join(out) + "\n"
    (args.out / "report.md").write_text(text, encoding="utf-8")
    counts = collections.Counter(x["config"] for x in lines)
    print("\n".join(out[: out.index("## Wrong, and every shown correction")]))
    print(f"lines per configuration: {dict(counts)}")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as page:
            page.write(text[:900000])
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="target80c")
    parser.add_argument("command", choices=["prepare", "plan", "report"])
    parser.add_argument("--set", choices=("t60", "t116"), default="t60")
    parser.add_argument("--company", default="contact")
    parser.add_argument("--out", type=Path, default=Path("work"))
    parser.add_argument("--runs", type=Path)
    args = parser.parse_args(argv)
    return {"prepare": prepare, "plan": plan, "report": report}[args.command](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
