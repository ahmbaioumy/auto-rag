import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from autorag.engine.metadata_contract import MetadataEntry, MetadataField, MetadataDecision, MetadataRowDecision, structural_content_revision
from autorag.engine.metadata_review import MetadataReviewService as _MetadataReviewService
from autorag.engine.metadata_inventory import build_inventory
from autorag.engine.metadata_exchange import read_file, ExchangeLimits


def field(value=None, approved=False):
    return MetadataField(value=value, approved=approved)


def entry(item_id="field-1", *, description="proposal", approved=False, private=False, kind="TABLE"):
    item = "revenue" if kind == "RULES" else "Call_date"
    place = "monthly report / revenue" if kind == "RULES" else "dbo.calls.Call_date"
    return MetadataEntry(item_id=item_id, source="sql-main", place=place,
        content_revision=structural_content_revision(kind=kind, item=item, place=place, value_type="text"),
        kind=kind, value_type="text", item=field(item, True), description=field(description, approved),
        example=field("2024-01-05"), example_kind="sample", unit=field(), code_meanings=field(),
        other_names=field(), state="confirmed" if approved else "proposal", origin="admin" if approved else "ai", private=private)


def imported(text="admin wording", item_id="field-1"):
    raw = f"item,description,example,item_id\nCall_date,{text},,{item_id}\n".encode()
    return read_file(raw, ".csv", ExchangeLimits(100000, 100000, 10, 1000), delimiter=",", encoding="utf-8")


def draft(item_id, item, source, place, kind, *, private=False, example=None):
    return MetadataEntry(item_id=item_id, source=source, place=place,
        content_revision=structural_content_revision(kind=kind, item=item, place=place, value_type=None),
        kind=kind, value_type=None, item=field(item, True), description=field(None), example=field(example),
        example_kind="quote" if example else None, unit=field(), code_meanings=field(), other_names=field(),
        state="proposal", origin="ai", private=private)


def make_review(path):
    return _MetadataReviewService(path, busy_timeout_seconds=5.0)


def test_inventory_prefers_admin_then_proposal_and_marks_source_description_unconfirmed():
    text_form = draft("text-1", "term", "doc", "page 1", "TEXT")
    sql_form = draft("sql-field", "col", "sql-main", "dbo.t.col", "TEXT").model_copy(update={
        "description": field("SQL note"), "origin": "source"})
    result = build_inventory((), proposals={"text-1": {"description": "AI wording"},
                                            "sql-field": {"description": "AI wording"}},
        admin_answers={"text-1": {"description": "admin wording"}},
        text_concepts=(text_form, sql_form))
    by_id = {row.item_id: row for row in result}
    assert by_id["text-1"].description.value == "admin wording"
    assert by_id["text-1"].description.approved is True
    assert by_id["sql-field"].description.value == "SQL note"
    assert by_id["sql-field"].description.approved is False
    assert by_id["sql-field"].origin == "source"


def test_inventory_includes_text_and_rules_and_keeps_private_examples_empty():
    rows = build_inventory((), text_concepts=(draft("text-1", "term", "doc", "page 1", "TEXT"),
                                              draft("private-1", "secret", "doc", "page 2", "TEXT",
                                                    private=True, example="hidden")),
                          rule_calculations=(draft("rule-1", "revenue", "rules", "monthly report", "RULES"),))
    assert {row.kind for row in rows} == {"TEXT", "RULES"}
    assert next(row for row in rows if row.item_id == "private-1").example.value is None


def test_review_upload_stages_and_survives_restart_and_requires_replace_confirmation(tmp_path):
    path = tmp_path / "metadata-review.sqlite"
    service = make_review(path)
    service.stage_upload(imported(), (entry(),), actor_id="admin-a")
    assert service.has_pending_upload()
    restarted = make_review(path)
    pending = restarted.pending_rows((entry(),))[0]
    assert pending.changes[0].new == "admin wording"
    assert restarted.stage_upload(imported("replacement"), (entry(),), actor_id="admin-b") == "replace_required"
    assert restarted.stage_upload(imported("replacement"), (entry(),), actor_id="admin-b", replace=True) == "staged"
    assert restarted.pending_rows((entry(),))[0].changes[0].new == "replacement"


def test_review_decisions_are_atomic_idempotent_and_x_preserves_old_state(tmp_path):
    service = make_review(tmp_path / "review.sqlite")
    source = entry(approved=True)
    service.stage_upload(imported(), (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    keep = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="kept_old", value=None),))
    assert service.submit_decisions((keep,), (source,), actor_id="admin-b") == 1
    assert service.submit_decisions((keep,), (source,), actor_id="admin-b") == 0
    saved = service.confirmed_entries((source,))[0]
    assert saved.description.value == "proposal"
    assert saved.description.approved is True


def test_decided_upload_is_released_and_last_click_retry_is_idempotent(tmp_path):
    path = tmp_path / "review.sqlite"
    service = make_review(path)
    source = entry()
    service.stage_upload(imported(), (source,), actor_id="admin-a")
    restarted = make_review(path)
    row = restarted.pending_rows((source,))[0]
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin wording"),))
    assert restarted.submit_decisions((take,), (source,), actor_id="admin-b") == 1
    assert not restarted.has_pending_upload()
    confirmed = restarted.confirmed_entries((source,))[0]
    assert restarted.submit_decisions((take,), (confirmed,), actor_id="admin-b") == 0
    assert restarted.stage_upload(imported("next upload"), (confirmed,), actor_id="admin-c") == "staged"


