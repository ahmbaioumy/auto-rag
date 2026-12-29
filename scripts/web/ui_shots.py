"""Look and behaviour of the pages on the really started app (GitHub Windows runner, never shipped).

Reuses real_start.py: invented database, the app as its own process on 127.0.0.1, the product's own AuthStore for the one
normal user. A real Chromium takes each picture at 1100 and 360 px and checks what a person would notice.

Usage: python scripts/web/ui_shots.py <out_dir>     (exit 0 = every check holds)
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_start as rs  # noqa: E402

rs.configure_utf8_output()

CHECKS: list[dict] = []
SIZES = ((1100, 800), (360, 760))
TOTAL = "What is total units in March 2025?"
TWO = "What is total units and total returned units in March 2025?"
REFUSED = "What is total staff cost in March 2025?"
# every visible text is 16 px or more; every button, link in a menu and field is 44 px high or more
SMALL = """() => [...document.querySelectorAll('body *')].filter(e => e.offsetParent && !e.closest('.sr-only') &&
  [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) && parseFloat(getComputedStyle(e).fontSize) < 16)
  .map(e => e.tagName + ':' + e.textContent.trim().slice(0, 30))"""
LOW = """() => [...document.querySelectorAll('button, summary, nav a, a.button-link, #history-list a, textarea, input')]
  .filter(e => e.offsetParent && !['hidden', 'checkbox'].includes(e.type) && e.getBoundingClientRect().height < 43.5)
  .map(e => e.tagName + ':' + (e.id || e.textContent.trim().slice(0, 20)) + ':' + e.getBoundingClientRect().height)"""


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append({"check": name, "ok": bool(ok), "detail": rs.redact(detail)[:400]})
    print(("OK    " if ok else "FAIL  ") + name + ("" if ok else " - " + rs.redact(detail)[:400]), flush=True)


# what a person must never read: a message id, a time stamp with its zone, a random code. The error card's reference number is
# meant to be read out to IT, so that card is left out of the random-code search only.
LEFTOVERS = (("message id", re.compile(r"\b(?:MSG|UI)-[A-Z0-9-]+")),
             ("ISO time", re.compile(r"\+00:00|\d{4}-\d\d-\d\dT\d\d")),
             ("random code", re.compile(r"(?<![\w\\/.-])(?=[A-Za-z0-9_-]{16,})(?=[A-Za-z_-]*\d)(?=[\d_-]*[A-Za-z])[A-Za-z0-9_-]+")))
VISIBLE = """() => [document.body.innerText, ...[...document.querySelectorAll('input, textarea')]
  .filter(e => e.offsetParent && e.type !== 'password' && e.type !== 'hidden').map(e => e.value)].join('\\n')"""
CARD = "() => [...document.querySelectorAll('.error-card')].filter(e => e.offsetParent).map(e => e.innerText).join('\\n')"


def leftovers(page, name: str) -> None:
    text, card = page.evaluate(VISIBLE), page.evaluate(CARD)
    for kind, pattern in LEFTOVERS:
        where = text.replace(card, "") if kind == "random code" and card else text
        found = pattern.findall(where)
        check(f"{name}: no visible {kind}", not found, str(found[:5]))


STEP = ["start"]
BLOCKED: list[str] = []
SPY = """document.addEventListener('securitypolicyviolation', e => window.__csp(JSON.stringify({directive: e.effectiveDirective,
  source: e.sourceFile, line: e.lineNumber, column: e.columnNumber, sample: e.sample, blocked: e.blockedURI})))"""


def shot(page, out: Path, name: str) -> None:
    STEP[0] = "picture " + name
    leftovers(page, name)
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(100)
        # a window as tall as the page: a full-page photo would draw the box that sticks to the bottom across the cards
        tall = page.evaluate("document.documentElement.scrollHeight")
        page.set_viewport_size({"width": width, "height": max(height, tall)})
        page.wait_for_timeout(150)
        page.screenshot(path=str(out / f"{name}-{width}.png"))
        wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check(f"{name} {width}px: no sideways scrolling", wide <= 1, str(wide))
        cut = page.evaluate("""() => [...document.querySelectorAll('#history-list a')].filter(a => a.offsetParent &&
          (a.getBoundingClientRect().right > document.documentElement.clientWidth + 1 || a.getBoundingClientRect().left < -1))
          .map(a => a.textContent.trim().slice(0, 30))""")
        check(f"{name} {width}px: no conversation off the edge", not cut, str(cut))
    small, low = page.evaluate(SMALL), page.evaluate(LOW)
    check(f"{name}: text 16 px or more", not small, str(small))
    check(f"{name}: controls 44 px high or more", not low, str(low))
    page.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})


def sign_in(page, url: str, user: str, password: str) -> None:
    page.goto(url + "/login")
    page.fill("#username", user)
    page.fill("#password", password)
    with page.expect_navigation():
        page.click("form[action='/login'] button[type=submit]")


def ask(page, question: str) -> float:
    """Type, press Enter, wait until the app says it is done."""
    STEP[0] = "asking " + question
    before = page.locator("#answer article").count()
    page.fill("#question", question)
    began = time.monotonic()
    page.press("#question", "Enter")
    page.wait_for_function("n => document.querySelectorAll('#answer article').length > n", arg=before, timeout=120000)
    page.wait_for_selector("#working", state="hidden")
    return round(time.monotonic() - began, 2)


def main(out_dir: str) -> int:
    from playwright.sync_api import sync_playwright

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="uishots_", dir=os.environ.get("RUNNER_TEMP") or None))
    database, log = work / "depot.sqlite", work / "server.log"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    rs.SECRETS.extend(passwords.values())
    times: dict[str, float] = {}
    app = None
    try:
        rs.make_database(database)
        rs.make_pack(work / "packs" / rs.PACK_ID)
        from autorag.engine.config import ConfigService

        defaults = ConfigService().defaults_path
        data = yaml.safe_load(defaults.read_text(encoding="utf-8"))
        rs.merge_into(data, rs.admin_settings(database, work / "packs"))
        defaults.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        cfg = ConfigService().load()
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        from autorag import app_main

        root = app_main.app_root(ConfigService())
        token_file = root / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        logs = app_main._under(root, cfg.get("logging.folder"))  # noqa: SLF001
        audit = logs / str(ConfigService().engine_setting("app_main", "audit_file"))
        app = rs.App(log, url)
        times["first_start"] = app.start()

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={"width": 1100, "height": 800})
            context.grant_permissions(["clipboard-read", "clipboard-write"])
            context.expose_function("__csp", lambda text: BLOCKED.append(f"{STEP[0]}: {text}"))
            context.add_init_script(SPY)
            page = context.new_page()
            console: list[str] = []
            page.on("console", lambda m: console.append(m.text) if m.type == "error" else None)

            page.goto(url + "/login")
            shot(page, out, "01-first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", rs.ADMIN_USER)
            page.fill("#password", passwords["admin"])
            page.fill("#confirm", passwords["admin"])
            with page.expect_navigation():
                page.click("form[action='/first-run'] button[type=submit]")
            def submit(target, selector: str) -> None:
                with target.expect_navigation():
                    target.click(selector)

            sign_in(page, url, rs.ADMIN_USER, passwords["admin"])
            page.goto(url + "/admin")
            shot(page, out, "admin-home")
            check("setup cards have distinct descriptions", len(set(page.locator(".setup-step p").all_inner_texts())) >= 6,
                  str(page.locator(".setup-step p").all_inner_texts()))
            check("one next step is offered in red", page.locator(".setup-step a.button-link:not(.secondary)").count() == 1)
            check("locked cards have disabled quiet actions", page.locator(".setup-step button.secondary:disabled").count() > 0)
            card_links = page.locator(".setup-step a.button-link")
            for index in range(card_links.count()):
                page.goto(url + "/admin")
                target = page.locator(".setup-step a.button-link").nth(index).get_attribute("href")
                page.locator(".setup-step a.button-link").nth(index).click()
                check("admin setup card opens {}".format(target), "This page does not exist" not in page.locator("body").inner_text(), page.url)
            menu_items = page.locator(".app-menu nav a, .app-menu nav form.menu-action button")
            menu_count = menu_items.count()
            menu_targets = [menu_items.nth(index).evaluate(
                "element => element.closest('form')?.getAttribute('action') || element.getAttribute('href')")
                for index in range(menu_count)]
            for index, target in enumerate(menu_targets):
                if target == "/logout":
                    continue
                page.goto(url + "/admin")
                menu_items.nth(index).click()
                check("admin menu opens {}".format(target), "This page does not exist" not in page.locator("body").inner_text(), page.url)
            for name, target in (("step2-choose", "?add=1"), ("step2-database", "?kind=sqlite")):
                page.goto(url + "/admin/sources" + target)
                shot(page, out, name)
            page.locator("details.source-options summary").click()
            rs.fill_connection(page, url, "depot", database)
            shot(page, out, "step2-tables")
            if not page.locator("form[action='/admin/sources/choice'] button").count():
                if page.locator('a[href*="edit_tables=1"]').count():
                    page.goto(url + "/admin/sources?edit_tables=1")
                else:
                    page.goto(url + "/admin/sources?select=all")
            submit(page, "form[action='/admin/sources/choice'] button")
            page.goto(url + "/admin/sources")
            shot(page, out, "step2-finished")
            submit(page, 'a[href="/admin/data"].source-primary')
            page.goto(url + "/admin/data")
            yes = "form[action='/admin/sources/storage-consent'] button"
            if page.locator(yes).count():  # the first Build needs one Yes
                shot(page, out, "step3-asking")
                submit(page, yes)
                page.wait_for_function("() => !document.querySelector('#source-build-progress[hx-get]')", timeout=240000)
                page.goto(url + "/admin/data")
                shot(page, out, "step3-built")
            rs.add_plain_user(page, url, passwords["first"], submit)  # the built table now exists on the rights page
            page.goto(url + "/admin")
            page.locator('.app-menu nav form.menu-action[action="/logout"] button').click()
            check("administrator menu sign out works", page.url.endswith("/login"), page.url)
            context.clear_cookies()
            done = subprocess.run([sys.executable, "-m", "autorag.app_main", "--confirm-review"], cwd=rs.REPO, capture_output=True,
                                  text=True, timeout=180, env=dict(os.environ, PYTHONPATH=str(rs.REPO)))
            check("review confirmed", done.returncode == 0, (done.stdout + done.stderr)[-300:])

            context.clear_cookies()
            sign_in(page, url, rs.ADMIN_USER, passwords["admin"])
            for target in ("model", "sources", "data", "setup/check", "update", "users", "understood"):
                page.goto(url + "/admin/" + target)
                shot(page, out, "admin-" + target.replace("/", "-"))
                if target == "data":
                    check("step 3 exposes one primary action", page.locator(".source-build .source-primary").count() == 1)
                if target == "sources":
                    check("step 2 exposes at most one primary action", page.locator(".source-workflow .source-primary").count() <= 1)
            page.goto(url + "/admin/setup/check")
            page.fill("#setup-question", TOTAL)
            page.fill("#known-number", str(sqlite3.connect(database).execute(rs.QUESTIONS[0][3]).fetchone()[0]))
            submit(page, "form[action='/admin/setup/own-number'] button")
            compared = page.locator("body").inner_text()
            shot(page, out, "admin-number-compared")
            check("the administrator's checked figure uses the granted table right",
                  rs.text("UI-FLOW-NUMBER-SAME") in compared, compared[-600:])
            page.goto(url + "/admin/setup/publish")
            shot(page, out, "admin-setup-publish")
            context.clear_cookies()

            page.goto(url + "/login")
            shot(page, out, "02-sign-in")
            sign_in(page, url, rs.PLAIN_USER, "not the password")
            shot(page, out, "03-sign-in-refused")
            check("a refused sign-in is visible", page.locator(".error-card").is_visible())
            sign_in(page, url, rs.PLAIN_USER, passwords["first"])
            shot(page, out, "04-password-change")
            page.fill("#current_password", passwords["first"])
            page.fill("#password", passwords["chosen"])
            page.fill("#confirm", passwords["chosen"])
            with page.expect_navigation():
                page.click("form[action='/password-change'] button[type=submit]")
            shot(page, out, "05-sign-in-after-change")
            check("after the password change the sign-in page says why", page.locator(".notice").count() == 1, page.url)
            sign_in(page, url, rs.PLAIN_USER, passwords["chosen"])
            check("plain sign-in in a real browser works", page.url.endswith("/chat"), page.url)
            shot(page, out, "user-before-publish")
            # no model on this runner: the installation is opened through the product's PublishState, as real_start.py does
            check("the test installation is published", rs.publish_test_app(ConfigService()))
            owner_context = browser.new_context(viewport={"width": 1100, "height": 800})
            owner = owner_context.new_page()
            sign_in(owner, url, rs.ADMIN_USER, passwords["admin"])
            owner.goto(url + "/admin/setup/publish")
            shot(owner, out, "step6-published")
            owner_context.close()
            page.goto(url + "/chat")
            probe_context = browser.new_context(viewport={"width": 1100, "height": 800})
            probe = probe_context.new_page()
            sign_in(probe, url, rs.PLAIN_USER, passwords["chosen"])
            user_items = probe.locator(".app-menu nav a, .app-menu nav form.menu-action button")
            user_targets = [user_items.nth(index).evaluate(
                "element => element.closest('form')?.getAttribute('action') || element.getAttribute('href')")
                for index in range(user_items.count())]
            check("user menu contains no administrator destinations", not any(str(href).startswith("/admin") for href in user_targets),
                  str(user_targets))
            for index, target in enumerate(user_targets):
                if target == "/logout":
                    continue
                probe.goto(url + "/chat")
                user_items.nth(index).click()
                check("user menu opens {}".format(target), "This page does not exist" not in probe.locator("body").inner_text(), probe.url)
            probe.goto(url + "/chat")
            probe.locator('.app-menu nav form.menu-action[action="/logout"] button').click()
            check("user menu sign out works", probe.url.endswith("/login"), probe.url)
            probe_context.close()

            loads = []
            for _ in range(5):
                began = time.monotonic()
                page.goto(url + "/chat")
                loads.append(time.monotonic() - began)
            times["chat_page_load_median"] = round(sorted(loads)[2], 3)
            shot(page, out, "06-empty-chat")

            posts: list[str] = []
            page.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/ask") else None)
            page.fill("#question", "first line")
            page.press("#question", "Shift+Enter")
            check("Shift+Enter makes a new line and sends nothing", "\n" in page.input_value("#question") and not posts)
            page.fill("#question", TOTAL)
            page.press("#question", "Enter")
            page.wait_for_selector("#working", state="visible", timeout=5000)
            page.screenshot(path=str(out / "07-working-1100.png"))
            check("waiting: working shown and button locked", page.locator(".ask-form button").is_disabled())
            page.press("#question", "Enter")
            page.wait_for_selector("#answer article", timeout=120000)
            page.wait_for_selector("#working", state="hidden")
            check("Enter twice sends once", len(posts) == 1, str(len(posts)))
            check("the box is empty after success", page.input_value("#question") == "", page.input_value("#question"))
            card = page.locator("#answer article").last.inner_text()
            check("number with thousands separators", bool(re.search(r"\b\d{2},\d{3}\b", card)), card)
            own = sqlite3.connect(database).execute(rs.QUESTIONS[0][3]).fetchone()[0]
            check("the number equals the own SQL", f"{own:,}" in card, f"own={own} shown={card[:200]}")
            check("period in words, ends on the last included day", "1 Mar 2025 - 31 Mar 2025" in card and "Apr" not in card, card)
            check("no raw time stamp", not re.search(r"\d\d-\d\dT\d\d:", card), card)
            check("reading time in the readable form", bool(re.search(r"\b\d{1,2} [A-Z][a-z]{2} \d{4}, \d\d:\d\d\b", card)), card)
            copy_action = page.locator("#answer article").last.locator("[data-copy-answer]")
            copy_action.click()
            copied = copy_action.get_attribute("data-copy-answer")
            check("answer icon copies the answer", page.evaluate("navigator.clipboard.readText()") == copied
                  and page.locator(".answer-action-status").last.inner_text() == "Copied")
            ident = page.input_value("#conversation-id")
            boxes = page.locator("input[name=conversation_id]:visible").count()
            check("the conversation id is not visible after the swap", bool(ident) and boxes == 0
                  and ident not in page.inner_text("body") and page.get_attribute("#conversation-id", "type") == "hidden")
            shot(page, out, "08-answer-with-source")
            page.emulate_media(color_scheme="dark")
            shot(page, out, "09-answer-dark")
            page.emulate_media(color_scheme="light")

            times["second_answer"] = ask(page, TWO)
            for statement in (rs.QUESTIONS[0][3], rs.QUESTIONS[6][3]):
                own = sqlite3.connect(database).execute(statement).fetchone()[0]
                check("table value equals the own SQL", f"{own:,}" in page.locator("#answer article").last.inner_text(), str(own))
            check("two values are a table", page.locator("#answer article").last.locator("table.answer-table tr").count() == 2,
                  page.locator("#answer article").last.inner_text())
            shot(page, out, "10-table-answer")

            page.goto(url + "/chat")
            times["refusal"] = ask(page, REFUSED)
            last = page.locator("#answer article").last
            text = last.inner_text()
            check("a refusal is not an answer and has no empty fields", last.locator("dl").count() == 0 and "Period" not in text
                  and last.locator(".message-id").text_content().strip() in ("MSG-SEM-31", "PLAN-SAY-NOT-FOUND"), text)
            shot(page, out, "11-refusal")

            # a real server fault: the audit file is held by another writer, so the app cannot finish the request
            page.goto(url + "/chat")
            holder = sqlite3.connect(audit)
            holder.execute("BEGIN EXCLUSIVE")
            try:
                page.fill("#question", TOTAL)
                with page.expect_response(lambda r: r.url.endswith("/ask"), timeout=120000) as waited:
                    page.press("#question", "Enter")
                status = waited.value.status
                page.wait_for_selector("#working", state="hidden")
                page.wait_for_timeout(500)
                check("server fault: answered with status 500", status == 500, str(status))
                check("server fault: a card is visible by the question box", page.locator("#notice .error-card").is_visible(),
                      page.inner_text("body")[:300])
                check("server fault: the typed question is kept", page.input_value("#question") == TOTAL)
                shot(page, out, "12-error-server")
                nojs = browser.new_context(viewport={"width": 1100, "height": 800}, java_script_enabled=False,
                                           storage_state=context.storage_state())
                other = nojs.new_page()
                other.goto(url + "/chat")
                other.fill("#question", TOTAL)
                with other.expect_navigation(timeout=120000):
                    other.click(".ask-form button")
                other.screenshot(path=str(out / "13-error-no-javascript-1100.png"), full_page=True)
                check("without JavaScript the card page has the menu", [a.get_attribute("href") for a in other.locator("header nav a").all()] == ["/chat", "/status", "/help"]
                      and other.locator(".error-card").is_visible(), other.inner_text("body")[:300])
                nojs.close()
            finally:
                holder.rollback()
                holder.close()

            page.goto(url + "/status")
            headings = page.locator("main h2").count()
            check("status: every heading has something under it", headings >= 2
                  and page.locator("main .card ul:empty").count() == 0, str(headings))
            shot(page, out, "14-status")
            page.goto(url + "/words")
            shot(page, out, "14-words")

            # the real network guard stops (test-only start script): its own card must be visible through htmx (status 503)
            app.stop()
            app = rs.App(log, url, command=("scripts/web/guard_stop_app.py",))
            app.start()
            sign_in(page, url, rs.PLAIN_USER, passwords["chosen"])
            page.fill("#question", TOTAL)
            with page.expect_response(lambda r: r.url.endswith("/ask"), timeout=120000) as waited:
                page.press("#question", "Enter")
            status = waited.value.status
            page.wait_for_selector("#working", state="hidden")
            page.wait_for_timeout(500)
            body = page.inner_text("body")
            check("guard stop: answered with status 503", status == 503, str(status))
            check("guard stop: the safety card is visible by the question box", page.locator("#notice .safety-stop").is_visible(),
                  body[:300])
            check("guard stop: no 'Try again' and no answer", "Try again" not in body
                  and page.locator("#answer article").count() == 0, body[:300])
            shot(page, out, "16-safety-stop")

            # the app is gone: the failure to send must be visible and the question kept
            page.goto(url + "/chat")
            app.stop()
            page.fill("#question", TOTAL)
            page.press("#question", "Enter")
            page.wait_for_selector("#send-failed", state="visible", timeout=30000)
            check("app not running: visible message, question kept", page.input_value("#question") == TOTAL)
            check("app not running: button free again", page.locator(".ask-form button").is_enabled())
            shot(page, out, "15-error-not-sent")
            blocked = BLOCKED + [line for line in console if "Content Security Policy" in line and not BLOCKED]
            check("nothing blocked by the content security policy", not blocked, str(blocked))
            (out / "console.txt").write_text(rs.redact("\n".join(console)), encoding="utf-8")
            browser.close()
    except Exception as exc:  # noqa: BLE001 - listed, never hidden
        check("the run reached its end", False, f"{type(exc).__name__}: {str(exc)[:300]}")
    finally:
        if app is not None:
            app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        (out / "server.log").write_text(rs.redact(text), encoding="utf-8")
        (out / "checks.json").write_text(json.dumps({"checks": CHECKS, "seconds": times}, indent=1), encoding="utf-8")
        print("SECONDS", json.dumps(times))
        print("BLOCKED", json.dumps(BLOCKED))
    failed = [c["check"] for c in CHECKS if not c["ok"]]
    print("FAILED:", failed or "none")
    return 1 if failed or not CHECKS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "shots"))
