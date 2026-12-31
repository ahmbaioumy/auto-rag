"""Periods of every kind (invented data): the whole chain Build -> answers -> one table, compared with an independent sum.

A list's period comes from its name in any usual form AND the dates in its rows; what overlaps is never added together."""
from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from contextlib import closing

import pytest

from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import decide
from autorag.engine.build_periods import gaps, label, name_token, overlaps, span, token
from autorag.engine.execution_map import check_period
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.mapped_relation import materialize
from autorag.engine.build_runner import build_chain
from autorag.tests.topic_support import copy_sqlite
from scripts.coredata import step2_scripted as scripted

WHEN = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
DAY = dt.timedelta(1)
MONTHS = "January February March April May June July August September October November December".split()
TOPICS = {"gym": ("call_id", "visit_day", "fee_paid"), "bakery": ("call_id", "order_day", "loaves"),
          "workshop": ("call_id", "job_day", "parts_cost")}


def _d(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


# per period kind: (name of a list, first day, first day after)
KINDS = {
    "day": [("{t}_2025_03_{n:02d}".format(t="{t}", n=n), f"2025-03-{n:02d}", f"2025-03-{n + 1:02d}") for n in range(3, 8)],
    "week": [(f"{{t}}_KW{n}_2025", dt.date.fromisocalendar(2025, n, 1).isoformat(),
              dt.date.fromisocalendar(2025, n + 1, 1).isoformat()) for n in range(10, 14)],
    "quarter": [("{t}_2025Q1", "2025-01-01", "2025-04-01"), ("{t}_Q2_25", "2025-04-01", "2025-07-01"),
                ("{t}_2025_Q3", "2025-07-01", "2025-10-01")],
    "half": [("{t}_H1_2024", "2024-01-01", "2024-07-01"), ("{t}_H2_2024", "2024-07-01", "2025-01-01"),
             ("{t}_2025H1", "2025-01-01", "2025-07-01")],
    "year": [(f"{{t}}_{y}", f"{y}-01-01", f"{y + 1}-01-01") for y in (2023, 2024, 2025)],
    "month": [("{t}_يناير_2025", "2025-01-01", "2025-02-01"), ("{t}_202502", "2025-02-01", "2025-03-01"),
              ("{t}_Mar_25", "2025-03-01", "2025-04-01")],
    "business_year": [("{t}_FY23/24", "2023-04-01", "2024-04-01"), ("{t}_FY24/25", "2024-04-01", "2025-04-01"),
                      ("{t}_FY25/26", "2025-04-01", "2026-04-01")],
}


def rows_of(topic: str, number: int, first: dt.date, after: dt.date) -> list[tuple]:
    """Rows from the first to the last day of the period; the amounts differ from list to list."""
    days = (after - first).days
    picked = [first + DAY * ((i // 2) * (days - 1) // 5) for i in range(12)]  # every day twice: no identity in it
    return [(number * 1000 + i, day.isoformat(), 3 + (i * 3 + number + len(topic)) % 5) for i, day in enumerate(picked)]


class World(scripted.truth.World):
    def __init__(self, folder, topic: str, lists: list[tuple[str, str, str]]):
        self.folder, key, day, amount = folder, *TOPICS[topic]
        path = folder / "data.sqlite"
        tables, self.data = [], []
        with closing(sqlite3.connect(path)) as db:
            for number, (name, first, after) in enumerate(lists, 1):
                name = name.format(t=topic)
                rows = rows_of(topic, number, _d(first), _d(after))
                db.execute(f'CREATE TABLE "{name}" ("{key}" INTEGER PRIMARY KEY, "{day}" DATE, "{amount}" INTEGER)')
                db.executemany(f'INSERT INTO "{name}" VALUES (?,?,?)', rows)
                self.data += [(name, *row) for row in rows]
                tables.append({"name": name, "columns": [(key, "INTEGER"), (day, "DATE"), (amount, "INTEGER")],
                               "rows": len(rows), "primary_key": [], "foreign_keys": []})
            db.commit()
        self._load({"outputs": [{"database": "shop", "sqlite": str(path), "tables": tables}]}, None, "main", "role")
        self.day, self.amount = day, amount


def pick(question, wanted: dict) -> str:
    ids = [c.id for c in question.choices]
    if question.kind == "identity":  # only the number of the line (named so the scripted model takes it) tells two events apart
        return "yes" if '"call_id"' in question.wording else "no"
    if question.kind == "grain":
        return "event" if "event" in ids else ids[0]
    for choice in (*wanted.get(question.kind, ()), "rows", "names", "yes", "through", "keep", "one", "same", "right"):
        if choice in ids:
            return choice
    return ids[0]


def run(tmp_path, topic: str, lists, **wanted):
    folder = tmp_path / topic
    folder.mkdir()
    world = World(folder, topic, lists)
    outcome = build_chain(scripted.work_for(folder, scripted.GoodModel()), world.packages, world)
    answers = {}
    for question in outcome.questions:
        choice = pick(question, wanted)
        answers[question.id] = Answer(id=f"a:{question.id}", question_id=question.id,
                                      proposal_hash=question.proposal_hash, actor_id="admin", time=WHEN,
                                      choice_id=choice, verbatim=choice, confirmed_patch_hash=sha256_hex(choice),
                                      decision_ids=())
    approved = decide(outcome, answers, world.packages, world, actor="admin", at=WHEN)
    ids = {}
    for table_id, where in world.where.items():
        ids[where] = (table_id, {name: i for i, (owner, name) in world.column_name.items() if owner == table_id})
    copy = folder / "copy.sqlite"
    copy_sqlite(world.files, copy, ids=ids)
    target = folder / "topic.sqlite"
    shutil.copyfile(copy, target)
    return world, outcome, approved, materialize(target, approved), target


def total(world, approved, result, target, first: dt.date, after: dt.date):
    """(state, the app's sum over [first, after)), from the one table."""
    columns = {c.name: c.id for c in approved.map.group.columns}
    check = check_period(result.readiness, [columns[world.amount]], first, after)
    with closing(sqlite3.connect(target)) as db:
        found = db.execute(f'SELECT SUM("{world.amount}") FROM "{result.table}" WHERE "{world.day}">=? AND "{world.day}"<?',
                           (first.isoformat(), after.isoformat())).fetchone()[0]
    return check.state, found


def independent(world, first: dt.date, after: dt.date, leave: tuple[str, ...] = ()) -> int:
    return sum(amount for name, _key, day, amount in world.data
               if first.isoformat() <= day < after.isoformat() and name not in leave)


@pytest.mark.parametrize("topic", sorted(TOPICS))
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_totals_over_every_kind_of_period(tmp_path, kind, topic):
    lists = KINDS[kind]
    wanted = {"coverage": ("start-4",)} if kind == "business_year" else {}
    world, outcome, approved, result, target = run(tmp_path, topic, lists, **wanted)
    asked = [q for q in outcome.questions if q.kind == "coverage"]
    assert len(asked) == (1 if kind == "business_year" else 0), [q.wording for q in asked]
    for first, after in [(_d(lists[0][1]), _d(lists[-1][2])), (_d(lists[1][1]), _d(lists[1][2]))]:
        state, found = total(world, approved, result, target, first, after)
        assert state == "complete", (kind, first, after)
        assert found == independent(world, first, after)


def test_a_name_and_rows_that_disagree_are_asked_once(tmp_path):
    lists = [("{t}_2025_01", "2025-01-01", "2025-02-01"), ("{t}_2025_02", "2025-03-01", "2025-04-01"),
             ("{t}_latest", "2025-04-01", "2025-05-01")]
    world, outcome, approved, result, target = run(tmp_path, "gym", lists)
    asked = [q for q in outcome.questions if q.kind == "coverage"]
    assert len(asked) == 1 and "gym_2025_02" in asked[0].wording and "gym_latest" in asked[0].wording
    for first, after in [(_d("2025-03-01"), _d("2025-05-01")), (_d("2025-01-01"), _d("2025-02-01"))]:
        state, found = total(world, approved, result, target, first, after)
        assert state == "complete" and found == independent(world, first, after)
    assert total(world, approved, result, target, _d("2025-02-01"), _d("2025-03-01"))[0] != "complete"


def test_a_month_beside_its_quarter_is_never_added(tmp_path):
    lists = [("{t}_2025_01", "2025-01-01", "2025-02-01"), ("{t}_2025_02", "2025-02-01", "2025-03-01"),
             ("{t}_2025_03", "2025-03-01", "2025-04-01"), ("{t}_2025Q1", "2025-01-01", "2025-04-01")]
    world, outcome, approved, result, target = run(tmp_path, "bakery", lists, membership=("shorter",))
    assert sum(q.kind == "membership" and any(c.id == "shorter" for c in q.choices) for q in outcome.questions) == 1
    state, found = total(world, approved, result, target, _d("2025-01-01"), _d("2025-04-01"))
    assert state == "complete"
    assert found == independent(world, _d("2025-01-01"), _d("2025-04-01"), leave=("bakery_2025Q1",))


def test_an_unanswered_overlap_is_not_added_up(tmp_path):
    lists = [("{t}_2025_01", "2025-01-01", "2025-02-01"), ("{t}_2025_02", "2025-02-01", "2025-03-01"),
             ("{t}_ytd_2025_02", "2025-01-01", "2025-03-01")]
    world, _outcome, approved, result, target = run(tmp_path, "workshop", lists, membership=("dont_know",))
    state, _found = total(world, approved, result, target, _d("2025-01-01"), _d("2025-03-01"))
    assert state != "complete"


def test_names_in_every_usual_form():
    for name, first, after in [("s_2025Q1", "2025-01-01", "2025-04-01"), ("Q1_25", "2025-01-01", "2025-04-01"),
                               ("KW12_2025", "2025-03-17", "2025-03-24"), ("sales_H1_2025", "2025-01-01", "2025-07-01"),
                               ("مبيعات مارس 2025", "2025-03-01", "2025-04-01"), ("x_202503", "2025-03-01", "2025-04-01"),
                               ("calls_2025_01_15", "2025-01-15", "2025-01-16"), ("ytd_2025_03", "2025-01-01", "2025-04-01"),
                               ("كانون الثاني 2025", "2025-01-01", "2025-02-01")]:
        assert name_token(name) == token(_d(first), _d(after)), name
    assert name_token("week12", (_d("2025-03-18"), _d("2025-03-20"))) == "2025-03-17/2025-03-24"
    for name in ("orders", "rooms_101", "FY25/26"):
        assert name_token(name) is None, name


def test_gaps_overlaps_and_names_of_periods():
    assert gaps(["2025-01", "2025-04"]) == ["2025-02", "2025-03"]
    assert gaps(["2025-01-01/2025-04-01", "2025-05"]) == ["2025-04"]
    assert overlaps({"a": "2025-01", "b": "2025-01", "c": "2025-02"}) == ([], [])
    assert overlaps({"m": "2025-02", "q": "2025-01-01/2025-04-01"}) == (["q"], ["m"])
    assert label("2025-01-01/2025-04-01", MONTHS) == "Q1 2025"
    assert label("2025-03-17/2025-03-24", MONTHS) == "week 12 of 2025"
    assert span("2025-12")[1] == _d("2026-01-01")


@pytest.mark.parametrize("topic", sorted(TOPICS))
def test_lists_numbered_as_a_series_take_their_week_from_the_rows_and_ask_nothing(tmp_path, topic):
    lists = [(f"{{t}}_week_{n:02d}", dt.date.fromisocalendar(2025, n + 9, 1).isoformat(),
              dt.date.fromisocalendar(2025, n + 10, 1).isoformat()) for n in range(1, 5)]
    world, outcome, approved, result, target = run(tmp_path, topic, lists)
    assert not [q.wording for q in outcome.questions if q.kind == "coverage"]
    state, found = total(world, approved, result, target, _d(lists[0][1]), _d(lists[-1][2]))
    assert state == "complete" and found == independent(world, _d(lists[0][1]), _d(lists[-1][2]))


@pytest.mark.parametrize("topic", sorted(TOPICS))
def test_quarters_whose_rows_end_early_are_asked_in_one_question(tmp_path, topic):
    lists = [("{t}_2025Q1", "2025-01-01", "2025-03-25"), ("{t}_2025Q2", "2025-04-01", "2025-06-24"),
             ("{t}_2025Q3", "2025-07-01", "2025-09-23")]
    world, outcome, approved, result, target = run(tmp_path, topic, lists, coverage=("names",))
    asked = [q for q in outcome.questions if q.kind == "coverage"]
    assert len(asked) == 1 and "end early" in asked[0].wording, [q.wording for q in asked]
    state, found = total(world, approved, result, target, _d("2025-01-01"), _d("2025-10-01"))
    assert state == "complete" and found == independent(world, _d("2025-01-01"), _d("2025-10-01"))
    (tmp_path / "rows").mkdir()
    world, _outcome, approved, result, target = run(tmp_path / "rows", topic, lists, coverage=("rows",))
    assert total(world, approved, result, target, _d("2025-01-01"), _d("2025-04-01"))[0] != "complete"


def test_a_list_not_confirmed_covers_no_month_and_a_year_widens_nothing():
    assert gaps(["2025-01", "2025-03"], ["2025-02"]) == ["2025-02"]
    assert gaps(["2025-01", "2025-02"], ["2025-04"]) == ["2025-03", "2025-04"]
    assert gaps(["2025-01", "2025-02"]) == []


def _member(table_id, name, period=None, source="s1"):
    from types import SimpleNamespace as NS

    package = NS(source_id=source, original_locator=NS(uri="file.xlsx"))
    return NS(id=table_id, name=name, period=period, package=package)


def test_an_unsure_list_without_the_date_field_stops_nothing_and_fills_no_number():
    from types import SimpleNamespace as NS

    from autorag.engine.build_findings import _partial
    from autorag.engine.build_texts import missing_lists

    dated = NS(id="date", members={"a": NS(resource=NS(id="a.d"))})
    members = [_member("a", "rides_week_01", "2025-03-03/2025-03-10"), _member("b", "rides_week_03", "2025-03-17/2025-03-24"),
               _member("x", "rides_week_02", "2025-03-10/2025-03-17")]
    topic = NS(canonicals=[dated], members=members, doubtful={"x"})
    facts = NS(date_range=lambda _t, _c: (_d("2025-03-03"), _d("2025-03-09")))
    assert _partial(topic, "date", facts, NS(found=[]), {"partial_gap_days": 3}, set()) == ()
    assert missing_lists(topic) == (("file.xlsx", "rides_week_02"),)


def test_a_reading_without_evidence_is_asked_and_a_named_or_documented_one_is_not():
    from types import SimpleNamespace as NS

    from autorag.engine.build_findings import _unproven

    def field(ident, name, kind="int"):
        return NS(id=ident, name=name, names=(name,), private=False,
                  members={"t": NS(comment=None, type=NS(kind=kind), resource=NS(id=ident))})

    topic = NS(canonicals=[field("h", "hrs"), field("p", "prj"), field("z", "zq7"), field("d", "f1")])
    claims = {"h": {"meaning": "hours worked", "unit": "hours"}, "p": {"meaning": "project code"},
              "z": {"meaning": "school identifier", "unit": "crowns"}, "d": {"meaning": "pupil number"}}
    said = [NS(text="The column f1 is the pupil number.")]
    assert _unproven(topic, claims, said) == {"z": ("zq7", "school identifier", "crowns")}


def test_a_list_whose_days_nobody_decided_stops_no_publish(tmp_path):
    from autorag.engine.mapped_reconcile import reconcile

    lists = [("{t}_2025_01", "2025-01-01", "2025-02-01"), ("{t}_2025_02", "2025-02-01", "2025-03-01"),
             ("{t}_latest", "2025-04-01", "2025-05-01")]
    world, _outcome, approved, result, target = run(tmp_path, "gym", lists, coverage=("dont_know",))
    report = reconcile(target, approved)
    assert report.ok, report.failures
    assert total(world, approved, result, target, _d("2025-01-01"), _d("2025-02-01"))[0] != "complete"


def test_a_question_about_wording_does_not_hold_the_field_of_a_single_list_back():
    from types import SimpleNamespace as NS

    from autorag.engine import build_decide

    def choice(ident, kind):
        return NS(id=ident, effect=NS(kind=kind, target_ids=("r1",), values=()))

    column = NS(id="c1", refused=False, yes=[], ids=lambda: {"r1"})
    topic, findings = NS(members=["list"], canonicals=[]), NS(code_pages={})
    wording = NS(kind="mapping", choices=[choice("yes", "other"), choice("without", "reject")])
    renamed = NS(kind="mapping", choices=[choice("yes", "set_mapping"), choice("no", "reject")])
    assert build_decide._alone(topic, NS(questions=[wording]), findings, [column]) == {"c1"}
    assert build_decide._alone(topic, NS(questions=[renamed]), findings, [column]) == set()


def test_the_day_of_a_date_with_a_time_of_day():
    import datetime as dt

    import pytest

    from autorag.engine.mapped_relation import day_of

    for text in ("2024-02-29", "2024-02-29 23:59:59", "2024-02-29T00:00:01.1234567", "2024-02-29 10:00:00+04:00",
                 "2024-02-29T10:00:00Z", "2024/02/29 07:05", "2024.2.29", "2024-02-29 10:00:00 +04:00"):
        assert day_of(text) == dt.date(2024, 2, 29), text
    for text in ("29/02/2024", "02-03-2024", "2024-02-30", "2024-02-29 later", "2024-02", "2024/02-29"):
        with pytest.raises(ValueError):
            day_of(text)


def test_lists_that_record_the_same_days_are_different_lists_not_a_series():
    import datetime as dt

    from autorag.engine.group_candidates import CandidateTable, left_out, same_days, score_candidates

    def table(name):
        return CandidateTable(id=name, name=name, columns=("when", "amount", "who"), type_families=("date", "int", "text"))

    year = {"when": (dt.date(2024, 1, 1), dt.date(2024, 12, 31))}
    regions = (table("harbour_orders"), table("valley_orders"), table("ridge_orders"))
    apart = same_days(regions, {t.id: year for t in regions})
    scored = score_candidates(regions, apart=apart)
    assert len(apart) == 3 and not scored.groups and len(scored.unassigned_ids) == 3
    assert left_out(regions, scored.groups, apart=apart)[1] == ()
    # one after the other: still a series; a month named by each list: a series whatever the days say
    later = {"old_orders": year, "new_orders": {"when": (dt.date(2025, 1, 1), dt.date(2025, 6, 30))}}
    assert not same_days((table("old_orders"), table("new_orders")), later)
    months = (table("orders_2024_01"), table("orders_2024_02"))
    assert not same_days(months, {t.id: year for t in months})


def test_a_column_an_update_found_new_is_held_until_the_admin_confirms_it():
    from types import SimpleNamespace as NS

    from autorag.engine import build_decide, refresh_wire

    def package(columns):
        return NS(resource_id="t1", payload_kind="TABLE", payload=NS(table=NS(name="visits"), columns=[
            NS(resource=NS(id=f"t1.{c}", name=c)) for c in columns]))

    assert refresh_wire.new_columns([package(["when"])], [package(["when", "fee"])]) == {"t1.fee": "visits.fee"}
    columns = [NS(id=name, refused=False, yes=[], ids=lambda name=name: {f"t1.{name}"}) for name in ("when", "fee")]
    topic, findings = NS(members=["visits"], canonicals=[]), NS(code_pages={})
    assert build_decide._alone(topic, NS(questions=[]), findings, columns, frozenset({"t1.fee"})) == {"when"}
