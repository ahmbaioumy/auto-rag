"""WHY82, analysis only (nothing of this is in the product): for the answerable sentences refused with the learnt words,
which line of the product said the refusal, and whether ONE repair alone would give the right number. AI answers off, so no
model is needed. Three states of one Build: words (the learnt layer), names (plus the admin's Yes for every learnt name),
cards (plus the admin's Yes on every card of "This is what I understood").

A probe repairs one thing (or, to show that two are needed, more): words the app is told (taken back afterwards) or another
way of saying the sentence. The probes are data (why_probes.json).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import judge
import learn

_IDS = ("MSG-SEM-", "PLAN-SAY-", "CAT-REFUSE-")
_CONSTANTS = ("MSG_NOTHING_FOUND", "MSG_UNKNOWN_WORD", "MSG_VALUE_AMBIGUOUS", "MSG_COMPARE_PERIODS", "NOTHING_CALLED",
              "MSG_REFUSED", "no(PROTECTED", "no(NOT_ALLOWED", "no(CONFIRM", "else NOT_ALLOWED", "no(NEVER_SUM")


def _lines(engine_folder: Path) -> dict[str, dict[int, str]]:
    """file -> line -> source, for the lines that name a refusal."""
    found: dict[str, dict[int, str]] = {}
    for path in engine_folder.glob("*.py"):
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = text.split("#")[0]
            if code.startswith((" ", "\t")) and any(x in code for x in (*_IDS, *_CONSTANTS)):
                found.setdefault(str(path), {})[number] = code.strip()
    return found


def _traced(lines: dict[str, dict[int, str]], call: Any) -> tuple[Any, list[tuple[str, str]]]:
    hit: list[tuple[str, str]] = []

    def inside(frame: Any, event: str, _arg: Any) -> Any:
        if event == "line":
            text = lines[frame.f_code.co_filename].get(frame.f_lineno)
            if text:
                hit.append((f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno}", text))
        return inside

    def outside(frame: Any, _event: str, _arg: Any) -> Any:
        return inside if frame.f_code.co_filename in lines else None

    sys.settrace(outside)
    try:
        result = call()
    finally:
        sys.settrace(None)
    return result, list(dict.fromkeys(hit))


def _cards(bench: Any) -> list[str]:
    """The admin's Yes on every card of the page, by the page's own functions; a card that gives no Yes is named."""
    from autorag.ui import understood_pages as up

    said, tried = [], set()
    for _ in range(300):
        knowledge = bench._components()[2]  # noqa: SLF001
        data = up.collect(knowledge, "admin")
        doubt = next((d for d in data["doubts"] if d["key"] not in tried), None)
        if doubt is None:
            break
        tried.add(doubt["key"])
        if "items" in doubt:
            fields = {"key": doubt["key"], "choice": "yes"}
            for n, item in enumerate(doubt["items"]):
                fields.update({f"s_{n}": item["subject"], f"m_{n}": item["mark"], f"t_{n}": "1"})
            outcome = up.answer_sums(knowledge, "admin", fields)
        elif doubt.get("yes") is not None:
            outcome = up.answer(knowledge, "admin", doubt["key"], "yes", str(data["generation"]))
        else:
            outcome = "no Yes on this card"
        said.append(f"{doubt['key']}: {outcome}")
    bench.reload()
    return said


def _target(bench: Any, place: str) -> str:
    """The id of an entry: itself, or "@product:table" = the table's price times quantity."""
    entries = bench.entries()[1]
    if place.startswith("@product:"):
        found = [e["id"] for e in entries if e["table"].split(".")[-1] == place.split(":")[1] and e["kind"] == "product"]
    else:
        found = [e["id"] for e in entries if e["id"].casefold() == place.casefold()]
    if not found:
        raise KeyError(f"no entry {place}: {sorted(e['id'] for e in entries)}")
    return found[0]


