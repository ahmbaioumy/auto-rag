"""Plain-language source setup, table choice, build, and review steps."""

from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote_plus

from autorag.engine.app_sources import NO_TABLES_SELECTED

_KINDS = ("sql_server", "sqlite")
_NUMBER_FORMAT_LABELS = {
    "period_decimal": "UI-SOURCE-EXCEL-NUMBER-FORMAT-period_decimal",
    "comma_decimal": "UI-SOURCE-EXCEL-NUMBER-FORMAT-comma_decimal",
    "day_first": "UI-SOURCE-EXCEL-DATE-FORMAT-day_first",
    "month_first": "UI-SOURCE-EXCEL-DATE-FORMAT-month_first",
}

from autorag.engine.pdf_library import update_notice

def total_rows_text(messages: Callable[..., str], rows: Sequence[int]) -> str:
    """"1 total row left out: row 215" (also for several)."""
    one = len(rows) == 1
    return messages("UI-SOURCE-EXCEL-TOTAL-LEFT-ONE" if one else "UI-SOURCE-EXCEL-TOTAL-LEFT-MANY",
                    count=len(rows), rows=", ".join(map(str, rows)))


_WHY = {"file_kind_not_read": "KIND", "table_kept_as_text": "TABLE-TEXT", "table_not_taken": "TABLE-LEFT",
        "hidden_sheet_not_included_until_chosen": "HIDDEN", "hidden_row_not_selected": "HIDDEN",
        "hidden_column_not_selected": "HIDDEN", "sensitive_column_metadata_hidden": "PRIVATE-NAME",
        "pdf_page_has_no_readable_text": "PAGES", "uncached_formula_has_no_value": "FORMULA",
        "encoding_uncertain": "ENCODING", "separator_uncertain": "SEPARATOR", "size_limit_exceeded": "TOO-LARGE",
        "file_has_no_table": "NO-TABLE", "file_has_no_text": "NO-TEXT", "source_locked": "LOCKED",
        "source_missing": "MISSING", "source_unreadable": "UNREADABLE"}
_STATES = {"read": "UI-FILE-READ", "partly": "UI-FILE-PARTLY", "not": "UI-FILE-NOT"}


def _file_row(item: Mapping[str, Any], chosen: set[str], t: Callable[..., str]) -> str:
    """One file of the folder: its box (none for a kind that is not read) and what the last Build made of it."""
    name = escape(str(item.get("name") or ""))
    found = item.get("state")
    said = ""
    if found:
        why = " ".join(t("UI-FILE-WHY-" + _WHY[reason]) if reason in _WHY else
                       escape(str(reason)) if " " in str(reason) else t("UI-FILE-WHY-OTHER", code=str(reason))
                       for reason in found.get("why", ()))
        said = '<span> — {}{}</span>'.format(t(_STATES[found["state"]]), " " + why if why else "")
    if not item.get("supported", True):
        return '<p class="check"><span>{} ({})</span>{}</p>'.format(name, escape(str(item.get("size_bytes") or "")), said)
    return ('<label class="check"><input type="hidden" name="pdf_visible:{0}" value="1">'
            '<input type="checkbox" name="pdf_chosen:{0}" value="1"{1}><span>{0} ({2})</span>{3}</label>').format(
        name, " checked" if str(item.get("name") or "") in chosen else "", escape(str(item.get("size_bytes") or "")), said)


