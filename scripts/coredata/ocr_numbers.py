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

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps  # noqa: E402

from autorag.engine import ocr_reader, scan_answers  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from scripts.coredata.ocr_compare import shaped  # noqa: E402

# Pages below 12000 were used to choose the settings and limits. What is measured now was not looked at before.
QUALITIES = (("clean 300 dpi straight", 12000, 200), ("medium", 12500, 100), ("bad", 12800, 100))
WIDTH, HEIGHT = 1700, 1300
FONTS = ("arial.ttf", "times.ttf", "cour.ttf", "calibri.ttf", "tahoma.ttf")
LABELS = ("Calls answered", "Abandoned", "Waiting seconds", "Amount due", "Parcels", "Share", "Balance")
ARABIC = ("عدد المكالمات", "المبلغ", "الطرود")
FURTHER = {"60:3": (60, 3), "50:6": (50, 6), "150:4": (150, 4)}
VARIANTS = (("60:3",), ("60:3", "50:6"), ("60:3", "50:6", "150:4"))
LIMITS = (0, 40, 60, 70, 80, 90)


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


def turn(truth, angle: float):
    """Where the printed numbers stand after the page was turned by `angle`."""
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turned = []
    for text, (left, top, right, bottom) in truth:
        x, y = (left + right) / 2 - WIDTH / 2, (top + bottom) / 2 - HEIGHT / 2
        middle_x, middle_y = WIDTH / 2 + x * cos + y * sin, HEIGHT / 2 - x * sin + y * cos
        half_w, half_h = (right - left) / 2, (bottom - top) / 2
        turned.append((text, (middle_x - half_w, middle_y - half_h, middle_x + half_w, middle_y + half_h)))
    return turned


def page(index: int, kind: str) -> tuple[Image.Image, list[tuple[str, tuple[float, float, float, float]]]]:
    rng = random.Random(index)
    clean = kind.startswith("clean")
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    size = rng.randrange(36, 46) if clean else rng.randrange(26, 44) if kind == "medium" else rng.randrange(22, 36)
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
    quality = 0.0 if clean else rng.uniform(0, 0.5) if kind == "medium" else rng.uniform(0.5, 1)
    shrink = 1 - 0.6 * quality * rng.random()
    if shrink < 0.98:
        image = image.resize((int(WIDTH * shrink), int(HEIGHT * shrink))).resize((WIDTH, HEIGHT))
    image = image.filter(ImageFilter.GaussianBlur(1.3 * quality * rng.random()))
    pixels = image.load()
    for _ in range(int(WIDTH * HEIGHT * 0.012 * quality * rng.random())):
        x, y = rng.randrange(WIDTH), rng.randrange(HEIGHT)
        pixels[x, y] = max(0, min(255, pixels[x, y] + rng.randint(-160, 90)))
    angle = rng.uniform(-1.5, 1.5) if not clean and rng.random() < 0.5 else 0.0
    image = image.rotate(angle, fillcolor=255, resample=Image.Resampling.BICUBIC)
    if not clean and rng.random() < 0.5:
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=int(90 - 60 * quality * rng.random()))
        image = Image.open(buffer).convert("L")
    return image.convert("RGB"), turn(truth, angle)


