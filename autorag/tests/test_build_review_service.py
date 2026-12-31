"""The review service on a real journal file, the questions of the scripted Build and the packages of invented data."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import closing

import pytest

from autorag.engine import build_run
from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import decide
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_review_service import BuildReviewService, _together
from autorag.engine.config import ConfigService
from scripts.coredata import step2_scripted as scripted

WHEN = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
SVC = ConfigService()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    world = scripted.truth.World(tmp_path_factory.mktemp("world"))
    _report, outcome = scripted.run(world, tmp_path_factory.mktemp("build"), "good", scripted.GoodModel())
    return world, outcome


def run_dir(root, world, questions):
    """The run directory as a finished Build leaves it, without the copy."""
    build_run.file_of(root, SVC, "packages_file").write_text(
        "".join(p.model_dump_json() + "\n" for p in world.packages), encoding="utf-8")
    journal = BuildJournal(build_run.file_of(root, SVC, "journal_file"))
    journal.replace_questions((q.id, q.proposal_hash, q.model_dump_json()) for q in questions)
    return journal, BuildReviewService(root, svc=SVC)


def given(journal):
    return {key: Answer(decision_ids=(), **{**r, "verbatim": r["verbatim"] or r["choice_id"]})
            for key, r in journal.answer_records().items()}


def fields_of(item):
    other = item.get("other") or {}
    if other.get("type") == "factor":
        return {"factor": "60"}
    if other.get("type") == "codes":
        return {f"code:{n}": meaning or "written " + code for n, (code, meaning) in enumerate(other["codes"])}
    return {"words": "as written"}


def answer_all(world, outcome, service, keep=lambda entries: [e["key"] for e in entries]):
    """As the admin clicks: screen after screen until none is left."""
    admin, by_id, seen = scripted.ScriptedAdmin(world), {q.id: q for q in outcome.questions}, []
    while (data := service.page())["screen"] == "question":
        item = data["question"]
        assert not item["stale"], item["title"]
        assert item["id"] not in seen, item["title"]
        seen.append(item["id"])
        question = by_id[item["id"]]
        if item.get("entries"):
            assert service.confirm_list("ada", item["id"], item["proposal_hash"], keep(item["entries"])) == "saved"
            continue
        choice = admin.answer(question)
        fields = fields_of(item) if choice == "other" else {}
        result, found = service.answer("ada", item["id"], item["proposal_hash"], choice, fields, False)
        if result == "confirm":
            result, _found = service.answer("ada", item["id"], item["proposal_hash"], choice, fields, True,
                                            confirmation_hash=found.get("confirmation_hash"))
        assert result == "saved", (item["title"], choice, fields, result)
    return data, seen


def test_every_question_of_the_build_can_be_answered(built, tmp_path):
    world, outcome = built
    _journal, service = run_dir(tmp_path, world, outcome.questions)
    data, seen = answer_all(world, outcome, service)
    assert data["screen"] == "finish", data
    assert seen and data["clicks"] <= 25


def test_a_column_taken_out_of_the_list_is_not_joined(built, tmp_path):
    world, outcome = built
    journal, service = run_dir(tmp_path, world, outcome.questions)
    taken: list = []

    def all_but_one(entries):
        entry = next(e for e in entries if e["name"] == "talk_seconds")
        taken.extend(entry["ids"])
        return [e["key"] for e in entries if e is not entry]

    answer_all(world, outcome, service, all_but_one)
    assert taken
    listed = next(a for a in journal.answer_records().values() if a["selected_ids"] is not None)
    assert not set(taken) & set(listed["selected_ids"])
    approved = decide(outcome, given(journal), world.packages, world, actor="ada", at=WHEN)
    joined: dict = {}
    for mapping in approved.map.group.mappings:
        joined.setdefault(mapping.canonical_column_id, set()).add(mapping.source_column_id)
    assert all(len(columns & set(taken)) <= 1 for columns in joined.values())


def test_what_the_pages_keep_is_not_a_statement_of_the_ai(built, tmp_path):
    world, outcome = built
    journal, service = run_dir(tmp_path, world, outcome.questions)
    answer_all(world, outcome, service)
    journal.note_copy("changed", "build")
    journal.note_opening("column", "ada")
    service.copy_again = lambda accept: None
    assert service.build_again("ada", True) == "saved"
    with closing(sqlite3.connect(journal.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0
    assert journal.clicks() > 0
    assert [e[:2] for e in journal.copy_events()] == [("changed", "build"), ("accepted", "ada")]
    assert journal.openings()["column"][0] == "ada"


def test_reading_the_pages_writes_nothing(built, tmp_path):
    world, outcome = built
    journal, service = run_dir(tmp_path, world, outcome.questions)
    before = journal.path.read_bytes()
    service.overview()
    for at in range(len(outcome.questions)):
        service.page(at)
    assert journal.path.read_bytes() == before


def test_a_changed_answer_reopens_what_depends_on_it_in_one_step(built, tmp_path, monkeypatch):
    world, outcome = built
    journal, service = run_dir(tmp_path, world, outcome.questions)
    answer_all(world, outcome, service)
    first = next(q for q in outcome.questions if q.kind == "membership")
    held = journal.answers()
    dependents = [q.id for q in outcome.questions if any(d.id == first.id for d in q.dependencies) and q.id in held]
    assert dependents

    def stop():
        raise RuntimeError("the app stops in between")

    monkeypatch.setattr(BuildJournal, "_now", staticmethod(stop))
    with pytest.raises(RuntimeError):
        service.answer("ada", first.id, first.proposal_hash, "separate", {}, False)
    monkeypatch.undo()
    assert journal.answers() == held
    assert service.answer("ada", first.id, first.proposal_hash, "separate", {}, False)[0] == "saved"
    now = journal.answers()
    assert now[first.id] == "separate" and not set(dependents) & set(now)


def test_a_conversion_without_figures_is_confirmed_a_second_time(built, tmp_path):
    world, outcome = built
    unit = next(q for q in outcome.questions if "yes" in {c.id for c in q.choices} and q.kind == "unit")
    alone = unit.model_copy(update={"dependencies": ()})
    journal, service = run_dir(tmp_path, world, [alone])
    item = service.page(0)["question"]
    assert item["conversion"]["result"] == "missing"
    result, found = service.answer("ada", alone.id, alone.proposal_hash, "yes", {}, False)
    assert result == "confirm" and found["conversion"]["result"] == "missing"
    assert service.answer("ada", alone.id, alone.proposal_hash, "yes", {}, True)[0] == "saved"
    assert journal.answers() == {alone.id: "yes"}


def test_a_scan_edit_changed_after_its_confirmation_page_requires_confirmation_again(built, tmp_path, monkeypatch):
    from autorag.engine.build_questions import _Builder, _scan_pages

    world, _outcome = built
    cells = [{"file": "report.pdf", "page": 1, "table_id": "t", "column_id": "c", "row": "7",
              "read": "18", "column": "Revenue", "review_page_size": 24}]
    builder = _Builder(0)
    _scan_pages(builder, cells)
    journal, service = run_dir(tmp_path, world, builder.questions)
    build_run.file_of(tmp_path, SVC, "scan_file").write_text(json.dumps(cells), encoding="utf-8")
    item = service.page(0)["question"]
    first, shown = service.answer("ada", item["id"], item["proposal_hash"], "other", {"cell:0": "18"}, False)
    assert first == "confirm" and shown["typed"] == [("Revenue 7", "18")]

    changed, repeated = service.answer("ada", item["id"], item["proposal_hash"], "other", {"cell:0": "19"}, True,
                                       confirmation_hash=shown["confirmation_hash"])
    assert changed == "confirm" and repeated["typed"] == [("Revenue 7", "19")]
    assert journal.answers() == {}
    def stop():
        raise RuntimeError("the save is interrupted")

    monkeypatch.setattr(BuildJournal, "_now", staticmethod(stop))
    with pytest.raises(RuntimeError):
        service.answer("ada", item["id"], item["proposal_hash"], "other", {"cell:0": "19"}, True,
                       confirmation_hash=repeated["confirmation_hash"])
    monkeypatch.undo()
    assert journal.answers() == {}
    saved, _ = service.answer("ada", item["id"], item["proposal_hash"], "other", {"cell:0": "19"}, True,
                              confirmation_hash=repeated["confirmation_hash"])
    assert saved == "saved"


def test_nothing_of_a_private_column_leaves_the_service(built, tmp_path):
    world, outcome = built
    private = next(iter(sorted(world.private)))
    package, column = next((p, c) for p in world.packages for c in p.payload.columns if c.resource.id == private)
    assert column.privacy != "public"
    source = next(q for q in outcome.questions if q.evidence)
    evidence = source.evidence[0].model_copy(update={"content_id": private, "content_hash": package.package_hash,
                                                     "quote": "PRIVATE_SENTINEL"})
    question = source.model_copy(update={"evidence": (evidence,), "dependencies": ()})
    _journal, service = run_dir(tmp_path, world, [question])
    data = service.page(0)
    assert data["question"]["columns"][0]["private"]
    assert "PRIVATE_SENTINEL" not in json.dumps(data) and "invented-line" not in json.dumps(data)


def test_the_months_come_from_the_tables_not_from_the_time_of_reading(built, tmp_path):
    world, outcome = built
    _journal, service = run_dir(tmp_path, world, outcome.questions)
    columns = {c.resource.id: (p.payload.table.name, c, None) for p in world.packages for c in p.payload.columns}
    wanted = next(i for i, (table, _c, _p) in columns.items() if table == "calls_2024_03")
    evidence = next(q for q in outcome.questions if q.evidence).evidence[0].model_copy(update={"content_id": wanted})
    question = next(q for q in outcome.questions if q.evidence).model_copy(update={"evidence": (evidence,)})
    assert [c["month"] for c in service._examples(question, columns)] == ["March 2024"]


def test_examples_of_floating_numbers_are_numbers_and_months_stand_together(built, tmp_path):
    world, outcome = built
    _journal, service = run_dir(tmp_path, world, outcome.questions)
    columns = service._columns()
    wanted = next(i for i, (table, c, _p) in columns.items() if table == "calls_2025_04" and c.resource.name == "wait_minutes")
    evidence = next(q for q in outcome.questions if q.evidence).evidence[0].model_copy(update={"content_id": wanted})
    question = next(q for q in outcome.questions if q.evidence).model_copy(update={"evidence": (evidence,)})
    values = service._examples(question, columns)[0]["values"]
    assert values and all(0 <= float(v) < 1000 for v in values), values
    lines = _together(["x is not there from 2024-01-01.", "Not decided.", "x is not there from 2024-02-01.",
                       "x is not there from 2024-03-01.", "Rows from 2024-01-01 have no date.",
                       "Rows from 2024-02-01 have no date."])
    assert lines == ["x is not there: 3 months, from January 2024 to March 2024.", "Not decided.",
                     "Rows have no date: January 2024, February 2024."]
    assert not [q.wording for q in outcome.questions if "float64" in q.wording]


def test_a_build_with_nothing_to_ask_is_not_a_dead_end(tmp_path, monkeypatch):
    journal = BuildJournal(build_run.file_of(tmp_path, SVC, "journal_file"))
    journal.replace_questions(())
    service = BuildReviewService(tmp_path, svc=SVC)
    assert service.overview()["screen"] == "none" and service.finish("admin") == "stale"  # no Build ran to its end
    build_run.file_of(tmp_path, SVC, "run_file").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_run, "finish", lambda root, svc, actor: "made")
    assert service.overview()["screen"] == "finish"
    assert service.finish("admin") == "saved"


def _scan_cells(reads=("18", "7"), size=100):
    return [{"file": "report.pdf", "page": 1, "table_id": "t", "column_id": "c", "row": str(n + 1), "read": read,
             "column": "Revenue", "review_page_size": size} for n, read in enumerate(reads)]


def _scan_run(tmp_path, world, cells):
    from autorag.engine.build_questions import _Builder, _scan_pages

    builder = _Builder(0)
    _scan_pages(builder, cells)
    journal, service = run_dir(tmp_path, world, builder.questions)
    build_run.file_of(tmp_path, SVC, "scan_file").write_text(json.dumps(cells), encoding="utf-8")
    return journal, service


def _ticked(item):
    """As the head tick does: every filled field is ticked."""
    cells = item["other"]["cells"]
    return {**{c["key"]: c["value"] for c in cells}, **{"mark:" + c["key"]: "ok" for c in cells if c["shown"]}}


def _save(service, item, fields, confirmed=False, digest=None):
    return service.answer("ada", item["id"], item["proposal_hash"], "save", fields, confirmed, digest, item["seen"])


def test_ticked_values_are_saved_and_a_changed_one_is_shown_old_and_new_first(built, tmp_path):
    world, _outcome = built
    journal, service = _scan_run(tmp_path, world, _scan_cells())
    item = service.page(0)["question"]
    q = item["id"]
    untouched = {c["key"]: c["value"] for c in item["other"]["cells"]}
    assert _save(service, item, untouched)[0] == "open" and journal.answers() == {}  # nothing ticked
    assert _save(service, item, _ticked(item))[0] == "saved"
    assert journal.answer_records()[q]["choice_id"] == "right"
    item = service.page(0)["question"]
    changed = {**_ticked(item), "cell:0": "13"}
    result, shown = _save(service, item, changed)
    assert result == "confirm" and [(c["read"], c["value"]) for c in shown["changes"]] == [("18", "13")]
    assert journal.answer_records()[q]["choice_id"] == "right"  # nothing changed before the second click
    assert _save(service, item, changed, True, shown["confirmation_hash"])[0] == "saved"
    again = service.page(0)["question"]  # the saved corrections stand in the fields, not the first reading
    assert [c["value"] for c in again["other"]["cells"]] == ["13", "7"]


def test_where_the_readings_differ_the_field_is_empty_and_nothing_passes_until_decided(built, tmp_path):
    world, _outcome = built
    cells = _scan_cells()
    cells[0].update(second_read="13", readings=["18", "13"], agree=False)
    journal, service = _scan_run(tmp_path, world, cells)
    item = service.page(0)["question"]
    first = item["other"]["cells"][0]
    assert (first["value"], first["readings"], first["look"]) == ("", ["18", "13"], True)
    q, h = item["id"], item["proposal_hash"]
    assert service.answer("ada", q, h, "right", {}, False, None, item["seen"])[0] == "invalid"
    result, found = _save(service, item, {**_ticked(item), "mark:cell:0": "ok"})
    assert (result, found["open"]) == ("open", 1)  # a tick on an empty field accepts nothing
    assert _save(service, item, {**_ticked(item), "pick:cell:0": "99"})[0] == "invalid"
    picked = {**_ticked(item), "pick:cell:0": "13"}
    result, shown = _save(service, item, picked)
    assert result == "confirm" and [(c["read"], c["value"]) for c in shown["changes"]] == [("18", "13")]
    assert _save(service, item, picked, True, shown["confirmation_hash"])[0] == "saved"
    assert json.loads(journal.answer_records()[q]["verbatim"])["scan"] == {"cell:0": "13", "cell:1": "7"}


def test_a_value_is_left_out_only_when_the_admin_says_so(built, tmp_path):
    world, _outcome = built
    journal, service = _scan_run(tmp_path, world, _scan_cells())
    item = service.page(0)["question"]
    refused = {**_ticked(item), "cell:0": "", "mark:cell:0": "no"}
    assert _save(service, item, refused)[0] == "open"  # an X alone leaves it open
    left = {**refused, "skip:cell:0": "yes"}
    result, shown = _save(service, item, left)
    assert result == "confirm" and shown["changes"][0]["value"] == ""
    assert _save(service, item, left, True, shown["confirmation_hash"])[0] == "saved"
    assert json.loads(journal.answer_records()[item["id"]]["verbatim"])["scan"] == {"cell:1": "7"}
    assert service.page(0)["question"]["other"]["cells"][0]["skipped"]


def test_a_second_window_cannot_overwrite_an_answer_it_did_not_show(built, tmp_path):
    world, _outcome = built
    journal, service = _scan_run(tmp_path, world, _scan_cells())
    first, second = service.page(0)["question"], service.page(0)["question"]
    q, h = first["id"], first["proposal_hash"]
    assert service.answer("ada", q, h, "dont_know", {}, False, None, second["seen"])[0] == "saved"
    assert _save(service, first, _ticked(first))[0] == "elsewhere"
    assert journal.answer_records()[q]["choice_id"] == "dont_know"


def test_a_document_read_again_refuses_the_page_that_showed_the_old_values(built, tmp_path):
    world, _outcome = built
    _journal, service = _scan_run(tmp_path, world, _scan_cells())
    old = service.page(0)["question"]
    journal, service = _scan_run(tmp_path, world, _scan_cells(("19", "7")))
    assert _save(service, old, _ticked(old))[0] == "stale"
    assert journal.answers() == {}


def test_two_hundred_values_are_two_review_pages_and_two_saves(built, tmp_path):
    world, _outcome = built
    reads = tuple(str(n) for n in range(200))
    journal, service = _scan_run(tmp_path, world, _scan_cells(reads))
    for at in (0, 1):
        item = service.page(at)["question"]
        assert len(item["other"]["cells"]) == 100
        assert _save(service, item, _ticked(item))[0] == "saved"
    assert len(journal.answers()) == 2


def test_after_a_changed_document_only_changed_and_new_numbers_are_asked(built, tmp_path):
    from autorag.engine import scan_answers
    from autorag.engine.build_contract import Question
    from autorag.engine.build_questions import _Builder, _scan_pages

    world, _outcome = built
    cells = _scan_cells(("18", "7", "25"))
    for n, cell in enumerate(cells):
        cell["crops"] = ["picture {}".format(n)]
    journal, service = _scan_run(tmp_path, world, cells)
    item = service.page(0)["question"]
    fields = {**_ticked(item), "cell:2": "26"}
    result, shown = _save(service, item, fields)
    assert _save(service, item, fields, True, shown["confirmation_hash"])[0] == "saved"
    old_questions = [Question.model_validate_json(p) for p, _s in journal.questions()]

    def asked(found):
        builder = _Builder(0)
        _scan_pages(builder, found)
        return builder.questions

    same = scan_answers.carry(cells, old_questions, journal.answer_records(), cells)
    assert [q.id for q in asked(same)] == [q.id for q in old_questions]  # nothing changed: the answer stays
    # row 2 shows another picture with the same reading, and a fourth value is new
    again = [dict(c) for c in cells] + [{**cells[0], "row": "4", "read": "31", "crops": ["picture 3"]}]
    again[1]["crops"] = ["another picture"]
    found = scan_answers.carry(cells, old_questions, journal.answer_records(), again)
    assert [(c["row"], c.get("held")) for c in found] == [("1", "18"), ("2", None), ("3", "26"), ("4", None)]
    question, = asked(found)
    assert [v.value[2] for v in question.choices[0].effect.values] == ["2", "4"]
    assert "2 values" in question.wording
    third = scan_answers.carry(found, asked(found), {}, again)  # what was held once stays held
    assert [c.get("held") for c in third] == ["18", None, "26", None]


def test_a_kept_value_is_shown_and_can_be_changed(built, tmp_path):
    from autorag.ui import build_review_view

    world, _outcome = built
    cells = _scan_cells(("18", "7"))
    cells[0]["held"] = "18"
    _journal, service = _scan_run(tmp_path, world, cells)
    data = service.page(0)
    assert [c["row"] for c in data["kept"]] == ["1"] and len(data["question"]["other"]["cells"]) == 1
    html = build_review_view.page(data, lambda key, **values: "{} {}".format(key, values), "t")
    assert 'action="/admin/build-review/kept"' in html and 'name="value" type="text" value="18"' in html
    assert service.change_kept("t", "c", "1", "17", "13") == "elsewhere"  # another window changed it meanwhile
    assert service.change_kept("t", "c", "2", "7", "13") == "stale"  # not a kept value
    assert service.change_kept("t", "c", "1", "18", "13") == "saved"
    assert [c.get("held") for c in build_run.load_scans(tmp_path, SVC)] == ["13", None]


def test_a_column_left_out_for_mixed_kinds_is_said_on_the_page(built, tmp_path):
    from autorag.ui import build_review_view

    world, _outcome = built
    cells = _scan_cells() + [{"mixed": True, "file": "report.pdf", "table": "report", "column": "Calls"}]
    _journal, service = _scan_run(tmp_path, world, cells)
    data = service.page(0)
    assert [c["column"] for c in data["mixed"]] == ["Calls"] and len(data["question"]["other"]["cells"]) == 2
    html = build_review_view.page(data, lambda key, **values: "{} {}".format(key, values), "t")
    assert "BUILD-REVIEW-SCAN-MIXED {'column': 'Calls', 'table': 'report'}" in html.replace("&#x27;", "'")


def test_a_proposed_value_is_filled_and_stored_and_shown_where_it_is_not_the_first_reading(built, tmp_path):
    world, _outcome = built
    cells = _scan_cells(("13", "7"))
    cells[0].update(readings=["13", "18"], agree=False, proposal="18", why="readings_differ")
    journal, service = _scan_run(tmp_path, world, cells)
    item = service.page(0)["question"]
    first = item["other"]["cells"][0]
    assert (first["value"], first["shown"], first["proposed"], first["look"]) == ("18", "18", True, False)
    # "all right" without fields would store the first reading: refused
    assert service.answer("ada", item["id"], item["proposal_hash"], "right", {}, False, None, item["seen"])[0] == "invalid"
    result, shown = _save(service, item, _ticked(item))
    assert result == "confirm" and [(c["read"], c["value"]) for c in shown["changes"]] == [("13", "18")]
    assert _save(service, item, _ticked(item), True, shown["confirmation_hash"])[0] == "saved"
    assert json.loads(journal.answer_records()[item["id"]]["verbatim"])["scan"] == {"cell:0": "18", "cell:1": "7"}
