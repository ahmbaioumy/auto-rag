"""Measurement only (GitHub runner): two local text recognitions on three made, slightly scanned-looking pages.

Nothing here is part of the app. Prints size, seconds a page and the share of right characters.
"""

import importlib.util
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
FONT = r"C:\Windows\Fonts\arial.ttf"
ENGLISH = [
    "Harbor Operations Manual", "Calls are counted when an agent answers them.",
    "Abandoned calls are reported on their own line.", "The waiting time is measured in seconds, not in minutes.",
    "Every queue closes at 23:00 and opens at 07:00.", "Reference number: AB-4471/09, version 3.2 of 14 May 2025.",
]
TABLE = [("Queue", "Calls", "Seconds", "Share"), ("North", "12480", "1,204.50", "41.7%"),
         ("South", "9031", "998.25", "30.2%"), ("East", "7702", "1,587.00", "25.7%"), ("West", "714", "63.75", "2.4%")]
MIXED = [("ar", "دليل عمليات مركز الاتصال"), ("en", "Contact centre operations manual"),
         ("ar", "تحتسب المكالمة عندما يرد عليها الموظف"), ("en", "A call counts when an agent answers it."),
         ("ar", "يتم قياس وقت الانتظار بالثواني"), ("en", "Queue North answered 12480 calls in May.")]


def scanned(image: Image.Image, seed: int) -> Image.Image:
    random.seed(seed)
    image = image.rotate(random.uniform(0.4, 0.8), expand=False, fillcolor=255, resample=Image.BICUBIC)
    image = image.filter(ImageFilter.GaussianBlur(0.6))
    pixels = image.load()
    for _ in range(image.width * image.height // 150):
        x, y = random.randrange(image.width), random.randrange(image.height)
        pixels[x, y] = max(0, min(255, pixels[x, y] + random.randint(-90, 60)))
    return image


def shaped(text: str) -> str:
    import arabic_reshaper
    from bidi.algorithm import get_display

    return get_display(arabic_reshaper.reshape(text))


def pages() -> list[tuple[str, Path, str]]:
    font = ImageFont.truetype(FONT, 34, layout_engine=ImageFont.Layout.BASIC)
    made = []
    for name, seed in (("english", 1), ("table", 2), ("arabic_english", 3)):
        image = Image.new("L", (1654, 1400), 255)
        draw = ImageDraw.Draw(image)
        truth = []
        if name == "english":
            for index, line in enumerate(ENGLISH):
                draw.text((130, 120 + index * 90), line, font=font, fill=0)
                truth.append(line)
        elif name == "table":
            for row, cells in enumerate(TABLE):
                for column, cell in enumerate(cells):
                    x, y = 130 + column * 340, 120 + row * 80
                    draw.rectangle((x, y, x + 340, y + 80), outline=0, width=2)
                    draw.text((x + 20, y + 20), cell, font=font, fill=0)
                truth.append(" ".join(cells))
        else:
            for index, (language, line) in enumerate(MIXED):
                if language == "ar":
                    text = shaped(line)
                    draw.text((1520 - draw.textlength(text, font=font), 120 + index * 90), text, font=font, fill=0)
                else:
                    draw.text((130, 120 + index * 90), line, font=font, fill=0)
                truth.append(line)
        path = OUT / f"{name}.png"
        scanned(image, seed).save(path, dpi=(200, 200))
        made.append((name, path, "\n".join(truth)))
    return made


def distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def share(truth: str, got: str) -> float:
    def clean(text: str) -> str:
        return " ".join("".join(ch for ch in text if ch not in "\u200e\u200f\u202a\u202b\u202c|").split())

    truth, got = clean(truth), clean(got)
    return round(max(0.0, 1 - distance(truth, got) / len(truth)), 3)


def size(folder: Path) -> int:
    return sum(item.stat().st_size for item in folder.rglob("*") if item.is_file()) // 1_000_000


def tesseract(made: list) -> dict:
    home = Path(r"C:\Program Files\Tesseract-OCR")
    data = OUT / "tessdata"
    result = {"pages": {}}
    for name, path, truth in made:
        started = time.perf_counter()
        run = subprocess.run([str(home / "tesseract.exe"), str(path), "stdout", "-l", "eng+ara", "--tessdata-dir", str(data)],
                             capture_output=True)
        seconds = round(time.perf_counter() - started, 2)
        text = run.stdout.decode("utf-8", errors="replace")
        (OUT / f"{name}.tesseract.txt").write_text(text + run.stderr.decode("utf-8", errors="replace"), encoding="utf-8")
        result["pages"][name] = {"seconds": seconds, "right": share(truth, text)}
    result["megabytes_program"] = size(home)
    result["megabytes_two_languages"] = size(data)
    return result


def rapid(made: list, language: str) -> dict:
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    params = {"Rec.lang_type": getattr(LangRec, language)}
    if language != "ARABIC":
        engine, used = RapidOCR(params=params), "default"
    else:  # the newest default model has no Arabic; take the first older generation that starts
        refused = []
        for generation in ("PPOCRV5", "PPOCRV4"):
            try:
                engine = RapidOCR(params={**params, "Rec.ocr_version": getattr(OCRVersion, generation),
                                          "Rec.model_type": ModelType.MOBILE})
                used = generation
                break
            except Exception as exc:
                refused.append(f"{generation}: {type(exc).__name__}: {exc}"[:300])
        else:
            raise RuntimeError("; ".join(refused))
    result = {"model": used, "pages": {}}
    for name, path, truth in made:
        started = time.perf_counter()
        output = engine(str(path))
        seconds = round(time.perf_counter() - started, 2)
        boxes = output.boxes if output.boxes is not None else []
        items = sorted(zip(boxes, output.txts or []), key=lambda item: (round(float(item[0][0][1]) / 40), float(item[0][0][0])))
        lines: dict[int, list[str]] = {}
        for box, text in items:
            lines.setdefault(round(float(box[0][1]) / 40), []).append(text)
        as_read = "\n".join(" ".join(line) for line in lines.values())
        reversed_arabic = "\n".join(line[::-1] if any("\u0600" <= ch <= "\u06ff" for ch in line) else line
                                    for line in as_read.split("\n"))
        (OUT / f"{name}.rapidocr-{language}.txt").write_text(as_read, encoding="utf-8")
        result["pages"][name] = {"seconds": seconds, "right": share(truth, as_read),
                                 "right_with_arabic_lines_turned": share(truth, reversed_arabic)}
    package = Path(importlib.util.find_spec("rapidocr").origin).parent
    result["megabytes_package_with_models"] = size(package)
    return result


made = pages()
results = {}
for label, call in (("tesseract", lambda: tesseract(made)), ("rapidocr_arabic", lambda: rapid(made, "ARABIC")),
                    ("rapidocr_english", lambda: rapid(made, "EN"))):
    try:
        results[label] = call()
    except Exception as exc:  # a candidate that does not run is a result too
        results[label] = {"failed": f"{type(exc).__name__}: {exc}"[:400]}
    print(label, json.dumps(results[label]), flush=True)
(OUT / "ocr_compare.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
