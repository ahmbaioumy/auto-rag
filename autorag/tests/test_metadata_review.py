"""The description list: staging, comparison, the admin's choices and their history (POINT-23)."""
import io
import sqlite3

import pytest
from openpyxl import Workbook, load_workbook

from autorag.engine.metadata_compare import compare_rows
from autorag.engine.metadata_contract import MetadataEntry, MetadataField, structural_content_revision
from autorag.engine.metadata_exchange import ExchangeLimits, read_file, write_csv, write_xlsx
from autorag.engine.metadata_review import MetadataReviewService

LIMITS = ExchangeLimits(10_000_000, 50_000_000, 5000, 20000)
OWN = "2024-01-05 12:34:55"


def field(value=None, approved=False):
    return MetadataField(value=value, approved=approved and value is not None)


def entry(name="Call_date", *, place="calls", description="proposal", example=None, value_type="datetime",
          private=False, source="sql-main"):
    return MetadataEntry(item_id=f"{source}:{place}:{name}", source=source, place=place,
        content_revision=structural_content_revision(kind="TABLE", item=name, place=place, value_type=value_type),
        kind="TABLE", value_type=value_type, item=field(name, True), description=field(description),
        example=field(None if private else example), example_kind="sample", unit=field(), code_meanings=field(),
        other_names=field(), state="proposal", origin="ai", private=private)


def csv_rows(text):
    return read_file(text.encode("utf-8"), ".csv", LIMITS)


def review(tmp_path):
    return MetadataReviewService(tmp_path / "review.sqlite", busy_timeout_seconds=5.0)


def seen(service, entries, number=1):
    return service.review(entries)[1].rows[number - 1].comparison_hash


def now(service, entries):
    return service.confirmed_entries(entries)[0].description


def test_the_owners_own_example_is_one_row(tmp_path):
    service, entries = review(tmp_path), (entry(description=None),)
    service.stage_upload(csv_rows(f"name,description,example\nCall_date,voice call start date,{OWN}\n"), entries,
                         actor_id="a")
    row = service.review(entries)[1].rows[0]
    assert (row.group, row.tick_all_eligible) == ("changed", True)
    assert {c.field: c.new for c in row.changes} == {"description": "voice call start date", "example": OWN}
    assert service.submit({1: ("take", row.comparison_hash)}, entries, actor_id="a") == 1
    assert now(service, entries) == field("voice call start date", True)
    assert not service.has_pending_upload()


def test_x_leaves_the_entry_as_it_was_and_a_later_proposal_appears(tmp_path):
    service, entries = review(tmp_path), (entry(), entry("Amount", value_type="int"))
    service.stage_upload(csv_rows("item,description,example\nCall_date,mine,\nAmount,other,\n"), entries, actor_id="a")
    assert service.submit({1: ("keep", seen(service, entries))}, entries, actor_id="a") == 0
    assert now(service, entries) == field("proposal")
    later = (entry(description="a better proposal"), entries[1])
    assert service.confirmed_entries(later)[0].description.value == "a better proposal"


def test_history_is_only_added_to_and_keeps_who_old_and_new(tmp_path):
    service, entries = review(tmp_path), (entry(),)
    for actor, text in (("a", "first"), ("b", "second")):
        service.stage_upload(csv_rows(f"item,description,example\nCall_date,{text},\n"), entries, actor_id=actor,
                             replace=True)
        service.submit({1: ("take", seen(service, entries))}, entries, actor_id=actor)
    with sqlite3.connect(tmp_path / "review.sqlite") as db:
        rows = db.execute("SELECT actor_id,old_value,new_value,decided_at FROM history ORDER BY id").fetchall()
    assert [r[:3] for r in rows] == [("a", "proposal", "first"), ("b", "first", "second")]
    assert all(r[3] for r in rows)


def test_two_admins_restart_and_the_same_click_twice(tmp_path):
    service, entries = review(tmp_path), (entry(), entry("Other"))
    service.stage_upload(csv_rows("item,description,example\nCall_date,x,\nOther,y,\n"), entries, actor_id="a")
    old = seen(service, entries)
    again = review(tmp_path)  # restart between upload and choice
    assert again.has_pending_upload()
    assert again.stage_upload(csv_rows("item,description,example\nOther,z,\n"), entries, actor_id="b") == "replace_required"
    assert again.submit({1: ("take", old)}, entries, actor_id="a") == 1
    assert again.submit({1: ("take", old)}, entries, actor_id="a") == 0  # the same click again
    with pytest.raises(ValueError):
        again.submit({1: ("keep", old)}, entries, actor_id="b")  # the other admin saw the earlier text
    assert now(again, entries).value == "x"


