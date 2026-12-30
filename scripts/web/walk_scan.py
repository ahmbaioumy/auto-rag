"""The review page of a scanned document in a real browser, over really read invented scans (GitHub only).

    python scripts/web/walk_scan.py OUTPUT-FOLDER

A clean and a bad scan go through the file reader and the Build questions; the admin page is looked at on a desktop and a
phone, answered with the keyboard, and answered from two windows. Pictures and one line for every check."""
from __future__ import annotations

import json
import random
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web"), str(ROOT / "scripts" / "coredata")]

import uvicorn  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from autorag.engine import build_run  # noqa: E402
from autorag.engine.build_questions import _Builder, _scan_pages  # noqa: E402
from autorag.engine.file_package_adapter import ingest_file  # noqa: E402
from autorag.engine.sensitive import build_policy  # noqa: E402
from autorag.tests.test_app8_admin_users import AdminWorld, _PASSWORD  # noqa: E402
from autorag.tests.test_build_review_service import SVC, run_dir  # noqa: E402
from autorag.tests.test_file_package_adapter import RegistryFixture, _context  # noqa: E402
from autorag.ui.server import create_app  # noqa: E402
from walk_build import LAYOUT  # noqa: E402

URL = "http://127.0.0.1:8000"
PAGE = URL + "/admin/build-review"
found: list[str] = []


def check(name: str, good: bool, more: object = "") -> None:
    print(f"CHECK {name}: {'ok' if good else 'FAILED'} {more}", flush=True)
    if not good:
        found.append(name)


def table_page(seed: int, bad: bool):
    """An A4 page at 300 dpi: 40 lines, five columns with one kind of number each (mixed kinds give no figures)."""
    rng = random.Random(seed)
    image = Image.new("L", (2480, 3508), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 40 if bad else 44, layout_engine=ImageFont.Layout.BASIC)
    columns = (800, 1150, 1500, 1850, 2200)
    kinds = (lambda: str(rng.randrange(10, 900)), lambda: str(rng.randrange(1000, 90000)),
             lambda: f"{rng.randrange(1000, 999999) / 100:,.2f}", lambda: str(rng.randrange(1, 90)),
             lambda: f"{rng.randrange(100, 999) / 10:.1f}")
    draw.text((150, 150), "Queue", font=font, fill=0)
    for right, head in zip(columns, ("Calls", "Seconds", "Amount", "Parcels", "Waiting")):
        draw.text((right - draw.textlength(head, font=font), 150), head, font=font, fill=0)
    for row in range(40):
        y = 230 + row * 76
        draw.text((150, y), ("North", "South", "East", "West", "Port", "Hill", "Lake", "Bay")[row % 8], font=font, fill=0)
        for right, kind in zip(columns, kinds):
            text = kind()
            draw.text((right - draw.textlength(text, font=font), y), text, font=font, fill=0)
    if bad:
        image = image.resize((1488, 2105)).resize((2480, 3508)).filter(ImageFilter.GaussianBlur(1.0))
        pixels = image.load()
        for _ in range(40000):
            x, y = rng.randrange(2480), rng.randrange(3508)
            pixels[x, y] = max(0, min(255, pixels[x, y] + rng.randint(-160, 90)))
    return image.convert("RGB")


def scanned(folder: Path, name: str, image) -> tuple[Path, object]:
    path = folder / f"{name}.pdf"
    image.save(path, "PDF", resolution=300)
    context = _context()  # as the Build reads a file: every table taken, the columns judged public or private
    context = replace(context, select_all=True, judge_values=True, policy=build_policy(context.config, context.svc))
    return path, ingest_file(path, registry=RegistryFixture(), context=context)


