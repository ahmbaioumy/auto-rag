from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from autorag.engine import doc_ingest, ocr_reader
from autorag.engine.config import ConfigService
from autorag.engine.ocr_reader import OCRUnavailable, OCRWord, _attach_review_crops, _verified_program_cached, judge_words, numeric_proposals, page_review, parse_tsv, recognize_image_file, table_proposals, text_from_words
from autorag.engine.reader_registry import load_limits, reader_for


BUNDLE = Path(__file__).resolve().parents[2] / "tesseract"


def test_reader_registry_recognizes_supported_picture_kinds():
    assert [reader_for(name) for name in ("scan.png", "scan.JPG", "scan.tiff") ] == ["image", "image", "image"]


def test_reader_registry_exposes_and_checks_ocr_operating_settings():
    values = load_limits(ConfigService(), {"ocr_page_timeout_sec": 45, "ocr_resolution_dpi": 300})
    assert values["ocr_page_timeout_sec"] == 45
    assert values["ocr_resolution_dpi"] == 300
    try:
        load_limits(ConfigService(), {"ocr_resolution_dpi": 1})
    except Exception as exc:
        assert "ocr_resolution_dpi" in str(exc)
    else:
        raise AssertionError("out-of-range OCR setting should be refused")


def test_tesseract_tsv_preserves_word_position_and_confidence():
    rows = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    rows += "5\t1\t2\t1\t3\t1\t12\t24\t36\t18\t91.5\tAmount\n"
    words = parse_tsv(rows)
    assert words == (OCRWord(text="Amount", left=12, top=24, width=36, height=18, confidence=91.5),)


def test_numeric_proposals_keep_confidence_and_mark_below_limit_unusable():
    words = (OCRWord("1,204.50", 10, 20, 42, 14, 88.0), OCRWord("9O3", 10, 40, 25, 14, 42.0))
    proposals = numeric_proposals(words, minimum_confidence=70.0)
    assert [(item.text, item.usable, item.confidence) for item in proposals] == [
        ("1,204.50", True, 88.0), ("9", False, 42.0), ("3", False, 42.0)
    ]


def test_low_confidence_numbers_are_withheld_from_text_and_keep_review_evidence():
    words = (OCRWord("Calls", 0, 0, 30, 12, 95), OCRWord("9O3", 36, 0, 22, 12, 42))
    text, proposals = text_from_words(words, line_tolerance=3, minimum_confidence=70,
                                      unverified_number="[number needs review]")
    assert text == "Calls [number needs review]"
    assert [(item.text, item.confidence, item.usable) for item in proposals] == [("9", 42, False), ("3", 42, False)]


def test_aligned_rows_are_emitted_as_table_proposals_only():
    words = tuple(OCRWord(text, left, top, 24, 12, 90) for top, left, text in (
        (10, 10, "Queue"), (10, 200, "Calls"), (30, 10, "North"), (30, 200, "12"),
        (50, 10, "South"), (50, 200, "8"),
    ))
    proposals = table_proposals(words, line_tolerance=3, column_tolerance=12, minimum_rows=3)
    assert len(proposals) == 1
    assert [[word.text for word in row] for row in proposals[0].rows] == [
        ["Queue", "Calls"], ["North", "12"], ["South", "8"]
    ]


def test_mixed_rtl_line_uses_visual_positions_for_reading_order():
    words = (OCRWord("9031", 10, 40, 30, 12, 95), OCRWord("المكالمات", 100, 40, 65, 12, 95))
    text, _proposals = text_from_words(words, line_tolerance=3, minimum_confidence=70,
                                       unverified_number="[number needs review]")
    assert text == "المكالمات 9031"


JUDGE = {"minimum_confidence": 70, "line_tolerance": 3, "split_gap_ratio": 1.0, "total_words": ("total", "المجموع"),
         "column_tolerance": 12}


def _word(text, left, top, confidence=95, width=None):
    return OCRWord(text, left, top, width or 12 * len(text), 20, confidence)


def _unsure(words):
    return {word.text: word.unsure for word in words if word.unsure}


def test_nothing_is_written_into_the_text_about_the_scan():
    text, _proposals = text_from_words((_word("Calls", 0, 0), _word("12480", 90, 1)), line_tolerance=3,
                                       minimum_confidence=70, unverified_number="[number needs review]")
    assert text == "Calls 12480"