def test_saving_is_all_or_nothing(tmp_path):
    service, entries = review(tmp_path), (entry(), entry("Other"))
    service.stage_upload(csv_rows("item,description,example\nCall_date,x,\nOther,y,\n"), entries, actor_id="a")
    with pytest.raises(ValueError):
        service.submit({1: ("take", seen(service, entries)), 2: ("take", "0" * 64)}, entries, actor_id="a")
    assert now(service, entries).value == "proposal"


def test_removing_a_text_is_its_own_action(tmp_path):
    service, entries = review(tmp_path), (entry(),)
    service.stage_upload(csv_rows("item,description,example\nCall_date,mine,\n"), entries, actor_id="a")
    service.submit({1: ("take", seen(service, entries))}, entries, actor_id="a")
    service.stage_upload(csv_rows("item,description,example\nCall_date,,\n"), entries, actor_id="a")
    row = service.review(entries)[1].rows[0]
    assert row.group == "unchanged" and not row.changes  # an empty cell changes nothing
    service.submit({1: ("clear", row.comparison_hash)}, entries, actor_id="a")
    assert now(service, entries) == field("proposal")


def test_an_untouched_list_stays_valid_after_a_daily_update_and_another_admins_text(tmp_path):
    service = review(tmp_path)
    before = (entry(example="2024-01-05"), entry("Other"))
    exported = write_csv(before, delimiter=";")
    after = (entry(example="2025-02-02"), entry("Other"))  # the data moved on
    rows = read_file(exported, ".csv", LIMITS)
    assert [r.group for r in compare_rows(rows, after).rows] == ["unchanged", "unchanged"]
    service.stage_upload(csv_rows("item,description,example\nOther,by another admin,\n"), after, actor_id="b")
    service.submit({1: ("take", seen(service, after))}, after, actor_id="b")
    assert [r.group for r in compare_rows(rows, service.confirmed_entries(after)).rows] == ["unchanged", "unchanged"]


def test_renamed_column_double_unknown_ambiguous_every_row_is_accounted_for():
    entries = (entry(), entry(place="chats"), entry("Amount", value_type="int"))
    rows = read_file(write_csv((entry("Old_name"), entries[2], entries[2]), delimiter=","), ".csv", LIMITS)
    rows += csv_rows("item,description,example\nCall_date,x,\nNobody,y,\n,,\n")
    result = compare_rows(rows, entries)
    assert [r.group for r in result.rows] == ["outdated", "double", "double", "ambiguous", "unknown", "empty"]
    assert sum(len(found) for found in result.groups.values()) == len(rows)


def test_contradictions_need_an_own_click():
    entries = (entry("Name", value_type="text"), entry("Count", value_type="int"))
    rows = read_file("item,description,example,unit\nName,n,,minutes\nCount,c,many,\n".encode(), ".csv", LIMITS)
    result = compare_rows(rows, entries)
    assert [(r.group, r.reason, r.tick_all_eligible) for r in result.rows] == [
        ("contradicting", "unit_type_conflict", False), ("contradicting", "example_type_conflict", False)]


def test_a_private_example_is_neither_written_nor_kept(tmp_path):
    secret, entries = "maria@example.org", (entry("Mail", value_type="text", private=True),)
    assert secret.encode() not in write_csv(entries, delimiter=",")
    service = review(tmp_path)
    service.stage_upload(csv_rows(f"item,description,example\nMail,their address,{secret}\n"), entries, actor_id="a")
    assert secret.encode() not in (tmp_path / "review.sqlite").read_bytes()
    row = service.review(entries)[1].rows[0]
    assert row.left_out_fields == () and [c.field for c in row.changes] == ["description"]


def test_a_spreadsheet_keeps_001_and_typed_dates_are_checked(tmp_path):
    entries = (entry("Code", value_type="text", example="001"), entry(description=None))
    book = load_workbook(io.BytesIO(write_xlsx(entries)))
    assert book.active["C2"].value == "001"
    typed = Workbook()
    typed.active.append(["item", "description", "example"])
    typed.active.append(["Code", "وصف", "001"])
    import datetime
    typed.active.append(["Call_date", "voice call start date", datetime.datetime(2024, 1, 5, 12, 34, 55)])
    out = io.BytesIO()
    typed.save(out)
    result = compare_rows(read_file(out.getvalue(), ".xlsx", LIMITS), entries)
    assert [r.group for r in result.rows] == ["changed", "changed_by_excel"]
    assert {c.field: c.new for c in result.rows[1].changes}["example"] == OWN


def test_a_leading_zero_lost_in_a_saved_csv_is_not_taken_with_all(tmp_path):
    service, entries = review(tmp_path), (entry(example="002", value_type="str"),)
    service.stage_upload(csv_rows("item,description,example\nCall_date,proposal,2\n"), entries, actor_id="a")
    row = service.review(entries)[1].rows[0]
    assert (row.group, row.tick_all_eligible) == ("changed_by_excel", False)
