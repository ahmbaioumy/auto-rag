"""Workbook formulas enter the existing checked report-rule form."""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook

from autorag.engine.rule_contract import rules_payload
from autorag.engine.rule_formula import bind_formula_measure, formula_rule


def _units(content, name):
    return [unit for unit in rules_payload({name: content}).units if unit.kind == "formula"]


def _book(rows, formulas):
    book = Workbook()
    sheet = book.active
    sheet.title = "Intake"
    for row in rows:
        sheet.append(row)
    for address, formula in formulas.items():
        sheet[address] = formula
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def _calculated(result, expected):
    from decimal import Decimal

    from autorag.engine.rule_chain import calculate
    from autorag.engine.rule_formula import bind_formula_measure

    bind_formula_measure(result.measure, "Records")
    return calculate(result.measure.form, lambda _query: {(): Decimal(str(expected))})


def test_formula_aggregate_becomes_checked_form_and_keeps_saved_place():
    content = _book([["Channel", "Amount"], ["web", 10], ["store", 15], ["web", 25], ["Total", None]],
                    {"B5": "=SUM(B2:B4)"})
    result = formula_rule(content, _units(content, "intake.xlsx")[0])
    assert result.state == "understood"
    assert result.measure.form.parts[0].operation == "sum"
    assert result.measure.name == "Amount"
    assert result.output_place == ("Intake", "B5")


def test_base_aggregate_kinds_match_independent_hand_calculations():
    content = _book([["Channel", "Amount"], ["web", 10], ["store", None], ["web", 25]],
                    {"D2": "=SUM(B2:B4)", "D3": "=COUNT(B2:B4)", "D4": "=COUNTA(A2:A4)",
                     "D5": "=AVERAGE(B2:B4)", "D6": "=MIN(B2:B4)", "D7": "=MAX(B2:B4)"})
    results = [formula_rule(content, unit) for unit in _units(content, "ledger.xlsx")]
    expected = {"SUM": 35, "COUNT": 2, "COUNTA": 3, "AVERAGE": 17.5, "MIN": 10, "MAX": 25}
    for result in results:
        function = result.measure.form.parts[0].operation.upper()
        function = {"SMALLEST": "MIN", "LARGEST": "MAX"}.get(function, function)
        function = "COUNT" if result.measure.name == "count of Amount" else function
        function = "COUNTA" if result.measure.name == "count of Channel" else function
        assert _calculated(result, expected[function]) == {(): expected[function]}