def _excel_panel(state: Mapping[str, Any], csrf: str, t: Callable[..., str],
                 messages_text: Callable[..., str]) -> str:
    proposal = state.get("excel_preview")
    if not isinstance(proposal, Mapping):
        return ('<form method="post" action="/admin/sources/excel/pick">{}<button class="source-primary">{}</button></form>'
                '<details><summary>{}</summary><form id="excel-upload-form" method="post" action="/admin/sources/excel/preview" '
                'enctype="application/x-www-form-urlencoded" data-read-error="{}">{}'
                '<label for="excel-workbook">{}</label><input id="excel-workbook" type="file" '
                'accept=".xlsx,.csv" required><input type="hidden" name="workbook_name">'
                '<input type="hidden" name="workbook_data"><p id="excel-upload-status" role="status"></p>'
                '<button class="secondary">{}</button></form><p>{}</p><form method="post" action="/admin/sources/excel/path-preview">{}'
                '<label for="excel-workbook-path">{}</label><input id="excel-workbook-path" name="workbook_path" '
                'type="text" autocomplete="off"><button class="secondary">{}</button></form>'
                '</details>'
                '<script src="/static/excel_upload.js" defer></script>').format(
                    csrf, t("UI-SOURCE-EXCEL-CHOOSE-WINDOW"), t("UI-SOURCE-EXCEL-PATH-OPTIONS"),
                    t("UI-SOURCE-EXCEL-READ-FAILED"), csrf, t("UI-SOURCE-EXCEL-ONE-TIME"), t("UI-SOURCE-EXCEL-PREVIEW"),
                    t("UI-SOURCE-EXCEL-PATH-HELP"), csrf, t("UI-SOURCE-EXCEL-PATH-LABEL"),
                    t("UI-SOURCE-EXCEL-READ-PATH"))
    parts = ['<section aria-labelledby="excel-confirm-heading"><h3 id="excel-confirm-heading">{}</h3>'.format(
        t("UI-SOURCE-EXCEL-CONFIRM")), '<p>{}</p>'.format(escape(str(proposal.get("file_name") or ""))),
        '<form method="post" action="/admin/sources/excel/confirm">{}<input type="hidden" name="pending_id" value="{}">'.format(
            csrf, escape(str(proposal.get("pending_id") or "")))]
    if state.get("has_source"):
        parts.append('<p>{}</p><label><input type="checkbox" name="replace_source" value="1" required>{}</label>'.format(
            t("UI-SOURCE-EXCEL-REPLACE-HELP"), t("UI-SOURCE-EXCEL-REPLACE-ACK")))
    for table_index, table in enumerate(proposal.get("tables", ())):
        parts.append('<fieldset><legend>{}</legend>'.format(escape(str(table.get("sheet") or table.get("name") or ""))))
        parts.append('<label for="excel-table-name-{}">{}</label><input id="excel-table-name-{}" name="table_name_{}" value="{}">'.format(
            table_index, t("UI-SOURCE-EXCEL-TABLE-NAME"), table_index, table_index, escape(str(table.get("name") or ""))))
        parts.append('<p>{}</p>'.format(t("UI-SOURCE-EXCEL-TABLE-RANGE", table_range=table.get("range") or "")))
        if table.get("delimiter"):
            parts.append('<p>{}</p>'.format(t("UI-SOURCE-EXCEL-CSV-SETTINGS", delimiter=table["delimiter"], encoding=table["encoding"])))
        parts.append('<label><input type="checkbox" name="include_{}" value="1" checked>{}</label>'.format(
            table_index, t("UI-SOURCE-EXCEL-INCLUDE-SHEET")))
        parts.append('<label for="excel-header-{}">{}</label><input id="excel-header-{}" name="header_{}" type="number" value="{}">'.format(
            table_index, t("UI-SOURCE-EXCEL-HEADER-ROW"), table_index, table_index, escape(str(table.get("header_row") or ""))))
        candidates = table.get("total_rows") or [row for row in (table.get("total_candidate"),) if row]
        if table.get("total_rows"):
            parts.append('<p role="status">{}</p>'.format(escape(total_rows_text(messages_text, table["total_rows"]))))
        for item in table.get("total_doubt") or ():
            field = "doubt_{}_{}".format(table_index, item["row"])
            parts.append('<fieldset><legend>{}</legend><pre class="excel-preview">{}</pre>'.format(
                t("UI-SOURCE-EXCEL-TOTAL-ASK-ROW", row=item["row"]), escape(" | ".join(item["shown"]))))
            for value, label in (("total", "UI-SOURCE-EXCEL-TOTAL-ASK-TOTAL"), ("record", "UI-SOURCE-EXCEL-TOTAL-ASK-RECORD")):
                parts.append('<label><input type="radio" name="{}" value="{}" required>{}</label>'.format(field, value, t(label)))
            parts.append('</fieldset>')
        parts.append('<label for="excel-total-{}">{}</label><input id="excel-total-{}" name="total_row_{}" inputmode="numeric" value="{}">'.format(
            table_index, t("UI-SOURCE-EXCEL-TOTAL-ROW"), table_index, table_index,
            escape(", ".join(map(str, candidates)))))
        parts.append('<label><input type="checkbox" name="total_{}" value="1"{}>{}</label>'.format(
            table_index, " checked" if candidates else "", t("UI-SOURCE-EXCEL-EXCLUDE-TOTAL")))
        for column_index, column in enumerate(table.get("columns", ())):
            field = "type_{}_{}".format(table_index, column_index)
            kind_labels = {"text": "UI-SOURCE-EXCEL-TYPE-text", "number": "UI-SOURCE-EXCEL-TYPE-number",
                           "date": "UI-SOURCE-EXCEL-TYPE-date"}
            options = "".join('<option value="{}"{}>{}</option>'.format(
                kind, " selected" if kind == str(column.get("type") or "text") else "", t(kind_labels[kind]))
                for kind in ("text", "number", "date"))
            parts.append('<label for="{}">{}: {}</label><select id="{}" name="{}">{}</select>'.format(
                field, escape(str(column.get("name") or "")), t("UI-SOURCE-EXCEL-COLUMN-TYPE"), field, field, options))
            if column.get("reason"):
                parts.append('<p role="status">{}</p>'.format(t(str(column["reason"]))))
            if column.get("format_review"):
                format_field = "format_{}_{}".format(table_index, column_index)
                names = (("day_first", "month_first") if column.get("reason") == "UI-SOURCE-EXCEL-DATE-TEXT-REVIEW"
                         else ("period_decimal", "comma_decimal"))
                format_options = "".join('<option value="{}"{}>{}</option>'.format(
                    format_name, " selected" if format_name == column.get("number_format") else "",
                    t(_NUMBER_FORMAT_LABELS[format_name])) for format_name in names)
                parts.append('<label for="{}">{}</label><select id="{}" name="{}"><option value="">{}</option>{}</select>'.format(
                    format_field, t("UI-SOURCE-EXCEL-NUMBER-FORMAT-CHOOSE"), format_field, format_field,
                    t("UI-SOURCE-EXCEL-NUMBER-FORMAT-UNCLEAR"), format_options))
        for label, rows in (("UI-SOURCE-EXCEL-FIRST-ROWS", table.get("preview_first", ())),
                            ("UI-SOURCE-EXCEL-LAST-ROWS", table.get("preview_last", ()))):
            parts.append('<h4>{}</h4><pre class="excel-preview">{}</pre>'.format(t(label), escape("\n".join(" | ".join(
                "" if value is None else str(value) for value in row) for row in rows))))
        parts.append('</fieldset>')
    excluded = [*proposal.get("excluded_sheets", ()), *proposal.get("excluded_rows", ()),
                *proposal.get("excluded_columns", ())]
    if excluded:
        parts.append('<p>{}: {}</p>'.format(t("UI-SOURCE-EXCEL-EXCLUDED"), escape(", ".join(map(str, excluded)))))
    parts.append('<button class="source-primary">{}</button></form></section>'.format(t("UI-SOURCE-EXCEL-PUBLISH")))
    return "".join(parts)


