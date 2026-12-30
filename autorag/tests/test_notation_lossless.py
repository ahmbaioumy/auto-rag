"""Nothing is lost in translation: a statement is changed in one part that changes its meaning; the change is refused or
left to the translator, never read as the statement before. Invented tables only."""
from __future__ import annotations

import pytest

from autorag.engine import compound, sql_notation as sn

GROUPS = {"stock": ["north_stock", "south_stock"]}
SHARE = "SELECT g, COUNT(CASE WHEN c = 'a' THEN 1 END) * 100.0 / COUNT(*) AS s FROM t GROUP BY g ORDER BY s DESC LIMIT 1"
CARD = sn.Relation("t", (
    sn.Column("t.k", "k", "TEXT", False, frozenset(), group=True),
    sn.Column("t.x", "x", "INTEGER", False, frozenset({"sum"})),
    sn.Column("t.at", "at", "DATETIME", False, frozenset(), date=True),
    sn.Column("t.d", "d", "DATE", False, frozenset(), date=True),
), row_grain="row")


@pytest.mark.parametrize("statement", [
    SHARE.replace("100.0", "100.5"),
    SHARE.replace("/ COUNT(*)", "/ (COUNT(*) * 100)"),
    SHARE.replace("COUNT(CASE", "CAST(COUNT(CASE").replace("END)", "END) AS INT)"),
    SHARE.replace("/ COUNT(*)", "/ CAST(COUNT(*) AS DECIMAL(10))"),
    SHARE.replace("* 100.0", "* 100.0 * 100"),
    SHARE.replace("ORDER BY s DESC", "ORDER BY COUNT(*) DESC"),
    SHARE.replace("ORDER BY s DESC", "ORDER BY s DESC, g"),
    SHARE.replace("ORDER BY s DESC", "ORDER BY s DESC NULLS FIRST"),
    "SELECT SUM(x) / COUNT(*) FROM t",
    "SELECT COUNT(*) * 100.0 / (SELECT COUNT(*) FROM t LIMIT 1) FROM t WHERE c = 'a'",
])
def test_a_changed_share_is_not_the_share(statement):
    assert compound.take(SHARE, {}).kind == compound.SHARE
    assert compound.take(statement, {}).kind == compound.ONE


def test_a_share_of_a_yes_no_column_needs_that_column_to_be_one():
    said = "SELECT SUM(f) * 1.0 / COUNT(*) FROM t"
    assert compound.take(said, {}).kind == compound.ONE
    assert compound.take(said, {}, ["f"]).kind == compound.SHARE
    assert compound.take(SHARE.replace("100.0", "CAST(100 AS FLOAT)"), {}).kind == compound.SHARE


@pytest.mark.parametrize("statement", [
    "SELECT SUM(x) FROM north_stock EXCEPT SELECT SUM(x) FROM south_stock",
    "SELECT SUM(x) FROM north_stock UNION ALL SELECT SUM(x) FROM south_stock ORDER BY 1 LIMIT 1",
])
def test_a_joining_that_says_more_is_not_the_whole(statement):
    assert compound.take(statement, GROUPS).kind != compound.PARTS


@pytest.mark.parametrize("statement", [
    "SELECT COUNT(*) FROM t WHERE at = '2019-01-15'",
    "SELECT COUNT(*) FROM t WHERE at >= '2019-01-01' AND at <= '2019-01-31'",
    "SELECT COUNT(*) FROM t WHERE at > '2019-01-01' AND at < '2019-02-01'",
    "SELECT COUNT(*) FROM t WHERE at BETWEEN '2019-01-01' AND '2019-01-31'",
    "SELECT k, SUM(x) FROM t GROUP BY k ORDER BY SUM(x) DESC, k LIMIT 1",
    "SELECT k, SUM(x) FROM t GROUP BY k ORDER BY SUM(x) DESC NULLS FIRST LIMIT 1",
    "SELECT CAST(SUM(x) AS INT) FROM t",
    "SELECT ROUND(SUM(x), 0) FROM t",
])
def test_a_meaning_the_plan_cannot_hold_is_refused(statement):
    assert not sn.translate(statement, CARD, max_chars=1000).accepted


@pytest.mark.parametrize("statement", [
    "SELECT COUNT(*) FROM t WHERE at >= '2019-01-15' AND at < '2019-01-16'",
    "SELECT COUNT(*) FROM t WHERE d = '2019-01-15'",
    "SELECT k, SUM(x) FROM t GROUP BY k ORDER BY SUM(x) DESC LIMIT 1",
])
def test_the_exact_forms_still_pass(statement):
    assert sn.translate(statement, CARD, max_chars=1000).accepted


def test_a_model_that_says_nothing_ends_the_question_truthfully():
    """One question has one time limit; an empty or late reply is said as such and no second way is started."""
    from autorag.engine.confirm_way import ConfirmWay

    asked = []

    class Silent:
        def ready_adapter(self):
            return object()

        def enabled(self):
            return True

        def plan_form(self, *_args, seconds, deadline, **_more):
            asked.append(seconds)
            return None

    way = ConfirmWay.__new__(ConfirmWay)
    way._set = lambda key: 90
    assert way._ready(Silent())
    assert way._ask(Silent(), "q", "u", "s", __import__("time").monotonic() - 1) is None and not asked
