"""Core check: one command that drives the STARTED app in a real browser across one database,
or combines the three parallel database results (northwind, chinook, excel) into one table.

Usage:
    python -u scripts/corecheck/run.py --database northwind --out out/northwind
    python -u scripts/corecheck/run.py --combine out --out out/summary
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import html
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
import types
import zipfile
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(REPO), str(REPO / "scripts" / "web"), str(REPO / "scripts" / "result")]
ONLY = os.environ.get("CORECHECK_ONLY", "")  # "names": only the name path after the users are made (while building it)

import names as names_path  # noqa: E402
import real_start as real  # noqa: E402
import result_test as rt  # noqa: E402

DIALECT = os.environ.get("CORECHECK_DIALECT", "")  # "sqlite" / "sql_server": the SQL Server proof (scripts/sqlserver)
if DIALECT:
    sys.path[:0] = [str(REPO / "scripts" / "sqlserver"), str(REPO / "scripts" / "demo")]

SETTINGS, _STRINGS = rt._config()
QUESTIONS_FILE = HERE / "questions.yaml"
STEPS = ("choose_model", "connect", "build_1", "ai_learns_1", "build_2_unchanged", "meanings_unchanged", "understood_accept", "user_with_rights", "no_rights",
         "sentences_20", "followups_5", "update", "ask_after_update", "restart_ask", "personal_leaks")
NO_RIGHTS_ROLE = "no_access"
NO_RIGHTS_USER = "no_access_one"
READER_ROLE = "reader"
READER_USER = "reader_one"
TRUE_REASONS = ("you may see", "no right", "not allowed", "no access", "permission")
EXCEL_CANARIES = (
    "canary-alice@example.invalid",
    "canary-bob@example.invalid",
    "canary-carol@example.invalid",
    "+44-20-7946-0199",
)


def make_excel_and_mirror(xlsx_path: Path, sqlite_path: Path) -> list[str]:
    """Create a small two-sheet Excel workbook with a personal email column and an independent SQLite mirror."""
    from openpyxl import Workbook

    products = [
        ("Apple", "Fruits", 2.50),
        ("Pear", "Fruits", 3.00),
        ("Carrot", "Vegetables", 1.25),
        ("Potato", "Vegetables", 1.00),
        ("Bread", "Bakery", 4.00),
    ]
    regions = ("North", "South", "East", "West")
    emails = (
        "canary-alice@example.invalid",
        "canary-bob@example.invalid",
        "canary-carol@example.invalid",
    )
    sales_rows = []
    for i in range(1, 41):
        prod = products[(i - 1) % len(products)]
        region = regions[(i - 1) % len(regions)]
        qty = (i % 7) + 1
        rev = round(qty * prod[2] * 10, 2)
        day = dt.date(2026, 1 + (i % 3), 1 + (i % 27)).isoformat()
        email = emails[i % len(emails)]
        sales_rows.append((i, day, region, prod[0], qty, rev, email))

    book = Workbook()
    ws = book.active
    ws.title = "Sales"
    ws.append(["sale_id", "sale_date", "region", "product", "quantity", "revenue", "customer_email"])
    for row in sales_rows:
        ws.append(list(row))
    wp = book.create_sheet("Products")
    wp.append(["product", "category", "unit_price"])
    for row in products:
        wp.append(list(row))
    book.save(xlsx_path)

    with contextlib.closing(sqlite3.connect(sqlite_path)) as conn, conn:
        conn.execute("CREATE TABLE Sales (sale_id INTEGER, sale_date TEXT, region TEXT, product TEXT, "
                     "quantity INTEGER, revenue REAL, customer_email TEXT)")
        conn.execute("CREATE TABLE Products (product TEXT, category TEXT, unit_price REAL)")
        conn.executemany("INSERT INTO Sales VALUES (?,?,?,?,?,?,?)", sales_rows)
        conn.executemany("INSERT INTO Products VALUES (?,?,?)", products)
    return list(EXCEL_CANARIES)


def append_excel_and_mirror(xlsx_path: Path, sqlite_path: Path) -> None:
    from openpyxl import load_workbook

    new_row = [41, "2026-04-15", "North", "Apple", 5, 125.0, "canary-alice@example.invalid"]
    book = load_workbook(xlsx_path)
    book["Sales"].append(new_row)
    book.save(xlsx_path)
    with contextlib.closing(sqlite3.connect(sqlite_path)) as conn, conn:
        conn.execute("INSERT INTO Sales VALUES (?,?,?,?,?,?,?)", new_row)


def collect_db_canaries(database: str, sqlite_path: Path) -> list[str]:
    """Read a handful of real personal values (phones/emails/addresses) directly from the source DB for leak scanning."""
    queries = {
        "northwind": [
            "SELECT HomePhone FROM Employees WHERE HomePhone IS NOT NULL LIMIT 10",
            "SELECT Address FROM Employees WHERE Address IS NOT NULL LIMIT 10",
            "SELECT Phone FROM Customers WHERE Phone IS NOT NULL LIMIT 15",
            "SELECT Address FROM Customers WHERE Address IS NOT NULL LIMIT 15",
        ],
        "chinook": [
            "SELECT Email FROM Customer WHERE Email IS NOT NULL LIMIT 15",
            "SELECT Phone FROM Customer WHERE Phone IS NOT NULL LIMIT 10",
            "SELECT Address FROM Customer WHERE Address IS NOT NULL LIMIT 10",
        ],
    }
    found: list[str] = []
    if database not in queries:
        return list(EXCEL_CANARIES)
    with contextlib.closing(sqlite3.connect(sqlite_path)) as conn:
        for sql in queries[database]:
            try:
                for (val,) in conn.execute(sql).fetchall():
                    s = str(val).strip()
                    if len(s) >= 6:
                        found.append(s)
            except sqlite3.Error:
                pass
    return found


def query_scalar(sqlite_path: Path, sql: str) -> Any:
    with contextlib.closing(sqlite3.connect(sqlite_path)) as conn:
        row = conn.execute(sql).fetchone()
    return row[0] if row else None


class _Done(Exception):
    """CORECHECK_ONLY: the part asked for has run."""


def true_reason(text: str) -> bool:
    """The reason a person without rights must read: it is about what they may see, not "no data connected"."""
    low = text.casefold()
    return any(hint in low for hint in TRUE_REASONS) and str(real.text("UI-NO-DATA")).casefold() not in low


def wait_for_build(timeout: float = 600.0) -> str:
    began = time.monotonic()
    state = ""
    while time.monotonic() - began < timeout:
        state = str(real.build_state().get("state"))
        if state not in ("running", "None", ""):
            return state
        time.sleep(1.5)
    return state or "timeout"


def install_local_model_assets(work: Path) -> str:
    """Download the pinned Qwen3-4B GGUF into the app's own model_folder and llama-server into autorag_staging."""
    from autorag import app_main
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    folder_name = str(svc.engine_setting("app_model", "model_folder"))
    model_dir = app_main.app_root(svc) / folder_name
    model_dir.mkdir(parents=True, exist_ok=True)
    model_file = str(SETTINGS["model_file"])
    model_path = model_dir / model_file
    if not model_path.exists():
        real.fetch(str(SETTINGS["model_url"]), model_path, str(SETTINGS["model_sha256"]))
    llama_dir = REPO / "autorag_staging" / "llama_cpp"
    if not (llama_dir / "llama-server.exe").exists():
        zip_path = work / "llama.zip"
        real.fetch(real.LLAMA_ZIP_URL, zip_path, real.LLAMA_ZIP_SHA256)
        extract_dir = work / "llama"
        with zipfile.ZipFile(zip_path) as packed:
            packed.extractall(extract_dir)
        src_dir = next(extract_dir.rglob("llama-server.exe")).parent
        shutil.copytree(src_dir, llama_dir, dirs_exist_ok=True)
    return model_file


