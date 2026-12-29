"""Editable controls for the staged Build, backed by ConfigService's core options overlay."""
from __future__ import annotations

import json
import os
from functools import lru_cache
import re
import secrets
import tempfile
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui.admin_pages import AdminContext, done, guard, refused, _escape, _hidden, _t

_CONFIG = Path(__file__).resolve().parents[1] / "config" / "g1_config.yaml"
_PROPOSAL = Path(__file__).with_name("settings.proposal.yaml")
BUILD_PROMPTS = ("build_read_table_prompt", "build_read_text_prompt", "build_connect_columns_prompt",
                 "build_connect_text_prompt", "build_question_wording_prompt")
CORE_SECTIONS = ("build", "build_route", "topic_table", "copy_writer", "generated_measures", "answer", "update",
         "doc_ingest", "doc_retrieval")
_GROUPS = {"build": "BUILD-SETTINGS-READ", "build_route": "BUILD-SETTINGS-READ", "topic_table": "BUILD-SETTINGS-JOIN",
           "generated_measures": "BUILD-SETTINGS-CHECK", "answer": "BUILD-SETTINGS-CHAT",
           "copy_writer": "BUILD-SETTINGS-COPY", "update": "BUILD-SETTINGS-COPY",
           "doc_ingest": "BUILD-SETTINGS-PAGES", "doc_retrieval": "BUILD-SETTINGS-PAGES"}


