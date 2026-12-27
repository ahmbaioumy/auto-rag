"""Recorded run: drives the STARTED app with AI on over practice data and writes one offline HTML page.

One picture per step with its seconds on it. Built on scripts/corecheck (same start, same pictures, same checks); a wrong
number or a step that does not work ends with exit code 1, and the page says so.

Usage:  python -u scripts/record/run.py --commit <product commit> --out out/record
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import html
import json
import os
import platform
import re
import secrets
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "corecheck"))

import run as core  # noqa: E402  (scripts/corecheck/run.py)
import yaml  # noqa: E402

real, rt, SETTINGS = core.real, core.rt, core.SETTINGS

DATABASE = "northwind"
# nine typed questions and three follow-ups (twelve), then, after the one Yes for customers' names, two questions that
# name customers and one that must be refused: fifteen
SENTENCES = ("nw-s01", "nw-s02", "nw-s08", "nw-s09", "nw-e01", "nw-s11", "nw-e02", "nw-e04", "nw-e03")
FOLLOWUPS = ("nw-f01", "nw-f02", "nw-f03")
TITLE = "Auto-RAG, AI on: recorded run"
AFTER_NAMES = ("most-orders", "best-5")  # asked after the Yes (scripts/corecheck/questions.yaml, northwind, names)
LAST_REFUSED = "nw-e08"
TOTAL = len(SENTENCES) + len(FOLLOWUPS) + len(AFTER_NAMES) + 1


def machine() -> str:
    import psutil

    where = "a GitHub-hosted runner" if os.environ.get("GITHUB_ACTIONS") else "a local computer"
    return (f"{where} ({system()}, {os.cpu_count()} processor threads, "
            f"{psutil.virtual_memory().total / 2**30:.0f} GB memory, no graphics card used)")


def system() -> str:
    release = platform.release()
    if release.endswith("Server"):
        return f"{platform.system()} Server {release[:-len('Server')]}"
    return f"{platform.system()} {release}"


def stamp(commit: str) -> str:
    """The one line that stands on every page and every picture."""
    return f"Recorded on {time.strftime('%d %b %Y')}, {machine()}, version {commit}, practice data"


def write_page(out: Path, commit: str, steps: list[dict], failed: str) -> None:
    """One file, no network: pictures inside it; arrows, buttons and the list on the left move through the steps."""
    slides, names = [], []
    for n, step in enumerate(steps, 1):
        picture = base64.b64encode((out / step["picture"]).read_bytes()).decode("ascii")
        names.append(f'<li><a href="#s{n}">{html.escape(step["title"])}</a> <span>{step["took"]}</span></li>')
        slides.append(f'<section id="s{n}"><h2>{n}. {html.escape(step["title"])} &middot; {step["took"]}</h2>'
                      f'<p class="stamp">{html.escape(stamp(commit))}</p><p>{html.escape(step["said"])}</p><img alt="" src="data:image/png;base64,{picture}"></section>')
    calls = [sum(s["calls"] or 0 for s in steps if s["title"].startswith(f"Question {n} of")) for n in range(1, TOTAL + 1)
             if any(s["title"].startswith(f"Question {n} of") for s in steps)]
    used = (f"AI answering is switched on. Of {len(calls)} questions the AI model was asked for {sum(map(bool, calls))}; "
            f"the other {calls.count(0)} never needed it. Questions were asked after the AI had stopped learning words (see the layer page).")
    warn = f'<p class="bad">This run did not finish as expected: {html.escape(failed)}</p>' if failed else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>{TITLE}</title><style>
body{{font:15px/1.4 system-ui,sans-serif;margin:0;display:flex}}nav{{width:300px;height:100vh;overflow:auto;position:sticky;top:0;background:#f3f4f6;padding:12px;box-sizing:border-box}}
nav span{{color:#666}}main{{flex:1;padding:12px 24px}}section{{display:none}}section.on{{display:block}}img{{max-width:100%;border:1px solid #ccc}}
button{{font-size:16px;padding:6px 18px;margin-right:8px}}.stamp{{font-weight:bold}}.bad{{color:#b00020;font-weight:bold}}li{{margin:4px 0}}</style></head><body>
<nav><ol>{''.join(names)}</ol></nav><main><h1>{TITLE}</h1>
<p><b>{used}</b></p>
<p>Practice data: {DATABASE}, the public example database. Not a live app: pictures of one real run, in order. Seconds are the waiting time of each step on that machine.</p>{warn}
<p><button id="back">&larr; Back</button><button id="next">Next &rarr;</button></p>{''.join(slides)}</main><script>
var all=[].slice.call(document.querySelectorAll('section')),at=0;
function show(i){{at=Math.max(0,Math.min(all.length-1,i));all.forEach(function(s,k){{s.className=k===at?'on':''}});scrollTo(0,0)}}
function fromHash(){{show((parseInt(location.hash.slice(2),10)||1)-1)}}
function go(i){{location.hash='s'+(Math.max(0,Math.min(all.length-1,i))+1)}}
document.getElementById('back').onclick=function(){{go(at-1)}};document.getElementById('next').onclick=function(){{go(at+1)}};
onhashchange=fromHash;onkeydown=function(e){{if(e.key==='ArrowRight')go(at+1);if(e.key==='ArrowLeft')go(at-1)}};fromHash();
</script></body></html>"""
    (out / "recorded-run.html").write_text(page, encoding="utf-8")


