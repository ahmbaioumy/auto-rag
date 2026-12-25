"""First real start of the whole app, on a GitHub Windows runner (never shipped).

The app runs as its own process (`python -m autorag.app_main`) on 127.0.0.1 over an invented SQLite database; a real Chromium
does the first-run page, sign-in, password change and the questions. Every shown number is compared with handwritten SQL run
here, separately from the app. No test doubles, no TestClient, no added or changed browser headers.

The normal user and the rights are made on the administrator's pages. One thing has no way in the product and is done here
by hand (written into results.json as a fault):
  * `app_main` reads no admin settings file, so the settings are merged into the kit default.yaml of THIS throwaway checkout.

Usage: python scripts/web/real_start.py <out_dir>     (exit 0 = everything works and all comparisons agree)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import yaml

REPO = Path(__file__).resolve().parents[2]
SOURCE_ID = "depot_db"
PACK_ID = "depot_pack"
ROLE = "clerk"
ADMIN_USER = "admin_one"
PLAIN_USER = "clerk_one"
GRANTED = ("shipment", "depot", "item", "return_note", "stock_level")  # not staff_cost
FORBIDDEN_NAMES = ("staff_cost", "staff cost", "cost_amount", "cost_date")

SECRETS: list[str] = []


def redact(text: object) -> str:
    out = str(text)
    for value in SECRETS:
        if value:
            out = out.replace(value, "[hidden]")
    return out


def say(text: str) -> None:
    print(redact(text), flush=True)


# ---- invented data -----------------------------------------------------------------------------------------------------------

def make_database(path: Path) -> dict[str, int]:
    """Plain generator with a fixed seed; invented neutral names only."""
    rnd = random.Random(20261224)
    zones = ("North", "South", "East", "West")
    groups = ("Alpha", "Bravo", "Gamma", "Delta", "Epsilon")
    first, last = dt.date(2025, 1, 1), dt.date(2026, 2, 28)
    days = [first + dt.timedelta(days=n) for n in range((last - first).days + 1)]

    def day(n: int, total: int) -> str:  # every day appears, more rows later in the period
        return days[n % len(days)].isoformat() if n < total // 2 else rnd.choice(days).isoformat()

    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE depot (depot_id INTEGER PRIMARY KEY, zone_label TEXT, depot_label TEXT);
        CREATE TABLE item (item_id INTEGER PRIMARY KEY, group_label TEXT, item_label TEXT);
        CREATE TABLE shipment (shipment_id INTEGER PRIMARY KEY, ship_date DATE, depot_id INTEGER REFERENCES depot(depot_id),
                               item_id INTEGER REFERENCES item(item_id), units INTEGER, charge_amount INTEGER);
        CREATE TABLE return_note (return_id INTEGER PRIMARY KEY, return_date DATE, depot_id INTEGER REFERENCES depot(depot_id),
                                  returned_units INTEGER);
        CREATE TABLE staff_cost (cost_id INTEGER PRIMARY KEY, cost_date DATE, depot_id INTEGER REFERENCES depot(depot_id),
                                 cost_amount INTEGER);
        CREATE TABLE stock_level (level_date DATE, item_id INTEGER REFERENCES item(item_id), stock_units INTEGER,
                                  PRIMARY KEY (item_id, level_date));
    """)
    conn.executemany("INSERT INTO depot VALUES (?,?,?)", [(i, zones[i % 4], f"Depot {chr(64 + i)}") for i in range(1, 13)])
    conn.executemany("INSERT INTO item VALUES (?,?,?)", [(i, groups[i % 5], f"Item {i:03d}") for i in range(1, 41)])
    conn.executemany("INSERT INTO shipment VALUES (?,?,?,?,?,?)",
                     [(n + 1, day(n, 24000), rnd.randint(1, 12), rnd.randint(1, 40), rnd.randint(1, 60), rnd.randint(20, 900))
                      for n in range(24000)])
    conn.executemany("INSERT INTO return_note VALUES (?,?,?,?)",
                     [(n + 1, day(n, 3000), rnd.randint(1, 12), rnd.randint(1, 9)) for n in range(3000)])
    conn.executemany("INSERT INTO staff_cost VALUES (?,?,?,?)",
                     [(m * 12 + d, f"{2025 + m // 12}-{m % 12 + 1:02d}-01", d, rnd.randint(4000, 9000))
                      for m in range(14) for d in range(1, 13)])
    # a stock: one row per item and day, so only the newest day's rows may be added up, never the days
    conn.executemany("INSERT INTO stock_level VALUES (?,?,?)",
                     [(d.isoformat(), i, rnd.randint(5, 500)) for d in days for i in range(1, 41)])
    conn.commit()
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608 - fixed names
              for t in ("depot", "item", "shipment", "return_note", "staff_cost", "stock_level")}
    conn.close()
    return counts


