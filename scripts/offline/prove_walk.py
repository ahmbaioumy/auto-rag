"""GitHub only (proof job): the person's browser on the copied, offline running app. First sign-in, the model, a small
invented database, Build, rights, update, Publish, then one question of a normal user. Every step must work; the
shown number is compared with own SQL. Page helpers: scripts/web/walk2.py.

    python prove_walk.py <package folder> <out folder> <folder for the invented database>
"""
from __future__ import annotations

import contextlib
import json
import secrets
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))

import real_start as rs  # noqa: E402
import walk2 as w2  # noqa: E402

QUESTION = "What is total units in March 2025?"
SQL = "SELECT SUM(units) FROM shipment WHERE ship_date >= '2025-03-01' AND ship_date < '2025-04-01'"


def ok(condition: object, step: str, detail: str = "") -> None:
    print(f"{'OK' if condition else 'FAIL'} {step} {rs.redact(detail)[:600]}", flush=True)
    if not condition:
        raise RuntimeError("proof step failed: " + step)


def meant(values: list[str]) -> list[int]:
    """The offered readings that say what the person asked: shipped units, in that month."""
    return [n for n, v in enumerate(values)
            if "units of shipment" in v and "March 2025" in v and not v.startswith("No")]


def only_local(package: Path) -> None:
    """The running programs of the package: whose they are and where they listen."""
    import psutil

    mine, listening = [], []
    for proc in psutil.process_iter(["name", "exe", "username"]):
        if str(proc.info["exe"] or "").lower().startswith(str(package).lower()):
            mine.append(f"{proc.info['name']} of {proc.info['username']}")
            listening += [(proc.info["name"], c.laddr.ip, c.laddr.port) for c in proc.net_connections("inet")
                          if c.status == psutil.CONN_LISTEN]
    ok({n for n, _, _ in listening} >= {"python.exe", "llama-server.exe"} and {ip for _, ip, _ in listening} == {"127.0.0.1"},
       "app and model server listen on 127.0.0.1 only", f"{mine} {listening}")
    ok(all("appuser" in line for line in mine), "every program of the package runs as the normal user", str(mine))


