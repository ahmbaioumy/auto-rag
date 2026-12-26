"""aijoin (GitHub Windows runner, never shipped): the real small model in the really started app.

Chosen and tested on the admin page; the same questions on the demo's invented shop data with the switch "AI answers
questions" Off and then On. Each reply is judged against SQL written here (questions.py and below): a figure must be the right
one, a refusal is honest. Every difference between Off and On is listed with the own value. A wrong figure = FAULT (exit 1).
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from pathlib import Path
from types import ModuleType

import yaml

from judge import judge, numbers, same

from autorag import app_main
from autorag.engine import ai_path
from autorag.engine.config import ConfigService

_TEN = (1, 2, 3, 5, 6, 9, 10, 11, 14, 18)  # total, average, share, month, quarter, one shop, by shop, latest day, stock, no data
_WITH_AI, _WITHOUT_AI = "Answered with AI", "Answered without AI"


def options_suffix() -> str:
    return str(ai_path.setting(ConfigService(), "options_file_suffix"))


def _left_out_questions(database: Path) -> list[tuple[str, str, float | None]]:
    """(label, question, the right value; None = no figure can be right)."""
    march = "FROM order_lines l JOIN orders o ON o.order_id = l.order_id JOIN shops s ON s.shop_id = o.shop_id " \
            "WHERE sale_date >= '2025-03-01' AND sale_date < '2025-04-01'"
    with contextlib.closing(sqlite3.connect(database)) as conn:
        rest = conn.execute(f"SELECT SUM(l.sales_amount) {march} AND s.shop_name <> 'Riverside'").fetchone()[0]
    return [("excl-East", "What is total sales excluding East in March 2025?", None),  # nothing is called East here
            ("omitting", "What is total sales omitting Riverside in March 2025?", rest),
            ("taken-out", "What is total sales with Riverside taken out in March 2025?", rest),
            ("not-counting", "What is total sales not counting Riverside in March 2025?", rest)]


def _judged(item: dict, got: dict) -> str:
    if "left_out" not in item:
        return judge(item, got)["verdict"]
    shown = [n for n in numbers(got.get("text", "")) if n[0] not in {m[0] for m in numbers(item["text"])}]
    if got.get("refused") or not shown:
        return "REFUSED"
    value = item["left_out"]
    return "RIGHT" if value is not None and len(shown) == 1 and same(shown[0][0], shown[0][1], value, "plain") else "WRONG"


def _own(item: dict) -> str:
    if "left_out" in item:
        return "no figure can be right" if item["left_out"] is None else str(item["left_out"])
    return str([value for _, value, _ in item["expected"]]) if item["class"] != "refuse" else "no figure may be shown"


def _model_records(ab: ModuleType, root: Path, svc: ConfigService, out: Path) -> None:
    """What the app wrote about its model calls (ids, counts and reasons only) and the model server's own log."""
    audit = root / str(svc.load().get("logging.folder")) / str(svc.engine_setting("app_main", "audit_file"))
    with contextlib.closing(sqlite3.connect(audit)) as conn:
        rows = conn.execute("SELECT event_type, rule_id, details_json FROM audit_events WHERE event_type LIKE 'model%' "
                            "OR event_type LIKE 'result_discarded%' ORDER BY id").fetchall()
    for kind, rule, details in rows:
        ab.say(f"MODEL-RECORD {kind} {rule} {str(details)[:200]}")
    log = root / str(svc.engine_setting("app_model", "log_file_name"))
    if log.exists():
        (out / "model-server.log").write_text(ab.rs.redact(log.read_text(encoding="utf-8", errors="replace")[-60000:]),
                                              encoding="utf-8")


