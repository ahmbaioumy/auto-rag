"""B3, way AI: one call per question, the list first (kept in the server's prompt cache), the question last, the answer forced
into a fixed JSON form. Usage: run_ai.py <model> <database> [--questions file]. Writes the raw forms; report.py judges them."""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import time
import zipfile
from pathlib import Path

import httpx
import psutil

import common

TEXTS = common.read(common.HERE / "strings.yaml")


def prompt_of(data: dict, form: int = 1) -> str:
    more = [TEXTS["form2_addition"]] if form == 2 else []
    lines = [TEXTS["form_instructions"], *more, TEXTS["figures_title"]]
    lines += [f"{f['id']} | {f['name']} | {f['table']} | {f['meaning']}" for f in data["figures"]]
    lines += ["", TEXTS["groups_title"]]
    lines += [f"{g['id']} | {g['name']} | {g['table']} | {g['meaning']}" for g in data["groups"]]
    lines += ["", TEXTS["periods_title"]]
    lines += [f"{p['id']} | {p['meaning']}" for p in data["periods"]]
    return "\n".join(lines)


def schema_of(data: dict) -> dict:
    """The form (pattern: a semantic layer query such as Cube's or MetricFlow's: measure, filters, group by, time, limit).
    "none" is allowed as the figure: a list of ids alone would force a choice when nothing fits."""
    groups = [g["id"] for g in data["groups"]]
    years = [0, *range(common.setting("year_first"), common.setting("year_last") + 1)]
    fields = {
        "figure": {"type": "string", "enum": [f["id"] for f in data["figures"]] + [common.NONE]},
        "filters": {"type": "array", "maxItems": common.setting("most_filters"), "items": {
            "type": "object", "properties": {"group": {"type": "string", "enum": groups},
                                             "value": {"type": "string", "maxLength": common.setting("value_length")}},
            "required": ["group", "value"], "additionalProperties": False}},
        "split": {"type": "array", "maxItems": common.setting("most_splits"),
                  "items": {"type": "string", "enum": groups + [p["id"] for p in data["periods"]]}},
        "year": {"type": "integer", "enum": years},
        "month": {"type": "integer", "enum": list(range(13))},
        "top": {"type": "integer", "minimum": 0, "maximum": common.setting("top_most")},
        "words_not_understood": {"type": "array", "maxItems": common.setting("most_unknown"),
                                 "items": {"type": "string", "maxLength": common.setting("value_length")}},
        "sure": {"type": "string", "enum": ["yes", "no"]},
    }
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def server_exe() -> Path:
    llama = common.CFG["llama"]
    data = common.folder("data_folder")
    zipped = common.fetch(llama["zip_url"], data / "llama.zip", llama["zip_sha256"])
    with zipfile.ZipFile(zipped) as archive:
        archive.extractall(data / "llama")
    return next((data / "llama").rglob("llama-server.exe"))


def model_file(name: str) -> Path:
    m = common.CFG["models"][name]
    url = f"https://huggingface.co/{m['repo']}/resolve/{m['revision']}/{m['file']}"
    return common.fetch(url, common.folder("data_folder") / m["file"], m["sha256"])


def start(exe: Path, gguf: Path, thinking: bool, log: Path) -> subprocess.Popen:
    args = [str(exe), "-m", str(gguf), "--host", common.setting("host"), "--port", str(common.setting("port")), "--jinja",
            "-c", str(common.setting("context_tokens")), "-t", str(common.setting("threads")), "--parallel", "1", "--offline"]
    if thinking:
        args += ["--reasoning-budget", str(common.setting("think_tokens"))]
    with log.open("wb") as out:
        server = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT)
    until = time.monotonic() + common.setting("start_timeout_seconds")
    url = f"http://{common.setting('host')}:{common.setting('port')}/health"
    while time.monotonic() < until and server.poll() is None:
        try:
            if httpx.get(url, trust_env=False).status_code == 200:
                return server
        except httpx.HTTPError:
            pass
        time.sleep(common.setting("start_poll_seconds"))
    server.kill()
    raise SystemExit("model server did not start:\n" + log.read_text(errors="replace")[-4000:])


