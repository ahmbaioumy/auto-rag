"""OWN-28 in the really started app (GitHub Windows runner, never shipped): the demo's invented shop data, a real Chromium.
Reuses run_demo.py (users, rights, asking, reading a card, saved views, pictures), judge.py and questions.py.

1. The 20 demo questions; a refusal with buttons is followed by ONE click per button, each figure compared with own SQL here.
2. "totl sales" (figure, note, Change), an unclear question with a click, a user without the right to a name against an invented
   word, history and reload. Pictures at 1100 and 360 px.

Exit 1 = a wrong figure, a figure without its note, a difference that tells a forbidden name apart, or a step that failed.
The app gets its own empty data folder, so the run before it on the same runner changes nothing.

Usage: python scripts/demo/askback_real.py <out_dir> [ai-on | ai-model]
  ai-on: the switch "AI answers questions" is On, no model.
  ai-model: instead of 1 and 2, the real small model is chosen and tested on the admin page; the same questions are asked with
  the switch Off and then On, and every figure is judged against own SQL (ai_proof.py).
"""
from __future__ import annotations

import calendar
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "web"), str(HERE.parents[1])]

import run_demo as demo  # noqa: E402 - sets the demo's names on real_start
from judge import judge, numbers, same  # noqa: E402

from autorag.engine.config import get_message  # noqa: E402

rs, data, questions = demo.rs, demo.data, demo.questions

_LIST = re.compile(r"I can answer questions about: ([^.]*)\.")
READ_TOTL = "I read 'totl sales' as total sales."
FAULTS: list[str] = []
LINES: list[str] = []
AI_ON = "ai-on"
AI_MODEL = "ai-model"
SAID_NO_MODEL: list[int] = []  # questions whose card said that no model is ready (switch On)


def say(text: str) -> None:
    LINES.append(rs.redact(text))
    rs.say("ASKBACK " + text)


def check(ok: bool, what: str) -> None:
    say(("ok    " if ok else "FAULT ") + what)
    if not ok:
        FAULTS.append(what)


# ---- own SQL for a suggested question --------------------------------------------------------------------------------------

_SUMS = {"total sales": ("SUM(sales_amount)", "order_lines", "sale_date"),
         "sales amount": ("SUM(sales_amount)", "order_lines", "sale_date"),
         "total units sold": ("SUM(quantity)", "order_lines", "sale_date"),
         "units sold": ("SUM(quantity)", "order_lines", "sale_date"),
         "average price per unit": ("CAST(SUM(sales_amount) AS REAL) / SUM(quantity)", "order_lines", "sale_date"),
         "total returned units": ("SUM(returned_quantity)", "returns", "return_date"),
         "total hours worked": ("SUM(hours_worked)", "staff_hours", "work_date"),
         "stock on hand": ("SUM(stock_units)", "stock", "stock_date")}
_SUGGESTED = re.compile(r"What is (.+?) in (January|February|March|April|May|June|July|August|September|October|November|December)"
                        r" (\d{4})\?$")


def own_figure(database: Path, question: str) -> tuple[float, str] | None:
    """(value, "plain" | "percent") for a suggested question, from SQL written here; None = a form this script can not check."""
    found = _SUGGESTED.match(question)
    if not found:
        return None
    name, month, year = found[1], list(calendar.month_name).index(found[2]), int(found[3])
    first = f"{year}-{month:02d}-01"
    after = f"{year + month // 12}-{month % 12 + 1:02d}-01"

    def one(expression: str, table: str, column: str, where: str = "") -> float:
        with sqlite3.connect(database) as conn:
            return conn.execute(f"SELECT {expression} FROM {table} WHERE {column} >= '{first}' AND {column} < '{after}'{where}"
                                ).fetchone()[0]

    if name in ("return rate", "share of units returned"):
        return (one("SUM(returned_quantity)", "returns", "return_date")
                / one("SUM(quantity)", "order_lines", "sale_date"), "percent")
    if name not in _SUMS:
        return None
    expression, table, column = _SUMS[name]
    if table == "stock":  # a balance: the last day of the month only
        return one(expression, table, column, f" AND stock_date = (SELECT MAX(stock_date) FROM stock WHERE stock_date >= "
                                              f"'{first}' AND stock_date < '{after}')"), "plain"
    return one(expression, table, column), "plain"


# ---- the page --------------------------------------------------------------------------------------------------------------

# the demo user may see every table but staff_pay (data.GRANTED): exactly these names are forbidden to them, in every text.
# staff_hours is theirs ("total hours worked" is a permitted figure), so the word "staff" alone says nothing.
FORBIDDEN_NAMES = ("staff_pay", "pay_id", "pay_date", "pay_amount")


