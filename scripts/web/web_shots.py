"""Screenshots + browser checks of the loopback web chat (runs on the GitHub runner, never in the product).

Real server on 127.0.0.1, real AuthStore / SessionTokenCodec with invented users, answers from a clearly
labelled TEST answer provider (no engine, no model, no data).  Usage: python scripts/web/web_shots.py <out_dir>
"""
from __future__ import annotations

import json
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from playwright.sync_api import sync_playwright

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import ConfigService
from autorag.ui.server import create_app

PW_ALICE = "alice test passphrase 1"
PW_BOB = "bob test passphrase 2"
PW_CAROL_OLD = "carol first passphrase 3"
PW_CAROL_NEW = "carol chosen passphrase 4"
PW_DAVE = "dave test passphrase 5"


class TestAnswerProvider:
    """TEST ANSWER PROVIDER: canned answers, no engine, no model, no real data."""

    def ask(self, principal_id: str, conversation_id: str, question: str) -> object:
        q = question.lower()
        if "break" in q:
            raise RuntimeError("TEST failure with a secret value 12345")
        if "sales" in q and "which" not in q and "region" not in q:
            return {"text": "Which region do you mean?", "choices": ["North region", "South region"],
                    "sources": [], "period": "", "reading_time": "", "steps": "Several regions match."}
        base = {"sources": [{"measure": "Orders (TEST)", "source": "Invented sample sales",
                             "tables": ["orders"], "period": "2026-01", "filters": "none",
                             "read_at": "today 09:00"}],
                "period": ["2026-01-01", "2026-01-31"], "reading_time": "today 09:00",
                "steps": "TEST: counted the invented orders for the month."}
        if "south" in q:
            return dict(base, text="TEST answer: the South region had 120 orders in January 2026.")
        if "north" in q:
            return dict(base, text="TEST answer: the North region had 95 orders in January 2026.")
        if "follow" in q or "february" in q:
            return dict(base, text="TEST answer: in February 2026 there were 101 orders.", period=["2026-02-01", "2026-02-28"])
        return dict(base, text="TEST answer: there were 215 orders in January 2026 (invented numbers).")

    def can_release(self, principal_id: str, answer: object) -> bool:
        return True


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main(out_dir: str) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    svc = ConfigService()
    cfg = svc.load()
    audit = AuditStore(root / "audit.sqlite")
    codec = SessionTokenCodec(secrets.token_bytes(32), cfg, config_service=svc)
    store = AuthStore(root / "auth_acl.sqlite", cfg, config_service=svc, codec=codec, audit_store=audit,
                      ledger_path=root / "revocation_ledger.jsonl")
    store.create_user("test_alice", PW_ALICE, roles=("user",), must_change=False)
    store.create_user("test_bob", PW_BOB, roles=("user",), must_change=False)
    store.create_user("test_dave", PW_DAVE, roles=("user",), must_change=False)
    store.create_user("test_carol", PW_CAROL_OLD, roles=("user",), must_change=True)
    app = create_app(svc, store, codec, TestAnswerProvider(), None)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    base = "http://127.0.0.1:{}".format(port)
    print("DIAG engine_host floor =", repr(svc.safety_floor("network.engine_host")), flush=True)
    results: dict[str, object] = {}
    external: list[str] = []
    failed: list[str] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        results[name] = {"ok": bool(ok), "detail": detail}
        print(("PASS " if ok else "FAIL ") + name + (" - " + detail if detail else ""), flush=True)
        if not ok:
            failed.append(name)

    def watch(page) -> None:
        def on_request(req) -> None:
            parts = urlsplit(req.url)
            if parts.scheme in ("http", "https", "ws", "wss") and parts.hostname != "127.0.0.1":
                external.append(req.url)
        page.on("request", on_request)

    def shot(page, name: str) -> None:
        page.screenshot(path=str(out / (name + ".png")), full_page=True)

    def login(page, user: str, pw: str) -> None:
        page.goto(base + "/login")
        page.fill("#username", user)
        page.fill("#password", pw)
        page.click("button[type=submit]")
        try:
            page.wait_for_url(lambda u: not u.endswith("/login"), timeout=8000)
        except Exception:  # noqa: BLE001 - a refused sign-in stays on /login
            pass
        page.wait_for_load_state("load")

    def ask(page, text: str) -> None:
        page.fill("#question", text)
        page.click("form[action='/ask'] button[type=submit]")
        page.wait_for_timeout(700)
        page.wait_for_load_state("load")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        def mk(workaround: bool = True, **kw):
            """New browser context.  With workaround=True the document answers get 'Referrer-Policy: same-origin' because the page sends
            Referrer-Policy: no-referrer and Chromium then sends 'Origin: null', which the server refuses (product fault)."""
            c = browser.new_context(**kw)
            if workaround:
                def fix(route) -> None:
                    if route.request.resource_type != "document":
                        route.continue_()
                        return
                    resp = route.fetch(max_redirects=0)
                    headers = dict(resp.headers)
                    headers["referrer-policy"] = "same-origin"  # test-only: lets the browser send a real Origin
                    route.fulfill(response=resp, headers=headers)
                c.route("**/*", fix)
            return c

        # Proof first, with no workaround: a plain browser sign-in.
        raw = mk(workaround=False, viewport={"width": 1100, "height": 800})
        rp = raw.new_page()
        watch(rp)
        login(rp, "test_alice", PW_ALICE)
        shot(rp, "00-plain-browser-sign-in-result")
        record("plain_browser_sign_in_works", rp.url.endswith("/chat"), "url=" + rp.url)
        raw.close()
        ctx = mk(viewport={"width": 1100, "height": 800})
        page = ctx.new_page()
        watch(page)
        console: list[str] = []
        page.on("console", lambda m: console.append(m.type + ": " + m.text))

        def diag(resp) -> None:
            req = resp.request
            if req.method == "POST":
                hdr = req.headers
                print("DIAG POST", req.url, resp.status, "origin=", hdr.get("origin"), "host=", hdr.get("host"),
                      "cookie_names=", [c.split("=")[0] for c in hdr.get("cookie", "").split("; ") if c],
                      "body_keys=", [kv.split("=")[0] for kv in (req.post_data or "").split("&")], flush=True)
        page.on("response", diag)

        # 1 login, wrong password card, 2 forced password change
        page.goto(base + "/login")
        shot(page, "01-login")
        page.fill("#username", "test_carol")
        page.fill("#password", "wrong password here")
        page.click("button[type=submit]")
        shot(page, "01b-login-wrong-password")
        login(page, "test_carol", PW_CAROL_OLD)
        record("forced_password_change_page", "/password-change" in page.url, page.url)
        shot(page, "02-password-change")
        page.fill("#current_password", PW_CAROL_OLD)
        page.fill("#password", PW_CAROL_NEW)
        page.fill("#confirm", PW_CAROL_NEW)
        page.click("button[type=submit]")
        page.wait_for_load_state("load")
        shot(page, "02b-after-password-change")

        # 3 empty chat, 4 answer with source, 5 follow-up in the same conversation
        ctx.clear_cookies()
        login(page, "test_alice", PW_ALICE)
        shot(page, "03-empty-chat")
        ask(page, "How many orders in January?")
        shot(page, "04-answer-with-source")
        conv_id = page.input_value("#conversation-id")
        ask(page, "And the follow-up for February?")
        shot(page, "05-follow-up-same-conversation")
        same = page.input_value("#conversation-id") == conv_id
        turns = page.locator("article").count()
        record("follow_up_same_conversation", bool(conv_id) and same and turns >= 2, "turns={} id_same={}".format(turns, same))

        # 6 question back with choices, then click a choice
        page.goto(base + "/chat")
        ask(page, "Show me sales")
        shot(page, "06-question-back-with-choices")
        choice = page.locator("article button[name=question]").first
        record("choices_visible", choice.count() == 1 and page.locator("article button[name=question]").count() == 2)
        choice.click()
        page.wait_for_timeout(700)
        shot(page, "06b-after-choice")

        # 7 error card
        page.goto(base + "/chat")
        ask(page, "please break")
        shot(page, "07-error-card")
        body = page.content()
        record("error_card_has_four_parts", all(k in body for k in ("Why this happened", "What to do next", "Copy details for IT")) and "12345" not in body)

        # 8 status unknown
        page.goto(base + "/status")
        shot(page, "08-status-unknown")
        record("status_shows_unknown", "Unknown" in page.content())

        # 9 narrow window
        narrow = mk(viewport={"width": 360, "height": 740})
        npage = narrow.new_page()
        watch(npage)
        login(npage, "test_alice", PW_ALICE)
        ask(npage, "How many orders in January?")
        shot(npage, "09-narrow-window")
        overflow = npage.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
        record("narrow_no_sideways_scroll", not overflow)
        narrow.close()

        # keyboard only
        kctx = mk(viewport={"width": 1100, "height": 800})
        kp = kctx.new_page()
        watch(kp)
        kp.goto(base + "/login")
        kp.keyboard.press("Tab")
        kp.keyboard.type("test_bob")
        kp.keyboard.press("Tab")
        kp.keyboard.type(PW_BOB)
        kp.keyboard.press("Enter")
        try:
            kp.wait_for_url("**/chat", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        kp.wait_for_load_state("load")
        record("keyboard_login", kp.url.endswith("/chat"), kp.url)
        seen: list[str] = []
        for _ in range(12):
            kp.keyboard.press("Tab")
            seen.append(kp.evaluate("(document.activeElement.tagName + ':' + (document.activeElement.id || document.activeElement.textContent.trim().slice(0, 20)))"))
        record("keyboard_reaches_question_and_ask", any(s.startswith("TEXTAREA") for s in seen) and any("Ask" in s for s in seen), ", ".join(seen))
        kp.focus("#question")
        kp.keyboard.type("How many orders in January?")
        outline = kp.evaluate("getComputedStyle(document.activeElement).outlineStyle")
        kp.keyboard.press("Tab")
        kp.keyboard.press("Enter")
        kp.wait_for_timeout(700)
        kp.wait_for_load_state("load")
        record("keyboard_ask", "215 orders" in kp.content())
        record("focus_outline_visible", outline not in ("none", ""), outline)
        kctx.close()

        # second user does not see the first user's history
        bctx = mk(viewport={"width": 1100, "height": 800})
        bp = bctx.new_page()
        watch(bp)
        login(bp, "test_dave", PW_DAVE)
        html = bp.content()
        record("second_user_no_history", "How many orders" not in html and "215 orders" not in html)
        bp.goto(base + "/chat?conversation_id=" + conv_id)
        html = bp.content()
        record("second_user_cannot_open_foreign_conversation", "How many orders" not in html and "215 orders" not in html and "February" not in html)
        shot(bp, "10-second-user-empty")
        bctx.close()

        # JavaScript switched off
        jctx = mk(viewport={"width": 1100, "height": 800}, java_script_enabled=False)
        jp = jctx.new_page()
        watch(jp)
        login(jp, "test_alice", PW_ALICE)
        ask_ok = True
        try:
            jp.fill("#question", "How many orders in January?")
            jp.click("form[action='/ask'] button[type=submit]")
            jp.wait_for_load_state("load")
            ask_ok = "215 orders" in jp.content()
        except Exception as exc:  # noqa: BLE001
            ask_ok = False
            print("nojs error:", exc)
        shot(jp, "11-javascript-off-answer")
        record("works_with_javascript_off", ask_ok)
        jp.fill("#question", "please break")
        jp.click("form[action='/ask'] button[type=submit]")
        jp.wait_for_load_state("load")
        shot(jp, "12-javascript-off-error-card")
        jbody = jp.content()
        record("error_card_without_javascript_has_four_parts", all(k in jbody for k in ("Why this happened", "What to do next", "Copy details for IT")) and "12345" not in jbody)
        record("error_card_without_javascript_has_page_layout", "Knowledge Assistant" in jbody and "stylesheet" in jbody)
        jctx.close()

        record("no_request_to_outside_address", not external, ", ".join(sorted(set(external))))
        (out / "console.txt").write_text("\n".join(console), encoding="utf-8")
        ctx.close()
        browser.close()
    server.should_exit = True
    (out / "checks.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("FAILED:", failed if failed else "none")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "shots"))
