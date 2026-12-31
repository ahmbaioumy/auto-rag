"""The pages of the description list: nothing preselected, escaped, one red button, the upload read without a package."""
from autorag.engine.admin_review import ReviewRow
from autorag.engine.loop_string_values import load
from autorag.ui.metadata_list_pages import _parts
from autorag.ui.metadata_list_view import review_page, upload_page


def t(key, **values):
    return load()[key].format(**values)


ROW = ReviewRow(item_id="1", name="<b> in calls", value="<script>", effect="Kept as the unit of this column.",
                evidence="001", proposal="take", unused=True, later=True, source_revision="a" * 16)


def test_review_page_is_escaped_unticked_and_has_one_red_button():
    html = review_page({"rows": [ROW], "shown_ids": ["1"], "counts": {"changed": 1}, "sources": (None,)}, "tok", t)
    assert "<script>" not in html.replace('<script src="/static/admin-review.js" defer></script>', "")
    assert "<b>" not in html and " checked" not in html
    assert html.count('value="accept"') == 2 and html.count('value="cross"') == 2  # the row and the head
    main = html.split("<details><summary>" + t("METADATA-LIST-ANOTHER"))[0]
    assert main.count("<button") - main.count('class="secondary') == 1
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
