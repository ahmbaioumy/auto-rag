"""Measurement only (order everyday words, step 4): own and short wordings on the joined tree, the way a user goes:
first admin, model, connect, Build, the layer learns in the background, "Accept all recommended", then the questions.

    python scripts/result/measure_one.py <dataset folder> <learned|none> <out folder>

learned: wait until the page says every table is learned, ask with the AI on, then again with it off. none: the learner
never runs, AI on. Judge, browser person and click loop are result_test.py's. GitHub only (public practice data)."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import result_test as rt  # noqa: E402

real = rt.real
LEARN_LIMIT, STALL_LIMIT, POLL = 150 * 60, 45 * 60, 20  # seconds


def plain(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def switch_ai(on: bool) -> None:
    from autorag import app_main
    from autorag.engine import ai_path
    from autorag.engine.config import ConfigService

    path = Path(ConfigService(user_config_path=app_main.settings_path(None, ConfigService())).settings_file())
    side = path.with_name(path.name + str(ai_path.setting(ConfigService(), "options_file_suffix")))
    side.write_text(f"ai.answers_questions: {'true' if on else 'false'}\n", encoding="utf-8")


def wait_learned(client, log: Path) -> dict:
    began, changed, last = time.monotonic(), time.monotonic(), (-1, -1)
    while True:
        page = plain(client.get("/admin/understood"))
        found = re.search(r"Meanings: (\d+) of (\d+) tables", page)
        now = (int(found[1]), int(found[2])) if found else (0, 0)
        bad = log.read_text(encoding="utf-8", errors="replace").count("layer_learn_bad_reply") if log.exists() else 0
        passed = time.monotonic() - began
        if now != last:
            print(f"LEARN {now[0]} of {now[1]} tables after {passed:.0f} s, bad replies {bad}", flush=True)
            last, changed = now, time.monotonic()
        end = ""
        if now[1] and now[0] >= now[1]:
            end = "finished"
        elif now[1] and bad and now[0] + bad >= now[1] and time.monotonic() - changed > 120:
            end = "finished with bad replies"
        elif time.monotonic() - changed > STALL_LIMIT or passed > LEARN_LIMIT:
            end = "stalled"
        if end:
            time.sleep(60)  # the publish follows the last table
            return {"end": end, "done": now[0], "total": now[1], "bad": bad, "seconds": round(passed)}
        time.sleep(POLL)


def ask(client, db_path: Path, settings: dict, strings: dict, number: int, question: dict) -> dict:
    """result_test.run_dataset's question loop: one blind click, then the second and third button."""
    right = (strings["verdict_right"], strings["verdict_right_not_named"])
    named = (*right, strings["verdict_refused_correctly"], strings["verdict_refused_answerable"],
             strings["verdict_refused_other"])
    own = rt._question_rows(db_path, question)  # noqa: SLF001
    trail: dict = {}
    reply, asked, answer, seconds, message_id = rt._chat(client, question, settings, trail)  # noqa: SLF001
    judged = [rt.grade(question, reply, rows) for rows in own]
    verdict = next((j for j in judged if j["verdict"] in named), judged[0])["verdict"]
    offered = [v for v in trail.get("offered", []) if v != "None of these"]
    picked, first = (1 if asked and verdict in right else 0), verdict
    for place in range(1, min(len(offered), 3)):
        if verdict in right:
            break
        second: dict = {}
        again = rt._chat(client, question, settings, second, place)  # noqa: SLF001
        better = next((g for g in (rt.grade(question, again[0], rows) for rows in own) if g["verdict"] in right), None)
        if better:
            verdict, picked = better["verdict"], place + 1
            reply, _, answer, seconds, message_id = again
            trail = {**trail, **second}
    record = rt.public_record(number, question, verdict, seconds, answer, asked_back=asked,
                              precision=3, message_id=message_id)
    return {**record, "question": question["question"], "first": first, "picked": picked, "offered": offered,
            "clicked": trail.get("clicked", ""), "asked_card": trail.get("asked_card", ""), "shown_answer": answer,
            "shown_card": reply.get("card", ""), "own_values": own}


