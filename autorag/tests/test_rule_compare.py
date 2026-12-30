from io import BytesIO

from openpyxl import Workbook

from autorag.engine.rule_compare import (
    CalculatedValue, CompareSettings, _format_info, OutputBinding, SavedValue, compare_rule, read_saved_values,
)


def _pair(measure, old, new, *, group="all", period="2026-01", filters=(), decimals=None,
          is_percent=False, old_type="number", new_type="decimal", fmt="0.00"):
    binding = OutputBinding(measure, group, period, tuple(filters), is_percent)
    saved = SavedValue(binding, old, old_type, decimals, fmt, None,
                       (("row_heading", group), ("column_heading", measure)), "Summary!B2", False)
    return saved, CalculatedValue(binding, new, new_type)


def _workbook(rows):
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    for coordinate, value in rows:
        sheet[coordinate] = value
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_eighty_hand_entered_reference_pairs_across_two_invented_topics():
    # Call-center answer counts: counts must match exactly, including values that look alike elsewhere.
    calls = (
        (0, 0), (1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6), (7, 7), (8, 8), (9, 9),
        (10, 10), (11, 11), (12, 12), (13, 13), (14, 14), (15, 15), (16, 16), (17, 17), (18, 18), (19, 19),
        (20, 20), (21, 21), (22, 22), (23, 23), (24, 24), (25, 25), (26, 26), (27, 27), (28, 28), (29, 29),
        (30, 30), (31, 31), (32, 32), (33, 33), (34, 34), (35, 35), (36, 36), (37, 37), (38, 38), (39, 39),
    )
    # Depot charge totals: shown to two decimals; tiny raw differences round to the same saved result.
    charges = (
        (0.00, 0.001), (1.00, 1.004), (2.00, 2.003), (3.00, 3.002), (4.00, 4.001),
        (5.00, 5.004), (6.00, 6.003), (7.00, 7.002), (8.00, 8.001), (9.00, 9.004),
        (10.00, 10.003), (11.00, 11.002), (12.00, 12.001), (13.00, 13.004), (14.00, 14.003),
        (15.00, 15.002), (16.00, 16.001), (17.00, 17.004), (18.00, 18.003), (19.00, 19.002),
        (20.00, 20.01), (21.00, 21.02), (22.00, 22.03), (23.00, 23.04), (24.00, 24.05),
        (25.00, 25.06), (26.00, 26.07), (27.00, 27.08), (28.00, 28.09), (29.00, 29.10),
        (30.00, 30.11), (31.00, 31.12), (32.00, 32.13), (33.00, 33.14), (34.00, 34.15),
        (35.00, 35.16), (36.00, 36.17), (37.00, 37.18), (38.00, 38.19), (39.00, 39.20),
    )
    assert len(calls) + len(charges) == 80
    for index, (old, new) in enumerate(calls):
        saved, calculated = _pair("answered calls", old, new, group=f"team-{index}", old_type="number", new_type="count", decimals=0, fmt="0")
        result = compare_rule((saved,), (calculated,))
        assert result.status == "same_in_all"
    for index, (old, new) in enumerate(charges):
        saved, calculated = _pair("depot charges", old, new, group=f"depot-{index}", decimals=2)
        result = compare_rule((saved,), (calculated,))
        assert result.status == ("same_in_all" if index < 20 else "differs")


def test_equal_numbers_with_different_measures_groups_periods_or_filters_never_pair():
    saved, calculated = _pair("answered calls", 12, 12, old_type="number", new_type="count", decimals=0, fmt="0")
    wrong_measure = CalculatedValue(OutputBinding("depot charges", "all", "2026-01"), 12, "decimal")
    assert compare_rule((saved,), (wrong_measure,)).reasons == ("multiple_measures",)
    wrong_group = CalculatedValue(OutputBinding("answered calls", "east", "2026-01"), 12, "count")
    assert compare_rule((saved,), (wrong_group,)).reasons == ("output_identity_mismatch",)
    wrong_period = CalculatedValue(OutputBinding("answered calls", "all", "2026-02"), 12, "count")
    assert compare_rule((saved,), (wrong_period,)).reasons == ("period_mismatch",)
    filtered = CalculatedValue(OutputBinding("answered calls", "all", "2026-01", (("status", "open"),)), 12, "count")
    assert compare_rule((saved,), (filtered,)).reasons == ("output_identity_mismatch",)
    unknown, unknown_value = _pair("answered calls", 12, 12, period=None, old_type="number", new_type="count", decimals=0, fmt="0")
    unknown_result = compare_rule((unknown,), (unknown_value,))
    assert unknown_result.reasons == ("saved_period_unknown",) and unknown_result.question_required


