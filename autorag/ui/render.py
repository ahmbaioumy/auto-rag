"""Render the early G8 shell and schema-backed settings view."""
from __future__ import annotations

import json
import re
from html import escape
from pathlib import Path
from typing import Any


_TEMPLATES = Path(__file__).with_name("templates")


def _text(value: Any) -> str:
    return escape(str(value), quote=True)


def _label(catalog: dict[str, str], key: str) -> str:
    if key not in catalog:
        raise KeyError("Missing UI catalogue entry: " + key)
    return _text(catalog[key])


def _template(name: str) -> str:
    return (_TEMPLATES / name).read_text(encoding="utf-8")


def render_app_shell(metadata: dict[str, Any], content: str) -> str:
    toggle = '<details class="menu-toggle"><summary aria-label="{}" title="{}"><span aria-hidden="true">☰</span></summary></details>'.format(
        _text(metadata.get("menu_toggle", "")), _text(metadata.get("menu_toggle", ""))) if metadata["navigation"] else ""
    links = []
    for item in metadata["navigation"]:
        text = ('<span class="menu-number">{}</span><span class="menu-name">{}</span><span class="menu-state" data-state="{}">{}</span>'.format(
            _text(item["number"]), _text(item["step"]), _text(item["state"]), _text(item["state_label"])) if "number" in item else
            ('<span class="menu-icon" aria-hidden="true"></span>' if item.get("icon") else "") +
            '<span class="menu-name">{}</span>'.format(_text(item["label"])))
        title = ' title="{}"'.format(_text(item["title"])) if item.get("title") else ""
        if item.get("href") is None:
            links.append('<span class="menu-unavailable"{}>{}</span>'.format(title, text))
        elif item.get("href") == "/logout":
            csrf = _text(metadata.get("csrf_token", ""))
            links.append('<form class="menu-action" method="post" action="/logout"><input type="hidden" name="csrf_token" value="{}">'
                         '<button type="submit" aria-label="{}" title="{}"{}>{}</button></form>'.format(
                             csrf, _text(item["label"]), _text(item.get("title", item["label"])),
                             ' data-icon="logout"' if item.get("icon") else "", text))
        else:
            icon = ' data-icon="{}"'.format(_text(item["icon"])) if item.get("icon") else ""
            current = ' aria-current="page"' if item.get("current") else ""
            links.append('<a href="{}" aria-label="{}"{}{}{}>{}</a>'.format(
                _text(item["href"]), _text(item["label"]), title, current, icon, text))
    links = "".join(links)
    return (_template("shell.html").replace("{{app_title}}", _text(metadata["app_title"]))
            .replace("{{menu_toggle}}", toggle)
            .replace("{{navigation}}", links).replace("{{side}}", metadata.get("side", ""))
            .replace("{{content}}", content))


