"""core2: the started app, no pack, everything confirmed through the page. Counts the clicks from sign-in to the first right answer
on chinook (downloaded for this run, never committed) and on a made database with 60 columns, keys declared,
whose orders reach one table two ways. Own SQL says what is right. Usage: python scripts/web/links_real.py <output folder>"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "web"))

import real_start as rs  # noqa: E402

rs.configure_utf8_output()

CHINOOK = "https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite"
MOST_CLICKS = 25
LINES: list[str] = []
FAULTS: list[str] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    line = ("WORKS " if ok else "FAULT ") + name + (" - " + rs.redact(detail[:600]) if detail and not ok else "")
    LINES.append(line)
    print(line, flush=True)
    if not ok:
        FAULTS.append(name)


def _letters(number: int) -> str:
    return "".join("abcdefghij"[int(digit)] for digit in f"{number:03d}")


_KEYS = {"places": (("land_id", "lands"),), "buyers": (("place_id", "places"),), "parcels": (("order_id", "orders"),),
         "notes": (("buyer_id", "buyers"),), "orders": (("buyer_id", "buyers"), ("place_id", "places"))}


def make_wide(path: Path) -> None:
    """Six tables, sixty columns, keys declared: orders reach lands through the buyer and through the delivery place."""
    tables = {
        "lands": (40, {"land_id": lambda i: i, "land_title": lambda i: "land " + _letters(i)}),
        "places": (120, {"place_id": lambda i: i, "land_id": lambda i: (i * 3) % 40 + 1}),
        "buyers": (90, {"buyer_id": lambda i: i, "place_id": lambda i: (i * 7) % 120 + 1}),
        "parcels": (400, {"parcel_id": lambda i: i, "order_id": lambda i: (i * 7) % 300 + 1}),
        "notes": (200, {"note_id": lambda i: i, "buyer_id": lambda i: (i * 13) % 90 + 1}),
        "orders": (300, {"order_id": lambda i: i, "buyer_id": lambda i: (i * 11) % 90 + 1,
                         "place_id": lambda i: (i * 13) % 120 + 1, "amount": lambda i: (i * 17) % 89 + 1}),
    }
    spare = 60 - sum(len(columns) for _rows, columns in tables.values())
    for n in range(spare):
        name = list(tables)[n % len(tables)]
        tables[name][1][f"{name[:-1]}_mark_{_letters(n)}"] = lambda i, n=n: ("red", "green", "blue", "grey")[(i + n) % 4]
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        for name, (rows, columns) in tables.items():
            key = next(iter(columns))
            spec = ", ".join(f"{c} {'INTEGER' if isinstance(f(1), int) else 'TEXT'} NOT NULL" + (" PRIMARY KEY" if c == key else "")
                             for c, f in columns.items())
            spec += "".join(f", FOREIGN KEY ({c}) REFERENCES {parent}({c})" for c, parent in _KEYS.get(name, ()))
            conn.execute(f"CREATE TABLE {name} ({spec})")
            conn.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(columns))})",
                             [tuple(f(i) for f in columns.values()) for i in range(1, rows + 1)])


def one_database(out: Path, tag: str, database: Path, question: str, statement: str,
                 way: tuple[str, str] | None = None, more: tuple[tuple[str, str], ...] = ()) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    work = Path(tempfile.mkdtemp(prefix=f"links_{tag}_", dir=os.environ.get("RUNNER_TEMP") or None))
    base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
    os.environ[base] = str(work / "appdata")
    passwords = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(passwords)
    settings = {"sources": {"sql_connections": [{"id": f"{tag}_src", "dialect": "sqlite", "server": "local",
                                                 "database": str(database)}]}}
    (work / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    url = f"http://127.0.0.1:{int(ConfigService(user_config_path=work / 'settings.yaml').load().get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    log = work / "server.log"
    app = rs.App(log, url, ("-m", "autorag.app_main", "--settings", str(work / "settings.yaml")))
    clicks: list[tuple[str, int]] = []

    def sql(text: str) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(database)) as conn:
            return conn.execute(text).fetchall()

    def pictures(page, name: str) -> None:
        for width in (1100, 360):
            page.set_viewport_size({"width": width, "height": 800})
            page.screenshot(path=str(out / f"links-{tag}-{name}-{width}.png"), full_page=True)
            wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            check(wide <= 0, f"{tag} {name}: no sideways scrolling at {width} px", f"{wide} px too wide")
        page.set_viewport_size({"width": 1100, "height": 800})

    def submit(page, selector: str, what: str, count: int = 1) -> None:
        with page.expect_navigation(timeout=240000):
            page.click(selector)
        page.wait_for_load_state("load")
        clicks.append((what, count))

    def go(page, path: str, what: str) -> None:
        page.goto(url + path)
        clicks.append((what, 2 if path.count("/") > 1 else 1))  # the admin menu, then the page

    try:
        app.start(limit=600)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", rs.ADMIN_USER)
            page.fill("#password", passwords)
            page.fill("#confirm", passwords)
            with page.expect_navigation():
                page.click("form[action='/first-run'] button[type=submit]")
            rs.sign_in_on(page, url, rs.ADMIN_USER, passwords)
            clicks.append(("sign in", 1))

            go(page, "/admin/sources?select=all", "open table choices")
            submit(page, "form[action='/admin/sources/choice'] button", "save table choices")
            submit(page, 'a[href="/admin/data"].source-primary', "go on to Build")
            go(page, "/admin/data", "open Build page")
            if page.locator("form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button").count():
                submit(page, "form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button", "build")
                page.wait_for_function("() => !document.querySelector('#source-build-progress[hx-get]')", timeout=600000)
            go(page, "/admin/data", "open confirm data")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            pictures(page, "1-before")
            if page.locator("form[action='/admin/data/confirm'] button").count():
                submit(page, "form[action='/admin/data/confirm'] button", "confirm the data")
            submit(page, "form[action='/admin/data/recommended'] button >> nth=0", "use the recommended choices")
            states = page.eval_on_selector_all("li[data-state]", "rows => rows.map(r => r.dataset.state)")
            check(bool(states), f"{tag}: the page lists the links", page.inner_text("body")[:300])
            LINES.append(f"{tag}: links " + ", ".join(f"{s} {states.count(s)}" for s in sorted(set(states))))
            if way is not None:
                form = f"li[data-way='{way[0]}'] "
                check(page.locator(form).count() == 1, f"{tag}: the page asks which way is usual", page.inner_text("body")[:600])
                label = page.locator(form + "option").filter(has_text=way[1]).first.get_attribute("value")
                page.select_option(form + "select", label)
                clicks.append(("choose the way", 1))
                submit(page, form + "button", "save the way")
            pictures(page, "2-confirmed")

            go(page, "/admin/users", "open users")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            role = page.locator("tbody tr").filter(has_text=rs.ADMIN_USER).first.locator("td").nth(1).inner_text().split(",")[0].strip()
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
            rights = page.locator(f"form[action='/admin/rights']:has(input[name=role][value='{role}'])")
            for box in rights.locator(f"input[type=checkbox][name^='r:{tag}_src/']").all():  # every table of the source
                box.check()
            clicks.append(("tick the database", 1))
            with page.expect_navigation():
                rights.locator("button[type=submit]").click()
            clicks.append(("save rights", 1))
            if not rs.publish_test_app(ConfigService()):
                raise RuntimeError("scripted PublishState prerequisites were refused")

            def ask(text: str, own: str) -> None:
                page.fill("#question", text)
                began = time.monotonic()
                with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=240000) as reply:
                    page.click("form.ask-form button[type=submit]")  # an answer holds its own "try again" form before it
                seconds = time.monotonic() - began
                got = reply.value  # what the server sent: told apart from what the page then shows
                body = got.text() if got.status != 204 else ""
                print(f"{tag}: reply {got.status}, replies shown in it {body.count('<article')}, holds the question "
                      f"{text in body}, asked in conversation {page.input_value('#conversation-id') != ''}", flush=True)
                article = page.locator("#answer article").last
                with contextlib.suppress(Exception):  # the reply is swapped in after it arrives: never read the old one
                    article.filter(has_text=text).wait_for(timeout=30000)
                article.wait_for(timeout=30000)
                said = article.inner_text()
                right = not article.locator(".message-id code").count() and all(rs.shows(said, row[-1]) for row in sql(own))
                check(right, f"{tag}: the answer is right: {text}", said)
                LINES.append(f"{tag}: seconds {seconds:.1f} for: {text}")

            go(page, "/chat", "open chat")
            ask(question, statement)
            clicks.append(("ask", 1))
            pictures(page, "3-answer")
            total = sum(n for _what, n in clicks)
            LINES.append(f"{tag}: clicks " + "; ".join(f"{what} {n}" for what, n in clicks) + f"; together {total}")
            check(total <= MOST_CLICKS, f"{tag}: at most {MOST_CLICKS} clicks", str(total))
            for text, own in more:
                ask(text, own)
            browser.close()
    finally:
        app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        (out / f"links-{tag}-server.log").write_text(rs.redact(text), encoding="utf-8")


def main(out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    from autorag.engine.config import ConfigService

    base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
    if os.environ.get(base):  # the browser stays where it was installed although each database gets an app folder of its own
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ[base]) / "ms-playwright"))
    data = Path(tempfile.mkdtemp(prefix="links_data_", dir=os.environ.get("RUNNER_TEMP") or None))
    make_wide(data / "wide.sqlite")

    def chinook() -> None:
        urllib.request.urlretrieve(CHINOOK, data / "chinook.sqlite")  # noqa: S310 - a fixed https address of a public sample
        one_database(out, "chinook", data / "chinook.sqlite", "What is the number of invoices per billing country?",
                     "SELECT BillingCountry, COUNT(*) FROM Invoice GROUP BY BillingCountry",
                     more=(("What is the number of tracks?", "SELECT COUNT(*) FROM Track"),
                           ("What is the number of customers?", "SELECT COUNT(*) FROM Customer"),
                           ("What is the number of invoices?", "SELECT COUNT(*) FROM Invoice")))

    def wide() -> None:
        one_database(out, "wide", data / "wide.sqlite", "What is the number of orders per land title?",
                     "SELECT l.land_title, COUNT(*) FROM orders o JOIN places p ON p.place_id = o.place_id "
                     "JOIN lands l ON l.land_id = p.land_id GROUP BY l.land_title",
                     way=("orders>places", "directly"))

    for part in (chinook, wide):
        try:
            part()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            check(False, rs.redact(f"{part.__name__} stopped early: {type(exc).__name__}: {str(exc)[:400]}"))
    (out / "links.txt").write_text("\n".join(LINES), encoding="utf-8")
    print("\n".join(LINES), flush=True)
    print(f"RESULT {'RED' if FAULTS else 'GREEN'} faults={len(FAULTS)}", flush=True)
    return 1 if FAULTS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "links-out"))
