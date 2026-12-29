"""The answers of a scripted admin become the execution map: the same table as the hand-written approved map gives."""
from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from contextlib import closing

import pytest

from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import DecideError, decide, map_hash, verify
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_questions import count_clicks
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import materialize
from autorag.tests import topic_calls as tc
from autorag.tests.topic_support import copy_sqlite
from scripts.coredata import step2_scripted as scripted

WHEN = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def answer(question, choice: str, words: str = "") -> Answer:
    words = words or choice
    return Answer(id=f"a:{question.id}", question_id=question.id, proposal_hash=question.proposal_hash, actor_id="admin",
                  time=WHEN, choice_id=choice, verbatim=words, confirmed_patch_hash=sha256_hex(words), decision_ids=())


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return scripted.truth.World(tmp_path_factory.mktemp("world"))


@pytest.fixture(scope="module")
def built(world, tmp_path_factory):
    folder = tmp_path_factory.mktemp("build")
    _report, outcome = scripted.run(world, folder, "good", scripted.GoodModel())
    ids: dict = {}
    for table_id, where in world.where.items():
        ids[where] = (table_id, {name: i for i, (owner, name) in world.column_name.items() if owner == table_id})
    copy = folder / "copy.sqlite"
    found = copy_sqlite(world.files, copy, private=frozenset({tc.PRIVATE}), ids=ids)
    return outcome, found, copy


def answers_of(world, outcome, **changed):
    admin = scripted.ScriptedAdmin(world)
    return {q.id: answer(q, changed.get(q.id, admin.answer(q))) for q in outcome.questions}


def table(copy, approved, folder, name):
    target = folder / f"{name}.sqlite"
    shutil.copyfile(copy, target)
    result = materialize(target, approved)
    report = reconcile(target, approved)
    assert report.ok, report.failures
    with closing(sqlite3.connect(target)) as db:
        scales = {n: s for n, s in db.execute("SELECT name,scale FROM topic_columns")}
        cursor = db.execute(f'SELECT * FROM "{result.table}"')
        names = [d[0] for d in cursor.description]
        rows = {}
        for row in cursor:
            values = {n: (v / 10 ** scales[n] if v is not None and scales.get(n) else v) for n, v in zip(names, row)}
            rows[(values["source_table"], values["source_row"])] = values
    return result, rows


def sources(approved) -> dict[str, frozenset]:
    """column name -> the source columns it is read from."""
    group = approved.map.group
    found = {c.name: frozenset(m.source_column_id for m in group.mappings if m.canonical_column_id == c.id)
             for c in group.columns}
    for rule in approved.lookups:
        for place, column in enumerate(rule.columns):
            found[column.name] = frozenset(t.value_column_ids[place] for t in rule.targets)
    return found


def differences(world, built, tmp_path, approved) -> list[str]:
    outcome, found, copy = built
    hand = tc.approved(found)
    hand_result, hand_rows = table(copy, hand, tmp_path, "hand")
    app_result, app_rows = table(copy, approved, tmp_path, "app")
    out = []
    app_by_sources = {value: name for name, value in sources(approved).items()}
    pairs = {}
    for name, value in sources(hand).items():
        if value not in app_by_sources:
            out.append(f"column {name}: not the same source columns")
        else:
            pairs[name] = app_by_sources[value]
    if hand_rows.keys() != app_rows.keys():
        out.append(f"rows: {len(hand_rows.keys() - app_rows.keys())} only by hand, "
                   f"{len(app_rows.keys() - hand_rows.keys())} only by the app")
    for name, other in pairs.items():
        wrong = [(k, hand_rows[k][name], app_rows[k][other]) for k in hand_rows.keys() & app_rows.keys()
                 if hand_rows[k][name] != app_rows[k][other]]
        if wrong:
            out.append(f"column {name}/{other}: {len(wrong)} values differ, e.g. {wrong[0][1:]}")

    def usable(result, approved_, name):
        ids = {c.name: c.id for c in approved_.map.group.columns}
        ids.update({c.name: c.id for r in approved_.lookups for c in r.columns})
        return result.readiness.usable(ids[name])

    for name, other in pairs.items():
        a, b = usable(hand_result, hand, name), usable(app_result, approved, other)
        if a != b:
            out.append(f"periods of {name}/{other}: by hand {a}, by the app {b}")
    return out