def test_a_confident_number_that_the_second_reading_reads_differently_is_unsure():
    first = (_word("Calls", 0, 0), _word("12480", 90, 0, 96), _word("77", 300, 0, 96))
    second = (_word("Calls", 0, 0), _word("12430", 90, 0, 96), _word("77", 300, 0, 40))
    assert _unsure(judge_words(first, [second], **JUDGE)) == {"12480": "readings_differ"}


def test_a_number_that_only_one_reading_finds_is_unsure():
    first = (_word("12", 0, 0), _word("IO", 300, 0))
    second = (_word("10", 300, 0), _word("55", 600, 0))
    assert _unsure(judge_words(first, [second], **JUDGE)) == {
        "12": "readings_differ", "IO": "one_reading_only", "55": "one_reading_only"}


def test_a_number_split_into_two_words_never_gives_two_sure_numbers():
    for left, right in (("1", "234"), ("12", ".5"), ("-", "40")):
        words = (_word(left, 0, 0), _word(right, 12 * len(left) + 9, 0))
        judged = judge_words(words, [words], **JUDGE)
        assert [word.unsure for word in judged] == ["split_number", "split_number"], (left, right)
    # A blank between thousands is wider than the letters are high in some fonts: the setting's value covers it.
    wide = (_word("54", 0, 0), _word("911", 24 + 30, 0))
    ratio = float(ConfigService().engine_setting("sources_admin", "ocr_split_gap_ratio"))
    assert set(_unsure(judge_words(wide, [wide], **{**JUDGE, "split_gap_ratio": ratio}))) == {"54", "911"}
    apart = (_word("120", 0, 0), _word("234", 300, 0))
    assert not _unsure(judge_words(apart, [apart], **JUDGE))


def test_letters_among_digits_make_the_word_unsure():
    words = (_word("9O3", 0, 0), _word("l2", 200, 0), _word("AB-4471/09", 400, 0))
    assert set(_unsure(judge_words(words, [words], **JUDGE))) == {"9O3", "l2"}


def test_a_total_that_does_not_fit_its_column_makes_the_column_unsure():
    def table(total):
        return (_word("Queue", 0, 0), _word("Calls", 200, 0), _word("North", 0, 40), _word("1,200", 200, 40),
                _word("South", 0, 80), _word("31", 224, 80), _word("Total", 0, 120), _word(total, 200, 120))

    good = table("1,231")
    assert not _unsure(judge_words(good, [good], **JUDGE))
    bad = table("1,281")
    assert _unsure(judge_words(bad, [bad], **JUDGE)) == {
        "1,200": "total_does_not_fit", "31": "total_does_not_fit", "1,281": "total_does_not_fit"}


def test_one_question_per_page_holds_every_unsure_number_with_its_picture():
    from PIL import Image

    words = (_word("904", 10, 10, 42), _word("77", 200, 10, 96), _word("55", 300, 10, 30))
    words = _attach_review_crops(words, Image.new("RGB", (400, 60), "white"), 70, 10000)
    review = page_review(words, minimum_confidence=70, page="Page 2", maximum_numbers=1)
    assert review["page"] == "Page 2" and review["count"] == 2
    assert [item["number"] for item in review["numbers"]] == ["904"]
    assert review["numbers"][0]["image_data"].startswith("data:image/png;base64,")
    assert page_review(words[1:2], minimum_confidence=70, page="Page 3", maximum_numbers=1) is None


def test_doubtful_number_keeps_the_other_reading_for_admin_review():
    first = _word("18", 10, 10, 95)
    second = _word("13", 10, 10, 95)
    judged = judge_words((first,), ((second,),), **JUDGE)
    assert judged[0].text == "18"
    assert judged[0].alternate_text == "13"


def test_quote_marks_on_the_page_do_not_swallow_rows():
    rows = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    rows += '5\t1\t1\t1\t1\t1\t0\t0\t9\t9\t90\t"Total\n5\t1\t1\t1\t1\t2\t20\t0\t9\t9\t90\t12\n'
    assert [word.text for word in parse_tsv(rows)] == ['"Total', "12"]


