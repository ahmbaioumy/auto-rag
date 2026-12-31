"""The confirmed unit beside a figure: shown only, never guessed; the figure and the answer text stay."""
from types import SimpleNamespace as N

from autorag.engine import generated_measures as gm
from autorag.engine import shown_units, topic_answers
from autorag.engine.mapped_relation import materialize
from autorag.engine.metadata_contract import MetadataField
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_topic_parcels as parcels  # noqa: F401 - the topic world's service
from autorag.tests import topic_calls as tc
from autorag.tests import topic_world as tw
from autorag.tests.test_metadata_review import csv_rows, entry, review, seen

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


def test_the_unit_stands_beside_the_figure_and_the_clock_from_a_minute_on():
    assert shown_units.lines("3725", "seconds") == "3725 seconds (1:02:05)"
    assert shown_units.lines("North: 59\nSouth: 60.5\nEast: -90", "sec") == \
        "North: 59 sec\nSouth: 60.5 sec (0:01:01)\nEast: -90 sec (-0:01:30)"
    assert shown_units.lines("Paid: 1,250.00", "AED") == "Paid: 1,250.00 AED"
    assert shown_units.lines("North: 12.50%\nDay: 2026-01-31\nName: Anna", "AED") == \
        "North: 12.50%\nDay: 2026-01-31\nName: Anna"
    assert shown_units.lines("3725", "") == "3725"


def test_only_one_unit_of_the_unconverted_source_columns_is_the_unit_of_a_column():
    group = N(columns=[N(id=name, name=name) for name in ("one", "converted", "two", "both", "none")])
    mappings = [N(canonical_column_id=c, source_column_id=s, scale=f) for c, s, f in (
        ("one", "a", "1"), ("one", "b", "1"), ("one", "c", "60"), ("converted", "d", "60"), ("two", "e", "1"),
        ("two", "f", "1"), ("both", "g", "1"), ("both", "h", "60"), ("none", "i", "1"))]
    listed = {"a": "seconds", "c": "minutes", "d": "minutes", "e": "kg", "f": "pieces", "g": "seconds", "h": "Seconds"}
    assert shown_units.confirmed(group, mappings, listed) == {"one": "seconds"}


def test_a_figure_has_its_columns_unit_and_a_count_has_none():
    catalogue = N(entries=[N(id="t.wait", kind=gm.COLUMN, table="t", column="wait"), N(id="t", kind=gm.TABLE)],
                  topic=N(units={("t", "wait"): "seconds"}))

    def of(operation, column="t.wait", second="", things=False, edge=""):
        plan = N(column=column, second=second, things=things)
        return shown_units.of_plan(catalogue, N(plan=plan, operation=operation, edge=edge))

    assert of(gm.OP_SUM) == of(gm.OP_AVG) == of(gm.OP_SUM, second=gm.OP_AVG) == "seconds"
    assert {of(gm.ROWS, "t"), of(gm.ROWS), of(gm.DIFFERENT), of(gm.OP_SUM, second=gm.ROWS),
            of(gm.OP_SUM, things=True), of(gm.OP_MAX, edge=gm.OP_MAX)} == {""}


def test_a_published_column_answers_with_the_confirmed_unit_and_the_same_figure(tmp_path):
    import unittest

    case = unittest.TestCase()
    copy, found = tc.copy(tmp_path, 100)
    approved = tc.approved(found)
    materialize(copy, approved)
    answers = {}
    for name, units in (("without", {}), ("with", {approved.map.group.id: {"wait_seconds": "seconds"}})):
        world = tw.Topic(case, copy, approved)
        world.prepare()
        if units:
            topic_answers.write_units(world.facts, units)
        real = tw.real_store(tmp_path / name, world.svc)
        world.publish(real)
        engine = tw.engine(world, real)
        for operation, column in ((gm.OP_SUM, "calls.wait_seconds"), (gm.ROWS, "calls")):
            answers[name, operation] = engine.calculate(
                {"operation": operation, "column": column, "filters": [], "split": [], "top": 0, "year": 2025,
                 "month": 1}, "ann")
    case.doCleanups()
    for operation in (gm.OP_SUM, gm.ROWS):
        plain, united = answers["without", operation], answers["with", operation]
        assert plain.answer.message_id is None, plain.answer.message
        assert (united.answer.text, united.rows) == (plain.answer.text, plain.rows)
        assert plain.answer.unit == ""
    assert answers["with", gm.OP_SUM].answer.unit == "seconds"
    assert answers["with", gm.ROWS].answer.unit == ""


def test_the_card_the_list_how_i_got_this_and_the_copy_carry_the_unit():
    from autorag.ui import server

    assert "3725 seconds (1:02:05)" in server._text_html("Wait: 3725", (), "Wait", "seconds")  # noqa: SLF001
    table = server._text_html("North: 61\nSouth: 7", (), "Wait", "seconds")  # noqa: SLF001
    assert "<td>61 seconds (0:01:01)</td>" in table and "<td>7 seconds</td>" in table
    assert "seconds" not in server._text_html("Wait: 3725", (), "Wait")  # noqa: SLF001 - an old turn keeps its text


def test_a_changed_unit_asks_again_only_that_row(tmp_path):
    service = review(tmp_path)
    entries = (entry("Wait", value_type="int", description=None), entry("Price", value_type="int", description=None))
    service.stage_upload(csv_rows("item,description,example,unit\nWait,,,seconds\nPrice,,,AED\n"), entries, actor_id="a")
    service.submit({n: ("take", seen(service, entries, n)) for n in (1, 2)}, entries, actor_id="a")
    service.stage_upload(csv_rows("item,description,example,unit\nWait,,,minutes\nPrice,,,AED\n"), entries, actor_id="a", replace=True)
    current, compared, _chosen = service.review(entries)
    assert [row.group for row in compared.rows] == ["changed", "unchanged"]
    assert [e.unit for e in current] == [MetadataField(value=v, approved=True) for v in ("seconds", "AED")]
