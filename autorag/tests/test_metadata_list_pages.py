from autorag.ui import metadata_list_view


_TEXT = {
    "METADATA-LIST-TITLE": "Descriptions as a list",
    "METADATA-LIST-UPLOAD": "Upload descriptions", "METADATA-LIST-CSV": "CSV file",
    "METADATA-LIST-EXCEL": "Excel file",
    "METADATA-LIST-INSTRUCTION": "item, description and example; write one plain sentence for each item",
    "METADATA-LIST-OVERRIDE": "Imported text replaces the shown text only after you choose it.",
    "METADATA-LIST-REPLACE": "An undecided upload is already waiting. Replace it with this file?",
    "METADATA-LIST-CONFIRM-REPLACE": "Replace the waiting file",
    "METADATA-LIST-ITEM": "Item", "METADATA-LIST-EXAMPLE": "Example", "METADATA-LIST-CHOOSE": "Choose",
    "METADATA-LIST-TAKE": "Tick: Take new", "METADATA-LIST-KEEP": "X: Keep old",
    "METADATA-LIST-BULK": "Tick and X for all ({scope})", "METADATA-LIST-TAKE-ALL": "Tick all",
    "METADATA-LIST-KEEP-ALL": "X all", "METADATA-LIST-AFFECTED": "{count} affected",
    "METADATA-LIST-SAVE": "Save my choice", "METADATA-LIST-CHANGED": "changed: {count}",
    "METADATA-LIST-UNCHANGED": "unchanged: {count}", "METADATA-LIST-TO-CHECK": "to check: {count}",
    "METADATA-LIST-NOT-FOUND": "not found: {count}", "METADATA-LIST-EMPTY": "empty: {count}",
    "METADATA-LIST-FIELD-DESCRIPTION": "Description", "METADATA-LIST-FIELD-EXAMPLE": "Example",
    "METADATA-LIST-FIELD-UNIT": "Unit", "METADATA-LIST-FIELD-CODE_MEANINGS": "Code meanings",
    "METADATA-LIST-FIELD-OTHER_NAMES": "Other names", "METADATA-LIST-PAGES": "Description list pages",
    "METADATA-LIST-OLD": "Old: {text}", "METADATA-LIST-NEW": "New: {text}",
    "METADATA-LIST-OLD-HEADING": "Old", "METADATA-LIST-NEW-HEADING": "New",
    "METADATA-LIST-PLAIN": "Descriptions are only used after you save your choice.",
    "METADATA-LIST-REPLACES-OWN": "This replaces your own text.",
    "METADATA-LIST-SAVED": "Saved choices: {count} rows taken.",
    "METADATA-LIST-SCOPE-PAGE": "this page", "METADATA-LIST-SCOPE-ALL": "all pages",
}


def say(key, **values):
    return _TEXT[key].format(**values)


def test_list_upload_page_has_downloads_upload_and_plain_sentence_instruction():
    html = metadata_list_view.upload_page("/admin/metadata-list", "token", say)
    assert 'type="file"' in html
    assert 'aria-label' not in html
    assert "csv" in html.lower() and "xlsx" in html.lower()
    saved = metadata_list_view.upload_page("/admin/metadata-list", "token", say, saved=2)
    assert 'role="status"' in saved and "2 rows taken" in saved


def test_comparison_page_shows_old_new_counts_unselected_accessible_controls_and_summary():
    data = {"rows": [{"item_id": "col-1", "comparison_hash": "a" * 64, "item": "Call_date",
                      "old": "old meaning", "new": "new meaning", "example": "2024-01-05",
                      "group": "changed", "reason": None, "eligible": True,
                      "changes": [{"field": "description", "old": "old meaning", "new": "new meaning"}]}],
            "counts": {"changed": 1, "unchanged": 0, "to_check": 0, "not_found": 0, "empty": 0},
            "page": 1, "pages": 1, "selected_count": 0, "eligible_count": 1}
    html = metadata_list_view.review_page(data, "token", say)
    assert "old meaning" in html and "new meaning" in html
    assert "Description" in html
    assert 'checked' not in html
    assert "changed: 1" in html and "Save my choice" in html
    assert 'value="kept_old"' in html and "X: Keep old" in html
    assert 'value="cleared"' not in html


def test_check_rows_render_with_reason_and_bulk_scope():
    data = {"rows": [{"item_id": "bad", "comparison_hash": "b" * 64, "item": "Code",
                      "old": "A=Open", "new": "A=Closed", "example": "A", "group": "contradicting",
                      "reason": "Code meaning conflict", "eligible": False,
                      "changes": [{"field": "description", "old": "A=Open", "new": "A=Closed"}]}],
            "counts": {"changed": 0, "unchanged": 0, "to_check": 1, "not_found": 0, "empty": 0},
            "page": 1, "pages": 1, "selected_count": 0, "bulk_scope": "current_page"}
    html = metadata_list_view.review_page(data, "token", say)
    assert "Code meaning conflict" in html
    assert "this page" in html
    assert "Tick: Take new" in html and "X: Keep old" in html