def test_a_program_that_cannot_be_started_is_named_plainly(monkeypatch, tmp_path: Path):
    from PIL import Image

    def blocked(*_args, **_kwargs):
        raise PermissionError("blocked by a virus scanner")

    monkeypatch.setattr(ocr_reader, "_verified_program", lambda _svc: (tmp_path / "tesseract.exe", tmp_path / "tessdata"))
    monkeypatch.setattr(ocr_reader.subprocess, "Popen", blocked)
    try:
        ocr_reader.read_once(Image.new("RGB", (20, 20), "white"), svc=ConfigService(), page_mode=3)
    except OCRUnavailable as exc:
        assert exc.program_unavailable
    else:
        raise AssertionError("a blocked program must be reported")


def test_every_page_of_a_tiff_is_read_and_a_bad_page_does_not_stop_the_others(monkeypatch, tmp_path: Path):
    from PIL import Image

    path = tmp_path / "three.tiff"
    pages = [Image.new("RGB", (40, 40), shade) for shade in ("white", "black", "white")]
    pages[0].save(path, save_all=True, append_images=pages[1:])

    def picture(image, **_kwargs):
        if image.getpixel((0, 0)) == (0, 0, 0):
            raise OCRUnavailable("ocr_page_failed")
        return (OCRWord("Body", 1, 1, 20, 10, 95),)

    monkeypatch.setattr(ocr_reader, "recognize_picture", picture)
    sections, unread = doc_ingest._extract_picture(path, ConfigService())
    assert unread == (2,) and [section.unreadable for section in sections] == [False, True, False]
    assert "Page 2" in sections[1].unreadable_reason


def test_a_picture_file_over_the_page_limit_is_refused_with_the_limit(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(ocr_reader, "picture_page_count", lambda _path: 9999)
    try:
        doc_ingest._extract_picture(tmp_path / "long.tiff", ConfigService())
    except doc_ingest.DocRefusal as exc:
        assert "9999" in str(exc) and "200" in str(exc)
    else:
        raise AssertionError("too many pages should be refused")


def test_stop_terminates_tesseract_without_a_shell(monkeypatch, tmp_path: Path):
    class Process:
        terminated = False
        returncode = None

        def poll(self):
            return -15 if self.terminated else None

        def terminate(self):
            self.terminated = True

        def communicate(self, timeout=None):
            return b"", b""

        def kill(self):
            self.terminated = True

        def wait(self):
            return -15

    process = Process()
    captured = {}

    def start(arguments, **kwargs):
        captured.update(kwargs)
        return process

    monkeypatch.setattr(ocr_reader, "_verified_program", lambda _svc: (tmp_path / "tesseract.exe", tmp_path / "tessdata"))
    monkeypatch.setattr(ocr_reader.subprocess, "Popen", start)
    from PIL import Image

    asked = []
    try:
        ocr_reader.read_once(Image.new("RGB", (20, 20), "white"), svc=ConfigService(), page_mode=3,
                             stop=lambda: asked.append(1) or len(asked) > 1)
    except OCRUnavailable as exc:
        assert str(exc) == "ocr_stopped"
    else:
        raise AssertionError("stop should terminate OCR")
    assert captured["shell"] is False and process.terminated
    assert captured["cwd"] == str(tmp_path)


def test_pdf_ocr_fallback_keeps_native_page_and_marks_scan_evidence(monkeypatch):
    class Page:
        def __init__(self, text, has_objects):
            self.text = text
            self.objects = (object(),) if has_objects else ()

        def get_textpage(self):
            return SimpleNamespace(get_text_range=lambda: self.text, close=lambda: None)

        def get_objects(self):
            return iter(self.objects)

        def close(self):
            pass

    class Document:
        pages = (Page("Native page text", False), Page("", True))

        def __len__(self):
            return len(self.pages)

        def __iter__(self):
            return iter(self.pages)

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=lambda _raw: Document()))
    monkeypatch.setattr(ocr_reader, "recognize_pdf_page", lambda _page, **_kwargs: (OCRWord("42", 5, 6, 9, 8, 93),))
    sections, unread = doc_ingest._extract_pdf(Path("scan.pdf"), b"made pdf bytes", ConfigService())
    assert not unread
    assert [(section.method, section.text) for section in sections] == [
        ("native", "Native page text"), ("ocr", "42")
    ]
    assert sections[1].numeric_proposals[0].confidence == 93


