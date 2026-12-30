"""Walk "chats that stay after a restart" in a real browser: the real parts on invented data (test_app6_integrated._App),
served on 127.0.0.1. Three chats, a thumb with a note, try again, restart of the app, open an old chat, a right taken away,
phone width, the chat menu. Pictures and findings.

    python scripts/web/walk_history.py OUTPUT-FOLDER
"""
from __future__ import annotations

import socket
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from autorag.tests import test_app6_integrated as six  # noqa: E402
from autorag.ui.server import _text, create_app  # noqa: E402


class Running:
    """The web app of one "start": new gate, engine and answers on the same files."""

    def __init__(self, app_parts: "six._App", port: int) -> None:
        _gate, _entry, answers = app_parts.parts()
        app = create_app(app_parts.svc, app_parts.auth, app_parts.auth.codec, answers)
        app.state.bound_port = port
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 60
        while not self.server.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise RuntimeError("the app did not start")
            time.sleep(0.1)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=60)


def free_port() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return int(found.getsockname()[1])


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    case = unittest.TestCase()
    app = six._App(case)  # noqa: SLF001 - the one integrated test app
    app.build()
    app.confirm_review()
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    findings: list[str] = []
    running = Running(app, port)

    def said(key: str, **values: object) -> str:
        return _text(app.svc, key, **values)

    def check(ok: bool, what: str) -> None:
        print(("OK " if ok else "FINDING ") + what, flush=True)
        if not ok:
            findings.append(what)

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        number = 0

        def look(name: str) -> None:
            nonlocal number
            number += 1
            page.screenshot(path=str(out / f"{number:02d}-{name}.png"), full_page=True)
            wide = page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
            check(not wide, f"{name}: the page is not wider than the window")
            print(f"PAGE {name}: " + " ".join(page.locator("body").inner_text().split())[:900], flush=True)

        def press(locator) -> None:
            with page.expect_navigation(timeout=120000):
                locator.click()

        def sign_in() -> None:
            page.context.clear_cookies()
            page.goto(url + "/login")
            page.fill("input[name=username]", "ann")
            page.fill("input[name=password]", six._PASSWORD)  # noqa: SLF001
            press(page.locator("form button[type=submit]").first)

        def ask(question: str) -> None:
            page.goto(url + "/chat")
            before = page.locator("#answer article").count()
            page.fill("#question", question)
            page.locator(".ask-row button").click()
            page.locator("#answer article").nth(before).wait_for(timeout=120000)

        def last():
            return page.locator("#answer article").last

        def open_chat(question: str) -> None:
            page.goto(url + "/chat")
            press(page.locator("#history-list a", has_text=question).first)

        amount = f"{app.total('sale', 'amount'):,}"
        sign_in()
        for question in (six._REFUND_Q, "What is the colour of the moon?", six._AMOUNT_Q):  # noqa: SLF001
            ask(question)
        check(page.locator("#history-list li").count() == 3, "three chats in the list")
        look("three-chats")
        open_chat(six._AMOUNT_Q)  # noqa: SLF001
        check(page.locator(".answer-feedback").count() == 0, "no note field before a thumb")
        press(last().get_by_role("button", name=said("UI-FEEDBACK-DOWN"), exact=True))
        check(page.locator(".answer-feedback").count() == 1, "the note field after a thumb")
        page.fill(".answer-feedback input[name=note]", "Please show it by zone")
        press(page.locator(".answer-feedback button"))
        check(page.input_value(".answer-feedback input[name=note]") == "Please show it by zone", "the note is kept")
        look("thumb-and-note")
        press(last().get_by_role("button", name=said("UI-TRY-AGAIN"), exact=True))
        check(page.locator("#answer article").count() == 2, "try again adds a second answer to the chat")
        look("try-again")

        running.stop()
        running = Running(app, port)
        sign_in()
        look("after-restart-list")
        check(page.locator("#history-list li").count() == 3, "the three chats are there after the restart")
        open_chat(six._AMOUNT_Q)  # noqa: SLF001
        check(amount in last().inner_text() or amount.replace(",", "") in last().inner_text(), "the old number is shown again")
        check(page.locator("#answer .answer-date").count() == 2, "each old answer has its date")
        check(page.input_value(".answer-feedback input[name=note]") == "Please show it by zone", "the note is there again")
        look("old-chat-after-restart")
        page.locator("#history-list .chat-menu > summary").first.click()
        page.locator("#history-list .chat-menu details > summary").first.click()
        check(page.get_by_text(said("UI-CHAT-DELETE-CONFIRM")).first.is_visible(), "delete asks once")
        look("menu-delete-asks")

        app.auth.revoke_resource("analyst", [six.SRC])
        app.auth.grant_resource("analyst", [f"{six.SRC}/refund"])
        running.stop()
        running = Running(app, port)
        sign_in()
        open_chat(six._AMOUNT_Q)  # noqa: SLF001
        shown = page.locator("#answer").inner_text()
        check(amount not in shown and amount.replace(",", "") not in shown, "the number is hidden after the right was taken")
        check(said("UI-CHAT-HIDDEN-RIGHTS") in shown, "the true reason is said")
        look("right-taken-away")

        page.set_viewport_size({"width": 390, "height": 844})
        open_chat(six._REFUND_Q)  # noqa: SLF001
        look("phone-old-chat")
        check(page.evaluate("() => [...document.querySelectorAll('#history-list time')].every(t => {"
                            " const a = t.parentElement.getBoundingClientRect(), r = t.getBoundingClientRect();"
                            " return t.parentElement.scrollWidth <= t.parentElement.clientWidth + 1 && r.right <= a.right + 1; })"),
              "the dates of the chat list are whole on the phone")
        page.locator("#history-list .chat-menu > summary").first.click()
        check(page.evaluate("() => { const l = document.querySelector('#history-list'); return l.scrollHeight <= l.clientHeight + 1; }"),
              "the open menu is not cut off on the phone")
        look("phone-menu")
        browser.close()
    running.stop()
    case.doCleanups()
    print(f"walk_history: {len(findings)} findings", flush=True)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "walk-history-out")))
