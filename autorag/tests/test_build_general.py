"""Rules that must hold on a topic the app has never seen (invented data)."""
from __future__ import annotations

import datetime as dt

from autorag.engine.build_findings import _match, readable
from autorag.engine.build_read import repeats_name
from autorag.engine.execution_map import Readiness, check_period
from autorag.engine.group_candidates import CandidateTable, left_out, score_candidates, stem


def _list(number, name, columns, kinds, texts=()):
    return CandidateTable(id=f"t{number}", name=name, columns=columns, type_families=kinds, code_sets=texts,
                          values_by_column=())


def _calls(number, name, columns, order=(0, 1, 2, 3)):
    kinds = ("text", "date", "int", "decimal")
    return _list(number, name, tuple(columns[i] for i in order), tuple(kinds[i] for i in order),
                 ((columns[0], ("AB-001", "CD-002")),))


FIVE = (
    _calls(1, "calls_2025_01", ("agent", "day", "calls", "minutes")),
    _calls(2, "calls_2025_02", ("agent", "day", "calls", "minutes")),
    _calls(3, "مكالمات_مارس", ("الموظف", "التاريخ", "العدد", "الدقائق"), (1, 0, 3, 2)),
    _calls(4, "Anrufe April", ("Mitarbeiter", "Datum", "Anzahl", "Minuten"), (3, 2, 1, 0)),
    _calls(5, "appels-mai", ("employé", "jour", "appels", "durée"), (2, 0, 1, 3)),
)
ELSEWHERE = _list(6, "rooms", ("room", "floor", "seats"), ("text", "int", "int"), (("room", ("Blue hall",)),))


def test_lists_left_out_are_never_silent():
    tables = (*FIVE, ELSEWHERE)
    main, doubtful = left_out(tables, score_candidates(tables).groups)
    assert set(main) == {"t1", "t2"}
    assert set(doubtful) == {"t3", "t4", "t5"}


def test_five_lists_with_no_two_names_alike_are_still_shown():
    tables = (FIVE[0], *FIVE[2:], ELSEWHERE)
    main, doubtful = left_out(tables, score_candidates(tables).groups)
    assert len(main) == 1 and set(main) | set(doubtful) == {"t1", "t3", "t4", "t5"}


def test_a_name_without_its_place_in_the_series():
    assert stem("moves_2024_q1") == stem("moves_2024_q4") == stem("moves_2025_02")
    assert stem("marks_week_01") == stem("marks_week_06")
    assert stem("stock_2024") != stem("moves_2024_q1")


def test_a_quarter_written_as_text_in_one_source_is_the_same_list():
    columns = ("item", "day", "qty", "state")
    tables = (_list(1, "moves_2024_q1", columns, ("text", "date", "int", "text")),
              _list(2, "moves_2024_q3", columns, ("text", "date", "int", "int")))
    assert [g.member_ids for g in score_candidates(tables).groups] == [("t1", "t2")]


def test_numbers_and_identifiers_are_no_descriptions():
    for value in ("IT-021", "PR05", "400", "12,50", "2025-01-06", "x", "10"):
        assert not readable(value), value
    for value in ("received", "not billable", "Tier 2", "مستلم"):
        assert readable(value), value


def test_a_list_the_data_hardly_uses_does_not_explain_a_code():
    rows = [("l", (code, text)) for code, text in (("10", "north"), ("20", "south"), ("30", "east"), ("40", "west"),
                                                   ("50", "centre"), ("60", "harbour"))]
    seen, periods = {"a": {"10", "20"}}, {"a": None}
    assert _match(seen, periods, rows, None, 0, 1, None) is None
    assert _match(seen, periods, rows[:3], None, 0, 1, None) is not None


def test_a_meaning_that_only_repeats_a_foreign_name_is_not_understood():
    assert repeats_name("الكمية", "الكمية")
    assert repeats_name("كمية", "الكمية")
    assert not repeats_name("quantity", "الكمية")
    assert not repeats_name("ward", "ward")


def test_a_period_names_the_part_no_list_covers():
    ready = Readiness(date_column_id="d", columns={"d": "day", "n": "calls"})
    spans = [(dt.date(2025, 1, 1), dt.date(2025, 3, 1)), (dt.date(2025, 4, 1), dt.date(2026, 1, 1))]
    ready.proven = {"d": list(spans), "n": list(spans)}
    found = check_period(ready, ["n"], dt.date(2025, 1, 1), dt.date(2026, 1, 1))
    assert found.state == "partial"
    assert found.reasons == ("The data does not cover the whole period 2025-03-01 to 2025-03-31.",)


def test_a_name_that_says_nothing_gets_no_meaning_without_evidence():
    from types import SimpleNamespace as NS

    from autorag.engine.build_runner import no_guessed_names

    def column(ident, comment=None):
        return NS(comment=comment, resource=NS(id=ident))

    class Claim(NS):
        def model_copy(self, update):
            return Claim(**{**vars(self), **update})

    def claim(ident, field="meaning"):
        return Claim(field=field, subject_ids=(ident,), value=NS(value="school identifier"), unknown_reason=None,
                     validation="supported")

    columns = {"f1": column("a"), "f2": column("b", "number of the school"), "school": column("c"), "st": column("d")}
    payload = NS(keys=(), links=())
    group = NS(members=(NS(package=NS(payload=payload)),),
               canonicals=[NS(names=[name], members={"t": c}) for name, c in columns.items()])
    facts = NS(codes=lambda _t, ident, _n: ("open", "closed") if ident == "d" else ("1", "2"))
    found = no_guessed_names([claim(i) for i in "abcd"] + [claim("a", "unit")], [group], facts, (), 12)
    assert [(c.subject_ids[0], c.field, c.value is None) for c in found] == [
        ("a", "meaning", True), ("b", "meaning", False), ("c", "meaning", False), ("d", "meaning", False),
        ("a", "unit", False)]


def test_each_database_explains_its_own_codes():
    from autorag.engine.build_findings import _Lists, _from_lists

    lists = _Lists.__new__(_Lists)
    lists.found = [(f"list-{s}", "sites", ["code", "town"], [("D1", town), ("D2", f"{town} port")])
                   for s, town in (("east", "Elmford"), ("north", "Northam"))]
    lists.source_of = {"a": "east", "b": "north", "list-east": "east", "list-north": "north"}
    found = _from_lists({"a": {"D1", "D2"}, "b": {"D1", "D2"}}, {"a": None, "b": None}, lists)
    assert found[1] == {"a": {"D1": "Elmford", "D2": "Elmford port"}, "b": {"D1": "Northam", "D2": "Northam port"}}
    assert found[2][("D1", "Northam")].resource_id == "list-north"