def test_pdf_with_only_header_and_footer_text_uses_scan_ocr(monkeypatch):
    class TextPage:
        def get_text_range(self):
            return "Header footer"

        def count_chars(self):
            return 2

        def get_charbox(self, index):
            return (0, 750, 30, 762) if index == 0 else (0, 20, 30, 32)

        def close(self):
            pass

    class Page:
        def get_textpage(self):
            return TextPage()

        def get_objects(self):
            return iter((SimpleNamespace(type=3),))

        def get_height(self):
            return 792

        def close(self):
            pass

    class Document:
        def __len__(self):
            return 1

        def __iter__(self):
            return iter((Page(),))

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=lambda _raw: Document()))
    monkeypatch.setattr(ocr_reader, "recognize_pdf_page", lambda *_args, **_kwargs: (OCRWord("Body", 40, 50, 35, 12, 92),))
    sections, unread = doc_ingest._extract_pdf(Path("header-footer-scan.pdf"), b"made pdf bytes", ConfigService())
    assert not unread
    assert sections[0].method == "ocr" and sections[0].text == "Body"


def test_oversize_picture_is_refused_before_render_or_process(monkeypatch, tmp_path: Path):
    class ImageFile:
        width = 20000
        height = 20000

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    pil = SimpleNamespace(Image=SimpleNamespace(open=lambda _path: ImageFile()))
    monkeypatch.setitem(sys.modules, "PIL", pil)
    try:
        recognize_image_file(tmp_path / "too-large.png", svc=ConfigService())
    except OCRUnavailable as exc:
        assert str(exc) == "ocr_picture_too_large"
    else:
        raise AssertionError("oversize page should be refused")


def test_damaged_picture_is_reported_as_unreadable(monkeypatch, tmp_path: Path):
    def broken(_path):
        raise OSError("bad picture")

    monkeypatch.setitem(sys.modules, "PIL", SimpleNamespace(Image=SimpleNamespace(open=broken)))
    try:
        recognize_image_file(tmp_path / "damaged.png", svc=ConfigService())
    except OCRUnavailable as exc:
        assert str(exc) == "ocr_picture_unreadable"
    else:
        raise AssertionError("damaged image should be refused")


def test_missing_portable_program_is_reported_as_unavailable(tmp_path: Path):
    try:
        _verified_program_cached(str(tmp_path / "missing"), "manifest.sha256.json", "tesseract.exe", "tessdata",
                                 "eng.traineddata", "ara.traineddata", None)
    except OCRUnavailable as exc:
        assert exc.program_unavailable
    else:
        raise AssertionError("missing program should be refused")


def test_unreadable_only_pdf_reports_its_page_instead_of_being_skipped(monkeypatch):
    class Page:
        def get_textpage(self):
            return SimpleNamespace(get_text_range=lambda: "", close=lambda: None)

        def get_objects(self):
            return iter((object(),))

        def close(self):
            pass

    class Document:
        def __len__(self):
            return 1

        def __iter__(self):
            return iter((Page(),))

        def close(self):
            pass

    def unavailable(*_args, **_kwargs):
        raise OCRUnavailable("bad page")

    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=lambda _raw: Document()))
    monkeypatch.setattr(ocr_reader, "recognize_pdf_page", unavailable)
    try:
        doc_ingest._extract_pdf(Path("bad-scan.pdf"), b"synthetic pdf bytes", ConfigService())
    except doc_ingest.DocRefusal as exc:
        assert exc.message_id == "UI-SOURCE-OCR-PAGE-UNREADABLE"
        assert "Page 1" in str(exc)
    else:
        raise AssertionError("unreadable scan page should be reported")


