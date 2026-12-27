"""The demo run (GitHub Windows runner, never shipped): invented shop data, the really built app as its own process on
127.0.0.1, a real Chromium that creates the administrator, the user and the rights, confirms the data review and asks the 20
questions; then a short video of a normal session. Reuses scripts/web/real_start.py (app process, fallbacks).

It runs against any branch: what the branch has (settings file, admin pages) is used, else the older way, and both are listed.

Usage: python scripts/demo/run_demo.py <out_dir>   (exit 1 = a WRONG result, or not all questions could be asked)
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "web"), str(REPO)]

import data  # noqa: E402
import page as owner_page  # noqa: E402
import questions  # noqa: E402
import real_start as rs  # noqa: E402
from judge import judge, missing_notes  # noqa: E402

rs.SOURCE_ID, rs.ROLE, rs.GRANTED = data.SOURCE_ID, data.ROLE, data.GRANTED
rs.ADMIN_USER, rs.PLAIN_USER = "admin_demo", "shop_user"
VIDEO_QUESTIONS = (1, 2, 9, 14, 15)
SIZE = {"width": 1100, "height": 800}

# The answer area of the last card, without question, period and source; works on the older and the newer page layout.
READ = """a => {
  const card = a.textContent, id = a.querySelector('.message-id code'), turn = a.querySelector('.turn-answer');
  let text = null, refused = !!id;
  if (turn) {
    refused = !turn.classList.contains('result');
    const rows = [...turn.querySelectorAll('table.answer-table tr')];
    const one = turn.querySelector('.answer-number');
    if (rows.length) text = rows.map(r => [...r.cells].map(c => c.textContent).join(': ')).join('\\n');
    else if (one) text = one.textContent;
    else text = [...turn.querySelectorAll('.answer-text')].map(e => e.textContent).join('\\n');
  } else if (a.querySelector('h2 + p')) text = a.querySelector('h2 + p').textContent;
  return {card, text: text === null ? card : text, refused, message_id: id ? id.textContent : '',
          visible: (turn || a).innerText, notes: [...a.querySelectorAll('.answer-notes li')].map(e => e.textContent)};
}"""
PHONE = {"width": 360, "height": 780}

STEPS: list[str] = []


def note(text: str) -> None:
    STEPS.append(rs.redact(text))
    rs.say("STEP " + text)


def submit(page, selector: str) -> None:
    with page.expect_navigation():
        page.click(selector)
    page.wait_for_load_state("load")


def sign_in(page, url: str, user: str, password: str) -> None:
    page.goto(url + "/login")
    page.fill("#username", user)
    page.fill("#password", password)
    submit(page, "button[type=submit]")


def ask(page, url: str, question: str) -> dict:
    page.goto(url + "/chat")
    page.fill("#question", question)
    began = time.monotonic()
    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=120000) as waited:
        page.click("form[action='/ask'] button[type=submit]")
    status = waited.value.status
    article = page.locator("#answer article").last
    try:
        article.wait_for(timeout=15000)
    except Exception:  # noqa: BLE001 - an error card has no article
        body = page.locator("body").inner_text()
        return {"error": True, "text": "", "card": body, "refused": False, "message_id": "", "shown": f"app error (HTTP {status})",
                "seconds": round(time.monotonic() - began, 1)}
    seconds = round(time.monotonic() - began, 1)
    return {"error": status != 200, "seconds": seconds}


def read_card(page, got: dict) -> dict:
    if "shown" not in got:
        got.update(page.locator("#answer article").last.evaluate(READ))
        words = " | ".join(line.strip() for line in got["text"].split("\n") if line.strip())
        got["shown"] = words + (f" [{got['message_id']}]" if got["message_id"] else "")
    return got


def make_users(admin, url: str, passwords: dict[str, str]) -> None:
    """The administrator's own pages, as a person does it."""
    response = admin.goto(url + "/admin/users")
    if response is None or response.status != 200:
        raise RuntimeError("this version has no admin pages: no user can be created by clicking")
    admin.fill("form[action='/admin/roles/create'] input[name=role]", data.ROLE)
    submit(admin, "form[action='/admin/roles/create'] button[type=submit]")
    form = "form[action='/admin/users/create'] "
    admin.fill(form + "input[name=username]", rs.PLAIN_USER)
    admin.select_option(form + "select[name=role]", data.ROLE)
    admin.fill(form + "input[name=temporary_password]", passwords["first"])
    submit(admin, form + "button[type=submit]")
    admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
    rights = admin.locator(f"form[action='/admin/rights']:has(input[name=role][value='{data.ROLE}'])")
    ticked, offered = [], []
    for box in rights.locator("input[type=checkbox]").all():
        path = box.get_attribute("name").split(":", 1)[1]
        offered.append(path)
        if path != data.SOURCE_ID and path.rsplit("/", 1)[-1] in data.GRANTED:
            box.check()
            ticked.append(path)
    with admin.expect_navigation():
        rights.locator("button[type=submit]").click()
    note(f"user and rights created by clicking on the admin page; ticked: {', '.join(ticked) or 'nothing'}; "
         f"offered: {', '.join(offered) or 'nothing'}")