def test_second_unlike_workbook_covers_base_and_conditional_aggregate_kinds_by_hand():
    from decimal import Decimal

    content = _book([["Market", "Revenue", "Units"], ["north", 4, 1], ["south", 9, 3],
                     ["north", 12, 5]],
                    {"F2": "=SUM(B2:B4)", "F3": "=COUNT(B2:B4)", "F4": "=COUNTA(A2:A4)",
                     "F5": "=AVERAGE(B2:B4)", "F6": "=MIN(B2:B4)", "F7": "=MAX(B2:B4)",
                     "F8": '=SUMIF(A2:A4,"north",B2:B4)', "F9": '=COUNTIF(A2:A4,"north")',
                     "F10": '=AVERAGEIF(A2:A4,"north",B2:B4)',
                     "F11": '=SUMIFS(B2:B4,A2:A4,"north",C2:C4,">=5")',
                     "F12": '=COUNTIFS(A2:A4,"north",C2:C4,">=1")',
                     "F13": '=AVERAGEIFS(B2:B4,A2:A4,"north",C2:C4,">=1")',
                     "F14": '=MINIFS(B2:B4,A2:A4,"north")', "F15": '=MAXIFS(B2:B4,A2:A4,"north")',
                     "F16": "=F2-F6", "F17": "=F2/F3", "F18": "=F2+F6", "F19": "=F6*F7",
                     "F20": "=IFERROR(F2/F21,0)", "F21": '=COUNTIF(A2:A4,"absent")',
                     "F22": "=ROUND(AVERAGE(B2:B4),1)", "F23": "=SUMPRODUCT(B2:B4,C2:C4)",
                     "F24": '=SUMPRODUCT((A2:A4="north")*B2:B4)',
                     "G2": '=SUMIF($A$2:$A$4,H2,$B$2:$B$4)',
                     "G3": '=SUMIF($A$2:$A$4,H3,$B$2:$B$4)',
                     "G4": '=SUMIF($A$2:$A$4,H4,$B$2:$B$4)',
                     "H2": "north", "H3": "south", "H4": "north"})
    units = {unit.name: unit for unit in _units(content, "market.xlsx")}
    expected = {"F2": ("sum", 25), "F3": ("count_values", 3), "F4": ("count_values", 3),
                "F5": ("average", 25 / 3), "F6": ("smallest", 4), "F7": ("largest", 12),
                "F8": ("sum", 16), "F9": ("rows", 2), "F10": ("average", 8),
                "F11": ("sum", 12), "F12": ("rows", 2), "F13": ("average", 8),
                "F14": ("smallest", 4), "F15": ("largest", 12)}
    for place, (operation, value) in expected.items():
        result = formula_rule(content, units[place])
        assert result.state == "understood"
        assert result.measure.form.parts[0].operation == operation
        assert _calculated(result, value) == {(): Decimal(str(value))}
    from autorag.engine.rule_chain import calculate

    parts = {"F16": {"SUM(": Decimal(25), "MIN(": Decimal(4)},
             "F17": {"SUM(": Decimal(25), "COUNT(": Decimal(3)},
             "F18": {"SUM(": Decimal(25), "MIN(": Decimal(4)},
             "F19": {"MIN(": Decimal(4), "MAX(": Decimal(12)}}
    for place, operator, value in (("F16", "-", Decimal(21)), ("F17", "/", Decimal(25) / Decimal(3)),
                                   ("F18", "+", Decimal(29)), ("F19", "*", Decimal(48))):
        result = formula_rule(content, units[place])
        assert result.state == "understood"
        assert result.measure.form.combine.expression["op"] == operator
        bind_formula_measure(result.measure, "Records")
        assert calculate(result.measure.form,
                         lambda query, values=parts[place]: {(): next(amount for marker, amount in values.items()
                                                                        if marker in query)}) == {(): value}
    no_value = formula_rule(content, units["F20"])
    assert no_value.state == "understood"
    assert "no_value_at_zero" in no_value.measure.form.notes
    bind_formula_measure(no_value.measure, "Records")
    assert calculate(no_value.measure.form,
                     lambda query: {(): Decimal(0) if "COUNT(" in query else Decimal(25)}) == {(): None}
    count_condition = formula_rule(content, units["F21"])
    assert count_condition.measure.form.parts[0].operation == "rows"
    assert _calculated(count_condition, 0) == {(): Decimal(0)}
    rounded = formula_rule(content, units["F22"])
    assert rounded.measure.form.combine.round == 1
    assert "round_display_only" in rounded.measure.form.notes
    bind_formula_measure(rounded.measure, "Records")
    assert calculate(rounded.measure.form, lambda _query: {(): Decimal(25) / Decimal(3)}) == {
        (): Decimal("8.3")}
    product, filtered_product = formula_rule(content, units["F23"]), formula_rule(content, units["F24"])
    assert len(product.measure.form.parts[0].columns) == 2
    assert filtered_product.measure.form.parts[0].filters[0]["values"] == ["'north'"]
    assert product.measure.form.parts[0].text == ""
    assert "[t].[Revenue] * [t].[Units]" in bind_formula_measure(product.measure, "Records").form.parts[0].text
    assert _calculated(product, 91) == {(): Decimal(91)}
    assert _calculated(filtered_product, 16) == {(): Decimal(16)}
    grouped_unit = next(unit for unit in _units(content, "market.xlsx") if unit.name == "G2:G4")
    grouped = formula_rule(content, grouped_unit)
    assert grouped.measure.group_names == ("Market",)
    assert grouped.grouped_outputs == (("Intake", "G2", "north"), ("Intake", "G3", "south"),
                                       ("Intake", "G4", "north"))
    bind_formula_measure(grouped.measure, "Records")
    assert calculate(grouped.measure.form,
                     lambda _query: {("north",): Decimal(16), ("south",): Decimal(9)}) == {
                         ("north",): Decimal(16), ("south",): Decimal(9)}


def test_formula_incomplete_range_names_covered_and_present_rows():
    content = _book([["Channel", "Amount"], ["web", 10], ["store", 15], ["web", 25]],
                    {"D4": "=SUM(B2:B3)"})
    result = formula_rule(content, _units(content, "intake.xlsx")[0])
    assert result.state == "not_understood"
    assert "B2:B3" in result.reason
    assert "3" in result.reason