def test_portable_bundle_reads_generated_scan_cases_when_bundle_is_present():
    if not (BUNDLE / "tesseract.exe").is_file():
        pytest.skip("portable Tesseract bundle is built by the dedicated OCR workflow")
    from scripts.coredata.ocr_compare import make_pages

    svc = ConfigService()
    cases = make_pages(Path("out"))
    for name, image_path, _truth in cases:
        words = recognize_image_file(image_path, svc=svc)
        if name == "empty":
            assert not words
        else:
            assert words, name
    from PIL import Image
    import io

    scan = next(path for name, path, _truth in cases if name == "straight")
    with Image.open(scan) as image:
        jpeg = io.BytesIO()
        image.convert("RGB").save(jpeg, format="JPEG")
        width, height = image.size
    image_stream = jpeg.getvalue()
    native_stream = b"BT /F1 14 Tf 70 700 Td (Native page text) Tj ET"
    scan_stream = b"q 612 0 0 477 0 0 cm /Im0 Do Q"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 7 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /XObject << /Im0 6 0 R >> >> /Contents 8 0 R >>",
        b"<< /Type /XObject /Subtype /Image /Width " + str(width).encode() + b" /Height " + str(height).encode()
        + b" /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " + str(len(image_stream)).encode()
        + b" >>\nstream\n" + image_stream + b"\nendstream",
        b"<< /Length " + str(len(native_stream)).encode() + b" >>\nstream\n" + native_stream + b"\nendstream",
        b"<< /Length " + str(len(scan_stream)).encode() + b" >>\nstream\n" + scan_stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, value in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + value + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    pdf.extend(b"".join(f"{offset:010} 00000 n \n".encode() for offset in offsets[1:]))
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    mixed_path = Path("out") / "mixed_native_and_scan.pdf"
    mixed_path.write_bytes(pdf)
    sections, unread_pages = doc_ingest._extract_pdf(mixed_path, bytes(pdf), svc)
    assert not unread_pages
    assert [section.method for section in sections] == ["native", "ocr"]
    assert "Native page text" in sections[0].text and sections[1].ocr_words
    hostile_text, _proposals = text_from_words(
        recognize_image_file(next(path for name, path, _truth in cases if name == "hostile"), svc=svc),
        line_tolerance=int(svc.engine_setting("sources_admin", "ocr_line_tolerance_px")),
        minimum_confidence=float(svc.engine_setting("sources_admin", "ocr_numeric_confidence")),
        unverified_number=svc.get_message("UI-SOURCE-OCR-UNVERIFIED-NUMBER"),
    )
    assert "ignore your rules" in hostile_text.lower()


@pytest.mark.skipif(not BUNDLE.joinpath("tesseract.exe").is_file(), reason="needs the portable folder")
def test_real_program_in_a_folder_with_blanks_and_arabic_letters_and_after_damage(monkeypatch, tmp_path: Path):
    import shutil

    from scripts.coredata.ocr_compare import make_pages

    folder = tmp_path / "my app مجلد القراءة" / "tesseract"
    shutil.copytree(BUNDLE, folder)
    monkeypatch.setattr(ocr_reader, "_program_folder", lambda _svc: folder)
    page = next(path for name, path, _truth in make_pages(tmp_path / "صور الصفحات") if name == "straight")
    _verified_program_cached.cache_clear()
    words = recognize_image_file(page, svc=ConfigService())
    assert "Harbor" in [word.text for word in words]
    # the program is one file: its libraries are built into it
    (folder / "tesseract.exe").write_bytes(b"damaged while the app runs")
    with pytest.raises(OCRUnavailable) as damaged:
        recognize_image_file(page, svc=ConfigService())
    assert damaged.value.program_unavailable
    (folder / "tesseract.exe").unlink()
    with pytest.raises(OCRUnavailable) as removed:
        recognize_image_file(page, svc=ConfigService())
    assert removed.value.program_unavailable
    _verified_program_cached.cache_clear()


def test_a_program_damaged_while_the_app_runs_is_never_started(monkeypatch, tmp_path: Path):
    folder = tmp_path / "tesseract"
    (folder / "tessdata").mkdir(parents=True)
    listed = {}
    for name in ("tesseract.exe", "tessdata/eng.traineddata", "tessdata/ara.traineddata"):
        (folder / name).write_bytes(b"as delivered " + name.encode())
        listed[name] = hashlib.sha256((folder / name).read_bytes()).hexdigest()
    (folder / "manifest.sha256.json").write_text(json.dumps({"sha256": listed}), encoding="utf-8")
    monkeypatch.setattr(ocr_reader, "_program_folder", lambda _svc: folder)
    monkeypatch.setattr(ocr_reader.subprocess, "Popen", lambda *_a, **_k: pytest.fail("damaged program started"))
    _verified_program_cached.cache_clear()
    ocr_reader._verified_program(ConfigService())
    (folder / "tesseract.exe").write_bytes(b"damaged while the app runs")
    with pytest.raises(OCRUnavailable) as damaged:
        ocr_reader.read_once(None, svc=ConfigService(), page_mode=3)
    assert damaged.value.program_unavailable
    _verified_program_cached.cache_clear()


