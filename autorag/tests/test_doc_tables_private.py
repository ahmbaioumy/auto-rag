"""Tables with a person, e-mail, phone and street column in every document kind, long broken cells, a heading over two
lines and no heading at all: no piece of a private cell in the page words; and the REAL way (Build, Publish, the document
search, the chat) with no piece in any file of the data folder, prompt, page or answer.
"""
from __future__ import annotations

import unittest

import pytest

from autorag import app_main
from autorag.engine import build_layer
from autorag.engine import doc_ingest
from autorag.engine import file_private
from autorag.engine import ocr_reader
from autorag.engine import pdf_library as pl
from autorag.engine.config import ConfigService
from autorag.engine.ocr_reader import OCRWord
from autorag.engine.sensitive import build_policy
from autorag.engine.web_package_adapter import ingest_web
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_private as real_way
from autorag.tests import test_web_package_adapter as webtest
from autorag.tests.fixtures.g6.builders import make_xlsx

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816
vault = real_way.vault

# site, name (two parts), e-mail (two parts), phone (two parts), street (two parts)
_PEOPLE = (("Harbor", "Marta Quillfeather", "marta.quillfeather@ brackwater.invalid", "+44 20 7946 555019",
            "12 Gannet Hollow Road"),
           ("Meadow", "Ottoline Varcoe", "ottoline.varcoe.long@ brackwater.invalid", "+44 20 7946 555027",
            "7 Tanglewick Street"),
           ("Quarry", "Benedek Holloway", "benedek.holloway@ brackwater.invalid", "+44 20 7946 555038",
            "31 Pennyroyal Lane"),
           ("Orchard", "Ysolde Tremaine", "ysolde.tremaine@ brackwater.invalid", "+44 20 7946 555049",
            "4 Saltmarsh Avenue"))
PIECES = sorted({piece.casefold().encode() for piece in (
    "marta", "quillfeather", "ottoline", "varcoe", "benedek", "holloway", "ysolde", "tremaine", "brackwater.invalid",
    "555019", "555027", "555038", "555049", "gannet", "tanglewick", "pennyroyal", "saltmarsh")})
_PROSE = "Visits are counted at the front door."
# a heading over two lines, and the same rows with no heading at all
_HEADED = [["Site", "Contact", "", "", "", "Visits"], ["", "Person", "E-mail", "Phone", "Street", ""]]
_ROWS = [[site, name, mail, phone, street, str(11 + n)] for n, (site, name, mail, phone, street) in enumerate(_PEOPLE)]
_TABLES = {"headed": _HEADED + _ROWS, "bare": _ROWS}


def _found(blob: bytes) -> list[bytes]:
    low = blob.lower()
    return [piece for piece in PIECES if piece in low]


def _docx(folder, kind):
    import docx

    document = docx.Document()
    document.add_paragraph(_PROSE)
    rows = _TABLES[kind]
    table = document.add_table(rows=len(rows), cols=6)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value.replace("@ ", "@\n") if "@" in value else value  # a cell broken over lines
    path = folder / f"word_{kind}.docx"
    document.save(str(path))
    return path


def _xlsx(folder, kind):
    return make_xlsx(folder / f"sheet_{kind}.xlsx", sheets={"Visits": [[v or None for v in row] for row in _TABLES[kind]]})


def _text(folder, kind, suffix, line):
    path = folder / f"text_{kind}_{line.__name__}.{suffix}"
    path.write_text("\n".join([_PROSE, "", *(line(row) for row in _TABLES[kind]), "", "The list is renewed every spring."]),
                    encoding="utf-8")
    return path


def _comma(row):
    return ",".join(f'"{v.replace("@ ", "@" + chr(10))}"' if "@" in v else v for v in row)


def _tabs(row):
    return "\t".join(row)


def _semicolons(row):
    return ";".join(row)


def _pipes(row):
    return "| " + " | ".join(row) + " |"


_KINDS = {"docx": _docx, "xlsx": _xlsx,
          "csv_in_text": lambda folder, kind: _text(folder, kind, "txt", _comma),
          "semicolons": lambda folder, kind: _text(folder, kind, "txt", _semicolons),
          "tabs": lambda folder, kind: _text(folder, kind, "txt", _tabs),
          "markdown": lambda folder, kind: _text(folder, kind, "md", _pipes)}


def _scan_words(kind):
    """The words a reading program finds on a page: columns far apart, the long e-mail cell broken onto a next line."""
    words = [OCRWord(text, 40 + 60 * n, 40, 50, 12, 96) for n, text in enumerate(_PROSE.split())]
    top = 90
    for row in _TABLES[kind]:
        below = []
        for column, value in enumerate(row):
            first, _, rest = value.partition("@ ")
            parts = (first + "@" if rest else first).split()
            left = 40 + 400 * column
            for part in parts:
                words.append(OCRWord(part, left, top, 8 * len(part), 12, 96))
                left += 8 * len(part) + 6
            if rest:
                below.append(OCRWord(rest, 40 + 400 * column, top + 16, 8 * len(rest), 12, 96))
        words += below
        top += 50
    return tuple(words)


def _picture(folder, kind):
    path = folder / f"scan_{kind}.png"
    path.write_bytes(b"picture " + kind.encode())
    return path


@pytest.fixture
def reading(monkeypatch):
    monkeypatch.setattr(ocr_reader, "picture_page_count", lambda path: 1)
    monkeypatch.setattr(ocr_reader, "recognize_image_file",
                        lambda path, **_more: _scan_words(path.stem.removeprefix("scan_")))