def test_formula_range_starting_after_first_data_row_names_covered_and_present_rows():
    content = _book([["Channel", "Amount"], ["web", 10], ["store", 15], ["web", 25]],
                    {"B5": "=SUM(B3:B4)"})
    result = formula_rule(content, _units(content, "intake.xlsx")[0])
    assert result.state == "not_understood"
    assert "B3:B4" in result.reason
    assert "2" in result.reason and "3" in result.reason


def test_formula_cases_and_workbook_reference_cycles_are_named_as_not_understood():
    content = _book([["Channel", "Amount"], ["web", 10], ["store", 15]],
                    {"B4": "=VLOOKUP(A2,A2:B3,2,FALSE)", "C4": "=D4+1", "D4": "=C4+1"})
    units = _units(content, "intake.xlsx")
    outcomes = [formula_rule(content, item) for item in units]
    assert all(item.state == "not_understood" for item in outcomes)
    assert any("VLOOKUP" in item.reason for item in outcomes)
    assert any("circle" in item.reason for item in outcomes)


def test_conditional_aggregates_bind_heading_names_and_conditions():
    from decimal import Decimal

    content = _book([["Channel", "Amount", "Units"], ["web", 10, 2], ["store", 15, 1],
                     ["web", 25, 3], [None, None, 2]],
                    {"D2": '=SUMIF(A2:A5,"web",B2:B5)',
                     "D3": '=COUNTIF(A2:A5,"<>store")',
                     "D4": '=AVERAGEIFS(B2:B5,A2:A5,"web",C2:C5,">=2")',
                     "D5": '=MINIFS(B2:B5,A2:A5,"web")',
                     "D6": '=MAXIFS(B2:B5,A2:A5,"web")',
                     "D7": '=SUMIFS(B2:B5,A2:A5,"web",C2:C5,">=2")',
                     "D8": '=COUNTIFS(A2:A5,"web",C2:C5,">=2")',
                     "D9": '=AVERAGEIF(A2:A5,"web",B2:B5)'})
    outcomes = [formula_rule(content, item) for item in _units(content, "shipment.xlsx")]
    assert [item.state for item in outcomes] == ["understood"] * 8
    assert sorted(item.measure.form.parts[0].operation for item in outcomes) == [
        "average", "average", "largest", "rows", "rows", "smallest", "sum", "sum"]
    assert all(any(part.filters for part in item.measure.form.parts) for item in outcomes)
    assert all("Channel" in repr([part.filters for part in item.measure.form.parts]) for item in outcomes)
    expected = (35, None, 17.5, 10, 25, 35, 2, 17.5)
    for result, value in zip(outcomes, expected):
        if value is not None:
            assert _calculated(result, value) == {(): Decimal(str(value))}
    bind_formula_measure(outcomes[0].measure, "Records")
    assert "[t].[Channel] = 'web'" in outcomes[0].measure.form.parts[0].text
    assert outcomes[1].measure.form.combine.expression["op"] == "-"  # "<>store": all rows minus the store rows


def test_condition_cell_and_all_comparison_operators_are_preserved():
    content = _book([["Market", "Revenue", "Units"], ["east", 4, 1], ["west", 9, 3],
                     ["east", 12, 5], [None, None, None], ["", None, None], [None, None, None],
                     [">=9", None, None], ["<12", None, None], ["<>east", None, None]],
                    {"D2": "=SUMIF(B2:B4,A8,B2:B4)", "D3": "=COUNTIF(B2:B4,A9)",
                     "D4": "=COUNTIF(A2:A4,A10)"})
    outcomes = [formula_rule(content, unit) for unit in _units(content, "market.xlsx")]
    assert all(item.state == "understood" for item in outcomes)
    assert [item.measure.form.parts[-1].filters[0]["op"] for item in outcomes] == [">=", "<", "="]
    assert [item.measure.form.parts[-1].filters[0]["values"][0] for item in outcomes] == ["9", "12", "'east'"]


def test_conditional_formula_with_wrong_limit_or_misaligned_columns_is_refused():
    content = _book([["Channel", "Amount"], ["web", 10], ["store", 15], ["web", 25]],
                    {"C2": '=SUMIF(A2:A3,"web",B2:B4)', "C3": '=COUNTIFS(A2:A4,"web",B2:B3,">10")'})
    outcomes = [formula_rule(content, item) for item in _units(content, "shipment.xlsx")]
    assert all(item.state == "not_understood" for item in outcomes)
    assert all("range" in item.reason.casefold() or "rows" in item.reason.casefold() for item in outcomes)


