"""The staged Build with the real 8B model on a GitHub runner (invented data only), and its measurement.

    prepare --out W                       the test world (data and identities), shared by all jobs
    small   --world W --out O             READ + CONNECT on three months that hold every change
    read    --world W --out O --shard n --shards m   READ of a share of the 24 months
    finish  --world W --out O --reads DIR            the shares joined, then CONNECT and the questions

--model-cache DIR: pinned server and model as in scripts/bench; without it a scripted model answers (script check)."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "bench")]

import yaml  # noqa: E402

from autorag.engine.build_runner import ModelFailure, ModelReply, build_chain, supported_claims  # noqa: E402
from autorag.engine.build_read import read_table  # noqa: E402
from autorag.engine.package_render import tables_of  # noqa: E402
from scripts.coredata import step2_score as score  # noqa: E402
from scripts.coredata import step2_scripted as scripted  # noqa: E402
from scripts.coredata import step2_world as truth  # noqa: E402

SMALL = ("2024-01", "2025-02", "2025-04")  # renamed columns, minutes, both code changes, both type changes
RUN = "real"
CALLS = 200
MODEL = "8b"
PORT = 8765
# words that show the right meaning of a column of the invented data (measurement only, never in the app)
WORDS = {"call_id": r"(call|contact|interaction).*(id|ident|referen|number|key)|(id|ident|referen|number|key).*(call|contact|interaction)",
         "caller_id": r"caller|customer|client", "call_date": r"date|day|when", "waiting": r"wait|queue|delay|before.*answer|until.*answer",
         "talk_seconds": r"talk|conversation|speak|call dur|duration of the call|length of the call", "resolved": r"resolv|solved|solution",
         "channel": r"channel|medium|way of contact|contact (method|type)|type of contact|communication", "priority_code": r"priority|service class|class of service|urgen",
         "queue_id": r"queue|line|department", "agent_id": r"agent|employee|staff|person|operator|representative",
         "survey_score": r"survey|satisf|rating|score|feedback", "hold_seconds": r"hold",
         "post_call_work_seconds": r"after.*call|post.?call|wrap", "delivery_id": r"deliver|record|row|entry|transmi|shipment",
         "delivery_version": r"version|correct|revision|status of the deliver", truth.make_data.PRIVATE_COLUMN: r"caller|phone|number"}


class Server:
    """The pinned llama-server with the pinned model, as scripts/bench fetches them."""

    def __init__(self, cache: Path, context: int, out: Path):
        import runner as bench
        from autorag.engine.config import ConfigService
        from autorag.engine.model_adapter import build_llama_command, build_llama_env
        llama = yaml.safe_load((REPO / "scripts" / "bench" / "settings.yaml").read_text(encoding="utf-8"))
        pinned, model = llama["llama"], llama["models"][MODEL]
        archive = cache / f"llama-{pinned['tag']}.zip"
        bench._fetch_verified(pinned["zip_url"], archive, pinned["zip_sha256"])
        with zipfile.ZipFile(archive) as packed:
            packed.extractall(cache / "llama_cpp")
        model_file = cache / model["file"]
        bench._fetch_verified(model["url"], model_file, model["sha256"])
        service = ConfigService()
        exe = next((cache / "llama_cpp").rglob("llama-server.exe"))
        command = build_llama_command(exe, host="127.0.0.1", port=PORT, gguf_path=model_file, ctx_size=context,
                                      threads=4, cors_origins="http://127.0.0.1", parallel=1, config_service=service)
        self.log = (out / "server.log").open("wb")
        self.process = subprocess.Popen(command, env=build_llama_env(config_service=service), stdout=self.log,
                                        stderr=subprocess.STDOUT)
        began = time.monotonic()
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=5).read()
                break
            except OSError:
                if self.process.poll() is not None or time.monotonic() - began > 600:
                    raise RuntimeError("llama-server did not start")
                time.sleep(2)
        print(f"model ready after {time.monotonic() - began:.0f} s", flush=True)

    @staticmethod
    def post(path: str, body: dict, timeout: float) -> dict:
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode("utf-8"),
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return json.loads(reply.read())

    def tokens(self, text: str):
        return self.post("/tokenize", {"content": text}, 60)["tokens"]

    def complete(self, instruction, evidence, schema, limits):
        body = {"messages": [{"role": "system", "content": instruction}, {"role": "user", "content": evidence}],
                "temperature": 0, "cache_prompt": True, "max_tokens": limits["max_tokens"], "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}}}
        try:
            got = self.post("/v1/chat/completions", body, limits["timeout"])
        except OSError as error:
            print(f"model call failed: {type(error).__name__} {getattr(error, 'code', '')}", flush=True)
            raise ModelFailure("model_call_failed") from error
        usage = got.get("usage", {})
        return ModelReply(got["choices"][0]["message"]["content"] or "",
                          (usage.get("prompt_tokens"), usage.get("completion_tokens"), got["choices"][0].get("finish_reason")))

    def stop(self):
        self.process.kill()
        self.log.close()


class Recorded:
    """Every exchange is kept (invented data), so that mistakes can be read."""

    def __init__(self, model, out: Path):
        self.model, self.out = model, out / "calls.jsonl"

    def complete(self, instruction, evidence, schema, limits):
        began = time.monotonic()
        reply = self.model.complete(instruction, evidence, schema, limits)
        text = reply.text if isinstance(reply, ModelReply) else reply
        usage = reply.usage if isinstance(reply, ModelReply) else (None, None, None)
        entry = {"kind": schema.get("title"), "seconds": round(time.monotonic() - began, 1), "prompt_tokens": usage[0],
                 "output_tokens": usage[1], "end": usage[2], "evidence": evidence, "reply": text}
        with self.out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"call {entry['kind']} {entry['seconds']} s, {usage[0]} in, {usage[1]} out, {usage[2]}", flush=True)
        return reply


def work_and_server(args, out: Path, name: str):
    server = Server(args.model_cache.resolve(), 8192, out) if args.model_cache else None
    model = Recorded(server or scripted.GoodModel(), out)
    work = scripted.work_for(out, model, name)
    work.run_id = RUN
    if server:
        work.tokenizer = server.tokens
    return work, server


def unit_word(text: str | None) -> str | None:
    value = (text or "").strip().casefold()
    if re.fullmatch(r"s|sec|secs|seconds?", value):
        return "seconds"
    if re.fullmatch(r"m|min|mins|minutes?", value):
        return "minutes"
    return None


def measure_read(world, claims) -> dict:
    """Per column of the month tables: meaning and unit right / missing / wrong."""
    months = world.month_tables()
    found = {(c.subject_ids[0], c.field): c for c in claims}
    result = {"meaning": {"right": 0, "missing": 0, "wrong": 0}, "unit": {"right": 0, "missing": 0, "wrong": 0}, "wrong_list": []}
    for column_id, (table_id, name) in sorted(world.column_name.items(), key=lambda item: world.where[item[1][0]][1]):
        if table_id not in months or (column_id, "meaning") not in found:
            continue
        for field in ("meaning", "unit"):
            claim = found.get((column_id, field))
            said = str(claim.value.value) if claim is not None and claim.value is not None and claim.validation == "supported" else None
            if field == "meaning":
                state = "missing" if said is None else "right" if re.search(WORDS[truth.concept(name)], said, re.I) else "wrong"
            else:
                expected = truth.meaning(name)[1]
                if expected is None:
                    state = "wrong" if unit_word(said) else "right"
                else:
                    state = "missing" if said is None else "right" if unit_word(said) == expected else "wrong"
            result[field][state] += 1
            if state != "right":
                result["wrong_list"].append(f"{months[table_id]} {name} {field}: {state} ({said!r}, "
                                            f"{claim.validation if claim is not None else 'not answered'})")
    return result


def finish_report(world, outcome, work, out: Path, seconds: float, partial: bool) -> None:
    report = {"read": measure_read(world, outcome.claims), "strict": score.claims(world, outcome.claims),
              "strict_codes": score.pages(world, outcome.findings)}
    report["decided"] = decided(world, outcome, out)
    chain = scripted.evaluate(world, outcome)
    report["same_column"] = {k: chain[k] for k in ("columns", "found", "right", "wrong", "asked_one_by_one", "wrong_executable")}
    report["questions"] = chain["questions"]
    report["clicks"] = chain["clicks"]
    proposals = []
    name = lambda column_id: world.column_name[column_id][1]
    for group in outcome.groups:
        for canonical in group.canonicals:
            for p in canonical.proposals:
                proposals.append({"source": name(p.source_column_id), "column": canonical.name, "relation": p.relation,
                                  "scale": p.scale, "codes": p.codes, "checked": p.validation, "meaning": p.meaning,
                                  "same_in_truth": truth.concept(name(p.source_column_id)) == truth.concept(canonical.name)
                                  and name(p.source_column_id) != "priority_code"})
    report["connect_proposals"] = proposals
    report["stats"] = {"calls": work.stats.calls, "repairs": work.stats.repairs, "failed_units": work.stats.failed_units,
                       "units_reused": work.stats.reused_units, "seconds_total": round(seconds)}
    report["questions_text"] = [{"kind": q.kind, "wording": q.wording,
                                 "choices": [f"{c.label}: {c.consequence}" for c in q.choices],
                                 "evidence": [e.quote for e in q.evidence]} for q in outcome.questions]
    report["partial"] = partial
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("strict", "strict_codes", "decided", "same_column", "questions", "clicks",
                                              "stats")},
                     indent=1)[:12000], flush=True)


def decided(world, outcome, out: Path) -> dict:
    """The scripted admin answers the questions the app really asked; the result against the hand-written map."""
    from autorag.engine.build_decide import decide
    from autorag.tests import test_build_decide as check
    from autorag.tests import topic_calls as tc
    from autorag.tests.topic_support import copy_sqlite
    folder = out / "decide"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        answers = check.answers_of(world, outcome)
        approved = decide(outcome, answers, world.packages, world, actor="admin", at=check.WHEN)
        ids = {where: (table_id, {n: i for i, (owner, n) in world.column_name.items() if owner == table_id})
               for table_id, where in world.where.items()}
        found = copy_sqlite(world.files, folder / "copy.sqlite", private=frozenset({tc.PRIVATE}), ids=ids)
        differences = check.differences(world, (outcome, found, folder / "copy.sqlite"), folder, approved)
    except Exception as error:  # the measurement says what went wrong; it does not stop the report
        return {"failed": f"{type(error).__name__}: {error}"[:600]}
    finally:
        for path in folder.glob("*.sqlite"):
            path.unlink()
    return {"differences_to_hand_written": differences,
            "answered_other": sum(a.choice_id == "other" for a in answers.values())}


def topic_report(args, out: Path) -> None:
    world = truth.ParcelWorld(out / "parcels")
    work, server = work_and_server(args, out, "topic")
    began = time.monotonic()
    try:
        outcome = build_chain(work, world.packages, world)
    finally:
        if server:
            server.stop()
    found = outcome.findings
    report = {"seconds": round(time.monotonic() - began), "calls": work.stats.calls,
              "failed_units": work.stats.failed_units,
              "claims": sorted({f"{world.column_name[c.subject_ids[0]][1]} {c.field}: {c.value.value if c.value else None}"
                                for c in outcome.claims if c.subject_ids[0] in world.column_name}),
              "groups": [[sorted({m.name for m in g.members})[:3], len(g.members), g.series] for g in outcome.groups],
              "questions": [f"{q.kind}: {q.wording}" for q in outcome.questions],
              "date_columns": len(found.date_columns) if found else 0}
    (out / "topic.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=1)[:12000], flush=True)


def call_figures(folders) -> dict:
    calls = [json.loads(line) for folder in folders for line in (folder / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    result = {}
    for kind in sorted({c["kind"] for c in calls}):
        mine = [c for c in calls if c["kind"] == kind]
        seconds = sorted(c["seconds"] for c in mine)
        result[kind] = {"calls": len(mine), "median_seconds": seconds[len(seconds) // 2], "max_seconds": seconds[-1],
                        "prompt_tokens": sum(c["prompt_tokens"] or 0 for c in mine),
                        "output_tokens": sum(c["output_tokens"] or 0 for c in mine),
                        "cut_at_limit": sum(c["end"] == "length" for c in mine)}
    return result


def join(journal_path: Path, shares) -> None:
    """The units of the READ jobs, with their checked replies, put into one journal."""
    db = sqlite3.connect(journal_path)
    try:
        for share in shares:
            db.execute("ATTACH DATABASE ? AS share", (str(share),))
            for table in ("runs", "units", "claims"):
                db.execute(f"INSERT OR IGNORE INTO main.{table} SELECT * FROM share.{table}")
            db.commit()
            db.execute("DETACH DATABASE share")
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "small", "read", "finish", "topic"))
    parser.add_argument("--world", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reads", type=Path)
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--model-cache", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.stage == "prepare":
        truth.World(out, CALLS)
        return 0
    if args.stage == "topic":
        topic_report(args, out)
        figures = call_figures([out])
        (out / "calls.json").write_text(json.dumps(figures, indent=1), encoding="utf-8")
        print(json.dumps(figures, indent=1), flush=True)
        return 0
    folder = out / "world"
    shutil.copytree(args.world, folder, dirs_exist_ok=True)  # the identities of the shared world
    world = truth.World(folder, CALLS, months=SMALL if args.stage == "small" else None)
    months = world.month_tables()
    began = time.monotonic()
    name = f"read-{args.shard}" if args.stage == "read" else args.stage
    work, server = work_and_server(args, out, name)
    began = time.monotonic()  # the model is loaded once; the figures are the Build's own time
    try:
        if args.stage == "read":
            tables = {p.resource_id: p for p in tables_of(world.packages)}
            mine = sorted(months, key=months.get)[args.shard::args.shards]
            work.journal.create_run(RUN, "read-share")
            claims = []
            for table_id in mine:
                claims += read_table(work, tables[table_id])
                print(f"read {months[table_id]} after {time.monotonic() - began:.0f} s", flush=True)
            report = {"read": measure_read(world, claims), "failed_units": work.stats.failed_units,
                      "repairs": work.stats.repairs}
            (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        else:
            if args.stage == "finish" and args.reads:
                join(out / f"{name}.sqlite", sorted(args.reads.rglob("read-*.sqlite")))
            outcome = build_chain(work, world.packages, world, read_scope=frozenset(months))
            finish_report(world, outcome, work, out, time.monotonic() - began, args.stage == "small")
        folders = [out] + ([p.parent for p in args.reads.rglob("calls.jsonl")] if args.reads else [])
        figures = call_figures([f for f in folders if (f / "calls.jsonl").is_file()])
        (out / "calls.json").write_text(json.dumps(figures, indent=1), encoding="utf-8")
        print(json.dumps(figures, indent=1), flush=True)
    finally:
        if server:
            server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
