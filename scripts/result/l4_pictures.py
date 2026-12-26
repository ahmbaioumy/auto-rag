"""L4: the page "This is what I understood" of the really started app on one public database: height at 1100 px, no side
scrolling at 360 px, pictures at both widths, one Yes and one change pressed as a person does. CI only."""
from __future__ import annotations

import sys
from pathlib import Path

import pages2_height as base

real = base.real


def main() -> int:
    part, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    loop, old = base.start(part, out)
    lines, problems = [], []
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            loop.page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            page = loop.page
            page.set_default_timeout(120000)
            loop.first_admin()
            page.goto(loop.url + "/admin/sources")
            base.connect(loop)
            base.build(loop)

            def look(what: str) -> None:
                page.goto(loop.url + "/admin/understood")
                height = page.evaluate("document.body.scrollHeight")
                text = page.inner_text("main")
                page.set_viewport_size({"width": 360, "height": 800})
                wide = page.evaluate("document.documentElement.scrollWidth")
                page.set_viewport_size({"width": 1100, "height": 800})
                lines.append(f"{part} {what}: {height} px at 1100; width at 360: {wide}; " + " ".join(text.split()[:60]))
                print(lines[-1], flush=True)
                if wide > 360:
                    problems.append(f"{what}: side scrolling at 360 ({wide})")
                if "UI-" in text or "LAYER-" in text:
                    problems.append(f"{what}: a text id is shown")
                (out / f"{part}-{what}.txt").write_text(text, encoding="utf-8")
                real.pictures(loop, page, f"{part}-understood-{what}")

            look("opened")
            if page.locator(".u-doubt button[type=submit]:not(.secondary)").count():
                loop.click(".u-doubt button[type=submit]:not(.secondary)")
                lines.append("after Yes: " + page.inner_text("main")[:200].replace("\n", " "))
                if "saved=1" not in page.url:
                    problems.append("Yes was not saved")
                look("after-yes")
            page.goto(loop.url + "/admin/understood")
            page.locator("article.card[id] > details > summary").first.click()
            page.locator("article.card[id] > details input[name=row]").first.fill("test row")
            loop.click("article.card[id] > details > form button[type=submit]")
            if "saved=1" not in page.url or "One row is one test row" not in page.inner_text("main"):
                problems.append("the change was not saved")
            look("after-change")
            page.locator("article.card[id] > details > summary").first.click()
            real.pictures(loop, page, f"{part}-understood-one-table-open")
            browser.close()
    finally:
        (out / f"heights-{part}.txt").write_text("\n".join(lines + problems), encoding="utf-8")
        base.finish(loop, old, out)
    print("\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