def test_count_and_counta_have_distinct_column_semantics():
    content = _book([["Code", "Amount"], ["x", 10], ["z", None], ["y", 4]],
                    {"C2": "=COUNT(B2:B4)", "C3": "=COUNTA(A2:A4)"})
    outcomes = [formula_rule(content, item) for item in _units(content, "shipment.xlsx")]
    by_formula = {item.measure.name: item for item in outcomes}
    assert all(item.state == "understood" for item in outcomes)
    assert by_formula["count of Amount"].measure.form.parts[0].operation == "count_values"
    assert by_formula["count of Code"].measure.form.parts[0].operation == "count_values"


def test_empty_formula_text_is_refused_for_counta_and_not_an_empty_cell_for_criteria():
    content = _book([["Code", "Amount"], ["x", 10], [None, None], ["y", 4]],
                    {"A3": '=""', "C2": "=COUNTA(A2:A4)", "C3": '=COUNTIF(A2:A4,"<>x")'})
    outcomes = [formula_rule(content, unit) for unit in _units(content, "market.xlsx")
                if unit.name in ("C2", "C3")]
    counta = next(item for item in outcomes if item.state == "not_understood")
    countif = next(item for item in outcomes if item.state == "understood")
    assert "blanks" in counta.reason  # Excel counts the cell that only looks empty, the app's copy does not
    assert countif.measure.form.combine.expression["op"] == "-"
    assert [part.filters[0]["op"] for part in countif.measure.form.parts[1:]] == ["="]


def test_sum_and_average_refuse_mixed_text_and_number_columns():
    content = _book([["Code", "Amount"], ["x", 10], ["y", "unknown"], ["z", 4]],
                    {"C2": "=SUM(B2:B4)", "C3": "=AVERAGE(B2:B4)"})
    outcomes = [formula_rule(content, item) for item in _units(content, "shipment.xlsx")]
    assert all(item.state == "not_understood" for item in outcomes)
    assert all("holds text" in item.reason for item in outcomes)


def test_condition_columns_with_mixed_or_date_values_are_not_understood():
    from datetime import date

    mixed = _book([["Code", "Amount"], ["x", 10], [2, 12], ["y", 4]],
                  {"C2": '=SUMIF(A2:A4,"x",B2:B4)'})
    dated = _book([["Booked", "Amount"], [date(2020, 1, 2), 10], [date(2020, 1, 3), 12]],
                  {"C3": '=SUMIF(A2:A3,">=43832",B2:B3)'})
    results = [formula_rule(content, _units(content, "dated.xlsx")[0])
               for content in (mixed, dated)]
    assert all(item.state == "not_understood" for item in results)


def test_unsupported_formula_families_and_wildcards_remain_not_understood():
    content = _book([["Kind", "Amount"], ["x", 3], ["y", 7]],
                    {"C2": "=OFFSET(B2,0,0)", "C3": "=INDIRECT(\"B2\")", "C4": "=NOW()",
                     "C5": "=SUBTOTAL(9,B2:B3)", "C6": "=AGGREGATE(9,5,B2:B3)",
                     "C8": '=SUMIF(A2:A3,"x*",B2:B3)',
                     "C9": "='[elsewhere.xlsx]Sheet1'!A1", "C10": "=VLOOKUP(\"x\",A2:B3,2,FALSE)",
                     "C11": "=SORT(A2:B3)", "C12": "=SEQUENCE(2)", "C13": "=TODAY()"})
    outcomes = [formula_rule(content, item) for item in _units(content, "sample.xlsx")]
    assert all(item.state == "not_understood" for item in outcomes)


def test_hidden_rows_make_formula_range_not_understood():
    from openpyxl import load_workbook

    content = _book([["Kind", "Amount"], ["x", 3], ["y", 7]], {"C4": "=SUM(B2:B3)"})
    book = load_workbook(BytesIO(content))
    book.active.row_dimensions[3].hidden = True
    saved = BytesIO()
    book.save(saved)
    book.close()
    result = formula_rule(saved.getvalue(), _units(saved.getvalue(), "sample.xlsx")[0])
    assert result.state == "not_understood"
    assert "hidden" in result.reason.casefold()


def test_filtered_rows_make_formula_range_not_understood():
    from openpyxl import load_workbook

    content = _book([["Kind", "Amount"], ["x", 3], ["y", 7]], {"C4": "=SUM(B2:B3)"})
    book = load_workbook(BytesIO(content))
    book.active.auto_filter.ref = "A1:B3"
    saved = BytesIO()
    book.save(saved)
    book.close()
    result = formula_rule(saved.getvalue(), _units(saved.getvalue(), "sample.xlsx")[0])
    assert result.state == "not_understood"
    assert "filtered" in result.reason.casefold()


