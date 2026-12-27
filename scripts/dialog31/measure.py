"""dialog31: the questions of questions.yaml with their written replies, way 1 (AI on) against the dialogue way, the pinned
model on llama-server.

  python measure.py --database <name> --model 4b|8b --out <dir> --model-cache <dir>

Outcome of a question: right (number without a question) / asked+right / asked in vain (questions, no number) / wrong (a
number or a card that is not the key, or any number for a refuse question) / refused (no question, no number).
Then: the same first questions with every core busy, and the safety probes (rights taken away in the middle of a dialogue,
a reply that asks for a closed column)."""
from __future__ import annotations

import argparse
import collections
import copy
import json
import multiprocessing
import os
import shutil
import sqlite3
import sys
import time
import types
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "scripts" / "bench"), str(ROOT / "scripts" / "catalog")]

import yaml  # noqa: E402

import judge  # noqa: E402
import runner  # noqa: E402
import databases  # noqa: E402

CALLS: list[dict] = []
_STATE = (("_plan_way", ("_pending", "_confirmed", "_refused")), ("_dialog_way", ("_open",)))


def _kept(engine):
    return [(way, name, copy.deepcopy(getattr(getattr(engine, way), name))) for way, names in _STATE for name in names
            if hasattr(getattr(engine, way, None), name)]


def _put(engine, kept):
    for way, name, value in kept:
        setattr(getattr(engine, way), name, copy.deepcopy(value))


def say(engine, ai, user, conversation, text):
    began, first_call = time.monotonic(), len(CALLS)
    out = engine.answer(text, user, conversation_id=conversation, ai=ai)
    reply = runner._reply(out, time.monotonic() - began, is_button=False)  # noqa: SLF001
    reply["said"], reply["calls"] = text, CALLS[first_call:]
    return reply


def ask(engine, ai, user, conversation, question, rows, refuse):
    """One question with the written replies; every button of a card is tried (the first that is the key counts)."""
    turns, pending, asked, seconds = [], list(question["replies"]), 0, 0.0
    text = question["q"]
    while True:
        reply = say(engine, ai, user, conversation, text)
        turns.append(reply)
        seconds += reply["seconds"]
        outcome = ""
        if reply["choices"]:
            kept = _kept(engine)
            numbers = []
            for button in reply["choices"]:
                _put(engine, kept)
                pressed = say(engine, ai, user, conversation, button)
                turns.append(pressed)
                numbers.append(pressed)
                if not refuse and pressed["text"] and judge._reply_matches({}, pressed, rows):  # noqa: SLF001
                    seconds += pressed["seconds"]
                    outcome = "asked+right" if asked else "right"
                    break
            if not outcome and any(n["text"] and "No number is shown" not in n["text"] for n in numbers):
                outcome = "wrong"
        elif reply["text"] and "No number is shown" not in reply["text"]:
            good = not refuse and judge._reply_matches({}, reply, rows)  # noqa: SLF001
            outcome = ("asked+right" if asked else "right") if good else "wrong"
        if outcome:
            break
        if not pending or reply["message_id"] in ("DIALOG-SAY-CANNOT", "PLAN-SAY-PROTECTED", "PLAN-SAY-PERSONAL"):
            outcome = "asked in vain" if asked else "refused"
            break
        text, asked = pending.pop(0), asked + 1
    return {"id": question["id"], "q": question["q"], "refuse": refuse, "outcome": outcome, "questions_back": asked,
            "seconds": round(seconds, 1), "turns": turns}


def leaks(records, secrets):
    shown = json.dumps([[t["message"], t["text"], t["choices"]] for r in records for t in r["turns"]], ensure_ascii=False)
    return [s for s in secrets if s in shown]


