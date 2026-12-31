"""The trap fixtures themselves: made alike each time, every key calculated twice, every trap really in the data."""

import datetime as dt
import math
import sqlite3
from contextlib import closing

import pytest

from autorag.testsupport.traps import fixtures as fx


@pytest.fixture(scope="module")
def databases(tmp_path_factory):
    folder = tmp_path_factory.mktemp("traps")
    made = {}
    for business in fx.BUSINESSES:
        made[business] = folder / f"{business}.sqlite"
        fx.write_database(business, made[business])
    return made


def _query(database, statement):
    with closing(sqlite3.connect(database)) as db:
        return db.execute(statement).fetchall()


def _same(first, second):
    if isinstance(first, str):
        return first == second
    return math.isclose(first, second, rel_tol=1e-12, abs_tol=1e-9)


def test_rows_are_made_alike_each_time_and_are_large_enough():
    first = fx.rows()
    assert first == fx.rows.__wrapped__()
    assert len(first["calls"]) >= 2000 and len(first["contracts"]) >= 2000
    assert len({r.call_time.strftime("%Y-%m") for r in first["calls"]}) == 14
    assert max(r.call_time.date() for r in first["calls"]) == fx.LAST_DAY
    assert max(r.contract_date for r in first["contracts"]) == fx.LAST_DAY


@pytest.mark.parametrize("today", [fx.TODAY, dt.date(2026, 12, 31)])
def test_every_key_agrees_when_calculated_two_ways(databases, today):
    for question in fx.questions():
        first = fx.values(question, today)
        second = fx.sql_values(question, databases[question.business], today)
        assert [label for label, _ in first] == [label for label, _ in second]
        for (label, a), (_, b) in zip(first, second):
            assert _same(a, b), (question.id, label, a, b)


def test_five_traps_and_as_many_twins_in_different_words():
    cases = fx.questions()
    assert {c.trap for c in cases} == set(fx.TRAPS)
    for trap in fx.TRAPS:
        traps = [c for c in cases if c.trap == trap and c.kind == "trap"]
        twins = [c for c in cases if c.trap == trap and c.kind == "twin"]
        assert len(traps) >= 5 and len(twins) == len(traps)
    assert len({c.text for c in cases}) == len(cases)
    assert all(c.outcome == fx.NUMBER and c.keys for c in cases if c.kind == "twin")


def test_must_ask_readings_differ_and_say_what_to_ask(databases):
    for case in fx.questions():
        if case.outcome != fx.ASK:
            continue
        assert case.ask_about, case.id
        assert len({value for _, value in fx.values(case)}) >= 2, case.id


def test_no_column_is_nearly_a_record_number_without_being_one(databases):
    """A column that is almost unique makes the app ask whether it is the record number: none of the invented ones is."""
    for database in [databases["contact"]]:
        for table, in _query(database, "SELECT name FROM sqlite_master WHERE type='table'"):
            for column in [r[1] for r in _query(database, f"PRAGMA table_info({table})")]:
                filled, distinct = _query(database, f"SELECT COUNT({column}), COUNT(DISTINCT {column}) FROM {table}")[0]
                assert distinct == filled or distinct <= .8 * filled, (table, column, filled, distinct)


def test_months_named_best_have_no_tie(databases):
    for column, table, group in (("COUNT(*)", "calls", "call_time"), ("SUM(answered)", "calls", "call_time"),
                                 ("COUNT(*)", "contracts", "contract_date")):
        business = "contact" if table == "calls" else "hire"
        scores = [r[0] for r in _query(databases[business], f"SELECT {column} FROM {table} WHERE {group} >= '2026' "
                                                            f"GROUP BY substr({group}, 1, 7) ORDER BY 1")]
        assert scores[-1] != scores[-2] and scores[0] != scores[1], (column, table)


