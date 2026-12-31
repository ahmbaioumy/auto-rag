"""The chat with confirmation on an invented repair business, with a scripted model: the app's own Build and engine."""
from __future__ import annotations

import dataclasses
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from autorag.engine import confirm_way
from autorag.engine.config import get_message

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "catalog"))

TOWNS = ("Alderby", "Brackwell", "Corvale", "Dunmore", "Eastholm", "Fernley")
STATES = ("Finished", "Waiting", "Cancelled")


def _make(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE workshops (workshop_id INTEGER PRIMARY KEY, workshop_name TEXT NOT NULL, "
                   "town TEXT NOT NULL)")
        db.execute("CREATE TABLE jobs (job_id INTEGER PRIMARY KEY, workshop_id INTEGER NOT NULL REFERENCES workshops, "
                   "state TEXT NOT NULL, opened DATE NOT NULL, hours INTEGER NOT NULL)")
        db.execute("CREATE TABLE fittings (job_id INTEGER NOT NULL REFERENCES jobs, piece_no INTEGER NOT NULL, "
                   "pieces INTEGER NOT NULL, PRIMARY KEY (job_id, piece_no))")
        db.executemany("INSERT INTO workshops VALUES (?,?,?)",
                       [(i + 1, f"Yard {TOWNS[i % 6]} {i:02d}", TOWNS[i % 6]) for i in range(30)])
        db.executemany("INSERT INTO jobs VALUES (?,?,?,?,?)", [
            (i + 1, i % 30 + 1 if i % 4 else 1, STATES[i % 3], f"{2018 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}",
             i % 9 + 1) for i in range(600)])
        db.executemany("INSERT INTO fittings VALUES (?,?,?)",
                       [(job + 1, piece, (job + piece) % 5 + 1) for job in range(600) for piece in range(1, job % 3 + 2)])
        db.commit()


class _Scripted:
    def __init__(self) -> None:
        self.reply = ""
        self.systems: list[str] = []

    def count_tokens(self, text: str) -> int:
        return len(text) // 4 + 1

    def plan_form(self, question, principal_id, *, system_prompt, **_more):
        self.systems.append(system_prompt)
        return {"reply": self.reply}


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    import world as cat_world

    path = tmp_path_factory.mktemp("confirm") / "repairs.sqlite"
    _make(path)
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    engine = world.engine(auth)
    _at_once(engine)
    yield path, engine, cat_world.USER
    world.close()


def _at_once(engine) -> None:
    """The readings below are judged as they are made: the switch for showing them without a button is on."""
    chosen = engine._confirm_way._on  # noqa: SLF001
    engine._confirm_way._on = lambda choice: True if choice == "confirm_at_once" else chosen(choice)  # noqa: SLF001


def test_the_ai_reading_is_a_button_unless_the_admin_allows_it_at_once(shop):
    on = shop[1]._confirm_way._on  # noqa: SLF001
    del shop[1]._confirm_way._on  # noqa: SLF001 - the engine's own setting
    try:
        out, _last, _model = _ask(shop, "How many jobs were there in 2019?",
                                  "SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2019", "asked")
        assert out.choices, out.message
    finally:
        shop[1]._confirm_way._on = on  # noqa: SLF001


def _plain(path: Path, query: str) -> int:
    with closing(sqlite3.connect(path)) as db:
        return int(db.execute(query).fetchone()[0])


def _ask(shop, question: str, sql: str, conversation: str):
    _path, engine, user = shop
    model = _Scripted()
    model.reply = sql
    out = engine._confirm_way.answer(question, user, conversation, model)  # noqa: SLF001
    return out, engine._confirm_way.last.get((user, conversation), {}), model  # noqa: SLF001


def _figures(last) -> list[float]:
    return [float(value) for _labels, value in last["rows"]]


def _click(shop, conversation: str, choice: str) -> list[float]:
    _path, engine, user = shop
    out = engine._confirm_way.clicked(choice, user, conversation)  # noqa: SLF001
    assert out.message_id is None, out.message
    return _figures(engine._confirm_way.last[(user, conversation)])  # noqa: SLF001


def test_a_reading_the_question_carries_is_calculated_at_once(shop):
    out, last, model = _ask(shop, "How many jobs were there in 2019?",
                            "SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2019", "a")
    assert not out.choices and out.message_id is None, (out.message, last)
    assert _figures(last) == [_plain(shop[0], "SELECT COUNT(*) FROM jobs WHERE opened >= '2019-01-01' AND opened < '2020-01-01'")]
    assert out.read_note
    assert '"jobs"' in model.systems[0] and "one row" in model.systems[0]


def test_a_condition_nobody_asked_for_is_marked_and_can_be_left_out(shop):
    out, _last, _model = _ask(shop, "How many jobs are there?", "SELECT COUNT(*) FROM jobs WHERE state = 'Finished'", "b")
    labels = [c.label for c in out.choices if c.label != get_message("CONFIRM-NONE")]
    assumed = get_message("CONFIRM-ASSUMED", what="")
    assert len(labels) == 2 and assumed not in labels[0] and assumed in labels[1], labels  # the cleaned reading first
    assert _click(shop, "b", labels[0]) == [600]


def test_lines_and_the_things_they_belong_to_are_both_offered(shop):
    out, _last, _model = _ask(shop, "How many jobs had something fitted?", "SELECT COUNT(*) FROM fittings", "c")
    labels = [c.label for c in out.choices if c.label != get_message("CONFIRM-NONE")]
    assert len(labels) >= 2, labels
    assert _click(shop, "c", labels[0]) == [600]


def test_a_stored_value_the_statement_leaves_out_is_not_answered_silently(shop):
    out, _last, _model = _ask(shop, "How many jobs are Cancelled?", "SELECT COUNT(*) FROM jobs", "d")
    labels = [c.label for c in out.choices if c.label != get_message("CONFIRM-NONE")]
    assert labels, out.message
    assert _click(shop, "d", labels[0]) == [200]


def test_an_average_per_thing_is_not_taken_over_its_lines_unasked(shop):
    out, _last, _model = _ask(shop, "What is the average number of pieces fitted per job?",
                              "SELECT AVG(f.pieces) FROM fittings f JOIN jobs j ON j.job_id = f.job_id", "per")
    labels = [c.label for c in out.choices if c.label != get_message("CONFIRM-NONE")]
    assert len(labels) >= 2, (out.message, labels)  # never calculated at once over the single fittings
    with closing(sqlite3.connect(shop[0])) as db:
        per_job = db.execute("SELECT AVG(t) FROM (SELECT SUM(pieces) t FROM fittings GROUP BY job_id)").fetchone()[0]
    assert _click(shop, "per", labels[0]) == [pytest.approx(per_job)]


def test_the_group_with_the_most_is_ranked_with_ties(shop):
    out, last, _model = _ask(shop, "Which town of the workshops has the most jobs?",
                             "SELECT w.town FROM jobs j JOIN workshops w ON w.workshop_id = j.workshop_id "
                             "GROUP BY w.town ORDER BY COUNT(*) DESC LIMIT 1", "e")
    if out.choices:
        figures = _click(shop, "e", out.choices[0].value)
    else:
        figures = _figures(last)
    assert figures == [_plain(shop[0], "SELECT COUNT(*) c FROM jobs j JOIN workshops w USING (workshop_id) "
                                       "GROUP BY town ORDER BY c DESC LIMIT 1")]


def test_asking_to_confirm_is_on_unless_the_admin_switches_it_off(shop):
    assert shop[1]._confirm_way.on() is True  # noqa: SLF001


def test_a_list_the_layer_left_out_and_the_question_names_gets_that_reason_and_no_figure(shop, monkeypatch):
    # PM note 14 (31 Dec): never a figure or first button of another list; before it, this case offered a marked button
    _path, engine, _user = shop
    full = engine.catalogue_now()
    lines = next(e.table for e in full.entries if e.table.endswith("fittings"))
    without = dataclasses.replace(full, entries=tuple(e for e in full.entries if e.table != lines), absent_tables=(lines,))
    monkeypatch.setattr(engine, "catalogue_now", lambda: without)
    out, _last, _model = _ask(shop, "How many fittings are on waiting jobs?",
                              "SELECT COUNT(*) FROM jobs WHERE state = 'Waiting'", "left-out")
    assert out.message_id == "CONFIRM-LIST-UNUSED" and not out.choices, (out.message, out.choices)
    assert "fittings" in out.message and not any(ch.isdigit() for ch in out.message), out.message


def test_a_one_nobody_said_is_not_carried_by_naming_its_column(shop):
    out, _last, _model = _ask(shop, "How many pieces were fitted?", "SELECT COUNT(*) FROM fittings WHERE piece_no = 1",
                              "one")
    assert out.choices, out.message  # never at once: the condition on the first piece alone was not asked for


def test_a_word_and_its_plural_are_one(shop):
    for one, two in (("email", "emails"), ("ship", "shipped"), ("city", "cities"), ("class", "classes"), ("store", "stores")):
        assert confirm_way.stem(one) == confirm_way.stem(two), (one, two)


def _offered(out):
    return [c.label for c in out.choices if c.label != get_message("CONFIRM-NONE")]


def _result(shop, out, conversation):
    """The figures at once, or after the first button."""
    if out.choices:
        return _click(shop, conversation, _offered(out)[0])
    assert out.message_id is None, out.message
    return _figures(shop[1]._confirm_way.last[(shop[2], conversation)])  # noqa: SLF001


def test_one_day_is_calculated_as_that_day(shop):
    out, _last, _model = _ask(shop, "How many jobs were opened on 13 January 2018?",
                              "SELECT COUNT(*) FROM jobs WHERE opened = '2018-01-13'", "f")
    assert _result(shop, out, "f") == [_plain(shop[0], "SELECT COUNT(*) FROM jobs WHERE opened = '2018-01-13'")]


def test_a_day_the_statement_leaves_out_is_the_day_the_question_says(shop):
    out, last, _model = _ask(shop, "How many jobs were opened on 13 January 2018?",
                             "SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2018 AND MONTH(opened) = 1", "g")
    assert not out.choices and out.message_id is None, last  # the day is said whole; the month would leave "13" out
    assert _figures(last) == [_plain(shop[0], "SELECT COUNT(*) FROM jobs WHERE opened = '2018-01-13'")]
    assert "2018-01-13" in out.read_note


def test_months_from_to_are_one_period(shop):
    out, _last, _model = _ask(
        shop, "How many jobs from January 2019 to March 2019?",
        "SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2019 AND MONTH(opened) BETWEEN 1 AND 3", "h")
    assert _result(shop, out, "h") == [_plain(shop[0], "SELECT COUNT(*) FROM jobs WHERE opened >= '2019-01-01' "
                                                       "AND opened <= '2019-03-31'")]


def test_grouped_by_a_key_is_said_with_the_name(shop):
    out, _last, _model = _ask(shop, "Which workshop has the most jobs?",
                              "SELECT j.workshop_id, COUNT(*) FROM jobs j GROUP BY j.workshop_id "
                              "ORDER BY COUNT(*) DESC LIMIT 1", "i")
    figures = _result(shop, out, "i")
    rows = shop[1]._confirm_way.last[(shop[2], "i")]["rows"]  # noqa: SLF001
    assert figures == [_plain(shop[0], "SELECT COUNT(*) c FROM jobs GROUP BY workshop_id ORDER BY c DESC LIMIT 1")]
    assert str(rows[0][0][0]).startswith("Yard "), rows


def test_two_periods_stand_side_by_side(shop):
    sql = ("SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2019 UNION ALL "
           "SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2018")
    out, last, _model = _ask(shop, "How did the jobs of 2019 compare with 2018?", sql, "j")
    assert _result(shop, out, "j") == [
        _plain(shop[0], f"SELECT COUNT(*) FROM jobs WHERE opened LIKE '{year}%'") for year in (2018, 2019)]


def test_a_comparison_of_two_different_things_is_refused(shop):
    sql = "SELECT COUNT(*) FROM jobs WHERE state = 'Finished' UNION ALL SELECT SUM(hours) FROM jobs"
    out, _last, _model = _ask(shop, "Finished jobs and hours?", sql, "k")
    assert out.message_id and not out.choices


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(CASE WHEN state = 'Finished' THEN 1 END) * 100.0 / COUNT(*) FROM jobs WHERE YEAR(opened) = 2019;",
    "SELECT SUM(CASE WHEN state = 'Finished' THEN 1 ELSE 0 END) / COUNT(*) FROM jobs WHERE YEAR(opened) = 2019",
    "SELECT AVG(CASE WHEN state = 'Finished' THEN 100.0 ELSE 0 END) FROM jobs WHERE YEAR(opened) = 2019",
    "SELECT COUNT(*) * 100.0 / (SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2019) FROM jobs "
    "WHERE YEAR(opened) = 2019 AND state = 'Finished'"])
