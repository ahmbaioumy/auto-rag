"""The review page of a scanned document in a real browser, over really read invented scans (GitHub only).

    python scripts/web/walk_scan.py OUTPUT-FOLDER

A clean and a bad scan go through the file reader and the Build questions; the admin page is looked at on a desktop and a
phone, answered with clicks that are counted and with the keyboard, and answered from two windows. A page of ten doubtful
values, a changed document and a column of mixed kinds follow. Pictures and one line for every check."""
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

from autorag.engine import build_run, scan_answers  # noqa: E402
from autorag.engine.build_contract import Question  # noqa: E402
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
_NUMBER = iter(range(1, 1000))
OUT: list[Path] = []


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


COLUMNS = {"Calls": 800, "Seconds": 1150, "Amount": 1500, "Parcels": 1850, "Waiting": 2200}


def changed(image, column: str, row: int, text: str):
    """The same page with another number at one place."""
    image = image.copy()
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 44, layout_engine=ImageFont.Layout.BASIC)
    right, y = COLUMNS[column], 230 + (row - 1) * 76
    draw.rectangle((right - 260, y - 6, right + 6, y + 58), fill=(255, 255, 255))
    draw.text((right - draw.textlength(text, font=font), y), text, font=font, fill=(0, 0, 0))
    return image


def mixed_page():
    """A table whose middle column holds whole numbers, percents and thousands."""
    image = Image.new("L", (2480, 3508), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 44, layout_engine=ImageFont.Layout.BASIC)
    rows = [("Queue", "Result", "Calls")] + [(name, result, str(100 + 7 * n)) for n, (name, result) in enumerate(zip(
        ("North", "South", "East", "West", "Port", "Hill", "Lake", "Bay"),
        ("12", "45.5%", "1,204", "7%", "38", "-3.5%", "2,500", "91")))]
    for n, row in enumerate(rows):
        for x, text in zip((150, 900, 1600), row):
            draw.text((x, 150 + n * 76), text, font=font, fill=0)
    return image.convert("RGB")


def look(page, name: str) -> None:
    page.screenshot(path=str(OUT[0] / f"{name}.png"), full_page=True)
    height = page.evaluate("() => document.documentElement.scrollHeight")
    page.screenshot(path=str(OUT[0] / f"{name}-top.png"))
    print(f"PAGE {name}: height {height}; " + " ".join(page.locator("main").inner_text().split())[:500], flush=True)
    for what in page.evaluate(LAYOUT):
        check(f"{name} layout", what == "a table does not fit" and page.viewport_size["width"] < 700, what)


def decide(page) -> int:
    """One review page decided as an admin does it, every click counted: the head tick, then each row still open
    (a reading button, else the row's tick, else typing), then Save and, where values changed, Confirm."""
    clicks = 0
    save = page.locator("button[data-save]")
    check("Save is closed while a value is open", save.is_disabled() or not page.locator("tr[data-state=open]").count())
    if page.locator("tr[data-row]:not([data-look]):not([data-shown=''])").count():
        page.locator("button[data-all=ok]").click()
        clicks += 1
    while page.locator("tr[data-state=open]").count():
        row = page.locator("tr[data-state=open]").first
        if row.locator("label.pick").count():
            row.locator("label.pick").first.click()
        elif row.locator("label.mark-ok").count():
            row.locator("label.mark-ok").click()
        else:
            row.locator("input[type=text]").click()
            row.locator("input[type=text]").type("55")
        clicks += 1
    check("the page counts no open value", page.locator("[data-count=open]").inner_text() == "0")
    with page.expect_navigation():
        save.click()
    clicks += 1
    if page.locator("input[name=confirmed]").count():
        look(page, f"confirm-{next(_NUMBER)}")
        with page.expect_navigation():
            page.locator("main form button").first.click()
        clicks += 1
    return clicks


def scanned(folder: Path, name: str, image) -> tuple[Path, object]:
    path = folder / f"{name}.pdf"
    image.save(path, "PDF", resolution=300)
    context = _context()  # as the Build reads a file: every table taken, the columns judged public or private
    context = replace(context, select_all=True, judge_values=True, policy=build_policy(context.config, context.svc))
    return path, ingest_file(path, registry=RegistryFixture(), context=context)