def dense_page(index: int) -> tuple[Image.Image, list]:
    """A clean A4 page at 300 dpi: a table of 40 lines with five numbers each."""
    rng = random.Random(index)
    image = Image.new("L", (2480, 3508), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/" + rng.choice(FONTS), 42, layout_engine=ImageFont.Layout.BASIC)
    truth: list = []
    columns = (800, 1150, 1500, 1850, 2200)
    draw.text((150, 150), "Queue", font=font, fill=0)
    for right, head in zip(columns, ("Calls", "Seconds", "Amount", "Parcels", "Share")):
        draw.text((right - draw.textlength(head, font=font), 150), head, font=font, fill=0)
    for row in range(40):
        y = 230 + row * 76
        draw.text((150, y), ("North", "South", "East", "West", "Port", "Hill", "Lake", "Bay")[row % 8], font=font, fill=0)
        for right in columns:
            text = number(rng)
            x = right - draw.textlength(text, font=font)
            draw.text((x, y), text, font=font, fill=0)
            truth.append((text, draw.textbbox((x, y), text, font=font)))
    return image.convert("RGB"), truth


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


DEV = (("clean 300 dpi straight", 8000, 150), ("medium", 8200, 60), ("bad", 8300, 60))  # pages to choose on
CANDIDATES = {"75:6": (75, 6), "150:4": (150, 4), "60:3": (60, 3), "50:6": (50, 6), "100:4": (100, 4), "75:4": (75, 4),
              "50:3": (50, 3)}


def dump(output: Path) -> None:
    """Every reading of the development pages as it came, for choosing the judging rules."""
    svc = ConfigService()
    mode = 3
    slant = float(svc.engine_setting("sources_admin", "ocr_straighten_degrees"))
    reach = float(svc.engine_setting("sources_admin", "ocr_ink_reach_ratio"))
    pages = []
    for kind, first_page, count in DEV:
        for index in range(first_page, first_page + count):
            image, truth = page(index, kind)
            image, angle = ocr_reader.straightened(image, slant)
            truth = turn(truth, angle) if angle else truth
            readings = {"first": ocr_reader.read_once(image, svc=svc, page_mode=mode)}
            for name, (percent, page_mode) in CANDIDATES.items():
                readings[name] = ocr_reader.read_scaled(image, svc=svc, percent=percent, page_mode=page_mode)
            beside = {name: [bool(word.unsure) for word in ocr_reader.mark_ink_beside(image, words, reach=reach)]
                      for name, words in readings.items() if name == "first"}
            pages.append({"kind": kind, "index": index, "truth": truth, "ink": beside["first"],
                          "readings": {name: [[w.text, w.left, w.top, w.width, w.height, w.confidence] for w in words]
                                       for name, words in readings.items()}})
            if index % 25 == 0:
                print(f"page {index}", flush=True)
    (output / "ocr_readings.json").write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")


def click_cost(words, truth, limit: float) -> list[tuple[bool, bool, bool, bool]]:
    """For every doubtful place of a page (the pieces of one printed number are one row of the review page):
    (the head tick takes it, its row needs a click of its own, no shown reading is right so it has to be typed, the
    right value differs from the first reading). A proposed value counts as taken by the head tick."""
    places: dict[object, list] = {}
    for word in words:
        if not (ocr_reader._is_unsure(word, limit) and ocr_reader._NUMBER_RE.search(word.text)):
            continue
        here = next((index for index, (_text, (left, top, r, bottom)) in enumerate(truth)
                     if min(r, word.left + word.width) - max(left, word.left) > 0
                     and min(bottom, word.top + word.height) - max(top, word.top) > (bottom - top) / 3), None)
        places.setdefault(id(word) if here is None else (here,), []).append(word)
    result = []
    for place, found in places.items():
        found = sorted(found, key=lambda word: word.left)
        # "" = no number stands there: left out
        right = truth[place[0]][0].replace(" ", "") if isinstance(place, tuple) else ""
        text = "".join(word.text for word in found).replace(" ", "")
        others = ["".join(word.other_texts[i] if i < len(word.other_texts) else word.text for word in found)
                  .replace(" ", "") for i in range(max(len(word.other_texts) for word in found))]
        agree = all(word.unsure != "one_reading_only" for word in found) and all(
            ocr_reader.same_reading(text, other) for other in others)
        head = agree and all(word.unsure in ("", "low_confidence") for word in found)
        first = "" if all(word.unsure == "one_reading_only" for word in found) else text
        proposal = found[0].proposal if len(found) == 1 else ""
        head = head or bool(proposal)
        fix = (proposal or first) != right
        result.append((head, not head or fix, right not in (text, *others), first != right))
    return result


def clicks_of(found: list, size: int) -> tuple[int, dict]:
    """The clicks of the review pages of one document: the head tick, one for every other value, Save, and Confirm
    where a value differs from the first reading. An admin who also corrects a wrong agreed value needs one more."""
    total = 0
    for start in range(0, len(found), size):
        part = found[start:start + size]
        total += any(item[0] for item in part) + sum(item[1] for item in part) + 1 + any(item[3] for item in part)
    return total, {"head_tick_takes": sum(item[0] for item in found),
                   "one_click_each": sum(item[1] for item in found),
                   "of_them_typed": sum(item[2] for item in found)}


def proposals(words, truth) -> tuple[int, list[tuple[str, str]]]:
    """(how many values the app would fill in although one reading differs, those that are not what is printed)."""
    count, wrong = 0, []
    for word in words:
        if not word.proposal:
            continue
        count += 1
        here = [text.replace(" ", "") for text, (left, top, r, bottom) in truth
                if min(r, word.left + word.width) - max(left, word.left) > 0
                and min(bottom, word.top + word.height) - max(top, word.top) > (bottom - top) / 3]
        if not any(ocr_reader.same_reading(text, word.proposal) for text in here):
            wrong.append((", ".join(here) or "(no number there)", word.proposal))
    return count, wrong


# The rule for proposals was chosen on the pages of QUALITIES. These were not looked at before it was fixed.
UNSEEN = {"clean": (30000, 400), "medium": (31000, 200), "bad": (32000, 200), "dense": (33000, 10)}
CUTS = (150, 250)  # one number cut out of the page and read once more, at these sizes (percent)


def places_of(image, words, truth, limit: float, *, svc) -> list[dict]:
    """Every doubtful printed number of a page: what each reading saw, what is printed, and the cut-out read again."""
    places: dict[object, list] = {}
    for word in words:
        if not (ocr_reader._is_unsure(word, limit) and ocr_reader._NUMBER_RE.search(word.text)):
            continue
        here = next((index for index, (_text, (left, top, r, bottom)) in enumerate(truth)
                     if min(r, word.left + word.width) - max(left, word.left) > 0
                     and min(bottom, word.top + word.height) - max(top, word.top) > (bottom - top) / 3), None)
        places.setdefault(id(word) if here is None else (here,), []).append(word)
    result = []
    for place, found in places.items():
        found = sorted(found, key=lambda word: word.left)
        readings = ["" if all(word.unsure == "one_reading_only" for word in found)
                    else "".join(word.text for word in found).replace(" ", "")]
        for i in range(max(len(word.other_texts) for word in found)):
            readings.append("".join(word.other_texts[i] if i < len(word.other_texts) else word.text
                                    for word in found).replace(" ", ""))
        height = max(word.height for word in found)
        box = (max(0, min(w.left for w in found) - height // 4), max(0, min(w.top for w in found) - height // 4),
               min(image.width, max(w.left + w.width for w in found) + height // 4),
               min(image.height, max(w.top + w.height for w in found) + height // 4))
        cuts = []
        for percent in CUTS:
            part = image.crop(box)
            part = part.resize((max(1, part.width * percent // 100), max(1, part.height * percent // 100)),
                               Image.Resampling.BICUBIC)
            part = ImageOps.expand(part.convert("L"), border=30, fill=255)
            cuts.append("".join(w.text for w in ocr_reader.read_once(part, svc=svc, page_mode=7)).replace(" ", ""))
        result.append({"readings": readings, "cuts": cuts,
                       "truth": truth[place[0]][0].replace(" ", "") if isinstance(place, tuple) else "",
                       "why": sorted({word.unsure or "low_confidence" for word in found}),
                       "confidence": min(word.confidence for word in found)})
    return result


def agreement(readings: list[str]) -> tuple[str, str]:
    """(the class of one place, the value two or more readings agree on)."""
    seen = [text for text in readings if ocr_reader._NUMBER_RE.search(text)]
    groups: list[list[str]] = []
    for text in seen:
        same = next((group for group in groups if ocr_reader.same_reading(group[0], text)), None)
        groups.append([text]) if same is None else same.append(text)
    if len(seen) < 2:
        return ("one_reading" if seen else "no_reading"), ""
    best = max(groups, key=len)
    if len(best) < 2:
        return "all_differ", ""
    if len(best) == len(readings):
        return "all_agree", best[0]
    return ("two_against_one" if len(seen) == len(readings) else "two_one_sees_nothing"), best[0]


def classes(places: list[dict], part: str) -> None:
    table: dict[tuple, list] = {}
    for place in places:
        name, value = agreement(place["readings"])
        look = int(any(why in scan_answers._LOOK for why in place["why"]))
        first = "-" if not value else "with_first" if place["readings"][0] and ocr_reader.same_reading(
            place["readings"][0], value) else "others_only"
        table.setdefault((name, look, first), []).append((place, value))
    for (name, look, first), found in sorted(table.items()):
        right = lambda place, text: bool(text and place["truth"]) and ocr_reader.same_reading(place["truth"], text)
        line = f"CLASS [{part}] {name} look={look} {first}: n={len(found)}"
        if found[0][1]:
            line += f" agreed_right={sum(right(place, value) for place, value in found)}"
        for i, percent in enumerate(CUTS):
            if found[0][1]:
                same = [(p, v) for p, v in found if p["cuts"][i] and ocr_reader.same_reading(p["cuts"][i], v)]
                line += f" cut{percent}_confirms={len(same)} of_them_right={sum(right(p, v) for p, v in same)}"
            else:
                line += f" cut{percent}_right={sum(right(p, p['cuts'][i]) for p, _v in found)}"
        print(line, flush=True)
        for place, value in [(p, v) for p, v in found if v and not right(p, v)][:8]:
            print(f"CLASSWRONG [{part}] {name} look={look}: printed {place['truth']!r} readings {place['readings']} "
                  f"cuts {place['cuts']} why {place['why']}")


def measure_classes(output: Path, part: str) -> None:
    """One part of the measured pages ("clean", "medium", "bad" or "dense"), read and judged as the app does it."""
    svc = ConfigService()
    settings = ocr_reader.judge_settings(svc)
    mode = int(svc.engine_setting("sources_admin", "ocr_page_segmentation"))
    percent_first = int(svc.engine_setting("sources_admin", "ocr_first_reading_percent"))
    slant = float(svc.engine_setting("sources_admin", "ocr_straighten_degrees"))
    reach = float(svc.engine_setting("sources_admin", "ocr_ink_reach_ratio"))
    further = ocr_reader.parse_readings(str(svc.engine_setting("sources_admin", "ocr_extra_readings")))
    if part == "dense":
        first_page, count = UNSEEN[part]
        pages = [(index, None) for index in range(first_page, first_page + count)]
    else:
        kind = next(q for q in QUALITIES if q[0].startswith(part))[0]
        first_page, count = UNSEEN[part]
        pages = [(index, kind) for index in range(first_page, first_page + count)]
    places, numbers, wrong_sure, proposed, proposed_wrong = [], 0, 0, 0, []
    started = time.perf_counter()
    for index, kind in pages:
        image, truth = dense_page(index) if kind is None else page(index, kind)
        numbers += len(truth)
        image, angle = ocr_reader.straightened(image, slant)
        truth = turn(truth, angle) if angle and kind else truth
        first = ocr_reader.read_scaled(image, svc=svc, percent=percent_first, page_mode=mode)
        others = [ocr_reader.read_scaled(image, svc=svc, percent=size, page_mode=m) for size, m in further]
        judged = ocr_reader.mark_ink_beside(image, ocr_reader.judge_words(first, others, **settings), reach=reach)
        offered = ocr_reader.propose(image, judged, svc=svc)
        for expected, got in score(ocr_reader.check_sure(image, offered, svc=svc), truth,
                                   settings["minimum_confidence"])[0]:
            wrong_sure += 1
            print(f"WRONGSURE [{part}] page {index}: printed {expected!r} read {got!r}")
        count, wrong = proposals(offered, truth)
        proposed += count
        proposed_wrong += [(index, *item) for item in wrong]
        places += [{**place, "page": index} for place in
                   places_of(image, judged, truth, settings["minimum_confidence"], svc=svc)]
    print(f"CLASSES [{part}] pages={len(pages)} numbers={numbers} doubtful={len(places)} wrong_sure={wrong_sure} "
          f"seconds_per_page={(time.perf_counter() - started) / len(pages):.1f}")
    print(f"PROPOSAL [{part}] n={proposed} right={proposed - len(proposed_wrong)}")
    for index, expected, got in proposed_wrong:
        print(f"PROPOSALWRONG [{part}] page {index}: printed {expected!r} proposed {got!r}")
    classes(places, part)
    output.mkdir(exist_ok=True)
    (output / f"ocr_places_{part}.json").write_text(json.dumps(places, ensure_ascii=False), encoding="utf-8")


def beside(word, truth) -> list[str]:
    """The printed numbers at the place of a read word."""
    return [text.replace(" ", "") for text, (left, top, r, bottom) in truth
            if min(r, word.left + word.width) - max(left, word.left) > 0
            and min(bottom, word.top + word.height) - max(top, word.top) > (bottom - top) / 3]


def keep_picture(image, word, path: Path) -> None:
    margin = word.height
    part = image.crop((max(0, word.left - margin), max(0, word.top - margin),
                       min(image.width, word.left + word.width + margin),
                       min(image.height, word.top + word.height + margin)))
    part.resize((part.width * 4, part.height * 4), Image.Resampling.NEAREST).save(path)


def measure_sure(output: Path, sets: list[tuple[str, int, int]]) -> None:
    """Every number the app would use without asking, on the given pages: is it what is printed? Without and with the
    check of poor pages, from the same readings; a wrong one is named with all its readings and its picture is kept.
    The clicks of the review pages of each set, without and with the check."""
    svc = ConfigService()
    settings = ocr_reader.judge_settings(svc)
    limit = settings["minimum_confidence"]
    mode = int(svc.engine_setting("sources_admin", "ocr_page_segmentation"))
    percent_first = int(svc.engine_setting("sources_admin", "ocr_first_reading_percent"))
    slant = float(svc.engine_setting("sources_admin", "ocr_straighten_degrees"))
    reach = float(svc.engine_setting("sources_admin", "ocr_ink_reach_ratio"))
    border = int(svc.engine_setting("sources_admin", "ocr_cut_reading_border_px"))
    size = int(svc.engine_setting("sources_admin", "ocr_review_page_values"))
    further = ocr_reader.parse_readings(str(svc.engine_setting("sources_admin", "ocr_extra_readings")))
    output.mkdir(exist_ok=True)
    for part, first_page, count in sets:
        kind = None if part == "dense" else next(q for q in QUALITIES if q[0].startswith(part))[0]
        numbers, asked_more, proposed, proposed_wrong = 0, 0, 0, 0
        sure, wrong_sure = [0, 0], [0, 0]  # [without the check, with it]
        costs: list[list] = [[], []]
        for index in range(first_page, first_page + count):
            image, truth = dense_page(index) if kind is None else page(index, kind)
            numbers += len(truth)
            image, angle = ocr_reader.straightened(image, slant)
            truth = turn(truth, angle) if angle and kind else truth
            first = ocr_reader.read_scaled(image, svc=svc, percent=percent_first, page_mode=mode)
            others = [ocr_reader.read_scaled(image, svc=svc, percent=s, page_mode=m) for s, m in further]
            judged = ocr_reader.mark_ink_beside(image, ocr_reader.judge_words(first, others, **settings), reach=reach)
            before = ocr_reader.propose(image, judged, svc=svc)
            after = ocr_reader.check_sure(image, before, svc=svc)
            asked_more += sum(ocr_reader._is_unsure(n, limit) and not ocr_reader._is_unsure(o, limit)
                              for o, n in zip(before, after))
            found, wrong = proposals(after, truth)
            proposed += found
            proposed_wrong += len(wrong)
            for n, word in enumerate(after):
                if word.proposal and not beside(word, truth):
                    keep_picture(image, word, output / f"empty_{part}_{index}_{n}.png")
                    print(f"NONUMBER [{part}] page {index}: place {word.left},{word.top},{word.width},{word.height} "
                          f"proposed {word.proposal!r}")
            for i, words in enumerate((before, after)):
                wrong, right = score(words, truth, limit)
                wrong_sure[i] += len(wrong)
                sure[i] += len(right)
                costs[i] += click_cost(words, truth, limit)
                for expected, got in wrong:
                    label = "WRONGBEFORE" if i == 0 else "WRONGSURE"
                    word = next(w for w in words if got in w.text.replace(" ", "") and not ocr_reader._is_unsure(w, limit))
                    n = words.index(word)
                    keep_picture(image, word, output / f"wrong{i}_{part}_{index}_{n}.png")
                    cuts = [ocr_reader.cut_reading(image, word, svc=svc, percent=p, border=border) for p in CUTS]
                    print(f"{label} [{part}] page {index}: place {word.left},{word.top},{word.width},{word.height} "
                          f"printed {expected!r} read {got!r} all page readings agree, confirmed={word.confirmed} "
                          f"conf {word.confidence} cut-outs {cuts}")
        print(f"SURE [{part}] pages {first_page}..{first_page + count - 1} numbers={numbers} "
              f"sure_without={sure[0]} wrong_without={wrong_sure[0]} sure={sure[1]} wrong_sure={wrong_sure[1]} "
              f"asked_more={asked_more} proposals={proposed} proposals_wrong={proposed_wrong}")
        for i, name in enumerate(("before", "after")):
            clicks, how = clicks_of(costs[i], size)
            print(f"CLICKS {name} [{part}] pages {first_page}..{first_page + count - 1}: clicks={clicks} {how}")


def run() -> None:
    output = Path(sys.argv[1])
    if sys.argv[2:3] == ["sure"]:
        rest = sys.argv[3:]
        return measure_sure(output, [(rest[i], int(rest[i + 1]), int(rest[i + 2])) for i in range(0, len(rest), 3)])
    if sys.argv[2:3] == ["classes"]:
        return measure_classes(output, sys.argv[3])
    if sys.argv[2:] == ["dump"]:
        output.mkdir(exist_ok=True)
        return dump(output)
    svc = ConfigService()
    settings = ocr_reader.judge_settings(svc)
    mode = int(svc.engine_setting("sources_admin", "ocr_page_segmentation"))
    percent_first = int(svc.engine_setting("sources_admin", "ocr_first_reading_percent"))
    slant = float(svc.engine_setting("sources_admin", "ocr_straighten_degrees"))
    chosen_names = tuple(str(svc.engine_setting("sources_admin", "ocr_extra_readings")).split(","))
    chosen_limit = int(settings["minimum_confidence"])
    reach = float(svc.engine_setting("sources_admin", "ocr_ink_reach_ratio"))
    size = int(svc.engine_setting("sources_admin", "ocr_review_page_values"))
    report, wrong_lines, seconds, pages_done = {}, [], 0.0, 0
    for kind, first_page, count in QUALITIES:
        totals: dict[str, dict[str, int]] = {}
        numbers = 0
        reasons: dict[str, int] = {}
        doubted, asking = 0, 0  # for the clicks of the review page
        costs: list = []
        before: list = []
        for index in range(first_page, first_page + count):
            image, truth = page(index, kind)
            numbers += len(truth)
            started = time.perf_counter()
            image, angle = ocr_reader.straightened(image, slant)
            truth = turn(truth, angle) if angle else truth
            readings = {"first": ocr_reader.read_scaled(image, svc=svc, percent=percent_first, page_mode=mode)}
            for name, (percent, page_mode) in FURTHER.items():
                readings[name] = ocr_reader.read_scaled(image, svc=svc, percent=percent, page_mode=page_mode)
            seconds += time.perf_counter() - started
            pages_done += 1
            for names in VARIANTS:
                for limit in LIMITS:
                    for sums in (True, False):
                        judged = ocr_reader.judge_words(
                            readings["first"], [readings[name] for name in names],
                            **{**settings, "minimum_confidence": limit, "sum_confirms": sums})
                        judged = ocr_reader.mark_ink_beside(image, judged, reach=reach)
                        label = f"{'+'.join(names)}, limit {limit}{', total confirms' if sums else ''}"
                        wrong, right = score(judged, truth, limit)
                        asked = [item for item in judged if ocr_reader._is_unsure(item, limit)
                                 and ocr_reader._NUMBER_RE.search(item.text)]
                        total = totals.setdefault(label, {"wrong": 0, "right": 0, "asked": 0})
                        total["wrong"] += len(wrong)
                        total["right"] += len(right)
                        total["asked"] += bool(asked)
                        if names == chosen_names and limit == chosen_limit and sums == settings["sum_confirms"]:
                            wrong_lines += [(kind, index, expected, got) for expected, got in wrong]
                            doubted += len(asked)
                            asking += bool(asked)
                            before += click_cost(judged, truth, limit)
                            checked = ocr_reader.check_sure(image, ocr_reader.propose(image, judged, svc=svc), svc=svc)
                            costs += click_cost(checked, truth, limit)
                            for item in asked:
                                key = item.unsure or "low_confidence"
                                reasons[key] = reasons.get(key, 0) + 1
            if pages_done % 50 == 0:
                print(f"page {pages_done}", flush=True)
        print(f"NUMBERS [{kind}] pages={count} numbers_on_pages={numbers}")
        for label, total in totals.items():
            print(f"NUMBERS [{kind}] {label}: wrong_sure={total['wrong']} right_sure={total['right']} "
                  f"({100 * total['right'] / numbers:.1f}%) pages_asked={total['asked']} of {count}")
        print(f"NUMBERS [{kind}] why the chosen setting asks: {reasons}")
        print("CLICKS before [{}] pages={} clicks=%d %s".format(kind, count) % clicks_of(before, size))
        clicks, how = clicks_of(costs, size)
        print(f"CLICKS [{kind}] {count} pages as one document: doubtful numbers={doubted} on {asking} pages, "
              f"review pages={math.ceil(doubted / size)}, clicks={clicks} {how}")
        if len(costs) >= 10:
            ten, how = clicks_of(costs[:10], size)
            print(f"CLICKS [{kind}] 10 doubtful numbers: clicks={ten} {how}")
        report[kind] = {"pages": count, "numbers": numbers, "totals": totals, "reasons": reasons}
    for index in range(13000, 13005):  # one clean page that holds 200 numbers
        image, truth = dense_page(index)
        readings = {"first": ocr_reader.read_scaled(image, svc=svc, percent=percent_first, page_mode=mode)}
        for name in chosen_names:
            percent, page_mode = FURTHER[name]
            readings[name] = ocr_reader.read_scaled(image, svc=svc, percent=percent, page_mode=page_mode)
        judged = ocr_reader.judge_words(readings["first"], [readings[name] for name in chosen_names], **settings)
        judged = ocr_reader.mark_ink_beside(image, judged, reach=reach)
        wrong, right = score(judged, truth, chosen_limit)
        wrong_lines += [("dense clean", index, expected, got) for expected, got in wrong]
        asked = sum(1 for item in judged if ocr_reader._is_unsure(item, chosen_limit)
                    and ocr_reader._NUMBER_RE.search(item.text))
        print("CLICKS before [dense] page=%d clicks=%d %s" % (index, *clicks_of(click_cost(judged, truth, chosen_limit), size)))
        judged = ocr_reader.check_sure(image, ocr_reader.propose(image, judged, svc=svc), svc=svc)
        wrong, right = score(judged, truth, chosen_limit)
        print(f"DENSE page {index}: numbers={len(truth)} wrong_sure={len(wrong)} right_sure={len(right)} "
              f"doubtful={asked} clicks=%d %s" % clicks_of(click_cost(judged, truth, chosen_limit), size))
    print(f"SECONDS per page {seconds / pages_done:.2f}")
    print(f"NUMBERS chosen = {'+'.join(chosen_names)}, limit {chosen_limit}, total confirms {settings['sum_confirms']}")
    for kind, index, expected, got in wrong_lines:
        print(f"WRONG [{kind}] page {index}: printed {expected!r} read {got!r}")
    (output / "ocr_numbers.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    run()
