"""The pages of the description list: nothing preselected, escaped, one red button, the upload read without a package."""
from autorag.engine.loop_string_values import load
from autorag.ui.metadata_list_pages import _parts
from autorag.ui.metadata_list_view import review_page, upload_page


def t(key, **values):
    return load()[key].format(**values)


ROW = {"row_number": 1, "comparison_hash": "a" * 64, "group": "changed", "item": "<b>", "place": "calls",
       "takable": True, "own": True, "example": "001",
       "changes": [{"field": "unit", "old": None, "new": "<script>", "replaces_own_text": False}]}


def test_review_page_is_escaped_unticked_and_has_one_red_button():
    html = review_page({"rows": [ROW], "counts": {"changed": 1}, "eligible_count": 1, "sources": (None,)}, "tok", t)
    assert "<script>" not in html and "<b>" not in html and " checked" not in html
    assert html.count('value="take"') == 2 and html.count('value="keep"') == 2 and html.count('value="clear"') == 1
    assert html.count("<button") - html.count('class="secondary"') == 1
    assert t("METADATA-LIST-EFFECT-UNIT") in html


def test_upload_page_names_a_download_for_each_source():
    html = upload_page({"sources": (None, "web-a")}, "tok", t)
    assert "export.xlsx?source=web-a" in html and 'enctype="multipart/form-data"' in html


def test_the_upload_form_is_read_with_the_standard_library():
    body = (b'--x\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\ntok\r\n--x\r\n'
            b'Content-Disposition: form-data; name="file"; filename="a.csv"\r\nContent-Type: text/csv\r\n\r\n'
            b'item;description\r\nx;\xd9\x88\r\n--x--\r\n')
    fields, file = _parts("multipart/form-data; boundary=x", body)
    assert fields == {"csrf_token": "tok"}
    assert file == ("a.csv", b"item;description\r\nx;\xd9\x88")