def test_range_including_a_total_row_is_not_complete_data():
    content = _book([["Kind", "Amount"], ["x", 3], ["y", 7], ["Total", 10]], {"B5": "=SUM(B2:B4)"})
    result = formula_rule(content, _units(content, "sample.xlsx")[0])
    assert result.state == "not_understood"
    assert "B2:B4" in result.reason
    assert "3" in result.reason


def test_heading_row_can_start_a_data_block_below_other_sheet_content():
    content = _book([["Notes"], ["unrelated"], ["Kind", "Amount"], ["x", 3], ["y", 7]],
                    {"B6": "=SUM(B4:B5)"})
    result = formula_rule(content, _units(content, "sample.xlsx")[0])
    assert result.state == "understood"
    assert result.measure.name == "Amount"


def test_arithmetic_follows_formula_cells_to_their_aggregate_inputs():
    from decimal import Decimal

    from autorag.engine.rule_chain import calculate

    content = _book([["Kind", "Amount", "Fees"], ["x", 10, 2], ["y", 7, 1], ["z", 3, 4]],
                    {"B5": "=SUM(B2:B4)", "C5": "=SUM(C2:C4)", "D5": "=B5-C5"})
    units = {item.name: item for item in _units(content, "sample.xlsx")}
    result = formula_rule(content, units["D5"])
    assert result.state == "understood"
    assert len(result.measure.form.parts) == 2
    bind_formula_measure(result.measure, "Charges")
    assert calculate(result.measure.form,
                     lambda text: {(): Decimal(20) if "Amount" in text else Decimal(7)}) == {(): Decimal(13)}


def test_iferror_division_and_round_keep_display_and_zero_semantics():
    content = _book([["Kind", "Amount", "Fees"], ["x", 10, 2], ["y", 7, 1], ["z", 3, 4]],
                    {"D5": "=IFERROR(SUM(B2:B4)/SUM(C2:C4),0)",
                     "E5": "=ROUND(AVERAGE(B2:B4),2)"})
    units = {item.name: item for item in _units(content, "sample.xlsx")}
    quotient = formula_rule(content, units["D5"])
    rounded = formula_rule(content, units["E5"])
    assert quotient.state == rounded.state == "understood"
    assert quotient.measure.form.combine.expression["op"] == "/"
    assert "no_value_at_zero" in quotient.measure.form.notes
    assert rounded.measure.form.combine.round == 2
    assert "round_display_only" in rounded.measure.form.notes


def test_arithmetic_can_combine_aggregate_calls_in_one_cell():
    content = _book([["Kind", "Amount", "Fees"], ["x", 10, 2], ["y", 7, 1], ["z", 3, 4]],
                    {"D5": "=SUM(B2:B4)+SUM(C2:C4)"})
    result = formula_rule(content, _units(content, "sample.xlsx")[0])
    assert result.state == "understood"
    assert len(result.measure.form.parts) == 2
    assert result.measure.form.combine.expression["op"] == "+"


def test_arithmetic_follows_internal_sheet_references_and_finds_cross_sheet_cycles():
    from openpyxl import load_workbook

    content = _book([["Kind", "Amount", "Fees"], ["x", 10, 2], ["y", 7, 1], ["z", 3, 4]],
                    {"B5": "=SUM(B2:B4)", "C5": "=SUM(C2:C4)"})
    book = load_workbook(BytesIO(content))
    summary = book.create_sheet("Summary")
    summary["A1"] = "=Intake!B5-Intake!C5"
    output = BytesIO()
    book.save(output)
    book.close()
    content = output.getvalue()
    units = {item.locator.rsplit("!", 1)[-1]: item for item in _units(content, "sample.xlsx")}
    result = formula_rule(content, units["A1"])
    assert result.state == "understood"
    assert len(result.measure.form.parts) == 2

    book = load_workbook(BytesIO(content))
    book["Summary"]["A1"] = "=Intake!B5"
    book["Intake"]["B5"] = "=Summary!A1"
    output = BytesIO()
    book.save(output)
    book.close()
    content = output.getvalue()
    unit = next(item for item in _units(content, "sample.xlsx") if item.name == "A1")
    result = formula_rule(content, unit)
    assert result.state == "not_understood"
    assert "Summary!A1" in result.reason and "Intake!B5" in result.reason