def confirm_data(admin, url: str, options: list[str]) -> None:
    response = admin.goto(url + "/admin/data")
    button = admin.locator("form[action='/admin/data/confirm'] button[type=submit]")
    if response is not None and response.status == 200:
        if button.count():
            with admin.expect_navigation():
                button.click()
            note("the administrator confirmed the data review with the button on the admin page")
        else:
            note("the admin page Confirm data had nothing to confirm")
        recommended = admin.locator("form[action='/admin/data/recommended'] button[type=submit]")
        if recommended.count():
            with admin.expect_navigation():
                recommended.click()
            note("the administrator pressed Use the recommended choices")
        return
    done = subprocess.run([sys.executable, "-m", "autorag.app_main", *options, "--confirm-review"], cwd=REPO, capture_output=True,
                          text=True, timeout=300, env=dict(os.environ, PYTHONPATH=str(REPO)))
    said = (done.stdout + done.stderr).strip()
    note(f"data review confirmed by command (exit {done.returncode}): {said[-200:]}")


def saved_views(page, url: str) -> dict:
    """The same turn in the saved conversation, and once more after a reload: what a person sees there."""
    page.goto(url + "/chat?conversation_id=" + page.locator("#conversation-id").input_value())
    turn = page.locator("#answer article .turn-answer").last
    saved = turn.inner_text()
    address = page.url
    page.reload()
    return {"saved": saved, "reloaded": turn.inner_text(), "address": address}


def later_views(page, rows: list[dict], kept: dict) -> None:
    """Every saved conversation opened once more after ALL later questions (history) and reloaded: the same words as live."""
    for row in rows:
        address, first = kept.get(row["number"], ("", ""))
        if not address:
            continue
        page.goto(address)
        turn = page.locator("#answer article .turn-answer").last
        seen = turn.inner_text()
        page.reload()
        again = turn.inner_text()
        same = first == seen == again
        rs.say(f"Q{row['number']:02d} AT THE END same={same}" + ("" if same else " reads: " + " / ".join(rs.redact(seen).split())))
        if not same:
            row["saved_same"] = False
            row["saved_page"] = rs.redact(seen if seen != first else again)


def queries_so_far(audit: Path) -> int:
    conn = sqlite3.connect(audit)
    try:
        return conn.execute("SELECT COUNT(*) FROM audit_events WHERE event_type = 'sql_query_executed'").fetchone()[0]
    finally:
        conn.close()


def picture_of(page, path: Path, size: dict = SIZE) -> None:
    """A window as tall as the page: a full-page photo would draw the box that sticks to the bottom across the card."""
    tall = page.evaluate("document.documentElement.scrollHeight")
    page.set_viewport_size(size)
    tall = page.evaluate("document.documentElement.scrollHeight")  # the height depends on the width
    page.set_viewport_size({"width": size["width"], "height": max(size["height"], tall)})
    page.wait_for_timeout(150)
    page.screenshot(path=str(path))
    page.set_viewport_size(SIZE)


def video(browser, out: Path, url: str, password: str, asked: list[dict]) -> None:
    context = browser.new_context(viewport=SIZE, record_video_dir=str(out / "video"), record_video_size=SIZE)
    try:
        page = context.new_page()
        sign_in(page, url, rs.PLAIN_USER, password)
        for q in asked:
            if q["number"] in VIDEO_QUESTIONS:
                page.goto(url + "/chat")
                page.locator("#question").press_sequentially(q["text"], delay=35)
                with page.expect_response(lambda r: r.url.endswith("/ask"), timeout=120000):
                    page.click("form[action='/ask'] button[type=submit]")
                page.wait_for_timeout(2500)
        submit(page, "form[action='/logout'] button[type=submit]")
        page.wait_for_timeout(1500)
        recording = page.video
    finally:
        context.close()
    shutil.copyfile(recording.path(), out / "session.webm")