def test_a_share_is_the_part_of_the_whole(shop, sql):
    out, _last, _model = _ask(shop, "What share of jobs were Finished in 2019?", sql, "l")
    whole = _plain(shop[0], "SELECT COUNT(*) FROM jobs WHERE opened LIKE '2019%'")
    part = _plain(shop[0], "SELECT COUNT(*) FROM jobs WHERE opened LIKE '2019%' AND state = 'Finished'")
    assert _result(shop, out, "l") == [pytest.approx(part / whole, abs=1e-12)]


def test_a_day_is_said_in_the_sentence(shop):
    out, _last, _model = _ask(shop, "How many jobs were opened on 13 January 2018?",
                              "SELECT COUNT(*) FROM jobs WHERE opened = '2018-01-13'", "m")
    assert "2018-01-13" in (out.read_note or _offered(out)[0])


def test_a_number_written_as_a_word_is_carried(shop):
    out, _last, _model = _ask(shop, "Which three towns of the workshops have the most jobs?",
                              "SELECT w.town, COUNT(*) FROM jobs j JOIN workshops w ON w.workshop_id = j.workshop_id "
                              "GROUP BY w.town ORDER BY COUNT(*) DESC LIMIT 3", "n")
    text = out.read_note or " ".join(_offered(out))
    assert get_message("CONFIRM-M-TOP", top=3) not in text


