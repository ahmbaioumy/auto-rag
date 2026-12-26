"""30 results through the really started app (GitHub Windows runner): connect, Build, confirm, ask; then the text that follows.

One database per run. Public practice databases, and two invented single-table ones (a clinic, a farm). The real Qwen3-4B is
chosen and tested on the admin page; the switch "AI wording for calculated results" is On, "AI answers questions" stays Off.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import html
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "result"), str(ROOT / "scripts" / "web")]

import real_start as real  # noqa: E402
import result_test as rt  # noqa: E402

OUT = ROOT / "wording-output"
QWEN = ("https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
        "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5", "Qwen3-4B-Q4_K_M.gguf")
PUBLIC = {
    "chinook": ("https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite",
                "bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a"),
    "northwind": ("https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/4f56e7f5906dfd23b25244c5bfe8fb5da6402efd/"
                  "dist/northwind.db", "2f4f5c68dfcd33ba27373eae48c7a4869800c68095ee0f9f0da494f83382a877"),
    "sakila": ("https://raw.githubusercontent.com/bradleygrant/sakila-sqlite3/9394b42d13888c3d3d3d56cd7e9c84fadafb71c7/"
               "sakila_master.db", "88c91a4a1a6b61f9d3f35904c0a173c887b25e73f20c3c2fdb073818c06f4268"),
}
QUESTIONS = {
    "chinook": ["How many customers are there?", "How many tracks are there in each genre?",
                "What are invoice sales by billing country?", "What were invoice sales by year?",
                "How many invoices were there by year?", "How many tracks are there by media type?",
                "What is the average invoice total by country?"],
    "northwind": ["How many products are in each category?", "How many orders were shipped to each country?",
                  "How many orders were there by year?", "How many customers are there?",
                  "How many customers are in each of Germany, France and the UK?",
                  "What is the average product price by category?"],
    "sakila": ["How many films are there by rating?", "How many films are in each category?",
               "How many rentals were there by month?", "What were payments by month?", "How many actors are there?",
               "What are payments by store?", "What is the average rental rate by rating?"],
    "clinic": ["How many visits are there?", "What is the total fee by department?", "How many visits are there by department?",
               "What is the total fee by town?", "What is the total fee by year?", "Which department has the lowest total fee?"],
    "farm": ["What is the total weight by crop?", "Which field has the most harvest weight?",
             "What is the total weight by year?", "How many harvests are there by crop?"],
}


def invented(name: str, path: Path) -> None:
    rnd = random.Random(20261227)
    first = dt.date(2023, 1, 1)
    conn = sqlite3.connect(path)
    if name == "clinic":
        conn.execute("CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, visit_date TEXT, department TEXT, town TEXT, fee REAL)")
        rows = [(n, (first + dt.timedelta(days=rnd.randrange(1095))).isoformat(),
                 rnd.choices(("Dental", "Physio", "Eye care", "Hearing", "Skin"), (8, 5, 3, 1, 2))[0],
                 rnd.choice(("Ashford", "Brackley", "Corby")), rnd.choice((20.0, 35.0, 50.0, 80.0))) for n in range(1, 901)]
        conn.executemany("INSERT INTO visits VALUES (?,?,?,?,?)", rows)
    else:
        conn.execute("CREATE TABLE harvests (harvest_id INTEGER PRIMARY KEY, harvest_date TEXT, crop TEXT, field TEXT, weight REAL)")
        rows = [(n, (first + dt.timedelta(days=rnd.randrange(1095))).isoformat(),
                 rnd.choices(("Wheat", "Barley", "Oats", "Rye"), (6, 4, 2, 1))[0],
                 rnd.choice(("Long Meadow", "Mill Field", "North Acre")), float(rnd.randrange(100, 900))) for n in range(1, 401)]
        conn.executemany("INSERT INTO harvests VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def ask(client, question: str) -> dict:
    page = client.get("/chat")
    form = rt._find_form(rt.parse(page), "/ask")
    began = time.monotonic()
    answered = client.submit(page, form, {"question": question})
    _, _, forms, _ = rt._answer_fields(answered)
    clicked = ""
    if rt.parse(answered).answer_kinds and "ask-back" in rt.parse(answered).answer_kinds[-1]:
        choice = next((f for f in forms if any(b.get("name") == "question" for b in f["buttons"])), None)
        if choice is not None:
            clicked = choice["buttons"][0].get("value", "")
            answered = client.submit(answered, choice, button=choice["buttons"][0])
    number_seconds = round(time.monotonic() - began, 1)
    text, card, _, error = rt._answer_fields(answered)
    kinds = rt.parse(answered).answer_kinds
    record = {"question": question, "clicked": clicked, "kind": kinds[-1] if kinds else "", "answer": text, "card": card[:3000],
              "number_seconds": number_seconds, "text": "", "text_seconds": None, "waited": False}
    article = answered[answered.rfind("<article"):]
    waiting = re.search(r'hx-get="(/wording[^"]+)"', article)
    if waiting:
        record["waited"] = True
        article = client.get(html.unescape(waiting.group(1)))
    found = re.search(r'<section class="ai-result-wording">.*?</p><p>(.*?)</p></section>', article, re.S)
    if found:
        record["text"] = plain(found.group(1))
        record["text_seconds"] = round(time.monotonic() - began, 1)
    return record


def main(name: str) -> None:
    OUT.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="wording-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    settings = {key: entry["default"] for key, entry in
                yaml.safe_load((ROOT / "scripts" / "result" / "settings.yaml").read_text(encoding="utf-8"))["settings"].items()}
    strings = rt.STRINGS
    database = work / "source.sqlite"
    if name in PUBLIC:
        real.fetch(PUBLIC[name][0], database, PUBLIC[name][1])
    else:
        invented(name, database)
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    loaded = real.write_settings({"sources": {"sql_connections": []}})

    from autorag import app_main
    from autorag.engine import ai_path
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    root = app_main.app_root(svc)
    models = root / str(svc.engine_setting("app_model", "model_folder"))
    models.mkdir(parents=True, exist_ok=True)
    real.stage_model(work, models)
    real.fetch(QWEN[0], models / QWEN[2], QWEN[1])
    options = app_main.settings_path(None, svc)
    options.with_name(options.name + str(ai_path.setting(svc, "options_file_suffix"))).write_text(
        yaml.safe_dump({"ai.words_results": True, "ai.words_results_timeout_ms": 60000}), encoding="utf-8")

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    app = real.App(OUT / f"{name}.server.log", url)
    app.start(240.0)
    records: list[dict] = []
    try:
        client = rt.HttpPerson(url, settings)
        client.get("/first-run")
        token = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        rt._new_admin(client, token, "Aa1-" + secrets.token_urlsafe(18), "result_admin")
        page, connected = rt._connect(client, database, name)
        page, tables = rt._save_all_tables(client)
        page, build_seconds, state = rt._build(client, settings, yaml.safe_load(
            (ROOT / "scripts" / "result" / "strings.yaml").read_text(encoding="utf-8")))
        rt._grant_all_rights(client)
        measures = rt._own_measures("result_admin", True, True) if state == "ready" else None
        print(f"connected={connected} tables={tables} build={state} {build_seconds}s measures={measures}", flush=True)
        page = client.get("/admin/model")
        form = rt._find_form(rt.parse(page), "/admin/model/test")
        began = time.monotonic()
        page = client.submit(page, form, {"model_file": QWEN[2]})
        print(f"model test {time.monotonic() - began:.0f}s; ready: {'Status: Ready' in plain(page)}", flush=True)
        for question in QUESTIONS[name]:
            try:
                record = {"database": name, **ask(client, question)}
            except Exception as error:  # noqa: BLE001
                record = {"database": name, "question": question, "kind": "fault", "answer": repr(error), "text": ""}
            records.append(record)
            print(json.dumps({k: v for k, v in record.items() if k != "card"}, ensure_ascii=True), flush=True)
            (OUT / f"{name}.json").write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")
    finally:
        with contextlib.suppress(Exception):
            app.close(60)


if __name__ == "__main__":
    main(sys.argv[1])