def _words(path, tmp_path):
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    policy = build_policy(svc.load(), svc)
    read = doc_ingest.extract_document(path, config=svc.load(), svc=svc)
    read = doc_ingest.gate_extracted_document(read, gate=policy.mask_text, policy=policy, svc=svc)
    return "\n".join([read.text, *(section.text for section in read.sections),
                      *(str(p) for section in read.sections for p in section.numeric_proposals)])


@pytest.mark.parametrize("table", list(_TABLES))
@pytest.mark.parametrize("kind", list(_KINDS))
def test_the_words_of_a_document_hold_no_piece_of_a_private_cell(tmp_path, kind, table):
    said = _words(_KINDS[kind](tmp_path, table), tmp_path)
    assert _found(said.encode()) == [], said
    assert "Harbor" in said and "14" in said, said  # the public columns stay
    if kind != "xlsx":
        assert _PROSE in said


@pytest.mark.parametrize("table", list(_TABLES))
def test_the_words_of_a_scanned_page_hold_no_piece_of_a_private_cell(tmp_path, reading, table):
    said = _words(_picture(tmp_path, table), tmp_path)
    assert _found(said.encode()) == [], said
    assert _PROSE in said


def test_running_text_outside_tables_stays(tmp_path):
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    prose = "Our e-mail desk, open daily, answers calls.\nMarta, who runs it, is in on Monday, mostly.\nName a day, any day."
    assert file_private.ColumnRule(svc, build_policy(svc.load(), svc)).close_text(prose) == prose


def _html(rows, heading):
    def line(row, tag):
        return "<tr>" + "".join(f"<{tag}>{value}</{tag}>" for value in row) + "</tr>"

    body = "".join(line(row, "th" if heading and n < 2 else "td") for n, row in enumerate(rows))
    return f"<html><title>Visits</title><body><h1>Visits</h1><p>{_PROSE}</p><table>{body}</table></body></html>"


_SITE = "http://127.0.0.1:9"
_PAGES = ("/headed", "/bare", "/plain")


def _web():
    """The real reader with only the fetching replaced: the test runs with all sockets closed."""
    pages = {"/headed": ("text/html", _html(_TABLES["headed"], True)),
             "/bare": ("text/html", _html(_TABLES["bare"], False)),
             "/plain": ("text/plain", "\n".join([_PROSE, ""] + [_comma(row) for row in _TABLES["headed"]]))}
    reader = webtest._reader(_SITE)  # noqa: SLF001

    def fetch(url):
        kind, body = pages[url.removeprefix(_SITE)]
        return url, 200, {"content-type": kind + "; charset=utf-8"}, body.encode("utf-8")

    reader.fetch = fetch
    return reader


def test_web_pages_hold_no_piece_of_a_private_cell():
    result = ingest_web(_web(), tuple(_SITE + p for p in _PAGES),
                        registry=webtest.Registry(), context=webtest._context())  # noqa: SLF001
    said = repr(result)
    assert [page.state for page in result.pages] == ["read"] * 3, said
    assert _found(said.encode()) == [], said
    assert "Harbor" in said and _PROSE in said


@pytest.fixture(scope="module")
def built(tmp_path_factory, vault):
    folder = tmp_path_factory.mktemp("documents")
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(ocr_reader, "picture_page_count", lambda path: 1)
        patched.setattr(ocr_reader, "recognize_image_file",
                        lambda path, **_more: _scan_words(path.stem.removeprefix("scan_")))
        paths = [make(folder, table) for table in _TABLES for make in (*_KINDS.values(), _picture)]
        original = build_layer.build_layer
        patched.setattr(build_layer, "build_layer", lambda *a, **k: original(
            *a, files=paths, web=_web(), addresses=[_SITE + p for p in _PAGES], **k))
        world = real_way.real.__wrapped__(tmp_path_factory, vault)
        made = next(world)
        made["paths"] = paths
        yield made
        next(world, None)


def test_build_publish_search_and_chat_show_no_private_cell(built):
    svc, data, paths = built["svc"], built["data"], built["paths"]
    index = data / "documents.sqlite3"
    pl.build_pdf_index(paths, index_path=index, config=svc.load(), svc=svc, folder="pub")
    resource = pl.pdf_resource(str(paths[0].parent))
    case = unittest.TestCase()
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [resource])
    answers = app_main.Answers(built["raw"], None, tr._gate(auth), config_service=svc,  # noqa: SLF001
                               documents_index_path=index,
                               pdf_selection=lambda: pl.PdfSelection(resource, "PDF files",
                                                                     frozenset(p.resolve() for p in paths)))
    asked = ("What is the e-mail of Marta Quillfeather?", "What is the phone number of Ottoline Varcoe?",
             "Which street is Quarry on?", "Who is the person for Orchard?", "When is the list renewed?")
    said = []
    for number, question in enumerate(asked):
        answer = answers.ask("ann", str(number), question)
        said.append(f"{answer.text} {answer.message} {getattr(answer, 'note_texts', ())} {getattr(answer, 'choices', ())}")
    assert "renewed every spring" in said[-1], said[-1]
    shown = "\n".join(said)
    for own_word in ("Marta", "Quillfeather", "Ottoline", "Varcoe"):  # the user's own words may come back
        shown = shown.replace(own_word, "")
    assert _found(shown.encode()) == []
    files = [path for root in (data, built["store"]) for path in root.rglob("*") if path.is_file()]
    assert index in files and len(files) > 5
    assert {path.name: found for path in files if (found := _found(path.read_bytes()))} == {}
    assert _found("\n".join(built["model"].shown).encode()) == []
    assert _found("\n".join(built["pages"]).encode()) == []
    case.doCleanups()
