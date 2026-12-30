"""Statements made of several plain ones: taken apart, never guessed. Invented tables only."""
from __future__ import annotations

from autorag.engine import compound

GROUPS = {"stock": ["north_stock", "south_stock"]}


def test_two_periods_are_two_statements():
    taken = compound.take("SELECT COUNT(*) FROM t WHERE YEAR(d) = 2019 UNION ALL SELECT COUNT(*) FROM t WHERE YEAR(d) = 2018", {})
    assert taken.kind == compound.COMPARE and len(taken.statements) == 2 and "2019" in taken.statements[0]
    assert compound.take("SELECT COUNT(*) FROM t MINUS SELECT COUNT(*) FROM u", {}).kind == compound.COMPARE


def test_the_same_statement_over_every_part_is_the_whole():
    both = "SELECT SUM(x) FROM north_stock UNION SELECT SUM(x) FROM south_stock"
    for text in (both, "SELECT SUM(x) FROM stock"):
        taken = compound.take(text, GROUPS)
        assert taken.kind == compound.PARTS and len(taken.statements) == 2, text
        assert "north_stock" in taken.statements[0] and "south_stock" in taken.statements[1]
    assert compound.take("SELECT SUM(x) FROM north_stock", GROUPS).kind == compound.ONE


def test_a_share_is_a_part_and_a_whole():
    taken = compound.take("SELECT g, COUNT(CASE WHEN c = 'a' THEN 1 END) * 100.0 / COUNT(*) FROM t WHERE y = 1 GROUP BY g "
                          "ORDER BY 2 DESC LIMIT 1", {})
    assert taken.kind == compound.SHARE
    part, whole = taken.statements
    assert "'a'" in part and "'a'" not in whole and "COUNT(*)" in part.upper()


def test_other_ratios_are_left_to_the_translator():
    for text in ("SELECT SUM(a) / COUNT(DISTINCT k) FROM t", "SELECT SUM(a) / SUM(b) FROM t", "SELECT AVG(a) FROM t",
                 "SELECT COUNT(*) / (SELECT COUNT(*) FROM u) FROM t WHERE c = 1"):
        assert compound.take(text, {}).kind == compound.ONE, text


def test_a_column_of_the_table_above_is_reached_over_its_link():
    made = compound.reseated("SELECT COUNT(*) FROM lines l WHERE YEAR(l.day) = 2019",
                             {"lines": {"head_id"}, "heads": {"head_id", "day"}}, [("lines", "head_id", "heads", "head_id")])
    assert "JOIN" in made.upper() and "heads" in made
    assert compound.reseated("SELECT COUNT(*) FROM lines l WHERE l.head_id = 1", {"lines": {"head_id"}}, []) == ""
