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
from autorag.tests.test_update_sources import SQL_SERVER, Started, rigs, run_app, write_text  # noqa: F401 - the fixture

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
