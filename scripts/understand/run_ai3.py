"""Form 3: one call per question, the catalogue first (prompt cache), the question last, the reply forced into the plan form.
Two wordings of the instruction (A: the app's prompt file, B: wording_b.md). Usage: run_ai3.py <model> <database>
[--wording a|b] [--threads n] [--questions n]."""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys

import httpx
import psutil

import common
import run_ai

sys.path.insert(0, str(common.ROOT))
from autorag.engine import question_plan as qp  # noqa: E402

WORDINGS = {"a": common.ROOT / "autorag" / "config" / "prompts" / "question_plan.md", "b": common.HERE / "wording_b.md"}
LIMITS = ("year_first", "year_last", "most_filters", "most_splits", "most_unknown", "value_length", "top_most")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("database")
    parser.add_argument("--wording", default="a", choices=sorted(WORDINGS))
    parser.add_argument("--threads", type=int, default=0)
    parser.add_argument("--questions", type=int, default=0)
    args = parser.parse_args()
    common.utf8()
    if args.threads:
        common.CFG["settings"]["threads"]["default"] = args.threads
    spec = common.CFG["models"][args.model]
    entries = json.loads((common.HERE / "lists3" / f"{args.database}.json").read_text(encoding="utf-8"))["entries"]
    system = WORDINGS[args.wording].read_text(encoding="utf-8") + "\n" + qp.list_text(entries)
    schema = qp.schema(entries, {name: common.setting(name) for name in LIMITS})
    out = common.folder("output_folder")
    tag = f"form3{args.wording}" + (f"t{args.threads}" if args.threads else "")
    target = out / f"ai3-{tag}-{args.model}-{args.database}.json"
    server = run_ai.start(run_ai.server_exe(), run_ai.model_file(args.model), spec["thinking"],
                          out / f"server-{tag}-{args.model}-{args.database}.log")
    process = psutil.Process(server.pid)
    asked = common.questions(args.database)
    asked = asked[: args.questions or len(asked)]
    facts = {"way": "ai3", "model": args.model, "database": args.database, "set": tag, "wording": args.wording,
             "licence": spec["licence"], "file": spec["file"], "sha256": spec["sha256"], "cpu": platform.processor(),
             "cores": psutil.cpu_count(logical=False), "logical": os.cpu_count(), "threads": common.setting("threads")}
    runs: list = []

    def save() -> None:
        target.write_text(json.dumps({**facts, "runs": runs}, indent=1), encoding="utf-8")

    try:
        base = f"http://{common.setting('host')}:{common.setting('port')}"
        with httpx.Client(base_url=base, trust_env=False, timeout=common.setting("call_timeout_seconds")) as client:
            for think in (("off", "short") if spec["thinking"] else ("none",)):
                for number, question in enumerate(asked, 1):
                    record = run_ai.ask(client, system, question["question"], schema, think, True)
                    runs.append({"number": number, "think": think, "question": question["question"], **record})
                    print(think, number, record["seconds"], record["raw"][:300], flush=True)
                    save()
        memory = process.memory_info()
        facts["memory_mb"] = round(getattr(memory, "peak_wset", memory.rss) / 1048576)
    finally:
        server.kill()
    save()


if __name__ == "__main__":
    main()
