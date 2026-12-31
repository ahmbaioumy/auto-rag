"""Escaped, keyboard-operable description list pages."""
from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping

BASE = "/admin/metadata-list"
QUESTIONS = "/admin/build-review"
MARKS = {"take": "\u2713", "keep": "\u2717"}  # a sign beside the words: never colour alone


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


def _value(t: Callable[..., str], field: str, text: Any, effect: bool) -> str:
    said = '<p class="metadata-value"><strong>{}:</strong> {}</p>'.format(
        _e(t("METADATA-LIST-FIELD-" + field.upper())), _e(text) if text else _e(t("METADATA-LIST-NOTHING")))
    if effect and field in ("unit", "code_meanings", "other_names"):
        said += '<p class="metadata-effect">{}</p>'.format(_e(t("METADATA-LIST-EFFECT-" + field.upper())))
    return said


def _radio(name: str, value: str, label: str, about: str) -> str:
    return ('<label class="choice-button"><input type="radio" name="{}" value="{}" aria-label="{}"> '
            '<span aria-hidden="true">{}</span> {}</label>').format(
        _e(name), _e(value), _e(label + ": " + about), MARKS.get(value, ""), _e(label))


def _row(row: Mapping[str, Any], t: Callable[..., str]) -> str:
    number, item = row["row_number"], row.get("item", "")
    old = new = ""
    for change in row.get("changes", ()):
        old += _value(t, change["field"], change.get("old"), False)
        new += _value(t, change["field"], change.get("new"), True)
    if not row.get("changes"):
        old = _value(t, "description", row.get("description"), False)
        new = '<p>{}</p>'.format(_e(t("METADATA-LIST-NO-CHANGE")))
    notes = ""
    if row.get("reason"):
        notes += '<p class="notice">{}</p>'.format(_e(row["reason"]))
    if any(change.get("replaces_own_text") for change in row.get("changes", ())):
        notes += '<p class="notice">{}</p>'.format(_e(t("METADATA-LIST-REPLACES-OWN")))
    if row.get("private"):
        notes += '<p class="notice">{}</p>'.format(_e(t("METADATA-EXCHANGE-PRIVATE-EXAMPLE-OMITTED")))
    if row.get("chosen"):
        notes += '<p class="works">{}</p>'.format(_e(t("METADATA-LIST-CHOSEN-" + row["chosen"].upper())))
    name = "row:{}".format(number)
    options = ""
    if row.get("takable"):
        options += _radio(name, "take", t("METADATA-LIST-TAKE"), item) + _radio(name, "keep", t("METADATA-LIST-KEEP"), item)
    if row.get("own"):
        options += _radio(name, "clear", t("METADATA-LIST-CLEAR"), item)
    if options:
        options = '<fieldset><legend class="sr-only">{}</legend>{}</fieldset>'.format(_e(item), options)
    hidden = '<input type="hidden" name="hash:{}" value="{}">'.format(number, _e(row["comparison_hash"]))
    cell = lambda key, body: '<td data-label="{}">{}</td>'.format(_e(t(key)), body)
    where = " " + t("METADATA-LIST-WHERE", place=row["place"]) if row.get("place") else ""
    return '<tr data-group="{}"><th scope="row">{}<small>{}</small>{}</th>{}{}{}{}</tr>'.format(
        _e(row["group"]), _e(item), _e(where), notes, cell("METADATA-LIST-OLD-HEADING", old),
        cell("METADATA-LIST-NEW-HEADING", new),
        cell("METADATA-LIST-EXAMPLE", '<p>{}</p>'.format(_e(row.get("example")))),
        cell("METADATA-LIST-CHOOSE", hidden + options))


def review_page(data: Mapping[str, Any], csrf: str, t: Callable[..., str], *, notes: Any = ()) -> str:
    counts = "".join('<li>{}</li>'.format(_e(t("METADATA-LIST-" + key, count=data["counts"].get(name, 0))))
                     for name, key in (("changed", "CHANGED"), ("unchanged", "UNCHANGED"), ("to_check", "TO-CHECK"),
                                       ("not_found", "NOT-FOUND"), ("empty", "EMPTY")))
    scope = t("METADATA-LIST-SCOPE-ALL" if data.get("bulk_scope") == "all_pages" else "METADATA-LIST-SCOPE-PAGE")
    affected = data.get("eligible_count", 0)
    bulk = '<fieldset class="metadata-bulk"><legend>{}</legend>{}{}</fieldset>'.format(
        _e(t("METADATA-LIST-BULK", scope=scope, count=affected)),
        _radio("bulk", "take", t("METADATA-LIST-TAKE-ALL"), str(affected)),
        _radio("bulk", "keep", t("METADATA-LIST-KEEP-ALL"), str(affected))) if affected else ""
    pages = ""
    if data.get("pages", 1) > 1:
        pages = '<nav aria-label="{}">{}</nav>'.format(_e(t("METADATA-LIST-PAGES")), " ".join(
            '<a href="{}?page={}"{}>{}</a>'.format(BASE, n, ' aria-current="page"' if n == data["page"] else "", n)
            for n in range(1, data["pages"] + 1)))
    heads = "".join('<th scope="col">{}</th>'.format(_e(t("METADATA-LIST-" + key)))
                    for key in ("ITEM", "OLD-HEADING", "NEW-HEADING", "EXAMPLE"))
    return ('<section class="metadata-list"><h1>{}</h1>{}<ul class="metadata-counts">{}</ul><p>{}</p>{}'
            '<form method="post" action="{}/decide"><input type="hidden" name="csrf_token" value="{}">'
            '<input type="hidden" name="page" value="{}"><input type="hidden" name="comparison_hash" value="{}">'
            '<table><thead><tr>{}<th scope="col">{}{}</th></tr></thead><tbody>{}</tbody></table>'
            '<button type="submit">{}</button></form>{}<details><summary>{}</summary>{}</details>{}</section>').format(
        _e(t("METADATA-LIST-TITLE")), _notes(notes), counts, _e(t("METADATA-LIST-PLAIN")), pages, BASE, _e(csrf),
        _e(data.get("page", 1)), _e(data.get("comparison_hash", "")), heads, _e(t("METADATA-LIST-CHOOSE")), bulk,
        "".join(_row(row, t) for row in data.get("rows", ())), _e(t("METADATA-LIST-SAVE")), pages,
        _e(t("METADATA-LIST-ANOTHER")), upload_form(data, csrf, t, main=False), _back(t))
