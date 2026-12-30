"""Focused safety and row-accounting tests for metadata exchange."""

from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from autorag.engine.metadata_contract import MetadataDecision, MetadataEntry, MetadataField, MetadataRowDecision, structural_content_revision
from autorag.engine.metadata_exchange import ExchangeLimits, MetadataExchangeError, csv_delimiter_from_settings, reason_text, read_file, write_csv, write_xlsx
from autorag.engine.metadata_compare import compare_rows, validate_decision


LIMITS = ExchangeLimits(packed_bytes=2_000_000, unpacked_bytes=8_000_000, rows=2_000, text_chars=20_000)


def field(value=None, approved=False):
    return MetadataField(value=value, approved=approved)


def entry(item="Call_date", *, item_id="id-a", source="sql-a", place="dbo.calls.Call_date", revision="rev-a",
          description="voice call start date", example="2024-01-05 12:34:55", private=False, origin="source", kind="TABLE",
          description_approved=False):
    return MetadataEntry(item_id=item_id, source=source, place=place, content_revision=revision, kind=kind, value_type=None,
                         item=field(item, True), description=field(description, description_approved), example=field(example),
                         example_kind="sample", unit=field(), code_meanings=field(), other_names=field(),
                         state="proposal", origin=origin, private=private)


@pytest.mark.parametrize("suffix,writer", [(".csv", write_csv), (".xlsx", write_xlsx)])
def test_round_trip_unicode_leading_zero_dangerous_prefixes_and_lines(suffix, writer):
    source = entry(item="001", description="مرحبا Grüße\nsecond line", example="=formula-like text\n+kept")
    content = writer((source,), delimiter=";" if suffix == ".csv" else None) if suffix == ".csv" else writer((source,))
    imported = read_file(content, suffix, LIMITS, delimiter=";" if suffix == ".csv" else None,
                         encoding="utf-8-sig" if suffix == ".csv" else None)
    assert imported[0].values["item"] == "001"
    assert imported[0].values["description"] == "مرحبا Grüße\nsecond line"
    assert imported[0].values["example"] == "=formula-like text\n+kept"


def test_formula_cells_and_macro_container_are_refused_even_when_named_xlsx():
    book = Workbook()
    book.active.append(["item", "description", "example"])
    book.active.append(["Name", "desc", "=1+1"])
    stream = io.BytesIO()
    book.save(stream)
    with pytest.raises(MetadataExchangeError, match="formula"):
        read_file(stream.getvalue(), ".xlsx", LIMITS)

    typed = Workbook()
    typed.active.append(["item", "description", "example"])
    typed.active.append([1, "number was coerced", ""])
    typed_stream = io.BytesIO()
    typed.save(typed_stream)
    converted = read_file(typed_stream.getvalue(), ".xlsx", LIMITS)
    assert converted[0].values["item"] == "1"
    assert converted[0].changed_by_excel == ("item",)

    macro = io.BytesIO()
    with zipfile.ZipFile(macro, "w") as archive:
        archive.writestr("xl/vbaProject.bin", b"macro")
    with pytest.raises(MetadataExchangeError, match="macro"):
        read_file(macro.getvalue(), ".xlsx", LIMITS)


