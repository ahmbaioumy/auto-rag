"""Administrator controls and health test for the app-owned model service."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui.admin_pages import AdminContext, done, guard
from autorag.ui.server import _escape, _text


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


async def model_body(ctx: AdminContext, request: Request) -> str:
    if ctx.model is None:
        return "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-MODEL"), _t(ctx, "UI-ADMIN-MODEL-UNAVAILABLE"))
    snapshot = await run_in_threadpool(ctx.model.snapshot)
    state = _t(ctx, "UI-ADMIN-MODEL-STATE-" + str(snapshot["state"]).upper())
    reason = ""
    if snapshot.get("reason_id"):
        reason = "<p class=\"error-card\">{}</p>".format(
            _t(ctx, snapshot["reason_id"], **snapshot.get("reason_values", {})))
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
        entries.append("<li>{} — {} — {}</li>".format(
            _escape(item["name"]), _t(ctx, "UI-ADMIN-MODEL-FILE-SIZE", size=item["size"]),
            _t(ctx, fits_keys[item["fits"]])))
    if not entries:
        entries.append("<li>{}</li>".format(_t(ctx, "UI-ADMIN-MODEL-NO-FILES", folder=snapshot["model_folder_name"])))
    options = "".join('<option value="{}">{}</option>'.format(_escape(item["name"]), _escape(item["name"]))
                      for item in snapshot["files"])
    csrf = _escape(request.cookies.get("csrf", ""))
    form = '<form method="post" action="/admin/model/test"><input type="hidden" name="csrf_token" value="{}">' \
           '<label>{}</label><select name="source"><option value="local">{}</option><option value="company">{}</option></select>' \
           '<label>{}</label><select name="model_file">{}</select><label>{}</label><input name="endpoint" type="url">' \
           '<label>{}</label><input name="api_key" type="password" autocomplete="new-password">' \
           '<button>{}</button></form>'.format(
               csrf, _t(ctx, "UI-ADMIN-MODEL-SOURCE"), _t(ctx, "UI-ADMIN-MODEL-LOCAL"),
               _t(ctx, "UI-ADMIN-MODEL-COMPANY"), _t(ctx, "UI-ADMIN-MODEL-FILE"), options,
               _t(ctx, "UI-ADMIN-MODEL-ENDPOINT"), _t(ctx, "UI-ADMIN-MODEL-KEY"), _t(ctx, "UI-ADMIN-MODEL-TEST"))
    ai_keys = ("UI-ADMIN-MODEL-SETTING-THINKING", "UI-ADMIN-MODEL-SETTING-HIGHEST",
               "UI-ADMIN-MODEL-SETTING-USERS", "UI-ADMIN-MODEL-SETTING-SHOW")
    settings = "<ul>{}</ul>".format("".join("<li><a href=\"/admin/settings?q=thinking\">{}</a></li>".format(
        _t(ctx, key)) for key in ai_keys))
    return "<h1>{}</h1><p>{}</p><p>{}</p><p>{}</p>{}<h2>{}</h2><ul>{}</ul>{}<h2>{}</h2><p>{}</p>{}".format(
        _t(ctx, "UI-ADMIN-MODEL"), _t(ctx, "UI-ADMIN-MODEL-HELP"), state, selected_text, reason,
        _t(ctx, "UI-ADMIN-MODEL-FILES"), "".join(entries), form, _t(ctx, "UI-ADMIN-MODEL-THINKING"),
        _t(ctx, "UI-ADMIN-MODEL-THINKING-HELP"), settings)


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
