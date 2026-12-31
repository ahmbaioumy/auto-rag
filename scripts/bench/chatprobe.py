"""The chat instruction (`chat_notation_prompt`) measured with the real model: SQL as notation, translated to the PLAN and
calculated by the app. The context is that of way E of `aiprobe.py` (same schema text, stored values, date columns); every
column and link is confirmed for the calculation, as in that comparison. One repair: after a refusal of the app the model
gets the app's reason code and sentence once, never anything from the key. No stored sentence is judged by hand.

`--replay FILE`: no model; the replies of a stored aiprobe file are used (a check of this script).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

import aiprobe as A
import notation_check as N
import runner as R

from autorag.engine import condition_check, question_plan, sql_notation
from autorag.engine.config import get_prompt

STATUSES = ("CLARIFY", "MISSING", "UNSUPPORTED", "ANSWER")
REPAIR = ("The program cannot calculate that statement. Reason {code}: {sentence}\n"
          "Reply with a corrected statement that keeps every condition of the question, or with a CLARIFY:, MISSING: or "
          "UNSUPPORTED: line.")


def read_reply(raw: str) -> tuple[str, str]:
    """(status, "") or ("", SQL); both "" when the reply holds neither."""
    text = re.sub(r"<think>.*?</think>", " ", raw, flags=re.DOTALL).strip().strip("`").strip()
    found = re.match(rf"({'|'.join(STATUSES)})\s*:", text, re.IGNORECASE)
    if found:
        return found.group(1).upper(), ""
    return "", A.sql_of(raw)


def attempt(database: Any, raw: str) -> dict[str, Any]:
    """What the app makes of one reply: a status of the model, a refusal with its code, or figures."""
    status, sql = read_reply(raw)
    if status:
        return {"status": status}
    if not sql:
        return {"refusal": "no_statement", "sentence": "The reply holds no SELECT statement."}
    engine, user = database.engine, database.bench.user
    engine._tls.catalogue = None  # noqa: SLF001
    card = N._relation(engine, engine.catalogue_now(), user, database.path, N._table_name(sql),  # noqa: SLF001
                       database.bench.w.model().link_states)
    translated = sql_notation.translate(sql, card, max_chars=len(sql))
    if not translated.accepted:
        return {"sql": sql, "refusal": translated.refusal.code, "sentence": translated.refusal.sentence}
    form = N._plan_form(translated.plan)  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    try:
        calculation = engine.calculate(form, user, translated.joins)
    except Exception as error:  # noqa: BLE001 - counted and named, never a number
        traceback.print_exc()
        return {"sql": sql, "plan": form, "refusal": f"engine_error_{type(error).__name__}",
                "sentence": "The app could not calculate it."}
    if calculation.answer.message_id:
        return {"sql": sql, "plan": form, "refusal": str(calculation.answer.message_id),
                "sentence": calculation.answer.message}
    return {"sql": sql, "plan": form, "rows": [[*labels, value] for labels, value in calculation.rows]}


def judged(made: dict[str, Any], kind: str, key: list[tuple[Any, ...]]) -> str:
    """right | asked | refused | wrong (a figure where none may be given is wrong)."""
    if made.get("status") == "CLARIFY":
        return "asked"
    if "rows" not in made:
        return "refused"
    rows = made["rows"]
    columns = [""] * len(rows[0]) if rows else []
    return "right" if kind == "answer" and N.rows_match(columns, rows, key) else "wrong"


def run(args: argparse.Namespace) -> int:
    data = json.loads(args.sentences.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in data}
    names = A.SETS[args.set]
    rows = [r for name in names for r in data if r["database"] == name]
    if args.limit:
        rows = rows[: args.limit]
        names = tuple(dict.fromkeys(r["database"] for r in rows))
    passes = [r for start in range(3) for name in names for r in [x for x in rows if x["database"] == name][start::3]]
    replay = {}
    if args.replay:
        replay = {r["id"]: r.get("raw", "") for r in json.loads(args.replay.read_text(encoding="utf-8"))["records"]}
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out / f"chatprobe-{args.set}.json"
    payload: dict[str, Any] = {"set": args.set, "asked": [r["id"] for r in rows], "prompts": {}, "records": []}

    def save() -> None:
        out_file.write_text(json.dumps(payload, indent=1, default=str) + "\n", encoding="utf-8")

    databases = {name: A.Database(name, (args.sqlite_dir / f"{name}.sqlite").resolve()) for name in names}
    server, llm, ai, confirmed = None, None, None, {}
    try:
        if not args.replay:
            server, adapter, ai = R._serve(databases[names[0]].bench, "8b", args.model_cache.resolve())  # noqa: SLF001
            llm = A.Server(adapter)
        from autorag.engine import generated_measures as gm

        for name, database in databases.items():
            database.prepare(ai)
            confirmed[name] = A.confirmed_copy(database, ai)
            payload["prompts"][name] = (get_prompt("chat_notation_prompt") + "\n\nSCHEMA\n" + database.schema_text(gm)
                                        + "\n" + database.date_line)
            print(f"SYSTEM {name}\n{payload['prompts'][name]}", flush=True)
        warmed: set[str] = set()
        for row in passes:
            if args.minutes and time.monotonic() - A.STARTED > args.minutes * 60:
                break
            name = row["database"]
            database, other = databases[name], confirmed[name]
            kind = R._sql_kind(row)  # noqa: SLF001
            record: dict[str, Any] = {"id": row["id"], "database": name, "kind": kind, "sentence": row["sentence"]}
            try:
                key, doubt = R._key(database.path, row)  # noqa: SLF001
                record["key"] = [list(k) for k in key[:20]]
                if doubt:
                    raise RuntimeError(f"doubtful key: {doubt}")
                first, before, values = A.limited(database.said, row, by_id.get(row.get("after")))
                said = [f"EARLIER QUESTION: {before}"] if before else []
                said.append(f"QUESTION: {first}")
                if values:
                    said.append("STORED VALUES IN THE QUESTION: " + "; ".join(f"'{v}' = {c}" for c, v in values))
                user, system = "\n".join(said), payload["prompts"][name]
                if llm is not None and name not in warmed:
                    llm.chat(system, ".", 1)
                    warmed.add(name)
                began = time.monotonic()
                raw = replay.get(row["id"], "") if llm is None else llm.chat(system, user, A.SQL_TOKENS)["raw"]
                made = A.limited(attempt, other, raw)
                record.update(raw=raw, first=judged(made, kind, key), first_refusal=made.get("refusal", ""))
                if "refusal" in made and llm is not None:
                    again = llm.chat(system, user, A.SQL_TOKENS, more=(
                        {"role": "assistant", "content": raw},
                        {"role": "user", "content": REPAIR.format(code=made["refusal"], sentence=made["sentence"])}))
                    record.update(repaired=True, raw_again=again["raw"])
                    made = A.limited(attempt, other, again["raw"])
                record["seconds"] = round(time.monotonic() - began, 2)
                record.update(made)
                record["outcome"] = judged(made, kind, key)
                if "rows" in made:
                    record["rows"] = made["rows"][:12]
                    sentence = question_plan.plan_words(made["plan"], other.entries)
                    record["reading"] = sentence
                    record["unused"] = list(condition_check.unused(row["sentence"], made["plan"], sentence,
                                                                   [v for _, v in values]))
            except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                traceback.print_exc()
                record.setdefault("outcome", "fault")
                record["fault"] = f"{type(error).__name__}: {error}"[:300]
            payload["records"].append(record)
            save()
            print(f"SENT {row['id']} [{record['outcome']}] {record.get('seconds')}s "
                  f"{record.get('status') or record.get('refusal') or ''} {record.get('unused') or ''} "
                  f"{(record.get('raw_again') or record.get('raw') or '')[:300]!r}", flush=True)
    finally:
        save()
        if server is not None:
            try:
                server.stop()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        for database in (*databases.values(), *confirmed.values()):
            database.bench.close()
    return 0 if any(r["outcome"] != "fault" for r in payload["records"]) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the chat instruction with the real model")
    parser.add_argument("--set", choices=sorted(A.SETS), required=True)
    parser.add_argument("--sqlite-dir", type=Path, required=True)
    parser.add_argument("--sentences", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--minutes", type=float, default=0)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
