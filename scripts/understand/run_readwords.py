"""Measurement of the word step with the pinned 4B: which entry the model chooses for an unknown word, on invented tables
and sentences. Variants: the instruction (p0 as in the app, p1, p2 without the condition answer), the whole list or a short
one, list order a and b (one call = a; two calls = a and b together). Usage: run_readwords.py <variant>"""
from __future__ import annotations

import json
import re
import statistics
import sys
import time
from pathlib import Path

import httpx

import common
import run_ai

sys.path.insert(0, str(common.ROOT))
from autorag.engine import read_words  # noqa: E402

HERE = Path(__file__).resolve().parent


def build(domain):
    entries = []
    for line in domain["entries"]:
        identifier, role, name = line.split("|")
        table = identifier.split(".")[0]
        entries.append({"id": identifier, "kind": "table" if "." not in identifier else "column", "table": table,
                        "name": name, "role": role, "meaning": ""})
    return entries


def short(question, entries, links, most):
    """The tables the question names and the ones linked to them; all of the list where it names none."""
    said = set(re.findall(r"[a-z]+", question.casefold()))
    named = [e["id"] for e in entries if e["kind"] == "table" and ({e["name"], e["name"] + "s"} & said)]
    if not named:
        return entries
    near = list(named) + [b if a in named else a for a, b in links if a in named or b in named]
    order = sorted(entries, key=lambda e: near.index(e["table"]) if e["table"] in near else len(near))
    return order[:most]


def main():
    variant = sys.argv[1]
    prompt_name, list_name = variant.split("-")
    common.utf8()
    data = json.loads((HERE / "readwords.json").read_text(encoding="utf-8"))
    prompts = {"p0": (common.ROOT / "autorag" / "config" / "prompts" / "read_words.md").read_text(encoding="utf-8").strip(),
               "p1": data["p1"], "p2": data["p2"]}
    spec = common.CFG["models"]["qwen3-4b"]
    out = common.folder("output_folder")
    server = run_ai.start(run_ai.server_exe(), run_ai.model_file("qwen3-4b"), spec["thinking"], out / f"server-{variant}.log")
    results = []
    try:
        base = f"http://{common.setting('host')}:{common.setting('port')}"
        with httpx.Client(base_url=base, trust_env=False, timeout=common.setting("call_timeout_seconds")) as client:
            for order in ("a", "b"):
                for domain in data["domains"]:
                    entries = build(domain)
                    tables = {e["id"]: e["name"] for e in entries if e["kind"] == "table"}
                    for number, (question, word, want, kind) in enumerate(domain["items"]):
                        shown = entries if list_name == "full" else short(question, entries, domain["links"], 8)
                        shown = shown[::-1] if order == "b" else shown
                        lines = [f"{n}. {read_words._line(e, tables)}" for n, e in enumerate(shown, 1)]  # noqa: SLF001
                        special = (["condition"] if prompt_name != "p2" else []) + ["none"]
                        text = {"condition": "a condition or limit on which records count", "none": "none of these"}
                        if prompt_name == "p1":
                            text["condition"] = "only some records: the word keeps some and leaves others out"
                        lines += [f"{len(shown) + n}. {text[s]}" for n, s in enumerate(special, 1)]
                        schema = {"type": "object", "required": ["number"], "additionalProperties": False, "properties": {
                            "number": {"type": "integer", "enum": list(range(1, len(lines) + 1))}}}
                        payload = {"messages": [{"role": "system", "content": prompts[prompt_name] + "\n" + "\n".join(lines)},
                                                {"role": "user", "content": f"Question: {question}\nWord: {word}"}],
                                   "temperature": common.setting("temperature"), "seed": common.setting("seed"),
                                   "max_tokens": 32, "cache_prompt": True, "chat_template_kwargs": {"enable_thinking": False},
                                   "response_format": {"type": "json_schema", "json_schema": {
                                       "name": "query_form", "strict": True, "schema": schema}}}
                        began = time.monotonic()
                        body = client.post("/v1/chat/completions", json=payload).json()
                        seconds = time.monotonic() - began
                        said = json.loads(body["choices"][0]["message"]["content"])["number"]
                        got = shown[said - 1]["id"] if said <= len(shown) else special[said - len(shown) - 1]
                        listed = want in ("condition", "none") or any(e["id"] in want.split("/") for e in shown)
                        results.append({"domain": domain["name"], "n": number, "order": order, "word": word, "kind": kind,
                                        "want": want, "got": got, "right": got in want.split("/"), "listed": listed,
                                        "seconds": round(seconds, 2)})
                        print(variant, order, domain["name"], word, kind, want, got, round(seconds, 1), flush=True)
    finally:
        server.kill()
    (out / f"readwords-{variant}.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    report(variant, results)


def report(variant, results):
    """One call: order a. Two calls: both orders; a condition once is a condition, else the two entries (two buttons)."""
    pairs = {}
    for r in results:
        pairs.setdefault((r["domain"], r["n"]), {})[r["order"]] = r
    for calls in (1, 2):
        table = {}
        for pair in pairs.values():
            a, b = pair["a"], pair["b"]
            said = [a["got"]] if calls == 1 else [a["got"], b["got"]]
            entries = [s for s in said if s not in ("condition", "none")]
            offered = [] if "condition" in said or not entries else list(dict.fromkeys(entries))
            final = "condition" if "condition" in said else "none" if not entries else None
            want = a["want"].split("/")
            first = bool(offered) and offered[0] in want or final in want
            best = any(o in want for o in offered) or final in want
            wrong = bool(offered) and offered[0] not in want  # a wrong first button
            refused_wrongly = not offered and final not in want
            for key in (a["kind"], "all"):
                row = table.setdefault(key, [0, 0, 0, 0, 0])
                for i, v in enumerate((1, first, best, wrong, refused_wrongly)):
                    row[i] += v
        print(f"SUM {variant} calls={calls} kind: items first best wrong_button refused_wrongly")
        for key, row in table.items():
            print(f"SUM {variant} calls={calls} {key}:", *row)
    print(f"SUM {variant} recall={sum(r['listed'] for r in results)}/{len(results)} "
          f"seconds_median={statistics.median(r['seconds'] for r in results)} "
          f"seconds_mean={round(statistics.mean(r['seconds'] for r in results), 2)}")


if __name__ == "__main__":
    main()