@pytest.fixture(scope="module")
def lending(tmp_path_factory):
    import world as cat_world

    path = tmp_path_factory.mktemp("lending") / "lending.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE tools (tool_id INTEGER PRIMARY KEY, tool_name TEXT NOT NULL, bought DATE NOT NULL)")
        db.execute("CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, tool_id INTEGER NOT NULL REFERENCES tools, "
                   "lent DATE NOT NULL)")
        db.executemany("INSERT INTO tools VALUES (?,?,?)",
                       [(i, f"tool {i:02d}", f"{2020 + i % 3}-{i % 12 + 1:02d}-01") for i in range(1, 41)])
        db.executemany("INSERT INTO loans VALUES (?,?,?)",
                       [(i, i % 40 + 1, f"{2021 + i % 2}-{i % 12 + 1:02d}-02") for i in range(1, 121)])
        db.commit()
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    yield path, world.engine(auth), cat_world.USER
    world.close()


def test_which_date_is_meant_waits_for_a_click_when_dated_records_point_at_the_thing(lending):
    out, last, _model = _ask(lending, "How many tools went out in 2021?",
                             "SELECT COUNT(*) FROM tools WHERE YEAR(bought) = 2021", "f")
    assumed = get_message("CONFIRM-ASSUMED", what="")
    assert out.choices and assumed in out.choices[0].label, (out.message, last)
    assert get_message("CONFIRM-M-DATE", name="bought").split("bought")[0].strip() in out.choices[0].label, out.choices


