"""B5, way WORDS: today's reader of the engine on the same questions, graded with the grader of the result test.
Usage: run_words.py <database> [--tag t]."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import psutil

import common
import world

sys.path.insert(0, str(common.ROOT / "scripts" / "result"))
import result_test  # noqa: E402  (the grader and the key SQL of the result test, unchanged)

RIGHT = "RIGHT"


def graded(question: dict, rows, answer) -> str:
    refused = answer.message_id is not None
    shown = "\n".join(part for part in (answer.message if refused else answer.text, answer.scope) if part)
    text = answer.message if refused else answer.text
    reply = {"text": text, "card": shown, "card_saved": shown, "card_reloaded": shown, "visible": shown, "saved": shown,
             "reloaded": shown, "refused": refused, "error": False, "kind": "refusal" if refused else "result"}
    return result_test.grade(question, reply, rows)["verdict"]


def verdict_of(question: dict, rows, answer) -> str:
    """The second set has key values the grader cannot read as numbers: a shown value there is checked by hand."""
    try:
        return graded(question, rows, answer)
    except (ValueError, ArithmeticError):
        return "REFUSED" if answer.message_id is not None else "CHECK BY HAND"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("database")
    parser.add_argument("--tag", default="first")
    args = parser.parse_args()
    common.utf8()
    built, engine, _catalogue, confirmed = world.ready(args.database)
    runs = []
    for number, question in enumerate(common.questions(args.database), 1):
        rows = result_test._question_rows(built.db, question)[0]  # noqa: SLF001
        began = time.perf_counter()
        first = engine.answer(question["question"], world.USER, conversation_id=f"q{number}")
        record = {"number": number, "question": question["question"], "seconds": time.perf_counter() - began,
                  "message_id": first.message_id, "shown": (first.message if first.message_id else first.text)[:600],
                  "verdict": verdict_of(question, rows, first), "clicks": []}
        for place in range(min(common.setting("suggestions"), len(first.choices))):
            again = f"q{number}-{place}"
            back = engine.answer(question["question"], world.USER, conversation_id=again)
            if place >= len(back.choices):
                break
            clicked = engine.answer(back.choices[place].value, world.USER, conversation_id=again)
            record["clicks"].append({"choice": back.choices[place].value, "verdict": verdict_of(question, rows, clicked)})
        runs.append(record)
        print(number, record["message_id"], record["verdict"], [c["verdict"] for c in record["clicks"]], flush=True)
    memory = psutil.Process(os.getpid()).memory_info()
    facts = {"way": "words", "model": "today's reader", "database": args.database, "set": args.tag, "confirmed": confirmed,
             "cores": psutil.cpu_count(logical=False), "logical": os.cpu_count(),
             "memory_mb": round(getattr(memory, "peak_wset", memory.rss) / 1048576), "runs": runs}
    built.close()
    out = common.folder("output_folder") / f"words-{args.tag}-{args.database}.json"
    out.write_text(json.dumps(facts, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
