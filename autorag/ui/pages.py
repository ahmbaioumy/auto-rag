"""Pure injected-data G8 page renderers using the slice-one application shell."""
from __future__ import annotations

from html import escape
from typing import Any

from autorag.ui.render import render_app_shell


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _t(catalog: dict[str, str], key: str) -> str:
    if key not in catalog:
        raise KeyError("Missing UI catalogue entry: " + key)
    return catalog[key]


def _page(data: dict[str, Any], shell: dict[str, Any], body: str, layout: str = "narrow") -> str:
    return render_app_shell(shell, '<div class="page {}"><h1>{}</h1>{}</div>'.format(layout, _e(data["title"]), body))


def _field(name: str, label: str, input_type: str, data: dict[str, Any]) -> str:
    ident = _e(name)
    error = data.get("errors", {}).get(name)
    error_id = ident + "-error"
    described = ' aria-describedby="{}"'.format(error_id) if error else ""
    autofocus = " autofocus" if error and data.get("first_error") == name else ""
    autocomplete = ' autocomplete="{}"'.format(_e(data["autocomplete"][name]))
    error_html = '<p id="{}" role="alert">{}</p>'.format(error_id, _e(error)) if error else ""
    return '<label for="{}">{}</label><input id="{}" name="{}" type="{}"{}{}{}>{}'.format(
        ident, _e(label), ident, ident, input_type, autocomplete, described, autofocus, error_html)


def _form(data: dict[str, Any], inner: str) -> str:
    return '<form method="post" action="{}"><input type="hidden" name="csrf_token" value="{}">{}</form>'.format(
        _e(data["action"]), _e(data["csrf_token"]), inner)


def render_login(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    body = '<p class="notice" role="status">{}</p>'.format(_e(data["notice"])) if data.get("notice") else ""
    body += _form(data, _field("username", _t(catalog, "UI-USERNAME"), "text", data) +
                 _field("password", _t(catalog, "UI-PASSWORD"), "password", data) +
                 '<button type="submit">{}</button>'.format(_e(_t(catalog, "UI-SIGN-IN"))))
    body += '<p class="notice">{}</p>'.format(_e(_t(catalog, "UI-RECOVERY-HELP")))
    body = str(data.get("error_card", "")) + body  # the reason first, where it is seen on a small screen too
    return _page(data, shell, body)


def render_password_change(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    body = _form(data, _field("current_password", _t(catalog, "UI-CURRENT-PASSWORD"), "password", data) +
                 _field("password", _t(catalog, "UI-NEW-PASSWORD"), "password", data) +
                 _field("confirm", _t(catalog, "UI-CONFIRM-PASSWORD"), "password", data) +
                 '<button type="submit">{}</button>'.format(_e(_t(catalog, "UI-CHANGE-PASSWORD"))))
    return _page(data, shell, body)


def render_first_run(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    steps = "".join("<li>{}</li>".format(_e(step)) for step in data["steps"])
    return _page(data, shell, "<ol>{}</ol>".format(steps))


def render_first_admin(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    """The first-run form: where the one-time setup code is, then code, user name, password and confirmation (POST body only)."""
    body = "<p>{}</p>".format(_e(data["where"]))
    body += _form(data, _field("setup_code", _t(catalog, "UI-SETUP-CODE"), "password", data) +
                  _field("username", _t(catalog, "UI-USERNAME"), "text", data) +
                  _field("password", _t(catalog, "UI-NEW-PASSWORD"), "password", data) +
                  _field("confirm", _t(catalog, "UI-CONFIRM-PASSWORD"), "password", data) +
                  '<button type="submit">{}</button>'.format(_e(_t(catalog, "UI-CREATE-ADMIN"))))
    body += str(data.get("error_card", ""))
    return _page(data, shell, body)


def render_ask_answer(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    state = data["state"]
    if state not in {"ready", "running", "answered", "refused"}:
        raise ValueError("Unknown answer state.")
    if data.get("refusal") and data.get("answer"):
        raise ValueError("Refusal and answer cannot be combined.")
    if state == "answered" and data.get("refusal"):
        raise ValueError("Answered state cannot contain a refusal.")
    if state == "refused" and data.get("answer"):
        raise ValueError("Refused state cannot contain an answer.")
    body = _form(data["question_form"], '<label for="question">{}</label><textarea id="question" name="question">{}</textarea><button type="submit">{}</button>'.format(
        _e(_t(catalog, "UI-QUESTION")), _e(data.get("question", "")), _e(_t(catalog, "UI-ASK"))))
    if state == "running":
        body += "<p>{}</p>".format(_e(data["running_text"]))
        body += _form(data["cancel_form"], '<button type="submit">{}</button>'.format(_e(_t(catalog, "UI-CANCEL"))))
    elif state == "refused":
        body += '<p role="alert">{}</p>'.format(_e(data["refusal"]))
    elif state == "answered":
        body += "<h2>{}</h2><p>{}</p>".format(_e(_t(catalog, "UI-ANSWER")), _e(data["answer"]))
        if data.get("source_lines"):
            body += "<h2>{}</h2>".format(_e(_t(catalog, "UI-SOURCES")))
            body += "".join("<p>{}</p>".format(_e(line)) for line in data["source_lines"])
        if data.get("why"):
            body += '<details><summary>{}</summary><p>{}</p></details>'.format(_e(_t(catalog, "UI-WHY")), _e(data["why"]))
        for rating in ("up", "down"):
            body += _form(data["thumb_forms"][rating], '<button type="submit">{}</button>'.format(_e(_t(catalog, "UI-THUMB-" + rating.upper()))))
    if data.get("stale_label"):
        body += '<p>{}</p>'.format(_e(data["stale_label"]))
    return _page(data, shell, body)


def render_status(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    rows = "".join("<li>{}: {}</li>".format(_e(item["source"]), _e(item["refresh_health"])) for item in data["sources"])
    body = '<section class="card"><h2>{}</h2><p>{}</p><h2>{}</h2><p>{}</p></section>'.format(
        _e(_t(catalog, "UI-ENGINE-STATE")), _e(data["engine_state"]), _e(_t(catalog, "UI-MODEL-STATE")), _e(data["model_state"]))
    if rows:
        body += '<section class="card"><h2>{}</h2><ul>{}</ul></section>'.format(_e(_t(catalog, "UI-REFRESH-HEALTH")), rows)
    return _page(data, shell, body, "wide")


def render_users(data: dict[str, Any], catalog: dict[str, str], shell: dict[str, Any]) -> str:
    headers = "".join('<th scope="col">{}</th>'.format(_e(_t(catalog, key))) for key in ("UI-USERNAME", "UI-ROLE", "UI-STATUS"))
    rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
        _e(user["username"]), _e(user["role"]), _e(user["status"])) for user in data["users"])
    return _page(data, shell, '<div class="table-scroll" tabindex="0"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        headers, rows), "wide")
