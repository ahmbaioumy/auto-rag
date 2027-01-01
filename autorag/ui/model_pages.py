"""Administrator controls and health test for the app-owned model service."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import app_sources
from autorag.engine.ai_path import admin_choice, save_choices, setting_entry, stored_choice
from autorag.engine.config import ConfigError
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _escape, _text


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


def _mb(value: Any) -> int:
    return round(int(value) / (1024 * 1024))


_PLAN_KEYS = {"plan_thinking": "question_plan_thinking", "plan_wait_seconds": "question_plan_ai_seconds",
              "plan_think_wait_seconds": "question_plan_think_seconds",
              "dialog_way": "dialog_way", "confirm_way": "confirm_way"}  # the engine setting used until the admin saves
_WAITS = ("plan_wait_seconds", "plan_think_wait_seconds")
_THINKING = ("automatic", "always")
_SLOW = "slow_words_per_second"
# The group "AI profile": key -> (name, explanation). The admin's own values the chat reads instead of the profile's preset.
_PROFILE_NUMBERS = {"turn_seconds": ("TURN", "TURN-HELP"), "model_seconds": ("MODEL", "MODEL-HELP"),
                    "out_tokens": ("OUT", "OUT-HELP")}
# What only the preset holds (answer.dialog_profiles), and what is the same for every profile (answer.*): shown, not changed.
_PROFILE_FIXED = {"calls": ("CALLS", "CALLS-HELP"), "reads_first": ("READS", "READS-HELP")}
_PROFILE_SHARED = {"dialog_list_tokens": ("LIST", "LIST-HELP"), "dialog_rounds": ("ROUNDS", "ROUNDS-HELP")}
# What this page reads for its recommendation.
_PROFILE_LIMITS = {"profile_middle_memory_gb": "MIDDLE-MEMORY", "profile_strong_memory_gb": "STRONG-MEMORY",
                   "profile_strong_processors": "STRONG-PROCESSORS", "profile_middle_model_mb": "MIDDLE-SIZE",
                   "profile_strong_model_mb": "STRONG-SIZE",
                   "slow_words_per_second": "SLOW-SPEED"}


def setting_entries() -> dict[str, Any]:
    return {key: setting_entry(key) for key in ("answers_questions", *_PLAN_KEYS, "users_may_change",
                                                "learn_quiet_minutes", "closes_columns", "profile", *_PROFILE_NUMBERS, *_PROFILE_LIMITS)}


def _now(ctx: AdminContext, key: str) -> Any:
    if key not in _PLAN_KEYS:
        return admin_choice(ctx.config, key)
    value = stored_choice(ctx.config, key)
    return ctx.config.engine_setting("answer", _PLAN_KEYS[key]) if value is None else value


def recommended_profile(ctx: AdminContext, snapshot: dict[str, Any]) -> tuple[str, str]:
    """(profile, the sentence that says why): a company server, else what this PC carries, never more than the model is."""
    weak, middle, strong = setting_entry("profile")["range"]
    if snapshot.get("selected", {}).get("source") == "company":
        return strong, _text(ctx.config, "UI-ADMIN-PROFILE-WHY-COMPANY")
    limit = {key: admin_choice(ctx.config, key) for key in _PROFILE_LIMITS}
    memory = int(snapshot.get("total_memory") or 0) / 2 ** 30
    processors = int(snapshot.get("processors") or 0)
    level = 0
    if memory >= limit["profile_middle_memory_gb"]:
        level = 1
    if memory >= limit["profile_strong_memory_gb"] and processors >= limit["profile_strong_processors"]:
        level = 2
    facts = {"memory": round(memory), "processors": processors}
    chosen = Path(str(snapshot.get("selected", {}).get("model_file") or "")).name
    size = next((item["size"] for item in snapshot.get("files", ()) if item["name"] == chosen), None)
    if size is None:
        return (weak, middle, strong)[level], _text(ctx.config, "UI-ADMIN-PROFILE-WHY-PC", **facts)
    size = size / 2 ** 20
    carries = (size >= limit["profile_middle_model_mb"]) + (size >= limit["profile_strong_model_mb"])
    return (weak, middle, strong)[min(level, carries)], _text(ctx.config, "UI-ADMIN-PROFILE-WHY-MODEL",
                                                             size=round(size), **facts)


def _new_chat_on(ctx: AdminContext) -> bool:
    try:
        return str(_now(ctx, "dialog_way")) == "on"
    except Exception:  # noqa: BLE001 - a version without the new chat
        return False


def _allowed(ctx: AdminContext, entry: dict[str, Any]) -> str:
    low, high = entry["range"]
    if "lowest" in entry:
        return _text(ctx.config, "UI-ADMIN-PROFILE-RANGE-OR-ZERO", low=entry["lowest"], high=high)
    return _text(ctx.config, "UI-ADMIN-PROFILE-RANGE", low=low, high=high)


def _profile_group(ctx: AdminContext, snapshot: dict[str, Any]) -> str:
    """One group: the profile, the recommendation and, under "Show details", every value with who uses it."""
    entries = setting_entries()
    names = entries["profile"]["range"]
    presets = ctx.config.engine_setting("answer", "dialog_profiles")
    recommended, why = recommended_profile(ctx, snapshot)
    who = _t(ctx, "UI-ADMIN-PROFILE-USED" if _new_chat_on(ctx) else "UI-ADMIN-PROFILE-NOT-USED")

    def say(key: str) -> str:
        return _t(ctx, "UI-ADMIN-PROFILE-" + key)

    def of(name: str) -> str:
        return say(name.upper())

    def shown(value: Any) -> str:
        return say("READS-" + value.upper()) if isinstance(value, str) else _escape(str(value))

    def number(key: str, value_entry: dict[str, Any]) -> str:
        low, high = value_entry["range"]
        return ('<input name="{}" type="number" min="{}" max="{}" value="{}" data-recommended="{}" required '
                'aria-label="{}">').format(key, low, high, int(admin_choice(ctx.config, key)),
                                           value_entry["recommended"], say(_PROFILE_LIMITS.get(key)
                                           or _PROFILE_NUMBERS[key][0]))

    def row(label: str, cells: list[str]) -> str:
        return "<tr><th scope=\"row\">{}</th>{}</tr>".format(say(label), "".join("<td>{}</td>".format(c) for c in cells))

    def table(heads: list[str], rows: list[str]) -> str:
        return '<div class="table-scroll"><table class="run-table"><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
            "".join('<th scope="col">{}</th>'.format(say(h)) for h in heads), "".join(rows))

    def explain(meaning: str, user: str, default: Any = None, recommended: Any = None, allowed: str = "") -> str:
        """One cell: what it means, the default, the recommended value and the allowed ones, and who uses it."""
        numbers = "" if default is None else _t(ctx, "UI-ADMIN-PROFILE-NUMBERS", default=str(default),
                                                recommended=str(recommended))
        if allowed:
            numbers += " " + _t(ctx, "UI-ADMIN-PROFILE-ALLOWED", allowed=allowed)
        return "{}<br>{}{}<em>{}</em>".format(say(meaning), numbers, "<br>" if numbers else "", user)

    values = []
    for key, (label, explanation) in _PROFILE_NUMBERS.items():
        entry = entries[key]
        values.append(row(label, [*(shown(presets[n][key]) for n in names), number(key, entry), explain(
            explanation, who, _text(ctx.config, "UI-ADMIN-PROFILE-SAME"),
            _text(ctx.config, "UI-ADMIN-PROFILE-SAME"), _allowed(ctx, entry))]))
    for key, (label, explanation) in _PROFILE_FIXED.items():
        values.append(row(label, [*(shown(presets[n][key]) for n in names), say("FIXED"), explain(explanation, who)]))
    for key, (label, explanation) in _PROFILE_SHARED.items():
        value = shown(ctx.config.engine_setting("answer", key))
        values.append(row(label, [value, value, value, say("SHARED"), explain(explanation, who)]))
    limits = [row(label, [number(key, entries[key]), explain(
        "THRESHOLD-HELP", say("USED-SLOW" if key == _SLOW else "USED-PAGE"), entries[key]["default"], entries[key]["recommended"],
        _allowed(ctx, entries[key]))]) for key, label in _PROFILE_LIMITS.items()]
    now = str(admin_choice(ctx.config, "profile"))
    select = '<select name="profile" data-recommended="{}">{}</select>'.format(recommended, "".join(
        '<option value="{}"{}>{}</option>'.format(n, " selected" if n == now else "", of(n)) for n in names))
    summary = _t(ctx, "UI-ADMIN-PROFILE-SUMMARY", default=_text(ctx.config, "UI-ADMIN-PROFILE-" +
                 str(entries["profile"]["default"]).upper()),
                 recommended=_text(ctx.config, "UI-ADMIN-PROFILE-" + recommended.upper()))
    return ('<fieldset id="ai-profile"><legend>{}</legend><p>{}</p><p><label>{} {}</label> {}</p><p>{}<br>{}<br>{}</p>'
            '<details><summary>{}</summary>{}{}</details>'
            # a link, not a button: the form's only button stays "Save"
            '<p><a href="#ai-profile" class="button-link" role="button" data-profile-reset>{}</a> {}</p></fieldset>').format(
        say("HEADING"), say("INTRO"), say("LABEL"), select, who, say("HELP"), summary, _escape(why), say("DETAILS"),
        table(["SETTING", "WEAK", "MIDDLE", "STRONG", "YOURS", "MEANING"], values),
        table(["SETTING", "YOURS", "MEANING"], limits),
        say("RESET"), say("RESET-HELP"))


def _profile_choices(data: Any, entries: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """(the sent values of the group, the first key with a wrong value or ""). A field that was not sent stays as it is."""
    choices: dict[str, Any] = {}
    if "profile" in data:
        if data["profile"] not in entries["profile"]["range"]:
            return {}, "profile"
        choices["profile"] = data["profile"]
    for key in (*_PROFILE_NUMBERS, *_PROFILE_LIMITS):
        if key not in data:
            continue
        text = str(data[key]).strip()
        entry = entries[key]
        low, high = entry["range"]
        value = int(text) if text.isascii() and text.isdigit() and len(text) < 7 else None
        if value is None or not low <= value <= high or 0 < value < entry.get("lowest", low):
            return {}, key
        choices[key] = value
    return choices, ""


def _settings_form(ctx: AdminContext, csrf: str, notice: str, snapshot: dict[str, Any]) -> str:
    """Every setting of the AI that acts, each with its value now, the default and the recommended value."""
    entries = setting_entries()

    def field(label: str, control: str, key: str, help_key: str, say: Any, **values: Any) -> str:
        return '<p><label>{} {}</label><br>{} {}</p>'.format(
            _t(ctx, label), control, _t(ctx, help_key, **values),
            _t(ctx, "UI-ADMIN-AI-DEFAULT", default=say(entries[key]["default"]),
               recommended=say(entries[key]["recommended"])))

    def choose(key: str, pairs: list[tuple[str, str]], now: str) -> str:
        return '<select name="{}">{}</select>'.format(key, "".join('<option value="{}"{}>{}</option>'.format(
            value, " selected" if value == now else "", _t(ctx, text)) for value, text in pairs))

    on_off = [("on", "UI-ADMIN-AI-ON"), ("off", "UI-ADMIN-AI-OFF")]
    thinking = [(v, "UI-ADMIN-AI-THINKING-" + v.upper()) for v in _THINKING]
    fields = [field("UI-ADMIN-AI-THINKING", choose("plan_thinking", thinking, str(_now(ctx, "plan_thinking"))),
                    "plan_thinking", "UI-ADMIN-AI-THINKING-HELP",
                    lambda v: _text(ctx.config, "UI-ADMIN-AI-THINKING-" + str(v).upper()))]
    for key, label in zip(_WAITS, ("UI-ADMIN-AI-WAIT", "UI-ADMIN-AI-THINK-WAIT")):
        low, high = entries[key]["range"]
        control = '<input name="{}" type="number" min="{}" max="{}" value="{}" required>'.format(
            key, low, high, int(_now(ctx, key)))
        fields.append(field(label, control, key, "UI-ADMIN-AI-WAIT-HELP", str, low=low, high=high))
    low, high = entries["learn_quiet_minutes"]["range"]
    control = '<input name="learn_quiet_minutes" type="number" min="{}" max="{}" value="{}" required>'.format(
        low, high, int(_now(ctx, "learn_quiet_minutes")))
    fields.append(field("UI-ADMIN-AI-LEARN-QUIET", control, "learn_quiet_minutes", "UI-ADMIN-AI-LEARN-QUIET-HELP", str,
                        low=low, high=high))
    fields.append(field("UI-ADMIN-AI-CHAT", choose("dialog_way", on_off, "on" if _new_chat_on(ctx) else "off"),
                        "dialog_way", "UI-ADMIN-AI-CHAT-HELP",
                        lambda v: _text(ctx.config, "UI-ADMIN-AI-ON" if v == "on" else "UI-ADMIN-AI-OFF")))
    fields.append(field("UI-ADMIN-AI-CONFIRM", choose("confirm_way", on_off, str(_now(ctx, "confirm_way"))),
                        "confirm_way", "UI-ADMIN-AI-CONFIRM-HELP",
                        lambda v: _text(ctx.config, "UI-ADMIN-AI-ON" if v == "on" else "UI-ADMIN-AI-OFF")))
    fields.append(field("UI-ADMIN-AI-CLOSES", choose("closes_columns", on_off,
                  "on" if _now(ctx, "closes_columns") else "off"), "closes_columns", "UI-ADMIN-AI-CLOSES-HELP",
                  lambda v: _text(ctx.config, "UI-ADMIN-AI-ON" if v else "UI-ADMIN-AI-OFF")))
    fields.append(field("UI-ADMIN-AI-USERS", choose("users_may_change", on_off,
                  "on" if _now(ctx, "users_may_change") else "off"), "users_may_change", "UI-ADMIN-AI-USERS-HELP",
                  lambda v: _text(ctx.config, "UI-ADMIN-AI-ON" if v else "UI-ADMIN-AI-OFF")))
    fields.append(_profile_group(ctx, snapshot))
    form = ('<h2 id="ai">{}</h2><form method="post" action="/admin/model/settings">'
            '<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="answers_questions" value="{}">{}<button>{}</button></form>'
            '<script src="/static/ai_profile.js" defer></script>').format(
        _t(ctx, "UI-ADMIN-AI-HEADING"), csrf, "on" if _now(ctx, "answers_questions") else "off",
        "".join(fields), _t(ctx, "UI-ADMIN-AI-SAVE"))
    return '{}<details><summary>{}</summary>{}</details>'.format(
        notice, _t(ctx, "w2.screen.more_settings"), form)


def _list_drives() -> tuple[str, ...]:
    if hasattr(os, "listdrives"):
        drives = tuple(d for d in os.listdrives() if d)
        if drives:
            return drives
    if os.name == "nt":
        return tuple(f"{letter}:\\" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{letter}:\\"))
    return ("/",)


def _answer_switch(ctx: AdminContext, csrf: str) -> str:
    pairs = (("on", "UI-ADMIN-AI-ON"), ("off", "UI-ADMIN-AI-OFF"))
    current = "on" if _now(ctx, "answers_questions") else "off"
    options = "".join('<option value="{}"{}>{}</option>'.format(
        value, " selected" if value == current else "", _t(ctx, label)) for value, label in pairs)
    return ('<form class="answer-switch" method="post" action="/admin/model/answers">'
            '<input type="hidden" name="csrf_token" value="{}"><label for="answers-questions">{}</label>'
            '<select id="answers-questions" name="answers_questions">{}</select><p>{}</p>'
            '<button class="secondary">{}</button></form>').format(
                csrf, _t(ctx, "UI-ADMIN-AI-ANSWERS"), options, _t(ctx, "UI-ADMIN-AI-ANSWERS-HELP"),
                _t(ctx, "UI-ADMIN-AI-ANSWERS-SAVE"))


_SQL_SWITCH = "sources.sql_server_enabled"
_SQL_FIELD = "sql_server_enabled"


def sql_switch_form(ctx: AdminContext, csrf: str) -> str:
    """The admin's one SQL Server switch: the group "Data sources" of the settings page."""
    spec = ctx.config.setting_spec(_SQL_SWITCH)
    now = bool(ctx.config.load().get(_SQL_SWITCH))
    said = {True: "UI-ADMIN-AI-ON", False: "UI-ADMIN-AI-OFF"}
    options = "".join('<option value="{}"{}>{}</option>'.format(
        "on" if value else "off", " selected" if value is now else "", _t(ctx, said[value])) for value in (True, False))
    return ('<section id="sql-server"><h2>{}</h2><form method="post" action="/admin/model/sql-server">'
            '<input type="hidden" name="csrf_token" value="{}"><p><label>{} <select name="{}">{}</select></label><br>{} {}'
            '</p><button class="secondary">{}</button></form></section>').format(
        _t(ctx, "UI-SOURCES-PAGE"), csrf, _escape(spec["admin_label"]), _SQL_FIELD, options, _escape(spec["help"]),
        _t(ctx, "UI-ADMIN-AI-DEFAULT", default=_text(ctx.config, said[bool(spec["default"])]),
           recommended=_text(ctx.config, said[bool(spec["recommended"])])), _t(ctx, "UI-SAVE"))


