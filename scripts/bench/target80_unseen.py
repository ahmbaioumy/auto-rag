"""target80r stage 3: the frozen runner and scorer of target80_two on the sealed set `unseen40` (two invented
businesses, another author). Opened after the freeze c6383cf8. Only a loader: no menu, text or scorer is changed here.
The files of target80_unseen_data are the delivered ones (SEAL.txt). `report` writes the frozen scorer's table and,
beside it, the same with the PM's rulings (PM-RULINGS.txt, written before any AI answered).

  python target80_unseen.py check                      every key through the calculator and the scorer, no AI
  python target80_unseen.py run --arm T30 --part 1..4
  python target80_unseen.py report --runs DIR --out DIR
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "target80_unseen_data"
sys.path[:0] = [str(HERE), str(DATA)]

import target80_two as W  # noqa: E402

M, T = W.M, W.T
NAMES = ("mobile", "food")
DUE = {"number": "number", "correction": "correction", "ask": "none", "missing": "none"}
EITHER_ORDER = (("mobile", "q11"), ("mobile", "q17"), ("food", "q11"), ("food", "q18"))  # ruling 2
SECOND_READING = {("food", "q14"): "branch_name"}  # ruling 1: one total, or the same figure for each branch


def asked() -> dict:
    return json.loads((DATA / "questions.json").read_text(encoding="utf-8"))


def all_questions(which: str) -> list[dict]:
    out = []
    for name, rows in asked().items():
        out += [{"id": q["id"], "set": name, "company": name,
                 "turns": [t["text"] for t in T.turns_for(rows, at, "continuous")]} for at, q in enumerate(rows)]
    return out


def database_of(name: str, folder: Path) -> Path:
    import truth  # builds the two databases from their fixed seeds

    folder.mkdir(parents=True, exist_ok=True)
    path = (folder / f"{name}.sqlite").resolve()
    shutil.copy(truth.PATHS[name], path)
    return path


def keys_of(work: Path) -> dict:
    import truth

    today = M.config()["today"]
    keys = json.loads((DATA / "keys.json").read_text(encoding="utf-8"))
    out = {}
    for name in NAMES:
        scorer = M.S.Scorer(DATA / f"{name}.json", database_of(name, work), today)
        for q in asked()[name]:
            key = keys[name].get(q["id"])
            got = scorer.truth(key, [truth.rows_of(name, leg) for leg in key["legs"]] if key else [])
            column = SECOND_READING.get((name, q["id"]))
            if column:
                legs = [{**leg, "split": [column]} for leg in key["legs"]]
                got["alt"] = scorer.truth({**key, "legs": legs}, [truth.rows_of(name, leg) for leg in legs])
            got["either_order"] = (name, q["id"]) in EITHER_ORDER
            out[name, q["id"]] = (scorer, got, DUE[q["due"]], q["due"], key)
    return out


FROZEN = W.judged


def ruled_judged(c, scorer, reading, truth, due):
    """The frozen judgement after rulings 1 and 2."""
    if truth.get("either_order"):
        reading = copy.deepcopy(dict(reading))
        for part in reading["choice"].get("parts") or []:
            if part["t"] == "compare":
                part["op"] = "values"
    got = FROZEN(c, scorer, reading, truth, due)
    if got[0] not in W.GOOD and "alt" in truth:
        other = FROZEN(c, scorer, reading, truth["alt"], due)
        return other if other[0] in W.GOOD else got
    return got


def ruled(lines: list[dict]) -> list[dict]:
    """Ruling 4: where no number is due, buttons without numbers are asked back."""
    return [{**x, "kind": "at_once", "cause": "rightly no number", "buttons": True}
            if x["due"] == "none" and x["click"] and x["kind"] in ("click_none", "one_click") else x for x in lines]


def report(runs_folder: Path, out: Path) -> str:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(runs_folder.rglob("run-*.json"))]
    frozen = W.scored(runs, out / "work")
    W.judged = ruled_judged
    try:
        with_rulings = ruled(W.scored(runs, out / "work"))
    finally:
        W.judged = FROZEN
    asked_back = [f"{x['arm']} {x['set']} {x['id']}" for x in with_rulings if x.get("buttons")]
    T.save(out / "scored.json", with_rulings)
    T.save(out / "scored-frozen.json", frozen)
    page = ("# unseen40 with the PM's rulings\n\n" + W.tables(with_rulings)
            + f"\nAsked back with buttons (ruling 4, counted right at once): {', '.join(asked_back) or 'none'}\n"
            + "\n# unseen40 by the frozen scorer alone\n\n" + W.tables(frozen))
    (out / "report.md").write_text(page, encoding="utf-8")
    return page


def check(work: Path) -> int:
    fix, bad = W.R.parsed(M.config("jobs.json")["repairs"]), 0
    bench = W.Bench(work / "layer", fix)
    for (name, qid), (scorer, truth, due, _, key) in keys_of(work).items():
        if key is None:
            continue
        c = bench(name)
        choice = T.choice_of_key(key, "x")
        reading = {"choice": choice, "result": T.calculate(c, choice, M.config()["today"], fix)}
        got = W.judged(c, scorer, reading, truth, due)
        if got[0] not in W.GOOD and due != "correction":
            bad += 1
            print("NOTKEY", name, qid, got, str(reading["result"])[:300])
    print(f"CHECK: {len(all_questions('unseen'))} questions, {bad} keys not scored right")
    return 1 if bad else 0


def load() -> None:
    W.all_questions, T.figures_of = all_questions, lambda name: DATA / f"{name}.json"
    M.database_of, M.keys_of = database_of, keys_of


def main(argv: list[str]) -> int:
    load()
    if argv[0] == "check":
        return check(Path(argv[1] if len(argv) > 1 else "work"))
    if argv[0] == "report":
        given = dict(zip(argv[1::2], argv[2::2]))
        print(report(Path(given["--runs"]), Path(given["--out"])), flush=True)
        return 0
    return W.main([*argv, "--set", "unseen"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
