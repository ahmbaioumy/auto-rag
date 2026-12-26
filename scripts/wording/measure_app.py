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
        conn.execute("CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, visit_date DATE, department TEXT, town TEXT, "
                     "fee REAL, visit_rows INTEGER)")
        rows = [(n, (first + dt.timedelta(days=rnd.randrange(1095))).isoformat(),
                 rnd.choices(("Dental", "Physio", "Eye care", "Hearing", "Skin"), (8, 5, 3, 1, 2))[0],
                 rnd.choice(("Ashford", "Brackley", "Corby")), rnd.choice((20.0, 35.0, 50.0, 80.0)), 1) for n in range(1, 901)]
        conn.executemany("INSERT INTO visits VALUES (?,?,?,?,?,?)", rows)
    else:
        conn.execute("CREATE TABLE harvests (harvest_id INTEGER PRIMARY KEY, harvest_date DATE, crop TEXT, field TEXT, "
                     "weight REAL, harvest_rows INTEGER)")
        rows = [(n, (first + dt.timedelta(days=rnd.randrange(1095))).isoformat(),
                 rnd.choices(("Wheat", "Barley", "Oats", "Rye"), (6, 4, 2, 1))[0],
                 rnd.choice(("Long Meadow", "Mill Field", "North Acre")), float(rnd.randrange(100, 900)), 1)
                for n in range(1, 401)]
        conn.executemany("INSERT INTO harvests VALUES (?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


# The app of this branch answers from a domain pack. The public databases are laid out as single tables (rows read from them
# unchanged), and each database gets the pack an admin would write: measure names and the words for the dimensions.
FLAT = {
    "chinook": {
        "customers(customer_country TEXT, customer_rows INTEGER)": "SELECT Country, 1 FROM src.Customer",
        "tracks(genre TEXT, media_type TEXT, track_rows INTEGER)":
            "SELECT g.Name, m.Name, 1 FROM src.Track t JOIN src.Genre g ON g.GenreId=t.GenreId "
            "JOIN src.MediaType m ON m.MediaTypeId=t.MediaTypeId",
        "invoices(invoice_date DATE, billing_country TEXT, invoice_total REAL, invoice_rows INTEGER)":
            "SELECT date(InvoiceDate), BillingCountry, Total, 1 FROM src.Invoice"},
    "northwind": {
        "products(category TEXT, unit_price REAL, product_rows INTEGER)":
            "SELECT c.CategoryName, p.UnitPrice, 1 FROM src.Products p JOIN src.Categories c ON c.CategoryID=p.CategoryID",
        "orders(order_date DATE, ship_country TEXT, order_rows INTEGER)":
            "SELECT date(OrderDate), ShipCountry, 1 FROM src.Orders",
        "customers(customer_country TEXT, customer_rows INTEGER)": "SELECT Country, 1 FROM src.Customers"},
    "sakila": {
        "films(rating TEXT, rental_rate REAL, film_rows INTEGER)": "SELECT rating, rental_rate, 1 FROM src.film",
        "film_categories(category TEXT, category_film_rows INTEGER)":
            "SELECT c.name, 1 FROM src.film_category f JOIN src.category c ON c.category_id=f.category_id",
        "rentals(rental_date DATE, rental_rows INTEGER)": "SELECT date(rental_date), 1 FROM src.rental",
        "payments(payment_date DATE, store TEXT, payment_amount REAL)":
            "SELECT date(p.payment_date), 'Store ' || s.store_id, p.amount FROM src.payment p "
            "JOIN src.staff s ON s.staff_id=p.staff_id",
        "actors(actor_rows INTEGER)": "SELECT 1 FROM src.actor"},
}
MEASURES = {
    "chinook": [("number of customers", "count", "SUM(customer_rows)", ["customers"]),
                ("number of tracks", "count", "SUM(track_rows)", ["tracks"]),
                ("invoice sales", "currency", "SUM(invoice_total)", ["sales", "invoice sales amount"]),
                ("number of invoices", "count", "SUM(invoice_rows)", ["invoices"]),
                ("average invoice total", "currency", "SUM(invoice_total) / SUM(invoice_rows)", ["average invoice"])],
    "northwind": [("number of products", "count", "SUM(product_rows)", ["products"]),
                  ("number of orders", "count", "SUM(order_rows)", ["orders"]),
                  ("number of customers", "count", "SUM(customer_rows)", ["customers"]),
                  ("average product price", "currency", "SUM(unit_price) / SUM(product_rows)", ["average price"])],
    "sakila": [("number of films", "count", "SUM(film_rows)", ["films"]),
               ("number of films in categories", "count", "SUM(category_film_rows)", ["films in each category"]),
               ("number of rentals", "count", "SUM(rental_rows)", ["rentals"]),
               ("payments", "currency", "SUM(payment_amount)", ["payment amount"]),
               ("number of actors", "count", "SUM(actor_rows)", ["actors"]),
               ("average rental rate", "currency", "SUM(rental_rate) / SUM(film_rows)", ["rental rate"])],
    "clinic": [("number of visits", "count", "SUM(visit_rows)", ["visits"]),
               ("total fee", "currency", "SUM(fee)", ["fee", "fees"])],
    "farm": [("total weight", "count", "SUM(weight)", ["weight", "harvest weight"]),
             ("number of harvests", "count", "SUM(harvest_rows)", ["harvests"])],
}
DIMENSIONS = {
    "chinook": [("customer country", "customer_country", []), ("billing country", "billing_country", ["country"]),
                ("genre", "genre", ["genres"]), ("media type", "media_type", ["media types"])],
    "northwind": [("category", "category", ["categories"]), ("country", "ship_country", ["ship country", "countries"]),
                  ("customer country", "customer_country", [])],
    "sakila": [("rating", "rating", ["ratings"]), ("category", "category", ["categories"]), ("store", "store", ["stores"])],
    "clinic": [("department", "department", ["departments"]), ("town", "town", ["towns"])],
    "farm": [("crop", "crop", ["crops"]), ("field", "field", ["fields"])],
}


def flatten(name: str, source: Path, path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
    conn.execute("ATTACH DATABASE ? AS src", (str(source),))
    for table, query in FLAT[name].items():
        conn.execute(f"CREATE TABLE {table}")
        conn.execute(f"INSERT INTO {table.split('(')[0]} {query}")
    conn.commit()
    conn.close()


def make_pack(name: str, folder: Path) -> str:
    ident = f"{name}_pack"
    folder = folder / ident
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"id": ident, "name": f"{name} pack", "version": "1.0.0", "core_contract": ">=1.0 <2.0",
                "languages": {"ui": ["en"], "data": ["en"]}, "files": {"definitions": "definitions.yaml"}, "plugins": [],
                "golden_tests": {}}
    fields, kpis, glossary = {}, [], []
    for title, unit, formula, words in MEASURES[name]:
        kpi = title.upper().replace(" ", "_")
        kpis.append({"id": kpi, "name": title, "unit": unit, "formula": formula})
        glossary.append({"term": title, "kpi": kpi, "synonyms_en": words})
        for column in re.findall(r"SUM\((\w+)\)", formula):
            fields[column] = {"type": "amount", "unit": "currency" if unit == "currency" and "_rows" not in column else "count",
                              "additivity": "additive"}
    glossary += [{"term": term, "kind": "dimension", "dimension": column, "synonyms_en": words}
                 for term, column, words in DIMENSIONS[name]]
    definitions = {"pack": {"id": ident, "name": f"{name} pack", "version": "1.0"}, "standard_fields": fields,
                   "time_grains": {}, "entities": {}, "relationships": [], "validation_rules": [], "kpis": kpis,
                   "answerable_metrics": [k["id"] for k in kpis], "glossary": glossary,
                   "calendar": {"week_starts_on": "Monday"}, "answer_rules": {}}
    (folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    (folder / "definitions.yaml").write_text(yaml.safe_dump(definitions, sort_keys=False), encoding="utf-8")
    return ident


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


# Added after the app refused some of the asked questions itself (it can not group by year yet, and does not read some words):
# the same results asked in the form it reads, or another result of the same data. Marked "extra" in the table.
EXTRA = {
    "chinook": ["How many customers are there by customer country?", "How many invoices are there by billing country?",
                "How many tracks are there?", "What are invoice sales?", "What share of the tracks does each genre have?"],
    "northwind": ["How many orders are there by ship country?", "How many customers are there by customer country?",
                  "How many products are there?", "What is the average product price?"],
    "sakila": ["What is the number of films in categories by category?", "How many films are there?"],
    "clinic": ["What is the number of visits by town?", "What is the total fee?", "What is the share of the total fee by department?",
               "What percentage of the visits does each town have?"],
    "farm": ["What is the total weight by field?", "How many harvests are there by field?", "What is the total weight?",
             "How many harvests are there?"],
}


# Sums the Build is not sure of wait for the administrator's own choice; the administrator makes it on the page.
CHOSEN = {"clinic": {"fee": "sum"}, "farm": {"weight": "sum"}, "sakila": {"rental_rate": "avg"}}


def choose_columns(client, name: str) -> None:
    for column, choice in CHOSEN.get(name, {}).items():
        page = client.get("/admin/data")
        for form in rt.parse(page).forms:
            fields = {f["name"]: f["value"] for f in form["fields"]}
            if form["action"].endswith("/admin/data/column") and fields.get("subject", "").endswith("." + column):
                client.submit(page, form, {"choice": choice})
                print(f"chose {choice} for {column}: status={client.last_status}", flush=True)


def fetch(url: str, target: Path, sha256: str) -> None:
    for attempt in range(4):
        try:
            real.fetch(url, target, sha256)
            return
        except OSError:
            if attempt == 3:
                raise
            time.sleep(20)


def main(name: str) -> None:
    OUT.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="wording-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    settings = {key: entry["default"] for key, entry in
                yaml.safe_load((ROOT / "scripts" / "result" / "settings.yaml").read_text(encoding="utf-8"))["settings"].items()}
    strings = rt.STRINGS
    database = work / "source.sqlite"
    if name in PUBLIC:
        fetch(PUBLIC[name][0], work / "public.db", PUBLIC[name][1])
        flatten(name, work / "public.db", database)
    else:
        invented(name, database)
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    ident = make_pack(name, work / "packs")
    loaded = real.write_settings({"sources": {"sql_connections": []}, "knowledge": {
        "domain_packs_folder": str(work / "packs"), "active_domain_pack": ident}})

    from autorag import app_main
    from autorag.engine import ai_path
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    root = app_main.app_root(svc)
    models = root / str(svc.engine_setting("app_model", "model_folder"))
    models.mkdir(parents=True, exist_ok=True)
    real.stage_model(work, models)
    fetch(QWEN[0], models / QWEN[2], QWEN[1])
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
        data_page = client.get("/admin/data")  # the administrator confirms the data review with the button
        confirm = rt._find_form(rt.parse(data_page), "/admin/data/confirm")
        if confirm is not None:
            client.submit(data_page, confirm)
        print(f"data review offered={confirm is not None} status={client.last_status}", flush=True)
        data_page = client.get("/admin/data")  # and accepts the recommended meaning of the figures the Build found
        recommended = rt._find_form(rt.parse(data_page), "/admin/data/recommended")
        if recommended is not None:
            client.submit(data_page, recommended)
        print(f"recommended offered={recommended is not None} status={client.last_status}", flush=True)
        choose_columns(client, name)
        rt._grant_all_rights(client)
        print(f"connected={connected} tables={tables} build={state} {build_seconds}s", flush=True)
        for attempt in (1, 2, 3):
            page = client.get("/admin/model")
            form = rt._find_form(rt.parse(page), "/admin/model/test")
            began = time.monotonic()
            page = client.submit(page, form, {"model_file": QWEN[2]})
            ready = "Status: Ready" in plain(page)
            print(f"model test {time.monotonic() - began:.0f}s; ready: {ready} (attempt {attempt})", flush=True)
            if ready:
                break
            print(plain(page)[:600].encode("ascii", "replace").decode(), flush=True)
        for question in [*QUESTIONS[name], *EXTRA[name]]:
            try:
                record = {"database": name, "extra": question in EXTRA[name], **ask(client, question)}
            except Exception as error:  # noqa: BLE001
                record = {"database": name, "question": question, "kind": "fault", "answer": repr(error), "text": ""}
            records.append(record)
            print(json.dumps({k: v for k, v in record.items() if k != "card"}, ensure_ascii=True), flush=True)
            (OUT / f"{name}.json").write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")
    finally:
        with contextlib.suppress(Exception):
            app.close(60)
        with contextlib.suppress(Exception):
            for log in root.rglob("model-server.log"):
                (OUT / f"{name}.model.log").write_bytes(log.read_bytes())


if __name__ == "__main__":
    main(sys.argv[1])