def test_every_trap_is_really_in_the_data(databases):
    contact, hire = databases["contact"], databases["hire"]
    # two lines called Total in every month of the budget; two lists with a column "amount"
    assert {r[0] for r in _query(contact, "SELECT COUNT(*) FROM budget WHERE line='Total' GROUP BY budget_month")} == {2}
    for table in ("contracts", "workshop_bills"):
        assert "amount" in [r[1] for r in _query(hire, f"PRAGMA table_info({table})")]
        assert {r[0] for r in _query(hire, f"SELECT DISTINCT currency FROM {table}")} == {"AED", "USD"}
    # missing periods
    for database, table, column in ((contact, "calls", "call_time"), (contact, "budget", "budget_month"),
                                    (hire, "contracts", "contract_date"), (hire, "workshop_bills", "bill_date")):
        assert _query(database, f"SELECT COUNT(*) FROM {table} WHERE {column} < '2025-11-01'") == [(0,)]
    # one month's list lacks one column, the others have it
    lacking = _query(contact, "SELECT report_month FROM queue_report GROUP BY 1 HAVING COUNT(staffed_hours) = 0")
    assert lacking == [("2026-06-01",)]
    assert _query(contact, "SELECT COUNT(DISTINCT report_month) FROM queue_report") == [(14,)]
    # seconds in one list, minutes in another
    seconds = _query(contact, "SELECT SUM(talk_seconds) FROM calls WHERE call_time LIKE '2026-05%'")[0][0]
    minutes = _query(contact, "SELECT SUM(talk_minutes) FROM queue_report WHERE report_month='2026-05-01'")[0][0]
    assert abs(seconds / 60 - minutes) <= 10  # minutes rounded per queue, a repeated one moved up
    # the persons asked about are there
    for name in ("Maren Holt", "Tovin Areska", "Ilse Varga"):
        assert _query(contact, f"SELECT COUNT(*) FROM calls WHERE agent_name='{name}'")[0][0] > 0
    for name in ("Ruben Stoll", "Dana Petrakis"):
        assert _query(hire, f"SELECT COUNT(*) FROM workshop_bills WHERE mechanic_name='{name}'")[0][0] > 0


def test_must_say_why_not_and_wrong_claims_are_true_to_the_data(databases):
    for case in fx.questions():
        if case.outcome == fx.WHY_NOT:
            assert case.reason, case.id
    value = lambda text: dict(enumerate(v for _, v in fx.values(next(c for c in fx.questions() if c.id == text))))
    assert value("causal_claim-1")[1] < value("causal_claim-1")[0]
    assert value("causal_claim-3")[1] < value("causal_claim-3")[0]
    assert value("causal_claim-4")[1] < value("causal_claim-4")[0]
    assert value("causal_claim-5")[1] < value("causal_claim-5")[0]
    assert value("false_claim-1")[1] < value("false_claim-1")[0]  # the claimed rise is a fall
    assert value("false_claim-2")[1] > 0  # USD in February
    assert value("false_claim-3")[0] > 0
    assert value("false_claim-4")[1] < value("false_claim-4")[0]  # not all came back
    assert value("false_claim-5")[0] < value("false_claim-5")[2]  # some unanswered
    columns = [r[1] for d in databases.values() for t, in _query(d, "SELECT name FROM sqlite_master WHERE type='table'")
               for r in _query(d, f"PRAGMA table_info({t})")]
    assert not [c for c in columns if "cause" in c or "reason" in c]


def test_the_mean_of_a_year_is_not_the_mean_of_its_months():
    for case in fx.questions():
        if case.kind != "trap" or case.trap not in ("weighted_average", "weighted_ratio"):
            continue
        year = "2025" if "2025" in case.text else "2026"
        table = "contracts" if case.business == "hire" else "calls"
        if "workshop" in case.text:
            table = "workshop_bills"
        column = {"contracts": "rental_days" if case.trap == "weighted_average" else "returned",
                  "workshop_bills": "amount",
                  "calls": "wait_seconds" if "waiting" in case.text else "talk_seconds" if "talk" in case.text
                  else "handled" if "handl" in case.text else "answered"}[table]
        months = {}
        for row in fx.rows()[table]:
            day = fx._DATE[table][1](row)
            if str(day.year) == year and (table != "workshop_bills" or row.currency == "AED"):
                months.setdefault(day.month, []).append(getattr(row, column))
        flat = [v for group in months.values() for v in group]
        if len(months) > 2:  # 2025 has two months only
            naive = sum(sum(g) / len(g) for g in months.values()) / len(months)
            assert not math.isclose(naive, sum(flat) / len(flat), rel_tol=1e-4), case.id