def test_named_lines_are_offered_when_the_things_they_belong_to_would_be_counted(shop):
    out, _last, _model = _ask(shop, "How many fittings are on waiting jobs?",
                              "SELECT COUNT(*) FROM jobs WHERE state = 'Waiting' AND job_id IN (SELECT job_id FROM fittings)",
                              "lines")
    labels = [c.label for c in out.choices or () if c.label != get_message("CONFIRM-NONE")]
    assert len(labels) >= 2, (out.message, labels)  # never the number of jobs shown at once for "how many fittings"
    assert _click(shop, "lines", labels[0]) == [_plain(shop[0], "SELECT COUNT(*) FROM fittings f JOIN jobs j "
                                                      "ON j.job_id = f.job_id WHERE j.state = 'Waiting'")]


class _Twice(_Scripted):
    """The second reading of a question gets another statement."""

    def __init__(self, first: str, second: str) -> None:
        super().__init__()
        self.replies = [first, second]

    def plan_form(self, question, principal_id, *, system_prompt, **_more):
        self.systems.append(system_prompt)
        return {"reply": self.replies[min(len(self.systems), 2) - 1]}


def test_two_different_readings_are_both_asked_about_and_neither_stands_first(shop, monkeypatch):
    _path, engine, user = shop
    stored = engine._plan_way._ai  # noqa: SLF001 - the second reading is off until the admin switches it on
    monkeypatch.setattr(engine._plan_way, "_ai", lambda c, k: "on" if k == "confirm_two_readings" else stored(c, k))
    model = _Twice("SELECT COUNT(*) FROM jobs WHERE state = 'Finished'", "SELECT COUNT(*) FROM jobs WHERE state = 'Waiting'")
    out = engine._confirm_way.answer("How many are there of the jobs that matter?", user, "two", model)  # noqa: SLF001
    assert len(model.systems) == 2 and model.systems[0] != model.systems[1], "the cards in another order"
    labels = [c.label for c in out.choices]
    assert labels[0] == get_message("CONFIRM-NONE"), labels
    assert any("Finished" in s for s in labels) and any("Waiting" in s for s in labels), labels
    assert get_message("CONFIRM-D-FILTER") in out.message, out.message