@lru_cache(maxsize=1)
def _configuration() -> dict[str, Any]:
    raw = yaml.safe_load(_CONFIG.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


@lru_cache(maxsize=1)
def _settings_proposal() -> dict[str, Any]:
    raw = yaml.safe_load(_PROPOSAL.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def read_config_section(section: str) -> dict[str, Any]:
    data = _configuration().get(section, {})
    return data if isinstance(data, dict) else {}


def _setting_entries(section: str, values: dict[str, Any]) -> list[dict[str, Any]]:
    proposals = _settings_proposal().get(section, {})
    rows = []
    for key, item in values.items():
        proposed = proposals.get(key) if isinstance(proposals, dict) else None
        current = item if isinstance(item, dict) else {"default": item}
        proposed = proposed if isinstance(proposed, dict) else {}
        default = current.get("default", item)
        range_value = current.get("range", proposed.get("range"))
        if range_value is None:
            range_value = "BUILD-SETTINGS-DEFAULT-ONLY" if isinstance(default, (int, float)) and not isinstance(default, bool) else "BUILD-SETTINGS-SAME-KIND"
        name = current.get("name", current.get("label", proposed.get("name", key)))
        help_text = current.get("help", proposed.get("help", key))
        recommended = current.get("recommended", proposed.get("recommended", default))
        advanced = bool(proposed.get("advanced", current.get("advanced", False)))
        rows.append({"section": section, "key": key, "name": name, "help": help_text, "default": default,
                     "range": range_value, "recommended": recommended, "advanced": advanced,
                     "when": "BUILD-SETTINGS-NOW" if section in ("answer", "doc_retrieval") else "BUILD-SETTINGS-NEXT-BUILD"})
    return rows


def setting_row(section: str, key: str) -> dict[str, Any] | None:
    value = read_config_section(section)
    if key not in value:
        return None
    return _setting_entries(section, {key: value[key]})[0]


def catalogue() -> list[dict[str, Any]]:
    return [row for section in CORE_SECTIONS for row in _setting_entries(section, read_config_section(section))]


def default_prompt(key: str) -> str:
    spec = read_config_section("paths").get(key)
    path = spec.get("default") if isinstance(spec, dict) else ""
    target = _CONFIG.parents[2] / str(path)
    return target.read_text(encoding="utf-8").strip()


def prompt_placeholders(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", text)))


def prompt_is_valid(text: str, required: list[str]) -> bool:
    return all(placeholder in prompt_placeholders(text) for placeholder in required)


def _range(row: dict[str, Any]) -> tuple[float, float | None] | None:
    allowed = row.get("range")
    if allowed in ("BUILD-SETTINGS-POSITIVE", "BUILD-SETTINGS-NONNEGATIVE"):
        return (1.0 if allowed == "BUILD-SETTINGS-POSITIVE" else 0.0), None
    if isinstance(allowed, (list, tuple)) and len(allowed) == 2 and all(isinstance(v, (int, float)) for v in allowed):
        return float(allowed[0]), float(allowed[1])
    if isinstance(allowed, str) and ".." in allowed:
        try:
            low, high = allowed.split("..", 1)
            return float(low), float(high)
        except ValueError:
            return None
    return None


def value_allowed(row: dict[str, Any], value: Any) -> bool:
    default = row.get("default")
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        allowed = _range(row)
        return isinstance(value, int) and not isinstance(value, bool) and (
            value == default if allowed is None else value >= allowed[0] and (allowed[1] is None or value <= allowed[1]))
    if isinstance(default, float):
        allowed = _range(row)
        return isinstance(value, (float, int)) and not isinstance(value, bool) and (
            value == default if allowed is None else value >= allowed[0] and (allowed[1] is None or value <= allowed[1]))
    if isinstance(default, str):
        allowed = row.get("range")
        if isinstance(allowed, (list, tuple)):
            return value in allowed
        if allowed == "BUILD-SETTINGS-LOCAL-FILE":
            return isinstance(value, str) and bool(value) and Path(value).name == value and "/" not in value and "\\" not in value
        return isinstance(value, str)
    if isinstance(default, list):
        allowed = row.get("range")
        if isinstance(allowed, (list, tuple)) and all(isinstance(item, str) for item in default):
            return isinstance(value, list) and all(item in allowed for item in value)
        return isinstance(value, list) and all(isinstance(item, type(default[0])) for item in value) if default else isinstance(value, list)
    if isinstance(default, dict):
        same_shape = isinstance(value, dict) and set(value) == set(default) and all(
            isinstance(value[key], type(default[key])) for key in default)
        if same_shape and row.get("section") == "topic_table" and row.get("key") == "texts":
            return all(set(prompt_placeholders(value[key])) >= set(prompt_placeholders(default[key])) for key in default)
        return same_shape
    return value == default



def safe_export(value: Any) -> Any:
    """Drop credentials and company address fields recursively before settings leave the app."""
    blocked = ("password", "secret", "api_key", "credential", "company_address", "hostname", "email", "server_address", "server", "host", "url", "key", "token")
    if isinstance(value, dict):
        return {key: safe_export(item) for key, item in value.items()
                if str(key).casefold() not in blocked and not str(key).casefold().endswith(("_password", "_secret", "_api_key", "_address", "_hostname", "_email", "_server", "_key", "_token"))}
    if isinstance(value, list):
        return [safe_export(item) for item in value]
    return value


def current_value(ctx: AdminContext, row: dict[str, Any]) -> Any:
    value = ctx.config.engine_setting(row["section"], row["key"])
    return value.get("default") if isinstance(value, dict) and "default" in value else value


def export_values(ctx: AdminContext) -> dict[str, Any]:
    values = {}
    for row in catalogue():
        values.setdefault(row["section"], {})[row["key"]] = current_value(ctx, row)
    for key in BUILD_PROMPTS:
        values.setdefault("prompts", {})[key] = ctx.config.load_prompt(key)
    return safe_export(values)


def validate_import(incoming: Any) -> dict[str, Any] | None:
    if not isinstance(incoming, dict):
        return None
    rows = {(row["section"], row["key"]): row for row in catalogue()}
    updates: dict[str, Any] = {}
    for section, entries in incoming.items():
        if not isinstance(entries, dict):
            return None
        for key, value in entries.items():
            if section == "prompts" and key in BUILD_PROMPTS:
                required = prompt_placeholders(default_prompt(key))
                if not isinstance(value, str) or not prompt_is_valid(value, required):
                    return None
            else:
                row = rows.get((section, key))
                if row is None or not value_allowed(row, value):
                    return None
            updates[section + "." + key] = value
    return updates


def _file(ctx: AdminContext) -> Path | None:
    base = ctx.config.settings_file()
    if base is None:
        return None
    suffix = ctx.config.engine_setting("paths", "core_options_suffix")
    suffix = suffix.get("default") if isinstance(suffix, dict) else suffix
    return Path(str(base) + str(suffix))


def _overrides(ctx: AdminContext) -> dict[str, Any]:
    path = _file(ctx)
    if path is None or not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _write(ctx: AdminContext, updates: dict[str, Any], reset: str = "") -> bool:
    path = _file(ctx)
    if path is None:
        return False
    raw = _overrides(ctx)
    if reset:
        section, key = reset.split(".", 1)
        if isinstance(raw.get(section), dict):
            raw[section].pop(key, None)
            if not raw[section]:
                raw.pop(section)
    for dotted, value in updates.items():
        section, key = dotted.split(".", 1)
        raw.setdefault(section, {})[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".core-options-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(raw, stream, sort_keys=True, allow_unicode=True)
        os.replace(temporary, path)
    except Exception:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
    return True


def _page(ctx: AdminContext, request: Request) -> str:
    overrides = _overrides(ctx)
    rows = catalogue()
    sections = []
    for section in CORE_SECTIONS:
        grouped = [row for row in rows if row["section"] == section]
        query = request.query_params.get("q", "").casefold()
        if query:
            grouped = [row for row in grouped if query in str(row["name"]).casefold() or query in str(row["help"]).casefold()
                       or query in row["key"].casefold()]
        if not grouped:
            continue
        pieces = ['<details class="group" open><summary>{}</summary>'.format(_t(ctx, _GROUPS[section]))]
        primary = not sections
        for row in (item for item in grouped if not item["advanced"]):
            current = overrides.get(section, {}).get(row["key"], row["default"])
            pieces.append('<article class="setting"><h3>{}</h3><p>{}</p><p>{}: {}; {}: {}; {}: {}</p>'.format(
                _t(ctx, "BUILD-SETTINGS-NAME", name=row["name"]), _t(ctx, row["help"]),
                _t(ctx, "BUILD-SETTINGS-DEFAULT"), _escape(yaml.safe_dump(row["default"], allow_unicode=True).strip()),
                _t(ctx, "BUILD-SETTINGS-RANGE"), _t(ctx, row["range"]) if isinstance(row["range"], str) and row["range"].startswith("BUILD-") else _escape(row["range"]),
                _t(ctx, "BUILD-SETTINGS-RECOMMENDED"), _escape(yaml.safe_dump(row["recommended"], allow_unicode=True).strip())))
            pieces.append('<p class="muted">{}</p>'.format(_t(ctx, row["when"])))
            pieces.append('<form method="post" action="/admin/core-settings/save">{}<input type="hidden" name="section" value="{}">'
                          '<input type="hidden" name="key" value="{}"><label>{}</label><textarea name="value" required>{}</textarea>'
                          '<button{} type="submit">{}</button></form>'.format(
                              _hidden("csrf_token", request.cookies.get("csrf", "")), section, row["key"],
                              _t(ctx, "BUILD-SETTINGS-VALUE"), _escape(yaml.safe_dump(current, allow_unicode=True).strip()),
                              "" if primary else ' class="secondary"', _t(ctx, "BUILD-SETTINGS-SAVE")))
            primary = False
            pieces.append('<form method="post" action="/admin/core-settings/reset">{}<input type="hidden" name="section" value="{}">'
                          '<input type="hidden" name="key" value="{}"><button class="secondary" type="submit">{}</button></form></article>'.format(
                              _hidden("csrf_token", request.cookies.get("csrf", "")), section, row["key"], _t(ctx, "BUILD-SETTINGS-RESET")))
        rare = [item for item in grouped if item["advanced"]]
        if rare:
            pieces.append('<details class="more"><summary>{}</summary>'.format(_t(ctx, "BUILD-SETTINGS-MORE")))
            for row in rare:
                current = overrides.get(section, {}).get(row["key"], row["default"])
                pieces.append('<article class="setting"><h3>{}</h3><p>{}</p><p>{}: {}; {}: {}; {}: {}</p>'.format(
                    _t(ctx, "BUILD-SETTINGS-NAME", name=row["name"]), _t(ctx, row["help"]),
                    _t(ctx, "BUILD-SETTINGS-DEFAULT"), _escape(yaml.safe_dump(row["default"], allow_unicode=True).strip()),
                    _t(ctx, "BUILD-SETTINGS-RANGE"), _t(ctx, row["range"]) if isinstance(row["range"], str) and row["range"].startswith("BUILD-") else _escape(row["range"]),
                    _t(ctx, "BUILD-SETTINGS-RECOMMENDED"), _escape(yaml.safe_dump(row["recommended"], allow_unicode=True).strip())))
                pieces.append('<p class="muted">{}</p>'.format(_t(ctx, row["when"])))
                pieces.append('<form method="post" action="/admin/core-settings/save">{}<input type="hidden" name="section" value="{}">'
                              '<input type="hidden" name="key" value="{}"><label>{}</label><textarea name="value" required>{}</textarea>'
                              '<button class="secondary" type="submit">{}</button></form>'.format(
                                  _hidden("csrf_token", request.cookies.get("csrf", "")), section, row["key"],
                                  _t(ctx, "BUILD-SETTINGS-VALUE"), _escape(yaml.safe_dump(current, allow_unicode=True).strip()),
                                  _t(ctx, "BUILD-SETTINGS-SAVE")))
                pieces.append('<form method="post" action="/admin/core-settings/reset">{}<input type="hidden" name="section" value="{}">'
                              '<input type="hidden" name="key" value="{}"><button class="secondary" type="submit">{}</button></form></article>'.format(
                                  _hidden("csrf_token", request.cookies.get("csrf", "")), section, row["key"], _t(ctx, "BUILD-SETTINGS-RESET")))
            pieces.append("</details>")
        sections.append("".join(pieces) + "</details>")
    search = '<form method="get" action="/admin/core-settings"><label for="core-search">{}</label><input id="core-search" name="q" value="{}"><button class="secondary" type="submit">{}</button></form>'.format(
        _t(ctx, "BUILD-SETTINGS-SEARCH"), _escape(request.query_params.get("q", "")), _t(ctx, "BUILD-SETTINGS-SEARCH"))
    prompts = _prompt_editor(ctx, request, overrides, primary=not sections)
    tools = ('<p><a href="/admin/core-settings/export">{}</a></p><form method="post" action="/admin/core-settings/import">{}'
             '<label>{}</label><textarea name="payload" required></textarea><button class="secondary" type="submit">{}</button></form>').format(
                 _t(ctx, "BUILD-SETTINGS-EXPORT"), _hidden("csrf_token", request.cookies.get("csrf", "")),
                 _t(ctx, "BUILD-SETTINGS-IMPORT"), _t(ctx, "BUILD-SETTINGS-PREVIEW"))
    return '<h1>{}</h1>{}{}{}{}{}{}'.format(_t(ctx, "BUILD-SETTINGS-TITLE"), search, "".join(sections), prompts, tools,
                                            '<p class="notice">{}</p>'.format(_t(ctx, "BUILD-SETTINGS-NEXT-BUILD")),
                                            '<p class="notice">{}</p>'.format(_t(ctx, "BUILD-PROMPT-WARNING")))



def _prompt_editor(ctx: AdminContext, request: Request, overrides: dict[str, Any], primary: bool) -> str:
    pieces = ['<details class="group"><summary>{}</summary>'.format(_t(ctx, "BUILD-PROMPT-GROUP"))]
    for key in BUILD_PROMPTS:
        spec = read_config_section("paths")[key]
        text = overrides.get("prompts", {}).get(key, default_prompt(key))
        required = prompt_placeholders(default_prompt(key))
        pieces.append('<article class="setting"><h3>{}</h3><p>{}</p>'.format(
            _t(ctx, "BUILD-SETTINGS-NAME", name=spec["name"]), _t(ctx, "BUILD-SETTINGS-HELP", name=spec["help"])))
        pieces.append('<form method="post" action="/admin/core-settings/instruction">{}<input type="hidden" name="key" value="{}">'
                      '<label>{}</label><textarea name="value" required>{}</textarea><button{} type="submit">{}</button></form>'.format(
                          _hidden("csrf_token", request.cookies.get("csrf", "")), key, _t(ctx, "BUILD-PROMPT-INSTRUCTION"),
                          _escape(text), "" if primary else ' class="secondary"', _t(ctx, "BUILD-SETTINGS-SAVE")))
        primary = False
        pieces.append('<p>{}</p><form method="post" action="/admin/core-settings/instruction-reset">{}'
                      '<input type="hidden" name="key" value="{}"><button class="secondary" type="submit">{}</button></form></article>'.format(
                          _t(ctx, "BUILD-PROMPT-PLACEHOLDERS", placeholders=", ".join(required) if required else _t(ctx, "BUILD-PROMPT-NONE")),
                          _hidden("csrf_token", request.cookies.get("csrf", "")), key, _t(ctx, "BUILD-SETTINGS-RESET")))
    return "".join(pieces) + "</details>"


def register(app: FastAPI, ctx: AdminContext) -> None:
    @app.get("/admin/core-settings")
    async def core_settings(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        result = ctx.page(await run_in_threadpool(_page, ctx, request), 200)
        ctx.keep_session(result, token)
        return result

    async def change(request: Request, reset: bool) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        section, key = data.get("section", ""), data.get("key", "")
        row = next((item for item in catalogue() if (item["section"], item["key"]) == (section, key)), None)
        if row is None:
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 400)
        if reset:
            ok = await run_in_threadpool(_write, ctx, {}, section + "." + key)
        else:
            try:
                value = yaml.safe_load(data.get("value", ""))
            except yaml.YAMLError:
                value = None
            if not value_allowed(row, value):
                return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 400)
            ok = await run_in_threadpool(_write, ctx, {section + "." + key: value})
        if not ok:
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 409)
        ctx.auth.audit_admin_action(principal, "core_setting_reset" if reset else "core_setting_save", section + "." + key)
        return done(ctx, token, "/admin/core-settings")

    async def instruction(request: Request, reset: bool) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        key = data.get("key", "")
        if key not in BUILD_PROMPTS:
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 400)
        default = await run_in_threadpool(default_prompt, key)
        value = default if reset else data.get("value", "")
        required = prompt_placeholders(default)
        if not reset and (not value.strip() or not prompt_is_valid(value, required)):
            return refused(ctx, request, token, "BUILD-PROMPT-PLACEHOLDER-REFUSED", 400)
        ok = await run_in_threadpool(_write, ctx, {"prompts." + key: value} if not reset else {},
                                     "prompts." + key if reset else "")
        if not ok:
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 409)
        ctx.auth.audit_admin_action(principal, "core_prompt_reset" if reset else "core_prompt_save", key)
        return done(ctx, token, "/admin/core-settings")

    @app.post("/admin/core-settings/instruction")
    async def core_instruction_save(request: Request) -> Response:
        return await instruction(request, False)

    @app.post("/admin/core-settings/instruction-reset")
    async def core_instruction_reset(request: Request) -> Response:
        return await instruction(request, True)

    previews: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {}

    @app.get("/admin/core-settings/export")
    async def core_settings_export(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        payload = json.dumps(export_values(ctx), ensure_ascii=False, indent=2, sort_keys=True)
        response = Response(payload, media_type="application/json",
                            headers={"Content-Disposition": 'attachment; filename="' + _t(ctx, "BUILD-SETTINGS-FILENAME") + '"'})
        ctx.keep_session(response, token)
        return response

    @app.post("/admin/core-settings/import")
    async def core_settings_import(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        try:
            incoming = json.loads(data.get("payload", ""))
        except (ValueError, TypeError):
            incoming = None
        updates = validate_import(incoming)
        if updates is None:
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 400)
        changes = []
        old_values = {}
        rows = {(row["section"], row["key"]): row for row in catalogue()}
        for dotted, value in updates.items():
            section, key = dotted.split(".", 1)
            old = ctx.config.load_prompt(key) if section == "prompts" else current_value(ctx, rows[(section, key)])
            old_values[dotted] = old
            if old != value:
                changes.append((dotted, old, value))
        marker = secrets.token_urlsafe(24)
        previews[marker] = (principal, updates, old_values)
        listing = "".join("<li>{}: {} &rarr; {}</li>".format(_escape(dotted), _escape(old), _escape(new))
                          for dotted, old, new in changes)
        body = '<h1>{}</h1><ul>{}</ul><form method="post" action="/admin/core-settings/import-confirm">{}'
        body = body.format(_t(ctx, "BUILD-SETTINGS-PREVIEW"), listing,
                           _hidden("csrf_token", token) + '<input type="hidden" name="preview" value="' + _escape(marker) + '">' +
                           '<button type="submit">' + _t(ctx, "BUILD-SETTINGS-CONFIRM") + '</button>')
        body = body.replace(_hidden("csrf_token", token), _hidden("csrf_token", request.cookies.get("csrf", "")))
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    @app.post("/admin/core-settings/import-confirm")
    async def core_settings_import_confirm(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        preview = previews.pop(data.get("preview", ""), None)
        if preview is None or preview[0] != principal:
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 409)
        updates, old_values = preview[1], preview[2]
        rows = {(row["section"], row["key"]): row for row in catalogue()}
        for dotted, expected in old_values.items():
            section, key = dotted.split(".", 1)
            current = ctx.config.load_prompt(key) if section == "prompts" else current_value(ctx, rows[(section, key)])
            if current != expected:
                return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 409)
        if not await run_in_threadpool(_write, ctx, updates):
            return refused(ctx, request, token, "BUILD-SETTINGS-REFUSED", 409)
        ctx.auth.audit_admin_action(principal, "core_settings_import", "core")
        return done(ctx, token, "/admin/core-settings")

    @app.post("/admin/core-settings/save")
    async def core_settings_save(request: Request) -> Response:
        return await change(request, False)

    @app.post("/admin/core-settings/reset")
    async def core_settings_reset(request: Request) -> Response:
        return await change(request, True)