def forbidden_in(page, reply: dict, typed: str) -> str:
    """A forbidden name in anything this reply shows, saved and reloaded page included (the typed words themselves apart)."""
    texts = [reply.get(key) or "" for key in ("visible", "saved", "reloaded")] + [f"{v} {label}" for v, label in buttons(page)]
    for text in texts:
        for name in FORBIDDEN_NAMES:
            if name in text.replace(typed, "").casefold():
                return name
    return ""


def buttons(page) -> list[tuple[str, str]]:
    found = page.locator("#answer article").last.locator(".choices button")
    return [(found.nth(i).get_attribute("value"), found.nth(i).inner_text()) for i in range(found.count())]


def put(page, url: str, question: str) -> dict:
    got = demo.ask(page, url, question)
    return demo.read_card(page, got)


def click(page, value: str) -> dict:
    """One click on the button that sends `value`, in the same conversation."""
    turns = page.locator("#answer article").count()
    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=120000):
        page.locator("#answer article").last.locator(f'.choices button[value="{value}"]').click()
    page.locator("#answer article").nth(turns).wait_for(timeout=30000)  # the page's policy forbids wait_for_function
    return demo.read_card(page, {"error": False, "seconds": "-"})


def both_sizes(page, out: Path, name: str) -> None:
    demo.picture_of(page, out / f"{name}-1100.png")
    demo.picture_of(page, out / f"{name}-360.png", demo.PHONE)
    page.set_viewport_size(demo.SIZE)


def has_figure(reply: dict) -> bool:
    return not reply.get("refused") and bool(numbers(reply.get("text", "")))


def figure_is(reply: dict, value: float, kind: str) -> bool:
    shown = numbers(reply.get("text", ""))
    return not reply.get("refused") and len(shown) == 1 and same(shown[0][0], shown[0][1], value, kind)


def judged_click(database: Path, value: str, reply: dict) -> str:
    """RIGHT / no number / WRONG for the reply to one clicked suggestion."""
    if not has_figure(reply):
        return "no number"
    own = own_figure(database, value)
    return "RIGHT" if own is not None and figure_is(reply, *own) else "WRONG"


# ---- the run ---------------------------------------------------------------------------------------------------------------

def twenty(page, url: str, database: Path, asked: list[dict], out: Path) -> None:
    tally = {"right_before": 0, "right_after_click": []}
    for q in asked:
        number = q["number"]
        got = put(page, url, q["text"])
        got.update(demo.saved_views(page, url))
        found = judge(q, got)
        offered = buttons(page)
        say(f"NUMBERS Q{number:02d} {numbers(got.get('text', ''))} {[label for _, label in offered]}")
        say(f"TIME Q{number:02d} {got.get('seconds')} s {'refused' if got.get('refused') else 'answered'}")
        if get_message("MSG-AI-02") in got.get("visible", ""):
            SAID_NO_MODEL.append(number)
        both_sizes(page, out, f"q{number:02d}")
        check(found["verdict"] != "WRONG", f"Q{number:02d} {found['verdict']} {q['text']} | {got['shown'][:300]} {found['note']}")
        live, later = got.get("visible", ""), got.get("saved", "")
        same_views = live == later == got.get("reloaded")
        # a refusal that only lists names is shown once, later as its fixed text without the list and without any digit (n12 F6)
        fixed = bool(got.get("refused")) and not offered and later == got.get("reloaded") and \
            "I can answer questions about" not in later and not any(ch.isdigit() for ch in later)
        check(same_views or fixed, f"Q{number:02d} saved and reloaded: the same, or the fixed text without list | {later!r}")
        if found["verdict"] == "RIGHT":
            tally["right_before"] += 1
            if number == 17:
                for view in ("visible", "saved", "reloaded"):
                    check(READ_TOTL in got.get(view, ""), f"Q17 the note stands beside the figure ({view})")
        if not got.get("refused"):
            continue
        choices = [v for v, label in offered if v not in ("No, something else", "None of these")]
        say(f"Q{number:02d} refused; buttons={[label for _, label in offered]}")
        for index, value in enumerate(choices):
            if index:  # each further button: the question again in a new conversation, then this button
                put(page, url, q["text"])
            reply = click(page, value)
            verdict = judged_click(database, value, reply)
            both_sizes(page, out, f"q{number:02d}-click{index + 1}")
            check(verdict != "WRONG", f"Q{number:02d} after one click '{value}': {verdict} | {reply['shown'][:300]}")
            if verdict == "RIGHT":
                tally["right_after_click"].append(f"Q{number:02d} {value}")
    say(f"DEMO right without a click: {tally['right_before']}")
    say(f"DEMO right after one click: {tally['right_after_click']}")
    check(tally["right_before"] >= 13, "the 12 right ones stay and the typing mistake is right too (13 without a click)")