def test_size_limits_encoding_delimiter_and_text_limit_fail_closed():
    data = write_csv((entry(),), delimiter=";")
    loaded = read_file(data, ".csv", LIMITS, delimiter=";", encoding="utf-8")
    assert loaded[0].values["item"] == "Call_date"
    with pytest.raises(MetadataExchangeError, match="packed size"):
        read_file(data, ".csv", ExchangeLimits(1, 100, 10, 100))
    with pytest.raises(MetadataExchangeError, match="text limit"):
        read_file(data, ".csv", ExchangeLimits(100_000, 100_000, 10, 2), delimiter=";", encoding="utf-8")
    with pytest.raises(MetadataExchangeError, match="encoding unclear"):
        read_file(b"\xff", ".csv", LIMITS)
    with pytest.raises(MetadataExchangeError, match="heading row"):
        read_file(b"", ".csv", LIMITS)

    expanded = io.BytesIO()
    with zipfile.ZipFile(expanded, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/large.bin", "x" * 20_000)
    with pytest.raises(MetadataExchangeError, match="unpacked size"):
        read_file(expanded.getvalue(), ".xlsx", ExchangeLimits(100_000, 1_000, 10, 100))


def test_private_rows_are_reported_left_out_without_private_values():
    content = write_csv((entry(private=True, example="sensitive-value"),), delimiter=";")
    assert b"sensitive-value" not in content and b"Call_date" in content
    imported = read_file(content, ".csv", LIMITS, delimiter=";", encoding="utf-8-sig")
    assert imported[0].values["item_id"] == "id-a"
    assert "sensitive-value" not in repr(imported[0].values)
    result = compare_rows(imported, (entry(private=True),))
    assert result.rows[0].group == "unchanged"
    assert result.rows[0].left_out_fields == ("example",)


def test_accounting_identity_ambiguity_duplicates_stale_own_text_and_forged_confirmation():
    entries = (entry(source="sql-a", place="dbo.calls.Call_date", origin="admin", description_approved=True),
               entry(item_id="id-b", source="table-b", place="b.Call_date"),
               entry(item="old_name", item_id="id-c", source="pdf", place="page:4", kind="TEXT"),
               entry(item="margin_total", item_id="id-d", source="rules", place="monthly report", kind="RULES"))
    data = ("item,description,example,item_id,source,place,content_revision,kind,state\n"
            "Call_date,voice start date,,id-a,sql-a,dbo.calls.Call_date,rev-a,TABLE,confirmed\n"
            "Call_date,ambiguous,, ,,, ,TABLE,confirmed\n"
            "new item,unknown,, ,,, ,TABLE,confirmed\n"
            "old_name,renamed,,id-c,pdf,page:4,rev-old,TEXT,confirmed\n"
            "margin_total,report calculation,,id-d,rules,monthly report,rev-a,RULES,confirmed\n"
            "Call_date,second duplicate,,id-a,sql-a,dbo.calls.Call_date,rev-a,TABLE,confirmed\n").encode()
    rows = read_file(data, ".csv", LIMITS, delimiter=",", encoding="utf-8")
    comparison = compare_rows(rows, entries)
    assert len(comparison.rows) == len(rows) == sum(map(len, comparison.groups.values()))
    assert [row.group for row in comparison.rows] == ["double", "ambiguous", "unknown", "outdated", "changed", "double"]
    assert not comparison.rows[0].tick_all_eligible
    assert comparison.rows[4].tick_all_eligible is True
    assert all(row.group != "confirmed" for row in comparison.rows)


def test_same_name_three_tables_ambiguous_and_1500_rows_all_accounted():
    entries = tuple(entry(item="same", item_id=f"id-{index}", source=f"source-{index}", place=f"table-{index}.same")
                    for index in range(3))
    ambiguous = read_file(b"item,description,example\nsame,desc,\n", ".csv", LIMITS, delimiter=",", encoding="utf-8")
    assert compare_rows(ambiguous, entries).rows[0].group == "ambiguous"
    qualified = read_file(b"item,description,example,source,table\nsame,desc,,source-1,table-1.same\n",
                          ".csv", LIMITS, delimiter=",", encoding="utf-8")
    assert compare_rows(qualified, entries).rows[0].group == "changed"
    bulk = b"item,description,example\n" + b"absent,unknown,\n" * 1_500
    rows = read_file(bulk, ".csv", LIMITS, delimiter=",", encoding="utf-8")
    comparison = compare_rows(rows, ())
    assert len(rows) == 1_500
    assert len(comparison.groups["unknown"]) == 1_500
    assert sum(len(group) for group in comparison.groups.values()) == 1_500


def test_unit_spelling_is_only_a_hint_and_stale_admin_decision_is_rejected():
    source = entry()
    source = source.model_copy(update={"unit": field("UTC")})
    rows = read_file(b"item,description,example,item_id,unit\nCall_date,, ,id-a,local time\n",
                     ".csv", LIMITS, delimiter=",", encoding="utf-8")
    comparison = compare_rows(rows, (source,))
    assert comparison.rows[0].group == "changed"
    assert comparison.rows[0].reason is None
    decision = MetadataRowDecision(item_id="id-a", comparison_hash="0" * 64,
                                   fields=(MetadataDecision(field_name="description", state="taken", value="new"),))
    with pytest.raises(ValueError, match="out of date"):
        validate_decision(decision, comparison.rows[0])


def test_excel_numbers_dates_and_booleans_are_read_as_visible_text_and_flagged():
    from datetime import datetime
    book = Workbook()
    book.active.append(["item", "description", "example", "item_id", "unit"])
    book.active.append(["Call_date", 5, datetime(2024, 1, 5, 12, 34, 55), "id-a", True])
    stream = io.BytesIO()
    book.save(stream)
    row = read_file(stream.getvalue(), ".xlsx", LIMITS)[0]
    assert row.values["description"] == "5"
    assert row.values["example"].startswith("2024-01-05 12:34:55")
    assert row.values["unit"] == "yes"
    assert row.changed_by_excel == ("description", "example", "unit")

    formatted = Workbook()
    formatted.active.append(["item", "description", "example"])
    formatted.active.append(["Call_date", 5, ""])
    formatted.active["B2"].number_format = "0.00"
    formatted.active["C2"] = 1
    formatted.active["C2"].number_format = "000"
    formatted_stream = io.BytesIO()
    formatted.save(formatted_stream)
    formatted_row = read_file(formatted_stream.getvalue(), ".xlsx", LIMITS)[0]
    assert formatted_row.values["description"] == "5.00"
    assert formatted_row.values["example"] == "001"
    assert "example" in formatted_row.changed_by_excel


def test_private_file_flag_is_ignored_and_private_export_keeps_identity_and_safe_description():
    source = entry(private=True, description="start date", example="private-secret")
    data = write_csv((source,), delimiter=";")
    assert b"id-a" in data and b"sql-a" in data and b"start date" in data
    assert b"private-secret" not in data
    assert b"Example omitted because this item is private." in data
    imported = read_file(data, ".csv", LIMITS, delimiter=";", encoding="utf-8-sig")[0]
    assert imported.values["item"] == "Call_date"
    assert imported.values["item_id"] == "id-a"
    assert imported.values["description"] == "start date"
    # A forged file flag cannot grant or change privacy.
    forged = read_file(b"item,description,example,item_id,private\nCall_date,new,,id-a,true\n",
                       ".csv", LIMITS, delimiter=",", encoding="utf-8")[0]
    assert forged.private is False and forged.values["description"] == "new"


def test_private_value_is_checked_across_description_and_reported_when_removed():
    data = write_csv((entry(private=True, description="contains secret marker", example="secret marker"),), delimiter=";")
    assert b"secret marker" not in data
    assert b"matching private text removed" in data


def test_csv_export_uses_utf8_bom_and_empty_trailing_excel_rows_are_ignored():
    data = write_csv((entry(description="مرحبا Grüße"),), delimiter=";")
    assert data.startswith(b"\xef\xbb\xbf")
    workbook = load_workbook(io.BytesIO(write_xlsx((entry(),))))
    assert workbook.active.column_dimensions["D"].hidden
    workbook.close()
    book = Workbook()
    book.active.append(["item", "description", "example"])
    book.active.append(["Call_date", "desc", ""])
    book.active.append([None, None, None])
    stream = io.BytesIO()
    book.save(stream)
    rows = read_file(stream.getvalue(), ".xlsx", LIMITS)
    assert len(rows) == 2
    assert compare_rows(rows, (entry(),)).rows[1].group == "empty"


def test_multiple_filled_sheets_require_explicit_selection():
    book = Workbook()
    book.active.title = "one"
    book.active.append(["item", "description", "example"])
    book.active.append(["a", "first", ""])
    second = book.create_sheet("two")
    second.append(["item", "description", "example"])
    second.append(["b", "second", ""])
    stream = io.BytesIO()
    book.save(stream)
    with pytest.raises(MetadataExchangeError, match="sheet"):
        read_file(stream.getvalue(), ".xlsx", LIMITS)


def test_excel_coercion_and_present_entry_mutation_disable_bulk_tick_and_stale_hash():
    book = Workbook()
    book.active.append(["item", "description", "example", "item_id"])
    book.active.append(["Call_date", 5, "", "id-a"])
    stream = io.BytesIO()
    book.save(stream)
    imported = read_file(stream.getvalue(), ".xlsx", LIMITS)
    compared = compare_rows(imported, (entry(),)).rows[0]
    assert compared.group == "changed_by_excel"
    assert not compared.tick_all_eligible
    changed_present = entry(description="changed while comparison was open")
    refreshed = compare_rows(imported, (changed_present,)).rows[0]
    decision = MetadataRowDecision(item_id="id-a", comparison_hash=compared.comparison_hash,
                                   fields=(MetadataDecision(field_name="description", state="taken", value="new"),))
    with pytest.raises(ValueError, match="out of date"):
        validate_decision(decision, refreshed)


def test_explicit_clearing_is_distinct_from_empty_import_cell():
    decision = MetadataDecision(field_name="description", state="cleared", value=None)
    assert decision.state == "cleared"
    with pytest.raises(ValueError, match="Choose text"):
        MetadataDecision(field_name="description", state="taken", value="")
    with pytest.raises(ValueError):
        MetadataDecision(field_name="item", state="taken", value="renamed")


def test_settings_are_read_in_megabytes_and_unknown_ids_are_outdated():
    from autorag.engine.metadata_exchange import limits_from_settings

    class Settings:
        def engine_setting(self, section, name):
            values = {
                "largest_file_for_descriptions_mb": 3,
                "largest_unpacked_description_file_mb": 7,
                "largest_description_list_rows": 12,
                "largest_description_text_characters": 99,
                "regional_csv_delimiter": ";",
            }
            assert section == "metadata_exchange"
            return values[name]

    assert limits_from_settings(Settings()) == ExchangeLimits(3_000_000, 7_000_000, 12, 99)
    assert csv_delimiter_from_settings(Settings()) == ";"
    rows = read_file(b"item,description,example,item_id\nmissing,desc,,not-known\n",
                     ".csv", LIMITS, delimiter=",", encoding="utf-8")
    assert compare_rows(rows, ()).rows[0].group == "outdated"


def test_code_meaning_conflict_is_proven_only_for_matching_item_scope():
    source = entry().model_copy(update={"code_meanings": field("A=active")})
    rows = read_file(b"item,description,example,item_id,source,place,code_meanings\n"
                     b"Call_date,, ,id-a,sql-a,dbo.calls.Call_date,A=closed\n",
                     ".csv", LIMITS, delimiter=",", encoding="utf-8")
    compared = compare_rows(rows, (source,)).rows[0]
    assert compared.group == "contradicting"
    assert compared.reason == "code_meaning_conflict"
    assert not compared.tick_all_eligible


def test_dangerous_prefix_after_blanks_and_renamed_name_heading_round_trip():
    source = entry(example="\tplain text")
    exported = write_csv((source,), delimiter=",")
    imported = read_file(exported, ".csv", LIMITS, delimiter=",", encoding="utf-8-sig")
    assert imported[0].values["example"] == "\tplain text"
    source = entry(example=" \t-typed as text")
    imported = read_file(write_csv((source,), delimiter=","), ".csv", LIMITS, delimiter=",", encoding="utf-8-sig")
    assert imported[0].values["example"] == " \t-typed as text"
    marker = "\u2063=visible text"
    imported_marker = read_file(write_csv((entry(example=marker),), delimiter=";"), ".csv", LIMITS,
                                delimiter=";", encoding="utf-8-sig")
    assert imported_marker[0].values["example"] == marker
    renamed_heading = b"name,description,example\nCall_date,start date,\n"
    row = read_file(renamed_heading, ".csv", LIMITS, delimiter=",", encoding="utf-8")[0]
    assert row.values["item"] == "Call_date"


def test_known_id_cannot_move_scope_or_rename_source_item():
    rows = read_file(b"item,description,example,item_id,source,place\n"
                     b"Other,, ,id-a,sql-a,dbo.calls.Call_date\n",
                     ".csv", LIMITS, delimiter=",", encoding="utf-8")
    comparison = compare_rows(rows, (entry(),)).rows[0]
    assert comparison.group == "outdated"
    assert comparison.reason == "item_name_changed"


def test_confirmed_field_replacement_is_reported_per_field():
    source = entry(description_approved=True)
    rows = read_file(b"item,description,example,item_id\nCall_date,new explanation,,id-a\n",
                     ".csv", LIMITS, delimiter=",", encoding="utf-8")
    compared = compare_rows(rows, (source,)).rows[0]
    assert compared.changes[0].field == "description"
    assert compared.changes[0].replaces_own_text
    valid = MetadataRowDecision(item_id="id-a", comparison_hash=compared.comparison_hash,
                                fields=(MetadataDecision(field_name="description", state="taken", value="new explanation"),))
    validate_decision(valid, compared)
    forged = valid.model_copy(update={"fields": (MetadataDecision(field_name="description", state="taken", value="other text"),)})
    with pytest.raises(ValueError, match="does not match"):
        validate_decision(forged, compared)


def test_example_type_conflict_is_a_proven_contradiction():
    source = entry().model_copy(update={"value_type": "int"})
    rows = read_file(b"item,description,example,item_id\nCall_date,,not-a-number,id-a\n",
                     ".csv", LIMITS, delimiter=",", encoding="utf-8")
    compared = compare_rows(rows, (source,)).rows[0]
    assert compared.group == "contradicting"
    assert compared.reason == "example_type_conflict"
    assert not compared.tick_all_eligible
    assert reason_text("example_type_conflict") == "The example cannot be converted to the source item type."


def test_structural_revision_ignores_examples_and_changes_with_item_structure():
    revision = structural_content_revision(kind="TABLE", item="Call_date", place="dbo.calls.Call_date", value_type="datetime")
    assert revision == structural_content_revision(kind="TABLE", item="Call_date", place="dbo.calls.Call_date", value_type="datetime")
    assert revision != structural_content_revision(kind="TABLE", item="Other", place="dbo.calls.Other", value_type="datetime")