def main() -> int:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    OUT.append(out)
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
        doubtful = [c for c in cells if not c.get("mixed")]
        print(f"SCAN {kind}: doubtful values = {len(doubtful)}, readings differ = "
              f"{sum(not scan_answers.agrees(c) for c in doubtful)}, need own look = "
              f"{sum(scan_answers.needs_look(c) for c in doubtful)}", flush=True)
        check(f"{kind} scan gives doubtful values", bool(doubtful))
        runs[kind] = (cells, packages)

    if any(not cells for cells, _packages in runs.values()):
        print(f"FINDINGS {len(found)}: {found}")
        return 1
    runs["ten"] = ([c for c in runs["bad"][0] if not c.get("mixed")][:10], runs["bad"][1])
    _path, result = scanned(folder, "mixed", mixed_page())
    runs["mixed"] = ([{**cell, "page": 1} if not cell.get("mixed") else cell for cell in result.scan_cells], result.packages)
    check("the mixed column is named as left out", any(c.get("mixed") and c["column"] == "Result"
                                                     for c in result.scan_cells), list(result.limitations))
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
        if not builder.questions:  # a finished Build with nothing to ask
            build_run.file_of(root, SVC, "run_file").write_text("{}", encoding="utf-8")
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

        for kind in ("clean", "bad", "ten"):
            journal, parts, stop = serve(kind)
            desk = signed_in(1100)
            look(desk, f"{kind}-desktop")
            shown = desk.evaluate("() => { const all = [...document.querySelectorAll('.scan-review img')];"
                                  " return [all.length, all.filter(i => i.complete && i.naturalWidth > 0).length]; }")
            check(f"{kind} the cut-outs of the scan are shown", shown[0] > 0 and shown[0] == shown[1], shown)
            empty = desk.evaluate("() => [...document.querySelectorAll('tr[data-row]')].filter(r => !r.dataset.shown)"
                                  ".every(r => !r.querySelector('input[type=text]').value)")
            check(f"{kind} a field without one agreed reading is empty", empty)
            marked = desk.evaluate("() => [...document.querySelectorAll('tr[data-row] mark')].map(m => "
                                   "m.closest('tr')).map(r => !!r.dataset.shown && "
                                   "r.querySelector('input[type=text]').value === r.dataset.shown)")
            check(f"{kind} a value with one differing reading is filled and marked", all(marked), len(marked))
            phone = signed_in(390)
            look(phone, f"{kind}-phone")
            wide = phone.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            check(f"{kind} phone: the page itself is not wider than the phone", wide <= 1, wide)
            small = phone.evaluate("() => [...document.querySelectorAll('.mark, .pick')].filter(e => "
                                   "e.getBoundingClientRect().width < 40 || e.getBoundingClientRect().height < 40).length")
            check(f"{kind} phone: every icon has a click area of 40 px", not small, small)
            desk.locator("main input[type=text]").first.press("Enter")
            desk.wait_for_timeout(1000)
            check(f"{kind} keyboard: Enter in a field saves nothing", not journal.answers())
            values = desk.locator("tr[data-row]").count()
            clicks, pages = 0, 0
            while desk.locator("button[data-save]").count() and pages < parts:
                clicks += decide(desk)
                pages += 1
            check(f"{kind} every part saved", len(journal.answers()) == parts, f"parts={parts}")
            print(f"CLICKS [{kind}] in the browser: values asked on the first part={values}, parts={parts}, "
                  f"clicks={clicks}", flush=True)
            look(desk, f"{kind}-after")
            if kind == "clean":
                cells = runs[kind][0]
                old = [Question.model_validate_json(payload) for payload, _state in journal.questions()]
                target = next(c for c in cells if not c.get("mixed") and c["column"] in COLUMNS)
                image = changed(scans["clean"][0], target["column"], int(target["row"]), "6173")
                _path, result = scanned(folder, "clean_0", image)
                again = scan_answers.carry(cells, old, journal.answer_records(),
                                           [{**c, "file": "clean.pdf", "page": 1} for c in result.scan_cells])
                asked = [(c["column"], c["row"]) for c in again if not c.get("mixed") and "held" not in c]
                kept = sum("held" in c for c in again)
                print(f"CHANGED document: asked before={len(cells)}, asked now={len(asked)} {asked[:8]}, kept={kept}",
                      flush=True)
                check("after one changed number only that one is asked again",
                      set(asked) <= {(target["column"], str(target["row"]))} and kept >= len(cells) - 1)
            stop()

        journal, _parts, stop = serve("mixed")
        desk = signed_in(1100)
        look(desk, "mixed-column")
        check("the page says which column is left out", "is left out of totals" in desk.locator("main").inner_text())
        stop()

        journal, _parts, stop = serve("ten")
        desk = signed_in(1100)
        desk.locator("button[data-all=ok]").focus()
        desk.keyboard.press("Enter")
        tick = desk.locator("input[name^='mark:'][value=ok]").first
        if tick.count():
            tick.focus()
            desk.keyboard.press("Space")
            check("keyboard: Space ticks a row", tick.is_checked())
        desk.locator("button[data-all=no]").click()
        look(desk, "ten-head-x")
        check("the head X leaves the other rows open and saves nothing", not journal.answers())
        stop()

        journal, _parts, stop = serve("bad")
        first, second = signed_in(1100), signed_in(1100)
        second.locator("main input[type=text]").first.fill("4321")
        decide(second)
        check("the correction is saved", any("4321" in a["verbatim"] for a in journal.answer_records().values()))
        first.locator("button[data-all=ok]").click()
        while first.locator("tr[data-state=open]").count():
            row = first.locator("tr[data-state=open]").first
            row.locator("input[type=text]").fill("77")
        with first.expect_navigation():
            first.locator("button[data-save]").click()
        while first.locator("input[name=confirmed]").count():
            with first.expect_navigation():
                first.locator("main form button").first.click()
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