def main(package_arg: str, out_arg: str, data_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    package, out = Path(package_arg).resolve(), Path(out_arg).resolve()
    database = Path(data_arg).resolve() / "depot.sqlite"
    rs.make_database(database)
    with contextlib.closing(sqlite3.connect(database)) as db:
        expected = db.execute(SQL).fetchone()[0]
    url = "http://127.0.0.1:8765"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "user", "next")}
    rs.SECRETS.extend(passwords.values())
    token = json.loads((out / "first_admin.token").read_text(encoding="utf-8"))["token"]
    rs.SECRETS.append(token)
    model = next((package / "app" / "autorag_staging" / "models").glob("qwen2.5-0.5b*.gguf")).name
    walk, external = w2.Walk(out), []

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width": 1100, "height": 800})
        context.on("request", lambda r: external.append(r.url)
                   if r.url.startswith(("http", "ws")) and not r.url.startswith(url + "/") else None)
        page = context.new_page()
        walk.attach(page)
        try:
            page.goto(url + "/first-run")
            page.fill("#setup_code", token)
            page.fill("#username", "walk_admin")
            page.fill("#password", passwords["admin"])
            page.fill("#confirm", passwords["admin"])
            w2.click(page, "form[action='/first-run'] button[type=submit]")
            rs.sign_in_on(page, url, "walk_admin", passwords["admin"])
            ok("/login" not in page.url, "sign in", page.url)
            htmx = page.request.get(url + "/static/htmx.min.js")
            ok(htmx.status == 200 and len(htmx.body()) > 10000, "the web asset htmx is served by the app", str(htmx.status))

            walk.name = "model"
            w2.menu(page, "UI-SETUP-MODEL", walk)
            page.select_option("select[name=model_file]", model)
            w2.click(page, "form[action='/admin/model/test'] button")
            said = " ".join(page.get_by_role("status").all_text_contents())
            ok(rs.text("UI-ADMIN-MODEL-STATE-READY") in said, "the small model is ready", said)
            only_local(package)

            walk.name = "source"
            w2.menu(page, "UI-SETUP-DATA", walk)
            source_id = w2.choose_source(page, database, "sqlite", walk, out)
            ok(source_id and rs.text("UI-SOURCE-TABLES-DONE") in page.locator("main").inner_text(), "invented database connected")

            walk.name = "build"
            w2.visible_link(page, rs.text("UI-SOURCE-GO-BUILD"), walk)
            consent = page.get_by_role("button", name=rs.text("UI-SOURCE-STORAGE-CONSENT-YES"), exact=True)
            w2.click(page, "form[action='/admin/sources/storage-consent'] button" if consent.count() == 1
                     else "form[action='/admin/sources/build'] button")
            ends = tuple(rs.text(k) for k in ("UI-SOURCE-BUILD-READY", "UI-SOURCE-BUILD-FAILED", "UI-SOURCE-BUILD-STOPPED"))
            began, body = time.monotonic(), ""
            while time.monotonic() - began < 900:
                body = page.locator("body").inner_text()
                if any(end in body for end in ends) or (time.monotonic() - began > 30
                                                        and not page.locator("form[action='/admin/sources/stop']").count()):
                    break
                time.sleep(1)
                page.reload(wait_until="domcontentloaded")
            ok(rs.text("UI-SOURCE-BUILD-READY") in body, "Build", " ".join(body.split()))
            for selector in ("form[action='/admin/data/recommended'] button", "form[action='/admin/data/confirm'] button"):
                if page.locator(selector).count():
                    w2.click(page, selector)
            w2.confirm_link(page, walk)
            walk.shot("build-ready")

            walk.name = "figures and rights"
            w2.menu(page, "w2.screen.step_check", walk)
            w2.click(page, "form[action='/admin/setup/check'] button")
            w2.check_lines(page)
            if page.get_by_role("link", name=rs.text("UI-FLOW-OWN-RIGHTS-LINK"), exact=True).count():
                w2.visible_link(page, rs.text("UI-FLOW-OWN-RIGHTS-LINK"), walk)
            else:
                w2.menu(page, "UI-ADMIN-USERS", walk)
            w2.grant_user(page, source_id, passwords["user"], walk)
            w2.menu(page, "w2.screen.step_check", walk)
            w2.click(page, "form[action='/admin/setup/check'] button")
            w2.check_lines(page)
            w2.menu(page, "w2.screen.step_check", walk)
            page.fill("#setup-question", QUESTION)
            page.fill("#known-number", str(expected))
            page.fill("#known-unit", "count")
            w2.click(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])")
            # an app that is not sure of its reading asks which one is meant (as scripts/web/real_flow.py answers it)
            offered = page.locator("input[name=reading_question]")
            if offered.count():
                values = [offered.nth(n).get_attribute("value") or "" for n in range(offered.count())]
                print("OWN NUMBER asked which reading: " + " | ".join(values)[:900], flush=True)
                if meant(values):
                    offered.nth(meant(values)[0]).check()
                    w2.click(page, "form[action='/admin/setup/own-number'] button")
            text = page.locator("main").inner_text()
            ok(rs.text("UI-FLOW-NUMBER-SAME") in text and rs.shows(text, expected), "known figure agrees", " ".join(text.split()))

            walk.name = "update"
            w2.menu(page, "UI-SETUP-UPDATE", walk)
            w2.click(page, "form[action='/admin/update/run'] button")
            status, until = "", time.monotonic() + 300
            while time.monotonic() < until and not status:
                runs = page.locator("table.run-table tbody tr").filter(
                    has=page.locator("td:nth-child(3)", has_text=rs.text("UI-ADMIN-UPDATE-TRIGGER-MANUAL")))
                status = runs.first.locator("td").first.inner_text() if runs.count() else ""
                if not status:
                    time.sleep(1)
                    page.reload(wait_until="domcontentloaded")
            ok(status.strip() == rs.text("UI-ADMIN-UPDATE-OK"), "update", status)

            walk.name = "publish"
            w2.menu(page, "w2.screen.step_publish", walk)
            ok(page.locator("form[action='/admin/publish'] button").is_enabled(), "Publish is open",
               " ".join(page.locator("main").inner_text().split()))
            w2.click(page, "form[action='/admin/publish'] button")

            user = browser.new_context(viewport={"width": 1100, "height": 800})
            user.on("request", lambda r: external.append(r.url)
                    if r.url.startswith(("http", "ws")) and not r.url.startswith(url + "/") else None)
            user = user.new_page()
            walk.attach(user)
            rs.sign_in_on(user, url, "walk_user", passwords["user"])
            if user.url.endswith("/password-change"):
                user.fill("#current_password", passwords["user"])
                user.fill("#password", passwords["next"])
                user.fill("#confirm", passwords["next"])
                w2.click(user, "form[action='/password-change'] button[type=submit]")
                if "/login" in user.url:
                    rs.sign_in_on(user, url, "walk_user", passwords["next"])
            walk.name, walk.page = "question", user
            user.goto(url + "/chat")
            waiting, until = rs.text("MSG-AI-09"), time.monotonic() + 600
            while True:  # the same question until the answer no longer says "getting ready"
                w2.ask(user, url, QUESTION)
                article = user.locator("#answer article").last
                said = article.inner_text()
                if waiting not in said or time.monotonic() > until:
                    break
                time.sleep(15)
            ok(waiting not in said, "the model is ready for questions", said)
            offered = article.locator(".choices button")
            if offered.count():  # asked back: the person takes the reading they meant, never just the first
                values = offered.all_inner_texts()
                print("QUESTION asked which reading: " + " | ".join(values)[:900], flush=True)
                ok(meant(values), "the reading the person meant is offered", article.inner_text())
                before = user.locator("#answer article").count()
                offered.nth(meant(values)[0]).click()
                user.wait_for_function("n => document.querySelectorAll('#answer article').length > n", arg=before,
                                       timeout=120000)
                article = user.locator("#answer article").last
            figure = "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())
            ok(rs.shows(figure, expected), "one question: the right number", f"wanted {expected}: {article.inner_text()}")
            walk.shot("answer")
            only_local(package)
            ok(not external, "the browser called nothing but 127.0.0.1", str(external[:5]))
        except Exception:
            with contextlib.suppress(Exception):
                walk.shot("failed-page")
                walk.failure_text()
            raise
        finally:
            browser.close()
    print("PROOF GREEN", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:4]))