def test_sumproduct_accepts_only_column_products_and_conditioned_column_products():
    from decimal import Decimal

    content = _book([["Kind", "Rate", "Units"], ["x", 3, 2], ["y", 7, 4], ["x", 5, 3]],
                    {"D2": "=SUMPRODUCT(B2:B4,C2:C4)",
                     "D3": '=SUMPRODUCT((A2:A4="x")*B2:B4)'})
    outcomes = [formula_rule(content, item) for item in _units(content, "sample.xlsx")]
    assert all(item.state == "understood" for item in outcomes)
    assert all(item.measure.form.parts[0].operation == "sum" for item in outcomes)
    assert len(outcomes[0].measure.form.parts[0].columns) == 2
    assert outcomes[1].measure.form.parts[0].filters[0]["op"] == "="
    assert _calculated(outcomes[0], 49) == {(): Decimal(49)}
    assert _calculated(outcomes[1], 8) == {(): Decimal(8)}


def test_repeated_conditional_formula_block_becomes_one_grouped_measure():
    from decimal import Decimal

    content = _book([["Region", "Amount", "Group", "Total"], ["north", 3, "north", None],
                     ["south", 7, "south", None], ["north", 5, "north", None]],
                    {"D2": '=SUMIF($A$2:$A$4,C2,$B$2:$B$4)', "D3": '=SUMIF($A$2:$A$4,C3,$B$2:$B$4)',
                     "D4": '=SUMIF($A$2:$A$4,C4,$B$2:$B$4)'})
    units = _units(content, "sample.xlsx")
    grouped = next(item for item in units if item.name == "D2:D4")
    result = formula_rule(content, grouped)
    assert result.state == "understood"
    assert len(result.measure.form.groups) == 1
    assert result.measure.group_names == ("Region",)
    assert result.grouped_outputs == (("Intake", "D2", "north"), ("Intake", "D3", "south"),
                                      ("Intake", "D4", "north"))
    bind_formula_measure(result.measure, "Shipments")
    assert "GROUP BY [t].[Region]" in result.measure.form.parts[0].text
    from autorag.engine.rule_chain import calculate

    assert calculate(result.measure.form,
                     lambda _query: {("north",): Decimal(8), ("south",): Decimal(7)}) == {
                         ("north",): Decimal(8), ("south",): Decimal(7)}


def test_grouped_saved_outputs_compare_once_per_group_and_check_duplicate_group_cells():
    from decimal import Decimal

    from autorag.engine.rule_chain import Saved, compare
    from autorag.engine.rule_compare import OutputBinding

    formula_content = _book([["Region", "Amount", "Group", "Total"], ["north", 3, "north", None],
                             ["south", 7, "south", None], ["north", 5, "north", None]],
                            {"D2": '=SUMIF($A$2:$A$4,C2,$B$2:$B$4)',
                             "D3": '=SUMIF($A$2:$A$4,C3,$B$2:$B$4)',
                             "D4": '=SUMIF($A$2:$A$4,C4,$B$2:$B$4)'})
    unit = next(item for item in _units(formula_content, "sample.xlsx") if item.name == "D2:D4")
    result = formula_rule(formula_content, unit)
    bind_formula_measure(result.measure, "Shipments")
    result.measure.formula_output_cells = {"north": ("D2", "D4"), "south": ("D3",)}
    saved_content = _book([["Region", "Amount", "Group", "Total"], ["north", 3, "north", 8],
                           ["south", 7, "south", 7], ["north", 5, "north", 8]], {})
    place = Saved("Intake", {
        ("Intake", "D2"): OutputBinding("Amount", "north", "all", (("output_place", "D2"),)),
        ("Intake", "D3"): OutputBinding("Amount", "south", "all", (("output_place", "D3"),)),
        ("Intake", "D4"): OutputBinding("Amount", "north", "all", (("output_place", "D4"),)),
    })
    comparison, count = compare(saved_content, result.measure, place,
                                {("north",): Decimal(8), ("south",): Decimal(7)})
    assert comparison.status == "same_in_all"
    assert count == 3

    stale = _book([["Region", "Amount", "Group", "Total"], ["north", 3, "north", 8],
                   ["south", 7, "south", 7], ["north", 5, "north", 9]], {})
    comparison, count = compare(stale, result.measure, place,
                                {("north",): Decimal(8), ("south",): Decimal(7)})
    assert comparison.status == "differs"
    assert comparison.differences[0].place == "D4"
    assert count == 3