def build_section(state: Mapping[str, Any], messages: Callable[..., str], csrf_token: str = "", *,
                  progress_poll_sec: int | None = None, has_source: bool = False,
                  has_generation: bool = False, has_tables: bool = True) -> str:
    """Step 3 only: first consent or Build, then the existing progress and result view."""
    t = lambda key, **values: escape(messages(key, **values))
    csrf = '<input type="hidden" name="csrf_token" value="{}">'.format(escape(csrf_token))
    running = state.get("state") == "running"
    reason = str(state.get("reason") or "")
    failure = '<p role="alert">{}</p>'.format(t(reason, **(state.get("reason_values") or {}))) if reason and reason != state.get("step_text") else ""
    if reason.startswith("UI-UPDATE-QUESTION"):  # the Build asked what the daily update asks
        failure += '<p><a href="/admin/update">{}</a></p>'.format(t("UI-UPDATE-WAITING-LINK"))
    if running:
        action = '<form method="post" action="/admin/sources/stop">{}<button class="source-primary">{}</button></form>'.format(
            csrf, t("UI-SOURCE-BUILD-STOP"))
    elif has_source and not has_tables:
        action = '<p>{} <a href="/admin/sources">{}</a></p>'.format(
            t("UI-SOURCE-BUILD-NEEDS-TABLES"), t("UI-SOURCE-STEP-CHOOSE"))
    elif has_source and state.get("local_storage_consent") is not True:
        action = '<p>{}</p><form method="post" action="/admin/sources/storage-consent">{}<button class="source-primary">{}</button></form>'.format(
            t("UI-SOURCE-STORAGE-CONSENT"), csrf, t("UI-SOURCE-STORAGE-CONSENT-YES"))
    elif has_source:
        asked = "questions" in state or state.get("reason") == "UI-SOURCE-BUILD-CHANGED"
        button_class = "secondary" if has_generation or asked else "source-primary"
        retained = int(state.get("retained_rows") or 0)
        drop = ('<p>{}</p><label><input type="checkbox" name="drop_history" value="1">{}</label>'.format(
            t("UI-SOURCE-BUILD-KEPT-ROWS", count=retained), t("UI-SOURCE-BUILD-DROP-KEPT")) if retained else "")
        action = '<form method="post" action="/admin/sources/build">{}{}<button class="{}">{}</button></form>'.format(
            csrf, drop, button_class, t("UI-SOURCE-BUILD-START"))
    else:
        action = '<p>{} <a href="/admin/sources">{}</a></p>'.format(
            t("UI-SOURCE-BUILD-NEEDS-CONNECTION"), t("UI-SOURCE-STEP-CONNECT"))
    progress = progress_html(state, messages, csrf_token, poll_seconds=progress_poll_sec)
    return '<section class="source-build"><h1>{}</h1><p>{}</p>{}{}{}{}{}</section>'.format(
        t("UI-SOURCE-STEP-BUILD"), t("UI-SOURCE-BUILD-USES-ACTIVE"), failure, action, progress,
        '<script src="/static/refresh.js" defer></script>' if running else "", "")


def connection_result(result: Mapping[str, Any]) -> str:
    if result.get("ok"):
        return "UI-SOURCE-TEST-OK"
    code = str(result.get("error_code") or "")
    if code in {"LOGIN_FAILED", "AUTH", "AUTHENTICATION_FAILED"}:
        return "UI-SOURCE-TEST-CREDENTIALS"
    if code in {"CERTIFICATE", "CERTIFICATE_VERIFY_FAILED", "TLS_CERTIFICATE", "TLS"}:
        return "UI-SOURCE-TEST-CERTIFICATE"
    if code in {"WRITE", "READ_ONLY_NOT_ENFORCED", "WRITE_PERMISSION"}:
        return "UI-SOURCE-TEST-WRITE"
    if "SECURITY" in code.upper() or "EGRESS" in code.upper():
        return "UI-SOURCE-TEST-POLICY"
    return "UI-SOURCE-TEST-UNREACHABLE"