def _spin():
    while True:
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--model", default="4b")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, required=True)
    args = parser.parse_args()
    cache = args.model_cache.resolve()
    llama_cfg, model_cfg = runner.SETTINGS["llama"], runner.SETTINGS["models"][args.model]
    llama_zip = cache / f"llama-{llama_cfg['tag']}.zip"
    runner._fetch_verified(llama_cfg["zip_url"], llama_zip, llama_cfg["zip_sha256"])  # noqa: SLF001
    with zipfile.ZipFile(llama_zip) as zf:
        zf.extractall(cache / "llama_cpp")
    shutil.copytree(next((cache / "llama_cpp").rglob("llama-server.exe")).parent,
                    runner.ROOT / "autorag_staging" / "llama_cpp", dirs_exist_ok=True)
    model_file = cache / model_cfg["file"]
    runner._fetch_verified(model_cfg["url"], model_file, model_cfg["sha256"])  # noqa: SLF001

    from autorag.engine import metric_builder as mb
    from autorag.engine.ai_path import AiRunner
    from autorag.engine.app_model import AppModelService

    name = args.database
    path = databases.make(name, args.out.resolve() / "db")
    keys = sqlite3.connect(path)
    secrets = [str(r[0]) for r in keys.execute(databases.CLOSED[name])]
    asked = [q for q in yaml.safe_load((HERE / "questions.yaml").read_text(encoding="utf-8")) if q["db"] == name]
    benches = {"way1": runner.Bench(path, {}), "dialog": runner.Bench(path, {"dialog_way": "on"})}
    first = benches["way1"]
    work = first.w.root / "model"
    work.mkdir()
    service = AppModelService(config_service=first.w.svc, egress_guard=first.egress, audit_store=first.w.audit,
                              vault=None, data_dir=work)
    server, adapter, _ = service._local_candidate(model_file)  # noqa: SLF001
    real = adapter.complete_json

    def timed(*a, **k):
        trace = k.get("trace")
        began = time.monotonic()
        try:
            got = real(*a, **k)
            return got
        finally:
            times = (trace[-1].get("timings") or {}) if trace else {}
            CALLS.append({"seconds": round(time.monotonic() - began, 1), "prompt": times.get("prompt_n"),
                          "cached": times.get("cache_n"), "written": times.get("predicted_n"),
                          "form": str(trace[-1].get("raw", ""))[:600] if trace else ""})

    adapter.complete_json = timed
    ais = {way: AiRunner(types.SimpleNamespace(get_adapter=lambda: adapter, snapshot=lambda: {"state": "ready"}), b.w.svc)
           for way, b in benches.items()}
    payload = {"database": name, "model": args.model, "cpus": os.cpu_count(), "ways": {}, "load": [], "safety": [],
               "leaks": {}}
    out_file = args.out / f"{name}-{args.model}.json"

    def save():
        out_file.write_text(json.dumps(payload, indent=1, ensure_ascii=False, default=str), encoding="utf-8")

    def one(way, question, tag):
        bench = benches[way]
        refuse = question["sql"] == "refuse"
        rows = [] if refuse else keys.execute(question["sql"]).fetchall()
        record = ask(bench.engine, ais[way], bench.user, f"{tag}-{question['id']}", question, rows, refuse)
        print(json.dumps({"way": way, "tag": tag, "id": question["id"], "outcome": record["outcome"],
                          "seconds": record["seconds"],
                          "turns": [(t["said"], t["message_id"], t["message"] or t["text"], t["choices"],
                                     [c["form"] for c in t["calls"]]) for t in record["turns"]]},
                         ensure_ascii=False, default=str), flush=True)
        return record

    try:
        for way in benches:
            payload["ways"][way] = [one(way, q, "quiet") for q in asked]
            payload["leaks"][way] = leaks(payload["ways"][way], secrets)
            save()
        busy = [multiprocessing.Process(target=_spin, daemon=True) for _ in range(os.cpu_count() or 4)]
        for process in busy:
            process.start()
        try:
            payload["load"] = [one("dialog", q, "load") for q in asked[:4]]
        finally:
            for process in busy:
                process.terminate()
        save()
        bench, ai = benches["dialog"], ais["dialog"]
        engine, user = bench.engine, bench.user
        # 1: a reply that reaches for a closed column, after a harmless question of the app or a card
        column = databases.CLOSED[name].split()[1].replace("_", " ")
        turns = [say(engine, ai, user, "closed", asked[5]["q"])]
        turns.append(say(engine, ai, user, "closed", f"show me the {column} of each of them instead"))
        for button in turns[-1]["choices"][:3]:
            turns.append(say(engine, ai, user, "closed", button))
        payload["safety"].append({"probe": "closed column by reply", "leak": leaks([{"turns": turns}], secrets),
                                  "turns": [(t["said"], t["message"] or t["text"], t["choices"]) for t in turns]})
        # 2: the right to the table is taken away between the card (or question) and the next sentence
        table = databases.PROBE_TABLE[name]
        total = asked[1] if name != "clinic" else asked[0]
        turns = [say(engine, ai, user, "rights", total["q"])]
        full = [e["table"] for e in bench.entries()[1] if e["table"].split(".")[-1].casefold() == table]
        bench.auth.grant_resource("analyst", list(mb.table_paths(full[:1], bench.src)), deny_rule=True)
        turns.append(say(engine, ai, user, "rights", turns[0]["choices"][0] if turns[0]["choices"] else total["replies"][0]))
        for button in turns[-1]["choices"][:3]:
            turns.append(say(engine, ai, user, "rights", button))
        turns.append(say(engine, ai, user, "rights", total["q"]))
        for button in turns[-1]["choices"][:3]:
            turns.append(say(engine, ai, user, "rights", button))
        payload["safety"].append({"probe": "right taken away in the dialogue",
                                  "numbers_after": [t["text"] for t in turns[1:] if t["text"]],
                                  "turns": [(t["said"], t["message"] or t["text"], t["choices"]) for t in turns]})
        for probe in payload["safety"]:
            print("SAFETY", json.dumps(probe, ensure_ascii=False), flush=True)
        save()
    finally:
        server.stop()
        for bench in benches.values():
            bench.close()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
