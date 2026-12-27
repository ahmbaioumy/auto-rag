"""Administrator controls and health test for the app-owned model service."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine.ai_path import admin_choice, save_choices, setting_entry, stored_choice
from autorag.ui.admin_pages import AdminContext, done, guard
from autorag.ui.server import _escape, _text


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


def _mb(value: Any) -> int:
    return round(int(value) / (1024 * 1024))


_PLAN_KEYS = {"plan_thinking": "question_plan_thinking", "plan_wait_seconds": "question_plan_ai_seconds",
              "plan_think_wait_seconds": "question_plan_think_seconds"}  # the engine setting used until the admin saves
_WAITS = ("plan_wait_seconds", "plan_think_wait_seconds")
_THINKING = ("automatic", "always")


def setting_entries() -> dict[str, Any]:
    return {key: setting_entry(key) for key in ("profile", "answers_questions", *_PLAN_KEYS, "users_may_change",
                                                "learn_quiet_minutes")}


def _now(ctx: AdminContext, key: str) -> Any:
    if key not in _PLAN_KEYS:
        return admin_choice(ctx.config, key)
    value = stored_choice(ctx.config, key)
    return ctx.config.engine_setting("answer", _PLAN_KEYS[key]) if value is None else value


_PROFILE_ROWS = ("profile_context_tokens", "profile_cached_prefix", "profile_new_text_tokens",
                "profile_output_tokens", "profile_calls_per_turn", "profile_search_mode",
                "profile_deadline_seconds", "profile_model_deadline_seconds", "profile_read_first",
                "profile_large_list_mode")


def _recommended_profile(ctx: AdminContext, snapshot: dict[str, Any], company: bool) -> str:
    profiles = setting_entry("profile")["range"]
    if company:
        return profiles[-1]
    memory = int(snapshot.get("free_memory") or 0)
    middle = setting_entry("profile_recommendation_middle_memory_bytes")["default"]
    strong = setting_entry("profile_recommendation_strong_memory_bytes")["default"]
    if memory >= strong:
        return profiles[-1]
    if memory >= middle:
        return profiles[1]
    return profiles[0]


def _profile_details(ctx: AdminContext) -> str:
    rows = []
    profiles = setting_entry("profile")["range"]
    for key in _PROFILE_ROWS:
        entry = setting_entry(key)
        values = entry["profiles"]
        cells = "".join("<td>{}</td>".format(_escape(_profile_value(ctx, values[profile])))
                        for profile in profiles)
        rows.append("<tr><th>{}</th>{}<td>{}</td><td>{}</td><td>{}</td></tr>".format(
            _escape(entry["name"]), cells, _escape(_profile_value(ctx, entry["default"])),
            _escape(_profile_value(ctx, entry["recommended"])),
            _t(ctx, "UI-ADMIN-PROFILE-RANGE-SUMMARY", allowed=_escape(_profile_range(ctx, entry["range"])),
               explanation=_t(ctx, entry["help"]))))
    return ("<details><summary>{}</summary><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></details>".format(
        _t(ctx, "UI-ADMIN-PROFILE-DETAILS"), "".join("<th>{}</th>".format(_t(ctx, key)) for key in
        ("UI-ADMIN-PROFILE-SETTING", "UI-ADMIN-PROFILE-WEAK", "UI-ADMIN-PROFILE-MIDDLE",
         "UI-ADMIN-PROFILE-STRONG", "UI-ADMIN-PROFILE-DEFAULT", "UI-ADMIN-PROFILE-RECOMMENDED",
         "UI-ADMIN-PROFILE-RANGE-HELP")), "".join(rows)))


def _profile_value(ctx: AdminContext, value: Any) -> str:
    labels = {"rights_cut_list": "UI-ADMIN-PROFILE-CACHED-PREFIX",
              "code": "UI-ADMIN-PROFILE-CODE", "code_top_20_entries": "UI-ADMIN-PROFILE-CODE-TOP",
              "code_only": "UI-ADMIN-PROFILE-CODE-ONLY",
              "selected_with_dependencies": "UI-ADMIN-PROFILE-SELECTED-DEPENDENCIES",
              "model_after_incomplete": "UI-ADMIN-PROFILE-MODEL-AFTER-CODE",
              "model_with_agreement": "UI-ADMIN-PROFILE-MODEL-AGREEMENT"}
    if value in labels:
        return _t(ctx, labels[value])
    return format(value, ",") if isinstance(value, int) else str(value)


def _profile_range(ctx: AdminContext, values: list[Any]) -> str:
    if len(values) == 2 and all(isinstance(value, int) for value in values):
        return _t(ctx, "UI-ADMIN-PROFILE-RANGE-TO", low=_profile_value(ctx, values[0]),
                  high=_profile_value(ctx, values[1]))
    return ", ".join(_profile_value(ctx, value) for value in values)


def _profile_label(value: str) -> str:
    return {"weak": "UI-ADMIN-PROFILE-WEAK", "middle": "UI-ADMIN-PROFILE-MIDDLE",
            "strong": "UI-ADMIN-PROFILE-STRONG"}[value]


def _settings_form(ctx: AdminContext, csrf: str, notice: str, snapshot: dict[str, Any], company: bool) -> str:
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
    fields = [field("UI-ADMIN-AI-ANSWERS", choose("answers_questions", on_off,
                    "on" if _now(ctx, "answers_questions") else "off"), "answers_questions", "UI-ADMIN-AI-ANSWERS-HELP",
                    lambda v: _text(ctx.config, "UI-ADMIN-AI-ON" if v else "UI-ADMIN-AI-OFF")),
              field("UI-ADMIN-AI-THINKING", choose("plan_thinking", thinking, str(_now(ctx, "plan_thinking"))),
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
    fields.append(field("UI-ADMIN-AI-USERS", choose("users_may_change", on_off,
                  "on" if _now(ctx, "users_may_change") else "off"), "users_may_change", "UI-ADMIN-AI-USERS-HELP",
                  lambda v: _text(ctx.config, "UI-ADMIN-AI-ON" if v else "UI-ADMIN-AI-OFF")))
    recommended = _recommended_profile(ctx, snapshot, company)
    profile_options = [(value, _profile_label(value)) for value in entries["profile"]["range"]]
    profile_select = choose("profile", profile_options, str(admin_choice(ctx.config, "profile")))
    profile_default = _text(ctx.config, _profile_label(str(entries["profile"]["default"])))
    profile_recommended = _text(ctx.config, _profile_label(recommended))
    profile_range = ", ".join(_text(ctx.config, _profile_label(value))
                               for value in entries["profile"]["range"])
    profile_control = ('<p><label>{}</label><br>{}<br>{}</p><button type="button" data-profile-recommended="{}">{}</button>{}') .format(
        _t(ctx, "UI-ADMIN-PROFILE-LABEL"), profile_select,
        _t(ctx, "UI-ADMIN-PROFILE-SUMMARY", default=profile_default, recommended=profile_recommended,
           allowed=profile_range), recommended, _t(ctx, "UI-ADMIN-PROFILE-RESET"), _profile_details(ctx))
    fields.append(profile_control)
    return ('<h2 id="ai">{}</h2>{}<form method="post" action="/admin/model/settings">'
            '<input type="hidden" name="csrf_token" value="{}">{}<button>{}</button></form>'
            '<script src="/static/ai_profile.js" defer></script>').format(
        _t(ctx, "UI-ADMIN-PROFILE-HEADING"), notice, csrf, "".join(fields), _t(ctx, "UI-ADMIN-AI-SAVE"))


async def model_body(ctx: AdminContext, request: Request, notice: str = "") -> str:
    if ctx.model is None:
        return "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-MODEL"), _t(ctx, "UI-ADMIN-MODEL-UNAVAILABLE"))
    snapshot = await run_in_threadpool(ctx.model.snapshot)
    state = _escape(_text(ctx.config, "UI-ADMIN-MODEL-STATUS", state=_text(
        ctx.config, "UI-ADMIN-MODEL-STATE-" + str(snapshot["state"]).upper())))
    company = await run_in_threadpool(ctx.model.company_allowed)
    reason = ""
    if snapshot.get("reason_id"):
        reason = "<p class=\"error-card\">{}</p>".format(_t(
            ctx, snapshot["reason_id"], **{k: _mb(v) if isinstance(v, int) else v for k, v in snapshot.get("reason_values", {}).items()}))
        if snapshot["state"] == "ready":
            reason = "<p class=\"error-card\">{}</p>".format(_t(ctx, "UI-ADMIN-MODEL-OLD-KEPT")) + reason
    selected = snapshot.get("selected", {})
    if selected.get("source") == "local":
        selected_text = _t(ctx, "UI-ADMIN-MODEL-SELECTED-LOCAL",
                           name=Path(str(selected.get("model_file", ""))).name)
    elif selected.get("source") == "company":
        selected_text = _t(ctx, "UI-ADMIN-MODEL-SELECTED-COMPANY", address=selected.get("endpoint", ""))
    else:
        selected_text = _t(ctx, "UI-ADMIN-MODEL-NOT-CHOSEN")
    entries = []
    fits_keys = {"yes": "UI-ADMIN-MODEL-FITS-YES", "tight": "UI-ADMIN-MODEL-FITS-TIGHT",
                 "no": "UI-ADMIN-MODEL-FITS-NO"}
    for item in snapshot["files"]:
        if item.get("broken"):
            entries.append("<li>{} — {}</li>".format(_escape(item["name"]), _t(ctx, "UI-ADMIN-MODEL-FILE-BROKEN")))
            continue
        entries.append("<li>{} — {} — {}</li>".format(
            _escape(item["name"]), _t(ctx, "UI-ADMIN-MODEL-FILE-SIZE", size=_mb(item["size"])),
            _t(ctx, fits_keys[item["fits"]])))
    if not entries:
        entries.append("<li>{}</li>".format(_t(ctx, "UI-ADMIN-MODEL-NO-FILES", folder=snapshot["model_folder_name"])))
    in_use = Path(str(selected.get("model_file") or "")).name  # the list starts at the model in use, not at the first file
    options = "".join('<option value="{}"{}>{}</option>'.format(
        _escape(item["name"]), " selected" if item["name"] == in_use else "", _escape(item["name"]))
        for item in snapshot["files"])
    csrf = _escape(request.cookies.get("csrf", ""))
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
    shown = request.query_params.get("saved") == "1"
    if shown and not notice:
        notice = '<p class="card" role="status">{}</p>'.format(_t(ctx, "UI-ADMIN-AI-SAVED"))
    return ('<h1>{}</h1><p>{}</p><section id="model-panel" ' + refresh + '><p>{}</p><p>{}</p>{}<h2>{}</h2>{}<h3>{}</h3>'
            '<ul>{}</ul></section>{}').format(
        _t(ctx, "UI-ADMIN-MODEL"), _t(ctx, "UI-ADMIN-MODEL-HELP"), state, selected_text, reason,
        _t(ctx, "UI-ADMIN-MODEL-CHOOSE"), form, _t(ctx, "UI-ADMIN-MODEL-FILES"), "".join(entries),
        _settings_form(ctx, csrf, notice, snapshot, company))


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
        if data.get("profile") in entries["profile"]["range"]:
            choices["profile"] = data["profile"]
        if data.get("plan_thinking") in _THINKING:
            choices["plan_thinking"] = data["plan_thinking"]
        users = data.get("users_may_change")
        for key in _WAITS:
            text = str(data.get(key, "")).strip()
            if text.isascii() and text.isdigit() and len(text) < 7:
                choices[key] = int(text)
        complete = len(choices) == 3 + len(_WAITS) and users in (None, "on", "off")
        quiet = str(data.get("learn_quiet_minutes", "")).strip()
        if quiet.isascii() and quiet.isdigit() and len(quiet) < 7:
            choices["learn_quiet_minutes"] = int(quiet)
        if users in ("on", "off"):
            choices["users_may_change"] = users == "on"
        if complete and await run_in_threadpool(save_choices, ctx.config, choices):
            ctx.auth.audit_admin_action(admin, "ai_settings", "configured_model")
            return done(ctx, token, "/admin/model?saved=1#ai")
        low, high = entries[_WAITS[0]]["range"]
        notice = '<p class="error-card">{}</p>'.format(_t(ctx, "UI-ADMIN-AI-NOT-SAVED", low=low, high=high))
        result = ctx.page(await model_body(ctx, request, notice), 400)
        ctx.keep_session(result, token)
        return result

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
        if source == "local":
            model_file = service.model_file_path(data.get("model_file", ""))
            accepted = await run_in_threadpool(service.test_choice, source=source, model_file=model_file)
        else:
            accepted = await run_in_threadpool(service.test_choice, source=source,
                                               endpoint=data.get("endpoint", ""),
                                               api_key=data.get("api_key") or None)
        if accepted:
            ctx.auth.audit_admin_action(admin, "model_test", "configured_model")
            return done(ctx, token, "/admin/model")
        ctx.auth.audit_admin_action(admin, "model_test_failed", "configured_model")
        result = ctx.page(await model_body(ctx, request), 400)
        ctx.keep_session(result, token)
        return result