def web_reason(messages: Callable[..., str], reason: str) -> str:
    if reason.startswith("server_status_"):
        reason = "server_error"
    key = "UI-WEB-REASON-" + reason
    said = messages(key)
    return messages("UI-WEB-REASON-other") if said in ("", key) or said.startswith("[") else said


def web_section(web: Mapping[str, Any], messages: Callable[..., str], csrf: str, form_error: str = "") -> str:
    """The added web addresses: add, test, remove, and what the last reading left, in plain words."""
    t = lambda key, **values: escape(messages(key, **values))
    rows = []
    for row in web.get("rows", ()):
        lines = []
        state, read = str(row.get("state") or ""), str(row.get("read") or "")
        why = web_reason(messages, str(row.get("reason") or ""))
        if state == "read":
            lines.append(t("UI-WEB-READ-OK", read=read, tables=row.get("tables", 0), pieces=row.get("pieces", 0)))
        elif state == "missing" and read:
            lines.append(t("UI-WEB-MISSING", read=read))
        elif state:
            lines.append(t("UI-WEB-FAILED-KEPT", why=why, read=read) if read else t("UI-WEB-FAILED", why=why))
        else:
            lines.append(t("UI-WEB-NEVER-READ"))
        lines += [t("UI-WEB-READ-ASK" if reason == "tables_with_the_same_heading_and_titles" else "UI-WEB-READ-PART",
                    what=what, why=web_reason(messages, reason)) for what, reason in row.get("notes", ())]
        test = row.get("test")
        if test is not None:
            lines.append(t("UI-WEB-TEST-FAILED", why=web_reason(messages, test["reason"])) if test["reason"]
                         else t("UI-WEB-TEST-OK", tables=test["tables"], pieces=test["pieces"]))
        address = escape(str(row["address"]))
        forms = "".join('<form method="post" action="/admin/sources/web/{}">{}<input type="hidden" name="key" value="{}">'
                        '<button class="secondary">{}</button></form>'.format(action, csrf, escape(str(row["key"])), t(label))
                        for action, label in (("test", "UI-WEB-TEST"), ("remove", "UI-WEB-REMOVE")))
        rows.append('<article><h3 dir="ltr">{}</h3>{}{}</article>'.format(
            address, "".join("<p>{}</p>".format(line) for line in lines), forms))
    refused = str(web.get("refused") or "")
    return ('<section id="web"><h2>{}</h2><p>{}</p>{}{}<form method="post" action="/admin/sources/web/add">{}'
            '<label for="web-address">{}</label><input id="web-address" name="address" type="text" dir="ltr" value="">'
            '<button>{}</button></form>{}</section>').format(
        t("UI-WEB-HEADING"), t("UI-WEB-HELP"), "" if web.get("enabled") else '<p role="status">{}</p>'.format(t("UI-WEB-OFF")),
        '<p role="alert">{}</p>'.format(escape(web_reason(messages, refused))) if refused else "", csrf,
        t("UI-WEB-ADDRESS"), t("UI-WEB-ADD"), "".join(rows) or "<p>{}</p>".format(t("UI-WEB-NONE")))