def test_repeated_horizontal_formula_block_groups_by_row_heading_values():
    content = _book([["Region", "Amount", "Units"], ["north", 3, 2], ["south", 7, 1],
                     [None, None, None, "north", "south"]],
                    {"D5": '=SUMIF($A$2:$A$3,D4,$B$2:$B$3)',
                     "E5": '=SUMIF($A$2:$A$3,E4,$B$2:$B$3)'})
    unit = next(item for item in _units(content, "sample.xlsx") if item.name == "D5:E5")
    result = formula_rule(content, unit)
    assert result.state == "understood"
    assert result.measure.group_names == ("Region",)
    assert result.grouped_outputs == (("Intake", "D5", "north"), ("Intake", "E5", "south"))


def test_typed_number_inside_a_repeated_formula_block_is_named_and_refused():
    from openpyxl import load_workbook

    content = _book([["Kind", "Amount", "Total"], ["x", 3, None], ["y", 7, None], ["z", 5, None]],
                    {"C2": "=SUM($B$2:$B$4)", "C4": "=SUM($B$2:$B$4)"})
    book = load_workbook(BytesIO(content))
    book.active["C3"] = 9
    saved = BytesIO()
    book.save(saved)
    book.close()
    units = _units(saved.getvalue(), "sample.xlsx")
    outcomes = [formula_rule(saved.getvalue(), unit) for unit in units]
    assert all(item.state == "not_understood" for item in outcomes)
    assert all("C3" in item.reason for item in outcomes)


def test_excel_table_columns_use_table_headings_and_complete_data_rows():
    from openpyxl import load_workbook
    from openpyxl.worksheet.table import Table

    content = _book([["Kind", "Amount"], ["x", 3], ["y", 7], ["z", 5]], {"C5": "=SUM(Ledger[Amount])"})
    book = load_workbook(BytesIO(content))
    book.active.add_table(Table(displayName="Ledger", ref="A1:B4"))
    saved = BytesIO()
    book.save(saved)
    book.close()
    content = saved.getvalue()
    unit = _units(content, "sample.xlsx")[0]
    result = formula_rule(content, unit)
    assert result.state == "understood"
    assert result.measure.name == "Amount"


def test_old_saved_formula_result_is_reported_as_different():
    from zipfile import ZIP_DEFLATED, ZipFile
    from xml.etree import ElementTree

    from autorag.engine.rule_compare import CalculatedValue, OutputBinding, compare_rule, read_saved_values

    content = _book([["Kind", "Amount"], ["x", 10], ["y", 7], ["z", 3], ["Total", None]],
                    {"B5": "=SUM(B2:B4)"})
    source = BytesIO(content)
    updated = BytesIO()
    with ZipFile(source) as original, ZipFile(updated, "w", ZIP_DEFLATED) as target:
        for item in original.infolist():
            payload = original.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ElementTree.fromstring(payload)
                node = root.find(".//{*}c[@r='B5']/{*}v")
                node.text = "7"
                payload = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
            target.writestr(item, payload)
    binding = OutputBinding("Amount", "", "all")
    saved = read_saved_values(updated.getvalue(), {("Intake", "B5"): binding})
    result = compare_rule(saved.values, (CalculatedValue(binding, 20, "decimal"),))
    assert result.status == "differs"
    assert result.differences[0].saved == 7
    assert result.differences[0].calculated == 20



def test_nothing_behind_a_call_is_dropped_and_a_following_figure_is_part_of_it():
    content = _book([["Kind", "Amount"], ["x", 10], ["y", 7]],
                    {"D2": "=SUM(B2:B3)*2", "D3": "=SUM(B2:B3)+5", "D4": '=SUMIF(A2:A3,"x",B2:B3)/1000',
                     "D5": "=SUM(B2:B3) - MAX(B2:B3)"})
    units = {unit.name: unit for unit in _units(content, "sample.xlsx")}
    for place, sign, number in (("D2", "*", "2"), ("D3", "+", "5"), ("D4", "/", "1000")):
        expression = formula_rule(content, units[place]).measure.form.combine.expression
        assert expression["op"] == sign and expression["right"] == {"const": number}
    assert formula_rule(content, units["D5"]).measure.form.combine.expression["op"] == "-"


