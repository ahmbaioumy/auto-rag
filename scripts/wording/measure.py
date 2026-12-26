"""Wording measurement on public practice databases: real Qwen3-4B (thinking off), the product's prompt and guard."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
import urllib.request
import zipfile
from decimal import Decimal
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from autorag.engine import answer_verifier as av  # noqa: E402
from autorag.engine import result_wording as rw  # noqa: E402

OUT = ROOT / "wording-output"
PORT = 8091
LLAMA = ("https://github.com/ggml-org/llama.cpp/releases/download/b13269/llama-b13269-bin-win-cpu-x64.zip",
         "a3e2427a5b3ad338328836e5a1567b3b93a0ac03a80551a3dc129255c45e5a8a")
MODEL = ("https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
         "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5")
DATABASES = {
    "chinook": ("https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite",
                "bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a"),
    "northwind": ("https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/4f56e7f5906dfd23b25244c5bfe8fb5da6402efd/"
                  "dist/northwind.db", "2f4f5c68dfcd33ba27373eae48c7a4869800c68095ee0f9f0da494f83382a877"),
    "sakila": ("https://raw.githubusercontent.com/bradleygrant/sakila-sqlite3/9394b42d13888c3d3d3d56cd7e9c84fadafb71c7/"
               "sakila_master.db", "88c91a4a1a6b61f9d3f35904c0a173c887b25e73f20c3c2fdb073818c06f4268"),
}
# (question, sql, measure name, unit, group name or None, additive)
_TRACK_SALES = "FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId "
CASES = {
    "chinook": [
        ("How many customers are there?", "SELECT COUNT(*) FROM Customer", "Customers", "customers", None, True),
        ("How many tracks are there in each genre?", "SELECT g.Name, COUNT(*) FROM Track t JOIN Genre g ON g.GenreId=t.GenreId"
         " GROUP BY g.Name ORDER BY 2 DESC LIMIT 6", "Tracks", "tracks", "genre", True),
        ("What are invoice sales by billing country?", "SELECT BillingCountry, ROUND(SUM(Total),2) FROM Invoice"
         " GROUP BY 1 ORDER BY 2 DESC LIMIT 5", "Invoice sales", "", "country", True),
        ("What were invoice sales by year?", "SELECT strftime('%Y', InvoiceDate), ROUND(SUM(Total),2) FROM Invoice"
         " GROUP BY 1 ORDER BY 1", "Invoice sales", "", "year", True),
        ("How many invoices were there by year?", "SELECT strftime('%Y', InvoiceDate), COUNT(*) FROM Invoice GROUP BY 1"
         " ORDER BY 1", "Invoices", "invoices", "year", True),
        ("How many tracks are there by media type?", "SELECT m.Name, COUNT(*) FROM Track t JOIN MediaType m ON"
         " m.MediaTypeId=t.MediaTypeId GROUP BY 1 ORDER BY 2 DESC", "Tracks", "tracks", "media type", True),
        ("What is the average invoice total by country?", "SELECT BillingCountry, ROUND(AVG(Total),2) FROM Invoice WHERE"
         " BillingCountry IN ('Chile','Hungary','Ireland','Brazil') GROUP BY 1 ORDER BY 2 DESC", "Average invoice total", "",
         "country", False),
    ],
    "northwind": [
        ("How many products are in each category?", "SELECT c.CategoryName, COUNT(*) FROM Products p JOIN Categories c ON"
         " c.CategoryID=p.CategoryID GROUP BY 1 ORDER BY 2 DESC", "Products", "products", "category", True),
        ("How many orders were shipped to each country?", "SELECT ShipCountry, COUNT(*) FROM Orders GROUP BY 1"
         " ORDER BY 2 DESC LIMIT 5", "Orders", "orders", "country", True),
        ("How many orders were there by year?", "SELECT strftime('%Y', OrderDate), COUNT(*) FROM Orders GROUP BY 1 ORDER BY 1",
         "Orders", "orders", "year", True),
        ("How many customers are there?", "SELECT COUNT(*) FROM Customers", "Customers", "customers", None, True),
        ("How many customers are in each of Germany, France and the UK?", "SELECT Country, COUNT(*) FROM Customers WHERE"
         " Country IN ('Germany','France','UK') GROUP BY 1 ORDER BY 2 DESC", "Customers", "customers", "country", True),
        ("What is the average product price by category?", "SELECT c.CategoryName, ROUND(AVG(p.UnitPrice),2) FROM Products p"
         " JOIN Categories c ON c.CategoryID=p.CategoryID GROUP BY 1 ORDER BY 2 DESC LIMIT 4", "Average product price", "",
         "category", False),
    ],
    "sakila": [
        ("How many films are there by rating?", "SELECT rating, COUNT(*) FROM film GROUP BY 1 ORDER BY 2 DESC", "Films",
         "films", "rating", True),
        ("How many films are in each category?", "SELECT c.name, COUNT(*) FROM film_category f JOIN category c ON"
         " c.category_id=f.category_id GROUP BY 1 ORDER BY 2 DESC LIMIT 5", "Films", "films", "category", True),
        ("How many rentals were there by month?", "SELECT strftime('%Y-%m', rental_date), COUNT(*) FROM rental GROUP BY 1"
         " ORDER BY 1", "Rentals", "rentals", "month", True),
        ("What were payments by month?", "SELECT strftime('%Y-%m', payment_date), ROUND(SUM(amount),2) FROM payment GROUP BY 1"
         " ORDER BY 1", "Payments", "", "month", True),
        ("How many actors are there?", "SELECT COUNT(*) FROM actor", "Actors", "actors", None, True),
        ("What are payments by store?", "SELECT 'Store ' || s.store_id, ROUND(SUM(p.amount),2) FROM payment p JOIN staff s ON"
         " s.staff_id=p.staff_id GROUP BY 1 ORDER BY 2 DESC", "Payments", "", "store", True),
        ("What is the average rental rate by rating?", "SELECT rating, ROUND(AVG(rental_rate),2) FROM film GROUP BY 1"
         " ORDER BY 2 DESC", "Average rental rate", "", "rating", False),
    ],
}
CHECK = av.VerifierSettings(1200, Decimal(), Decimal(), 2, 2)


def fetch(url: str, path: Path, sha: str) -> Path:
    if not path.exists():
        urllib.request.urlretrieve(url, path)
    with path.open("rb") as handle:
        found = hashlib.file_digest(handle, "sha256").hexdigest()
    if found != sha:
        raise SystemExit(f"wrong hash for {url}: {found}")
    return path


def item_of(database: sqlite3.Connection, case: tuple) -> rw.ResultInput:
    _question, sql, measure, unit, group, additive = case
    found = database.execute(sql).fetchall()
    rows = []
    for record in found:
        label, value = (measure, record[0]) if group is None else (str(record[0]), record[1])
        raw = value if isinstance(value, int) else Decimal(str(value))
        claim = av.ClaimRecord("c", measure, raw, unit, label=label)
        rows.append({"label": label, "value": av._shown(claim, CHECK), "raw_value": raw, "unit": unit, "metric": measure,
                     "additive": additive, "summable": additive})
    return rw.ResultInput(rows=tuple(rows), period="all dates", source="practice database", verifier_settings=CHECK,
                          measures=(measure,), groups=(group,) if group else ())


def first_refused(text: str, item: rw.ResultInput) -> str:
    """The first sentence the guard could not prove (read with the sentences before it)."""
    said = ""
    for sentence in rw.sentences_of(text):
        said = f"{said} {sentence}".strip()
        if not rw.validate_wording(said, item, 99):
            return sentence
    return ""


def main() -> None:
    name = sys.argv[1]
    data = ROOT / "wording-data"
    data.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    with zipfile.ZipFile(fetch(LLAMA[0], data / "llama.zip", LLAMA[1])) as archive:
        archive.extractall(data / "llama")
    exe = next((data / "llama").rglob("llama-server.exe"))
    model = fetch(MODEL[0], data / "model.gguf", MODEL[1])
    database = sqlite3.connect(fetch(DATABASES[name][0], data / f"{name}.db", DATABASES[name][1]))
    database.text_factory = lambda raw: raw.decode("utf-8", "replace")
    with (OUT / f"{name}.server.log").open("wb") as log:
        server = subprocess.Popen([str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(PORT), "--jinja", "-c", "8192",
                                   "-t", "4", "--parallel", "1", "--offline"], stdout=log, stderr=subprocess.STDOUT)
    records = []
    try:
        client = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=600, trust_env=False)
        for _ in range(600):
            try:
                if client.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        settings = rw.WordingSettings(enabled=True, timeout_ms=120000, max_sentences=4, retry_limit=0)
        for case in CASES[name]:
            item = item_of(database, case)
            prompt, system = rw.prompt_of(item, settings)
            began = time.monotonic()
            response = client.post("/v1/chat/completions", json={
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "temperature": 0, "seed": 1, "max_tokens": 400, "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema", "json_schema": {"name": "result_wording", "strict": True, "schema": {
                    "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
                    "additionalProperties": False}}}})
            seconds = round(time.monotonic() - began, 1)
            content = response.json()["choices"][0]["message"]["content"]
            try:
                text = json.loads(content)["text"]
            except (ValueError, KeyError):
                text = content
            passed = rw.validate_wording(text, item, 4)
            records.append({"database": name, "question": case[0], "rows": [[r["label"], r["value"]] for r in item.rows],
                            "text": text, "passed": passed, "refused": "" if passed else first_refused(text, item),
                            "seconds": seconds})
            print(json.dumps(records[-1], ensure_ascii=True), flush=True)
            (OUT / f"{name}.json").write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")
    finally:
        server.kill()


if __name__ == "__main__":
    main()