def owner_cases(page, url: str, database: Path, out: Path) -> None:
    march = "What is total sales in March 2025?"
    value, kind = own_figure(database, march)
    got = put(page, url, "What is totl sales in March 2025?")
    both_sizes(page, out, "a-typo")
    check(figure_is(got, value, kind), f"typo: the right figure ({value}) | {got['shown']}")
    check(READ_TOTL in got["visible"], "typo: the note stands beside the figure")
    check([label for _, label in buttons(page)] == ["Change"], "typo: the Change button")
    changed = click(page, "Change")
    both_sizes(page, out, "a-typo-change")
    check(not has_figure(changed) and len(buttons(page)) > 1, f"Change: choices, no figure | {changed['shown']}")
    other = buttons(page)[0][0]
    reply = click(page, other)
    check(judged_click(database, other, reply) == "RIGHT", f"Change, then '{other}': right figure | {reply['shown']}")

    got = put(page, url, "How is business going?")
    offered = buttons(page)
    both_sizes(page, out, "b-unclear")
    check(not has_figure(got) and len(offered) > 1 and offered[-1][0] == "None of these",
          f"unclear: choices and no figure | {[label for _, label in offered]}")
    if len(offered) > 1:
        reply = click(page, offered[0][0])
        both_sizes(page, out, "b-unclear-click")
        check(judged_click(database, offered[0][0], reply) == "RIGHT", f"unclear: the click is right | {reply['shown']}")
        check("You confirmed:" in reply["visible"], "unclear: the answer names what was confirmed")

    pairs = (("total staff pay", "total zorbe quin"), ("total staf pay", "total zorbe qui"), ("staff pay", "zorbe quin"))
    for index, (forbidden, invented) in enumerate(pairs):
        seen = []
        for name in (forbidden, invented):
            got = put(page, url, f"What is {name} in March 2025?")
            # The listed names are ranked by likeness to the TYPED letters, among the permitted names only, so two different words
            # may list them in another order. The list is compared apart (no forbidden name in it); everything else word by word.
            listed = _LIST.search(got["visible"])
            typed = f"What is {name} in March 2025?"
            check(not forbidden_in(page, got, typed), f"'{name}': no forbidden name in any text | {listed and listed[1]}")
            seen.append((_LIST.sub("LIST", got["visible"]).replace(name, "NAME"),
                         [(v.replace(name, "NAME"), label) for v, label in buttons(page)], got["message_id"]))
            both_sizes(page, out, f"c-norights{index + 1}-{'hidden' if name == forbidden else 'invented'}")
            check(not has_figure(got), f"no right / invented '{name}': no figure")
        check(seen[0] == seen[1], f"'{forbidden}' reads like the invented '{invented}': {seen[0]} / {seen[1]}")

    for typed in ("What is number of rows in staff_pay?", "What is earliest pay_date?", "What can you tell me?"):
        got = put(page, url, typed)
        got.update(demo.saved_views(page, url))
        check(not forbidden_in(page, got, typed) and not has_figure(got), f"no right '{typed}': no name of it, no figure")

    got = put(page, url, "How is business going?")
    offered = [label for _, label in buttons(page)]
    got.update(demo.saved_views(page, url))
    check(got["visible"] == got["saved"] == got["reloaded"], "history and reload show the question back as it was")
    check([label for _, label in buttons(page)] == offered, "history and reload keep the buttons")
    both_sizes(page, out, "d-reload")
    old = buttons(page)[0][0]
    reply = click(page, old)
    check(judged_click(database, old, reply) == "RIGHT", f"an old suggestion clicked from the saved page | {reply['shown']}")
    both_sizes(page, out, "d-history-after-click")
    page.reload()
    check(page.locator("#answer article").count() >= 2, "after reload both turns stand in the conversation")