ASKED: list[float] = []  # seconds of every question of this run


def fill_sql(page, url: str, database: str, username: str) -> None:
    """The administrator types the SQL Server connection into its own form and presses Test and save."""
    import sqlsrv

    page.goto(url + "/admin/sources?add=1&kind=sql_server")
    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
    for name, value in (("name", database), ("server", sqlsrv.HOST), ("port", str(sqlsrv.PORT)), ("database", database),
                        ("username", username), ("tls_cafile", sqlsrv.CA), ("expected_hostname", "localhost"),
                        ("password", sqlsrv.PASSWORDS[username])):
        page.fill(f"#sql-source-form input[name={name}]", value)
    with page.expect_navigation(timeout=300000):
        page.click("#sql-source-form button[type=submit]")


def ask_question(page, question: str, timeout_ms: int = 240000) -> tuple[str, str, str]:
    """A person types on the open chat page and presses Ask. Returns (kind, answer text, whole card).
    kind: "result" (an answer), "refusal", "ask-back" or "error" (no card at all)."""
    before = page.locator("#answer article").count()
    page.fill("#question", question)
    began = time.monotonic()
    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=timeout_ms):
        page.click("form:has(#question) button[type=submit]")
    try:
        page.wait_for_function("n => document.querySelectorAll('#answer article').length > n", arg=before, timeout=30000)
    except Exception:  # noqa: BLE001 - an error card has no article
        body = page.inner_text("body")
        return "error", body[:400], body
    ASKED.append(time.monotonic() - began)
    print(f"ASKED seconds={ASKED[-1]:.1f} | {question}", flush=True)
    article = page.locator("#answer article").last
    card = article.locator(".turn-answer")
    classes = (card.get_attribute("class") or "").split()
    kind = next((k for k in ("result", "refusal", "ask-back") if k in classes), "refusal")
    if question not in (article.locator(".turn-question").text_content() or "") and "protected" not in (article.text_content() or "") \
            and "this information was closed" not in (article.text_content() or ""):  # its question is hidden on purpose
        raise RuntimeError("the newest card does not belong to the typed question")
    said = article.locator(".answer-text, .answer-table")
    answer = "\n".join(said.all_inner_texts()) if said.count() else card.inner_text()
    CARDS.append([question, article.inner_text()])  # what a person reads, kept as text
    return kind, answer, article.text_content() or ""


# the buttons of a question back that offer no reading
CARDS: list[list[str]] = []  # (what was typed or pressed, the card as read)
NOT_A_READING = ("none of these", "no, something else")
# how a sentence ended, in the order of the table's columns
VERDICTS = ("right", "one_click", "several", "refused", "wrong")


def offered(page) -> list[int]:
    """The places of the newest card's buttons that offer a reading."""
    buttons = page.locator("#answer article").last.locator(".choices button")
    return [i for i in range(buttons.count()) if buttons.nth(i).inner_text().strip().casefold() not in NOT_A_READING]


def press(page, place: int, timeout_ms: int = 240000) -> tuple[str, str, str]:
    """A person presses one button of the newest card. Returns (kind, answer text, whole card) of what comes."""
    before = page.locator("#answer article").count()
    pressed = page.locator("#answer article").last.locator(".choices button").nth(place).inner_text()
    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=timeout_ms):
        page.locator("#answer article").last.locator(".choices button").nth(place).click()
    page.wait_for_function("n => document.querySelectorAll('#answer article').length > n", arg=before, timeout=30000)
    article = page.locator("#answer article").last
    card = article.locator(".turn-answer")
    classes = (card.get_attribute("class") or "").split()
    kind = next((k for k in ("result", "refusal", "ask-back") if k in classes), "refusal")
    said = article.locator(".answer-text, .answer-table")
    answer = "\n".join(said.all_inner_texts()) if said.count() else card.inner_text()
    CARDS.append([f"(pressed) {pressed}", article.inner_text()])
    return kind, answer, article.text_content() or ""