def one_database(rm: Any, database: str, db_path: Path, layer: Path, out: Path) -> None:
    """`rm`: the runner module."""
    from autorag.engine import knowledge_build as kb, knowledge_layer as kl
    from autorag.engine.ai_path import AiRunner

    spec = json.loads((rm.HERE / "why_probes.json").read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in rm._sentences(database)}  # noqa: SLF001
    items = json.loads((layer / f"LAYER-{database}.json").read_text(encoding="utf-8"))["items"]
    lines = _lines(rm.ROOT / "autorag" / "engine")
    result: dict[str, Any] = {"database": database, "baseline": {}, "probes": [], "cards": [], "names": {}}

    def save() -> None:
        (out / f"SHARD-{database}-why.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                                        encoding="utf-8")

    def ask(bench: Any, runner: Any, sid: str, say: str | None, tag: str, trace: bool = False) -> dict[str, Any]:
        row = rows[sid]
        conversation = f"why-{tag}"
        if row.get("after"):
            rm.ask_one(bench.engine, runner, bench.user, conversation, rows[row["after"]]["sentence"])
        sentence = say or row["sentence"]
        key, _doubt = rm._key(db_path, row)  # noqa: SLF001
        call = lambda: rm.ask_one(bench.engine, runner, bench.user, conversation, sentence)  # noqa: E731
        got, hit = _traced(lines, call) if trace else (call(), [])
        question = {"sentence": sentence, "expected": str(row.get("sql") or row.get("expected")),
                    "protected_name": bool(row.get("protected_name"))}
        record = judge.judge_sentence(question, got["replies"], [key] * len(got["replies"]), rm.STRINGS)
        record.update(card=got["card"], replies=got["replies"], expected_kind=rm._sql_kind(row))  # noqa: SLF001
        first = got["replies"][0]
        mine = [(place, text) for place, text in hit if first["message_id"] and first["message_id"] in text]
        return {"category": learn.category(record, rm.STRINGS), "message_id": first["message_id"],
                "message": first["message"][:200], "shown": [r["text"][:80] for r in got["replies"] if r["text"]][:3],
                "card": got["card"]["choices"][:3], "at": [p for p, _ in mine] or [p for p, _ in hit][-3:]}

    for state in ("words", "names", "cards"):
        bench = rm.Bench(db_path, {}, ai_on=False)
        try:
            runner = AiRunner(None, bench.w.svc)
            learn.apply(bench, items)
            if state != "words":
                result["names"] = learn.admin_yes(bench, runner)
            bench.reload()
            if state == "cards":
                result["cards"] = _cards(bench)
            wanted = [i for i in rows if i in spec["baseline"]]
            result["baseline"][state] = {}
            for sid in wanted:
                result["baseline"][state][sid] = ask(bench, runner, sid, None, f"{state}-{sid}", trace=True)
                print(f"BASE {state} {sid} {result['baseline'][state][sid]['category']} "
                      f"{result['baseline'][state][sid]['message_id']} {result['baseline'][state][sid]['at']}", flush=True)
                save()
            for number, probe in enumerate(spec["probes"]):
                if probe["id"] not in rows or probe.get("state", "words") != state:
                    continue
                taught: list[tuple[str, str]] = []
                done: dict[str, Any] = dict(probe)
                try:
                    for word, place in probe.get("teach", {}).items():
                        taught.append((_target(bench, place), word))
                    if taught:
                        kb.save_confirmations(bench.w.store,
                                              [kl.name_decision(e, w, kl.NAME_USE, by="admin") for e, w in taught])
                        bench.reload()
                    done.update(ask(bench, runner, probe["id"], probe.get("say"), f"{state}-p{number}"))
                except Exception as exc:  # noqa: BLE001 - one broken probe is shown as such
                    done.update(category="fault", message=f"{type(exc).__name__}: {exc}"[:600])
                    taught = []
                finally:
                    if taught:
                        kb.save_confirmations(bench.w.store,
                                              [kl.name_decision(e, w, kl.NAME_REJECT, by="admin") for e, w in taught])
                        bench.reload()
                result["probes"].append(done)
                print(f"PROBE {state} {probe['id']} {probe['class']} {done['category']} {done.get('message_id')} "
                      f"{done.get('message', '')[:150]}", flush=True)
                save()
        finally:
            bench.close()