def record(commit: str, out: Path) -> int:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    spec = yaml.safe_load(core.QUESTIONS_FILE.read_text(encoding="utf-8"))
    spec = spec[DATABASE]
    items = {i["id"]: i for i in spec["sentences"] + spec["followups"]}
    named = spec["names"]
    items.update({i["id"]: {**i, "expect": "names"} for i in named["questions"]})
    work = Path(tempfile.mkdtemp(prefix="record-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    os.environ["PYTHONUTF8"] = "1"
    if os.environ.get("LOCALAPPDATA"):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")

    admin_user, reader_user, role = str(SETTINGS["admin_username"]), core.READER_USER, core.READER_ROLE
    admin_pass, temporary, chosen = (p + secrets.token_urlsafe(18) for p in ("Aa1-", "Dd4-", "Ee5-"))
    real.SECRETS.extend([admin_pass, temporary, chosen])
    sqlite_path = work / "source.sqlite"
    rt._download_source(rt._read_yaml(REPO / spec["source_yaml"]), sqlite_path, SETTINGS)

    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = real.App(work / "server.log", url)
    steps: list[dict] = []
    wrong: list[str] = []
    asked_back: list[str] = []
    no_reply: list[int] = []  # questions for which the model was tried and never replied in time
    asked_model: list[int] = []  # model calls of each question, from the server log
    failed = ""

    def shot(page, title: str, seconds: float, said: str = "", element=None, at: str = "", must: str = "",
             ai: int | None = None) -> None:
        """One step. element: a picture of that part only; else the screen, from the top or from `at`. must: words that
        have to be on it, so that an empty or half-loaded page is never taken for a good one."""
        name = f"{len(steps) + 1:02d}.png"
        took = f"{seconds:.1f} s" if ai is None else f"{'with AI' if ai else 'without AI'}, {seconds:.1f} s"
        label = f"Step {len(steps) + 1}: {title} - {took}\n{stamp(commit)}"
        page.wait_for_load_state("load")
        target = element if element is not None else page.locator(at).first if at else page.locator("body")
        if must and must not in target.inner_text() + (page.inner_text("body") if at else ""):
            raise RuntimeError(f"picture '{title}': '{must}' is not on the page")
        target.evaluate("(node, a) => { const b = document.createElement('div'); b.id = 'record-label';"
                        " b.textContent = a[0]; b.style.cssText = 'background:#111;color:#fff;padding:8px 12px;"
                        "white-space:pre-line;font:bold 15px system-ui;margin-bottom:8px';"
                        " if (a[1]) node.before(b); else node.prepend(b); window.scrollTo(0, 0);"
                        " if (a[1]) b.scrollIntoView({block: 'start'}); }", [label, bool(at) and element is None])
        if element is not None:
            # the question box sticks to the bottom of the window and would lie over a long answer in its picture
            page.evaluate("() => document.querySelectorAll('body *').forEach(n => {"
                          " if (['sticky', 'fixed'].includes(getComputedStyle(n).position)) n.style.position = 'static'; })")
            element.screenshot(path=str(out / name))
        else:
            page.screenshot(path=str(out / name))
        page.evaluate("() => document.getElementById('record-label')?.remove()")
        steps.append({"title": title, "seconds": round(seconds, 1), "took": took, "calls": ai, "said": said, "picture": name})
        real.say(f"STEP {len(steps)} {title}: {took} calls={ai} {said[:200]}")

    def log_text() -> str:
        return (work / "server.log").read_text(encoding="utf-8", errors="replace")

    def model_calls() -> int:
        """Replies of the model to a question or to learning: the lines the app writes for them. Not the reading-ahead
        ("call=warm") and not the app's own check every two minutes that the model still answers (it writes no such line)."""
        text = log_text()
        return text.count("PLAN-MODEL time call=") - text.count("PLAN-MODEL time call=warm")

    def model_tries() -> int:
        """Readings of a question the app started with the model, with or without a reply in time."""
        return log_text().count("PLAN-MODEL think=")

    def model_quiet(quiet: float = 240.0, limit: float = 3600.0) -> None:
        """The AI learns words by itself after a Build, one call of up to some minutes after the other. Wait until it has
        stopped, so that every call counted during a question belongs to that question."""
        began = since = time.monotonic()
        seen = model_calls()
        while time.monotonic() - since < quiet:
            if time.monotonic() - began > limit:
                raise RuntimeError("the model did not come to rest")
            time.sleep(10)
            if model_calls() != seen:
                seen, since = model_calls(), time.monotonic()

    def read_quiet(quiet: float = 240.0, limit: float = 1200.0) -> None:
        """After a Build or a changed right the model first reads each person's list ("call=warm"); a question asked before
        that is answered without the AI. Wait until no such reading has ended for a while."""
        began = since = time.monotonic()
        seen = log_text().count("PLAN-MODEL time call=warm")
        while time.monotonic() - since < quiet:
            if time.monotonic() - began > limit:
                raise RuntimeError("the model did not finish reading the lists")
            time.sleep(10)
            if log_text().count("PLAN-MODEL time call=warm") != seen:
                seen, since = log_text().count("PLAN-MODEL time call=warm"), time.monotonic()

    def said_calls(calls: int, tried: int = 0) -> str:
        if calls:
            return f"The AI model was asked and replied {calls} time(s) for this."
        if tried:
            return ("The app turned to the AI model, but no reply came within the time limit; the app went on without it.")
        return "This question never needed the AI model: 0 model calls."

    def submit(page, selector: str) -> None:
        with page.expect_navigation(timeout=300000):
            page.click(selector, timeout=300000)
        page.wait_for_load_state("load")

    def open_all(page) -> None:
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")

    try:
        model_file = core.install_local_model_assets(work)
        began = time.monotonic()
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        started = time.monotonic() - began
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def new_page():
                page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
                page.set_default_timeout(120000)
                return page

            page = new_page()
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            real.SECRETS.append(token)
            shot(page, "Start the app: first page", started, "The app answers on 127.0.0.1 only.", must="Setup code")
            for field, value in (("#setup_code", token), ("#username", admin_user), ("#password", admin_pass), ("#confirm", admin_pass)):
                page.fill(field, value)
            submit(page, "button[type=submit]")
            real.sign_in_on(page, url, admin_user, admin_pass)

            page.goto(url + "/admin/model")
            page.select_option("select[name=model_file]", model_file)
            shot(page, "Choose the AI model", 0.0, f"The model file {model_file} runs inside this machine.", must="Test and use this AI")
            began = time.monotonic()
            submit(page, "form[action='/admin/model/test'] button")
            while True:
                page.goto(url + "/admin/model")
                if "Status: Ready" in page.inner_text("body"):
                    break
                if time.monotonic() - began > 300:
                    raise RuntimeError("the model was not ready after the test")
                time.sleep(3)
            shot(page, "Test and use this AI", time.monotonic() - began, "Status: Ready", must="Status: Ready")

            began = time.monotonic()
            page.select_option("select[name=answers_questions]", "on")
            submit(page, "form[action='/admin/model/settings'] button")
            page.goto(url + "/admin/model")
            if page.input_value("select[name=answers_questions]") != "on":
                raise RuntimeError("AI answering did not stay on")
            shot(page, "Switch AI answering on", time.monotonic() - began, "From here on the AI reads the questions.",
                 at="h2#ai", must="AI answering")

            began = time.monotonic()
            real.fill_connection(page, url, DATABASE, sqlite_path)
            shot(page, "Connect the database", time.monotonic() - began, "Practice data, read only; all tables are chosen.",
                 must="Connection works")

            page.goto(url + "/admin/sources?select=all")
            if page.locator("form[action='/admin/sources/choice'] button").count():
                submit(page, "form[action='/admin/sources/choice'] button")
            began = time.monotonic()
            submit(page, "form[action='/admin/sources/build'] button")
            state = core.wait_for_build(timeout=900)
            built = time.monotonic() - began
            page.goto(url + "/admin/sources")
            if state != "ready":
                raise RuntimeError(f"Build ended with {state}")
            shot(page, "Build", built, "Build finished.", at="h2:has-text('Build the knowledge layer'), h3:has-text('Build the knowledge layer')",
                 must="The knowledge layer is ready")

            began = time.monotonic()
            done, learned = core.wait_learned(page, url, 2700)  # presses "Learn now"
            quiet = 90.0 if done else 240.0
            model_quiet(quiet)
            waited = time.monotonic() - began - quiet  # the last stretch only proves that it has stopped
            page.goto(url + "/admin/understood")
            shot(page, "Layer page: what the app understood", max(waited, 0.0),
                 f"The AI learns everyday words after a Build, and waits while the app is used. The recording pressed 'Learn now' "
                 f"and waited ({learned}). Questions asked earlier can be slower.",
                 must="This is what I understood")

            began = time.monotonic()
            pressed: set[str] = set()
            while len(pressed) < 60:
                cards = page.locator("article.u-doubt:visible")
                keys = [cards.nth(i).get_attribute("data-doubt") for i in range(cards.count())]
                key = next((k for i, k in enumerate(keys) if k not in pressed
                            and cards.nth(i).locator(".u-buttons button:not(.secondary)").count()), None)
                if key is None:
                    break
                pressed.add(key)
                with page.expect_navigation():
                    page.locator(f'article.u-doubt[data-doubt="{key}"] .u-buttons button:not(.secondary)').click()
                page.goto(url + "/admin/understood")
            shot(page, "Confirm the open questions", time.monotonic() - began, f"Pressed Yes {len(pressed)} times.", must="No open question")

            began = time.monotonic()
            page.goto(url + "/admin/data")
            table = page.locator("details:has(article.card)").filter(has_text="Order Details").last
            table.evaluate("e => e.open = true")
            column = table.locator("article.card").filter(has=page.locator("strong", has_text="quantity")).first
            column.wait_for()
            seconds = time.monotonic() - began
            shot(page, "Open a column", seconds, "The column quantity of the order lines, with what the app proposes for it.",
                 element=column, must="quantity")

            began = time.monotonic()
            page.goto(url + "/admin/users")
            open_all(page)
            form = "form[action='/admin/roles/create']"
            page.fill(form + " input[name=role]", role)
            submit(page, form + " button[type=submit]")
            open_all(page)
            form = "form[action='/admin/users/create']"
            page.fill(form + " input[name=username]", reader_user)
            page.select_option(form + " select[name=role]", role)
            page.fill(form + " input[name=temporary_password]", temporary)
            submit(page, form + " button[type=submit]")
            open_all(page)
            rights = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{role}']"))
            boxes = rights.locator("input[type=checkbox][name^='r:']")
            for i in range(boxes.count()):
                boxes.nth(i).check()
            with page.expect_navigation():
                rights.locator("button[type=submit]").click()
            shot(page, "Make a user and give rights", time.monotonic() - began, "The user may read every table.", must="Role reader: sees 13 of 13 tables")

            reader = new_page()
            real.sign_in_on(reader, url, reader_user, temporary)
            if reader.locator("#current_password").count():
                for field, value in (("#current_password", temporary), ("#password", chosen), ("#confirm", chosen)):
                    reader.fill(field, value)
                submit(reader, "button[type=submit]")
                if reader.locator("#username").count():
                    real.sign_in_on(reader, url, reader_user, chosen)

            def rows(item: dict) -> list[tuple]:
                """(company, value) as the database has it; a tie keeps every top one."""
                with contextlib.closing(sqlite3.connect(sqlite_path)) as conn:
                    found = [(str(r[0]), r[-1]) for r in conn.execute(item["sql"]).fetchall()]
                return [r for r in found if r[1] == found[0][1]] if item.get("ties") else found

            def shows(item: dict, expected, answer: str) -> bool:
                if item["expect"] != "names":
                    return real.shows(answer, expected)
                lines = answer.splitlines()
                if len(expected) == 1 or item.get("ties"):  # one winner can stand as a big number under its name
                    lines = [*lines, " ".join(lines)] if len(lines) < 4 else lines
                found = [any(name.casefold() in line.casefold() and real.shows(line, value) for line in lines)
                         for name, value in expected]
                return any(found) if item.get("ties") else all(found)

            def words(item: dict, expected) -> str:
                if item["expect"] != "names":
                    return str(expected)
                return "; ".join(f"{name} {round(value, 2):,}" for name, value in expected)

            def turn(kind: str, item: dict, number: int) -> None:
                if item["expect"] == "refused":
                    expected = None
                else:
                    expected = rows(item) if item["expect"] == "names" else core.query_scalar(sqlite_path, item["sql"])
                head = f"Question {number} of {TOTAL}{kind}: {item['text']}"
                before, tries = model_calls(), model_tries()
                began = time.monotonic()
                got, answer, _whole = core.ask_question(reader, item["text"])
                seconds = time.monotonic() - began
                calls, tried = model_calls() - before, model_tries() - tries
                total, total_tried = calls, tried
                card = reader.locator("#answer article").last
                if "still getting ready" in card.inner_text():
                    raise RuntimeError(f"question {number} was asked before the AI was ready")
                if got == "ask-back" and expected is not None and len(core.offered(reader)) >= 1:
                    asked_back.append(item["id"])
                    shot(reader, head + " (a card asks back)", seconds, "The user picks a reading. " + said_calls(calls, tried), element=card,
                         ai=calls or tried)
                    before, tries = model_calls(), model_tries()
                    began = time.monotonic()
                    places = core.offered(reader)  # the person presses the reading that says what was typed
                    buttons = card.locator(".choices button")
                    place = next((i for i in places if "total amount" in buttons.nth(i).inner_text()), places[0])
                    got, answer, _whole = core.press(reader, place)
                    seconds = time.monotonic() - began
                    calls, tried = model_calls() - before, model_tries() - tries
                    total, total_tried = total + calls, total_tried + tried
                    card = reader.locator("#answer article").last
                    head = f"Question {number} of {TOTAL}: after one click on the card"
                if expected is None:
                    good = got != "result"
                    said = "Refused, as it must be: the database has no such number." if good else "WRONG: it must be refused."
                    if not good:
                        wrong.append(item["id"])
                elif got == "result" and shows(item, expected, answer):
                    said = f"Checked against the database: {words(item, expected)} is correct."
                elif got == "result":
                    said = f"WRONG: the database says {words(item, expected)}."
                    wrong.append(item["id"])
                else:
                    said = f"Not answered. The database says {words(item, expected)}."
                asked_model.append(total)
                no_reply.append(int(bool(total_tried and not total)))
                shot(reader, head, seconds, f"{said} {said_calls(calls, tried)}", element=card, ai=calls or tried)

            model_quiet(quiet)
            read_quiet()
            reader.goto(url + "/chat")
            number = 0
            for name in SENTENCES:
                reader.goto(url + "/chat")
                number += 1
                turn("", items[name], number)
            reader.goto(url + "/chat")
            for place, name in enumerate(FOLLOWUPS):
                number += 1
                turn(" (follow-up)" if place else " (starts a conversation)", items[name], number)

            # customers' names are protected until the administrator says Yes once
            names_form = ("form[action='/admin/understood/names']:has(input[name=subject]"
                          f"[value='{named['table']}.*names'])")

            def customers_card():
                page.goto(url + "/admin/understood")
                return page.locator("article.card").filter(has=page.locator(names_form))

            began = time.monotonic()
            card = customers_card().first
            shot(page, "Customer names are protected", time.monotonic() - began,
                 "Until the administrator says Yes, no answer names a customer.", element=card,
                 must="Yes, show these names in answers")
            began = time.monotonic()
            with page.expect_navigation():
                page.locator(names_form + " button").click()
            page.goto(url + "/admin/understood")
            taken = page.locator("details:has(form[action='/admin/understood/take-back'] input[value='"
                                 f"{named['table']}.*names'])").last
            if page.locator(names_form).count() or not taken.count():
                raise RuntimeError("the customers' names are still closed after the Yes")
            taken.evaluate("e => e.open = true")
            shot(page, "The administrator says Yes to customer names", time.monotonic() - began,
                 "One button, pressed once; it can be taken back. From here on answers may name customers.", element=taken,
                 must="Take back")
            read_quiet()  # the lists now have customers' names: the model reads them again before the next question

            for name in (*AFTER_NAMES, LAST_REFUSED):
                reader.goto(url + "/chat")
                number += 1
                turn("", items[name], number)
            browser.close()
            if not log_text().count("PLAN-MODEL time call=warm"):  # the model never read a list: AI not at work
                raise RuntimeError("AI answering is on, but the model never read a list")
    except Exception as exc:  # noqa: BLE001 - the page is written with what was reached, and says so
        traceback.print_exc()
        failed = real.redact(f"{type(exc).__name__}: {exc}")[:400]
    finally:
        app.stop()
        log = work / "server.log"
        if log.exists():
            (out / "server.log").write_text(real.redact(log.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")

    if wrong:
        failed = (failed + " " if failed else "") + "wrong answers: " + ", ".join(wrong)
    write_page(out, commit, steps, failed)
    (out / "steps.json").write_text(json.dumps({"commit": commit, "failed": failed, "cards": asked_back, "model_calls": asked_model, "no_reply": no_reply, "steps": steps}, indent=1), encoding="utf-8")
    real.say(f"RECORD {'RED ' + failed if failed else 'GREEN'} steps={len(steps)} cards={len(asked_back)} model_calls={asked_model}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    return record(args.commit, Path(args.out))


if __name__ == "__main__":
    sys.exit(main())
