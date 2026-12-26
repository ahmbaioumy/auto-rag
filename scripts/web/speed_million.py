"""run-speed (audit 102): one table of 1,000,000 invented rows, three text columns, one with 100,000 different values: seconds
of the build, size of the value file, seconds of five questions, seconds of an update. The really started app, NO pack, over HTTP.

Usage: python speed_million.py <worktree> <new database file> <new run folder>
"""

import html
import http.cookiejar
import json
import os
import re
import secrets
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

TREE, DB, RUN = (Path(a).resolve() for a in sys.argv[1:4])
sys.path.insert(0, str(TREE))
RUN.mkdir(parents=True)


_SYL = [c + v for c in "bdfgklmnprstvz" for v in "aeiou"]


def word(n):
    return (_SYL[n // 4900] + _SYL[n // 70 % 70] + _SYL[n % 70]).capitalize()


def make_database(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, category TEXT NOT NULL, product TEXT NOT NULL, label TEXT NOT NULL, "
                "amount INTEGER NOT NULL)")
    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
                    ((i, f"Category{i % 20:02d}", word(100000 + i % 500), word(i % 100000), i % 97 + 1) for i in range(1, 1000001)))
    con.commit()
    con.close()


make_database(DB)
PORT = 8833
SRC = "chinook_db"
URL = f"http://127.0.0.1:{PORT}"

from autorag import app_main  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402

base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
os.environ[base] = str(RUN / "appdata")
settings = {"sources": {"sql_connections": [{"id": SRC, "dialect": "sqlite", "server": "local", "database": str(DB)}]},
            "knowledge": {"active_domain_pack": ""}, "network": {"engine_port": PORT}}
(RUN / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")


def client():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                       urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def get(c, path):
    with c.open(URL + path, timeout=900) as r:
        return r.read().decode("utf-8")


def post(c, path, data):
    req = urllib.request.Request(URL + path, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Origin": URL, "Referer": URL + path})
    try:
        with c.open(req, timeout=900) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def forms(page):
    out = []
    for attrs, body in re.findall(r"<form([^>]*)>(.*?)</form>", page, re.S):
        action = re.search(r'action="([^"]*)"', attrs)
        fields = []
        for tag in re.findall(r"<input[^>]*>", body):
            name = re.search(r'name="([^"]*)"', tag)
            if name:
                value = re.search(r'value="([^"]*)"', tag)
                kind = re.search(r'type="([^"]*)"', tag)
                fields.append((html.unescape(name[1]), html.unescape(value[1]) if value else "", kind[1] if kind else "text"))
        out.append((action[1] if action else "", fields))
    return out


def form_data(page, action, match=None):
    for found, fields in forms(page):
        if found == action and (match is None or any(n == match[0] and v == match[1] for n, v, _ in fields)):
            return {n: v for n, v, k in fields if k == "hidden"}, fields
    raise RuntimeError(f"no form {action}")


log = (RUN / "server.log").open("ab")
env = dict(os.environ, PYTHONPATH=str(TREE), PYTHONUNBUFFERED="1")
began = time.monotonic()
app = subprocess.Popen([sys.executable, "-B", "-m", "autorag.app_main", "--settings", str(RUN / "settings.yaml")], cwd=TREE,
                       env=env, stdout=log, stderr=subprocess.STDOUT)
try:
    while True:
        if app.poll() is not None:
            raise RuntimeError(f"app ended with {app.returncode}")
        try:
            get(client(), "/login")
            break
        except OSError:
            if time.monotonic() - began > 1500:
                raise
            time.sleep(1)
    print(f"STARTED after {time.monotonic() - began:.0f} s (connect and build at first start, no pack)")
    admin = client()
    root = app_main.app_root(ConfigService())
    token = json.loads((root / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))).read_text("utf-8"))["token"]
    pw = {k: "Aa1-" + secrets.token_urlsafe(18) for k in ("admin", "first", "chosen")}
    page = get(admin, "/first-run")
    hidden, _ = form_data(page, "/first-run")
    post(admin, "/first-run", {**hidden, "setup_code": token, "username": "boss", "password": pw["admin"], "confirm": pw["admin"]})
    hidden, _ = form_data(get(admin, "/login"), "/login")
    post(admin, "/login", {**hidden, "username": "boss", "password": pw["admin"]})
    users = get(admin, "/admin/users")
    hidden, _ = form_data(users, "/admin/roles/create")
    post(admin, "/admin/roles/create", {**hidden, "role": "analyst"})
    users = get(admin, "/admin/users")
    hidden, _ = form_data(users, "/admin/users/create")
    post(admin, "/admin/users/create", {**hidden, "username": "ann", "role": "analyst", "temporary_password": pw["first"]})
    users = get(admin, "/admin/users")
    hidden, fields = form_data(users, "/admin/rights", ("role", "analyst"))
    ticked = {n: "on" for n, v, k in fields if k == "checkbox" and n.split(":", 1)[-1].count("/") == 1}
    status, _ = post(admin, "/admin/rights", {**hidden, **ticked})
    print(f"RIGHTS ticked {len(ticked)} tables, HTTP {status}")
    data_page = get(admin, "/admin/data")
    try:
        hidden, _ = form_data(data_page, "/admin/data/confirm")
        print("CONFIRM DATA HTTP", post(admin, "/admin/data/confirm", hidden)[0])
    except RuntimeError:
        print("CONFIRM DATA: nothing to confirm")

    user = client()
    hidden, _ = form_data(get(user, "/login"), "/login")
    post(user, "/login", {**hidden, "username": "ann", "password": pw["first"]})
    hidden, _ = form_data(get(user, "/password-change"), "/password-change")
    post(user, "/password-change", {**hidden, "current_password": pw["first"], "password": pw["chosen"], "confirm": pw["chosen"]})
    if "/ask" not in get(user, "/chat"):
        hidden, _ = form_data(get(user, "/login"), "/login")
        post(user, "/login", {**hidden, "username": "ann", "password": pw["chosen"]})

    def ask(question):
        hidden, _ = form_data(get(user, "/chat"), "/ask")
        hidden["conversation_id"] = ""
        status, page = post(user, "/ask", {**hidden, "question": question})
        cards = re.findall(r'<div class="turn-answer[^"]*">(.*?)</article>', page, re.S)
        text = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|details class=\"how)[^>]*>.*?</\1>", " ", cards[-1] if cards else page, flags=re.S))
        return status, " ".join(html.unescape(text).split())[:700]


    from autorag.engine import generated_measures as gm  # noqa: E402
    from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings  # noqa: E402
    import dataclasses  # noqa: E402

    svc = ConfigService()
    folder = Path(str(svc.load().get("knowledge.store_folder")))
    folder = folder if folder.is_absolute() else root / folder
    store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(folder)))

    def size():
        pointer = store.gen_dir(store.active_generation()) / "member_values.json"
        if not pointer.is_file():
            return "no value file"
        held = json.loads(pointer.read_bytes())
        path = folder / "member_values" / f"{held['ref']}.json" if "ref" in held else pointer
        columns = [f"{key.split(chr(31))[-1]}={'over' if c.get('over') else len(c['values'])}"
                   for doc in json.loads(path.read_bytes()).values() for key, c in doc["columns"].items()]
        return f"{path.stat().st_size} bytes; columns {columns}"

    print("INDEX", size())
    gm.confirm_one(store, gm.current_build(store, SRC, config_service=svc), "orders.amount", gm.SUM, by="boss")
    con = sqlite3.connect(DB)

    def run(label, category):
        questions = [
            ("How many orders?", "SELECT COUNT(*) FROM orders"),
            ("What is the total amount in orders?", "SELECT SUM(amount) FROM orders"),
            (f"What is the total amount in orders for {category}?", f"SELECT SUM(amount) FROM orders WHERE category = '{category}'"),
            (f"What is the total amount in orders for {word(54321)}?", f"SELECT SUM(amount) FROM orders WHERE label = '{word(54321)}'"),
            ("What is the total amount in orders for Qvortal?", "SELECT 0"),
        ]
        for n, (question, sql) in enumerate(questions, 1):
            began_q = time.monotonic()
            status, text = ask(question)
            print(f"TIME {label} Q{n} {time.monotonic() - began_q:.1f} s", flush=True)
            print(f"{label} Q{n} {question}\n    OWN {con.execute(sql).fetchall()}\n    APP {status} {text}", flush=True)

    run("FIRST", "Category07")
    con.executemany("INSERT INTO orders (category, product, label, amount) VALUES (?, ?, ?, ?)",
                    [("Category99", word(100001), word(1), 5)] * 1000)
    con.commit()
    before_generation = store.active_generation()
    hidden, _ = form_data(get(admin, "/admin/update"), "/admin/update/run")
    began_u = time.monotonic()
    print("UPDATE HTTP", post(admin, "/admin/update/run", hidden)[0])
    while store.active_generation() == before_generation and time.monotonic() - began_u < 1800:
        time.sleep(1)
    done = store.active_generation() != before_generation
    print(f"UPDATE {'done' if done else 'NOT PUBLISHED'} after {time.monotonic() - began_u:.0f} s")
    print("INDEX", size())
    run("AFTERUPDATE", "Category99")
finally:
    app.terminate()
    app.wait(30)
