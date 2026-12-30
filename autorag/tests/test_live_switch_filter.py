"""The switch hands the source the value of a filter, never the flag that says how it is compared."""
import datetime as dt
from types import SimpleNamespace

from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.engine.answer_engine import AnswerEngine


def test_text_and_number_filters_keep_their_value():
    seen = {}

    def figures(**kwargs):
        seen.update(kwargs)
        return [((), 1)], True, dt.datetime(2026, 1, 1)

    engine = SimpleNamespace(
        _catalogue=SimpleNamespace(model=SimpleNamespace(dimensions=(SimpleNamespace(id="d.zone", column="zone"),
                                                                     SimpleNamespace(id="d.size", column="size")))),
        live=SimpleNamespace(figures=figures), _live_table=lambda call: "t")
    call = SimpleNamespace(
        live_filters=(mg.Filter("d.zone", "North", ("North",)), mg.Filter("d.size", "> 5", ("5",), True, ">")),
        plan=SimpleNamespace(operation=gm.ROWS, plan=SimpleNamespace(column="", date_column="")),
        group_by=(), live_period=None, live_at=None, live_snapshot=True)
    built = SimpleNamespace(decision=SimpleNamespace(columns=()))

    assert AnswerEngine._live_rows(engine, built, call) == [{mg.VALUE_COLUMN: 1}]
    assert seen["filters"] == [("zone", "=", "North"), ("size", ">", "5")]
