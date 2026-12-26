"""pages2 step 2: the seven steps of the start page in the really started app, chinook, the pinned small model; each step as a
picture at 1100 and 360 px with one line of what happened. A step that fails is written down and the next one is tried. CI only."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import loop_proof as lp
import pages2_height as ph

real = lp.real
QUESTION = "How many invoices are there?"  # chinook has 412


def main() -> int:
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    loop, old = ph.start("chinook", out)
    lines: list[str] = []

    def note(line: str) -> None:
        lines.append(line)
        print(line, flush=True)
        (out / "flow.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def shot(name: str, path: str = "") -> None:
        if path:
            loop.page.goto(loop.url + path)
        heights = []
        for width in (1100, 360):
            loop.page.set_viewport_size({"width": width, "height": 800})
            heights.append(f"{width}px: {loop.page.evaluate('document.documentElement.scrollHeight')} high, "
                           f"{loop.page.evaluate('document.documentElement.scrollWidth')} wide")
        real.pictures(loop, loop.page, name)
        note(f"  picture {name} ({'; '.join(heights)})")

    def step(name: str, work) -> None:
        began = time.monotonic()
        try:
            said = work()
            note(f"{name}: WORKS ({time.monotonic() - began:.0f} s) {said or ''}".rstrip())
        except Exception as exc:  # noqa: BLE001 - written down, the next step is tried
            note(f"{name}: FAILS {type(exc).__name__}: {str(exc)[:300]}".replace("\n", " "))
            shot(name.split()[0] + "-failed")

    def model() -> str:
        loop.page.goto(loop.url + "/admin/model")
        shot("1-model-before")
        said = loop.choose_model()
        loop.page.select_option("select[name=answers_questions]", "on")
        loop.click("form[action='/admin/model/settings'] button")
        assert loop.page.locator("select[name=answers_questions]").input_value() == "on"
        shot("1-model")
        return said + "; AI answering switched on on the page"

    def data() -> str:
        loop.page.goto(loop.url + "/admin/sources")
        said = ph.connect(loop)
        shot("2-data", "/admin/sources")
        return said

    def build() -> str:
        ph.build(loop)
        shot("3-build", "/admin/sources")
        return "knowledge built"

    def confirm() -> str:
        shot("4-confirm", "/admin/data")
        loop.click("form[action='/admin/data/recommended'] button")
        shot("4-confirm-accepted")
        return "recommended accepted with one button"

    def users() -> str:
        shot("5-users", "/admin/users")
        loop.page.locator("details.role summary").first.click()
        shot("5-users-open")
        with loop.page.expect_navigation():
            loop.page.locator("details.role button[name=all_source]").first.click()
        return "the admin role got every table"

    def updates() -> str:
        shot("6-updates", "/admin/update")

    def send(selector: str) -> str:
        """Press, wait for the whole reply of /ask, give the text of the newest answer card."""
        with loop.page.expect_response(lambda r: "/ask" in r.url, timeout=300000) as got:
            loop.page.locator(selector).first.click()
        got.value.finished()
        time.sleep(2)  # the page puts the reply in
        card = loop.page.locator("article").last
        return " | ".join(card.inner_text().split("\n"))[:300]

    def chat() -> str:
        loop.page.goto(loop.url + "/chat")
        loop.page.fill("#question", QUESTION)
        first = send("form:has(#question) button[type=submit]")
        shot("7-chat")
        said = f"question '{QUESTION}' -> {first}"
        if loop.page.locator("article").last.locator("button[name=question]").count():
            said += " || after the first button -> " + send("article:last-of-type button[name=question]")
            shot("7-chat-clicked")
        loop.click("#answer a[href='/admin/data#complete']")
        shot("7b-complete-ask")
        loop.click("form[action='/admin/data/complete'] button:not(.secondary)")
        shot("7c-complete-said")
        loop.page.goto(loop.url + "/chat")
        loop.page.fill("#question", QUESTION)
        said += " || after 'all the data is there' -> " + send("form:has(#question) button[type=submit]")
        shot("7d-chat-after")
        return said

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            loop.page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            loop.page.set_default_timeout(240000)
            loop.first_admin()
            shot("0-start", "/admin")
            for name, work in (("1 model", model), ("2 data", data), ("3 build", build), ("4 confirm", confirm),
                               ("5 users", users), ("6 updates", updates), ("7 chat", chat)):
                step(name, work)
            shot("8-start-after", "/admin")
            browser.close()
    finally:
        ph.finish(loop, old, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
