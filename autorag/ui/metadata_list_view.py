"""Escaped, keyboard-operable description list pages."""
from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping

from autorag.ui.admin_review_view import render_review

BASE = "/admin/metadata-list"
QUESTIONS = "/admin/build-review"


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def _notes(notes: Any) -> str:
    return "".join('<p class="notice" role="{}">{}</p>'.format(role, _e(text)) for role, text in notes)


def _back(t: Callable[..., str]) -> str:
    return '<p><a href="{}">{}</a></p>'.format(QUESTIONS, _e(t("METADATA-LIST-TO-QUESTIONS")))


def upload_form(data: Mapping[str, Any], csrf: str, t: Callable[..., str], *, main: bool) -> str:
    """The two downloads and the upload. `main`: the upload button is the page's one red button."""
    links = []
    for source in data.get("sources", (None,)):
        query = "" if source is None else "?source=" + _e(source)
        name = "" if source is None else " ({})".format(_e(source))
        links.append('<p><a href="{0}/export.xlsx{1}">{2}</a>{4} &#183; <a href="{0}/export.csv{1}">{3}</a></p>'.format(
            BASE, query, _e(t("METADATA-LIST-EXCEL")), _e(t("METADATA-LIST-CSV")), name))
    replace = '<p><label><input type="checkbox" name="replace" value="yes" required> {}</label></p>'.format(
        _e(t("METADATA-LIST-CONFIRM-REPLACE"))) if data.get("replace") else ""
    return ('<h2>{}</h2>{}<h2>{}</h2><form method="post" enctype="multipart/form-data" action="{}/upload">'
            '<input type="hidden" name="csrf_token" value="{}">{}<p><label for="metadata-file">{}</label> '
            '<input id="metadata-file" name="file" type="file" accept=".csv,.xlsx" required></p><p>{}</p>'
            '<button type="submit"{}>{}</button></form>').format(
        _e(t("METADATA-LIST-STEP-DOWNLOAD")), "".join(links), _e(t("METADATA-LIST-STEP-UPLOAD")), BASE, _e(csrf), replace,
        _e(t("METADATA-LIST-FILE")), _e(t("METADATA-LIST-OVERRIDE")), "" if main else ' class="secondary"',
        _e(t("METADATA-LIST-UPLOAD")))


def upload_page(data: Mapping[str, Any], csrf: str, t: Callable[..., str], *, notes: Any = ()) -> str:
    return '<section class="metadata-list"><h1>{}</h1>{}<p>{}</p>{}{}</section>'.format(
        _e(t("METADATA-LIST-TITLE")), _notes(notes), _e(t("METADATA-LIST-INSTRUCTION")),
        upload_form(data, csrf, t, main=True), _back(t))


def review_page(data: Mapping[str, Any], csrf: str, t: Callable[..., str], *, notes: Any = ()) -> str:
    counts = "".join('<li>{}</li>'.format(_e(t("METADATA-LIST-" + key, count=data["counts"].get(name, 0))))
                     for name, key in (("changed", "CHANGED"), ("unchanged", "UNCHANGED"), ("to_check", "TO-CHECK"),
                                       ("not_found", "NOT-FOUND"), ("empty", "EMPTY")))
    shown = render_review(data["rows"], data["shown_ids"], data.get("staged", {}), action=BASE + "/decide", csrf=csrf,
                          t=t, page=data.get("page", 1), pages=data.get("pages", 1), changed=data.get("changed", ()))
    return ('<section class="metadata-list"><h1>{}</h1>{}<ul class="metadata-counts">{}</ul><p>{}</p>{}'
            '<details><summary>{}</summary>{}</details>{}</section>').format(
        _e(t("METADATA-LIST-TITLE")), _notes(notes), counts, _e(t("METADATA-LIST-PLAIN")), shown,
        _e(t("METADATA-LIST-ANOTHER")), upload_form(data, csrf, t, main=False), _back(t))