def main(dataset: Path, mode: str, out: Path) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("GitHub only")
    settings, strings = rt._config()  # noqa: SLF001
    source = rt._read_yaml(dataset / "source.yaml")  # noqa: SLF001
    questions = rt._validate_questions(rt._read_yaml(dataset / "questions.yaml"), settings)  # noqa: SLF001
    out.mkdir(parents=True, exist_ok=True)
    learner = (rt.ROOT / "autorag" / "engine" / "layer_learn.py").is_file()
    if not learner and mode == "learned":  # a tree without the learner: the "none" places measure it (mode c)
        print("NO LEARNER in this tree: nothing to measure in this place", flush=True)
        return
    if learner and mode == "none":  # the learner waits this long before its first round: it never runs
        config = rt.ROOT / "autorag" / "config" / "g1_config.yaml"
        text, found = re.subn(r"(layer_learn:\s*\n\s*check_seconds:) 30", r"\1 10000000", config.read_text(encoding="utf-8"))
        assert found == 1, "check_seconds not found"
        config.write_text(text, encoding="utf-8")
    app_root = Path(tempfile.mkdtemp(prefix="measure-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    db_path = app_root / "source.sqlite"
    rt._download_source(source, db_path, settings)  # noqa: SLF001
    os.environ["LOCALAPPDATA"] = str(app_root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    rt._stage_model("pinned", app_main.app_root(ConfigService()), app_root, settings)  # noqa: SLF001
    log = app_root / "server.log"
    app = real.App(log, url)
    info: dict = {"database": dataset.name, "mode": mode}
    rows: list = []
    try:
        app.start(float(settings["startup_timeout_seconds"]))
        client = rt.HttpPerson(url, settings)
        rt._new_admin(client, token, "Aa1-" + __import__("secrets").token_urlsafe(18), str(settings["admin_username"]))  # noqa: SLF001
        for _attempt in range(3):
            rt._choose_model(client, str(settings["model_file"]))  # noqa: SLF001
            if "Status: Ready" in plain(client.get("/admin/model")):
                break
            time.sleep(30)
        _page, connected = rt._connect(client, db_path, dataset.name)  # noqa: SLF001
        assert connected, "not connected"
        _page, info["tables"] = rt._save_all_tables(client)  # noqa: SLF001
        _page, info["build_seconds"], info["build_state"] = rt._build(client, settings, strings)  # noqa: SLF001
        print(f"BUILD {info['build_state']} {info['build_seconds']} s", flush=True)
        if mode == "learned":
            info["learn"] = wait_learned(client, log)
            print(f"LEARNED {json.dumps(info['learn'])}", flush=True)
        page = plain(client.get("/admin/understood"))
        found = re.search(r"Meanings[^.]{0,80}", page)
        info["page_says"] = found[0] if found else ""
        clicks = []
        for _round in range(3):  # "Accept all recommended", again while the page still offers it
            data = client.get("/admin/data")
            _made, _missing, result = rt._apply_admin_policy(client, data, dataset, strings["policy_recommended"], strings)  # noqa: SLF001
            clicks.append(result)
            if result != strings["recommended_action_clicked"]:
                break
        info["recommended"] = clicks
        info["rights_forms"] = rt._grant_all_rights(client)  # noqa: SLF001
        print(f"INFO {json.dumps(info)}", flush=True)
        for ai in ((True, False) if mode == "learned" else (True,)):
            switch_ai(ai)
            name = {("learned", True): "a", ("learned", False): "b", ("none", True): "c"}[mode, ai]
            for wording in ("own", "short"):
                records = []
                for number, source_question in enumerate(questions, start=1):
                    question = {**source_question, "question": source_question[f"{wording}_wording"]}
                    try:
                        record = ask(client, db_path, settings, strings, number, question)
                    except Exception as problem:  # noqa: BLE001 - listed as a fault, the run goes on
                        record = {**rt.public_record(number, question, strings["verdict_fault"], 0, ""),
                                  "question": question["question"], "first": "FAULT", "picked": 0, "offered": [],
                                  "fault": repr(problem)}
                    records.append(record)
                    print(f"ASKED {name} {wording} {number} {record['verdict']} picked={record['picked']}", flush=True)
                rt._mark_same_message(records, strings)  # noqa: SLF001
                rows += [{**r, "mode": name, "wording": wording, "database": dataset.name} for r in records]
    finally:
        app.stop()
        (out / "rows.json").write_text(json.dumps({"info": info, "rows": rows}, indent=1, default=str), encoding="utf-8")
        if log.exists():
            said = log.read_text(encoding="utf-8", errors="replace")
            (out / "server.log").write_text(said, encoding="utf-8")
            ran = re.findall(r"READ-WORDS words=\d+ seconds=[\d.]+ answered=\w+", said)  # proof the word step ran
            print(f"WORD-STEP calls={len(ran)} answered={sum(x.endswith('True') for x in ran)}", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