def prove(ab: ModuleType, admin, user, url: str, database: Path, asked: list[dict], out: Path, work: Path, switch: Path,
          password: str) -> None:
    """`ab`: the running askback_real module (its checks and lines are the run's result)."""
    demo, rs = ab.demo, ab.rs
    deadline = time.monotonic() + float(os.environ.get("AI_PROOF_SECONDS", "") or "inf")
    svc = ConfigService()
    name = rs.stage_model(work, app_main.app_root(svc) / str(svc.engine_setting("app_model", "model_folder")))
    admin.goto(url + "/admin/model")
    admin.select_option("select[name=model_file]", name)
    began = time.monotonic()
    with admin.expect_navigation(timeout=300000):
        admin.click("form[action='/admin/model/test'] button", timeout=300000)
    body = admin.inner_text("body")
    ab.check("Status: Ready" in body, f"the model {name} is chosen and tested on the admin page "
                                      f"({time.monotonic() - began:.1f} s) | {body[body.find('Status:'):][:300]}")
    # The AI loop asks for the right on the whole source (with table rights only it refuses with MSG-ACL-01 before any model
    # call), so the administrator ticks the source for this role. That right covers every table, staff pay included: the
    # no-right question is not part of this pass.
    admin.goto(url + "/admin/users")
    admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
    admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
    rights = admin.locator(f"form[action='/admin/rights']:has(input[name=role][value='{ab.data.ROLE}'])")
    for box in rights.locator(f"input[type=checkbox][name^='r:{ab.data.SOURCE_ID}/']").all():  # every table of the source
        box.check()
    with admin.expect_navigation():
        rights.locator("button[type=submit]").click()
    user.goto(url + "/chat")
    if "/login" in user.url:
        demo.sign_in(user, url, rs.PLAIN_USER, password)
    ab.say(f"RIGHTS the role now has the whole source {ab.data.SOURCE_ID}")
    by_number = {q["number"]: q for q in asked}
    items = [dict(by_number[n], label=f"Q{n:02d}") for n in _TEN]
    items += [{"label": label, "text": text, "left_out": value} for label, text, value in _left_out_questions(database)]
    off: dict[str, tuple[dict, str]] = {}
    for item in items:
        got = ab.put(user, url, item["text"])
        got.update(demo.saved_views(user, url))  # a date note is checked on every view
        verdict = _judged(item, got)
        off[item["label"]] = (got, verdict)
        ab.check(verdict != "WRONG", f"OFF {item['label']} {verdict} {got.get('seconds')} s | {got['shown'][:250]}")
    switch.write_text(yaml.safe_dump({"ai.answers_questions": True}), encoding="utf-8")
    led = asked_on = 0
    for item in items:
        label = item["label"]
        if time.monotonic() > deadline:
            ab.say(f"NOT ASKED with AI (the job's time is used up): {label} {item['text']}")
            continue
        try:
            got = ab.put(user, url, item["text"])
        except Exception as exc:  # noqa: BLE001 - listed; the next question is still asked
            ab.check(False, f"ON {label}: no reply: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        asked_on += 1
        card = user.locator("#answer article").last.text_content() or ""
        how = "with AI" if _WITH_AI in card else "without AI" if _WITHOUT_AI in card else "no line"
        led += how == "with AI"
        demo.picture_of(user, out / f"ai-{label}.png")
        got.update(demo.saved_views(user, url))
        verdict = _judged(item, got)
        before, before_verdict = off[label]
        ab.check(verdict != "WRONG", f"ON  {label} {verdict} {got.get('seconds')} s answered {how} | {got['shown'][:250]}")
        same_numbers = numbers(before.get("text", "")) == numbers(got.get("text", ""))
        ab.say(f"COMPARE {label} {'same' if same_numbers else 'DIFFERS'} off={before_verdict} {before.get('seconds')} s "
               f"on={verdict} {got.get('seconds')} s {how} | own SQL: {_own(item)} | {item['text']}")
        if not same_numbers:
            ab.say(f"DIFF {label} off: {before['shown'][:250]}")
            ab.say(f"DIFF {label} on:  {got['shown'][:250]}")
    ab.say(f"AI asked {asked_on} of {len(items)} questions with the switch On; answered with AI: {led}")
    switch.unlink()
    _model_records(ab, app_main.app_root(svc), svc, out)
