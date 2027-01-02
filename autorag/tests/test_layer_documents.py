"""A source with text only is built, confirmed and published, and every passage can be quoted with its place (order layerdocs)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from autorag.engine import build_layer, layer_publish
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.model_adapter import CancelToken
from autorag.tests.test_update_sources import _POST, SQL_SERVER, Started, rigs, run_app, write_text  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(SQL_SERVER, reason="no database in it")


def published_passages(store) -> list[tuple[str, str, str]]:
    """(source, place, text) of every passage of the published generation."""
    generation = store.active_generation()
    path = store.gen_dir(generation) / layer_publish.WEB_PASSAGES
    named = lambda key: ConfigService().engine_setting("doc_retrieval", key)  # noqa: E731
    with closing(sqlite3.connect(path)) as db:
        return [(str(source), str(place), str(text)) for source, place, text in db.execute(
            f"SELECT s.source_path, p.section_label, p.text FROM {named('parent_table')} p "
            f"JOIN {named('sources_table')} s ON s.doc_id = p.doc_id")]


def built(rig) -> BuildReviewService:
    build_layer.build_layer([], svc=rig.svc, config=rig.svc.load(), data_root=rig.data, adapter=rig.model,
                            token=CancelToken(), files=rig.files)
    service = BuildReviewService(rig.data, svc=rig.svc)
    service.publisher = rig.publish
    service.served = lambda: str((layer_publish.served_record(rig.store) or {}).get("map", ""))
    return service


def test_files_with_text_only_are_published_with_their_places(rigs, tmp_path):  # noqa: F811
    folder = tmp_path / "files"
    folder.mkdir()
    write_text(folder, "manual.docx", "A pallet is counted once a day.")
    write_text(folder, "notes.txt", "The depot opens at seven.\n\nThe gate closes at nine.")
    write_text(folder, "visit.pdf", "Visits are counted at the front door.")
    rig = rigs(files=sorted(folder.iterdir()))
    service = built(rig)
    assert service.finish("admin") == "saved", service.overview()
    ready = service.overview()
    assert ready["screen"] == "ready" and ready["can_publish"] and not ready["nothing"], ready
    assert ready["documents"]["documents"] == 3 and ready["documents"]["passages"] >= 4, ready
    assert service.publish("admin") == "saved"
    held = published_passages(rig.store)
    said = {text: (source, place) for source, place, text in held}
    gate = next(v for t, v in said.items() if "gate closes" in t)
    assert gate[0].endswith("notes.txt") and "2" in gate[1], held
    assert any("front door" in t and s.endswith("visit.pdf") and "1" in p for t, (s, p) in said.items()), held
    assert any("pallet" in t and s.endswith("manual.docx") for t, (s, _p) in said.items()), held
    assert service.overview()["published"]


def test_a_changed_text_is_published_again(rigs, tmp_path):  # noqa: F811
    folder = tmp_path / "files"
    folder.mkdir()
    write_text(folder, "notes.txt", "The depot opens at seven.")
    rig = rigs(files=[folder / "notes.txt"])
    rig.first_publish()
    first = rig.store.active_generation()
    write_text(folder, "notes.txt", "The depot opens at eight.")
    made = rig.update()
    assert made.result == "published", made
    assert any("eight" in t for _s, _p, t in published_passages(rig.store))
    assert rig.store.active_generation() != first
    old = layer_publish.WEB_PASSAGES
    assert (rig.store.gen_dir(first) / old).is_file(), "the kept old generation holds its passages"


def test_the_chat_quotes_a_passage_of_a_published_text_with_its_place(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    write_text(folder, "manual.docx", "A pallet is counted once a day.")
    write_text(folder, "visit.pdf", "Visits are counted at the front door.")

    def body(app: Started) -> None:
        app.choose(folder, ["manual.docx", "visit.pdf"])
        app.first_publish()
        users = app.parts.auth.policy_snapshot()[1]
        principal, _active, roles = next(u for u in users if u[1])
        refused = app.parts.answers.ask(principal, "a", "When is a pallet counted?")
        assert "once a day" not in (refused.text or ""), "no right on the files, no passage of them"
        for role in roles:
            app.parts.auth.grant_resource(role, [resource for resource, _label in app.controller.pdf_resources()])
        said = app.parts.answers.ask(principal, "b", "When is a pallet counted?")
        assert "once a day" in (said.text or "") and "manual.docx" in said.text, (said.kind, said.message_id, said.text)
        assert "paragraph" in said.text

    run_app(tmp_path, {}, body)


CODE_FILE = ('import math\n\n\n# share of the offered calls\ndef service_level(fast, offered):\n    share = fast / offered\n\n'
             '    return share\n\n\ndef handle_time(talk, hold):\n    return talk + hold\n')


def test_code_files_become_one_passage_for_every_function_marked_not_calculated(rigs, tmp_path):  # noqa: F811
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "measures.py").write_text(CODE_FILE, encoding="utf-8")
    (folder / "Daily.bas").write_text('Attribute VB_Name = "Daily"\nSub LoadVolume()\n    Refresh\nEnd Sub\n\n'
                                      "Public Function ServiceShare(a, b)\n    ServiceShare = a / b\nEnd Function\n",
                                      encoding="utf-8")
    (folder / "views.sql").write_text("CREATE VIEW v_fast AS SELECT 1;\nGO\nCREATE PROCEDURE p_talk AS SELECT 2;\nGO\n",
                                      encoding="utf-8")
    rig = rigs(files=sorted(folder.iterdir()))
    service = built(rig)
    assert service.finish("admin") == "saved" and service.publish("admin") == "saved", service.overview()
    held = published_passages(rig.store)
    places = {text: place for _source, place, text in held}
    level = next((t, p) for t, p in places.items() if "def service_level" in t)
    assert "code, not calculated" in level[1] and "service_level" in level[1], held
    assert "# share of the offered calls" in level[0] and "return share" in level[0] and "handle_time" not in level[0]
    for name in ("LoadVolume", "ServiceShare", "v_fast", "p_talk", "handle_time"):
        assert any(name in place and "code, not calculated" in place for place in places.values()), (name, held)
    assert any("import math" in t for t in places), "no line of a file is dropped"


def test_one_chooser_lists_every_file_with_what_was_made_of_it(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    write_text(folder, "manual.docx", "A pallet is counted once a day.")
    write_text(folder, "notes.md", "The depot opens at seven.")
    write_text(folder, "visit.pdf", "Visits are counted at the front door.")
    (folder / "load.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (folder / "empty.txt").write_text("", encoding="utf-8")
    (folder / "photo.zip").write_bytes(b"PK")
    (folder / "list.pdf").write_bytes(b"")  # broken on purpose
    names = ["manual.docx", "notes.md", "visit.pdf", "load.sql", "empty.txt", "list.pdf"]

    def body(app: Started) -> None:
        listed = app.controller.preview_pdf_folder(str(folder))["files"]
        supported = {f["name"] for f in listed if f["supported"]}
        assert supported == set(names), listed
        assert next(f for f in listed if f["name"] == "photo.zip")["state"]["why"] == ["file_kind_not_read"]
        app.controller.save_pdf_selection(str(folder), names)
        made = build_layer.build_layer([], svc=app.parts.config_service, config=app.parts.config_service.load(),
                                       data_root=app.data, adapter=app.model, token=CancelToken(),
                                       files=[folder / name for name in names])
        states = {name: state["state"] for name, state in made.file_states.items()}
        assert states == {"manual.docx": "read", "notes.md": "read", "visit.pdf": "read", "load.sql": "read",
                          "empty.txt": "not", "list.pdf": "not"}, made.file_states
        app.controller._state["file_states"] = dict(made.file_states)  # noqa: SLF001 - what the Build page keeps
        page = app.client.get(f"/admin/sources?pdf_folder={folder}", headers=_POST).text
        assert "could not be read." in page and "This kind of file is not read." in page, page[-3000:]
        assert page.count('name="pdf_chosen:') == len(names)

    run_app(tmp_path, {}, body)


def _workbook(path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.comments import Comment

    book = Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Shop sales of the first half year"])
    sheet.append(["Units", "Unit Price", "Line Total"])
    for n in range(3, 13):
        sheet.append([n, 10, f"=A{n}*B{n}"])
    sheet["A2"].comment = Comment("Units handed over to the buyer.", "shop")
    book.save(path)


def test_formulas_comments_and_titles_of_a_sheet_are_kept(rigs, tmp_path):  # noqa: F811
    folder = tmp_path / "files"
    folder.mkdir()
    _workbook(folder / "shop.xlsx")
    rig = rigs(files=[folder / "shop.xlsx"])
    build_layer.build_layer([], svc=rig.svc, config=rig.svc.load(), data_root=rig.data, adapter=rig.model,
                            token=CancelToken(), files=rig.files)
    path = rig.data / str(rig.svc.engine_setting("web_read", "passages_file"))
    named = lambda key: rig.svc.engine_setting("doc_retrieval", key)  # noqa: E731
    with closing(sqlite3.connect(path)) as db:
        said = " | ".join(str(t) for (t,) in db.execute(f"SELECT text FROM {named('parent_table')}"))
    assert "Shop sales of the first half year" in said
    assert 'Column "Line Total" is calculated as =A3*B3' in said
    assert "Units handed over to the buyer." in said


def test_a_connected_workbook_keeps_its_formulas_at_the_column(tmp_path):
    from autorag.engine import excel_source

    path = tmp_path / "shop.xlsx"
    _workbook(path)
    proposal = excel_source.propose_workbook(path, max_rows=100, max_columns=20, max_bytes=10_000_000, preview_rows=3,
                                             total_words=("total",))
    choices = {t["name"]: {"name": t["name"], "header_row": t["header_row"], "columns": t["columns"]}
               for t in proposal["tables"]}
    made = excel_source.materialize_workbook(path, tmp_path / "shop.sqlite", proposal, choices)
    notes = next(iter(made["tables"].values()))
    assert notes["formulas"] == {"Line Total": "=A3*B3 (rows 3-12)"} and notes["above"] == ["Shop sales of the first half year"]
    assert notes["comments"][0][:2] == ("A2", "Units")


def test_rule_texts_of_a_database_are_passages_and_what_is_left_out_is_listed(tmp_path):
    from autorag.tests.test_layer_full import GENERATED, built as built_database, small_database

    app = built_database(tmp_path / "app", small_database(tmp_path / "jobs.sqlite", GENERATED))
    held = published_passages(app.store)
    view = next(((source, place, text) for source, place, text in held if "SUM(ring)" in text and "CREATE VIEW" in text), None)
    assert view is not None, held
    assert view[0].partition(" ")[2] == "source:v_ring", "a rule of a database needs the right of the layer"
    assert "rule, not calculated" in view[1] and "v_ring" in view[1], view
    found = layer_publish.layer_lists(app.store)
    assert ("trigger", "tr_job") in {(kind, name) for kind, name, _mark, _body in found["rules"]}, found
    service = app.service
    service.served = lambda: str((layer_publish.served_record(app.store) or {}).get("map", ""))
    service.lists = lambda: layer_publish.layer_lists(app.store)
    from autorag.ui import build_review_view

    words = lambda key, **values: str(app.svc.get_message(key, **values))  # noqa: E731
    state = service.overview()
    state["layer"]["left_out"] = [("column", "job.secret", "kept for the test"), ("column", "job.photo", "binary_value"),
                                  ("column", "main.job.photo", "private: binary_value"),
                                  ("column", "main.job.mail", "private: email")]
    page = build_review_view.page(state, words, "token")
    assert "Left out, and why (3)" in page and "job.secret" in page and "kept for the test" in page, page
    assert "binary_value" not in page and "private:" not in page, page
    assert "files or pictures" in page and "Kept private" in page, page
    assert "Rules, not calculated" in page and "SUM(ring)" in page, page


def test_the_page_after_publishing_text_only_says_documents_and_offers_no_figures(rigs, tmp_path):  # noqa: F811
    from autorag.ui import build_review_view

    folder = tmp_path / "files"
    folder.mkdir()
    write_text(folder, "notes.txt", "The depot opens at seven.")
    rig = rigs(files=[folder / "notes.txt"])
    service = built(rig)
    assert service.finish("admin") == "saved" and service.publish("admin") == "saved", service.overview()
    words = lambda key, **values: str(rig.svc.get_message(key, **values))  # noqa: E731
    page = build_review_view.page(service.overview(), words, "token")
    assert "answered from these documents" in page and "/admin/data\"" not in page, page


def test_a_second_formula_of_a_column_is_kept_too(tmp_path):
    from openpyxl import Workbook

    from autorag.engine import excel_source
    from autorag.engine.file_package_adapter import note_sections

    book = Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Units", "Unit Price", "Line Total"])
    for n in range(2, 12):
        sheet.append([n, 10, f"=A{n}*B{n}" if n != 7 else f"=A{n}*B{n}*0.9"])
    book.save(tmp_path / "shop.xlsx")
    notes = excel_source.sheet_notes((tmp_path / "shop.xlsx").read_bytes())["Sales"]
    said = " | ".join(text for _place, text in note_sections("Sales", notes, ConfigService()))
    assert "=A2*B2" in said and "=A7*B7*0.9" in said and "C7" in said, said
    assert "=A3*B3" not in said, "the same formula of a later line is not repeated"
