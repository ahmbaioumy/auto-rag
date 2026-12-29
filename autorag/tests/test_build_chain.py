"""Rendering, instructions, READ -> CONNECT -> ASK with scripted models: coverage, secrets, stop and go on, settings."""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from autorag.engine.build_connect import text_pairs
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_prompts import KINDS, Instructions, schema, settings
from autorag.engine.build_questions import count_clicks, make_questions, question_states
from autorag.engine.build_read import Statement, Work, read_text
from autorag.engine.build_runner import ModelFailure, Stats, build_chain
from autorag.engine.package_render import table_slices, text_slices
from autorag.engine.source_package import Profile, Scalar, package_hash
from autorag.tests.test_source_package_contract import _package, _text_package, _type
from scripts.coredata import step2_scripted as scripted
from scripts.coredata import step2_world

SECRET = "tag-SECRET-7731"


def tokens(text):
    return range((len(text) + 2) // 3)


def work(tmp_path, model, name="run", **overrides):
    return Work(run_id=name, journal=BuildJournal(tmp_path / f"{name}.sqlite"), model=model, instructions=Instructions(),
                settings=settings(overrides), tokenizer=tokens, stats=Stats())


def with_secret():
    profile = Profile(column_id="table-col-0", scope_hash="a" * 64, method="sample", examined_rows=2, population_rows=None,
                      truncated=True, null_count=None, distinct_count=2, minimum=None, maximum=None,
                      examples=(Scalar(type=_type(), lexical="12"),), limitations=())
    package = _package(count=3, profiles=(profile,))
    columns = list(package.payload.columns)
    columns[1] = columns[1].model_copy(update={"privacy": "private", "comment": SECRET})
    columns[2] = columns[2].model_copy(update={"privacy": "unclassified", "comment": "please confirm " + SECRET})
    package = package.model_copy(update={"payload": package.payload.model_copy(update={"columns": tuple(columns)})})
    return package.model_copy(update={"package_hash": package_hash(package)})


class Listening(scripted.GoodModel):
    def __init__(self):
        self.seen = []

    def complete(self, instruction, evidence, schema, limits):
        self.seen.append(instruction + evidence + json.dumps(schema))
        return super().complete(instruction, evidence, schema, limits)


def test_a_planted_secret_reaches_no_instruction_no_log_and_no_error(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    model = Listening()
    outcome = build_chain(work(tmp_path, model), (with_secret(),))
    assert model.seen and not any(SECRET in text for text in model.seen)
    assert SECRET not in caplog.text and SECRET not in "".join(c.model_dump_json() for c in outcome.claims)
    assert SECRET not in "".join(q.model_dump_json() for q in outcome.questions)


def test_every_column_appears_exactly_once_also_with_2105_columns():
    package = _package(2105)
    slices = table_slices(package, settings(), tokens)
    seen = [(part.subjects[i.subject], i.field) for part in slices[:-1] for i in part.items]
    assert len(seen) == len(set(seen)) == 2105 * 2
    assert all(len(part.items) <= 8 and len(tokens(part.text)) <= 4096 for part in slices)


def test_every_span_is_covered_exactly_once():
    words = ("alpha " * 700, "beta", "gamma " * 90)
    package = _text_package(words)
    pieces = [p for part in text_slices(package, settings(), tokens) for p in part.pieces.values()]
    assert len(pieces) > 3
    for span in package.payload.spans:
        ranges = sorted((start, end) for span_id, start, end in pieces if span_id == span.id)
        assert ranges[0][0] == span.start and ranges[-1][1] == span.end
        assert all(a[1] == b[0] for a, b in zip(ranges, ranges[1:]))


def test_settings_change_the_slices_between_two_runs(tmp_path):
    package = _package(12)
    wide = build_chain(work(tmp_path, scripted.GoodModel()), (package,))
    again = work(tmp_path, scripted.GoodModel(), read_columns=2)
    narrow = build_chain(again, (package,))
    assert len(narrow.claims) == len(wide.claims) and again.stats.calls == 7
    with pytest.raises(ValueError):
        settings({"invented": 1})


def test_instructions_can_be_changed_and_reset(tmp_path):
    store = Instructions(tmp_path / "own.json")
    start = {kind: store.get(kind) for kind in KINDS}
    store.set("read_table", "Say it shortly.")
    assert store.get("read_table") == "Say it shortly." and "Say it shortly." in store.system("read_table")
    store.reset("read_table")
    assert {kind: store.get(kind) for kind in KINDS} == start
    with pytest.raises(ValueError):
        store.set("checks", "switch off")


class Depot(scripted.GoodModel):
    """A document of a depot, nothing to do with calls."""

    def complete(self, instruction, evidence, schema_, limits):
        items = schema_["$defs"]["TextItem"]["properties"]["item"]["enum"]
        ref = schema_["$defs"]["EvidenceQuote"]["properties"]["ref"]["enum"][0]
        claim = {"value": "delay in minutes", "evidence": [{"ref": ref, "quote": "recorded in minutes"}], "unknown_reason": None}
        period = {"value": None, "evidence": [], "unknown_reason": "not said"}
        return json.dumps({"version": "1.0", "slice": schema_["properties"]["slice"]["enum"][0], "remaining": [],
                           "items": [{"item": i, "statements": [{"kind": "unit", "claim": claim, "effective_period": period}]}
                                     for i in items]})


def test_a_passage_gives_a_located_statement(tmp_path):
    run = work(tmp_path, Depot())
    run.journal.create_run("run", "a" * 64)
    claims, statements = read_text(run, _text_package(("Loading delay is recorded in minutes.",)))
    assert claims[0].validation == "supported" and statements[0].text == "delay in minutes"


class UnknownInWords(Depot):
    """What a small model really writes where nothing says when a statement holds."""

    def complete(self, instruction, evidence, schema_, limits):
        reply = json.loads(super().complete(instruction, evidence, schema_, limits))
        for item in reply["items"]:
            for statement in item["statements"]:
                statement["effective_period"] = {"value": "unknown", "evidence": [], "unknown_reason": "no period mentioned"}
        return json.dumps(reply)


def test_unknown_written_as_a_word_does_not_lose_the_reply(tmp_path):
    run = work(tmp_path, UnknownInWords())
    run.journal.create_run("run", "a" * 64)
    _claims, statements = read_text(run, _text_package(("Loading delay is recorded in minutes.",)))
    assert statements[0].text == "delay in minutes" and statements[0].period is None
    assert "recorded in minutes" in statements[0].passage


def test_a_layout_note_of_the_reader_does_not_unverify_an_exact_quote(tmp_path):
    for reason, expected in (("markdown_full_heading_path_not_returned_by_reader", "supported"),
                             ("pdf_page_has_no_readable_text", "pending")):
        package = _text_package(("Loading delay is recorded in minutes.",))
        payload = package.payload.model_copy(update={"extraction_limitations": (reason,)})
        package = package.model_copy(update={"payload": payload})
        package = package.model_copy(update={"package_hash": package_hash(package)})
        run = work(tmp_path, Depot(), name=expected)
        run.journal.create_run(expected, "a" * 64)
        claims, _statements = read_text(run, package)
        assert claims[0].validation == expected


def test_a_statement_is_compared_only_where_it_can_contradict_a_reading():
    column = lambda i, name: SimpleNamespace(id=i, private=False, names=(name,),
                                             members={"t": SimpleNamespace(resource=SimpleNamespace(id=i))})
    group = SimpleNamespace(canonicals=(column("a", "f1"), column("b", "nights"), column("c", "ward")))
    claims = {"a": {"meaning": "school identifier"}, "b": {"meaning": "length in nights", "unit": "night"}, "c": {}}
    said = lambda kind, text, period=None: Statement(text, "d", kind, text, period, "supported")
    pairs = text_pairs([said("definition", "f1 is the pupil number, nights is the length of the stay"),
                        said("unit", "A stay is counted in nights"), said("definition", "ward is the station"),
                        said("definition", "In f1, A = acute"), said("unit", "nights are entered in hours", "from May 2025")],
                       group, claims)
    assert [(p[1].id, p[2], p[3]) for p in pairs] == [("a", "meaning", "school identifier")]


@pytest.fixture(scope="module")
def months(tmp_path_factory):
    return step2_world.World(tmp_path_factory.mktemp("world"), 100, months=None)


def test_good_model_on_24_months(tmp_path, months):
    report, outcome = scripted.run(months, tmp_path, "good", scripted.GoodModel())
    assert report["right"] == report["columns"] and report["wrong"] == 0 and report["wrong_executable"] == 0
    assert 18 <= report["clicks"] <= 22
    assert all(q.state == "open" and q.choices[-1].id == "dont_know" and q.choices[-2].id == "other" for q in outcome.questions)
    # "I don't know" about the shared meaning of the renamed column holds back only what depends on it
    admin = scripted.ScriptedAdmin(months)
    answers = {q.id: admin.answer(q) for q in outcome.questions}
    family = next(q for q in outcome.questions if "differently named" in q.wording)
    states = question_states(outcome.questions, {**answers, family.id: "dont_know"})
    waiting = {q.kind for q in outcome.questions if states[q.id] == "waiting"}
    assert states[family.id] == "deferred" and waiting == {"unit", "coverage"}
    assert count_clicks(outcome.questions, {**answers, outcome.questions[0].id: "separate"}) == 1


@pytest.mark.parametrize("model", [scripted.MistakenModel, scripted.HostileModel])
def test_bad_models_make_no_wrong_executable_mapping(tmp_path, months, model):
    report, _outcome = scripted.run(months, tmp_path, "bad", model())
    assert report["wrong_executable"] == 0 and report["wrong"] == 0 and report["clicks"] <= 25


def test_stop_after_every_few_units_and_go_on(tmp_path):
    packages = tuple(step2_world.World(tmp_path / "w", 100, months=("2024-12", "2025-01", "2025-02")).packages)
    whole_model = Listening()
    whole = build_chain(work(tmp_path, whole_model, "whole"), packages)
    total = 0
    for _round in range(200):
        model = Listening()
        run = work(tmp_path, model, "parts")
        run.stopped = lambda model=model: len(model.seen) >= 3
        try:
            resumed = build_chain(run, packages)
        except ModelFailure as failure:
            assert failure.reason == "cancelled"
            total += len(model.seen)
            assert "running" not in {state for _u, _k, state, _e in run.journal.unit_states("parts")}
            continue
        total += len(model.seen)
        break
    else:
        pytest.fail("never finished")
    assert [q.proposal_hash for q in resumed.questions] == [q.proposal_hash for q in whole.questions]
    assert len(resumed.claims) == len(whole.claims)
    assert total <= len(whole_model.seen) * 3 // 2 + 3  # finished units are not asked again


def test_a_comparison_has_one_place_per_column_and_a_non_match_carries_no_conversion():
    call = {"slice": "S1", "items": ("I1", "I2"), "evidence": ("E1",), "detail": {"I1": ("C1", ("K1", "K2")), "I2": ("C2", ("K1",))}}
    made = schema("connect_columns", call)["properties"]
    places = made["items"]["prefixItems"]
    assert [p["anyOf"][0]["properties"]["item"]["enum"] for p in places] == [["I1"], ["I2"]]
    assert made["remaining"]["maxItems"] == 0
    same, other = (option["properties"] for option in places[0]["anyOf"])
    assert same["target"]["enum"] == ["K1", "K2"] and other["target"] == {"type": "null"}
    assert other["transform"]["properties"]["value"] == {"type": "null"}


class Silent(scripted.GoodModel):
    """Reads well and fails every comparison."""

    def complete(self, instruction, evidence, schema_, limits):
        if schema_["title"] == "ColumnReply":
            return "no"
        return super().complete(instruction, evidence, schema_, limits)


def test_without_a_comparison_each_possible_new_name_is_asked_alone(tmp_path):
    world = step2_world.World(tmp_path / "w", 100, months=("2024-01", "2025-02", "2025-04"))
    outcome = build_chain(work(tmp_path, Silent()), world.packages, world)
    asked = [q for q in outcome.questions if "differently named" in q.wording]
    new_names = ("hold_before_answer_s", "post_call_work_seconds")
    assert asked and all(sum(name in q.wording for name in new_names) <= 1 for q in asked)


class ApartOnUnit(scripted.GoodModel):
    """What the real 8B model did: minutes are "different" from seconds, and a scale of "0" elsewhere."""

    def column_item(self, p, lines):
        item = super().column_item(p, lines)
        name = lines[item["source"]][1]
        if name == "wait_minutes":
            item.update(relation="different", target=None)
            item["transform"] = scripted.assertion(None, "E1")
        elif name == "talk_seconds":
            item["transform"]["value"]["scale"] = "0"
        return item


def test_minutes_called_different_are_still_asked_as_a_unit(tmp_path, months):
    report, outcome = scripted.run(months, tmp_path, "apart", ApartOnUnit())
    unit = next(q for q in outcome.questions if q.kind == "unit")
    family = next(q for q in outcome.questions if "differently named" in q.wording and "wait_minutes" in q.wording)
    assert unit.choices[0].effect.values[0].value == "60" and unit.dependencies[0].id == family.id
    assert report["right"] == report["columns"] and report["failed_units"] == 0 and report["wrong_executable"] == 0


def test_values_that_jump_by_an_unknown_factor_are_asked(tmp_path):
    two = step2_world.World(tmp_path / "world", months=("2024-01", "2024-02"))
    later = next(i for i, month in two.month_tables().items() if month == "2024-02")
    database, table = two.where[later]
    with closing(sqlite3.connect(two.files[database])) as db, db:
        db.execute(f'UPDATE "{table}" SET hold_seconds = hold_seconds * 7')
    outcome = build_chain(work(tmp_path, scripted.GoodModel()), two.packages, two,
                          read_scope=frozenset(two.month_tables()))
    asked = [q for q in outcome.questions if "looks different" in q.wording]
    assert len(asked) == 1 and "hold_seconds" in asked[0].wording and "another size" in asked[0].wording


def test_a_long_list_of_clear_matches_is_grouped_by_kind(tmp_path, months):
    outcome = build_chain(work(tmp_path, scripted.GoodModel(), clear_list_group_from=2), months.packages, months)
    clear = next(q for q in outcome.questions if q.wording.startswith("Do all the entries"))
    assert "- numbers, in every one (" in clear.wording and "- texts and yes/no, " in clear.wording


def test_the_read_units_ask_the_conversion_when_the_values_alone_do_not_show_it(tmp_path, months, monkeypatch):
    """With the real model the typical waiting times drifted just past the tolerance of the value check."""
    from autorag.engine import build_connect
    from autorag.engine.group_candidates import UnitJumpFlag
    monkeypatch.setattr(build_connect, "detect_unit_jump",
                        lambda *_: UnitJumpFlag(True, False, None, None, None, None, 0, 0, "no_configured_factor_near_ratio"))
    _report, outcome = scripted.run(months, tmp_path, "units", ApartOnUnit())
    units = [q for q in outcome.questions if q.kind == "unit" and "wait_minutes" in q.wording]
    assert len(units) == 1 and units[0].choices[0].effect.values[0].value == "60"