def test_exact_counts_rounded_values_percent_empty_zero_no_data_and_possible_reasons():
    saved, calculated = _pair("answered calls", 8, 9, old_type="number", new_type="count", decimals=0, fmt="0")
    result = compare_rule((saved,), (calculated,))
    assert result.status == "differs" and result.differences[0].difference == 1
    saved, calculated = _pair("charge", 12.34, 12.344, decimals=2)
    assert compare_rule((saved,), (calculated,)).status == "same_in_all"
    saved, calculated = _pair("charge", 12.34, 12.346, decimals=2)
    as_saved = CalculatedValue(calculated.binding, 12.34, "decimal")
    result = compare_rule((saved,), (calculated,), trials={"one_day_missing": (as_saved,),
                                                          "end_day_not_included": (calculated,)})
    assert result.status == "differs" and result.possible_reasons == ("one_day_missing",)
    saved, calculated = _pair("share", 0.25, 0.25, decimals=2, is_percent=True, fmt="0.00%")
    assert compare_rule((saved,), (calculated,)).status == "same_in_all"
    saved, calculated = _pair("share", 0.25, 0.25, decimals=2, is_percent=True)
    changed = CalculatedValue(OutputBinding("share", "all", "2026-01", (), False), 0.25, "decimal")
    assert compare_rule((saved,), (changed,)).reasons == ("percent_basis_mismatch",)
    for value, kind in ((None, "empty"), (0, "number"), ("no data", "no_data")):
        saved, calculated = _pair("charge", value, value, old_type=kind, new_type="decimal" if kind == "number" else kind)
        assert compare_rule((saved,), (calculated,)).status == "same_in_all"
    empty, zero = _pair("charge", None, 0, old_type="empty", new_type="number")
    assert compare_rule((empty,), (zero,)).reasons == ("value_type_mismatch",)


def test_saved_workbook_values_labels_time_total_and_unclear_cells_are_evidenced():
    content = _workbook((
        ("A1", "Depot Charges"), ("A2", "East"), ("B1", "Amount"), ("B2", 12.34),
        ("A3", "Grand Total"), ("B3", 12.34), ("C4", 0), ("D2", 0.5),
    ))
    bindings = {
        ("Summary", "B2"): OutputBinding("depot charges", "East", "2026-01"),
        ("Summary", "B3"): OutputBinding("depot charges", "all", "2026-01"),
        ("Summary", "C4"): OutputBinding("depot charges", "empty-label", "2026-01"),
    }
    evidence = read_saved_values(content, bindings)
    assert len(evidence.values) == 2
    assert evidence.values[0].value == 12.34
    assert any(kind == "row_heading" and value == "East" for kind, value in evidence.values[0].labels)
    assert evidence.totals == ("B3",)
    assert evidence.unclear_labels == (("Summary!C4", "unclear_label"),)
    time_book = _workbook((("A1", "Elapsed"), ("B1", "Duration"), ("B2", 0.5)))
    from openpyxl import load_workbook
    timed = load_workbook(BytesIO(time_book))
    timed["Summary"]["B2"].number_format = "[h]:mm:ss"
    timed_stream = BytesIO()
    timed.save(timed_stream)
    timed.close()
    time_values = read_saved_values(timed_stream.getvalue(), {("Summary", "B2"): OutputBinding("elapsed", "all", "2026-01")})
    assert time_values.values[0].value.total_seconds() == 43200
    time_pair = CalculatedValue(OutputBinding("elapsed", "all", "2026-01"), 43200, "seconds")
    assert compare_rule(time_values.values, (time_pair,)).status == "same_in_all"
    seconds_book = load_workbook(BytesIO(time_book))
    seconds_book["Summary"]["B2"].number_format = "[s]"
    seconds_stream = BytesIO()
    seconds_book.save(seconds_stream)
    seconds_book.close()
    seconds_values = read_saved_values(seconds_stream.getvalue(), {("Summary", "B2"): OutputBinding("elapsed", "all", "2026-01")})
    assert seconds_values.values[0].time_format == "seconds"
    assert CompareSettings().topic == "Rule comparison"


def test_duplicate_bindings_and_difference_limit_refuse_ambiguous_result():
    saved, calculated = _pair("charge", 1, 2, decimals=2)
    duplicate = compare_rule((saved, saved), (calculated, calculated))
    assert duplicate.reasons == ("duplicate_output_identity",)
    saved_two, calculated_two = _pair("charge", 3, 4, group="west", decimals=2)
    limited = compare_rule((saved, saved_two), (calculated, calculated_two), CompareSettings(default=1))
    assert limited.reasons == ("difference_limit_reached",)


def test_a_percent_is_compared_as_the_share_the_sheet_holds_and_a_format_without_decimals_rounds():
    saved, _ = _pair("share", 0.853, 0, decimals=1, is_percent=True, fmt="0.0%")
    for value, kind, status in ((85.3, "percent", "same_in_all"), (0.8534, "decimal", "same_in_all"),
                                (88.0, "percent", "differs"), (0.854, "decimal", "differs")):
        calculated = CalculatedValue(saved.binding, value, kind)
        assert compare_rule((saved,), (calculated,)).status == status, value
    read = read_saved_values(_workbook((("B1", "Calls"), ("A2", "East"), ("B2", 3), ("A3", "West"), ("B3", 246))),
                             {("Summary", "B3"): OutputBinding("Calls", "West", "2026-01")})
    assert dict(read.values[0].labels)["column_heading"] == "Calls"
    assert _format_info("0")[0] == 0 and _format_info("General")[0] is None