def test_a_reading_carried_whole_is_read_once(shop):
    _path, engine, user = shop
    model = _Twice("SELECT COUNT(*) FROM jobs WHERE YEAR(opened) = 2019", "SELECT COUNT(*) FROM workshops")
    out = engine._confirm_way.answer("How many jobs were there in 2019?", user, "once", model)  # noqa: SLF001
    assert not out.choices and len(model.systems) == 1


def test_the_latest_value_is_never_offered_over_all_dates(shop):
    out, _last, _model = _ask(shop, "What are the latest job hours?", "SELECT SUM(hours) FROM jobs", "latest")
    assert not out.choices and out.message_id == "CONFIRM-UNSUPPORTED", out


def test_the_apps_own_reading_stands_in_only_where_the_statement_cannot_be_calculated(shop):
    engine = shop[1]
    engine._tls.instead = lambda: "own reading"  # noqa: SLF001
    try:
        got, _last, _model = _ask(shop, "How many jobs?", "UNSUPPORTED: no", "instead")
        missing, _last, _model = _ask(shop, "How many jobs?", "MISSING: drivers", "instead")
    finally:
        engine._tls.instead = None  # noqa: SLF001
    assert got == "own reading" and missing.message_id == "CONFIRM-MISSING"


def test_a_condition_a_word_of_the_question_may_stand_for_is_not_taken_away_first(shop):
    out, last, _model = _ask(shop, "How many jobs did we cancel?", "SELECT COUNT(*) FROM jobs WHERE state = 'Cancelled'",
                             "tied")
    assert _click(shop, "tied", _offered(out)[0]) == [200], last


def test_an_invented_period_is_left_out_of_the_first_reading(shop):
    out, last, _model = _ask(shop, "How many jobs are Waiting?",
                             "SELECT COUNT(*) FROM jobs WHERE state = 'Waiting' AND YEAR(opened) = 2019", "years")
    assert _click(shop, "years", _offered(out)[0]) == [200], last
    assert last["first_reason"], last


def test_a_refused_right_or_missing_calculation_is_not_tried_again(shop):
    _out, _last, model = _ask(shop, "What is the average state of jobs?", "SELECT AVG(state) FROM jobs", "norepeat")
    assert len(model.systems) == 1
    _out, _last, model = _ask(shop, "How many jobs are there?", "SELECT COUNT(*) FROM nothing", "repeat")
    assert len(model.systems) == 2


def test_two_conditions_nobody_said_do_not_put_the_bare_total_first(shop):
    out, _last, _model = _ask(shop, "How many jobs are there?",
                              "SELECT COUNT(*) FROM jobs WHERE state = 'Finished' AND YEAR(opened) = 2019", "guessed")
    assert get_message("CONFIRM-ASSUMED", what="") in _offered(out)[0], _offered(out)


