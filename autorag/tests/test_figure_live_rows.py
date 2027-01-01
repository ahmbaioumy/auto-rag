"""figexec: what the switch "read every figure live" hands to the source for a figure's typed conditions and for a number
condition of a column the layer keeps in whole units."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine import live_switch
from autorag.engine import metric_guards as mg
from autorag.engine.answer_engine import AnswerEngine
from autorag.engine.live_contract import LiveRefusal


def asked(filters, *, several=(), extra=(), scales=None):
    seen: dict = {}

    def figures(**kwargs):
        seen.update(kwargs)
        return [((), 1)], True, dt.datetime(2026, 1, 1)

    dimensions = (SimpleNamespace(id="d.zone", table="t", column="zone"), SimpleNamespace(id="d.size", table="t", column="size"))
    engine = SimpleNamespace(
        _catalogue=SimpleNamespace(model=SimpleNamespace(dimensions=dimensions), topic=SimpleNamespace(scales=scales or {})),
        live=SimpleNamespace(figures=figures), _live_table=lambda call: "t",
        _live_refusal=lambda code, sentence="": SimpleNamespace(code=code))
    plan = SimpleNamespace(operation=gm.ROWS, plan=SimpleNamespace(column="", date_column=""), several=several, extra=extra)
    call = SimpleNamespace(live_filters=filters, plan=plan, group_by=(), live_period=None, live_at=None, live_snapshot=True)
    AnswerEngine._live_rows(engine, SimpleNamespace(decision=SimpleNamespace(columns=())), call)
    return seen["filters"]


def test_several_values_of_a_confirmed_figure_are_asked_of_the_source():
    several = (("d.zone", "=", ("North", "South")),)
    found = asked((mg.Filter("d.zone", "North, South", ("North", "South")),), several=several)
    assert found == [("zone", "in", ("North", "South"))]
    several = (("d.zone", "!=", ("North", "South")),)
    found = asked((mg.Filter("d.zone", "not", ("North", "South"), False, "!="),), several=several)
    assert found == [("zone", "not_in", ("North", "South"))]


def test_a_number_condition_is_not_scaled_twice():
    """The layer keeps this column in whole hundredths and the question way stores the number so; the source holds the value."""
    found = asked((mg.Filter("d.size", "> 5.50", ("550",), True, ">"),), scales={("t", "size"): 2})
    assert found == [("size", ">", "5.50")]


def test_a_number_condition_of_a_figure_is_asked_under_its_column():
    extra = (mg.Dimension("figure_number_0", "t", "size", "DECIMAL(18,2)"),)
    found = asked((mg.Filter("figure_number_0", "> 550", ("550",), True, ">"),), extra=extra, scales={("t", "size"): 2})
    assert found == [("size", ">", "5.50")]


def test_a_list_without_a_date_of_its_own_is_refused_for_that_reason():
    """Live reading is set up for dated lists only; "the description is incomplete" told the admin something else."""
    switch = live_switch.LiveSwitch.__new__(live_switch.LiveSwitch)
    switch._published = lambda: ((), ())
    with pytest.raises(LiveRefusal) as refused:
        switch.coverage("depots")
    assert refused.value.code == "NOT_DATED"
    assert "a date of their own" in str(refused.value)