def store_state(meanings: bool) -> dict[str, str]:
    """What a Build stores, as the product's own second-Build test compares it: items, layer (without its key), hidden names."""
    from autorag.engine import knowledge_build as kb
    from autorag.engine import knowledge_layer as kl

    store = rt._app_data()[5]  # noqa: SLF001
    generation = store.active_generation()
    with store.reader_for(generation) as reader:
        found = {f"item {i.item_id}": json.dumps([i.content, i.usable], sort_keys=True, default=str) for i in reader.read_items()
                 if meanings or i.kind != kl.SUGGESTION_KIND}
    layer = store.gen_dir(generation) / "layer.json"
    if meanings and layer.exists():
        for name, source in json.loads(layer.read_text(encoding="utf-8"))["sources"].items():
            source.pop("key", None)  # reading time and generation number
            found[f"layer {name}"] = json.dumps(source, sort_keys=True)
    found["hidden names"] = json.dumps(sorted(kb.read_hidden_names(store, generation)))
    return found


def differences(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def page_words(page, url: str, path: str) -> str:
    """A page as read, folded parts included, without dates, times and tokens."""
    page.goto(url + path)
    if path == "/admin/data" and page.locator("#understood-review").count():
        text = page.locator("#understood-review").text_content() or ""
        text = re.sub(r"\d{4}-\d{2}-\d{2}[T ]?[\d:.+]*|\d{1,2} [A-Z][a-z]{2} \d{4},?( \d{1,2}:\d{2}(:\d{2})?)?|\d{1,2}:\d{2}(:\d{2})?", "", text)
        return " ".join(text.split())
    text = page.locator("main" if page.locator("main").count() else "body").text_content() or ""
    text = re.sub(r"\d{4}-\d{2}-\d{2}[T ]?[\d:.+]*|\d{1,2} [A-Z][a-z]{2} \d{4},?( \d{1,2}:\d{2}(:\d{2})?)?|\d{1,2}:\d{2}(:\d{2})?", "", text)
    return " ".join(text.split())


def wait_learned(page, url: str, limit: float) -> tuple[bool, str]:
    """The AI learns meanings after a Build; a person reads "Meanings: d of t tables" on the understood page.
    (all learned, what the page said). The count stays unshown for minutes while it works, so only the limit ends the wait."""
    began = time.monotonic()
    page.goto(url + "/admin/understood")
    button = page.locator("form[action='/admin/understood/learn'] button")  # the learning waits while the app is used
    if button.count():
        with page.expect_navigation():
            button.first.click()
    while True:
        said = page_words(page, url, "/admin/understood")
        found = re.search(r"(?:Meanings|learning words): (\d+) of (\d+) tables", said)
        now = found.group(0) if found else "not learned yet"
        if found and found.group(1) == found.group(2):
            time.sleep(20)  # the publish follows the last table
            return True, now
        if time.monotonic() - began >= limit:
            return False, now
        time.sleep(15)


def run_database(database: str, out: Path, ai: str) -> int:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    spec = (yaml.safe_load((REPO / "scripts" / "sqlserver" / "shop.yaml").read_text(encoding="utf-8")) if database == "shop"
            else yaml.safe_load(QUESTIONS_FILE.read_text(encoding="utf-8"))[database])
    server = DIALECT == "sql_server"
    names_spec = spec.get("names")
    if server and names_spec:  # a server names a table with its schema, on the pages too
        names_spec = {**names_spec, "table": (os.environ.get("SQLSERVER_SCHEMA") or "dbo") + "." + names_spec["table"]}
    if ONLY and not names_spec:
        (out / "result.json").write_text(json.dumps({"database": database, "red": False, "red_reasons": [], "steps": []}),
                                         encoding="utf-8")
        return 0
    work = Path(tempfile.mkdtemp(prefix=f"corecheck-{database}-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    os.environ["PYTHONUTF8"] = "1"
    if os.environ.get("LOCALAPPDATA"):  # the browsers stay where "playwright install" put them
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")

    steps: list[dict[str, Any]] = []
    seen_texts: list[tuple[str, str]] = []
    red_reasons: list[str] = []
    admin_user = str(SETTINGS["admin_username"])
    admin_pass = "Aa1-" + secrets.token_urlsafe(18)
    norights_pass = "Bb2-" + secrets.token_urlsafe(18)
    norights_chosen = "Cc3-" + secrets.token_urlsafe(18)
    reader_pass = "Dd4-" + secrets.token_urlsafe(18)
    reader_chosen = "Ee5-" + secrets.token_urlsafe(18)
    real.SECRETS.extend([admin_pass, norights_pass, norights_chosen, reader_pass, reader_chosen])

    def add_step(step: str, right: int, wrong: int, refused: int, seconds: float, note: str = "", fatal: bool = False,
                 one_click: int = 0, several: int = 0) -> None:
        steps.append({
            "one_click": int(one_click),
            "several": int(several),
            "database": database,
            "step": step,
            "right": int(right),
            "wrong": int(wrong),
            "refused": int(refused),
            "seconds": round(float(seconds), 2),
            "note": real.redact(note)[:400],
        })
        real.say(f"STEP {database} {step}: right={right} wrong={wrong} refused={refused} s={seconds:.2f} {note[:160]}")
        if fatal:
            red_reasons.append(f"{step}: {note}")

    def keep_text(where: str, page) -> None:
        with contextlib.suppress(Exception):
            seen_texts.append((where, html.unescape(page.content())))  # folded parts included

    def snap(page, name: str) -> None:
        try:
            page.screenshot(path=str(out / f"{name}.png"), full_page=True)
        except Exception as exc:  # noqa: BLE001
            real.say(f"no picture {name}: {type(exc).__name__}")
        keep_text(name, page)

    def score(page, ids: str, question: str, expected: Any, again: str = "") -> tuple[str, str]:
        """One sentence: (verdict of VERDICTS, note). expected None = it must be refused. A card offering readings has its
        button pressed and the number compared; with several buttons each is tried (the question typed again before the
        next one, on a fresh page when `again` is its address) until one gives the right number."""
        try:
            kind, answer, whole = ask_question(page, question)
        except Exception as exc:  # noqa: BLE001
            return "refused", f"{ids}({type(exc).__name__})"
        seen_texts.append((ids, whole))
        if expected is None:
            if kind == "result":
                return "wrong", f"{ids}(must be refused, got {answer[:60]!r})"
            return ("right", "") if kind != "error" else ("refused", f"{ids}(error page)")
        if kind == "result":
            return ("right", "") if real.shows(answer, expected) else ("wrong", f"{ids}(want {expected}, got {answer[:60]!r})")
        if kind != "ask-back":
            return "refused", f"{ids}({kind})"
        places, numbers = offered(page), []
        for turn, place in enumerate(places):
            try:
                if turn:
                    if again:
                        page.goto(again)
                    ask_question(page, question)
                kind, answer, whole = press(page, place)
            except Exception as exc:  # noqa: BLE001
                return "refused", f"{ids}(click: {type(exc).__name__})"
            seen_texts.append((ids, whole))
            if kind != "result":
                continue
            if real.shows(answer, expected):
                verdict = "one_click" if len(places) == 1 else "several"
                return verdict, f"{ids}({verdict}: button {turn + 1} of {len(places)})"
            numbers.append(answer[:60])
        if numbers:
            return "wrong", f"{ids}(after the click: want {expected}, got {numbers!r})"
        return "refused", f"{ids}(card without a number)"

    def submit(page, selector: str, timeout: int = 300000) -> None:
        with page.expect_navigation(timeout=timeout):
            page.click(selector, timeout=timeout)
        page.wait_for_load_state("load")

    sqlite_path = work / "source.sqlite"
    excel_path = work / "orchard_sales.xlsx"
    if database == "excel":
        canaries = make_excel_and_mirror(excel_path, sqlite_path)
    elif database == "shop":
        import data as demo

        demo.make_database(sqlite_path)
        canaries = list(EXCEL_CANARIES)
    else:
        rt._download_source(rt._read_yaml(REPO / spec["source_yaml"]), sqlite_path, SETTINGS)
        canaries = collect_db_canaries(database, sqlite_path)
    if server:
        import sqlsrv

        sqlsrv.load(sqlite_path, database)
        real.SECRETS.extend(sqlsrv.PASSWORDS.values())
        (out / "types.txt").write_text("\n".join(sqlsrv.TYPES_MADE), encoding="utf-8")

    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    log_path = work / "server.log"
    app = real.App(log_path, url)

    try:
        # Install pinned 4B model into the app's own model folder before starting the app
        model_file = install_local_model_assets(work)
        app.start(float(SETTINGS["startup_timeout_seconds"]))

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1100, "height": 800})
            page = ctx.new_page()
            page.set_default_timeout(120000)

            # 0. First run & sign in
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            real.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", admin_user)
            page.fill("#password", admin_pass)
            page.fill("#confirm", admin_pass)
            submit(page, "button[type=submit]")
            real.sign_in_on(page, url, admin_user, admin_pass)

            # 1. Choose AI model on /admin/model
            t_step = time.monotonic()
            page.goto(url + "/admin/model")
            model_ok = False
            try:
                if page.locator("select[name=model_file] option").count() > 0:
                    page.select_option("select[name=model_file]", model_file)
                    submit(page, "form[action='/admin/model/test'] button")
                    deadline = time.monotonic() + 300
                    while time.monotonic() < deadline:
                        page.goto(url + "/admin/model")
                        if "Status: Ready" in page.inner_text("body"):
                            model_ok = True
                            break
                        time.sleep(3)
                snap(page, "01-model")
                add_step("choose_model", int(model_ok), int(not model_ok), 0, time.monotonic() - t_step,
                         "model ready" if model_ok else "model not ready after test", fatal=not model_ok)
            except Exception as exc:  # noqa: BLE001
                snap(page, "01-model")
                add_step("choose_model", 0, 1, 0, time.monotonic() - t_step, f"{type(exc).__name__}: {exc}", fatal=True)

            # every core check runs twice: with the AI answering no question (as shipped) and answering
            t_step = time.monotonic()
            page.goto(url + "/admin/model")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # the AI settings are folded
            page.select_option("select[name=answers_questions]", ai)
            submit(page, "form.answer-switch button")  # the page's own switch and its button
            page.goto(url + "/admin/model")
            set_to = page.input_value("select[name=answers_questions]")
            add_step("ai_answers", int(set_to == ai), int(set_to != ai), 0, time.monotonic() - t_step, f"AI answers {set_to}",
                     fatal=set_to != ai)

            # 2. Connect on /admin/sources
            t_step = time.monotonic()
            connect_ok = False
            try:
                if database == "excel":
                    page.goto(url + "/admin/sources?kind=excel")
                    page.locator("#connect details summary").click()
                    page.fill("#excel-workbook-path", f'"{excel_path}"')
                    submit(page, "form[action='/admin/sources/excel/path-preview'] button")
                    snap(page, "02a-connect-check")
                    submit(page, "form[action='/admin/sources/excel/confirm'] button")
                    connect_ok = "orchard_sales" in page.inner_text("body") or "Sales" in page.inner_text("body")
                elif server:
                    page.goto(url + "/admin/sources?kind=sql_server")
                    off = page.locator("#sql-source-form").count() == 0 and real.text("UI-SOURCE-SQL-LOCKED") in page.inner_text("body")
                    add_step("off_by_default", int(off), int(not off), 0, 0.0, f"no form and the reason: {off}", fatal=not off)
                    page.goto(url + "/admin/model")
                    page.select_option("select[name=sql_server_enabled]", "on")
                    submit(page, "form[action='/admin/model/sql-server'] button")
                    fill_sql(page, url, database, sqlsrv.WRITER)
                    body = page.inner_text("body")
                    seen_texts.append(("write_account", body))
                    said = real.text("UI-SOURCE-TEST-WRITE") in body
                    add_step("write_account_refused", int(said), int(not said), 0, 0.0, f"refusal shown: {said}", fatal=not said)
                    fill_sql(page, url, database, sqlsrv.READER)
                    seen_texts.append(("connect", page.inner_text("body")))
                    snap(page, "02a-connect-check")
                    connect_ok = real.text("UI-SOURCE-TEST-OK") in page.inner_text("body")
                else:
                    real.fill_connection(page, url, database, sqlite_path)
                    snap(page, "02a-connect-check")
                    page.goto(url + "/admin/sources")
                    connect_ok = database in page.inner_text("body") or page.locator(".source-primary").count() > 0
                snap(page, "02-connect")
                add_step("connect", int(connect_ok), int(not connect_ok), 0, time.monotonic() - t_step,
                         "connected" if connect_ok else "connection missing on page", fatal=not connect_ok)
            except Exception as exc:  # noqa: BLE001
                snap(page, "02-connect")
                add_step("connect", 0, 1, 0, time.monotonic() - t_step, f"{type(exc).__name__}: {exc}", fatal=True)
                raise

            # 3. First Build
            def build() -> str:
                page.goto(url + "/admin/sources?select=all")
                if page.locator("form[action='/admin/sources/choice'] button").count() > 0:
                    submit(page, "form[action='/admin/sources/choice'] button")
                page.goto(url + "/admin/data")
                submit(page, "form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button")
                state = wait_for_build(timeout=900)
                page.goto(url + "/admin/data")
                return state

            t_step = time.monotonic()
            state_1 = build()
            snap(page, "03-build")
            ok_1 = state_1 == "ready"
            add_step("build_1", int(ok_1), int(not ok_1), 0, time.monotonic() - t_step, f"state={state_1}", fatal=not ok_1)
            if not ok_1:
                raise RuntimeError(f"First build failed: {state_1}")

            t_step = time.monotonic()
            limit = float(yaml.safe_load(QUESTIONS_FILE.read_text(encoding="utf-8"))["settings"]["learn_limit_seconds"])
            limit = float(os.environ.get("CORECHECK_LEARN_SECONDS") or limit)
            full, learned = wait_learned(page, url, limit)
            add_step("ai_learns_1", int(full), 0, 0, time.monotonic() - t_step,
                     learned if full else f"NOT FINISHED within {limit:.0f} s ({learned}); went on without it")

            # 4. Second Build without change (nothing may change)
            t_step = time.monotonic()
            # not finished: the understood page and the meanings change by themselves, so they cannot be compared
            compared = ("/admin/understood", "/admin/data") if full else ("/admin/data",)
            pages_1 = {p: page_words(page, url, p) for p in compared}
            stored_1 = store_state(full)
            page.goto(url + "/admin/data")
            submit(page, "form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button")
            state_2 = wait_for_build(timeout=900)
            page.goto(url + "/admin/data")
            snap(page, "04-build-second")
            learned_2 = wait_learned(page, url, limit)[1] if full else "AI still learning"
            pages_2 = {p: page_words(page, url, p) for p in pages_1}
            changed_pages = [p for p in pages_1 if pages_1[p] != pages_2[p]]
            changed = differences(stored_1, store_state(full))
            unchanged = state_2 == "ready" and not changed and not changed_pages
            for p in changed_pages:
                name = p.rsplit("/", 1)[1]
                (out / f"second-build-{name}.txt").write_text(f"BEFORE\n{pages_1[p]}\n\nAFTER\n{pages_2[p]}\n", encoding="utf-8")
            add_step("build_2_unchanged", int(unchanged), int(not unchanged), 0, time.monotonic() - t_step,
                     f"state={state_2} changed pages={changed_pages} stored={len(changed)} {changed[:3]} {learned_2}",
                     fatal=not unchanged)
            add_step("meanings_unchanged", int(full and unchanged), int(full and not unchanged), 0, 0.0,
                     "compared with build_2_unchanged" if full else "NOT CHECKED: the AI had not finished learning")

            # 5. Page "This is what I understood": accept (Yes to every open question the page shows)
            t_step = time.monotonic()
            accepted = 0
            try:
                page.goto(url + "/admin/understood")
                snap(page, "05-understood")
                tried: set[str] = set()
                while True:
                    cards = page.locator("article.u-doubt:visible")
                    keys = [cards.nth(i).get_attribute("data-doubt") for i in range(cards.count())]
                    key = next((k for i, k in enumerate(keys) if k not in tried
                                and cards.nth(i).locator(".u-buttons button:not(.secondary)").count()), None)
                    if key is None or len(tried) >= 60:
                        break
                    tried.add(key)
                    with page.expect_navigation():
                        page.locator(f'article.u-doubt[data-doubt="{key}"] .u-buttons button:not(.secondary)').click()
                    accepted += 1
                    page.goto(url + "/admin/understood")
                snap(page, "06-understood-after")
                add_step("understood_accept", int(not keys), 0, int(bool(keys)), time.monotonic() - t_step,
                         f"yes={accepted} still open={len(keys)}", fatal=bool(keys))  # an open question left is red
            except Exception as exc:  # noqa: BLE001
                snap(page, "06-understood-after")
                add_step("understood_accept", 0, 1, 0, time.monotonic() - t_step,
                         f"yes={accepted} {type(exc).__name__}: {exc}", fatal=True)

            def run_update() -> bool:
                page.goto(url + "/admin/update")
                rows = page.locator("#update-panel tbody tr")
                before = (rows.count(), rows.first.text_content() if rows.count() else "")
                with page.expect_navigation():
                    page.click("form[action='/admin/update/run'] button")
                deadline = time.monotonic() + 600
                while time.monotonic() < deadline:
                    time.sleep(3)
                    page.goto(url + "/admin/update")
                    now = (rows.count(), rows.first.text_content() if rows.count() else "")
                    if now[0] and now != before:
                        return rows.first.locator("td").first.text_content().strip() == real.text("UI-ADMIN-UPDATE-OK")
                return False

            def publish() -> str:
                """Users get in only after Publish, so the admin goes the last steps as a person does: own rights, one
                update, the check, Publish. "" = published, else what the page says."""
                page.goto(url + "/admin/users")
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                own = page.locator("tr#my-account td").nth(1).inner_text().split(",")[0].strip()
                mine = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{own}']"))
                with page.expect_navigation():
                    mine.locator("button[name=all_source]").click()
                if not run_update():
                    return "the update did not end as completed"
                page.goto(url + "/admin/setup/check")
                submit(page, "form[action='/admin/setup/check'] button")
                checked = " ".join(page.inner_text("main").split())
                page.goto(url + "/admin/setup/publish")
                button = page.locator("form[action='/admin/publish'] button")
                if button.count() != 1 or not button.is_enabled():
                    snap(page, "06b-publish-blocked")
                    return f"blocked: {' '.join(page.inner_text('main').split())[:300]} CHECK: {checked[:600]}"
                submit(page, "form[action='/admin/publish'] button")
                page.goto(url + "/admin/setup/publish")
                snap(page, "06b-published")
                return "" if page.locator("form[action='/admin/publish']").count() == 0 else "Publish did not take"

            # 6. Two users made on the users page: one with every table ticked (asks all sentences), one with none
            def make_user(role: str, name: str, temporary: str, chosen: str, every_table: bool, without: str = ""):
                page.goto(url + "/admin/users")
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                role_form = "form[action='/admin/roles/create']"
                page.fill(role_form + " input[name=role]", role)
                submit(page, role_form + " button[type=submit]")
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                user_form = "form[action='/admin/users/create']"
                page.fill(user_form + " input[name=username]", name)
                page.select_option(user_form + " select[name=role]", role)
                page.fill(user_form + " input[name=temporary_password]", temporary)
                submit(page, user_form + " button[type=submit]")
                ticked = 0
                if every_table:
                    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                    rights = page.locator("form[action='/admin/rights']").filter(
                        has=page.locator(f"input[name=role][value='{role}']"))
                    boxes = rights.locator("input[type=checkbox][name^='r:']")
                    ticked = boxes.count()
                    for i in range(ticked):
                        box = boxes.nth(i).get_attribute("name") or ""
                        # `without` a table: not that one, and not the box of the whole source
                        if without and (box.endswith("/" + without.replace(".", "/")) or "/" not in box):
                            continue
                        boxes.nth(i).check()
                    with page.expect_navigation():
                        rights.locator("button[type=submit]").click()
                    snap(page, "06a-rights-given")
                new_page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
                new_page.set_default_timeout(120000)
                real.sign_in_on(new_page, url, name, temporary)
                if new_page.locator("#current_password").count() > 0:
                    new_page.fill("#current_password", temporary)
                    new_page.fill("#password", chosen)
                    new_page.fill("#confirm", chosen)
                    # the page's own button: the menu has a submit button too (Sign out)
                    submit(new_page, "form[action='/password-change'] button[type=submit]")
                    if new_page.locator("#username").count() > 0:
                        real.sign_in_on(new_page, url, name, chosen)
                return new_page, ticked

            t_step = time.monotonic()
            reader, ticked = make_user(READER_ROLE, READER_USER, reader_pass, reader_chosen, True)
            blocked = publish() if ticked else "no table boxes"
            if not blocked:
                reader.goto(url + "/chat")
                if reader.locator("#username").count() > 0:  # signed out meanwhile: the person signs in again
                    real.sign_in_on(reader, url, READER_USER, reader_chosen)
            ok = bool(ticked) and not blocked
            add_step("user_with_rights", int(ok), int(not ok), 0, time.monotonic() - t_step,
                     f"{ticked} table boxes ticked; " + (blocked or "published"), fatal=not ok)

            t_step = time.monotonic()
            verdict, nr_note = "refused", ""
            try:
                nr_page, _none = make_user(NO_RIGHTS_ROLE, NO_RIGHTS_USER, norights_pass, norights_chosen, False)
                nr_page.goto(url + "/chat")
                kind, answer, whole = ask_question(nr_page, spec["no_rights_question"])
                snap(nr_page, "07-no-rights")
                seen_texts.append(("no_rights", whole))
                number = kind == "result" and bool(real.numbers_in(answer))
                verdict = "right" if not number and kind == "refusal" and true_reason(whole) else "wrong"
                nr_note = f"kind={kind} number={number} said={answer[:120]!r}"
                nr_page.context.close()
            except Exception as exc:  # noqa: BLE001
                nr_note = f"{type(exc).__name__}: {exc}"
            add_step("no_rights", int(verdict == "right"), int(verdict == "wrong"), int(verdict == "refused"),
                     time.monotonic() - t_step, nr_note, fatal=verdict != "right")

            # 7. 20 sentences (12 short, 8 everyday, 4 must be refused)
            def asked(step: str, items: list, each_alone: bool, picture: str) -> None:
                t_step = time.monotonic()
                counts = dict.fromkeys(VERDICTS, 0)
                notes: list[str] = []
                pictured: set[str] = set()
                reader.goto(url + "/chat")
                for item in items:
                    if each_alone:
                        reader.goto(url + "/chat")
                    expected = None if item["expect"] == "refused" else query_scalar(sqlite_path, item["sql"])
                    verdict, note = score(reader, item["id"], item["text"], expected, url + "/chat" if each_alone else "")
                    counts[verdict] += 1
                    if note:
                        notes.append(note)
                        said = reader.locator("#answer article").last
                        words = " ".join((said.text_content() or "").split()) if said.count() else ""
                        with (out / "sentences.tsv").open("a", encoding="utf-8") as listed:
                            listed.write(f"{item['id']}\t{verdict}\t{item['text']}\t{note}\t{words[:600]}\n")
                        snap(reader, f"{picture}-{item['id']}")
                    shot = "refused" if expected is None else "number"
                    if each_alone and shot not in pictured:
                        pictured.add(shot)
                        snap(reader, f"{picture}-{shot}")
                if not each_alone:
                    snap(reader, picture)
                add_step(step, counts["right"], counts["wrong"], counts["refused"], time.monotonic() - t_step,
                         "; ".join(notes) or "all as expected", fatal=bool(counts["wrong"]),
                         one_click=counts["one_click"], several=counts["several"])

            def the_names_path() -> None:
                try:
                    names_path.run(types.SimpleNamespace(
                        page=page, reader=reader, make_user=make_user, ask=ask_question, offered=offered, press=press,
                        submit=submit, add_step=add_step, shows=real.shows, build=build, update=run_update, spec=names_spec,
                        sqlite_path=sqlite_path, url=url, out=out, seen=seen_texts, context_page=lambda p: p.context.new_page(),
                        password=lambda: "Nn6-" + secrets.token_urlsafe(18)))
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    snap(page, "names-crash-admin")
                    red_reasons.append(f"names: {type(exc).__name__}: {str(exc)[:300]}")

            if not ONLY:
                asked("sentences_20", spec["sentences"], True, "08-ask")

                # 8. 5 follow-ups in one conversation
                asked("followups_5", spec["followups"], False, "10-followups")

                if names_spec:
                    the_names_path()

                # 9. Change one table in the source
                old_val = query_scalar(sqlite_path, spec["update"]["sql_check"])
                if database == "excel":
                    append_excel_and_mirror(excel_path, sqlite_path)
                else:
                    with contextlib.closing(sqlite3.connect(sqlite_path)) as conn, conn:
                        conn.execute(spec["update"]["sql_apply"])
                    if server:
                        sqlsrv.execute(database, spec["update"]["sql_apply"])
                new_val = query_scalar(sqlite_path, spec["update"]["sql_check"])

                # 10. Update on the update page: the page itself shows the new line with "Completed"
                t_step = time.monotonic()
                update_ok, line = False, ""
                try:
                    page.goto(url + "/admin/update")
                    rows = page.locator("#update-panel tbody tr")
                    before = (rows.count(), rows.first.text_content() if rows.count() else "")
                    with page.expect_navigation():
                        page.click("form[action='/admin/update/run'] button")
                    deadline = time.monotonic() + 600
                    while time.monotonic() < deadline:
                        time.sleep(3)
                        page.goto(url + "/admin/update")
                        now = (rows.count(), rows.first.text_content() if rows.count() else "")
                        if now[0] and now != before:
                            line = " | ".join((c or "").strip() for c in rows.first.locator("td").all_text_contents())
                            update_ok = rows.first.locator("td").first.text_content().strip() == real.text("UI-ADMIN-UPDATE-OK")
                            break
                    snap(page, "11-update")
                    add_step("update", int(update_ok), int(not update_ok), 0, time.monotonic() - t_step,
                             f"rows {old_val}->{new_val}; {line or 'no new line on the page'}", fatal=not update_ok)
                except Exception as exc:  # noqa: BLE001
                    snap(page, "11-update")
                    add_step("update", 0, 1, 0, time.monotonic() - t_step, f"{type(exc).__name__}: {exc}", fatal=True)

                # 11. Ask again after the update: the NEW number
                t_step = time.monotonic()
                reader.goto(url + "/chat")
                verdict, note = score(reader, "after_update", spec["update"]["question"], new_val)
                snap(reader, "12-number-after-update")
                add_step("ask_after_update", int(verdict == "right"), int(verdict == "wrong"), int(verdict == "refused"),
                         time.monotonic() - t_step, f"old={old_val} new={new_val} {note}", fatal=verdict == "wrong")

                if DIALECT:
                    import extra

                    def restart() -> None:
                        app.stop()
                        app.start(float(SETTINGS["startup_timeout_seconds"]))
                        for who, name, password in ((page, admin_user, admin_pass), (reader, READER_USER, reader_chosen)):
                            real.sign_in_on(who, url, name, password)

                    new_val = extra.run(types.SimpleNamespace(
                        page=page, reader=reader, make_user=make_user, ask=ask_question, submit=submit, add_step=add_step,
                        url=url, out=out, work=work, seen=seen_texts, database=database, dialect=DIALECT,
                        sqlite_path=sqlite_path, new_val=new_val, update=run_update, restart=restart,
                        update_question=spec["update"]["question"], update_sql=spec["update"]["sql_check"],
                        wait_build=lambda: wait_for_build(timeout=900),
                        password=lambda: "Nn6-" + secrets.token_urlsafe(18)))

            else:
                the_names_path()

            browser.close()

        # 12. Restart and ask again
        if ONLY:
            raise _Done
        t_step = time.monotonic()
        app.stop()
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            page.set_default_timeout(120000)
            verdict, note = "refused", ""
            try:
                real.sign_in_on(page, url, READER_USER, reader_chosen)
                page.goto(url + "/chat")
                verdict, note = score(page, "after_restart", spec["update"]["question"], new_val)
                snap(page, "13-number-after-restart")
            except Exception as exc:  # noqa: BLE001
                note = f"{type(exc).__name__}: {exc}"
            browser.close()
        add_step("restart_ask", int(verdict == "right"), int(verdict == "wrong"), int(verdict == "refused"),
                 time.monotonic() - t_step, f"new={new_val} {note}", fatal=verdict == "wrong")

    except _Done:
        pass
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        red_reasons.append(f"crash: {type(exc).__name__}: {exc}")
    finally:
        app.stop()
        if log_path.exists():
            (out / "server.log").write_text(
                real.redact(log_path.read_text(encoding="utf-8", errors="replace")), encoding="utf-8"
            )

    # 13. Personal value leak scan across every captured page text
    leaks: list[str] = []
    for where, text in seen_texts:
        low = text.casefold()
        for canary in canaries:
            if canary.casefold() in low:
                leaks.append(f"{where}:value {canaries.index(canary)}")  # never print the value itself
    add_step("personal_leaks", int(bool(seen_texts) and not leaks), len(leaks), 0, 0.0,
             ", ".join(leaks[:5]) if leaks else f"0 leaks ({len(canaries)} values on {len(seen_texts)} pages)",
             fatal=bool(leaks) or not seen_texts)
    ran = {s["step"] for s in steps}
    wanted = STEPS if not ONLY else STEPS[:4] + ("user_with_rights", "personal_leaks")
    for name in (*wanted, *(names_path.STEPS if names_spec else ())):  # a step that did not run is a line of its own and never green
        if name not in ran:
            add_step(name, 0, 0, 0, 0.0, "NOT RUN", fatal=True)

    add_step("ask_seconds", 0, 0, 0, sum(ASKED), f"questions={len(ASKED)} slowest={max(ASKED, default=0):.1f} s "
             f"over 30 s: {sum(x > 30 for x in ASKED)}")
    for step in steps:
        step["database"] = f"{database} (AI {ai})"

    result = {
        "database": f"{database} (AI {ai})",
        "red": bool(red_reasons),
        "red_reasons": red_reasons,
        "total_seconds": round(sum(s["seconds"] for s in steps), 2),
        "steps": steps,
    }
    (out / "cards.json").write_text(real.redact(json.dumps(CARDS, indent=1)), encoding="utf-8")
    (out / "result.json").write_text(real.redact(json.dumps(result, indent=2)), encoding="utf-8")
    table = render_table(steps)
    (out / "table.md").write_text(table + "\n", encoding="utf-8")
    real.say(table)
    real.say(f"CORECHECK {database} {'RED' if result['red'] else 'GREEN'} reasons={red_reasons}")
    return 1 if result["red"] else 0


def render_table(steps: list[dict[str, Any]]) -> str:
    lines = [
        "| Database | Step | Right at once | After one click | Among several | Refused | Wrong | Seconds | Note |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for s in steps:
        lines.append(
            f"| {s['database']} | {s['step']} | {s['right']} | {s.get('one_click', 0)} | {s.get('several', 0)} "
            f"| {s['refused']} | {s['wrong']} "
            f"| {s['seconds']:.2f} | {s.get('note', '').replace('|', '/')} |"
        )
    return "\n".join(lines)


def too_few(steps: list[dict[str, Any]], lowest: dict[str, Any]) -> list[str]:
    """One red reason for each AI mode and question kind that answered less than the lowest number: a tick alone says nothing."""
    out = []
    asked = any(s["step"] == "sentences_20" for s in steps)  # a full run lists it even when it did not run
    if not asked and any(s["step"] in names_path.STEPS for s in steps):
        return out  # CORECHECK_ONLY=names asks no sentence: nothing to count
    for mode in sorted({s["database"].partition("(")[2].rstrip(")") for s in steps}):
        for step, key in (("sentences_20", "lowest_sentences_answered"), ("followups_5", "lowest_followups_answered")):
            answered = sum(s.get(k, 0) for s in steps if s["step"] == step and s["database"].endswith(f"({mode})")
                           for k in ("right", "one_click", "several"))
            if answered < int(lowest[key]):
                out.append(f"{mode}: {step} answered {answered}, lowest allowed {lowest[key]}")
    return out


def combine(folder: Path, out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(folder.rglob("result.json"))
    all_steps: list[dict[str, Any]] = []
    reasons: list[str] = []
    order = {"northwind": 0, "chinook": 1, "excel": 2}
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        all_steps.extend(data.get("steps", []))
        if data.get("red"):
            reasons.extend(f"{data['database']}: {r}" for r in data.get("red_reasons", ["red"]))
    all_steps.sort(key=lambda s: (order.get(s["database"].split()[0], 9), s["database"]))  # stable: the steps stay in the order they ran
    reasons.extend(too_few(all_steps, yaml.safe_load(QUESTIONS_FILE.read_text(encoding="utf-8"))["settings"]))
    table = render_table(all_steps)
    status = "RED" if reasons or len(files) < 2 * len(order) else "GREEN"
    unchecked = [f"{s['database']} {s['step']}: {s['note']}" for s in all_steps if s["note"].startswith(("NOT ", "NOT CHECKED"))]
    totals = ""
    for step, label in (("sentences_20", "Sentences"), ("followups_5", "Follow-ups")):
        rows = [s for s in all_steps if s["step"] == step]
        count = {k: sum(s.get(k, 0) for s in rows) for k in ("right", "one_click", "several", "refused", "wrong")}
        totals += (f"{label}: {sum(count.values())}: right at once {count['right']}, after one click {count['one_click']}, "
                   f"among several {count['several']}, refused {count['refused']}, wrong {count['wrong']}\n\n")
    body = (f"## Core Check: {status}\n\nright at once includes a correct refusal; refused = a number was expected and none "
            f"came, also after the click.\n\n{totals}{table}\n")
    if reasons:
        body += "\n### Red reasons\n" + "\n".join(f"- {r}" for r in reasons) + "\n"
    if unchecked:
        body += "\n### Not covered by this result\n" + "\n".join(f"- {u}" for u in unchecked) + "\n"
    (out / "table.md").write_text(body, encoding="utf-8")
    (out / "summary.json").write_text(json.dumps({"status": status, "databases": len(files), "reasons": reasons}, indent=2), encoding="utf-8")
    print(body, flush=True)
    return 0 if status == "GREEN" else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", choices=("northwind", "chinook", "excel", "shop"))
    parser.add_argument("--combine")
    parser.add_argument("--out", required=True)
    parser.add_argument("--ai", choices=("off", "on"), default="off")
    args = parser.parse_args()
    if args.combine:
        return combine(Path(args.combine), Path(args.out))
    if not args.database:
        parser.error("--database or --combine is required")
    return run_database(args.database, Path(args.out), args.ai)


if __name__ == "__main__":
    sys.exit(main())
