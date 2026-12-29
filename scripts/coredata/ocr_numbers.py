"""Invented pages with numbers of different quality: how many wrong numbers pass as sure, with one reading
(before) and with the app's judging of several readings (after). GitHub only; uses the app's own functions."""

from __future__ import annotations

import io
import json
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

from autorag.engine import ocr_reader  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from scripts.coredata.ocr_compare import shaped  # noqa: E402

PAGES = 400
FIRST_PAGE = 1000  # the settings were chosen on pages 0-399; these pages were not used for that
WIDTH, HEIGHT = 1700, 1300
FONTS = ("arial.ttf", "times.ttf", "cour.ttf", "calibri.ttf", "tahoma.ttf")
LABELS = ("Calls answered", "Abandoned", "Waiting seconds", "Amount due", "Parcels", "Share", "Balance")
ARABIC = ("عدد المكالمات", "المبلغ", "الطرود")
FURTHER = {"75:6": (75, 6), "150:4": (150, 4), "60:3": (60, 3)}
VARIANTS = (("75:6",), ("150:4",), ("75:6", "150:4"), ("75:6", "150:4", "60:3"))
LIMITS = (70, 80, 90)
GAPS = (1.0, 1.5, 3.0)  # tried beside the setting, with the settings' readings and limit


def number(rng: random.Random) -> str:
    kind = rng.randrange(8)
    if kind == 0:
        return str(rng.randrange(0, 10))
    if kind == 1:
        return str(rng.randrange(10, 100000))
    if kind == 2:
        return f"{rng.randrange(1000, 9999999):,}"
    if kind == 3:
        return f"{rng.randrange(0, 100000) / 100:.2f}"
    if kind == 4:
        return f"{rng.randrange(0, 1000) / 10:.1f}%"
    if kind == 5:
        return f"-{rng.randrange(1, 5000)}"
    if kind == 6 and rng.random() < 0.5:
        return f"{rng.randrange(1, 99)} {rng.randrange(100, 999)}"  # thousands written with a blank
    return f"{rng.randrange(1000, 999999) / 100:,.2f}"


