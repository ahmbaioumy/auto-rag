"""target80c part 0b: the sixty questions of target80b, arm A4, continuous order, with gpt-6-astra in place of the
local model. Only the AI is exchanged: target80_second asks, checks, calculates and verifies as on the bench, gpttest
supplies the codex call (its own usage gate keeps 20% free).

  python target80c_gpt.py run     asks what is not saved yet
  python target80c_gpt.py report  the table of the saved records
"""
from __future__ import annotations

import concurrent.futures as futures
import json
import statistics
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import gpttest as G  # noqa: E402
import target80_probe as P  # noqa: E402
import target80_second as T  # noqa: E402
import target80_second_score as S  # noqa: E402

G.TODAY = json.loads(T.text_of("settings.json"))["today"]  # the bench day, not gpttest's
OUT = HERE.parents[3] / "PROJECT_HQ" / "WORK_ORDERS" \
    / "run-core" / "target80c"


def run() -> int:
    todo = []
    for name in T.COMPANIES:
        database = P.make_database(name, G.WORK / "same-set")
        c = T.company(T.figures_of(name), database)
        questions = T.marked(name)
        todo += [(name, c, questions, at) for at, q in enumerate(questions)
                 if not (OUT / "gpt-records" / f"{q['id']}.json").exists()]
    G.catalog_file()
    stopped: list[str] = []

    def one(item: tuple) -> None:
        name, c, questions, at = item
        qid = questions[at]["id"]
        if stopped:
            return
        server = G.Codex(OUT / "gpt-replies")
        spent: list[float] = []
        post = server.post

        def timed(path: str, body: dict) -> dict:
            got = post(path, body)
            spent.extend([got["gpt_seconds"]] if "gpt_seconds" in got else [])
            return got

        server.post = timed
        record = {"id": qid, "company": name, "question": questions[at]["question"]}
        try:
            arm = T.Asker(server, c, T.turns_for(questions, at, "continuous"), 0).arms(["A4"])["A4"]
            record.update({k: arm.get(k) for k in ("choice", "result", "checks", "verify", "repaired")},
                          calls=len(arm["calls"]))
        except G.Blocked as why:
            stopped.append(str(why))
            print(f"BLOCKED at {qid}: {why}", flush=True)
            return
        except Exception as error:  # noqa: BLE001 - a crash is a result of the question
            traceback.print_exc()
            record["crash"] = f"{type(error).__name__}: {error}"[:300]
        record["seconds"] = round(sum(spent), 1)
        T.save(OUT / "gpt-records" / f"{qid}.json", record)
        print(f"DONE {qid} {record['seconds']}s {(record.get('result') or {}).get('refusal', '')}", flush=True)

    with futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, todo))
    print(f"asked now {len(todo)}, stopped: {stopped[:1]}; usage {G.usage_now()}")
    return 3 if stopped else 0


def report() -> int:
    today = G.TODAY
    lines = []
    for name in T.COMPANIES:
        database = P.make_database(name, G.WORK / "same-set")
        scorer = S.Scorer(T.figures_of(name), database, today)
        want = T.truths(name, database, scorer)
        for q in T.marked(name):
            path = OUT / "gpt-records" / f"{q['id']}.json"
            if not path.exists():
                continue
            r = json.loads(path.read_text(encoding="utf-8"))
            verdict = "no_number" if "crash" in r else S.score(scorer, r["choice"], r["result"], want[q["id"]])
            lines.append({**r, "verdict": verdict, "due": want[q["id"]]["status"]})
    T.save(OUT / "gpt-scored.json", lines)
    cells = []
    for name, size in (("contact", 20), ("repairs", 40)):
        mine = [x for x in lines if x["company"] == name]
        c = T.count(mine)
        cells.append(f"{c['right']}/{c['wrong']}/{c['no_number']} of {len(mine)} (set {size})")
    seconds = [x["seconds"] for x in lines] or [0]
    out = ["# target80c 0b: gpt-6-astra (medium) on the sixty questions of target80b, arm A4, continuous", "",
           "| model | order | arm | contact r/w/n | repairs r/w/n | median s | slowest s |", "|---|---|---|---|---|---|---|",
           f"| gpt-6-astra | continuous | A4 | {cells[0]} | {cells[1]} | {statistics.median(seconds)} | {max(seconds)} |",
           "", "## Wrong and without a number"]
    out += [f"- {x['id']} (due {x['due']}) **{x['verdict']}**: {x['question']} -> "
            f"{json.dumps(x.get('choice'), ensure_ascii=False)} {(x.get('result') or {}).get('refusal', x.get('crash', ''))}"
            for x in lines if x["verdict"] == "wrong" or (x["verdict"] == "no_number" and x["due"] == "answer")]
    (OUT / "GPT-SAME-SET.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit({"run": run, "report": report}[sys.argv[1]]())
