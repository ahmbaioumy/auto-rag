"""Three faults the trap measurement showed: a list of records taken for a code list, a running year refused as a gap in
the data, and "yesterday" / "last week" left for the AI to guess."""

import datetime as dt
from types import SimpleNamespace

from autorag.engine import build_findings as bf
from autorag.engine import plan_way
from autorag.engine.answer_engine import AnswerEngine


def _lists(columns, rows):
    return SimpleNamespace(found=[("list", "orders", columns, rows)], source_of={})


def test_a_list_of_records_is_no_code_list():
    # one day with one line of each code, one amount likewise: chance, not an explanation of the codes
    rows = [("2026-03-01", "North", "410", "AED"), ("2026-03-01", "South", "520", "USD"),
            ("2026-03-02", "South", "640", "AED"), ("2026-03-02", "North", "655", "AED")]
    found = bf._from_lists({"other": {"AED", "USD"}}, {"other": None},
                           _lists(["day", "place", "amount", "currency"], rows), per_source=False)
    assert found is None


def test_a_code_list_with_a_column_of_words_still_explains():
    rows = [("status", "A", "Active"), ("status", "C", "Closed"), ("kind", "A", "Adult"), ("kind", "C", "Child")]
    found = bf._from_lists({"other": {"A", "C"}}, {"other": None}, _lists(["field", "code", "meaning"], rows),
                           per_source=False)
    assert found is not None and set(found[1]["other"].values()) in ({"Active", "Closed"}, {"Adult", "Child"})


def test_a_running_year_is_asked_of_the_data_up_to_today():
    engine = SimpleNamespace(_today_limit=lambda: dt.date(2026, 7, 11))
    cut = AnswerEngine._ending_today
    assert cut(engine, (dt.date(2026, 1, 1), dt.date(2027, 1, 1))) == (dt.date(2026, 1, 1), dt.date(2026, 7, 11))
    for period in (None, (dt.date(2025, 1, 1), dt.date(2026, 1, 1)), (dt.date(2027, 1, 1), dt.date(2028, 1, 1))):
        assert cut(engine, period) == period


def test_yesterday_and_last_week_are_said_as_days():
    today = dt.date(2026, 12, 31)  # a Thursday
    assert plan_way.dated("How many yesterday?", today, first=True) == "How many on 2026-12-30?"
    assert plan_way.dated("How many last week?", today, first=True) == "How many from 2026-12-21 to 2026-12-27?"