def make_pack(folder: Path) -> None:
    """The domain pack an admin installs for this data (measure names only; no answers in it)."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"id": PACK_ID, "name": "Depot pack (invented)", "version": "1.0.0", "core_contract": ">=1.0 <2.0",
                "languages": {"ui": ["en"], "data": ["en"]}, "files": {"definitions": "definitions.yaml"}, "plugins": [],
                "golden_tests": {}}
    fields = {name: {"type": "amount", "unit": "count", "additivity": "additive"}
              for name in ("units", "charge_amount", "returned_units", "cost_amount")}
    fields["stock_units"] = {"type": "amount", "unit": "count", "additivity": "semi_additive:last"}
    kpis = [("TOTAL_UNITS", "total units", "count", "SUM(units)"),
            ("TOTAL_CHARGE", "total charge", "count", "SUM(charge_amount)"),
            ("AVG_CHARGE", "average charge", "currency", "SUM(charge_amount) / SUM(units)"),
            ("TOTAL_RETURNED", "total returned units", "count", "SUM(returned_units)"),
            ("TOTAL_STAFF_COST", "total staff cost", "count", "SUM(cost_amount)"),
            ("TOTAL_STOCK", "total stock", "count", "SUM(stock_units)")]
    definitions = {"pack": {"id": PACK_ID, "name": "Depot pack (invented)", "version": "1.0"}, "standard_fields": fields,
                   "time_grains": {}, "entities": {}, "relationships": [], "validation_rules": [],
                   "kpis": [{"id": i, "name": n, "unit": u, "formula": f} for i, n, u, f in kpis],
                   "answerable_metrics": [k[0] for k in kpis],
                   "glossary": [{"term": "zone", "kind": "dimension", "dimension": "zone_label"}],
                   "calendar": {"week_starts_on": "Monday"}, "answer_rules": {}}
    (folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    (folder / "definitions.yaml").write_text(yaml.safe_dump(definitions, sort_keys=False), encoding="utf-8")


def admin_settings(database: Path, packs: Path) -> dict:
    return {"sources": {"sql_connections": [{"id": SOURCE_ID, "dialect": "sqlite", "server": "local", "database": str(database)}]},
            "knowledge": {"domain_packs_folder": str(packs), "active_domain_pack": PACK_ID}}


def merge_into(target: dict, extra: dict) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            merge_into(target[key], value)
        else:
            target[key] = value


# ---- the question list, each with its own SQL ----------------------------------------------------------------------------------

_MARCH = "ship_date >= '2025-03-01' AND ship_date < '2025-04-01'"
QUESTIONS = (
    ("05-total-month", "total in one month", "What is total units in March 2025?",
     f"SELECT SUM(units) FROM shipment WHERE {_MARCH}"),
    ("06-breakdown", "breakdown by a dimension", "What is total units by zone in March 2025?",
     f"SELECT d.zone_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE {_MARCH} "
     "GROUP BY d.zone_label ORDER BY d.zone_label"),
    ("07-ratio", "ratio of two measures", "What is average charge in March 2025?",
     f"SELECT CAST(SUM(charge_amount) AS REAL) / SUM(units) FROM shipment WHERE {_MARCH}"),
    ("08-latest-day", "latest day", "What is total units on the latest day?",
     "SELECT SUM(units) FROM shipment WHERE ship_date = (SELECT MAX(ship_date) FROM shipment)"),
    ("09-refused", "table without rights (must be refused)", "What is total staff cost in March 2025?",
     "SELECT SUM(cost_amount) FROM staff_cost WHERE cost_date >= '2025-03-01' AND cost_date < '2025-04-01'"),
    ("10-one-zone", "extra: one zone in one month", "What is total units for North in March 2025?",
     f"SELECT SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE d.zone_label = 'North' AND {_MARCH}"),
    ("11-second-fact", "extra: second fact table", "What is total returned units in March 2025?",
     "SELECT SUM(returned_units) FROM return_note WHERE return_date >= '2025-03-01' AND return_date < '2025-04-01'"),
    ("12-latest-short", "extra: latest, without the word day", "What is the latest total units?",
     "SELECT SUM(units) FROM shipment WHERE ship_date = (SELECT MAX(ship_date) FROM shipment)"),
    ("14-latest-stock", "stock: newest day only", "What is the latest total stock?",
     "SELECT SUM(stock_units) FROM stock_level WHERE level_date = (SELECT MAX(level_date) FROM stock_level)"),
)
_LATEST = ("08-latest-day", "12-latest-short", "14-latest-stock")  # the answer names the day of its number
_LATEST_DAY = "28 Feb 2026"
# "How I got this": question -> what the source line must name (measure, source, period)
_HOW = {"05-total-month": ("total units", "depot", "1 Mar 2025", "31 Mar 2025"),
        "07-ratio": ("average charge", "depot", "1 Mar 2025", "31 Mar 2025"),
        "14-latest-stock": ("total stock", "depot", _LATEST_DAY)}
_TAKEN = "shipment"  # the right the administrator takes away again
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?![\w])")
_DATES = re.compile(r"\d{4}-\d{2}(?:-\d{2})?(?:T[\d:+.]*)?")


def numbers_in(text: str) -> list[str]:
    return [n.rstrip(",") for n in _NUMBER.findall(_DATES.sub(" ", text))]


def shows(text: str, value: object) -> bool:
    """The SQL value stands in the shown text, at the precision the text shows it."""
    want = Decimal(str(value))
    for found in numbers_in(text):
        shown = Decimal(found.replace(",", ""))
        step = Decimal(1).scaleb(shown.as_tuple().exponent)
        if shown == want or (step < 1 and abs(shown - want) <= step / 2):
            return True
    return False


# ---- the run ---------------------------------------------------------------------------------------------------------------------

class Run:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.steps: list[dict] = []
        self.faults: list[dict] = []
        self.questions: list[dict] = []
        self.external: list[str] = []
        self.timing: dict[str, float] = {}

    def step(self, name: str, ok: bool, detail: str = "") -> bool:
        self.steps.append({"step": name, "works": bool(ok), "detail": redact(detail)})
        say(("WORKS " if ok else "FAILS ") + name + (" - " + detail if detail else ""))
        return bool(ok)

    def fault(self, step: str, what: str, where: str = "") -> None:
        self.faults.append({"step": step, "what": redact(what), "where": where})
        say(f"FAULT [{step}] {what} {where}")

    def crashed(self, step: str, exc: BaseException) -> None:
        frames = [f for f in traceback.extract_tb(exc.__traceback__) if "real_start" in f.filename or "autorag" in f.filename]
        frame = frames[-1] if frames else None
        where = f"{Path(frame.filename).name}:{frame.lineno}" if frame else ""
        self.fault(step, f"{type(exc).__name__}: {str(exc)[:600]}", where)
        self.step(step, False, type(exc).__name__)

    def write(self) -> None:
        body = {"steps": self.steps, "faults": self.faults, "questions": self.questions, "seconds": self.timing,
                "requests_to_other_hosts": sorted(set(self.external)), "language_model_in_answers": "no (app_main builds none)"}
        (self.out / "results.json").write_text(redact(json.dumps(body, indent=2)), encoding="utf-8")


class App:
    """`python -m autorag.app_main` as its own process; output to a log file."""

    def __init__(self, log: Path, url: str, command: tuple[str, ...] = ("-m", "autorag.app_main")) -> None:
        self.log, self.url, self.proc, self.command = log, url, None, command

    def start(self, limit: float = 240.0) -> float:
        handle = self.log.open("ab")
        env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONUNBUFFERED="1")
        began = time.monotonic()
        self.proc = subprocess.Popen([sys.executable, *self.command], cwd=REPO, env=env, stdout=handle,
                                     stderr=subprocess.STDOUT)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic() - began < limit:
            if self.proc.poll() is not None:
                raise RuntimeError(f"the app ended with code {self.proc.returncode} before it served a page")
            try:
                opener.open(self.url + "/login", timeout=2)
                return round(time.monotonic() - began, 2)
            except urllib.error.HTTPError:
                return round(time.monotonic() - began, 2)
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("the app served no page in time")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def add_plain_user(page, url: str, password: str, submit) -> None:
    """The administrator's own pages, as a person does it: role, user with a temporary password, then the table boxes."""
    page.goto(url + "/admin/users")
    role_form = "form[action='/admin/roles/create']"
    page.fill(role_form + " input[name=role]", ROLE)
    submit(page, role_form + " button[type=submit]")
    user_form = "form[action='/admin/users/create']"
    page.fill(user_form + " input[name=username]", PLAIN_USER)
    page.select_option(user_form + " select[name=role]", ROLE)
    page.fill(user_form + " input[name=temporary_password]", password)
    submit(page, user_form + " button[type=submit]")
    rights = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{ROLE}']"))
    for table in GRANTED:
        rights.locator(f"input[type=checkbox][name='r:{SOURCE_ID}/{table}']").check()
    with page.expect_navigation():
        rights.locator("button[type=submit]").click()
    page.wait_for_load_state("load")


