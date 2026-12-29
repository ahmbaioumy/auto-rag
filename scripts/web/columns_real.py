"""run-columns: "Confirm data" in the STARTED app, clicked in a real browser. NO PACK (the default after installation).

A small invented database, an app data folder of its own; the administrator confirms columns on the page, types the word
"sales" for one column, hides a column and shows it again; the user asks in the chat. Every expected number comes from own SQL.
Pictures at 1100 and 360 px; results in columns.txt. Exit code 1 on any fault.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "web"))

import real_start as rs  # noqa: E402

rs.configure_utf8_output()

SOURCE_ID, ROLE, USER = "columns_src", "analyst", "colette"
LINES: list[str] = []
FAULTS: list[str] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    line = ("WORKS " if ok else "FAULT ") + name + (" - " + rs.redact(detail[:300]) if detail and not ok else "")
    LINES.append(line)
    print(line, flush=True)
    if not ok:
        FAULTS.append(name)


def make_database(path: Path) -> None:
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, order_date DATE NOT NULL, zone TEXT NOT NULL, "
                     "net_amt INTEGER NOT NULL, gross_amt INTEGER NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?)",
                         [(i, f"2025-{2 + i // 3 % 3:02d}-{1 + i % 27:02d}", ("Upland", "Lowland", "Coast")[i % 3],
                           (i * 13) % 89 + 7, (i * 17) % 97 + 101) for i in range(1, 241)])


_MARCH = "order_date >= '2025-03-01' AND order_date < '2025-04-01'"


def run(out: Path) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    work = Path(tempfile.mkdtemp(prefix="columns_", dir=os.environ.get("RUNNER_TEMP") or None))
    base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
    if os.environ.get(base):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ[base]) / "ms-playwright"))
    os.environ[base] = str(work / "appdata")
    database, log = work / "columns.sqlite", work / "server.log"
    make_database(database)
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    rs.SECRETS.extend(passwords.values())
    settings = {"sources": {"sql_connections": [{"id": SOURCE_ID, "dialect": "sqlite", "server": "local",
                                                 "database": str(database)}]}}
    (work / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = ConfigService(user_config_path=work / "settings.yaml").load()
    url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
    check(not cfg.get("knowledge.active_domain_pack"), "no industry pack is named after installation")
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = rs.App(log, url, ("-m", "autorag.app_main", "--settings", str(work / "settings.yaml")))

    def sql(statement: str) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(database)) as conn:
            return conn.execute(statement).fetchall()

    def pictures(page, name: str) -> None:
        for width in (1100, 360):
            page.set_viewport_size({"width": width, "height": 800})
            page.screenshot(path=str(out / f"columns-{name}-{width}.png"), full_page=True)
            wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            check(wide <= 0, f"{name}: no sideways scrolling at {width} px", f"{wide} px too wide")
        page.set_viewport_size({"width": 1100, "height": 800})

    def submit(page, selector: str) -> None:
        with page.expect_navigation():
            page.click(selector)
        page.wait_for_load_state("load")

    def card(page, subject: str):
        return page.locator("article.card").filter(has=page.locator(f"input[name=subject][value='{subject}']"))

    def choose(page, subject: str, choice: str, words: str | None = None) -> None:
        page.goto(url + "/admin/data")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        one = card(page, subject)
        one.locator("select[name=choice]").select_option(choice)
        if words is not None:
            one.locator("input[name=words]").fill(words)
        with page.expect_navigation():
            one.locator("form button[type=submit]").click()
        page.wait_for_load_state("load")
        check("Saved:" in page.inner_text("body"), f"{subject} -> {choice}: the page says Saved", page.inner_text("body")[:200])

    def ask(page, question: str) -> dict:
        page.goto(url + "/chat")
        page.fill("#question", question)
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=180000):
            page.click("form[action='/ask'] button[type=submit]")
        article = page.locator("#answer article").last
        article.wait_for(timeout=30000)
        ident = article.locator(".message-id code")
        return {"text": article.locator(".turn-answer").inner_text(), "all": article.text_content(),
                "id": ident.text_content().strip() if ident.count() else ""}

    def right(got: dict, statement: str) -> bool:
        return not got["id"] and rs.shows(got["text"], sql(statement)[0][0])

    try:
        app.start(limit=600)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            admin = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            admin.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            admin.fill("#setup_code", token)
            admin.fill("#username", rs.ADMIN_USER)
            admin.fill("#password", passwords["admin"])
            admin.fill("#confirm", passwords["admin"])
            submit(admin, "form[action='/first-run'] button[type=submit]")
            rs.sign_in_on(admin, url, rs.ADMIN_USER, passwords["admin"])

            admin.goto(url + "/admin/data")
            admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            check("Nobody may see these tables yet" in admin.inner_text("body"), "the page says nobody may see the tables yet")
            check(card(admin, "orders.net_amt").count() == 1 and card(admin, "orders.zone").count() == 1,
                  "the Columns list holds every column")
            pictures(admin, "1-before")

            admin.goto(url + "/admin/users")
            admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            admin.fill("form[action='/admin/roles/create'] input[name=role]", ROLE)
            submit(admin, "form[action='/admin/roles/create'] button[type=submit]")
            form = "form[action='/admin/users/create'] "
            admin.fill(form + "input[name=username]", USER)
            admin.select_option(form + "select[name=role]", ROLE)
            admin.fill(form + "input[name=temporary_password]", passwords["first"])
            submit(admin, form + "button[type=submit]")
            admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
            rights = admin.locator(f"form[action='/admin/rights']:has(input[name=role][value='{ROLE}'])")
            for box in rights.locator(f"input[type=checkbox][name^='r:{SOURCE_ID}/']").all():  # every table of the source
                box.check()
            with admin.expect_navigation():
                rights.locator("button[type=submit]").click()

            user = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            rs.sign_in_on(user, url, USER, passwords["first"])
            user.fill("#current_password", passwords["first"])
            user.fill("#password", passwords["chosen"])
            user.fill("#confirm", passwords["chosen"])
            submit(user, "form[action='/password-change'] button[type=submit]")
            if "/login" in user.url:
                rs.sign_in_on(user, url, USER, passwords["chosen"])
            if not rs.publish_test_app(ConfigService()):
                raise RuntimeError("scripted PublishState prerequisites were refused")

            question, total = "What is total sales in March 2025?", f"SELECT SUM(net_amt) FROM orders WHERE {_MARCH}"
            got = ask(user, question)
            check(bool(got["id"]) and not rs.shows(got["text"], sql(total)[0][0]), "before the confirmation no number", got["text"])
            choose(admin, "orders.net_amt", "sum", words="sales")
            with admin.expect_navigation():
                admin.click("form[action='/admin/data/recommended'] button")
            pictures(admin, "2-confirmed")
            got = ask(user, question)
            check(right(got, total), 'the typed word "sales" gives the right number', got["text"])
            check("net amt" in got["all"].lower(), "the answer names the figure", got["all"])

            by_zone = "What is total sales by zone in March 2025?"
            zones = sql(f"SELECT zone, SUM(net_amt) FROM orders WHERE {_MARCH} GROUP BY zone")
            got = ask(user, by_zone)
            check(not got["id"] and all(z in got["text"] and rs.shows(got["text"], v) for z, v in zones),
                  "breakdown by zone is right", got["text"])
            pictures(user, "3-breakdown")
            conversation = user.locator("#conversation-id").input_value()

            unknown = ask(user, "What is total zorbium?")["id"]
            choose(admin, "orders.zone", "hidden")
            user.goto(url + "/chat?conversation_id=" + conversation)
            check("Upland" not in user.locator("#answer").inner_text(), "the stored answer that used zone is not shown again",
                  user.locator("#answer").inner_text())
            got = ask(user, by_zone)
            check(bool(got["id"]) and "Upland" not in got["all"], "a hidden column: the breakdown is refused", got["all"])
            got = ask(user, "What can you tell me?")
            check("zone" not in got["all"].lower().replace("what can you tell me?", ""), "a hidden column is in no list", got["all"])
            got = ask(user, "What is total sales for Upland in March 2025?")
            check(bool(got["id"]) and not rs.shows(got["text"], sql(total)[0][0]), "a value of a hidden column is unknown", got["all"])
            pictures(admin, "4-hidden")

            choose(admin, "orders.net_amt", "hidden")
            got = ask(user, question)
            check(bool(got["id"]) and not rs.shows(got["text"], sql(total)[0][0]), "a hidden figure is refused", got["text"])
            check(got["id"] == unknown, "it reads like something that does not exist", f"{got['id']} / {unknown}")

            choose(admin, "orders.net_amt", "sum", words="sales")
            choose(admin, "orders.zone", "use")
            check(right(ask(user, question), total), "shown again: the right number", "")
            got = ask(user, "What is total sales for Upland in March 2025?")
            check(right(got, f"SELECT SUM(net_amt) FROM orders WHERE zone = 'Upland' AND {_MARCH}"), "shown again: one zone",
                  got["text"])

            # the build and update pages refresh by themselves, with no htmx file at all (never F5)
            admin.route("**/htmx.min.js", lambda route: route.abort())
            admin.goto(url + "/admin/sources?select=all")
            submit(admin, "form[action='/admin/sources/choice'] button")
            submit(admin, 'a[href="/admin/data"].source-primary')
            admin.goto(url + "/admin/data")
            submit(admin, "form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button")
            try:
                admin.wait_for_function("() => !document.querySelector('#source-build-progress[hx-get]')", timeout=240000)
                ended = True
            except Exception:  # noqa: BLE001
                ended = False
            check(ended, "the build page shows the end by itself", admin.inner_text("body")[:200])
            pictures(admin, "5-build-ended")
            admin.goto(url + "/admin/update")
            rows = admin.locator("#update-panel tbody tr").count()
            submit(admin, "form[action='/admin/update/run'] button")
            try:
                admin.wait_for_function("n => document.querySelectorAll('#update-panel tbody tr').length > n", arg=rows,
                                        timeout=240000)
                ended = True
            except Exception:  # noqa: BLE001
                ended = False
            check(ended, "the update page shows the new run by itself", admin.inner_text("body")[:200])
            pictures(admin, "6-updated")
            check(right(ask(user, question), total), "after build and update the choices hold", "")
            browser.close()
    finally:
        app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        (out / "columns-server.log").write_text(rs.redact(text), encoding="utf-8")


def main(out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        run(out)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        check(False, rs.redact(f"the run stopped early: {type(exc).__name__}: {str(exc)[:400]}"))
    (out / "columns.txt").write_text("\n".join(LINES), encoding="utf-8")
    print(f"RESULT {'RED' if FAULTS else 'GREEN'} faults={len(FAULTS)}", flush=True)
    return 1 if FAULTS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "columns-out"))