def test_review_takes_contradicting_row_by_own_click_but_never_bulk(tmp_path):
    service = make_review(tmp_path / "review.sqlite")
    source = entry()
    service.stage_upload(imported("admin wording"), (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin wording"),))
    service.submit_decisions((take,), (source,), actor_id="admin-b")
    assert service.confirmed_entries((source,))[0].description.value == "admin wording"


def test_confirmed_choice_is_not_reused_after_source_structure_changes(tmp_path):
    source = entry()
    service = make_review(tmp_path / "review.sqlite")
    service.stage_upload(imported("admin wording"), (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin wording"),))
    service.submit_decisions((take,), (source,), actor_id="admin-b")
    rebuilt = source.model_copy(update={"content_revision": structural_content_revision(
        kind=source.kind, item=source.item.value, place=source.place, value_type="integer")})
    assert service.confirmed_entries((rebuilt,))[0].description.value == "proposal"


def test_excel_coercion_row_can_be_taken_individually_but_not_in_bulk(tmp_path):
    source = entry()
    book = Workbook()
    book.active.append(["item", "description", "example", "item_id"])
    book.active.append(["Call_date", 5, "", "field-1"])
    stream = io.BytesIO()
    book.save(stream)
    rows = read_file(stream.getvalue(), ".xlsx", ExchangeLimits(100000, 100000, 10, 1000))
    service = make_review(tmp_path / "review.sqlite")
    service.stage_upload(rows, (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    assert row.group == "changed_by_excel" and not row.tick_all_eligible
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="5"),))
    assert service.submit_decisions((take,), (source,), actor_id="admin-b") == 1


def test_review_stale_hash_and_batch_failure_save_nothing(tmp_path):
    service = make_review(tmp_path / "review.sqlite")
    source = entry()
    service.stage_upload(imported(), (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin wording"),))
    changed = entry(description="changed while open")
    with pytest.raises(ValueError, match="out of date"):
        service.submit_decisions((take,), (changed,), actor_id="admin-b")
    assert service.confirmed_entries((source,))[0].description.value == "proposal"


def test_contradicting_row_shows_changes_for_individual_take_and_is_excluded_from_bulk(tmp_path):
    source = entry()
    source = source.model_copy(update={"value_type": "int"})
    service = make_review(tmp_path / "review.sqlite")
    rows = read_file(b"item,description,example,item_id\nCall_date,written as an integer,not-an-integer,field-1\n",
                     ".csv", ExchangeLimits(100000, 100000, 10, 1000), delimiter=",", encoding="utf-8")
    service.stage_upload(rows, (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    assert row.group == "contradicting"
    assert row.changes[0].old == "proposal"
    assert row.changes[0].new == "written as an integer"
    assert row.tick_all_eligible is False
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="written as an integer"),))
    assert service.submit_decisions((take,), (source,), actor_id="admin-b") == 1


def test_batch_decisions_validate_before_any_write(tmp_path):
    service = make_review(tmp_path / "review.sqlite")
    source = entry()
    service.stage_upload(imported(), (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    good = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin wording"),))
    bad = good.model_copy(update={"comparison_hash": "0" * 64})
    with pytest.raises(ValueError):
        service.submit_decisions((good, bad), (source,), actor_id="admin-b")
    assert service.confirmed_entries((source,))[0].description.value == "proposal"


def test_outdated_revision_rows_keep_old_new_and_allow_individual_override(tmp_path):
    source = entry()
    rows = read_file(b"item,description,example,item_id,content_revision\n"
                     b"Call_date,new explanation,,field-1,old-revision\n",
                     ".csv", ExchangeLimits(100000, 100000, 10, 1000), delimiter=",", encoding="utf-8")
    service = make_review(tmp_path / "review.sqlite")
    service.stage_upload(rows, (source,), actor_id="admin-a")
    compared = service.pending_rows((source,))[0]
    assert compared.group == "outdated" and not compared.tick_all_eligible
    assert compared.changes[0].old == "proposal" and compared.changes[0].new == "new explanation"
    choice = MetadataRowDecision(item_id="field-1", comparison_hash=compared.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="new explanation"),))
    service.submit_decisions((choice,), (source,), actor_id="admin-b")
    assert service.confirmed_entries((source,))[0].description.value == "new explanation"


def test_second_admin_cannot_overwrite_a_decision_for_the_same_comparison(tmp_path):
    service = make_review(tmp_path / "review.sqlite")
    source = entry()
    service.stage_upload(imported(), (source,), actor_id="admin-a")
    row = service.pending_rows((source,))[0]
    take = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="taken", value="admin wording"),))
    keep = MetadataRowDecision(item_id="field-1", comparison_hash=row.comparison_hash,
        fields=(MetadataDecision(field_name="description", state="kept_old", value=None),))
    service.submit_decisions((take,), (source,), actor_id="admin-b")
    with pytest.raises(ValueError, match="out of date"):
        service.submit_decisions((keep,), (source,), actor_id="admin-c")
    assert service.confirmed_entries((source,))[0].description.value == "admin wording"