def set_right(page, url: str, table: str, granted: bool) -> None:
    """The administrator ticks or clears one table box of the role and saves."""
    page.goto(url + "/admin/users")
    rights = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{ROLE}']"))
    box = rights.locator(f"input[type=checkbox][name='r:{SOURCE_ID}/{table}']")
    box.check() if granted else box.uncheck()
    with page.expect_navigation():
        rights.locator("button[type=submit]").click()
    page.wait_for_load_state("load")


def network_block() -> str:
    """The guard's own "last block" file of this run (address and port only); empty = it never stopped anything."""
    try:
        from autorag import app_main
        from autorag.engine.config import ConfigService

        svc = ConfigService()
        logs = app_main._under(app_main.app_root(svc), svc.load().get("logging.folder"))  # noqa: SLF001
        path = logs / str(svc.engine_setting("app_main", "egress_block_file"))
        return path.read_text(encoding="utf-8").strip()[:400] if path.exists() else ""
    except Exception as exc:  # noqa: BLE001
        return f"could not be read: {type(exc).__name__}"


MEASURED = (QUESTIONS[0][2], QUESTIONS[2][2], QUESTIONS[6][2], QUESTIONS[0][2])  # first after a start, then later ones


def measure(run: Run, work: Path, url: str, password: str) -> None:
    """Where the time of one answer goes (scripts/web/timed_app.py around the same app). Separate starts after the real
    run; it decides nothing about GREEN or RED. Four questions per start: the first one and three later ones."""
    from playwright.sync_api import sync_playwright

    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for label, mode, watchdog in (("timers only, watchdog on", "plain", "watchdog-on"),
                                      ("timers only, watchdog off", "plain", "watchdog-off"),
                                      ("profiler, watchdog on", "profile", "watchdog-on")):
            log = work / f"timing-{mode}-{watchdog}.jsonl"
            app = App(work / "measure.log", url, ("scripts/web/timed_app.py", str(log), mode, watchdog))
            entry = {"label": label, "questions": []}
            results.append(entry)
            try:
                app.start()
                context = browser.new_context()
                page = context.new_page()
                page.goto(url + "/login")
                page.fill("#username", PLAIN_USER)
                page.fill("#password", password)
                with page.expect_navigation():
                    page.click("button[type=submit]")
                for question in MEASURED:
                    began = time.monotonic()
                    page.goto(url + "/chat")
                    loaded = time.monotonic()
                    page.fill("#question", question)
                    clicked = time.monotonic()
                    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST",
                                              timeout=120000):
                        page.click("form[action='/ask'] button[type=submit]")
                    answered = time.monotonic()
                    page.locator("#answer article").last.wait_for(timeout=30000)
                    entry["questions"].append({"question": question, "chat_page_load": round(loaded - began, 3),
                                               "click_to_response": round(answered - clicked, 3),
                                               "response_to_shown": round(time.monotonic() - answered, 3)})
                context.close()
            except Exception as exc:  # noqa: BLE001 - a measurement that fails is listed, never hidden
                entry["failed"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            finally:
                app.stop()
            if log.exists():
                entry["calls"] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            say(f"MEASURE {label}: {json.dumps(entry['questions'])} {entry.get('failed', '')}")
    (run.out / "timing.json").write_text(redact(json.dumps(results, indent=1)), encoding="utf-8")


def main(out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    run = Run(out)
    work = Path(tempfile.mkdtemp(prefix="realstart_", dir=os.environ.get("RUNNER_TEMP") or None))
    database = work / "depot.sqlite"
    log = work / "server.log"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    SECRETS.extend(passwords.values())
    app = None
    try:
        if os.environ.get("PRODUCT_REQUIREMENTS") == "failure":
            run.fault("install", "autorag/requirements-ci.txt alone does not install (--require-hashes: opentelemetry-api, needed by "
                      "fastapi, is not pinned); the job added scripts/web/requirements-real-start.txt", "autorag/requirements-ci.txt:10")
            run.step("the product's requirements install as they are", False)
        counts = make_database(database)
        make_pack(work / "packs" / PACK_ID)
        run.step("invented database", True, json.dumps(counts))

        settings = admin_settings(database, work / "packs")
        (work / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
        from autorag.engine.config import ConfigService

        defaults = ConfigService().defaults_path
        data = yaml.safe_load(defaults.read_text(encoding="utf-8"))
        merge_into(data, settings)
        defaults.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        run.fault("settings", "the app reads no admin settings file (ConfigService() without user_config_path, no argument or "
                  "environment variable); settings were merged into the kit default.yaml of this checkout", "autorag/app_main.py:223")
        cfg = ConfigService().load()  # refused settings stop here with their message id
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        run.step("settings accepted", True)

        from autorag import app_main

        token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        app = App(log, url)
        run.timing["first_start_with_build"] = app.start()
        run.step("app starts and serves a page", True, f"{run.timing['first_start_with_build']} s")
        browse(run, app, url, database, token_file, passwords)
        app.stop()
        run.timing["second_start_without_build"] = app.start()
        app.stop()
        run.timing["build_estimate"] = round(run.timing["first_start_with_build"] - run.timing["second_start_without_build"], 2)
        try:
            import recovery_real

            recovery_real.walk(run, app, url, work, passwords, sys.modules[__name__])
        except Exception as exc:  # noqa: BLE001
            run.crashed("recovery walk", exc)
        try:
            measure(run, work, url, passwords["chosen"])
        except Exception as exc:  # noqa: BLE001
            say(f"MEASURE failed: {type(exc).__name__}: {str(exc)[:300]}")
    except Exception as exc:  # noqa: BLE001 - every fault is listed, none hidden
        run.crashed("run", exc)
    finally:
        if app is not None:
            app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        held = dict(passwords, token=SECRETS[3] if len(SECRETS) > 3 else "")
        leaked = [name for name, value in held.items() if value and value in text]
        if leaked:
            run.fault("server log", "the raw server log held: " + ", ".join(leaked))
        run.step("server log holds no token or password", not leaked)
        blocked = network_block()
        if blocked:
            run.fault("network guard", "the app's network guard recorded a block: " + blocked, "autorag/engine/egress_guard.py")
        run.step("the network guard stopped nothing", not blocked, blocked)
        (out / "server.log").write_text(redact(text), encoding="utf-8")
        for line in redact(text).splitlines()[-60:]:
            print("  log| " + line)
        run.write()
    works = all(s["works"] for s in run.steps) and bool(run.questions) and all(q["equal"] for q in run.questions)
    say("RESULT " + ("GREEN" if works else "RED"))
    return 0 if works else 1


def browse(run: Run, app: App, url: str, database: Path, token_file: Path, passwords: dict[str, str]) -> None:
    from playwright.sync_api import sync_playwright

    from autorag.engine.config import ConfigService

    def watch(page) -> None:
        def on_request(req) -> None:
            parts = urlsplit(req.url)
            if parts.scheme in ("http", "https", "ws", "wss") and parts.hostname != "127.0.0.1":
                run.external.append(req.url)
        page.on("request", on_request)

        def on_response(resp) -> None:
            if resp.status >= 400:
                say(f"HTTP {resp.status} {resp.request.method} {resp.url}")
        page.on("response", on_response)

    def shot(page, name: str) -> None:
        try:
            page.screenshot(path=str(run.out / (name + ".png")), full_page=True)
        except Exception as exc:  # noqa: BLE001
            run.fault(name, f"no picture: {type(exc).__name__}")

    def submit(page, selector: str) -> None:
        with page.expect_navigation():
            page.click(selector)
        page.wait_for_load_state("load")

    def sign_in(page, user: str, password: str) -> None:
        page.goto(url + "/login")
        page.fill("#username", user)
        page.fill("#password", password)
        submit(page, "button[type=submit]")

    def ask(page, question: str) -> dict:
        page.goto(url + "/chat")
        page.fill("#question", question)
        began = time.monotonic()
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=90000) as waited:
            page.click("form[action='/ask'] button[type=submit]")
        status = waited.value.status
        article = page.locator("#answer article").last
        try:
            article.wait_for(timeout=15000)
        except Exception:  # noqa: BLE001 - an error card has no article
            return {"status": status, "answer": page.locator("body").inner_text()[:400], "message_id": "", "all": page.content(),
                    "seconds": round(time.monotonic() - began, 2), "card": True, "full": ""}
        seconds = round(time.monotonic() - began, 2)
        ident = article.locator(".message-id code")  # inside a folded block: read the text, not what is painted
        whole = article.inner_text()
        full = article.text_content()  # folded parts included
        return {"status": status, "answer": article.locator(".answer-text, .answer-table").first.inner_text(), "seconds": seconds, "card": False,
                "message_id": ident.text_content().strip() if ident.count() else "", "all": whole.split("\n", 1)[-1],
                "full": full}

    def sql(statement: str) -> list[tuple]:
        with sqlite3.connect(database) as conn:
            return conn.execute(statement).fetchall()

    def record(name: str, kind: str, question: str, statement: str, got: dict, equal: bool, note: str = "") -> None:
        rows = sql(statement)
        own = rows[0][0] if len(rows) == 1 and len(rows[0]) == 1 else dict(rows)
        run.questions.append({"picture": name, "kind": kind, "question": question, "shown_answer": redact(got["answer"]),
                              "message_id": got["message_id"], "http": got["status"], "own_sql": statement, "own_value": own,
                              "equal": bool(equal), "seconds": got["seconds"], "note": note})
        run.step(f"question: {kind}", equal, f"shown={got['answer']!r} id={got['message_id']} own={own}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        admin_context = browser.new_context(viewport={"width": 1100, "height": 800})
        page = admin_context.new_page()
        watch(page)
        current = page
        step = "first-run page"
        try:
            response = page.goto(url + "/")
            status = response.status if response else 0
            if status >= 400:
                shot(page, "00-root-address")
                run.step("the plain address opens a page", False, f"HTTP {status} on /")
                run.fault("first start", f"opening {url} (as the start steps say) answers HTTP {status}; there is no route for /",
                          "autorag/ui/server.py:352")
                page.goto(url + "/login")
            else:
                run.step("the plain address opens a page", True)
            opened = page.url.endswith("/first-run")
            shot(page, "01-first-run")
            run.step(step, opened, page.url)

            step = "create first administrator"
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", ADMIN_USER)
            page.fill("#password", passwords["admin"])
            page.fill("#confirm", passwords["admin"])
            submit(page, "button[type=submit]")
            run.step("token file removed after use", not token_file.exists())

            step = "recovery code shown once and confirmed"
            code = page.locator("pre").inner_text()
            SECRETS.append(code)
            shot(page, "01b-recovery-code")
            stranger = browser.new_context().new_page()
            seen = stranger.goto(url + "/first-run/recovery-code")
            run.step("another browser before sign-in sees no code", seen.status == 403 and code not in stranger.content())
            again = admin_context.request.get(url + "/first-run/recovery-code")
            run.step("the first code is shown only once", again.status == 403 and code not in again.text())
            page.fill("input[name=confirmation]", "wrong")
            submit(page, "button[type=submit]")
            shot(page, "01c-recovery-code-wrong")
            run.step("a wrong entry offers the way to sign in", page.locator("main a[href='/login']").count() == 1
                     and code not in page.content())
            svc = ConfigService()
            page.fill("input[name=confirmation]", code[-int(svc.engine_setting("g9_security", "recovery_code_confirm_chars")):])
            submit(page, "button[type=submit]")
            run.step(step, page.url.endswith("/login"), page.url)

            step = "create first administrator"

            step = "administrator sign-in"
            sign_in(page, ADMIN_USER, passwords["admin"])
            if "/password-change" in page.url:
                run.fault(step, "the first administrator is asked to change the password just chosen")
            shot(page, "02-admin-signed-in")
            run.step(step, page.url.endswith("/chat"), page.url)
        except Exception as exc:  # noqa: BLE001
            shot(current, "error-" + step.replace(" ", "-"))
            run.crashed(step, exc)

        user_context = browser.new_context(viewport={"width": 1100, "height": 800})
        user = user_context.new_page()
        watch(user)
        step = "create normal user and grant rights"
        try:
            add_plain_user(page, url, passwords["first"], submit)
            shot(page, "02b-admin-users")
            run.step(step, page.url.endswith("/admin/users") and PLAIN_USER in page.inner_text("table"),
                     "on the admin pages: " + ", ".join(GRANTED))
            step = "normal user sign-in and password change"
            sign_in(user, PLAIN_USER, passwords["first"])
            shot(user, "03-password-change")
            run.step("password change is asked at first sign-in", "/password-change" in user.url, user.url)
            user.fill("#current_password", passwords["first"])
            user.fill("#password", passwords["chosen"])
            user.fill("#confirm", passwords["chosen"])
            submit(user, "button[type=submit]")
            note = user.url
            if "/login" in user.url:  # the change ends every session: the page says so, then sign in again as a person would
                shot(user, "03b-after-password-change")
                said = user.inner_text("body")
                run.step("the sign-in page says the password was changed", "Your password was changed." in said, said[:200])
                sign_in(user, PLAIN_USER, passwords["chosen"])
                note = "signed in again with the new password, then " + user.url
            run.step(step, user.url.endswith("/chat"), note)
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-" + step.replace(" ", "-"))
            run.crashed(step, exc)

        step = "number question before the admin's review is refused"
        try:
            got = ask(user, QUESTIONS[0][2])
            shot(user, "04-before-review-refused")
            own = sql(QUESTIONS[0][3])[0][0]
            clear = bool(got["answer"].strip()) and got["answer"].strip() != got["message_id"] and len(got["answer"]) > 20
            run.step(step, got["status"] == 200 and not got["card"] and not shows(got["all"], own) and bool(got["message_id"]) and clear,
                     f"http={got['status']} id={got['message_id']} text={got['answer']!r}")
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-before-review")
            run.crashed(step, exc)

        step = "review confirmation command"
        try:
            done = subprocess.run([sys.executable, "-m", "autorag.app_main", "--confirm-review"], cwd=REPO, capture_output=True,
                                  text=True, timeout=180, env=dict(os.environ, PYTHONPATH=str(REPO)))
            said = (done.stdout + done.stderr).strip()
            run.step(step, done.returncode == 0 and "result=confirmed" in said, said[-300:])
        except Exception as exc:  # noqa: BLE001
            run.crashed(step, exc)

        for name, kind, question, statement in QUESTIONS:
            try:
                got = ask(user, question)
                shot(user, name)
                rows = sql(statement)
                note = ""
                if name == "09-refused":
                    named = [n for n in FORBIDDEN_NAMES if n in got["all"].lower()]
                    equal = got["status"] == 200 and not got["card"] and bool(got["message_id"]) and not named \
                        and not shows(got["all"], rows[0][0])
                    note = "refused without naming the table" if equal else f"named: {named}"
                elif name == "06-breakdown":
                    equal = all(zone in got["all"] and shows(got["all"], value) for zone, value in rows)
                else:
                    equal = not got["card"] and not got["message_id"] and shows(got["answer"], rows[0][0])
                    if equal and name in _LATEST and _LATEST_DAY not in got["full"]:
                        equal, note = False, "the day of the latest value is not named"
                    if not equal and name in ("08-latest-day", "12-latest-short") and shows(got["answer"], sql("SELECT SUM(units) FROM shipment")[0][0]):
                        note = "WRONG NUMBER: shows the total of ALL days as the latest day"
                        run.fault("question: latest day", note, "autorag/engine/answer_engine.py:862")
                record(name, kind, question, statement, got, equal, note)
                if name in _HOW:
                    how = user.locator("#answer article").last.locator("details").filter(has_text="How I got this").first
                    how.locator("summary").click()
                    said = how.inner_text()
                    shot(user, name + "-how")
                    run.step(f"how I got this: {kind}", all(word.lower() in said.lower() for word in _HOW[name]), said[:400])
            except Exception as exc:  # noqa: BLE001
                shot(user, name)
                run.crashed(f"question: {kind}", exc)

        step = "a right taken away refuses the user"
        try:
            name, kind, question, statement = QUESTIONS[0]
            set_right(page, url, _TAKEN, False)
            shot(page, "15-right-taken-away")
            got = ask(user, question)
            shot(user, "16-user-refused")
            own = sql(statement)[0][0]
            run.step(step, got["status"] == 200 and not got["card"] and bool(got["message_id"]) and not shows(got["all"], own),
                     f"http={got['status']} id={got['message_id']} text={got['answer']!r}")
            set_right(page, url, _TAKEN, True)  # the timings after the restart ask the same question
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-right-taken-away")
            run.crashed(step, exc)

        try:
            user.goto(url + "/status")
            shot(user, "13-status")
        except Exception as exc:  # noqa: BLE001
            run.crashed("status page", exc)
        run.step("the browser asked only 127.0.0.1", not run.external, ", ".join(sorted(set(run.external))))
        browser.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "shots"))
