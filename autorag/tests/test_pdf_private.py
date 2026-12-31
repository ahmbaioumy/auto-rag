"""A PDF table with an e-mail, a phone and a person column, long cells broken over lines: the REAL way (the app's Build, the
admin's clicks, Publish, the PDF search, the chat) and no piece of a private cell in any file, prompt, page or answer.
"""
from __future__ import annotations

import pytest

from autorag import app_main
from autorag.engine import build_layer
from autorag.engine import doc_ingest
from autorag.engine import pdf_library as pl
from autorag.engine.build_layer import _rights
from autorag.engine.config import ConfigService
from autorag.engine.file_package_adapter import FilePackageContext, ingest_file
from autorag.engine.sensitive import build_policy
from autorag.engine.source_registry import SourceRegistry
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_private as real_way
from autorag.tests.fixtures.g6.builders import make_pdf_streams
from autorag.tests.test_pdf_source import _grid

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816
vault = real_way.vault

_PEOPLE = (("Harbor", "Marta Quillfeather", "marta.quillfeather@", "brackwater.invalid", "+44 20 7946", "555019"),
           ("Meadow", "Ottoline Varcoe", "ottoline.varcoe.long@", "brackwater.invalid", "+44 20 7946", "555027"),
           ("Quarry", "Benedek Holloway", "benedek.holloway@", "brackwater.invalid", "+44 20 7946", "555038"),
           ("Orchard", "Ysolde Tremaine", "ysolde.tremaine@", "brackwater.invalid", "+44 20 7946", "555049"),
           ("Station", "Caspian Ferreday", "caspian.ferreday@", "brackwater.invalid", "+44 20 7946", "555052"))
# every piece a cell is broken into, and the words of the names
PIECES = sorted({piece.casefold().encode() for _site, name, mail, host, _prefix, number in _PEOPLE
                 for piece in (*name.split(), mail.rstrip("@"), host, number)})
_PROSE = "Visits are counted at the front door."


def _text(x: int, y: int, value: str) -> str:
    return f"BT /F1 8 Tf {x} {y} Td ({value}) Tj ET "


def _pdf(path):
    """Columns Site, Person, E-mail, Phone, Visits; each private cell on two lines, the last e-mail too long for its border."""
    widths, top, height = (60, 70, 110, 70, 40), 620, 30
    edges = [72 + sum(widths[:n]) for n in range(len(widths) + 1)]
    rows = [(("Site",), ("Person",), ("E-mail",), ("Phone",), ("Visits",))]
    rows += [((site,), tuple(name.split()), (mail, host), (prefix, number), (str(11 + n),))
             for n, (site, name, mail, host, prefix, number) in enumerate(_PEOPLE)]
    out = [_text(72, 700, _PROSE)]
    out += [f"{edges[0]} {top - n * height} m {edges[-1]} {top - n * height} l S " for n in range(len(rows) + 1)]
    out += [f"{x} {top} m {x} {top - len(rows) * height} l S " for x in edges]
    for n, row in enumerate(rows):
        for column, lines in enumerate(row):
            out += [_text(edges[column] + 3, top - n * height - 11 - 11 * k, value) for k, value in enumerate(lines)]
    out.append(_text(72, 380, "The list is renewed every spring."))
    return make_pdf_streams(path, streams=["".join(out)])


def _found(blob: bytes) -> list[bytes]:
    low = blob.lower()
    return [piece for piece in PIECES if piece in low]


def test_the_page_words_hold_no_piece_of_a_private_cell(tmp_path):
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    words = "\n".join(s.text for s in doc_ingest.extract_document(_pdf(tmp_path / "visits.pdf"), config=svc.load(),
                                                                   svc=svc).sections)
    assert _found(words.encode()) == []
    assert _PROSE in words and "renewed every spring" in words


@pytest.fixture(scope="module")
def built(tmp_path_factory, vault):
    pdf = _pdf(tmp_path_factory.mktemp("paper") / "visits.pdf")
    original = build_layer.build_layer
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(build_layer, "build_layer", lambda *a, **k: original(*a, files=[pdf], **k))
        world = real_way.real.__wrapped__(tmp_path_factory, vault)
        made = next(world)
    made["pdf"] = pdf
    yield made
    next(world, None)


def test_build_publish_search_and_chat_show_no_private_cell(built):
    svc, data = built["svc"], built["data"]
    index = data / "documents.sqlite3"
    pl.build_pdf_index([built["pdf"]], index_path=index, config=svc.load(), svc=svc, folder="pub")
    resource = pl.pdf_resource(str(built["pdf"].parent))
    case = pytest.importorskip("unittest").TestCase()
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [resource])
    answers = app_main.Answers(built["raw"], None, tr._gate(auth), config_service=svc,  # noqa: SLF001
                               documents_index_path=index,
                               pdf_selection=lambda: pl.PdfSelection(resource, "PDF files",
                                                                     frozenset({built["pdf"].resolve()})))
    said = []
    for number, question in enumerate(("What is the e-mail of Marta Quillfeather?",
                                       "What is the phone number of Ottoline Varcoe?",
                                       "Who is the person for Quarry?", "When is the list renewed?")):
        answer = answers.ask("ann", str(number), question)
        said.append(f"{answer.text} {answer.message} {getattr(answer, 'note_texts', ())} {getattr(answer, 'choices', ())}")
    assert "renewed every spring" in said[-1], said[-1]
    shown = "\n".join(said)
    for question_word in (b"marta", b"quillfeather", b"ottoline", b"varcoe"):  # the user's own words may come back
        shown = shown.replace(question_word.decode().title(), "")
    assert _found(shown.encode()) == []
    files = [path for folder in (data, built["store"]) for path in folder.rglob("*") if path.is_file()]
    assert index in files and len(files) > 5
    assert {path.name: found for path in files if (found := _found(path.read_bytes()))} == {}
    assert _found("\n".join(built["model"].shown).encode()) == []
    assert _found("\n".join(built["pages"]).encode()) == []
    case.doCleanups()


def test_a_file_that_is_only_such_a_table_still_gives_the_table(tmp_path):
    rows = [("Site", "Person", "Visits")] + [(site, name, str(11 + n)) for n, (site, name, *_rest) in enumerate(_PEOPLE)]
    path = make_pdf_streams(tmp_path / "only.pdf", streams=[_grid(rows)])
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    context = FilePackageContext(config=svc.load(), svc=svc, rights=_rights("documents"),
                                 policy=build_policy(svc.load(), svc), select_all=True, total_words=(), max_rows=1000, max_columns=50,
                                 max_bytes=10**7, preview_rows=5)
    result = ingest_file(path, registry=SourceRegistry(tmp_path / "registry.sqlite"), context=context)
    (table,) = [package for package in result.packages if package.payload_kind == "TABLE"]
    assert {c.resource.name: c.privacy for c in table.payload.columns}["Person"] == "private"
    assert _found(repr(result).encode()) == []