def main() -> int:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    case = unittest.TestCase()
    folder = Path(tempfile.mkdtemp())
    # a clean page with 200 numbers, and worse scans of such pages
    scans = {"clean": [table_page(13000, False)], "bad": [table_page(n, True) for n in (13100, 13101)]}
    runs = {}
    for kind, images in scans.items():
        cells, packages = [], []
        for number, image in enumerate(images):
            _path, result = scanned(folder, f"{kind}_{number}", image)
            print(f"SCAN {kind} {number}: {list(result.limitations)}", flush=True)
            cells += [{**cell, "file": f"{kind}.pdf", "page": number + 1} for cell in result.scan_cells]
            packages += result.packages
        print(f"SCAN {kind}: doubtful values = {len(cells)}", flush=True)
        check(f"{kind} scan gives doubtful values", bool(cells))
        runs[kind] = (cells, packages)

    if any(not cells for cells, _packages in runs.values()):
        print(f"FINDINGS {len(found)}: {found}")
        return 1
    admin = AdminWorld(case)
    _gate, _entry, answers = admin.app.parts()

    def serve(kind: str):
        cells, packages = runs[kind]
        root = folder / f"run_{kind}_{time.monotonic_ns()}"
        root.mkdir()
        builder = _Builder(0)
        _scan_pages(builder, cells)
        journal, service = run_dir(root, SimpleNamespace(packages=packages), builder.questions)
        build_run.file_of(root, SVC, "scan_file").write_text(json.dumps(cells), encoding="utf-8")
        app = create_app(admin.app.svc, admin.app.auth, admin.app.auth.codec, answers, admin=admin.knowledge,
                         build_review=service)
        app.state.bound_port = 8000
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8000, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.1)

        def stop() -> None:
            server.should_exit = True
            thread.join()

        return journal, len(builder.questions), stop

    with sync_playwright() as play:
        browser = play.chromium.launch()

        def signed_in(width: int):
            page = browser.new_context(viewport={"width": width, "height": 800}).new_page()
            page.goto(URL + "/login")
            page.fill("input[name=username]", "ada")
            page.fill("input[name=password]", _PASSWORD)
            with page.expect_navigation():
                page.press("input[name=password]", "Enter")
            page.goto(PAGE)
            return page

        def look(page, name: str) -> None:
            page.screenshot(path=str(out / f"{name}.png"), full_page=True)
            height = page.evaluate("() => document.documentElement.scrollHeight")
            page.screenshot(path=str(out / f"{name}-top.png"))
            print(f"PAGE {name}: height {height}; " + " ".join(page.locator("main").inner_text().split())[:500], flush=True)
            for what in page.evaluate(LAYOUT):
                check(f"{name} layout", what == "a table does not fit" and page.viewport_size["width"] < 700, what)

        for kind in ("clean", "bad"):
            journal, parts, stop = serve(kind)
            desk = signed_in(1100)
            look(desk, f"{kind}-desktop")
            shown = desk.evaluate("() => { const all = [...document.querySelectorAll('.scan-review img')];"
                                  " return [all.length, all.filter(i => i.complete && i.naturalWidth > 0).length]; }")
            check(f"{kind} the cut-outs of the scan are shown", shown[0] > 0 and shown[0] == shown[1], shown)
            phone = signed_in(390)
            look(phone, f"{kind}-phone")
            wide = phone.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            check(f"{kind} phone: the page itself is not wider than the phone", wide <= 1, wide)
            desk.locator("main input[type=text]").first.press("Enter")
            desk.wait_for_timeout(1000)
            check(f"{kind} keyboard: Enter in a field saves nothing", not journal.answers())
            clicks = 0
            while desk.locator("button[value=right]").count() and clicks < parts:
                desk.locator("button[value=right]").focus()
                with desk.expect_navigation():
                    desk.keyboard.press("Enter")
                clicks += 1
            check(f"{kind} confirmed with the keyboard", len(journal.answers()) == parts, f"clicks={clicks} parts={parts}")
            if kind == "clean":
                check("clean page needs at most 3 clicks", clicks <= 3, clicks)
            look(desk, f"{kind}-after")
            stop()

        journal, _parts, stop = serve("bad")
        first, second = signed_in(1100), signed_in(1100)
        box = second.locator("main input[type=text]").first
        box.fill("4321")
        with second.expect_navigation():
            second.locator("button[value=right]").click()
        look(second, "bad-changed-asks-again")
        check("a corrected value is shown again before it is saved", not journal.answers())
        with second.expect_navigation():
            second.locator("main button:not(.secondary)").click()
        check("the correction is saved", any(a["choice_id"] == "other" for a in journal.answer_records().values()))
        with first.expect_navigation():
            first.locator("button[value=right]").click()
        look(first, "bad-second-window")
        check("the older window does not overwrite it",
              any("4321" in a["verbatim"] for a in journal.answer_records().values()))
        stop()
        browser.close()
    case.doCleanups()
    print(f"FINDINGS {len(found)}: {found}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