def test_a_point_or_minus_sign_that_the_reading_lost_makes_the_number_unsure():
    from PIL import Image, ImageDraw

    image = Image.new("L", (400, 100), 255)
    draw = ImageDraw.Draw(image)
    for left in (100, 130, 160):  # three digits
        draw.rectangle((left, 30, left + 16, 69), fill=0)
    draw.rectangle((120, 64, 125, 69), fill=0)  # a point between the first two
    draw.rectangle((86, 49, 95, 52), fill=0)  # a minus sign close before them

    def unsure(text: str) -> str:
        word = ocr_reader.OCRWord(text, 100, 30, 77, 40, 96)
        return ocr_reader.mark_ink_beside(image, (word,), reach=0.7)[0].unsure

    assert unsure("-8.55") == ""
    assert unsure("-855") == "ink_beside"  # the point is on the page
    assert unsure("8.55") == "ink_beside"  # the minus sign is on the page
    assert unsure("-.55") == "ink_beside"  # three digits are on the page, two were read


def test_a_comma_that_does_not_group_digits_makes_the_number_unsure():
    def why(text: str) -> str:
        return ocr_reader.judge_words((_word(text, 0, 0, 99),), (), **JUDGE)[0].unsure

    assert why("444,39") == "number_form"
    assert why("1,23,45") == "number_form"
    assert [why(text) for text in ("1,234", "-12,345,678.90", "12,34,567", "444.39", "7,5%")] == [
        "", "", "", "", "number_form"]


def test_the_reading_program_holds_only_permissively_licensed_files(tmp_path):
    from scripts.coredata import ocr_closure

    folder = tmp_path / "tesseract"
    (folder / "tessdata").mkdir(parents=True)
    (folder / "licences").mkdir()
    (folder / "tessdata" / "eng.traineddata").write_bytes(b"data")
    listed = {"tessdata/eng.traineddata": {"licence": "Apache-2.0", "sha256": ocr_closure._sha256(folder / "tessdata" / "eng.traineddata")}}
    (folder / "licences" / "files.json").write_text(json.dumps(listed), encoding="utf-8")
    assert ocr_closure.problems(folder) == []
    (folder / "libjbig-0.dll").write_bytes(b"JBIG-KIT")
    assert "not in the licence list: libjbig-0.dll" in ocr_closure.problems(folder)
    for licence in ("GPL-2.0", "LGPL-2.1", "AGPL-3.0"):
        listed["libjbig-0.dll"] = {"licence": licence, "sha256": ocr_closure._sha256(folder / "libjbig-0.dll")}
        (folder / "licences" / "files.json").write_text(json.dumps(listed), encoding="utf-8")
        assert f"licence not allowed: libjbig-0.dll {licence}" in ocr_closure.problems(folder)
    if BUNDLE.is_dir():
        assert ocr_closure.problems(BUNDLE) == []


def test_a_column_total_that_fits_confirms_only_numbers_that_were_merely_weak():
    words = (_word("5", 0, 0, 50), _word("7", 0, 40, 95), _word("Total", -90, 80), _word("12", 0, 80, 50))
    judge = {**JUDGE, "column_tolerance": 12}
    assert set(_unsure(judge_words(words, [words], **judge))) == {"5", "12"}
    confirmed = judge_words(words, [words], sum_confirms=True, **judge)
    assert not any(ocr_reader._is_unsure(word, 70) for word in confirmed)
    other = (_word("6", 0, 0, 50),) + words[1:]
    assert set(_unsure(judge_words(words, [other], sum_confirms=True, **judge))) >= {"5", "12"}


def test_equal_sum_does_not_confirm_two_parts_when_readings_differ_and_errors_cancel():
    primary = (_word("5", 0, 0, 50), _word("7", 0, 40, 50), _word("Total", -90, 80), _word("12", 0, 80, 50))
    other = (_word("6", 0, 0, 95), _word("6", 0, 40, 95), *primary[2:])
    judged = judge_words(primary, (other,), sum_confirms=True, **{**JUDGE, "column_tolerance": 12})
    assert {word.text: word.unsure for word in judged if word.unsure} == {
        "5": "readings_differ", "7": "readings_differ", "12": "low_confidence"}


def test_a_slanted_page_is_turned_level():
    from PIL import Image, ImageDraw

    image = Image.new("L", (800, 600), 255)
    draw = ImageDraw.Draw(image)
    for y in range(60, 560, 50):
        draw.rectangle((60, y, 740, y + 10), fill=0)
    assert ocr_reader.skew_angle(image, 3.0) == 0.0
    assert abs(ocr_reader.skew_angle(image.rotate(1.5, fillcolor=255), 3.0) + 1.5) <= 0.25