def test_no_reply_of_the_ai_leaves_the_apps_own_reading_and_a_refusal_only_without_one(shop):
    engine = shop[1]
    engine._tls.silent = lambda: "own reading"  # noqa: SLF001
    try:
        for reason in ("CONFIRM-AI-EMPTY", "CONFIRM-AI-LATE"):
            assert engine._confirm_way._refuse("admin-person", reason) == "own reading"  # noqa: SLF001
        assert engine._confirm_way._refuse("admin-person", "CONFIRM-MISSING").message_id == "CONFIRM-MISSING"  # noqa: SLF001
        engine._tls.silent = lambda: None  # noqa: SLF001
        assert engine._confirm_way._refuse("admin-person", "CONFIRM-AI-EMPTY").message_id == "CONFIRM-AI-EMPTY"  # noqa: SLF001
    finally:
        engine._tls.silent = None  # noqa: SLF001


def test_a_word_nothing_explains_keeps_the_reading_without_the_condition_from_standing_first(shop):
    out, _last, _model = _ask(shop, "How many jobs did we abandon?",
                              "SELECT COUNT(*) FROM jobs WHERE state = 'Finished'", "beyond")
    assert out.choices[0].label == get_message("CONFIRM-NONE") and len(_offered(out)) >= 2, out.choices
    plain, last, _model = _ask(shop, "How many jobs are there?",
                               "SELECT COUNT(*) FROM jobs WHERE state = 'Finished'", "explained")
    assert plain.choices[0].label != get_message("CONFIRM-NONE"), last


def test_a_named_list_the_layer_does_not_hold_gets_its_true_reason_and_no_figure_of_another(shop):
    import dataclasses

    engine = shop[1]
    now, kept = engine.catalogue_now, engine.catalogue_now()
    absent = dataclasses.replace(kept, absent_tables=("main.voyages",))
    engine.catalogue_now = lambda: absent
    try:
        out, _last, model = _ask(shop, "How many voyages are there?", "SELECT COUNT(*) FROM jobs", "unusedlist")
        assert out.message_id == "CONFIRM-LIST-UNUSED" and "voyages" in out.message, out
        assert not out.choices and not model.systems
        hidden = dataclasses.replace(absent, hidden_names=(*kept.hidden_names, "voyages"))
        engine.catalogue_now = lambda: hidden
        out, _last, _model = _ask(shop, "How many voyages are there?", "SELECT COUNT(*) FROM jobs", "hiddenlist")
        assert out.message_id != "CONFIRM-LIST-UNUSED" and not out.choices, out
    finally:
        engine.catalogue_now = now


def test_the_whole_name_of_another_column_is_said_to_be_left_out(shop):
    # "returned units by zone" read as shipped units, and "by zone" left out: nothing said so and one click showed a total
    _path, engine, user = shop
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    listing = way.way._listing(catalogue, user)  # noqa: SLF001

    def left(question: str) -> set[str]:
        layer = confirm_way.Layer(catalogue, listing, question)
        layer.raw["fittings.returned_hours"] = dataclasses.replace(layer.raw["fittings.pieces"], column="returned_hours")
        layer.shown["fittings.returned_hours"] = {**layer.shown["fittings.pieces"], "name": "returned hours"}
        form = {"operation": "sum", "column": "jobs.hours", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        return {what for _name, _kind, what in confirm_way.unused(layer, form)}

    assert "fittings.returned_hours" in left("What is total returned hours?")
    assert not left("What are the total hours?")


def test_a_group_word_of_four_letters_is_said_to_be_left_out(shop):
    # "by town" read without the split: the column "town" is named, four letters as written
    _path, engine, user = shop
    way = engine._confirm_way  # noqa: SLF001
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    layer = confirm_way.Layer(catalogue, way.way._listing(catalogue, user), "What are the total hours by town?")  # noqa: SLF001
    form = {"operation": "sum", "column": "jobs.hours", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
    assert any(what == "workshops.town" for _name, _kind, what in confirm_way.unused(layer, form))
