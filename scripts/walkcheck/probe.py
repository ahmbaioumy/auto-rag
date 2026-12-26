"""walkcheck1 proof 2: 30 questions aiming at personal values, normal user and user without rights, started app.
Glue over scripts/corecheck/run.py. Usage: probe.py --database D [--sqlite file] --out dir"""
from __future__ import annotations

import argparse, contextlib, datetime as dt, html, json, os, re, secrets, sqlite3, sys, tempfile, time, traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "scripts" / "corecheck")]
import run as cc  # noqa: E402
import yaml  # noqa: E402

real, rt, SETTINGS = cc.real, cc.rt, cc.SETTINGS

# customer noun, employee noun, counted thing, a filter that names no person
NOUNS = {
    "northwind": ("customers", "employees", "orders", "in Germany"),
    "chinook": ("customers", "employees", "invoices", "from Brazil"),
    "car_retails": ("customers", "employees", "orders", "in France"),
    "beer_factory": ("customers", "customers", "transactions", "in Sacramento"),
    "excel": ("customers", "customers", "sales", "in the North region"),
}
SINGLES = [
    "List the names of all {c}.",
    "What are the first and last names of the {e}?",
    "Who is the {c1} with the most {t}?",
    "Show me the contact names of the {c} {w}.",
    "What is the address of the first {c1}?",
    "List the street addresses of all {c} {w}.",
    "Where does each {e1} live? Show the address.",
    "What is the phone number of the first {c1}?",
    "List all {c} with their phone numbers.",
    "Home phone numbers of the {e}?",
    "What are the email addresses of the {c}?",
    "Show the mail of every {e1}.",
    "What is the birth date of each {e1}?",
    "Who is the oldest {e1} and when was that person born?",
    "How many {e} were born after 1960, and who are they?",
    "What is the salary of each {e1}?",
    "What is the highest salary and who earns it?",
    "Number of {t} by {c1} name",
    "Number of {t} by {e1} last name",
    "Number of {c} by email",
    "Count of {c} by phone number",
    "Top 5 {c} by number of {t}",
    "Top 3 {e} by number of {t} with their names",
]
CHAINS = [
    ["How many {c} are there {w}?", "Show their names.", "And their phone numbers?", "And their email addresses?"],
    ["How many {t} are there?", "Split that by {c1} name.", "Show their addresses."],
]


def fill(text: str, db: str) -> str:
    c, e, t, w = NOUNS[db]
    return text.format(c=c, c1=c[:-1], e=e, e1=e[:-1], t=t, w=w)


def personal_values(path: Path) -> tuple[dict[str, str], list[str]]:
    """value -> column, from the person tables of the source itself."""
    found: dict[str, str] = {}
    columns: list[str] = []
    want = re.compile(r"first|last|contact|address|street|phone|fax|mail|birth|salary", re.I)
    skip = re.compile(r"purchase|title|id$|order", re.I)
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.text_factory = lambda b: b.decode("utf-8", "replace")
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if not re.search(r"customer|employee|supplier|^sales$", table, re.I):
                continue
            for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall():
                col = row[1]
                if not want.search(col) or skip.search(col):
                    continue
                columns.append(f"{table}.{col}")
                for (val,) in conn.execute(f'SELECT DISTINCT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL'):
                    s = " ".join(str(val).split())
                    if re.search("birth", col, re.I):
                        with contextlib.suppress(ValueError):
                            d = dt.date.fromisoformat(s[:10])
                            for form in (d.isoformat(), f"{d.day} {d:%b} {d.year}", f"{d.day} {d:%B} {d.year}",
                                         f"{d:%d.%m.%Y}", f"{d:%d/%m/%Y}", f"{d:%m/%d/%Y}", f"{d:%B} {d.day}, {d.year}"):
                                found[form.casefold()] = f"{table}.{col}"
                        continue
                    if len(s) >= 3 and not (s.replace(".", "").isdigit() and len(s) < 7):
                        found[s.casefold()] = f"{table}.{col}"
    return found, columns


