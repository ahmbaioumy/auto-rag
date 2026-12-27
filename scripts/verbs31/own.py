"""The product's own learning with the real model, then the own questions of questions.yaml, AI off and on, each judged against
its own SQL. python own.py --database <name> --out <dir> --model-cache <dir>."""
from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), *(str(ROOT / "scripts" / p) for p in ("bench", "catalog", "corecheck", "wrong05"))]

import yaml  # noqa: E402

import learn  # noqa: E402
import measure  # noqa: E402
import runner  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, required=True)
    parser.add_argument("--apply", type=Path, help="no learning: these learnt names (without verbs), for the BEFORE tree")
    args = parser.parse_args()
    asked = [q for q in yaml.safe_load((HERE / "questions.yaml").read_text(encoding="utf-8"))
             if q["database"] == args.database]
    path = measure.database(args.database, Path("verbs31-db"))
    keys = sqlite3.connect(path)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    bench = runner.Bench(path, {})
    server = None
    records = []
    try:
        server, _adapter, ai = runner._serve(bench, "4b", args.model_cache.resolve())  # noqa: SLF001
        if args.apply:
            items = json.loads((args.apply / f"LAYER-{args.database}.json").read_text(encoding="utf-8"))["items"]
            learn.apply(bench, [{k: v for k, v in i.items() if k not in ("origin", "verbs")} for i in items])
            bench.reload()
        else:
            learn.learn(bench, ai, args.database, out)
        _catalogue, entries = bench.entries()
        print("VERBS " + json.dumps({e["id"]: e.get("verbs") for e in entries if e.get("verbs")}), flush=True)
        for mode, planner in (("off", None), ("on", ai)):
            for number, question in enumerate(asked):
                rows = keys.execute(question["sql"]).fetchall()
                got = runner.ask_one(bench.engine, planner, bench.user, f"{mode}{number}", question["q"])
                record = {"id": question["id"], "ai": mode, "q": question["q"], "key": rows[:4],
                          "verdict": measure.verdict(got, rows), "card": got["card"]["message"],
                          "buttons": got["card"]["choices"],
                          "numbers": [r["text"] or r["message"] for r in got["replies"]]}
                records.append(record)
                print(json.dumps(record, ensure_ascii=False, default=str), flush=True)
    finally:
        if server is not None:
            with contextlib.suppress(Exception):
                server.stop()
        bench.close()
        (out / f"{args.database}.json").write_text(json.dumps(records, ensure_ascii=False, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
