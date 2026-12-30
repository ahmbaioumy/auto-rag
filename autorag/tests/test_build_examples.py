"""The example questions of the confirmed layer: the app's own Build and engine on invented databases."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from autorag.engine import build_examples, confirm_way, language, plan_way
from autorag.engine import generated_measures as gm
from autorag.engine.config import get_message
from autorag.tests.test_confirm_way import _make

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "catalog"))


def _clinic(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE nurses (nurse_id INTEGER PRIMARY KEY, nurse_name TEXT NOT NULL, ward TEXT NOT NULL)")
        db.execute("CREATE TABLE rounds (round_id INTEGER PRIMARY KEY, nurse_id INTEGER NOT NULL REFERENCES nurses, "
                   "shift TEXT NOT NULL, held DATE NOT NULL, minutes INTEGER NOT NULL)")
        db.executemany("INSERT INTO nurses VALUES (?,?,?)",
                       [(i + 1, f"Helper {i:02d}", ("North", "South", "East")[i % 3]) for i in range(24)])
        db.executemany("INSERT INTO rounds VALUES (?,?,?,?,?)", [
            (i + 1, i % 20 + 1, ("Early", "Late")[i % 2], f"{2020 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}",
             i % 40 + 5) for i in range(400)])
        db.commit()


def _fleet(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE vans (van_id INTEGER PRIMARY KEY, fuel TEXT NOT NULL, seats INTEGER NOT NULL)")
        db.executemany("INSERT INTO vans VALUES (?,?,?)",
                       [(i + 1, ("Diesel", "Petrol", "Electric", "Hybrid")[i % 4], i % 7 + 2) for i in range(90)])
        db.commit()


@pytest.fixture(scope="module", params=[_make, _clinic, _fleet], ids=["repairs", "clinic", "fleet"])
def made(request, tmp_path_factory):
    import world as cat_world

    path = tmp_path_factory.mktemp("examples") / "data.sqlite"
    request.param(path)
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    engine = world.engine(auth)
    yield path, engine, cat_world.USER
    world.close()


def _built(engine, user):
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue, engine._tls.ask_members = catalogue, None  # noqa: SLF001
    entries = way.way._listing(catalogue, user)  # noqa: SLF001
    members = engine._ask_back._members(user)  # noqa: SLF001
    periods = way._periods_of(catalogue, entries, user)  # noqa: SLF001
    return (confirm_way.Layer(catalogue, entries, "", members, members),
            way.examples(catalogue, entries, members, periods, user))


def _independent(path: Path, sql: str) -> list[float]:
    """The statement run by the database itself, on the raw rows: the figures it gives."""
    with closing(sqlite3.connect(path)) as db:
        db.create_function("YEAR", 1, lambda d: int(str(d)[:4]))
        db.create_function("MONTH", 1, lambda d: int(str(d)[5:7]))
        return [float(row[-1]) for one in sql.split(" UNION ALL ") for row in db.execute(one).fetchall()
                if isinstance(row[-1], (int, float))]


def test_every_kind_of_example_is_calculated_as_the_database_calculates_it(made):
    path, engine, user = made
    way = engine._confirm_way  # noqa: SLF001
    layer, found = _built(engine, user)
    assert found and len({e.pattern for e in found}) >= 6, [e.pattern for e in found]
    checked = set()
    for example in found:
        # a share is a part of one there; a top statement names the thing and not its figure
        if example.pattern in checked or example.pattern == "share" or "_top" in example.pattern:
            continue
        read = way._read(layer, example.sql)  # noqa: SLF001
        assert read[0] == "plan", (example.sql, read)
        kind, statements = read[1], read[2]
        reading = confirm_way.Reading(statements[0][0], tuple(statements[0][1]), "", (), kind,
                                      tuple((form, tuple(joins)) for form, joins in statements)
                                      if len(statements) > 1 else ())
        engine._tls.catalogue = None  # noqa: SLF001
        out, rows = way.figures(reading, user)
        if out.message_id:
            continue  # the app says why it gives no figure: no number, so nothing can be wrong
        checked.add(example.pattern)
        ours = sorted(float(value) for _labels, value in rows)
        assert ours == pytest.approx(sorted(_independent(path, example.sql))), (example.pattern, example.sql)
    assert len(checked) >= 5, checked


def test_the_same_layer_gives_the_same_examples_and_the_limit_holds(made):
    _path, engine, user = made
    _layer, first = _built(engine, user)
    engine._confirm_way._examples.clear()  # noqa: SLF001
    assert _built(engine, user)[1] == first
    engine._confirm_way._examples.clear()  # noqa: SLF001
    layer = _built(engine, user)[0]
    few, _left = build_examples.build(layer, {}, {"rows": "{thing}?"}, language.load().months, lambda _sql: True,
                                      maximum=1, seconds=30)
    assert len(few) == 1


def test_nothing_a_person_may_not_see_stands_in_an_example(made, monkeypatch):
    _path, engine, user = made
    way = engine._confirm_way  # noqa: SLF001
    layer, found = _built(engine, user)
    closed = next((i for e in found for i in e.columns if layer.shown[i]["group"]), "")
    if not closed:
        pytest.skip("the app's Build offers no grouping on this layer; proven on the other two")
    table, column = closed.rsplit(".", 1)
    real = engine._gate.check  # noqa: SLF001

    def check(principal, paths):
        if any(p.endswith(f"/{column}") and table.replace(".", "/") in p for p in paths):
            return SimpleNamespace(allowed=False)
        return real(principal, paths)

    monkeypatch.setattr(engine._gate, "check", check)  # noqa: SLF001
    way._examples.clear()  # noqa: SLF001
    after = _built(engine, user)[1]
    monkeypatch.undo()
    way._examples.clear()  # noqa: SLF001
    assert after and all(closed not in e.columns and f'"{column}"' not in e.sql for e in after), column


def test_an_example_adds_up_only_what_the_layer_allows(made):
    _path, engine, user = made
    layer, found = _built(engine, user)
    for example in (e for e in found if e.pattern in ("sum", "average", "smallest", "largest")):
        operation = {"sum": gm.OP_SUM, "average": gm.OP_AVG, "smallest": gm.OP_MIN, "largest": gm.OP_MAX}
        assert operation[example.pattern] in layer.shown[example.columns[0]]["operations"], example


def test_the_nearest_examples_are_few_and_none_is_far(made):
    _path, engine, user = made
    layer, found = _built(engine, user)
    table = next(iter(layer.tables))
    asked = confirm_way.Layer(layer.catalogue, layer.entries, f"average and total for {layer.title(table)}", (), ())
    stems = lambda text: {confirm_way.stem(w) for w in re.findall(r"[^\W_]+", text)}  # noqa: E731
    near = build_examples.retrieve(asked, found, stems, 4)
    assert 1 <= len(near) <= 4 and len({e.pattern for e in near}) == len(near), near
    assert near == build_examples.retrieve(asked, found, stems, 4)
    far = confirm_way.Layer(layer.catalogue, layer.entries, "zzz qqq", (), ())
    assert build_examples.retrieve(far, found, stems, 4) == ()


def test_with_the_examples_on_an_assumption_still_waits_for_a_click(made, monkeypatch):
    """An example never lets a meaning nobody confirmed pass as said: the same buttons with and without."""
    _path, engine, user = made
    way = engine._confirm_way  # noqa: SLF001
    layer, found = _built(engine, user)
    example = next((e for e in found if e.pattern == "rows_value"), None)
    if example is None:
        pytest.skip("the app's Build offers no stored values on this layer; proven on the other two")
    question = f"How many {layer.title(example.tables[0])} are there?"
    seen: dict[str, list] = {}

    class Model:
        def __init__(self) -> None:
            self.systems: list = []

        def count_tokens(self, text):
            return len(text) // 4 + 1

        def plan_form(self, user_text, _principal, **more):
            self.systems.append((user_text, more))
            return {"reply": example.sql}

    for mode in ("off", "on"):
        monkeypatch.setattr(way, "_on", lambda _choice, mode=mode: mode == "on")
        model = Model()
        out = way.answer(question, user, mode, model)
        seen[mode] = [c.label for c in out.choices]
        text, settings = model.systems[0]
        assert ("EXAMPLES from these tables" in text) == (mode == "on"), text
        assert bool(settings.get("grammar")) == (mode == "on")
    assert seen["off"] == seen["on"] and get_message("CONFIRM-NONE") in seen["on"], seen


class _Wide:
    """A layer of many tables, without a database: only what the builder reads."""

    def __init__(self, count: int) -> None:
        self.tables = {f"t{i:03d}": {} for i in range(count)}
        self.shown = {t: {"operations": ("rows",), "kind": gm.TABLE, "table": t} for t in self.tables}
        self.raw: dict = {}
        self.links: list = []

    def one(self, table):
        return table


def test_an_empty_a_tiny_and_a_very_wide_layer():
    forms = {"rows": "{thing}?"}
    months = language.load().months
    assert build_examples.build(_Wide(0), {}, forms, months, lambda _s: True, maximum=10, seconds=5)[0] == ()
    assert len(build_examples.build(_Wide(1), {}, forms, months, lambda _s: True, maximum=10, seconds=5)[0]) == 1
    wide = build_examples.build(_Wide(200), {}, forms, months, lambda _s: True, maximum=50, seconds=5)[0]
    assert len(wide) == 50
    ticks = iter(range(10 ** 6))
    late, left = build_examples.build(_Wide(200), {}, forms, months, lambda _s: True, maximum=500, seconds=3,
                                      now=lambda: next(ticks))
    assert len(late) < 10 and left["no_time"]


def test_the_grammar_holds_only_the_given_names():
    text = build_examples.grammar(["jobs", "Order Lines"], ["state"], ("CLARIFY",))
    assert 'table ::= "\\"Order Lines\\"" | "\\"jobs\\"" | "jobs"' in text
    assert 'column ::= "\\"state\\"" | "state"' in text
    rules = [line.split(" ::= ")[0] for line in text.splitlines() if line]
    assert all(re.fullmatch(r"[a-z-]+", rule) for rule in rules)  # llama.cpp takes no other rule name


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def test_no_question_of_a_measured_set_stands_in_the_forms_the_code_or_the_prompt():
    asked = []
    for name in ("sentences.json", "third_questions.json"):
        asked += [row["sentence"] for row in json.loads((ROOT / "scripts" / "bench" / name).read_text(encoding="utf-8"))]
    from scripts.coredata import expected

    asked += [row["question"] for row in expected.build_expected(calls_per_month=20)]
    from autorag.tools.config_loader import shared_yaml

    forms = shared_yaml(confirm_way._EXAMPLE_TEXTS)["example_sentence_forms"].values()  # noqa: SLF001
    read = _words("\n".join((ROOT / part).read_text(encoding="utf-8") for part in (
        "autorag/engine/build_examples.py", "autorag/config/prompts/chat_notation.md",
        "autorag/ui/core_settings_texts.yaml")))
    for sentence in asked:
        said = _words(sentence)
        assert len(said.split()) < 4 or said not in read, sentence
        for form in forms:
            shape = ".+".join(re.escape(_words(part)) for part in re.split(r"\{\w+\}", form))
            assert not re.fullmatch(shape.replace(".+", " ?.+ ?"), said), (sentence, form)