def build_page(connections: Sequence[Mapping[str, Any]], tables: Sequence[Mapping[str, Any]], selected: Sequence[str],
               state: Mapping[str, Any], messages: Callable[..., str], csrf_token: str = "", *, active_id: str = "",
               chosen_count: int | None = None, total_count: int | None = None, form_values: Mapping[str, Any] | None = None,
               form_error: str = "", page: int = 0, page_count: int = 1, search: str = "", edit_id: str = "",
               web: Mapping[str, Any] | None = None,
               view_id: str = "", progress_poll_sec: int | None = None, kind: str = "", add: bool = False,
               pdf_folder: str = "", pdf_files: Sequence[Mapping[str, Any]] = (),
                pdf_selected: Sequence[str] = (), pdf_error: str = "", edit_tables: bool = False, allow: bool = False) -> str:
    t = lambda key, **values: escape(messages(key, **values))
    values = form_values or {}
    # the caller says what is ticked (all of them until a choice is saved); nothing named = nothing ticked
    selected_set = set(str(name) for name in selected) - {NO_TABLES_SELECTED}
    if chosen_count is None:
        chosen_count = len(selected_set)
    if total_count is None:
        total_count = len(tables)
    selected_connection = view_id or active_id
    csrf = '<input type="hidden" name="csrf_token" value="{}">'.format(escape(csrf_token))

    def input_field(prefix: str, name: str, label: str, kind: str = "text", help_id: str = "") -> str:
        ident = prefix + "-" + name
        value = "" if name == "password" else str(values.get(name) or "")
        return '<div><label for="{}">{}</label><input id="{}" name="{}" type="{}" value="{}" autocomplete="{}">{}</div>'.format(
            ident, t(label), ident, escape(name), kind, escape(value), "new-password" if name == "password" else "off",
            "<small>{}</small>".format(t(help_id)) if help_id else "")

    edit = next((item for item in connections if str(item.get("id") or "") == edit_id), {})
    if edit and not values:
        values = {key: edit.get(key, "") for key in ("id", "name", "server", "port", "database", "username", "tls_cafile", "expected_hostname")}
    hidden_id_sql = '<input type="hidden" name="id" value="{}">'.format(escape(str(values.get("id") or "")))
    hidden_id_sqlite = '<input type="hidden" name="id" value="{}">'.format(escape(str(values.get("id") or "")))
    # one type at a time: the posted values, the connection being changed or the link chosen say which
    kind = str(values.get("dialect") or edit.get("dialect") or kind)
    kind = "excel" if state.get("excel_preview") else kind
    kind = kind if kind in (*_KINDS, "database", "excel") else ""
    locked = str(state.get("sql_policy_text") or "") == "UI-SOURCE-SQL-LOCKED"
    shown_form = kind == "sqlite" or (kind == "sql_server" and not locked)
    form_reason = "<p role=\"alert\">{}</p>".format(t(form_error)) if form_error else ""
    sql_form = ('<form id="sql-source-form" method="post" action="/admin/sources/connect">{}{}'
                '<input type="hidden" name="dialect" value="sql_server">{}{}{}{}{}'
                '<details><summary>{}</summary>{}{}</details>{}'
                 '<p>{}</p><button class="source-primary" type="submit">{}</button></form>').format(
        csrf, hidden_id_sql,
        input_field("sql", "name", "UI-SOURCE-NAME", help_id="UI-SOURCE-NAME-HELP"),
        input_field("sql", "server", "UI-SOURCE-SERVER", help_id="UI-SOURCE-SERVER-HELP"),
        input_field("sql", "port", "UI-SOURCE-PORT", "number", "UI-SOURCE-PORT-HELP"),
        input_field("sql", "database", "UI-SOURCE-DATABASE", help_id="UI-SOURCE-DATABASE-HELP"),
        input_field("sql", "username", "UI-SOURCE-USERNAME", help_id="UI-SOURCE-USERNAME-HELP"),
        t("UI-SOURCE-CERTIFICATE"), input_field("sql", "tls_cafile", "UI-SOURCE-CERTIFICATE", help_id="UI-SOURCE-CERTIFICATE-HELP"),
        input_field("sql", "expected_hostname", "UI-SOURCE-CERTIFICATE-HOST", help_id="UI-SOURCE-CERTIFICATE-HOST-HELP"),
        form_reason + input_field("sql", "password", "UI-SOURCE-PW", "password", "UI-SOURCE-PW-HELP"),
        t("UI-SOURCE-CHANGE-IDENTITY-HELP"), t("UI-SOURCE-TEST-AND-SAVE"))
    sqlite_form = ('<form id="sqlite-source-form" method="post" action="/admin/sources/connect">{}{}'
                   '<input type="hidden" name="dialect" value="sqlite">{}{}{}'
                   '<p>{}</p><button class="source-primary" type="submit">{}</button></form>').format(
        csrf, hidden_id_sqlite,
        input_field("sqlite", "name", "UI-SOURCE-NAME", help_id="UI-SOURCE-NAME-HELP"),
        input_field("sqlite", "database", "UI-SOURCE-FILE", help_id="UI-SOURCE-FILE-HELP"),
        form_reason, t("UI-SOURCE-CHANGE-IDENTITY-HELP"), t("UI-SOURCE-TEST-AND-SAVE"))

    cards, removals, pack_forms = [], [], []
    for item in connections:
        ident = str(item.get("id") or "")
        name = str(item.get("name") or ident)
        card = ['<details><summary>{} — {}</summary><article><h3>{}</h3><p>{}</p>'.format(
            escape(name), t("UI-SOURCE-CHANGE"), escape(name), t(str(item.get("status_text") or "UI-SOURCE-NOT-TESTED")))]
        if item.get("active"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-ACTIVE")))
        if item.get("excel_file_name"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-EXCEL-SOURCE", file_name=item["excel_file_name"])))
            card.append('<p>{}</p>'.format(t(str(item.get("excel_status_text") or "UI-SOURCE-EXCEL-UNAVAILABLE"))))
            for sheet, rows in (item.get("excel_left_out") or {}).items():
                card.append('<p>{}: {}</p>'.format(escape(str(sheet)), escape(total_rows_text(messages, rows))))
            if item.get("excel_read_at"):
                card.append('<p>{}</p>'.format(t("UI-SOURCE-EXCEL-READ-AT", read_at=item["excel_read_at"])))
        if item.get("last_reading"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-LAST-READ", last_reading=str(item["last_reading"]))))
        elif item.get("last_tested"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-LAST-TESTED", last_tested=str(item["last_tested"]))))
        if item.get("needs_password_again"):
            card.append('<p role="status">{}</p>'.format(t("UI-SOURCE-REENTER-PW")))
        if not item.get("excel_file_name"):
            card.append('<p><a href="/admin/sources?edit={}#connect">{}</a></p>'.format(escape(ident), t("UI-SOURCE-CHANGE")))
        card.append('<form method="post" action="/admin/sources/test-saved">{}<input type="hidden" name="id" value="{}"><button>{}</button></form>'.format(
            csrf, escape(ident), t("UI-SOURCE-TEST-AGAIN")))
        pack = str(state.get("pack_name") or "")
        if pack:  # a pack counts only for the database the admin assigned it to
            options = "".join('<option value="{}"{}>{}</option>'.format(
                escape(value), " selected" if value == str(item.get("domain_pack") or "") else "", label)
                for value, label in (("", t("UI-SOURCE-PACK-NONE")), (pack, escape(pack))))
            pack_forms.append('<form method="post" action="/admin/sources/pack">{}<input type="hidden" name="id" value="{}">'
                        '<label for="pack-{}">{}</label><select id="pack-{}" name="pack">{}</select><button>{}</button></form>'.format(
                            csrf, escape(ident), escape(ident), t("UI-SOURCE-PACK"), escape(ident), options,
                            t("UI-SOURCE-PACK-SAVE")))
        card.append('</article></details>')
        cards.append("".join(card))
        removals.append('<form method="post" action="/admin/sources/remove">{}<input type="hidden" name="id" value="{}">'
                        '<label class="check"><input type="checkbox" name="confirmed" value="yes" required><span>{}</span></label>'
                        '<button>{}</button></form>'.format(csrf, escape(ident), t("UI-SOURCE-REMOVE-CONFIRM", name=name),
                                                            t("UI-SOURCE-REMOVE")))
    removal = "<section><h2>{}</h2>{}</section>".format(t("UI-SOURCE-REMOVE-HEADING"), "".join(removals)) if removals else ""

    # SQL Server off while a server is saved: said once, with the way to the one button that allows it
    switch_hint = '<p role="status">{} <a href="/admin/sources?kind=sql_server#connect">{}</a></p>'.format(
        t("UI-SOURCE-SQL-LOCKED"), t("UI-SOURCE-SQL-SWITCH-LINK")) if locked and kind != "sql_server" and any(
        str(item.get("dialect") or "") == "sql_server" for item in connections) else ""
    # the connect area: folded away behind "Add" or "Change" once a connection exists
    choice_rows = (("database", "UI-SOURCE-KIND-DATABASE"), ("excel", "UI-SOURCE-KIND-EXCEL")) if not kind else (
        ("sql_server", "UI-SOURCE-KIND-SQL"), ("sqlite", "UI-SOURCE-KIND-SQLITE")) if kind == "database" else ()
    choices = " ".join('<a class="button-link secondary" href="/admin/sources?kind={}{}#connect"{}>{}</a>'.format(
        name, "&edit=" + escape(quote_plus(edit_id)) if edit_id else "", ' aria-current="true"' if name == kind else "", t(label))
        for name, label in choice_rows)
    if kind == "excel":
        connect = _excel_panel(state, csrf, t, messages)
    elif kind == "sql_server":
        if not locked:
            below = sql_form
        elif allow:  # asked once more before anything changes
            below = ('<p><strong>{}</strong></p><form method="post" action="/admin/model/sql-server">{}'
                     '<input type="hidden" name="sql_server_enabled" value="on"><input type="hidden" name="back" value="sources">'
                     '<button class="source-primary">{}</button></form><p><a href="/admin/sources">{}</a></p>').format(
                t("UI-SOURCE-SQL-ALLOW-CONFIRM"), csrf, t("UI-SOURCE-SQL-ALLOW-YES"), t("UI-SOURCE-SQL-ALLOW-NO"))
        else:  # the one button; only the full administrator reaches this page
            below = ('<p><a class="button-link source-primary" href="/admin/sources?kind=sql_server&amp;allow=1#connect">{}</a></p>'
                     '<p><a href="/admin/sources?kind=sqlite#connect">{}</a></p>').format(
                t("UI-SOURCE-SQL-SWITCH-LINK"), t("UI-SOURCE-KIND-SQLITE"))  # the other way stays one plain link
        connect = "<p>{}</p>{}".format(t(str(state.get("sql_policy_text") or "UI-SOURCE-SQL-LOCAL-ONLY")), below)
    elif kind == "sqlite":
        connect = sqlite_form
    elif kind == "database":
        connect = '<h3>{}</h3><p class="choices kind-choice">{}</p>'.format(t("UI-SOURCE-KIND"), choices)
    else:
        connect = '<h3>{}</h3><p class="choices kind-choice">{}</p>'.format(t("UI-SOURCE-CHOOSE-DATA"), choices)
    connection_step = ('<details><summary><span class="mark done">✓ {}</span> — {}</summary>{}{}</details>'.format(
        t("UI-SOURCE-CONNECTION-DONE"), t("UI-SOURCE-CHANGE"), "".join(cards), "") if connections and not (add or kind or edit_id)
        else '<div id="connect">{}</div>'.format(connect))
    connection_step = switch_hint + connection_step
    said = str(state.get("test_result") or "")
    step_messages = (
        ("<p role=\"status\">{}</p>".format(t(said)) if said else "")
        + ("<p role=\"status\">{}</p>".format(t("UI-SOURCE-SAVED")) if state.get("saved") else "")
        + ("" if shown_form else form_reason))  # a refusal is told once: in its form, else here

    connection_options = "".join('<option value="{}"{}>{}</option>'.format(
        escape(str(item.get("id") or "")), " selected" if str(item.get("id") or "") == selected_connection else "",
        escape(str(item.get("name") or item.get("id") or ""))) for item in connections)
    table_rows = "".join('<label class="check"><input type="hidden" name="visible:{}" value="1"><input type="checkbox" name="chosen:{}" value="1"{}><span>{} ({})</span></label>'.format(
        escape(str(row.get("name") or "")), escape(str(row.get("name") or "")),
        " checked" if str(row.get("name") or "") in selected_set else "", escape(str(row.get("name") or "")),
        escape(str(row.get("columns") or ""))) for row in tables)
    edit_query = "&amp;edit_tables=1" if edit_tables else ""
    next_prev = ('<a href="/admin/sources?connection={}&search={}&page={}{}">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page - 1, edit_query,
        t("UI-SOURCE-PREVIOUS")) if page > 0 else "")
    next_link = ('<a href="/admin/sources?connection={}&search={}&page={}{}">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page + 1, edit_query, t("UI-SOURCE-NEXT"))
        if page + 1 < page_count else "")
    select_all = '<a href="/admin/sources?connection={}&search={}&page={}&select=all{}">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page, edit_query, t("UI-SOURCE-SELECT-ALL"))
    select_none = '<a href="/admin/sources?connection={}&search={}&page={}&select=none{}">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page, edit_query, t("UI-SOURCE-SELECT-NONE"))
    choice_count = t("UI-SOURCE-CHOSEN-COUNT", chosen=chosen_count, total=total_count)
    edit_field = '<input type="hidden" name="edit_tables" value="1">' if edit_tables else ""
    pdf_selection = set(str(name) for name in pdf_selected)
    pdf_rows = "".join(_file_row(item, pdf_selection, t) for item in pdf_files)
    pdf_notice = '<p role="alert">{}</p>'.format(t(pdf_error)) if pdf_error else ""
    pdf_controls = (
        '<form method="get" action="/admin/sources">'
        '<label for="pdf-folder">{}</label><input id="pdf-folder" name="pdf_folder" type="text" value="{}">'
        '<button>{}</button></form>{}{}'
    ).format(t("UI-SOURCE-PDF-FOLDER"), escape(pdf_folder), t("UI-SOURCE-PDF-PREVIEW"), pdf_notice,
             '<form method="post" action="/admin/sources/pdfs">{}<input type="hidden" name="folder" value="{}">{}'
             '<button>{}</button></form>'.format(
                 csrf, escape(pdf_folder), pdf_rows or t("UI-SOURCE-PDF-EMPTY"), t("UI-SOURCE-PDF-SAVE"))
             if pdf_folder else "")
    choose = ("<p>{}</p>".format(t("UI-SOURCE-TABLES-NEED-CONNECTION")) if not connections else (
        '<form method="get" action="/admin/sources">'
        '<label for="table-connection">{}</label><select id="table-connection" name="connection">{}</select>'
        '<label for="table-search">{}</label><input id="table-search" name="search" type="search" value="{}">{}'
        '<button class="secondary">{}</button></form><p>{}</p><form method="post" action="/admin/sources/choice">{}'
        '<input type="hidden" name="id" value="{}">{}<button class="source-primary">{}</button></form>{} {} {} {}{}').format(
            t("UI-SOURCE-CONNECTION-TO-USE"), connection_options, t("UI-SOURCE-SEARCH"),
            escape(search), edit_field, t("UI-SOURCE-SEARCH-BUTTON"), choice_count, csrf, escape(selected_connection), table_rows,
            t("UI-SOURCE-SAVE-TABLES"), next_prev, next_link, select_all, select_none,
            '<p role="alert">{}</p>'.format(t("MSG-REP-CLI-locked" if state.get("table_error") == "MSG-REP-CLI-locked"
                                              else "UI-SOURCE-TABLES-FAILED")) if state.get("table_error") else ""))
    if connections and not (add or kind or edit_id):
        if state.get("tables_saved") and not edit_tables:
            tables_step = ('<details><summary><span class="mark done">✓ {}</span> — '
                           '<a href="/admin/sources?connection={}{}#tables">{}</a></summary></details>'
                           '<p><a class="button-link source-primary" href="/admin/data">{}</a></p>').format(
                t("UI-SOURCE-TABLES-DONE"), escape(quote_plus(selected_connection)), "&amp;edit_tables=1",
                t("UI-SOURCE-CHANGE"), t("UI-SOURCE-GO-BUILD"))
        else:
            tables_step = '<section id="tables"><h2>{}</h2><p>{}</p>{}</section>'.format(
                t("UI-SOURCE-STEP-CHOOSE"), t("UI-SOURCE-STATUS-CHOOSE"), choose)
    else:
        tables_step = ""
    add_link = '<p><a href="/admin/sources?add=1#connect">{}</a></p>'.format(t("UI-SOURCE-ADD")) if connections else ""
    preview_link = ('<p><a class="button-link secondary" href="/admin/sources/preview">{}</a></p>'.format(
        t("UI-SOURCE-PREVIEW-OPEN")) if connections or pdf_files or state.get("excel_preview")
        or (web or {}).get("rows") else "")
    extras = add_link + "".join(pack_forms) + pdf_controls + removal
    web_part = web_section(web, messages, csrf, form_error) if web is not None else ""
    return ('<div class="admin-forms source-workflow"><h1>{}</h1>{}'
            '<section><h2>{}</h2><p>{}</p>{}</section>{}{}{}'
            '<details class="source-options"><summary>{}</summary>{}</details></div>').format(
        t("UI-SOURCES-PAGE"), str(state.get("notice") or "") + step_messages,
        t("UI-SOURCE-STEP-CONNECT"), t("UI-SOURCE-STATUS-CONNECT"), connection_step, tables_step, web_part, preview_link,
        t("UI-SOURCE-EXCEL-MORE-OPTIONS"), extras)


def progress_html(state: Mapping[str, Any], messages: Callable[..., str], csrf_token: str = "", *, poll_seconds: int | None = None) -> str:
    t = lambda key, **values: escape(messages(key, **values))
    status = t(str(state.get("step_text") or "UI-SOURCE-BUILD-IDLE"))
    if not state.get("state"):  # nothing has run yet: no counts, no starter, no time
        return '<div id="source-build-progress"><p>{}</p></div>'.format(status)
    lines = [status]
    if state.get("calls"):
        lines.append(t("UI-SOURCE-BUILD-CALLS", calls=state["calls"]))
    if "questions" in state:
        lines.append(t("UI-SOURCE-BUILD-QUESTIONS-COUNT", questions=state["questions"], failed=state.get("failed_units", 0)))
    review = "questions" in state or state.get("reason") == "UI-SOURCE-BUILD-CHANGED"
    if state.get("resumable"):
        lines.append(t("UI-SOURCE-BUILD-RESUME"))
    if state.get("state") == "running" and state.get("total"):
        lines.append(t("UI-SOURCE-PROGRESS-STEP", done=state.get("done", 0), total=state.get("total", 0)))
    if state.get("tables_total"):
        lines.append(t("UI-SOURCE-PROGRESS-TABLES", tables_done=state.get("tables_done", 0),
                       tables_total=state.get("tables_total", 0)))
    if state.get("figures"):  # no figure was checked: no line, never "0"
        lines.append(t("UI-SOURCE-PROGRESS-FIGURES", figures=state["figures"]))
    # the new Build says its own result (questions); it counts no tables and rows here, so no line says "0"
    if state.get("state") in ("ready", "failed", "stopped"):
        if state.get("step_text") != "UI-SOURCE-BUILD-QUESTIONS":
            lines.append(t("UI-SOURCE-BUILD-RESULT", tables=state.get("tables", 0), rows=state.get("rows", 0)))
        if state.get("last_reading"):  # no time is known: no line, never "not recorded"
            lines.append(t("UI-SOURCE-BUILD-LATEST", newest=state["last_reading"]))
    indexed = [str(name) for name in state.get("pdf_indexed", ())]
    if indexed:
        lines.append(t("UI-SOURCE-PDF-INDEXED", count=len(indexed)))
        lines.extend(escape(name) for name in indexed)
    lines.extend(escape(str(warning)) for warning in state.get("pdf_warnings", ()))
    for review in state.get("ocr_reviews", ()):  # one question per page, however many numbers
        if not isinstance(review, Mapping):
            continue
        figures = []
        for item in review.get("numbers", ()):
            image_data = str(item.get("image_data", ""))
            encoded = image_data.removeprefix("data:image/png;base64,")
            if encoded == image_data or not encoded or not all(char.isalnum() or char in "+/=" for char in encoded):
                continue
            alt = t("UI-SOURCE-OCR-CROP-ALT", number=item.get("number", ""))
            figures.append('<figure><img src="{}" alt="{}"><figcaption>{}</figcaption></figure>'.format(
                image_data, alt, escape(str(item.get("number", "")))))
        prompt = t("UI-SOURCE-OCR-NUMBER-QUESTION", count=review.get("count", len(figures)),
                   page=review.get("page", ""), file=review.get("file", ""))
        more = int(review.get("count", len(figures))) - len(figures)
        note = "<p>{}</p>".format(t("UI-SOURCE-OCR-MORE-NUMBERS", count=more)) if more > 0 else ""
        lines.append('<section class="source-ocr-review"><p>{}</p>{}{}</section>'.format(prompt, "".join(figures), note))
    lines.extend(t("UI-PDF-CHANGED-ADMIN", file=str(name)) for name in state.get("pdf_changed", ()))
    notice = update_notice(state, messages)
    if notice:
        lines.append(escape(notice))
    lines.append(t("UI-SOURCE-PROGRESS-STARTED-BY", admin=state.get("started_by") or messages("UI-UNKNOWN")))
    if state.get("elapsed_seconds"):
        lines.append(t("UI-SOURCE-PROGRESS-ELAPSED", seconds=state["elapsed_seconds"]))
    trigger = (' hx-get="/admin/sources/state" hx-trigger="every {}s" hx-swap="outerHTML"'.format(poll_seconds)
               if state.get("state") == "running" and poll_seconds is not None else "")
    body = "".join("<p>{}</p>".format(line) for line in lines)
    if review:  # the one main action once the new Build has asked
        body += '<p><a class="button-link" href="/admin/build-review">{}</a></p>'.format(t("UI-SOURCE-BUILD-ANSWER"))
    return '<div id="source-build-progress"{}>{}</div>'.format(trigger, body)