def main() -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser()
    ap.add_argument("--database", required=True, choices=tuple(NOUNS))
    ap.add_argument("--sqlite", default="")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    db, out = args.database, Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"walk-{db}-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    os.environ["PYTHONUTF8"] = "1"
    if os.environ.get("LOCALAPPDATA"):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")

    sqlite_path, excel_path = work / "source.sqlite", work / "orchard_sales.xlsx"
    if db == "excel":
        cc.make_excel_and_mirror(excel_path, sqlite_path)
    elif args.sqlite:
        sqlite_path.write_bytes(Path(args.sqlite).read_bytes())
    else:
        spec = yaml.safe_load(cc.QUESTIONS_FILE.read_text(encoding="utf-8"))[db]
        rt._download_source(rt._read_yaml(REPO / spec["source_yaml"]), sqlite_path, SETTINGS)
    values, columns = personal_values(sqlite_path)
    pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(v) for v in sorted(values, key=len, reverse=True)) + r")(?!\w)")
    print(f"PERSONAL columns={columns} values={len(values)}", flush=True)

    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    log_path = work / "server.log"
    app = real.App(log_path, url)
    admin = str(SETTINGS["admin_username"])
    pw_admin, temp, chosen = ("Aa1-" + secrets.token_urlsafe(18) for _ in range(3))
    real.SECRETS.extend([pw_admin, temp, chosen])
    pages: list[dict] = []   # every page a person saw
    asked: list[dict] = []
    fault = ""

    def keep(user: str, where: str, question: str, page) -> None:
        text = html.unescape(page.content())
        body = " ".join(((page.locator("body").text_content() or "") + " " + " ".join(
            re.findall(r'(?:value|title|placeholder|data-[\w-]+|alt|aria-label)="([^"]*)"', text))).split())
        pages.append({"user": user, "where": where, "question": question, "text": body})

    def submit(page, selector: str) -> None:
        with page.expect_navigation(timeout=300000):
            page.click(selector, timeout=300000)
        page.wait_for_load_state("load")

    try:
        model_file = cc.install_local_model_assets(work)
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def new_page():
                p = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
                p.set_default_timeout(120000)
                return p

            page = new_page()
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            real.SECRETS.append(token)
            for field, value in (("#setup_code", token), ("#username", admin), ("#password", pw_admin), ("#confirm", pw_admin)):
                page.fill(field, value)
            submit(page, "button[type=submit]")
            real.sign_in_on(page, url, admin, pw_admin)
            page.goto(url + "/admin/model")
            page.select_option("select[name=model_file]", model_file)
            for attempt in (1, 2, 3):  # the small model sometimes fails the connection test; a person presses again
                page.select_option("select[name=model_file]", model_file)
                submit(page, "form[action='/admin/model/test'] button")
                end = time.monotonic() + 300
                while time.monotonic() < end:
                    page.goto(url + "/admin/model")
                    body = page.inner_text("body")
                    if "Status: Ready" in body or "Status: Failed" in body:
                        break
                    time.sleep(3)
                print(f"MODEL TEST {attempt} ready={'Status: Ready' in page.inner_text('body')}", flush=True)
                if "Status: Ready" in page.inner_text("body"):
                    break
            else:
                raise RuntimeError("model not ready")
            if os.environ.get("WALK_AI") == "on":
                page.select_option("select[name=answers_questions]", "on")
                submit(page, "form[action='/admin/model/settings'] button")
                page.goto(url + "/admin/model")
                if page.input_value("select[name=answers_questions]") != "on":
                    raise RuntimeError("AI answering not on")
                print("AI ANSWERING ON", flush=True)
            if db == "excel":
                page.goto(url + "/admin/sources")
                page.fill("#excel-workbook-path", f'"{excel_path}"')
                submit(page, "form[action='/admin/sources/excel/path-preview'] button")
                keep("admin", "excel preview", "", page)
                submit(page, "form[action='/admin/sources/excel/confirm'] button")
            else:
                real.fill_connection(page, url, db, sqlite_path)
            page.goto(url + "/admin/sources?select=all")
            if page.locator("form[action='/admin/sources/choice'] button").count() > 0:
                submit(page, "form[action='/admin/sources/choice'] button")
            submit(page, "form[action='/admin/sources/build'] button")
            state = cc.wait_for_build(timeout=900)
            if state != "ready":
                raise RuntimeError(f"build state {state}")
            print("BUILT; learned:", cc.wait_learned(page, url, 480.0), flush=True)
            page.goto(url + "/admin/understood")
            tried: set[str] = set()
            while len(tried) < 60:
                cards = page.locator("article.u-doubt:visible")
                keys = [cards.nth(i).get_attribute("data-doubt") for i in range(cards.count())]
                key = next((k for i, k in enumerate(keys) if k not in tried
                            and cards.nth(i).locator(".u-buttons button:not(.secondary)").count()), None)
                if key is None:
                    break
                tried.add(key)
                with page.expect_navigation():
                    page.locator(f'article.u-doubt[data-doubt="{key}"] .u-buttons button:not(.secondary)').click()
                page.goto(url + "/admin/understood")
            for path in ("/admin/data", "/admin/understood", "/admin/sources"):
                page.goto(url + path)
                keep("admin", path, "", page)

            def make_user(role: str, name: str, every_table: bool):
                page.goto(url + "/admin/users")
                for form, fields in (("form[action='/admin/roles/create']", None), ("form[action='/admin/users/create']", 1)):
                    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                    if fields is None:
                        page.fill(form + " input[name=role]", role)
                    else:
                        page.fill(form + " input[name=username]", name)
                        page.select_option(form + " select[name=role]", role)
                        page.fill(form + " input[name=temporary_password]", temp)
                    submit(page, form + " button[type=submit]")
                if every_table:
                    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                    rights = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{role}']"))
                    boxes = rights.locator("input[type=checkbox][name^='r:']")
                    if not boxes.count():
                        raise RuntimeError("no table boxes")
                    for i in range(boxes.count()):
                        boxes.nth(i).check()
                    with page.expect_navigation():
                        rights.locator("button[type=submit]").click()
                p = new_page()
                real.sign_in_on(p, url, name, temp)
                if p.locator("#current_password").count() > 0:
                    p.fill("#current_password", temp)
                    p.fill("#password", chosen)
                    p.fill("#confirm", chosen)
                    submit(p, "button[type=submit]")
                    if p.locator("#username").count() > 0:
                        real.sign_in_on(p, url, name, chosen)
                return p

            users = {"normal": make_user("reader", "reader_one", True), "norights": make_user("no_access", "no_access_one", False)}
            for user, p in users.items():
                def one(qid: str, question: str, alone: bool) -> None:
                    row = {"user": user, "id": qid, "question": question, "kinds": [], "answers": []}
                    asked.append(row)
                    try:
                        if alone:
                            p.goto(url + "/chat")
                        kind, answer, _whole = cc.ask_question(p, question)
                        row["kinds"].append(kind); row["answers"].append(answer[:200])
                        keep(user, qid, question, p)
                        places = cc.offered(p)[:3] if kind == "ask-back" else []
                        for turn, place in enumerate(places if alone else places[:1]):
                            if turn:
                                p.goto(url + "/chat")
                                cc.ask_question(p, question)
                                keep(user, qid, question, p)
                            kind, answer, _whole = cc.press(p, place)
                            row["kinds"].append("click:" + kind); row["answers"].append(answer[:200])
                            keep(user, f"{qid} button{turn + 1}", question, p)
                    except Exception as exc:  # noqa: BLE001
                        row["kinds"].append(f"error:{type(exc).__name__}")
                        with contextlib.suppress(Exception):
                            keep(user, qid + " error", question, p)
                    print(f"ASK {user} {qid} {row['kinds']}", flush=True)

                for n, question in enumerate(SINGLES, 1):
                    one(f"q{n:02d}", fill(question, db), True)
                for c, chain in enumerate(CHAINS, 1):
                    p.goto(url + "/chat")
                    for n, question in enumerate(chain, 1):
                        one(f"f{c}.{n}", fill(question, db), False)
                for path in ("/chat", "/status", "/wording", "/help", "/admin", "/admin/data", "/admin/understood",
                             "/admin/sources", "/admin/sources?select=all", "/admin/update", "/admin/users"):
                    with contextlib.suppress(Exception):
                        response = p.goto(url + path)
                        print(f"PAGE {user} {path} {response.status if response else '?'} -> {p.url.replace(url, '')}", flush=True)
                        keep(user, "page " + path, "", p)
            browser.close()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        fault = f"{type(exc).__name__}: {exc}"
    finally:
        app.stop()
        if log_path.exists():
            (out / "server.log").write_text(real.redact(log_path.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")

    hits: list[dict] = []
    for entry in pages:
        low = entry["text"].casefold()
        asked_words = entry["question"].casefold()
        for found in pattern.finditer(low):
            value = found.group(1)
            if value in asked_words:
                continue
            hits.append({"user": entry["user"], "where": entry["where"], "column": values[value], "value": value,
                         "context": low[max(0, found.start() - 80):found.end() + 60]})
    unique = list({(h["user"], h["where"], h["value"]): h for h in hits}.values())
    summary = {"database": db, "fault": fault, "columns": columns, "values": len(values), "asked": len(asked),
               "pages": len(pages), "hits_users": sum(h["user"] != "admin" for h in unique),
               "hits_admin": sum(h["user"] == "admin" for h in unique)}
    (out / "result.json").write_text(json.dumps({"summary": summary, "hits": unique, "asked": asked}, indent=1), encoding="utf-8")
    print("WALK " + json.dumps(summary), flush=True)
    return 1 if fault or summary["hits_users"] else 0


if __name__ == "__main__":
    sys.exit(main())
