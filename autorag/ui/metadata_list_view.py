"""Escaped, keyboard-operable description list pages."""
from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def upload_page(path: str, csrf: str, t: Callable[..., str], *, replace_waiting: bool = False,
                saved: int | None = None) -> str:
    replace = '<p class="notice" role="alert">{}</p><label><input type="checkbox" name="replace" value="yes">{}</label>'.format(
        _e(t("METADATA-LIST-REPLACE")), _e(t("METADATA-LIST-CONFIRM-REPLACE"))) if replace_waiting else ""
    notice = '<p class="notice" role="status">{}</p>'.format(_e(t("METADATA-LIST-SAVED", count=saved))) if saved is not None else ""
    return ('<section class="metadata-list"><h1>{}</h1>{}<p>{}</p><nav><a href="{}/export.csv">{}</a> | '
            '<a href="{}/export.xlsx">{}</a></nav>'
            '<form method="post" enctype="multipart/form-data" action="{}/upload">'
            '<input type="hidden" name="csrf_token" value="{}">{}'
            '<label for="metadata-file">{}</label><input id="metadata-file" name="file" type="file" accept=".csv,.xlsx" required>'
            '<p>{}</p><button type="submit">{}</button></form></section>').format(
                _e(t("METADATA-LIST-TITLE")), notice, _e(t("METADATA-LIST-INSTRUCTION")), _e(path),
                _e(t("METADATA-LIST-CSV")), _e(path), _e(t("METADATA-LIST-EXCEL")), _e(path),
                _e(csrf), replace, _e(t("METADATA-LIST-UPLOAD")), _e(t("METADATA-LIST-OVERRIDE")),
                _e(t("METADATA-LIST-UPLOAD")))


def review_page(data: Mapping[str, Any], csrf: str, t: Callable[..., str], *, saved: int | None = None) -> str:
    rows = sorted(data.get("rows", ()), key=lambda row: (row.get("eligible", False), row.get("row_number", 0)))
    counts = data.get("counts", {})
    count_keys = (("changed", "METADATA-LIST-CHANGED"), ("unchanged", "METADATA-LIST-UNCHANGED"),
                  ("to_check", "METADATA-LIST-TO-CHECK"), ("not_found", "METADATA-LIST-NOT-FOUND"),
                  ("empty", "METADATA-LIST-EMPTY"))
    summary = "".join('<li>{}</li>'.format(_e(t(key, count=counts.get(name, 0)))) for name, key in count_keys)
    rendered = []
    for row in rows:
        item_id = _e(row.get("item_id", ""))
        group = _e(row.get("group", ""))
        reason = '<p class="notice">{}</p>'.format(_e(row["reason"])) if row.get("reason") else ""
        own_text = '<p class="notice">{}</p>'.format(_e(t("METADATA-LIST-REPLACES-OWN"))) if any(
            change.get("replaces_own_text") for change in row.get("changes", ())) else ""
        options = []
        for change in row.get("changes", ()):
            name = str(change["field"])
            if name == "item":
                continue
            key = "METADATA-LIST-FIELD-" + name.upper()
            options.append(('<fieldset><legend>{}</legend>'
                '<label class="choice-button"><input type="radio" name="decision:{}:{}" value="taken">{}</label>'
                '<label class="choice-button"><input type="radio" name="decision:{}:{}" value="kept_old">{}</label></fieldset>').format(
                    _e(t(key)), item_id, _e(name), _e(t("METADATA-LIST-TAKE")), item_id, _e(name), _e(t("METADATA-LIST-KEEP"))))
        old_details = "".join('<p><strong>{}</strong> {}</p>'.format(
            _e(t("METADATA-LIST-FIELD-" + str(change["field"]).upper())), _e(change.get("old", "")))
            for change in row.get("changes", ()) if change["field"] != "description")
        new_details = "".join('<p><strong>{}</strong> {}</p>'.format(
            _e(t("METADATA-LIST-FIELD-" + str(change["field"]).upper())), _e(change.get("new", "")))
            for change in row.get("changes", ()) if change["field"] != "description")
        rendered.append(('<tr data-group="{}"><th scope="row">{}</th><td><input type="hidden" name="hash:{}" value="{}">'
                         '<p>{}</p>{}{}</td><td><p>{}</p>{}</td><td>{}</td><td>{}</td></tr>').format(
            group, _e(row.get("item", "")), item_id, _e(row.get("comparison_hash", "")), reason + own_text,
            _e(t("METADATA-LIST-OLD", text=row.get("old", ""))), old_details,
            _e(t("METADATA-LIST-NEW", text=row.get("new", ""))), new_details,
            _e(row.get("example", "")), "".join(options)))
    scope_text = t("METADATA-LIST-SCOPE-ALL" if data.get("bulk_scope") == "all_pages" else "METADATA-LIST-SCOPE-PAGE")
    bulk = ('<fieldset class="metadata-bulk"><legend>{}</legend><label class="choice-button"><input type="radio" name="bulk" value="take">{}</label>'
            '<label class="choice-button"><input type="radio" name="bulk" value="keep">{}</label><span>{}</span></fieldset>').format(
                _e(t("METADATA-LIST-BULK", scope=scope_text)), _e(t("METADATA-LIST-TAKE-ALL")),
                _e(t("METADATA-LIST-KEEP-ALL")), _e(t("METADATA-LIST-AFFECTED", count=data.get("eligible_count", 0))))
    navigation = ""
    if data.get("pages", 1) > 1:
        navigation = '<nav aria-label="{}">{}</nav>'.format(_e(t("METADATA-LIST-PAGES")), "".join(
            '<a href="/admin/metadata-list?page={}">{}</a> '.format(number, _e(number))
            for number in range(1, data["pages"] + 1)))
    notice = '<p class="notice" role="status">{}</p>'.format(_e(t("METADATA-LIST-SAVED", count=saved))) if saved is not None else ""
    return ('<section class="metadata-list"><h1>{}</h1><ul class="metadata-counts">{}</ul>{}<p>{}</p>{}'
            '<form method="post" action="/admin/metadata-list/decide">'
            '<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="page" value="{}">'
            '<input type="hidden" name="comparison_hash" value="{}">'
            '<div class="metadata-list-table"><table><thead><tr><th>{}</th><th>{}</th><th>{}</th><th>{}</th>'
            '<th>{}<div>{}</div></th></tr></thead><tbody>{}</tbody></table></div>'
            '<button type="submit">{}</button></form></section>').format(
                _e(t("METADATA-LIST-TITLE")), summary, notice, _e(t("METADATA-LIST-PLAIN")), navigation,
                _e(csrf), _e(data.get("page", 1)), _e(data.get("comparison_hash", "")), _e(t("METADATA-LIST-ITEM")),
                _e(t("METADATA-LIST-OLD-HEADING")), _e(t("METADATA-LIST-NEW-HEADING")),
                _e(t("METADATA-LIST-EXAMPLE")), _e(t("METADATA-LIST-CHOOSE")), bulk, "".join(rendered),
                _e(t("METADATA-LIST-SAVE")))
