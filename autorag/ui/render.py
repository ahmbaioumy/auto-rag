"""Render the early G8 shell and settings view from plain metadata (UNTESTED)."""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any


_TEMPLATES = Path(__file__).with_name("templates")


def _text(value: Any) -> str:
    return escape(str(value), quote=True)


def _template(name: str) -> str:
    return (_TEMPLATES / name).read_text(encoding="utf-8")


def render_app_shell(metadata: dict[str, Any], content: str) -> str:
    """Wrap rendered content with the local app navigation shell."""
    links = "".join(
        '<a href="{}">{}</a>'.format(_text(item["href"]), _text(item["label"]))
        for item in metadata.get("navigation", [])
    )
    return (
        _template("shell.html")
        .replace("{{app_title}}", _text(metadata["app_title"]))
        .replace("{{navigation}}", links)
        .replace("{{content}}", content)
    )


def render_settings_page(metadata: dict[str, Any]) -> str:
    """Render settings values and schema metadata without reading configuration."""
    groups: list[str] = []
    for group in metadata.get("groups", []):
        rows: list[str] = []
        for setting in group.get("settings", []):
            key = _text(setting["key"])
            value = "Hidden" if setting.get("secret", False) else _text(setting.get("value", ""))
            choices = setting.get("range_or_allowed", "")
            rows.append(
                '<section class="setting" data-setting-key="{key}">'
                '<h3>{label}</h3><p>{description}</p><p>{help}</p>'
                '<label for="setting-{key}">{label}</label>'
                '<input id="setting-{key}" name="{key}" value="{value}"{disabled}>'
                '<dl><dt>Default</dt><dd>{default}</dd>'
                '<dt>Recommended</dt><dd>{recommended}</dd>'
                '<dt>Allowed values</dt><dd>{choices}</dd>'
                '<dt>Level</dt><dd>{tier}</dd></dl>{locked}</section>'.format(
                    key=key,
                    label=_text(setting["admin_label"]),
                    description=_text(setting["description"]),
                    help=_text(setting["help"]),
                    value=value,
                    disabled=" disabled" if setting.get("locked", False) or setting.get("secret", False) else "",
                    default=_text(setting.get("default", "")),
                    recommended=_text(setting.get("recommended", "")),
                    choices=_text(choices),
                    tier=_text(setting.get("tier", "")),
                    locked=(
                        "<p>{}</p>".format(_text(setting.get("locked_reason", "")))
                        if setting.get("locked", False)
                        else ""
                    ),
                )
            )
        groups.append('<section><h2>{}</h2>{}</section>'.format(_text(group["label"]), "".join(rows)))
    body = _template("settings.html").replace("{{settings_title}}", _text(metadata["settings_title"]))
    body = body.replace("{{groups}}", "".join(groups))
    return render_app_shell(metadata, body)