def page(index: int) -> tuple[Image.Image, list[tuple[str, tuple[float, float, float, float]]]]:
    rng = random.Random(index)
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    size = rng.randrange(22, 44)
    font = ImageFont.truetype("C:/Windows/Fonts/" + rng.choice(FONTS), size, layout_engine=ImageFont.Layout.BASIC)
    truth: list[tuple[str, tuple[float, float, float, float]]] = []

    def put(x: float, y: float, text: str, *, right: bool = False, is_number: bool = False) -> None:
        if right:
            x -= draw.textlength(text, font=font)
        draw.text((x, y), text, font=font, fill=0)
        if is_number:
            truth.append((text, draw.textbbox((x, y), text, font=font)))

    step = size + rng.randrange(14, 40)
    if index % 2 == 0:  # a table with a total line
        columns = (600, 950, 1300)
        rows = 7
        values = [[rng.randrange(1, 90000) for _ in columns] for _ in range(rows)]
        money = rng.random() < 0.5
        show = (lambda value: f"{value / 100:,.2f}") if money else (lambda value: f"{value:,}")
        put(100, 80, "Queue")
        for right, head in zip(columns, ("Calls", "Seconds", "Amount")):
            put(right, 80, head, right=True)
        for row in range(rows):
            put(100, 80 + (row + 1) * step, ("North", "South", "East", "West", "Port", "Hill", "Lake")[row])
            for right, value in zip(columns, values[row]):
                put(right, 80 + (row + 1) * step, show(value), right=True, is_number=True)
        put(100, 80 + (rows + 1) * step, "Total")
        for column, right in enumerate(columns):
            put(right, 80 + (rows + 1) * step, show(sum(row[column] for row in values)), right=True, is_number=True)
    else:  # text lines, some Arabic
        for row in range(min(12, (HEIGHT - 160) // step)):
            y = 80 + row * step
            if rng.random() < 0.2:
                put(1500, y, shaped(rng.choice(ARABIC)), right=True)
                put(700, y, number(rng), is_number=True)
            else:
                put(100, y, rng.choice(LABELS) + ":")
                put(600, y, number(rng), is_number=True)
                put(950, y, rng.choice(("in May", "per day", "total so far")))
    quality = rng.random()  # 0 = good scan, 1 = bad scan
    shrink = 1 - 0.6 * quality * rng.random()
    if shrink < 0.98:
        image = image.resize((int(WIDTH * shrink), int(HEIGHT * shrink))).resize((WIDTH, HEIGHT))
    image = image.filter(ImageFilter.GaussianBlur(1.3 * quality * rng.random()))
    pixels = image.load()
    for _ in range(int(WIDTH * HEIGHT * 0.012 * quality * rng.random())):
        x, y = rng.randrange(WIDTH), rng.randrange(HEIGHT)
        pixels[x, y] = max(0, min(255, pixels[x, y] + rng.randint(-160, 90)))
    angle = rng.uniform(-1.5, 1.5) if rng.random() < 0.5 else 0.0
    image = image.rotate(angle, fillcolor=255, resample=Image.Resampling.BICUBIC)
    if rng.random() < 0.5:
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=int(90 - 60 * quality * rng.random()))
        image = Image.open(buffer).convert("L")
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turned = []
    for text, (left, top, right, bottom) in truth:
        x, y = (left + right) / 2 - WIDTH / 2, (top + bottom) / 2 - HEIGHT / 2
        middle_x, middle_y = WIDTH / 2 + x * cos + y * sin, HEIGHT / 2 - x * sin + y * cos
        half_w, half_h = (right - left) / 2, (bottom - top) / 2
        turned.append((text, (middle_x - half_w, middle_y - half_h, middle_x + half_w, middle_y + half_h)))
    return image.convert("RGB"), turned


def score(words, truth, limit: float) -> tuple[list[tuple[str, str]], set[int]]:
    """(wrong numbers that pass as sure, numbers of the page that are usable and right)."""
    wrong: list[tuple[str, str]] = []
    right: set[int] = set()
    for proposal in ocr_reader.numeric_proposals(words, minimum_confidence=limit):
        if not proposal.usable:
            continue
        here = [index for index, (_text, (left, top, r, bottom)) in enumerate(truth)
                if min(r, proposal.left + proposal.width) - max(left, proposal.left) > 0
                and min(bottom, proposal.top + proposal.height) - max(top, proposal.top) > (bottom - top) / 3]
        match = next((index for index in here if truth[index][0].replace(" ", "") == proposal.text),
                     None)  # "12 345" read as one number 12345 has the right value
        if match is None:
            wrong.append((", ".join(truth[index][0] for index in here) or "(no number there)", proposal.text))
        else:
            right.add(match)
    return wrong, right


def run() -> None:
    output = Path(sys.argv[1])
    svc = ConfigService()
    settings = ocr_reader.judge_settings(svc)
    mode = int(svc.engine_setting("sources_admin", "ocr_page_segmentation"))
    totals: dict[str, dict[str, int]] = {}
    seconds: dict[str, float] = {}
    examples: dict[str, list] = {}
    numbers = 0
    for index in range(PAGES):
        image, truth = page(FIRST_PAGE + index)
        numbers += len(truth)
        readings = {}
        started = time.perf_counter()
        readings["first"] = ocr_reader.read_once(image, svc=svc, page_mode=mode)
        seconds["first"] = seconds.get("first", 0) + time.perf_counter() - started
        for name, (percent, page_mode) in FURTHER.items():
            started = time.perf_counter()
            readings[name] = ocr_reader.read_scaled(image, svc=svc, percent=percent, page_mode=page_mode)
            seconds[name] = seconds.get(name, 0) + time.perf_counter() - started
        cases = [(f"before: 1 reading, limit {limit}", readings["first"], limit) for limit in LIMITS]
        for names in VARIANTS:
            for limit in LIMITS:
                for sums in (True, False):
                    judged = ocr_reader.judge_words(
                        readings["first"], [readings[name] for name in names],
                        **{**settings, "minimum_confidence": limit,
                           "total_words": settings["total_words"] if sums else ()})
                    label = f"after: {'+'.join(names)}, limit {limit}{'' if sums else ', no sum check'}"
                    cases.append((label, judged, limit))
        chosen_names = str(svc.engine_setting("sources_admin", "ocr_extra_readings")).split(",")
        for gap in GAPS:
            judged = ocr_reader.judge_words(readings["first"], [readings[name] for name in chosen_names],
                                            **{**settings, "split_gap_ratio": gap})
            cases.append((f"split gap {gap}", judged, settings["minimum_confidence"]))
        for label, words, limit in cases:
            wrong, right = score(words, truth, limit)
            total = totals.setdefault(label, {"wrong": 0, "right": 0, "pages_with_wrong": 0, "pages_asked": 0})
            total["wrong"] += len(wrong)
            total["right"] += len(right)
            total["pages_with_wrong"] += bool(wrong)
            total["pages_asked"] += any(not item.usable for item in
                                        ocr_reader.numeric_proposals(words, minimum_confidence=limit))
            examples.setdefault(label, []).extend((index, expected, got) for expected, got in wrong)
        if index % 50 == 49:
            print(f"page {index + 1} of {PAGES}", flush=True)
    print(f"NUMBERS pages={PAGES} numbers_on_pages={numbers}")
    for label, total in totals.items():
        print(f"NUMBERS {label}: wrong_sure={total['wrong']} right_sure={total['right']} "
              f"({100 * total['right'] / numbers:.1f}%) pages_with_wrong={total['pages_with_wrong']} "
              f"pages_asked={total['pages_asked']}")
    print("SECONDS per page " + " ".join(f"{name}={value / PAGES:.2f}" for name, value in seconds.items()))
    chosen = "after: " + "+".join(part for part in str(svc.engine_setting("sources_admin", "ocr_extra_readings")).split(",")) \
             + f", limit {int(settings['minimum_confidence'])}"
    for label in (chosen,):
        print(f"NUMBERS chosen = {label}, split gap {settings['split_gap_ratio']}")
        for index, expected, got in examples.get(label, []):
            print(f"WRONG [{label}] page {index}: printed {expected!r} read {got!r}")
    (output / "ocr_numbers.json").write_text(json.dumps(
        {"pages": PAGES, "numbers": numbers, "totals": totals, "seconds": seconds, "examples": examples},
        ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    run()