def run(out: Path, rows: list[dict]) -> None:
    from playwright.sync_api import sync_playwright

    work = Path(tempfile.mkdtemp(prefix="demo_", dir=os.environ.get("RUNNER_TEMP") or None))
    database, log = work / "shop.sqlite", work / "server.log"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    rs.SECRETS.extend(passwords.values())
    app = None
    try:
        counts = data.make_database(database)
        data.make_pack(work / "packs" / data.PACK_ID)
        note("invented database (rows): " + ", ".join(f"{t} {n}" for t, n in counts.items()))
        asked = questions.build(database)

        from autorag import app_main
        from autorag.engine.config import ConfigService

        settings = {"sources": {"sql_connections": [{"id": data.SOURCE_ID, "dialect": "sqlite", "server": "local",
                                                     "database": str(database), "domain_pack": data.PACK_ID}]},
                    "knowledge": {"domain_packs_folder": str(work / "packs"), "active_domain_pack": data.PACK_ID}}
        options: list[str] = []
        if hasattr(app_main, "settings_path"):
            (work / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
            options = ["--settings", str(work / "settings.yaml")]
            note("settings given to the app as the administrator's settings file")
        # The older way, and also what the helpers of this script read (the throwaway checkout on the runner only).
        defaults = ConfigService().defaults_path
        merged = yaml.safe_load(defaults.read_text(encoding="utf-8"))
        rs.merge_into(merged, settings)
        defaults.write_text(yaml.safe_dump(merged, sort_keys=False, allow_unicode=True), encoding="utf-8")
        if not options:
            note("this version reads no settings file: the settings were written into its defaults on the runner")
        url = f"http://127.0.0.1:{int(ConfigService().load().get('network.engine_port'))}"
        token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        svc = ConfigService()
        audit = app_main._under(app_main.app_root(svc), svc.load().get("logging.folder")) / str(  # noqa: SLF001
            svc.engine_setting("app_main", "audit_file"))

        app = rs.App(log, url, ("-m", "autorag.app_main", *options))
        note(f"app started and served its first page after {app.start(limit=600)} seconds (the first start reads the data)")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            admin = browser.new_context(viewport=SIZE).new_page()
            admin.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            admin.fill("#setup_code", token)
            admin.fill("#username", rs.ADMIN_USER)
            admin.fill("#password", passwords["admin"])
            admin.fill("#confirm", passwords["admin"])
            submit(admin, "button[type=submit]")
            sign_in(admin, url, rs.ADMIN_USER, passwords["admin"])
            make_users(admin, url, passwords)
            confirm_data(admin, url, options)

            user = browser.new_context(viewport=SIZE).new_page()
            sign_in(user, url, rs.PLAIN_USER, passwords["first"])
            if "/password-change" in user.url:
                user.fill("#current_password", passwords["first"])
                user.fill("#password", passwords["chosen"])
                user.fill("#confirm", passwords["chosen"])
                submit(user, "button[type=submit]")
                if "/login" in user.url:  # the change ends the session; the address carries a notice
                    sign_in(user, url, rs.PLAIN_USER, passwords["chosen"])
                password = passwords["chosen"]
            else:
                password = passwords["first"]
            note("the normal user signed in (and changed the first password if asked): " + user.url)

            kept: dict = {}
            for q in asked:
                picture = f"q{q['number']:02d}.png"
                queries = "-"
                try:
                    before = queries_so_far(audit)
                    got = ask(user, url, q["text"])
                    queries = queries_so_far(audit) - before
                    picture_of(user, out / picture)
                    got = read_card(user, got)
                    picture_of(user, out / picture.replace(".png", "-360.png"), PHONE)
                    user.set_viewport_size(SIZE)
                    if not got.get("error"):
                        got.update(saved_views(user, url))
                        kept[q["number"]] = (got["address"], got.get("visible", ""))
                except Exception as exc:  # noqa: BLE001 - listed, never hidden
                    got = {"error": True, "text": "", "card": "", "refused": False, "seconds": "-",
                           "shown": f"the question could not be asked: {type(exc).__name__}"}
                    if "/login" in user.url:
                        sign_in(user, url, rs.PLAIN_USER, password)
                found = judge(q, got)
                rows.append({"number": q["number"], "kind": q["kind"], "question": q["text"], "class": q["class"],
                             "expected": questions.expected_words(q), "shown": rs.redact(got["shown"])[:600],
                             "seconds": got["seconds"], "picture": picture, "reason": q["shows"], "queries": queries,
                             "page": rs.redact(got.get("visible", got["shown"])), "notes": got.get("notes", []),
                             "note_expected": bool(q.get("notes")),
                             "note_visible": bool(q.get("notes")) and not missing_notes(q, got),
                             "saved_same": got.get("visible") == got.get("saved") == got.get("reloaded"), **found})
                if not rows[-1]["saved_same"] and "saved" in got:
                    rows[-1]["saved_page"] = rs.redact(got["saved"])
                    rs.say(f"Q{q['number']:02d} SAVED CONVERSATION reads: " + " / ".join(rows[-1]["saved_page"].split()))
                rs.say(f"Q{q['number']:02d} queries={queries} saved_same={rows[-1]['saved_same']} "
                       f"note_visible={rows[-1]['note_visible'] if q.get('notes') else '-'} page="
                       + " / ".join(line for line in rows[-1]["page"].split("\n") if line.strip()))
                rs.say(f"Q{q['number']:02d} {found['verdict']:7} intended={found['as_intended']} {got['seconds']}s "
                       f"| {q['text']} | expected {rows[-1]['expected']} | shown {rows[-1]['shown']} {found['note']}")
            try:
                later_views(user, rows, kept)
                note("all saved conversations were opened again after the last question")
            except Exception as exc:  # noqa: BLE001 - listed, never hidden
                note(f"saved conversations not opened again: {type(exc).__name__}: {str(exc)[:200]}")
            try:
                video(browser, out, url, password, asked)
                note("video recorded: sign in, five questions, sign out")
            except Exception as exc:  # noqa: BLE001 - the video is extra; its failure is said, not hidden
                note(f"no video: {type(exc).__name__}: {str(exc)[:200]}")
            browser.close()
    finally:
        if app is not None:
            app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        (out / "server.log").write_text(rs.redact(text), encoding="utf-8")
        for line in rs.redact(text).splitlines()[-40:]:
            print("  log| " + line)
        blocked = rs.network_block()
        if blocked:
            note("the app's network guard recorded a block: " + blocked)


def open_page(out: Path) -> None:
    """The owner page once in a real browser, wide and phone size: every picture must load; pictures of the page itself."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, size in (("page-1100.png", SIZE), ("page-360.png", PHONE)):
            page = browser.new_page(viewport=size)
            page.goto((out / "index.html").as_uri())
            page.wait_for_load_state("load")
            total, broken = page.evaluate("() => [document.images.length, [...document.images].filter(i => !i.naturalWidth).length]")
            wider = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            page.screenshot(path=str(out / name), full_page=True)
            rs.say(f"PAGE opened in the browser at {size['width']} px: pictures={total} broken={broken} wider_than_window={wider}")
            page.close()
        browser.close()


def main(out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = HERE / "demo_target.txt"
    words = target.read_text(encoding="utf-8").split() if target.exists() else []
    info = dict(zip(("branch", "commit"), words))
    rows: list[dict] = []
    crashed = ""
    try:
        run(out, rows)
    except Exception as exc:  # noqa: BLE001 - the page is written even then
        traceback.print_exc()
        crashed = rs.redact(f"{type(exc).__name__}: {str(exc)[:600]}")
        note("the run stopped early: " + crashed)
    wrong = [r["number"] for r in rows if r["verdict"] == "WRONG"]
    (out / "results.json").write_text(json.dumps({**info, "questions": rows, "steps": STEPS}, indent=1), encoding="utf-8")
    owner_page.write(out, info, rows, STEPS)
    try:
        open_page(out)
    except Exception as exc:  # noqa: BLE001 - said, not hidden
        rs.say(f"PAGE not opened in the browser: {type(exc).__name__}: {str(exc)[:200]}")
    red = bool(wrong) or bool(crashed) or len(rows) != 20
    rs.say(f"SUMMARY asked={len(rows)} " + " ".join(f"{v}={sum(r['verdict'] == v for r in rows)}" for v in
           ("RIGHT", "WRONG", "REFUSED")) + f" as_intended={sum(r['as_intended'] for r in rows)} wrong_questions={wrong}")
    rs.say("RESULT " + ("RED" if red else "GREEN"))
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "demo-out"))