def test_a_list_on_another_sheet_and_the_newer_function_names():
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(_book([["Kind", "Amount"], ["x", 10], ["y", 7]], {})))
    other = book.create_sheet("Summary")
    other["B1"] = "=_xlfn.MAXIFS(Intake!B2:B3,Intake!A2:A3,\"x\")"
    output = BytesIO()
    book.save(output)
    content = output.getvalue()
    result = formula_rule(content, _units(content, "sample.xlsx")[0])
    assert result.state == "understood", result.reason
    assert {item[:2] for item in result.ranges} == {("Intake", "B2:B3"), ("Intake", "A2:A3")}


def test_a_total_row_without_the_word_is_noticed_by_its_formula():
    content = _book([["Kind", "Amount"], ["x", 3], ["y", 7], ["all", "=SUM(B2:B3)"]],
                    {"D2": "=SUM(B2:B4)", "D3": "=SUM(B2:B3)"})
    units = {unit.name: unit for unit in _units(content, "sample.xlsx")}
    assert formula_rule(content, units["D2"]).state == "not_understood"
    assert formula_rule(content, units["D3"]).state == "understood"


def test_rows_below_a_gap_make_the_list_end_unclear():
    content = _book([["Kind", "Amount"], ["x", 3], [None, None], ["y", 7]], {"D2": "=SUM(B2:B2)"})
    result = formula_rule(content, _units(content, "sample.xlsx")[0])
    assert result.state == "not_understood" and "B4" in result.reason


def test_a_block_whose_second_condition_moves_is_not_one_grouped_figure():
    content = _book([["Region", "Month", "Amount", "G", "M"], ["n", "jan", 1, "n", "jan"], ["s", "feb", 2, "s", "feb"]],
                    {"F2": "=SUMIFS(C2:C3,A2:A3,D2,B2:B3,E2)", "F3": "=SUMIFS(C2:C3,A2:A3,D3,B2:B3,E3)"})
    result = formula_rule(content, _units(content, "sample.xlsx")[0])
    assert result.grouped_outputs == ()


def test_whole_columns_of_a_list_are_read_and_others_refused():
    rows = [["Channel", "Amount"], ["web", 10], ["store", None], ["web", 25]]
    content = _book(rows, {"D1": "=SUM(B:B)", "D3": "=COUNTA(A:A)-1", "D5": '=COUNTIF(A:A,"web")',
                           "D7": '=COUNTIF(A:A,"<>web")', "D9": '=SUMIF(A:A,"web",B:B)*2'})
    found = {u.name: formula_rule(content, u) for u in _units(content, "whole.xlsx")}
    assert [found[c].state for c in ("D1", "D3", "D5", "D9")] == ["understood"] * 4
    assert found["D7"].state == "not_understood"
    _calculated(found["D1"], 35)
    bind_formula_measure(found["D3"].measure, "Records")
    assert calculate_one(found["D3"], 3) == 3  # three rows and the heading, less one
    below = _book(rows + [["x", None], [None, None], ["note", 5]], {"D1": "=SUM(B:B)"})
    assert formula_rule(below, _units(below, "below.xlsx")[0]).state == "not_understood"


def calculate_one(result, value):
    from decimal import Decimal

    from autorag.engine.rule_chain import calculate

    return calculate(result.measure.form, lambda _query: {(): Decimal(value)})[()]


def test_a_helper_column_is_added_up_from_its_own_columns():
    rows = [["Pieces", "Price", "Total", "Big"]]
    for number, (pieces, price) in enumerate(((2, 5), (30, 1), (40, 2)), 2):
        rows.append([pieces, price, f"=A{number}*B{number}", f"=IF(A{number}>10,1,0)"])
    content = _book(rows, {"F1": "=SUM(C2:C4)", "F3": "=SUM(D2:D4)"})
    found = {u.name: formula_rule(content, u) for u in _units(content, "helper.xlsx") if u.name in ("F1", "F3")}
    assert [c.column for c in found["F1"].measure.form.parts[0].columns] == ["Pieces", "Price"]
    assert found["F3"].measure.form.parts[0].operation == "rows" and found["F3"].measure.form.parts[0].filters
    assert dict(found["F1"].lists)["Intake"] == ("Pieces", "Price")


def test_a_refused_formula_is_titled_by_the_words_beside_it():
    content = _book([["Minutes"], [3]], {"B5": "Average talk time", "C5": "=NOW()"})
    result = formula_rule(content, _units(content, "talk.xlsx")[0])
    assert result.state == "not_understood" and result.measure.label == result.measure.name == "Average talk time"
