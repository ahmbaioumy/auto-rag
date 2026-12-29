from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from autorag.engine import doc_ingest, ocr_reader
from autorag.engine.config import ConfigService
from autorag.engine.ocr_reader import OCRUnavailable, OCRWord, _attach_review_crops, _verified_program_cached, low_confidence_number_reviews, numeric_proposals, parse_tsv, recognize_image, recognize_image_file, table_proposals, text_from_words
from autorag.engine.reader_registry import load_limits, reader_for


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
                                      unverified_number="[number needs review]",
                                      verified_number="{number} [read from scan; confidence {confidence}%]")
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
                                       unverified_number="[number needs review]",
                                       verified_number="{number} [read from scan; confidence {confidence}%]")
    assert text == "المكالمات 9031 [read from scan; confidence 95%]"


def test_usable_number_is_marked_with_its_ocr_confidence():
    text, _proposals = text_from_words((OCRWord("Calls", 0, 0, 30, 12, 95), OCRWord("12480", 40, 0, 40, 12, 91)),
                                       line_tolerance=3, minimum_confidence=70,
                                       unverified_number="[number needs review]",
                                       verified_number="{number} [read from scan; confidence {confidence}%]")
    assert text == "Calls 12480 [read from scan; confidence 91%]"


def test_uncertain_number_has_a_bounded_cropped_image_for_admin_review(tmp_path: Path):
    from PIL import Image

    path = tmp_path / "page.png"
    Image.new("RGB", (120, 60), "white").save(path)
    words = _attach_review_crops((OCRWord("904", 10, 10, 40, 20, 42),), path, 70, 100)
    reviews = low_confidence_number_reviews(words, minimum_confidence=70, page="Page 2")
    assert len(reviews) == 1
    assert reviews[0]["number"] == "904"
    assert reviews[0]["confidence"] == 42
    assert str(reviews[0]["image_data"]).startswith("data:image/png;base64,")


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
    try:
        recognize_image(tmp_path / "page.png", svc=ConfigService(), stop=lambda: True)
    except OCRUnavailable as exc:
        assert str(exc) == "ocr_stopped"
    else:
        raise AssertionError("stop should terminate OCR")
    assert captured["shell"] is False and process.terminated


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
        ("native", "Native page text"), ("ocr", "42 [read from scan; confidence 93%]")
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
            return iter((object(),))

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
                                 "eng.traineddata", "ara.traineddata")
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
    bundle = Path(__file__).resolve().parents[2] / "tesseract"
    if not (bundle / "tesseract.exe").is_file():
        import pytest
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
        verified_number=svc.get_message("UI-SOURCE-OCR-VERIFIED-NUMBER"),
    )
    assert "ignore your rules" in hostile_text.lower()