def ask(client: httpx.Client, system: str, question: str, schema: dict, think: str, cache: bool) -> dict:
    tokens = common.setting("answer_tokens") + (common.setting("think_tokens") if think == "short" else 0)
    payload = {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}],
        "temperature": common.setting("temperature"), "seed": common.setting("seed"), "max_tokens": tokens,
        "cache_prompt": cache,
        "response_format": {"type": "json_schema", "json_schema": {"name": "query_form", "strict": True, "schema": schema}},
    }
    if think != "none":
        payload["chat_template_kwargs"] = {"enable_thinking": think == "short"}
    began = time.monotonic()
    try:
        response = client.post("/v1/chat/completions", json=payload)
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as error:
        return {"form": None, "raw": f"{type(error).__name__}: {error}", "seconds": time.monotonic() - began}
    message = body["choices"][0]["message"]
    timings = body.get("timings", {})
    record = {"seconds": round(time.monotonic() - began, 3), "prompt_seconds": round(timings.get("prompt_ms", 0) / 1000, 3),
              "prompt_tokens_read": timings.get("prompt_n"), "prompt_tokens": body.get("usage", {}).get("prompt_tokens"),
              "thought_chars": len(message.get("reasoning_content") or ""), "raw": message.get("content") or "", "form": None}
    try:
        form = json.loads(record["raw"])
        if isinstance(form, dict) and set(schema["required"]) <= set(form):
            record["form"] = form
    except ValueError:
        pass
    return record


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("database")
    parser.add_argument("--tag", default="first")
    parser.add_argument("--form", type=int, default=1)
    args = parser.parse_args()
    common.utf8()
    spec = common.CFG["models"][args.model]
    data = json.loads((common.HERE / "lists" / f"{args.database}.json").read_text(encoding="utf-8"))
    system, schema = prompt_of(data, args.form), schema_of(data)
    out = common.folder("output_folder")
    server = start(server_exe(), model_file(args.model), spec["thinking"], out / f"server-{args.model}-{args.database}.log")
    process = psutil.Process(server.pid)
    base = f"http://{common.setting('host')}:{common.setting('port')}"
    asked = common.questions(args.database)
    facts = {"way": "ai", "model": args.model, "database": args.database, "set": args.tag, "licence": spec["licence"],
             "file": spec["file"], "sha256": spec["sha256"], "cpu": platform.processor(),
             "cores": psutil.cpu_count(logical=False), "logical": os.cpu_count(), "threads": common.setting("threads")}
    runs, cold = [], []
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=common.setting("call_timeout_seconds")) as client:
            for think in (("off", "short") if spec["thinking"] else ("none",)):
                for number, question in enumerate(asked, 1):
                    record = ask(client, system, question["question"], schema, think, True)
                    runs.append({"number": number, "think": think, "question": question["question"], **record})
                    print(think, number, record["seconds"], record["raw"][:300], flush=True)
                    (out / f"ai-{args.tag}-{args.model}-{args.database}.json").write_text(
                        json.dumps({**facts, "runs": runs, "cold": cold}, indent=1), encoding="utf-8")
                for question in asked[: common.setting("cold_calls")]:
                    record = ask(client, system, question["question"], schema, think, False)
                    cold.append({"think": think, "seconds": record["seconds"], "prompt_seconds": record.get("prompt_seconds")})
        memory = process.memory_info()
        facts["memory_mb"] = round(getattr(memory, "peak_wset", memory.rss) / 1048576)
    finally:
        server.kill()
    (out / f"ai-{args.tag}-{args.model}-{args.database}.json").write_text(
        json.dumps({**facts, "runs": runs, "cold": cold}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
