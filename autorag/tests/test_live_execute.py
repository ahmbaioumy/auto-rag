"""What the statement reports back blocks a number by the days and columns it concerns; averages are exact."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine.live_contract import LiveRefusal
from autorag.engine.live_execute import LiveCalculator
from autorag.engine.live_sql import Ask, Statement


def calculator():
    column = lambda i, kind: SimpleNamespace(id=i, name=i, type=SimpleNamespace(kind=kind))
    group = SimpleNamespace(columns=[column("day", "date"), column("key", "text"), column("talk", "int")],
                            identity=SimpleNamespace(canonical_key_ids=("key",)))
    approved = SimpleNamespace(map=SimpleNamespace(group=group,
                                                   period_binding=SimpleNamespace(canonical_date_column_id="day")),
                               lookups=())
    live = LiveCalculator(None, approved, (), {}, svc=SimpleNamespace(engine_setting=lambda s, k: 100))
    live.tables = {"jan": SimpleNamespace(name="jan")}
    return live


def month(number):
    return SimpleNamespace(table_id="jan", period_start=dt.datetime(2025, number, 1),
                           period_end=dt.datetime(2025, number + 1, 1))


STATEMENT = Statement("", ("day", "key", "talk"), 0, ())


def values(**wrong):
    return {"kind": "values", "t": 0, "c": 0, "e0": 0, "e1": 0, "e2": 0, **wrong}


def test_a_value_that_can_not_be_converted_blocks_only_what_uses_it():
    live, members = calculator(), [month(1)]
    live._blocked([values(e2=3)], STATEMENT, members, Ask(gm.ROWS))
    with pytest.raises(LiveRefusal) as found:
        live._blocked([values(e2=3)], STATEMENT, members, Ask(gm.OP_SUM, "talk"))
    assert found.value.code == "VALUES_NOT_CONVERTED"
    live._blocked([values(e2=3)], STATEMENT, members,
                  Ask(gm.OP_SUM, "talk", start=dt.date(2025, 3, 1), end=dt.date(2025, 4, 1)))


def test_contradicting_rows_block_their_days():
    live, members = calculator(), [month(1)]
    row = [{"kind": "conflict", "t": 0, "c": 1}]
    with pytest.raises(LiveRefusal):
        live._blocked(row, STATEMENT, members, Ask(gm.ROWS))
    live._blocked(row, STATEMENT, members, Ask(gm.ROWS, start=dt.date(2025, 2, 1), end=dt.date(2025, 3, 1)))


def test_an_average_is_the_exact_sum_over_the_count():
    live = calculator()
    rows = live._figures([{"kind": "figure", "v": Decimal(10), "w": None, "c": 4}], STATEMENT, Ask(gm.OP_AVG, "talk"),
                         SimpleNamespace(top=0, low=False))
    assert rows == (((), Decimal("2.5")),)
    with pytest.raises(LiveRefusal) as found:
        live._figures([{"kind": "figure", "v": None, "w": None, "c": 0}], STATEMENT, Ask(gm.OP_SUM, "talk"),
                      SimpleNamespace(top=0, low=False))
    assert found.value.code == "NO_DATA"