async def model_body(ctx: AdminContext, request: Request, notice: str = "") -> str:
    if ctx.model is None:
        return "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-MODEL"), _t(ctx, "UI-ADMIN-MODEL-UNAVAILABLE"))
    snapshot = await run_in_threadpool(ctx.model.snapshot)
    folder_path = request.query_params.get("folder") or str(snapshot.get("model_folder", ""))
    listing = await run_in_threadpool(ctx.model.list_folder, folder_path or None)
    folder_path = str(listing.get("path") or folder_path)
    csrf = _escape(request.cookies.get("csrf", ""))
    drives = await run_in_threadpool(_list_drives)
    drive_buttons = "".join('<form method="get" action="/admin/model"><input type="hidden" name="folder" value="{}">'
                            '<button class="secondary" type="submit">{}</button></form>'.format(
                                _escape(drive), _escape(drive))
                            for drive in drives)
    parent = Path(folder_path).parent if folder_path else None
    up_button = ('<form method="get" action="/admin/model"><input type="hidden" name="folder" value="{}">'
                 '<button class="secondary" type="submit">{}</button></form>'.format(
                     _escape(str(parent)), _t(ctx, "w2.screen.model.up"))
                 if parent is not None and str(parent) != str(Path(folder_path)) else "")
    folder_nav = '<div class="folder-nav" aria-label="{}">{}{}</div>'.format(
        _t(ctx, "w2.screen.model.drives"), drive_buttons, up_button)
    fits_keys = {"yes": "UI-ADMIN-MODEL-FITS-YES", "tight": "UI-ADMIN-MODEL-FITS-TIGHT", "no": "UI-ADMIN-MODEL-FITS-NO"}
    folder_links = "".join('<form method="get" action="/admin/model"><input type="hidden" name="folder" value="{}">'
                           '<button class="secondary" type="submit" title="{} {}">{}</button></form>'.format(
                               _escape(str(Path(folder_path) / name)), _t(ctx, "w2.screen.model.open_folder"),
                               _escape(name), _escape(name))
                           for name in listing.get("folders", ()))
    choose_folder = ('<form method="post" action="/admin/model/folder"><input type="hidden" name="csrf_token" value="{}">'
                     '<input type="hidden" name="folder" value="{}"><button class="secondary">{}</button></form>'.format(
                         csrf, _escape(folder_path), _t(ctx, "w2.screen.model.use_folder"))) if not listing.get("error") else ""
    browse_error = '<p class="error-card">{}</p>'.format(_escape(str(listing["error"]))) if listing.get("error") else ""
    empty_models = '<p>{}</p>'.format(_t(ctx, "w2.screen.model.empty")) \
        if not listing.get("files") and not listing.get("error") else ""
    browse = ('<section class="card"><h2>{}</h2>{}<form class="folder-path" method="get" action="/admin/model">'
              '<label for="model-folder">{}</label><input id="model-folder" name="folder" value="{}">'
              '<button class="secondary">{}</button></form>{}<div class="model-browser-list">{}{}</div>{}</section>').format(
        _t(ctx, "w2.screen.model.browse"), folder_nav, _t(ctx, "w2.screen.model.current_folder"),
        _escape(folder_path), _t(ctx, "w2.screen.model.open_folder"), browse_error, folder_links, empty_models, choose_folder)
    company = await run_in_threadpool(ctx.model.company_allowed)
    reason = ""
    if snapshot.get("reason_id"):
        reason = "<p class=\"error-card\">{}</p>".format(_t(
            ctx, snapshot["reason_id"], **{k: _mb(v) if isinstance(v, int) else v for k, v in snapshot.get("reason_values", {}).items()}))
        if snapshot["state"] == "ready":
            reason = "<p class=\"error-card\">{}</p>".format(_t(ctx, "UI-ADMIN-MODEL-OLD-KEPT")) + reason
    measured = ""
    slow_notice = ""
    test_seconds = snapshot.get("test_seconds")
    words_per_second = snapshot.get("test_words_per_second")
    if test_seconds is not None and words_per_second is not None:
        measured = "<p>{}</p>".format(_t(ctx, "UI-ADMIN-MODEL-TEST-MEASURED",
                                          seconds="{:.1f}".format(test_seconds),
                                          words_per_second="{:.1f}".format(words_per_second)))
        if words_per_second < _now(ctx, _SLOW):
            slow_notice = "<p class=\"notice\">{}</p>".format(_t(ctx, "UI-ADMIN-MODEL-SLOW"))
    result = snapshot.get("test_result") or {}
    state_name = str(snapshot["state"])
    if state_name == "not_chosen" and not snapshot.get("selected"):
        status_text = _escape(_text(ctx.config, "UI-ADMIN-MODEL-STATE-NOT_CHOSEN"))
        result_text = ""
    elif state_name == "not_chosen":
        status_text = _escape(_text(ctx.config, "UI-ADMIN-MODEL-STATE-SAVED"))
        result_text = ""
    else:
        status_text = _escape(_text(ctx.config, "UI-ADMIN-MODEL-STATUS", state=_text(
            ctx.config, "UI-ADMIN-MODEL-STATE-" + state_name.upper())))
        result_text = _escape(str(result.get("text") or _text(ctx.config, "w2.ai.test.untested")))
    if snapshot["state"] == "ready":
        test_result = '<div class="model-test-result ready" role="status"><p>{}</p>{}</div>'.format(status_text, measured)
    elif not result_text:
        test_result = '<div class="model-test-result untested" role="status"><p>{}</p></div>'.format(status_text)
    else:
        test_result = '<div class="model-test-result {}" role="status"><p>{}</p><p>{}</p></div>'.format(
            "failed" if snapshot["state"] == "failed" else "working" if snapshot["state"] == "starting" else "untested",
            status_text, result_text)
    selected = snapshot.get("selected", {})
    if selected.get("source") == "local":
        selected_text = _t(ctx, "UI-ADMIN-MODEL-SELECTED-LOCAL",
                           name=Path(str(selected.get("model_file", ""))).name)
    elif selected.get("source") == "company":
        selected_text = _t(ctx, "UI-ADMIN-MODEL-SELECTED-COMPANY", address=selected.get("endpoint", ""))
    else:
        selected_text = _t(ctx, "UI-ADMIN-MODEL-NOT-CHOSEN")
    if state_name == "not_chosen" and not selected:
        selected_text = ""
    in_use = Path(str(selected.get("model_file") or "")).name  # the list starts at the model in use, not at the first file
    options = "".join('<option value="{}"{}>{} — {} — {}</option>'.format(
        _escape(item["name"]), " selected" if item["name"] == in_use else "", _escape(item["name"]),
        _t(ctx, "UI-ADMIN-MODEL-FILE-BROKEN") if item.get("broken") else _t(ctx, "UI-ADMIN-MODEL-FILE-SIZE", size=_mb(item["size"])),
        _t(ctx, "UI-ADMIN-MODEL-FILE-BROKEN") if item.get("broken") else _t(ctx, fits_keys[item["fits"]]))
        for item in listing.get("files", ()))
    if company:
        source = ('<label>{}</label><select name="source"><option value="local">{}</option>'
                  '<option value="company">{}</option></select>').format(
                      _t(ctx, "UI-ADMIN-MODEL-SOURCE"), _t(ctx, "UI-ADMIN-MODEL-LOCAL"), _t(ctx, "UI-ADMIN-MODEL-COMPANY"))
        server = ('<label>{}</label><input name="endpoint" type="url"><label>{}</label>'
                  '<input name="api_key" type="password" autocomplete="new-password">').format(
                      _t(ctx, "UI-ADMIN-MODEL-ENDPOINT"), _t(ctx, "UI-ADMIN-MODEL-KEY"))
        note = ""
    else:
        source, server = '<input type="hidden" name="source" value="local">', ""
        note = "<p>{}</p>".format(_t(ctx, "UI-ADMIN-MODEL-COMPANY-LOCKED"))
    form = ('<form method="post" action="/admin/model/test"><input type="hidden" name="csrf_token" value="{}">{}'
            '<label>{}</label><select name="model_file">{}</select>{}<button>{}</button></form>{}').format(
                csrf, source, _t(ctx, "UI-ADMIN-MODEL-FILE"), options, server, _t(ctx, "UI-ADMIN-MODEL-TEST"), note)
    refresh = ""
    if snapshot["state"] == "starting":  # the same way the update page follows a running update
        refresh = _text(ctx.config, "UI-ADMIN-MODEL-POLL-ATTRIBUTE",
                        seconds=ctx.config.engine_setting("app_model", "page_refresh_seconds"))
        refresh += '><script src="/static/htmx.min.js" defer></script'
    shown = request.query_params.get("saved") in ("1", "folder")
    if request.query_params.get("saved") == "folder" and not notice:
        notice = '<p class="notice" role="status">{}</p>'.format(_t(ctx, "w2.screen.model.folder_saved"))
    if shown and not notice:
        notice = '<p class="card" role="status">{}</p>'.format(_t(ctx, "UI-ADMIN-AI-SAVED"))
    server_notice = '<p class="notice model-server-notice" role="status">{}</p>'.format(_escape(str(snapshot["server_notice"]))) if snapshot.get("server_notice") else ""
    return ('<h1>{}</h1><p>{}</p>{}<section id="model-panel" ' + refresh + '><div class="model-test-row">{}{}{}</div>{}'
            '<p>{}</p>{}<h2>{}</h2>{}</section>{}').format(
        _t(ctx, "UI-ADMIN-MODEL"), _t(ctx, "UI-ADMIN-MODEL-HELP"), browse, test_result,
        _answer_switch(ctx, csrf), slow_notice, server_notice, selected_text, reason,
        _t(ctx, "UI-ADMIN-MODEL-CHOOSE"), form,
        _settings_form(ctx, csrf, notice, snapshot))


