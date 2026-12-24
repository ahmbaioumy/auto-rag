"""Plain-language source setup, table choice, build, and review steps."""

from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote_plus

from autorag.engine.app_sources import NO_TABLES_SELECTED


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


def build_page(connections: Sequence[Mapping[str, Any]], tables: Sequence[Mapping[str, Any]], selected: Sequence[str],
               state: Mapping[str, Any], messages: Callable[..., str], csrf_token: str = "", *, active_id: str = "",
               chosen_count: int | None = None, total_count: int | None = None, form_values: Mapping[str, Any] | None = None,
               form_error: str = "", page: int = 0, page_count: int = 1, search: str = "", edit_id: str = "",
               view_id: str = "", progress_poll_sec: int | None = None) -> str:
    t = lambda key, **values: escape(messages(key, **values))
    values = form_values or {}
    selected_set = set(str(name) for name in selected)
    if selected_set == {NO_TABLES_SELECTED}:
        selected_set.clear()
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
    form_reason = "<p role=\"alert\">{}</p>".format(t(form_error)) if form_error else ""
    sql_form = ('<form id="sql-source-form" method="post" action="/admin/sources/connect">{}{}'
                '<input type="hidden" name="dialect" value="sql_server">{}{}{}{}{}'
                '<details><summary>{}</summary>{}{}</details>{}'
                '<p>{}</p><button type="submit">{}</button></form>').format(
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
                   '<p>{}</p><button type="submit">{}</button></form>').format(
        csrf, hidden_id_sqlite,
        input_field("sqlite", "name", "UI-SOURCE-NAME", help_id="UI-SOURCE-NAME-HELP"),
        input_field("sqlite", "database", "UI-SOURCE-DATABASE", help_id="UI-SOURCE-DATABASE-HELP"),
        form_reason, t("UI-SOURCE-CHANGE-IDENTITY-HELP"), t("UI-SOURCE-TEST-AND-SAVE"))

    cards = []
    for item in connections:
        ident = str(item.get("id") or "")
        name = str(item.get("name") or ident)
        card = ['<article><h3>{}</h3><p>{}</p>'.format(escape(name), t(str(item.get("status_text") or "UI-SOURCE-NOT-TESTED")))]
        if item.get("active"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-ACTIVE")))
        if item.get("last_reading"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-LAST-READ", last_reading=str(item["last_reading"]))))
        elif item.get("last_tested"):
            card.append('<p>{}</p>'.format(t("UI-SOURCE-LAST-TESTED", last_tested=str(item["last_tested"]))))
        if item.get("needs_password_again"):
            card.append('<p role="status">{}</p>'.format(t("UI-SOURCE-REENTER-PW")))
        card.append('<a href="/admin/sources?edit={}#connect">{}</a>'.format(escape(ident), t("UI-SOURCE-CHANGE")))
        card.append('<form method="post" action="/admin/sources/test-saved">{}<input type="hidden" name="id" value="{}"><button>{}</button></form>'.format(
            csrf, escape(ident), t("UI-SOURCE-TEST-AGAIN")))
        card.append('<form method="post" action="/admin/sources/remove">{}<input type="hidden" name="id" value="{}">'
                    '<label><input type="checkbox" name="confirmed" value="yes" required>{}</label><button>{}</button></form>'.format(
                        csrf, escape(ident), t("UI-SOURCE-REMOVE-CONFIRM", name=name), t("UI-SOURCE-REMOVE")))
        card.append('</article>')
        cards.append("".join(card))

    connection_options = "".join('<option value="{}"{}>{}</option>'.format(
        escape(str(item.get("id") or "")), " selected" if str(item.get("id") or "") == selected_connection else "",
        escape(str(item.get("name") or item.get("id") or ""))) for item in connections)
    table_rows = "".join('<label><input type="hidden" name="visible:{}" value="1"><input type="checkbox" name="chosen:{}" value="1"{}> {} ({})</label>'.format(
        escape(str(row.get("name") or "")), escape(str(row.get("name") or "")),
        " checked" if str(row.get("name") or "") in selected_set else "", escape(str(row.get("name") or "")),
        escape(str(row.get("columns") or ""))) for row in tables)
    next_prev = ('<a href="/admin/sources?connection={}&search={}&page={}">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page - 1, t("UI-SOURCE-PREVIOUS")) if page > 0 else "")
    next_link = ('<a href="/admin/sources?connection={}&search={}&page={}">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page + 1, t("UI-SOURCE-NEXT"))
        if page + 1 < page_count else "")
    select_all = '<a href="/admin/sources?connection={}&search={}&page={}&select=all">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page, t("UI-SOURCE-SELECT-ALL"))
    select_none = '<a href="/admin/sources?connection={}&search={}&page={}&select=none">{}</a>'.format(
        escape(quote_plus(selected_connection)), escape(quote_plus(search)), page, t("UI-SOURCE-SELECT-NONE"))
    choice_count = t("UI-SOURCE-CHOSEN-COUNT", chosen=chosen_count, total=total_count)
    cannot_choose = t("UI-SOURCE-TABLES-NEED-CONNECTION") if not connections else ""
    cannot_build = t("UI-SOURCE-BUILD-NEEDS-CONNECTION") if not connections else ""
    build_reason = '<p role="alert">{}</p>'.format(t(str(state["reason"]))) if state.get("reason") else ""
    running = state.get("state") == "running"
    build_actions = ('<form method="post" action="/admin/sources/stop">{}<button>{}</button></form>'.format(
        csrf, t("UI-SOURCE-BUILD-STOP")) if running else
        '<form method="post" action="/admin/sources/build">{}<button>{}</button></form>'.format(
            csrf, t("UI-SOURCE-BUILD-START")) if connections else t("UI-SOURCE-BUILD-NEEDS-CONNECTION"))
    progress = progress_html(state, messages, csrf_token, poll_seconds=progress_poll_sec)
    return (
        '<h1>{}</h1><p>{}</p><p>{}</p>'
        '<section><h2>{} {}</h2><p>{}</p><div>{}</div><div id="connect">'
        '<h3>{}</h3>{}<h3>{}</h3>{}</div></section>'
        '<section><h2>{} {}</h2><p>{}</p><p>{}</p><form method="get" action="/admin/sources">'
        '<label for="table-connection">{}</label><select id="table-connection" name="connection">{}</select>'
        '<label for="table-search">{}</label><input id="table-search" name="search" type="search" value="{}">'
        '<button>{}</button></form><p>{}</p><form method="post" action="/admin/sources/choice">{}'
        '<input type="hidden" name="id" value="{}">{}<button>{}</button></form>{} {} {} {}{}'
        '</section><section><h2>{} {}</h2><p>{}</p><p>{}</p>{}<div>{}</div>{}</section>'
        '<section><h2>{} {}</h2><p><a href="/admin/data">{}</a> - {}</p><p>{}</p><p>{}</p><p>{}</p></section>'
    ).format(
        t("UI-SOURCES-PAGE"), t("UI-SOURCE-ONE-DATABASE"), t("UI-SOURCE-SQL-LOCAL-ONLY"),
        t("UI-SOURCE-STEP-1"), t("UI-SOURCE-STEP-CONNECT"), t("UI-SOURCE-STATUS-CONNECT"),
        ("<p role=\"status\">{}</p>".format(t(str(state["test_result"]))) if state.get("test_result") else "")
        + ("<p role=\"status\">{}</p>".format(t("UI-SOURCE-SAVED")) if state.get("saved") else "") + "".join(cards),
        t("UI-SOURCE-KIND-SQL"), sql_form, t("UI-SOURCE-KIND-SQLITE"), sqlite_form,
        t("UI-SOURCE-STEP-2"), t("UI-SOURCE-STEP-CHOOSE"), t("UI-SOURCE-STATUS-CHOOSE"), cannot_choose,
        t("UI-SOURCE-CONNECTION-TO-USE"), connection_options, t("UI-SOURCE-SEARCH"), escape(search), t("UI-SOURCE-SEARCH-BUTTON"),
        choice_count, csrf, escape(selected_connection), table_rows, t("UI-SOURCE-SAVE-TABLES"), next_prev, next_link,
        select_all, select_none,
        '<p role="alert">{}</p>'.format(t("UI-SOURCE-TABLES-FAILED")) if state.get("table_error") else "",
        t("UI-SOURCE-STEP-3"), t("UI-SOURCE-STEP-BUILD"), t("UI-SOURCE-BUILD-USES-ACTIVE"), cannot_build, build_reason,
        progress + ('<script src="/static/htmx.min.js" defer></script>' if running else ""), build_actions,
        t("UI-SOURCE-STEP-4"), t("UI-SOURCE-STEP-CONFIRM"), t("UI-ADMIN-DATA"), t("UI-SOURCE-TABLE-CONNECTIONS"),
        t("UI-SOURCE-CONFIRM-HELP"), t("UI-SOURCE-EXCEL-LATER"), t("UI-SOURCE-PDF-LATER"))


def progress_html(state: Mapping[str, Any], messages: Callable[..., str], csrf_token: str = "", *, poll_seconds: int | None = None) -> str:
    t = lambda key, **values: escape(messages(key, **values))
    status = t(str(state.get("step_text") or "UI-SOURCE-BUILD-IDLE"))
    if not state.get("state"):  # nothing has run yet: no counts, no starter, no time
        return '<div id="source-build-progress"><p>{}</p></div>'.format(status)
    counts = t("UI-SOURCE-PROGRESS-COUNTS", done=state.get("done", 0), total=state.get("total", 0),
               tables_done=state.get("tables_done", 0), tables_total=state.get("tables_total", 0),
               figures=state.get("figures", 0))
    started = t("UI-SOURCE-PROGRESS-STARTED-BY", admin=state.get("started_by") or messages("UI-UNKNOWN"))
    elapsed = t("UI-SOURCE-PROGRESS-ELAPSED", seconds=state.get("elapsed_seconds", 0))
    trigger = (' hx-get="/admin/sources/state" hx-trigger="every {}s" hx-swap="outerHTML"'.format(poll_seconds)
               if state.get("state") == "running" and poll_seconds is not None else "")
    return '<div id="source-build-progress"{}><p>{}</p><p>{}</p><p>{}</p><p>{}</p></div>'.format(
        trigger, status, counts, started, elapsed)
