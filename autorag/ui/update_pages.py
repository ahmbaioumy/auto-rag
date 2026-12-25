"""Admin daily-update page; all mutations use the app-owned update service."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui.admin_pages import AdminContext, done, guard
from autorag.engine.app_update import classify_update_action, classify_update_failure
from autorag.ui.server import _error_response, _escape, _text, _ui_setting


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


def _date_time(ctx: AdminContext, raw: str) -> str:
    try:
        value = datetime.fromisoformat(raw).astimezone()
        return _t(ctx, "UI-ADMIN-UPDATE-DATETIME", day=value.day, month=value.strftime("%b"),
                  year=value.year, hour=value.strftime("%H"), minute=value.strftime("%M"))
    except (ValueError, TypeError):
        return _escape(raw)


def _duration(ctx: AdminContext, start: str, end: str) -> str:
    try:
        seconds = max(0, round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()))
        minutes = round(seconds / 60)
    except (ValueError, TypeError, ArithmeticError):
        minutes = 0
    return _t(ctx, "UI-ADMIN-UPDATE-DURATION", minutes=minutes)


def _folded_names(ctx: AdminContext, names: tuple[str, ...], empty: str = "UI-ADMIN-UPDATE-NO-TABLES") -> str:
    if not names:
        return _t(ctx, empty)
    summary = _t(ctx, "UI-ADMIN-UPDATE-TABLES-SUMMARY", count=len(names))
    return '<details><summary>{}</summary>{}</details>'.format(summary, _escape(", ".join(names)))


def _source(ctx: AdminContext, value: str) -> str:
    if "/" in value or "\\" in value or ":" in value:
        return _t(ctx, "UI-ADMIN-UPDATE-SOURCE-GENERIC")
    return _escape(value)


def _rows(ctx: AdminContext, runs: tuple[Any, ...]) -> str:
    if not runs:
        return "<p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-NO-RUNS"))
    rows = []
    trigger_keys = {"start": "UI-ADMIN-UPDATE-TRIGGER-START", "daily": "UI-ADMIN-UPDATE-TRIGGER-DAILY",
                    "by_hand": "UI-ADMIN-UPDATE-TRIGGER-MANUAL", "retry": "UI-ADMIN-UPDATE-TRIGGER-RETRY"}
    for run in runs:
        result_key = "UI-ADMIN-UPDATE-OK" if run.result == "ok" else "UI-ADMIN-UPDATE-ERROR"
        trigger_key = trigger_keys.get(run.trigger, "UI-ADMIN-UPDATE-TRIGGER-OTHER")
        rows.append("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            _date_time(ctx, run.started_at), _duration(ctx, run.started_at, run.ended_at), _t(ctx, trigger_key),
            _source(ctx, run.source_id), _t(ctx, result_key), _escape(run.message_id or ""), _folded_names(ctx, run.tables_read, "UI-ADMIN-UPDATE-NOT-READ"),
            _folded_names(ctx, run.tables_changed,
                          "UI-ADMIN-UPDATE-NOTHING-CHANGED" if run.result == "ok" else "UI-ADMIN-UPDATE-NOT-READ")))
    headers = ("UI-ADMIN-UPDATE-START", "UI-ADMIN-UPDATE-LENGTH", "UI-ADMIN-UPDATE-TRIGGER", "UI-ADMIN-UPDATE-SOURCE",
               "UI-ADMIN-UPDATE-RESULT", "UI-ADMIN-UPDATE-MESSAGE-ID", "UI-ADMIN-UPDATE-TABLES-READ", "UI-ADMIN-UPDATE-TABLES-CHANGED")
    head = "".join("<th>{}</th>".format(_t(ctx, key)) for key in headers)
    return '<div class="table-scroll" tabindex="0"><table class="run-table"><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        head, "".join(rows))


async def update_body(ctx: AdminContext, request: Request) -> str:
    if ctx.update is None or ctx.update.source is None:
        return "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-NO-SOURCE"))
    snapshot = await run_in_threadpool(ctx.update.snapshot)
    metadata = _ui_setting(ctx.config, "refresh", "daily_time")
    time_form = '<form method="post" action="/admin/update/schedule">{}<label for="daily-time">{}</label>' \
                '<input id="daily-time" type="time" name="daily_time" value="{}" required>' \
                '<p>{}</p><p>{}</p><p>{}</p><button>{}</button><button name="reset" value="true">{}</button></form>'.format(
                    '<input type="hidden" name="csrf_token" value="{}">'.format(_escape(request.cookies.get("csrf", ""))),
                    _t(ctx, "UI-ADMIN-UPDATE-TIME"), _escape(snapshot["daily_time"]),
                    _t(ctx, "UI-ADMIN-UPDATE-TIME-HELP"),
                    _t(ctx, "UI-ADMIN-UPDATE-SETTING-DEFAULT", value=metadata["default"]),
                    _t(ctx, "UI-ADMIN-UPDATE-SETTING-RANGE", value=metadata["range"]),
                    _t(ctx, "UI-SAVE"), _t(ctx, "UI-RESET-DEFAULT"))
    action = '<form method="post" action="/admin/update/run"><input type="hidden" name="csrf_token" value="{}">' \
             '<button>{}</button></form>'.format(_escape(request.cookies.get("csrf", "")), _t(ctx, "UI-ADMIN-UPDATE-RUN"))
    active = snapshot["active_data"]
    active_text = _t(ctx, "UI-ADMIN-UPDATE-ACTIVE-UNKNOWN")
    if active.get("generation") is not None:
        read_at = _date_time(ctx, active["read_at"]) if active.get("read_at") else _text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME")
        active_text = _t(ctx, "UI-ADMIN-UPDATE-ACTIVE", at=read_at) + _folded_names(ctx, tuple(active.get("tables") or ()))
    failure = ""
    failed = snapshot.get("failed")
    if failed is not None:
        reason_id = classify_update_failure(failed.failure_kind, failed.message_id)
        if failed.failure_kind == "unknown":
            reason = _text(ctx.config, reason_id, error_id=failed.message_id or "MSG-REF-04")
        elif failed.failure_kind == "structure_changed":
            reason = _text(ctx.config, reason_id, items=", ".join(failed.changed_items))
        else:
            reason = _text(ctx.config, reason_id)
        action_id = classify_update_action(failed.failure_kind)
        next_step = _text(ctx.config, action_id, error_id=failed.message_id or "MSG-REF-04")
        failure = "<p class=\"error-card\">{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-FAILED",
                             reason=reason,
                             next_step=next_step))
    running = ""
    if snapshot.get("running_since"):
        running = "<p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-RUNNING", at=_date_time(ctx, snapshot["running_since"])))
    poll = ctx.config.engine_setting("update", "poll_wait_seconds")
    attrs = _text(ctx.config, "UI-ADMIN-UPDATE-POLL-ATTRIBUTE", seconds=poll)
    panel = '<section id="update-panel" {}>{}{}<h2>{}</h2>{}{}</section>'.format(
        attrs, running, failure, _t(ctx, "UI-ADMIN-UPDATE-RUNS"), _rows(ctx, snapshot["runs"]), active_text)
    return '<script src="/static/htmx.min.js" defer></script><h1>{}</h1><p>{}</p><p>{}</p>{}<h2>{}</h2>{}{}'.format(
        _t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-HELP"),
        _t(ctx, "UI-ADMIN-UPDATE-NEXT", at=_date_time(ctx, snapshot["next_run"])), time_form,
        _t(ctx, "UI-ADMIN-UPDATE-RUN"), action, panel)


def register(app: FastAPI, ctx: AdminContext) -> None:
    @app.get("/admin/update")
    async def admin_update(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        result = ctx.page(await update_body(ctx, request), 200)
        ctx.keep_session(result, token)
        return result

    @app.get("/admin/update/status")
    async def update_status(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        result = Response(await update_body(ctx, request), media_type="text/html")
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/update/schedule")
    async def update_schedule(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.update is None:
            saved = False
        elif data.get("reset") == "true":
            saved = await run_in_threadpool(ctx.update.reset_daily_time)
        else:
            saved = await run_in_threadpool(ctx.update.set_daily_time, data.get("daily_time", ""))
        if not saved:
            body = "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-INPUT"))
            result = ctx.page(body, 400)
            ctx.keep_session(result, token)
            return result
        ctx.auth.audit_admin_action(admin, "refresh_schedule", "refresh.daily_time")
        return done(ctx, token, "/admin/update")

    @app.post("/admin/update/run")
    async def update_now(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        accepted = ctx.update is not None and await run_in_threadpool(ctx.update.request_update)
        if not accepted:
            body = "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-ALREADY-RUNNING"))
            result = ctx.page(body, 409)
            ctx.keep_session(result, token)
            return result
        ctx.auth.audit_admin_action(admin, "refresh_now", "configured_source")
        return done(ctx, token, "/admin/update")