def test_the_answers_give_the_hand_written_map(world, built, tmp_path):
    outcome, _found, _copy = built
    answers = answers_of(world, outcome)
    assert count_clicks(outcome.questions, {k: a.choice_id for k, a in answers.items()}) <= 25
    approved = decide(outcome, answers, world.packages, world, actor="admin", at=WHEN)
    verify(approved, world.packages)
    assert approved.map.hash == map_hash(approved.map)
    assert differences(world, built, tmp_path, approved) == []


def test_an_answer_for_an_older_question_is_refused(world, built):
    outcome = built[0]
    answers = answers_of(world, outcome)
    key = next(iter(answers))
    answers[key] = answers[key].model_copy(update={"proposal_hash": "0" * 64})
    with pytest.raises(DecideError):
        decide(outcome, answers, world.packages, world, actor="admin", at=WHEN)


@pytest.mark.parametrize("kind,column", [("unit", "wait_seconds"), ("codes", "priority_code"), ("coverage", None)])
def test_what_is_not_known_stays_out(world, built, tmp_path, kind, column):
    outcome, _found, copy = built
    question = next(q for q in outcome.questions if q.kind == kind and (
        column is None and "through" in {c.id for c in q.choices} or column and (
            kind == "unit" or column in q.wording)))
    answers = answers_of(world, outcome, **{question.id: "dont_know"})
    approved = decide(outcome, answers, world.packages, world, actor="admin", at=WHEN)
    target = tmp_path / "t.sqlite"
    shutil.copyfile(copy, target)
    ready = materialize(target, approved).readiness
    names = {c.name: c.id for c in approved.map.group.columns}
    if column is None:
        held, month = names["call_date"], (dt.date(2025, 12, 1), dt.date(2025, 12, 2))
    else:
        month = (dt.date(2025, 4, 1), dt.date(2025, 4, 2))
        held = names[column]
    assert not any(a <= month[0] < b for a, b in ready.usable(held))


def test_the_copy_gives_the_same_facts_as_the_source_files(world, built):
    facts = CopyFacts(built[2], world.private)
    month = sorted(world.month_tables(), key=world.month_tables().get)[4]  # May: corrections
    ids = {name: i for i, (table, name) in world.column_name.items() if table == month}
    assert facts.value_counts(month, ids["priority_code"], 12) == world.value_counts(month, ids["priority_code"], 12)
    assert facts.date_range(month, ids["call_date"]) == world.date_range(month, ids["call_date"])
    ignore = (ids["delivery_id"],)
    assert facts.repeats(month, ids["call_id"], ignore) == world.repeats(month, ids["call_id"], ignore)
    assert facts.value_counts(month, ids[tc.PRIVATE], 12) is None


def test_a_column_left_open_keeps_the_counts_right_and_stays_unavailable(world, built, tmp_path):
    """A column the admin takes out of the clear list holds no value in the table; the counts still agree."""
    outcome, _found, copy = built
    answers = answers_of(world, outcome)
    question = next(q for q in outcome.questions
                    if any(v.kind == "string_list" and v.value[1] == "talk_seconds"
                           for c in q.choices if c.id == "yes" for v in c.effect.values))
    entries = [v.value for c in question.choices if c.id == "yes" for v in c.effect.values]
    kept = tuple(i for entry in entries if entry[1] != "hold_seconds" for i in entry[2:])
    answers[question.id] = answers[question.id].model_copy(update={"selected_ids": kept})
    approved = decide(outcome, answers, world.packages, world, actor="admin", at=WHEN)
    result, rows = table(copy, approved, tmp_path, "open")  # asserts that the counts agree
    held = next(c for c in approved.map.group.columns if c.name == "hold_seconds")
    assert not result.readiness.usable(held.id)
    assert all(row["hold_seconds"] is None for row in rows.values())