def run(out: Path, ai_on: bool = False, ai_model: bool = False) -> None:
    from playwright.sync_api import sync_playwright

    work = Path(tempfile.mkdtemp(prefix="askback_", dir=os.environ.get("RUNNER_TEMP") or None))
    from autorag import app_main
    from autorag.engine.config import ConfigService

    base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
    if os.environ.get(base):  # the browser stays where the job installed it (it is looked up under the same variable)
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ[base]) / "ms-playwright"))
    os.environ[base] = str(work / "appdata")  # an app data folder of its own: empty, so the first-run page opens
    database, log = work / "shop.sqlite", work / "server.log"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    rs.SECRETS.extend(passwords.values())
    data.make_database(database)
    data.make_pack(work / "packs" / data.PACK_ID)
    asked = questions.build(database)
    settings = {"sources": {"sql_connections": [{"id": data.SOURCE_ID, "dialect": "sqlite", "server": "local",
                                                 "database": str(database), "domain_pack": data.PACK_ID}]},
                "knowledge": {"domain_packs_folder": str(work / "packs"), "active_domain_pack": data.PACK_ID}}
    options: list[str] = []
    if hasattr(app_main, "settings_path"):
        (work / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
        options = ["--settings", str(work / "settings.yaml")]
        if ai_on:
            from autorag.engine import ai_path

            suffix = str(ai_path.setting(ConfigService(), "options_file_suffix"))
            (work / ("settings.yaml" + suffix)).write_text(yaml.safe_dump({"ai.answers_questions": True}), encoding="utf-8")
    defaults = ConfigService().defaults_path
    original = defaults.read_bytes()  # the real start goes on after this script: its installs must not see the demo's source
    merged = yaml.safe_load(defaults.read_text(encoding="utf-8"))
    rs.merge_into(merged, settings)
    defaults.write_text(yaml.safe_dump(merged, sort_keys=False, allow_unicode=True), encoding="utf-8")
    url = f"http://127.0.0.1:{int(ConfigService().load().get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = rs.App(log, url, ("-m", "autorag.app_main", *options))
    try:
        app.start(limit=600)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            admin = browser.new_context(viewport=demo.SIZE).new_page()
            admin.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            admin.fill("#setup_code", token)
            admin.fill("#username", rs.ADMIN_USER)
            admin.fill("#password", passwords["admin"])
            admin.fill("#confirm", passwords["admin"])
            demo.submit(admin, "button[type=submit]")
            demo.sign_in(admin, url, rs.ADMIN_USER, passwords["admin"])
            demo.make_users(admin, url, passwords)
            demo.confirm_data(admin, url, options)
            user = browser.new_context(viewport=demo.SIZE).new_page()
            demo.sign_in(user, url, rs.PLAIN_USER, passwords["first"])
            if "/password-change" in user.url:
                user.fill("#current_password", passwords["first"])
                user.fill("#password", passwords["chosen"])
                user.fill("#confirm", passwords["chosen"])
                demo.submit(user, "button[type=submit]")
                if "/login" in user.url:
                    demo.sign_in(user, url, rs.PLAIN_USER, passwords["chosen"])
            if not rs.publish_test_app(ConfigService()):
                raise RuntimeError("scripted PublishState prerequisites were refused")
            steps = (lambda: twenty(user, url, database, asked, out), lambda: owner_cases(user, url, database, out))
            if ai_model:
                import ai_proof

                switch = work / ("settings.yaml" + ai_proof.options_suffix())
                steps = (lambda: ai_proof.prove(sys.modules[__name__], admin, user, url, database, asked, out, work, switch,
                                                passwords["chosen"]),)
            for step in steps:
                try:
                    step()
                except Exception as exc:  # noqa: BLE001 - listed, never hidden; the other part still runs
                    traceback.print_exc()
                    check(False, f"a step stopped: {type(exc).__name__}: {str(exc)[:300]}")
                    both_sizes(user, out, "error")
            browser.close()
    finally:
        app.stop()
        defaults.write_bytes(original)
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        (out / "askback-server.log").write_text(rs.redact(text), encoding="utf-8")
        for line in rs.redact(text).splitlines()[-30:]:
            print("  log| " + line)


def main(out_dir: str, mode: str = "") -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        run(out, mode == AI_ON, mode == AI_MODEL)
        if mode == AI_ON:
            check(bool(SAID_NO_MODEL), f"switch On without a model: the cards say so ({SAID_NO_MODEL})")
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        check(False, rs.redact(f"the run stopped early: {type(exc).__name__}: {str(exc)[:400]}"))
    (out / "askback.txt").write_text("\n".join(LINES), encoding="utf-8")
    say(f"RESULT {'RED' if FAULTS else 'GREEN'} faults={len(FAULTS)}")
    return 1 if FAULTS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "askback-out", sys.argv[2] if len(sys.argv) > 2 else ""))
