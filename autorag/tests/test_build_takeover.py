"""A column is read once only when it is demonstrably the same; every trap is read again or said to be invisible."""
from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from autorag.engine.build_facts import Profile, SqlFacts
from autorag.engine.build_prompts import settings
from autorag.engine.build_takeover import Take, difference, plan, read_again
from autorag.engine.build_read import not_a_unit, supported_text
from autorag.tests.test_source_package_contract import _package

PLAIN = Profile(empty=0.0, typical=100.0, negative=False, fractions=False, codes=None, shapes=None, hour=None)


def column(comment=None):
    found = _package(count=1).payload.columns[0]
    return found.model_copy(update={"comment": comment, "privacy": "public"})


def why(new: Profile, old: Profile = PLAIN, after=None) -> str | None:
    return difference(column(), old, after or column(), new, 3.0, 0.2)


def changed(**values) -> Profile:
    return Profile(**{**PLAIN.__dict__, **values})


@pytest.mark.parametrize("new,expected", [
    (changed(), None),
    (changed(typical=130.0), None),  # busier month
    (changed(typical=100.0 / 60), "size"),  # the same name in another unit
    (changed(typical=1000.0), "size"),  # a factor no setting knows
    (changed(fractions=True), "format"),
    (changed(empty=0.9), "empty"),
    (changed(typical=None, shapes=frozenset({"a-999"})), "written"),
])
def test_a_column_that_looks_different_is_read_again(new, expected):
    assert why(new) == expected


def test_new_codes_other_writing_other_hours_and_other_comment():
    codes = changed(typical=None, codes=frozenset({"A", "R"}))
    assert why(changed(typical=None, codes=frozenset({"A"})), codes) is None
    assert why(changed(typical=None, codes=frozenset({"A", "Y"})), codes) == "codes"
    ids = changed(typical=None, shapes=frozenset({"a999999"}))  # another system writes its references differently
    assert why(changed(typical=None, shapes=frozenset({"999-999"})), ids) == "written"
    at = changed(typical=None, hour=13.0)
    assert why(changed(typical=None, hour=10.0), at) == "hours"  # another time zone
    assert why(PLAIN, PLAIN, column("in minutes")) == "comment"
    # the same letters that now mean something else look exactly alike: no row can show it
    assert why(codes, codes) is None


def test_a_month_added_later_is_the_only_one_read(tmp_path):
    from scripts.coredata import step2_world
    from autorag.engine.package_render import tables_of
    world = step2_world.World(tmp_path, months=("2024-01", "2024-02", "2025-04"))
    months = world.month_tables()
    tables = {p.resource_id: p for p in tables_of(world.packages) if p.resource_id in months}
    first = plan({i: p for i, p in tables.items() if months[i] < "2025-01"}, world, settings())
    both = plan(tables, world, settings())
    assert all(both[i].read == first[i].read for i in first)  # what was read stays as it was: the journal gives it back
    by_month = {months[i]: take for i, take in both.items()}
    assert not by_month["2024-02"].read and by_month["2024-02"].taken and not by_month["2024-02"].table_level
    assert {world.column_name[c][1] for c in by_month["2025-04"].read} >= {"wait_minutes", "channel"}


def test_a_meaning_of_codes_and_a_type_as_unit_are_not_taken():
    assert supported_text("way of contact (B = business, V = voice)", None) == "way of contact"
    assert supported_text("way of contact (B = business)", "B = business") == "way of contact (B = business)"
    assert not_a_unit("text", settings()) and not_a_unit("Date format: YYYY-MM-DD", settings())
    assert not not_a_unit("seconds", settings()) and not not_a_unit("kg", settings())


def test_nothing_is_taken_from_a_reading_that_failed():
    retried, first, second = {}, Take(taken={"b": "a"}, table_level=False, table_from="t1"), Take(taken={"c": "a"})
    read_again(first, [], retried)
    assert first.read == {"b"} and not first.taken and first.table_level and first.table_from is None
    read_again(second, [], retried)  # the second try failed too: it stays unknown, no third one
    assert not second.read and second.taken == {"c": "a"}