def register(app: FastAPI, ctx: AdminContext) -> None:
    @app.get("/admin/model")
    async def admin_model(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        result = ctx.page(await model_body(ctx, request), 200)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/model/folder")
    async def save_model_folder(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.model is None:
            return done(ctx, token, "/admin/model")
        saved, reason = await run_in_threadpool(ctx.model.set_model_folder, data.get("folder", ""))
        if saved:
            ctx.auth.audit_admin_action(admin, "model_folder", "local_models")
            return done(ctx, token, "/admin/model?saved=folder")
        notice = '<p class="error-card">{}</p>'.format(_t(ctx, reason or "UI-ADMIN-MODEL-TEST-FAILED"))
        result = ctx.page(await model_body(ctx, request, notice), 400)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/model/settings")
    async def save_settings(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        entries = setting_entries()
        choices: dict[str, Any] = {}
        if data.get("answers_questions") in ("on", "off"):
            choices["answers_questions"] = data["answers_questions"] == "on"
        if data.get("plan_thinking") in _THINKING:
            choices["plan_thinking"] = data["plan_thinking"]
        users = data.get("users_may_change")
        for key in _WAITS:
            text = str(data.get(key, "")).strip()
            if text.isascii() and text.isdigit() and len(text) < 7:
                choices[key] = int(text)
        complete = len(choices) == 2 + len(_WAITS) and users in (None, "on", "off")
        quiet = str(data.get("learn_quiet_minutes", "")).strip()
        if quiet.isascii() and quiet.isdigit() and len(quiet) < 7:
            choices["learn_quiet_minutes"] = int(quiet)
        if data.get("dialog_way") in ("on", "off"):
            choices["dialog_way"] = data["dialog_way"]
        if data.get("confirm_way") in ("on", "off"):
            choices["confirm_way"] = data["confirm_way"]
        if data.get("closes_columns") in ("on", "off"):
            choices["closes_columns"] = data["closes_columns"] == "on"
        if users in ("on", "off"):
            choices["users_may_change"] = users == "on"
        profile, wrong = _profile_choices(data, entries)
        choices.update(profile)
        unchanged = all(admin_choice(ctx.config, key) == value for key, value in choices.items())
        if not wrong and complete and await run_in_threadpool(save_choices, ctx.config, choices):
            ctx.auth.audit_admin_action(admin, "ai_settings", "configured_model")
            if ctx.publish_state is not None and not unchanged:
                ctx.publish_state.reopen("UI-PUBLISH-STEP-1")
            return done(ctx, token, "/admin/model?saved=1#ai")
        low, high = entries[_WAITS[0]]["range"]
        notice = '<p class="error-card">{}</p>'.format(_t(ctx, "UI-ADMIN-AI-NOT-SAVED", low=low, high=high))
        if wrong:
            label = {**{k: v[0] for k, v in _PROFILE_NUMBERS.items()}, **_PROFILE_LIMITS}.get(wrong, "LABEL")
            allowed = (", ".join(_text(ctx.config, "UI-ADMIN-PROFILE-" + n.upper()) for n in entries[wrong]["range"])
                       if wrong == "profile" else _allowed(ctx, entries[wrong]))
            notice = '<p class="error-card">{}</p>'.format(_t(
                ctx, "UI-ADMIN-PROFILE-NOT-SAVED", name=_text(ctx.config, "UI-ADMIN-PROFILE-" + label), allowed=allowed))
        result = ctx.page(await model_body(ctx, request, notice), 400)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/model/sql-server")
    async def save_sql_switch(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        choice = data.get(_SQL_FIELD)
        if choice not in ("on", "off"):
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 403)
        on = choice == "on"
        try:
            await run_in_threadpool(ctx.config.save, app_sources.sql_switch_updates(ctx.config, on))
        except ConfigError:
            return refused(ctx, request, token, "UI-SETTINGS-NOT-SAVED", 409)
        ctx.auth.audit_admin_action(admin, "setting_change", "{}={}".format(_SQL_SWITCH, choice))
        if ctx.sources is not None:
            await run_in_threadpool(ctx.sources.server_switch_changed, on)
        if data.get("back") == "sources":  # the button of step 2 "Connect your data": on to the connection form
            return done(ctx, token, "/admin/sources?kind=sql_server#connect")
        return done(ctx, token, "/admin/core-settings#sql-server")

    @app.post("/admin/model/answers")
    async def save_answer_choice(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        choice = data.get("answers_questions")
        if choice not in ("on", "off"):
            return done(ctx, token, "/admin/model")
        if choice == "on" and (ctx.model is None or (await run_in_threadpool(ctx.model.snapshot)).get("state") != "ready"):
            notice = '<p class="error-card">{}</p>'.format(_t(ctx, "UI-ADMIN-MODEL-TEST-REQUIRED"))
            result = ctx.page(await model_body(ctx, request, notice), 409)
            ctx.keep_session(result, token)
            return result
        before = bool(_now(ctx, "answers_questions"))
        saved = await run_in_threadpool(save_choices, ctx.config, {"answers_questions": choice == "on"})
        if not saved:
            notice = '<p class="error-card">{}</p>'.format(_t(ctx, "UI-ADMIN-AI-NOT-SAVED"))
            result = ctx.page(await model_body(ctx, request, notice), 500)
            ctx.keep_session(result, token)
            return result
        if before != (choice == "on") and ctx.publish_state is not None:
            ctx.publish_state.reopen("UI-PUBLISH-STEP-1")
        ctx.auth.audit_admin_action(admin, "ai_settings", "answers_questions")
        return done(ctx, token, "/admin/model?saved=answers")

    @app.post("/admin/model/test")
    async def test_model(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        service = ctx.model
        if service is None:
            return done(ctx, token, "/admin/model")
        source = data.get("source", "")
        selected = service.snapshot().get("selected", {})
        if source == "local":
            model_file = service.model_file_path(data.get("model_file", ""))
            unchanged = selected.get("source") == source and Path(str(selected.get("model_file", ""))).name == model_file.name
            accepted = await run_in_threadpool(service.test_choice, source=source, model_file=model_file)
        else:
            unchanged = selected.get("source") == source and selected.get("endpoint") == data.get("endpoint", "")
            accepted = await run_in_threadpool(service.test_choice, source=source,
                                               endpoint=data.get("endpoint", ""),
                                               api_key=data.get("api_key") or None)
        if accepted:
            answers_were_on = bool(_now(ctx, "answers_questions"))
            enabled = await run_in_threadpool(save_choices, ctx.config, {"answers_questions": True})
            if not enabled:
                notice = '<p class="error-card">{}</p>'.format(_t(ctx, "UI-ADMIN-AI-NOT-SAVED"))
                result = ctx.page(await model_body(ctx, request, notice), 500)
                ctx.keep_session(result, token)
                return result
            ctx.auth.audit_admin_action(admin, "model_test", "configured_model")
            if ctx.publish_state is not None and (not unchanged or not answers_were_on):
                ctx.publish_state.reopen("UI-PUBLISH-STEP-1")
            ctx.auth.audit_admin_action(admin, "ai_settings", "answers_questions")
            # in the first setup the next step comes by itself
            first = ctx.sources is not None and not ctx.sources._connections()  # noqa: SLF001
            return done(ctx, token, "/admin/sources" if first else "/admin/model")
        ctx.auth.audit_admin_action(admin, "model_test_failed", "configured_model")
        result = ctx.page(await model_body(ctx, request), 400)
        ctx.keep_session(result, token)
        return result