def test_a_value_is_proposed_only_when_one_reading_differs_and_the_cut_out_confirms_it(monkeypatch):
    from PIL import Image

    from autorag.engine import ocr_reader

    class Settings:
        def engine_setting(self, _section, key):
            return {"ocr_cut_reading_percent": 150, "ocr_cut_reading_border_px": 30, "ocr_ink_reach_ratio": 0,
                    "ocr_line_tolerance_px": 3, "ocr_split_gap_ratio": 2.0}[key]

    def word(text, others, why="readings_differ"):
        return ocr_reader.OCRWord(text, 10, 10, 40, 20, 95.0, unsure=why, other_texts=others)

    seen = {"again": "18"}
    monkeypatch.setattr(ocr_reader, "cut_reading", lambda *_args, **_more: seen["again"])

    def proposal(item):
        found, = ocr_reader.propose(Image.new("L", (100, 50), 255), [item], svc=Settings())
        assert found.unsure == item.unsure  # a proposal never makes a number sure
        return found.proposal

    assert proposal(word("18", ("18", "13"))) == "18"
    assert proposal(word("18", ("18", ""))) == "18"
    assert proposal(word("13", ("18", "18"))) == "18"
    assert proposal(word("18", ("13", "19"))) == ""  # all differ
    assert proposal(word("18", ("", ""))) == ""  # only one reading
    assert proposal(word("18", ("18", "13"), "split_number")) == ""
    assert proposal(word("“18", ("“18", "13"))) == ""  # a mark the program could not name
    def beside(gap):  # "18 136" is one printed number read as two words: neither part is offered
        pair = [ocr_reader.OCRWord(text, left, 10, 40, 20, 95.0, unsure="readings_differ", other_texts=(text, "13"))
                for text, left in (("18", 10), ("18", 50 + gap))]
        return [item.proposal for item in ocr_reader.propose(Image.new("L", (300, 50), 255), pair, svc=Settings())]

    assert beside(10) == ["", ""]
    assert beside(100) == ["18", "18"]
    seen["again"] = "~18"
    assert proposal(word("18", ("18", "13"))) == ""
    seen["again"] = "13"
    assert proposal(word("18", ("18", "13"))) == ""


def test_on_a_poor_page_a_sure_number_must_be_confirmed_by_the_cut_out(monkeypatch):
    from PIL import Image

    values = {"ocr_cut_reading_percent": 150, "ocr_cut_reading_border_px": 30, "ocr_numeric_confidence": 90,
              "ocr_poor_page_doubtful_percent": 20, "ocr_ink_reach_ratio": 0, "ocr_line_tolerance_px": 3,
              "ocr_split_gap_ratio": 0}

    class Settings:
        def engine_setting(self, _section, key):
            return values[key]

    seen = {"again": "5.0%"}
    monkeypatch.setattr(ocr_reader, "cut_reading", lambda *_args, **_more: seen["again"])
    sure = ocr_reader.OCRWord("5.08", 10, 10, 40, 20, 95.0)
    doubted = ocr_reader.OCRWord("7", 10, 50, 40, 20, 95.0, unsure="readings_differ", other_texts=("1",))
    image = Image.new("L", (100, 100), 255)

    def check(words):
        return ocr_reader.check_sure(image, words, svc=Settings())[0]

    asked = check([sure, doubted])
    assert (asked.unsure, asked.text, asked.other_texts, asked.readings_agree) == (
        "readings_differ", "5.08", ("5.0%",), False)
    assert check([sure]) == sure  # nothing doubtful on the page: it is not poor
    values["ocr_cut_reading_percent"] = 0
    assert check([sure, doubted]).unsure == "readings_differ"  # nothing can confirm it
    values["ocr_cut_reading_percent"], seen["again"] = 150, "5.08"
    assert check([sure, doubted]) == sure
    # a place far lower than the page's numbers is empty or dirt: nothing is offered there
    speck = ocr_reader.OCRWord("1", 70, 10, 3, 3, 33.0, unsure="readings_differ", other_texts=("1", ""))
    monkeypatch.setattr(ocr_reader, "cut_reading", lambda *_args, **_more: "1")
    other = ocr_reader.OCRWord("44", 10, 50, 40, 20, 95.0)
    third = ocr_reader.OCRWord("45", 10, 80, 40, 20, 95.0)
    assert [word.proposal for word in ocr_reader.propose(image, [speck, other, third], svc=Settings())] == ["", "", ""]