def _display(value: Any, catalog: dict[str, str]) -> str:
    if value is None:
        return _label(catalog, "UI-NONE")
    if value is True:
        return _label(catalog, "UI-ON")
    if value is False:
        return _label(catalog, "UI-OFF")
    if value == "":
        return _label(catalog, "UI-EMPTY")
    if isinstance(value, list) and not value:
        return _label(catalog, "UI-NONE-SELECTED")
    if isinstance(value, (list, dict)):
        return _text(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return _text(value)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-")


def _raw_value(value: Any) -> str:
    if value is None or value == "":
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _input_hint(value: Any, catalog: dict[str, str]) -> str:
    if value is None:
        return _label(catalog, "UI-NONE")
    if value == "":
        return _label(catalog, "UI-EMPTY")
    return ""


def _control(setting: dict[str, Any], catalog: dict[str, str], *, choice_suffix: str) -> str:
    key = setting["key"]
    ident = "setting-" + _slug(key)
    kind = str(setting.get("type", "string")).lower()
    locked = bool(setting.get("locked"))
    secret = bool(setting.get("secret"))
    value = setting.get("value")
    label = _text(setting["admin_label"])
    described = ' aria-describedby="{}-description {}-help"'.format(ident, ident)
    hint = _input_hint(value, catalog)
    hint_html = '<span id="{}-hint" class="value-hint">{}</span>'.format(ident, hint) if hint else ""
    if secret:
        note_id = "UI-SECRET-SAVED" if setting.get("has_value") is True else "UI-SECRET-NOT-SET"
        name = "" if locked else ' name="{}"'.format(_text(key))
        disabled = " disabled" if locked else ""
        return '<label for="{}">{}</label><input id="{}"{} type="password" autocomplete="new-password"{}{}><span>{}</span>'.format(
            ident, label, ident, name, described, disabled, _label(catalog, note_id))
    complex_type = kind in ("list", "object") or kind.startswith("list[") or kind in (
        "connection", "source_refresh", "folder_scope", "role", "web_site", "business_profile")
    if complex_type:
        return '<label for="{}">{}</label><input id="{}" value="{}" readonly disabled{}><span>{}</span>'.format(
            ident, label, ident, _display(value, catalog), described, _label(catalog, "UI-CHANGED-ON-PAGE"))
    disabled = " disabled" if locked else ""
    if kind in ("bool", "boolean"):
        checked = " checked" if value is True else ""
        state = "UI-ON" if value is True else "UI-OFF"
        return '<label for="{}">{}</label><input id="{}" name="{}" type="checkbox" value="true"{}{}{}><span>{}</span>'.format(
            ident, label, ident, _text(key), checked, disabled, described, _label(catalog, state))
    allowed = setting.get("allowed")
    if kind == "enum" and isinstance(allowed, list):
        options = []
        is_current = any(choice == value for choice in allowed)
        if not is_current:
            options.append('<option value="{}" selected disabled>{}</option>'.format(
                _text(_raw_value(value)), _display(value, catalog)))
        for choice in allowed:
            selected = " selected" if choice == value else ""
            options.append('<option value="{}"{}>{}</option>'.format(
                _text(_raw_value(choice)), selected, _display(choice, catalog)))
        select_name = key if is_current else key + choice_suffix
        unavailable = "" if is_current else '<span>{}</span>'.format(_label(catalog, "UI-CHOICE-UNAVAILABLE"))
        fallback = "" if is_current else '<input type="hidden" name="{}" value="{}">'.format(
            _text(key), _text(_raw_value(value)))
        return '<label for="{}">{}</label><select id="{}" name="{}"{}{}>{}</select>{}{}'.format(
            ident, label, ident, _text(select_name), disabled, described, "".join(options), unavailable, fallback)
    if kind in ("int", "integer", "float", "number"):
        limits = setting.get("range") or []
        bounds = ""
        if len(limits) > 0:
            bounds += ' min="{}"'.format(_text(limits[0]))
        if len(limits) > 1:
            bounds += ' max="{}"'.format(_text(limits[1]))
        step = ' step="1"' if kind in ("int", "integer") else ' step="any"'
        return '<label for="{}">{}</label><input id="{}" name="{}" type="number" value="{}"{}{}{}{}>{}'.format(
            ident, label, ident, _text(key), _text(_raw_value(value)), bounds, step, disabled, described, hint_html)
    return '<label for="{}">{}</label><input id="{}" name="{}" type="text" value="{}"{}{}>{}'.format(
        ident, label, ident, _text(key), _text(_raw_value(value)), disabled, described, hint_html)


def _setting_row(setting: dict[str, Any], catalog: dict[str, str], *, choice_suffix: str) -> str:
    secret = bool(setting.get("secret"))
    ident = "setting-" + _slug(setting["key"])
    locked = bool(setting.get("locked"))
    if secret:
        shown_value = _label(catalog, "UI-SECRET-SAVED" if setting.get("has_value") is True else "UI-SECRET-NOT-SET")
        metadata = "".join("<dt>{}</dt><dd>{}</dd>".format(_label(catalog, label), _label(catalog, "UI-HIDDEN"))
                           for label in ("UI-DEFAULT", "UI-RECOMMENDED", "UI-ALLOWED"))
    else:
        shown_value = _display(setting.get("value"), catalog)
        allowed_value = setting.get("allowed") if "allowed" in setting else setting.get("range")
        metadata = (
            "<dt>{}</dt><dd>{}</dd><dt>{}</dt><dd>{}</dd><dt>{}</dt><dd>{}</dd>".format(
                _label(catalog, "UI-DEFAULT"), _display(setting.get("default"), catalog),
                _label(catalog, "UI-RECOMMENDED"), _display(setting.get("recommended"), catalog),
                _label(catalog, "UI-ALLOWED"), _display(allowed_value, catalog)))
    locked_note = '<p role="note">{} {}</p>'.format(
        _label(catalog, "UI-LOCKED"), _text(setting.get("locked_reason") or _label(catalog, "UI-NOT-DECIDED"))) if locked else ""
    control = _control(setting, catalog, choice_suffix=choice_suffix)
    return (
        '<section class="setting" data-setting-key="{}"><h3>{}</h3>'
        '<p id="{}-description">{}</p><p id="{}-help">{}</p>'
        '<span class="setting-value">{}</span>{}'
        '<dl>{}<dt>{}</dt><dd>{}</dd></dl>{}</section>'.format(
            _text(setting["key"]), _text(setting["admin_label"]), ident, _text(setting.get("description", "")),
            ident, _text(setting.get("help", "")), shown_value, control, metadata,
            _label(catalog, "UI-LEVEL"), _display(setting.get("tier"), catalog), locked_note))


def render_settings_page(metadata: dict[str, Any], catalog: dict[str, str]) -> str:
    basic_groups: list[dict[str, Any]] = []
    advanced_only: list[dict[str, Any]] = []
    for group in metadata["groups"]:
        basic_settings = [s for s in group["settings"] if str(s.get("tier", "")).casefold() != "advanced"]
        advanced_settings = [s for s in group["settings"] if str(s.get("tier", "")).casefold() == "advanced"]
        if basic_settings:
            basic_groups.append({**group, "basic_settings": basic_settings, "advanced_settings": advanced_settings})
        elif advanced_settings:
            advanced_only.append({**group, "basic_settings": [], "advanced_settings": advanced_settings})

    def group_form(group: dict[str, Any], advanced_only_group: bool = False) -> str:
        ident = "group-" + _slug(group["label"])
        basic_rows = "".join(_setting_row({**item, "null_fields_name": group["null_fields_name"]}, catalog, choice_suffix=group["enum_choice_suffix"]) for item in group["basic_settings"])
        advanced_rows = "".join(_setting_row({**item, "null_fields_name": group["null_fields_name"]}, catalog, choice_suffix=group["enum_choice_suffix"]) for item in group["advanced_settings"])
        present_name = group["present_fields_name"]
        null_name = group["null_fields_name"]
        choice_suffix = group["enum_choice_suffix"]
        markers = []
        for item in group["settings"]:
            if item.get("locked") or item.get("secret"):
                continue
            kind = str(item.get("type", "string")).lower()
            if kind in ("list", "object") or kind.startswith("list[") or kind in ("connection", "source_refresh", "folder_scope", "role", "web_site", "business_profile"):
                continue
            markers.append('<input type="hidden" name="{}" value="{}">'.format(_text(present_name), _text(item["key"])))
            if item.get("value") is None:
                markers.append('<input type="hidden" name="{}" value="{}">'.format(_text(null_name), _text(item["key"])))
        body = basic_rows
        if advanced_rows and not advanced_only_group:
            body += '<details><summary>{}</summary>{}</details>'.format(_label(catalog, "UI-ADVANCED"), advanced_rows)
        elif advanced_only_group:
            body = advanced_rows
        return (
            '<section id="{}"><h2>{}</h2><form method="post" action="{}">'
            '<input type="hidden" name="csrf_token" value="{}">{}{}'
            '<button type="submit">{}</button></form></section>'.format(
                ident, _text(group["label"]), _text(group["action"]), _text(group["csrf_token"]),
                "".join(markers), body, _label(catalog, "UI-SAVE")))

    basic_sections = "".join(group_form(group) for group in basic_groups)
    advanced_sections = "".join(group_form(group, True) for group in advanced_only)
    basic_toc = "".join('<li><a href="#group-{}">{}</a></li>'.format(_slug(group["label"]), _text(group["label"]))
                        for group in basic_groups)
    advanced_toc = "".join('<li><a href="#group-{}">{}</a></li>'.format(_slug(group["label"]), _text(group["label"]))
                           for group in basic_groups if group["advanced_settings"])
    advanced_toc += "".join('<li><a href="#group-{}">{}</a></li>'.format(_slug(group["label"]), _text(group["label"]))
                            for group in advanced_only)
    body = (
        '<h1>{}</h1><nav aria-label="{}"><h2>{}</h2><ul>{}</ul>'
        '<details><summary>{}</summary><ul>{}</ul></details></nav>{}'
        '<details><summary>{}</summary>{}</details>'.format(
            _text(metadata["settings_title"]), _label(catalog, "UI-SETTINGS-INDEX"),
            _label(catalog, "UI-BASIC"), basic_toc, _label(catalog, "UI-ADVANCED"),
            advanced_toc, basic_sections, _label(catalog, "UI-ADVANCED"), advanced_sections))
    return render_app_shell(metadata, body)
