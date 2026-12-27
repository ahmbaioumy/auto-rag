"""Recorded run: drives the STARTED app with AI on over practice data and writes one offline HTML page.

One picture per step with its seconds on it. Built on scripts/corecheck (same start, same pictures, same checks); a wrong
number or a step that does not work ends with exit code 1, and the page says so.

Usage:  python -u scripts/record/run.py --commit <product commit> --out out/record
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import platform
import secrets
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
# nine typed questions (two of them answer with a card, one must be refused) and three follow-ups: twelve
SENTENCES = ("nw-s01", "nw-s02", "nw-s08", "nw-s09", "nw-e01", "nw-s11", "nw-e02", "nw-e04", "nw-e03")
FOLLOWUPS = ("nw-f01", "nw-f02", "nw-f03")
TITLE = "Auto-RAG, AI on: recorded run"


def machine() -> str:
    import psutil

    where = "a GitHub-hosted runner" if os.environ.get("GITHUB_ACTIONS") else "a local computer"
    return (f"{where} ({platform.system()} {platform.release()}, {os.cpu_count()} processor threads, "
            f"{psutil.virtual_memory().total / 2**30:.0f} GB memory, no graphics card used)")


def stamp(commit: str) -> str:
    """The one line that stands on every page and every picture."""
    return f"Recorded on {time.strftime('%d %b %Y')}, {machine()}, version {commit}, practice data"


def write_page(out: Path, commit: str, steps: list[dict], failed: str) -> None:
    """One file, no network: pictures inside it; arrows, buttons and the list on the left move through the steps."""
    slides, names = [], []
    for n, step in enumerate(steps, 1):
        picture = base64.b64encode((out / step["picture"]).read_bytes()).decode("ascii")
        names.append(f'<li><a href="#s{n}">{html.escape(step["title"])}</a> <span>{step["seconds"]:.1f} s</span></li>')
        slides.append(f'<section id="s{n}"><h2>{n}. {html.escape(step["title"])} &middot; {step["seconds"]:.1f} s</h2>'
                      f'<p class="stamp">{html.escape(stamp(commit))}</p><p>{html.escape(step["said"])}</p><img alt="" src="data:image/png;base64,{picture}"></section>')
    warn = f'<p class="bad">This run did not finish as expected: {html.escape(failed)}</p>' if failed else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>{TITLE}</title><style>
body{{font:15px/1.4 system-ui,sans-serif;margin:0;display:flex}}nav{{width:300px;height:100vh;overflow:auto;position:sticky;top:0;background:#f3f4f6;padding:12px;box-sizing:border-box}}
nav span{{color:#666}}main{{flex:1;padding:12px 24px}}section{{display:none}}section.on{{display:block}}img{{max-width:100%;border:1px solid #ccc}}
button{{font-size:16px;padding:6px 18px;margin-right:8px}}.stamp{{font-weight:bold}}.bad{{color:#b00020;font-weight:bold}}li{{margin:4px 0}}</style></head><body>
<nav><ol>{''.join(names)}</ol></nav><main><h1>{TITLE}</h1>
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
    learn_limit = float(spec["settings"]["learn_limit_seconds"])
    spec = spec[DATABASE]
    items = {i["id"]: i for i in spec["sentences"] + spec["followups"]}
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
    cards: list[str] = []
    failed = ""

    def shot(page, title: str, seconds: float, said: str = "", element=None, at: str = "", must: str = "") -> None:
        """One step. element: a picture of that part only; else the screen, from the top or from `at`. must: words that
        have to be on it, so that an empty or half-loaded page is never taken for a good one."""
        name = f"{len(steps) + 1:02d}.png"
        label = f"Step {len(steps) + 1}: {title} - {seconds:.1f} s\n{stamp(commit)}"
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
            element.screenshot(path=str(out / name))
        else:
            page.screenshot(path=str(out / name))
        page.evaluate("() => document.getElementById('record-label')?.remove()")
        steps.append({"title": title, "seconds": round(seconds, 1), "said": said, "picture": name})
        real.say(f"STEP {len(steps)} {title}: {seconds:.1f} s {said[:200]}")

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
            _all, learned = core.wait_learned(page, url, learn_limit)
            page.goto(url + "/admin/understood")
            shot(page, "Layer page: what the app understood", time.monotonic() - began,
                 f"The page is there right after the Build. Here the recording waited while the AI learned everyday words: {learned}.",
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

            def turn(kind: str, item: dict, number: int) -> None:
                expected = None if item["expect"] == "refused" else core.query_scalar(sqlite_path, item["sql"])
                head = f"Question {number} of 12{kind}: {item['text']}"
                began = time.monotonic()
                got, answer, _whole = core.ask_question(reader, item["text"])
                seconds = time.monotonic() - began
                card = reader.locator("#answer article").last
                if got == "ask-back" and expected is not None and len(core.offered(reader)) >= 1:
                    cards.append(item["id"])
                    shot(reader, head + " (a card asks back)", seconds, "The user picks a reading.", element=card)
                    began = time.monotonic()
                    got, answer, _whole = core.press(reader, core.offered(reader)[0])
                    seconds = time.monotonic() - began
                    card = reader.locator("#answer article").last
                    head = f"Question {number} of 12: after one click on the card"
                if expected is None:
                    good = got != "result"
                    said = "Refused, as it must be: the database has no such number." if good else "WRONG: it must be refused."
                    if not good:
                        wrong.append(item["id"])
                elif got == "result" and real.shows(answer, expected):
                    said = f"Checked against the database: {expected} is correct."
                elif got == "result":
                    said = f"WRONG: the database says {expected}."
                    wrong.append(item["id"])
                else:
                    said = f"Not answered. The database says {expected}."
                shot(reader, head, seconds, said, element=card)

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
            browser.close()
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
    (out / "steps.json").write_text(json.dumps({"commit": commit, "failed": failed, "cards": cards, "steps": steps}, indent=1), encoding="utf-8")
    real.say(f"RECORD {'RED ' + failed if failed else 'GREEN'} steps={len(steps)} cards={len(cards)}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    return record(args.commit, Path(args.out))


if __name__ == "__main__":
    sys.exit(main())
